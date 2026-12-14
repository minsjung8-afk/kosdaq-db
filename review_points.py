"""심사 포인트(review_points) — 2026-12-09 시안.
주석 원문(3-1 발췌: 차입금·사채·약정·우발·담보·보증·소송·리스) + KPI + 규칙 알림(fin_notes) + 최근 공시 이벤트를 haiku-5-5에 넣어
심사자가 먼저 볼 3~7개 포인트(만기·유동성·약정·차입성격·우발·담보보증·비교주의)를 JSON으로 뽑는다. DART 호출 없음.
원칙: 주석·KPI에 있는 수치만(억원) · 자료에 없는 인과는 '추정' 표기 · 보고서 이후 사실은 need_check로 남김 · 근거 부족이면 생성 안 함.
비용 차단기·단위 검증은 summarize의 것을 그대로 쓴다. 표본 10사(2026-12-09) 후 사용자 판단으로 확대."""
import datetime
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import connect  # noqa

TAGS = ("만기", "유동성", "현금흐름", "약정", "차입성격", "우발", "담보보증", "비교주의", "기타")
SEV = ("red", "amber", "green", "gray")

PROMPT = """너는 여신전문금융회사 기업금융 심사역이다. 아래 자료만으로 이 회사의 「심사 포인트」를 뽑아라.
심사 포인트 = 여신 심사자가 재무제표 숫자 다음에 바로 확인해야 할 사실. 사업 전망·시장 지위·경쟁 같은 정성 평가는 제외한다(별도 요약에 있음).

[규칙]
1. 수치는 아래 자료(주석 표·KPI·규칙 알림·공시 목록)에 있는 것만 쓴다. 주석 표와 KPI의 금액은 이미 억원으로 환산되어 '…억'으로 적혀 있다 — 그 숫자를 그대로 옮기고 다시 환산하지 않는다. '(외화 표)'로 표시된 표의 숫자는 원문 통화 그대로이며 억원으로 바꾸지 않는다. 자료에 없는 숫자는 쓰지 않는다. 추정값 금지.
2. 자료에 직접 쓰여 있지 않은 인과관계·배경은 문장 끝에 '(추정)'을 붙인다.
3. 보고서 기준일 이후에 벌어졌을 수 있는 일(만기 도래분 상환 여부, 소송 결과 등)은 단정하지 말고 need_check에 확인할 내용을 적는다. 공시 목록에 관련 공시가 있으면 그 공시명·일자를 근거로 쓴다.
4. 각 포인트는 tag 하나: 만기(1년 내 상환·차환 필요) / 유동성(현금·미사용 약정 대비 상환 부담) / 현금흐름(OCF·FCF를 주석의 만기·약정·우발과 결합한 함의만 — 예: OCF로 1년 내 상환분을 몇 년에 갚는지, FCF 적자 속 만기 집중·약정 여유. OCF·FCF 추이 자체는 쓰지 않는다) / 약정(재무약정·기한이익상실 조건) / 차입성격(차입 증감의 실체, 리스·CP·단기 비중) / 우발(소송·보증·지급보증·약정 우발) / 담보보증(제공 담보·받은 보증) / 비교주의(연결·별도 차이, 결산기 변경, 분할·합병 등 비교 시 함정) / 기타.
5. severity: red(1년 내 조치 필요·위반 가능성), amber(확인 필요·부담 증가), green(완충 요인), gray(해석 주의).
6. 2~6건. 중요한 순서. 각 text는 2문장 이내, 첫 문장은 결론. basis에는 근거 절 제목(예: '주석 16. 사채')이나 'KPI', '규칙 알림', '공시 2026-10-10 사채 상환' 처럼 출처를 적는다.
7. 차입·약정·우발 주석이 없거나 KPI만 있으면 points를 비우고 skipped_reason에 이유를 쓴다. 억지로 만들지 않는다.
9. 규칙 알림에 적힌 수치·연결/별도 구분은 그대로 옮긴다(연결과 별도를 바꿔 쓰지 않는다). 비교주의는 연결·별도 증가율 차이가 20%p 이상이거나 분할·합병·결산기 변경·연결범위 변동이 자료에 있을 때만 쓴다. 두 시점을 비교할 때는 증가/감소 방향을 한 번만, 수치와 함께 말한다(모순 금지).
11. [규칙 알림]은 사이트의 「재무 특이사항」 카드에 이미 그대로 보인다. 거기 적힌 사실(영업활동 현금 유출·FCF 적자·부채비율 급등·이자 부담·매출 급감 등)을 수치만 바꿔 되풀이하는 포인트는 만들지 않는다. 주석에 근거가 있는 포인트만 쓰고, 규칙 알림의 사실은 주석의 만기·약정·우발·담보와 결합될 때 그 결합의 함의로만 언급한다.
{fin_rule}
8. 출력은 JSON만. 스키마:
{"points":[{"tag":"만기","severity":"red","text":"...","basis":"주석 16. 사채","need_check":null}], "basis_report":"분기보고서 (2026.09)", "skipped_reason":null}

[회사] {name} ({market}) · 기준 보고서 {report_nm}
[KPI] (억원 환산 완료)
{kpi}
[규칙 알림]
{fin_notes}
[최근 12개월 공시 — 보고서 이후 사실 확인용]
{events}
[주석 발췌 — 최신 정기보고서, 표는 행별 '|' 구분, 금액은 억원으로 환산 완료('억' 접미사). 날짜·비율·건수는 원문 그대로]
{notes}
"""


