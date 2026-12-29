"""상각비(EBITDA) 배포 전 비교 + 정답표 점검 — 2026-12-24 사용자 승인('그렇게 해').
배경: 12/24 새벽 정리 작업이 비상장사 별도 칸에 연결 상각비를 넣어(태림페이퍼 별도 154→1,046억) 30분간 사이트에 노출됨.
- check(con): 직전 기준값(da_snap)과 현재 fin_kpi를 비교. 한꺼번에 많이 바뀌면 바뀐 칸을 da_hold에 넣음 → 사이트에는 직전 값이 나감(시세·대용가 등 나머지는 정상 반영)
- apply_hold(con): 사이트 빌드용 연결에서만 직전 값으로 바꿔 보여줌(DB 원본은 그대로)
- accept(con): 사람이 보고 맞으면 새 값을 기준으로 확정(run.py da_accept)
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_COS = 100        # 상각비가 30% 넘게 바뀐 회사 수 상한(평소 하룻밤 수십 사)
MAX_SAME = 20        # 별도 상각비가 연결과 똑같아진 칸 수 상한(연결 값이 별도 칸에 들어간 흔적)
ROU = "사용권포함"


def _ensure(con):
    con.execute("CREATE TABLE IF NOT EXISTS da_snap (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, src TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
    con.execute("CREATE TABLE IF NOT EXISTS da_hold (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, src TEXT, new_da REAL, why TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
    con.execute("CREATE TABLE IF NOT EXISTS da_keep (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, src TEXT, new_da REAL, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
    con.execute("CREATE TABLE IF NOT EXISTS da_guard_at (k TEXT PRIMARY KEY, at TEXT)")


def _cur(con):
    return {(r[0], r[1], r[2], r[3]): (r[4], r[5] or "", r[6]) for r in
            con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src, revenue FROM fin_kpi")}


def _save(con, cur):
    con.execute("DELETE FROM da_snap")
    con.executemany("INSERT INTO da_snap VALUES (?,?,?,?,?,?)", [(*k, v[0], v[1]) for k, v in cur.items()])
    con.execute("INSERT OR REPLACE INTO da_snap SELECT corp_code, bsns_year, reprt_code, fs_div, da, src FROM da_keep")   # 묶어 둔 칸의 기준은 직전 값 그대로
    con.execute("INSERT OR REPLACE INTO da_guard_at VALUES ('snap', datetime('now'))")


def golden(con):
    """정답표(golden_da.json) → [(키, 이름, 정답)] — DART 원문에서 직접 확인한 값"""
    f = ROOT / "golden_da.json"
    if not f.exists():
        return []
    out = []
    for e in json.loads(f.read_text(encoding="utf-8"))["items"]:
        r = con.execute("SELECT corp_code FROM company WHERE stock_code=?", (e["stock_code"],)).fetchone()
        if r:
            out.append(((r[0], str(e["year"]), e["reprt"], e["fs"]), e["name"], float(e["da"])))
    return out


def check(con):
    """→ 보류한 칸 수"""
    _ensure(con)
    cur = _cur(con)
    snap = {(r[0], r[1], r[2], r[3]): (r[4], r[5] or "") for r in con.execute("SELECT * FROM da_snap")}
    if not snap:
        _save(con, cur); con.commit()
        print(f"[da_guard] 기준값 최초 저장 {len(cur)}칸", flush=True)
        return 0
    cos = {k[0] for k in snap}
    big, same, rou = {}, {}, 0
    for k, (v, src, rev) in cur.items():
        o = snap.get(k)
        if v and o and o[0] and "원문확인" not in src and abs(v - o[0]) > max(abs(o[0]) * 0.3, 3e8):
            if ROU in src and ROU not in o[1] and abs(o[0]) < abs(v) <= abs(o[0]) * 3:
                rou += 1                      # 사용권 상각비가 새로 포함된 정상 변화
            else:
                big[k] = f"{o[0]/1e8:.0f}→{v/1e8:.0f}억"
        if k[3] == "OFS" and v and abs(v) > 3e8 and k[0] in cos and not (o and o[0] == v):
            c = cur.get((k[0], k[1], k[2], "CFS"))
            if c and c[0] == v and rev and c[2] and abs(rev - c[2]) > abs(c[2]) * 0.05:
                same[k] = "별도가 연결과 동일"
    hold = {}
    ncos = len({k[0] for k in big})
    if ncos > MAX_COS:
        hold.update(big)
    if len(same) > MAX_SAME:
        hold.update(same)
    bad = 0
    for k, nm, g in golden(con):
        v = (cur.get(k) or (None,))[0]
        if v is not None and abs(v - g) <= g * 0.02:
            continue
        bad += 1
        print(f"[da_guard] 정답표 불일치: {nm} {k[1]}/{k[2]}/{k[3]} 정답 {g/1e8:.1f}억 · 현재 {'빈칸' if v is None else f'{v/1e8:.1f}억'}", flush=True)
        o = (snap.get(k) or (None,))[0]
        if v is not None and o is not None and abs(o - g) <= g * 0.02:
            hold[k] = "정답표와 달라짐"
    con.execute("DELETE FROM da_hold")
    free = not hold
    for r in con.execute("SELECT * FROM da_keep").fetchall():
        k, v = tuple(r)[:4], (cur.get(tuple(r)[:4]) or (None,))[0]
        if v is not None and r[6] is not None and abs(v - r[6]) <= max(1e6, abs(r[6]) * 0.005):
            hold[k] = "사람 확인 전(묶음 보류)"; snap[k] = (r[4], r[5])
        else:                                 # 값이 새로 바뀌면 묶음 해제 → 다음 점검부터 일반 규칙
            con.execute("DELETE FROM da_keep WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k)
    for k, why in hold.items():
        o = snap.get(k) or (None, "")
        con.execute("INSERT INTO da_hold VALUES (?,?,?,?,?,?,?,?)", (*k, o[0], o[1], cur[k][0], why))
    print(f"[da_guard] 30% 넘게 바뀐 회사 {ncos}사({len(big)}칸, 상한 {MAX_COS}사) · 별도=연결 {len(same)}칸(상한 {MAX_SAME}) · 사용권 포함 전환 {rou}칸 · 정답표 불일치 {bad}건 → 보류 {len(hold)}칸", flush=True)
    if hold:
        nm = dict(con.execute("SELECT corp_code, corp_name FROM company").fetchall())
        print("::warning::상각비가 한꺼번에 많이 바뀌어 사이트에는 직전 값을 유지함 — 확인 후 맞으면 run.py da_accept", flush=True)
        for k, why in list(hold.items())[:60]:
            print(f"[da_guard]   보류 {nm.get(k[0], k[0])} {k[1]}/{k[2]}/{k[3]} {why}", flush=True)
    if free and con.execute("SELECT 1 FROM da_guard_at WHERE k='snap' AND at < datetime('now','-20 hours')").fetchone():
        _save(con, cur)                       # 하루 단위로만 기준 갱신 — 한 작업 안에서 조금씩 나눠 바뀌어도 누적으로 잡히게
    con.commit()
    return len(hold)


def hold_list(con):
    """보류 칸 전체를 새 값의 출처별로 출력 — 읽기 전용(승인 판단용)"""
    from collections import Counter
    rows = con.execute("""SELECT c.corp_name, h.bsns_year, h.reprt_code, h.fs_div, h.da, h.new_da, k.da, k.da_src, h.src, h.why FROM da_hold h
                          JOIN company c USING(corp_code) LEFT JOIN fin_kpi k USING(corp_code, bsns_year, reprt_code, fs_div) ORDER BY k.da_src, c.corp_name, h.bsns_year""").fetchall()
    e = lambda v: "-" if v is None else f"{v / 1e8:,.1f}"
    print(f"[보류목록] {len(rows)}칸 · 새 값 출처 {dict(Counter(r[7] for r in rows))}", flush=True)
    for r in rows:
        print(f"[보류목록] {r[0]}|{r[1]}|{r[2]}|{r[3]}|{e(r[4])}|{e(r[6])}|{r[7]}|{r[8]}|{r[9]}", flush=True)


def hold_src(con, more=None):
    """보류 칸마다 현재·새 값, 같은 회사·기준의 앞뒤 기간, AI 판정, 원문의 상각 행(절 제목·단위·머리 행 포함)을 출력 — 읽기 전용(사람 대조용)"""
    import re
    from business import fetch_document_xml, _strip
    from verify_ai import _sections, _tlines
    e = lambda v: "-" if v is None else f"{v / 1e8:,.2f}"; doc = {}
    L = con.execute("SELECT c.corp_name, h.corp_code, h.bsns_year, h.reprt_code, h.fs_div, h.da, h.src FROM da_hold h JOIN company c USING(corp_code) ORDER BY 1,3,4").fetchall()
    for x in more or []:                                   # '카카오/OFS' — 그 회사·기준의 2023년 이후 모든 기간도
        L += con.execute("SELECT c.corp_name, k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, k.da, k.da_src FROM fin_kpi k JOIN company c USING(corp_code) WHERE c.corp_name=? AND k.fs_div=? AND k.bsns_year>='2023' ORDER BY 3,4", tuple(x.split("/"))).fetchall()
    for nm, cc, y, rc, fs, old, osrc in L:
        k = (cc, y, rc, fs); cur = con.execute("SELECT da, da_src, rcept_no, revenue, op_income FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k).fetchone()
        print(f"\n[대조] ## {nm} {y}/{rc}/{fs} 현재 {e(old)}({osrc}) → 새 {e(cur[0])}({cur[1]}) · 매출 {e(cur[3])} 영업이익 {e(cur[4])}", flush=True)
        print("[대조] 앞뒤: " + " · ".join(f"{r[0]}/{r[1]} {e(r[2])}" for r in con.execute("SELECT bsns_year, CASE reprt_code WHEN '11013' THEN '1Q' WHEN '11012' THEN '2Q' WHEN '11014' THEN '3Q' ELSE '연간' END, da FROM fin_kpi WHERE corp_code=? AND fs_div=? AND bsns_year BETWEEN ? AND ? ORDER BY 1, CASE reprt_code WHEN '11013' THEN 1 WHEN '11012' THEN 2 WHEN '11014' THEN 3 ELSE 4 END", (cc, fs, str(int(y) - 1), str(int(y) + 1)))), flush=True)
        for r in con.execute("SELECT field, ai_val, reason, comp FROM ai_verify WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k):
            print(f"[대조] AI {r[0]} {e(r[1])} {str(r[2])[:160]} {r[3]}", flush=True)
        rns = [r[0] for r in con.execute("SELECT DISTINCT rcept_no FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND rcept_no NOT LIKE '%:%'", k)] or [cur[2]]
        rn = sorted(str(x) for x in rns if x)[-1].split(":")[0] if any(rns) else None      # '접수번호:전기' = 이듬해 보고서의 전년 비교 열
        print(f"[대조] 접수번호 {rn} (후보 {rns})", flush=True)
        try:
            doc[rn] = doc.get(rn) or fetch_document_xml(rn)
        except Exception as x:  # noqa
            print("[대조] 원문 실패", str(x)[:100], flush=True); continue
        n = 0
        for sec in _sections(doc[rn]):
            t = re.search(r"<TITLE[^>]*>(.*?)</TITLE>", sec, flags=re.S | re.I); tt = re.sub(r"\s+", " ", _strip(t.group(1))).strip() if t else ""
            if not re.search(r"재무제표|현금흐름|주석|재무에 관한|요약", tt) or ("연결" in tt) != (fs == "CFS"):
                continue
            unit, head, hd2 = "", "", ""
            for ln in _tlines(sec):
                ln = ln.strip()
                if not ln:
                    continue
                m = re.search(r"단위\s*[:：]?\s*\(?\s*(백만원|천원|억원|원)", ln)
                if m:
                    unit = m.group(1)
                if "|" not in ln and len(ln) < 70:
                    head = ln
                elif "|" in ln and not re.search(r"\d{3}", re.sub(r"20\d\d", "", ln)):
                    hd2 = ln
                if "상각" in ln and re.search(r"\d,\d{3}|\d{4,}", ln) and "|" in ln and not re.search(r"누계|손실누|대손상각|상각후원가|내용연수", ln.split("|")[0]):
                    n += 1
                    if n <= 45:
                        print(f"[대조]  <{tt[:22]}> {head[:34]} ({unit}) [{hd2[:90]}] {ln[:230]}", flush=True)
        print(f"[대조] 상각 행 {n}줄", flush=True)


def accept_listed(con, path="da_accept_1227.json"):
    """사용자가 목록을 보고 승인한 칸만 새 기준으로(2026-12-27 '130칸 승인·나머지 보류'). 이름·기간·기준·새 값(0.1억)이 목록과 모두 같아야 승인.
    나머지 보류 칸은 da_keep에 묶어 계속 직전 값을 보여줌(회사 수 상한 아래로 내려가도 자동으로 풀리지 않음)"""
    _ensure(con)
    ok = {tuple(x) for x in json.loads((ROOT / path).read_text(encoding="utf-8"))}
    nm = dict(con.execute("SELECT corp_code, corp_name FROM company").fetchall())
    cur, n, keep = _cur(con), 0, 0
    for cc, y, rc, fs, da, src, *_x in con.execute("SELECT * FROM da_hold").fetchall():
        k = (cc, y, rc, fs); v, s, _r = cur.get(k, (None, "", None))
        if v is not None and s == "da_ai_verify:원문" and (nm.get(cc), y, rc, fs, f"{v / 1e8:.1f}") in ok:
            con.execute("INSERT OR REPLACE INTO da_snap VALUES (?,?,?,?,?,?)", (*k, v, s))
            con.execute("DELETE FROM da_hold WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k); n += 1
        else:
            con.execute("INSERT OR REPLACE INTO da_keep VALUES (?,?,?,?,?,?,?)", (*k, da, src, v)); keep += 1
    con.commit()
    print(f"[da_guard] 목록 승인 {n}/{len(ok)}칸 · 계속 보류 {keep}칸", flush=True)


def accept_values(con, path="da_accept_1227b.json"):
    """사용자가 승인한 원문 확인값(이름·기간·기준·값)이 KPI에 실제로 들어간 칸만 새 기준으로 확정하고 묶음 보류에서 뺌"""
    _ensure(con)
    ok = [tuple(x) for x in json.loads((ROOT / path).read_text(encoding="utf-8"))]
    cur, n = _cur(con), 0
    code = {}
    for cc, nm in con.execute("SELECT corp_code, corp_name FROM company"):
        code.setdefault(nm, []).append(cc)
    for nm, y, rc, fs, v in ok:
        for cc in code.get(nm, []):
            k = (cc, y, rc, fs); c = cur.get(k)
            if c and c[0] is not None and abs(c[0] / 1e8 - float(v)) < 0.06:
                con.execute("INSERT OR REPLACE INTO da_snap VALUES (?,?,?,?,?,?)", (*k, c[0], c[1]))
                for t in ("da_hold", "da_keep"):
                    con.execute(f"DELETE FROM {t} WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k)
                n += 1; break
        else:
            print(f"[da_guard] 승인값과 현재 값이 달라 그대로 둠: {nm} {y}/{rc}/{fs} 승인 {v}억", flush=True)
    con.commit()
    print(f"[da_guard] 승인 {n}/{len(ok)}칸", flush=True)


def accept(con):
    _ensure(con)
    n = con.execute("SELECT COUNT(*) FROM da_hold").fetchone()[0]
    con.execute("DELETE FROM da_hold"); con.execute("DELETE FROM da_keep"); _save(con, _cur(con)); con.commit()
    print(f"[da_guard] 보류 {n}칸 승인 — 현재 값을 새 기준으로 저장", flush=True)


def apply_hold(con):
    """사이트 빌드 연결에만 적용: 같은 이름의 임시 표가 원본 fin_kpi를 가림"""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='da_hold'").fetchone():
        return 0
    h = con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, src FROM da_hold").fetchall()
    if not h:
        return 0
    con.execute("CREATE TEMP TABLE fin_kpi AS SELECT * FROM main.fin_kpi")
    con.execute("CREATE INDEX temp.ix_fk ON fin_kpi (corp_code, fs_div, bsns_year, reprt_code)")
    for cc, y, rc, fs, da, src in h:
        con.execute("""UPDATE temp.fin_kpi SET interest_cover=CASE WHEN ?1 IS NOT NULL AND ebitda<>0 THEN ROUND(interest_cover*(op_income+?1)/ebitda,1) END,
                       nd_ebitda=CASE WHEN op_income+?1>0 THEN ROUND(net_borrowings/(op_income+?1),1) END, ebitda=op_income+?1, da=?1, da_src=?2
                       WHERE corp_code=?3 AND bsns_year=?4 AND reprt_code=?5 AND fs_div=?6""", (da, src, cc, y, rc, fs))
    print(f"[da_guard] 사이트에 직전 상각비 유지 {len(h)}칸", flush=True)
    return len(h)
