"""요약자료 보강 — 2026-12-27 사용자 '수집해봐'(상장사 100곳 시험): ① 홈페이지 제품·사업 사진 주소 ② 사업부문별 매출액 ③ 비어 있는 주주표 다시 받기
사진: 파일은 저장하지 않고 주소·설명만 저장(회사 저작물이라 출력할 때 원래 주소에서 불러오고 출처 표시). robots.txt 준수(homepage_img.crawl).
매출: AI가 옮긴 숫자를 그대로 믿지 않음 — ⓐ 숫자가 원문에 있는가 ⓑ 부문 합 = 합계 ⓒ 합계 = DB 매출액(연결·별도) 세 가지를 코드로 확인한 것만 저장."""
import base64
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import requests

import homepage_img
from common import dart_get, to_num, ztext
from da_ai import PRICES, _think

SITE = "https://kosdaq-db.pages.dev/"
Q_SUM = "SELECT summary_json FROM business WHERE corp_code=? AND summary_json IS NOT NULL ORDER BY bsns_year DESC LIMIT 1"
P_PHOTO = """회사 '{nm}'({ind}) 홈페이지 사진이다. 여신 심사역이 '이 회사가 무엇을 팔아 돈을 버는지' 한눈에 알도록 요약자료에 넣을 사진을 고른다.
이 회사의 매출 구성(주력 순):
{prod}

넣을 수 있는 사진: 위 매출 구성에 있는 제품·상품의 실물, 그 제품을 만드는 공장·설비, 건설·플랜트·운송·에너지처럼 시설 자체가 사업이면 시공 실적·선박·발전소 등, 콘텐츠·게임·소프트웨어·플랫폼 회사면 작품·게임·프로그램 화면.
제품 이름이 위 글과 똑같지 않아도 그 종류에 속하면 넣는다(예: '반도체 장비' 회사의 본더·테스터).
넣지 않는 사진(하나라도 해당하면 제외): 속옷·수영복 착용 모델, 매출이 작은 부가 서비스·앱 안내(제조·유통사의 고객용 앱 화면 포함), 글자·설명문이 많은 이미지·배너·도표·개념도·인증서, 사옥·전시회·행사·기념식·상품권·사회공헌, 사람·풍경·추상 그림 같은 분위기 사진, 무엇인지 확실하지 않은 사진, 이미 고른 것과 같은 제품.
주력 제품부터 최대 4장, 서로 다른 제품으로. 확실히 맞는 것만 넣고, 1~2장뿐이거나 하나도 없어도 된다(억지로 채우지 않는다).
사진 위 검은 띠의 'No. 번호'가 그 사진의 번호이고, 바로 앞에 같은 [번호]의 글이 있다. i에는 반드시 그 사진에 새겨진 번호를 적는다. 먼저 see에 사진에 실제로 보이는 것을 적고, prod에 위 매출 구성 중 해당하는 줄 번호를 적는다. 해당하는 줄이 없으면 고르지 않는다. 다만 매출 구성이 'PC·모바일·콘솔'이나 '국내·해외'처럼 플랫폼·지역으로만 나뉜 회사는, 그렇게 파는 작품·제품이면 가장 가까운 줄 번호를 적는다.
설명(cap)은 18자 이내 제품·사업 이름. 대체글·주변글·메뉴에 없는 모델명·수치는 지어내지 않는다.
JSON만 출력: {{"pick":[{{"i":번호,"see":"보이는 것 15자 이내","prod":줄 번호,"text_heavy":true/false,"cap":"설명"}}]}}"""
P_SEG = """사업보고서 「사업의 내용」에서 이 회사의 부문별(또는 제품별) 매출액 표 하나를 옮긴다. 셀은 ' |'와 줄바꿈으로 나뉘어 있고, 병합 셀 때문에 앞 칸이 빠진 행이 있다.
고르는 순서: ① 여러 연도가 있는 「매출 및 수주상황 — 매출실적」 표 ② 없으면 「주요 제품 및 서비스」의 매출액 표. 종속회사별로 표가 나뉘면 회사 전체(연결) 합계가 있는 표. 부문이 많으면 가장 상위 구분을 쓴다(12행 이내).
규칙: 숫자는 원문 표기 그대로(쉼표 포함, 음수는 원문 모양 그대로) 문자열로. 계산해서 만든 숫자 금지. 소계 행은 넣지 않는다(상위 구분의 소계만 있는 표면 그 소계를 부문 행으로 쓰고 하위 행은 뺀다). 내부거래·연결조정 행은 adj에. 연간(사업연도 전체) 금액만, 최근 연도부터.
JSON만 출력: {"unit":"원|천원|백만원|억원","years":[최근 연도부터 표에 있는 연간 열 수만큼 1,2,3],"rows":[{"seg":"부문","item":"품목·하위 구분 또는 빈칸","v":["최근","직전","전전"]}],"adj":[{"name":"내부거래","v":["최근","직전","전전"]}] 또는 null,"total":["최근","직전","전전"]}
표가 없으면 {"rows":[]}"""


def _tables(con):
    con.execute("CREATE TABLE IF NOT EXISTS brief_photo (corp_code TEXT PRIMARY KEY, json TEXT, note TEXT, at TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS brief_seg (corp_code TEXT PRIMARY KEY, bsns_year TEXT, rcept_no TEXT, json TEXT, note TEXT, at TEXT)")


_LT = {"에이": "a", "비": "b", "씨": "c", "디": "d", "이": "e", "에프": "f", "지": "g", "에이치": "h", "아이": "i", "제이": "j", "케이": "k", "엘": "l", "엠": "m", "엔": "n", "오": "o", "피": "p", "큐": "q", "알": "r", "에스": "s", "티": "t", "유": "u", "브이": "v", "더블유": "w", "엑스": "x", "와이": "y", "제트": "z"}
NOURL = "(COALESCE(c.hm_url,'') NOT LIKE '%_.__%' OR c.hm_url LIKE '%,%' OR c.hm_url LIKE '%.-%')"      # 홈페이지 칸이 비었거나 '-' 같은 값