FIN_RULE = ("10. 이 회사는 금융업(은행·캐피탈·카드·증권·보험·저축은행)이다. 영업활동현금흐름 음수와 낮은 유동비율은 대출·리스 자산 증가에 따른 정상 현상이므로 유동성·상환능력 판단 근거로 쓰지 않는다. "
            "대신 차입 만기구조, 조달원 다변화(회사채·CP·ABS·은행), 미사용 한도, 연체·건전성 관련 주석을 본다. 순차입금/EBITDA도 금융업에는 의미가 없으니 쓰지 않는다.")


def _is_fin(c):
    code = str(c.get("induty_code") or "")
    nm = c.get("corp_name") or ""
    return code[:2] in ("64", "65", "66") or bool(re.search(r"캐피탈|은행|카드|증권|보험|저축은행|금융|파이낸", nm))


def _eok(v):
    return "-" if v is None else f"{v / 1e8:,.0f}억"


_NUM = re.compile(r"^\(?-?\d{1,3}(,\d{3})+(\.\d+)?\)?$|^\(?-?\d{5,}(\.\d+)?\)?$")   # 콤마 숫자 또는 5자리 이상 — 금액 후보(연도 4자리·비율 제외)
_FX = re.compile(r"달러|USD|EUR|JPY|CNY|외화|\$|천달러|백만달러")


def _cell(x, u):
    """표 셀 → 억원 환산 문자열. 금액 후보가 아니면 원문 그대로."""
    t = str(x).strip()
    if not _NUM.match(t):
        return t
    neg = t.startswith("(") or t.startswith("-")
    v = float(t.strip("()-").replace(",", "")) * u / 1e8
    if neg:
        v = -v
    a = abs(v)
    s = f"{v:,.1f}" if a < 10 else f"{v:,.0f}"
    return s + "억"


