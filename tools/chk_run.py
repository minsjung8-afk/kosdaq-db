"""자동 검산 시험(2027-01-01): 백업 DB 사본에서 전체 회사를 검산해 걸린 칸과 대조 칸을 세고, 견본 회사의 화면 자료를 찍는다. DART·유료 호출·R2 저장·배포 없음"""
import base64, json, lzma, sys, time
from pathlib import Path
R = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(R), str(R / "collect")]
import build_site as B, text_fix as T, fin_notes, fin_ai, unit_check, valchk
from common import connect
SAMPLE = "097950 139480 015760 267250 079940 043610 006260 069460 004020 051900".split(); con = connect(); t0 = time.time()
try:
    from collect import da_guard
    da_guard.apply_hold(con)
except Exception as e:  # noqa
    print("보류 적용 실패", e)
B._safe(lambda: T.apply_db(con)); B.IND_STATS = B._industry_stats(con); B.UNIT_FIX = []; T.SUS.clear()
FXC = {r[0]: r[1] for r in con.execute("SELECT corp_code, currency FROM fin_currency WHERE currency IS NOT NULL AND currency != 'KRW'")}; B.FXC = FXC; C = [dict(c) for c in B.q(con, "SELECT * FROM company")]


def out(tag, o):
    b = base64.b64encode(lzma.compress(json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode())).decode(); n = 60000
    for i in range((len(b) + n - 1) // n):
        print(f"@@{tag}:{i:04d}:{b[i*n:i*n+n]}", flush=True)


for c in C:
    if c["stock_code"] in SAMPLE:
        cur = FXC.get(c["corp_code"]); B._CUR = cur; fin_notes.CUR = cur; d = B.company_detail(con, c); B._safe(lambda: T.pre(d))
        try:
            fin_notes.fix_ltm(d["kpi"]); d["fin_notes"] = fin_notes.build(d, c); d["fin_ai"] = None if cur else fin_ai.view(con, c["corp_code"], d["fin_notes"], d["kpi"].get("CFS") or d["kpi"].get("OFS") or [])
        except Exception as e:  # noqa
            d["fin_notes"] = []; print("특이사항 실패", c["corp_name"], e)
        try: unit_check.apply(d)
        except Exception as e:  # noqa
            print("단위 검증 실패", e)
        B._safe(lambda: T.post(d)); d["rating_cur"], d["rating_status"], d["rating_aux"] = B.rating_view([r for r in d["ratings"] or [] if not r.get("guar")]); valchk.attach(con, d)
        d["prices"] = (d.get("prices") or [])[-1300:]; print(c["corp_name"], json.dumps(d.get("chk"), ensure_ascii=False)[:1500], flush=True); out("D" + c["stock_code"], d)
print("견본", round(time.time() - t0), "초", flush=True); H, t0, bad = [], time.time(), 0
for i, c in enumerate(C):
    if FXC.get(c["corp_code"]):
        continue
    try:
        d = {"company": c, "kpi": B.kpi_periods(con, c)}
        if not d["kpi"]:
            continue
        d["borrow_bd"] = B._borrow_bd(con, c["corp_code"]); B._safe(lambda: T._bor_bd(d)); valchk.attach(con, d)
        H.append([c["stock_code"], c["corp_name"], c["market"], c["induty_code"], d.get("chk"), {f: [[r["label"], r["reprt_code"], r["borrowings"], r["int_exp"], r["total_assets"], r["total_liab"]] for r in L] for f, L in d["kpi"].items()}])
    except Exception as e:  # noqa
        bad += 1; print("실패", c["corp_name"], repr(e)[:200]) if bad < 20 else None
    if time.time() - t0 > 2400:
        print("시간 초과", i); break
print("전체", len(H), "실패", bad, round(time.time() - t0), "초", flush=True); out("ALL", H)
