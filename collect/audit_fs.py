"""감사보고서 원문(XML) → 재무상태표·손익계산서·현금흐름표 → fin_raw (비상장사용)

OpenDART 재무제표 API(fnlttSinglAcntAll)는 사업보고서 제출사(XBRL)만 제공한다. 사업보고서 없이 감사보고서만 내는 비상장 등급사는
공시원문(document.xml)의 본문 표를 직접 읽어 같은 fin_raw 형식(계정명·당기·전기)으로 넣고, 기존 build_kpi·차입금 분류를 그대로 쓴다.

표 구조(2026-10-25 호반건설 감사보고서 확인): 제목 '재 무 상 태 표' 다음 (단위 : 원) → 표 머리 [과 목 | 주 석 | 제 30 (당) 기 | 제 29 (전) 기]
행 이름은 'Ⅰ. 유 동 자 산', '1. 현금및현금성자산' 식(번호·띄어쓰기), 음수는 괄호. 주석 열('6,32')은 숫자로 오해하기 쉬우므로
값은 반드시 머리행에서 찾은 당기·전기 열 위치로만 읽는다(colspan 전개 후 해당 구간의 마지막 숫자 셀).
"""
import html
import re

from common import connect, dart_get, log, to_num

from business import fetch_document_xml, _strip
from notes_v2 import TABLE_RE, TR_RE, _unit_of, _num
import financials

_CELL_A_RE = re.compile(r"<T([DHEU])\b([^>]*)>(.*?)</T[DHEU]>", re.S | re.I)
_COLSPAN_RE = re.compile(r"COLSPAN\s*=\s*\"?(\d+)", re.I)

_TP = r"^(\d+\.|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+\.?)?(연결|별도)?"          # 앞 번호('4.', 'Ⅳ.')·연결/별도
_TS = r"(\([^)]{0,12}\))?$"                                # 뒤 괄호('(간접법)', '(계속)')
_TITLE_MAP = [   # 정규화(공백 제거) 제목 → sj_div. 긴 이름을 먼저 본다
    (re.compile(_TP + r"(재무상태표|대차대조표)" + _TS), "BS"),
    (re.compile(_TP + r"포괄손익계산서" + _TS), "CIS"),
    (re.compile(_TP + r"손익계산서" + _TS), "IS"),
    (re.compile(_TP + r"현금흐름표" + _TS), "CF"),
    (re.compile(_TP + r"(자본변동표|이익잉여금처분계산서|결손금처리계산서|이익잉여금처분계산서\(안\))" + _TS), "SCE"),
    (re.compile(r"^((연결)?재무제표(에대한)?주석|주석)$"), "NOTES"),
]
_CUR_RE = re.compile(r"(당\s*\)?\s*기|당\s*기|당기말|당분기|당반기)")
_PRE_RE = re.compile(r"(전\s*\)?\s*기|전\s*기|전기말|전분기|전반기)")
_PP_RE = re.compile(r"전\s*전")
_NTH_RE = re.compile(r"제\s*(\d+)\s*\(?[당전]?\)?\s*기")
_NUMBER_PFX = re.compile(r"^(\(\d+\)|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ]+|[IVX]+|\d+|[가-하])\s*[.)]\s*")


def _cells(tr_xml):
    """행 XML → [(text, colspan)]"""
    out = []
    for _tag, attrs, body in _CELL_A_RE.findall(tr_xml):
        m = _COLSPAN_RE.search(attrs or "")
        cs = int(m.group(1)) if m else 1
        txt = html.unescape(re.sub(r"<[^>]+>", " ", body))
        txt = re.sub(r"[\s\xa0]+", " ", txt).strip()
        out.append((txt, max(1, cs)))
    return out


def _expand(cells):
    """colspan 전개 → 물리 열 목록 [(text, is_first_of_span)]"""
    phys = []
    for txt, cs in cells:
        for i in range(cs):
            phys.append((txt, i == 0))
    return phys


def _header_cols(rows):
    """첫 3행에서 당기·전기 열 구간 찾기 → ((cur_start, cur_end), (prev_start, prev_end), header_row_idx) 또는 None"""
    for hi, cells in enumerate(rows[:3]):
        spans = []     # (text, start, end)
        pos = 0
        for txt, cs in cells:
            spans.append((txt, pos, pos + cs))
            pos += cs
        if len(spans) < 2:
            continue
        cur = prev = None
        nth = []
        for txt, s, e in spans:
            t = txt.replace(" ", "")
            if not t or t in ("과목", "주석", "계정과목", "구분"):
                continue
            if _PP_RE.search(t):
                continue
            if _CUR_RE.search(t) and cur is None:
                cur = (s, e)
            elif _PRE_RE.search(t) and prev is None:
                prev = (s, e)
            else:
                m = _NTH_RE.search(t)
                if m:
                    nth.append((int(m.group(1)), s, e))
        if cur is None and len(nth) >= 1:
            nth.sort(reverse=True)
            cur = (nth[0][1], nth[0][2])
            if prev is None and len(nth) >= 2:
                prev = (nth[1][1], nth[1][2])
        if cur is not None:
            return cur, prev, hi
    return None


def _val(phys, span):
    """물리 열 구간에서 마지막 숫자 셀(세부·합계 2열이면 합계 쪽)"""
    if span is None:
        return None
    s, e = span
    v = None
    for txt, first in phys[s:e]:
        if not first and v is not None:
            continue
        n = _num(txt)
        if n is not None:
            v = n
    return v


def _clean_nm(nm):
    s = _NUMBER_PFX.sub("", nm.strip())
    s = re.sub(r"\((주석|주)\s*[\d,\s]*\)", "", s)
    return re.sub(r"[\s\xa0　]+", "", s)


_LAST_HC = {}