def _kpi_digest(con, cc):
    rows = con.execute("""SELECT bsns_year, reprt_code, fs_div, revenue, op_income, net_income, total_assets, total_liab, equity, borrowings, cash,
                                 cfo, fcf, ebitda, int_exp, debt_ratio, cur_ratio, nd_ebitda, net_borrowings, capex, nwc, cur_liab
                          FROM fin_kpi WHERE corp_code=? ORDER BY bsns_year DESC, CASE reprt_code WHEN '11014' THEN 3 WHEN '11012' THEN 2 WHEN '11013' THEN 1 ELSE 0 END DESC, fs_div LIMIT 10""", (cc,)).fetchall()   # 3분기>반기>1분기>연간(코드 순서는 1분기 11013·반기 11012라 시간순과 다름)
    fs_pref = "CFS" if any(r["fs_div"] == "CFS" for r in rows) else "OFS"
    out, seen = [], set()
    for r in rows:
        if r["fs_div"] != fs_pref:
            continue
        key = (r["bsns_year"], r["reprt_code"])
        if key in seen:
            continue
        seen.add(key)
        lab = {"11011": "연간", "11012": "반기", "11013": "1분기", "11014": "3분기"}.get(r["reprt_code"], r["reprt_code"])
        out.append(f"{r['bsns_year']} {lab} ({'연결' if fs_pref == 'CFS' else '별도'}): 매출 {_eok(r['revenue'])} · 영업이익 {_eok(r['op_income'])} · 순이익 {_eok(r['net_income'])} · "
                   f"자산 {_eok(r['total_assets'])} · 부채 {_eok(r['total_liab'])} · 자본 {_eok(r['equity'])} · 총차입금 {_eok(r['borrowings'])} · 현금 {_eok(r['cash'])} · "
                   f"순차입금 {_eok(r['net_borrowings'])} · 영업CF(OCF) {_eok(r['cfo'])} · Capex {_eok(r['capex'])} · FCF {_eok(r['fcf'])} · 순운전자본 {_eok(r['nwc'])} · 유동부채 {_eok(r['cur_liab'])} · EBITDA {_eok(r['ebitda'])} · 이자비용 {_eok(r['int_exp'])} · "
                   f"부채비율 {r['debt_ratio'] if r['debt_ratio'] is not None else '-'}% · 유동비율 {r['cur_ratio'] if r['cur_ratio'] is not None else '-'}% · 순차입/EBITDA {r['nd_ebitda'] if r['nd_ebitda'] is not None else '-'}x")
        if len(out) >= 4:
            break
    hist = con.execute("SELECT bsns_year, cfo, fcf, capex, ebitda FROM fin_kpi WHERE corp_code=? AND reprt_code='11011' AND fs_div=? ORDER BY bsns_year DESC LIMIT 4", (cc, fs_pref)).fetchall()
    if hist:
        out.append("연간 현금흐름 추이: " + " / ".join(f"{h['bsns_year']} OCF {_eok(h['cfo'])}·Capex {_eok(h['capex'])}·FCF {_eok(h['fcf'])}·EBITDA {_eok(h['ebitda'])}" for h in reversed(hist)))
    return "\n".join(out) or "(KPI 없음)"


def _notes_text(nr, per_sec=6000, total=26000):
    """build_site._notes_raw 결과를 프롬프트용 평문으로. 표는 행별 '|' 구분, 단위 문구 유지."""
    if not nr or not nr.get("sections"):
        return "", 0
    parts, used, n = [], 0, 0
    norm = lambda t: re.sub(r"^\d+[\.\-\d]*\s*|\s|\(연결\)|\(별도\)", "", t or "")
    cfs_titles = {norm(sc.get("t")) for sc in nr["sections"] if sc.get("fs") in (None, "CFS")}
    for sc in nr["sections"]:
        if sc.get("g") == "asset" or re.search(r"비용의\s*성격별|판매비와\s*관리비", sc.get("t", "")):
            continue                                   # 상각비 추출용 절은 심사 포인트와 무관
        if sc.get("fs") == "OFS" and norm(sc.get("t")) in cfs_titles:
            continue                                   # 연결 절이 있으면 같은 제목의 별도 절은 생략(토큰 절반)
        lines = [f"## {sc.get('t', '')} [{'연결' if sc.get('fs') in (None, 'CFS') else '별도'}]"]
        if "blocks" in sc:
            fx, hu = False, None                       # hu: '(단위 : 천원)' 머리행에서 읽은 단위 — 파서의 블록 unit이 틀린 경우(광명산업 보증 19,500천원→0.2억)가 있어 머리행을 우선
            for b in sc["blocks"]:
                if "p" in b:
                    lines.append(b["p"])
                    continue
                u0 = b["tbl"].get("unit") or 1
                rows = b["tbl"]["rows"]
                flat = " ".join(str(x) for r in rows for x in r if x not in (None, ""))
                um = re.search(r"단위\s*:\s*([^)]*)", flat)
                if um:
                    ut = um.group(1)
                    fx = bool(_FX.search(ut))
                    hu = 1e8 if "억" in ut else 1e6 if "백만" in ut else 1e3 if "천" in ut else 1 if "원" in ut else None
                u = hu if hu else u0
                if fx or _FX.search(flat):             # 외화 표(머리행 상속 또는 표 안에 USD·외화 열): 환산하지 않고 원문 그대로
                    uk = "억원" if u == 1e8 else "백만원" if u == 1e6 else "천원" if u == 1e3 else "원"
                    lines.append(f"(외화 혼재 표 — 환산 안 함. 원화 열의 단위는 {uk}, 외화 열은 원문 통화. 이 표의 원화 금액을 쓸 때는 {uk}→억원으로 직접 환산하고 '(환산)'을 붙일 것)")   # 2026-12-09 BGF: 단기차입금 표가 외화 혼재라 백만원 원문이 그대로 들어가 모델이 '단위 혼재'라고 혼란
                    for row in rows:
                        lines.append(" | ".join(str(x) for x in row if x not in (None, "")))
                    continue
                for row in rows:
                    cells = [x for x in row if x not in (None, "")]
                    if not cells:
                        continue
                    if any(re.search(r"단위\s*:", str(x)) for x in cells):
                        lines.append("(금액 억원 환산 완료)")  # 머리행 자체는 생략, 환산 사실만 표시
                        continue
                    if re.search(r"가격|주당|주식\s*수|주수|단가|환율|이자율|비율|건수|인원|수량|주\)|\(주", str(cells[0])):
                        lines.append(" | ".join(str(x) for x in cells) + "  (원문 그대로 — 금액 아님)")
                        continue                       # 전환가격 206,200원 같은 단위 혼재 셀은 환산 안 함
                    lines.append(" | ".join(_cell(x, u) for x in cells))
        else:
            lines.append(sc.get("b", ""))
        txt = "\n".join(lines)[:per_sec]
        if used + len(txt) > total:
            break
        parts.append(txt); used += len(txt); n += 1
    return "\n\n".join(parts), n


