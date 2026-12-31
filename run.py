"""실행 진입점.
  python run.py init --limit 5            # 상장사 목록·개황 (샘플 5개, --market KOSPI 등으로 시장 지정)
  python run.py init --market KOSPI KONEX --new-only   # 기존 종목 제외하고 추가
  python run.py fin --new-only            # 재무 미수집 회사만
  python run.py mezz --new-only           # 기발행 메자닌(CB·BW·EB·종류주식) 발행결정 + 미상환 현황
  python run.py fin --years 2023 2024 2025
  python run.py biz --year 2025
  python run.py price --year 2025
  python run.py summarize                 # ANTHROPIC_API_KEY 필요
  python run.py rating                    # 금감원 신용평가서 → 신용등급 이력 (3년)
  python run.py kind                      # KIND IR자료실 링크(선택)
  python run.py hk --period y1            # 한경컨센서스 기업리포트 메타+PDF (DB 내 종목만)
  python run.py analyze --limit 20        # 받은 PDF → 정형 분석 (ANTHROPIC_API_KEY)
  python run.py profile                   # profiles/*.md 출력
  python run.py site                      # site/ 정적 사이트 빌드 → deploy.bat
  python run.py all --limit 5 --year 2025
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "collect"))

from common import connect  # noqa


def corp_pairs(con, limit=None):
    q = "SELECT corp_code, stock_code FROM company ORDER BY corp_name"
    rows = [(r["corp_code"], r["stock_code"]) for r in con.execute(q)]
    return rows[:limit] if limit else rows



def publish(tag):
    import subprocess, time, os
    """사이트 중간 반영: 빌드 → Cloudflare Pages 배포(토큰 없으면 건너뜀). 실패해도 수집은 계속"""
    if not os.environ.get("CLOUDFLARE_API_TOKEN"):
        return
    try:   # 안전장치: 회사 수 1,000 미만(빈·손상 DB)이면 중간 배포하지 않음
        import sqlite3
        n = sqlite3.connect(str(Path(__file__).resolve().with_name("kosdaq.db"))).execute("SELECT COUNT(*) FROM company").fetchone()[0]
        if n < 1000:
            print(f"[chain] 사이트 반영 생략({tag}): 회사 수 {n} — 비정상 DB", flush=True); return
    except Exception as e:  # noqa
        print(f"[chain] 사이트 반영 생략({tag}): DB 확인 실패 {e}", flush=True); return
    t0 = time.time()
    try:                                       # 2026-12-24: 중간 반영 전에도 상각비 급변 점검
        import da_guard
        _c = connect(); da_guard.check(_c); _c.close()
    except Exception as e:  # noqa
        print(f"[da_guard] 점검 실패: {e}", flush=True)
    try:
        subprocess.run([sys.executable, str(Path(__file__).resolve()), "site"], check=True, stdout=subprocess.DEVNULL, timeout=900)
        subprocess.run(["npx", "--yes", "wrangler@3", "pages", "deploy", "site", "--project-name", "kosdaq-db", "--branch", "main",
                        "--commit-dirty=true"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
        print(f"[chain] 사이트 반영 완료({tag}, {int(time.time() - t0)}초)", flush=True)
    except Exception as e:  # noqa
        print(f"[chain] 사이트 반영 실패({tag}): {str(e)[:120]}", flush=True)


def annual_done(con):
    """연간 재무를 이미 받았거나(fin_raw 연간) 빠른 수집을 시도한(ok/empty) 회사 — 금융사처럼 '매출액'이 없는 회사를 매번 다시 받지 않도록"""
    s = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fin_raw WHERE reprt_code='11011'")}
    s |= {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fetch_log WHERE job='fin_fast' AND status IN ('ok','empty')")}
    return s


_RUN_ID = (__import__("os").environ.get("GITHUB_RUN_ID") or "local") + "-" + str(__import__("os").getpid())   # 체인 하위 프로세스마다 별도 행


def _usage_table(con):
    con.execute("CREATE TABLE IF NOT EXISTS dart_usage (dt TEXT, job TEXT, calls INTEGER, finished_at TEXT)")
    cols = {r[1] for r in con.execute("PRAGMA table_info(dart_usage)")}
    if "run_id" not in cols:
        con.execute("ALTER TABLE dart_usage ADD COLUMN run_id TEXT")
        con.commit()


def _kst_today():
    import datetime as _d
    return (_d.datetime.now(_d.timezone.utc) + _d.timedelta(hours=9)).date().isoformat()


def init_usage(con, job):
    """2026-11-30: 시작 시 오늘 누적을 common.BASE에 넣고(자체 상한 8,500 판단용), 100콜마다 중간 기록 콜백 등록 — 강제 종료된 run의 호출도 누적에 잡히게."""
    import common, datetime
    try:
        _usage_table(con)
        today = _kst_today()                     # 2026-12-10: 러너는 UTC라 00:00~09:00 KST 사이에 전날 누적(8,655)을 그대로 읽어 자체 상한에 걸림(12/10 00:00 체인 46사 전부 '한도' 실패) → DART 한도 기준인 KST 날짜로
        common.BASE = con.execute("SELECT COALESCE(SUM(calls),0) FROM dart_usage WHERE dt=? AND COALESCE(run_id,'')<>?", (today, _RUN_ID)).fetchone()[0]
        # 2026-12-09: 야간 보강(catchup·chain·da_backfill)이 8,500을 다 쓰면 아침 daily(시세·수시공시)·subst·verify까지 막히던 문제(12/9 실측) → 일일 필수 작업은 공식 한도 직전 9,800까지 허용. 보강 작업은 종전 8,500 유지
        _env = __import__("os").environ
        if job in ("daily", "newlist", "subst", "verify", "price", "rawdump") and not _env.get("DART_SOFT_CAP") and not _env.get("KOSDAQ_IN_CHAIN"):
            common.SOFT_CAP = 9800
        def flush():                      # 병렬 수집은 워커 스레드에서 호출되므로 스레드 전용 연결을 새로 연다
            import sqlite3
            c2 = sqlite3.connect(common.DB_PATH, timeout=60)
            try:
                c2.execute("DELETE FROM dart_usage WHERE dt=? AND run_id=?", (today, _RUN_ID))
                c2.execute("INSERT INTO dart_usage (dt, job, calls, finished_at, run_id) VALUES (?,?,?,?,?)",
                           (today, job, common.CALLS, datetime.datetime.now().isoformat(timespec="seconds"), _RUN_ID))
                c2.commit()
            finally:
                c2.close()
        common._flush = flush
        print(f"[run] DART 오늘 누적 {common.BASE:,}콜 · 자체 상한 {common.SOFT_CAP:,} · 공식 10,000", flush=True)
    except Exception as e:  # noqa
        print("[run] 사용량 초기화 실패:", e)


def record_usage(con, job):
    import common, datetime
    try:
        _usage_table(con)
        today = _kst_today()
        if common.CALLS:
            con.execute("DELETE FROM dart_usage WHERE dt=? AND run_id=?", (today, _RUN_ID))
            con.execute("INSERT INTO dart_usage (dt, job, calls, finished_at, run_id) VALUES (?,?,?,?,?)",
                        (today, job, common.CALLS, datetime.datetime.now().isoformat(timespec="seconds"), _RUN_ID))
            con.commit()
        tot = con.execute("SELECT COALESCE(SUM(calls),0) FROM dart_usage WHERE dt=?", (today,)).fetchone()[0]
        print(f"[run] DART 호출 이번 {common.CALLS:,}콜 · 오늘 누적 {tot:,}콜 / 10,000 (자체 상한 {common.SOFT_CAP:,})", flush=True)
    except Exception as e:  # noqa
        print("[run] 사용량 기록 실패:", e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("job", choices=["init", "fin", "kpi", "biz", "mezz", "price", "rating", "news", "kind", "hk", "analyze", "summarize", "profile", "site", "all", "delta", "daily", "catchup", "unlisted", "quarters", "subst", "fin_fast", "rating_fix", "da", "chain", "fin_ofs", "fin_yoy", "notes_struct", "newlist", "notes", "invest", "da_notes", "rawdump", "unlisted_add", "audit_fs", "coverage", "review", "rating_valid", "interim_doc", "filer_scan", "fin_ai", "audit_scan", "da_backfill", "da_ai", "da_fix1235", "da_fix1222", "da_fix1224", "da_accept", "da_guard", "periodic_new", "verify", "short_fy", "review_points", "newlist_fill", "ifsr", "dividend"])
    ap.add_argument("--limit", type=int)
    ap.add_argument("--min-equity", type=float, help="unlisted_add 감사보고서: 자본총계 하한(억원) — 2026-11-18 사용자 '3천억 이상부터 asap'")
    ap.add_argument("--year", type=int, default=__import__("datetime").date.today().year)
    ap.add_argument("--years", type=int, nargs="*")
    ap.add_argument("--period", default="m1", help="hk: d7/m1/m6/y1")
    ap.add_argument("--max-pages", type=int)
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--no-interim", action="store_true", help="fin: 분기보고서 생략")
    ap.add_argument("--market", nargs="*", default=["KOSDAQ", "KOSPI", "KONEX"], help="init/price 대상 시장")
    ap.add_argument("--debug", nargs="*", help="mezz: 종목코드 지정 진단·강제 재추출 (예: --debug 178320)")
    ap.add_argument("--start", help="price: 시세 수집 시작일 YYYY-MM-DD (기본 3년 전). 과거 백필 시 예: --start 2016-01-01")
    ap.add_argument("--type", default="기업신용평가", help="unlisted: 금감원 평가대상종류 필터(기본 기업신용평가, \"\"=전수)")
    ap.add_argument("--model", default="haiku55", help="summarize: haiku55(기본, 2026-12-06 sonnet→haiku-5-5: 20배 저렴·품질 동등 이상)/sonnet/haiku(4-5)/opus 또는 모델 ID")
    ap.add_argument("--force", action="store_true", help="summarize: 이미 요약된 회사도 다시 생성")
    ap.add_argument("--codes", nargs="*", help="대상 종목코드 지정 (예: --codes 060310 006840) — 모든 작업 공통")
    ap.add_argument("--budget", type=float, help="da_ai: 이번 실행에서 쓸 수 있는 추가 달러(누적 예산 DA_AI_BUDGET과 별도) · summarize: 실행당 달러 상한(기본 $5, 2026-12-06 사고 후 강제)")
    ap.add_argument("--hop", type=int, default=0, help="chain: 자동 이어하기 횟수(무한 반복 방지, 8회까지)")
    ap.add_argument("--steps", nargs="*", help="chain: 순서대로 실행할 작업 (예: --steps da quarters \"price:--start 2016-01-01\")")
    ap.add_argument("--dry-run", action="store_true", help="audit_fs: 적재 없이 파싱 결과(표별 행수·앞 4행)만 출력")
    ap.add_argument("--years-back", type=int, default=None, help="audit_fs: 감사보고서를 몇 개 연도 거슬러 받을지(보고서 1개 = 당기+전기 2개년, 기본 2 → 3개년 / 4 → 5개년)")
    ap.add_argument("--web", action="store_true", help="audit_fs: OpenDART 대신 dart.fss.or.kr 웹에서 바로 수집(API 장애 시)")
    ap.add_argument("--reset-none", action="store_true", help="mezz 전수점검: '정기보고서 없음' 기록을 모두 지우고 다시 점검(DART list API 장애로 잘못 기록된 경우)")
    ap.add_argument("--stale", action="store_true", help="summarize: 등급 보유사 중 요약이 최신 등급보다 낡았거나 신평서 결합 요약이 아닌 회사만(2026-12-05 ②)")
    ap.add_argument("--new-only", action="store_true", help="init: 기존 종목 생략 / fin·biz·rating·news: 해당 데이터가 없는 회사만")
    a = ap.parse_args()

    if a.job in ("init", "all"):
        import listing
        for m in a.market:
            listing.run(limit=a.limit, market=m, skip_existing=a.new_only)
    con = connect()
    init_usage(con, a.job)
    pairs = corp_pairs(con, a.limit)
    if a.codes:
        want = set(a.codes); pairs = [p for p in corp_pairs(con) if p[1] in want or p[0] in want]   # 종목코드 또는 DART 고유번호(비상장은 U+고유번호)
        print(f"[run] 대상 종목 지정: {len(pairs)}사", flush=True)
    if a.new_only and a.job in ("fin", "biz", "rating", "news"):   # mezz는 모듈 내부에서 처리
        tbl = {"fin": "fin_raw", "biz": "business", "rating": "credit_rating", "news": "news"}.get(a.job)   # fin은 fin_raw 기준(quarters가 fin_kpi에 요약행을 먼저 넣을 수 있음)
        done = {r[0] for r in con.execute(f"SELECT DISTINCT corp_code FROM {tbl}")}
        pairs = [p for p in pairs if p[0] not in done]
        print(f"[{a.job}] --new-only: 미수집 {len(pairs)}사", flush=True)
    ccs = [p[0] for p in pairs]
    years = a.years or [a.year - 2, a.year - 1]        # 연간 2개년 (올해분은 분기로)

    if a.job in ("fin", "all"):
        import financials
        financials.run(ccs, years, interim=not a.no_interim)
    if a.job == "kpi":
        import financials
        print("KPI 재계산:", financials.rebuild_kpi_all(con), "건")
        try:   # 진단(2026-10-25): 비상장 최근 연간 KPI에서 영업CF·자산총계·순이익이 빈 회사와 해당 표의 계정명
            for cc, nm, y, fs, cfo, ta, ni in con.execute("""SELECT k.corp_code, c.corp_name, k.bsns_year, k.fs_div, k.cfo, k.total_assets, k.net_income FROM fin_kpi k JOIN company c USING(corp_code)
                                          WHERE c.market='UNLISTED' AND k.reprt_code='11011' AND k.bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi WHERE corp_code=k.corp_code AND reprt_code='11011')
                                          AND (k.cfo IS NULL OR k.total_assets IS NULL OR k.net_income IS NULL)""").fetchall():
                miss = [n for n, v in (("CF", cfo), ("BS", ta), ("IS", ni)) if v is None]
                for sj in miss:
                    sjs = ("IS", "CIS") if sj == "IS" else (sj,)
                    names = [r[0] for r in con.execute(f"SELECT account_nm FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND sj_div IN ({','.join('?'*len(sjs))}) ORDER BY ord LIMIT 40",
                                                       (cc, y, fs, *sjs)).fetchall()]
                    print(f"[kpi진단] {nm} {y} {fs} {sj} 누락 · 계정 {len(names)}개: {' | '.join(names)[:600]}", flush=True)
        except Exception as e:  # noqa
            print(f"[kpi진단] 오류: {e}", flush=True)
        try:   # 진단(2026-11-23 표본 80사에서 엔젯 연결 순이익 N/A): 상장사 연간 KPI에 매출은 있는데 순이익이 빈 행 — 건수와 그 손익계산서의 '순' 들어간 계정명(매칭 목록 보강용)
            rows = con.execute("""SELECT k.corp_code, c.corp_name, k.bsns_year, k.fs_div FROM fin_kpi k JOIN company c USING(corp_code)
                                  WHERE c.market<>'UNLISTED' AND k.reprt_code='11011' AND k.revenue IS NOT NULL AND k.net_income IS NULL ORDER BY k.bsns_year DESC""").fetchall()
            print(f"[kpi진단] 상장사 연간 순이익 누락(매출 있음) {len(rows)}행", flush=True)
            for cc, nm, y, fs in rows[:25]:
                names = [r[0] for r in con.execute("SELECT account_nm FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND sj_div IN ('IS','CIS') AND account_nm LIKE '%순%' ORDER BY ord LIMIT 12", (cc, y, fs)).fetchall()]
                print(f"[kpi진단]   {nm} {y} {fs}: {' | '.join(names)[:300]}", flush=True)
        except Exception as e:  # noqa
            print(f"[kpi진단] 오류2: {e}", flush=True)
        try:   # 진단: 이자비용은 있는데 총차입금이 비는 연간 행 수와, 그 회사들의 재무상태표 부채 계정명 상위
            miss = con.execute("""SELECT COUNT(*) FROM fin_kpi WHERE reprt_code='11011' AND borrowings IS NULL AND COALESCE(int_exp,0)<>0""").fetchone()[0]
            tot = con.execute("SELECT COUNT(*) FROM fin_kpi WHERE reprt_code='11011'").fetchone()[0]
            print(f"[kpi] 총차입금 미산출(이자비용 있음) 연간 {miss}/{tot}행", flush=True)
            top = con.execute("""SELECT r.account_nm, COUNT(*) n FROM fin_raw r JOIN fin_kpi k ON k.corp_code=r.corp_code AND k.bsns_year=r.bsns_year
                                 AND k.reprt_code=r.reprt_code AND k.fs_div=r.fs_div
                                 WHERE k.reprt_code='11011' AND k.borrowings IS NULL AND COALESCE(k.int_exp,0)<>0 AND r.sj_div='BS'
                                 AND (r.account_nm LIKE '%부채%' OR r.account_nm LIKE '%차입%' OR r.account_nm LIKE '%채무%')
                                 GROUP BY r.account_nm ORDER BY n DESC LIMIT 30""").fetchall()
            print("[kpi] 미산출 회사의 부채 계정명 상위:", ", ".join(f"{a}({n})" for a, n in top), flush=True)
        except Exception as e:  # noqa
            print("[kpi] 진단 실패:", e)
        print("접수번호 보충:", financials.backfill_rcept(con), "건")
    if a.job in ("biz", "all"):
        import business
        business.run(ccs, a.years[-1] if a.years else a.year - 1)   # 최신 사업보고서 = 직전 연도
    if a.job in ("mezz", "all"):
        import mezz
        if a.debug:
            mezz.debug(con, a.debug)
        elif a.type == "전수점검":          # 2026-11-29 사용자 "전환사채 잔액 없는 것도 봐야 된다": 발행결정(3년)도 잔액 행도 없는 회사 전부를 v6 파서(주석 액면 근거 포함)로 훑기 — 등급 보유사 우선, 회사당 DART 2회
            has = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_issue WHERE kind IN ('CB','BW','EB')")} | \
                  {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding")}
            if a.reset_none:                  # 2026-11-29: DART list API 장애 시간대에 '정기보고서 없음'으로 잘못 기록된 회사(GS칼텍스·KB손해보험·DB캐피탈 등) 전부 되돌려 재점검
                n = con.execute("DELETE FROM mezz_checked WHERE report_nm LIKE '정기보고서 없음%'").rowcount; con.commit()
                print(f"[mezz] --reset-none: '정기보고서 없음' 기록 {n}건 삭제 → 재점검", flush=True)
            done = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_checked WHERE report_nm LIKE ? AND NOT (report_nm LIKE '정기보고서 없음%' AND at < datetime('now','-30 days'))", (f"%#v{mezz.PARSER_VER}",))}   # '없음' 기록은 30일 지나면 다시 본다(신규 제출사 반영)
            rated = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM rating_summary")}
            listed = {r[0] for r in con.execute("SELECT corp_code FROM company WHERE COALESCE(market,'') IN ('KOSDAQ','KOSPI','KONEX')")}
            cand = [r[0] for r in con.execute("SELECT corp_code FROM company ORDER BY corp_name")]
            cand = [c for c in cand if c not in has and c not in done]
            cand.sort(key=lambda c: (0 if c in rated else 1, 0 if c in listed else 1))   # 등급 보유 → 상장사 → 비상장(정기보고서 없는 회사가 많아 뒤로; 1차 600사 중 546사가 보고서 없음 2026-11-29)
            print(f"[mezz] 전수점검 대상 {len(cand)}사(등급 보유 {sum(1 for c in cand if c in rated)}사 · 상장 {sum(1 for c in cand if c in listed)}사 우선)", flush=True)
            if a.limit:
                cand = cand[:a.limit]
            mezz.run(set(cand), new_only=True, issues=False)
        elif a.type in ("상환원장", "상환원장1년"):   # 2026-12-30 사용자 '상환이력 로직 재구성': 잔액 기준일 이후 취득·매도·전환·행사 공시 원문을 원장(mezz_ledger)에 채우고 전후 비교 출력. --limit N = 이번에 읽을 원문 수(나머지는 다음 실행에 이어서)
            import mezz_ledger
            mezz_ledger.backfill(con, bgn="1y" if a.type.endswith("1년") else None, limit=a.limit)
            mezz_ledger.compare(con)
        elif a.type == "철회스캔":          # 2026-11-29: 잔액 근거 없는 회사의 주요사항보고서 목록에서 발행결정 철회를 찾아 mezz_event(철회) 기록 후 그 회사들 재파싱
            held = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding WHERE remndr_amt IS NOT NULL")}
            cand = [r[0] for r in con.execute("""SELECT DISTINCT i.corp_code FROM mezz_issue i WHERE i.kind IN ('CB','BW','EB') AND COALESCE(i.pymd, i.bddd, '') >= date('now','-4 years')""")]
            cand = [c for c in cand if c not in held]
            if a.limit:
                cand = cand[:a.limit]
            n = __import__("delta").scan_withdrawals(con, cand)
            if n:
                hit = [r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_event WHERE kind='철회'")]
                con.execute("DELETE FROM mezz_checked WHERE corp_code IN (%s)" % ",".join("?" * len(hit)), hit); con.commit()
                mezz.run(set(hit), new_only=True, issues=False)
        elif a.type == "미확인재파싱":       # 2026-11-27 v6: CB·BW·EB 발행결정은 있는데 미상환 행이 없는 회사만 최신 정기보고서를 다시 읽기(발행결정 API 생략, 회사당 2회)
            held = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding WHERE report_nm NOT LIKE '%※%'")}   # 폴백(※)으로 만든 행은 규칙이 바뀔 수 있으니 다시 평가
            cand = [r[0] for r in con.execute("""SELECT DISTINCT i.corp_code FROM mezz_issue i JOIN company c ON c.corp_code=i.corp_code
                                                 WHERE i.kind IN ('CB','BW','EB') AND COALESCE(i.pymd, i.bddd, '') >= date('now','-4 years')""")]
            cand = [c for c in cand if c not in held]
            if a.limit:
                cand = cand[:a.limit]
            con.execute("DELETE FROM mezz_checked WHERE corp_code IN (%s)" % ",".join("?" * len(cand)), cand) if cand else None
            con.commit()
            print(f"[mezz] 발행결정 있으나 미상환 미확인 {len(cand)}사 재파싱(v6)", flush=True)
            mezz.run(set(cand), new_only=True, issues=False)
        elif a.type == "결정보강":           # 2026-11-30: 미상환 잔액 회차(제N회)에 대응하는 발행결정이 DB에 없는 회사만 발행결정 5년 재수집(회사당 4~5콜) — 3년 수집 범위 밖 발행분
            import re as _re
            have = {(r[0], r[1], str(r[2] or "").strip()) for r in con.execute("SELECT corp_code, kind, tm FROM mezz_issue WHERE kind IN ('CB','BW','EB')")}
            cand = []
            for r in con.execute("""SELECT corp_code, kind, name, SUM(COALESCE(remndr_amt,0)) amt FROM mezz_outstanding
                                    WHERE kind IN ('CB','BW','EB') AND COALESCE(remndr_amt,0) > 0 GROUP BY corp_code, kind, name"""):
                m = _re.search(r"(\d+)\s*회", r["name"] or "")
                tm = m.group(1) if m else None
                if tm and (r["corp_code"], r["kind"], tm) not in have and not any((r["corp_code"], r["kind"], t) in have for t in (tm.lstrip("0"), tm.zfill(2), tm.zfill(3))):
                    cand.append((r["corp_code"], r["amt"]))
            seen = set(); cand = [c for c, _ in sorted(cand, key=lambda x: -x[1]) if not (c in seen or seen.add(c))]   # 잔액 큰 회사부터
            if a.limit:
                cand = cand[:a.limit]
            print(f"[mezz] 결정보강: 잔액 회차에 발행결정 없는 {len(cand)}사 → 발행결정 5년 재수집", flush=True)
            n = 0
            for i, cc in enumerate(cand, 1):
                try:
                    n += mezz.fetch_issue_decisions(con, cc, years=5)
                    mezz.log(con, cc, "mezz_issue", "ok", "결정보강 5y")
                except Exception as e:  # noqa
                    mezz.log(con, cc, "mezz_issue", "fail", e)
                    if "한도" in str(e):
                        print(f"[mezz] 한도 — {i}/{len(cand)}에서 중단", flush=True); break
                if i % 50 == 0:
                    print(f"[mezz] 결정보강 {i}/{len(cand)} · 발행결정 {n}건", flush=True)
            con.commit()
            print(f"[mezz] 결정보강 완료 {len(cand)}사 · 발행결정 {n}건 추가/갱신", flush=True)
        elif a.type == "보유재파싱":         # 2026-10-28: 미상환 메자닌이 있는 회사만 v5 파서(종속회사 발행분 제외)로 다시 읽기
            held = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding")}
            print(f"[mezz] 미상환 보유 {len(held)}사 재파싱", flush=True)
            mezz.run(held, new_only=True)
        else:
            mezz.run(set(ccs) if a.limit else None, new_only=a.new_only)
    if a.job == "fin_fast":                  # 연간 재무 빠른 수집(연간 재무 없는 회사만, 회사당 1~2콜)
        import financials
        have = annual_done(con)
        financials.run_annual_fast([c for c in ccs if c not in have], a.year - 1, con=con)
        print("KPI 재계산(계정 매핑 보강 반영):", financials.rebuild_kpi_all(con), "건", flush=True)
    if a.job == "subst":                     # 대용가(KRX 정보데이터시스템 MDCSTAT04001) 1콜
        import subst
        subst.run(start=a.start, con=con)
    if a.job == "short_fy":                  # 2026-11-27 사용자 지적(대신밸류리츠): 3·6개월 결산 리츠 — 사업보고서별 원문 파싱 → 가상 12개월 사업연도 누적 칸. --codes/--force/--dry-run
        import short_fy
        short_fy.run(ccs if a.codes else None, con=con, force=a.force, dry=a.dry_run)
    if a.job == "quarters":                  # 8분기·LTM 분기 손익(등급사→코스피→코스닥 순, 한도까지)
        import quarters
        quarters.run([p[0] for p in corp_pairs(con)] if not a.codes else ccs, limit=a.limit, con=con)   # --limit = 미수집 회사 중 N사
    if a.job == "unlisted":                  # 비상장 등급사 드라이런(명단 xlsx, DB 변경 없음)
        if a.type == "전체등급":            # 2026-10-25: ICR + 일반사채 + 기업어음 + 전자단기사채 전수(15개월, --limit로 일수 지정)
            import unlisted2
            unlisted2.run(days=a.limit or 456)
        elif a.type in ("상환원장", "상환원장1년"):         # 2026-12-30 메자닌 잔액 미리보기: 공시 원문까지 읽어 전후 비교표만 만들고 DB·사이트는 그대로(이 job은 DB를 올리지 않고 배포도 안 함) → outputs 아티팩트의 unlisted_candidates.xlsx
            import os as _o, common as _cm
            if not _o.environ.get("DART_SOFT_CAP"):
                _cm.SOFT_CAP = 9800                        # 수시 점검(rawdump·verify)과 같은 상한. 이 실행에만 적용, 기본 8,500은 그대로(공식 10,000)
            import mezz_ledger
            mezz_ledger.backfill(con, bgn="1y" if a.type.endswith("1년") else None, limit=a.limit)
            mezz_ledger.compare(con, out_path="unlisted_candidates.xlsx")
            mezz_ledger.dump(con)
            if a.codes:                                    # 배포 전 사이트 전체 빌드 시험 + 표본 회사 완성 JSON(유료 호출·배포 키는 미리 제거)
                for k in ("ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN", "DART_API_KEY"):
                    _o.environ.pop(k, None)
                import build_site
                build_site.build()
                mezz_ledger.sample(build_site.SITE, a.codes)
        elif a.type == "상환원장확인":                     # 2026-12-30: DART 호출 없이(미리보기에서 읽어 둔 원장만 사용) 전후 비교 + 사이트 전체 빌드 시험 + --codes 회사의 완성 JSON을 로그로. DB 저장·배포 없음
            import os as _o, mezz_ledger
            for k in ("ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN", "DART_API_KEY"):   # 유료 호출·배포·DART 호출이 끼어들 수 없게
                _o.environ.pop(k, None)
            mezz_ledger.ensure(con); mezz_ledger.seed(con)
            mezz_ledger.compare(con, out_path="unlisted_candidates.xlsx")
            if a.codes:
                import build_site
                build_site.build()
                mezz_ledger.sample(build_site.SITE, a.codes)
        elif a.type == "밤작업시험":                      # 2026-12-31: 밤 작업(catchup)을 복사본 DB로 끝까지 — DART·유료 AI·배포 키를 빼고, 결과 DB는 저장·배포하지 않음
            import os as _o, subprocess as _sp, json as _j
            _env = {k: v for k, v in _o.environ.items() if k not in ("ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN", "DART_API_KEY")}
            con.commit()
            _me = str(Path(__file__).resolve())
            for _i in (1, 2):                               # 1회차 = 00:10 밤 작업, 2회차 = verify 뒤 이어하기
                _sp.run([sys.executable, "-c", """import sys, runpy, common
