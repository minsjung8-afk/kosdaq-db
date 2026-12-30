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


def cf_any(secs, fs):
    """제목과 상관없이 '당기순이익 → 영업현금' 조정 표를 내용으로 알아봄(법인세비용·이자비용 등 조정 행이 2개 이상 있는 표) → 상각비 합(원)"""
    import re
    from notes_v2 import _da_from_cf, _fix_unit
    for s in secs:
        if s.get("fs") != fs:
            continue
        for b in s.get("blocks", []):
            tb = b.get("tbl")
            if not tb or not tb.get("rows"):
                continue
            nm = [" ".join(str(c) for c in r[:2] if c).replace(" ", "") for r in tb["rows"] if r]
            if not any("감가상각비" in x for x in nm):
                continue
            k = sum(any(w in x for x in nm) for w in ("법인세비용", "이자비용", "이자수익", "퇴직급여", "대손상각비", "외화환산", "당기순이익", "매출채권", "재고자산"))
            if k >= 4 and (any("이자비용" in x for x in nm) or any("법인세" in x for x in nm)) and any(re.search(r"이자수익|외화환산이익|당기순이익|순이익", x) for x in nm):
                v = _da_from_cf(_fix_unit(tb))
                if v:
                    return v, s.get("t", "")[:30]
    return None, None