def _events_text(con, cc):
    since = (datetime.date.today() - datetime.timedelta(days=365)).strftime("%Y%m%d")
    rows = con.execute("SELECT rcept_dt, flag, report_nm FROM disclosure_event WHERE corp_code=? AND rcept_dt>=? ORDER BY rcept_dt DESC LIMIT 25", (cc, since)).fetchall()
    return "\n".join(f"{r['rcept_dt'][:4]}-{r['rcept_dt'][4:6]}-{r['rcept_dt'][6:8]} [{r['flag'] or ''}] {r['report_nm']}" for r in rows) or "(없음)"


def _fin_notes_text(fn):
    SV = {"bad": "위험", "warn": "주의", "info": "참고", "good": "양호", "fact": "현황"}
    return "\n".join(f"[{SV.get(x.get('sev'), x.get('sev'))}] {x.get('title')}: {x.get('text')}" for x in (fn or [])) or "(없음)"


_AMT = re.compile(r"(?:(\d+)\s*조\s*)?(\d[\d,]*(?:\.\d+)?)\s*억")   # 숫자로 시작(',억' 같은 빈 매치로 float('') 실패 8건 — 2026-12-09)
_KW = [(r"(?<![가-힣])현금(?!흐름)", ("cash",)), (r"총\s*차입", ("borrowings",)), (r"순\s*차입", ("net_borrowings",)), (r"영업\s*CF|영업활동\s*현금흐름", ("cfo",)), (r"FCF|잉여현금", ("fcf",)), (r"Capex|설비투자", ("capex",)),
       (r"EBITDA(?!\s*대비|/)", ("ebitda",)), (r"이자비용", ("int_exp",)), (r"(?<![가-힣])매출(?!채권|원가|액\s*증가)", ("revenue",)), (r"영업이익(?!률)", ("op_income",)), (r"순이익(?!률)", ("net_income",)),
       (r"자산총계|총자산", ("total_assets",)), (r"부채총계|총부채", ("total_liab",)), (r"자본총계|자기자본|자본금(?!융)", ("equity",))]   # 2026-12-09 3차: '단기차입금 300억'·'부채요소 4,652억'·'금융부채 342억'이 총차입·부채총계로 잡혀 정상 포인트 오탐 → 합계 계정명만


def _kpi_refs(con, cc):
    rows = con.execute("""SELECT revenue, op_income, net_income, total_assets, total_liab, equity, borrowings, cash, cfo, fcf, ebitda, int_exp, net_borrowings, capex
                          FROM fin_kpi WHERE corp_code=?""", (cc,)).fetchall()        # 전 기간(연간 추이 4년이 프롬프트에 들어가므로 LIMIT 없음)
    refs = {}
    for r in rows:
        for k in r.keys():
            v = r[k]
            if v:
                refs.setdefault(k, set()).add(abs(v) / 1e8)
    return refs


