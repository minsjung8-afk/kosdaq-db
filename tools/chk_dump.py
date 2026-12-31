"""자동 검산 시험 자료(2027-01-01): 백업 DB를 읽기만 해서 재무 핵심값·차입금 구성·원문 대조 기록을 작은 파일 하나(chk.db)로 옮긴다.
DART 호출·유료 호출·R2 저장·사이트 빌드·배포 없음. 바로잡기(text_fix.json) 전 값과 뒤 값을 함께 담아 검산 규칙이 고치기 전 오류를 잡는지 잰다."""
import json, multiprocessing as mp, re, sqlite3, sys
from pathlib import Path
R = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(R), str(R / "collect")]
DB, OUT = sys.argv[1], sys.argv[2]
NM = re.compile(r"부채|차입|사채|리스|보증금|우선주|어음|금융|총계|합계|기금|유동화|미지급금")
FL = re.compile(r"이자|금융원가|금융비용|차입|사채|리스|금융손")
COL = ("corp_code", "fs_div", "bsns_year", "reprt_code", "sj_div", "account_id", "account_nm", "thstrm_amount", "ord")


def items(cc):
    from financials import borrow_items
    import text_fix as T
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True); T.cfg()["con"] = c; x = T.cfg()["bor"].get(cc); by = {}
    for r in c.execute(f"SELECT {','.join(COL)} FROM fin_raw WHERE corp_code=? AND bsns_year>='2022'", (cc,)):
        by.setdefault((r[1], r[2], r[3]), []).append(dict(zip(COL, r)))
    out, raw = [], []
    for k, rows in by.items():
        if not any(r["sj_div"] == "BS" for r in rows):
            bs = None
        else:
            a = borrow_items(rows); b = T.bor_apply(x, rows, a) if x else a; g = lambda L: json.dumps([[i["nm"], i["kind"], i["cur"], i["amt"]] for i in L], ensure_ascii=False)
            out.append((cc, *k, g(a), g(b) if x else None))
        for r in rows:
            if r["thstrm_amount"] and ((r["sj_div"] == "BS" and NM.search(r["account_nm"] or "")) or (r["sj_div"] in ("IS", "CIS", "CF") and FL.search(r["account_nm"] or ""))):
                raw.append(tuple(r[q] for q in COL))
    c.close(); return out, raw


if __name__ == "__main__":
    s = sqlite3.connect(DB); o = sqlite3.connect(OUT); cp = lambda t, sql, name=None: _cp(s, o, sql, name or t)
    def _cp(s, o, sql, name):
        try:
            q = s.execute(sql)
        except sqlite3.OperationalError as e:
            print(name, "없음", e); return
        cols = [d[0] for d in q.description]; o.execute(f"CREATE TABLE {name} ({','.join(cols)})"); n = 0
        for r in q:
            o.execute(f"INSERT INTO {name} VALUES ({','.join('?' * len(cols))})", r); n += 1
        print(name, n, flush=True)
    K = "SELECT corp_code,fs_div,bsns_year,reprt_code,revenue,op_income,net_income,total_assets,total_liab,equity,cash,borrowings,net_borrowings,cfo,cfi,cff,capex,int_exp,int_paid,int_src,fin_cost,da,da_src,ebitda,interest_cover,hybrid_dist,hybrid_eq,cur_liab,rcept_no FROM fin_kpi WHERE bsns_year>='2021'"
    cp("company", "SELECT corp_code,stock_code,corp_name,market,sector_krx,induty_code,acc_mt,delisted_dt FROM company")
    cp("k0", K)
    for t in ("fin_currency", "short_fy", "verify_log", "fs_check", "ai_verify", "text_fix_kpi"):
        cp(t, f"SELECT * FROM {t}")
    cp("rc", "SELECT corp_code,fs_div,bsns_year,reprt_code,MAX(rcept_no) rn,SUM(sj_div='BS') nbs FROM fin_raw WHERE bsns_year>='2022' GROUP BY 1,2,3,4")
    ccs = [r[0] for r in s.execute("SELECT DISTINCT corp_code FROM fin_raw WHERE bsns_year>='2022'")]
    o.execute("CREATE TABLE it (corp_code,fs_div,bsns_year,reprt_code,a,b)"); o.execute(f"CREATE TABLE raw ({','.join(COL)})"); s.close(); n = 0
    with mp.Pool(4) as p:
        for a, b in p.imap_unordered(items, ccs, chunksize=8):
            o.executemany("INSERT INTO it VALUES (?,?,?,?,?,?)", a); o.executemany("INSERT INTO raw VALUES (?,?,?,?,?,?,?,?,?)", b); n += len(b)
    o.commit(); print("회사", len(ccs), "줄", n, flush=True)
    import text_fix as T                                     # 바로잡은 뒤 값: 러너에 내려받은 사본에만 적용(R2에는 올리지 않음)
    s = sqlite3.connect(DB); s.row_factory = sqlite3.Row; T.apply_db(s); s.row_factory = None; cp("k1", K, "k1")
    o.commit(); o.execute("VACUUM"); o.close()
