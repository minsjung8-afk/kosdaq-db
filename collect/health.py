"""점검 현황(2026-12-30 사용자 승인 '좋다 진행해') — ① 회사 화면 경고: DART에 더 최신 정기보고서가 있는데 재무·주석이 옛 보고서인 회사 ② 현황판(dq.html): 누락·보류·대기·실패 건수.
DART 호출 없음: 매일 밤 역대조(periodic_new.gaps)가 저장한 dart_latest + 새 공시 큐(periodic_new)만 읽는다."""
import re

_PER = lambda n: (re.search(r"\((\d{4}\.\d{2})\)", n or "") or [None, "0000.00"])[1]
_CACHE = {}


def ensure(con):
    con.execute("CREATE TABLE IF NOT EXISTS dart_latest (corp_code TEXT PRIMARY KEY, bsns_year TEXT, reprt_code TEXT, rcept_no TEXT, rcept_dt TEXT, report_nm TEXT, at TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS health_kv (k TEXT PRIMARY KEY, v TEXT, at TEXT)")


def kv_set(con, k, v):
    ensure(con); con.execute("INSERT OR REPLACE INTO health_kv VALUES (?,?,datetime('now','+9 hours'))", (k, str(v)))


def save_latest(con, L):
    """L = {(cc, 사업연도, 보고서코드): (접수번호, 접수일, 보고서명)} — 회사별 보고 기간이 가장 늦은 것만, 이미 저장된 것보다 늦을 때만 교체"""
    ensure(con); old = {r[0]: _PER(r[1]) for r in con.execute("SELECT corp_code, report_nm FROM dart_latest")}
    for (cc, y, rc), (rn, dt, nm) in sorted(L.items(), key=lambda x: _PER(x[1][2])):
        if _PER(nm) >= old.get(cc, "0000.00"):
            con.execute("INSERT OR REPLACE INTO dart_latest VALUES (?,?,?,?,?,?,datetime('now','+9 hours'))", (cc, y, rc, rn, dt, nm)); old[cc] = _PER(nm)


def stale_map(con):
    """{corp_code: {report_nm, rcept_no, rcept_dt, fin(재무 미반영), notes(주석이 옛 보고서), have(반영된 최신 기간)}} — 뒤처진 회사만"""
    if "s" in _CACHE:
        return _CACHE["s"]
    out = {}
    try:
        ensure(con); top = {}
        rows = list(con.execute("SELECT corp_code, bsns_year, reprt_code, rcept_no, rcept_dt, report_nm FROM dart_latest"))
        try:
            rows += list(con.execute("SELECT corp_code, bsns_year, reprt_code, rcept_no, rcept_dt, report_nm FROM periodic_new"))
        except Exception:  # noqa
            pass
        for r in rows:
            if _PER(r[5]) > _PER(top.get(r[0], (0, 0, 0, 0, 0, ""))[5]):
                top[r[0]] = tuple(r)
        try:
            short = {r[0] for r in con.execute("SELECT corp_code FROM short_fy")}       # 3·6개월 결산 리츠는 기간 키가 달라 대조하지 않음
        except Exception:  # noqa
            short = set()
        have = {tuple(r) for r in con.execute("SELECT DISTINCT corp_code, bsns_year, reprt_code FROM fin_kpi WHERE total_assets IS NOT NULL")}
        last = {}
        for cc, y, rc in have:
            last[cc] = max(last.get(cc, ""), y + {"11013": ".03", "11012": ".06", "11014": ".09", "11011": ".12"}.get(rc, ""))
        nt = {r[0]: r[1] for r in con.execute("SELECT corp_code, report_nm FROM notes_latest")}
        for cc, (_, y, rc, rn, dt, nm) in top.items():
            if cc in short:
                continue
            fin = (cc, y, rc) not in have; notes = cc in nt and "감사보고서" not in (nt[cc] or "") and _PER(nt[cc]) < _PER(nm)
            if fin or notes:
                out[cc] = {"report_nm": nm, "rcept_no": rn, "rcept_dt": dt, "fin": fin, "notes": notes, "notes_nm": nt.get(cc) if notes else None}
    except Exception as e:  # noqa
        print("[health] 최신 보고서 대조 실패:", e, flush=True)
    _CACHE["s"] = out
    return out