def parse_table(tbl_xml, unit, cont=None):
    """표 XML → [(계정명, 당기, 전기)] 또는 None(재무제표 표가 아님).
    cont: 쪽 나뉨으로 머리행 없이 이어지는 표 — 직전 표의 당기·전기 열 위치({'cur','prev','ncol'})를 재사용(2026-10-25 천일정기: 자산총계·부채 이후 행 누락)"""
    rows = [_cells(tr) for tr in TR_RE.findall(tbl_xml)]
    rows = [r for r in rows if any(t for t, _ in r)]
    hc = _header_cols(rows) if len(rows) >= 2 else None
    if hc:
        if len(rows) < 6:
            return None
        cur, prev, hi = hc
        hn = len(_expand(rows[hi]))
        dn = max((len(_expand(r)) for r in rows[hi + 1:hi + 12]), default=hn)
        if hn >= 2 and dn > hn and (dn - 1) % (hn - 1) == 0:      # 머리행은 '과목|당기|전기' 3칸인데 본문은 '과목|세부|합계|세부|합계' 5칸인 양식(colspan 없이) — 천일정기 2026-10-25
            k = (dn - 1) // (hn - 1)
            rm = lambda sp: None if sp is None else (1 + (sp[0] - 1) * k, 1 + (sp[1] - 1) * k)
            cur, prev = rm(cur), rm(prev)
        _LAST_HC["v"] = {"cur": cur, "prev": prev, "ncol": max(len(_expand(r)) for r in rows[hi + 1:hi + 6] or [[]])}
    elif cont and rows and max(len(_expand(r)) for r in rows) >= cont["cur"][1] and max(len(_expand(r)) for r in rows) <= cont["ncol"] + 1:   # 열 수가 당기 열을 덮으면(빈 끝 셀 생략 양식 포함)
        cur, prev, hi = cont["cur"], cont["prev"], -1
    else:
        return None
    out = []
    for cells in rows[hi + 1:]:
        phys = _expand(cells)
        nm = _clean_nm(cells[0][0]) if cells else ""
        if not nm or len(nm) > 60:
            continue
        c, p = _val(phys, cur), _val(phys, prev)
        if c is None and p is None:
            continue
        out.append((nm, None if c is None else c * unit, None if p is None else p * unit))
    return out if (len(out) >= 5 or (hi == -1 and out)) else None


def parse_statements(xml_text):
    """감사보고서 XML → {sj_div: {'unit':..., 'rows': [(nm, cur, prev)]}} (BS/IS/CIS/CF). 주석 제목이 나오면 중단."""
    found = {}
    cur_sj = None
    pos = 0
    diag = []
    _LAST_HC.clear()

    def scan(text, in_table=False):
        nonlocal cur_sj
        for line in _strip(text).splitlines():
            t = re.sub(r"[\s|\u3000]+", "", line)          # 표 셀 구분자(|)·공백 제거
            if not t or len(t) > 30:
                continue
            for rx, sj in _TITLE_MAP:
                if rx.search(t):
                    if in_table and sj == "NOTES":
                        break                               # 2026-10-25: 자본변동표 머리행의 '주 석' 열을 주석 절 시작으로 오인 → 현금흐름표 누락(30여 사)
                    cur_sj = sj
                    diag.append(t)
                    break
    for tm in TABLE_RE.finditer(xml_text):
        scan(xml_text[pos:tm.start()])
        if cur_sj == "NOTES" and found:
            break
        pos = tm.end()
        unit = _unit_of(_strip(xml_text[max(0, tm.start() - 1500):tm.start()]))
        sj = cur_sj
        cont = _LAST_HC.get("v") if (sj in ("BS", "IS", "CIS", "CF") and sj in found) else None
        rows = parse_table(tm.group(0), unit, cont) if sj not in ("NOTES",) else None
        if rows and sj in (None, "SCE"):
            nms = [r[0] for r in rows]                      # 제목을 못 찾은 표: 내용으로 현금흐름표 판별(영업·투자/재무활동 행)
            ns = [re.sub(r"\s", "", n) for n in nms]
            if any("영업활동" in n for n in nms) and any(("투자활동" in n or "재무활동" in n) for n in nms):
                sj = "CF"
                diag.append("CF(내용판별)")
            elif "BS" not in found and any(re.search(r"자산(총계|합계)$", n) for n in ns) and any(re.search(r"(부채|자본)(총계|합계)", n) for n in ns):
                sj = "BS"                                   # 2026-10-25: 제목을 못 찾은 사업보고서 재무제표(중앙일보) — 내용으로 재무상태표 판별
                diag.append("BS(내용판별)")
            elif "IS" not in found and "CIS" not in found and any(re.search(r"영업(이익|손실|손익)", n) for n in ns) and any(re.search(r"당기순(이익|손실|손익)", n) for n in ns):
                sj = "IS"
                diag.append("IS(내용판별)")
            else:
                rows = None
        if not rows:
            scan(tm.group(0), in_table=True)        # 제목('재 무 상 태 표'·'제 N 기 … 현재'·단위)이 작은 표 안에 있는 양식
            continue
        if sj == "CF" and cur_sj != "CF":
            cur_sj = "CF"
        found.setdefault(sj, {"unit": unit, "rows": []})["rows"].extend(rows)   # 쪽 나뉜 표는 이어붙임
    for sj in ("IS", "CIS"):                        # '영업손실 32.2'(양수 표기)를 음수로
        if sj in found:
            f = _loss_flip(found[sj]["rows"])
            if f:
                found[sj]["rows"] = [(n, -c if c is not None and n in f else c, -p if p is not None and n in f else p) for n, c, p in found[sj]["rows"]]
    if "BS" in found:                               # 유동·비유동에 같은 이름이 있는 부채 계정 구분(저장 키가 계정명이라 하나가 사라지던 문제) — 감사보고서·분기 원문·리츠 경로 공통
        fix = _dup_names(found["BS"]["rows"])
        if fix:
            found["BS"]["rows"] = [(fix.get(i, r[0]), r[1], r[2]) for i, r in enumerate(found["BS"]["rows"], 1)]
    found["_diag"] = diag
    return found