def _latin(n):
    """회사명 앞의 한글로 적은 알파벳 두 글자 이상을 영문으로: 에이치디현대 → hd현대"""
    ks = sorted(_LT, key=len, reverse=True); i, o, V = 0, "", set()
    while True:
        k = next((k for k in ks if n.startswith(k, i)), None)
        if not k:
            break
        o += _LT[k]; i += len(k)
        if len(o) >= 2:
            V.add(o + n[i:])                                # 어디까지가 알파벳인지 모르므로 길이별로 모두(엘에스오토모티브 → ls오토모티브)
    return V


def find_home(con, usd=5.0, top=150):
    """홈페이지 주소가 없는 회사(2026-12-30 사용자 '사진 없는 회사 아직 많네' — 1,626곳): AI가 확실히 아는 공식 주소만 받고, 매출 상위·등급 보유는 웹검색으로 한 번 더. company.hm_url은 바꾸지 않고 home_found에 따로 보관.
    여기서는 후보일 뿐 — 접속한 화면에 회사 이름·사업자번호가 있어야 쓴다(_photo_one의 chk)"""
    import anthropic
    con.execute("CREATE TABLE IF NOT EXISTS home_found (corp_code TEXT PRIMARY KEY, url TEXT, how TEXT, at TEXT)")
    done = {r[0]: r[1] for r in con.execute("SELECT corp_code, how FROM home_found")}
    L = [dict(r) for r in con.execute("""SELECT c.corp_code, c.corp_name, c.adres, c.ceo_nm, c.sector_krx, EXISTS(SELECT 1 FROM credit_rating r WHERE r.corp_code=c.corp_code) rt,
         (SELECT MAX(revenue) FROM fin_kpi k WHERE k.corp_code=c.corp_code AND bsns_year>='2024') rev FROM company c WHERE """ + NOURL + """ AND c.delisted_dt IS NULL""")]
    L = [x for x in L if not re.search(r"스팩|기업인수목적|유동화|제\d+차|피에프브이|PFV|위탁관리|부동산투자회사", x["corp_name"]) and not FIN.search(x["corp_name"] + (x["sector_krx"] or ""))]
    L.sort(key=lambda x: (-x["rt"], -(x["rev"] or 0))); cl = anthropic.Anthropic(); cost = 0.0; n = 0
    line = lambda i, x: f"[{i}] {x['corp_name']} · 대표 {x['ceo_nm'] or '-'} · {(x['adres'] or '-')[:34]} · {x['sector_krx'] or '-'}"
    ok = lambda u: u if isinstance(u, str) and re.match(r"https?://[\w.\-]+\.[a-z]{2,}(/\S*)?$", u) and not re.search(r"naver|daum|tistory|saramin|jobkorea|catch\.co|dart\.fss|linkedin|facebook|instagram|youtube|wikipedia|namu\.wiki|wanted\.co", u) else None
    T = [x for x in L if x["corp_code"] not in done]; Bs = [T[i:i + 25] for i in range(0, len(T), 25)]
    P = "다음 한국 회사들의 공식 홈페이지 첫 화면 주소를 적어라. 확실히 아는 것만 적고, 조금이라도 불확실하면 null. 모회사·다른 계열사 주소를 대신 적지 말 것(그 회사 전용 화면이 모회사 사이트 안에 있으면 그 화면 주소는 가능).\nJSON만: {\"r\": {\"0\": \"https://…\" 또는 null, …}}\n"
    with ThreadPoolExecutor(6) as ex:
        F = {ex.submit(_ask, cl, "claude-sonnet-5-5", P + "\n".join(line(i, x) for i, x in enumerate(b)), 2500): b for b in Bs}
        for f in as_completed(F):
            try:
                r, u = f.result()
            except Exception as e:  # noqa
                print(f"[홈페이지] 오류 {type(e).__name__} {str(e)[:90]}", flush=True); continue
            cost += u; r = (r or {}).get("r") or {}
            for i, x in enumerate(F[f]):
                v = ok(r.get(str(i))); n += bool(v)
                con.execute("INSERT OR REPLACE INTO home_found VALUES (?,?,?,datetime('now'))", (x["corp_code"], v, "AI")); done[x["corp_code"]] = "AI"
            con.commit()
    print(f"[홈페이지] 대상 {len(T)}사 · AI가 아는 주소 {n}곳 · ${cost:.2f}", flush=True)
    has = {r[0] for r in con.execute("SELECT corp_code FROM home_found WHERE url IS NOT NULL")}; W = [x for x in L if x["corp_code"] not in has and done.get(x["corp_code"]) == "AI"][:top]; m = 0

    def web(x):
        g = cl.messages.create(model="claude-sonnet-5-5", max_tokens=1200, tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 1, "user_location": {"type": "approximate", "country": "KR"}}],
                               messages=[{"role": "user", "content": f"한국 회사의 공식 홈페이지 첫 화면 주소를 웹검색 한 번으로 찾아라: {line(0, x)[4:]}. 채용·기업정보·블로그·모회사 사이트는 안 됨. 못 찾으면 null. 마지막 줄에 JSON만: {{\"u\": \"https://…\" 또는 null}}"}])
        t = "".join(b.text for b in g.content if getattr(b, "type", "") == "text"); j = re.findall(r"\{[^{}]*\"u\"[^{}]*\}", t); p = PRICES["claude-sonnet-5-5"]
        ns = getattr(getattr(g.usage, "server_tool_use", None), "web_search_requests", 0) or 0
        return (json.loads(j[-1]).get("u") if j else None), (g.usage.input_tokens * p[0] + g.usage.output_tokens * p[1]) / 1e6 + ns * 0.01
    with ThreadPoolExecutor(4) as ex:
        F = {ex.submit(web, x): x for x in W}
        for f in as_completed(F):
            if cost > usd:
                [g.cancel() for g in F]; print("[홈페이지] 비용 상한", flush=True); break
            try:
                v, u = f.result()
            except Exception as e:  # noqa
                print(f"[홈페이지] 검색 오류 {type(e).__name__} {str(e)[:120]}", flush=True); continue
            cost += u; v = ok(v); m += bool(v)
            con.execute("INSERT OR REPLACE INTO home_found VALUES (?,?,?,datetime('now'))", (F[f]["corp_code"], v, "웹검색")); con.commit()
    print(f"[홈페이지] 웹검색 {len(W)}사 중 {m}곳 · 합계 ${cost:.2f}", flush=True)
    print("[홈페이지] 예: " + ", ".join(f"{r[0]}={r[1]}({r[2]})" for r in con.execute("SELECT c.corp_name, h.url, h.how FROM home_found h JOIN company c USING(corp_code) WHERE h.url IS NOT NULL LIMIT 400")), flush=True)
    return cost


