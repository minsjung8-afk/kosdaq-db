"""심사DB 값 바로잡기 준비: 지정한 회사의 재무제표 원자료(DART 전체 계정) 가운데 부채·이자 줄만 읽어 실행 기록에 압축해서 찍는다. DB는 읽기만 한다."""
import base64, gzip, json, sqlite3, sys
con = sqlite3.connect("file:kosdaq.db?mode=ro", uri=True)
C = json.load(open("tools/db_rows.json", encoding="utf-8")); out = {}
for sc in C:
    r = con.execute("SELECT corp_code, corp_name, corp_name_full, acc_mt FROM company WHERE stock_code=? OR corp_code=?", (sc, sc.lstrip("U"))).fetchone()
    if not r:
        out[sc] = None; continue
    cc = r[0]
    raw = con.execute("""SELECT bsns_year, reprt_code, fs_div, sj_div, account_id, account_nm, thstrm_amount, frmtrm_amount, ord, rcept_no FROM fin_raw
        WHERE corp_code=? AND bsns_year>='2023' AND ((sj_div='BS' AND (account_nm LIKE '%부채%' OR account_nm LIKE '%차입%' OR account_nm LIKE '%사채%' OR account_nm LIKE '%리스%' OR account_nm LIKE '%어음%' OR account_nm LIKE '%유동화%'
        OR account_nm LIKE '%전환%' OR account_nm LIKE '%교환%' OR account_nm LIKE '%상환%' OR account_nm LIKE '%현금%' OR account_nm LIKE '%금융%' OR account_nm LIKE '%총계%' OR account_nm LIKE '%매출채권%' OR account_nm LIKE '%자본%' OR account_nm IN ('유동자산','비유동자산')))
        OR (sj_div IN ('IS','CIS','CF') AND (account_nm LIKE '%이자%' OR account_nm LIKE '%금융%' OR account_nm LIKE '%영업%' OR account_nm LIKE '%매출%' OR account_nm LIKE '%순이익%' OR account_nm LIKE '%순손실%')))
        ORDER BY bsns_year, reprt_code, fs_div, sj_div, ord""", (cc,)).fetchall()
    cols = [x[1] for x in con.execute("PRAGMA table_info(fin_kpi)")]
    kpi = [dict(zip(cols, x)) for x in con.execute("SELECT * FROM fin_kpi WHERE corp_code=? AND bsns_year>='2023'", (cc,))]
    rt = con.execute("SELECT agency, target_type, disc_dt, grade, target, fetched_at FROM credit_rating WHERE corp_code=?", (cc,)).fetchall()
    out[sc] = {"corp": list(r), "raw": raw, "kpi": [{k: v for k, v in x.items() if v is not None} for x in kpi], "rating": rt}
# 재무상태표에 '우선주 … 부채' 줄이 있는 모든 회사(총차입금 기준을 한결같이 맞추기 위한 목록)
out["_rcps"] = con.execute("""SELECT f.corp_code, c.stock_code, c.corp_name, f.bsns_year, f.reprt_code, f.fs_div, f.account_id, f.account_nm, f.thstrm_amount, f.ord FROM fin_raw f LEFT JOIN company c ON c.corp_code=f.corp_code
    WHERE f.bsns_year>='2023' AND f.sj_div='BS' AND f.thstrm_amount IS NOT NULL AND f.thstrm_amount<>0 AND ((f.account_nm LIKE '%우선주%' AND (f.account_nm LIKE '%부채%' OR f.account_id LIKE '%iab%' OR f.account_nm LIKE '%상환%')) OR f.account_id LIKE '%RedeemableP%' OR f.account_id LIKE '%RedeemableConv%' OR f.account_nm LIKE '%상환전환%' OR f.account_nm LIKE '%전환상환%' OR f.account_nm LIKE '%RCPS%')""").fetchall()
b = base64.b64encode(gzip.compress(json.dumps(out, ensure_ascii=False).encode(), 9)).decode()
n = 4000
print("크기", len(b), flush=True)
for i in range(0, len(b), n):
    print(f"@@{i // n:06d}:{b[i:i + n]}", flush=True)
