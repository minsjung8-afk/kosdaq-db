"""수집 규칙 옛것·새것 견주기(2026-12-31). DB는 읽기만 한다(임시 메모리 DB에 회사별로 옮겨 build_kpi를 그대로 돌림). 표준 라이브러리만 사용.

  python3 tools/rule_test.py kosdaq.db                      옛 규칙 = git show origin/main:collect/financials.py
  python3 tools/rule_test.py kosdaq.db --old old/           옛 규칙 = old/financials.py (git이 없는 곳)
  python3 tools/rule_test.py kosdaq.db --codes 005930,00126380 --jobs 4 --out 결과.json

보는 칸: 총차입금·유동·비유동(borrow_items), 현금, 이자비용·이자지급, 영업CF, 설비투자. EBITDA·상각비가 달라지면 '달라지면 안 되는 칸'으로 센다.
마지막에 '@@000000:' 앞머리(조각 번호)로 압축 결과(base64 gzip JSON)를 4000자씩 찍는다 → 앞머리를 떼고 순서대로 이으면 된다."""
import argparse
import base64
import functools
import gzip
import importlib.util
import json
import multiprocessing as mp
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "collect")]
RC = {"11013": 0, "11012": 1, "11014": 2, "11011": 3}
COLS = ("borrowings", "cur", "non", "cash", "int_exp", "int_paid", "cfo", "capex_ppe", "capex_disp", "capex")
KEEP = ("da", "ebitda", "revenue", "op_income", "net_income", "total_assets", "total_liab", "equity")      # 이번 수정으로 달라지면 안 되는 칸
RAW = ("corp_code", "bsns_year", "reprt_code", "fs_div", "sj_div", "account_id", "account_nm", "thstrm_amount", "frmtrm_amount", "bfefrmtrm_amount", "ord", "rcept_no")
M, ST = {}, {}


def load(name, path):
    """financials.py 한 벌을 별도 이름으로 불러오고, borrow_items 결과를 한 번만 계산해 남기게 한다(계산 내용은 그대로)"""
    spec = importlib.util.spec_from_file_location(name, path); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    f, last = m.borrow_items, {}
    def once(rows):
        if last.get("rows") is not rows:
            last.update(rows=rows, out=f(rows)); m.SEEN.append((rows, last["out"]))
        return [dict(i) for i in last["out"]]
    m._norm_nm = functools.lru_cache(maxsize=200000)(m._norm_nm)      # 같은 이름을 수십 번 다듬음 — 결과는 같고 5배쯤 빨라짐
    m.SEEN, m.borrow_items, m._raw_items, m._DA_MANUAL = [], once, f, {}
    return m


def mem():
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
    c.executescript(ST["schema"])
    have = {r[1] for r in c.execute("PRAGMA table_info(fin_kpi)")}
    for col in ST["kpi_cols"]:
        if col not in have:
            c.execute(f"ALTER TABLE fin_kpi ADD COLUMN {col} REAL")
    return c


def run_kpi(m, con, cc, name, raw, keys):
    """임시 DB에서 build_kpi 실행 → {(fs, 연도, 보고서): 값들}, {같은 키: 차입금 항목}"""
    for t in ("fin_raw", "fin_kpi", "company"):
        con.execute(f"DELETE FROM {t}")
    for t in ("kpi_flag", "da_reject"):
        try:
            con.execute(f"DELETE FROM {t}")
        except sqlite3.OperationalError:
            pass
    con.execute("INSERT INTO company (corp_code, corp_name) VALUES (?,?)", (cc, name))
    con.executemany(f"INSERT INTO fin_raw ({','.join(RAW)}) VALUES ({','.join('?' * len(RAW))})", raw)
    m.SEEN.clear(); items = {}
    for y, rc in keys:
        m.build_kpi(con, cc, y, rc)
    for rows, it in m.SEEN:
        items[(rows[0]["fs_div"], rows[0]["bsns_year"], rows[0]["reprt_code"])] = it
    out = {}
    for r in con.execute("SELECT * FROM fin_kpi"):
        k = (r["fs_div"], r["bsns_year"], r["reprt_code"]); d = dict(r); it = items.get(k) or []
        d["cur"] = sum(i["amt"] for i in it if i["cur"] == "유동") if it else None
        d["non"] = sum(i["amt"] for i in it if i["cur"] == "비유동") if it else None
        out[k] = d
    return out, items


