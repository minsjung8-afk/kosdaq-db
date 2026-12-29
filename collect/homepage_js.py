"""화면을 실제로 그려야 사진이 나오는 회사 홈페이지(자바스크립트 화면)용 사진 후보 수집 — 2026-12-28 사용자 '아직 사진 없는 회사도 많네 삼양사 삼양식품'.
homepage_img.crawl과 같은 모양의 결과. robots.txt 준수, 접속 거부(401·403·429)는 그대로 물러남, 이름(kosdaq-db/1.0)을 밝힘, 파일은 저장하지 않음."""
import re
import threading
import time
import urllib.robotparser as rp
from urllib.parse import urljoin, urlparse

from homepage_img import BAD, KW, _score

SITE = "https://kosdaq-db.pages.dev/"
_L = threading.local()
_ALL, _LOCK = [], threading.Lock()
JS_IMG = r"""() => { const O=[], near=e=>{let p=e; for(let i=0;i<4&&p;i++){const t=(p.innerText||'').trim().replace(/\s+/g,' '); if(t.length>1) return t.slice(0,120); p=p.parentElement} return ''};
 for (const e of document.images) { const s=e.currentSrc||e.src||e.dataset.src||''; if(s) O.push({src:s, alt:(e.alt||'').trim().slice(0,80), near:near(e), w:e.naturalWidth, h:e.naturalHeight}) }
 for (const e of document.querySelectorAll('div,section,a,li,span,figure,p')) { const b=getComputedStyle(e).backgroundImage; if(!b||b==='none') continue; const r=e.getBoundingClientRect(); if(r.width<200||r.height<130) continue;
   const m=b.match(/url\(["']?(.*?)["']?\)/); if(m) O.push({src:m[1], alt:'', near:near(e), w:0, h:0}) }
 return O.slice(0,400) }"""
JS_LINK = r"() => [...document.querySelectorAll('a[href]')].slice(0,1500).map(a=>[a.href,(a.innerText||a.textContent||a.title||'').trim().replace(/\s+/g,' ').slice(0,40)])"
JS_SCROLL = r"async () => { const h=Math.min(document.documentElement.scrollHeight,9000); for(let y=0;y<h;y+=700){ scrollTo(0,y); await new Promise(r=>setTimeout(r,90)) } scrollTo(0,0) }"
JS_SHOWN = r"u => new Promise(r=>{ const i=new Image(); const t=setTimeout(()=>r(0),12000); i.onload=()=>{clearTimeout(t); r(i.naturalWidth)}; i.onerror=()=>{clearTimeout(t); r(0)}; i.src=u })"


def _browser():
    b = getattr(_L, "b", None)
    if b and b.is_connected():
        return b
    from playwright.sync_api import sync_playwright
    if not getattr(_L, "p", None):
        _L.p = sync_playwright().start()
    kw = {"headless": True, "args": ["--disable-dev-shm-usage"]}
    try:
        _L.b = _L.p.chromium.launch(channel="chrome", **kw)
    except Exception:  # noqa
        _L.b = _L.p.chromium.launch(**kw)
    return _L.b


def _shown(u):
    import requests
    try:
        g = requests.get(u, timeout=12, headers={"User-Agent": "Mozilla/5.0 (compatible; kosdaq-db/1.0)", "Referer": SITE})
        return g.ok and len(g.content) > 8000 and "image" in g.headers.get("content-type", "") and "same-" not in g.headers.get("cross-origin-resource-policy", "")
    except Exception:  # noqa
        return False


def _robots(cx, base):
    """robots.txt → can_fetch 함수. 서버 오류(5xx)면 규칙을 알 수 없으므로 수집하지 않음"""
    rb = rp.RobotFileParser(); pg = cx.new_page(); txt = ""
    try:
        r = pg.goto(urljoin(base, "/robots.txt"), timeout=12000, wait_until="commit")
        if r and r.status >= 500:
            return lambda u: False
        if r and r.ok and "html" not in (r.headers.get("content-type") or ""):
            txt = r.text()
    except Exception:  # noqa
        pass
    finally:
        pg.close()
    rb.parse(txt.splitlines())
    return lambda u: rb.can_fetch("kosdaq-db", u)