def _dup_names(rows):
    """재무상태표에 같은 계정명이 유동·비유동에 각각 있으면(리스부채·차입금·임대보증금 등) fin_raw 키(계정명)가 겹쳐 뒤 줄이 앞 줄을 덮어써
    총차입금이 과소 → 부채 구간의 겹치는 이름에 '유동'·'비유동'을 붙여 둘 다 남긴다(2026-12-26). 반환 {줄번호: 새 이름}
    구간은 '유동부채'·'비유동부채' 소계 줄 위치로만 정하고(머리줄이 앞에 오는 양식), 구간을 못 정하면 이름을 바꾸지 않는다"""
    nms = [r[0] for r in rows]
    at = lambda *k: next((i for i, n in enumerate(nms, 1) if n in k), None)
    cl, ncl = at("유동부채"), at("비유동부채", "고정부채")
    end = next((i for i, n in enumerate(nms, 1) if ncl and i > ncl and re.match(r"부채(총계|합계|총액)|자본(총계|금)?$", n)), len(nms) + 1)
    ca, cash = at("유동자산"), next((i for i, n in enumerate(nms, 1) if "현금및현금성자산" in n), None)
    if not cl or not ncl or (ca and cash and ca > cash):
        return {}
    if cl > ncl:                                    # 비유동부채가 먼저 나오는 양식(이엔에스시티가스, 12-27)
        end = next((i for i, n in enumerate(nms, 1) if i > cl and re.match(r"부채(총계|합계|총액)|자본(총계|금)?$", n)), len(nms) + 1)
        cur_rng, non_rng = (cl, end), (ncl, cl)
    else:
        cur_rng, non_rng = (cl, ncl), (ncl, end)
    out, names = {}, set(nms)
    for n in {x for x in nms if nms.count(x) > 1}:
        a = [i for i, x in enumerate(nms, 1) if x == n and cur_rng[0] < i < cur_rng[1]]
        b = [i for i, x in enumerate(nms, 1) if x == n and non_rng[0] < i < non_rng[1]]
        if len(a) == 1 and len(b) == 1 and "유동" not in n and f"유동{n}" not in names and f"비유동{n}" not in names:
            out[a[0]], out[b[0]] = f"유동{n}", f"비유동{n}"
    return out


_LOSS_RE = re.compile(r"(매출총|영업|(연결)?(당기|분기|반기|당분기|당반기|당해연도|누적)(연결)?순?|(연결)?순|(법인세(비용|등)?)?차감전.{0,10}|계속(사업|영업)(당기)?순?|(당기|분기|반기)?(총|연결)?포괄|(당기|분기|반기)총포괄)손실")


def _loss_flip(rows):
    """'영업손실 32.2'처럼 손실 전용 이름에 양수로 적힌 줄 → 부호를 음수로 바꿀 이름 집합(2026-12-26: 손실이 이익으로 저장되던 문제).
    rows = [(계정명, 당기, 전기)] 손익계산서. 한 줄의 표기 방식은 당기 값의 부호로 정한다(당기 양수 = '양수가 손실' 표기 → 당기·전기 모두 반전, 당기 음수 = 괄호 표기 → 그대로).
    영업손실은 매출총이익−판관비(매출이 없으면 −판관비)로 검산해 실제 이익이면 바꾸지 않는다"""
    norm = financials._norm_nm
    val = {}
    for nm, c, p in rows:
        val.setdefault(norm(nm), c)
    out = set()
    for nm, c, p in rows:
        n = norm(nm)
        if not _LOSS_RE.fullmatch(n):
            continue
        ref = c if c else p
        if not ref or ref < 0:
            continue
        if n == "영업손실" and c:
            sga = next((val[x] for x in ("판매비와관리비", "판매비및관리비", "판매관리비", "관리비및판매비") if val.get(x)), None)
            gp = next((val[x] for x in ("매출총이익", "매출총이익(손실)", "매출총손익") if val.get(x) is not None), None)
            if gp is None and val.get("매출총손실"):
                gp = -abs(val["매출총손실"])
            if sga is not None and gp is not None and abs((gp - abs(sga)) - c) <= max(1e3, abs(c) * 0.001):
                continue                                    # 검산하면 이익(계정명 오기)
        out.add(nm)
    return out


def loss_fix(con, apply=False):
    """저장된 감사보고서 출처 손익계산서의 손실 부호 점검·정정. DART 0. '전기' 열에서 온 행은 같은 보고서의 당기 행 표기 방식을 따른다"""
    from collections import defaultdict, Counter
    names = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    g = defaultdict(list)
    for r in con.execute("""SELECT corp_code, bsns_year, reprt_code, fs_div, sj_div, account_nm, thstrm_amount, frmtrm_amount, rcept_no, rowid FROM fin_raw
                            WHERE sj_div IN ('IS','CIS') AND account_id='-표준계정코드 미사용-' ORDER BY ord"""):
        g[tuple(r)[:5]].append(tuple(r)[5:])
    api = con.execute("""SELECT COUNT(*) FROM fin_raw WHERE sj_div IN ('IS','CIS') AND account_id='dart_OperatingIncomeLoss' AND REPLACE(account_nm,' ','')='영업손실' AND thstrm_amount>0""").fetchone()[0]
    flips, st = {}, Counter()
    cur = {}
    for k, rows in g.items():
        if ":" in (rows[0][3] or ""):
            continue
        f = _loss_flip([(r[0], r[1], r[2]) for r in rows])
        cur[(k[0], k[3], k[4], rows[0][3])] = f
        if f:
            flips[k] = f
    for k, rows in g.items():
        rn = rows[0][3] or ""
        if ":" not in rn:
            continue
        f = cur.get((k[0], k[3], k[4], rn.split(":")[0]))
        if f is None:                                       # 당기 행이 정정본 등으로 바뀐 경우: 그 줄 자체로 판정
            f = _loss_flip([(r[0], r[1], r[2]) for r in rows])
        f = {n for n in f if any(r[0] == n and r[1] for r in rows)}
        if f:
            flips[k] = f
    opk = []
    for k, f in flips.items():
        for n in f:
            st[financials._norm_nm(n)] += 1
        if any(financials._norm_nm(n) == "영업손실" for n in f):
            opk.append(k)
    print(f"[손실부호] 정정 대상 보고서 {len(flips):,}건 · {len({k[0] for k in flips}):,}사 · 그중 영업손익 {len(opk):,}건 {len({k[0] for k in opk}):,}사 · 계정별 {dict(st.most_common(12))} · 재무 API 출처에서 같은 의심 {api}건", flush=True)
    show = []
    for k in opk:
        if k[1] >= "2025":
            v = next(r[1] for r in g[k] if financials._norm_nm(r[0]) == "영업손실")
            show.append((abs(v or 0), k, v))
    for _, k, v in sorted(show, reverse=True)[:60]:
        d = {financials._norm_nm(r[0]): r[1] for r in g[k]}
        e = lambda x: "-" if x is None else f"{x/1e8:,.1f}"
        print(f"  {names.get(k[0])} {k[1]} {k[2]} {k[3]} 영업손실 {e(v)} · 매출총이익 {e(d.get('매출총이익', d.get('매출총손실')))} · 판관비 {e(d.get('판매비와관리비'))} · 세전 {[(n, e(x)) for n, x in d.items() if '차감전' in n][:1]}", flush=True)
    if not apply:
        return
    try:
        short = {r[0] for r in con.execute("SELECT corp_code FROM short_fy")}
    except Exception:  # noqa
        short = set()
    todo = set()
    for k, f in flips.items():
        if k[0] in short:
            continue
        for r in g[k]:
            if r[0] in f:
                con.execute("UPDATE fin_raw SET thstrm_amount = -thstrm_amount, frmtrm_amount = -frmtrm_amount WHERE rowid=?", (r[4],))
        todo.add(k[:3])
    con.commit()
    sc = sorted({k[0] for k in flips} & short)
    if sc:
        import short_fy
        short_fy.run(sc, con=con, force=True)
    print(f"[손실부호] 정정 {len(todo):,}건 저장 · 리츠 재조립 {len(sc)}사", flush=True)


