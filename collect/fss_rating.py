"""금감원 신용평가서 공시(fss.or.kr) → 회사별 신용등급 이력.
- 공개 페이지, 서버 렌더 표, GET 파라미터. robots.txt 제한 없음(2026-10-19 확인). 요청 간격 0.7초.
- 평가대상회사명 검색은 부분일치이므로 결과를 정규화된 회사명으로 다시 거른다.
- 대부분의 코스닥사는 공시 등급이 없다 → rating 테이블에 행 없음 = '유효등급 없음'.
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

from common import UA, connect, log, now

URL = "https://www.fss.or.kr/fss/job/creditRatingReport/list.do"
PAUSE = 0.7
WORKERS = 3          # FSS 응답이 회사당 4~5초라 3개 동시 조회(총 1시간 내). 과도한 부하 방지 위해 3 유지
RESUME_DAYS = 10     # 최근 N일 내 성공 로그가 있는 회사는 건너뜀(중단된 실행 이어하기)
LONG_TYPES = ("기업신용평가", "회사채", "무보증사채", "공모사채", "사모사채", "신주인수권부사채", "전환사채")   # 장기등급 성격


def norm(name: str) -> str:
    n = re.sub(r"\(주\)|주식회사|㈜|\s+", "", name or "")
    return n.lower()


def search_name(c) -> str:
    """검색어: DART 정식명에서 (주)·주식회사 제거, 없으면 KRX 약식명"""
    full = c.get("corp_name_full") or ""
    s = re.sub(r"\(주\)|주식회사|㈜", "", full).strip()
    return s or c["corp_name"]


_LAT = {"A": "에이", "B": "비", "C": "씨", "D": "디", "E": "이", "F": "에프", "G": "지", "H": "에이치", "I": "아이", "J": "제이", "K": "케이", "L": "엘", "M": "엠",
        "N": "엔", "O": "오", "P": "피", "Q": "큐", "R": "알", "S": "에스", "T": "티", "U": "유", "V": "브이", "W": "더블유", "X": "엑스", "Y": "와이", "Z": "지", "&": "앤"}


def translit(name: str) -> str:
    """영문 약칭을 금감원 표기(법인 등기 상호)의 한글 음역으로: 'SGC에너지'→'에스지씨에너지', 'SGC E&C'→'에스지씨이앤씨', 'AJ네트웍스'→'에이제이네트웍스'.
    2026-11-24 사용자 'SGC에너지 왜 등급 안 보여? 영어라 그래?': 금감원은 등기 상호 '에스지씨에너지(주)'로 올려 DART 표시명과 완전일치가 안 됨"""
    return "".join(_LAT.get(ch.upper(), ch) for ch in (name or ""))


def name_keys(c) -> set:
    """완전일치 비교용 정규화 키 집합: DART 정식명·약식명 + 영문이 섞인 이름은 한글 음역까지"""
    ks = {norm(search_name(c)), norm(c.get("corp_name"))}
    for nm in (search_name(c), c.get("corp_name") or ""):
        if re.search(r"[A-Za-z&]", nm):
            ks.add(norm(translit(nm)))
    return ks - {""}


def fetch(name: str, years=3, page=1, unit=100, sdate=None) -> str:
    today = date.today()
    params = {"menuNo": "200411", "pageIndex": page, "pageUnit": unit, "searchCompany": "", "searchAssGbn": "", "searchTargetCoNm": name,
              "searchTargetTypeKor": "", "searchCnd": "1", "sdate": sdate or (today - timedelta(days=365 * years)).isoformat(),
              "edate": today.isoformat()}
    r = requests.get(URL + "?" + urlencode(params), headers=UA, timeout=30)
    r.raise_for_status()
    return r.text


def parse(html: str):
    """열: 번호, 평가회사, 평가대상회사, 평가대상종류, 평가구분, 공시일자, 평가등급, 등급감시, 등급전망, 첨부"""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tr in soup.select("table tbody tr"):
        cells = tr.find_all("td")
        tds = [td.get_text(" ", strip=True) for td in cells]
        if len(tds) < 9 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", tds[5]):
            continue
        a = cells[9].find("a") if len(cells) > 9 else None
        href = a.get("href") if a else None
        if href and href.startswith("/"):
            href = "https://www.fss.or.kr" + href
        out.append({"agency": tds[1], "target": tds[2], "ttype": tds[3], "kind": tds[4], "disc_dt": tds[5],
                    "grade": tds[6], "watch": tds[7], "outlook": tds[8], "file_url": href})
    m = re.search(r"전체\s*(\d+)\s*건", soup.get_text(" "))
    return out, (int(m.group(1)) if m else len(out))


def _all_pages(term, years, max_pages):
    rows, page = [], 1
    while True:
        r, total = parse(fetch(term, years, page))
        rows += r
        if len(rows) >= total or not r or page >= max_pages:
            return rows, total
        page += 1
        time.sleep(PAUSE)


def fetch_company_rows(c, years=3):
    """네트워크만: 회사 1곳의 공시 행(페이지당 100행). 스레드에서 호출.
    금감원 검색은 부분일치라 '한화'로 찾으면 계열사 포함 수천 건 → 평가대상명 표기 그대로 '(주)한화'·'한화(주)'로 먼저 좁혀 찾고,
    둘 다 없을 때만 회사명 자체로 찾는다(최대 30페이지=3,000행). 최종 거르기는 store_rows의 완전일치."""
    name = search_name(c)
    keys = name_keys(c)
    rows = []
    names = [name] + ([translit(name)] if re.search(r"[A-Za-z&]", name) else [])   # 2026-11-24 영문명은 한글 음역으로도 검색
    for nm in names:
        for term in (f"(주){nm}", f"{nm}(주)"):
            r, _ = _all_pages(term, years, 10)
            rows += [x for x in r if norm(x["target"]) in keys]
            time.sleep(PAUSE)
    if not rows:
        for nm in names:
            r, _ = _all_pages(nm, years, 30)
            rows += r
            time.sleep(PAUSE)
    seen, out = set(), []
    for x in rows:                                    # 두 검색어 결과 중복 제거
        k = (x["agency"], x["ttype"], x["disc_dt"], x["grade"], x["target"])
        if k not in seen:
            seen.add(k); out.append(x)
    return out


def _ensure_target(con):
    try:
        con.execute("ALTER TABLE credit_rating ADD COLUMN target TEXT")
    except Exception:  # noqa
        pass


_AMB = None


def homonym_owner(con):
    """정규화 이름이 같은 회사가 둘 이상일 때 그 이름의 등급 주인(2026-11-02: SKC 정식명 '에스케이씨 주식회사'와 안산 비상장 '에스케이씨'(매출 232억)가
    같은 이름으로 정규화돼 SKC의 나이스 A·제145회 사채 등급과 SKC 설명이 비상장사에 붙음). 주인 = 상장사 > 자산총계 큰 회사.
    반환: {이름키: 주인 corp_code} — 겹치는 이름만"""
    global _AMB
    if _AMB is not None:
        return _AMB
    grp = {}
    for cc, nm, full, mkt, ta in con.execute("""SELECT c.corp_code, c.corp_name, c.corp_name_full, c.market,
                                                  (SELECT MAX(total_assets) FROM fin_kpi k WHERE k.corp_code=c.corp_code) FROM company c"""):
        for k in name_keys({"corp_name": nm, "corp_name_full": full}):
            grp.setdefault(k, {})[cc] = ((mkt or "") in ("KOSPI", "KOSDAQ", "KONEX"), ta or 0)
    _AMB = {k: max(v, key=lambda cc: v[cc]) for k, v in grp.items() if len(v) > 1}
    return _AMB


def fix_homonyms(con, apply=True):
    """동명 회사에 잘못 붙은 등급 행 정리: 이름이 겹치는 회사 중 주인이 아닌 회사의 그 이름 등급 행을 지우고, 그 평가서로 만든 등급 요약도 지운다"""
    _ensure_target(con)
    amb = homonym_owner(con)
    nm = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, corp_name, market FROM company")}
    keys = {r[0]: name_keys({"corp_name": r[1], "corp_name_full": r[2]})
            for r in con.execute("SELECT corp_code, corp_name, corp_name_full FROM company")}
    bad = []
    for cc, tgt, n in con.execute("SELECT corp_code, target, COUNT(*) FROM credit_rating GROUP BY corp_code, target").fetchall():
        # 평가대상명이 없는 옛 행은 그 회사 이름으로 판단
        own = amb.get(norm(tgt)) if tgt else next((amb[k] for k in keys.get(cc, ()) if k in amb), None)
        if own and own != cc:
            bad.append((cc, tgt, n, own))
    print(f"[동명등급] 이름 겹침 {len(amb)}개 · 주인 아닌 회사에 붙은 등급 {sum(b[2] for b in bad)}행 · {len({b[0] for b in bad})}사", flush=True)
    for cc, tgt, n, own in bad:
        print(f"  {nm.get(cc, ('?', ''))[0]}({cc} {nm.get(cc, ('', '?'))[1]}) ← '{tgt}' {n}행 · 주인 {nm.get(own, ('?', ''))[0]}({own} {nm.get(own, ('', '?'))[1]})", flush=True)
    if apply and bad:
        for cc, tgt, n, own in bad:
            con.execute("DELETE FROM credit_rating WHERE corp_code=? AND target IS ?", (cc, tgt))
        gone = [r[0] for r in con.execute("""SELECT s.corp_code FROM rating_summary s WHERE s.file_url IS NOT NULL AND NOT EXISTS
                     (SELECT 1 FROM credit_rating r WHERE r.corp_code=s.corp_code AND r.file_url=s.file_url)""")]
        for cc in gone:
            con.execute("DELETE FROM rating_summary WHERE corp_code=?", (cc,))
        con.commit()
        print(f"[동명등급] 삭제 완료 · 근거 평가서가 사라진 등급 요약 삭제 {len(gone)}사", flush=True)
    return bad


def store_rows(con, c, rows, replace=False):
    """평가대상회사명이 정확히 같은 행만(정규화 후). 예전 '부분일치' 허용 때문에 CJ ← CJ푸드빌·CJ대한통운, SK ← SK하이닉스 등
    계열사 등급이 섞이던 문제(2026-10-22) → 완전일치로 변경. replace=True면 그 회사의 기존 행을 지우고 다시 넣음."""
    _ensure_target(con)
    keys = name_keys(c)
    amb = homonym_owner(con)
    ok = [r for r in rows if norm(r["target"]) in keys and amb.get(norm(r["target"]), c["corp_code"]) == c["corp_code"]]   # 동명 회사면 주인에게만
    if replace:
        con.execute("DELETE FROM credit_rating WHERE corp_code=?", (c["corp_code"],))
    for r in ok:
        con.execute("""INSERT OR REPLACE INTO credit_rating (corp_code, agency, target_type, eval_kind, disc_dt, grade, watch, outlook, fetched_at, file_url, target)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (c["corp_code"], r["agency"], r["ttype"], r["kind"], r["disc_dt"], r["grade"], r["watch"], r["outlook"], now(), r["file_url"], r["target"]))
    con.commit()
    return len(ok)