def crawl(url, pages=8, imgs=24, words=None, secs=80):
    """회사마다 별도 프로세스로 — 화면이 멈춘 홈페이지 하나가 전체 실행을 붙잡지 않게(2026-12-28 한 시간 멈춤)"""
    import os, pickle, signal, subprocess, sys, tempfile
    with tempfile.TemporaryDirectory() as d:
        o = os.path.join(d, "o.pkl"); pickle.dump((url, pages, imgs, words, secs), open(os.path.join(d, "i.pkl"), "wb"))
        q = subprocess.Popen([sys.executable, os.path.abspath(__file__), d], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            q.wait(timeout=secs + 150)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(q.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        q.wait()
        if not os.path.exists(o):
            raise TimeoutError("화면 멈춤")
        r = pickle.load(open(o, "rb"))                       # 바로 위에서 우리 프로세스가 쓴 임시 파일
    if isinstance(r, str):
        raise ConnectionError(r)
    return r


def _crawl(url, pages=8, imgs=24, words=None, secs=80):
    t0 = time.time(); words = words or set(); br = _browser(); ver = br.version.split(".")[0]
    cx = br.new_context(user_agent=f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{ver}.0.0.0 Safari/537.36 kosdaq-db/1.0 (+{SITE})",
                        locale="ko-KR", viewport={"width": 1366, "height": 900}, accept_downloads=False)
    try:
        cx.set_default_timeout(15000)
        pg = cx.new_page(); got = {}
        pg.on("dialog", lambda d: d.dismiss())
        cx.on("page", lambda p: p.close() if p is not pg and getattr(cx, "_popup", False) else None)
        pg.on("response", lambda r: got.__setitem__(r.url, r) if r.request.resource_type == "image" and r.ok else None)
        url = url if re.match(r"https?://", url) else "https://" + url
        def go(u):
            r = pg.goto(u, timeout=22000, wait_until="domcontentloaded")
            try:
                pg.wait_for_load_state("networkidle", timeout=3500)
            except Exception:  # noqa
                pass
            return r
        sw = url.replace("https://", "http://") if url.startswith("https://") else url.replace("http://", "https://")
        tw = lambda u: u.replace("://www.", "://") if "://www." in u else u.replace("://", "://www.", 1)
        r = err = None; slow = 0
        for root in (url, sw, tw(url), tw(sw)):              # 주소의 https·www가 바뀐 회사가 많아 네 가지로 시도(2026-12-30). 응답이 없는 곳은 두 번까지만
            try:
                can = _robots(cx, root)
                if not can(root):
                    return {"base": root, "blocked": True, "pages": [], "imgs": []}
                r = go(root); err = None; break
            except Exception as x:  # noqa
                err = x; slow += "Timeout" in type(x).__name__
                if slow >= 2:
                    break
        if err:
            raise err
        if r and r.status in (401, 403, 429):
            return {"base": pg.url, "blocked": True, "pages": [], "imgs": [], "why": f"HTTP {r.status}"}
        base = pg.url; host = urlparse(base).netloc.replace("www.", "")
        if host != urlparse(root).netloc.replace("www.", ""):
            can = _robots(cx, base)
        if not can(base):
            return {"base": base, "blocked": True, "pages": [], "imgs": []}
        try:
            text0 = (pg.title() + " " + pg.evaluate("() => (document.body ? document.body.innerText : '')")).replace("\n", " ")[:60000]
        except Exception:  # noqa
            text0 = ""
        cx._popup = True
        seen, queue, found, log, lab = {base, root}, [], {}, [], "첫 화면"
        while True:
            try:
                pg.evaluate(JS_SCROLL); pg.wait_for_timeout(700); title = pg.title()[:60]; here = pg.url
                log.append([here, lab, title]); n6 = 0
                for x in pg.evaluate(JS_IMG):
                    v = urljoin(here, x["src"])
                    if not v.startswith("http") or v in found or BAD.search(urlparse(v).path.rsplit("/", 1)[-1]) or re.search(r"\.(svg|gif)(\?|$)", v, re.I) or (x["w"] and (x["w"] < 240 or x["h"] < 150)):
                        continue
                    b = None
                    if v in got and n6 < 40:
                        try:
                            b = got[v].body(); n6 += 1
                        except Exception:  # noqa
                            b = None
                    if b and 12000 < len(b) < 6_000_000:
                        found[v] = {"src": v, "alt": x["alt"], "near": x["near"], "cap": (x["alt"] or x["near"])[:80], "page": here, "lab": lab, "title": title, "bytes": b}
                LK = pg.evaluate(JS_LINK)
                if len(log) <= 2:                              # 입구 화면(언어 선택·들어가기만 있는 첫 쪽)이면 같은 사이트 링크를 그대로 따라감(메디톡스)
                    own = [h.split("#")[0] for h, _ in LK if urlparse(h).netloc.replace("www.", "") == host and h.split("#")[0] not in seen]
                    if 0 < len(set(own)) <= 8:
                        for v in dict.fromkeys(own):
                            if can(v) and not re.search(r"\.(pdf|zip|hwp|xlsx?)$|login|logout|member", v, re.I):
                                seen.add(v); queue.append((v, "입구"))
                for h, t in LK:
                    v = h.split("#")[0]
                    if urlparse(v).netloc.replace("www.", "") != host or v in seen or not v.startswith("http") or re.search(r"\.(pdf|zip|jpe?g|png|hwp|xlsx?)$|login|logout|cart|order|member", v, re.I):
                        continue
                    if KW.search(t) or KW.search(urlparse(v).path) or any(w in t.lower() for w in words):
                        seen.add(v)
                        if can(v):
                            queue.append((v, t))
            except Exception as e:  # noqa
                log.append([pg.url, lab, f"실패 {type(e).__name__}"])
            nxt = False
            while queue and len(log) < pages and time.time() - t0 < secs:
                queue.sort(key=lambda q: -_score(q[1] + " " + urlparse(q[0]).path, words)); u, lab = queue.pop(0); got.clear()
                try:
                    r = go(u); nxt = not r or r.ok
                    if urlparse(pg.url).netloc.replace("www.", "") != host:
                        nxt = False
                except Exception:  # noqa
                    nxt = False
                if nxt:
                    break
                log.append([u, lab, "실패"])
            if not nxt:
                break
        cand = [c for c in found.values() if can(c["src"]) or urlparse(c["src"]).netloc.replace("www.", "") != host]
        cand.sort(key=lambda x: -(_score(x["alt"] + " " + x["near"] + " " + x["src"].rsplit("/", 1)[-1], words) + _score(x["lab"] + " " + x["title"] + " " + urlparse(x["page"]).path, words)))
        cnt, first, rest = {}, [], []
        for c in cand:
            cnt[c["page"]] = cnt.get(c["page"], 0) + 1; (first if cnt[c["page"]] <= 6 else rest).append(c)
        # 우리 사이트(https)에서 불러도 실제로 보이는 주소만 — 같은 출처의 빈 화면을 만들어 브라우저로 확인
        cx._popup = False; tp = cx.new_page(); bad = []; tp.on("requestfailed", lambda r: bad.append(str(r.failure)[:60])); tp.on("response", lambda r: bad.append(f"HTTP {r.status}") if not r.ok else None); tp.route(SITE + "_t", lambda r: r.fulfill(status=200, content_type="text/html", body="<!doctype html><title>t</title>")); tp.goto(SITE + "_t"); out, cut, alt = [], 0, 0
        t1 = time.time()                                    # 표시 확인 시간은 따로(전에는 쪽 읽기가 길면 한 장도 확인 못 하고 끝남 — 아성다이소 206장)
        for c in first + rest:
            if len(out) >= imgs or time.time() - t1 > 50:
                break
            u = re.sub(r"^http://", "https://", c["src"])
            n0 = len(bad)
            try:
                w = tp.evaluate(JS_SHOWN, u)
            except Exception:  # noqa
                w = 0
            if w < 200 and any("ORB" in b for b in bad[n0:]):    # 해외 서버(수집기)에만 사진 대신 안내 화면을 주는 곳 — 국내 Chrome에서는 보임(2026-12-29 해성디에스·유진테크·티앤엘 확인). 혹시 안 보여도 사이트가 그 사진을 숨김
                w = 200; alt += 1
            if w < 200 and _shown(u):                          # 시험 화면에서만 안 보이고 실제로는 보이는 주소가 있어(해성디에스) 종전 방식으로 한 번 더 확인
                w = 200; alt += 1
            if w < 200 and c["src"].startswith("http://") and any(re.search(r"CERT|SSL|CONNECTION|TIMED_OUT|ABORTED", b) for b in bad[n0:]):
                out.append(c); alt += 1; continue               # https가 없는 홈페이지 — http 주소 그대로 두고 사이트의 /api/img가 중계(2026-12-30)
            if w >= 200:
                c["src"] = u; out.append(c)
            else:
                cut += 1
                if cut >= 12 and not out:
                    break
        return {"base": base, "blocked": False, "pages": log, "imgs": out, "cut": cut, "alt": alt, "why_cut": sorted(set(bad))[:3], "found": len(found), "text": text0}
    finally:
        try:
            cx.close()
        except Exception:  # noqa
            _L.b = None


if __name__ == "__main__":
    import os
    import pickle
    import sys
    _a = pickle.load(open(os.path.join(sys.argv[1], "i.pkl"), "rb"))
    try:
        _r = _crawl(*_a)
    except Exception as e:  # noqa
        _r = f"{type(e).__name__} {str(e).splitlines()[0][:90] if str(e) else ''}"
    pickle.dump(_r, open(os.path.join(sys.argv[1], "t.pkl"), "wb")); os.replace(os.path.join(sys.argv[1], "t.pkl"), os.path.join(sys.argv[1], "o.pkl")); os._exit(0)