def _ask(cl, model, content, mt):
    m = cl.messages.create(model=model, **_think(model), max_tokens=mt, messages=[{"role": "user", "content": content}])
    p = PRICES[model]; usd = (m.usage.input_tokens * p[0] + m.usage.output_tokens * p[1]) / 1e6
    t = "".join(b.text for b in m.content if getattr(b, "type", "") == "text"); j = re.search(r"\{.*\}", t, re.S)
    try:
        return json.loads(j.group(0)) if j else None, usd
    except ValueError:
        return None, usd


# ── 사진 ─────────────────────────────────────────────
def _shown(src):
    """사이트(https)에서 불러도 보이는 주소인지: http만 되는 주소와 외부 표시 차단을 걸러냄 → 쓸 주소 또는 None"""
    u = re.sub(r"^http://", "https://", src)
    try:
        g = requests.get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0 (compatible; kosdaq-db/1.0)", "Referer": SITE})
        return u if g.ok and len(g.content) > 8000 and "image" in g.headers.get("content-type", "") and "same-" not in g.headers.get("cross-origin-resource-policy", "") else None
    except Exception:  # noqa
        return None


def _products(con, cc):
    """→ (AI에게 줄 매출 구성 줄들, 메뉴를 고를 때 쓸 제품 낱말)"""
    L = []
    r = con.execute("SELECT json FROM brief_seg WHERE corp_code=? AND json IS NOT NULL", (cc,)).fetchone()
    if r:
        g = json.loads(r[0]); t = g["total"][0] or 0
        L += [(f"{x['seg']} {x['item']}".strip(), x["v"][0] / t * 100 if t and x["v"][0] else 0) for x in g["rows"] if "연결조정" not in x["seg"]]
    try:
        b = con.execute(Q_SUM, (cc,)).fetchone(); m = (json.loads(b[0]) if b and b[0] else {}).get("main_products") or []
        L += [(str(x.get("name") or ""), x.get("revenue_share_pct") or 0, 1) if isinstance(x, dict) else (str(x), 0) for x in (m if isinstance(m, list) else [m])]
    except Exception:  # noqa
        pass
    M = [x for x in L if x[2:] and x[1]]                    # 화면의 '주요 제품·매출비중' 막대와 같은 비중을 쓰도록, 그 자료에 비중이 있으면 그것만(성보: 막대 37%인데 사진 옆 13%로 보이던 문제)
    L = [x[:2] for x in (M or L)]
    L = sorted([x for x in L if x[0]], key=lambda x: -float(x[1] or 0))[:12]
    stop = {"내수", "수출", "국내", "해외", "기타", "제품", "상품", "매출", "사업", "부문", "사업부문", "용역", "서비스", "제조", "판매", "합계", "관련", "포함", "제품매출", "상품매출", "기타매출", "임대", "공사"}
    w = {y.lower() for x in L for y in re.findall(r"[가-힣A-Za-z]{2,}", x[0])} - stop
    return "\n".join(f"{i + 1}. {a}" + (f" ({float(p):.0f}%)" if p else "") for i, (a, p) in enumerate(L)), {re.sub(r"(사업부문|사업|부문|제품|판매|제조)$", "", y) or y for y in w if len(y) >= 2}, len(L)


def _share(txt, i):
    """매출 구성 i번째 줄의 비중(%) — 없으면 None"""
    L = txt.split("\n") if txt else []
    m = re.search(r"\((\d+)%\)$", L[i - 1]) if isinstance(i, int) and 1 <= i <= len(L) else None
    return int(m.group(1)) if m else None


def _tag(im, i):
    """사진 왼쪽 위에 번호를 새김 — 여러 장을 한꺼번에 주면 AI가 앞뒤 사진의 설명을 바꿔 붙임(2026-12-28 SB성보: 설명이 한 칸씩 밀림)"""
    from PIL import Image, ImageDraw, ImageFont
    im = im.copy(); im.thumbnail((420, 420)); cv = Image.new("RGB", (im.width, im.height + 34), "white"); cv.paste(im, (0, 34)); d = ImageDraw.Draw(cv)
    d.rectangle([0, 0, cv.width, 32], fill="black"); d.text((8, 3), f"No. {i}", fill="white", font=ImageFont.load_default(size=24))
    b = io.BytesIO(); cv.save(b, "JPEG", quality=82); return base64.b64encode(b.getvalue()).decode()


P_CHK = """회사 '{nm}' 요약자료에 넣을 제품·사업 사진과 설명이다. 사진 위 검은 띠의 'No. 번호'가 그 사진의 번호다. 사진을 하나씩 따로 보고 확인한다.
매출 구성:
{prod}
각 사진에 대해: read = 사진 속 포장·간판·기계에 실제로 읽히는 제품명이나 글자(없으면 빈칸), ok = 회사가 파는 제품·짓는 시설·만드는 작품의 사진이면 true(이름이 매출 구성 글과 똑같지 않아도 그 종류에 속하면 true. 예: '반도체 장비' 회사의 본더·테스터). 사람이 속옷 등을 입은 사진, 글자 위주 이미지(제목·설명문이 붙은 발표 자료 화면 포함), 어둡거나 흐려 제품을 알아볼 수 없는 배경 사진, 무엇인지 알 수 없는 사진은 false, cap = 사진과 정확히 맞는 18자 이내 설명(함께 준 설명이 맞으면 그대로, 틀리면 read와 보이는 것으로 고침. 확실하지 않은 모델명은 빼고 일반 이름으로). 제품·사업 이름만 짧게 적고 색·배치 같은 장면 묘사는 넣지 않는다(좋음: '파렛트 렌탈', 나쁨: '쌓아 둔 연두색 파렛트').
JSON만 출력: {{"r":[{{"no":번호,"read":"","ok":true/false,"cap":""}}]}}"""