def board(con, sample=14):
    """현황판 행: [{k, n, note, level, examples}] — level: ok(0건이면 정상)/info"""
    nm = {r[0]: (r[1], r[2], r[3]) for r in con.execute("SELECT corp_code, corp_name, stock_code, market FROM company")}
    rv = {r[0]: r[1] or 0 for r in con.execute("SELECT corp_code, MAX(revenue) FROM fin_kpi WHERE bsns_year>='2025' GROUP BY 1")}
    ex = lambda L: [{"code": nm[c][1], "name": nm[c][0], "detail": d} for c, d in sorted(L, key=lambda x: -rv.get(x[0], 0))[:sample] if c in nm and nm[c][1]]
    row = lambda k, L, note, level="ok": {"k": k, "n": len(L), "note": note, "level": level, "examples": ex(L)}
    one = lambda sql, *a: (lambda r: r[0] if r else None)(_try(con, sql, a))
    S = stale_map(con); out = []
    try:                                       # 2026-12-31: 밤 작업에서 며칠째 못 돈 단계(비상장 추가가 7일 밀린 것을 아무도 몰랐음)
        out.append(__import__("night").board_row(con))
    except Exception as e:  # noqa
        print("[health] 밤 작업 현황 실패:", e, flush=True)
    out.append(row("최신 정기보고서의 재무 미반영", [(c, v["report_nm"]) for c, v in S.items() if v["fin"]], "DART에 더 최신 분기·반기·사업보고서가 있는데 재무가 옛 기간인 회사. 매일 밤 다시 받음(재무 API에 없는 보고서는 원문으로)"))
    out.append(row("주석(차입금·우발채무)이 옛 보고서", [(c, v["notes_nm"] or "") for c, v in S.items() if v["notes"] and not v["fin"]], "재무는 최신인데 주석 원문이 이전 보고서 기준인 회사. 매일 밤 다시 받음"))
    out.append(row("상각비(EBITDA) 보류", [(r[0], f"{r[1]} {r[2]} {r[3]}") for r in _all(con, "SELECT corp_code, bsns_year, reprt_code, fs_div FROM da_hold")], "새 값이 크게 달라 사람 확인 전까지 직전 값을 유지하는 칸"))
    q = [(r[0], "") for r in _all(con, """SELECT k.corp_code FROM fin_kpi k WHERE k.op_income IS NOT NULL AND k.da IS NULL AND k.fs_div='OFS' AND k.bsns_year||k.reprt_code =
              (SELECT MAX(bsns_year||reprt_code) FROM fin_kpi y WHERE y.corp_code=k.corp_code AND y.fs_div='OFS' AND y.reprt_code<>'11011')""")]
    out.append(row("최근 분기 상각비 빈칸(별도)", q, "영업이익은 있는데 상각비가 없어 EBITDA가 비는 회사. 매일 10:20 보강", "info"))
    v = one("SELECT v FROM health_kv WHERE k='cf_left'")
    if v is not None:
        out.append({"k": "상각비 현금흐름표 대조 — 남은 보고서", "n": int(float(v)), "note": "주석의 현금흐름 조정 표로 상각비를 다시 확인할 보고서 수. 매일 10:20 이어서 진행", "level": "info", "examples": []})
    n1, n2 = one("SELECT COUNT(*) FROM brief_photo WHERE json IS NOT NULL") or 0, one("SELECT COUNT(*) FROM company") or 0
    out.append({"k": "제품 사진 없는 회사", "n": n2 - n1, "note": f"사진 있음 {n1:,} / 전체 {n2:,}. 수집 거부·접속 불가·금융·지주사는 비워 둠", "level": "info", "examples": []})
    jobs = _all(con, "SELECT job, MAX(finished_at), SUM(CASE WHEN dt=date('now','+9 hours') THEN calls ELSE 0 END) FROM dart_usage GROUP BY job ORDER BY 2 DESC")
    lab = {"daily": "아침 시세·공시(07:00·08:30)", "catchup": "야간 보충(00:10)", "verify": "표본 검증(03:30)", "subst": "대용가(07:30)", "da_backfill": "상각비 보강(10:20)", "news": "뉴스(일·화·목 20:00)", "rawdump": "수시 점검·보강"}
    run = [{"job": lab.get(j, j), "at": (t or "")[:16].replace("T", " "), "calls": c or 0} for j, t, c in jobs if j in lab]
    tot = one("SELECT COALESCE(SUM(calls),0) FROM dart_usage WHERE dt=date('now','+9 hours')") or 0
    return {"rows": out, "jobs": run, "dart_today": tot, "checked": one("SELECT MAX(at) FROM dart_latest")}


def _try(con, sql, a=()):
    try:
        return con.execute(sql, a).fetchone()
    except Exception:  # noqa
        return None


def _all(con, sql):
    try:
        return con.execute(sql).fetchall()
    except Exception:  # noqa
        return []
