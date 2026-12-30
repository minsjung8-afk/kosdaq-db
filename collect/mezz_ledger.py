"""메자닌 원장(상환·취득·전환·매도) — 2026-12-30 사용자 '상환이력 잘못됐으면 수정, 로직 재구성'

배경(공시 원문 대조로 확인한 원인)
 ① 「자기○○사채 만기전취득 결정」「자기○○사채 매도 결정」을 아예 읽지 않았다(한세엠케이 6회 100억, 2026-10-15 취득이 잔액에 남음).
 ② 코스닥 「…발행후 만기전 사채 취득」은 '취득후 사채의 권면(전자등록)총액'인데 '…잔액'만 찾아 취득 후 잔액이 비었다.
 ③ 「전환청구권 행사」는 표(일별 내역·신고일 현재 미전환사채 잔액)인데 문장으로 읽어 금액이 비거나 연도(2026)를 금액으로 읽었다. 한 공시에 여러 회차가 있어도 한 줄만 저장했다.
 ④ 정정 공시와 원공시를 둘 다 빼고, 철회된 취득도 뺐다. ⑤ 보고서 '접수일' 뒤 공시만 봐서 기준일(분기말)~접수일 사이가 비었다. ⑥ 회차만 맞추고 CB·BW·EB 종류는 보지 않았다.

구조
 mezz_ledger 표: 공시 1건 × 회차(·일자) = 1행. 결정/실제, 효력일(지급예정일·취득일·청구일), 권면금액, 취득 후·미전환 잔액, 정정 대상일, 철회 여부.
 reconcile(): 정기보고서 잔액(기준일)에서 출발해 그 뒤 공시를 날짜순으로 반영. '잔액'을 직접 적은 공시가 있으면 그 값으로 맞추고(중복 차감이 생기지 않음), 금액만 있으면 뺀다.
 효력일이 아직이면 '예정'으로만 표시하고, 근거가 부족하면 0으로 만들지 않고 '확인 필요'(chk)로 남긴다.
호출량: 공시 1건당 원문 1콜. 과거분은 disclosure_event(이미 수집된 목록)와 거래소공시 목록으로 찾는다 — backfill() 참고.
"""
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import dart_get, log, now, to_num  # noqa: E402
from business import _strip, fetch_document_xml  # noqa: E402

LEDGER_VER = 1
DDL = """CREATE TABLE IF NOT EXISTS mezz_ledger (
    corp_code TEXT, rcept_no TEXT, seq INTEGER, rcept_dt TEXT, doc TEXT,      -- doc: 취득결정 / 취득 / 매도결정 / 행사
    act TEXT, bond TEXT, round TEXT, isu_dd TEXT, mtd TEXT, face REAL,        -- act: 취득 / 매도 / 전환 / 교환 / 행사 / 잔액, bond: CB / BW / EB
    amount REAL, remaining REAL, eff_dt TEXT, ccy TEXT, reason TEXT, plan TEXT,
    corr INTEGER, orig_dt TEXT, void INTEGER, ok INTEGER, ver INTEGER, report_nm TEXT, fetched_at TEXT,
    PRIMARY KEY (rcept_no, seq))"""
COLS = ("corp_code", "rcept_no", "seq", "rcept_dt", "doc", "act", "bond", "round", "isu_dd", "mtd", "face", "amount", "remaining", "eff_dt",
        "ccy", "reason", "plan", "corr", "orig_dt", "void", "ok", "ver", "report_nm", "fetched_at")