def _photo_one(cl, model, nm, ind, url, prod=("", set(), 0), js=False, chk=None):
    from PIL import Image
    try:
        d = (__import__("homepage_js") if js else homepage_img).crawl(url.strip(), words={x for x in prod[1] if len(x) >= 2})
    except Exception as e:  # noqa
        return None, f"접속 실패({str(e)[:70] if js else type(e).__name__})", 0, 0
    if d["blocked"]:
        return None, f"수집 거부({d.get('why') or 'robots'})", 0, 0
    if chk:                                                # 찾아낸 주소(chk=(회사명, 사업자번호)): 그 화면에 회사 이름이나 사업자번호가 있어야 그 회사 홈페이지로 인정
        tx = re.sub(r"[\s\-·.,()]", "", d.get("text") or "").lower(); n0 = re.sub(r"\(주\)|㈜|주식회사|유한회사|유한책임회사|\(.*?\)|[\s\-·.,&]", "", chk[0]).lower(); bz = re.sub(r"\D", "", chk[1] or "")
        nn = {n0} | _latin(n0)                               # '에스케이어드밴스드' = 'SK어드밴스드'
        if not ((len(bz) == 10 and bz in tx) or any(len(x) >= 3 and x in tx.replace("&", "") for x in nn)):
            return None, "찾은 주소가 그 회사인지 확인 안 됨", 0, 0
    cand, seen = [], set()
    for c in d["imgs"]:
        try:
            im = Image.open(io.BytesIO(c["bytes"])).convert("RGB")
        except Exception:  # noqa
            continue
        w, h = im.size; key = (w, h, len(c["bytes"]))
        if w < 240 or h < 150 or w / h > 3.6 or h / w > 2.2 or key in seen:
            continue
        seen.add(key); cand.append((c, im))
        if len(cand) >= (18 if js else 14):
            break
    if not cand:
        return None, f"사진 후보 없음(쪽 {len(d['pages'])}" + (f" · 찾음 {d['found']} · 외부 표시 안 됨 {d['cut']} {'/'.join(d.get('why_cut') or [])}" if js else "") + ")", 0, 0
    msg = [{"type": "text", "text": P_PHOTO.format(nm=nm, ind=ind or "", prod=prod[0] or "(자료 없음 — 업종에 맞는 제품만)")}]
    for i, (c, im) in enumerate(cand):
        b = _tag(im, i)
        msg += [{"type": "text", "text": f"[{i}] 대체글: {c['alt'] or '-'} / 주변글: {c['near'][:90] or '-'} / 메뉴: {c['lab'][:30]}"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}}]
    r, usd = _ask(cl, model, msg, 700)
    if not (r or {}).get("pick"):
        print(f"  [선택 없음] {nm} 답 {json.dumps(r, ensure_ascii=False)[:200]} · 후보 {[(c['alt'] or c['near'])[:18] for c, _ in cand]}", flush=True)
    out, cut, used = [], 0, set()
    for p in (r or {}).get("pick", [])[:4]:
        i = p.get("i")
        if not isinstance(i, int) or not 0 <= i < len(cand) or i in used or p.get("text_heavy") or (prod[2] and not (isinstance(p.get("prod"), int) and 1 <= p["prod"] <= prod[2])):
            continue
        used.add(i)
        u = cand[i][0]["src"] if js else _shown(cand[i][0]["src"])      # js: 수집할 때 우리 사이트 화면에서 보이는지 이미 확인
        if u:
            out.append({"src": u, "cap": str(p.get("cap") or "")[:24], "page": cand[i][0]["page"], "see": str(p.get("see") or "")[:30], "share": _share(prod[0], p.get("prod")), "_i": i})
        else:
            cut += 1
    if out:                                                # 2차 확인: 고른 사진만 다시 보여 주고 설명이 그 사진과 맞는지 검사
        m2 = [{"type": "text", "text": P_CHK.format(nm=nm, prod=prod[0] or "(자료 없음)")}]
        for k, p in enumerate(out):
            m2 += [{"type": "text", "text": f"[{k + 1}] 설명: {p['cap']}"}, {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _tag(cand[p["_i"]][1], k + 1)}}]
        r2, u2 = _ask(cl, model, m2, 1500); usd += u2
        if not (r2 or {}).get("r"):                          # 답이 잘리거나 형식이 깨지면 전부 탈락으로 잘못 처리되던 것 → 한 번 더(2026-12-28 현대로템·녹십자)
            r2, u2 = _ask(cl, model, m2, 2500); usd += u2
        print(f"  [확인] {nm} {json.dumps(r2, ensure_ascii=False)[:500]}", flush=True)
        R = {x.get("no"): x for x in (r2 or {}).get("r", []) if isinstance(x, dict)}; keep, drop, fix = [], 0, 0
        for k, p in enumerate(out):
            x = R.get(k + 1)
            if not x or x.get("ok") is not True:
                drop += 1; continue
            c2 = str(x.get("cap") or "").strip()[:24]
            if c2 and c2 != p["cap"]:
                p["was"] = p["cap"]; p["cap"] = c2; fix += 1
            p["read"] = str(x.get("read") or "")[:30]; keep.append(p)
        out = keep; chk = f" · 확인 탈락 {drop} · 설명 고침 {fix}"
    else:
        chk = ""
    for p in out:
        p.pop("_i", None)
    note = f"후보 {len(cand)} · 선택 {len(out) + cut}" + (f" · 외부 표시 안 됨 {cut}" if cut else "") + chk
    return ({"host": urlparse(d["base"]).netloc.replace("www.", ""), "photos": out} if out else None), note, usd, len(cand)


# ── 부문별 매출 ───────────────────────────────────────
def _seg_text(tx):
    """매출 표가 있을 만한 구간만: 「매출 및 수주상황」 제목(표가 뒤따르는 것) 뒤 9천자 + 「주요 제품」 뒤 4천자"""
    dens = lambda h, n: min(len(re.findall(r"\d{1,3}(?:,\d{3})+", tx[h:h + n])), 30)
    yrs = lambda h, n: min(len(set(re.findall(r"제\s*\d+\s*기|20[12]\d\s*년", tx[h:h + n]))), 3)       # 여러 연도가 나란히 있는 표 우선
    a = [m.start() for m in re.finditer(r"매출\s*및\s*수주\s*상황|매출\s*실적|매출에\s*관한\s*사항", tx)]
    b = [m.start() for m in re.finditer(r"주요\s*제품\s*(?:및\s*서비스|등의?\s*(?:현황|매출)|,?\s*서비스)|부문별\s*(?:매출|재무)", tx)]
    ref = lambda L: [x for x in L if not re.search(r"참조|참고", tx[x:x + 45])] or L                       # '…을 참조하시기 바랍니다' 안내 문구는 제목이 아님
    a, b, out = ref(a), ref(b), []
    for L, w, n in ((a, 9000, 900), (b, 4000, 2000)):
        if L:
            h = max(L, key=lambda x: (dens(x, n) >= 5, yrs(x, n), dens(x, 3000), -x)); out.append(tx[h:h + w])
    return "\n\n=====\n\n".join(out)


