"""자동 검산 시험 자료를 줄여 실행 기록에 찍는다(산출물 내려받기 주소가 막힌 작업 환경용). chk_dump.py가 만든 chk.db만 읽는다"""
import base64, json, lzma, re, sqlite3, sys
c = sqlite3.connect(sys.argv[1]); r5 = lambda v: None if v is None else round(v / 1e5)      # 10만원 단위
Q = {"11013": 1, "11012": 2, "11014": 3, "11011": 4}; O = {}
O["company"] = [list(x) for x in c.execute("SELECT * FROM company")]
TX = ("int_src", "da_src", "rcept_no"); cols = [d[1] for d in c.execute("PRAGMA table_info(k0)")]; O["cols"] = cols
row = lambda x: [v if i < 4 or cols[i] in TX or cols[i] == "interest_cover" else r5(v) for i, v in enumerate(x)]
k0 = {tuple(x[:4]): row(x) for x in c.execute("SELECT * FROM k0 WHERE bsns_year>='2022'")}
k1 = {tuple(x[:4]): row(x) for x in c.execute("SELECT * FROM k1 WHERE bsns_year>='2022'")}
O["k0"] = list(k0.values()); O["k1"] = [v for k, v in k1.items() if v != k0.get(k)]
per = {}
for k in k0:
    per.setdefault(k[:2], []).append(k[2:])
show = set()
for f, L in per.items():
    ann = sorted((p for p in L if p[1] == "11011"))[-3:]; it = sorted((p for p in L if p[1] != "11011"), key=lambda p: (p[0], Q[p[1]]))
    show |= {(*f, *p) for p in ann + it[-1:]}
    if it:
        show.add((*f, str(int(it[-1][0]) - 1), it[-1][1]))
def red(js):
    return None if js is None else [[a[0], a[1], a[2], r5(a[3])] for a in json.loads(js)]
O["it"] = [[*x[:4], red(x[4]), red(x[5]) if x[5] and x[5] != x[4] else None] for x in c.execute("SELECT * FROM it") if tuple(x[:4]) in show or x[5]]
W = re.compile(r"금융(원가|비용)|이자|금융부채|보증금|우선주|차입|사채|리스|유동화|기금|어음"); B = re.compile(r"이자수익|이자의?수취|사채의|차입금의|차입의|대여|발행|상환할증"); last = None; R = []
fix = {tuple(x[:4]) for x in O["it"]}
for x in c.execute("SELECT corp_code,fs_div,bsns_year,reprt_code,sj_div,account_id,account_nm,thstrm_amount,ord FROM raw ORDER BY 1,2,3,4,5,9"):
    if x[:4] in fix and W.search(x[6]) and not (x[4] != "BS" and B.search(x[6].replace(" ", ""))) and abs(x[7]) >= 1e6:
        if x[:4] != last:
            last = x[:4]; R.append([*last, []])
        R[-1][4].append([x[4], x[6], r5(x[7]), (x[5] or "").replace("ifrs-full_", "").replace("-표준계정코드 미사용-", "")[:40], x[8]])
O["raw"] = R
for t in ("fin_currency", "short_fy", "verify_log", "fs_check"):
    try:
        q = c.execute(f"SELECT * FROM {t}"); O[t] = [[d[0] for d in q.description]] + [list(x) for x in q]
    except sqlite3.OperationalError as e:
        print(t, e)
for k, v in O.items():
    print(k, len(v), len(json.dumps(v, ensure_ascii=False).encode()))
b = base64.b64encode(lzma.compress(json.dumps(O, ensure_ascii=False, separators=(",", ":")).encode(), preset=9)).decode(); n = 60000; print("길이", len(b))
for i in range((len(b) + n - 1) // n):
    print(f"@@{i:05d}:{b[i*n:i*n+n]}")