def _no(): raise RuntimeError('시험: DART 키 없음')
common.api_key = _no; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')""", _me, "catchup"] + (["--type", "이어하기"] if _i == 2 else []), env=_env, cwd=str(Path(_me).parent), check=False)
                import night
                print(f"[시험] {_i}회차 뒤 못 끝낸 단계: {night.leftover(con, night.now_kst().date().isoformat())}", flush=True)
            import text_fix as _tfx, build_site as _bs
            print("[시험] 처음 수록된 날:", [tuple(r) for r in con.execute("SELECT first_seen, COUNT(*) FROM company_seen GROUP BY 1 ORDER BY 1 DESC LIMIT 4")], flush=True)
            print("[시험] 밤 작업 뒤 다시 고칠 것(0이어야 함):", _tfx.apply_db(con), flush=True)
            _sp.run([sys.executable, _me, "site"], env=_env, check=False, stdout=_sp.DEVNULL)
            _q = _j.loads((Path(_me).parent / "site/data/dq.json").read_text(encoding="utf-8"))
            print("[시험] 점검 화면:", _j.dumps(_q["health"]["rows"][0], ensure_ascii=False), flush=True)
            print("[시험] 업데이트 소식:", _j.dumps(_j.loads((Path(_me).parent / "site/data/updates.json").read_text(encoding="utf-8"))[0]["notes"], ensure_ascii=False), flush=True)
        else:
            import unlisted
            unlisted.run(years=(a.years[0] if a.years else 3), max_pages=a.max_pages, ttype=a.type)
    if a.job == "periodic_new":              # 새 정기보고서 즉시 반영(--limit N: 대기 중 앞 N건, --days N: 목록 N일 다시 훑기)
        import periodic_new
        periodic_new.process(con, limit=a.limit, days=a.days if hasattr(a, "days") else None)
    if a.job == "delta":
        import delta
        delta.run(days=a.limit)
    if a.job in ("daily", "newlist"):         # 신규 상장 탐지: KRX 종목기본정보에 있는데 company에 없는 종목 → 개황 적재 후 미니 파이프라인(당일 사이트 반영)
        import listing
        before = {r[0] for r in con.execute("SELECT corp_code FROM company")}
        for m in a.market:
            try:
                listing.run(market=m, skip_existing=True).close()      # 연결을 바로 닫아 잠금이 남지 않게
            except Exception as e:  # noqa
                print(f"[newlist] {m} 상장목록 갱신 실패: {e}", flush=True)
        pairs = corp_pairs(con, a.limit); ccs = [p[0] for p in pairs]          # 신규분 포함해 다시 계산(아래 시세 요약에도 반영)
        new = [c for c in ccs if c not in before]
        if new:
            names = {r[0]: f"{r[1]}({r[2]}·{r[3]})" for r in con.execute("SELECT corp_code, corp_name, stock_code, market FROM company")}
            print(f"[newlist] 신규 상장 {len(new)}사: " + ", ".join(names.get(c, c) for c in new), flush=True)
            import financials, quarters, business, mezz, fss_rating
            for nm, fn in (("fin", lambda: financials.run_annual_fast(new, a.year - 1, con=con)),      # 직전 연도 사업보고서(없으면 skip 기록)
                           ("fin_ofs", lambda: financials.run_ofs(new, a.year - 1, con=con)),
                           ("quarters", lambda: quarters.run(new, con=con)),                          # 상장 후 첫 분기·반기보고서
                           ("biz", lambda: business.run(new, a.year - 1)),                             # 사업내용·주주·감사의견(사업보고서 없으면 fail 기록)
                           ("newlist_fill", lambda: __import__("newlist_fill").run(new, con=con, year=a.year - 1)),   # 2026-12-14 사용자 '넣어줘': 사업보고서 전 IPO → 감사보고서 재무 2개년 + 투자설명서 사업내용(엔키화이트햇)
                           ("mezz", lambda: mezz.run(set(new), new_only=True)),
                           ("rating", lambda: fss_rating.run(set(new))),
                           ("summarize", lambda: __import__("summarize").run_all(set(new), model="haiku55", force=False))):
                try:
                    print(f"[newlist] {nm} 시작 ({len(new)}사)", flush=True); fn(); con.commit()
                except Exception as e:  # noqa
                    print(f"[newlist] {nm} 오류: {e}", flush=True)
        else:
            print("[newlist] 신규 상장 없음", flush=True)
    if a.job == "unlisted_add":              # 비상장 등급사 추가(사용자 결정 2026-10-25: 1군 일반기업 77사부터): data/unlisted_seed.csv → company(market=UNLISTED, stock_code='U'+고유번호) → 미니 파이프라인
        import csv, listing, financials, quarters, business, mezz, fss_rating
        seed = list(csv.DictReader(open(Path(__file__).resolve().with_name("unlisted_seed.csv"), encoding="utf-8")))
        if a.type in ("전체등급", "리츠", "금융"):   # 2026-10-25 사용자 결정: 1군 기준(비금융·비공공·비SPC) + ICR·회사채·CP 중 하나라도 있는 비상장사 전부 추가 · 2026-11-27 사용자 "등급 있는 금융기관(신탁사 포함)도 전부": --type 금융
            import unlisted2                 # 2026-11-18 사용자 '리츠만 포함시키자(등급 있고 고객)': --type 리츠 = 등급 보유 비상장 리츠(SPC 분류에서 분리)
            allr = unlisted2.run(days=a.limit or 456)
            want = a.type if a.type in ("리츠", "금융") else "일반기업"
            if a.type in ("리츠", "금융"):
                for r in allr:
                    if r["구분"] == want:
                        print(f"[unlisted_add] {want} 후보 {r['회사명']} | {r['대표등급']} | ICR {r['ICR'] or '-'} 사채 {r['회사채'] or '-'} CP {r['CP'] or '-'} | {r['DART고유번호'] or '-'} {r['비고']}", flush=True)
                if a.dry_run:
                    print(f"[unlisted_add] --dry-run: {want} 명단만 출력, DB 변경 없음", flush=True)
                    return
                seed = []                    # 기존 시드(일반기업)는 다시 보지 않음
            extra = [{"corp_code": r["DART고유번호"], "corp_name": r["회사명"], "grade": r["대표등급"]}
                     for r in allr if r["구분"] == want and r["DART고유번호"]]
            known = {r["corp_code"] for r in seed}
            for r in extra:                       # 같은 회사가 표기 2가지로 잡히는 경우(대륜E&S·대륜이엔에스) 1번만
                if r["corp_code"] not in known:
                    known.add(r["corp_code"]); seed.append(r)
            print(f"[unlisted_add] 등급 전수 명단 추가 후보 {len(extra)}사 → 시드 합계 {len(seed)}사", flush=True)
        exf = Path(__file__).resolve().with_name("unlisted_exclude.csv")   # 2026-10-25 사용자 결정: 보증부 등급(은행·계열사 지급보증·연대보증)만 있는 회사는 제외 — 등급이 보증인 신용도라서
        excl = {r["corp_code"] for r in csv.DictReader(open(exf, encoding="utf-8"))} if exf.exists() else set()
        if excl:
            seed = [r for r in seed if r["corp_code"] not in excl]
            print(f"[unlisted_add] 제외 명단 {len(excl)}사 적용(보증부 등급만 보유 등)", flush=True)
        if a.type == "수동" and a.codes:      # 2026-10-26 사이트 '회사 추가'(관리자 비밀번호) — 시드에 없는 회사도 고유번호만으로 등록
            from common import dart_get
            known = {r["corp_code"] for r in seed}
            for cc in a.codes:
                if cc in known or cc in excl:
                    continue
                try:
                    nm = (dart_get("company", corp_code=cc).get("corp_name") or "").strip()
                except Exception as e:  # noqa
                    nm = ""; print(f"[unlisted_add] {cc} 개황 조회 실패: {e}", flush=True)
                seed.append({"corp_code": cc, "corp_name": nm or cc, "grade": ""})
            con.execute("CREATE TABLE IF NOT EXISTS manual_company (corp_code TEXT PRIMARY KEY, added_at TEXT)")
            con.executemany("INSERT OR IGNORE INTO manual_company VALUES (?, datetime('now','localtime'))", [(c,) for c in a.codes])
            con.commit()
        if a.type == "감사보고서":            # 2026-10-29 사용자 요청: 감사보고서만 내는 비상장 자본총계 500억↑(일반기업+여전사) — audit_scan으로 선별된 명단에서 큰 순 --limit개
            import audit_filers
            el = audit_filers.eligible(con)
            if a.min_equity:
                el = [r for r in el if (r[3] or 0) >= a.min_equity * 1e8]
            rows = el[:a.limit or 60]
            seed = [{"corp_code": r[0], "corp_name": r[1], "grade": ""} for r in rows]
            if a.min_equity:
                print(f"[unlisted_add] 자본총계 {a.min_equity:,.0f}억↑ 남은 대상 {len(el)}사 · 이번 {len(rows)}사", flush=True)
            print(f"[unlisted_add] 감사보고서 제출 비상장(자본총계 500억↑) 이번 {len(seed)}사 / 대상 누적 {len(audit_filers.eligible(con))}사", flush=True)
        if a.type in ("사업보고서", "사업보고서시범"):   # 2026-10-28 사용자 결정: 사업보고서 제출 비상장 자본총계 500억↑ — 일반기업 + 금융 중 여전사만, 시범 10곳 확인 후 큰 회사부터 --limit개씩
            import annual_filers
            annual_filers.preview(con)
            if a.dry_run:
                print("[unlisted_add] --dry-run: 명단만 출력, DB 변경 없음", flush=True)
                return
            rows = annual_filers.pilot(con) if a.type == "사업보고서시범" else annual_filers.eligible(con)[:a.limit or 60]
            seed = [{"corp_code": r[0], "corp_name": r[1], "grade": ""} for r in rows]
            print(f"[unlisted_add] 사업보고서 제출 비상장({a.type}, 자본총계 500억↑, 일반기업+여전사) 이번 {len(seed)}사", flush=True)
        if a.codes:
            seed = [r for r in seed if r["corp_code"] in set(a.codes)]
        if a.debug:                          # --debug <고유번호…>: 잘못 등록된 비상장사 제거(시드 고유번호 오류 정정용, UNLISTED만) 후 시드대로 재등록
            for cc in a.debug:
                if not con.execute("SELECT 1 FROM company WHERE corp_code=? AND market='UNLISTED'", (cc,)).fetchone():
                    print(f"[unlisted_add] {cc}: 비상장 등록 없음 — 건너뜀", flush=True); continue
                n = 0
                for (tbl,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                    cols = {r[1] for r in con.execute(f"PRAGMA table_info({tbl})")}
                    if "corp_code" in cols:
                        n += con.execute(f"DELETE FROM {tbl} WHERE corp_code=?", (cc,)).rowcount
                print(f"[unlisted_add] {cc} 제거: {n}행", flush=True)
            con.commit()
        have = {r[0] for r in con.execute("SELECT corp_code FROM company")}
        new = []
        for r in seed:
            cc = r["corp_code"].strip()
            if cc in have:
                continue
            nm = r["corp_name"].replace("(주)", "").replace("주식회사", "").strip()
            try:
                listing.upsert_company(con, cc, "U" + cc, {"corp_name": nm, "market": "UNLISTED"})
                new.append(cc)
            except Exception as e:  # noqa
                print(f"[unlisted_add] {nm}({cc}) 개황 실패: {e}", flush=True)
        print(f"[unlisted_add] 신규 {len(new)}사 / 시드 {len(seed)}사 (이미 있음 {len(seed)-len(new)})", flush=True)
        if new:
            AUD = a.type == "감사보고서"         # 감사보고서만 내는 회사: 정기보고서 API(재무·분기·사업보고서·주석)는 헛조회라 건너뜀 → 신용등급 + 감사보고서 파서 + 요약만
            for nm, fn in ((("rating", lambda: fss_rating.run(set(new))),) if AUD else (("fin", lambda: financials.run_annual_fast(new, a.year - 1, con=con)),      # 사업보고서 제출사는 API로 바로(감사보고서만 내는 회사는 skip 기록 → 2차 파서 대상)
                           ("fin_prev", lambda: financials.run_annual_fast(new, a.year - 2, con=con)),
                           ("fin_ofs", lambda: financials.run_ofs(new, a.year - 1, con=con)),
                           ("quarters", lambda: quarters.run(new, con=con)),
                           ("biz", lambda: business.run(new, a.year - 1)),
                           ("mezz", lambda: mezz.run(set(new), new_only=True)),
                           ("rating", lambda: fss_rating.run(set(new))),
                           ("notes", lambda: business.run_notes(con, new)),
                           ("da_notes", lambda: __import__("notes_v2").run(set(new), con=con)),
                           ("summarize", lambda: __import__("summarize").run_all(set(new), model="haiku55", force=False)))):
                try:
                    print(f"[unlisted_add] {nm} 시작 ({len(new)}사)", flush=True); fn(); con.commit()
                except Exception as e:  # noqa
                    print(f"[unlisted_add] {nm} 오류: {e}", flush=True)
            miss = [c for c in new if not con.execute("SELECT 1 FROM fin_kpi WHERE corp_code=? AND reprt_code='11011' LIMIT 1", (c,)).fetchone()]
            names = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
            print(f"[unlisted_add] 사업보고서 재무 미확보 {len(miss)}사 → 감사보고서 파서(audit_fs): " + ", ".join(names.get(c, c) for c in miss), flush=True)
            if miss:
                try:
                    __import__("audit_fs").run(miss, year=a.year - 1, con=con, years_back=a.years_back or (4 if a.type == "수동" else 2))   # 수동 추가는 5개년(연도별 손익 추이용, 2026-10-26)
                except Exception as e:  # noqa
                    print(f"[unlisted_add] audit_fs 오류: {e}", flush=True)
            try:                              # XBRL 재무가 없는 사업보고서 제출사(당근마켓 등): 분기·반기보고서 본문 → 최근 분기 + 전년 동기(상장사와 같은 양식, 2026-10-26)
                if not AUD:
                    __import__("interim_doc").run(new, con=con)
            except Exception as e:  # noqa
                print(f"[unlisted_add] interim_doc 오류: {e}", flush=True)
            try:                              # 정기보고서 제출사는 최근 분기·반기 검토의견도(감사보고서만 내는 회사는 해당 없음)
                import business
                if not AUD:
                    business.run_review(con, new)
            except Exception as e:  # noqa
                print(f"[unlisted_add] 검토의견 오류: {e}", flush=True)
            if a.type in ("수동", "감사보고서"):   # 감사보고서만 있는 회사의 사업내용 요약(회사의 개요 + 재무 요약, Haiku)
                try:
                    __import__("summarize").run_unlisted(set(new), model="haiku55")
                except Exception as e:  # noqa
                    print(f"[unlisted_add] 요약 오류: {e}", flush=True)
    if a.job == "fin_ai":                    # 재무 특이사항 AI 보강(Haiku, 예산 FIN_AI_BUDGET 기본 60달러) — 2026-10-28
        import fin_ai
        if a.type == "상위":                 # 2026-10-30: 상위 N사(등급보유→비상장→자산순)를 --model(sonnet)로, 예산 70달러
            fin_ai.run(None, limit=a.limit or 400, force=True, tier=a.limit or 400, model=a.model, budget=150)   # 2026-10-30 16:59 사용자 "예산 올려줄게": 150달러
        else:
            fin_ai.run(set(a.codes) if a.codes else None, limit=a.limit, force=a.force)
    if a.job == "audit_scan":                # 감사보고서만 내는 비상장사 명단 → 자본총계 선별(남는 DART 한도로 매일 이어감, DB의 audit_candidate 표만 변경, 2026-10-29)
        __import__("audit_filers").run(limit=a.limit)
    if a.job == "filer_scan":                # 사업보고서 제출 비상장사 전수 명단(드라이런, DB 변경 없음 → unlisted_candidates.csv 아티팩트, 2026-10-28)
        __import__("annual_filers").run(limit=a.limit)
    if a.job == "interim_doc":               # 분기·반기보고서 본문 재무제표 → fin_raw (XBRL 없는 사업보고서 제출 비상장사, 2026-10-26)
        __import__("interim_doc").run([p[0] for p in pairs] if a.codes else None, con=con, dry=a.dry_run)
    if a.job == "review":                    # 최근 분기·반기 검토의견(상장사, 1콜/사) — --codes 지정 시 그 회사만, 기본은 미조회 상장사 전부
        import business
        business.run_review(con, [p[0] for p in pairs] if a.codes else None, verbose=bool(a.codes))
    if a.job == "coverage":                  # 항목별 수록 현황·실패 사유 진단(2026-10-25 사용자 요청: 메자닌·차입금·사업내용 등 미진한 부분 팔로업) — DART 호출 없음
        def has(sql):
            try:
                return {r[0] for r in con.execute(sql)}
            except Exception as e:  # noqa
                print(f"[coverage] 쿼리 오류: {e}", flush=True); return set()
        live = con.execute("SELECT corp_code, market FROM company WHERE delisted_dt IS NULL").fetchall()
        checks = {
            "사업내용 요약": has("SELECT corp_code FROM business WHERE summary_json IS NOT NULL"),
            "사업보고서 원문": has("SELECT corp_code FROM business WHERE full_text IS NOT NULL OR full_z IS NOT NULL"),
            "연간 재무": has("SELECT corp_code FROM fin_kpi WHERE reprt_code='11011'"),
            "총차입금(최근연간)": has("""SELECT k.corp_code FROM fin_kpi k WHERE k.reprt_code='11011' AND k.borrowings IS NOT NULL
                                     AND k.bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi WHERE corp_code=k.corp_code AND reprt_code='11011')"""),
            "영업CF(최근연간)": has("""SELECT k.corp_code FROM fin_kpi k WHERE k.reprt_code='11011' AND k.cfo IS NOT NULL
                                     AND k.bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi WHERE corp_code=k.corp_code AND reprt_code='11011')"""),
            "메자닌 점검": has("SELECT corp_code FROM mezz_checked"),
            "주석 원문": has("SELECT corp_code FROM notes_latest"),
            "차입금 구조화": has("SELECT corp_code FROM notes_struct"),
            "감사의견": has("SELECT corp_code FROM audit_opinion"),
        }
        mk = {}
        for cc, m in live:
            mk.setdefault(m, []).append(cc)
        for m, ccs in sorted(mk.items()):
            line = " · ".join(f"{k} {sum(1 for c in ccs if c in v)}/{len(ccs)}" for k, v in checks.items())
            print(f"[coverage] {m}: {line}", flush=True)
        for k in ("사업내용 요약", "총차입금(최근연간)", "메자닌 점검", "차입금 구조화"):
            miss = [cc for cc, m in live if m != "UNLISTED" and cc not in checks[k]]
            nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
            print(f"[coverage] 상장 {k} 누락 {len(miss)}사 예: {', '.join(nm.get(c, c) for c in miss[:25])}", flush=True)
        for job, n in con.execute("SELECT job, COUNT(*) FROM fetch_log WHERE status='fail' GROUP BY job ORDER BY 2 DESC").fetchall():
            top = con.execute("""SELECT substr(COALESCE(msg,''),1,70) m, COUNT(*) n FROM fetch_log WHERE status='fail' AND job=?
                                 GROUP BY m ORDER BY n DESC LIMIT 4""", (job,)).fetchall()
            print(f"[coverage] 실패 {job} {n}건: " + " / ".join(f"{r[0]}({r[1]})" for r in top), flush=True)
    if a.job == "audit_fs":                  # 감사보고서(pblntf_ty F) 본문 표 → fin_raw/KPI. 기본: 비상장 중 연간 KPI 없는 회사. --codes로 지정, --dry-run으로 점검만
        import audit_fs
        mk = a.market[0] if (isinstance(a.market, list) and len(a.market) == 1) else "UNLISTED"   # --market KONEX 처럼 하나만 지정했을 때만(기본값은 3개 시장 목록)
        audit_fs.run([p[0] for p in pairs] if a.codes else None, year=a.year - 1, con=con, dry=a.dry_run, new_only=("all" if a.type == "전체재파싱" else "recheck" if a.force else not a.codes), source="web" if a.web else "api", market=mk, years_back=a.years_back or 2)   # --force: 빈 KPI(CF·순이익) 회사 재파싱
    if a.job == "daily":                     # 평일 아침: 시세 + 수시공시 델타(전환청구·리픽싱·5%보고·주요이벤트)
        import prices, delta, subst
        prices.run(pairs, a.year, markets=a.market)
        try:
            subst.run(con=con)                   # 대용가(KRX, 전종목 1콜) → price_summary.subst_price
        except Exception as e:  # noqa
            print("[daily] 대용가 실패:", e)
        try:
            delta.run()
        except Exception as e:  # noqa
            print("[daily] delta 실패:", e)
        try:                                       # 2026-12-21 사용자 '대동 회생인데 최근 뉴스가 12/10': 주요 공시가 난 회사는 정기 뉴스 주기를 기다리지 않고 아침에 바로
            import news
            news.run_priority(days=2, limit=80)
        except Exception as e:  # noqa
            print("[daily] 공시 회사 뉴스 실패:", e)
        try:                                       # 2026-11-13 사용자 '3Q 분기보고서 공시되고 있다': 새 정기보고서는 마감일을 기다리지 않고 바로 반영
            import periodic_new
            periodic_new.process(con, light=True)   # 아침: 재무·KPI만(주석·상각비는 야간)
        except Exception as e:  # noqa
            print("[daily] 새 정기보고서 반영 실패:", e)
        try:                                       # 2026-10-24: 신용평가서 공시 당일 반영(금감원 최근 3일 목록, DART 호출 없음)
            import fss_rating
            fss_rating.run_delta(con=con, days=5)     # 11-13: 월요일 아침이 실패해도 화요일에 금요일분까지 잡도록 3→5일
        except Exception as e:  # noqa
            print("[daily] 신용평가 델타 실패:", e)
    if a.job == "catchup":                   # 야간: 미수집분을 mezz → biz → fin → kpi 순으로, DART 한도 도달 시 중단(다음날 이어서)
        import common, mezz, business, financials, quarters
        done = lambda tbl: {r[0] for r in con.execute(f"SELECT DISTINCT corp_code FROM {tbl}")}
        done_annual = annual_done
        def done_notes(con):
            try:
                return {r[0] for r in con.execute("SELECT corp_code FROM notes_latest")}
            except Exception:  # noqa
                return set()
        def _rotate(lst, n):                       # 2026-12-06: 완료 표시가 없는 단계의 일일 상한 — 날짜 기준으로 시작 위치를 돌려 매일 다른 n건
            if len(lst) <= n:
                return lst
            import datetime as _dt
            off = (_dt.date.today().toordinal() * n) % len(lst)
            return (lst[off:] + lst[:off])[:n]
        def done_invest_latest(con):               # 이미 분기보고서(11012/11013/11014) 기준으로 받은 회사
            try:
                return {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM other_invest WHERE reprt_code IN ('11012','11013','11014')")}
            except Exception:  # noqa
                return set()
        def audit_only(con, _c={}):
            if "v" not in _c:              # 재무가 감사보고서 파서로만 들어온 비상장사(사업보고서 미제출)
                try:
                    _c["v"] = {r[0] for r in con.execute("""SELECT DISTINCT r.corp_code FROM fin_raw r JOIN company c ON c.corp_code=r.corp_code
                               WHERE c.market='UNLISTED' AND r.account_id='-표준계정코드 미사용-'
                               AND r.corp_code NOT IN (SELECT corp_code FROM fin_raw WHERE account_id<>'-표준계정코드 미사용-')""")}
                except Exception:  # noqa
                    _c["v"] = set()
            return _c["v"]
        def _audit_add(n=250, min_eq=500):   # 2026-11-20 사용자 '일단 700억으로' → 2026-11-23 '500억 이상까지 확대'(700억↑ 850사 파싱 99.7% 확인 후). 2026-11-22 n=300→250: 11-21 catchup 173분/180분 상한 근접(상한은 240분으로)
            """2026-11-18 사용자 '3천억 이상부터 asap' → 11-19 '3,000억 다 수집하면 1,500억 이상 추가' → 11-20 '1,000억↑로 확장' → 11-20 밤 '1,000억 다 되면 500억↑도 추가' → '일단 700억':
            감사보고서만 내는 비상장 자본총계 700억↑ 큰 순으로 매일 밤 n사씩(audit_filers.eligible이 자본총계 내림차순이라 1,000억↑ 잔여 348사가 먼저 끝나고 500억대로 이어진다).
            비용: 1사당 DART 약 6.7콜·15초 → 300사 ≈ 2,000콜·75분(2026-11-20 250사 실측 1,671콜·85분). 500~1,000억 약 2,300사 → 8일 안팎"""
            import subprocess
            con.commit()
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "unlisted_add", "--type", "감사보고서", "--limit", str(n), "--min-equity", str(min_eq)],
                           env={**_os.environ, "KOSDAQ_IN_CHAIN": "1"}, check=False)
        import os as _os
        import night
        _P = {}                               # 단계 목록이 다 만들어진 뒤 night.Plan이 들어감(단계 함수는 실행될 때 읽음)
        def _budget(want_sec, floor_min=10):   # 2026-12-31: 남은 시간에서 뒤 단계 몫을 떼고 배정(collect/night.py)
            return _P["v"].budget(want_sec)
        def _audit_add_guarded():   # 2026-12-31: 80분이 안 남으면 통째로 건너뛰던 것 → 남은 시간만큼 곳수를 줄여서 매일 조금이라도(실측 250사 50분·71분, 1사 18초로 잡음)
            n = min(250, _budget(4500) // 18)
            if n < 40:
                raise night.Later(f"{n}사분 시간뿐")
            _audit_add(n=n)
            common.BASE = con.execute("SELECT COALESCE(SUM(calls),0) FROM dart_usage WHERE dt=? AND COALESCE(run_id,'')<>?", (_kst_today(), _RUN_ID)).fetchone()[0]   # 하위 프로세스가 쓴 DART 호출도 한도 계산에
        # 2026-11-23 순서 변경(사용자 승인): 상장사 일일 핵심(mezz·biz·summarize·rating·fin·quarters·notes·invest) 먼저 → 재개 가능한 비상장 추가(audit_add)·과거 보강(da_*)은 남는 시간에.
        #   11-22 밤 실측: periodic 4분 → audit_add 90분 → da_backfill 70분 → … mezz 32분+에서 200분 상한 강제 종료, 뒤 단계 전부 미실행.
        # 2026-11-24(사용자 승인): 정기보고서(XBRL)를 내지 않는 감사보고서-only 비상장사(약 2,900사)를 mezz·fin·quarters·notes·invest 대상에서 제외.
        #   11-23 밤 실측: quarters가 4,007건(회사×연결/별도)을 건당 ~7콜로 전수 재조회(대부분 분기보고서가 없는 비상장) → 46분+에서 200분 상한 강제 종료, 비상장 추가·과거 보강 미실행.
        #   상장사 + 사업보고서 제출 비상장(filer_candidate)만 XBRL 단계 대상. 감사보고서-only 회사는 audit_add/audit_fs 경로가 담당.
        _xb_ok = {r[0] for r in con.execute("SELECT corp_code FROM company WHERE stock_code IS NOT NULL AND stock_code<>''")}
        try: _xb_ok |= {r[0] for r in con.execute("SELECT corp_code FROM filer_candidate")}
        except Exception: pass   # noqa
        try:                                  # 2026-11-27: 3·6개월 결산 리츠는 short_fy가 적재(fin·quarters가 3개월치를 '연간'으로 덮어쓰던 문제)
            import short_fy as _sfy
            _short = _sfy.short_codes(con)
        except Exception:  # noqa
            _short = set()
        xcs = [c for c in ccs if c in _xb_ok and c not in _short]
        print(f"[catchup] XBRL 단계 대상 {len(xcs)}사 / 전체 {len(ccs)}사 (감사보고서-only 비상장 {len(ccs) - len(xcs)}사 제외)", flush=True)
        steps = [("periodic", lambda: __import__("periodic_new").process(con)),
                 ("periodic_gap", lambda: __import__("periodic_new").gaps(con, daily=True)),   # 2026-12-30 포스코인터내셔널 3Q 미반영: 매일 밤 DART 정기보고서 목록과 우리 재무·주석을 거꾸로 대조(목록 약 45콜)
                 ("mezz", lambda: mezz.run(xcs, new_only=True, budget_sec=_budget(50 * 60))),   # 2026-11-30: 50분 예산 — v6 승격 후 사흘 연속 mezz에서 200분 소진·뒤 단계 미실행
                 ("mezz_ledger", lambda: __import__("mezz_ledger").daily(con)),   # 2026-12-30 메자닌 원장: 못 읽었거나 빠진 취득·전환·매도 공시 재시도(목록 약 20콜)
                 ("biz", lambda: business.run((lambda _d, _a: [c for c in ccs if c not in _d and c not in _a])(done("business"), audit_only(con)), a.year - 1)),   # 감사보고서만 내는 비상장사는 사업보고서가 없어 매일 헛조회 → 제외(2026-10-25)
                 ("summarize", lambda: (__import__("summarize").run_all(None, model="haiku55", force=False),
                                        __import__("summarize").run_unlisted(None, model="haiku55", force=False))),   # 2026-12-06 haiku-5-5로 고정(4-5 대비 1/10 비용, 2,924사 재생성 검증). 새로 받은 사업보고서만 요약 + 사업보고서 없는 비상장사(감사보고서·신평서 기반)
                 ("sum_fix1226", lambda: __import__("summarize").fix_1226(con)),   # 2026-12-26 1회성: 재무값이 정정된 비상장사 요약 재생성(Haiku, 상한 $5)
                 ("audit_fix", lambda: [business.fetch_audit_opinion(con, c, str(a.year - 1)) for c in (done("business") - done("audit_opinion"))]),   # 복구로 비워진 감사의견 보강(1콜/사)
                 ("review", lambda: business.run_review(con)),   # 최근 분기·반기 검토의견(미조회분만, 2026-10-26)
                 ("rating_delta", lambda: __import__("fss_rating").run_delta(con=con, days=7)),   # 2026-11-13 사용자 '등급도 잘 모니터링': 주말·아침 실패에도 빠지지 않게 야간(매일)에도 최근 7일 금감원 목록 재확인(DART 호출 없음)
                 ("rating_resume", lambda: __import__("fss_rating").run(resume=True, budget_min=25, only_if_running=True, con=con)),
                 ("rating_guar", lambda: __import__("rating_guar").scan(con)),   # 2026-11-18 사용자(NICE인프라): 새 CP·전단채 평가서 본문의 보증 표기 확인(금감원 PDF, 새 평가서만 — DART 0)   # 2026-11-15: 1·15일 전수 조회가 150분에 다 못 끝나면 남은 회사를 매일 밤 25분씩 이어서(금감원만, DART 0)
                 ("rating_valid", lambda: __import__("rating_valid").run(con=con)),   # 새 신용평가서의 등급 유효기간(미조회분만, 2026-10-26)
                 ("fin", lambda: financials.run_annual_fast((lambda _d: [c for c in xcs if c not in _d])(done_annual(con)), a.year - 1, con=con)),   # 2026-12-03: done_annual(con)이 리스트 내포 안에서 회사 수(6,189)만큼 재실행돼 fin_raw DISTINCT 조회로 80분 소모·200분에 137 kill → 1회만 평가   # 연간 재무가 아예 없는 회사만(코스피·코넥스 신규) — 분기·누적 보정은 quarters가 담당
                 ("fin_ofs", lambda: financials.run_ofs(xcs, a.year - 1, con=con)),
                 ("fin_yoy", lambda: financials.run_yoy(xcs, con=con)),       # 전년동기 BS 보강   # 별도 재무 보강(연결만 있는 회사)
                 ("quarters", lambda: quarters.run(xcs, con=con)),
                 ("short_fy", lambda: __import__("short_fy").run(None, con=con)),              # 3·6개월 결산 리츠: 새 정기보고서만 파싱해 누적 칸 갱신
                 ("kpi", lambda: print("KPI 재계산:", financials.rebuild_kpi_all(con), "건")),                       # 8분기·LTM용 분기 손익(주요계정 1콜/보고서), 한도까지
                 ("notes", lambda: business.run_notes(con, (lambda _d: [c for c in xcs if c not in _d])(done_notes(con)), limit=400)),   # 2026-12-05 실측: 3분기 보고서 뒤 2,946사가 대상이 돼 800사/53분에서 200분 상한 → da_backfill·da_direct·da_ai 미실행. 밤 400사(약 25분)씩 나눠 뒤 단계에 시간을 남김   # 주석(차입금·우발채무·특수관계자) — 최신 정기보고서(분기 우선) 원문만, 회사당 2콜, 한도까지
                 ("review_points", lambda: (__import__("review_points").run(None, model="haiku55", budget=2, con=con, rated=True),
                                            __import__("review_points").run(None, model="haiku55", budget=3, con=con, markets={"KOSPI", "KOSDAQ", "KONEX"}),
                                            __import__("review_points").verify(con))),   # 등급사 → 상장사(비등급 포함) 새 보고서·미생성분 생성 후 저장분 전체에 수치 대조·만기 칩 규칙 재적용(AI 0). 2026-12-09 사용자 '알아서'
   # 2026-12-09 사용자 '알아서': 등급 보유사 중 새 정기보고서(notes_latest 갱신)·미생성분만 심사 포인트 재생성(하루 수 사, ≈$0.05) — notes 단계 뒤
                 ("newlist_fill", lambda: __import__("newlist_fill").run(None, con=con, year=a.year - 1, limit=20)),
                 ("ifsr", lambda: __import__("ifsr").run(None, con=con)),   # 2026-12-16 보험사 본등급(평가서 기재 IFSR) — 새 신종·후순위 평가서만, PDF 몇 건   # 2026-12-14 사용자 '넣어줘': 상장 400일 이내 · 연간재무 또는 사업내용 없는 상장사 ≤20사/밤 — 감사보고서 재무·투자설명서 사업내용(DART ≤10콜/사)
                 ("dividend", lambda: __import__("dividend").run(None, con=con, budget_calls=2500)),   # 2026-12-16 배당률: 기준 보고서 바뀐 상장사만(첫 회는 이틀에 나눠) — 밤당 DART ≤2,500콜
                 ("invest", lambda: business.refresh_other_investments(con, _rotate((lambda _d: [c for c in xcs if c not in _d])(done_invest_latest(con)), 500), a.year - 1)),   # 타법인 출자 — 최신 분기보고서 기준으로 갱신. 2026-12-06: 출자 없는 회사는 완료 표시가 안 돼 매일 3,292사 전부 재시도(1,200사/47분)→200분 상한에 걸려 da_backfill 이하가 영영 안 돎 → 하루 500사, 날짜로 구간 회전
                 ("audit_add", lambda: _audit_add_guarded()),   # 2026-11-13: 새 정기보고서 처리(periodic)보다 뒤, 과거 보강(da_backfill)보다 앞 — 한도를 백필이 다 쓰기 전에. 2026-11-23: 일일 핵심 단계 뒤로
                 ("da_fix1235", lambda: __import__("notes_v2").fix_1235(con)),   # 2026-12-21 사용자 '1235 먼저': 상각비 오독(판관비 표·연결감사보고서 주석 구분·양쪽 복사) 기존 저장분 정리 — 1회, DART 0. 지운 칸은 바로 뒤 da_backfill·da_direct가 다시 채움
                 ("da_fix1222", lambda: __import__("notes_v2").fix_1222(con)),   # 2026-12-22 사용자 '문제 계속 찾아': 연결감사보고서 주석값이 별도 칸에 든 기존 행 → 연결로 이동(1회, DART 0)
                 ("da_fix1224", lambda: __import__("notes_v2").fix_1224(con)),   # 2026-12-23 상각비 소계 이중합산·사용권 누락 정리(1회, DART 0)
                 ("da_backfill", lambda: __import__("notes_v2").backfill(con, limit=4500, budget_sec=_budget(90 * 60))),   # 2026-10-29 사용자 지시 "EBITDA가 급선무": 지난 연도·분기 상각비 공백 보강을 야간 수집의 맨 앞에(한도 약 9,000콜) — 공백이 다 찰 때까지 다른 보강 단계보다 우선
                 ("da_direct", lambda: __import__("notes_v2").direct_backfill(con, years=4, limit=2000, budget_sec=_budget(50 * 60))),   # 2026-11-04 사용자 '알아서': 과거 보고서 주석의 성격별/현금흐름 조정 표로 상각비 보정(XBRL 일부 항목 누락·분기 3개월 열 오독) — 하루 2,000건씩, 약 2주
                 ("da_ai", lambda: __import__("da_ai").run(con, limit=1500)),   # 규칙으로 못 집은 상각비를 Haiku로(하루 1,500건·예산 40달러, 2026-10-30 사용자 "예산 올려줄게")
                 ("hk", lambda: __import__("hankyung").run(period="d7", pdf=False)),   # 한경컨센서스 최근 7일 리포트 목록(메타만, PDF 미저장) — 2026-10-28
                 ("hybrid_out", lambda: __import__("hybrid_out").run(con, year0=a.year - 2, budget_sec=_budget(15 * 60))),   # 2026-11-19: 새 정기보고서의 「신종자본증권 미상환 잔액」 표(보고서당 2콜, 15분 한도). 2026-11-20 사용자: mezz 앞으로 — 뒤에 두면 시간 한도에 걸린 밤마다 빠짐(11-19·20 두 번 미실행)
                 ("da", lambda: __import__("da_xbrl").run(con=con)),
                 ("da_notes", lambda: __import__("notes_v2").run(con=con)),   # XBRL에 없는 상각비는 주석 변동표에서(2026-10-24)   # 상각비(XBRL) — 건당 수초로 느려 분기·주석·요약 뒤로(2026-10-23)
                 ("audit_scan", lambda: __import__("audit_filers").run()),   # 감사보고서만 내는 비상장 500억↑ 선별 — 남는 한도로 매일 이어감(2026-10-29 사용자 요청)
                 ("price_backfill", lambda: __import__("prices").backfill(pairs, start="2011-01-01", max_calls=1500))]   # 과거 시세(최근→과거, 시장별 1,500콜/일): 2011년까지(2026-10-23 사용자 요청) — KRX는 연속 호출 수백 건 후 차단되므로 야간 분할
        _by = dict(steps)
        plan = _P["v"] = night.Plan(con, [n for n, _ in steps], resume=a.type == night.RESUME_ARG)
        def _guard():                         # 2026-12-31: 단계마다 하던 사이트 반영(12번 × 5~8.5분)은 없애고, 그때 DB에 함께 남던 일만 같은 자리에서 그대로
            for nm, f in (("상각비 급변 점검", lambda: __import__("da_guard").check(con)),
                          ("원문 대조로 고친 값 다시 적용", lambda: __import__("text_fix").apply_db(con)),      # KPI 재계산이 되돌린 총차입금 등
                          ("처음 수록된 날 기록", lambda: __import__("build_site").mark_seen(con))):
                try:
                    con.commit(); f()
                except Exception as e:  # noqa
                    print(f"[night] {nm} 실패: {e}", flush=True)
        for name in plan.order:
            if common.QUOTA_HIT and name not in ("price_backfill", "kpi", "summarize"):      # DART 한도 도달 시 DART 단계만 건너뜀(kpi 재계산·KRX 시세 백필은 진행)
                print(f"[catchup] DART 한도 도달 — {name} 건너뜀(내일)", flush=True); night.mark(con, plan.dt, name, "quota"); continue
            if not plan.start(name):
                continue
            print(f"[catchup] {name} 시작", flush=True)
            _c0 = common.CALLS
            try:
                _by[name]()
                con.commit(); plan.end(name, "ok", common.CALLS - _c0)
            except KeyboardInterrupt:        # 200분 상한(timeout INT)까지 온 경우: 커밋하고 끝냄 → verify 뒤 이어하기가 남은 단계를 받음
                con.commit(); plan.end(name, "cut", common.CALLS - _c0); print(f"[catchup] 제한 시간 도달 — {name} 중단", flush=True)
                break
            except night.Later as e:
                print(f"[catchup] {name} 다음으로 미룸 — {e}", flush=True); plan.end(name, "time", 0, e)
            except (Exception, SystemExit) as e:  # noqa
                print(f"[catchup] {name} 오류: {e}", flush=True); plan.end(name, "error", common.CALLS - _c0, e)
            if name in ("periodic", "audit_add", "biz", "summarize", "fin", "fin_ofs", "fin_yoy", "da", "da_notes", "quarters", "invest", "notes"):
                _guard()
        plan.report()
    if a.job in ("price", "all"):
        import prices
        prices.run(pairs, a.year, start=a.start, markets=a.market)
    if a.job in ("summarize", "all"):
        import summarize
        # 등급 보유사 = 신용평가서+사업보고서 통합(항목별 근거), 나머지 = 사업보고서 — 병렬·재개 가능
        if a.type == "단위":                # 2026-10-30: 단위 검증에 걸린 요약만 억원 지시로 재생성
            summarize.run_unitfix(model=a.model, limit=a.limit)
        elif a.type == "비상장":              # 2026-10-25: 사업보고서 없는 비상장 등급사 = 신용평가서 + 감사보고서 '회사의 개요' + 재무 요약
            summarize.run_unlisted(set(ccs) if a.codes else None, model=a.model, force=a.force, budget=a.budget)
        else:
            # 2026-12-07: --codes + --force 는 '같은 모델이라도 무조건 다시'(renew) — 지정 회사를 다시 만들라는 뜻이므로. 전체 --force 는 종전대로 같은 모델·같은 근거면 건너뜀
            summarize.run_all(set(ccs) if a.codes else None, model=a.model, force=a.force, limit=a.limit, stale=a.stale, budget=a.budget,
                              renew=bool(a.codes and a.force))   # --budget: 실행당 달러 상한(기본 $5)   # --stale: 등급 보유사 중 요약이 낡은 것만(2026-12-05 ②)
    if a.job == "notes":                      # 주석 원문(차입금·우발채무·약정·담보·보증·소송·특수관계자·계열) — 최신 정기보고서, 회사당 1~2콜 (chain에서 단독 실행용; catchup의 notes 단계와 동일)
        import business
        have = {r[0] for r in con.execute("SELECT corp_code FROM notes_latest")} if con.execute("SELECT name FROM sqlite_master WHERE name='notes_latest'").fetchone() else set()
        business.run_notes(con, [c for c in ccs if c not in have], limit=a.limit)
    if a.job == "da_notes":                   # 주석 변동표 상각비(유형·무형·사용권) + 주석 표 구조 보존 재수집 — DART만, AI 없음
        import notes_v2
        notes_v2.run(set(ccs) if a.codes else None, limit=a.limit, con=con)
        print("KPI 재계산:", __import__("financials").rebuild_kpi_all(con), "건", flush=True)
    if a.job == "da_fix1224":                 # 2026-12-24 상각비 소계 이중합산·전기열·사용권 누락 정리 + KPI 전체 재계산(1회, DART 0) — --force로 다시
        __import__("notes_v2").fix_1224(con, force=a.force)
    if a.job == "da_fix1222":                 # 2026-12-22 연결 보고서 상각비가 별도 칸에 든 기존 행 정리(1회, DART 0) — --force로 다시
        __import__("notes_v2").fix_1222(con, force=a.force)
    if a.job == "da_fix1235":                 # 2026-12-21 상각비 오독 기존 저장분 정리(1회, DART 0) — --force로 다시
        __import__("notes_v2").fix_1235(con, force=a.force)
    if a.job == "da_ai":                     # 2026-10-30: 규칙 파서가 못 집은 상각비를 Haiku로(예산 DA_AI_BUDGET 기본 15달러)
        __import__("da_ai").run(con, limit=a.limit, codes=set(ccs) if a.codes else None, extra_budget=a.budget)   # --budget N: 누적 예산을 넘었어도 이번 실행 N달러까지(2026-12-05 파일럿 ①)
    if a.job == "dividend":                   # 2026-12-16 사용자 '최근 1년 배당금 → 현 주가 기준 배당률': DART alotMatter 2~3콜/사, 기준 보고서가 바뀐 회사만 — --codes, --limit, --dry-run
        __import__("dividend").run(ccs if a.codes else None, con=con, dry=a.dry_run, limit=a.limit)
    if a.job == "ifsr":                       # 2026-12-16 보험사 본등급: 신종·후순위 평가서 본문의 보험금지급능력 등급(금감원에 IFSR 공시가 없는 보험사) — --codes, --dry-run
        __import__("ifsr").run(ccs if a.codes else None, con=con, dry=a.dry_run)
    if a.job == "newlist_fill":               # 2026-12-14: 사업보고서 전 신규 상장사 공백 채우기(감사보고서 재무·투자설명서 사업내용). --codes 지정 또는 상장 400일 이내 자동 선정, --dry-run 점검만
        __import__("newlist_fill").run(ccs if a.codes else None, con=con, year=a.year - 1, dry=a.dry_run, limit=a.limit or 20)
    if a.job == "review_points":              # 2026-12-09 시안: 주석 원문+KPI → 심사 포인트(haiku-5-5, DART 호출 없음, 실행당 상한 --budget 기본 $5)
        if a.type == "검증":                  # 저장분에 수치 대조·만기 공시 규칙만 사후 적용(AI 0)
            __import__("review_points").verify(con, set(ccs) if a.codes else None)
        else:
            __import__("review_points").run(set(ccs) if a.codes else None, limit=a.limit, model=a.model, force=a.force, budget=a.budget, con=con, rated=(a.type == "등급"),
                                            markets=(set(a.market) if "--market" in sys.argv else None))   # --type 등급: 등급 보유사만 · --market을 명시했을 때만 시장 필터(기본값은 비상장 포함 전체)
    if a.job == "da_backfill":                # 2026-10-29: 지난 연도·지난 분기 상각비 보강(EBITDA 공백) — 빈 행의 보고서 원문 1콜씩, DART만
        import notes_v2
        _fx = False
        if not a.codes:                       # 2026-12-24: 정합성 정리가 아직 안 돌았으면 먼저(1회, 약 25분) — 그만큼 보강 시간을 줄임
            _fx = not con.execute("SELECT name FROM sqlite_master WHERE name='da_fix_done'").fetchone() or not con.execute("SELECT 1 FROM da_fix_done WHERE name='1224'").fetchone()
            notes_v2.fix_1224(con)
        if not a.codes:                       # 2026-12-30: 현금흐름 조정 표 재조사를 매일 이어서 — 일반 보강보다 먼저(12-30 실측: 뒤에 두니 보강이 DART 한도를 다 써 0건 처리). 끝나면 대상 0건으로 바로 지나감
            __import__("da_guard").cf_apply(con, limit=1200, sec=45 * 60)
        notes_v2.backfill(con, limit=a.limit, codes=set(ccs) if a.codes else None,
                          budget_sec=None if a.codes else (70 if _fx else 95) * 60)   # 2026-12-23: 매일 10:20 정기 실행 — 워크플로 240분 제한·다른 정기 작업과 겹치지 않게 150분
    if a.job == "rawdump" and a.type == "정기반영":   # 2026-12-02 DB캐피탈 3분기 미반영 진단: 회사별 정기보고서 반영 큐 상태와 fin_raw 보유 기간
        for cc, sc in pairs:
            nm = con.execute("SELECT corp_name FROM company WHERE corp_code=?", (cc,)).fetchone()
            print(f"[정기반영] {nm[0] if nm else cc}({cc}/{sc})", flush=True)
            for r in con.execute("SELECT rcept_no, rcept_dt, report_nm, bsns_year, reprt_code, status, tries, done_at FROM periodic_new WHERE corp_code=? ORDER BY rcept_dt DESC LIMIT 8", (cc,)):
                print(f"[정기반영]   큐 {r[1]} {r[2]} {r[3]}/{r[4]} 상태={r[5]} 시도={r[6]} 완료={r[7]}", flush=True)
            for r in con.execute("SELECT bsns_year, reprt_code, fs_div, COUNT(*), MAX(rcept_no) FROM fin_raw WHERE corp_code=? GROUP BY 1,2,3 ORDER BY 1 DESC, 2 DESC LIMIT 12", (cc,)):
                print(f"[정기반영]   raw {r[0]}/{r[1]}/{r[2]} {r[3]}행 rcept={r[4]}", flush=True)
            for r in con.execute("SELECT bsns_year, reprt_code, fs_div, revenue, total_assets FROM fin_kpi WHERE corp_code=? ORDER BY 1 DESC, 2 DESC LIMIT 8", (cc,)):
                print(f"[정기반영]   kpi {r[0]}/{r[1]}/{r[2]} 매출={r[3]} 총자산={r[4]}", flush=True)
            for r in con.execute("SELECT job, status, msg, at FROM fetch_log WHERE corp_code=? AND job LIKE 'periodic%' ORDER BY at DESC LIMIT 5", (cc,)):
                print(f"[정기반영]   log {r[3]} {r[0]} {r[1]} {str(r[2])[:120]}", flush=True)
            q = con.execute("SELECT bsns_year, reprt_code FROM periodic_new WHERE corp_code=? AND status IN ('대기','포기') ORDER BY rcept_dt DESC LIMIT 1", (cc,)).fetchone()
            if q:   # 미반영 건은 재무 API를 직접 1회 호출해 응답 상태를 그대로 찍는다(013=자료 없음 등) — 회사당 2콜
                from common import dart_get as _dg   # 2026-12-02: 같은 함수 뒤쪽의 'import common' 때문에 common이 지역변수로 잡혀 UnboundLocalError
                for fs in ("CFS", "OFS"):
                    try:
                        js = _dg("fnlttSinglAcntAll", corp_code=cc, bsns_year=q[0], reprt_code=q[1], fs_div=fs)
                        print(f"[정기반영]   API {q[0]}/{q[1]}/{fs} status={js.get('status')} msg={js.get('message')} rows={len(js.get('list', []))}", flush=True)
                    except Exception as e:  # noqa
                        print(f"[정기반영]   API {q[0]}/{q[1]}/{fs} 예외 {str(e)[:120]}", flush=True)
        st = con.execute("SELECT status, COUNT(*) FROM periodic_new GROUP BY status").fetchall()
        print(f"[정기반영] 큐 전체 상태: {dict(st)}", flush=True)
        for r in con.execute("SELECT p.corp_code, c.corp_name, p.report_nm, p.rcept_dt, p.tries FROM periodic_new p JOIN company c USING(corp_code) WHERE p.status='포기' ORDER BY p.rcept_dt DESC LIMIT 25"):
            print(f"[정기반영]   포기 {r[1]}({r[0]}) {r[2]} {r[3]} 시도={r[4]}", flush=True)
    if a.job == "rawdump" and a.type == "상각":   # 2026-10-30: 상각비 후보가 있는데 KPI에 안 들어간 행 — 사유별 집계 + 표본(da_reject, kpi 재계산 후)
        try:
            for r in con.execute("SELECT substr(reason,1,instr(reason||' /',' /')-1) rs, COUNT(*) FROM da_reject GROUP BY 1 ORDER BY 2 DESC LIMIT 15"):
                print(f"[da_reject] {r[1]:5d}  {r[0]}", flush=True)
            for r in con.execute("""SELECT d.corp_code, c.corp_name, d.bsns_year, d.reprt_code, d.fs_div, d.src, d.v, d.reason, k.total_assets
                                    FROM da_reject d JOIN company c USING (corp_code) LEFT JOIN fin_kpi k ON k.corp_code=d.corp_code AND k.bsns_year=d.bsns_year AND k.reprt_code=d.reprt_code AND k.fs_div=d.fs_div
                                    WHERE d.bsns_year>='2024' ORDER BY d.bsns_year DESC LIMIT 40"""):
                print(f"[da_reject]   {r[1]} {r[2]}/{r[3]}/{r[4]} {r[5]} {r[6]/1e8:,.1f}억 (총자산 {(r[8] or 0)/1e8:,.0f}억) — {r[7]}", flush=True)
            # 사이트에 보이는 기간(2024~ 연간·반기)의 공백을 상태별로: 미시도 / 수정 전 실패 / 수정 후 실패(AI 미처리) / AI도 실패 / 후보 기각
            for r in con.execute("""SELECT k.bsns_year||'/'||k.reprt_code AS p,
                        SUM(t.corp_code IS NULL) AS 미시도,
                        SUM(t.ok=0 AND t.at < '2026-10-29 22:30') AS 수정전실패,
                        SUM(t.ok=0 AND t.at >= '2026-10-29 22:30' AND a.corp_code IS NULL) AS AI미처리,
                        SUM(a.ok=0) AS AI실패, SUM(t.ok=1 OR a.ok=1) AS 후보기각, COUNT(*) AS 합계
                 FROM fin_kpi k LEFT JOIN da_try t ON t.corp_code=k.corp_code AND t.bsns_year=k.bsns_year AND t.reprt_code=k.reprt_code
                 LEFT JOIN da_ai_log a ON a.corp_code=k.corp_code AND a.bsns_year=k.bsns_year AND a.reprt_code=k.reprt_code
                 WHERE k.da IS NULL AND k.op_income IS NOT NULL AND k.bsns_year>='2024' AND k.reprt_code IN ('11011','11012') GROUP BY 1 ORDER BY 1"""):
                print(f"[da_gap] {r[0]}: 합계 {r[6]} · 미시도 {r[1]} · 수정전실패 {r[2]} · AI미처리 {r[3]} · AI실패 {r[4]} · 후보기각 {r[5]}", flush=True)
            # 2026-10-31: '후보기각'(보고서에서 값은 나왔는데 이 행은 빈 경우) 분해 — 다른 구분(연결↔별도)에만 값이 있는지 / 상식 점검에 걸렸는지 / 둘 다 아닌지
            for r in con.execute("""SELECT k.bsns_year||'/'||k.reprt_code AS p, k.fs_div,
                        SUM(n2.corp_code IS NOT NULL AND n1.corp_code IS NULL) AS 다른구분만,
                        SUM(j.corp_code IS NOT NULL) AS 상식점검기각,
                        SUM(n1.corp_code IS NULL AND n2.corp_code IS NULL AND j.corp_code IS NULL) AS 후보없음, COUNT(*) AS 합계
                 FROM fin_kpi k LEFT JOIN da_try t ON t.corp_code=k.corp_code AND t.bsns_year=k.bsns_year AND t.reprt_code=k.reprt_code
                 LEFT JOIN da_ai_log a ON a.corp_code=k.corp_code AND a.bsns_year=k.bsns_year AND a.reprt_code=k.reprt_code
                 LEFT JOIN da_notes n1 ON n1.corp_code=k.corp_code AND n1.bsns_year=k.bsns_year AND n1.reprt_code=k.reprt_code AND n1.fs_div=k.fs_div
                 LEFT JOIN da_notes n2 ON n2.corp_code=k.corp_code AND n2.bsns_year=k.bsns_year AND n2.reprt_code=k.reprt_code AND n2.fs_div<>k.fs_div
                 LEFT JOIN (SELECT DISTINCT corp_code, bsns_year, reprt_code, fs_div FROM da_reject) j ON j.corp_code=k.corp_code AND j.bsns_year=k.bsns_year AND j.reprt_code=k.reprt_code AND j.fs_div=k.fs_div
                 WHERE k.da IS NULL AND k.op_income IS NOT NULL AND k.bsns_year>='2024' AND k.reprt_code IN ('11011','11012') AND (t.ok=1 OR a.ok=1)
                 GROUP BY 1, 2 ORDER BY 1, 2"""):
                print(f"[da_gap]   후보기각 {r[0]} {r[1]}: 합계 {r[5]} · 다른구분만 {r[2]} · 상식점검기각 {r[3]} · 후보없음 {r[4]}", flush=True)
            for r in con.execute("""SELECT c.corp_name, k.bsns_year, k.reprt_code, k.fs_div, k.total_assets, n2.fs_div, n2.da, n2.src
                 FROM fin_kpi k JOIN company c USING (corp_code)
                 JOIN da_notes n2 ON n2.corp_code=k.corp_code AND n2.bsns_year=k.bsns_year AND n2.reprt_code=k.reprt_code AND n2.fs_div<>k.fs_div
                 LEFT JOIN da_notes n1 ON n1.corp_code=k.corp_code AND n1.bsns_year=k.bsns_year AND n1.reprt_code=k.reprt_code AND n1.fs_div=k.fs_div
                 WHERE k.da IS NULL AND k.op_income IS NOT NULL AND k.bsns_year>='2024' AND k.reprt_code IN ('11011','11012') AND n1.corp_code IS NULL
                 ORDER BY k.total_assets DESC LIMIT 25"""):
                print(f"[da_gap]     표본(다른구분만) {r[0]} {r[1]}/{r[2]} 빈행 {r[3]}(총자산 {(r[4] or 0)/1e8:,.0f}억) ← {r[5]} {r[6]/1e8:,.1f}억 {r[7]}", flush=True)
            # 2026-10-31: 아직 빈 행의 '최근' 기각 사유를 숫자 떼고 묶음(위 상위 15개는 ref/cap 숫자가 사유 문자열에 섞여 2건씩 흩어짐) + 총자산 큰 순 표본
            import re as _re
            cls, samp = {}, []
            for r in con.execute("""SELECT c.corp_name, d.bsns_year, d.reprt_code, d.fs_div, d.src, d.v, d.reason, k.total_assets,
                                           (SELECT da FROM fin_kpi p WHERE p.corp_code=d.corp_code AND p.fs_div=d.fs_div AND p.reprt_code='11011' AND p.bsns_year=CAST(CAST(d.bsns_year AS INTEGER)-1 AS TEXT)) AS prev_da
                                    FROM da_reject d JOIN fin_kpi k ON k.corp_code=d.corp_code AND k.bsns_year=d.bsns_year AND k.reprt_code=d.reprt_code AND k.fs_div=d.fs_div
                                    JOIN company c ON c.corp_code=d.corp_code
                                    WHERE k.da IS NULL AND k.op_income IS NOT NULL AND k.bsns_year>='2024' AND k.reprt_code IN ('11011','11012')
                                      AND d.at = (SELECT MAX(at) FROM da_reject x WHERE x.corp_code=d.corp_code AND x.bsns_year=d.bsns_year AND x.reprt_code=d.reprt_code AND x.fs_div=d.fs_div)
                                    ORDER BY k.total_assets DESC"""):
                key = f"{r[4]}:{_re.sub(r'[\d,.]+', 'N', r[6] or '')}"
                cls[key] = cls.get(key, 0) + 1
                if len(samp) < 30:
                    samp.append(r)
            for k_, v_ in sorted(cls.items(), key=lambda x: -x[1])[:20]:
                print(f"[da_gap]   기각사유(빈 행 기준) {v_:5d}  {k_}", flush=True)
            for r in samp:
                print(f"[da_gap]     기각표본 {r[0]} {r[1]}/{r[2]}/{r[3]} {r[4]} 후보 {r[5]/1e8:,.2f}억 · 총자산 {(r[7] or 0)/1e8:,.0f}억 · 직전연간 {(r[8] or 0)/1e8:,.1f}억 — {r[6]}", flush=True)
            try:   # 2026-10-31 A안: 상각비 출처별 행 수(사이트에 '추정' 표시되는 비중)
                for r in con.execute("SELECT COALESCE(da_src,'(없음)'), COUNT(*) FROM fin_kpi WHERE da IS NOT NULL AND bsns_year>='2024' GROUP BY 1 ORDER BY 2 DESC"):
                    print(f"[da_src] {r[1]:6d}  {r[0]}", flush=True)
            except Exception as e:  # noqa
                print("[da_src] 조회 실패:", e, flush=True)
            n_ai = con.execute("SELECT COUNT(*) FROM da_notes WHERE src='ai'").fetchone()[0]
            n_ai_null = con.execute("SELECT COUNT(*) FROM da_notes n JOIN fin_kpi k USING (corp_code, bsns_year, reprt_code, fs_div) WHERE n.src='ai' AND k.da IS NULL").fetchone()[0]
            print(f"[da_reject] AI 상각비 저장 {n_ai}건 중 KPI 공백 {n_ai_null}건", flush=True)
        except Exception as e:  # noqa
            print("[da_reject] 조회 실패:", e, flush=True)
    elif a.job == "rawdump" and a.type == "상각비대조":   # 2026-11-03 재계산 검증: 일신방직(연결 원문 248.9억 vs 새 값 296.5억) 원문 태그 + XBRL 새 값 vs 주석 표 파서 값 전수 대조(DART 1콜)
        import re as _re, xml.etree.ElementTree as _ET, collections as _co, da_xbrl as _dx
        xml = _dx._fetch_zip("20260318001204", "11011")
        if xml:
            root = _ET.fromstring(xml); ctx = _dx._contexts(root); rows = set()
            for e in root.iter():
                loc = e.tag.split("}")[-1] if "}" in e.tag else ""
                if not _re.search(r"Depreciat|Amorti", loc, _re.I) or _re.search(r"Financial|Liabilit", loc):
                    continue
                c = ctx.get(e.get("contextRef")) or (None, None, None)
                if not c[0] or c[0] == c[1] or c[1] != "2025-12-31" or c[0] != "2025-01-01":
                    continue
                try:
                    rows.add((c[2] or "-", loc, round(float((e.text or "").strip()) / 1e8, 2)))
                except ValueError:
                    pass
            for r in sorted(rows):
                print(f"    [일신방직] {r[0]} {r[1]} {r[2]}억", flush=True)
        q = con.execute("""SELECT c.corp_name, x.bsns_year, x.reprt_code, x.fs_div, x.da, n.da, n.src, x.tag, x.dep, x.amort, x.rou FROM da_xbrl x
                           JOIN da_notes n ON n.corp_code=x.corp_code AND n.bsns_year=x.bsns_year AND n.reprt_code=x.reprt_code AND n.fs_div=x.fs_div
                           JOIN company c ON c.corp_code=x.corp_code WHERE x.status='ok' AND x.tag LIKE '%|감가%' AND x.da>0 AND n.da>0""").fetchall()
        st = _co.Counter(); bad = []
        for r in q:
            chk = r[7].split("|감가")[-1]
            d = (r[4] - r[5]) / r[5]
            k = "일치(±1%)" if abs(d) <= 0.01 else ("XBRL이 큼" if d > 0 else "XBRL이 작음")
            st[(chk, k)] += 1
            if k != "일치(±1%)":
                bad.append((abs(d), r))
        print(f"[상각비대조] XBRL 새 값 vs 주석 표 파서 값 겹치는 행 {len(q)}", flush=True)
        for (chk, k), n in sorted(st.items()):
            print(f"    {chk} {k}: {n}", flush=True)
        for d, r in sorted(bad, key=lambda x: -x[0])[:40]:
            print(f"  {r[0]} {r[1]} {r[2]} {r[3]}: XBRL {r[4]/1e8:,.1f}억(감가 {(r[8] or 0)/1e8:,.1f}·무형 {(r[9] or 0)/1e8:,.1f}·사용권 {(r[10] or 0)/1e8:,.1f}) vs 주석표 {r[5]/1e8:,.1f}억[{r[6]}] [{r[7]}]", flush=True)
    elif a.job == "rawdump" and a.type.startswith("감사재무대조"):   # 2026-12-26: 감사보고서 추출 재무값을 원문과 AI 대조(사이트 값 변경 없음). '감사재무대조40' = 40건
        __import__("fs_check").run(con, n=int(a.type[len("감사재무대조"):] or 40), usd=a.budget or 3)
    elif a.job == "rawdump" and a.type in ("손실부호점검", "손실부호정정"):   # 2026-12-26: '영업손실'이 양수로 저장돼 이익으로 보이는 감사보고서 비상장사(DART 0)
        __import__("audit_fs").loss_fix(con, apply=a.type.endswith("정정"))
        if a.type.endswith("정정"):
            print("KPI 재계산:", __import__("financials").rebuild_kpi_all(con), "건", flush=True)
    elif a.job == "rawdump" and a.type == "보류승인1227":    # 사용자 승인 목록(130칸)만 반영, 나머지는 계속 보류
        __import__("da_guard").accept_listed(con)
    elif a.job == "rawdump" and a.type.startswith("홈페이지사진:"):   # 2026-12-27: 요약자료 제품 사진 후보 시험(산출물로만 보관)
        __import__("da_guard").accept_values(con)             # 12-27 승인 13칸 중 출처 꼬리표가 달라 남은 8칸
        con.commit(); __import__("da_guard").check(con)
        __import__("homepage_img").sample(con, a.type.split(":", 1)[1].split(","))
    elif a.job == "rawdump" and a.type.startswith("요약보강:"):   # 2026-12-27 사용자 '수집해봐': 상장사 N곳 사진 주소·부문별 매출 시험(상한 5달러) + 빈 주주표
        _v = a.type.split(":")[1]; _x = __import__("brief_extra"); _x.run(con, 0, usd=36.0, minutes=150) if _v == "전체" else _x.run(con, int(_v), usd=5.0)
    elif a.job == "rawdump" and a.type == "사진전체":          # 2026-12-28 사용자 '그냥 다 진행해': 상장사 → 등급보유 비상장 → 나머지 비상장(매출 순). 시간이 모자라면 다시 실행해 이어서(처리한 회사는 건너뜀)
        _t0 = __import__("time").time(); _bx = __import__("brief_extra")
        for _u in (None, "등급", "전체"):
            _left = 165 - (__import__("time").time() - _t0) / 60
            if _left > 5:
                _bx.rephoto(con, usd=a.budget or 30.0, minutes=_left, unlisted=_u)
    elif a.job == "rawdump" and a.type.startswith("사진화면"):     # 2026-12-28 자바스크립트 화면 홈페이지: 브라우저로 그려서 사진 수집(사진 없는 회사만). ':이름,이름' 시험 / 없으면 상장 → 등급보유 → 나머지
        import subprocess as _sp
        _sp.run([sys.executable, "-m", "pip", "install", "-q", "playwright"], check=True)
        _t0 = __import__("time").time(); _bx = __import__("brief_extra"); _nm = a.type.split(":")[1].split(",") if ":" in a.type else None
        _d = __import__("datetime").datetime.now(); _m = _d.hour * 60 + _d.minute          # 다음 정기 실행(00:10 보충·07:00 시세) 전에 끝나도록 — 한도는 시작할 때 한 번만 정함(12-28: 자정을 넘기며 다시 계산돼 보충 작업을 막음)
        _lim = min(180, min((x - _m) % 1440 for x in ((1430, 400, 1195) if _d.weekday() in (6, 1, 3) else (1430, 400))))   # 일·화·목 20:00 뉴스 전에도 끝나게
        _bud, _used = a.budget or 10.0, 0.0
        if a.type == "사진화면주소":                          # 홈페이지 주소가 없는 회사의 주소부터 찾기(2026-12-30)
            _used = _bx.find_home(con, usd=5.0)
        for _u in ((None,) if _nm else (None, "등급", "전체")):
            _left = _lim - (__import__("time").time() - _t0) / 60
            if _left > 5:
                _used += _bx.rephoto(con, _nm, usd=max(0.0, _bud - _used), minutes=_left, unlisted=_u, js=True) or 0
    elif a.job == "rawdump" and a.type in ("사진비상장:등급", "사진비상장:전체"):   # 2026-12-28 상장사 다음 순서: 등급보유 비상장 → 나머지(매출 순). 한도는 --budget(없으면 5달러)
        __import__("brief_extra").rephoto(con, usd=a.budget or 5.0, unlisted=a.type.split(":")[1])
    elif a.job == "rawdump" and a.type == "리츠이유":
        __import__("verify_ai").reit_why(con)
    elif a.job == "rawdump" and a.type == "리츠상각점검":
        __import__("verify_ai").reit_gaps(con)
    elif a.job == "rawdump" and a.type.startswith("사진재선별"):   # 2026-12-28 '대동은 트랙터 등이 들어가야 됨': 주력 제품 기준으로 다시(이름을 주면 그 회사만)
        __import__("brief_extra").rephoto(con, a.type.split(":")[1].split(",") if ":" in a.type else None); __import__("verify_ai").reit_gaps(con)
    elif a.job == "rawdump" and a.type == "요약점검":        # 2026-12-27 요약자료 양식을 전 회사로 시험 + 보완한 총차입금 확인
        for nm in ("동광주택", "인스파이어인티그레이티드", "한진부산컨테이너", "이엔에스시티가스", "금호폴리켐"):
            for r in con.execute("SELECT c.corp_name, k.bsns_year, k.fs_div, k.borrowings FROM fin_kpi k JOIN company c USING(corp_code) WHERE c.corp_name LIKE ? AND k.reprt_code='11011' AND k.bsns_year>='2024' ORDER BY 1,2,3", (f"%{nm}%",)):
                print("[차입확인]", *r[:3], "-" if r[3] is None else f"{r[3] / 1e8:,.1f}억", flush=True)
        con.commit(); __import__("build_site").build()
        __import__("subprocess").run(["node", "brief_check.js"])
    elif a.job == "rawdump" and a.type.startswith("차입확인:"):   # 2026-12-27 이름으로 저장된 총차입금 확인(읽기 전용)
        for nm in a.type[5:].split(","):
            for r in con.execute("SELECT c.corp_name, k.bsns_year, k.reprt_code, k.fs_div, k.borrowings FROM fin_kpi k JOIN company c USING(corp_code) WHERE c.corp_name LIKE ? AND k.reprt_code='11011' AND k.bsns_year>='2024' ORDER BY 1,2,4", (f"%{nm}%",)):
                print("[차입확인]", *r[:4], "-" if r[4] is None else f"{r[4] / 1e8:,.1f}억", flush=True)
    elif a.job == "rawdump" and a.type.startswith("견본:"):   # 2026-12-27 요약자료 시안용: 사이트에 공개된 회사 데이터 + 홈페이지 사진 주소·설명 + 사업보고서 매출 표를 로그로
        __import__("homepage_img").dump(con, a.type.split(":", 1)[1].split(","))
    elif a.job == "rawdump" and a.type.split(":")[0] == "보류원문":        # 2026-12-29 사용자 '대조해': 보류 칸의 원문 상각 행을 로그로(읽기 전용)
        __import__("da_guard").hold_src(con, a.type.split(":")[1].split(",") if ":" in a.type else None)
    elif a.job == "rawdump" and a.type.split(":")[0] == "조정표대조":      # 2026-12-29 카카오: 현금흐름 조정 표를 못 알아봐 사용권 상각이 빠진 회사 범위 조사(읽기 전용)
        __import__("da_guard").cf_scan(con, a.type.split(":")[1].split(",") if ":" in a.type else None)
    elif a.job == "rawdump" and a.type.startswith("조정반영"):      # 2026-12-30 사용자 '그렇게 해': 원문 확인 21칸+카카오 전 기간, 현금흐름 조정 표로 확실한 칸 반영 + 남은 보고서 이어서 재조사(DART 자체 한도 안)
        _n = a.type[len("조정반영"):]
        __import__("brief_extra").photo_stat(con)
        __import__("da_guard").cf_apply(con, limit=int(_n) if _n.isdigit() else 2000)
    elif a.job == "rawdump" and a.type in ("분기누락", "분기누락점검"):   # 2026-12-30 포스코인터내셔널 3Q 미반영: DART 목록과 대조해 빠진 정기보고서를 찾아 반영
        import common as _cm
        _cm.SOFT_CAP = 9800
        __import__("periodic_new").gaps(con, fix=a.type == "분기누락")
    elif a.job == "rawdump" and a.type == "보류목록":        # 2026-12-27: 상각비 안전장치가 보류한 칸 전체 목록(읽기 전용)
        __import__("da_guard").hold_list(con)
    elif a.job == "rawdump" and a.type == "계정중복점검":     # 2026-12-26: 같은 이름 계정이 덮어써져 총차입금이 과소인 회사 집계(읽기 전용)
        __import__("audit_fs").dup_scan(con); __import__("audit_fs").dup_scan_api(con)
    elif a.job == "rawdump" and a.type == "계정중복수정":     # 위에서 찾은 보고서의 재무상태표만 원문에서 다시 읽어 교체(보강 한도 8,500 안에서)
        __import__("common").SOFT_CAP = 8500
        __import__("audit_fs").dup_fix(con)
        print("KPI 재계산:", __import__("financials").rebuild_kpi_all(con), "건", flush=True)   # 12-27 차입 계정 이름 보완(주택도시기금 등) 전사 반영
    elif a.job == "rawdump" and a.type.startswith("AI판정"):   # 2026-11-09 사용자 '1번부터, 예산 50달러 이내': 의심 상각비 행을 Sonnet이 원문으로 판정(사이트 값 자동 변경 없음). 'AI판정25' = 25건
        import verify_ai as _va
        _n = a.type[len("AI판정"):]
        if _n.startswith("튐"):                           # 2026-12-26 사용자 "1번 당장 하고": 분기 상각비가 튀는 칸을 원문과 대조. 'AI판정튐30' = 보고서 30건을 두 모델로 시험(사이트 값 변경 없음)
            # 12-26 시험: Sonnet 29/30 원문 일치, Haiku는 오답·해석 실패 다수 → Sonnet만. 'AI판정튐전체' = 판정만(값 변경 없음), 'AI판정튐적용' = 합계확인 행을 KPI에 반영
            if _n == "튐적용":
                _va.apply_jump(con)
            elif _n == "튐묶음":                          # 12-26: 재검산(0원) → 미해결 다시 묻기 → 빈칸 40건 시험 → 감사보고서 재무값 60건 대조. 사이트 값은 '튐적용' 전까지 그대로
                _va.recheck_jump(con)
                _va.run_rows(con, _va.redo_rows(con), "claude-sonnet-5-5", 6, "jump3")
                _g = _va.gap_rows(con); _va.run_rows(con, _g[::max(1, len(_g) // 40)][:40], "claude-sonnet-5-5", 1.5, "gap1")
                __import__("fs_check").run(con, n=60, usd=3)
            elif _n == "튐반영":                          # 12-26: 다시 물은 답 중 근거확인만 반영 + 빈칸 시험분은 원문 행만 출력 + 매출 빈칸 원인
                _va.merge_redo(con); _va.apply_jump(con); _va.show_rows(con)
                __import__("fs_check").rev_missing(con)
            elif _n == "튐빈칸":                          # 12-26: 상각비 빈칸 전체를 원문으로 판정(시험 39건 중 근거확인분 원문 행 대조 완료). 반영은 '튐빈칸반영'
                _va.run_rows(con, _va.gap_rows(con), "claude-sonnet-5-5", a.budget or 8, "gap1")
            elif _n == "튐종합":                           # 12-28 사용자 '표본으로 효과 확인하고 넓혀줘'·'다 진행해': 전체 2차 판정 + 리츠 결산기별 → 검산 → 반영(묶음 안전장치 da_guard 그대로)
                _va.reit_kpi(con); _b = a.budget or 12
                _va.run_rows(con, _va.second_rows(con), "claude-sonnet-5-5", _b, "gap2"); _va.run_rows(con, _va.reit_rows(con), "claude-sonnet-5-5", 4, "reit1")
                _va.regap(con, ("gap2", "reit1")); _va.reit_assemble(con)
                _va.merge_redo(con, ("jump3", "gap1", "gap2")); _va.apply_jump(con); _va.reit_kpi(con); con.commit(); __import__("da_guard").check(con)
            elif _n in ("튐마무리", "튐사용권점검"):         # AI 0원 — 규칙 보완 뒤 다시 반영. 사용권점검 = 유형·사용권 이중계상을 원문 표로 전수 점검하고 고친 뒤 반영
                if _n == "튐사용권점검":
                    _va.rou_dup(con)
                _va.apply_jump(con); _va.reit_kpi(con); con.commit(); __import__("da_guard").check(con)
            elif _n.startswith("튐2차"):                   # 12-28: 고친 발췌로 다시 묻고 바로 검산(값 변경 없음). 'AI판정튐2차40' = 표본 40건, 'AI판정튐2차' = 전체. 반영은 '튐2차반영'
                if _n == "튐2차반영":
                    _va.merge_redo(con, ("jump3", "gap1", "gap2")); _va.apply_jump(con); con.commit(); __import__("da_guard").check(con)
                else:
                    _k = _n[len("튐2차"):]; _va.run_rows(con, _va.second_rows(con, int(_k) if _k.isdigit() else None), "claude-sonnet-5-5", a.budget or 1, "gap2")
                    _va.regap(con, ("gap2",))
            elif _n == "튐빈칸재검산":                    # 12-28: AI 0원 — 원문 표 읽기 버그를 고친 뒤 탈락 341행·보류 행을 다시 검산(사이트 값은 '튐빈칸반영' 전까지 그대로)
                _va.regap(con)
            elif _n == "튐빈칸반영":
                _va.merge_redo(con, ("jump3", "gap1")); _va.apply_jump(con); __import__("audit_fs").loss_scan_api(con); __import__("audit_fs").dup_scan_api(con)
            elif _n == "튐보류":                          # 12-27: 묶음 보류 칸을 원문으로 재판정(값 변경 없음)
                _va.run_rows(con, _va.keep_rows(con), "claude-sonnet-5-5", a.budget or 1.5, "keep1")
            elif _n == "튐1227b":                         # 12-27 사용자 승인 13칸 반영 + 빈칸 탈락 사유 집계(AI 0) + 감사보고서 300건·상장사 80건 핵심값 대조(값 변경 없음)
                _va.merge_redo(con, ("keep1",)); _va.apply_jump(con); __import__("da_guard").accept_values(con)
                con.commit(); __import__("da_guard").check(con)
                _va.diag(con)
                __import__("fs_check").run(con, n=80, usd=3, listed=True)
                __import__("fs_check").run(con, n=300, usd=8)
            elif _n == "튐재검산":                        # 12-26: AI 0원 — 보류한 답을 현금흐름 조정 합계·재무상태표로 재검산(값 변경 없음)
                _va.recheck_jump(con)
            elif _n.startswith("튐재질의"):               # 12-26: 합계 불일치·값 없음만 개선한 발췌로 다시 묻기('AI판정튐재질의20' = 20건 시험)
                _rr = _va.redo_rows(con); _k = _n[len("튐재질의"):]
                _va.run_rows(con, _rr[::max(1, len(_rr) // int(_k))][:int(_k)] if _k.isdigit() else _rr, "claude-sonnet-5-5", a.budget or 1, "jump3")
                _va.merge_redo(con)
            elif _n != "튐전체" and not _n[1:].isdigit():     # 모르는 이름이 전체 판정(유료)으로 흘러가던 것 차단(12-26)
                print(f"[verify_ai] 모르는 작업 이름 {_n} — 아무것도 하지 않음", flush=True)
            else:
                _va.run_rows(con, _va.jump_rows(con, int(_n[1:]) if _n[1:].isdigit() else None), "claude-sonnet-5-5", a.budget or 2.5, "jump2")
        elif _n == "점검":                                  # 대상 분포만(DART·AI 0)
            _va.dist(con)
        elif _n == "재판정":                              # 발췌 개선 후 지난 표본 재판정(보관 주석, DART 0콜)
            _va.report(con, _va.run(con, cache_only=True, rejudge=True))
        elif _n == "확인":                                # 2026-11-09: DART 원문으로 직접 대조해 맞은 행만 '[원문확인]' 표시(사람 검증)
            ok = [("INVENI", "OFS"), ("대동", "CFS"), ("티맥스소프트", "OFS"), ("금호에이치티", "OFS"),
                  ("INVENI", "CFS"), ("에스케이실트론", "OFS"), ("상보", "CFS"), ("제이티비씨", "OFS"), ("KD", "OFS"), ("대동", "OFS"),   # 재판정 후 원문 대조(11-09)
                  # 11-10 $10 단계 감사(무작위 10건 중 9건 일치) + 큰 금액 확인 4건 — DART 뷰어로 현금흐름 조정·성격별 표 직접 대조
                  ("동양고속", "CFS"), ("파인메딕스", "OFS"), ("세운메디칼", "CFS"), ("이노뎁", "OFS"), ("티이엠씨씨엔에스", "OFS"), ("레이저쎌", "OFS"),
                  ("SNT에너지", "OFS"), ("SM Life Design", "OFS"), ("자이언트스텝", "OFS"), ("애경케미칼", "OFS"), ("동아에스티", "OFS"), ("이마트", "OFS")]
            # 11-10 감사에서 틀린 1건: 오이솔루션 반기 별도 AI 14.0억 = 유형 합계(사용권 23,393 포함) + 사용권 이중계상 → 원문값으로 확정
            #   현금흐름 조정: 감가상각비 1,334,922 + 무형자산상각비 39,278 (천원) = 13.742억 — 사용자 결정 '유지 + 이중계상 차단'
            fixes = [("오이솔루션", "OFS", 1374200000.0, "현금흐름 조정 감가상각비 1,334,922(유형 변동표 합계, 사용권 23,393 포함) + 무형자산상각비 39,278 천원", "2026", "11012"),
                     # 11-10 $30 단계 감사에서 과다였던 3건(사용자 '유지 + 3건 원문값 확정')
                     ("코위버", "OFS", 688200000.0, "현금흐름 조정 감가상각비 596,248(투자부동산 21,231 포함) + 사용권 91,952 천원 — AI가 투자부동산 이중계상", "2025", "11012"),
                     ("디케이락", "OFS", 1811076000.0, "현금흐름 조정 감가상각비 1,422,119(정부보조금 상각 상계 후) + 투자부동산 245,449 + 무형 143,508 천원", "2025", "11012"),
                     ("티피씨글로벌", "OFS", 1041493000.0, "성격별 감가상각비 및 무형자산상각비 1,041,493 천원", "2025", "11012")]
            for nm_, fs_, v_, why, y_, r_ in fixes:
                n_ = con.execute("""UPDATE ai_verify SET ai_val=?, reason='[원문확인] ' || ? WHERE field='da' AND bsns_year=? AND reprt_code=? AND fs_div=?
                                    AND corp_code=(SELECT corp_code FROM company WHERE corp_name=?)""", (v_, why, y_, r_, fs_, nm_)).rowcount
                print(f"  [원문값확정] {nm_} {y_} {r_} {fs_}: {v_/1e8:.2f}억 · {n_}행", flush=True)
            # 11-10 $20 단계 감사(무작위 10건 전부 일치) — 2025 사업보고서
            ok += [(x, "OFS", "2025", "11011") for x in ("TS인베스트먼트", "씨앤투스", "케이엔에스", "티엘비", "세미파이브", "현우산업", "한국정밀기계", "뉴트리", "이스트에이드")]
            # 11-10 $30 단계 감사 일치 7건 — 2025 반기
            ok += [(x, "OFS", "2025", "11012") for x in ("삼화전기", "한화호텔앤드리조트", "아이퀘스트", "KBI메탈", "신세계센트럴", "미창석유", "테고사이언스")]
            for it in ok:
                nm_, fs_, y_, r_ = (it + ("2026", "11012"))[:4] if len(it) == 2 else it
                n_ = con.execute("""UPDATE ai_verify SET reason='[원문확인] ' || reason WHERE field='da' AND bsns_year=? AND reprt_code=? AND fs_div=?
                                    AND corp_code=(SELECT corp_code FROM company WHERE corp_name=?) AND reason NOT LIKE '[원문확인]%'""", (y_, r_, fs_, nm_)).rowcount
                print(f"  [원문확인] {nm_} {y_} {r_} {fs_}: {n_}행", flush=True)
            con.commit()
        elif _n == "적용":                                # 판정 결과를 KPI에 반영(build_kpi 규칙) — DART·AI 0
            from financials import build_kpi
            nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
            keys = con.execute("SELECT DISTINCT corp_code, bsns_year, reprt_code FROM ai_verify WHERE field='da'").fetchall()
            before = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")}
            for cc, y, rc in keys:
                build_kpi(con, cc, y, rc)
            con.commit()
            n = 0
            for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi WHERE da_src='da_ai_verify'"):
                b = before.get((r[0], r[1], r[2], r[3]), (None, None))
                n += 1
                print(f"  [AI정정] {nm.get(r[0], r[0])} {r[1]} {r[2]} {r[3]}: {b[0] and round(b[0]/1e8,1)}억[{b[1]}] → {round(r[4]/1e8,1)}억", flush=True)
            print(f"[AI판정적용] 판정 {len(keys)}건 재계산 · AI 정정 반영 {n}행", flush=True)
        else:
            _c = _n.endswith("보관")                      # 'AI판정108보관' = 보관 주석 있는 행만(DART 0콜) · 'AI판정전체' = 조건 충족 전부(예산 상한까지)
            _n = _n[:-2] if _c else _n
            _va.report(con, _va.run(con, limit=None if _n == "전체" else int(_n) if _n.isdigit() else 25, cache_only=_c,
                                    max_ratio=2.0 if _n == "전체" else None, kinds=("11011", "11012") if _n == "전체" else ("11011", "11012", "11014")))
    elif a.job == "rawdump" and a.type == "요약실패진단":   # 2026-11-06: 신규상장 요약 2곳 'list index out of range' — 원인 확인 후 1회 재시도(Haiku 2콜, 몇 센트)
        import summarize as _sm, anthropic as _an, json as _js
        from common import ztext as _zt
        cl = _an.Anthropic()
        for cc in ("00526696", "00677486"):
            r = con.execute("""SELECT c.corp_name, b.bsns_year, b.rcept_no, b.reprt_code, COALESCE(b.full_z, b.full_text) FROM business b JOIN company c USING(corp_code)
                               WHERE b.corp_code=? ORDER BY b.bsns_year DESC LIMIT 1""", (cc,)).fetchone()
            if not r:
                print(f"[요약진단] {cc}: business 행 없음", flush=True); continue
            t = _zt(r[4]) or ""
            print(f"[요약진단] {r[0]} {r[1]} {r[3]} {r[2]}: 원문 {len(t)}자 · 앞부분 {t[:200]!r}", flush=True)
            msg = cl.messages.create(model=_sm.MODELS["haiku"], max_tokens=4000, messages=[{"role": "user", "content": _sm.PROMPT + t[:_sm.MAX_CHARS]}])
            out = "".join(getattr(b, "text", "") for b in msg.content)
            print(f"    stop={msg.stop_reason} · 블록 {len(msg.content)} · 응답 {len(out)}자 · 토큰 {msg.usage.input_tokens}/{msg.usage.output_tokens} · 앞 {out[:160]!r}", flush=True)
            try:
                js = _sm._parse_json(out); js["_kind"] = "biz"; js["_model"] = _sm.MODELS["haiku"]
                con.execute("UPDATE business SET summary_json=?, summary_md=?, summarized_at=datetime('now') WHERE corp_code=? AND bsns_year=?",
                            (_js.dumps(js, ensure_ascii=False), js.get("summary_md"), cc, r[1]))
                con.commit(); print(f"    저장: {(js.get('summary_md') or '')[:100]}", flush=True)
            except Exception as e:  # noqa
                print(f"    파싱 실패: {e}", flush=True)
    elif a.job == "rawdump" and a.type in ("신규상장사업", "신규상장사업점검"):   # 2026-11-06 사용자 '예산 5달러 이내': 사업보고서 없는 신규 상장사 사업내용 요약(분기·반기보고서/투자설명서 → Haiku)
        import business as _bz, summarize as _sm
        live = con.execute("""SELECT c.corp_code, c.corp_name FROM company c WHERE c.delisted_dt IS NULL AND c.market IN ('KOSPI','KOSDAQ','KONEX')
                              AND c.corp_name NOT LIKE '%스팩%' AND c.corp_name NOT LIKE '%기업인수목적%'
                              AND NOT EXISTS (SELECT 1 FROM business b WHERE b.corp_code=c.corp_code AND b.summary_json IS NOT NULL)""").fetchall()
        print(f"[신규상장] 사업내용 요약 없는 상장사(스팩 제외) {len(live)}사: " + ", ".join(r[1] for r in live), flush=True)
        if a.type == "신규상장사업" and len(live) <= 80:          # 비용 상한: Haiku 회사당 약 3~4센트 × 80사 ≈ 3달러 미만
            got = set()
            for cc, nm_ in live:
                has = con.execute("SELECT 1 FROM business WHERE corp_code=? AND (full_z IS NOT NULL OR full_text IS NOT NULL)", (cc,)).fetchone()
                if has:
                    got.add(cc); continue
                rn, src = _bz.fetch_business_newlist(con, cc)
                print(f"  {nm_}: {src}", flush=True)
                if rn:
                    got.add(cc)
            print(f"[신규상장] 원문 확보 {len(got)}/{len(live)}사 → Haiku 요약", flush=True)
            if got:
                _sm.run_all(got, model="haiku55", force=False, workers=6, limit=80)
            for r in con.execute(f"SELECT c.corp_name, b.bsns_year, b.reprt_code, substr(b.summary_md,1,80) FROM business b JOIN company c USING(corp_code) WHERE b.corp_code IN ({','.join('?'*len(got)) or 'NULL'}) AND b.summary_json IS NOT NULL", tuple(got)):
                print(f"  [요약] {r[0]} {r[1]} {r[2]}: {r[3]}", flush=True)
    elif a.job == "rawdump" and a.type.startswith("상각비과거보정"):   # 2026-11-04 사용자 '알아서': 과거 보고서 주석의 성격별/현금흐름 조정 표로 상각비 보정 — 보고서당 DART 1콜. '상각비과거보정점검' = 대상 수만, '상각비과거보정3000' = 최대 3,000건
        import notes_v2 as _nv, collections as _co, re as _re
        _n = a.type[len("상각비과거보정"):]
        chg = _nv.direct_backfill(con, years=4, limit=int(_n) if _n.isdigit() else None, budget_sec=150 * 60, dry=(_n == "점검"))
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        st = _co.Counter(((b[1] or "(없음)").split(":")[0] + "→" + (v[1] or ""), k[1] + "/" + k[2]) for k, b, v in chg)
        print(f"[과거보정] 바뀐 행 (출처 전→후, 기간): {dict(st)}", flush=True)
        bins = _co.Counter()
        for k, b, v in chg:
            if not b[0]:
                bins["새로 채움"] += 1
            elif v[0] and b[0]:
                rr = v[0] / b[0]
                bins["감소" if rr < 1 else "+5%이하" if rr <= 1.05 else "+20%이하" if rr <= 1.2 else "+60%이하" if rr <= 1.6 else "1.6~2.4배" if rr <= 2.4 else "2.4배초과"] += 1
        print(f"[과거보정] 변화 폭: {dict(bins)}", flush=True)
        for k, b, v in sorted(chg, key=lambda x: -((x[2][0] or 0) / (x[1][0] or 1e30)))[:60]:
            print(f"  {nm.get(k[0], k[0])} {k[1]} {k[2]} {k[3]}: {b[0] and round(b[0]/1e8,1)}억[{b[1]}] → {v[0] and round(v[0]/1e8,1)}억[{v[1]}]", flush=True)
        for c in ("000320", "462870", "487570", "443060", "108670", "005090", "003200"):
            for r in con.execute("""SELECT c.corp_name, k.bsns_year, k.reprt_code, k.fs_div, k.da, k.da_src FROM fin_kpi k JOIN company c USING(corp_code)
                                    WHERE c.stock_code=? AND k.bsns_year IN ('2024','2025') AND k.reprt_code IN ('11011','11012') ORDER BY 2,3,4""", (c,)):
                print(f"  [표본] {r[0]} {r[1]} {r[2]} {r[3]}: {r[4] and round(r[4]/1e8,1)}억 [{r[5]}]", flush=True)
    elif a.job == "rawdump" and a.type == "상각비주석보정":   # 2026-11-04 사용자 승인: 주석 성격별/현금흐름 조정 표 값이 고른 상각비보다 1% 넘게 크면 보정(DART 0콜)
        import notes_v2 as _nv, collections as _co
        chg = _nv.build_direct(con)
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        st = _co.Counter((b[1] or "(없음)").split(":")[0] + "→" + (v[1] or "") for k, b, v in chg)
        print(f"[주석보정] 바뀐 행 출처 전→후: {dict(st)}", flush=True)
        up = sum(1 for k, b, v in chg if b[0] and v[0] and v[0] > b[0]); dn = sum(1 for k, b, v in chg if b[0] and v[0] and v[0] < b[0])
        print(f"[주석보정] 증가 {up} · 감소 {dn} · 새로 채움 {sum(1 for k, b, v in chg if not b[0] and v[0])} · 비워짐 {sum(1 for k, b, v in chg if b[0] and not v[0])}", flush=True)
        for k, b, v in sorted(chg, key=lambda x: -abs((x[2][0] or 0) - (x[1][0] or 0)) / max(x[1][0] or 1, 1)):
            print(f"  {nm.get(k[0], k[0])} {k[1]} {k[2]} {k[3]}: {b[0] and round(b[0]/1e8,1)}억[{b[1]}] → {v[0] and round(v[0]/1e8,1)}억[{v[1]}]", flush=True)
        for c in ("000320", "443060", "108670", "038500", "005090", "003200", "487570", "373220", "298040"):
            for r in con.execute("""SELECT c.corp_name, k.bsns_year, k.reprt_code, k.fs_div, k.da, k.da_src FROM fin_kpi k JOIN company c USING(corp_code)
                                    WHERE c.stock_code=? AND k.bsns_year='2026' AND k.reprt_code='11012'""", (c,)):
                print(f"  [표본] {r[0]} {r[1]} {r[2]} {r[3]}: {r[4] and round(r[4]/1e8,1)}억 [{r[5]}]", flush=True)
    elif a.job == "rawdump" and a.type == "상각비성격별대조":   # 2026-11-03 사용자 승인: 사이트 상각비 vs 주석 '비용의 성격별 분류' 감가상각비(원문 공시 금액) 전수 대조 — DART 0콜(보관 주석 사용)
        import json as _js, collections as _co, notes_v2 as _nv
        from common import ztext as _zt
        kpi = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")}
        tag = {(r[0], r[1], r[2], r[3]): r[4] for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, tag FROM da_xbrl WHERE status='ok'")}
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        seen, rows, nofs = set(), [], 0
        srcs = [("latest", "SELECT corp_code, rcept_no, report_nm, notes_j FROM notes_latest WHERE notes_j IS NOT NULL")]
        if con.execute("SELECT name FROM sqlite_master WHERE name='notes_annual'").fetchone():
            srcs.append(("annual", "SELECT corp_code, rcept_no, report_nm, secs_j FROM notes_annual WHERE secs_j IS NOT NULL"))
        for kind, sql in srcs:
            for cc, rn, rnm, blob in con.execute(sql).fetchall():
                try:
                    secs = _js.loads(_zt(blob) or "[]")
                except Exception:  # noqa
                    continue
                y, rc = _nv._report_key(rnm)
                if not (y and rc):
                    continue
                for s in secs:
                    if not __import__("re").search(r"비용의성격|성격별", s.get("t", "").replace(" ", "")):
                        continue
                    fs = s.get("fs")
                    if fs is None:
                        nofs += 1; continue
                    k = (cc, y, rc, fs)
                    if k in seen:
                        continue
                    # 10-30 이전에 보관된 주석은 표 안 '(단위: 천원)'을 못 읽어 unit=1로 저장된 경우가 있음(대림통상 2026 반기: 1,965,920천원 → 0.02억) → 표 안 단위 문구로 보정
                    tbls = [dict(b["tbl"], unit=(_nv._tbl_unit(b["tbl"]["rows"]) or 1) if (b["tbl"].get("unit") or 1) == 1 else b["tbl"]["unit"]) for b in s.get("blocks", []) if "tbl" in b]
                    v = next((x for x in (_nv._da_from_nature(t, rc != "11011") for t in tbls) if x), None)
                    if not v:
                        continue
                    seen.add(k)
                    kd, ks = kpi.get(k, (None, None))
                    rows.append((k, v, kd, ks, kind))
        st = _co.Counter(); bad = []
        for k, v, kd, ks, kind in rows:
            src = (ks or "(없음)").split(":")[0]
            if not kd:
                st[(src, "사이트 상각비 없음")] += 1; continue
            d = (kd - v) / v
            c = "일치(±1%)" if abs(d) <= 0.01 else ("사이트가 큼" if d > 0 else "사이트가 작음")
            st[(src, c)] += 1
            if c != "일치(±1%)":
                bad.append((abs(d), k, v, kd, ks, kind))
        print(f"[성격별대조] 성격별 분류 표에서 상각비를 읽은 행 {len(rows)} · 연결/별도 구분 없는 절 {nofs}개 제외", flush=True)
        for src in sorted({s for s, _ in st}):
            tot = sum(n for (s, _), n in st.items() if s == src)
            print(f"    {src}: 계 {tot} · " + " · ".join(f"{c} {st[(src, c)]}" for c in ("일치(±1%)", "사이트가 큼", "사이트가 작음", "사이트 상각비 없음") if st[(src, c)]), flush=True)
        xb = _co.Counter()
        for d, k, v, kd, ks, kind in bad:
            if ks == "da_xbrl":
                t = tag.get(k) or ""
                xb[(t.split("|감가")[-1] if "|감가" in t else "합산태그" if "DepreciationAndAmortisation" in t else "?", "큼" if kd > v else "작음")] += 1
        print(f"[성격별대조] XBRL 경로 어긋남의 감가상각비 구성별: {dict(xb)}", flush=True)
        # 2026-11-04: 성격별 표 파서가 일부 회사에서 엉뚱한 행(판관비 안 상각비 등)을 집어 수십 배 차이가 나는 경우가 섞임 → 의미 있는 구간만 출력
        #   ① 사이트가 작음(빠진 항목 의심) 전부 ② 사이트가 1~30% 큼(이중계상·영업외 상각 의심) 상위 60 ③ 30% 초과 큼은 개수만
        sm = sorted([b for b in bad if b[3] < b[2]], key=lambda x: -x[0])
        md = sorted([b for b in bad if b[3] > b[2] and b[0] <= 0.30], key=lambda x: -x[0])
        print(f"[성격별대조] 사이트가 작음 {len(sm)} · 사이트가 1~30% 큼 {len(md)} · 30% 넘게 큼 {sum(1 for b in bad if b[3] > b[2] and b[0] > 0.30)}", flush=True)
        for d, k, v, kd, ks, kind in sm + md[:60]:
            print(f"  {'작음' if kd < v else '큼'} {nm.get(k[0], k[0])} {k[1]} {k[2]} {k[3]}: 사이트 {kd/1e8:,.1f}억[{ks}] vs 성격별 {v/1e8:,.1f}억({kind}) {(kd-v)/v*100:+.1f}% [{tag.get(k, '')}]", flush=True)
        for d, k, v, kd, ks, kind in []:
            print(f"  {nm.get(k[0], k[0])} {k[1]} {k[2]} {k[3]}: 사이트 {kd/1e8:,.1f}억[{ks}] vs 성격별 {v/1e8:,.1f}억({kind}) {(kd-v)/v*100:+.1f}% [{tag.get(k, '')}]", flush=True)
        for c in ("487570", "373220", "298040", "003200", "005090"):
            cc = con.execute("SELECT corp_code FROM company WHERE stock_code=?", (c,)).fetchone()
            for k, v, kd, ks, kind in rows:
                if cc and k[0] == cc[0]:
                    print(f"  [표본] {nm.get(k[0])} {k[1]} {k[2]} {k[3]}: 사이트 {kd and round(kd/1e8,1)}억[{ks}] vs 성격별 {v/1e8:,.1f}억 [{tag.get(k, '')}]", flush=True)
    elif a.job == "rawdump" and a.type.startswith("상각비재계산"):   # 2026-11-03 사용자 '바로잡아보자': XBRL 경로 상각비를 감가상각비 구성 확인 규칙으로 재계산(DART 보고서당 1콜) — '상각비재계산200' = 표본 200건만
        import da_xbrl as _dx
        _n = a.type[len("상각비재계산"):]
        _m = _n.strip("RAX")
        _dx.redo_rou(con, limit=int(_m) if _m.isdigit() else None, only_rou=_n.startswith("R"),
                     only_amort=_n.startswith("A"), only_infl=("redo" if _n.startswith("XR") else _n.startswith("X")))   # 'X' = 차원없는 합계 부풀림 의심 행(2026-11-10)   # '상각비재계산R' = 사용권 더한 행만, 'A' = 무형을 따로 더한 '감가구성미확인' 행만(2026-11-10 대동) 재검사
        for r in con.execute("SELECT bsns_year, reprt_code, fs_div, da, ebitda, da_src FROM fin_kpi WHERE corp_code=(SELECT corp_code FROM company WHERE stock_code='005090') ORDER BY bsns_year, reprt_code, fs_div"):
            print(f"  [SGC에너지] {r[0]} {r[1]} {r[2]}: 상각비 {r[3] and round(r[3]/1e8,1)}억 · EBITDA {r[4] and round(r[4]/1e8,1)}억 · {r[5]}", flush=True)
    elif a.job == "rawdump" and a.type.startswith("기간열수정"):   # 2026-11-09 사용자 '규칙 수정 해봐': 변동표 기간 열(당기/전기) 오독 — '기간열수정' 목록만, '기간열수정적용' 반영. DART 0콜
        import notes_v2 as _nv
        _nv.rebuild_period_fix(con, apply=a.type.endswith("적용"), show=60)
    elif a.job == "rawdump" and a.type == "정확도점검":   # 2026-11-12 사용자 '정확도 개선 정도를 쉬운 지표로': 11-09 첫 판정 때와 같은 조건(2025+, 사이트 상각비 > 주석 직접값×1.05) 행 수(DART·AI 0)
        rows = con.execute("""SELECT k.bsns_year, k.reprt_code, k.da, d.da, k.da_src FROM fin_kpi k JOIN da_direct d USING(corp_code, bsns_year, reprt_code, fs_div)
                              WHERE d.da > 0 AND k.da > 0 AND k.bsns_year >= '2025' AND d.rcept_no IS NOT NULL AND d.rcept_no NOT LIKE '%:%'""").fetchall()
        import collections as _co
        tot = len(rows); over = [r for r in rows if r[2] > r[3] * 1.05]
        b = _co.Counter("5~20%" if r[2] <= r[3] * 1.2 else "20~100%" if r[2] <= r[3] * 2 else "2배+" for r in over)
        src = _co.Counter((r[4] or "-").split(":")[0] for r in rows)
        print(f"[정확도점검] 2025+ 사이트·주석 직접값 비교 가능 {tot:,}행 · 사이트가 5% 넘게 큼 {len(over):,}행({len(over)/max(tot,1)*100:.1f}%) · 폭 {dict(b)}", flush=True)
        print(f"[정확도점검] 사이트 상각비 출처 {dict(src)}", flush=True)
        n_ai = con.execute("SELECT COUNT(*) FROM fin_kpi WHERE da_src='da_ai_verify'").fetchone()[0]
        n_x = con.execute("SELECT COUNT(*) FROM da_xbrl WHERE tag LIKE '%X재구성%'").fetchone()[0]
        print(f"[정확도점검] AI 원문 판정 반영 {n_ai}행 · XBRL 재구성 {n_x}행", flush=True)
        # 2026-11-12 사용자 '돌려봐': 남은 의심행을 ①AI 판정됨(사이트 맞음/틀림/판단불가) ②미판정으로 나누고, 판정된 행의 '실제 오류 비율'(폭 구간별)로 미판정 행의 실제 오류 수를 추정
        def _band(site, alt):
            g = site / alt - 1
            return "5~20%" if g <= 0.2 else "20~100%" if g <= 1 else "2배+"
        av = {}
        try:
            for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, site_val, alt_val, ai_val, verdict, reason FROM ai_verify WHERE field='da'"):
                av[r[:4]] = r[4:]
        except Exception:  # noqa
            pass
        rate = _co.defaultdict(lambda: [0, 0, 0])      # 구간 → [사이트 틀림, 사이트 맞음, 판단불가]
        def _tg(rs):
            rs = str(rs or "")
            return "근거확인" if rs.startswith(("[원문확인]", "[근거확인v2]")) else "근거불일치" if rs.startswith("[근거불일치]") else "구판정"
        for (site, alt, aiv, vd, rs) in av.values():
            if not site or not alt or site <= alt * 1.05:
                continue
            k = _band(site, alt)
            if _tg(rs) != "근거확인":                       # 오류율은 원문 근거가 확인된 판정만으로(근거 없는 AI값은 신뢰 안 함)
                continue
            if aiv is None or vd in ("판단불가", "응답오류"):
                rate[k][2] += 1
            elif abs(aiv - site) <= site * 0.01:
                rate[k][1] += 1
            else:
                rate[k][0] += 1
        for k in ("5~20%", "20~100%", "2배+"):
            w, ok, un = rate[k]; d = w + ok
            print(f"[정확도점검] 판정표본 {k}: 사이트 틀림 {w} · 사이트 맞음 {ok} · 판단불가 {un} → 실제 오류율 {w/max(d,1)*100:.0f}%", flush=True)
        rows2 = con.execute("""SELECT k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, k.da, d.da FROM fin_kpi k JOIN da_direct d USING(corp_code, bsns_year, reprt_code, fs_div)
                               WHERE d.da > 0 AND k.da > 0 AND k.bsns_year >= '2025' AND d.rcept_no IS NOT NULL AND d.rcept_no NOT LIKE '%:%' AND k.da > d.da * 1.05""").fetchall()
        cls = _co.Counter(); est = 0.0; unj = _co.Counter()
        for r in rows2:
            _a = av.get(r[:4])
            if _a:
                site, alt, aiv, vd, rs = _a
                if aiv is None or vd in ("판단불가", "응답오류"):
                    cls["판정됨·판단불가"] += 1
                elif abs(aiv - r[4]) <= r[4] * 0.01:
                    cls["판정됨·사이트 맞음(주석 직접값이 불완전)"] += 1
                else:
                    cls["판정됨·AI값과 다름(미반영)·" + _tg(rs) + ("·판정후 사이트값 바뀜" if site and abs(site - r[4]) > r[4] * 0.005 else "")] += 1
            else:
                k = _band(r[4], r[5]); unj[k] += 1
                w, ok, un = rate[k]; est += w / max(w + ok, 1)
        cls["미판정"] = sum(unj.values())
        print(f"[정확도점검] 의심 {len(rows2):,}행 분류 {dict(cls)} · 미판정 폭 {dict(unj)}", flush=True)
        print(f"[정확도점검] 미판정 중 실제 오류 추정 약 {est:,.0f}행(구간별 판정표본 오류율 적용)", flush=True)
    elif a.job == "rawdump" and a.type == "보증스캔":   # 2026-11-18 사용자 '진행해': CP·전단채 평가서 본문의 보증·매입보장 문구 수집(NICE인프라 신한은행 보증 CP처럼 평가대상 이름에 표시 없는 경우) — 금감원 PDF, AI 0
        import rating_guar
        cc = None
        if a.codes:
            cc = {r[0] for r in con.execute(f"SELECT corp_code FROM company WHERE corp_code IN ({','.join('?' * len(a.codes))}) OR stock_code IN ({','.join('?' * len(a.codes))})", (*a.codes, *a.codes))}
        rating_guar.scan(con, corp_codes=cc, limit=a.limit)
    elif a.job == "rawdump" and a.type in ("fn_ai", "fn_ai_dry"):   # 2026-11-19 사용자 승인 ②: 당사 양식 각주 변동 사유(Haiku, 주석 인용 필수, 예산 FN_AI_BUDGET 기본 35달러)
        import os as _os                                             # 2026-11-27 사용자 '샘플 30개 먼저': --force = 보류 해제(수동 실행만), --model sonnet/haiku, --limit N = 등급 보유사 무작위 표본
        if a.force:
            _os.environ["FN_AI_ENABLED"] = "1"
        _mm = {"sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-4-5", "haiku55": "claude-haiku-5-5", "opus": "claude-opus-4-8"}   # 2026-12-05 퇴역 모델 교체
        if a.model and a.model != "sonnet" or a.force:
            _os.environ["FN_AI_MODEL"] = _mm.get(a.model, a.model)
        __import__("fn_ai").run(con, limit=a.limit, codes=set(ccs) if a.codes else None, dry=(a.type == "fn_ai_dry"), sample=bool(a.force and a.limit and not a.codes))
    elif a.job == "rawdump" and a.type in ("audit_mezz", "audit_mezz_dry"):   # 2026-12-05 사용자 승인 ③ 파일럿: 정기보고서 없는 비상장사 감사보고서 주석 → 사채·메자닌 잔액(Haiku, 예산 AUDIT_MEZZ_BUDGET 기본 5달러)
        import os as _os
        if a.model and a.model != "sonnet":
            _os.environ["AUDIT_MEZZ_MODEL"] = {"haiku": "claude-haiku-4-5", "sonnet": "claude-sonnet-5-5", "haiku55": "claude-haiku-5-5"}.get(a.model, a.model)
        import audit_mezz
        _mm = __import__("summarize").MODELS.get(a.model, a.model) if a.model else None
        audit_mezz.run(con, limit=a.limit, codes=set(ccs) if a.codes else None, dry=(a.type == "audit_mezz_dry"), model=_mm)   # 2026-12-08 --model haiku55 등
    elif a.job == "rawdump" and a.type == "거래소공시재스캔":   # 2026-11-19 상장유지 위험 뱃지: 최근 1년 거래소공시(pblntf_ty=I) 이벤트 보강
        import delta as _dl
        _dl.rescan_krx(days=a.limit or 365)
    elif a.job == "rawdump" and a.type in ("신종잔액", "신종잔액점검"):   # 2026-11-19: 재무상태표에 신종자본증권 줄이 없는 회사 — 정기보고서 「신종자본증권 미상환 잔액」 표(단위 문구 포함)로 잔액 채움. 점검은 출력만
        __import__("hybrid_out").run(con, year0=a.year - 2, codes=set(ccs) if a.codes else None, limit=a.limit, dry=(a.type == "신종잔액점검"))
    elif a.job == "rawdump" and a.type == "영구채점검":   # 2026-11-19 사용자 '영구채는 테스트부터': 자본 분류 영구CB·후순위채 중 이름에 신종·영구가 없어 못 잡는 것과 조건부자본증권 규모를 표본으로 측정(DB 변경 없음)
        import financials as _fi, re as _re2, random as _rd
        from common import dart_get as _dg
        nm = {r[0]: (r[1], r[2] or "") for r in con.execute("SELECT corp_code, corp_name, market FROM company")}
        # A. 재무상태표 자본 구간(부채총계 뒤 ~ 자본총계)의 사채·전환·교환·후순위 계정 — 이름에 신종·영구가 없는 것
        hy_seen = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fin_raw WHERE bsns_year>='2024' AND (account_nm LIKE '%신종%' OR account_nm LIKE '%영구%' OR account_nm LIKE '%하이브리드%')")}
        cand = {}
        for cc, y in con.execute("SELECT corp_code, MAX(bsns_year) FROM fin_raw WHERE reprt_code='11011' AND sj_div='BS' GROUP BY corp_code").fetchall():
            for fs in ("CFS", "OFS"):
                rows = [dict(r) for r in con.execute("SELECT account_nm, account_id, thstrm_amount, ord FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND sj_div='BS' ORDER BY ord", (cc, y, fs))]
                if not rows:
                    continue
                o = {_fi._norm_nm(r["account_nm"]): r["ord"] for r in rows if r["ord"] is not None}
                o_tl, o_te = o.get("부채총계"), o.get("자본총계")
                if o_tl is None or o_te is None or o_te <= o_tl:
                    continue
                for r in rows:
                    an = _fi._norm_nm(r["account_nm"]); od = r["ord"]
                    if od is None or not (o_tl < od <= o_te) or not r["thstrm_amount"]:
                        continue
                    if _re2.search(r"사채|전환|교환|후순위|채권|증권", an) and not _fi._HY_NM.search(an) and not _re2.search(r"자기주식|주식발행|출자|지분|우선주", an):
                        cand.setdefault(cc, []).append((y, fs, r["account_nm"], r["thstrm_amount"]))
                break
        print(f"[영구채] A. 자본 구간에 사채·전환·교환·후순위 이름 계정(신종·영구 아님) {len(cand)}사", flush=True)
        for cc, L in list(cand.items())[:60]:
            print(f"[영구채]    {nm.get(cc, (cc,))[0]} {nm.get(cc, ('', ''))[1]}: " + " / ".join(f"{y} {fs} {an} {amt / 1e8:,.0f}억" for y, fs, an, amt in L[:3]), flush=True)
        # B. A 후보 + 신종 흔적 없는 상장사 무작위 표본에 DART 정형 API(신종자본증권 미상환 잔액) 1콜씩 → 표에 금액이 있으면 '놓친 회사'
        _rd.seed(7)
        listed = [c for c, (n, m) in nm.items() if m in ("KOSPI", "KOSDAQ") and c not in hy_seen and c not in cand]
        sample = list(cand)[:60] + _rd.sample(listed, min(60, len(listed)))
        miss = []
        for cc in sample:
            api_cc = cc[1:] if cc.startswith("U") else cc
            try:
                js = _dg("newCaplScritsNrdmpBlce", corp_code=api_cc, bsns_year=str(a.year - 1), reprt_code="11011")
            except Exception as e:  # noqa
                print(f"[영구채]    API 실패 {nm.get(cc, (cc,))[0]} {str(e)[:60]}", flush=True); continue
            tot = next((r.get("sm") for r in js.get("list", []) if (r.get("remndr_exprtn2") or "").replace(" ", "") == "합계"), None)
            v = float(str(tot).replace(",", "")) if tot and str(tot).replace(",", "").isdigit() else 0.0
            if v > 0:
                miss.append((cc, v))
                print(f"[영구채]    놓침: {nm.get(cc, (cc,))[0]} — 표상 {v / 1e8:,.0f}억 · 재무제표 흔적 {'A후보' if cc in cand else '없음'} · 계정 {cand.get(cc, [('', '', '-', 0)])[0][2]}", flush=True)
        print(f"[영구채] B. 표본 {len(sample)}사(A 후보 {min(60, len(cand))} + 흔적 없는 상장사 {len(sample) - min(60, len(cand))}) 중 미상환 잔액 표에 금액 있는데 못 잡은 회사 {len(miss)}사", flush=True)
        # C. 조건부자본증권: 금융지주·은행·보험·증권(재무제표에 신종 흔적 있는 금융업) 표본에 정형 API(조건부자본증권 미상환 잔액) → 재무상태표 신종 줄과 비교
        fin = [r[0] for r in con.execute("SELECT corp_code FROM company WHERE market IN ('KOSPI','KOSDAQ') AND (induty_code LIKE '64%' OR induty_code LIKE '65%' OR induty_code LIKE '66%')")]
        fin = [c for c in fin if c in hy_seen][:40]
        n_c = 0
        for cc in fin:
            api_cc = cc[1:] if cc.startswith("U") else cc
            try:
                js = _dg("cndlCaplScritsNrdmpBlce", corp_code=api_cc, bsns_year=str(a.year - 1), reprt_code="11011")
            except Exception as e:  # noqa
                print(f"[영구채]    조건부 API 실패 {nm.get(cc, (cc,))[0]} {str(e)[:60]}", flush=True); continue
            tot = next((r.get("sm") for r in js.get("list", []) if (r.get("remndr_exprtn2") or "").replace(" ", "") == "합계"), None)
            v = float(str(tot).replace(",", "")) if tot and str(tot).replace(",", "").isdigit() else 0.0
            try:
                k = con.execute("SELECT hybrid_eq, hybrid_note FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div='CFS'", (cc, str(a.year - 1))).fetchone()
            except Exception:  # noqa
                k = None
            if v > 0:
                n_c += 1
            print(f"[영구채]    조건부 {nm.get(cc, (cc,))[0]}: 표 {v / 1e8:,.0f}억 · 재무상태표 신종 줄 {(k[0] / 1e8 if k and k[0] else 0):,.0f}억 {(k[1] or '') if k else ''}", flush=True)
        print(f"[영구채] C. 금융업 표본 {len(fin)}사 중 조건부자본증권 잔액 있음 {n_c}사", flush=True)
    elif a.job == "rawdump" and a.type == "신종공시":   # 2026-11-19: 잔액이 재무상태표에 없는 회사(풀무원식품 포함 150건) — DART 정기보고서 '신종자본증권 미상환 잔액'(newCaplScritsNrdmpBlce) 원자료 확인(--codes 필수). --limit를 주면 이어서 fn_ai 표본 실행
        from common import dart_get as _dg
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        for cc in (ccs if a.codes else []):
            api_cc = cc[1:] if cc.startswith("U") else cc
            for y, rc in ((a.year - 1, "11011"), (a.year - 2, "11011"), (a.year, "11014")):
                try:
                    js = _dg("newCaplScritsNrdmpBlce", corp_code=api_cc, bsns_year=str(y), reprt_code=rc)
                except Exception as e:  # noqa
                    print(f"[신종공시] {nm.get(cc, cc)} {y} {rc} 실패 {str(e)[:90]}", flush=True); continue
                rows = js.get("list", [])
                print(f"[신종공시] {nm.get(cc, cc)} {y} {rc}: status {js.get('status')} · {len(rows)}행", flush=True)
                for r in rows:
                    print("[신종공시]    " + " | ".join(f"{k}={v}" for k, v in r.items() if k not in ("corp_cls", "corp_code", "corp_name")), flush=True)
            for r in con.execute("SELECT bsns_year, reprt_code, fs_div, equity, borrowings, hybrid_eq, hybrid_dist, hybrid_src, hybrid_note, int_exp, int_src, interest_cover FROM fin_kpi WHERE corp_code=? AND bsns_year>=? ORDER BY fs_div, bsns_year, reprt_code", (cc, str(a.year - 2))):
                print(f"[신종공시]    KPI {tuple(r)}", flush=True)
        if a.limit:
            __import__("fn_ai").run(con, limit=a.limit)
    elif a.job == "rawdump" and a.type in ("신종SCE보정", "신종현황"):   # 2026-11-19 사용자 '누락 없도록': 분배금이 현금흐름표에 없고 자본변동표에만 있는 회사 — 자본변동표를 합계 열 기준으로 다시 받아(_sce_pick) KPI 재계산 + 전체 현황 출력
        import financials as _fi, collections as _co
        hyq = "(account_nm LIKE '%신종%' OR account_nm LIKE '%하이브리드%' OR account_nm LIKE '%영구채%' OR account_nm LIKE '%영구사채%' OR account_nm LIKE '%영구전환%' OR account_nm LIKE '%영구교환%')"
        y0 = str(a.year - 2)
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        cos = sorted({r[0] for r in con.execute(f"SELECT DISTINCT corp_code FROM fin_raw WHERE bsns_year>=? AND {hyq}", (y0,))})
        if a.codes:
            cos = [c for c in cos if c in set(ccs)]
        print(f"[신종] 최근 3개년 재무제표에 신종자본증권 흔적이 있는 회사 {len(cos)}사", flush=True)

        def _eval(cc, y, rc, fs):
            rows = [dict(r) for r in con.execute("SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, y, rc, fs))]
            if not rows:
                return None
            k = {}
            _fi._int_fallback(rows, k)
            return k
        if a.type == "신종SCE보정":
            tgt = []
            for cc in cos:
                for y, rc in con.execute("SELECT DISTINCT bsns_year, reprt_code FROM fin_raw WHERE corp_code=? AND bsns_year>=? AND COALESCE(rcept_no,'') NOT LIKE '%:전기'", (cc, y0)).fetchall():
                    ks = [k for k in (_eval(cc, y, rc, fs) for fs in ("CFS", "OFS")) if k]
                    if any(k.get("hybrid_src") == "SCE" or (k.get("hybrid_note") and "분배금" in k["hybrid_note"]) for k in ks):
                        tgt.append((cc, y, rc))
            cap = a.limit or 600
            print(f"[신종] 자본변동표 재수집 대상 {len(tgt)}기간(회사 {len({t[0] for t in tgt})}사) · 이번 실행 {min(len(tgt), cap)}기간", flush=True)
            n_ok = 0
            for cc, y, rc in tgt[:cap]:
                try:
                    _fi.fetch_fin_raw(con, cc, y, rc, prev=False)
                    _fi.build_kpi(con, cc, y, rc)
                    con.commit(); n_ok += 1
                except Exception as e:  # noqa
                    print(f"[신종] {nm.get(cc, cc)} {y} {rc} 실패 {str(e)[:80]}", flush=True)
            print(f"[신종] 재수집·재계산 {n_ok}기간", flush=True)
        # 현황: 회사별 최근 사업보고서 기준
        st, notes = _co.Counter(), _co.defaultdict(list)
        for cc in cos:
            yr = con.execute("SELECT MAX(bsns_year) FROM fin_raw WHERE corp_code=? AND reprt_code='11011' AND sj_div='BS'", (cc,)).fetchone()[0]
            if not yr:
                continue
            for fs in ("CFS", "OFS"):
                k = _eval(cc, yr, "11011", fs)
                if not k or not (k.get("hybrid_eq") or k.get("hybrid_dist") or k.get("hybrid_note")):
                    continue
                st["대상(회사×기준)"] += 1
                st["잔액 있음" if k.get("hybrid_eq") else "잔액 없음"] += 1
                st[f"분배금 {k.get('hybrid_src') or '없음'}"] += 1
                if k.get("hybrid_note"):
                    notes[k["hybrid_note"]].append(f"{nm.get(cc, cc)}({fs})")
        print("[신종] 현황 " + " · ".join(f"{k} {v}" for k, v in st.items()), flush=True)
        for t, v in notes.items():
            print(f"[신종] 안내 '{t}' {len(v)}건: " + ", ".join(v), flush=True)
    elif a.job == "rawdump" and a.type == "신종SCE":   # 2026-11-19: 재무상태표에 신종자본증권 줄이 없는 회사(SK텔레콤·한전·CJ대한통운 등) — 자본변동표 열(account_detail)에 신종 잔액이 있는지 DART 원자료 확인(--codes 필수)
        import financials as _fi, re as _re2
        hy = _re2.compile(r"신종|하이브리드|영구채|영구사채|영구전환|Hybrid|Perpetual", _re2.I)
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        for cc in (ccs if a.codes else []):
            for fs in ("CFS", "OFS"):
                try:
                    lst = _fi._fetch_list(cc, a.year - 1, "11011", fs)
                except Exception as e:  # noqa
                    print(f"[신종SCE] {nm.get(cc, cc)} {fs} 실패 {str(e)[:80]}", flush=True); continue
                sce = [r for r in lst if r.get("sj_div") == "SCE"]
                det = sorted({(r.get("account_detail") or "") for r in sce})
                print(f"[신종SCE] {nm.get(cc, cc)} {a.year - 1} {fs}: 전체 {len(lst)}행 · SCE {len(sce)}행 · 열(account_detail) {len(det)}종 · 키 {sorted(sce[0].keys()) if sce else '-'}", flush=True)
                for d in det:
                    print(f"[신종SCE]    열: {d}", flush=True)
                for r in sce:
                    if hy.search((r.get("account_detail") or "") + (r.get("account_nm") or "") + (r.get("account_id") or "")) and (r.get("thstrm_amount") or "").strip() not in ("", "-", "0"):
                        print(f"[신종SCE]    {r.get('account_nm')} | {r.get('account_detail')} | 당기 {r.get('thstrm_amount')} | 전기 {r.get('frmtrm_amount')} | {r.get('account_id')} | ord {r.get('ord')}", flush=True)
                for r in lst:
                    if r.get("sj_div") == "BS" and _re2.search(r"자본", r.get("account_nm") or "") and not _re2.search(r"부채", r.get("account_nm") or ""):
                        print(f"[신종SCE]    BS {r.get('account_nm')} = {r.get('thstrm_amount')} ({r.get('account_id')})", flush=True)
    elif a.job == "rawdump" and a.type == "신종점검":   # 2026-11-19 사용자 '누락 없도록 꼼꼼하게': 신종자본증권 관련 계정명 전수(재무상태표 잔액·현금흐름표 분배금·자본변동표) vs 현재 규칙이 잡는 것
        import financials as _fi, collections as _co, re as _re2
        broad = _re2.compile(r"신종|하이브리드|영구채|영구사채|영구전환|영구교환|영구후순위|조건부자본|상각형|hybrid|perpetual", _re2.I)
        nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        cnt, ex, hit = _co.Counter(), {}, {}
        for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, sj_div, account_id, account_nm, thstrm_amount FROM fin_raw WHERE thstrm_amount IS NOT NULL AND thstrm_amount != 0"):
            an = _fi._norm_nm(r["account_nm"])
            if not broad.search(an) and not broad.search(r["account_id"] or ""):
                continue
            k = (r["sj_div"], an)
            cnt[k] += 1
            ex.setdefault(k, set()).add(r["corp_code"])
            if r["sj_div"] == "CF":
                hit[k] = bool(_fi._HYBRID_RE.search(an) and not _fi._HYBRID_EX.search(an))
            elif r["sj_div"] == "BS":
                hit[k] = bool(_fi._HYBRID_EQ_RE.search(an) and not _fi._HYBRID_EQ_EX.search(an))
        for sj in ("BS", "CF", "SCE", "IS", "CIS"):
            ks = sorted([k for k in cnt if k[0] == sj], key=lambda k: -len(ex[k]))
            print(f"[신종점검] === {sj}: 계정명 {len(ks)}종 ===", flush=True)
            for k in ks[:150]:
                cs = sorted(ex[k]); mark = {True: "O", False: "X"}.get(hit.get(k), "-")
                print(f"[신종점검] {sj} [{mark}] {k[1]} · {len(cs)}사 {cnt[k]}행 · 예: {', '.join(nm.get(c, c) for c in cs[:4])}", flush=True)
        # 잔액은 잡혔는데 분배금이 안 잡힌 회사(최근 사업보고서) — 현금흐름표의 배당·분배·이자 줄과 자본변동표 신종 줄을 그대로 출력
        miss = 0
        for cc, y in con.execute("SELECT corp_code, MAX(bsns_year) FROM fin_raw WHERE reprt_code='11011' AND sj_div='BS' GROUP BY corp_code").fetchall():
            for fs in ("CFS", "OFS"):
                rows = [dict(r) for r in con.execute("SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=?", (cc, y, fs))]
                if not rows:
                    continue
                k = {}
                _fi._int_fallback(rows, k)
                anyh = [r for r in rows if broad.search(_fi._norm_nm(r["account_nm"])) and r.get("thstrm_amount")]
                if not anyh or (k.get("hybrid_eq") and k.get("hybrid_dist")):
                    continue
                miss += 1
                if miss > 120:
                    continue
                print(f"[신종점검] 불완전 {nm.get(cc, cc)} {y} {fs}: 잔액 {k.get('hybrid_eq')} · 분배금 {k.get('hybrid_dist')}", flush=True)
                for r in rows:
                    an = _fi._norm_nm(r["account_nm"])
                    if r.get("thstrm_amount") and (broad.search(an) or (r["sj_div"] == "CF" and _re2.search(r"배당|분배", an))):
                        print(f"[신종점검]    {r['sj_div']} {r['account_nm']} = {r['thstrm_amount']:,.0f} ({r.get('account_id') or ''})", flush=True)
        print(f"[신종점검] 신종 흔적은 있는데 잔액·분배금 중 하나라도 못 잡은 (회사×기준) {miss}건", flush=True)
    elif a.job == "verify":   # 2026-11-20 사용자 결정: 하루 20사 원문 대조 — 정정·단위만 자동 보완, 나머지 승인 큐(dq 페이지). 매일 03:30 스케줄(worker)
        import verify as _vf
        _vf.run(con, n=a.limit or 20, codes=a.codes, dry=a.dry_run)
        try:                                 # 2026-12-31: 밤 작업(00:10)이 시간 때문에 못 끝낸 단계를 이어서 — 예전엔 catchup이 끊길 때마다 이 verify가 대기 중이라 이어하기가 늘 생략됐음
            import night
            _r = night.resume_line(con) if not (a.codes or a.dry_run) else None
            if _r:
                Path(__file__).resolve().with_name("continue.txt").write_text(_r, encoding="utf-8")
                print(f"[night] 못 끝낸 단계 이어하기 예약: {', '.join(night.leftover(con, night.now_kst().date().isoformat()))}", flush=True)
        except Exception as e:  # noqa
            print(f"[night] 이어하기 판단 실패: {e}", flush=True)
    elif a.job == "rawdump" and a.type == "배당":   # 2026-11-20 사용자 '배당률도 보여줘(작년 기준)': DART 정형 API alotMatter(배당에 관한 사항) 1콜/사 → 주당 현금배당금·현금배당수익률·배당성향 3개년 + 현재가 기준 수익률 출력(DB 변경 없음)
        from common import dart_get as _dg
        yr = str(a.year - 1)
        def _num(v):
            try:
                return float(str(v).replace(",", "").replace("%", "").strip())
            except Exception:  # noqa
                return None
        print(f"[배당] 사업연도 {yr} 사업보고서(11011) 기준 · 열: 회사|보통주 DPS(원) {yr}/{int(yr) - 1}/{int(yr) - 2}|공시 시가배당률(%)|배당성향(%)|현재가|현재가 기준 수익률(%)", flush=True)
        for cc, sc in pairs:
            api_cc = cc[1:] if cc.startswith("U") else cc
            nm = con.execute("SELECT corp_name FROM company WHERE corp_code=?", (cc,)).fetchone()[0]
            try:
                js = _dg("alotMatter", corp_code=api_cc, bsns_year=yr, reprt_code="11011")
            except Exception as e:  # noqa
                print(f"[배당]    {nm} API 실패 {str(e)[:60]}", flush=True); continue
            rows = js.get("list") or []
            def pick(se_pat, pref="보통주"):
                cand = [r for r in rows if se_pat in (r.get("se") or "").replace(" ", "")]
                r = next((r for r in cand if pref in (r.get("stock_knd") or "")), cand[0] if cand else None)
                return [(_num(r.get(k)) if r else None) for k in ("thstrm", "frmtrm", "lwfr")]
            dps, yld, pay = pick("주당현금배당금"), pick("현금배당수익률"), pick("현금배당성향")
            px = con.execute("SELECT close FROM price_daily WHERE stock_code=? ORDER BY dt DESC LIMIT 1", (sc,)).fetchone()
            px = px[0] if px else None
            cur_y = round(dps[0] / px * 100, 2) if dps[0] and px else None
            f = lambda L: "/".join("-" if v is None else (f"{v:,.0f}" if abs(v) >= 100 else f"{v:g}") for v in L)
            print(f"[배당]    {nm}|{f(dps)}|{f(yld)}|{f(pay)}|{px or '-'}|{cur_y if cur_y is not None else '-'}", flush=True)
    elif a.job == "rawdump" and a.type == "상각행":   # 2026-12-22 사용자 '4 계속해': 원문엔 유형자산 감가상각비 줄이 있는데 사이트 연결 상각비가 작은 회사(하나손해보험·한국도심공항) — 수집된 원본 행 덤프(DART·AI 0)
        for cc, sc in pairs:
            nm = con.execute("SELECT corp_name FROM company WHERE corp_code=?", (cc,)).fetchone()
            print(f"[상각행] ===== {nm[0] if nm else cc} ({cc}/{sc})", flush=True)
            for r in con.execute("SELECT bsns_year, reprt_code, fs_div, sj_div, COUNT(*), MAX(rcept_no) FROM fin_raw WHERE corp_code=? AND bsns_year>='2024' GROUP BY 1,2,3,4 ORDER BY 1 DESC,2,3,4", (cc,)):
                print(f"[상각행]   raw {r[0]}/{r[1]}/{r[2]}/{r[3]} {r[4]}행 rcept={r[5]}", flush=True)
            for r in con.execute("""SELECT bsns_year, reprt_code, fs_div, sj_div, ord, account_id, account_nm, thstrm_amount FROM fin_raw WHERE corp_code=? AND bsns_year>='2024'
                                    AND (account_nm LIKE '%상각%' OR account_id LIKE '%Depreciat%' OR account_id LIKE '%Amorti%') ORDER BY 1 DESC,2,3,4,5""", (cc,)):
                print(f"[상각행]   {r[0]}/{r[1]}/{r[2]}/{r[3]} #{r[4]} {r[5] or '-'} | {r[6]} | {r[7]}", flush=True)
            for r in con.execute("SELECT bsns_year, reprt_code, fs_div, da, da_src, op_income, ebitda, rcept_no FROM fin_kpi WHERE corp_code=? AND bsns_year>='2024' ORDER BY 1 DESC,2,3", (cc,)):
                print(f"[상각행]   kpi {r[0]}/{r[1]}/{r[2]} da={r[3]} src={r[4]} op={r[5]} ebitda={r[6]} rcept={r[7]}", flush=True)
            for tbl in ("da_xbrl", "da_notes", "da_direct"):
                try:
                    for r in con.execute(f"SELECT * FROM {tbl} WHERE corp_code=? AND bsns_year>='2024'", (cc,)):
                        print(f"[상각행]   {tbl} {tuple(r)}"[:300], flush=True)
                except Exception as e:  # noqa
                    print(f"[상각행]   {tbl} 오류 {e}", flush=True)
    elif a.job == "rawdump" and a.type == "시세요약":   # 2026-11-19: 시세 재수집 없이 price_summary만 다시 계산(52주 고저 기준 변경 등 정의 변경 시)
        import prices as _pr
        n = 0
        for cc, sc in corp_pairs(con):
            try:
                _pr.build_summary(con, sc); n += 1
            except Exception as e:  # noqa
                print(f"[시세요약] {sc} 실패 {str(e)[:80]}", flush=True)
        print(f"[시세요약] 재계산 {n:,}종목", flush=True)
    elif a.job == "rawdump" and a.type == "차입점검":   # 2026-11-19 사용자 '총차입금 매칭이 우선': 전 회사 최근 연간 BS의 차입성 줄 vs 총차입금에 들어간 줄 전수 대조
        import financials as _fi, collections as _co, re as _re2
        broad = _re2.compile(r"(차입|사채|리스부채|유동성장기부채|어음|전자단기)")
        nm = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, corp_name, stock_code FROM company")}
        keys = con.execute("""SELECT corp_code, MAX(bsns_year) y FROM fin_raw WHERE reprt_code='11011' AND sj_div='BS' GROUP BY corp_code""").fetchall()
        dropped, used, dbl, mism, nocand = _co.Counter(), _co.Counter(), [], [], 0
        ex_dropped = {}
        for cc, y in keys:
            fs = "CFS" if con.execute("SELECT 1 FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div='CFS' AND sj_div='BS' LIMIT 1", (cc, y)).fetchone() else "OFS"
            rows = [dict(r) for r in con.execute("SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND sj_div='BS'", (cc, y, fs))]
            items = _fi.borrow_items(rows)
            inn = {(i["nm"], i["amt"]) for i in items}
            cands = [(_fi._norm_nm(r["account_nm"]), r["thstrm_amount"]) for r in rows if r.get("thstrm_amount") and broad.search(_fi._norm_nm(r["account_nm"]))]
            if not cands:
                nocand += 1
            for n_, v in cands:
                if (n_, v) not in inn:
                    dropped[n_] += 1
                    ex_dropped.setdefault(n_, (nm.get(cc, ("?", None))[0], y, fs, round(v / 1e8, 1)))
            for i in items:
                used[i["nm"]] += 1
            names = [i["nm"] for i in items]
            for n_ in names:
                if "및" in n_ or _re2.search(r"(합계|총계)", n_):
                    parts = [p for p in _re2.split(r"및|합계|총계", n_) if p]
                    if any(any(p and p in m and m != n_ for p in parts) for m in names):
                        dbl.append((nm.get(cc, ("?",))[0], y, fs, n_, [(m, round(i["amt"] / 1e8, 1)) for m, i in zip(names, items)]))
                        break
            k = con.execute("SELECT borrowings FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=?", (cc, y, fs)).fetchone()
            tot = sum(i["amt"] for i in items) if items else 0
            if k and k[0] is not None and abs((k[0] or 0) - tot) > 1e6:
                mism.append((nm.get(cc, ("?",))[0], y, fs, round((k[0] or 0) / 1e8, 1), round(tot / 1e8, 1)))
        print(f"[차입점검] 회사 {len(keys):,} · 후보 없는 회사 {nocand:,} · 제외된 줄 이름 {len(dropped):,}종 {sum(dropped.values()):,}행 · KPI≠세부합 {len(mism):,}사 · '및/합계' 줄과 구성 줄 동시 포함(중복 의심) {len(dbl):,}사", flush=True)
        for n_, c in dropped.most_common(80):
            print(f"[차입점검] 제외 {c:4d}  {n_}  예) {ex_dropped[n_]}", flush=True)
        for n_, c in used.most_common(60):
            print(f"[차입점검] 포함 {c:4d}  {n_}", flush=True)
        for x in dbl[:40]:
            print(f"[차입점검] 중복의심 {x}", flush=True)
        for x in mism[:30]:
            print(f"[차입점검] KPI불일치 {x}", flush=True)
        # 2차(2026-11-19): '총액'·'유동성대체부분'·'비유동성부분' 표기 회사와, 포함된 '및' 줄 바로 뒤(ord)에 구성 줄이 따라오는 회사 — 이중 계상 여부 눈으로 확인용(순번·부호 포함)
        shown = 0
        for cc, y in keys:
            if shown >= 24: break
            fs = "CFS" if con.execute("SELECT 1 FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div='CFS' AND sj_div='BS' LIMIT 1", (cc, y)).fetchone() else "OFS"
            rows = [dict(r) for r in con.execute("SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND sj_div='BS' ORDER BY ord", (cc, y, fs))]
            cand = [(r.get("ord"), _fi._norm_nm(r["account_nm"]), round((r["thstrm_amount"] or 0) / 1e8, 1)) for r in rows if r.get("thstrm_amount") and broad.search(_fi._norm_nm(r["account_nm"]))]
            names = [c[1] for c in cand]
            hit = any("총액" in n_ or "유동성대체" in n_ or "비유동성부분" in n_ for n_ in names)
            if not hit:
                items = _fi.borrow_items(rows); inn = [i["nm"] for i in items]
                for n_ in inn:
                    if "및" in n_:
                        parts = [p for p in _re2.split(r"및", _re2.sub(r"\(.*?\)|유동성|비유동성|유동|비유동|단기|장기", "", n_)) if len(p) >= 2]
                        if any(any(p in m and m != n_ for p in parts) for m in inn):
                            hit = True; break
            if hit:
                shown += 1
                tot = sum(i["amt"] for i in _fi.borrow_items(rows)) / 1e8
                print(f"[차입점검] 구조확인 {nm.get(cc,('?',))[0]} {y} {fs} 총차입금 {tot:,.1f} 후보(순번,이름,억): {cand}", flush=True)
        if a.codes:
            for cc in ccs:
                for y, fs in con.execute("SELECT DISTINCT bsns_year, fs_div FROM fin_raw WHERE corp_code=? AND reprt_code='11011' AND sj_div='BS' ORDER BY bsns_year DESC LIMIT 4", (cc,)):
                    rows = [dict(r) for r in con.execute("SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND sj_div='BS'", (cc, y, fs))]
                    print(f"[차입점검] {nm.get(cc,('?',))[0]} {y} {fs} 후보: {[(_fi._norm_nm(r['account_nm']), round(r['thstrm_amount']/1e8,1)) for r in rows if r.get('thstrm_amount') and broad.search(_fi._norm_nm(r['account_nm']))]}", flush=True)
                    print(f"[차입점검]   포함: {[(i['nm'], round(i['amt']/1e8,1), i['cur']) for i in _fi.borrow_items(rows)]}", flush=True)
    elif a.job == "rawdump" and a.type == "분할점검":   # 2026-11-18 사용자: SK하이닉스 52주 최고 2,943,380원(소수점) — 수정주가 배율 오검출 범위 확인(DART·KRX·AI 0콜)
        import prices as _pr, math
        old = lambda r, pr: abs(pr / r - 1) < 0.25
        codes = [r[0] for r in con.execute("SELECT DISTINCT stock_code FROM _krx_latest")]
        nm = {r[0]: r[1] for r in con.execute("SELECT stock_code, corp_name FROM company WHERE stock_code IS NOT NULL")}
        n_old = n_new = 0; drop = []; keep = []
        for sc in codes:
            o = _pr.split_factors(con, sc, rule=old); n = _pr.split_factors(con, sc)
            n_old += len(o); n_new += len(n)
            ns = {d for d, _ in n}
            for d, r in o:
                (keep if d in ns else drop).append((sc, nm.get(sc, "?"), d, round(r, 4)))
        aff = len({x[0] for x in drop})
        print(f"[분할점검] 종목 {len(codes):,} · 예전 규칙 배율 {n_old:,}건 · 새 규칙 {n_new:,}건 · 빠지는 오검출 {len(drop):,}건({aff:,}종목)", flush=True)
        for x in keep[:60]:
            print(f"[분할점검] 유지 {x}", flush=True)
        for x in sorted(drop, key=lambda x: -abs(math.log(x[3])))[:60]:
            print(f"[분할점검] 제외 {x}", flush=True)
        import collections as _co
        bk = _co.Counter("<2%" if abs(x[3] - 1) < 0.02 else "2~5%" if abs(x[3] - 1) < 0.05 else "5~9%" if abs(math.log(x[3])) < math.log(1.09) else "9%↑" for x in drop)
        print(f"[분할점검] 제외 배율 크기별 {dict(bk)}", flush=True)
        for x in [x for x in drop if abs(math.log(x[3])) >= math.log(1.09)][:40]:
            px = {r[0]: r[1] for r in con.execute("SELECT dt, close FROM price_daily WHERE stock_code=? AND dt<=? ORDER BY dt DESC LIMIT 2", (x[0], x[2]))}
            print(f"[분할점검] 제외(9%↑) {x} 종가 {px}", flush=True)
        for sc in ("000660", "005930"):
            o = _pr.split_factors(con, sc, rule=old)
            cum = 1.0
            for _, r in o: cum *= r
            print(f"[분할점검] {sc} 예전 배율 {len(o)}건 누적 {cum:.4f} {o[:20]}", flush=True)
            print(f"[분할점검] {sc} 새 배율 {_pr.split_factors(con, sc)}", flush=True)
            rows = _pr.adjusted_rows(con, sc, since="2025-11-17")
            hi = max(rows, key=lambda x: x["high"] or 0) if rows else None
            print(f"[분할점검] {sc} 새 규칙 52주 최고 {hi['high'] if hi else None} ({hi['dt'] if hi else None}) · 최근 {[(x['dt'], x['close']) for x in rows[-3:]]}", flush=True)
    elif a.job == "rawdump" and a.type == "3Q현황":   # 2026-11-14 사용자 '진행상황': 2026 3Q 반영·상각비 채움 현황(DART·AI 0)
        import collections as _co
        st = con.execute("SELECT bsns_year||' '||reprt_code, status, COUNT(*) FROM periodic_new GROUP BY 1,2 ORDER BY 1,2").fetchall()
        print(f"[3Q현황] 새 정기보고서 처리 {[tuple(r) for r in st]}", flush=True)
        for r in con.execute("""SELECT p.status, c.corp_name, c.stock_code, c.market, p.rcept_dt, p.report_nm, p.tries FROM periodic_new p LEFT JOIN company c USING(corp_code)
                                WHERE p.bsns_year='2026' AND p.reprt_code='11014' AND p.status IN ('포기','대기') ORDER BY p.status, p.rcept_dt"""):
            print(f"[3Q현황] 미반영 {tuple(r)}", flush=True)
        rows = con.execute("""SELECT k.corp_code, k.fs_div, k.revenue, k.op_income, k.da, k.da_src FROM fin_kpi k
                              WHERE k.bsns_year='2026' AND k.reprt_code='11014'""").fetchall()
        cc = {r[0] for r in rows}
        main = {}
        for r in rows:                                   # 회사별 주 재무제표(연결 우선)
            if r[0] not in main or r[1] == "CFS":
                main[r[0]] = r
        m = list(main.values())
        n_op = sum(1 for r in m if r[3] is not None); n_da = sum(1 for r in m if r[4])
        src = _co.Counter((r[5] or "-").split(":")[0] for r in m if r[4])
        print(f"[3Q현황] 2026 3Q 재무 보유 {len(cc):,}사 · 영업이익 {n_op:,}사 · 상각비 있음 {n_da:,}사({n_da/max(n_op,1)*100:.1f}%) · 빈칸 {n_op-n_da:,}사 · 출처 {dict(src)}", flush=True)
        tot = con.execute("SELECT COUNT(*) FROM company WHERE stock_code IS NOT NULL AND stock_code!=''").fetchone()[0]
        print(f"[3Q현황] 상장사 {tot:,}사 중 3Q 반영 {len(cc):,}사", flush=True)
        try:
            tried = con.execute("SELECT COUNT(DISTINCT corp_code) FROM da_xbrl WHERE bsns_year='2026' AND reprt_code='11014'").fetchone()[0]
            print(f"[3Q현황] XBRL 상각비 시도 {tried}사", flush=True)
            qd = con.execute("""SELECT fs_div, status, substr(fetched_at,1,10), COUNT(*) FROM quarters_done WHERE bsns_year='2026' AND reprt_code='11014'
                                GROUP BY 1,2,3 ORDER BY 3 DESC LIMIT 12""").fetchall()
            print(f"[3Q현황] quarters_done 2026 3Q {[tuple(r) for r in qd]}", flush=True)
            fr = con.execute("SELECT fs_div, COUNT(DISTINCT corp_code) FROM fin_raw WHERE bsns_year='2026' AND reprt_code='11014' GROUP BY 1").fetchall()
            print(f"[3Q현황] fin_raw 2026 3Q 회사 수 {[tuple(r) for r in fr]}", flush=True)
            import quarters as _q
            print(f"[3Q현황] needed_reports 앞 3개 {_q.needed_reports()[:3]}", flush=True)
        except Exception as e:  # noqa
            print(e)
    elif a.job == "rawdump" and a.type == "통화점검":   # 2026-11-10: 네오이뮨텍 재무가 USD인데 원화로 저장·표시 — 원화 아닌 공시 회사 범위 확인(DART 회사당 1콜)
        from common import dart_get as _dg
        cs = con.execute("""SELECT c.corp_code, c.corp_name, c.stock_code, c.adres, MAX(k.bsns_year) FROM company c JOIN fin_kpi k ON k.corp_code=c.corp_code
                            WHERE k.reprt_code='11011' AND (c.stock_code LIKE '9%' OR c.adres NOT GLOB '*[가-힣]*') GROUP BY c.corp_code""").fetchall()
        print(f"[통화점검] 대상 {len(cs)}사(외국 상장코드 9xxxxx·해외 주소)", flush=True)
        bad = []
        for cc, nm, sc, adr, yy in cs:
            cur = None
            for fs in ("CFS", "OFS"):
                rows = _dg("fnlttSinglAcntAll", corp_code=cc, bsns_year=str(yy), reprt_code="11011", fs_div=fs).get("list", [])
                if rows:
                    cur = sorted({(r.get("currency") or "?") for r in rows})
                    break
            print(f"  {nm}({sc}) {yy}: 통화 {cur} · 주소 {str(adr)[:30]}", flush=True)
            if cur and len(cur) == 1 and cur[0] != "?":   # 2026-11-12: 결과 저장(사이트 원통화 표시용)
                con.execute("CREATE TABLE IF NOT EXISTS fin_currency (corp_code TEXT PRIMARY KEY, currency TEXT, bsns_year TEXT, at TEXT)")
                con.execute("INSERT OR REPLACE INTO fin_currency VALUES (?,?,?,datetime('now'))", (cc, cur[0], str(yy)))
            if cur and cur != ["KRW"]:
                bad.append((nm, sc, cur))
        print(f"[통화점검] 원화 아닌 공시 {len(bad)}사: {bad}", flush=True)
        con.commit()
    elif a.job == "rawdump" and a.type == "XBRL상각태그":   # 2026-11-10 대상 교체(2배 과다 원인 확인) · 2026-11-09: XBRL 경로 과다(INVENI 별도 21.0억 vs 성격별 13.5억 — 차이 7.5억 ≈ 사채할인발행차금 상각 7.5억, 대동 연결 322.7억 vs 291.9억) 원문 태그 확인(DART 2콜)
        import re as _re, xml.etree.ElementTree as _ET, da_xbrl as _dx
        for nm, rc, rp, fs in (("디아이", "20260312001121", "11011", "CFS"), ("디아이", "20260312001121", "11011", "OFS"),   # 11-10 오후: 연간 XBRL 과다
                               ("유니셈", "20260313001168", "11011", "OFS")):
            xml = _dx._fetch_zip(rc, rp)
            if not xml:
                print(f"[XBRL상각태그] {nm} {rc}: XBRL 없음", flush=True); continue
            root = _ET.fromstring(xml); ctx = _dx._contexts(root); rows = []
            for e in root.iter():
                if "}" not in e.tag:
                    continue
                loc = e.tag.split("}")[-1]
                if not _re.search(r"Depreciat|Amorti", loc, _re.I):
                    continue
                c = ctx.get(e.get("contextRef")) or (None, None, None)
                if not c[0] or c[0] == c[1]:
                    continue
                try:
                    v = float((e.text or "").strip())
                except ValueError:
                    continue
                rows.append((c[2] or "-", loc, c[0], c[1], round(v / 1e8, 2), "제외" if _dx.EXCL.search(loc.replace("Rightofuse", "")) else ""))
            pend = max(r[3] for r in rows) if rows else None
            print(f"[XBRL상각태그] {nm} {fs} {rc} 기간말 {pend} · 사실 {len(rows)}개(기간말 일치만)", flush=True)
            for r in sorted(set(x for x in rows if x[3] == pend)):
                print(f"    {r[0]} {r[1]} {r[2]}~{r[3]} {r[4]}억 {r[5]}", flush=True)
            print(f"    → 현재 로직 {fs}: {_dx.parse_da(xml, fs)}", flush=True)
    elif a.job == "rawdump" and a.type == "상각비진단":   # 2026-11-03 사용자: SGC에너지 2026 반기 별도 EBITDA에 사용권자산상각비(22.2억) 누락 — 원인·범위 진단(DART 2콜)
        import re as _re, xml.etree.ElementTree as _ET, collections as _co, da_xbrl as _dx
        # ① SGC에너지 2026 반기 XBRL: 상각 관련 사실을 태그·연결/별도·기간·금액 전부
        for rc, rp in (("20260814001158", "11012"), ("20260312001227", "11011")):
            xml = _dx._fetch_zip(rc, rp)
            if not xml:
                print(f"[상각비진단] {rc}: XBRL 없음", flush=True); continue
            root = _ET.fromstring(xml); ctx = _dx._contexts(root); rows = []
            for e in root.iter():
                if "}" not in e.tag:
                    continue
                loc = e.tag.split("}")[-1]
                if not _re.search(r"Depreciat|Amorti", loc, _re.I):
                    continue
                c = ctx.get(e.get("contextRef")) or (None, None, None)
                if not c[0] or c[0] == c[1]:
                    continue
                try:
                    v = float((e.text or "").strip())
                except ValueError:
                    continue
                rows.append((c[2] or "-", loc, c[0], c[1], round(v / 1e8, 2)))
            pend = max(r[3] for r in rows) if rows else None
            print(f"[상각비진단] {rc} 기간말 {pend} · 상각 관련 사실 {len(rows)}개(그중 기간말 일치만 출력)", flush=True)
            for r in sorted(set(x for x in rows if x[3] == pend)):
                print(f"    {r[0]} {r[1]} {r[2]}~{r[3]} {r[4]}억", flush=True)
            for fs in ("CFS", "OFS"):
                print(f"    → 현재 로직 {fs}: {_dx.parse_da(xml, fs)}", flush=True)
        # ② 범위: XBRL 경로로 상각비를 채운 KPI 행과 태그 구성
        src = _co.Counter(r[0] for r in con.execute("SELECT COALESCE(da_src,'(없음)') FROM fin_kpi WHERE ebitda IS NOT NULL"))
        print(f"[상각비진단] EBITDA 있는 KPI 행의 상각비 출처: {dict(src)}", flush=True)
        q = con.execute("""SELECT x.tag, x.rou FROM da_xbrl x JOIN fin_kpi k ON k.corp_code=x.corp_code AND k.bsns_year=x.bsns_year
                           AND k.reprt_code=x.reprt_code AND k.fs_div=x.fs_div WHERE x.status='ok' AND k.da_src='da_xbrl'""").fetchall()
        kind = _co.Counter("합산태그" if "DepreciationAndAmortisation" in (t or "") else ("사용권 포함" if r_ else "사용권 없음") for t, r_ in q)
        ncorp = con.execute("SELECT COUNT(DISTINCT k.corp_code) FROM fin_kpi k WHERE k.da_src='da_xbrl'").fetchone()[0]
        print(f"[상각비진단] XBRL 경로 KPI {len(q)}행 · {ncorp}사 · 태그 구성 {dict(kind)}", flush=True)
    elif a.job == "rawdump" and a.type in ("동명등급점검", "동명등급정리"):   # 2026-11-02: 동명 회사(SKC↔비상장 '에스케이씨')에 잘못 붙은 등급·요약 — 점검(목록만)/정리(삭제), DART 0콜
        import fss_rating as _fr
        bad = _fr.fix_homonyms(con, apply=(a.type == "동명등급정리"))
        for cc in sorted({b[0] for b in bad}):
            r = con.execute("SELECT summary_json IS NOT NULL, substr(COALESCE(rating_text,''),1,80) FROM business WHERE corp_code=? ORDER BY bsns_year DESC LIMIT 1", (cc,)).fetchone()
            print(f"  [사업요약] {cc}: 요약 있음={r and r[0]} · rating_text 앞부분={r and r[1]!r}", flush=True)
    elif a.job == "rawdump" and a.type == "유효기간샘플":   # 2026-11-02 품질진단: CP·전단채 유효기간 미확인이 한기평 40%·한신평 44%(나이스 0.4%) — 원문 글자 배치 확인용
        import re as _re, requests as _rq, rating_valid as _rv
        _rv.ensure(con)
        rows = con.execute("""SELECT r.agency, r.target_type, r.disc_dt, r.file_url, c.corp_name FROM rating_valid v JOIN credit_rating r ON r.file_url=v.file_url
                              JOIN company c ON c.corp_code=r.corp_code WHERE v.valid_to IS NULL AND (r.target_type LIKE '%기업어음%' OR r.target_type LIKE '%단기사채%')
                              AND r.agency IN ('한국기업평가','한국신용평가') ORDER BY r.disc_dt DESC""").fetchall()
        picked, per = [], {}
        for r in rows:
            if per.get(r[0], 0) < 4:
                per[r[0]] = per.get(r[0], 0) + 1; picked.append(r)
        from common import UA as _UA
        for ag, tt, dd, url, cn in picked:
            try:
                data = _rq.get(url, headers=_UA, timeout=(15, 60)).content
            except Exception as e:  # noqa
                print(f"=== {cn} {ag} {tt} {dd}: 다운로드 실패 {e}", flush=True); continue
            print(f"=== {cn} {ag} {tt} {dd} · {len(data):,}B · PDF={data[:4]==b'%PDF'}", flush=True)
            for name, fn in _rv._pdf_texts(data):
                try:
                    t = _re.sub(r"\s+", " ", fn() or "")
                except Exception as e:  # noqa
                    print(f"  [{name}] 추출 실패 {e}", flush=True); continue
                print(f"  [{name}] {len(t)}자 · 앞 500: {t[:500]}", flush=True)
                for m in list(_re.finditer(r"유\s*효|기\s*한|만\s*기|까\s*지|평\s*가\s*일|등\s*급\s*확\s*정", t))[:6]:
                    print(f"    …{t[max(0, m.start() - 80): m.end() + 120]}…", flush=True)
                break
        pairs = []
    elif a.job == "rawdump" and a.type == "품질진단":   # 2026-11-02 사용자 지시 2·4·5번: 분기 누적 역전·대용가 없음·등급 유효기간 미확인 원인 진단(DART 0콜)
        import re as _re, collections as _co
        # ── ① 분기 누적 역전
        q = _co.defaultdict(dict)
        for r in con.execute("SELECT corp_code, fs_div, bsns_year, reprt_code, revenue, rcept_no FROM fin_kpi WHERE revenue IS NOT NULL"):
            q[(r[0], r[1], r[2])][r[3]] = (r[4], r[5])
        acc = {r[0]: r[1] for r in con.execute("SELECT corp_code, acc_mt FROM company")}
        nm_ = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        rev = []
        for (cc, fs, y), m in q.items():
            if "스팩" in (nm_.get(cc) or ""):
                continue
            g = lambda rc: (m.get(rc) or (None, None))[0]
            q1, h, q3, an = g("11013"), g("11012"), g("11014"), g("11011")
            for p_, c_, lab in ((q1, h, "1Q>반기"), (h, q3, "반기>3Q"), (q3, an, "3Q>연간")):
                if p_ and c_ and c_ < p_ * 0.98:
                    rev.append((cc, fs, y, lab, p_, c_, m))
        cls = _co.Counter()
        print(f"[누적역전] {len(rev)}건 · {len({r[0] for r in rev})}사", flush=True)
        shown = 0
        for cc, fs, y, lab, p_, c_, m in rev:
            pr, cr = {"1Q>반기": ("11013", "11012"), "반기>3Q": ("11012", "11014"), "3Q>연간": ("11014", "11011")}[lab]
            # 원인 분류: 결산월, 원문 행·접수번호 유무, 감소 폭(약 절반 = 3개월치로 저장된 의심). 출력 튜플 = (계정, 당기, 전기, 접수번호)
            raw = {rc: con.execute("SELECT account_nm, thstrm_amount, frmtrm_amount, rcept_no FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div IN ('IS','CIS') AND (account_nm LIKE '%매출액%' OR account_nm LIKE '%영업수익%' OR account_nm LIKE '%수익(매출액)%' OR account_id LIKE '%Revenue%') ORDER BY ord LIMIT 3", (cc, y, rc, fs)).fetchall() for rc in (pr, cr)}
            ratio = c_ / p_
            if acc.get(cc) not in (None, "12"):
                k = "비12월 결산"
            elif not raw[pr] or not raw[cr]:
                k = "원문 행 없음(요약행)"
            elif any(r_[3] is None for r_ in raw[pr] + raw[cr]):
                k = "접수번호 없는 옛 행"
            elif 0.4 < ratio < 0.7 and cr in ("11012", "11014"):
                k = "약 절반(3개월치 의심)"
            elif ratio < 0.4:
                k = "큰 감소(단위·계정 상이 의심)"
            else:
                k = "소폭 감소(실제 역성장·정정 가능)"
            cls[k] += 1
            if shown < 40:
                shown += 1
                print(f"  {nm_.get(cc)} {fs} {y} {lab}: {p_/1e8:,.1f}억 → {c_/1e8:,.1f}억 ({ratio:.2f}) [{k}] 결산{acc.get(cc)} · {pr}:{[(r_[0][:12], r_[1] and round(r_[1]/1e8,1), r_[2] and round(r_[2]/1e8,1), r_[3]) for r_ in raw[pr]][:2]} · {cr}:{[(r_[0][:12], r_[1] and round(r_[1]/1e8,1), r_[2] and round(r_[2]/1e8,1), r_[3]) for r_ in raw[cr]][:2]}", flush=True)
        print(f"[누적역전] 분류 {dict(cls)}", flush=True)
        # ── ② 대용가 없음
        lst = con.execute("""SELECT c.corp_code, c.corp_name, c.stock_code, c.market, c.listed_dt, p.asof, p.close, p.subst_price
                             FROM company c JOIN price_summary p ON p.stock_code=c.stock_code AND p.asof=(SELECT MAX(asof) FROM price_summary z WHERE z.stock_code=c.stock_code)
                             WHERE c.market IN ('KOSPI','KOSDAQ','KONEX') AND p.close IS NOT NULL AND p.subst_price IS NULL""").fetchall()
        last_dd = con.execute("SELECT MAX(trd_dd) FROM subst_price").fetchone()[0]
        n_last = con.execute("SELECT COUNT(*) FROM subst_price WHERE trd_dd=?", (last_dd,)).fetchone()[0]
        c2 = _co.Counter()
        print(f"[대용가] 시세 있는데 대용가 없음 {len(lst)}사 · subst_price 최신 {last_dd} {n_last:,}종목", flush=True)
        for i_, r in enumerate(lst):
            sp = con.execute("SELECT MAX(trd_dd), COUNT(*) FROM subst_price WHERE stock_code=?", (r[2],)).fetchone()
            prev = con.execute("SELECT asof, subst_price FROM price_summary WHERE stock_code=? AND subst_price IS NOT NULL ORDER BY asof DESC LIMIT 1", (r[2],)).fetchone()
            if not sp[0]:
                k = "KRX 대용가 목록에 없음"
            elif sp[0] == last_dd:
                k = "최신 대용가 있는데 반영 안 됨"
            else:
                k = f"과거엔 있었음(최근 {sp[0]})"
            if "스팩" in (r[1] or ""):
                k += "·스팩"
            c2[k.split("(")[0]] += 1
            if i_ < 30:
                print(f"  {r[1]} {r[2]} {r[3]} 상장{r[4]} · 시세기준 {r[5]} · subst행 {sp[1]} 최근 {sp[0]} · 직전 반영 {prev} → [{k}]", flush=True)
        print(f"[대용가] 분류 {dict(c2)}", flush=True)
        # ── ③ 등급 유효기간 미확인
        rows = con.execute("""SELECT v.valid_to, v.snip, r.agency, r.target_type, r.eval_kind, r.disc_dt, c.corp_name FROM rating_valid v
                              JOIN credit_rating r ON r.file_url=v.file_url JOIN company c ON c.corp_code=r.corp_code""").fetchall()
        c3 = _co.Counter(); seen = set()
        for vt, sn, ag, tt, ek, dd, cn in rows:
            k = "S" if _re.search(r"기업어음|단기사채|전자단기|CP", tt or "") else ("기업" if "기업신용" in (tt or "") else "L")
            key = (cn, ag, tt, dd)
            if key in seen:
                continue
            seen.add(key)
            c3[(ag, k, "찾음" if vt else "못찾음")] += 1
        print("[유효기간] 평가사×구분(S=CP·전단채, L=회사채, 기업=기업신용평가)×결과:", flush=True)
        for (ag, k, res), n in sorted(c3.items()):
            print(f"    {ag} {k} {res}: {n}", flush=True)
        miss = [r for r in rows if not r[0] and _re.search(r"기업어음|단기사채|전자단기", r[3] or "")][:12]
        for r in miss:
            print(f"  [S 못찾음] {r[6]} {r[2]} {r[3]} {r[5]} | {r[1] or ''}", flush=True)
        pairs = []
    elif a.job == "rawdump" and a.type == "메자닌검증":   # 2026-11-01 사용자: 주석으로 메자닌 잔액 교차검증 가능한지 — 표본으로 일치율부터(DART 0콜, 저장된 notes_j 사용)
        import json as _json, re as _re
        from common import ztext
        _MZ = _re.compile(r"전환사채|신주인수권|교환사채|전환우선주|상환전환|복합금융")
        _RND = _re.compile(r"제\s*(\d{1,3})\s*(?:-\s*\d+\s*)?회")
        def nums(cell):
            out = []
            for m in _re.finditer(r"\(?-?\d[\d,]*(?:\.\d+)?\)?", cell or ""):
                t = m.group(0).strip("()").replace(",", "")
                try:
                    v = float(t)
                except ValueError:
                    continue
                if v >= 1000:
                    out.append(v)
            return out
        ccs_m = [r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding WHERE remndr_amt > 0 ORDER BY corp_code")]
        if a.codes:
            ccs_m = [c for c in ccs_m if c in ccs]
        lim = a.limit or 30
        st = {"co": 0, "no_notes": 0, "no_mz_sec": 0, "rounds": 0, "round_row": 0, "rem_match": 0, "face_match": 0, "rem_only_face": 0}
        shown = 0
        for cc in ccs_m[:lim]:
            st["co"] += 1
            nmr = con.execute("SELECT corp_name FROM company WHERE corp_code=?", (cc,)).fetchone()
            nm = nmr[0] if nmr else "?"
            r = con.execute("SELECT rcept_no, report_nm, notes_j FROM notes_latest WHERE corp_code=?", (cc,)).fetchone()
            if not r or not r["notes_j"]:
                st["no_notes"] += 1; print(f"=== {nm} {cc}: notes_j 없음", flush=True); continue
            secs = [s_ for s_ in _json.loads(ztext(r["notes_j"]) or "[]") if _MZ.search((s_.get("t") or "").replace(" ", ""))]
            if not secs:
                st["no_mz_sec"] += 1; print(f"=== {nm} {cc}: 메자닌 주석 절 없음 ({r['report_nm']})", flush=True); continue
            # 주석 표 행 → (회차, 금액들×단위, 원문)
            rows = []
            _AMT_LBL = _re.compile(r"액면|권면|발행금액|발행가액|사채금액|장부|미상환|잔액|합계")
            for s_ in secs:
                for b in s_.get("blocks", []):
                    if "tbl" not in b:
                        continue
                    u = b["tbl"].get("unit") or 1
                    trs = b["tbl"]["rows"]
                    # ① 행 방향: 회차가 행 안에 있고 금액이 같은 행
                    for row in trs:
                        txt = " | ".join(row)
                        m = _RND.search(txt)
                        if m and any(nums(c) for c in row):
                            rows.append((int(m.group(1)), [v * u for c in row for v in nums(c)], u, txt[:160], s_.get("fs")))
                    # ② 열 방향(2026-11-01 표본에서 확인: '구분 | 제35회 전환사채 | 제37회 전환사채' 머리 + 아래 행에 액면금액·전환가액): 머리 행의 회차 열 → 아래 행의 같은 열 금액
                    for hi, hrow in enumerate(trs[:3]):
                        cols = {ci: int(m.group(1)) for ci, c in enumerate(hrow) for m in [_RND.search(c or "")] if m}
                        if len(cols) < 1 or len(cols) < sum(1 for c in hrow if (c or "").strip()) - 1 and len(cols) < 2:
                            continue
                        for row in trs[hi + 1:]:
                            lbl = (row[0] or "") if row else ""
                            for ci, rn in cols.items():
                                if ci < len(row):
                                    vs = [v * u for v in nums(row[ci])]
                                    if vs:
                                        rows.append((rn, vs, u, (lbl + " | " + row[ci])[:160], s_.get("fs")))
                        break
            outs = con.execute("SELECT kind, name, face_amt, remndr_amt, report_nm FROM mezz_outstanding WHERE corp_code=? AND remndr_amt > 0", (cc,)).fetchall()
            print(f"=== {nm} {cc} · 본문표 {len(outs)}건 · 주석 {r['report_nm']} 메자닌 절 {len(secs)}개 · 회차 행 {len(rows)}개", flush=True)
            for o in outs:
                st["rounds"] += 1
                mo = _RND.search(o["name"] or "")
                rn = int(mo.group(1)) if mo else None
                cand = [x for x in rows if rn is not None and x[0] == rn]
                if cand:
                    st["round_row"] += 1
                rem, face = o["remndr_amt"], o["face_amt"]
                near = lambda v, t: t and abs(v - t) <= max(1e4, abs(t) * 0.01)
                rm = any(near(v, rem) for x in cand for v in x[1])
                fm = any(near(v, face) for x in cand for v in x[1])
                st["rem_match"] += rm; st["face_match"] += fm; st["rem_only_face"] += (not rm and fm)
                print(f"    [{o['kind']}] {(o['name'] or '')[:28]:<28} 액면 {(face or 0)/1e8:>8,.1f}억 잔액 {(rem or 0)/1e8:>8,.1f}억 → 주석 회차행 {len(cand)} · 잔액일치 {'O' if rm else '-'} · 액면일치 {'O' if fm else '-'}", flush=True)
            if shown < 12:
                shown += 1
                for x in rows[:6]:
                    print(f"      주석행(제{x[0]}회, 단위×{x[2]:g}, {x[4]}): {x[3]}", flush=True)
        n = st["rounds"] or 1
        print(f"[mezz_audit] 회사 {st['co']} · 주석없음 {st['no_notes']} · 메자닌절없음 {st['no_mz_sec']} · 본문표 회차 {st['rounds']} · 주석에 같은 회차 행 있음 {st['round_row']}({st['round_row']/n:.0%}) · 잔액 일치 {st['rem_match']}({st['rem_match']/n:.0%}) · 액면 일치 {st['face_match']}({st['face_match']/n:.0%}) · 액면만 일치(잔액 불일치) {st['rem_only_face']}", flush=True)
        pairs = []
    elif a.job == "rawdump" and a.type == "사업진단":   # 2026-11-01 전수 점검: 상장사 159곳 사업내용 미수집(3S·KB금융·경동나비엔) — 재수집해도 빈 채로 남아 원문 구조를 직접 본다
        import business, common, re as _re
        for cc, sc in pairs:
            cands = business.annual_report_candidates(cc, a.year - 1)
            rn = cands[0] if cands else None
            print(f"=== {sc} {cc} 사업보고서({a.year - 1}) 접수번호 후보: {cands}", flush=True)
            if not rn:
                js = common.dart_get("list", corp_code=cc, bgn_de=f"{a.year}0101", end_de=f"{a.year}1231", pblntf_ty="A", page_count=100)
                print("    정기공시 목록:", [(r["report_nm"], r["rcept_dt"]) for r in js.get("list", [])][:10], flush=True)
                continue
            try:
                rn, xml = business.prefetch_report(cc, a.year - 1)
            except Exception as e:  # noqa
                print(f"    원문 다운로드 실패(후보 전부): {type(e).__name__}: {e}", flush=True); continue
            print(f"    사용 접수번호 {rn} · XML 길이 {len(xml):,}", flush=True)
            for lv in ("1", "2"):
                ts = [business._strip(m.group(1))[:50] for m in _re.finditer(rf"<SECTION-{lv}[^>]*>\s*<TITLE[^>]*>(.*?)</TITLE>", xml, flags=_re.S | _re.I)]
                print(f"    SECTION-{lv} 제목 {len(ts)}개:", ts[:30], flush=True)
            tt = [business._strip(m.group(1))[:50] for m in _re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml, flags=_re.S | _re.I)]
            print(f"    TITLE 전체 {len(tt)}개 중 '사업' 포함:", [t for t in tt if "사업" in t][:10], flush=True)
            i = xml.find("사업의 내용")
            print("    '사업의 내용' 첫 위치 주변 300자:", _re.sub(r"\s+", " ", xml[max(0, i - 150): i + 150]) if i >= 0 else "없음", flush=True)
            full, ov = business.extract_business_section(xml)
            print(f"    extract_business_section → full {len(full) if full else 0}자 / overview {len(ov) if ov else 0}자", flush=True)
        pairs = []
    elif a.job == "rawdump" and a.type == "현금흐름":   # 2026-10-31 사용자 질문(CJ): 현금흐름표 본문에 상각비 줄이 있는지 — 최근 사업보고서 CF 행 전부(연결·별도)
        for cc, sc in pairs:
            for fs in ("CFS", "OFS"):
                y = con.execute("SELECT MAX(bsns_year) FROM fin_raw WHERE corp_code=? AND reprt_code='11011' AND fs_div=? AND sj_div='CF'", (cc, fs)).fetchone()[0]
                if not y:
                    print(f"=== {sc} {fs}: 현금흐름표 없음", flush=True); continue
                rows = con.execute("SELECT account_nm, thstrm_amount, account_id FROM fin_raw WHERE corp_code=? AND reprt_code='11011' AND fs_div=? AND bsns_year=? AND sj_div='CF' ORDER BY ord", (cc, fs, y)).fetchall()
                hit = [r for r in rows if "상각" in (r[0] or "")]
                print(f"=== {sc} {fs} {y} 사업보고서 현금흐름표 본문 {len(rows)}행 · '상각' 포함 행 {len(hit)}", flush=True)
                for r in rows[:60]:
                    print(f"    {(r[0] or '')[:40]:<40} {(r[1] or 0)/1e8:>14,.1f}억  {r[2] or ''}", flush=True)
        pairs = []
    elif a.job == "rawdump" and a.type == "상각검증":   # 2026-10-31 신뢰도 측정: 주석 파서·AI가 뽑은 상각비를, 같은 행에 XBRL 현금흐름표(본문) 상각비가 있는 경우 그 값과 대조
        from financials import _da_from_rows
        import collections
        stat = collections.defaultdict(lambda: collections.Counter())
        worst = []
        n = 0
        for cc, y, rc, fs, v, src in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, src FROM da_notes WHERE da IS NOT NULL AND src IN ('backfill','ai','latest','annual')"):
            rows = [dict(r) for r in con.execute("SELECT sj_div, account_nm, account_id, thstrm_amount FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div IN ('CF','IS','CIS')", (cc, y, rc, fs))]
            if not rows:
                continue
            k = {}
            _da_from_rows(rows, k)
            parts = [abs(x) for x in (k.get("dep"), k.get("amort"), k.get("rou_dep")) if x is not None]
            if not parts:
                continue
            truth = sum(parts)
            if truth <= 0:
                continue
            n += 1
            r = v / truth
            band = "±10%" if 0.9 <= r <= 1.1 else "±30%" if 0.7 <= r <= 1.3 else "±2배" if 0.5 <= r <= 2 else "2~10배" if 0.1 <= r <= 10 else "10배+"
            stat[src][band] += 1
            if band in ("2~10배", "10배+") and len(worst) < 40:
                worst.append((cc, y, rc, fs, src, v, truth, r))
        print(f"[da_audit] 대조 가능 행 {n} (주석/AI 값과 XBRL 현금흐름표 값이 둘 다 있는 행)", flush=True)
        for src, c in stat.items():
            tot = sum(c.values())
            print(f"[da_audit] {src}: {tot}행 · " + " · ".join(f"{b} {c[b]} ({c[b]/tot*100:.0f}%)" for b in ("±10%", "±30%", "±2배", "2~10배", "10배+")), flush=True)
        names = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
        for cc, y, rc, fs, src, v, truth, r in worst:
            print(f"[da_audit]   {names.get(cc, cc)} {y}/{rc}/{fs} {src} 주석 {v/1e8:,.1f}억 vs 본문 {truth/1e8:,.1f}억 (x{r:.2f})", flush=True)
        pairs = []
    elif a.job == "rawdump" and a.type == "자산":   # 2026-10-31: 총자산 100만 배 이상(이큐셀 1,486,253,622억·다원넥스뷰) 진단 — BS '자산' 행 전부와 KPI 값
        for cc, sc in pairs:
            for r in con.execute("SELECT bsns_year, reprt_code, fs_div, total_assets, equity, revenue FROM fin_kpi WHERE corp_code=? ORDER BY bsns_year DESC, reprt_code LIMIT 8", (cc,)):
                print(f"=== {sc} KPI {r[0]}/{r[1]}/{r[2]} 총자산 {r[3]} 자본 {r[4]} 매출 {r[5]}", flush=True)
            for r in con.execute("""SELECT bsns_year, reprt_code, fs_div, sj_div, account_id, account_nm, thstrm_amount, ord FROM fin_raw
                                    WHERE corp_code=? AND sj_div='BS' AND (account_nm LIKE '%자산%총계%' OR account_nm LIKE '%자산총계%' OR account_id='ifrs-full_Assets' OR account_nm LIKE '%자산%합계%')
                                    ORDER BY bsns_year DESC, reprt_code, fs_div LIMIT 30""", (cc,)):
                print("   ", tuple(r), flush=True)
        # 전수: 총자산이 시가총액의 10,000배 초과이거나 직전 연간 대비 100배 이상 튀는 행
        n = 0
        for r in con.execute("""SELECT c.corp_name, k.bsns_year, k.reprt_code, k.fs_div, k.total_assets, p.total_assets
                                FROM fin_kpi k JOIN company c USING (corp_code)
                                LEFT JOIN fin_kpi p ON p.corp_code=k.corp_code AND p.fs_div=k.fs_div AND p.reprt_code='11011' AND p.bsns_year=CAST(CAST(k.bsns_year AS INTEGER)-1 AS TEXT)
                                WHERE k.total_assets IS NOT NULL AND p.total_assets IS NOT NULL AND (k.total_assets > p.total_assets*100 OR k.total_assets*100 < p.total_assets)
                                ORDER BY k.total_assets DESC LIMIT 60"""):
            n += 1
            print(f"[ta_anom] {r[0]} {r[1]}/{r[2]}/{r[3]} 총자산 {r[4]/1e8:,.0f}억 (직전 연간 {r[5]/1e8:,.0f}억)", flush=True)
        print(f"[ta_anom] 직전 연간 대비 100배 이상 차이 행(상위 60 표시): {n}", flush=True)
        pairs = []
    elif a.job == "rawdump" and a.type == "차입":   # 2026-10-30: 차입금 '구분불명' 진단 — 지정 종목의 재무상태표 차입성 행(ord·유동/비유동 소계 위치)
        from financials import borrow_items, _norm_nm
        for cc, sc in pairs:
            for fs in ("CFS", "OFS"):
                per = con.execute("SELECT bsns_year, reprt_code FROM fin_raw WHERE corp_code=? AND fs_div=? AND sj_div='BS' GROUP BY 1,2 ORDER BY 1 DESC, 2 DESC LIMIT 3", (cc, fs)).fetchall()
                for y, rc in per:
                    rows = [dict(r) for r in con.execute("SELECT sj_div, account_id, account_nm, thstrm_amount, ord FROM fin_raw WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=? ORDER BY ord", (cc, fs, y, rc))]
                    bs = [r for r in rows if r["sj_div"] == "BS"]
                    heads = [(r["ord"], _norm_nm(r["account_nm"])) for r in bs if _norm_nm(r["account_nm"]) in ("유동자산", "유동부채", "비유동부채", "부채총계", "자본총계")]
                    print(f"=== {sc} {fs} {y}/{rc}: BS {len(bs)}행 · 소계 위치 {heads}", flush=True)
                    for it in borrow_items(rows):
                        o = next((r["ord"] for r in bs if _norm_nm(r["account_nm"]) == it["nm"] and r["thstrm_amount"] == it["amt"]), None)
                        print(f"    {it['nm']:<30} {it['amt'] / 1e8:>12,.0f}억  kind={it['kind']}  cur={it['cur']}  ord={o}", flush=True)
    elif a.job == "rawdump":                    # 진단: 지정 종목의 fin_raw 손익 행(연결·별도, 최근 분기)을 로그에 출력 — DART 호출 없음
        if a.type == "손익전체":            # 2026-10-28 금융업 매출(영업수익) 미매핑 진단: 최근 사업보고서 손익 계정 전부(account_id·계정명·금액)
            for cc, sc in pairs:
                print(f"=== {sc} {cc} 손익전체", flush=True)
                for fs in ("CFS", "OFS"):
                    y = con.execute("SELECT MAX(bsns_year) FROM fin_raw WHERE corp_code=? AND reprt_code='11011' AND fs_div=?", (cc, fs)).fetchone()[0]
                    for r in con.execute("""SELECT bsns_year, fs_div, sj_div, account_id, account_nm, thstrm_amount FROM fin_raw WHERE corp_code=? AND reprt_code='11011'
                                            AND fs_div=? AND bsns_year=? AND sj_div IN ('IS','CIS') ORDER BY sj_div, ord LIMIT 45""", (cc, fs, y)):
                        print("  ", tuple(r), flush=True)
                for r in con.execute("""SELECT bsns_year, reprt_code, fs_div, sj_div, account_id, account_nm, thstrm_amount FROM fin_raw WHERE corp_code=? AND reprt_code<>'11011'
                                        AND bsns_year>='2026' AND sj_div IN ('IS','CIS') ORDER BY fs_div, sj_div, ord LIMIT 30""", (cc,)):
                    print("   Q", tuple(r), flush=True)
            pairs = []
        for cc, sc in pairs:
            print(f"=== {sc} {cc}", flush=True)
            for r in con.execute("""SELECT bsns_year, reprt_code, fs_div, sj_div, account_nm, thstrm_amount, frmtrm_amount, rcept_no FROM fin_raw
                                    WHERE corp_code=? AND sj_div IN ('IS','CIS') AND reprt_code<>'11011' AND bsns_year>='2025'
                                    AND account_nm IN ('매출액','수익(매출액)','영업수익','매출','영업이익','영업이익(손실)','당기순이익','당기순이익(손실)','반기순이익','분기순이익')
                                    ORDER BY bsns_year, reprt_code, fs_div, sj_div, ord""", (cc,)):
                print("  ", dict(r), flush=True)
            for r in con.execute("SELECT * FROM fin_cum_ok WHERE corp_code=?", (cc,)):
                print("   cum_ok", tuple(r), flush=True)
    if a.job == "invest":                     # 타법인 출자 현황 — 최신 분기보고서 기준 갱신
        import business
        have = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM other_invest WHERE reprt_code IN ('11012','11013','11014')")}
        business.refresh_other_investments(con, [c for c in ccs if c not in have], a.year - 1)
    if a.job == "notes_struct":               # 3-1 차입금·우발채무·계열 구조화(Haiku, DART 호출 없음)
        import notes_struct
        notes_struct.run(set(ccs) if a.codes else None, limit=a.limit, con=con, force=a.force)
    if a.job == "fin_yoy":                    # 전년동기 열 재무상태표 보강(최신 분기의 전년 같은 분기 보고서 직접, 연결·별도 각 1콜)
        import financials
        financials.run_yoy(ccs, con=con, force=a.force)   # --force --codes …: empty로 기록된 전년동기도 재조회(2026-11-20)
    if a.job == "fin_ofs":                    # 연결만 있는 회사의 별도 재무 보강(회사당 2콜)
        import financials
        financials.run_ofs(ccs, a.year - 1, con=con)
    if a.job == "rating_valid":               # 신용평가서 PDF의 등급 유효기간(2026-10-26) — 회사·평가사·장단기별 최신 평가서, 1회 다운로드/건
        __import__("rating_valid").run(set(ccs) if a.codes else None, limit=a.limit, con=con)
    if a.job == "da":                         # 상각비 보강(XBRL 주석) — da 빈 회사의 최신 연간·분기, 1콜/보고서
        import da_xbrl
        da_xbrl.run(ccs if a.codes else None, limit=a.limit, con=con, debug=a.debug is not None, all_periods=a.force)   # --force: 최신 1건씩이 아니라 2023년 이후 da 빈 기간 전부(2026-12-05 — 에코프로 2025 분기·대한토지신탁 2023/24 공백)
    if a.job == "chain":                      # 한 번의 실행에서 여러 작업을 순서대로(대기열 교체·빈 시간 방지)
        import subprocess, shlex, time, os
        me = str(Path(__file__).resolve())
        EVERY = int(os.environ.get("CHAIN_PUBLISH_MIN", "40")) * 60     # 긴 단계는 40분마다 중간 반영
        steps = list(a.steps or [])
        from datetime import datetime, timezone, timedelta
        _h = datetime.now(timezone(timedelta(hours=9))).hour
        if a.hop and steps and all(x.split(":")[0] == "catchup" for x in steps) and 7 <= _h < 20:
            # 2026-10-27: 미수집분 보충(catchup)의 자동 이어하기가 낮 시간에 대기열을 차지해 시세·사용자 작업을 밀어냄 → 낮(07~20시)에는 이어하지 않고 밤 00:10 정기 실행에 맡김
            print(f"[chain] 낮 시간({_h}시) catchup 이어하기 생략 — 오늘 밤 00:10 정기 실행에서 계속", flush=True)
            steps = []
        def save_continue(remaining):
            """170분 제한으로 끊기면 남은 단계를 continue.txt에 남김 → 워크플로 마지막 단계가 같은 chain을 자동으로 다시 실행"""
            if not remaining or a.hop >= 8:
                return
            arg = "--hop " + str(a.hop + 1) + " --steps " + " ".join(shlex.quote(x) for x in remaining)
            Path(me).with_name("continue.txt").write_text(arg, encoding="utf-8")
            print(f"[chain] 제한 시간 도달 — 남은 단계 자동 이어하기 예약: {remaining}", flush=True)
        AI_STEPS = ("summarize", "da_ai", "fin_ai", "verify", "rawdump")   # 2026-12-06: 앞 AI 단계가 비용 상한·실패율로 중단되면(ai_halt.txt) 뒤 AI 단계는 건너뜀 — sonnet 250사 $75 사고 재발 방지
        halt_f = Path(me).with_name("ai_halt.txt")
        if halt_f.exists():
            halt_f.unlink()
        for si, st in enumerate(steps):
            nm, _, rest = st.partition(":")
            if nm in AI_STEPS and halt_f.exists():
                print(f"[chain] ⛔ {nm} {rest} 건너뜀 — 앞 단계 중단: {halt_f.read_text(encoding='utf-8')[:80]}", flush=True)
                continue
            print(f"[chain] ▶ {nm} {rest}", flush=True)
            p = subprocess.Popen([sys.executable, me, nm] + shlex.split(rest), env={**os.environ, "KOSDAQ_IN_CHAIN": "1"})   # 하위 작업은 continue.txt를 직접 쓰지 않음(chain이 관리)
            last = time.time()
            try:
                while p.poll() is None:
                    time.sleep(15)
                    if nm != "catchup" and time.time() - last >= EVERY:   # 2026-12-31: 밤 작업은 끝에 워크플로가 한 번만 반영
                        publish(f"{nm} 진행 중"); last = time.time()
            except KeyboardInterrupt:          # 170분 제한(timeout INT) → 하위 작업도 정리하고 종료(이후 단계는 워크플로가 저장·배포)
                save_continue(steps[si:])
                p.send_signal(__import__("signal").SIGINT)
                try:
                    p.wait(timeout=120)
                except Exception:  # noqa
                    p.kill()
                raise
            if nm != "catchup":
                publish(f"{nm} 완료")
    if a.job == "rating_fix":                 # 신용등급 계열사 혼입 정정(완전일치 재조회, 등급 보유사만 ~10분)
        import fss_rating
        if a.new_only:                        # 2026-11-24: --new-only = 영문이 섞인 이름인데 등급 행이 없는 회사를 한글 음역으로 재조회(SGC에너지 → 에스지씨에너지)
            import re as _re
            ccs2 = [r[0] for r in con.execute("SELECT c.corp_code FROM company c LEFT JOIN credit_rating r USING(corp_code) WHERE r.corp_code IS NULL AND c.delisted_dt IS NULL GROUP BY c.corp_code")
                    if _re.search(r"[A-Za-z&]", con.execute("SELECT corp_name FROM company WHERE corp_code=?", (r[0],)).fetchone()[0] or "")]
            print(f"[rating_fix] 영문명·등급 없음 {len(ccs2)}사 재조회", flush=True)
            fss_rating.run(set(ccs2), resume=False, con=con)
        else:
            fss_rating.fix_mismatch(con)
    if a.job in ("rating", "all"):
        import fss_rating
        fss_rating.run(set(ccs) if (a.limit or a.new_only) else None)
        try:
            __import__("rating_valid").run(con=con)      # 새로 받은 평가서의 유효기간(2026-10-26)
        except Exception as e:  # noqa
            print(f"[rating] 유효기간 보강 오류: {e}", flush=True)
    if a.job in ("news", "all"):
        import news
        news.run(set(ccs) if (a.limit or a.new_only) else None)
    if a.job == "kind":
        import kind_ir
        kind_ir.run()
    if a.job == "hk":
        import hankyung
        hankyung.run(period=a.period, max_pages=a.max_pages, pdf=not a.no_pdf)
    if a.job == "analyze":
        import analyze_report
        analyze_report.run(limit=a.limit)
    if a.job in ("profile", "all"):
        import profile
        profile.export_all()
        print("profiles/ 출력 완료")
    if a.job in ("site", "all"):
        import build_site
        build_site.build()

    if a.job == "da_accept":                  # 보류된 상각비 변화를 사람이 확인한 뒤 새 기준으로 확정(2026-12-24)
        __import__("da_guard").accept(con)
    elif a.job not in ("site", "rawdump"):     # 사이트 빌드(DB 업로드 뒤 실행) 전에 결과를 DB에 남김
        try:
            con.commit(); __import__("da_guard").check(con)
        except Exception as e:  # noqa
            print(f"[da_guard] 점검 실패: {e}", flush=True)
    record_usage(con, a.job)
    fails = con.execute("SELECT job, COUNT(*) n FROM fetch_log WHERE status='fail' GROUP BY job").fetchall()
    if fails:
        print("실패 요약:", {r["job"]: r["n"] for r in fails})


if __name__ == "__main__":
    main()