def _unit_guard(js, refs, src=None):
    """포인트 문장의 '…억' 금액 중, 바로 앞(14자 이내)에 KPI 계정 이름(현금·총차입·영업CF…)이 있는 것만 그 계정의 KPI 값과 대조한다.
    원값과는 안 맞고 ×10·×100·÷10·÷100 과만 맞으면 단위 오류 → 그 포인트 제외. (1차 가드는 모든 금액을 모든 KPI와 대조해 정상 포인트 25건을 오탐 제외 — 2026-12-09)"""
    bad, keep = [], []
    for p in js["points"]:
        txt = f"{p['text']} {p.get('need_check') or ''}"
        hit, prev_end = None, 0
        for m in _AMT.finditer(txt):
            pre = txt[max(prev_end, m.start() - 14):m.start()]   # 직전 금액 이후 구간만(“총차입금 402억 중 345억”의 345억이 총차입으로 잡히지 않게)
            prev_end = m.end()
            fields = next((f for kw, f in _KW if re.search(kw, pre)), None)
            if not fields:
                continue
            rs = set().union(*(refs.get(f, set()) for f in fields))
            rs = {r for r in rs if r >= 10}                     # 10억 미만 KPI 값은 ×100 우연 일치가 잦아 제외
            if not rs:
                continue
            v = float(m.group(2).replace(",", "")) + (float(m.group(1)) * 1e4 if m.group(1) else 0)
            if v < 10 or any(abs(v - r) <= 0.03 * r for r in rs):
                continue
            if src and any(abs(v - r) <= max(0.6, 0.006 * r) for r in src):
                continue                                   # 입력 자료에 그대로 있는 금액은 단위 오류가 아님(2023 OCF 5,371억이 ×0.1 우연 일치로 빠지던 오탐)
            for k in (100, 10, 0.1, 0.01):
                if any(abs(v * k - r) <= 0.03 * r for r in rs):
                    hit = (pre.strip()[-6:] + " " + m.group(0), k); break
            if hit:
                break
        if hit:
            bad.append({"tag": p["tag"], "amt": hit[0], "scale": hit[1], "text": p["text"][:80]})
        else:
            keep.append(p)
    js["points"] = keep
    js["_unit_dropped"] = bad
    return bad


def _validate(js):
    pts = js.get("points") if isinstance(js, dict) else None
    if not isinstance(pts, list):
        raise ValueError("points 없음")
    out = []
    for p in pts[:7]:
        if not isinstance(p, dict) or not p.get("text"):
            continue
        tag = p.get("tag") if p.get("tag") in TAGS else "기타"
        sev = p.get("severity") if p.get("severity") in SEV else "gray"
        out.append({"tag": tag, "severity": sev, "text": str(p["text"]).strip(), "basis": str(p.get("basis") or "").strip(),
                    "need_check": (str(p["need_check"]).strip() or None) if p.get("need_check") else None})
    return {"points": out, "basis_report": js.get("basis_report"), "skipped_reason": js.get("skipped_reason")}


def _inputs(con, c):
    """프롬프트 입력(환산된 주석·KPI·규칙 알림·공시)을 한 번에 — run과 verify가 같은 자료를 쓴다."""
    import build_site
    cc = c["corp_code"]
    d = build_site.company_detail(con, dict(c))
    try:
        import fin_notes as _fn
        _fn.fix_ltm(d["kpi"]); fnl = _fn.build(d, dict(c))
    except Exception:  # noqa
        fnl = []
    notes, nsec = _notes_text(d.get("notes_raw"))
    return {"notes": notes, "n_sec": nsec, "kpi": _kpi_digest(con, cc), "fin_notes": _fin_notes_text(fnl), "events": _events_text(con, cc)}


_SRC_NUM = re.compile(r"(?:(\d+)\s*조\s*)?(\d[\d,]*(?:\.\d+)?)\s*억")


def _nums_in(text):
    out = set()
    for m in _SRC_NUM.finditer(text):
        try:
            out.add(round(float(m.group(2).replace(",", "")) + (float(m.group(1)) * 1e4 if m.group(1) else 0), 1))
        except ValueError:
            pass
    return out


