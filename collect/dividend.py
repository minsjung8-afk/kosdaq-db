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


def one(con, cc, dry=False):
    lr = latest_report(con, cc)
    if not lr:
        return None
    y, r = lr
    basis = f"{y} {RNAME[r]}"
    if r == "11011":
        rows = _am(cc, y, "11011")
        dps, yl, po = _pick(rows, "주당현금배당금"), _pick(rows, "현금배당수익률"), _pick(rows, "현금배당성향")
        fy = (dps[0] or 0.0) if rows else None
        rec = dict(basis=basis, ttm_dps=fy, fy=str(y), fy_dps=fy, ytd_dps=None, prev_ytd_dps=None, yld_disc=yl[0], payout=po[0],
                   note=None if rows else "배당 표 없음")
    else:
        rows_fy = _am(cc, y - 1, "11011")
        rows_ytd = _am(cc, y, r)
        fy = (_pick(rows_fy, "주당현금배당금")[0] or 0.0) if rows_fy else None
        ytd = (_pick(rows_ytd, "주당현금배당금")[0] or 0.0) if rows_ytd else 0.0
        prev = 0.0
        if ytd > 0:                              # 분기·중간배당사만 전년 같은 시점 누적을 빼 준다
            rows_prev = _am(cc, y - 1, r)
            prev = (_pick(rows_prev, "주당현금배당금")[0] or 0.0) if rows_prev else 0.0
        yl, po = _pick(rows_fy, "현금배당수익률"), _pick(rows_fy, "현금배당성향")
        ttm = None if fy is None else round(fy - prev + ytd, 2)
        note = None
        if fy is None:
            note = f"{y - 1} 사업보고서 배당 표 없음"
        elif ttm is not None and ttm < 0:        # 전년 중간배당이 연간보다 크게 잡히는 등 표 이상 — 값 대신 표시만
            note, ttm = f"계산 음수({fy}−{prev}+{ytd})", None
        rec = dict(basis=basis, ttm_dps=ttm, fy=str(y - 1), fy_dps=fy, ytd_dps=ytd, prev_ytd_dps=prev, yld_disc=yl[0], payout=po[0], note=note)
    if not dry:
        con.execute("""INSERT OR REPLACE INTO dividend (corp_code, basis, ttm_dps, fy, fy_dps, ytd_dps, prev_ytd_dps, yld_disc, payout, note, at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (cc, rec["basis"], rec["ttm_dps"], rec["fy"], rec["fy_dps"], rec["ytd_dps"], rec["prev_ytd_dps"], rec["yld_disc"], rec["payout"], rec["note"], now()))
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
    have = dict(con.execute("SELECT corp_code, basis FROM dividend"))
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
        if rec and (dry or n <= 30 or (rec.get("ytd_dps") or 0) > 0):
            adj = "" if rec["ytd_dps"] is None else f" − 전년동기 {rec['prev_ytd_dps']} + 당해누적 {rec['ytd_dps']}"
            print(f"  {names.get(cc, cc)} | {rec['basis']} | TTM {rec['ttm_dps']} = {rec['fy']} 연간 {rec['fy_dps']}{adj}"
                  f" | 공시 시가배당률 {rec['yld_disc']} · 배당성향 {rec['payout']}{' | ' + rec['note'] if rec.get('note') else ''}", flush=True)
        if n % 200 == 0 and not dry:
            con.commit()
    if not dry:
        con.commit()
    print(f"[dividend] 완료 {n}사", flush=True)
    return n