_D = re.compile(r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
_CELL = re.compile(r"<T[DHEU]\b[^>]*>(.*?)</T[DHEU]>", re.S | re.I)
_TR = re.compile(r"<TR\b[^>]*>(.*?)</TR>", re.S | re.I)


# ---------- 공시 제목 → 문서 종류 ----------
def classify(report_nm):
    """취득결정 / 취득 / 매도결정 / 행사 / 매도철회 / None. 자회사 공시, 전환주식(종류주식), 가격 조정, 콜옵션 제3자 지정·행사는 잔액이 변하지 않아 제외."""
    n = re.sub(r"\s", "", report_nm or "")
    if re.search(r"자회사의주요|종속회사의주요", n) or re.match(r"\[첨부(추가|정정)\]", n):
        return None
    if re.search(r"자기(전환|교환|신주인수권부)사채만기전취득결정", n):
        return "취득결정"
    if re.search(r"사채\S*발행후만기전사채취득", n):
        return "취득"
    if "매도결정" in n and "사채" in n:
        return "매도철회" if "철회" in n else "매도결정"
    if "조정" in n or re.search(r"전환(주식|우선주|상환)", n) or "매수선택권" in n:
        return None
    if re.search(r"(전환청구권|신주인수권|교환청구권)행사", n):
        return "행사"
    return None


def bond_of(text):
    t = re.sub(r"\s", "", text or "")
    if "신주인수권" in t:
        return "BW"
    if "교환사채" in t or "교환청구" in t:
        return "EB"
    if "전환사채" in t or "전환청구" in t:
        return "CB"
    return None


def _dates(s):
    out = []
    for m in _D.finditer(s or ""):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            out.append(f"{y}-{mo:02d}-{d:02d}")
    return out


def _num(c):
    c = re.sub(r"[,\s원₩\\]", "", c or "")
    return to_num(c) if re.fullmatch(r"-?\d+(\.\d+)?", c) else None


def _rows(xml):
    """문서의 모든 표 행 → [[칸 글자]] (빈칸 유지). 칸 안 줄바꿈은 공백으로."""
    return [[re.sub(r"\s+", " ", _strip(c)).strip() for c in _CELL.findall(tr)] for tr in _TR.findall(xml or "")]


def _n(s):
    return re.sub(r"\s", "", s or "")


def _find(rows, pat):
    """라벨이 pat에 맞는 첫 행의 (라벨 뒤 칸들)"""
    for r in rows:
        for i, c in enumerate(r):
            if re.search(pat, _n(c)) and len(_n(c)) < 60:
                return [x for x in r[i + 1:] if x != ""]
    return None


def _amt(v):
    """(금액, '-'였는지)"""
    for c in v or []:
        x = _num(c)
        if x is not None:
            return x, False
    return None, bool(v) and _n(v[0]) in ("-", "–", "—", "0")


def _ccy(rows):
    for r in rows:
        for c in r:
            m = re.match(r"\s*([A-Z]{3})\s*:", c or "")
            if m and m.group(1) != "KRW":
                return m.group(1)
    return None


def _round(s):
    m = re.search(r"제\s*(\d{1,3}(?:\s*-\s*\d{1,2})?)\s*(?:회|차)", s or "") or re.fullmatch(r"\s*제?\s*(\d{1,3}(?:-\d{1,2})?)\s*(?:회차?|차)?\s*", s or "")
    return re.sub(r"\s", "", m.group(1)).lstrip("0") or None if m else None


# ---------- 정정 머리 ----------
def _correction(rows, report_nm):
    """(정정 여부, 원공시 제출일, 철회 문구 여부, 전체 항목 철회 여부).
    거래소 양식: '3. 정정사유 | 철회' 행. 주요사항보고서 양식: '항목 | 정정사유 | 정정전 | 정정후' 열(시선AI 20260917000368 '전체 항목 | … 취소에 따른 철회 | - | -')."""
    n = _n(report_nm)
    corr = bool(re.search(r"\[(기재)?정정\]|정정신고", n))
    od, rs, whole, col = None, [], False, None
    for r in rows:
        ks = [_n(c) for c in r]
        k = ks[0] if ks else ""
        if od is None and re.search(r"정정(관련|대상)공시서류의?(최초)?제출일", k):
            ds = _dates(" ".join(r[1:]) or r[0]); od = ds[0] if ds else None; corr = True
        elif "정정사유" in ks and "정정전" in ks:
            col = ks.index("정정사유"); corr = True
        elif re.search(r"정정사유$", k):
            rs.append(" ".join(r[1:])); corr = True
        elif col is not None:
            if len(r) >= 4 and len(r) > col and r[col]:
                rs.append(r[col])
                if re.search(r"철회|취소|해지|해제", r[col]) and (re.match(r"전체", k) or all(x in ("-", "") for x in ks[col + 1:])):
                    whole = True
            else:
                col = None
    txt = " ".join(rs)
    return corr, od, "철회" in n or bool(re.search(r"철회|취소|해지|해제", txt)), "철회" in n or whole or _n(txt) in ("철회", "취소", "공시철회", "계약해지", "계약해제", "해지")


# ---------- 문서별 파서 ----------
def _blocks(rows, is_head):
    """머리 행마다 잘라 [[행…]]"""
    ix = [i for i, r in enumerate(rows) if is_head(r)]
    return [rows[a:b] for a, b in zip(ix, ix[1:] + [len(rows)])]


def _parse_decision(rows, doc, report_nm):
    """자기○○사채 만기전취득 결정 / 매도 결정 — 회차별 '1. 사채의 종류 | 회차 | 6 | 종류 | …' 로 시작"""
    out = []
    for b in _blocks(rows, lambda r: len(r) >= 3 and re.search(r"사채의종류$", _n(r[0])) and _n(r[1]) == "회차"):
        rnd, knd = _round(b[0][2]), " ".join(b[0][3:])
        buy = doc == "취득결정"
        amt, _ = _amt(_find(b, r"취득대상사채의권면" if buy else r"매도대상사채의권면"))
        face, _ = _amt(_find(b, r"^\d*\.?사채의권면\S*총액"))
        rem = dash = None
        if buy:
            rem, dash = _amt(_find(b, r"취득후사채의권면\S*(잔액|총액)"))
        else:                                              # 매수자 표의 '매수한 사채의 권면' 합 = 실제로 파는 금액(보유분 중 일부만 파는 경우: 파인테크닉스 46.25억 중 40억)
            hi = next((i for i, r in enumerate(b) if any(re.search(r"매수한사채의권면", _n(c)) for c in r)), None)
            if hi is not None:
                col = next(i for i, c in enumerate(b[hi]) if re.search(r"매수한사채의권면", _n(c)))
                vals = []
                for r in b[hi + 1:]:
                    if len(r) != len(b[hi]) or re.search(r"합\s*계|^계$", r[0]):
                        continue
                    if _num(r[col]):
                        vals.append(_num(r[col]))
                if vals and amt and 0 < sum(vals) <= amt * 1.001:
                    amt = sum(vals)
        eff = _dates(" ".join(_find(b, r"지급\(?예정\)?일" if buy else r"(매도대금)?수령\(?예정\)?일") or []))
        dec = _dates(" ".join(_find(b, r"(취득|매도)결정일") or []))
        isu = _dates(" ".join(_find(b, r"사채발행일자?") or [])); mt = _dates(" ".join(_find(b, r"사채만기일") or []))
        if dash and rem is None:                           # '-' = 전량 취득이면 0, 일부 취득이면 미기재
            rem = 0.0 if amt and face and abs(amt - face) <= 1 else None
        out.append({"act": "취득" if buy else "매도", "bond": bond_of(knd) or bond_of(report_nm), "round": rnd, "isu_dd": isu[0] if isu else None,
                    "mtd": mt[0] if mt else None, "face": face, "amount": amt, "remaining": rem, "eff_dt": max(eff) if eff else (dec[0] if dec else None),
                    "reason": (" ".join(_find(b, r"만기전취득사유|매도목적") or []))[:120] or None, "plan": (" ".join(_find(b, r"향후처리(계획|방법)") or []))[:80] or None,
                    "noeff": not eff})
    seen = {}
    for r in out:                                          # 정정 공시에 정정 전 표가 통째로 들어 있으면 뒤(정정 후)를 쓴다
        seen[(r["bond"], r["round"], r["isu_dd"])] = r
    return list(seen.values())


def _parse_acquired(rows, report_nm):
    """거래소 「○○사채(해외○○사채포함) 발행후 만기전 사채 취득」 — '전환사채(해외전환사채) | 3 | 회차' 표 + 본표"""
    out = []
    head = lambda r: len(r) >= 2 and re.search(r"(전환|교환|신주인수권부)사채\(해외", _n(r[0])) and any("회차" in _n(c) for c in r[1:])
    bl = _blocks(rows, head) or _blocks(rows, lambda r: r and re.search(r"만기전취득사채에관한사항", _n(r[0])))
    for b in bl:
        rnd = next((_round(c) for c in b[0][1:] if _round(c)), None) if head(b[0]) else None
        rnd = rnd or _round(" ".join(_find(b, r"^사채의종류$") or [])) or _round(report_nm)
        amt, _ = _amt(_find(b, r"취득한사채의권면"))
        rem, dash = _amt(_find(b, r"취득후사채의권면"))
        eff = _dates(" ".join(_find(b, r"취득일자?$") or [])); isu = _dates(" ".join(_find(b, r"^발행일자?$") or [])); mt = _dates(" ".join(_find(b, r"^만기일자?$") or []))
        why = " ".join(_find(b, r"만기전취득사유") or [])
        out.append({"act": "취득", "bond": bond_of(b[0][0]) or bond_of(report_nm), "round": rnd, "isu_dd": isu[0] if isu else None, "mtd": mt[0] if mt else None, "face": None,
                    "amount": amt, "remaining": rem, "dash": bool(dash and amt), "eff_dt": max(eff) if eff else None, "ccy": _ccy(b), "reason": why[:120] or None,
                    "plan": ("소각" if "소각" in why else "재매각 가능" if re.search(r"재매각|매도|보유", why) else None), "noeff": not eff})
    seen = {}
    for r in out:
        seen[(r["bond"], r["round"], r["isu_dd"])] = r
    return list(seen.values())


_HDR = re.compile(r"(청구일|행사일)")


def _parse_exercise(rows, report_nm):
    """전환청구권·신주인수권·교환청구권 행사 — 일별 내역(청구일·회차·명칭·금액·가격·주식수) + '신고일 현재 미전환사채 잔액' 표"""
    gubun = " ".join(_find(rows, r"^\d*\.?구분$") or [])
    if re.search(r"전환(주식|우선주)", _n(gubun)):
        return []
    n = _n(report_nm); multi = len(re.findall(r"전환청구권|신주인수권|교환청구권", n)) > 1
    bond = bond_of(gubun) if multi else bond_of(n)
    out, mode, last_dt = [], None, None
    for r in rows:
        ks = [_n(c) for c in r]
        j = "".join(ks)
        if _HDR.search(ks[0] if ks else "") and re.search(r"금액|주식수", j):
            mode = "day"; last_dt = None; continue
        if "회차" in j and "잔액" in j and re.search(r"미전환|미교환|미행사|잔액", j) and not _dates(j):
            mode = "bal"; continue
        if not mode or ks[:1] == ["회차"]:
            continue
        c = [x for x in r if x and not re.match(r"^[A-Z]{3}\s*:", x)]
        if not c:
            continue
        cc = _ccy([r])
        if mode == "day":
            ds = _dates(c[0])
            if ds and len(_n(c[0])) <= 24:
                last_dt = max(ds); c = c[1:]
            if not last_dt or not c:
                continue
            rnd = _round(c[0]) if len(_n(c[0])) <= 8 else None
            if rnd:
                c = c[1:]
            nm = next((x for x in c if re.search(r"사채|주식|증권", x)), "")
            if re.search(r"전환(주식|우선주)|상환전환", _n(nm)):
                continue
            nums = [v for v in (_num(x) for x in c if x != nm) if v is not None]
            if not nums:
                continue
            m = re.search(r"제\s*(\d{1,3}(?:-\d{1,2})?)\s*회", nm)           # 회차 칸이 틀린 공시가 있음(금호전기: 칸 52, 명칭 '제13회') → 명칭의 '제N회' 우선
            rnd = (m.group(1) if m else rnd)
            amt = nums[0]
            if len(nums) >= 3 and nums[1] and nums[2] and not (0.9 <= amt / (nums[1] * nums[2]) <= 1.1):
                amt = nums[1] * nums[2] if amt < 1e6 else amt                 # 금액 칸이 비어 가격이 앞으로 당겨진 행
            b = bond_of(nm) or bond
            out.append({"act": {"CB": "전환", "EB": "교환", "BW": "행사"}.get(b, "전환"), "bond": b, "round": rnd, "amount": amt, "remaining": None, "eff_dt": last_dt, "ccy": cc})
        else:
            rnd = _round(c[0]) if len(_n(c[0])) <= 24 else None
            vals = [(_num(x), _n(x) in ("-", "–")) for x in c[1:]]
            vals = [v for v in vals if v[0] is not None or v[1]]
            if not rnd or len(vals) < 2:
                if c and re.search(r"사채|발행|주식|합계", c[0]) and len(vals) < 2:
                    mode = None
                continue
            m = re.search(r"제\s*(\d{1,3}(?:-\d{1,2})?)\s*회", " ".join(c))
            out.append({"act": "잔액", "bond": bond, "round": (m.group(1) if m else rnd), "face": vals[0][0], "amount": None, "remaining": 0.0 if vals[1][1] else vals[1][0], "eff_dt": None, "ccy": cc})
    day = [r for r in out if r["act"] != "잔액"]; bal = [r for r in out if r["act"] == "잔액"]
    rs = {r["round"] for r in day}
    if len(bal) == 1 and len(rs) == 1 and bal[0]["round"] not in rs:          # 회차 칸 오기(위 금호전기) → 행사 내역의 회차로
        bal[0]["round"] = next(iter(rs))
    agg = {}
    for r in day:                                                            # 같은 날 같은 회차 여러 줄 합산
        k = (r["act"], r["bond"], r["round"], r["eff_dt"])
        if k in agg:
            agg[k]["amount"] += r["amount"]
        else:
            agg[k] = dict(r)
    for b in bal:
        if b["bond"] is None and day:
            b["bond"] = day[0]["bond"]
    return list(agg.values()) + bal


def parse(xml, report_nm, rcept_no="", doc=None):
    """공시 원문 → 원장 행 목록. 못 읽으면 []"""
    doc = doc or classify(report_nm)
    if not doc:
        return []
    rows = _rows(xml)
    corr, od, wd, void = _correction(rows, report_nm)
    rd = f"{rcept_no[:4]}-{rcept_no[4:6]}-{rcept_no[6:8]}" if len(rcept_no) >= 8 else None
    if doc == "매도철회":
        r_ = re.findall(r"(\d{1,3})", (re.search(r"제\s*([\d,\s제회차및]+)\s*회", report_nm or "") or re.match(r"()", "")).group(1) or "")
        recs = [{"act": "매도", "bond": bond_of(report_nm), "round": x} for x in (r_ or [None])]
        void = True; doc = "매도결정"
    elif doc in ("취득결정", "매도결정"):
        recs = _parse_decision(rows, doc, report_nm)
    elif doc == "취득":
        recs = _parse_acquired(rows, report_nm)
    else:
        recs = _parse_exercise(rows, report_nm)
    blank = [r for r in recs if doc in ("취득결정", "매도결정") and not r.get("round") and not r.get("amount") and not r.get("isu_dd")]
    if corr and blank:   # 정정 후 양식이 통째로 비어 있음 = 계약 해지로 결정 자체가 없어짐(파인테크닉스 20261021000227 '계약 해지', 더코디 20261110000431). 정정 전 금액을 읽지 않는다
        void = True
        recs = [r for r in recs if r not in blank]
    if corr and (void or wd and not any(r.get("amount") for r in recs)):   # 철회: 본문 금액이 '-'로 지워짐. 일부 철회(금액이 남은 정정)는 정정으로만 처리
        void = True
        recs = recs or [{"act": {"취득결정": "취득", "취득": "취득", "매도결정": "매도"}.get(doc, "전환"), "bond": bond_of(report_nm), "round": _round(report_nm)}]
    out = []
    for i, r in enumerate(recs):
        x = {k: None for k in COLS}
        x.update({k: v for k, v in r.items() if k in COLS})
        if r.get("dash") and x["remaining"] is None:       # '취득후 권면총액'이 '-' → 전량 취득인지 이 공시만으로는 모름: reconcile에서 금액으로 판정
            x["remaining"] = None; x["plan"] = ((x["plan"] or "") + "·취득후'-'").strip("·")
        if x["act"] == "잔액" or not x["eff_dt"]:
            x["eff_dt"] = rd
        x.update(seq=i, rcept_no=rcept_no, rcept_dt=rd, doc=doc, corr=int(corr), orig_dt=od, void=int(void), ok=1, ver=LEDGER_VER, report_nm=(report_nm or "").strip())
        out.append(x)
    return out


# ---------- 저장 ----------
def ensure(con):
    con.execute(DDL)
    con.execute("""CREATE TABLE IF NOT EXISTS mezz_event (corp_code TEXT, rcept_no TEXT PRIMARY KEY, rcept_dt TEXT, kind TEXT,
                   round INTEGER, amount REAL, shares REAL, price REAL, report_nm TEXT, fetched_at TEXT, remaining REAL)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_mezz_ledger_corp ON mezz_ledger(corp_code, rcept_dt)")


def miss(con, corp_code, rcept_no, report_nm):
    """원문을 못 받은 공시(한도·통신 오류) → ok=0 행으로 남겨 그 회사 잔액을 '확인 필요'로 보이게 하고 야간에 다시 읽음"""
    if have(con, rcept_no):
        return
    d = f"{rcept_no[:4]}-{rcept_no[4:6]}-{rcept_no[6:8]}"; r = {k: None for k in COLS}
    r.update(corp_code=corp_code, rcept_no=rcept_no, seq=0, rcept_dt=d, eff_dt=d, doc=classify(report_nm), bond=bond_of(report_nm), round=_round(report_nm), corr=0, void=0, ok=0, ver=LEDGER_VER,
             report_nm=(report_nm or "").strip(), fetched_at=now())
    con.execute(f"INSERT OR REPLACE INTO mezz_ledger ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})", tuple(r[k] for k in COLS))


def have(con, rcept_no):
    r = con.execute("SELECT MAX(ok), MAX(ver) FROM mezz_ledger WHERE rcept_no=?", (rcept_no,)).fetchone()
    return bool(r and r[0] == 1 and (r[1] or 0) >= LEDGER_VER)


def store(con, corp_code, rcept_no, report_nm, xml=None):
    """원문 1콜 → 원장 저장. 반환: 저장 행 수(0 = 읽었으나 해당 없음/파싱 실패 → ok=0 행으로 남겨 '확인 필요' 근거로 씀)"""
    recs = parse(xml if xml is not None else fetch_document_xml(rcept_no), report_nm, rcept_no)
    con.execute("DELETE FROM mezz_ledger WHERE rcept_no=?", (rcept_no,))
    if not recs:
        d = f"{rcept_no[:4]}-{rcept_no[4:6]}-{rcept_no[6:8]}"
        recs = [{**{k: None for k in COLS}, "seq": 0, "rcept_no": rcept_no, "rcept_dt": d, "eff_dt": d, "doc": classify(report_nm), "bond": bond_of(report_nm), "round": _round(report_nm),
                 "corr": 0, "void": 0, "ok": 0, "ver": LEDGER_VER, "report_nm": (report_nm or "").strip()}]
    for r in recs:
        r["corp_code"] = corp_code; r["fetched_at"] = now()
        con.execute(f"INSERT OR REPLACE INTO mezz_ledger ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})", tuple(r[k] for k in COLS))
    return sum(1 for r in recs if r["ok"])


# ---------- 잔액 계산(순수 함수 — smoke_test에서 검증) ----------
def _dd(a, b):
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except Exception:  # noqa
        return 999


def active(evs):
    """정정으로 대체됐거나 철회된 공시를 뺀 원장 행. 정정본은 '정정관련 공시서류제출일'(최초 제출일)이 같은 앞선 공시 1건을 대체."""
    docs = {}
    for e in evs:
        docs.setdefault(e["rcept_no"], []).append(e)
    dead = set()
    order = sorted(docs)
    sig = lambda rn: {(e.get("bond"), str(e.get("round") or "")) for e in docs[rn]}
    for i, rn in enumerate(order):
        h = docs[rn][0]
        if not (h.get("corr") or h.get("void")):
            continue
        prev = [p for p in order[:i] if p not in dead and docs[p][0].get("doc") == h.get("doc")
                and (sig(p) & sig(rn) or not {x for x in sig(rn) if x[1]} or not {x for x in sig(p) if x[1]})]
        od = h.get("orig_dt")
        for p in prev:                                     # '미정'으로 바꾼 중간 정정은 뒤 정정이 대체(최초 제출일을 하루 이틀 다르게 적는 경우: STX그린로지스 10/13 정정)
            if od and docs[p][0].get("corr") and docs[p][0].get("orig_dt") and _dd(docs[p][0]["orig_dt"], od) <= 4 and all(e.get("amount") is None for e in docs[p]):
                dead.add(p)
        if od:
            prev = [p for p in prev if _dd(docs[p][0].get("rcept_dt"), od) <= 4 and not docs[p][0].get("orig_dt") or docs[p][0].get("orig_dt") == od]   # 접수번호의 날짜는 접수일보다 앞설 수 있음(시선AI 0831… 접수 9/1)
        elif h.get("corr") and not h.get("void"):
            prev = [p for p in prev if any(a.get("eff_dt") == b.get("eff_dt") for a in docs[p] for b in docs[rn])] or prev[-1:]
        if prev:                                           # 같은 날 원공시가 여럿이면 효력일·금액이 같은 것 우선, 없으면 최신
            best = [p for p in prev if any(a.get("amount") == b.get("amount") and a.get("eff_dt") == b.get("eff_dt") for a in docs[p] for b in docs[rn])]
            chain = [p for p in prev if od and docs[p][0].get("orig_dt") == od]
            dead.update(chain or (best or prev)[-1:])
        if h.get("void"):
            dead.add(rn)
    return [e for e in evs if e["rcept_no"] not in dead]


def match(row, evs):
    """미상환 행(또는 발행결정)에 해당하는 원장 행: 종류가 같고 회차가 같을 것. 어느 한쪽에 회차가 없으면 발행일(±3일)로 맞춤(엘앤에프 해외 EB)."""
    rn = str(row.get("round") or "")
    out = []
    for e in evs:
        if e.get("bond") != row.get("kind") and e.get("bond"):
            continue
        er = str(e.get("round") or "")
        if rn and er:
            hit = rn == er and not (e.get("isu_dd") and row.get("isu_dd") and _dd(e["isu_dd"], row["isu_dd"]) > 45)
        else:
            hit = bool(e.get("isu_dd") and row.get("isu_dd") and _dd(e["isu_dd"], row["isu_dd"]) <= 3)
        if hit:
            out.append(e)
    return out


SMALL = 1e6      # 100만원 미만은 전환 단수 잔액·단위 오기 → 0으로 봄


def reconcile(row, evs, today):
    """row: {kind, round, isu_dd, exprd_dd, face, rem(보고서 잔액), base_dd(잔액 기준일)} → {cur, dt, tag, src, chk, note, plan}
    cur: 오늘 기준 잔액(모르면 None) · tag: 바뀐 이유 · src: 근거 접수번호 · chk: 사람이 확인해야 하는 이유(없으면 None) · note: 참고 · plan: 예정된 취득·매도"""
    base, bd, face = row.get("rem"), row.get("base_dd") or "", row.get("face") or 0
    out = {"cur": base, "dt": bd or None, "tag": None, "src": [], "chk": None, "note": None, "plan": [], "flow": {}}
    mine = match(row, evs)
    bad = [e for e in mine if not e.get("ok") and (e.get("rcept_dt") or "") > bd]
    bad += [e for e in evs if not e.get("ok") and not e.get("round") and not e.get("isu_dd") and e.get("bond") in (row.get("kind"), None) and (e.get("rcept_dt") or "") > bd]   # 못 읽어 회차를 모르는 공시 → 같은 종류 사채 모두 확인 필요
    act = active([e for e in mine if e.get("ok")])
    fx = [e for e in act if e.get("ccy") and (e.get("eff_dt") or "") > bd]
    act = [e for e in act if not e.get("ccy") and e.get("eff_dt")]
    dec = lambda e: e["doc"] in ("취득결정", "매도결정")
    if any((e.get("ver") == 0) and (e.get("rcept_dt") or "") > bd for e in mine if e.get("ok")):
        out["chk"] = "공시 원문을 다시 읽기 전(옛 방식으로 읽은 금액)"
    out["plan"] = [{"act": e["act"], "dt": e["eff_dt"], "amt": e.get("amount"), "rcept_no": e["rcept_no"]} for e in act if dec(e) and e["eff_dt"] > today]
    past = [e for e in act if e["eff_dt"] <= today]
    res = [e for e in past if e["doc"] == "취득"]

    def _dup(d):                                           # 결정 공시와 결과 공시(코스닥 '발행후 만기전 사채 취득')가 같은 건이면 결과만 남김
        near = [r for r in res if _dd(r["eff_dt"], d["eff_dt"]) <= 15 or ((d.get("rcept_dt") or "") <= r["eff_dt"] <= d["eff_dt"])]
        return bool(near) and (any(r.get("amount") == d.get("amount") for r in near) or bool(d.get("amount")) and abs(sum(r.get("amount") or 0 for r in near) - d["amount"]) <= 1)
    past = [e for e in past if not (e["doc"] == "취득결정" and _dup(e))]
    key = lambda e: (e["eff_dt"], e["rcept_no"], e.get("seq") or 0)
    done = sorted((e for e in past if e["eff_dt"] > bd), key=key)
    warr = [e for e in done if e["bond"] == "BW" and e["doc"] == "행사"]   # 신주인수권 행사: 현금 납입이면 사채 원금은 그대로 남는다(사채 대용납입 때만 줄어듦) → 잔액에서 빼지 않음
    done = [e for e in done if e not in warr]
    snap = [e for e in done if e.get("remaining") is not None]
    flows = [e for e in done if e["act"] != "잔액"]
    sign = lambda e: (1 if e["act"] == "매도" else -1) * (e.get("amount") or 0)
    if base is None:                                       # 보고서에 잔액이 없는 사채: 기준일 앞 공시에 적힌 잔액이 있으면 거기서부터 이어 계산
        ps = [e for e in sorted((e for e in past if e["eff_dt"] <= bd), key=key) if e.get("remaining") is not None]
        if ps:
            base = max(ps[-1]["remaining"] + sum(sign(e) for e in past if ps[-1]["eff_dt"] < e["eff_dt"] <= bd and e["act"] != "잔액" and e not in warr), 0.0)
            out["cur"], out["ref"] = base, ps[-1]["rcept_no"]
            out["note"] = f"{ps[-1]['eff_dt']} 공시 잔액에서 이어 계산(정기보고서에는 금액 없음)"
    raw, run, fixed = flows, base, []                      # 취득 공시의 금액 칸이 실제 줄어든 금액보다 큰 경우를 바로잡음: 보고서가 그 취득까지 이미 반영했거나(루닛 10/2), 금액 칸에 발행총액을 적은 경우(퀀텀레일 80억 → 실제 10억)
    for e in flows:
        a, r = e.get("amount"), e.get("remaining")
        gross = r is not None and a is not None and run is not None and face >= SMALL and a + r > face * 1.001 and run - r < SMALL   # '취득 후 잔액'에 되산 금액을 빼지 않고 적은 공시(아이엘 7회: 90억 중 45억을 사고 잔액 90억) → 금액을 믿음
        if e["doc"] in ("취득", "취득결정") and r is not None and a is not None and run is not None and not gross:
            if run >= r - SMALL and a > run - r + SMALL and (base or 0) >= SMALL:
                e = {**e, "amount": max(run - r, 0.0)}
            run = r
        elif run is not None:
            run = max(run + sign(e), 0.0)
        fixed.append(e)
    flows = fixed
    for e in flows:                                        # 기준일 뒤 변동을 성격별로: 취득·상환(현금 유출) / 전환·교환(자본 증가 또는 보유주식 인도) / 재매각(현금 유입)
        k = "sold" if e["act"] == "매도" else "conv" if e["act"] in ("전환", "교환", "행사") else "acq"
        out["flow"][k] = out["flow"].get(k, 0) + sign(e)
    cur, t, src = base, bd, []
    if snap:                                               # 잔액을 직접 적은 가장 최근 공시로 맞춤 → 앞선 공시를 빼지 않으므로 이중 차감이 없음
        s = snap[-1]
        cur, t = s["remaining"], s["eff_dt"]
        src.append(s["rcept_no"])
        late = [e for e in flows if e["eff_dt"] > t]
    else:
        late = flows
    for e in late:
        src.append(e["rcept_no"]); t = max(t, e["eff_dt"])
        if e.get("amount") is None:
            out["chk"] = f"{e['act']} 공시 금액 미확인"
        elif cur is not None:
            cur += sign(e)
    if cur is not None and cur < 0:
        if cur < -max(SMALL, face * 0.001):
            out["chk"] = out["chk"] or "공시 금액 합이 보고서 잔액보다 큼"
        cur = 0.0
    sold = any(e["act"] == "매도" for e in flows)
    if snap and base is not None and cur is not None:      # 잔액 공시로 맞췄는데 그 사이 취득·전환 금액으로 다 설명되지 않는 차이 → 화면에 밝힘(씨큐브 3회: 보고서가 회사 보유분까지 적음)
        gap = base - cur + sum(sign(e) for e in flows)
        if flows and gap > max(SMALL * 10, base * 0.01) and all(e.get("amount") is not None for e in flows):
            out["note"] = f"보고서와의 차이 중 {gap / 1e8:,.1f}억은 이 공시들로 설명되지 않음(기준일 전 취득·전환이 보고서에 빠졌을 가능성)"
    keep = False
    if snap and base is not None and cur > base + max(SMALL, base * 0.001) and not sold:
        if base < SMALL or snap[-1]["remaining"] > (face or 9e99) * 1.001:   # 보고서 표에는 잔액이 없다고 적혔는데(또는 표의 단위가 틀렸는데) 뒤 공시에 잔액이 남아 있음 → 공시 잔액을 씀(한국화장품제조 15회 EB 441.6억, 삼보산업 4회 45억, 빅텐츠 3회 23억)
            out["chk"] = out["chk"] or f"정기보고서 표에는 {base / 1e8:,.1f}억으로 읽혔으나 공시에는 {cur / 1e8:,.1f}억이 남아 있음 — 공시 잔액 사용"
            keep = True
        else:                                              # 보고서가 더 늦은 날 기준이거나 자기 보유분을 뺀 경우
            out["chk"] = out["chk"] or f"공시 잔액 {cur / 1e8:,.1f}억이 보고서 잔액보다 큼 — 보고서 잔액을 씀(공시 쪽에 회사가 되사서 보유한 사채가 들어 있을 수 있음)"
            out["ref"] = snap[-1]["rcept_no"]
            cur = base; src = [x for x in src if x != snap[-1]["rcept_no"]]
    if not src and base:                                   # 기준일 앞 취득 공시의 '취득 후 잔액'이 보고서 잔액보다 작음 → 보고서가 회사 보유분까지 넣었을 수 있음(더코디 9회, 씨큐브 3회)
        pre = [e for e in sorted(past, key=key) if e["eff_dt"] <= bd]
        ps = [e for e in pre if e.get("remaining") is not None]
        if ps:
            r0 = ps[-1]["remaining"] + sum(sign(e) for e in pre if e["eff_dt"] > ps[-1]["eff_dt"] and e["act"] != "잔액")
            if r0 < base - max(SMALL, base * 0.01):
                out["chk"] = f"{ps[-1]['eff_dt']} 공시 잔액 {max(r0, 0) / 1e8:,.1f}억과 다름 — 보고서 잔액에 회사가 되사서 보유한 사채가 들어 있을 수 있음"
                out["ref"] = ps[-1]["rcept_no"]
    if snap and all(e.get("amount") is not None for e in flows):
        s1 = snap[-1]
        p0 = next((e for e in reversed(snap[:-1]) if e["doc"] in ("취득", "취득결정")), None) if base is None or keep else None
        if s1["doc"] == "행사" and cur is not None and cur >= s1["remaining"] - SMALL:   # 전환 공시의 '미전환 잔액'에는 회사가 되사서 보유한 사채가 들어갈 수 있음 → 보고서 잔액에서 이어 계산한 값과 비교(시선AI 4회 0억·삼현 1회 217억·빛과전자 14회 0억)
            r1 = max(base + sum(sign(e) for e in flows), 0.0) if base is not None and not keep else max(p0["remaining"] + sum(sign(e) for e in flows if e["eff_dt"] > p0["eff_dt"]), 0.0) if p0 else cur
            if cur - r1 > max(SMALL * 10, face * 0.005) and any(e["act"] == "취득" for e in flows):
                out["chk"] = out["chk"] or f"취득·매도까지 이어 계산하면 {r1 / 1e8:,.1f}억 — 전환 공시 잔액에 회사가 되사서 보유한 사채가 들어 있을 수 있음"
        elif s1["doc"] in ("취득", "취득결정") and base is not None and not keep:
            a0 = next((e.get("amount") or 0 for e in raw if e["rcept_no"] == s1["rcept_no"] and e.get("seq") == s1.get("seq")), 0)
            if face >= SMALL and s1["remaining"] + a0 > face * 1.001 and base - s1["remaining"] < SMALL:   # 전부 되산다면서 '취득 후 잔액'도 전액(휴림에이텍 16회: 100억 취득, 잔액 100억)
                out["chk"] = out["chk"] or f"{a0 / 1e8:,.1f}억을 되샀다는 공시인데 취득 후 잔액도 {s1['remaining'] / 1e8:,.1f}억으로 적혀 있음"
                out["flow"] = {}
            elif s1["remaining"] < SMALL and cur < SMALL and base - sum(-sign(e) for e in flows) > base * 0.5:   # 잔액 0이라는데 되산 금액은 일부뿐(하이퍼코퍼레이션 16회: 98억 중 3억)
                out["chk"] = out["chk"] or f"공시에는 취득 후 잔액 0인데 확인되는 감소는 {sum(-sign(e) for e in flows) / 1e8:,.1f}억뿐(보고서 잔액 {base / 1e8:,.1f}억)"
    sells = [e for e in mine if e["act"] == "매도" and e.get("ok")]   # 회사가 되판다고 한 사채 = 지금 회사가 들고 있는 사채. 그 금액과 잔액을 더해 발행총액을 넘으면 보고서 잔액에 회사 보유분이 섞인 것(더코디 9회: 35억 전부 회사 보유, 매도는 철회)
    if cur is not None and cur >= SMALL and face >= SMALL and sells and not out["chk"]:
        hold = sum(p["amt"] or 0 for p in out["plan"] if p["act"] == "매도") or (0 if any(e["act"] == "매도" for e in past) else max((e.get("amount") or 0 for e in sells), default=0))
        if hold and hold + cur > face * 1.001:
            out["chk"] = f"회사가 되사서 보유 중인 {hold / 1e8:,.1f}억(매도 공시 기준)이 이 잔액에 들어 있을 수 있음"
            out["ref"] = max((e["rcept_no"] for e in sells if e.get("amount")), default=None)
    if warr and (cur is None or cur >= SMALL):
        wa = sum(e.get("amount") or 0 for e in warr if e["act"] != "잔액")
        out["chk"] = out["chk"] or f"신주인수권 {wa / 1e8:,.1f}억 행사, 사채로 대신 납입했는지에 따라 잔액이 줄 수 있음"
        out["ref"] = out.get("ref") or warr[-1]["rcept_no"]
    if cur is not None and not keep and face >= SMALL and (base or 0) <= face * 1.001 < cur:      # 발행총액 칸이 틀린 보고서(엘앤에프 7회: 7원)는 비교하지 않음
        out["chk"] = out["chk"] or "공시를 더한 잔액이 발행총액보다 큼"; cur = float(face)
    if bad:
        out["chk"] = out["chk"] or "읽지 못한 공시 있음"; src += [e["rcept_no"] for e in bad]
    if fx:
        out["chk"] = out["chk"] or f"외화({fx[-1]['ccy']}) 공시 — 원화 잔액 미환산"; src += [e["rcept_no"] for e in fx]
    out["cur"], out["src"], out["keep"] = cur, list(dict.fromkeys(src)), keep
    if src and flows:
        out["dt"] = t
        acts = list(dict.fromkeys(e["act"] for e in flows))
        last = flows[-1]
        zero = cur is not None and cur < SMALL
        out["tag"] = ("전량 " if zero else "일부 " if acts != ["매도"] else "") + "·".join("재매각" if a == "매도" else a for a in acts)
        if dec(last):
            out["tag"] += "(결정 공시 기준)"
        pl = next((e.get("plan") for e in reversed(flows) if e["act"] == "취득" and e.get("plan")), None)
        if pl and "소각" not in pl and re.search(r"재매각|매도|보유", pl):
            out["note"] = out["note"] or "취득분 재매각 가능"
    elif snap and cur == snap[-1]["remaining"]:
        out["dt"] = t; out["tag"] = "잔액 공시"
    m = row.get("exprd_dd") or ""
    if m and m < today and (cur is None or cur >= SMALL):
        out["chk"] = "만기 경과, " + ("보고서 기준일에도 미상환으로 기재" if bd and m <= bd else "상환 공시 없음(만기 상환은 따로 공시하지 않는 경우가 많음)")
    return out


# ---------- 과거분 채우기 ----------
def targets(con):
    """disclosure_event(이미 수집한 목록)에서 잔액 기준일 이후 취득·매도 공시 → [(corp_code, rcept_no, report_nm)] 중 원장에 없는 것"""
    ensure(con)
    base = {}
    for r in con.execute("SELECT corp_code, MAX(report_nm) nm FROM mezz_outstanding GROUP BY corp_code"):
        base[r[0]] = report_end(r[1])
    out = []
    for r in con.execute("SELECT corp_code, rcept_no, rcept_dt, report_nm FROM disclosure_event WHERE report_nm LIKE '%사채%' ORDER BY rcept_dt DESC"):
        if classify(r["report_nm"]) and (r["rcept_no"][:8] > (base.get(r["corp_code"]) or "9999").replace("-", "")) and not have(con, r["rcept_no"]):
            out.append((r["corp_code"], r["rcept_no"], r["report_nm"]))
    return out


def report_end(report_nm):
    """'분기보고서 (2026.09)' → '2026-09-30'"""
    m = re.search(r"\((\d{4})\.(\d{2})\)", report_nm or "")
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    nx = date(y + (mo == 12), mo % 12 + 1, 1)
    return (nx - timedelta(days=1)).isoformat()


def list_window(con, bgn, end, types=("I", "B")):
    """DART 목록(회사 미지정)에서 기간 내 원장 대상 공시 → [(corp_code, rcept_no, report_nm)]. 검색기간 3개월 제한 → 89일 창"""
    ensure(con)
    ccs = {r[0] for r in con.execute("SELECT corp_code FROM company")}
    out, pages, stop = [], 0, False
    for ty in types:
        if stop:
            break
        w_end = date.fromisoformat(end)
        while w_end >= date.fromisoformat(bgn) and not stop:
            w_bgn = max(date.fromisoformat(bgn), w_end - timedelta(days=88))
            page = 1
            while True:
                try:
                    js = dart_get("list", bgn_de=w_bgn.strftime("%Y%m%d"), end_de=w_end.strftime("%Y%m%d"), pblntf_ty=ty, page_no=page, page_count=100)
                except Exception as e:  # noqa
                    if "한도" not in str(e):
                        raise
                    print(f"[mezz-ledger] DART 한도 — 목록을 다 못 받음({ty} {w_bgn}~{w_end} {page}쪽). 다음 실행에 이어서", flush=True); stop = True; break   # 2026-12-30 첫 미리보기가 여기서 통째로 멈춤 → 읽은 데까지로 비교는 계속
                rows = js.get("list", []); pages += 1
                for r in rows:
                    if r.get("corp_code") in ccs and classify(r.get("report_nm")) and not have(con, r["rcept_no"]):
                        out.append((r["corp_code"], r["rcept_no"], r["report_nm"]))
                if page >= int(js.get("total_page") or 1) or not rows:
                    break
                page += 1
            w_end = w_bgn - timedelta(days=1)
    print(f"[mezz-ledger] 목록 {bgn}~{end} {pages}콜 → 대상 {len(out)}건", flush=True)
    if not stop and end >= date.today().isoformat() and {"I", "B"} <= set(types):
        log(con, "-", "mezz_ledger_scan", "ok", end)       # 오늘까지의 목록을 끝까지 받음 → 화면의 '공시 반영 기준'
    return out


def collect(con, items, budget=None):
    n = bad = 0
    for i, (cc, rn, nm) in enumerate(items, 1):
        if budget and i > budget:
            for c2, r2, n2 in items[i - 1:]:
                miss(con, c2, r2, n2)
            print(f"[mezz-ledger] 상한 {budget}건 — 남은 {len(items) - budget}건은 다음 실행", flush=True); break
        try:
            k = store(con, cc, rn, nm)
            n += 1 if k else 0; bad += 0 if k else 1
            if not k:
                log(con, cc, "mezz_ledger", "fail", f"{rn} 읽지 못함 {nm[:40]}")
        except Exception as e:  # noqa
            log(con, cc, "mezz_ledger", "fail", f"{rn} {e}")
            if "한도" in str(e):
                for c2, r2, n2 in items[i - 1:]:           # 남은 공시도 '못 읽음'으로 표시
                    miss(con, c2, r2, n2)
                print(f"[mezz-ledger] DART 한도 — {i}/{len(items)}에서 중단(다음 실행에 이어서)", flush=True); break
        if i % 50 == 0:
            con.commit(); print(f"[mezz-ledger] {i}/{len(items)}", flush=True)
    con.commit()
    print(f"[mezz-ledger] 원문 {n}건 저장 · 못 읽음 {bad}건", flush=True)
    return n


SEED = Path(__file__).resolve().parent.parent / "mezz_ledger_seed.jsonl"      # 미리보기에서 이미 읽은 공시(공개 공시에서 읽은 값) → 반영 실행이 같은 원문을 다시 부르지 않게


def dump(con):
    """미리보기가 읽은 원장을 로그로 내보냄([원장] 줄) — 이 줄을 모아 SEED 파일로 두면 반영 때 재사용"""
    import json
    for r in con.execute(f"SELECT {','.join(COLS)} FROM mezz_ledger WHERE ok=1 ORDER BY rcept_no, seq"):
        print("[원장]\t" + json.dumps(list(r), ensure_ascii=False), flush=True)


def sample(site, codes):
    """시험 빌드에서 고른 회사의 완성 JSON을 로그로([자료] 코드 조각번호 base64) — 배포 전에 실제 화면을 그려 보기 위한 용도"""
    import base64, gzip
    for c in codes:
        f = site / "data" / "c" / f"{c}.json"
        if not f.exists():
            print(f"[자료]\t{c}\t없음", flush=True); continue
        b = base64.b64encode(gzip.compress(f.read_bytes())).decode()
        for i in range(0, len(b), 6000):
            print(f"[자료]\t{c}\t{i // 6000}\t{b[i:i + 6000]}", flush=True)


def seed(con):
    import json
    if not SEED.exists():
        return 0
    rows = [json.loads(x) for x in SEED.read_text(encoding="utf-8").splitlines() if x.strip()]
    new = {r[1] for r in rows if len(r) == len(COLS) and not have(con, r[1])}
    for r in rows:
        if r[1] in new:
            con.execute(f"INSERT OR REPLACE INTO mezz_ledger ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})", r)
    con.commit()
    print(f"[mezz-ledger] 미리보기에서 읽어 둔 공시 {len(new)}건 재사용(DART 호출 없음)", flush=True)
    return len(new)


def backfill(con, bgn=None, limit=None):
    """1회성: 잔액 보유사의 기준일 이후 공시를 채움. ① 이미 수집된 취득·매도 목록 ② 거래소·주요사항 목록에서 전환·행사까지."""
    ensure(con)
    seed(con)
    if bgn == "1y":                                        # 2단계(선택): 잔액 보유사의 최근 1년 취득·전환·매도까지 — 보고서 잔액 자체가 틀린 경우(더코디 9회·에이팩트 3회)를 찾음
        held = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding WHERE COALESCE(remndr_amt,0) >= 1e6 AND kind<>'종류주식' AND issuer IS NULL")}
        it = [x for x in list_window(con, (date.today() - timedelta(days=365)).isoformat(), date.today().isoformat()) if x[0] in held]
        print(f"[mezz-ledger] 1년치 채울 공시 {len(it)}건(원문 {len(it)}콜)", flush=True)
        n = collect(con, sorted(it, key=lambda x: x[1], reverse=True), budget=limit)
        refit(con)
        return n
    ends = sorted({report_end(r[0]) for r in con.execute("SELECT DISTINCT report_nm FROM mezz_outstanding") if report_end(r[0])})
    top = ends[-1] if ends else (date.today() - timedelta(days=90)).isoformat()
    bgn = bgn or (date.fromisoformat(top) + timedelta(days=1)).isoformat()
    items = {x[1]: x for x in targets(con)}
    for x in list_window(con, bgn, date.today().isoformat()):
        items.setdefault(x[1], x)
    old = [r[0] for r in con.execute("SELECT corp_code, MAX(report_nm) nm FROM mezz_outstanding WHERE COALESCE(remndr_amt,0)>0 GROUP BY corp_code") if (report_end(r[1]) or "9") < top]
    for cc in old:                                         # 잔액 기준이 더 오래된 회사(사업보고서만 낸 곳 등): 회사별 목록 1~2콜
        rep = con.execute("SELECT MAX(report_nm) FROM mezz_outstanding WHERE corp_code=?", (cc,)).fetchone()[0]
        try:
            for ty in ("I", "B"):
                js = dart_get("list", corp_code=cc, bgn_de=report_end(rep).replace("-", ""), end_de=bgn.replace("-", ""), pblntf_ty=ty, page_count=100)
                for r in js.get("list", []):
                    if classify(r["report_nm"]) and not have(con, r["rcept_no"]):
                        items.setdefault(r["rcept_no"], (cc, r["rcept_no"], r["report_nm"]))
        except Exception as e:  # noqa
            log(con, cc, "mezz_ledger", "fail", f"목록 {e}")
            if "한도" in str(e):
                break
    print(f"[mezz-ledger] 채울 공시 {len(items)}건(원문 {len(items)}콜)", flush=True)
    n = collect(con, sorted(items.values(), key=lambda x: x[1]), budget=limit)
    refit(con)
    return n


def refit(con):
    """발행실적표·주석으로 복원한 잔액(보고서명에 ※) 중, 예전 코드가 기준일~접수일 사이 공시를 이미 뺐을 수 있는 회사만 보고서를 다시 읽어 분기말 기준으로 맞춤(회사당 2~3콜).
    그대로 두면 같은 전환·취득을 원장이 한 번 더 빼게 된다."""
    import mezz
    todo = [r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding WHERE COALESCE(remndr_amt,-1)=0 AND base_dd IS NULL AND (name LIKE '%발행실적표 ''%일부%' OR name LIKE '%발행실적표 ''%상환전%')")]   # '일부상환'을 0으로 저장한 회사는 고친 파서로 보고서를 다시 읽어 남은 금액을 채움
    for cc, rn, nm in con.execute("SELECT corp_code, rcept_no, MAX(report_nm) FROM mezz_outstanding WHERE report_nm LIKE '%※%' AND base_dd IS NULL GROUP BY corp_code").fetchall():
        end = report_end(nm)
        if end and con.execute("SELECT 1 FROM mezz_ledger WHERE corp_code=? AND ok=1 AND eff_dt>? AND rcept_no<=? LIMIT 1", (cc, end, rn)).fetchone():
            todo.append(cc)
    todo = list(dict.fromkeys(todo))
    done = 0
    for cc in todo:
        try:
            con.execute("DELETE FROM mezz_checked WHERE corp_code=?", (cc,))   # 같은 보고서를 이미 읽었다는 표시가 남아 있으면 fetch_outstanding이 건너뜀
            if mezz.fetch_outstanding(con, cc) >= 0:
                done += 1
        except Exception as e:  # noqa
            con.rollback()                                 # 못 읽었으면 표시를 되돌리고 다음 실행에서 다시
            log(con, cc, "mezz_ledger", "fail", f"재파싱 {e}")
            if "한도" in str(e):
                break
    if todo:
        print(f"[mezz-ledger] 복원 잔액 보고서 다시 읽기: 대상 {len(todo)}사 중 {done}사 완료(분기말 기준)", flush=True)
    return len(todo), done


def daily(con, limit=150):
    """야간: 읽지 못한 공시·빠진 공시 재시도(거래소·주요사항 최근 7일 목록 + 이미 수집된 취득·매도 목록). 평소 목록 약 20콜 + 원문 0~20콜"""
    items = {x[1]: x for x in list_window(con, (date.today() - timedelta(days=7)).isoformat(), date.today().isoformat())}
    for x in targets(con):
        items.setdefault(x[1], x)
    for r in con.execute("SELECT corp_code, rcept_no, report_nm FROM mezz_ledger WHERE ok=0 AND rcept_dt >= ?", ((date.today() - timedelta(days=120)).isoformat(),)):
        items.setdefault(r[1], tuple(r))
    n = collect(con, sorted(items.values(), key=lambda x: x[1], reverse=True), budget=limit) if items else 0
    refit(con)                                             # 배포한 날 한도 때문에 못 읽은 보고서가 있으면 이어서(다 끝나면 0콜)
    return n


# ---------- 화면용 ----------
def tm_of(name):
    m = re.search(r"(\d{1,3}(?:-\d{1,2})?)\s*회", name or "") or re.fullmatch(r"\s*(\d{1,3})\s*", str(name or ""))
    return m.group(1).lstrip("0") if m else None


def events_of(con, corp_code):
    try:
        return [dict(r) for r in con.execute("SELECT * FROM mezz_ledger WHERE corp_code=? ORDER BY rcept_dt, rcept_no, seq", (corp_code,))]
    except Exception:  # noqa
        return []


def legacy(events, led):
    """원장이 아직 읽지 않은 옛 수시공시(mezz_event: 전환·교환·행사·취득·상환)를 원장 행 모양으로. 과거분 채우기 전에도 기존 차감이 사라지지 않게 하고,
    금액이 100만원 미만(연도 2026을 금액으로 읽은 옛 오류)이면 버리고 '읽지 못한 공시'로 남긴다."""
    seen = {e["rcept_no"] for e in led}
    out = []
    for e in events or []:
        nm = e.get("report_nm") or ""
        if e["rcept_no"] in seen or e.get("kind") not in ("전환", "교환", "행사", "취득", "상환") or "조정" in nm or re.search(r"전환(주식|우선주|상환)", re.sub(r"\s", "", nm)):   # 전환주식(종류주식) 전환은 사채 잔액과 무관
            continue
        amt = e["amount"] if (e.get("amount") or 0) >= SMALL else None
        ok = int(amt is not None or e.get("remaining") is not None)
        d = re.sub(r"\D", "", str(e.get("rcept_dt") or e["rcept_no"]))[:8]; d = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        r = {k: None for k in COLS}
        r.update(rcept_no=e["rcept_no"], seq=0, rcept_dt=d, eff_dt=d, doc="취득" if e["kind"] == "취득" else "행사", act=e["kind"], bond=bond_of(nm) if len(re.findall(r"전환청구권|신주인수권|교환청구권|교환사채|전환사채", nm)) == 1 or e["kind"] == "취득" else None,
                 round=str(e["round"]) if e.get("round") else None, amount=amt, remaining=e.get("remaining"), corr=int("정정]" in nm or "철회" in nm), void=int("철회" in nm), ok=ok, ver=0, report_nm=nm)
        out.append(r)
    return out


def unread(con, corp_code, led, old=()):
    """목록에는 있는데(disclosure_event) 원문을 아직 못 읽은 취득·매도 공시 → ok=0 행. 화면이 옛 잔액을 확정값처럼 보이지 않게 '확인 필요'의 근거로만 쓴다."""
    seen = {e["rcept_no"] for e in led} | {e["rcept_no"] for e in old}
    out = []
    try:
        for r in con.execute("SELECT rcept_no, report_nm FROM disclosure_event WHERE corp_code=? AND report_nm LIKE '%사채%'", (corp_code,)):
            if r[0] in seen or not classify(r[1]):
                continue
            d = f"{r[0][:4]}-{r[0][4:6]}-{r[0][6:8]}"; x = {k: None for k in COLS}
            x.update(rcept_no=r[0], seq=0, rcept_dt=d, eff_dt=d, doc=classify(r[1]), bond=bond_of(r[1]), round=_round(r[1]), corr=0, void=0, ok=0, ver=LEDGER_VER, report_nm=r[1])
            out.append(x)
    except Exception:  # noqa
        pass
    return out


def issue_rows(issues, base_end, void_keys=()):
    """발행결정 중 보고서 기준일 뒤 납입분. 같은 회차의 정정이 여럿이면 가장 늦은 공시만(시선AI 8회: 납입일이 두 번 밀렸는데 첫 공시로 '발행됨' 처리되던 문제).
    가장 늦은 공시에 금액·납입일이 없으면 철회로 본다(더코디 10·11회)."""
    last = {}
    for i in issues or []:
        if i.get("kind") in ("CB", "BW", "EB") and str(i.get("tm") or "").strip():
            k = (i["kind"], str(i["tm"]).strip())
            if k not in last or i["rcept_no"] > last[k]["rcept_no"]:
                last[k] = i
    out = []
    for k, i in last.items():
        if k in void_keys or not i.get("pymd") or not i.get("face_amt") or not base_end or i["pymd"] <= base_end:
            continue
        out.append(i)
    return out


def apply(rows, issues, evs, today=None, base_nm=None, withdrawn=()):
    """build_site: mezz_out을 오늘 기준으로 다시 계산. 반환 (행 목록, 합계).
    기존 필드(remndr_amt = 보고서 잔액)는 그대로 두고 cur_*를 붙인다. 보고서 이후 발행분은 저장해 둔 행 대신 최신 발행결정으로 다시 만든다."""
    today = today or date.today().isoformat()
    rows = [dict(o) for o in rows]
    base_nm = base_nm or next((o.get("report_nm") for o in rows if o.get("report_nm")), None)
    end = report_end(base_nm)
    fresh = lambda o: re.search(r"보고서 이후 발|납입 예정", o.get("name") or "")
    for o in rows:                                         # 'BW 등' 표에 섞인 교환사채, CB 표에 적힌 교환사채(한국가스공사 416회)는 이름대로
        b = bond_of(o.get("name")) if o.get("kind") in ("CB", "BW", "EB") else None
        if b and b != o["kind"] and len(re.findall(r"전환사채|교환사채|신주인수권부사채", o["name"])) == 1:
            o["kind"] = b
        if (o.get("face_amt") or 0) < SMALL and (o.get("cv_prc") or 0) >= 1e8:   # 표의 칸이 밀려 발행액이 행사가 칸에 들어간 행(엘앤에프 BW 7회) → 발행액으로 옮기고 행사가는 발행결정 값을 씀
            o["face_amt"], o["cv_prc"], o["cv_rt"] = o["cv_prc"], None, None
    kept = [o for o in rows if not fresh(o)]
    got = {(o["kind"], tm_of(o.get("name")) or "") for o in kept if not o.get("issuer")}
    if end:
        for i in issue_rows(issues, end, set(withdrawn)):
            if (i["kind"], str(i["tm"]).strip()) in got:
                continue
            paid = i["pymd"] <= today
            kept.append({"corp_code": i.get("corp_code"), "rcept_no": i["rcept_no"], "report_nm": base_nm, "kind": i["kind"], "issuer": None, "fresh": 1,
                         "name": f"제{i['tm']}회 {i.get('bd_knd') or i['kind']}" + (" (보고서 이후 발행 — 발행결정 권면 기준)" if paid else " (납입 예정)"),
                         "isu_dd": i["pymd"], "exprd_dd": i.get("mtd"), "face_amt": i["face_amt"], "cv_rt": i.get("cv_rt"), "cv_prc": i.get("cv_prc"),
                         "remndr_amt": i["face_amt"] if paid else None, "remndr_stock": round(i["face_amt"] / i["cv_prc"]) if paid and i.get("cv_prc") else None,
                         "period": f"{i['cv_bgd']}~{i.get('cv_edd') or ''}" if i.get("cv_bgd") else None})
    else:
        kept = rows
    for o in kept:                                         # 발행실적표에 '일부상환·일부교환·상환전'이라고 적힌 사채를 예전 코드가 잔액 0으로 저장함(HD한국조선해양 EB 6,000억, DB하이텍 EB 1,256억, 삼보산업 CB '상환전') → 0이 아니라 '모름'
        t = re.search(r"발행실적표 '([^']*)", o.get("name") or "")
        if t and not (o.get("remndr_amt") or 0) and re.search(r"일부|상환\s*전(?!환)|미상환|미전환|미교환", t[1]):
            o["part"] = t[1]; o["remndr_amt"] = o["remndr_stock"] = None
            if not re.search(r"일부", t[1]):
                o["remndr_amt"] = o.get("face_amt")
    iss = {(i["kind"], str(i.get("tm") or "").strip()): i for i in sorted(issues or [], key=lambda x: x["rcept_no"])}
    tot = {"base": 0.0, "cur": 0.0, "chk": 0.0, "n_chk": 0, "today": today, "end": end, "q": 0.0, "acq": 0.0, "conv": 0.0, "sold": 0.0, "iss": 0.0, "etc": 0.0}
    used = set()
    for o in kept:
        if o.get("kind") == "종류주식" or o.get("issuer"):
            continue
        rn = tm_of(o.get("name")); i = iss.get((o["kind"], rn or "-")) or {}
        bd = o.get("base_dd") or (o.get("isu_dd") if o.get("fresh") else end) or ""
        if bd < (o.get("isu_dd") or "") <= today:          # 기준일 뒤에 발행됐는데 보고서 표에 이미 있는 사채(이연제약 4·5회)
            bd = o["isu_dd"]
        q = {"kind": o["kind"], "round": rn, "isu_dd": o.get("isu_dd") or i.get("pymd"), "exprd_dd": o.get("exprd_dd") or i.get("mtd"),
             "face": o.get("face_amt") or i.get("face_amt"), "rem": o.get("remndr_amt"), "base_dd": bd}
        used |= {(e["rcept_no"], e.get("seq")) for e in match(q, evs)}
        if o.get("fresh") and o["remndr_amt"] is None:     # 납입 전
            o.update(cur_amt=None, cur_dt=None, cur_tag=None, cur_src=[], cur_chk=None, cur_note=None, cur_plan=[], base_dd=None); continue
        r = reconcile(q, evs, today)
        if o.get("part") and r["cur"] is None:
            tot["unk"] = tot.get("unk", 0) + 1; tot["unk_face"] = tot.get("unk_face", 0.0) + (o.get("face_amt") or 0)
            r["chk"] = r["chk"] or f"보고서에 '{o['part']}'으로만 적혀 있어 남은 금액 미확인(발행 {(o.get('face_amt') or 0) / 1e8:,.1f}억)"
        if not o.get("part") and o.get("remndr_amt") and re.search(r"발행실적표 '[^']*일부", o.get("name") or "") and r["cur"] == o["remndr_amt"]:
            r["chk"] = r["chk"] or "보고서에 '일부상환'으로만 적혀 있어, 발행액에서 공시로 확인된 전환·상환액을 뺀 추정 잔액"
        o.update(cur_amt=r["cur"], cur_dt=r["dt"], cur_tag=r["tag"], cur_src=r["src"], cur_chk=r["chk"], cur_note=r["note"], cur_plan=r["plan"], cur_ref=r.get("ref"), base_dd=bd or None)
        tot["base"] += o.get("remndr_amt") or 0
        tot["cur"] += r["cur"] or 0
        # 분기말 잔액 → 이후 변동 → 현재 잔액. 분기말 뒤에 발행된 사채는 보고서 표에 이미 적혀 있어도 분기말 잔액이 아니라 신규 발행으로 센다(재무제표와 같은 날짜로 맞춤)
        late = bool(end and (o.get("isu_dd") or "") > end)
        back = o.get("remndr_amt") is None and r["cur"] is not None or r.get("keep")   # 보고서 잔액이 없거나 틀린 사채: 현재 잔액에서 분기말 뒤 변동을 되돌려 분기말 잔액을 구함
        rem = max(r["cur"] - sum(r["flow"].values()), 0.0) if back else (o.get("remndr_amt") or 0)
        o["q_amt"] = 0 if o.get("fresh") or late else rem
        tot["q"] += o["q_amt"]; tot["iss"] += rem - o["q_amt"]
        if back:
            tot["q_add"] = tot.get("q_add", 0) + o["q_amt"]
        if (r["cur"] or 0) < SMALL and rem < SMALL:        # 분기말에도 지금도 잔액이 없는 사채의 뒤늦은 공시는 '이후 변동'으로 세지 않음
            r["flow"] = {}
        fsum = 0.0
        for k, v in r["flow"].items():
            tot[k] += v; fsum += v
        tot["etc"] += (r["cur"] or 0) - rem - fsum
        if r["chk"] and (r["cur"] is None or r["cur"] >= SMALL):
            tot["chk"] += r["cur"] or 0; tot["n_chk"] += 1
    # 보고서 표에도 최근 발행결정에도 없는데 취득 공시에 잔액이 남아 있는 사채(엘앤에프 2023년 해외 EB) → 공시 기준 행으로 추가
    seen = {(o["kind"], tm_of(o.get("name")) or "") for o in kept}
    grp = {}
    for e in active([e for e in evs if e.get("ok") and not e.get("ccy") and (e["rcept_no"], e.get("seq")) not in used]):
        if e.get("remaining") is not None and (e.get("eff_dt") or "9") <= today and e.get("bond") and (e.get("isu_dd") or e.get("mtd")):
            k = (e["bond"], str(e.get("round") or "") or e.get("isu_dd"))
            if k not in grp or (e["eff_dt"], e["rcept_no"]) > (grp[k]["eff_dt"], grp[k]["rcept_no"]):
                grp[k] = e
    for (b, k), e in grp.items():
        if (b, k) in seen or e["remaining"] < SMALL or (end and e["eff_dt"] <= end):
            continue
        kept.append({"corp_code": e.get("corp_code"), "rcept_no": e["rcept_no"], "report_nm": base_nm, "kind": b, "issuer": None,
                     "name": (f"제{e['round']}회 " if e.get("round") else "") + {"CB": "전환사채", "BW": "신주인수권부사채", "EB": "교환사채"}[b] + " (보고서 표에 없음 — 취득 공시 기준)",
                     "isu_dd": e.get("isu_dd"), "exprd_dd": e.get("mtd"), "face_amt": e.get("face"), "cv_rt": None, "cv_prc": None, "remndr_amt": None, "remndr_stock": None, "period": None,
                     "cur_amt": e["remaining"], "cur_dt": e["eff_dt"], "cur_tag": "일부 취득", "cur_src": [e["rcept_no"]], "cur_chk": None, "cur_note": "정기보고서 미상환 표에 없는 사채", "cur_plan": [], "base_dd": None})
        kept[-1]["q_amt"] = e["remaining"] + (e.get("amount") or 0)      # 분기말에도 있었으나 보고서 표에 빠진 사채
        tot["cur"] += e["remaining"]; tot["q"] += kept[-1]["q_amt"]; tot["acq"] -= e.get("amount") or 0; tot["q_add"] = tot.get("q_add", 0) + kept[-1]["q_amt"]
    # 발행결정은 있는데 보고서에서 잔액을 못 찾은 사채(화면 표에 '미확인'으로 남는 행) → 합계에서 빠졌다는 사실을 요약 줄에 알림(HD한국조선해양 2회)
    seen = {(o["kind"], tm_of(o.get("name")) or "") for o in kept if not o.get("issuer")}
    m = re.search(r"※([A-Z·]+)는 발행실적표", base_nm or "")
    fb = set(m.group(1).split("·")) if m else ({"CB", "BW", "EB"} if "※" in (base_nm or "") else set())
    table = {o["kind"] for o in rows if not fresh(o)} - fb  # 미상환 표가 직접 다룬 종류: 그 표에 없는 회차는 상환 완료로 봄(화면과 같은 규칙)
    for (k, t), i in iss.items():
        if (k not in ("CB", "BW", "EB") or not t or (k, t) in seen or (k, t) in set(withdrawn) or k in table or not kept or not i.get("face_amt")
                or not i.get("pymd") or i["pymd"] > today or (i.get("mtd") or "9") < today
                or any(e.get("remaining") is not None and str(e.get("round") or "") == t and e.get("bond") in (k, None) and (e.get("eff_dt") or "9") <= today for e in evs)):
            continue
        tot["miss"] = tot.get("miss", 0) + 1; tot["miss_face"] = tot.get("miss_face", 0.0) + i["face_amt"]
    return kept, tot


def view(led, rest=()):
    """화면 '수시공시' 표: 원장 행 + 나머지(리픽싱·철회). 정정으로 대체된 원공시는 빼고, 철회된 결정은 '철회'로 표시. 날짜 내림차순."""
    alive = {e["rcept_no"] for e in active(led)}
    out = []
    for e in led:
        if e["rcept_no"] not in alive and not e.get("void"):
            continue
        out.append({"rcept_no": e["rcept_no"], "rcept_dt": e["rcept_dt"], "eff_dt": e["eff_dt"] if e.get("ok") and not e.get("void") else None,
                    "kind": ("재매각" if e.get("act") == "매도" else e.get("act") or e.get("doc") or "") + (" 철회" if e.get("void") else " 결정" if e.get("doc") in ("취득결정", "매도결정") else ""),
                    "bond": e.get("bond"), "round": e.get("round"), "amount": e.get("amount"), "shares": None, "price": None, "remaining": e.get("remaining"),
                    "ccy": e.get("ccy"), "bad": 0 if e.get("ok") else 1, "report_nm": e.get("report_nm")})
    bal = {}
    for r in out:                                          # '잔액' 행은 따로 줄을 차지하지 않게 같은 공시·회차의 전환 행에 합침
        if r["kind"] == "잔액":
            bal[(r["rcept_no"], r["round"])] = r
    keep = [r for r in out if r["kind"] != "잔액"]
    last = {}
    for r in keep:
        last[(r["rcept_no"], r["round"])] = r
    for k, b in bal.items():
        if k in last:
            last[k]["remaining"] = b["remaining"] if last[k]["remaining"] is None else last[k]["remaining"]
        else:
            keep.append(b)
    for e in rest:
        adj = "조정" in (e.get("report_nm") or "")         # '신주인수권행사가액의조정'이 '행사'로 보이던 것
        keep.append({**e, "kind": "리픽싱" if adj else e.get("kind"), "price": None if adj and (e.get("price") or 0) < 50 else e.get("price"), "amount": e["amount"] if (e.get("amount") or 0) >= SMALL else None})   # 연도(2026)를 금액으로 읽은 옛 값은 표시하지 않음
    for r in keep:                                         # 접수일 표기 통일(YYYYMMDD — 기존 화면 비교식이 이 형식)
        r["rcept_dt"] = re.sub(r"\D", "", str(r.get("rcept_dt") or r["rcept_no"]))[:8]
    return sorted(keep, key=lambda r: (r.get("rcept_dt") or "", r["rcept_no"], r.get("eff_dt") or ""), reverse=True)


_SCAN = {}


def scan_info(con, today=None):
    """수시공시를 실제로 어디까지 받았는지: {asof: 'YYYY-MM-DD HH:MM', lag: 밀린 날수}. 사이트를 만든 날이 아니라 DART 목록을 끝까지 받은 마지막 시각(delta·야간 원장 점검의 성공 기록)."""
    today = today or date.today().isoformat()
    key = (id(con), today)
    if key not in _SCAN:
        try:
            at = con.execute("SELECT MAX(at) FROM fetch_log WHERE job IN ('delta','mezz_ledger_scan') AND status='ok' AND corp_code='-'").fetchone()[0]
        except Exception:  # noqa
            at = None
        lag = (date.fromisoformat(today) - date.fromisoformat(at[:10])).days if at else None
        _SCAN[key] = {"asof": at[:16] if at else None, "lag": lag}
    return _SCAN[key]


def attach(con, cc, d):
    """회사 JSON(d)에 오늘 기준 잔액을 붙임: mezz_out 행에 cur_amt(현재 잔액)·cur_dt(기준·상환일)·cur_tag(이유)·cur_src(근거 접수번호)·cur_chk(확인 필요 이유)·cur_plan(예정),
    d["mezz_now"] = {end 분기말, q 분기말 잔액, acq·conv·sold·iss·etc 이후 변동(취득상환·전환·재매각·신규발행·기타), cur 현재 잔액, chk 확인 필요 금액, asof 공시 수집 시각, lag 밀린 날수, base 보고서 합계}. mezz_events는 원장 행으로 바꿈.
    기존 remndr_amt(보고서 잔액)는 그대로 둔다 — 사전협의 웹앱 등 이 JSON을 읽는 다른 도구가 쓰는 필드."""
    led, old, iss = events_of(con, cc), d.get("mezz_events") or [], d.get("mezz_issue") or []
    wd = set()
    for e in old:                                          # 발행결정 철회(회차 단위) — 그 뒤에 같은 회차 발행결정이 다시 나온 경우는 제외
        if e.get("kind") == "철회" and e.get("round"):
            b = bond_of(e.get("report_nm")); t = str(e["round"])
            wd |= {(k, t) for k in ("CB", "BW", "EB") if b in (k, None) and not any(i["kind"] == k and str(i.get("tm") or "").strip() == t and i["rcept_no"] > e["rcept_no"] and i.get("face_amt") for i in iss)}
    if d.get("mezz_out") or led:
        d["mezz_out"], d["mezz_now"] = apply(d.get("mezz_out") or [], iss, led + legacy(old, led) + unread(con, cc, led, old), withdrawn=wd)
        d["mezz_now"].update(scan_info(con))
    if iss:
        d["mezz_issue"] = sorted(iss, key=lambda i: i.get("rcept_no") or "", reverse=True)   # 화면·요약자료가 회차로 첫 행을 집으므로 가장 늦은 정정이 앞에 오게(시선AI 8회 만기가 옛 공시 값으로 보이던 문제)
    seen = {x["rcept_no"] for x in led}
    d["mezz_events"] = view(led, [e for e in old if e["rcept_no"] not in seen])[:40]


def _load(con, cc):
    q = lambda sql: [dict(r) for r in con.execute(sql, (cc,))]
    return {"mezz_out": q("SELECT * FROM mezz_outstanding WHERE corp_code=? ORDER BY kind, exprd_dd"), "mezz_issue": q("SELECT * FROM mezz_issue WHERE corp_code=?"),
            "mezz_events": q("SELECT rcept_no, rcept_dt, kind, round, amount, shares, price, remaining, report_nm FROM mezz_event WHERE corp_code=? ORDER BY rcept_dt DESC")}


def compare(con, out_path=None):
    """전후 비교표: 보고서 잔액과 오늘 기준 잔액이 다르거나 '확인 필요'인 사채를 모두 → 콘솔 요약 + xlsx(전체 목록, 공시 링크 포함)"""
    ensure(con)
    nm = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, stock_code, corp_name FROM company")}
    rows = []
    for (cc,) in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding").fetchall():
        if cc not in nm:
            continue
        d = _load(con, cc)
        attach(con, cc, d)
        for o in d["mezz_out"]:
            if o.get("kind") == "종류주식" or o.get("issuer"):
                continue
            b, c = (o.get("remndr_amt") or 0), o.get("cur_amt")
            if (c is not None and abs(b - c) >= SMALL) or o.get("cur_chk") or o.get("cur_plan") or (o.get("fresh") and c):
                rows.append([*nm[cc], o["kind"], o.get("name"), b if not o.get("fresh") else None, c, o.get("cur_dt"), o.get("cur_tag") or ("보고서 이후 발행" if o.get("fresh") else None), o.get("cur_chk"),
                             " · ".join(f"{p['dt']} {p['act']} 예정 {(p['amt'] or 0) / 1e8:,.1f}억" for p in o.get("cur_plan") or []) or None,
                             "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + ((o.get("cur_src") or [None])[-1] or o.get("cur_ref") or o["rcept_no"])])
    rows.sort(key=lambda r: -abs((r[4] or 0) - (r[5] or 0)))
    dn = [r for r in rows if r[4] is not None and r[5] is not None and abs(r[4] - r[5]) >= SMALL]
    print(f"[mezz-ledger] 비교: 바뀐 사채 {len(dn)}건·{len({r[0] for r in dn})}곳(합계 {sum(r[4] for r in dn) / 1e8:,.0f}억 → {sum(r[5] for r in dn) / 1e8:,.0f}억) · 확인 필요 {sum(1 for r in rows if r[8])}건 · 예정 {sum(1 for r in rows if r[9])}건", flush=True)
    for r in dn[:60]:
        print(f"  {r[1]} {r[2]} {(r[3] or '')[:18]}: {r[4] / 1e8:,.1f} → {r[5] / 1e8:,.1f}억 {r[6]} {r[7] or ''} {('※' + r[8]) if r[8] else ''}", flush=True)
    if out_path:
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = "메자닌 잔액 비교"
        ws.append(["종목코드", "회사", "종류", "사채", "보고서 잔액(억)", "오늘 기준 잔액(억)", "기준·상환일", "바뀐 이유", "확인 필요", "예정", "근거 공시"])
        for r in rows:
            ws.append([*r[:4], *(None if v is None else round(v / 1e8, 2) for v in r[4:6]), *r[6:]])
        for c, w in zip("ABCDEFGHIJK", (10, 20, 7, 42, 14, 16, 13, 24, 46, 30, 62)):
            ws.column_dimensions[c].width = w
        ws.freeze_panes = "A2"; wb.save(out_path)
        print(f"[mezz-ledger] 비교표 저장 {out_path} ({len(rows)}행)", flush=True)
        for r in rows:                                     # 내려받기가 막힌 환경에서도 로그로 전체를 볼 수 있게
            print("[표]\t" + "\t".join("" if v is None else str(v).replace("\n", " ").replace("\t", " ") for v in r), flush=True)
    return rows
