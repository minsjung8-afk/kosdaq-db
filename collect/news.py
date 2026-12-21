"""뉴스 헤드라인: 제목·언론사·날짜·링크만 저장(본문 저장 안 함). 최근 90일만 보관.
출처(2026-12-21 개편 — 대동 회생 기사(12/18)가 12/10 기사에서 멈춰 있던 문제):
  ① 네이버 검색 API(뉴스, 최신순) — GitHub Secrets에 NAVER_CLIENT_ID·NAVER_CLIENT_SECRET가 있을 때만
  ② Google News RSS(키 불필요, 최근 30일로 한정해 최신 기사가 관련도순 100건 밖으로 밀리지 않게)
  - 12/21 실측: GitHub 러너에서 Google 요청이 1,300사 연속 실패(저장 0, 3.5시간 소모) → 연속 실패 시 그 출처는 끄고,
    쓸 출처가 없으면 바로 중단한다(남은 회사는 다음 실행에서 이어짐).
  - 짧은 회사명(3자 이하·영문)은 제목에서 회사명이 단어로 끝나는 경우만 남긴다('대동' ↔ '대동금속' 구분).
    종전에는 검색어에 '코스닥'을 붙였는데, 코스피 상장사(대동 등)·비상장사 기사가 빠지는 원인이었다.
  - 순서: 최근 3일 안에 주요 공시가 난 회사 → 상장사 → 나머지, 같은 그룹 안에서는 마지막 수집이 오래된 순.
"""
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import quote, urlparse

import requests

from common import UA, connect, log, now

RSS = "https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
NAVER = "https://openapi.naver.com/v1/search/news.json"
PAUSE = 1.2
KEEP_DAYS = 90
RESUME_HOURS = 36    # 최근 N시간 안에 성공한 회사는 건너뜀(종전 '3일·날짜 단위'라 월·수·금 실행 중 실제로는 주 1회만 갱신)
FAIL_STOP = 12       # 한 출처가 연속 N번 실패하면 그 출처는 이번 실행에서 끔
KST = timezone(timedelta(hours=9))
_PARTICLE = r"(?:은|는|이|가|을|를|의|도|와|과|에|로|측)?"


def _norm(s):
    return re.sub(r"\s|\(주\)|주식회사|㈜", "", s or "").lower()


def _strict(name):
    return len(_norm(name)) <= 3 or name.isascii()


def title_hit(name, title):
    """제목에 회사명이 들어 있는지. 짧은 이름은 앞뒤가 다른 글자로 이어지지 않을 때만(조사는 허용)."""
    if not _strict(name):
        return _norm(name) in _norm(title)
    nm = re.sub(r"\(주\)|주식회사|㈜", "", name).strip()
    pat = r"(?<![가-힣A-Za-z0-9])" + re.escape(nm) + _PARTICLE + r"(?![가-힣A-Za-z0-9])"
    return re.search(pat, title, flags=re.I) is not None


def _kdate(s):
    try:
        return parsedate_to_datetime(s).astimezone(KST).strftime("%Y-%m-%d")
    except Exception:  # noqa
        return None


