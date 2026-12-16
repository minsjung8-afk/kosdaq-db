"""최근 1년 주당 현금배당금(TTM DPS) — 2026-12-16 사용자 '최근 1년간 배당금액을 조사해서 배당률을 적어줄 수 있나? 현 주가 기준으로'

출처: DART 정형 API alotMatter(정기보고서 '배당에 관한 사항'), 보통주 '주당 현금배당금(원)'.
최근 1년(TTM) 계산 — 회사가 가장 최근에 낸 정기보고서(fin_kpi 기준)로:
  ① 최근 보고서가 사업보고서(Y)        → TTM = Y년 연간 DPS(결산+중간·분기 합계)
  ② 최근 보고서가 분기·반기보고서(Y, R) → TTM = (Y−1)년 연간 DPS − (Y−1)년 같은 시점까지 누적 중간·분기 DPS + Y년 누적 중간·분기 DPS
     · (Y−1)년 연간 DPS: (Y−1)년 사업보고서 1콜
     · Y년 누적: (Y, R) 1콜 — 0이면 (Y−1, R)은 부를 필요 없음(분기배당 안 하는 대부분)
배당률은 build_site가 최신 종가로 매일 다시 계산(주가가 바뀌면 배당률도 바뀜). 배당 공시 표의 '현금배당수익률'(공시 시가배당률)은 참고로 같이 둔다.
DART: 회사당 2콜(분기배당사 3콜). 같은 기준 보고서면 다시 부르지 않음.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import connect, dart_get, log, now  # noqa: E402

ORDER = {"11013": 1, "11012": 2, "11014": 3, "11011": 4}
RNAME = {"11013": "1분기보고서", "11012": "반기보고서", "11014": "3분기보고서", "11011": "사업보고서"}


def ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS dividend (corp_code TEXT PRIMARY KEY, basis TEXT, ttm_dps REAL, fy TEXT, fy_dps REAL,
                   ytd_dps REAL, prev_ytd_dps REAL, yld_disc REAL, payout REAL, note TEXT, at TEXT)""")
    cols = [r[1] for r in con.execute("PRAGMA table_info(dividend)")]
    for c in ("detail", "window", "ver"):
        if c not in cols:
            con.execute(f"ALTER TABLE dividend ADD COLUMN {c} TEXT")