def fix_mismatch(con=None, years=3):
    """기존 등급 보유사만 다시 조회해 완전일치 행으로 교체 → 바뀐 회사 목록 출력 + 잘못된 평가서로 만든 요약(rating_summary) 삭제"""
    con = con or connect()
    _ensure_target(con)
    # 대상: 지금 등급이 있는 회사 + 과거 수집에서 1건 이상 잡혔던 회사(1차 정정 때 페이지 한도로 0건이 된 한화·SK 등 포함)
    cs = [dict(r) for r in con.execute("""SELECT c.corp_code, c.corp_name, c.corp_name_full FROM company c
                                          WHERE c.corp_code IN (SELECT DISTINCT corp_code FROM credit_rating)
                                             OR c.corp_code IN (SELECT DISTINCT corp_code FROM fetch_log WHERE job='rating' AND status='ok'
                                                                AND COALESCE(msg,'0') NOT IN ('0',''))""")]
    before = {r[0]: r[1] for r in con.execute("SELECT corp_code, COUNT(*) FROM credit_rating GROUP BY corp_code")}
    print(f"[rating-fix] 등급 보유 {len(cs)}사 재조회(완전일치)", flush=True)
    changed = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [(c, ex.submit(fetch_company_rows, c, years)) for c in cs]
        for i, (c, f) in enumerate(futs, 1):
            try:
                n = store_rows(con, c, f.result(), replace=True)
                if n != before.get(c["corp_code"], 0):
                    changed.append((c["corp_name"], before.get(c["corp_code"], 0), n))
            except Exception as e:  # noqa
                log(con, c["corp_code"], "rating_fix", "fail", e)
            if i % 50 == 0:
                print(f"[rating-fix] {i}/{len(cs)} · 변경 {len(changed)}사", flush=True)
    # 요약의 근거 평가서가 더 이상 그 회사 등급 목록에 없으면 삭제(다음 요약 실행에서 올바른 평가서로 재생성)
    try:
        bad = [r[0] for r in con.execute("""SELECT s.corp_code FROM rating_summary s WHERE s.file_url IS NOT NULL AND NOT EXISTS
                     (SELECT 1 FROM credit_rating r WHERE r.corp_code=s.corp_code AND r.file_url=s.file_url)""")]
        for cc in bad:
            con.execute("DELETE FROM rating_summary WHERE corp_code=?", (cc,))
        con.commit()
        print(f"[rating-fix] 잘못된 평가서 기반 요약 삭제 {len(bad)}사", flush=True)
    except Exception as e:  # noqa
        print("[rating-fix] 요약 정리 실패:", e)
    print(f"[rating-fix] 등급 행 수가 바뀐 회사 {len(changed)}사:", flush=True)
    for nm, a, b in sorted(changed, key=lambda x: x[1] - x[2], reverse=True):
        print(f"  {nm}: {a} → {b}건", flush=True)
    log(con, "-", "rating_fix", "ok", f"{len(cs)} checked / {len(changed)} changed")
    return changed