def _num(s):
    s = str(s or "").strip()
    if s in ("", "-", "–", "—"):
        return 0.0
    neg = bool(re.match(r"^[(\-△▲−]", s)); t = re.sub(r"[^\d.]", "", s)
    return (-1 if neg else 1) * float(t) if t and t.count(".") < 2 else None


def seg_check(j, txt, rev, year):
    """→ (저장할 값, 사유). rev = {'CFS': {연도: 매출}, 'OFS': {...}}"""
    if not j or not j.get("rows"):
        return None, "표 없음"
    mul = {"원": 1, "천원": 1e3, "백만원": 1e6, "억원": 1e8}.get(j.get("unit")); T = [_num(x) for x in j.get("total") or []]
    if not mul or not T or not T[0]:
        return None, "단위·합계 없음"
    rows, A = j["rows"], j.get("adj") or []                     # 조정 행: 형식이 달라도(문자열 한 줄 등) 숫자 열로 풀어 여러 행을 더함
    A = [A] if isinstance(A, (str, dict)) or (A and all(isinstance(x, str) and len(re.findall(r"\d[\d,.]*", x)) <= 1 for x in A)) else A
    adjs = [x.get("v") or [] if isinstance(x, dict) else x if isinstance(x, list) else re.findall(r"[(\-△▲−]?\s?\d[\d,]*(?:\.\d+)?\)?|(?<=[\s|/])-(?=[\s|/]|$)", x) for x in A]
    adj = [str(sum((_num(a[k]) or 0.0) if k < len(a) else 0.0 for a in adjs)) for k in range(len(T))] if adjs else []
    if len(rows) > 16:
        return None, "행 과다"
    flat = [v for r in rows for v in r.get("v", [])] + [v for a in adjs for v in a] + list(j["total"])
    nt = set(re.findall(r"\d[\d,]*(?:\.\d+)?", txt))
    miss = [v for v in flat if re.search(r"\d", str(v)) and re.sub(r"[^\d.,]", "", str(v)).strip(".,") not in nt]
    if miss:
        return None, f"원문에 없는 숫자 {miss[:2]}"
    keep, base = [], None
    for k in range(min(3, len(T))):
        if not T[k]:
            break
        vs = [_num((r.get("v") or [])[k]) if k < len(r.get("v") or []) else 0.0 for r in rows]
        if any(v is None for v in vs):
            break
        s = sum(vs) + (float(adj[k]) if k < len(adj) else 0.0)
        if abs(s - T[k]) > max(abs(T[k]) * .003, len(rows)):
            if k == 0:
                return None, f"부문 합 {s:,.0f} ≠ 합계 {T[k]:,.0f}"
            break
        y = str(int(year) - k); hit = [f for f in ("CFS", "OFS") if rev.get(f, {}).get(y) and abs(T[k] * mul / rev[f][y] - 1) < .01]
        if k == 0:
            if not hit:
                return None, "합계 ≠ DB 매출 " + "/".join(f"{f} {rev[f][y] / 1e8:,.0f}억" for f in rev if rev[f].get(y)) + f" (표 {T[k] * mul / 1e8:,.0f}억)"
            base = hit[0]
        elif base not in hit and rev.get(base, {}).get(y):
            break                                              # 그 연도 합계가 DB와 다르면(재작성 등) 그 열부터 버림
        keep.append(y)
    if not keep:
        return None, "합계 확인 불가"
    n = len(keep); E = lambda v: None if v is None else round(v * mul / 1e8, 1)
    R = [{"seg": str(r.get("seg") or "")[:30], "item": str(r.get("item") or "")[:36], "v": [E(_num(r["v"][k]) if k < len(r["v"]) else None) for k in range(n)]} for r in rows]
    if any(float(x) for x in adj[:n]):
        R.append({"seg": "내부거래·연결조정", "item": "", "v": [E(float(adj[k])) for k in range(n)]})
    return {"basis": base, "years": keep, "rows": R, "total": [E(T[k]) for k in range(n)]}, "확인"


def _seg_one(cl, tx, rev, year):
    txt = tx; usd = 0
    if len(txt) < 300:
        return None, "매출 구간 없음", 0, "-"
    why = ""
    for md in ("claude-haiku-5-5", "claude-sonnet-5-5"):       # 싼 모델로 먼저, 검산에 걸린 것만 상위 모델로 한 번 더
        j, u = _ask(cl, md, P_SEG + f"\n사업연도: {year}\n\n" + txt, 2500); usd += u
        v, w = seg_check(j, txt, rev, year)
        if v:
            return v, "확인", usd, md.split("-")[1]
        why += ("" if not why else " → ") + w
    return None, why, usd, "-"


