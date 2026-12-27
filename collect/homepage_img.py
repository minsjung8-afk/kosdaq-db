"""회사 홈페이지의 제품·사업 사진 후보 수집 — 2026-12-27 사용자 '사업내용에 제품현황 사진도'. 요약자료 시안용 시험.
robots.txt를 지키고, 회사당 최대 14쪽·사진 24장. 사이트 값은 바꾸지 않으며 결과는 실행 산출물(unlisted_candidates.zip, 비공개)로만 남긴다."""
import json
import re
import time
import urllib.robotparser as rp
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (compatible; kosdaq-db/1.0)"
KW = re.compile(r"제품|상품|브랜드|사업|서비스|솔루션|포트폴리오|작품|product|business|brand|solution|service|portfolio|content", re.I)
BAD = re.compile(r"logo|icon|ico_|btn|arrow|bullet|banner_?close|sns|facebook|youtube|instagram|blog|kakao|favicon|quick|top_|footer|header|gnb|bg_|blank|loading|qr|certi|award|ceo|map", re.I)


def _get(s, u, **k):
    return s.get(u, timeout=15, headers={"User-Agent": UA, "Accept-Language": "ko"}, **k)


LOW = re.compile(r"앱|app\b|커넥트|회원|이벤트|event|고객|지원|support|채용|recruit|투자|\bir\b|esg|뉴스|news|보도|공지|notice|연혁|history|인사말|비전|조직|오시는|contact|윤리|수상|카탈로그|매장|대리점", re.I)


def _score(txt, words):
    """주력 제품 이름이 들어간 메뉴·사진 먼저, 앱·고객지원·소식·회사소개는 뒤로"""
    t = str(txt or "").lower()
    return 4 * any(w in t for w in words) + 2 * bool(re.search(r"제품|상품|product|브랜드|brand|시공|실적|portfolio|포트폴리오|작품|기종|라인업", t)) + bool(re.search(r"사업|business|솔루션|solution|서비스|공장|설비", t)) - 3 * bool(LOW.search(t))