def _ground(js, inp):
    """③ 포인트에 적힌 모든 '…억' 금액이 입력 자료(환산 주석·KPI·규칙 알림·공시)에 실제로 있는지. 없는 금액은 p['unverified']에 남겨 화면에서 주황 표시(합산·차감처럼 정당한 계산값도 섞이므로 제외하지는 않음).
    2026-12-09: 신뢰성 구조 — 'AI는 문장만, 사실 확인은 코드'."""
    src = _nums_in(inp["notes"] + "\n" + inp["kpi"] + "\n" + inp["fin_notes"] + "\n" + inp["events"])
    tot = unv = 0
    for p in js["points"]:
        bad = []
        for m in _SRC_NUM.finditer(p["text"]):
            v = round(float(m.group(2).replace(",", "")) + (float(m.group(1)) * 1e4 if m.group(1) else 0), 1)
            if v < 1:
                continue
            tot += 1
            ok = any(abs(v - r) <= max(0.6, 0.006 * r) for r in src)      # 반올림(0.5억)·0.6% 허용
            if not ok:
                bad.append(m.group(0).strip()); unv += 1
        p["unverified"] = bad or None
    js["_amt_total"], js["_amt_unverified"] = tot, unv
    return unv


_DATE = re.compile(r"(20\d{2})[.\-년]\s*(\d{1,2})[.\-월]\s*(\d{1,2})?")


def _maturity_rule(con, cc, js):
    """④ 만기 태그 포인트에 적힌 날짜가 오늘 이전이면 그 날짜 -45일~오늘 사이 사채·차입 관련 수시공시를 찾아 p['auto']에 붙인다(AI가 알 수 없는 보고서 이후 사실을 코드가 보강)."""
    today = datetime.date.today()
    for p in js["points"]:
        if p.get("tag") not in ("만기", "유동성"):
            continue
        dts = []
        for m in _DATE.finditer(p["text"]):                 # need_check의 '보고서 기준일(2026.09.30) 이후…' 같은 날짜는 만기가 아님 → 본문만
            try:
                dts.append(datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)))
            except ValueError:
                pass
        base = re.search(r"\((\d{4})\.(\d{2})\)", js.get("basis_report") or "")   # 기준 보고서 '(2026.09)' → 그 분기말·전기말(연말)은 만기로 보지 않음
        bad = set()
        if base:
            y, mo = int(base.group(1)), int(base.group(2))
            bad = {datetime.date(y, mo, [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]), datetime.date(y - 1, 12, 31)}
        def _is_qend(d):                               # 분기말·연말 날짜는 거의 항상 '기준일'이지 만기가 아님
            return d.month in (3, 6, 9, 12) and d.day >= 28
        past = [d for d in dts if today - datetime.timedelta(days=400) <= d <= today and d not in bad and not _is_qend(d)]
        if not past:
            p["auto"] = None
            continue
        d0 = (min(past) - datetime.timedelta(days=45)).strftime("%Y%m%d")
        rows = con.execute("""SELECT rcept_dt, report_nm FROM disclosure_event WHERE corp_code=? AND rcept_dt>=? AND
                              (report_nm LIKE '%사채%' OR report_nm LIKE '%상환%' OR report_nm LIKE '%차입%' OR report_nm LIKE '%기업어음%' OR report_nm LIKE '%자금%')
                              AND report_nm NOT LIKE '%유상증자%' AND report_nm NOT LIKE '%주식관련사채%' AND report_nm NOT LIKE '%전환청구%' AND report_nm NOT LIKE '%신주인수권행사%'
                              ORDER BY rcept_dt DESC LIMIT 4""", (cc, d0)).fetchall()   # 2026-12-09 삼성바이오: '유상증자또는주식관련사채등의발행결과'가 사채 상환 공시로 잡힘 → 증자·전환 관련 제외
        if rows:
            p["auto"] = "만기 경과(" + min(past).strftime("%Y-%m-%d") + ") 이후 관련 공시: " + " · ".join(f"{r['rcept_dt'][:4]}-{r['rcept_dt'][4:6]}-{r['rcept_dt'][6:8]} {r['report_nm']}" for r in rows)
        else:
            p["auto"] = "만기 경과(" + min(past).strftime("%Y-%m-%d") + ") — 수시공시 목록에 사채·차입 관련 공시 없음(DART 원문 확인 필요)"