def cf_scan(con, names=None):
    """저장 상각비 vs 같은 보고서의 현금흐름 조정 표 — 읽기 전용. names가 있으면 그 회사 원문의 주석 제목·표 인식 상태도 출력"""
    from notes_v2 import extract_notes_v2, direct_from_secs, _report_key, ztext
    from business import fetch_document_xml
    e = lambda v: "-" if v is None else f"{v / 1e8:,.1f}"
    for x in names or []:
        nm, y, rc, fs = x.split("/")
        r = con.execute("SELECT k.corp_code, k.rcept_no, k.da, k.da_src FROM fin_kpi k JOIN company c USING(corp_code) WHERE c.corp_name=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (nm, y, rc, fs)).fetchone()
        if not r:
            continue
        secs = extract_notes_v2(fetch_document_xml(str(r[1]).split(":")[0])) or []
        print(f"[조정표] {x} 저장 {e(r[2])}({r[3]}) da_direct {con.execute('SELECT da, how FROM da_direct WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?', (r[0], y, rc, fs)).fetchone()} · 규칙 {direct_from_secs(secs, fs, rc != '11011')} · 내용인식 {cf_any(secs, fs)}", flush=True)
        print("[조정표]   제목", [(s_.get("fs"), s_["t"][:22], len(s_["blocks"])) for s_ in secs][:60], flush=True)
    K = {(r[0], r[1], r[2], r[3]): r[4:] for r in con.execute("SELECT k.corp_code, bsns_year, reprt_code, fs_div, da, da_src, c.corp_name, k.revenue, c.market FROM fin_kpi k JOIN company c USING(corp_code)")}
    srcs = ["SELECT corp_code, rcept_no, report_nm, notes_j FROM notes_latest WHERE notes_j IS NOT NULL", "SELECT corp_code, rcept_no, report_nm, secs_j FROM notes_annual WHERE secs_j IS NOT NULL"]
    seen, B, n, nocf, same = set(), [], 0, 0, 0
    for sql in srcs:
        for cc, rn, rnm, blob in con.execute(sql).fetchall():
            y, rc = _report_key(rnm)
            if not (y and rc):
                continue
            try:
                secs = json.loads(ztext(blob) or "[]")
            except Exception:  # noqa
                continue
            for fs in ("CFS", "OFS"):
                k = (cc, y, rc, fs)
                if k in seen or k not in K:
                    continue
                seen.add(k); n += 1; v, t = cf_any(secs, fs)
                if not v:
                    nocf += 1; continue
                da = K[k][0]
                if da and abs(da - v) <= max(v * 0.03, 2e6):
                    same += 1; continue
                B.append((abs((da or 0) - v), k, da, v, t, direct_from_secs(secs, fs, rc != "11011")))
    print(f"[조정표] 보관 주석 {n}행 · 조정 표 없음 {nocf} · 저장값과 일치(3%) {same} · 다름 {len(B)} (빈칸 {sum(b[2] is None for b in B)} · 저장<표 {sum(bool(b[2]) and b[2] < b[3] for b in B)} · 저장>표 {sum(bool(b[2]) and b[2] > b[3] for b in B)})", flush=True)
    cf_fetch(con, K, seen_ok={k for k in seen if k in K} - {b[1] for b in B}, e=e)
    for d, k, da, v, t, dd in sorted(B, key=lambda b: -b[0])[:260]:
        i = K[k]; print(f"[조정표] {i[2]}|{k[1]}|{k[2]}|{k[3]}|{e(da)}|{i[1]}|표 {e(v)}|{t}|직접 {e(dd[0])} {dd[1]}|매출 {e(i[3])}|{i[4]}", flush=True)


CF_KEYS = ("현금흐름", "창출된현금", "영업활동", "현금의유출", "현금유출", "비용의성격", "성격별")


def cf_fetch(con, K, seen_ok, e, limit=2200, sec=5400, wide=False):
    """본문 현금흐름표에 상각비가 없고(출처≠본문) 보관 주석에도 조정 표가 없는 최근 보고서의 원문을 넓은 제목으로 다시 읽어 조정 표 상각비를 da_cfx에 보관(KPI는 바꾸지 않음). 매출 큰 순"""
    import common, time
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from notes_v2 import extract_notes_v2, direct_from_secs, ztext, _report_key
    from business import fetch_document_xml
    common.SOFT_CAP = min(common.SOFT_CAP, 8500)            # 보강 작업 한도(rawdump는 기본 9,800이라 12-28에 넘긴 적 있음)
    con.execute("CREATE TABLE IF NOT EXISTS da_cfx (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, v REAL, title TEXT, nat REAL, how TEXT, rcept_no TEXT, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
    have = {r[0] for r in con.execute("SELECT DISTINCT rcept_no FROM da_cfx")}; dcf = {tuple(r) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div FROM da_direct WHERE how LIKE '%현금흐름%'")}
    J = {}
    for cc, y, rc, fs, rn, src, rev in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no, da_src, revenue FROM fin_kpi WHERE bsns_year>='2025' AND op_income IS NOT NULL AND rcept_no IS NOT NULL AND rcept_no NOT LIKE '%:%'"):
        if (src or "") == "본문" or (cc, y, rc, fs) in dcf or rn in have or not (rc in ("11011", "11014") and y in ("2025", "2026")):
            continue
        J[rn] = max(J.get(rn, (0,))[0], rev or 0), cc, y, rc
    if wide:                                              # 고칠 값이 나온 회사는 2023년 이후 모든 기간을 먼저(분기·연간이 서로 다른 기준이 되지 않게) → 나머지 최근 보고서 → 그 회사들 외 과거
        fx = {r[0] for r in con.execute("""SELECT DISTINCT x.corp_code FROM da_cfx x JOIN fin_kpi k USING(corp_code, bsns_year, reprt_code, fs_div) WHERE x.v>0 AND x.nat>0 AND abs(x.nat-x.v)<=x.v*0.03
              AND (k.da_src LIKE '%조정표%' OR k.da IS NULL OR k.da < x.v*0.97 OR (k.da > x.v*1.03 AND x.how='성격별'))""")}
        for cc, y, rc, rn, rev in con.execute("SELECT corp_code, bsns_year, reprt_code, rcept_no, MAX(revenue) FROM fin_kpi WHERE bsns_year>='2023' AND op_income IS NOT NULL AND rcept_no IS NOT NULL AND rcept_no NOT LIKE '%:%' GROUP BY rcept_no").fetchall():
            if cc in fx and rn not in have:
                J[rn] = ((rev or 0) + 1e18, cc, y, rc)
    L = sorted(((v[0], rn, *v[1:]) for rn, v in J.items()), reverse=True); t0 = time.time()
    print(f"[조정표] 원문 재조사 대상 {len(L)}건(2025 3Q·2025 연간·2026 3Q, 매출순) — 이번 최대 {limit}건", flush=True)

    def one(j):
        if common.QUOTA_HIT or time.time() - t0 > sec:
            return j, None
        try:
            secs = extract_notes_v2(fetch_document_xml(j[1]), keys=CF_KEYS) or []
            return j, {fs: (*cf_any(secs, fs), *direct_from_secs(secs, fs, j[4] != "11011")) for fs in ("CFS", "OFS")}
        except Exception:  # noqa
            return j, None
    n = 0; D = []; C = {}
    with ThreadPoolExecutor(6) as ex:
        for f in as_completed([ex.submit(one, j) for j in L[:limit]]):
            j, r = f.result()
            if not r:
                continue
            n += 1
            for fs, (v, t, nv, how) in r.items():
                k = (j[2], j[3], j[4], fs)
                con.execute("INSERT OR REPLACE INTO da_cfx VALUES (?,?,?,?,?,?,?,?,?,datetime('now'))", (*k, v, t, nv, how, j[1]))
                if k not in K or not v:
                    continue
                da = K[k][0]; w = "빈칸" if not da else "일치" if abs(da - v) <= max(v * 0.03, 2e6) else "저장<표" if da < v else "저장>표"; C[w] = C.get(w, 0) + 1
                if w != "일치":
                    D.append((abs((da or 0) - v), k, da, v, t, nv, how))
            if n % 200 == 0:
                con.commit(); print(f"[조정표] {n}/{len(L)} · {C} · DART {common.CALLS}콜", flush=True)
    con.commit(); print(f"[조정표] 원문 재조사 {n}건 끝 · {C} · 남은 대상 {max(0, len(L) - n)}", flush=True)
    if wide:
        try:
            __import__("health").kv_set(con, "cf_left", max(0, len(L) - n)); con.commit()
        except Exception:  # noqa
            pass
        return len(L) - n
    for d, k, da, v, t, nv, how in sorted(D, key=lambda b: -b[0])[:400]:
        i = K[k]; print(f"[재조사] {i[2]}|{k[1]}|{k[2]}|{k[3]}|{e(da)}|{i[1]}|표 {e(v)}|{t}|규칙 {e(nv)} {how}|매출 {e(i[3])}|{i[4]}", flush=True)


def cf_apply(con, limit=2000, sec=5400):
    """2026-12-30 사용자 승인: 조정 표 재조사(DART 자체 한도 안) + 확실한 칸 반영. 이미 읽은 보고서는 건너뛰므로 매일 이어서 진행"""
    from financials import build_kpi, _da_manual
    e = lambda v: "-" if v is None else f"{v / 1e8:,.1f}"
    con.execute("CREATE TABLE IF NOT EXISTS da_cfx (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, v REAL, title TEXT, nat REAL, how TEXT, rcept_no TEXT, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
    if limit:
        cf_fetch(con, {}, set(), e, limit=limit, sec=sec, wide=True)
    B = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")}
    X = con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, v, nat, how FROM da_cfx WHERE v>0 AND nat>0 AND abs(nat-v)<=v*0.03").fetchall(); keys = set()
    for cc, y, rc, fs, v, nat, how in X:
        d = B.get((cc, y, rc, fs), (0, ""))[0]
        if (cc, y, rc, fs) in B and (d is None or d < v * 0.97 or (d > v * 1.03 and how == "성격별")):
            keys.add((cc, y, rc))
    M = _da_manual(con)
    for k, v in M.items():
        if k in B and (B[k][0] is None or abs(B[k][0] - v) > v * 0.005 or B[k][1] != "원문확인"):
            keys.add(k[:3])
        con.execute("DELETE FROM da_keep WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k)      # 원문으로 확정된 칸은 묶음 보류 해제
    con.execute("DELETE FROM da_keep WHERE corp_code IN (SELECT corp_code FROM company WHERE corp_name='흥국생명보험') AND bsns_year='2023' AND reprt_code='11012'")
    for k in sorted(keys):
        build_kpi(con, *k)
    con.commit(); nm = {r[0]: r[1:] for r in con.execute("SELECT corp_code, corp_name, market FROM company")}; D = []
    for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src, ebitda FROM fin_kpi"):
        k = tuple(r[:4]); b = B.get(k)
        if k[:3] in keys and b and (b[0] is None) != (r[4] is None) or (k[:3] in keys and b and b[0] is not None and r[4] is not None and abs(b[0] - r[4]) > 1e6):
            D.append((abs((r[4] or 0) - (b[0] or 0)), k, b, r[4], r[5], r[6]))
    print(f"[조정반영] 재계산 {len(keys)}건 · 상각비 바뀐 칸 {len(D)} · 회사 {len({d[1][0] for d in D})}", flush=True)
    for d, k, b, v, src, eb in sorted(D, key=lambda x: -x[0]):
        print(f"[조정반영] {nm[k[0]][0]}|{k[1]}|{k[2]}|{k[3]}|{e(b[0])}|{b[1]}|{e(v)}|{src}|EBITDA {e(eb)}|{nm[k[0]][1]}", flush=True)
    check(con)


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