def crawl(url, pages=14, imgs=24, words=None):
    """words: 주력 제품 낱말 — 주면 제품 메뉴부터 돌고 사진도 제품 관련 순으로 받음(2026-12-28 대동에 트랙터 대신 앱 화면이 뽑힌 문제)"""
    s = requests.Session()
    if not re.match(r"https?://", url):
        url = "https://" + url
    try:
        r = _get(s, url)
    except Exception:  # noqa
        url = url.replace("https://", "http://"); r = _get(s, url)
    base = r.url; host = urlparse(base).netloc.replace("www.", "")
    rb = rp.RobotFileParser()
    try:
        t = _get(s, urljoin(base, "/robots.txt")); rb.parse(t.text.splitlines() if t.ok and "<html" not in t.text[:300].lower() else [])
    except Exception:  # noqa
        rb.parse([])
    ok = lambda u: rb.can_fetch("kosdaq-db", u)
    if not ok(base):
        return {"base": base, "blocked": True, "pages": [], "imgs": []}
    seen, queue, found, log = {base}, [(base, "첫 화면", r)], {}, []
    while queue and len(log) < pages:
        if words is not None and len(log) > 0:
            queue.sort(key=lambda q: -_score(q[1] + ' ' + urlparse(q[0]).path, words))
        u, lab, resp = queue.pop(0)
        try:
            resp = resp or _get(s, u)
            if "html" not in resp.headers.get("content-type", ""):
                continue
            if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                resp.encoding = resp.apparent_encoding
            b = BeautifulSoup(resp.text, "html.parser")
        except Exception as e:  # noqa
            log.append([u, lab, f"실패 {str(e)[:60]}"]); continue
        title = b.title.get_text(strip=True)[:60] if b.title else ""
        log.append([u, lab, title])
        m = re.search(r"location(?:\.href)?\s*=\s*['\"]([^'\"]+)", resp.text[:3000]) if len(resp.text) < 4000 else None
        mr = b.find("meta", attrs={"http-equiv": re.compile("refresh", re.I)})
        j = m.group(1) if m else (re.sub(r".*url=", "", mr.get("content", ""), flags=re.I).strip("'\" ") if mr else None)
        if j:
            v = urljoin(resp.url, j)
            if v not in seen and ok(v):
                seen.add(v); queue.insert(0, (v, lab, None))
        for im in b.find_all("img"):
            src = im.get("data-src") or im.get("data-original") or im.get("src") or ""
            if not src or src.startswith("data:") or BAD.search(src.rsplit("/", 1)[-1]) or not re.search(r"\.(jpe?g|png|webp)", src, re.I):
                continue
            v = urljoin(resp.url, src)
            near = im.find_parent(["li", "a", "figure", "div"])
            cap = (im.get("alt") or "").strip() or (near.get_text(" ", strip=True)[:60] if near else "")
            found.setdefault(v, {"src": v, "alt": (im.get("alt") or "").strip()[:80], "near": (near.get_text(" ", strip=True)[:120] if near else ""), "cap": cap[:80], "page": resp.url, "lab": lab, "title": title})
        for el in (b.find_all(style=re.compile(r"background[^;]*url\(")) if words is not None else []):      # 배경으로 깔린 제품 사진
            for src in re.findall(r"url\(['\"]?([^'\")]+\.(?:jpe?g|png|webp)[^'\")]*)", el["style"], re.I):
                if not BAD.search(src.rsplit("/", 1)[-1]):
                    v = urljoin(resp.url, src); nt = el.get_text(" ", strip=True)[:120]
                    found.setdefault(v, {"src": v, "alt": "", "near": nt, "cap": nt[:80], "page": resp.url, "lab": lab, "title": title})
        for a in b.find_all("a", href=True):
            v = urljoin(resp.url, a["href"]).split("#")[0]; t = a.get_text(" ", strip=True)[:40]
            if urlparse(v).netloc.replace("www.", "") != host or v in seen or re.search(r"\.(pdf|zip|jpe?g|png|hwp|xlsx?)$|login|javascript|mailto", v, re.I):
                continue
            if KW.search(t) or KW.search(urlparse(v).path) or (words and any(w in t.lower() for w in words)):
                seen.add(v)
                if ok(v):
                    queue.append((v, t, None))
        time.sleep(0.5)
    out = []
    cand = sorted(found.values(), key=lambda x: (x["lab"] == "첫 화면", not x["alt"]))
    if words is not None:
        cand.sort(key=lambda x: -(_score(x["alt"] + " " + x["near"] + " " + x["src"].rsplit("/", 1)[-1], words) + _score(x["lab"] + " " + x["title"] + " " + urlparse(x["page"]).path, words)))
        cnt, first, rest = {}, [], []
        for c in cand:                                       # 한 쪽에서 6장까지만 먼저 → 여러 제품이 섞이게
            cnt[c["page"]] = cnt.get(c["page"], 0) + 1; (first if cnt[c["page"]] <= 6 else rest).append(c)
        cand = first + rest
    for c in cand:
        if len(out) >= imgs:
            break
        if not ok(c["src"]):
            continue
        try:
            g = _get(s, c["src"])
            if g.ok and 12000 < len(g.content) < 6_000_000 and "image" in g.headers.get("content-type", "image"):
                c["bytes"] = g.content; out.append(c)
        except Exception:  # noqa
            continue
        time.sleep(0.2)
    return {"base": base, "blocked": False, "pages": log, "imgs": out}


