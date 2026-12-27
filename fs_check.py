"""감사보고서 추출 재무값 ↔ 원문 AI 대조 (2026-12-26 사용자 '플랫폼 고도화, 80달러 이내')
대상: 재무 API가 없어 감사보고서 표를 규칙으로 읽어 넣은 비상장사(최신 연간). 원문 재무상태표·손익계산서를 Sonnet이 읽고 심사 핵심값을 뽑아 저장값과 비교한다.
사이트 값은 바꾸지 않는다(fs_check 표에 기록). AI가 댄 금액은 원문에 그대로 있는 숫자인지 확인하고, 없으면 '근거X'로 표시해 판정에서 뺀다."""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from common import now

ITEMS = {"revenue": "매출", "op_income": "영업이익", "net_income": "순이익", "total_assets": "자산총계", "total_liab": "부채총계", "cash": "현금", "borrowings": "총차입금", "int_exp": "이자비용"}
PROMPT = """아래는 {name}의 {y}년 {fs} 감사보고서 재무제표 원문이다(표 단위 표시 포함). 당기 열의 값만 읽어 JSON으로 답하라.
- 금액은 원문에 적힌 숫자를 그대로(콤마 포함 문자열, 음수는 앞에 -) 옮긴다. 환산·계산하지 않는다. 없으면 null.
- unit: 표의 단위(1, 1000, 1000000 중 하나. 원=1, 천원=1000, 백만원=1000000)
- cash: '현금및현금성자산' 한 줄. revenue: 매출액(영업수익) 합계. int_exp: 손익계산서의 이자비용.
- debts: 재무상태표 부채 중 이자를 부담하는 차입성 항목을 줄마다 나열한다 — 단기·장기차입금, 유동성장기부채, 사채·전환사채(할인발행차금·전환권조정·상환할증금 같은 가감 줄은 sign으로 구분), 리스부채·금융리스부채, 기업어음. 소계 줄과 그 구성항목을 함께 넣지 않는다. 매입채무·지급어음·임대보증금·충당부채·이자가 없는 채무는 제외.
JSON 형식: {{"unit":1,"revenue":"..","op_income":"..","net_income":"..","total_assets":"..","total_liab":"..","cash":"..","int_exp":"..","debts":[{{"nm":"단기차입금","amt":"..","sec":"유동|비유동"}}]}}
JSON 하나만 출력하라.

{ctx}"""


def _statements_text(xml):
    """재무상태표·손익계산서 구간 원문(주석 시작 전까지)"""
    from business import _strip
    t = _strip(xml)
    nos = [m.start() for m in re.finditer(r"재\s*무\s*상\s*태\s*표|대\s*차\s*대\s*조\s*표", t)]
    best = ""
    for p in nos:                                           # 자산총계가 바로 뒤에 나오는 첫 재무상태표 제목
        seg = t[p:p + 30000]
        if re.search(r"자\s*산\s*총\s*계|자\s*산\s*합\s*계", seg[:14000]) and re.search(r"유\s*동\s*자\s*산", seg[:3000]):
            best = seg; break
    if not best:
        return ""
    for m in re.finditer(r"자\s*본\s*변\s*동\s*표|현\s*금\s*흐\s*름\s*표|이\s*익\s*잉\s*여\s*금\s*처\s*분|결\s*손\s*금\s*처\s*리", best):   # 순이익 줄이 나온 뒤의 첫 다음 재무제표 제목에서 자름
        if m.start() > 3000 and re.search(r"당\s*기\s*순\s*(이\s*익|손\s*실|손\s*익)", best[:m.start()]):
            return best[:m.start()]
    return best


def _n(s):
    if s in (None, "", "-"):
        return None
    t = str(s).strip(); neg = t.startswith(("-", "(", "△"))
    d = re.sub(r"[^\d.]", "", t)
    return None if not d else (-1 if neg else 1) * float(d)