def _num(v):
    s = str(v or "").replace(",", "").replace("%", "").strip()
    if s in ("", "-", "−"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _pick(rows, pat):
    """보통주 행의 (당기, 전기, 전전기). 보통주 구분이 없으면 첫 행"""
    cand = [r for r in rows if pat in re.sub(r"\s+", "", r.get("se") or "")]
    r = next((r for r in cand if "보통" in (r.get("stock_knd") or "")), None)
    if r is None:
        r = next((r for r in cand if not (r.get("stock_knd") or "").strip() or (r.get("stock_knd") or "").strip() == "-"), cand[0] if cand else None)
    return [(_num(r.get(k)) if r else None) for k in ("thstrm", "frmtrm", "lwfr")]


def _am(cc, y, r):
    js = dart_get("alotMatter", corp_code=cc, bsns_year=str(y), reprt_code=r)
    return js.get("list") or []


def latest_report(con, cc):
    rows = con.execute("SELECT DISTINCT bsns_year, reprt_code FROM fin_kpi WHERE corp_code=?", (cc,)).fetchall()
    rows = [(int(y), r) for y, r in rows if str(y).isdigit() and r in ORDER]
    return max(rows, key=lambda t: (t[0], ORDER[t[1]])) if rows else None


_PERIOD_END = {"11013": "03-31", "11012": "06-30", "11014": "09-30", "11011": "12-31"}
_DEC_RE = re.compile(r"현금.{0,3}현물\s*배당\s*결정|현금\s*배당\s*결정|분기\s*배당\s*결정|중간\s*배당\s*결정")


def _clean(xml):
    t = re.sub(r"<[^>]+>", " ", xml or "")
    t = re.sub(r"&nbsp;|&#160;", " ", t)
    return re.sub(r"\s+", " ", t)


def parse_decision(xml):
    """현금ㆍ현물배당결정 공시 본문 → {kind, dps(보통주 1주당 현금), rec(배당기준일 YYYY-MM-DD)} | None
    정정공시는 앞에 정정 전·후 표가 오고 뒤에 정정 후 본문 전체가 붙으므로 마지막 값을 쓴다."""
    t = _clean(xml)
    ms = list(re.finditer(r"1\s*주당\s*배당금\s*\(?원\)?\s*보통\s*주식\s*([\d,]+(?:\.\d+)?|-)", t))
    ds = list(re.finditer(r"배당\s*기준일\s*(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})", t))
    if not ms or not ds:
        return None
    m, d = ms[-1], ds[-1]
    ks = re.findall(r"배당\s*구분\s*(결산배당|분기배당|중간배당|기타)", t)
    typ = (re.findall(r"배당\s*종류\s*(현금배당|현물배당|주식배당)", t) or [""])[-1]
    if typ in ("현물배당", "주식배당"):
        return None
    return dict(kind=ks[-1] if ks else None, dps=_num(m.group(1)) or 0.0, rec=f"{d.group(1)}-{int(d.group(2)):02d}-{int(d.group(3)):02d}")


def decisions(cc, bgn, end):
    """[bgn, end] 접수 배당결정 공시(거래소공시) → 기준일별 최신(정정 반영) 1건씩"""
    from business import fetch_document_xml
    out, page = [], 1
    while page <= 5:
        js = dart_get("list", corp_code=cc, bgn_de=bgn.replace("-", ""), end_de=end.replace("-", ""), pblntf_ty="I", page_no=page, page_count=100)
        lst = js.get("list") or []
        out += [r for r in lst if _DEC_RE.search(r.get("report_nm") or "") and "자회사" not in (r.get("report_nm") or "")]   # 자회사 배당(신한은행→신한지주 등) 제외
        if page >= int(js.get("total_page") or 1):
            break
        page += 1
    by = {}
    for r in sorted(out, key=lambda r: r["rcept_no"]):           # 오래된 것 → 최신(정정)이 덮어씀, 귀속 분기는 최초 결의일로
        try:
            p = parse_decision(fetch_document_xml(r["rcept_no"]))
        except Exception:  # noqa
            p = None
        if not p:
            continue
        key = (p["rec"], p["kind"])
        first = by.get(key, {}).get("first_dt") or r.get("rcept_dt")
        p.update(rcept_no=r["rcept_no"], rcept_dt=r.get("rcept_dt"), nm=r.get("report_nm"), first_dt=first)
        p["period"] = period_of(first, p["kind"])
        by[key] = p
    return sorted(by.values(), key=lambda p: p["period"])


def period_of(rcept_dt, kind=None):
    """배당이 귀속되는 분기말.
    · 결산배당: 그 사업연도 말 — 7~12월 결의(기준일 사전 결정, 고려아연 2025-11 결의 → 2025-12-31)는 그해, 1~6월 결의는 전년 12-31
    · 분기·중간배당: 이사회 결의(공시 접수)일 직전 분기말 (2026-11 결의 → 2026-09-30)
    (2024년 배당절차 개선 뒤 기준일이 3월 말 등으로 옮겨 가 기준일로는 귀속 분기를 알 수 없어서) — 12월 결산 기준"""
    d = str(rcept_dt or "")[:8]
    y, md = int(d[:4]), d[4:8]
    if kind == "결산배당":
        return f"{y}-12-31" if md >= "0701" else f"{y - 1}-12-31"
    if md <= "0331":
        return f"{y - 1}-12-31"
    if md <= "0630":
        return f"{y}-03-31"
    if md <= "0930":
        return f"{y}-06-30"
    return f"{y}-09-30"


def one(con, cc, dry=False):
    """2026-12-17 재설계: 정기보고서 '배당에 관한 사항'의 분기 누적값은 회사마다 기준(귀속기 vs 지급기)이 달라 LTM이 틀렸다
    (신세계 2026 3Q '당기' 5,200원 = 2025 결산배당 지급분, 2025 3Q는 '-' → 이중 계산). → 배당결정 공시의 '배당기준일'로 계산.
    LTM = 기준 분기말 E(최근 정기보고서 기간 말)까지 4개 분기(E−1년, E]에 귀속되는 현금배당 결정(귀속 분기 = 결의일 직전 분기말)의 보통주 1주당 배당금 합.
    alotMatter(직전 사업보고서)는 공시 시가배당률·배당성향과 대조용."""
    from datetime import date, timedelta
    lr = latest_report(con, cc)
    if not lr:
        return None
    y, r = lr
    basis = f"{y} {RNAME[r]}"
    E = f"{y}-{_PERIOD_END[r]}"
    S = (date.fromisoformat(E) - timedelta(days=365)).isoformat()   # (S, E]
    bgn = (date.fromisoformat(S) - timedelta(days=150)).isoformat()   # 결산배당 사전 결의(7~12월)·정정 원본까지
    decs = decisions(cc, bgn, date.today().isoformat())
    inwin = [p for p in decs if S < p["period"] <= E]
    ttm = round(sum(p["dps"] for p in inwin), 2)
    fy = y if r == "11011" else y - 1
    rows_fy = _am(cc, fy, "11011")
    fy_dps = (_pick(rows_fy, "주당현금배당금")[0] or 0.0) if rows_fy else None
    yl, po = _pick(rows_fy, "현금배당수익률"), _pick(rows_fy, "현금배당성향")
    fy_decl = round(sum(p["dps"] for p in decs if p["period"][:4] == str(fy)), 2)
    note = None
    if fy_dps is not None and decs and abs(fy_decl - fy_dps) > 0.5 and min(p["period"] for p in decs) <= f"{fy}-03-31":
        note = f"대조: {fy} 사업보고서 연간 {fy_dps:g}원 vs 배당결정 합 {fy_decl:g}원"
    if not decs and fy_dps:
        note = f"배당결정 공시를 못 찾음 — {fy} 사업보고서 연간 {fy_dps:g}원(참고)"
        ttm = None
    detail = " + ".join(f"{p['period'][:7]} {p['kind'] or ''} {p['dps']:g}원(기준일 {p['rec']})" for p in inwin)
    rec = dict(basis=basis, ttm_dps=ttm, fy=str(fy), fy_dps=fy_dps, ytd_dps=None, prev_ytd_dps=None, yld_disc=yl[0], payout=po[0],
               note=note, detail=detail, window=f"{S} 초과 ~ {E}")
    if not dry:
        con.execute("""INSERT OR REPLACE INTO dividend (corp_code, basis, ttm_dps, fy, fy_dps, ytd_dps, prev_ytd_dps, yld_disc, payout, note, at, detail, window)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (cc, rec["basis"], rec["ttm_dps"], rec["fy"], rec["fy_dps"], None, None, rec["yld_disc"], rec["payout"], rec["note"], now(), detail, rec["window"]))
        con.execute("UPDATE dividend SET ver='2' WHERE corp_code=?", (cc,))
    return rec


def run(corp_codes=None, con=None, dry=False, limit=None, budget_calls=None):
    """대상: 상장사(코스피·코스닥·코넥스, 상폐 제외). 기준 보고서가 바뀐 회사만 다시(=분기마다 1회)."""
    import common
    con = con or connect()
    ensure(con)
    if corp_codes:
        tg = [r[0] for r in con.execute(f"SELECT corp_code FROM company WHERE corp_code IN ({','.join('?' * len(corp_codes))})", list(corp_codes))]
    else:
        tg = [r[0] for r in con.execute("""SELECT corp_code FROM company WHERE market IN ('KOSPI','KOSDAQ','KONEX') AND delisted_dt IS NULL
                                           AND stock_code IS NOT NULL ORDER BY CASE market WHEN 'KOSPI' THEN 0 WHEN 'KOSDAQ' THEN 1 ELSE 2 END, corp_name""")]
    have = dict(con.execute("SELECT corp_code, basis FROM dividend WHERE ver='2'"))   # 12-17 재설계 전(ver NULL) 값은 모두 다시
    todo = []
    for cc in tg:
        lr = latest_report(con, cc)
        if not lr:
            continue
        if not corp_codes and have.get(cc) == f"{lr[0]} {RNAME[lr[1]]}":
            continue
        todo.append(cc)
    if limit:
        todo = todo[:limit]
    names = dict(con.execute("SELECT corp_code, corp_name FROM company"))
    print(f"[dividend] 대상 {len(todo)}사 · {'점검만' if dry else '저장'}", flush=True)
    n = 0
    c0 = common.CALLS if hasattr(common, "CALLS") else 0
    for cc in todo:
        if budget_calls and hasattr(common, "CALLS") and common.CALLS - c0 >= budget_calls:
            print(f"[dividend] DART 콜 상한 {budget_calls} 도달 — 나머지는 다음 실행", flush=True)
            break
        try:
            rec = one(con, cc, dry=dry)
        except Exception as e:  # noqa
            if "한도" in str(e):
                print(f"[dividend] DART 한도 — 중단: {e}", flush=True)
                break
            print(f"  {names.get(cc, cc)} 실패: {str(e)[:80]}", flush=True)
            if not dry:
                log(con, cc, "dividend", "fail", e)
            continue
        n += 1
        if rec and (dry or n <= 40 or rec.get("note")):
            print(f"  {names.get(cc, cc)} | {rec['basis']} | LTM {rec['ttm_dps']} = [{rec['detail'] or '없음'}] | {rec['fy']} 사업보고서 연간 {rec['fy_dps']}"
                  f" · 공시 시가배당률 {rec['yld_disc']}{' | ' + rec['note'] if rec.get('note') else ''}", flush=True)
        if n % 200 == 0 and not dry:
            con.commit()
    if not dry:
        con.commit()
    print(f"[dividend] 완료 {n}사", flush=True)
    return n