def same(a, b, tol=1.0):
    return (a is None) == (b is None) and (a is None or abs(a - b) <= tol)


def section_sum(rows, norm, amt):
    """되살린(지우지 않은) 줄 amt가 실제 계정인지 구간 합으로 확인: '맞음'(그 줄을 넣어야 유동·비유동부채 소계와 같음) | '반대'(빼야 같음 = 소계가 맞았음) | '모름'"""
    bs = sorted([r for r in rows if r["sj_div"] == "BS" and r["ord"] is not None], key=lambda r: r["ord"])
    nm = [norm(r["account_nm"]) for r in bs]
    if "유동부채" not in nm or "비유동부채" not in nm:
        return "모름"
    a, b = nm.index("유동부채"), nm.index("비유동부채")
    tl = nm.index("부채총계") if "부채총계" in nm else None
    end = next((i for i, n in enumerate(nm) if i > max(a, b) and n in ("부채총계", "자본", "자본총계", "자본금", "지배기업의소유주에게귀속되는자본", "지배기업소유주지분")), len(nm))
    i = next((i for i, r in enumerate(bs) if r["thstrm_amount"] == amt and i not in (a, b)), None)
    if i is None:
        return "모름"
    lo, hi = max((h, e) for h, e in ((a, b if b > a else end), (b, a if a > b else end)) if h < i) if i > min(a, b) else (None, None)
    if lo is None or not bs[lo]["thstrm_amount"]:
        return "모름"
    t, tot = bs[lo]["thstrm_amount"], sum(bs[j]["thstrm_amount"] or 0 for j in range(lo + 1, hi) if j != tl)
    eps = abs(t) * 1e-5 + 1e4
    return "맞음" if abs(tot - t) <= eps else "반대" if abs(tot - amt - t) <= eps else "모름"


def why(o, n, io, inn, col, rows, norm):
    """달라진 까닭(어느 규칙)"""
    if col == "cash":
        return "⑦ 현금 이름"
    if col in ("int_exp", "int_paid"):
        return "⑧ 신종 이자 제외" if o.get("int_paid") else "⑧ 이자납부 이름"
    if col == "cfo":
        return "⑫ 영업CF 창출 줄"
    if col.startswith("capex"):
        return "⑨ 설비투자 이름"
    a, b = [(i["nm"], i["amt"]) for i in io], [(i["nm"], i["amt"]) for i in inn]
    add, sub = [x for x in b if x not in a], [x for x in a if x not in b]
    tag = set()
    for nm, v in add:
        if (nm, -v) in sub:
            tag.add("⑤ 부호")
        elif "유동화" in nm:
            tag.add("⑬ 유동화채무 이름")
        else:
            tag.add(f"④ 소계 오인(구간합 {section_sum(rows, norm, v)})")
    for nm, v in sub:
        if (nm, -v) not in add:
            tag.add("⑬ 받을어음 제외" if "받을어음" in nm else "④ 소계 오인")
    if not add and not sub:
        tag.add("⑥ 유동·비유동")
    return " + ".join(sorted(tag))


def dup_suspect(rows, norm):
    """① 이미 덮여 사라진 줄 의심: 이름에 유동·비유동이 없는 차입성 줄이 비유동 구간에만 있고, 유동부채 소계가 유동 구간 줄의 합보다 큼 → 모자라는 금액. 저장된 자료로는 되살릴 수 없어 다시 받아야 할 목록이 된다"""
    bs = sorted([r for r in rows if r["sj_div"] == "BS" and r["ord"] is not None], key=lambda r: r["ord"])
    nm = [norm(r["account_nm"]) for r in bs]
    if "유동부채" not in nm or "비유동부채" not in nm:
        return None
    a, b = nm.index("유동부채"), nm.index("비유동부채")
    ca, cash = (nm.index("유동자산") if "유동자산" in nm else None), next((i for i, n in enumerate(nm) if "현금및현금성자산" in n), None)
    if a > b or (ca is not None and cash is not None and ca > cash) or not bs[a]["thstrm_amount"]:
        return None
    tl = nm.index("부채총계") if "부채총계" in nm else None
    gap = bs[a]["thstrm_amount"] - sum(bs[i]["thstrm_amount"] or 0 for i in range(a + 1, b) if i != tl)
    hit = [n for i, n in enumerate(nm) if i > b and "미사용" in (bs[i]["account_id"] or "") and n in ("차입금", "차입금및사채", "사채", "리스부채", "차입부채", "사채및차입금") and nm.count(n) == 1]
    return (gap, hit) if hit and gap > max(1e8, bs[a]["thstrm_amount"] * 0.01) else None