def collect_company(con, c, years=3):
    return store_rows(con, c, fetch_company_rows(c, years))


def run(corp_codes=None, years=3, resume=True, budget_min=None, only_if_running=False, con=None):
    """budget_min: 시간 예산(분, 기본 환경변수 RATING_BUDGET_MIN 또는 150)
    only_if_running: 야간 catchup용 — 최근 RESUME_DAYS일 안에 시작된 전수 조회가 덜 끝났을 때만 이어서(아니면 즉시 반환)"""
    con = con or connect()
    cut = (date.today() - timedelta(days=RESUME_DAYS)).isoformat()
    if only_if_running:
        # 2026-12-31: '최근 10일'이 날마다 밀려서, 전수 조회(1·15일)를 다 끝낸 뒤에도 10일 지난 회사가 매일 다시 대상이 됨(11일 내내 18~50분) → 이번 회차 시작일(1일 또는 15일)에 고정
        t = date.today(); cyc = t.replace(day=15 if t.day >= 15 else 1)
        cut = (cyc - timedelta(days=RESUME_DAYS)).isoformat()
        st = con.execute("SELECT MIN(at) FROM fetch_log WHERE job='rating' AND status='ok' AND at >= ?", (cyc.isoformat(),)).fetchone()[0]
        if not st:
            print("[rating] 진행 중인 전수 조회 없음 — 건너뜀", flush=True)
            return 0
    q = "SELECT corp_code, corp_name, corp_name_full FROM company ORDER BY corp_name"
    cs = [dict(r) for r in con.execute(q)]
    # 2026-11-15: 11/15 전수 조회가 150분 제한으로 2,100/3,175사에서 멈춤 — 이름순이라 매번 뒤쪽(약 1,000사)이 다음 달까지 빠짐.
    #   마지막 조회가 오래된 회사부터(한 번도 안 된 회사 최우선) 조회하고, 남은 분량은 야간 catchup이 이어받는다
    last = {r[0]: r[1] for r in con.execute("SELECT corp_code, MAX(at) FROM fetch_log WHERE job='rating' AND status='ok' GROUP BY corp_code")}
    cs.sort(key=lambda c: last.get(c["corp_code"]) or "")
    if corp_codes:
        cs = [c for c in cs if c["corp_code"] in corp_codes]
    if resume:
        done = {r[0] for r in con.execute("SELECT corp_code FROM fetch_log WHERE job='rating' AND status='ok' AND at >= ?", (cut,))}
        if done:
            cs = [c for c in cs if c["corp_code"] not in done]
            print(f"[rating] 최근 {RESUME_DAYS}일 내 완료 {len(done)}사 제외 → {len(cs)}사", flush=True)
    hit = 0
    # 2026-11-01 사고: 2,753사 × 약 4.3초 ≈ 3.3시간 → 170분 INT가 와도 미리 넣어둔 futures가 다 끝날 때까지 풀 종료를 기다리다
    # 180분 job 제한에 걸려 취소 → 저장·업로드 전부 건너뜀(2,500사 진행분 유실). 200사 묶음으로 넣고, 예산(기본 150분) 초과나 INT면
    # 남은 작업을 취소하고 커밋 후 정상 종료 — 다음 run이 '최근 10일 완료분 제외'로 이어받는다
    import os, signal
    budget = float(budget_min if budget_min else os.environ.get("RATING_BUDGET_MIN", "150")) * 60
    t0 = time.time()
    stop = {"v": False}
    prev = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, lambda *_: stop.__setitem__("v", True))
    i = 0
    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for b0 in range(0, len(cs), 200):
                if stop["v"] or time.time() - t0 > budget:
                    print(f"[rating] {'INT' if stop['v'] else '시간 예산 초과'} — {i}/{len(cs)}에서 정상 종료(진행분 저장, 다음 실행이 이어받음)", flush=True)
                    break
                futs = [(c, ex.submit(fetch_company_rows, c, years)) for c in cs[b0:b0 + 200]]   # 네트워크는 병렬, DB 쓰기는 순차
                for c, f in futs:
                    i += 1
                    try:
                        n = store_rows(con, c, f.result())
                        log(con, c["corp_code"], "rating", "ok", n)
                        if n:
                            hit += 1
                    except Exception as e:  # noqa
                        log(con, c["corp_code"], "rating", "fail", e)
                    if i % 100 == 0:
                        print(f"[rating] {i}/{len(cs)}, 등급 보유 {hit} · {int(time.time() - t0) // 60}분", flush=True)
                con.commit()
    finally:
        signal.signal(signal.SIGINT, prev)
    con.commit()
    log(con, "-", "rating", "ok", f"{i}/{len(cs)} checked / {hit} rated")
    return con