# ── 주주표 ───────────────────────────────────────────
def fill_holders(con):
    """상장사 중 최대주주 현황이 한 건도 없는 회사를 DART에서 다시 받음(AI 비용 없음). 기재정정 등으로 최신 연도가 비면 직전 연도까지"""
    L = con.execute("""SELECT c.corp_code, c.corp_name, (SELECT MAX(bsns_year) FROM business b WHERE b.corp_code=c.corp_code) y FROM company c
                       WHERE c.stock_code IS NOT NULL AND length(c.stock_code)=6 AND c.corp_name NOT LIKE '%스팩%' AND c.corp_name NOT LIKE '%기업인수목적%'
                       AND NOT EXISTS (SELECT 1 FROM shareholder s WHERE s.corp_code=c.corp_code)""").fetchall()
    ok, no, why = 0, [], {}
    for r in L:
        y0 = int(r["y"] or 2025); got = False; w = ""
        for y in (y0, y0 - 1):
            try:
                js = dart_get("hyslrSttus", corp_code=r["corp_code"], bsns_year=str(y), reprt_code="11011")
            except Exception as e:  # noqa
                w = str(e)[:50]
                if "한도" in w or "020" in w:
                    print("[주주표] DART 한도 — 중단", flush=True); return
                continue
            for x in js.get("list", []):
                con.execute("INSERT OR REPLACE INTO shareholder VALUES (?,?,?,?,?,?,?,?)", (r["corp_code"], str(y), x.get("nm"), x.get("relate"), x.get("stock_knd"),
                            to_num(x.get("bsis_posesn_stock_co")), to_num(x.get("trmend_posesn_stock_co")), to_num(x.get("trmend_posesn_stock_qota_rt"))))
                got = True
            if got:
                break
        con.commit(); ok += got
        if not got:
            no.append(r["corp_name"]); why[w or "빈 응답"] = why.get(w or "빈 응답", 0) + 1
    print(f"[주주표] 비어 있던 {len(L)}사 중 {ok}사 채움 · 남음 {len(no)} {why} · 예) {', '.join(no[:30])}", flush=True)


HM_FIX = {"095570": "https://www.ajnetworks.co.kr/"}      # DART 등록 주소(ajnet.co.kr)가 응답하지 않아 실제 홈페이지로 바꿔 씀(2026-12-28 확인)


def _target(con, n):
    """시가총액 상위 40% + 나머지는 시총 순위에서 고르게(소형사 포함) — 대형사만 보면 성공률이 부풀려짐"""
    L = [dict(r) for r in con.execute("""SELECT c.corp_code, c.corp_name, c.stock_code, c.hm_url, c.sector_krx FROM company c JOIN price_summary p USING(stock_code)
         WHERE p.mcap IS NOT NULL AND p.asof=(SELECT MAX(q.asof) FROM price_summary q WHERE q.stock_code=p.stock_code) AND c.corp_name NOT LIKE '%스팩%' AND c.corp_name NOT LIKE '%기업인수목적%' ORDER BY p.mcap DESC""")]
    for x in L:
        x["hm_url"] = HM_FIX.get(x["stock_code"], x["hm_url"])
    L = list({x["corp_code"]: x for x in L}.values())          # 회사당 한 번만(12-27 첫 시험에서 같은 회사를 수십 번 처리한 실수 방지)
    a = int(n * .4); rest = L[a:]; m = n - a; pick = L[:a] + [rest[int(i * len(rest) / m)] for i in range(m)] if m and rest else L[:n]
    for sc in ("006360", "086520", "047820"):                 # 시안 회사는 반드시 포함
        if not any(x["stock_code"] == sc for x in pick):
            pick += [x for x in L if x["stock_code"] == sc]
    return pick


def run(con, n=100, usd=5.0, minutes=None):
    """n=0이면 상장사 전체(시총 순, 한 번 시도한 회사는 건너뜀). minutes: 이 시간이 지나면 저장된 데까지로 멈춤 → 다시 실행하면 이어서"""
    import anthropic
    import time
    t0 = time.time(); _tables(con)
    if n:
        fill_holders(con)
    cl = anthropic.Anthropic(); T = _target(con, n or 10 ** 6); rev, tx = {}, {}
    tried = lambda tb: set() if n else {r[0] for r in con.execute(f"SELECT corp_code FROM {tb}")}
    d_s, d_p = tried("brief_seg"), tried("brief_photo"); T = [t for t in T if n or t["corp_code"] not in d_s or (t["hm_url"] and t["corp_code"] not in d_p)]
    print(f"[보강] 대상 {len(T)}사", flush=True)
    for t in T:
        cc = t["corp_code"]; rev[cc] = {}
        for r in con.execute("SELECT fs_div, bsns_year, revenue FROM fin_kpi WHERE corp_code=? AND reprt_code='11011' AND revenue IS NOT NULL", (cc,)):
            rev[cc].setdefault(r[0], {})[r[1]] = r[2]
        b = con.execute("SELECT bsns_year, rcept_no, COALESCE(full_z, full_text) FROM business WHERE corp_code=? AND (full_z IS NOT NULL OR full_text IS NOT NULL) ORDER BY bsns_year DESC LIMIT 1", (cc,)).fetchone()
        tx[cc] = (b[0], b[1], _seg_text(ztext(b[2]) or "")) if b and cc not in d_s else None
    cost = {"사진": 0.0, "매출": 0.0}; C = {}; add = lambda k: C.__setitem__(k, C.get(k, 0) + 1)
    with ThreadPoolExecutor(6 if n else 10) as ex:
        F = {}
        for t in T:
            cc = t["corp_code"]
            done = con.execute("SELECT 1 FROM brief_seg WHERE corp_code=? AND json IS NOT NULL AND json LIKE '%\", \"%'", (cc,)).fetchone() and t["stock_code"] != "006360"
            if tx[cc] and not done and cc not in d_s:
                F[ex.submit(_seg_one, cl, tx[cc][2], rev[cc], tx[cc][0])] = ("매출", t)
            if t["hm_url"] and cc not in d_p:
                F[ex.submit(_photo_one, cl, "claude-sonnet-5-5", t["corp_name"], t["sector_krx"], t["hm_url"], _products(con, cc))] = ("사진", t)
        for f in as_completed(F):
            k, t = F[f]; cc = t["corp_code"]
            if sum(cost.values()) > usd or (minutes and time.time() - t0 > minutes * 60):
                for g in F:
                    g.cancel()
                print("[보강] 비용·시간 상한 도달 — 여기까지 저장하고 멈춤", flush=True); break
            try:
                v, note, u, x = f.result()
            except Exception as e:  # noqa
                v, note, u, x = None, f"오류 {type(e).__name__} {str(e)[:80]}", 0, ""
            cost[k] += u; add(f"{k} {'성공' if v else '실패'}"); js = json.dumps(v, ensure_ascii=False) if v else None
            if k == "사진":
                con.execute("INSERT OR REPLACE INTO brief_photo VALUES (?,?,?,datetime('now'))", (cc, js, note))
                print(f"[사진] {t['corp_name']} | {note} | " + " / ".join(f"{p['cap']} <{p['src']}>" for p in (v or {}).get("photos", [])), flush=True)
            else:
                con.execute("INSERT OR REPLACE INTO brief_seg VALUES (?,?,?,?,?,datetime('now'))", (cc, tx[cc][0], tx[cc][1], js, note))
                print(f"[부문] {t['corp_name']} | {note} | {x} | " + (f"{v['basis']} {v['years']} 합계 {v['total']} · " + " / ".join(f"{r['seg']}·{r['item']} {r['v'][0]}" for r in v["rows"]) if v else ""), flush=True)
            con.commit()
    print(f"[보강] 대상 {len(T)}사(주소 없음 {sum(not t['hm_url'] for t in T)}) · {C} · 비용 사진 ${cost['사진']:.3f} 매출 ${cost['매출']:.3f}", flush=True)