def work(cc):
    con = ST.get("ro")
    if con is None:
        con = ST["ro"] = sqlite3.connect(f"file:{ST['db']}?mode=ro", uri=True); con.row_factory = sqlite3.Row
        ST["mem_old"], ST["mem_new"] = mem(), mem()
    raw = [tuple(r) for r in con.execute(f"SELECT {','.join(RAW)} FROM fin_raw WHERE corp_code=?", (cc,))]
    if not raw:
        return None
    name, code, market = ST["corp"].get(cc, ("?", "", ""))
    keys = sorted({(r[1], r[2]) for r in raw}, key=lambda k: (k[0], {"11011": 0, "11013": 1, "11012": 2}.get(k[1], 3)))     # rebuild_kpi_all과 같은 순서
    o, io = run_kpi(M["old"], ST["mem_old"], cc, name, raw, keys)
    n, inn = run_kpi(M["new"], ST["mem_new"], cc, name, raw, keys)
    old_db = {(r["fs_div"], r["bsns_year"], r["reprt_code"]): dict(r) for r in con.execute("SELECT * FROM fin_kpi WHERE corp_code=?", (cc,))}
    by = defaultdict(list)
    for r in raw:
        by[(r[3], r[1], r[2])].append(dict(zip(RAW, r)))
    res = {"cc": cc, "name": name, "code": code, "chg": [], "bad": [], "cnt": Counter(), "doubt": [], "dup": [], "fin": [], "truth": [], "kpi": []}
    tf, x = M["tf"], M["tf"].cfg()["bor"].get(cc)
    for k in sorted(n, key=lambda k: (k[0], k[1], RC[k[2]])):
        a, b = o.get(k, {}), n[k]; res["cnt"]["기간"] += 1
        if k in old_db:
            res["cnt"]["저장값 있음"] += 1
            res["cnt"]["저장된 총차입금 = 옛 규칙"] += same(old_db[k].get("borrowings"), a.get("borrowings"))
        seen = set()
        for c in COLS:
            if not same(a.get(c), b.get(c)):
                w = why(a, b, io.get(k, []), inn.get(k, []), c, by[k], M["new"]._norm_nm)
                if c in ("cur", "non") and "borrowings" in seen:
                    continue                                  # 총차입금이 바뀐 줄에 이미 들어감
                seen.add(c); res["chg"].append([*k, c, a.get(c), b.get(c), w])
        res["bad"] += [[*k, c, a.get(c), b.get(c)] for c in KEEP if not same(a.get(c), b.get(c))]
        d = M["new"].borrow_doubt(by[k], inn.get(k, []))
        if d:
            res["doubt"].append([*k, "+".join(d), b.get("borrowings")])
        s = dup_suspect(by[k], M["new"]._norm_nm)
        if s:
            res["dup"].append([*k, round(s[0]), "·".join(s[1])])
        if b.get("int_src") == "금융비용" and b.get("int_exp"):
            res["fin"].append([*k, b["int_exp"], b.get("borrowings")])
        ip = {r["account_id"].split("ClassifiedAs")[1][:9] for r in by[k] if r["sj_div"] == "CF" and r["thstrm_amount"] and (r["account_id"] or "").startswith("ifrs-full_InterestPaidClassifiedAs")}
        res["cnt"]["이자지급 두 줄"] += len(ip) > 1
        if x and io.get(k) is not None:                       # 원문 대조로 바로잡은 답(text_fix bor)과 견줌
            tot = lambda it, c=None: sum(i["amt"] for i in it if c is None or i["cur"] == c)
            t = tf.bor_apply(x, by[k], [dict(i) for i in io[k]]); t2 = tf.bor_apply(x, by[k], [dict(i) for i in inn[k]])
            chk = any((s_["fs"], s_["y"], s_["rc"]) == k for s_ in x.get("set") or [])
            res["truth"].append([*k, tot(t), tot(io[k]), tot(inn[k]), tot(t2), tot(t, "유동"), tot(io[k], "유동"), tot(inn[k], "유동"), tot(t2, "유동"), chk])
    for x in ST["kpi_fix"].get(cc, []):                       # 이자비용·현금·영업CF·설비투자 답(text_fix kpi_db)
        for fs, y, rc, col, was, new, *_ in x["set"]:
            k = (fs, y, rc)
            if k in n and col in COLS:
                res["kpi"].append([*k, col, was, new, o[k].get(col), n[k].get(col)])
    return res