def fetch_google(name):
    q = f'"{name}" when:30d'
    r = requests.get(RSS.format(q=quote(q)), headers=UA, timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out = []
    for it in root.iter("item"):
        title = re.sub(r"\s+-\s+[^-]{1,30}$", "", (it.findtext("title") or "").strip())   # 제목 끝 ' - 언론사' 제거
        out.append({"title": title, "url": it.findtext("link") or "", "source": it.findtext("source") or "", "dt": _kdate(it.findtext("pubDate") or "")})
    return out


def fetch_naver(name):
    h = {"X-Naver-Client-Id": os.environ["NAVER_CLIENT_ID"], "X-Naver-Client-Secret": os.environ["NAVER_CLIENT_SECRET"]}
    r = requests.get(NAVER, params={"query": f'"{name}"', "display": 100, "sort": "date"}, headers=h, timeout=20)
    r.raise_for_status()
    out = []
    for it in r.json().get("items", []):
        title = unescape(re.sub(r"</?b>", "", it.get("title") or "")).strip()
        url = it.get("originallink") or it.get("link") or ""
        src = (urlparse(url).netloc or "").replace("www.", "")
        out.append({"title": title, "url": url, "source": src, "dt": _kdate(it.get("pubDate") or "")})
    return out


def sources():
    s = []
    if os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET"):
        s.append(["naver", fetch_naver, 0])
    s.append(["google", fetch_google, 0])
    return s


def collect_company(con, c, srcs, errs):
    """출처를 차례로 시도해 처음 성공한 결과를 저장. 모두 실패하면 예외."""
    last = None
    for s in srcs:
        if s[2] >= FAIL_STOP:
            continue
        try:
            items = s[1](c["corp_name"])
            s[2] = 0
            break
        except Exception as e:  # noqa
            s[2] += 1
            last = f"{s[0]}: {type(e).__name__} {str(e)[:150]}"
            if len(errs) < 5:
                errs.append(last)
    else:
        raise RuntimeError(last or "사용 가능한 뉴스 출처 없음")
    cut = (datetime.now(KST) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    n = 0
    for it in items:
        if not it["dt"] or it["dt"] < cut or not title_hit(c["corp_name"], it["title"]):
            continue
        con.execute("INSERT OR IGNORE INTO news (corp_code, dt, title, source, url, fetched_at) VALUES (?,?,?,?,?,?)",
                    (c["corp_code"], it["dt"], it["title"], it["source"], it["url"], now()))
        n += 1
    con.execute("DELETE FROM news WHERE corp_code=? AND dt < ?", (c["corp_code"], cut))
    con.commit()
    return n


def _order(con, cs):
    """주요 공시 3일 이내 → 상장사 → 나머지, 그룹 안에서는 마지막 성공 수집이 오래된 순."""
    d3 = (datetime.now(KST) - timedelta(days=3)).strftime("%Y%m%d")
    hot = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM disclosure_event WHERE rcept_dt >= ?", (d3,))}
    last = {r[0]: r[1] for r in con.execute("SELECT corp_code, MAX(at) FROM fetch_log WHERE job='news' AND status='ok' GROUP BY corp_code")}
    return sorted(cs, key=lambda c: (0 if c["corp_code"] in hot else 1 if c.get("stock_code") else 2, last.get(c["corp_code"], "")))


def run(corp_codes=None, limit=None, resume_hours=RESUME_HOURS, tag="news"):
    con = connect()
    cs = [dict(r) for r in con.execute("SELECT corp_code, corp_name, stock_code FROM company")]
    if corp_codes:
        cs = [c for c in cs if c["corp_code"] in corp_codes]
    done = {r[0] for r in con.execute("SELECT corp_code FROM fetch_log WHERE job='news' AND status='ok' AND at >= datetime('now', ?)", (f"-{resume_hours} hours",))}
    if done:
        cs = [c for c in cs if c["corp_code"] not in done]
        print(f"[{tag}] 최근 {resume_hours}시간 내 완료 {len(done)}사 제외 → {len(cs)}사", flush=True)
    cs = _order(con, cs)[: limit or None]
    srcs, errs = sources(), []
    print(f"[{tag}] 출처: {', '.join(s[0] for s in srcs)}", flush=True)
    tot = ok = 0
    for i, c in enumerate(cs, 1):
        if all(s[2] >= FAIL_STOP for s in srcs):
            print(f"[{tag}] 모든 출처가 연속 {FAIL_STOP}회 실패 — 중단({i - 1}/{len(cs)}사 처리, 남은 회사는 다음 실행). 오류 예: {errs}", flush=True)
            break
        try:
            n = collect_company(con, c, srcs, errs)
            tot += n; ok += 1
            log(con, c["corp_code"], "news", "ok", n)
        except Exception as e:  # noqa
            log(con, c["corp_code"], "news", "fail", e)
        if i % 100 == 0:
            print(f"[{tag}] {i}/{len(cs)}, 성공 {ok}, 저장 {tot}", flush=True)
        time.sleep(PAUSE)
    if errs:
        print(f"[{tag}] 오류 예: {errs}", flush=True)
    log(con, "-", "news", "ok", f"{len(cs)} companies / ok {ok} / {tot} items")
    return con


def run_priority(con=None, days=2, limit=80):
    """아침 daily: 최근 days일 안에 주요 공시(회생·거래정지·유상증자 등)가 난 회사만, 12시간 안에 받은 회사는 빼고 limit사."""
    c0 = con or connect()
    d = (datetime.now(KST) - timedelta(days=days)).strftime("%Y%m%d")
    hot = {r[0] for r in c0.execute("SELECT DISTINCT corp_code FROM disclosure_event WHERE rcept_dt >= ?", (d,))}
    if not hot:
        print("[news-hot] 최근 주요 공시 회사 없음", flush=True)
        return
    run(hot, limit=limit, resume_hours=12, tag="news-hot")


if __name__ == "__main__":
    for nm, t in [("대동", "'농기계 1위' 대동 \"서울회생법원에 회생절차 개시 신청\""), ("대동", "대동금속 3분기 실적"),
                  ("대동", "대동은 18일 회생 신청"), ("SK", "SK, 자사주 소각"), ("SK", "SKT 요금제"), ("에코프로", "에코프로비엠 실적")]:
        print(nm, "|", t, "→", title_hit(nm, t))