def verify(con=None, corp_codes=None):
    """저장된 심사 포인트에 ③·④를 사후 적용(AI 호출 없음). run.py: review_points --type 검증"""
    con = con or connect()
    _ensure(con)
    rows = con.execute("SELECT corp_code, json FROM review_points").fetchall()
    n = unv = tot = auto = 0
    for r in rows:
        cc = r["corp_code"]
        if corp_codes and cc not in corp_codes:
            continue
        c = con.execute("SELECT * FROM company WHERE corp_code=?", (cc,)).fetchone()
        if not c:
            continue
        js = json.loads(r["json"])
        inp = _inputs(con, dict(c))
        unv += _ground(js, inp); tot += js["_amt_total"]
        _maturity_rule(con, cc, js)
        auto += sum(1 for p in js["points"] if p.get("auto"))
        con.execute("UPDATE review_points SET json=? WHERE corp_code=?", (json.dumps(js, ensure_ascii=False), cc))
        n += 1
        if n % 100 == 0:
            con.commit(); print(f"[review_points.verify] {n}사 …", flush=True)
    con.commit()
    print(f"[review_points.verify] {n}사 · 금액 {tot}건 중 자료에서 못 찾음 {unv}건({(unv / tot * 100) if tot else 0:.1f}%) · 만기 경과 자동 대조 {auto}건", flush=True)
    return n