def lab(k):
    return f"{'연결' if k[0] == 'CFS' else '별도'} {k[1]} { {'11011': '연간', '11012': '반기', '11013': '1분기', '11014': '3분기'}[k[2]]}"


def uk(v):
    return "빔" if v is None else f"{v / 1e8:,.1f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db"); ap.add_argument("--old", help="옛 financials.py가 있는 폴더(없으면 git show origin/main)"); ap.add_argument("--ref", default="origin/main")
    ap.add_argument("--codes"); ap.add_argument("--jobs", type=int, default=0); ap.add_argument("--out"); ap.add_argument("--show", type=int, default=40); ap.add_argument("--budget", type=float, default=540, help="초 — 넘으면 그때까지 잰 것만 찍음")
    a = ap.parse_args(); t0 = time.time()
    if a.old:
        old = Path(a.old) / "financials.py"
    else:
        old = Path(tempfile.mkdtemp()) / "financials.py"
        old.write_bytes(subprocess.run(["git", "-C", str(ROOT), "show", f"{a.ref}:collect/financials.py"], check=True, capture_output=True).stdout)
    M["old"], M["new"] = load("fin_old", old), load("fin_new", ROOT / "collect" / "financials.py")
    sys.modules["financials"] = M["new"]
    import text_fix
    M["tf"] = text_fix
    con = sqlite3.connect(f"file:{Path(a.db).resolve()}?mode=ro", uri=True); con.row_factory = sqlite3.Row
    ST.update(db=str(Path(a.db).resolve()), schema=(ROOT / "schema.sql").read_text(encoding="utf-8"), kpi_cols=[r[1] for r in con.execute("PRAGMA table_info(fin_kpi)")],
              corp={r[0]: (r[1], r[2] or "", r[3] or "") for r in con.execute("SELECT corp_code, corp_name, stock_code, market FROM company")}, kpi_fix=defaultdict(list))
    for x in text_fix.cfg()["kpi_db"]:
        ST["kpi_fix"][x["corp"]].append(x)
    ccs = [r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fin_raw ORDER BY 1")]
    if a.codes:
        w = set(a.codes.split(",")); ccs = [c for c in ccs if c in w or ST["corp"].get(c, ("", ""))[1] in w]
    R, stop = [], False
    with mp.get_context("fork").Pool(a.jobs or mp.cpu_count()) as pool:
        for i, r in enumerate(pool.imap_unordered(work, ccs, chunksize=4), 1):
            if r:
                R.append(r)
            if i % 500 == 0:
                print(f"  {i}/{len(ccs)}사 · {time.time() - t0:.0f}초", flush=True)
            if time.time() - t0 > a.budget:
                stop = True; pool.terminate(); break
    R.sort(key=lambda r: r["cc"])
    C = sum((r["cnt"] for r in R), Counter())
    print(f"\n== 회사 {len(R)}/{len(ccs)}곳 · 기간(연결·별도 따로) {C['기간']} · {time.time() - t0:.0f}초" + (" · 시간 초과로 일부만" if stop else ""))
    print(f"옛 규칙으로 다시 계산한 총차입금이 저장값과 같은 기간 {C['저장된 총차입금 = 옛 규칙']}/{C['저장값 있음']}")
    bad = [(r["name"], b) for r in R for b in r["bad"]]
    print(f"달라지면 안 되는 칸(상각비·EBITDA·매출 등)이 달라진 곳 {len(bad)}건 {bad[:5]}")
    per, corp, up = Counter(), defaultdict(set), Counter()
    for r in R:
        for x in {(tuple(x[:3]), x[6], {"cur": "유동·비유동", "non": "유동·비유동", "borrowings": "총차입금", "cash": "현금", "int_exp": "이자비용", "int_paid": "이자비용", "cfo": "영업CF"}.get(x[3], "설비투자")) for x in r["chg"]}:
            per[x[1:]] += 1; corp[x[1:]].add(r["cc"])
    print("\n== ① 원인별로 바뀌는 곳 (규칙 · 칸 · 회사 수 · 기간 수)")
    for k, v in sorted(per.items()):
        print(f"  {k[0]} · {k[1]} · {len(corp[k])}사 · {v}기간")
    print("\n== ② 바뀌는 회사 (억원, 회사마다 앞의 몇 기간만 — 전체는 압축본)")
    names = [r for r in R if r["chg"]]
    big = sorted(names, key=lambda r: -max(abs((x[5] or 0) - (x[4] or 0)) for x in r["chg"]))
    for r in big[:a.show]:
        print(f"  {r['code'] or 'U' + r['cc']} {r['name']}: " + " / ".join(f"{lab(x)} {x[3]} {uk(x[4])}→{uk(x[5])} [{x[6]}]" for x in r["chg"][:3]) + (f" 외 {len(r['chg']) - 3}" if len(r["chg"]) > 3 else ""))
    if len(big) > a.show:
        print(f"  … 외 {len(big) - a.show}사")
    print("\n== ③ 원문 대조로 바로잡은 답(text_fix)과 견줌")
    T = Counter(); broke, conflict, far = [], [], []
    for r in R:
        for x in r["truth"]:
            k, t, vo, vn, tn, ct, co, cn, ctn, chk = tuple(x[:3]), *x[3:]
            T["기간"] += 1; ok_o, ok_n = same(t, vo, 1e6), same(t, vn, 1e6)
            T["총차입금: " + ("맞음" if ok_o else "틀림") + " → " + ("맞음" if ok_n else "틀림")] += 1
            if not ok_o and not ok_n and not same(vo, vn, 1e6):
                T["총차입금: 여전히 틀리지만 " + ("가까워짐" if abs(vn - t) < abs(vo - t) else "멀어짐")] += 1
                if abs(vn - t) > abs(vo - t):
                    far.append((r["name"], lab(k), "답 " + uk(t), uk(vo) + "→" + uk(vn)))
            if ok_o and not ok_n:
                broke.append((r["name"], lab(k), uk(t), uk(vn)))
            if ok_o and ok_n:
                T["유동 몫(총액이 맞는 기간): " + ("맞음" if same(ct, co, 1e6) else "틀림") + " → " + ("맞음" if same(ct, cn, 1e6) else "틀림")] += 1
                if same(ct, co, 1e6) and not same(ct, cn, 1e6):
                    broke.append((r["name"], lab(k), "유동 " + uk(ct), uk(cn)))
            if not same(t, tn, 1e6) or not same(ct, ctn, 1e6):
                conflict.append((r["name"], lab(k), uk(t), uk(tn), "유동 " + uk(ct), uk(ctn)))
        for x in r["kpi"]:
            k, col, was, new, vo, vn = tuple(x[:3]), *x[3:]
            T[f"{col}: " + ("맞음" if same(vo, new) else "틀림") + " → " + ("맞음" if same(vn, new) else "틀림")] += 1
            if same(vo, was) and not same(vn, was) and not same(vn, new):       # 옛 규칙이 적어 둔 값을 그대로 내는 기간만(시험 DB에 그 줄이 없으면 견줄 수 없음)
                conflict.append((r["name"], lab(k), col, "답 " + uk(new), "새 규칙 " + uk(vn)))
    for k, v in sorted(T.items()):
        print(f"  {k}: {v}")
    print(f"  원래 맞았는데 새 규칙으로 틀려지는 기간: {len(broke)} {broke[:10]}")
    print(f"  답에서 멀어지는 기간: {len(far)} {far[:10]}")
    print(f"  새 규칙 위에 text_fix를 얹으면 지금 답과 달라지는 기간: {len(conflict)} {conflict[:10]}")
    print("\n== 확인 필요(값은 바꾸지 않음)")
    dd = Counter(); dc = defaultdict(set)
    for r in R:
        for x in r["doubt"]:
            for t in x[3].split("+"):
                dd[t] += 1; dc[t].add(r["cc"])
    for t in dd:
        print(f"  {'②' if t == '묶음' else '③'} {t}: {len(dc[t])}사 {dd[t]}기간")
    du = [(r, x) for r in R for x in r["dup"]]
    print(f"  ① 유동 줄이 덮여 사라졌을 수 있음(다시 받아야 함): {len({r['cc'] for r, _ in du})}사 {len(du)}기간 " + " / ".join(f"{r['name']} {lab(x)} 모자람 {uk(x[3])}" for r, x in du[:8]))
    f = [(r, x) for r in R for x in r["fin"]]; z = [(r, x) for r, x in f if x[4] == 0]; hi = [(r, x) for r, x in f if x[4] and x[3] / {"11013": .25, "11012": .5, "11014": .75}.get(x[2], 1) > x[4] * 0.15]
    n = lambda L: f"{len({r['cc'] for r, _ in L})}사 {len(L)}기간"
    print(f"  ⑧ 금융비용 총액을 이자비용으로 쓰는 곳: {n(f)} · 그중 총차입금 0: {n(z)} · 총차입금의 연 15% 초과: {n(hi)}")
    print(f"  ⑧ 이자 지급 줄이 영업·재무활동에 둘 다 있어 앞의 한 줄만 쓰는 기간: {C['이자지급 두 줄']}")
    old_i = []
    for cc, fs, ay in con.execute("SELECT corp_code, fs_div, MAX(bsns_year) FROM fin_kpi WHERE reprt_code='11011' GROUP BY 1,2").fetchall():
        L = [(r[0], r[1]) for r in con.execute("SELECT bsns_year, reprt_code FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code<>'11011'", (cc, fs))]
        if L:
            iy, rc = max(L, key=lambda t: (t[0], RC[t[1]]))
            if iy < ay or (iy == ay and rc != "11014"):
                old_i.append([cc, ST["corp"].get(cc, ("?",))[0], fs, iy, rc, ay])
    print(f"  ⑪ 연간보다 오래된 분기가 최신으로 쓰이던 곳: {len({x[0] for x in old_i})}사 {[x[1] for x in old_i][:12]}")
    hom = None
    try:
        import contextlib, io
        import fss_rating
        with contextlib.redirect_stdout(io.StringIO()):
            hom = [list(b) for b in fss_rating.fix_homonyms(con, apply=False)]
        small = [tuple(r) for r in con.execute("""SELECT c.corp_code, c.corp_name, MAX(k.total_assets) FROM company c JOIN fin_kpi k USING(corp_code) WHERE COALESCE(c.market,'') NOT IN ('KOSPI','KOSDAQ','KONEX')
                                                  AND EXISTS (SELECT 1 FROM credit_rating r WHERE r.corp_code=c.corp_code) GROUP BY 1 HAVING MAX(k.total_assets) < 5e10""")]
        print(f"  ⑩ 이름이 같은 다른 회사의 등급이 붙은 곳: {len({b[0] for b in hom})}사 {sum(b[2] for b in hom)}행 · 등급은 있는데 자산 500억 미만인 비상장사(이름만 같은 회사일 수 있음): {len(small)}사 {[s[1] for s in small][:12]}")
        hom = {"동명": hom, "작은 비상장": small}
    except Exception as e:  # noqa — requests가 없거나 등급 표가 없는 DB
        print("  ⑩ 등급 이름 점검 건너뜀:", repr(e)[:120])
    pack = {"cols": "chg=[재무제표,연도,보고서,칸,전,후,규칙] doubt=[..,까닭,총차입금] dup=[..,모자란 금액,이름] fin=[..,금융비용,총차입금] truth=[..,답,옛,새,새+text_fix, 유동 4개,주석으로 적은 답인지] kpi=[..,칸,적어 둔 지금 값,답,옛,새]",
            "corps": [{k: v for k, v in r.items() if v and k != "cnt"} for r in R if any(r[k] for k in ("chg", "bad", "doubt", "dup", "fin", "truth", "kpi"))], "old_interim": old_i, "homonym": hom, "count": dict(C)}
    js = json.dumps(pack, ensure_ascii=False, separators=(",", ":"))
    if a.out:
        Path(a.out).write_text(js, encoding="utf-8")
    b = base64.b64encode(gzip.compress(js.encode("utf-8"), 9)).decode()
    print(f"\n== 압축본 {len(b)}자")
    for i in range(0, len(b), 4000):
        print(f"@@{i // 4000:06d}:{b[i:i + 4000]}")


if __name__ == "__main__":
    main()