def _target_unlisted(con, rated=True):
    """비상장사 — 신용등급 보유사 먼저(rated=True면 그 회사들만), 그다음 매출 큰 순(2026-12-28 사용자 '중요도 순으로 전체 회사')"""
    L = [dict(r) for r in con.execute("""SELECT c.corp_code, c.corp_name, c.stock_code, c.hm_url, c.sector_krx,
             EXISTS(SELECT 1 FROM credit_rating r WHERE r.corp_code=c.corp_code) rt,
             (SELECT MAX(k.revenue) FROM fin_kpi k WHERE k.corp_code=c.corp_code AND k.reprt_code='11011' AND k.bsns_year>='2024') rev
         FROM company c WHERE c.delisted_dt IS NULL AND COALESCE(c.market,'') NOT IN ('KOSPI','KOSDAQ','KONEX') AND COALESCE(c.hm_url,'')<>''""")]
    L = [x for x in {x["corp_code"]: x for x in L}.values() if x["rt"] or not rated]
    try:                                                   # 주소가 없던 회사 — 찾아낸 후보 주소(접속해서 회사 이름·사업자번호 확인 후 사용)
        L += [{**dict(r), "chk": (r["corp_name"], r["bizr_no"])} for r in con.execute("""SELECT c.corp_code, c.corp_name, c.stock_code, h.url hm_url, c.sector_krx, c.bizr_no,
             EXISTS(SELECT 1 FROM credit_rating r WHERE r.corp_code=c.corp_code) rt, (SELECT MAX(k.revenue) FROM fin_kpi k WHERE k.corp_code=c.corp_code AND k.reprt_code='11011' AND k.bsns_year>='2024') rev
             FROM home_found h JOIN company c USING(corp_code) WHERE h.url IS NOT NULL AND COALESCE(TRIM(c.hm_url),'')=''""") if r["rt"] or not rated]
    except Exception as e:  # noqa
        print(f"[재선별] 찾은 주소 없음({e})", flush=True)
    return sorted(L, key=lambda x: (-x["rt"], -(x["rev"] or 0)))


FIN = re.compile(r"금융|은행|보험|증권|지주|홀딩스|투자|신탁|저축|캐피탈|카드|리츠|자산운용")   # 제품 사진이 원래 없는 업종 — 다시 고르지 않음


def rephoto(con, names=None, usd=12.0, minutes=110, unlisted=None, js=False):
    """사진 다시 고르기(2026-12-28 사용자 '상관 없는 내용이 들어간 경우도 있음'): 매출 구성을 알려 주고 주력 제품 사진만. names 없으면 사진이 있던 회사 + 못 고른 회사 전부.
    새로 고른 결과가 항상 옛것을 대신함 — 마땅한 것이 없으면 비움"""
    import anthropic
    import time
    t0 = time.time(); _tables(con); cl = anthropic.Anthropic(); T = _target(con, 10 ** 6) if not unlisted else _target_unlisted(con, unlisted == "등급")
    old = {r[0]: (r[1], r[2] or "") for r in con.execute("SELECT corp_code, json, note FROM brief_photo")}
    T = [t for t in T if t["hm_url"] and (t["corp_name"] in names if names else not old.get(t["corp_code"], ("", ""))[1].startswith(("v5", "v6", "v7", "v8")) and (t["stock_code"] in HM_FIX or not re.match(r"접속 실패|수집 거부", old.get(t["corp_code"], ("", ""))[1])))]
    for nm in ("오션인더블유", "포니링크"):                   # 2026-12-29 눈 검사: 글자 위주 화면·무엇인지 모호한 배경 → 비움
        con.execute("UPDATE brief_photo SET json=NULL, note='v6b 눈 검사 제외' WHERE corp_code IN (SELECT corp_code FROM company WHERE corp_name=?)", (nm,))
    if js:                                                 # 2026-12-28 '아직 사진 없는 회사도 많네': 사진이 없는 회사만 화면을 그려서 다시(v6). 로봇 거부는 그대로 비움. 후보가 아예 없던 곳 → 접속 실패 → 후보는 있었던 곳 순(각각 중요도 순)
        T = _target(con, 10 ** 6) if not unlisted else _target_unlisted(con, unlisted == "등급"); g = lambda t: old.get(t["corp_code"], (None, ""))
        try:                                               # 홈페이지 칸이 '-' 등인 회사(GS·한미약품·일진전기)는 찾아낸 주소로
            HF = {r[0]: (r[1], (r[2], r[3])) for r in con.execute("SELECT c.corp_code, h.url, c.corp_name, c.bizr_no FROM home_found h JOIN company c USING(corp_code) WHERE h.url IS NOT NULL AND " + NOURL)}
        except Exception:  # noqa
            HF = {}
        NU = {r[0] for r in con.execute("SELECT corp_code FROM company c WHERE " + NOURL)}
        for t in T:
            if t["corp_code"] in NU:
                t["hm_url"], t["chk"] = HF.get(t["corp_code"], (None, None))
        T = [t for t in T if t["hm_url"] and (not names or t["corp_name"] in names) and not g(t)[0] and (names or not (g(t)[1].startswith("v8") or (g(t)[1].startswith("v7") and not re.search(r"찾은 주소가|ERR_INVALID_", g(t)[1])) or (g(t)[1].startswith("v6") and not re.search(r"CERT|SSL|ERR_|접속 실패|찾음 [1-9]", g(t)[1]) and not ("선택 0" in g(t)[1] and not FIN.search(t["corp_name"] + (t["sector_krx"] or "")))))) and "수집 거부" not in g(t)[1] and (names or not FIN.search(t["corp_name"] + (t["sector_krx"] or "")))]      # 2026-12-30 사용자 '금융지주사는 빼'
        if not names:
            T = sorted(T, key=lambda t: 0 if t.get("chk") or "후보 없음" in g(t)[1] else 1 if "선택 0" in g(t)[1] else 2)      # 접속 실패는 느리고 성공률이 낮아 맨 뒤
    print(f"[재선별] 대상 {len(T)}사", flush=True); cost, C = 0.0, {}
    with ThreadPoolExecutor(6 if js else 10) as ex:
        F = {ex.submit(_photo_one, cl, "claude-sonnet-5-5", t["corp_name"], t["sector_krx"], t["hm_url"], _products(con, t["corp_code"]), js, t.get("chk")): t for t in T}
        for f in as_completed(F):
            t = F[f]
            if cost > usd or time.time() - t0 > minutes * 60:
                for g in F:
                    g.cancel()
                print("[재선별] 비용·시간 상한 — 여기까지", flush=True); break
            try:
                v, note, u, _ = f.result()
            except Exception as e:  # noqa
                v, note, u = None, f"오류 {type(e).__name__} {str(e)[:80]}", 0
            cost += u; o = json.loads(old[t["corp_code"]][0])["photos"] if old.get(t["corp_code"]) and old[t["corp_code"]][0] else []
            k = ("있음" if o else "없음") + "→" + ("있음" if v else "없음"); C[k] = C.get(k, 0) + 1
            if not note.startswith("오류"):
                con.execute("INSERT OR REPLACE INTO brief_photo VALUES (?,?,?,datetime('now'))", (t["corp_code"], json.dumps(v, ensure_ascii=False) if v else None, ("v8 " if js else "v5 ") + note)); con.commit()
            print(f"[재선별] {t['corp_name']} | {note} | 전: {', '.join(p['cap'] for p in o) or '-'} | 후: " + (" / ".join(f"{p['cap']}〔{p['see']}|글자:{p.get('read', '')}{'|전:' + p['was'] if p.get('was') else ''}〕 <{p['src']}>" for p in v["photos"]) if v else "-"), flush=True)
    print(f"[재선별] 완료 {C} · 비용 ${cost:.3f}", flush=True)
    return cost