def loss_scan_api(con):
    """재무 API 출처: 이름은 '영업손실'인데 양수인 행을 매출총이익−판관비로 검산해 분류(읽기 전용)"""
    from collections import Counter
    names = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, corp_name, market FROM company")}
    st = Counter()
    for r in con.execute("""SELECT corp_code, bsns_year, reprt_code, fs_div, sj_div, thstrm_amount, rcept_no FROM fin_raw WHERE sj_div IN ('IS','CIS') AND account_id='dart_OperatingIncomeLoss'
                            AND REPLACE(account_nm,' ','') LIKE '%영업손실' AND thstrm_amount>0 ORDER BY bsns_year DESC""").fetchall():
        d = {}
        for n, i, v in con.execute("SELECT account_nm, account_id, thstrm_amount FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div IN ('IS','CIS')", tuple(r)[:4]):
            d.setdefault(financials._norm_nm(n), v); d.setdefault(i, v)
        gp = next((d[x] for x in ("ifrs-full_GrossProfit", "매출총이익") if d.get(x) is not None), None)
        if gp is None and d.get("매출액") is not None and d.get("매출원가") is not None:
            gp = d["매출액"] - abs(d["매출원가"])
        sga = next((d[x] for x in ("dart_TotalSellingGeneralAdministrativeExpenses", "판매비와관리비") if d.get(x)), None)
        rev = next((d[x] for x in ("ifrs-full_Revenue", "매출액", "영업수익") if d.get(x)), None); oe = d.get("영업비용")
        calc = gp - abs(sga) if gp is not None and sga else rev - abs(oe) if rev and oe else None
        v = r[5]; t = max(1e6, v * 0.01)
        k = "검산불가" if calc is None else "실제 손실" if abs(calc + v) <= t else "실제 이익" if abs(calc - v) <= t else "불일치"
        st[k] += 1
        e = lambda x: "-" if x is None else f"{x/1e8:,.1f}"
        print(f"  [{k}] {names.get(r[0])} {r[1]} {r[2]} {r[3]} {r[6]} 영업손실 {e(v)} · 검산 {e(calc)} · 세전 {e(d.get('ifrs-full_ProfitLossBeforeTax'))}", flush=True)
    print(f"[손실부호-API] {dict(st)}", flush=True)