def sample(con, stocks):
    z = zipfile.ZipFile(Path("unlisted_candidates.zip"), "w")
    for sc in stocks:
        r = con.execute("SELECT corp_name, hm_url FROM company WHERE stock_code=?", (sc,)).fetchone()
        b = con.execute("SELECT b.bsns_year, b.rcept_no, COALESCE(b.full_z, b.full_text) FROM business b JOIN company c USING(corp_code) WHERE c.stock_code=? ORDER BY b.bsns_year DESC LIMIT 1", (sc,)).fetchone()
        if b and b[2]:                                      # 사업보고서 '사업의 내용' 원문(매출 및 수주상황 표) — 부문별 매출액 시안용
            from common import ztext
            z.writestr(f"{sc}/biz_{b[0]}_{b[1]}.txt", ztext(b[2]) or "")
        if not r or not r[1]:
            print(f"[홈페이지] {sc} 주소 없음", flush=True); continue
        try:
            d = crawl(r[1].strip())
        except Exception as e:  # noqa
            print(f"[홈페이지] {r[0]} {r[1]} 접속 실패 {str(e)[:100]}", flush=True); continue
        for i, c in enumerate(d["imgs"]):
            c["file"] = f"{sc}/{i:02d}" + (re.search(r"\.(jpe?g|png|webp)", c["src"], re.I).group(0).lower()); z.writestr(c["file"], c.pop("bytes"))
        z.writestr(f"{sc}/index.json", json.dumps({"name": r[0], **d}, ensure_ascii=False, indent=1))
        print(f"[홈페이지] {r[0]} {d['base']} 막힘={d['blocked']} 쪽 {len(d['pages'])} · 사진 {len(d['imgs'])}", flush=True)
        for p in d["pages"]:
            print("    ", " | ".join(str(x)[:90] for x in p), flush=True)
    z.close()


def dump(con, stocks):
    import build_site
    from common import ztext
    con.commit(); build_site.build()
    for sc in stocks:
        d = json.loads((build_site.SITE / "data" / "c" / f"{sc}.json").read_text(encoding="utf-8")); d["prices"] = []
        t = json.dumps(d, ensure_ascii=False)
        for i in range(0, len(t), 6000):
            print(f"@@J|{sc}|{json.dumps(t[i:i + 6000], ensure_ascii=False)}", flush=True)
        r = con.execute("SELECT corp_name, hm_url FROM company WHERE stock_code=?", (sc,)).fetchone()
        b = con.execute("SELECT b.bsns_year, b.rcept_no, COALESCE(b.full_z, b.full_text) FROM business b JOIN company c USING(corp_code) WHERE c.stock_code=? ORDER BY b.bsns_year DESC LIMIT 1", (sc,)).fetchone()
        tx = (ztext(b[2]) or "") if b and b[2] else ""
        hits = [m.start() for m in re.finditer(r"매출\s*실적|매출\s*및\s*수주|부문별\s*매출|매출액\s*및\s*비중|주요\s*제품\s*등의\s*현황", tx)][:5]
        for h in hits:
            print(f"@@B|{sc}|{b[0]}|{b[1]}|{json.dumps(tx[h:h + 3500], ensure_ascii=False)}", flush=True)
        try:
            w = crawl((r[1] or "").strip()) if r[1] else {"pages": [], "imgs": [], "base": None, "blocked": None}
        except Exception as e:  # noqa
            print(f"@@H|{sc}|접속 실패 {str(e)[:120]}", flush=True); continue
        print(f"@@H|{sc}|{w['base']} 막힘={w['blocked']} 쪽 {len(w['pages'])} 사진 {len(w['imgs'])}", flush=True)
        for c in w["imgs"]:
            try:
                import fitz
                p = fitz.Pixmap(c["bytes"]); wh = f"{p.width}x{p.height}"
            except Exception:  # noqa
                wh = "?"
            print("@@P|" + json.dumps({"sc": sc, "wh": wh, "kb": len(c["bytes"]) // 1024, **{k: c[k] for k in ("src", "alt", "near", "page", "lab", "title")}}, ensure_ascii=False), flush=True)
        for g in w["pages"]:
            print("@@G|" + sc + "|" + " | ".join(str(x)[:100] for x in g), flush=True)