def photo_stat(con):
    """사진 없는 회사를 이유별로 집계 — 읽기 전용"""
    from collections import Counter
    P = {r[0]: (r[1], r[2] or "") for r in con.execute("SELECT corp_code, json, note FROM brief_photo")}
    for tag, sql in (("상장", "market IS NOT NULL AND market NOT LIKE '%비상장%' AND market!=''"), ("비상장", "market IS NULL OR market LIKE '%비상장%' OR market=''")):
        C, S = Counter(), {}
        for r in con.execute(f"SELECT c.corp_code, c.corp_name, c.hm_url, (SELECT MAX(revenue) FROM fin_kpi k WHERE k.corp_code=c.corp_code AND bsns_year>='2025') rv FROM company c WHERE {sql} ORDER BY rv DESC").fetchall():
            j, n = P.get(r[0], (None, None))
            w = "있음" if j else "홈페이지 주소 없음" if not (r[2] or "").strip() else "시도 안 함" if n is None else "수집 거부" if "수집 거부" in n else "접속 실패" if "접속 실패" in n else "인증서(http 전용)" if "CERT" in n or "SSL" in n else \
                "ORB" if "_ORB" in n else "후보 없음(찾음 0)" if "찾음 0" in n else "후보 없음(표시 안 됨)" if "안 됨" in n else "선택 0" if "선택 0" in n else re.sub(r"[0-9]+", "N", n)[:24]
            C[w] += 1; S.setdefault(w, []).append(r[1] + (f"({n[:70]})" if w in ("접속 실패", "후보 없음(표시 안 됨)") and len(S.get(w, [])) < 12 else ""))
        print(f"[사진현황] {tag} {dict(C.most_common())}", flush=True)
        for w, L in S.items():
            if w != "있음":
                print(f"[사진현황]   {tag}·{w} {len(L)}: {', '.join(L[:45])}", flush=True)


IMGS = set()                                           # 중계 허용 목록 → data/imgs.json


def view(con, cc):
    """사이트용 {photos, host, seg, seg_src}"""
    out = {}
    try:
        r = con.execute("SELECT json FROM brief_photo WHERE corp_code=? AND json IS NOT NULL AND (note LIKE 'v4%' OR note LIKE 'v5%' OR note LIKE 'v6%' OR note LIKE 'v7%' OR note LIKE 'v8%')", (cc,)).fetchone()
        if r:
            out.update(json.loads(r[0]))
            # 비중은 제품 하나가 아니라 그 제품이 속한 사업의 것 → 사업 이름과 함께 표시(2026-12-28 AJ네트웍스 네 장이 모두 '매출 65%'(렌탈부문 전체)로 보이던 문제). 화면의 매출비중 막대에 없는 값이면 표시하지 않음
            ln = {}
            for t in _products(con, cc)[0].split("\n"):
                m = re.match(r"\d+\. (.*?)(?:\s*\(.*)? \((\d+)%\)$", t)
                if m:
                    ln.setdefault(int(m.group(2)), []).append(m.group(1).strip()[:16])
            for p in out.get("photos", []):
                if p["src"].startswith("http://"):                       # https 없는 홈페이지 → 중계 주소(요약자료 새 창은 blob이라 전체 주소)
                    IMGS.add(p["src"]); p["src"] = "https://kosdaq-db.pages.dev/api/img?u=" + __import__("urllib.parse").parse.quote(p["src"], safe="")
                L = ln.get(p.pop("share", None) or -1, [])
                if len(L) == 1:
                    p["line"], p["share"] = L[0], next(k for k, v in ln.items() if v is L)
        r = con.execute("SELECT json, bsns_year, rcept_no FROM brief_seg WHERE corp_code=? AND json IS NOT NULL", (cc,)).fetchone()
        if r:
            out["seg"] = {**json.loads(r[0]), "year": r[1], "rcept_no": r[2]}
    except Exception:  # noqa  (표가 아직 없음)
        pass
    return out or None