def dup_scan(con):
    """저장된 재무상태표에서 덮어쓰기 흔적(줄 번호 빈칸)을 찾아 회사·보고서 집계 — 읽기 전용, DART 0.
    유동부채 소계 − 남아 있는 유동부채 구성항목 합 = 덮어써진 금액의 크기(집계용일 뿐 값으로 쓰지 않음)"""
    from collections import defaultdict
    nm = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, corp_name, market FROM company")}
    g = defaultdict(list)
    mixed = set()                                   # 표준계정코드가 섞인 보고서(재무 API 적재)는 계정코드가 키를 구분하므로 대상이 아님
    for r in con.execute("""SELECT corp_code, bsns_year, reprt_code, fs_div, ord, account_nm, thstrm_amount, rcept_no, account_id FROM fin_raw
                            WHERE sj_div='BS' ORDER BY ord"""):
        if r[8] != "-표준계정코드 미사용-":
            mixed.add(tuple(r)[:4])
        else:
            g[tuple(r)[:4]].append(tuple(r)[4:8])
    for k in mixed:
        g.pop(k, None)
    bad = []
    for k, rows in g.items():
        at = lambda *n: next((o for o, a, v, rc in rows if financials._norm_nm(a) in n), None)
        cl, ncl = at("유동부채"), at("비유동부채", "고정부채")
        if not cl or not ncl:
            continue
        have = {o for o, *_ in rows}
        if cl > ncl:                                # 비유동 먼저: 뒤(유동)에 남은 이름, 앞(비유동) 구간의 빈칸
            gaps = [o for o in range(ncl + 1, cl) if o not in have]; first, sec = ncl, cl
        else:
            gaps = [o for o in range(cl + 1, ncl) if o not in have]; first, sec = cl, ncl
        dup = [(a, v) for o, a, v, rc in rows if o > sec and v and financials._BOR_NM.search(financials._norm_nm(a)) and not financials._BOR_EX.search(financials._norm_nm(a)) and "유동" not in a and not a.startswith(("장기", "단기"))]
        if gaps and dup:
            tot = next((v for o, a, v, rc in rows if o == first), None) or 0
            miss = tot - sum(v or 0 for o, a, v, rc in rows if first < o < sec)
            bor = con.execute("SELECT borrowings FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k).fetchone()
            bad.append((k, len(gaps), dup, miss, bor[0] if bor else None, rows[0][3]))
    cos = {b[0][0] for b in bad}
    big = [b for b in bad if b[4] is not None and b[3] > max(1e8, (b[4] or 0) * 0.05)]
    print(f"[계정중복] 감사보고서 출처 재무상태표 {len(g):,}건 중 유동부채 구간 줄 빠짐 + 비유동 구간 같은 이름 차입계정 {len(bad):,}건 · {len(cos):,}사 · 빠진 금액이 총차입금의 5% 넘는 것 {len(big):,}건 · {len({b[0][0] for b in big}):,}사", flush=True)
    for k, ng, dup, miss, bor, rc in sorted(big, key=lambda b: -b[3])[:60]:
        print(f"  {nm.get(k[0], (k[0],))[0]} {k[1]} {k[2]} {k[3]} {rc} 빠진 줄 {ng} · 유동부채 차이 {miss/1e8:,.1f}억 · 현재 총차입금 {bor/1e8:,.1f}억 · {[(a, round(v/1e8, 1)) for a, v in dup]}", flush=True)
    return bad


def dup_scan_api(con):
    """재무 API로 받은 보고서 중, 회사 고유 계정(표준코드 없음)의 차입계정이 유동·비유동 같은 이름이라 하나가 사라졌을 가능성 집계 — 읽기 전용.
    비유동 구간에만 남은 고유 차입계정이 있고, 유동부채 소계가 남은 유동 구성항목 합보다 1%·1억 넘게 큰 것"""
    from collections import defaultdict
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    g = defaultdict(list)
    keys = {tuple(r) for r in con.execute("""SELECT DISTINCT corp_code, bsns_year, reprt_code, fs_div FROM fin_raw WHERE sj_div='BS' AND account_id='-표준계정코드 미사용-'
                                             AND (account_nm LIKE '%차입%' OR account_nm LIKE '%사채%' OR account_nm LIKE '%리스부채%')""")}
    for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, ord, account_nm, thstrm_amount, rcept_no, account_id FROM fin_raw WHERE sj_div='BS' ORDER BY ord"):
        if tuple(r)[:4] in keys:
            g[tuple(r)[:4]].append(tuple(r)[4:])
    out = []
    for k, rows in g.items():
        if all(r[4] == "-표준계정코드 미사용-" for r in rows):
            continue
        at = lambda *n: next((r[0] for r in rows if financials._norm_nm(r[1]) in n), None)
        cl, ncl, tl = at("유동부채"), at("비유동부채"), at("부채총계")
        if cl is None or ncl is None or not cl < ncl:
            continue
        cur = [r for r in rows if cl < r[0] < ncl]
        tot = next(r[2] for r in rows if r[0] == cl) or 0
        miss = tot - sum(r[2] or 0 for r in cur)
        dup = [(r[1], r[2]) for r in rows if r[0] > ncl and r[4] == "-표준계정코드 미사용-" and r[2] and financials._BOR_NM.search(financials._norm_nm(r[1]))
               and not financials._BOR_EX.search(financials._norm_nm(r[1])) and not re.search(r"유동|장기|단기", r[1])]
        if cur and dup and miss > max(1e8, tot * 0.01):
            out.append((miss, k, dup, rows[0][3]))
    print(f"[계정중복-API] 의심 {len(out)}건 · {len({o[1][0] for o in out})}사", flush=True)
    for miss, k, dup, rn in sorted(out, key=lambda o: (o[1][1], o[0]), reverse=True)[:50]:
        print(f"  {nm.get(k[0])} {k[1]} {k[2]} {k[3]} {rn} 유동부채 차이 {miss/1e8:,.1f}억 · {[(a, round(v/1e8, 1)) for a, v in dup]}", flush=True)


def dup_fix(con):
    """dup_scan이 찾은 보고서의 재무상태표만 원문에서 다시 읽어 교체 → KPI 재계산. 자산총계·부채총계가 저장값과 같을 때만 교체(다르면 건너뛰고 기록)"""
    import common
    bad = dup_scan(con)
    names = dict(con.execute("SELECT corp_code, corp_name FROM company").fetchall())
    try:
        short = {r[0] for r in con.execute("SELECT corp_code FROM short_fy")}
    except Exception:  # noqa
        short = set()
    todo = {}
    for k, *_x, rc in bad:
        if k[0] not in short:
            todo.setdefault((rc or "").split(":")[0], []).append((k, ":전기" in (rc or "")))
    print(f"[계정중복수정] 다시 읽을 보고서 {len(todo):,}건 · 3·6개월 결산 리츠 {len({b[0][0] for b in bad} & short)}사는 별도 재조립", flush=True)
    n = {"교체": 0, "총계불일치": 0, "겹침없음": 0, "읽기실패": 0}
    chg = []
    for i, (rn, ks) in enumerate(sorted(todo.items(), key=lambda x: x[0], reverse=True), 1):
        if common.QUOTA_HIT:
            print(f"[계정중복수정] DART 한도 — {i - 1}/{len(todo)}건에서 멈춤(다음 실행에서 이어감)", flush=True); break
        try:
            xml = fetch_document_xml(rn); secs = annual_sections(xml)
        except Exception as e:  # noqa
            n["읽기실패"] += len(ks); print(f"  [읽기실패] {rn} {str(e)[:80]}", flush=True); continue
        cache, touched = {}, set()
        for k, prior in ks:
            cc, y, rc, fs = k
            if fs not in cache:
                cache[fs] = parse_statements(secs.get(fs) or xml)
            rows = (cache[fs].get("BS") or {}).get("rows", [])
            new = {nm: (c, p) for nm, c, p in rows}
            old = {financials._norm_nm(r[0]): r[1] for r in con.execute("SELECT account_nm, thstrm_amount FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div='BS'", k)}
            j = 1 if prior else 0
            def tot(d, pick, *nn):
                return next((pick(d[x]) for x in nn if x in d and pick(d[x]) is not None), None)
            A, L = ("자산총계", "자산합계", "자산총액", "총자산"), ("부채총계", "부채합계", "부채총액", "총부채")
            same = all(a is not None and b is not None and abs(a - b) <= max(1e3, abs(a) * 1e-6) for a, b in
                       ((tot(old, lambda v: v, *t), tot(new, lambda v: v[j], *t)) for t in (A, L)))
            if not any(nm.startswith("비유동") and "유동" + nm[3:] in new for nm in new):
                n["겹침없음"] += 1; continue
            if not same:
                n["총계불일치"] += 1; print(f"  [총계불일치] {names.get(cc)} {y} {rc} {fs} {rn}", flush=True); continue
            b0 = con.execute("SELECT borrowings FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k).fetchone()
            con.execute("DELETE FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div='BS'", k)
            for o, (nm, c, p) in enumerate(rows, 1):
                con.execute("""INSERT OR REPLACE INTO fin_raw (corp_code, bsns_year, reprt_code, fs_div, sj_div, account_id, account_nm, thstrm_amount, frmtrm_amount, bfefrmtrm_amount, ord, rcept_no)
                               VALUES (?,?,?,?,'BS','-표준계정코드 미사용-',?,?,?,NULL,?,?)""", (*k, nm, p if prior else c, None if prior else p, o, rn + (":전기" if prior else "")))
            n["교체"] += 1; touched.add((cc, y, rc)); chg.append((k, b0[0] if b0 else None))
        for t in touched:
            financials.build_kpi(con, *t)
        con.commit()
        if i % 100 == 0:
            print(f"[계정중복수정] {i}/{len(todo)} {n}", flush=True)
    sc = sorted({b[0][0] for b in bad} & short)
    if sc and not common.QUOTA_HIT:
        import short_fy
        short_fy.run(sc, con=con, force=True)
    out = []
    for k, b0 in chg:
        b1 = con.execute("SELECT borrowings, net_borrowings, nd_ebitda FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k).fetchone()
        out.append(((b1[0] or 0) - (b0 or 0), k, b0, b1[0]))
    up = [x for x in out if x[0] > 1e6]
    print(f"[계정중복수정] 결과 {n} · 총차입금이 바뀐 칸 {len([x for x in out if abs(x[0]) > 1e6])} (증가 {len(up)} · 감소 {len([x for x in out if x[0] < -1e6])}) · {len({x[1][0] for x in up})}사", flush=True)
    for d, k, a, b in sorted(out, key=lambda x: -abs(x[0]))[:120]:
        print(f"  [변경] {names.get(k[0])} {k[1]} {k[2]} {k[3]} {'-' if a is None else f'{a/1e8:,.1f}'} → {'-' if b is None else f'{b/1e8:,.1f}'}", flush=True)


def to_api_rows(stmts, rcept_no):
    """parse_statements 결과 → fnlttSinglAcntAll 형식 목록(store_raw 입력)"""
    out = []
    for sj in ("BS", "IS", "CIS", "CF"):
        d = stmts.get(sj)
        if not d:
            continue
        for i, (nm, c, p) in enumerate(d["rows"], 1):
            out.append({"sj_div": sj, "account_id": "-표준계정코드 미사용-", "account_nm": nm,
                        "thstrm_amount": c, "frmtrm_amount": p, "bfefrmtrm_amount": None, "ord": i, "rcept_no": rcept_no})
    return out


def find_audit_reports(corp_code, bsns_year):
    """해당 사업연도 감사보고서 접수번호 {'OFS': rcept|None, 'CFS': rcept|None} (정정본 포함 최신)"""
    y = int(bsns_year)
    # 조회 구간: 그 해 1월 ~ 다음 해 12월 — 결산월이 12월이 아닌 회사(6월 결산 에이션패션 등)는 같은 해 9월에 제출(2026-10-25)
    js = dart_get("list", corp_code=corp_code, bgn_de=f"{y}0101", end_de=f"{y + 1}1231", pblntf_ty="F", page_count=100)
    pat = re.compile(rf"^(\[[^\]]*\]\s*)?(연결)?감사보고서\s*\({y}\.\d{{2}}\)")
    out = {"OFS": None, "CFS": None, "ANNUAL": None}
    for r in sorted(js.get("list", []), key=lambda r: r["rcept_dt"]):
        m = pat.search(r["report_nm"].strip())
        if m:
            out["CFS" if m.group(2) else "OFS"] = r["rcept_no"]
    if not out["OFS"] and not out["CFS"]:   # 감사보고서 없음 → XBRL 재무가 없는 사업보고서 제출사(서진캠·중앙일보 등): 사업보고서 본문 재무제표 절을 읽는다
        js = dart_get("list", corp_code=corp_code, bgn_de=f"{y}0101", end_de=f"{y + 1}1231", pblntf_ty="A", page_count=100)
        pa = re.compile(rf"사업보고서\s*\({y}\.\d{{2}}\)")
        for r in sorted(js.get("list", []), key=lambda r: r["rcept_dt"]):
            if pa.search(r["report_nm"]):
                out["ANNUAL"] = r["rcept_no"]
    return out


_SEC2_RE = re.compile(r"<SECTION-2[^>]*>(.*?)</SECTION-2>", re.S | re.I)


def annual_sections(xml):
    """사업보고서 → {'CFS': 연결재무제표 절 XML, 'OFS': 재무제표 절 XML} ('III. 재무에 관한 사항' 하위 '2. 연결재무제표'·'4. 재무제표')"""
    out = {}
    for m in _SEC2_RE.finditer(xml):
        t = re.search(r"<TITLE[^>]*>(.*?)</TITLE>", m.group(1), re.S | re.I)
        title = re.sub(r"<[^>]+>|\s", "", t.group(1)) if t else ""
        title = re.sub(r"^\d+\.", "", title)
        if title == "연결재무제표" and "CFS" not in out:
            out["CFS"] = m.group(1)
        elif title == "재무제표" and "OFS" not in out:
            out["OFS"] = m.group(1)
    # 2026-11-23: 연결재무제표를 작성하지 않는 회사의 사업보고서에도 「2. 연결재무제표」 절은 있고 본문이 '해당사항 없음'뿐(한네트·라이콤 등) → 표가 없는 절은 없는 것으로(verify가 'CFS DB 없음'으로 매일 2~5사 오탐)
    for fs in list(out):
        if not TABLE_RE.search(out[fs]) or re.search(r"해당\s*사항\s*없음|작성\s*대상이?\s*아니", re.sub(r"<[^>]+>", "", out[fs])[:600]):
            out.pop(fs)
    return out


SOURCE = "api"        # 'api'(OpenDART) | 'web'(dart.fss.or.kr 폴백). API 연결 실패가 나면 run()이 자동으로 'web'으로 전환
_WEB_NOTE = "DART웹"


def _src_find(cc, year):
    if SOURCE == "web":
        import dart_web
        return dart_web.find_audit_reports(cc, year)
    return find_audit_reports(cc, year)


def _src_doc(rc):
    if SOURCE == "web":
        import dart_web
        return dart_web.fetch_fs_html(rc)
    return fetch_document_xml(rc)


def _row(st, sj, *names):
    for nm, c, p in (st.get(sj) or {}).get("rows", []):
        if nm in names:
            return c, p
    return None, None


def validate(st):
    """파싱 결과 자동 검증 → 경고 목록. 숫자가 틀린 채 조용히 들어가는 것을 막는다.
    ① 자산총계 = 부채총계 + 자본총계(0.5% 이내) ② 손익: 매출·당기순이익 존재 ③ 현금흐름: 영업활동 행 존재"""
    warn = []
    a, ap = _row(st, "BS", "자산총계", "자산합계", "자산총액", "총자산")
    l, lp = _row(st, "BS", "부채총계", "부채합계", "부채총액", "총부채")
    e, ep = _row(st, "BS", "자본총계", "자본합계", "자본총액", "총자본")
    le, _ = _row(st, "BS", "부채와자본총계", "부채및자본총계", "자본과부채총계", "부채자본총계")
    if a is None:
        warn.append("자산총계 없음")
    elif l is not None and e is not None:
        if abs(a - (l + e)) > abs(a) * 0.005 + 1000:
            warn.append(f"자산≠부채+자본 ({a:,.0f} vs {l + e:,.0f})")
    elif le is not None and abs(a - le) > abs(a) * 0.005 + 1000:
        warn.append("자산총계≠부채와자본총계")
    else:
        warn.append("부채·자본총계 없음")
    is_rows = [nm for sj in ("IS", "CIS") for nm, _, _ in (st.get(sj) or {}).get("rows", [])]
    if not is_rows:
        warn.append("손익계산서 없음")
    else:
        if not any(re.search(r"^(매출액?|영업수익|수익\(매출액\)|매출및지분법손익)$", n) for n in is_rows):
            warn.append("매출 행 없음")
        if not any(re.match(r"(연결)?당기순(이익|손익|손실)", n) for n in is_rows):
            warn.append("당기순이익 행 없음")
    cf_rows = [nm for nm, _, _ in (st.get("CF") or {}).get("rows", [])]
    if not cf_rows:
        warn.append("현금흐름표 없음")
    elif not any("영업활동" in n for n in cf_rows):
        warn.append("영업활동현금흐름 행 없음")
    return warn


def audit_opinion_from_text(xml):
    """감사보고서 본문 → (감사인, 감사의견, 강조사항 요지). 비상장사는 OpenDART 감사의견 API(정기보고서 전용)로 못 받으므로 본문에서 읽는다(2026-10-26 삼표산업).
    판정 순서: 의견거절 → 부적정 → 한정 → 적정(문구 기준). 못 찾으면 의견 None."""
    t = _strip(xml)
    head = t[:20000]                                         # 독립된 감사인의 감사보고서(앞부분)
    op = None
    if re.search(r"의견\s*거절|의견을\s*표명하지\s*않", head):
        op = "의견거절"
    elif re.search(r"부적정\s*의견|공정하게\s*표시하고\s*있지\s*않", head):
        op = "부적정의견"
    elif re.search(r"한정\s*의견", head):
        op = "한정의견"
    elif re.search(r"공정하게\s*표시하고\s*있습니다", head):
        op = "적정의견"
    ms = re.findall(r"([가-힣A-Za-z&·]{2,20}\s?회계법인|[가-힣]{2,10}\s?감사반)", t[:40000])
    adtor = None
    if ms:
        from collections import Counter
        adtor = Counter(m.replace(" ", "") for m in ms).most_common(1)[0][0]
    m = re.search(r"강조\s*사항[^\n]{0,10}\n(.{20,300}?)(?:\n|$)", head, re.S)
    emph = m.group(1).strip()[:200] if m else None
    return adtor, op, emph


def fetch_year(con, cc, year, dry=False, chain=None, only=None):
    """한 사업연도: 연결·별도 감사보고서 → fin_raw(당기 + 전기 보충) → KPI. 반환 {fs: 행수}.
    chain: {(fs, year): 자산총계} — 연도 연쇄 검증(올해 보고서의 전기 = 전년 보고서의 당기)용
    only: ('CFS',) 등 — 지정한 재무제표만 적재(2026-11-23 verify 자동 보완 ③: 상장사 XBRL에 없는 연결만 원문에서 채울 때 별도(XBRL)는 건드리지 않음)"""
    reps = _src_find(cc, year)
    got = {}
    if dry and not any(reps.values()) and SOURCE == "api":
        js = dart_get("list", corp_code=cc, bgn_de=f"{year + 1}0101", end_de=f"{year + 1}1231", page_count=100)
        print(f"  {year} 감사보고서 없음 · 그 해 공시: {[r['report_nm'][:20] for r in js.get('list', [])][:12]}", flush=True)
    ann = {}
    if reps.get("ANNUAL") and not reps.get("OFS") and not reps.get("CFS"):
        try:
            ann = annual_sections(_src_doc(reps["ANNUAL"]))
        except Exception as e:  # noqa
            print(f"  {year} 사업보고서 재무제표 절 실패: {e}", flush=True)
        for fs in ann:
            reps[fs] = reps["ANNUAL"]
    for fs in ("CFS", "OFS"):
        rc = reps.get(fs)
        if not rc or (only and fs not in only):
            continue
        xml = ann.get(fs) or _src_doc(rc)
        st = parse_statements(xml)
        diag = st.pop("_diag", [])
        warn = validate(st) if st else ["재무제표 표 없음"]
        a, ap = _row(st, "BS", "자산총계", "자산합계", "자산총액", "총자산")
        if chain is not None:
            # chain[(fs, Y)] = 다음 해 보고서가 '전기'로 적은 Y년 자산총계 → Y년 보고서의 '당기'(a)와 같아야 함
            if (fs, year) in chain and a is not None and chain[(fs, year)] is not None and abs(chain[(fs, year)] - a) > abs(a) * 0.005 + 1000:
                warn.append(f"연도연쇄 불일치({year} 당기 {a:,.0f} vs 다음해 보고서 전기 {chain[(fs, year)]:,.0f} — 재작성·정정 가능)")
            chain[(fs, year - 1)] = ap
        if warn:
            print(f"  [{fs}] {year} {rc} 검증경고: {'; '.join(warn)}", flush=True)
        lst = to_api_rows(st, rc)
        if dry:
            print(f"  [{fs}] {rc} " + " ".join(f"{k}:{len(v['rows'])}행(단위{v['unit']})" for k, v in st.items()) +
                  f" · 제목감지 {diag[:8]} · 표 {len(TABLE_RE.findall(xml))}개 · {len(xml)//1000}KB", flush=True)
            if not st:
                for i, tm in enumerate(TABLE_RE.finditer(xml)):
                    if i >= 12:
                        break
                    rws = [[t for t, _ in _cells(tr)] for tr in TR_RE.findall(tm.group(0))][:2]
                    print(f"     표{i} {rws}"[:200], flush=True)
            for sj in ("BS", "IS", "CIS", "CF"):
                for nm, c, p in (st.get(sj) or {}).get("rows", [])[:4]:
                    print(f"     {sj} {nm} | {c} | {p}", flush=True)
        if not lst or "BS" not in st:
            continue
        if not dry:
            financials.store_raw(con, cc, year, "11011", fs, lst, prev=True)
            try:                                             # 감사의견(본문) — OpenDART API로 받은 값(정기보고서 제출사)이 있으면 건드리지 않음
                ex = con.execute("SELECT adtor FROM audit_opinion WHERE corp_code=? AND bsns_year=? AND adt_opinion IS NOT NULL", (cc, str(year))).fetchone()
                if not ex or "감사보고서 본문" in (ex[0] or ""):
                    adtor, op, emph = audit_opinion_from_text(xml)
                    if op:
                        con.execute("INSERT OR REPLACE INTO audit_opinion VALUES (?,?,?,?,?,?,?)",
                                    (cc, str(year), (adtor or "-") + " (감사보고서 본문)", op, None, emph or "해당없음", None))
            except Exception as e:  # noqa
                print(f"  감사의견 본문 판독 실패: {e}", flush=True)
            if warn:
                log(con, cc, "audit_fs_warn", "warn", f"{year} {fs} {rc}: " + "; ".join(warn))
        got[fs] = len(lst)
    if got and not dry:
        financials.build_kpi(con, cc, str(year), "11011")
        financials.build_kpi(con, cc, str(year - 1), "11011")
        con.commit()
    return got


def run(corp_codes=None, year=None, con=None, dry=False, new_only=True, years_back=2, source="api", market="UNLISTED"):
    """대상: 비상장(market=UNLISTED) 중 연간 KPI가 없는 회사(new_only). year(기본 전년도)와 그 전 해의 감사보고서로 3개년 적재.
    source: 'api'(기본) | 'web'. API 연결 실패가 2회 연속이면 자동으로 web(dart.fss.or.kr) 폴백으로 전환해 계속한다."""
    global SOURCE
    import common
    from datetime import date
    SOURCE = source
    con = con or connect()
    year = year or date.today().year - 1
    if corp_codes:
        cs = list(corp_codes)
    else:
        q = f"SELECT corp_code FROM company WHERE market='{market}' AND delisted_dt IS NULL"   # market=KONEX: XBRL 재무가 없는 코넥스사(2026-10-25 진단: 연간재무 14/105)
        if new_only == "recheck":       # 재파싱: 최근 연간 KPI에 영업CF·순이익·총자산 중 빈 값이 있는 비상장사(파서 개선 후 재적재용)
            q += """ AND corp_code IN (SELECT corp_code FROM fin_kpi WHERE reprt_code='11011' AND bsns_year>=?
                     AND (cfo IS NULL OR net_income IS NULL OR total_assets IS NULL))
                     AND corp_code IN (SELECT DISTINCT corp_code FROM fin_raw WHERE account_id='-표준계정코드 미사용-')"""   # 감사보고서 출처만(API 적재분은 건드리지 않음)
            cs = [r[0] for r in con.execute(q, (str(year - 1),))]
        elif new_only == "all":           # 전체 재파싱: 감사보고서 출처 재무가 있는 회사 전부(파서 개선 후 일괄 교정, 2026-10-25 머리행 3칸·본문 5칸 양식 교정)
            q += " AND corp_code IN (SELECT DISTINCT corp_code FROM fin_raw WHERE account_id='-표준계정코드 미사용-')"
        elif new_only:
            q += " AND corp_code NOT IN (SELECT corp_code FROM fin_kpi WHERE reprt_code='11011')"
        if new_only != "recheck":
            cs = [r[0] for r in con.execute(q)]
    names = dict(con.execute("SELECT corp_code, corp_name FROM company"))
    print(f"[audit_fs] 대상 {len(cs)}사 · 기준연도 {year} · {'점검만' if dry else '적재'}", flush=True)
    ok = 0
    conn_fail = 0            # 연속 연결 실패 수 — DART 장애 시 전체를 헛돌지 않도록 5회 연속이면 중단(다음 실행에서 new_only로 이어감)
    for i, cc in enumerate(cs, 1):
        try:
            got = {}
            chain = {}
            for y in range(year, year - years_back, -1):
                g = fetch_year(con, cc, y, dry=dry, chain=chain)
                got.update({f"{y}:{k}": v for k, v in g.items()})
            if got:
                ok += 1
            conn_fail = 0
            print(f"[audit_fs] {i}/{len(cs)} {names.get(cc, cc)} {got or '감사보고서 재무제표 없음'}", flush=True)
            if not dry:
                log(con, cc, "audit_fs", "ok" if got else "empty", str(got))
        except Exception as e:  # noqa
            print(f"[audit_fs] {names.get(cc, cc)} 실패: {e}", flush=True)
            if not dry:
                log(con, cc, "audit_fs", "fail", e)
            if common.QUOTA_HIT:
                break
            if "연결 실패" in str(e) or "Max retries" in str(e):
                conn_fail += 1
                if SOURCE == "api" and conn_fail >= 2:
                    SOURCE = "web"; conn_fail = 0
                    print("[audit_fs] OpenDART 연결 실패 연속 — dart.fss.or.kr 웹 폴백으로 전환(이 회사부터 재시도)", flush=True)
                    cs.insert(i, cc)        # 현재 회사를 다시 시도
                    continue
                if conn_fail >= 5:
                    print("[audit_fs] 연결 실패 5회 연속 — 중단(다음 실행에서 이어감)", flush=True); break
    import dart_web
    print(f"[audit_fs] 완료 {ok}/{len(cs)} · DART API {common.CALLS}콜 · 웹 {dart_web.CALLS}콜 · 소스 {SOURCE}", flush=True)
    if not dry:
        try:
            kp = con.execute("SELECT COUNT(*) FROM fin_kpi WHERE reprt_code='11011' AND corp_code IN (SELECT corp_code FROM company WHERE market='UNLISTED')").fetchone()[0]
            print(f"[audit_fs] 비상장 연간 KPI 행 {kp}", flush=True)
        except Exception:  # noqa
            pass
    return ok