def _ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS review_points (corp_code TEXT PRIMARY KEY, rcept_no TEXT, json TEXT, model TEXT, n_sec INTEGER, tin INTEGER, tout INTEGER, at TEXT)""")
    con.commit()


def run(corp_codes=None, limit=None, model="haiku55", workers=4, force=False, budget=None, con=None, rated=False, markets=None):
    import anthropic
    import summarize
    import build_site
    mid = summarize.MODELS.get(model, model)
    budget = float(budget) if budget is not None else min(summarize.DEFAULT_BUDGET, 5.0)
    client = anthropic.Anthropic()
    con = con or connect()
    _ensure(con)
    have = {r[0]: (r[1], '"_amt_total"' in (r[2] or "")) for r in con.execute("SELECT corp_code, rcept_no, json FROM review_points")}   # (보고서, 신뢰성 구조(③④) 적용 여부)
    q = "SELECT c.corp_code, c.corp_name, c.market, n.rcept_no, n.report_nm FROM company c JOIN notes_latest n USING(corp_code) ORDER BY CASE c.market WHEN 'KOSPI' THEN 0 WHEN 'KOSDAQ' THEN 1 WHEN 'KONEX' THEN 2 ELSE 3 END, c.corp_name"   # --limit 분할 실행 시 상장사부터
    rows = con.execute(q).fetchall()
    rat = summarize._latest_ratings(con, include_cp=True) if rated else None   # --type 등급: 신용등급 보유사만(2026-12-09 1차 확대 대상 ≈831사)
    todo = []
    for r in rows:
        cc = r["corp_code"]
        if corp_codes and cc not in corp_codes:
            continue
        if rat is not None and cc not in rat:
            continue
        if markets and (r["market"] or "") not in markets:
            continue                                   # --market KOSPI KOSDAQ: 상장사만(비등급 확대 1차, 2026-12-09)
        if not force and have.get(cc) == (r["rcept_no"], True):
            continue                                   # 같은 보고서로 이미 생성(구 스키마 행은 다시 생성)
        todo.append(dict(r))
    if limit:
        todo = todo[:limit]
    print(f"[review_points] 대상 {len(todo)}사 · 모델 {mid} · 병렬 {workers} · 비용 상한 ${budget:.2f}", flush=True)
    summarize.USAGE["tin"] = summarize.USAGE["tout"] = 0
    lock = threading.Lock()
    _loc = threading.local()

    def con_local():
        if not hasattr(_loc, "con"):
            _loc.con = connect()
        return _loc.con

    stat = {"done": 0, "fail": 0, "skip": 0, "flag": 0}

    def work(r):
        try:
            return _work(r)
        except summarize.Halted:
            raise
        except Exception as e:  # noqa
            raise RuntimeError(f"{r['corp_name']}({r['corp_code']}) {type(e).__name__}: {e}") from e

    def _work(r):
        cc, nm = r["corp_code"], r["corp_name"]
        cl = con_local()
        c = cl.execute("SELECT * FROM company WHERE corp_code=?", (cc,)).fetchone()
        inp = _inputs(cl, dict(c))
        if inp["n_sec"] == 0:
            return cc, nm, None, "주석 없음", 0, 0
        nsec = inp["n_sec"]
        prompt = PROMPT.replace("{name}", nm).replace("{market}", r["market"] or "").replace("{report_nm}", r["report_nm"] or "").replace("{fin_rule}", FIN_RULE if _is_fin(dict(c)) else "") \
                       .replace("{kpi}", inp["kpi"]).replace("{fin_notes}", inp["fin_notes"]).replace("{events}", inp["events"]).replace("{notes}", inp["notes"])
        js = _validate(summarize._call(client, mid, prompt))
        src_nums = _nums_in(inp["notes"] + "\n" + inp["kpi"] + "\n" + inp["fin_notes"] + "\n" + inp["events"])
        dropped = _unit_guard(js, _kpi_refs(cl, cc), src_nums)
        log = []
        try:
            log = summarize._unit_log(cl, cc, js, kind="biz")
        except Exception:  # noqa
            pass
        js["_unit_flags"] = len(log)
        js["_model"] = mid; js["_at"] = datetime.datetime.now().isoformat(timespec="seconds"); js["_n_sec"] = nsec
        _ground(js, inp)                               # ③ 전수 수치 대조
        _maturity_rule(cl, cc, js)                     # ④ 만기 경과분 공시 대조
        return cc, nm, js, None, nsec, log

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in [ex.submit(work, r) for r in todo]:
            try:
                cc, nm, js, why, nsec, log = fut.result()
            except summarize.Halted as e:
                print(f"[review_points] 중단: {e}", flush=True); break
            except Exception as e:  # noqa
                stat["fail"] += 1; print(f"[review_points] 실패 {type(e).__name__}: {str(e)[:160]}", flush=True)
                summarize._check_breaker(mid, stat["done"] + stat["fail"], stat["fail"], budget); continue
            if js is None:
                stat["skip"] += 1; print(f"[review_points] 건너뜀 {nm}({cc}) {why}", flush=True); continue
            stat["done"] += 1; stat["flag"] += len(log)
            with lock:
                con.execute("INSERT OR REPLACE INTO review_points (corp_code, rcept_no, json, model, n_sec, tin, tout, at) VALUES (?,?,?,?,?,?,?,?)",
                            (cc, next(r["rcept_no"] for r in todo if r["corp_code"] == cc), json.dumps(js, ensure_ascii=False), mid, nsec, None, None, js["_at"]))
                con.commit()
            print(f"[review_points] {nm}({cc}) 주석 {nsec}절 → 포인트 {len(js['points'])}건" + (f" · 생략: {js['skipped_reason']}" if js.get("skipped_reason") else "")
                  + (f" · 단위 의심 {len(log)}건" if log else "") + (f" · 단위 오류로 제외 {len(js.get('_unit_dropped') or [])}건" if js.get("_unit_dropped") else ""), flush=True)
            for e in js.get("_unit_dropped") or []:
                print(f"    [drop/{e['tag']}] {e['amt']} (KPI의 ×{e['scale']:g}) — {e['text']}", flush=True)
            for p in js["points"]:
                print(f"    [{p['severity']}/{p['tag']}] {p['text']} 〔{p['basis']}〕" + (f" ⚠ {p['need_check']}" if p.get("need_check") else ""), flush=True)
            for e in log:
                print(f"    [unit] '{e.get('from')}' ctx …{e.get('ctx')} kw={e.get('kw')} ref={e.get('ref')}", flush=True)
            summarize._check_breaker(mid, stat["done"] + stat["fail"], stat["fail"], budget)
    print(f"[review_points] 완료 {stat['done']}/{len(todo)} · 실패 {stat['fail']} · 건너뜀 {stat['skip']} · 단위 의심 {stat['flag']} · {summarize._usage_line(mid)}", flush=True)
    return stat