if __name__ == "__main__":
    rows, total = parse(fetch("에스케이해운"))
    print(total, rows[:3])


def run_delta(con=None, days=3, max_pages=20):
    """매일(daily): 최근 N일 금감원 신용평가서 공시 전체 목록(회사명 필터 없음, 100행/페이지)에서 당사 수록 회사 완전일치 행만 저장.
    월 2회 전수 조회(rating) 사이의 등급 변동·신규 평가서를 1일 지연으로 반영. HTTP 1~5콜, DART 호출 없음.
    반환: (신규 행 수, 변동 회사 corp_code 집합)."""
    con = con or connect()
    _ensure_target(con)
    sdate = (date.today() - timedelta(days=days)).isoformat()
    rows, page = [], 1
    while True:
        r, total = parse(fetch("", page=page, sdate=sdate))
        rows += r
        if len(rows) >= total or not r or page >= max_pages:
            break
        page += 1
        time.sleep(PAUSE)
    cs = [dict(x) for x in con.execute("SELECT corp_code, corp_name, corp_name_full FROM company")]
    by_key = {}
    amb = homonym_owner(con)
    byc = {c["corp_code"]: c for c in cs}
    for c in cs:
        for k in name_keys(c):
            by_key.setdefault(k, byc.get(amb.get(k)) or c)     # 동명 회사면 주인(상장사 > 자산 큰 회사)
    have = {(r[0], r[1], r[2], r[3], r[4]) for r in con.execute("SELECT corp_code, agency, target_type, disc_dt, grade FROM credit_rating WHERE disc_dt >= ?", (sdate,))}
    new, changed = 0, set()
    for x in rows:
        c = by_key.get(norm(x["target"]))
        if not c:
            continue
        key = (c["corp_code"], x["agency"], x["ttype"], x["disc_dt"], x["grade"])
        if key in have:
            continue
        con.execute("""INSERT OR REPLACE INTO credit_rating (corp_code, agency, target_type, eval_kind, disc_dt, grade, watch, outlook, fetched_at, file_url, target)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (c["corp_code"], x["agency"], x["ttype"], x["kind"], x["disc_dt"], x["grade"], x["watch"], x["outlook"], now(), x["file_url"], x["target"]))
        have.add(key); new += 1; changed.add(c["corp_code"])
    con.commit()                                   # 요약(rating_summary)은 summarize 증분이 disc_dt 비교로 알아서 재생성(다음 00:10 catchup)
    log(con, "-", "rating_delta", "ok", f"{sdate}~ 목록 {len(rows)}행 · 신규 {new}행 · {len(changed)}사")
    print(f"[rating-delta] 최근 {days}일 금감원 목록 {len(rows)}행 → 당사 회사 신규 {new}행 ({len(changed)}사)" + (": " + ", ".join(sorted({x['target'] for x in rows if by_key.get(norm(x['target'])) and by_key[norm(x['target'])]['corp_code'] in changed})[:10]) if changed else ""), flush=True)
    return new, changed
