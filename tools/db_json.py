"""상세자료 제작 준비(2027-01-01): 백업 DB를 읽기만 해서, 아직 안 만든 코스닥 회사의 화면 자료(사이트 data/c 와 같은 내용)를 매출 큰 순으로 실행 기록에 압축해 찍는다.
DART 호출·유료 호출·DB 저장·배포 없음. main 의 프로그램을 app/ 에 받아 그대로 쓴다."""
import base64, gzip, json, os, sys
J = json.load(open(sys.argv[1], encoding="utf-8")); os.chdir("app"); sys.path.insert(0, ".")
import build_site as B, text_fix as T, fin_notes, fin_ai, unit_check
from common import connect
con = connect()
try:
    from collect import da_guard
    da_guard.apply_hold(con)
except Exception as e:  # noqa
    print("보류 적용 실패", e)
B._safe(lambda: T.apply_db(con)); B.IND_STATS = B._industry_stats(con); B.UNIT_FIX = []
FXC = {r[0]: r[1] for r in con.execute("SELECT corp_code, currency FROM fin_currency WHERE currency IS NOT NULL AND currency != 'KRW'")}
if J.get("find"):      # 요약자료 글에서 어색한 표현이 든 글만 찾아 찍기(읽기만 함)
    import re
    rx = re.compile(J["find"]); O = []; N = [0, 0]
    def walk(o, p):
        if isinstance(o, str): yield p, o
        elif isinstance(o, dict):
            for k, v in o.items(): yield from walk(v, p + [k])
        elif isinstance(o, list):
            for i, v in enumerate(o): yield from walk(v, p + [i])
    nm = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, stock_code, corp_name FROM company")}
    seen = set()
    for i, (at, sql) in enumerate((("business", "SELECT corp_code, summary_json FROM business ORDER BY bsns_year DESC"), ("review", "SELECT corp_code, json FROM review_points"))):
        for cc, js in con.execute(sql):
            if not js or (at, cc) in seen: continue
            seen.add((at, cc)); N[i] += 1
            for p, t in walk(json.loads(js), []):
                if rx.search(t): O.append([cc, *nm.get(cc, ("", "")), at, p, t])
    print("글 있는 회사", N, "찾은 글", len(O))
    b = base64.b64encode(gzip.compress(json.dumps(O, ensure_ascii=False).encode(), 9)).decode()
    for i in range((len(b) + 3999) // 4000): print(f"@@TERMS:{i:05d}:{b[i*4000:i*4000+4000]}", flush=True)
    sys.exit()
skip = set(J["skip"]); C = [dict(c) for c in B.q(con, "SELECT * FROM company")]
rev = {r[0]: r[1] for r in con.execute("SELECT corp_code, MAX(revenue) FROM fin_kpi WHERE reprt_code='11011' AND bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi WHERE reprt_code='11011') GROUP BY corp_code")}
L = [c for c in C if not c.get("delisted_dt") and "코스닥" in str(c.get("market")) + ("코스닥" if "KOSDAQ" in str(c.get("market")).upper() else "")]
L.sort(key=lambda c: -(rev.get(c["corp_code"]) or 0)); R = [c for c in L if c["stock_code"] not in skip]
P = lambda tag, o: [print(f"@@{tag}:{i:04d}:{b[i*4000:i*4000+4000]}", flush=True) for b in [base64.b64encode(gzip.compress(json.dumps(o, ensure_ascii=False).encode(), 9)).decode()] for i in range((len(b) + 3999) // 4000)]
P("LIST", {"all": [[c["stock_code"], c["corp_name"], c["corp_code"], c["market"], c["sector_krx"], c.get("sect_tp"), rev.get(c["corp_code"])] for c in C if not c.get("delisted_dt")], "left": [c["stock_code"] for c in R]})
want = J.get("codes") or [c["stock_code"] for c in R[:J["n"]]]; D = {c["stock_code"]: c for c in C}
for sc in want:
    c = D[sc]; cur = FXC.get(c["corp_code"]); B._CUR = cur; fin_notes.CUR = cur; B.FXC = FXC
    d = B.company_detail(con, c); B._safe(lambda: T.pre(d))
    try:
        fin_notes.fix_ltm(d["kpi"]); d["fin_notes"] = fin_notes.build(d, c)
        d["fin_ai"] = None if cur else fin_ai.view(con, c["corp_code"], d["fin_notes"], d["kpi"].get("CFS") or d["kpi"].get("OFS") or [])
    except Exception as e:  # noqa
        d["fin_notes"] = []; print("특이사항 실패", sc, e)
    try: unit_check.apply(d)
    except Exception as e:  # noqa
        print("단위 검증 실패", sc, e)
    B._safe(lambda: (T.post(d), T.scan(d)))
    cur_rt, d["rating_status"], d["rating_aux"] = B.rating_view([r for r in d["ratings"] or [] if not r.get("guar")]); d["rating_cur"] = cur_rt
    P(sc, d)
print("끝", len(want))