def run(con, n=40, usd=3.0, only=None, listed=False):
    import anthropic
    from business import fetch_document_xml
    from summarize import _parse_json
    con.execute("CREATE TABLE IF NOT EXISTS fs_check (corp_code TEXT, bsns_year TEXT, fs_div TEXT, item TEXT, site REAL, ai REAL, ok INTEGER, detail TEXT, rcept_no TEXT, at TEXT, PRIMARY KEY (corp_code, bsns_year, fs_div, item))")
    q = """SELECT k.corp_code, c.corp_name, MAX(k.bsns_year), k.fs_div,
             (SELECT r.rcept_no FROM fin_raw r WHERE r.corp_code=k.corp_code AND r.bsns_year=k.bsns_year AND r.reprt_code='11011' AND r.fs_div=k.fs_div AND r.sj_div='BS' LIMIT 1) rn
           FROM fin_kpi k JOIN company c ON c.corp_code=k.corp_code
           WHERE c.market='UNLISTED' AND k.reprt_code='11011' AND k.total_assets IS NOT NULL
             AND EXISTS (SELECT 1 FROM fin_raw r WHERE r.corp_code=k.corp_code AND r.bsns_year=k.bsns_year AND r.reprt_code='11011' AND r.fs_div=k.fs_div AND r.account_id='-표준계정코드 미사용-' AND r.sj_div='BS')
           GROUP BY k.corp_code, k.fs_div ORDER BY substr(k.corp_code, 5), k.corp_code"""
    if listed:                                              # 재무 API(XBRL) 출처: 상장사 최신 사업보고서 — 총차입금 분류 규칙이 맞는지
        q = """SELECT k.corp_code, c.corp_name, MAX(k.bsns_year), k.fs_div,
                 (SELECT r.rcept_no FROM fin_raw r WHERE r.corp_code=k.corp_code AND r.bsns_year=k.bsns_year AND r.reprt_code='11011' AND r.fs_div=k.fs_div AND r.sj_div='BS' LIMIT 1) rn
               FROM fin_kpi k JOIN company c ON c.corp_code=k.corp_code
               WHERE c.market IN ('KOSPI','KOSDAQ','KONEX') AND c.delisted_dt IS NULL AND k.reprt_code='11011' AND k.total_assets IS NOT NULL AND COALESCE(c.induty_code,'') NOT GLOB '6[456]*'
               GROUP BY k.corp_code, k.fs_div ORDER BY substr(k.corp_code, 5), k.corp_code"""
    rows = [tuple(r) for r in con.execute(q) if r[4] and ":" not in r[4]]
    if only:
        rows = [r for r in rows if r[0] in only]
    done = {tuple(r) for r in con.execute("SELECT DISTINCT corp_code, bsns_year, fs_div FROM fs_check")}
    pool = [r for r in rows if (r[0], r[2], r[3]) not in done]
    pick = pool[::max(1, len(pool) // n)][:n]
    print(f"[fs_check] 감사보고서 출처 {len(rows):,}건 중 {len(pick)}건 대조", flush=True)
    client = anthropic.Anthropic(); st = [0, 0]
    cost = lambda: st[0] / 1e6 * 2 + st[1] / 1e6 * 10

    def one(r):
        if cost() >= usd:
            return None
        xml = fetch_document_xml(r[4])
        if listed:
            from audit_fs import annual_sections
            from business import _strip
            t = _strip(annual_sections(xml).get(r[3]) or ""); m0 = re.search(r"자\s*본\s*변\s*동\s*표", t[3000:])
            ctx = t[:3000 + m0.start()][:30000] if m0 else t[:30000]
        else:
            ctx = _statements_text(xml)
        if len(ctx) < 500:
            return r, None, ""
        m = client.messages.create(model="claude-sonnet-5-5", max_tokens=4000, messages=[{"role": "user", "content": PROMPT.format(name=r[1], y=r[2], fs="연결" if r[3] == "CFS" else "별도", ctx=ctx)}])
        st[0] += m.usage.input_tokens; st[1] += m.usage.output_tokens
        return r, _parse_json("".join(getattr(b, "text", "") for b in m.content)), ctx

    tally = {k: [0, 0, 0] for k in ITEMS}
    with ThreadPoolExecutor(4) as ex:
        for f in [ex.submit(one, r) for r in pick]:
            try:
                x = f.result()
            except Exception as e:  # noqa
                print(f"[fs_check] 실패 {str(e)[:160]}", flush=True); continue
            if not x:
                continue
            r, js, ctx = x
            if not js:
                print(f"  [원문없음] {r[1]} {r[2]} {r[3]} {r[4]}", flush=True); continue
            flat = set(re.findall(r"\d{1,3}(?:,\d{3})+|\d+", ctx)); u = float(js.get("unit") or 1)
            seen = lambda s: re.sub(r"[^\d,]", "", str(s)) in flat
            kp = con.execute(f"SELECT {','.join(ITEMS)} FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=?", (r[0], r[2], r[3])).fetchone()
            bad = []
            for i, k in enumerate(ITEMS):
                site = kp[i]
                if k == "borrowings":
                    ds = js.get("debts") or []
                    g = all(seen(d.get("amt")) for d in ds if d.get("amt")); ai = sum((_n(d.get("amt")) or 0) for d in ds) * u
                    det = json.dumps(ds, ensure_ascii=False)
                else:
                    v = js.get(k); g = v is None or seen(v); ai = None if v is None else _n(v) * u; det = str(v)
                if not g:
                    tally[k][2] += 1; continue
                ok = (ai or 0) == (site or 0) or (ai is not None and site is not None and abs(abs(ai) - abs(site)) <= max(1e6, abs(ai) * 0.005))
                tally[k][0 if ok else 1] += 1
                con.execute("INSERT OR REPLACE INTO fs_check VALUES (?,?,?,?,?,?,?,?,?,?)", (r[0], r[2], r[3], k, site, ai, int(ok), det, r[4], now()))
                if not ok:
                    e = lambda z: "-" if z is None else f"{z / 1e8:,.1f}"
                    bad.append(f"{ITEMS[k]} 사이트 {e(site)} / 원문 {e(ai)}" + (f" {[(d.get('nm'), d.get('amt'), d.get('sec')) for d in ds]}" if k == "borrowings" else ""))
            con.commit()
            print(f"  [{'일치' if not bad else '차이'}] {r[1]} {r[2]} {r[3]} {r[4]} {' · '.join(bad)}"[:900], flush=True)
    con.commit()
    print("[fs_check] 항목별 일치/차이/근거X: " + " · ".join(f"{ITEMS[k]} {a}/{b}/{c}" for k, (a, b, c) in tally.items()), flush=True)
    print(f"[fs_check] 입력 {st[0]:,} · 출력 {st[1]:,} · ${cost():.3f}", flush=True)


def rev_missing(con, since="2025"):
    """매출이 빈 최근 재무 — 손익계산서 첫 줄들을 출력해 계정명 규칙에서 빠진 이름을 찾는다(읽기 전용)"""
    q = con.execute("""SELECT k.corp_code, c.corp_name, c.market, k.bsns_year, k.reprt_code, k.fs_div, k.op_income FROM fin_kpi k JOIN company c USING(corp_code)
                       WHERE k.revenue IS NULL AND k.bsns_year >= ? AND k.total_assets IS NOT NULL AND c.delisted_dt IS NULL ORDER BY k.corp_code, k.bsns_year DESC, k.reprt_code DESC""", (since,)).fetchall()
    seen = set()
    print(f"[매출빈칸] {len(q)}칸 · {len({r[0] for r in q})}사", flush=True)
    for r in q:
        if r[0] in seen:
            continue
        seen.add(r[0])
        rows = con.execute("SELECT sj_div, account_nm, thstrm_amount FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div IN ('IS','CIS') ORDER BY sj_div DESC, ord LIMIT 7", tuple(r)[:1] + tuple(r)[3:6]).fetchall()
        print(f"  {r[1]} {r[2]} {r[3]} {r[4]} {r[5]} 영업이익 {'-' if r[6] is None else f'{r[6]/1e8:,.1f}'} | " + " / ".join(f"{x[1]} {'-' if x[2] is None else f'{x[2]/1e8:,.1f}'}" for x in rows)[:330], flush=True)
