"""기발행 메자닌(CB·BW·EB·종류주식/RCPS) 수집
1) 발행결정 공시(주요사항보고서 API, 최근 3년): cvbdIsDecsn(전환사채) / bdwtIsDecsn(신주인수권부사채) / exbdIsDecsn(교환사채)
   / piicDecsn(유상증자 중 '기타주식' 발행 = 종류주식·RCPS 후보). 조건·리픽싱 최저가·만기·금리.
2) 미상환 현황: 최신 정기보고서(사업·반기·분기) 본문 'I.회사의 개요 - 자본금 변동사항'의
   '미상환 전환사채 / 신주인수권부사채 / 교환사채 발행현황' 표 파싱. 잔액·전환가·전환가능주식수.
※ DART 정기보고서 주요정보 API에는 CB/BW 항목이 없다(조건부자본증권과 혼동 주의). 그래서 본문 파싱.
호출량: 회사당 발행결정 4회 + 목록 1회 + 원문 1회 = 6회 → 1,800사 기준 약 1.1만 회(일일 한도 분할 실행).
"""
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import connect, dart_get, log, now, to_num  # noqa: E402
from business import _strip, fetch_document_xml  # noqa: E402

DATE_RE = re.compile(r"(\d{4})[.\-/년]\s*(\d{1,2})[.\-/월]\s*(\d{1,2})")
NUM_RE = re.compile(r"^-?[\d,]+(\.\d+)?$")

ISSUE_APIS = (
    ("cvbdIsDecsn", "CB", {"prc": "cv_prc", "rt": "cv_rt", "bgd": "cvrqpd_bgd", "edd": "cvrqpd_edd", "cnt": "cvisstk_cnt", "vs": "cvisstk_tisstk_vs", "knd": "cvisstk_knd"}),
    ("bdwtIsDecsn", "BW", {"prc": "ex_prc", "rt": "ex_rt", "bgd": "expd_bgd", "edd": "expd_edd", "cnt": "nstk_isstk_cnt", "vs": "nstk_isstk_tisstk_vs", "knd": "nstk_isstk_knd"}),
    ("exbdIsDecsn", "EB", {"prc": "ex_prc", "rt": "ex_rt", "bgd": "exrqpd_bgd", "edd": "exrqpd_edd", "cnt": "extg_stkcnt", "vs": "extg_tisstk_vs", "knd": "extg"}),
)


def _d(s):
    """'2025년 03월 15일' / '2025.03.15' / '2025-03-15' → 'YYYY-MM-DD'"""
    m = DATE_RE.search(s or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def _purpose(r):
    keys = (("fdpp_fclt", "시설"), ("fdpp_op", "운영"), ("fdpp_dtrp", "채무상환"), ("fdpp_ocsa", "타법인취득"), ("fdpp_bsninh", "영업양수"), ("fdpp_etc", "기타"))
    parts = []
    for k, nm in keys:
        v = to_num(r.get(k))
        if v:
            parts.append(f"{nm} {v/1e8:,.0f}억")
    return " · ".join(parts)


# ---------- 1-a) 발행결정 본문에서 풋/콜 조건 ----------
def extract_put_call(xml_text, pymd=None):
    """주요사항보고서 본문의 '조기상환청구권(Put Option)' / '매도청구권(Call Option)' 서술 → (put_dt, put_txt, call_txt)
    put_dt: 납입일 이후 첫 날짜(최초 조기상환청구 가능일). put_txt: '발행일+24개월부터 매 3개월' 식 요약."""
    txt = _strip(xml_text)
    flat = re.sub(r"\s+", " ", txt)

    def section(keys, length=1500):
        for k in keys:
            i = flat.find(k)
            if i >= 0:
                return flat[i:i + length]
        return ""

    put = section(["조기상환청구권", "Put Option", "풋옵션"])
    put_dt = put_txt = None
    if put and "해당사항 없음" not in put[:200] and "해당 사항 없음" not in put[:200]:
        ds = [f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" for m in DATE_RE.finditer(put)]
        ds = [x for x in ds if not pymd or x > pymd]
        put_dt = min(ds) if ds else None
        m1 = re.search(r"발행일로부터\s*(\d+)\s*(개월|년)", put)
        if not put_dt and m1 and pymd:                      # 날짜가 없고 '발행일로부터 N개월'만 있으면 납입일 기준 계산
            y, mo, d = map(int, pymd.split("-"))
            n = int(m1.group(1)) * (12 if m1.group(2) == "년" else 1)
            y, mo = y + (mo - 1 + n) // 12, (mo - 1 + n) % 12 + 1
            put_dt = f"{y}-{mo:02d}-{min(d, 28):02d}"
        put_txt = f"발행일+{m1.group(1)}{m1.group(2)}" if m1 else (put_dt or put[:80])   # 행사 시작 시점만(주기 생략)
    call = section(["매도청구권", "Call Option", "콜옵션"], 600)
    call_txt = None
    if call and "해당사항 없음" not in call[:200] and "해당 사항 없음" not in call[:200]:
        m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", call)
        mc = re.search(r"발행일로부터\s*(\d+)\s*(개월|년)(?:[^.,]{0,25}?(\d+)\s*(개월|년))?", call)
        rng = (f"발행일+{mc.group(1)}{mc.group(2)}" + (f"~{mc.group(3)}{mc.group(4)}" if mc.group(3) else "")) if mc else ""
        call_txt = " · ".join(x for x in (rng, f"최대 {m.group(1)}%" if m else "") if x) or "있음"
    return put_dt, put_txt, call_txt


# ---------- 1) 발행결정 ----------
def fetch_issue_decisions(con, corp_code, years=3):
    bgn = (date.today() - timedelta(days=365 * years)).strftime("%Y%m%d")
    end = date.today().strftime("%Y%m%d")
    n = 0
    for ep, kind, f in ISSUE_APIS:
        js = dart_get(ep, corp_code=corp_code, bgn_de=bgn, end_de=end)
        for r in js.get("list", []):
            con.execute("""INSERT OR REPLACE INTO mezz_issue (corp_code, rcept_no, kind, tm, bd_knd, face_amt, intr_ex, intr_sf, mtd, method,
                           cv_prc, cv_rt, cv_bgd, cv_edd, lw_prc, stock_cnt, stock_vs, stock_knd, pymd, bddd, purpose, fetched_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (corp_code, r["rcept_no"], kind, r.get("bd_tm"), r.get("bd_knd"), to_num(r.get("bd_fta")),
                         to_num(r.get("bd_intr_ex")), to_num(r.get("bd_intr_sf")), _d(r.get("bd_mtd")), r.get("bdis_mthn"),
                         to_num(r.get(f["prc"])), to_num(r.get(f["rt"])), _d(r.get(f["bgd"])), _d(r.get(f["edd"])),
                         to_num(r.get("act_mktprcfl_cvprc_lwtrsprc")), to_num(r.get(f["cnt"])), to_num(r.get(f["vs"])), r.get(f["knd"]),
                         _d(r.get("pymd")), _d(r.get("bddd")), _purpose(r), now()))
            n += 1
            # 풋·콜 조건은 API에 없어 공시 본문에서 추출(건당 1호출, 한 번만)
            if not con.execute("SELECT put_txt FROM mezz_issue WHERE corp_code=? AND rcept_no=? AND kind=? AND put_txt IS NOT NULL", (corp_code, r["rcept_no"], kind)).fetchone():
                try:
                    pd_, pt, ct = extract_put_call(fetch_document_xml(r["rcept_no"]), _d(r.get("pymd")))
                    con.execute("UPDATE mezz_issue SET put_dt=?, put_txt=?, call_txt=? WHERE corp_code=? AND rcept_no=? AND kind=?",
                                (pd_, pt or "-", ct, corp_code, r["rcept_no"], kind))
                except Exception as e:  # noqa
                    log(con, corp_code, "mezz_put", "fail", f"{r['rcept_no']}: {e}")
    # 유상증자 결정 중 기타주식(종류주식) 발행 → RCPS/CPS 후보
    js = dart_get("piicDecsn", corp_code=corp_code, bgn_de=bgn, end_de=end)
    for r in js.get("list", []):
        est = to_num(r.get("nstk_estk_cnt"))
        if not est:
            continue
        con.execute("""INSERT OR REPLACE INTO mezz_issue (corp_code, rcept_no, kind, tm, bd_knd, face_amt, intr_ex, intr_sf, mtd, method,
                       cv_prc, cv_rt, cv_bgd, cv_edd, lw_prc, stock_cnt, stock_vs, stock_knd, pymd, bddd, purpose, fetched_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (corp_code, r["rcept_no"], "종류주식", None, "유상증자(기타주식)", None, None, None, None, r.get("ic_mthn"),
                     None, None, None, None, None, est, None, "기타주식(종류주식·RCPS 등 - 공시 확인)", None, None, _purpose(r), now()))
        n += 1
    con.commit()
    return n


# ---------- 2) 미상환 현황(정기보고서 본문) ----------
_SENTINEL = "00126380"      # 삼성전자 — 정기보고서가 반드시 있는 회사
_sentinel_ok_at = 0.0


def _list_api_alive():
    """2026-11-29 전수점검 1·3·4·5차에서 DART list API가 특정 시간대(예 10:48~11:15 UTC)에 모든 회사에 대해 빈 목록(013)을 돌려줘
    GS칼텍스·KB손해보험·DB캐피탈 등 분기보고서가 있는 회사 수천 곳이 '정기보고서 없음'으로 잘못 기록됨.
    빈 목록을 받으면 삼성전자 정기보고서 목록으로 API 상태를 확인(30초 캐시)하고, 그것도 비면 60초씩 최대 5회 기다린 뒤 예외로 중단한다."""
    global _sentinel_ok_at
    import time
    if time.time() - _sentinel_ok_at < 30:
        return True
    bgn = (date.today() - timedelta(days=455)).strftime("%Y%m%d")
    for i in range(6):
        js = dart_get("list", corp_code=_SENTINEL, bgn_de=bgn, end_de=date.today().strftime("%Y%m%d"), pblntf_ty="A", page_count=10)
        if any(re.search(r"(사업|반기|분기)보고서", r["report_nm"]) for r in js.get("list", [])):
            _sentinel_ok_at = time.time()
            return True
        if i < 5:
            print(f"[mezz] DART list 응답 이상(삼성전자 정기보고서도 0건) — 60초 대기 {i + 1}/5", flush=True)
            time.sleep(60)
    return False


def latest_periodic_report(corp_code):
    """최근 15개월 내 정기보고서(사업·반기·분기) 중 최신 1건 → (rcept_no, report_nm)"""
    bgn = (date.today() - timedelta(days=455)).strftime("%Y%m%d")
    js = dart_get("list", corp_code=corp_code, bgn_de=bgn, end_de=date.today().strftime("%Y%m%d"), pblntf_ty="A", page_count=100)
    cands = [r for r in js.get("list", []) if re.search(r"(사업|반기|분기)보고서", r["report_nm"])]
    if not cands:
        if not _list_api_alive():
            raise RuntimeError("DART 한도/장애 의심: list API가 삼성전자 정기보고서도 0건으로 응답 — '정기보고서 없음' 기록 없이 중단")
        js = dart_get("list", corp_code=corp_code, bgn_de=bgn, end_de=date.today().strftime("%Y%m%d"), pblntf_ty="A", page_count=100)   # API 정상 확인 후 1회 재조회
        cands = [r for r in js.get("list", []) if re.search(r"(사업|반기|분기)보고서", r["report_nm"])]
    if not cands:
        return None, None
    # 2026-11-30 메드팩토: 접수일 최신이 '[첨부정정]사업보고서 (2025.12)'(11-25)라 분기보고서 (2026.09)(11-14)를 제치고 선택됨 → 첨부정정은 본문 없는 zip이 아니어서 BadZipFile로 매번 실패.
    # 보고 기간(괄호 YYYY.MM) 최신 → 본문 있는 보고서(첨부정정·첨부추가 제외) 우선 → 접수일 최신 순.
    def _key(r):
        m = re.search(r"\((\d{4}\.\d{2})\)", r["report_nm"])
        return (m.group(1) if m else "0000.00", 0 if re.match(r"\[첨부", r["report_nm"]) else 1, r["rcept_dt"])
    cands.sort(key=_key, reverse=True)
    return cands[0]["rcept_no"], cands[0]["report_nm"]


def _classify(header_text):
    t = header_text.replace(" ", "")
    if "조건부" in t:
        return None
    if "교환" in t:
        return "EB"
    if "신주인수권" in t or "행사가" in t:
        return "BW"
    if "전환" in t:
        return "CB"
    return None


UNIT = {"원": 1, "천원": 1e3, "백만원": 1e6, "억원": 1e8}
PARSER_VER = 6       # v6(2026-11-27): 2026 정기보고서 양식에서 '미상환 전환사채 발행현황' 표가 사라짐 → 증권 발행실적 표(상환여부)+발행결정 공시로 잔액 복원 / 파서 변경 시 올리면 mezz_checked가 무효화되어 재파싱 / v5(2026-10-28): 종속회사 발행분 제외(별도 기준 — KT&G 표의 [영진약품(주)] 전환사채)


def _unit(text):
    m = re.search(r"단위\s*[:：]\s*([천백억만]*원)", text)
    return UNIT.get(m.group(1), 1) if m else 1


CELL_RE = re.compile(r"<T([DHEU])\b([^>]*)>(.*?)</T[DHEU]>", re.S | re.I)


def _columns(trs):
    """머리글 TR(1~2행, COLSPAN 포함)을 평탄한 열 이름 목록으로. 2단 머리글은 상위명/하위명 결합."""
    def cells(tr):
        out = []
        for tag, attrs, inner in CELL_RE.findall(tr):
            cs = re.search(r"COLSPAN=\"?(\d+)", attrs, flags=re.I)
            rs = re.search(r"ROWSPAN=\"?(\d+)", attrs, flags=re.I)
            out.append((_strip(inner).replace("\n", " ").strip(), int(cs.group(1)) if cs else 1, int(rs.group(1)) if rs else 1))
        return out
    h0 = cells(trs[0]) if trs else []
    if not h0:
        return []
    h1 = cells(trs[1]) if len(trs) > 1 and all(c[2] == 1 for c in cells(trs[1])) and any(c[1] > 1 or c[2] > 1 for c in h0) else []
    cols, k = [], 0
    for name, cs, rs in h0:
        if cs > 1 and h1:
            for _ in range(cs):
                sub = h1[k][0] if k < len(h1) else ""
                cols.append(f"{name}/{sub}"); k += 1
        else:
            cols.append(name)
    return cols, (2 if h1 else 1)


def _field(col):
    c = col.replace(" ", "")
    if "비고" in c: return "note"
    if "회차" in c: return "tm"
    if "발행일" in c: return "isu"
    if "만기일" in c: return "mtd"
    if "기간" in c: return "period"
    if "비율" in c: return "rt"
    if re.search(r"(전환|행사|교환)가액", c): return "prc"
    if re.search(r"(가능)?주식수", c) and "미상환" in c or re.search(r"(전환|행사|교환)가능주식", c): return "stock"
    if "미상환" in c and ("총액" in c or "금액" in c): return "rem"
    if "미행사" in c and ("총액" in c or "금액" in c): return "rem"
    if "총액" in c or "권면" in c: return "face"
    if "종류" in c and ("주식" in c or "대상" in c): return "stk_knd"
    if "종류" in c or "구분" in c: return "name"
    return None


def _num(c):
    c = (c or "").replace(",", "").replace(" ", "")
    m = re.fullmatch(r"\((-?[\d.]+)\)", c)                 # 회계식 음수 (1,234) → -1234
    if m:
        c = "-" + m.group(1)
    return to_num(c) if NUM_RE.match(c) else None


_LABEL_RE = re.compile(r"\[([^\[\]]{2,40})\]")
_HEAD_RE = re.compile(r"사항|관련|발행|현황|증권|기준|단위|참고|주석|내역|요약|조건")   # '[지분증권의 발행 등과 관련된 사항]' 같은 소제목 괄호는 회사 꼬리표가 아님


def _labels(text):
    return [x for x in _LABEL_RE.findall(text or "") if not _HEAD_RE.search(x)]


def _norm_co(s):
    return re.sub(r"\(주\)|㈜|주식회사|\(株\)|\s|\.", "", s or "").lower()


def _is_own(label, own):
    """[회사명] 꼬리표가 보고 회사 자신인지. own = {'names': 정규화 이름들, 'first': 섹션의 첫 꼬리표}"""
    if not own or not label:
        return True
    ln = _norm_co(label)
    if not ln:
        return True
    if own.get("first") and ln == own["first"]:
        return True
    return any(ln == n or ln in n or n in ln for n in own.get("names", ()) if n and len(n) >= 2)


_CO_NAMES = None
_ISSUER_STOP = r"무기명식|기명식|무이권부|이권부|무보증|보증|사모|공모|전환사채|신주인수권|교환사채|해외|영구|후순위|분리형|비분리형|\("


def _embedded_issuer(name, own):
    """'제5회 에코프로비엠무기명식 이권부무보증 사모 전환사채' → '에코프로비엠'. 보고 회사 이름과 정규화 후 정확히 같으면(또는 비어 있으면) None.
    _is_own의 부분일치('에코프로' ⊂ '에코프로비엠')는 종속회사를 못 걸러내므로 여기서는 완전일치만 자기 발행으로 본다."""
    nm0 = re.sub(r"\(주\)|㈜|주식회사|\(株\)", " ", name or "")
    m = re.match(r"^\s*제?\s*\d+\s*회\s*(.*?)\s*(?:" + _ISSUER_STOP + ")", nm0)
    cand = (m.group(1) if m else "").strip(" ·,-")
    if not cand or len(cand) < 2 or re.fullmatch(r"[\d\s.%-]+", cand):
        return None
    cn = _norm_co(cand)
    if own and any(cn == n for n in own.get("names", ()) if n):
        return None
    if own and own.get("first") and cn == own["first"]:
        return None
    return cand[:40]


def _parse_tables(seg, out, lead_extra="", own=None, pre=""):
    """세그먼트 안의 표들을 훑어 미상환 CB/BW/EB 행을 out에 추가. 반환: 추가 행 수
    v4: 머리글(COLSPAN 2단 포함)로 열을 식별해 값을 읽고(회차·비고 열의 숫자·날짜 오인 방지), 열 식별 실패 시 위치 기반 폴백."""
    n0 = len(out)
    for tm in re.finditer(r"<TABLE[^>]*>(.*?)</TABLE>", seg, flags=re.S | re.I):
        lead = (lead_extra + " " + _strip(seg[max(0, tm.start() - 2500):tm.start()]))[-400:]     # 표 앞 제목·기준일·단위(작은 표 포함)
        labels = _labels(pre + " " + _strip(seg[:tm.start()]))
        if labels and not _is_own(labels[-1], own):
            continue                                       # v5: '[영진약품(주)] 미상환 전환사채' — 연결 종속회사 발행분은 제외(메자닌은 별도 기준)
        tbl = tm.group(1)
        trs = re.findall(r"<TR[^>]*>(.*?)</TR>", tbl, flags=re.S | re.I)
        rows = [[_strip(c[2]).replace("\n", " ").strip() for c in CELL_RE.findall(tr)] for tr in trs]
        if not rows:
            continue
        head = " ".join(" ".join(r) for r in rows[:3])
        if "미상환" not in (lead + head) or not re.search(r"전환|행사|교환", head):
            continue
        hdr_only = " ".join(" ".join(r) for r in rows[:2] if not any(DATE_RE.search(c) for c in r))   # 데이터 행(비고의 '행사가액' 등) 제외한 머리글만
        kind = _classify(lead_extra) if lead_extra else None                                             # 1순위: 소제목('미상환 전환사채 발행현황')
        kind = kind or _classify(lead[-80:] + " " + hdr_only)
        if not kind:
            continue
        unit = _unit(lead)
        _bm = re.search(r"기준일\s*[:：]?\s*(20\d{2}\s*[.\-/년]\s*\d{1,2}\s*[.\-/월]\s*\d{1,2})", lead)
        base_dd = _d(_bm.group(1)) if _bm else None           # 2026-12-30 표에 적힌 잔액 기준일(보통 분기말) — 수시공시 반영은 접수일이 아니라 이 날 뒤부터
        colres = _columns(trs)
        cols, nhead = (colres if colres else ([], 0))
        fields = [_field(c) for c in cols] if cols else []
        mapped = bool(cols) and "rem" in fields and "face" in fields
        for ri, cells in enumerate(rows):
            if mapped and ri < nhead:
                continue
            raw = cells
            cells = [c for c in cells if c]
            if len(cells) < 4 or any(k in cells[0] for k in ("합계", "합 계", "종류", "구분")):
                continue
            row = None
            if mapped and len(raw) == len(fields):
                v = {}
                for f, c in zip(fields, raw):
                    if f and f not in v:
                        v[f] = c
                face, rem = _num(v.get("face")), _num(v.get("rem"))
                if face is None and rem is None:
                    continue
                name = (v.get("name") or cells[0]).strip()
                tmc = (v.get("tm") or "").strip()
                if tmc and tmc not in name:
                    name = f"{tmc if '회' in tmc else '제'+tmc+'회'} {name}"
                row = {"kind": kind, "name": name[:80], "isu_dd": _d(v.get("isu")), "exprd_dd": _d(v.get("mtd")),
                       "face_amt": (face or 0) * unit, "cv_rt": _num(v.get("rt")), "cv_prc": _num(v.get("prc")),
                       "remndr_amt": (rem if rem is not None else 0) * unit, "remndr_stock": _num(v.get("stock")),
                       "period": (v.get("period") or "").replace(" ", "") or None}
            else:                                                     # 폴백: 위치 기반(구양식·열 수 불일치)
                dates = [c for c in cells if DATE_RE.search(c) and "~" not in c]
                if len(dates) < 1:
                    continue
                period = next((c for c in cells if "~" in c), None)
                nums = [to_num(c.replace(",", "")) for c in cells if NUM_RE.match(c.replace(" ", "").replace(",", "")) and c not in dates]
                nums = [x for x in nums if x is not None]
                if len(nums) < 3:
                    continue
                if len(nums) >= 5:
                    face, rt, prc, rem, stock = nums[0], nums[1], nums[2], nums[-2], nums[-1]
                elif len(nums) == 4:
                    face, rt, prc, rem, stock = nums[0], None, nums[1], nums[2], nums[3]
                else:
                    face, rt, prc, rem, stock = nums[0], None, None, nums[1], nums[2]
                if rt is not None and rt > 1000:
                    face, rt, prc, rem, stock = nums[0], None, nums[1], nums[-2], nums[-1]
                name = cells[0]
                tm_cell = next((c for c in cells[1:3] if re.search(r"\d+\s*회", c)), None)
                if tm_cell and tm_cell not in name:
                    name = f"{tm_cell} {name}"
                row = {"kind": kind, "name": name[:80], "isu_dd": _d(dates[0]), "exprd_dd": _d(dates[1]) if len(dates) > 1 else None,
                       "face_amt": face * unit, "cv_rt": rt, "cv_prc": prc, "remndr_amt": rem * unit, "remndr_stock": stock, "period": period}
            if row and mapped and own and len(raw) == len(fields):    # v5: 전환대상주식 '영진약품(주)기명식 보통주'처럼 다른 회사 주식이면 제외
                sk = dict(zip(fields, raw)).get("stk_knd") or ""
                m = re.search(r"^(.{2,30}?)(?:\(주\)|㈜|주식회사)", sk.strip())
                if m and not _is_own(m.group(0), own):
                    row = None
            if row and _PREF_RE.search(row["name"]) and "사채" not in row["name"]:   # 2026-11-29 실리콘투 '제21회 기명식 사모 상환전환주식(RCS)' 3,000억이 CB로 잡힘 → 주식(종류주식)은 사채 잔액이 아님
                row["kind"] = "종류주식"
            if row:                                                   # 2026-12-02 에코프로: 연결 표의 '제5회 에코프로비엠무기명식 … 전환사채' — 회차 뒤에 끼인 회사명이 보고 회사와 다르면 종속회사 발행분
                row["issuer"] = _embedded_issuer(row["name"], own)
                row["base_dd"] = base_dd
            if row and not any(r["kind"] == row["kind"] and r["name"] == row["name"] and r["isu_dd"] == row["isu_dd"] for r in out):
                out.append(row)
    return len(out) - n0


def extract_outstanding(xml_text, names=None):
    """정기보고서의 '미상환 전환사채 / 신주인수권부사채 등 / 교환사채 발행현황' 표 → [dict]. 금액은 표 단위(백만원 등)를 원으로 환산.
    v3: 섹션 계층(SECTION-2/3)에 의존하지 않고 소제목 '미상환 … 발행현황' 위치 기준으로 다음 소제목까지의 표를 읽는다.
        (서진시스템 등: '7. 증권의 발행…'이 SECTION-3으로 들어가 있어 SECTION-2 첫 제목 검사에서 통째로 빠지던 문제)"""
    out = []
    own = None
    if names:                                             # 보고 회사 이름 + 증권발행 절의 첫 꼬리표(지배회사가 먼저 나오는 양식)
        m0 = re.search(r"증권의\s*발행", _strip(xml_text))
        first = None
        if m0:
            t0 = _strip(xml_text)[m0.start(): m0.start() + 4000]
            f = _labels(t0)
            first = _norm_co(f[0]) if f else None
        own = {"names": [_norm_co(n) for n in names if n], "first": first}
    titles = [(m.start(), m.end(), _strip(m.group(1)).replace(" ", "")) for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml_text, flags=re.S | re.I)]
    for i, (st, en, title) in enumerate(titles):
        if "미상환" not in title or not re.search(r"전환사채|신주인수권|교환사채", title):
            continue
        nxt = titles[i + 1][0] if i + 1 < len(titles) else min(len(xml_text), en + 60000)
        _parse_tables(xml_text[en:nxt], out, lead_extra=title, own=own, pre=_strip(xml_text[max(0, st - 600):st]))
    if out:
        return out
    for sec in re.findall(r"<SECTION-[23][^>]*>(.*?)</SECTION-[23]>", xml_text, flags=re.S | re.I):   # 구양식·제목 변형 대비 폴백
        m = re.search(r"<TITLE[^>]*>(.*?)</TITLE>", sec, flags=re.S | re.I)
        title = _strip(m.group(1)).replace(" ", "") if m else ""
        if not ("자금조달" in title or "자본금" in title or "증권의발행" in title):
            continue
        _parse_tables(sec, out, own=own)
    return out


# ---------- 2-b) 2026 양식 폴백: 채무증권 발행실적 표(ACODE BSS_PIS_*) + 발행결정 공시 ----------
_PREF_RE = re.compile(r"우선주|상환전환주식|전환상환주식|전환주식|RCPS|\bRCS\b|\bCPS\b", re.I)   # 상환전환우선주 등 종류주식(사채 아님)
_PIS_RE = re.compile(r'A(?:CODE|UNIT)="BSS_PIS_([A-Z]+)"', re.I)


def issue_table_rows(xml_text):
    """'7-1. 증권의 발행을 통한 자금조달 실적'의 채무증권 발행실적 표를 구조화. 셀의 ACODE/AUNIT(BSS_PIS_CMPY·KNN·STC·DAT·MON·RATE·LAS·REC·SUC)로 읽어 열 순서에 의존하지 않음.
    2026년 정기보고서 양식부터 '미상환 전환사채 발행현황' 표가 없어져 CB·BW·EB가 이 표에 '회사채'로만 실리고 전환 조건은 없다(3S·영흥 진단 2026-11-27)."""
    out = []
    for tm in re.finditer(r"<TABLE[^>]*>(.*?)</TABLE>", xml_text, flags=re.S | re.I):
        tbl = tm.group(1)
        if "BSS_PIS_REC" not in tbl.upper():
            continue
        unit = _unit(_strip(xml_text[max(0, tm.start() - 1500):tm.start()]))
        for tr in re.findall(r"<TR[^>]*>(.*?)</TR>", tbl, flags=re.S | re.I):
            v = {}
            for tag, attrs, inner in CELL_RE.findall(tr):
                m = _PIS_RE.search(attrs)
                if m:
                    v[m.group(1).upper()] = _strip(inner).replace("\n", " ").strip()
            if "REC" not in v or "DAT" not in v:
                continue
            out.append({"cmpy": v.get("CMPY", ""), "knd": v.get("KNN", ""), "stc": v.get("STC", ""), "isu": _d(v.get("DAT")),
                        "amt": (_num(v.get("MON")) or 0) * unit, "rate": v.get("RATE", ""), "mtd": _d(v.get("LAS")), "rec": v.get("REC", ""), "unit": unit})
    return out


def _tm_of(name):
    m = re.search(r"(\d{1,3})\s*회", name or "")
    return m.group(1) if m else None


def _dd(a, b):
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except Exception:  # noqa
        return 999


def outstanding_from_issue_table(xml_text, issues, own=None, events=None, rcept_dt=None):
    """발행실적 표의 '미상환' 행을 발행결정 공시(mezz_issue: 납입일·권면총액 일치)와 짝지어 미상환 행 생성.
    잔액: 상환여부 '미상환' → 권면총액, '미상환(일부상환)' → 권면총액 − 보고서 접수일까지의 전환·행사·교환·조기상환 수시공시 합(없으면 주석, 그래도 없으면 NULL = 미확인).
    전환가·청구기간은 발행결정 공시 값(리픽싱은 사이트에서 수시공시로 보정).
    v6-4: 회사명 '당사/-/빈칸'은 자기 발행분으로 간주(펩트론), 같은 날짜 행이 하나뿐이면 금액이 달라도(외화 EB 등) 짝짓되 회차명에 표기(LG화학)."""
    out = []
    used = set()
    tab = [it for it in issue_table_rows(xml_text) if it["isu"]]
    def _own_row(it):                                      # 회사명 칸이 당사/빈칸이거나 보고 회사명과 맞으면 자기 발행분(한글 표기 '에이치디현대' vs 'HD현대' 같은 불일치는 금액 일치 경로에서 구제)
        return not it["cmpy"] or not own or bool(re.fullmatch(r"\s*(당사|본사|회사|당\s*회사|-|㈜|\(주\))?\s*", it["cmpy"])) or _is_own(it["cmpy"], own)
    own_rows = tab
    for it in own_rows:
        rec = it["rec"].replace(" ", "")
        part_ = bool(re.search(r"일부", rec)); open_ = bool(re.search(r"미상환|미전환|미교환|미행사|상환전(?!환)", rec))   # 2026-12-30: '일부상환·일부교환'(HD한국조선해양·DB하이텍·농심 EB)과 '상환전'(삼보산업)을 상환 완료로 보고 잔액 0으로 적던 오류
        settled = not open_ and not part_ and bool(re.search(r"상환|전환|행사|교환|소각", rec))   # 상환·전환 완료 행도 짝지어 잔액 0으로 기록(미확인과 구분)
        if not settled and not open_ and not part_:
            continue
        same_day = sum(1 for x in own_rows if x["isu"] == it["isu"] and _own_row(x))
        for iss in issues:
            if iss["rcept_no"] in used or iss["kind"] not in ("CB", "BW", "EB") or not iss.get("pymd"):
                continue
            if _dd(iss["pymd"], it["isu"]) > 3:
                continue
            face = iss.get("face_amt") or 0
            amt_ok = not (face and it["amt"] and abs(face - it["amt"]) > max(it["unit"], face * 0.01))
            near = bool(face and it["amt"] and abs(face - it["amt"]) <= face * 0.10)      # 환율·수수료 차이(LG화학 외화 EB: 13,945 vs 13,576억)
            if not amt_ok and not (_own_row(it) and same_day == 1 and (near or not it["amt"] or re.search(r"전환|교환|신주|외화|USD|\$", it["knd"] + it["rate"]) or it["amt"] < face * 0.5)):
                continue                                   # 금액 불일치: 자기 발행 행이고 그날 발행 행이 하나뿐이며 10% 이내이거나 외화·메자닌 표시가 있을 때만 허용(납입일+권면총액 일치는 회사명 불문)
            used.add(iss["rcept_no"])
            tag = "" if amt_ok else (f" (발행실적표 금액 {it['amt']/1e8:,.1f}억 기준 — 권면 {face/1e8:,.1f}억과 환산 차이)" if near else f" (발행실적표 금액 {it['amt']/1e8:,.1f}억≠권면 — 외화 등, 권면총액 기준)")
            base = f"제{iss.get('tm')}회 {iss.get('bd_knd') or iss['kind']}" if iss.get("tm") else (iss.get("bd_knd") or iss["kind"])
            if settled:
                out.append({"kind": iss["kind"], "name": (base + f" (발행실적표 '{it['rec']}')")[:80], "isu_dd": iss["pymd"], "exprd_dd": it["mtd"] or iss.get("mtd"), "face_amt": face or None,
                            "cv_rt": iss.get("cv_rt"), "cv_prc": iss.get("cv_prc"), "remndr_amt": 0, "remndr_stock": 0, "period": None})
                break
            partial = "일부" in it["rec"]
            rem = (it["amt"] if (not amt_ok and near) else face) or None    # 10% 이내 차이는 보고서 표 금액(원화 환산)을 잔액으로
            if partial and face:
                tm_ = str(iss.get("tm") or "")
                paid = [e["amount"] for e in (events or []) if str(e.get("round") or "") == tm_ and e.get("kind") in ("전환", "행사", "교환", "상환") and e.get("amount")
                        and (not rcept_dt or (e.get("rcept_dt") or "") <= rcept_dt)]
                rem = max(0, face - sum(paid)) if paid else None
                if rem is None:                            # 주석에서 액면 잔액이 확인되면 채움
                    nr = outstanding_from_notes(xml_text, [iss], events, rcept_dt)
                    if nr and nr[0]["remndr_amt"] is not None:
                        rem = nr[0]["remndr_amt"]
            prc = iss.get("cv_prc")
            nm = base + ((" (일부상환)" if "미상환" in rec else f" (발행실적표 '{it['rec']}')") if partial else "") + tag
            out.append({"kind": iss["kind"], "name": nm[:80], "isu_dd": iss["pymd"], "exprd_dd": it["mtd"] or iss.get("mtd"),
                        "face_amt": face, "cv_rt": iss.get("cv_rt"), "cv_prc": prc,
                        "remndr_amt": rem, "remndr_stock": (round(rem / prc) if rem and prc else None),
                        "period": (f"{iss['cv_bgd']}~{iss.get('cv_edd') or ''}" if iss.get("cv_bgd") else None)})
            break
    return out


# ---------- 2-c) 3차 폴백: 재무제표 주석의 '제N회 … 전환사채' 행(발행실적 표를 비워 둔 회사: 3S·올릭스·KH바텍 2026-11-27/29) ----------
_NOTE_ROW_RE = re.compile(r"제?\s*(\d{1,3})\s*회.*?(전환사채|신주인수권부사채|교환사채)")
_NOTE_KIND_RE = re.compile(r"^\s*(?:미\s*(?:전환|교환|행사)\s*|유동성\s*|비유동\s*|장기\s*|단기\s*)?(전환사채|신주인수권부사채|교환사채)\s*(?:\([^)]*\)|\*\d*|주\d*)?\s*$")   # 유동성 대체 행도 잡아 '기말 0' 판정이 새지 않게   # 회차 없는 '교환사채' 행(단일 발행 회사·증감표)
_CUR_COL_RE = re.compile(r"당\S{0,3}기말|당기말|당반기|당분기|보고기간\s*종료일|당기$|기말잔액|^기말$|미(?:전환|교환|행사)")


def notes_segment(xml_text):
    """별도 재무제표 주석 구간(없으면 연결 주석). (start, end) 문자 위치"""
    titles = [(m.start(), m.end(), _strip(m.group(1)).replace(" ", "")) for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml_text, flags=re.S | re.I)]
    cand = [i for i, t in enumerate(titles) if re.search(r"재무제표주석", t[2]) and "연결" not in t[2]] or \
           [i for i, t in enumerate(titles) if re.search(r"재무제표주석", t[2])]
    if not cand:
        return None
    i0 = cand[0]
    end = len(xml_text)
    for st, en, t in titles[i0 + 1:]:
        if re.match(r"^\d+\.?(배당|증권의발행|기타재무|재무제표$|연결재무제표$)", t) or re.match(r"^(IV|Ⅳ|V|Ⅴ|VI|Ⅵ)\.", t):
            end = st
            break
    return titles[i0][1], end


def _row_val(hdr, cells, cur_idx):
    """당기말/기말 열의 값. 머리글이 여러 줄(colspan)이라 칸 수가 다르면, 그 열이 머리글 마지막이면 행의 마지막 숫자칸을 쓴다. '-'는 0."""
    if cur_idx is None:
        return None
    pick = None
    if len(cells) == len(hdr) and cur_idx < len(cells):
        pick = cells[cur_idx]
    elif cur_idx == len(hdr) - 1 and cells:
        pick = cells[-1]
    elif cur_idx < len(cells):
        pick = cells[cur_idx]
    if pick is None:
        return None
    if re.fullmatch(r"\s*[-–—]?\s*", pick):
        return 0.0
    return _num(pick)


_ADJ_RE = re.compile(r"(전환|교환|신주인수)권\s*조정|사채\s*할인\s*발행\s*차금|할인발행차금")
_PREM_RE = re.compile(r"상환\s*할증금")
_TOTAL_RE = re.compile(r"^\s*(합\s*계|소\s*계|차감\s*잔액|장부\s*금액|장부\s*가액|순\s*액|계)\s*$|(전환사채|교환사채|신주인수권부사채)\s*(의)?\s*(차감\s*잔액|장부\s*금액|장부\s*가액|순액)")


def notes_mezz_rows(xml_text):
    """주석 표에서 메자닌 행의 당기말(기말) 금액 → [{tm(회차 또는 None), kind, val(원), face_col, unit, roll, ident, derived}]
    face_col: 열 머리글이 액면·권면·미전환/미교환이라 액면 잔액으로 볼 수 있는지.
    roll: 기초→기말 증감표(전기 표가 같은 모양으로 뒤따르므로 종류별 첫 표만 당기로 취급).
    ident: 같은 표에 '권조정/할인차금' 행과 '합계/장부금액' 행이 있고 base == 합계 + |조정| 이면 base가 액면이라는 회계 항등식 근거.
    derived: 표에 액면 행은 없고 '장부금액(차감잔액)'과 '권조정' 행만 있어 액면 = 장부금액 + |조정| 으로 복원한 값(테크윙).
    회차 없는 '전환사채/교환사채' 행(증감표·단일 발행사)은 tm=None으로 돌려주고, 호출 측이 발행 회차가 하나뿐이거나 기말 0일 때만 쓴다."""
    seg = notes_segment(xml_text)
    if not seg:
        return []
    out = []
    body = xml_text[seg[0]:seg[1]]
    for tm in re.finditer(r"<TABLE[^>]*>(.*?)</TABLE>", body, flags=re.S | re.I):
        tbl = tm.group(1)
        if not re.search(r"전환사채|신주인수권부사채|교환사채", tbl):
            continue
        unit = _unit(_strip(body[max(0, tm.start() - 1500):tm.start()]))
        trs = re.findall(r"<TR[^>]*>(.*?)</TR>", tbl, flags=re.S | re.I)
        rows = [[_strip(c[2]).replace("\n", " ").strip() for c in CELL_RE.findall(tr)] for tr in trs]
        if len(rows) < 2:
            continue
        hdr = rows[0]
        hdr_n = [h.replace(" ", "") for h in hdr]
        cur_idx = next((i for i, h in enumerate(hdr_n) if _CUR_COL_RE.search(h)), None)
        roll = any(re.search(r"기초", h) for h in hdr_n)
        if cur_idx is None and len(hdr) == 2 and re.search(r"공시금액|금액|당\S*기", hdr_n[1] or ""):
            cur_idx = 1                                      # 2열 표('구분','공시금액')
        face_col = bool(cur_idx is not None and re.search(r"액면|권면|발행금액|발행가액|미전환|미교환|미행사", hdr_n[cur_idx])) or \
                   any(re.search(r"액면|권면", h) for h in hdr_n)
        base_rows, adj, prem, total, total_kind = [], 0.0, 0.0, None, None
        for cells in rows[1:]:
            if not cells:
                continue
            lab = cells[0]
            m = next((_NOTE_ROW_RE.search(c) for c in cells[:2] if _NOTE_ROW_RE.search(c)), None)
            tm_ = None
            if m:
                kind, tm_ = _classify(m.group(2)), m.group(1)
            else:
                mk = _NOTE_KIND_RE.match(lab)
                mt = _TOTAL_RE.search(lab)
                if _ADJ_RE.search(lab):
                    v = _row_val(hdr, cells, cur_idx)
                    adj += abs(v) if v else 0
                    continue
                if _PREM_RE.search(lab):
                    v = _row_val(hdr, cells, cur_idx)
                    prem += abs(v) if v else 0
                    continue
                if mt and not mk:
                    v = _row_val(hdr, cells, cur_idx)
                    if v is not None:
                        total = v
                        if mt.group(2):
                            total_kind = _classify(mt.group(2))
                    continue
                if not mk:
                    continue
                kind = _classify(mk.group(1))
            val = _row_val(hdr, cells, cur_idx)
            if val is None and tm_:
                nums = [_num(c) for c in cells[1:] if _num(c) is not None and not DATE_RE.search(c)]
                nums = [x for x in nums if x >= 1000]
                val = nums[0] if nums else None
            if val is None or val < 0 or (val == 0 and tm_):
                continue
            base_rows.append({"tm": tm_, "kind": kind, "val": val * unit, "face_col": face_col, "unit": unit, "cur": cur_idx is not None, "roll": roll, "ident": False, "derived": False})
        tol = unit
        for r in base_rows:
            if total is not None and adj and abs(r["val"] - (total + adj - prem) * unit) <= tol:
                r["ident"] = True                            # base = 장부금액 + 조정 → base는 액면
        if base_rows and total is not None and adj and abs(sum(r["val"] for r in base_rows) - (total + adj - prem) * unit) <= tol * len(base_rows):
            for r in base_rows:
                r["ident"] = True                            # 여러 회차 합 = 장부금액 + 조정(EDGC 7·10회)
        out.extend(base_rows)
        if not base_rows and total and adj and total_kind:  # 장부금액·조정만 있는 표 → 액면 = 장부금액 + |조정|
            out.append({"tm": None, "kind": total_kind, "val": (total + adj - prem) * unit, "face_col": False, "unit": unit, "cur": True, "roll": roll, "ident": False, "derived": True})
    return out


def _grade(n, face, paid):
    """주석 행이 액면 잔액이라는 근거 등급: 3 권면총액 일치(증감표 제외), 2 액면 열/항등식/장부가+조정, 1 수시공시 차감 일치, 0 불명"""
    tol = max(n["unit"], face * 0.001)
    if face and not n.get("roll") and not n.get("derived") and abs(n["val"] - face) <= tol:
        return 3, face, "주석 기준"
    if n["face_col"]:
        return 2, n["val"], "주석 액면 기준"
    if n.get("ident"):
        return 2, n["val"], "주석 액면 기준(장부가+조정 일치)"
    if n.get("derived"):
        return 2, n["val"], "주석 장부가+조정 합산"
    if face and n.get("roll") and abs(n["val"] - face) <= tol:
        return 2, face, "주석 증감표 기말 = 권면"
    if face and paid and abs(n["val"] - (face - paid)) <= tol:
        return 1, face - paid, "주석·수시공시 기준"
    return 0, None, f"주석 금액 {n['val']/1e8:,.1f}억(액면·장부가 불명)"


def outstanding_from_notes(xml_text, issues, events=None, rcept_dt=None, notes=None):
    """주석 행을 발행결정(회차·종류)과 짝지어 미상환 행 생성. 잔액 채택 기준(추정 금지):
    ① 주석 금액 == 권면총액(미전환) ② 열 머리글이 액면·권면·미전환 ③ 권면총액 − 접수일까지의 수시공시 합 == 주석 금액. 그 외(장부가 가능성) → 잔액 NULL + 회차명에 주석 금액 표기.
    회차 없는 행: 그 종류의 발행 회차가 하나뿐이면 그 회차로, 기말 0이면 그 종류 전 회차를 잔액 0(상환·전환 완료)으로."""
    out = []
    notes = notes_mezz_rows(xml_text) if notes is None else notes
    if not notes:
        return out
    mz = [i for i in issues if i["kind"] in ("CB", "BW", "EB")]
    by_kind = {}
    for i in mz:
        by_kind.setdefault(i["kind"], []).append(i)
    for iss in mz:
        face = iss.get("face_amt") or 0
        tm_ = str(iss.get("tm") or "")
        paid = sum(e["amount"] for e in (events or []) if str(e.get("round") or "") == tm_ and e.get("kind") in ("전환", "행사", "교환", "상환") and e.get("amount")
                   and (not rcept_dt or (e.get("rcept_dt") or "") <= rcept_dt))
        first_roll = next((id(n) for n in notes if n.get("roll") and n["kind"] == iss["kind"]), None)
        notes_k = [n for n in notes if not n.get("roll") or id(n) == first_roll or n["tm"]]      # 증감표는 종류별 첫 표(당기)만
        cands = [n for n in notes_k if n["tm"] and n["tm"] == tm_ and n["kind"] == iss["kind"] and (not face or n["val"] <= face * 1.001)]
        single = len(by_kind[iss["kind"]]) == 1
        kind_rows = [n for n in notes_k if n["tm"] is None and n["kind"] == iss["kind"] and n["cur"]]
        if not cands and single:
            cands = [n for n in kind_rows if n["val"] > 0 and (not face or n["val"] <= face * 1.001)]
        if not cands:
            if kind_rows and all(n["val"] == 0 for n in kind_rows):        # 증감표 기말 0 → 그 종류 전부 상환·전환 완료
                rem, how = 0, "주석 기말잔액 0 — 상환·전환 완료"
            else:
                continue
        else:
            g = max((_grade(n, face, paid) for n in cands), key=lambda x: x[0])
            rem, how = g[1], g[2]
        prc = iss.get("cv_prc")
        nm = f"제{tm_}회 {iss.get('bd_knd') or iss['kind']} ({how})" if tm_ else f"{iss.get('bd_knd') or iss['kind']} ({how})"
        out.append({"kind": iss["kind"], "name": nm[:80], "isu_dd": iss.get("pymd"), "exprd_dd": iss.get("mtd"),
                    "face_amt": face or None, "cv_rt": iss.get("cv_rt"), "cv_prc": prc,
                    "remndr_amt": rem, "remndr_stock": (round(rem / prc) if rem and prc else (0 if rem == 0 else None)),
                    "period": (f"{iss['cv_bgd']}~{iss.get('cv_edd') or ''}" if iss.get("cv_bgd") else None)})
    # 발행결정 공시가 DB에 없는(3년 넘은) 회차라도 주석에 회차·액면 근거(액면 열·항등식·장부가+조정)가 있으면 행 생성(EDGC 7·8·10회 2026-11-29)
    have = {(i["kind"], str(i.get("tm") or "")) for i in mz}
    seen = set()
    for n in notes:
        if not n["tm"] or (n["kind"], n["tm"]) in have or (n["kind"], n["tm"]) in seen or n["val"] <= 0:
            continue
        if not (n["face_col"] or n.get("ident") or n.get("derived")):
            continue
        seen.add((n["kind"], n["tm"]))
        how = "주석 액면 기준" if n["face_col"] else ("주석 액면 기준(장부가+조정 일치)" if n.get("ident") else "주석 장부가+조정 합산")
        out.append({"kind": n["kind"], "name": f"제{n['tm']}회 {n['kind']} ({how}·발행결정 공시 미보유)"[:80], "isu_dd": None, "exprd_dd": None,
                    "face_amt": None, "cv_rt": None, "cv_prc": None, "remndr_amt": n["val"], "remndr_stock": None, "period": None})
    return out


def _issues_events(con, corp_code):
    issues = [dict(r) for r in con.execute("SELECT * FROM mezz_issue WHERE corp_code=? AND kind IN ('CB','BW','EB')", (corp_code,))]
    try:
        events = [dict(r) for r in con.execute("SELECT rcept_no, rcept_dt, kind, round, amount, report_nm FROM mezz_event WHERE corp_code=?", (corp_code,))]
        import mezz_ledger as _ml                          # 2026-12-30 취득·매도·전환·행사 금액은 원장(정정·철회 제외, 효력일 기준)으로 대체. 원장이 아직 안 읽은 옛 공시만 mezz_event 값을 씀
        led = _ml.events_of(con, corp_code)
        seen = {e["rcept_no"] for e in led}
        events = [e for e in events if e["rcept_no"] not in seen] + \
                 [{"rcept_no": e["rcept_no"], "rcept_dt": e["eff_dt"], "kind": "상환" if e["act"] == "취득" else e["act"], "round": e["round"], "amount": e["amount"], "report_nm": e["report_nm"]}
                  for e in _ml.active([x for x in led if x["ok"] and not x["ccy"]]) if e["act"] not in ("잔액", "매도") and e["amount"] and not (e["act"] == "행사" and e["bond"] == "BW")]
        for e in events:                                   # DART 목록의 접수일은 'YYYYMMDD' → 보고서 날짜(YYYY-MM-DD)와 비교하려면 통일(2026-11-29 버그: 문자열 비교가 항상 어긋났음)
            d = (e.get("rcept_dt") or "").replace("-", "")
            if len(d) == 8:
                e["rcept_dt"] = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    except Exception:  # noqa
        events = []
    return issues, events


def fetch_outstanding(con, corp_code):
    rcept, nm = latest_periodic_report(corp_code)
    if not rcept:
        # 2026-11-29 전수점검 3차: 400사 중 136사가 정기보고서 없음(비상장)인데 기록이 없어 매 청크마다 다시 후보에 들어가 DART 1회씩 낭비 → '없음'도 점검 결과로 남김(rcept_no '' · 사이트는 '정기보고서 없음'으로 표시)
        con.execute("INSERT OR REPLACE INTO mezz_checked VALUES (?,?,?,?)", (corp_code, "", f"정기보고서 없음#v{PARSER_VER}", now()))
        con.commit()
        return 0
    checked = con.execute("SELECT report_nm FROM mezz_checked WHERE corp_code=? AND rcept_no=?", (corp_code, rcept)).fetchone()
    if checked and (checked[0] or "").endswith(f"#v{PARSER_VER}"):
        return -1                                          # 이미 이 보고서를 현재 파서로 처리함
    xml = fetch_document_xml(rcept)
    nmr = con.execute("SELECT corp_name, corp_name_full FROM company WHERE corp_code=?", (corp_code,)).fetchone()
    names = [x for x in (nmr or []) if x]
    rows = extract_outstanding(xml, names=names)
    global _CO_NAMES
    if _CO_NAMES is None:                                  # 회차명에 끼인 회사명 검증용(DB의 회사명과 맞을 때만 종속회사 발행으로 확정)
        _CO_NAMES = {_norm_co(r[0]) for r in con.execute("SELECT corp_name FROM company") if r[0]} | {_norm_co(r[0]) for r in con.execute("SELECT corp_name_full FROM company") if r[0]}
    for r in rows:
        iss_nm = r.get("issuer")
        if iss_nm and _norm_co(iss_nm) not in _CO_NAMES and not re.search(r"(비엠|머티|에너지|홀딩스|케미칼|건설|산업|전자|제약|바이오|테크|솔루션|시스템|파트너스|캐피탈|투자|개발|물산|중공업)$", iss_nm):
            r["issuer"] = None                             # DB에 없는 낱말(예: '국내')은 회사명으로 보지 않음
    src = nm
    issues, events = _issues_events(con, corp_code)
    import mezz_ledger as _ml
    rep_dd = _ml.report_end(nm) or f"{rcept[:4]}-{rcept[4:6]}-{rcept[6:8]}"   # 2026-12-30: 잔액은 분기말 기준이므로 '일부상환' 차감도 분기말까지만(접수일까지 빼면 화면에서 한 번 더 빠짐)
    if rows and issues:                                    # 2026-12-02 HLB생명과학: 미상환 CB 표만 있고 EB 표가 없어 EB 15·16회가 '미확인'으로 남음 → 표에 없는 종류만 발행실적표(상환여부)로 보강
        have_kinds = {r["kind"] for r in rows}
        miss_iss = [i for i in issues if i["kind"] in ("CB", "BW", "EB") and i["kind"] not in have_kinds]
        if miss_iss:
            rd = rep_dd
            extra = outstanding_from_issue_table(xml, miss_iss, own={"names": [_norm_co(n) for n in names], "first": None}, events=events, rcept_dt=rd)
            if extra:
                rows.extend(extra)
                src = f"{nm} ※{'·'.join(sorted({r['kind'] for r in extra}))}는 발행실적표 상환여부 기준"
    if not rows:                                           # v6: 2026 양식(미상환 CB 표 없음) → 발행실적 표 상환여부 + 발행결정 공시로 복원
        if issues:
            rd = rep_dd
            rows = outstanding_from_issue_table(xml, issues, own={"names": [_norm_co(n) for n in names], "first": None}, events=events, rcept_dt=rd)
            if rows:
                src = f"{nm} ※발행실적표 상환여부 기준"
            else:                                          # 발행실적 표를 비워 둔 회사(3S·올릭스) → 주석의 '제N회 전환사채' 행
                rows = outstanding_from_notes(xml, issues, events, rd)
                if rows:
                    src = f"{nm} ※재무제표 주석 기준"
        else:                                              # 발행결정이 DB에 없는 회사(3년 넘은 CB만 남은 경우, 2026-11-29 전수점검): 발행실적표의 종류 표기 + 주석 액면 근거만으로
            rd = rep_dd
            own = {"names": [_norm_co(n) for n in names], "first": None}
            for it in issue_table_rows(xml):
                if not it["isu"] or "미상환" not in it["rec"].replace(" ", "") or not re.search(r"전환|교환|신주인수", it["knd"]):
                    continue
                if it["cmpy"] and not (re.fullmatch(r"\s*(당사|본사|회사|-)?\s*", it["cmpy"]) or _is_own(it["cmpy"], own)):
                    continue
                k = _classify(it["knd"])
                if not k or (_PREF_RE.search(it["knd"]) and "사채" not in it["knd"]):   # 채무증권 표에 종류주식이 섞일 일은 없지만 '상환전환우선주' 류는 사채가 아니므로 제외
                    continue
                rows.append({"kind": k, "name": f"{it['knd'][:30]} {it['isu']} (발행실적표 '{it['rec']}'·발행결정 공시 미보유)"[:80], "isu_dd": it["isu"], "exprd_dd": it["mtd"],
                             "face_amt": it["amt"] or None, "cv_rt": None, "cv_prc": None,
                             "remndr_amt": (it["amt"] or None) if "일부" not in it["rec"] else None, "remndr_stock": None, "period": None})
            if rows:
                src = f"{nm} ※발행실적표 상환여부 기준"
            else:
                rows = outstanding_from_notes(xml, [], events, rd)
                if rows:
                    src = f"{nm} ※재무제표 주석 기준"
    # 보고서 기준일 이후 납입된 발행결정(아직 어느 표에도 없음) → 발행결정 권면총액 기준, 납입 예정이면 잔액 미기재
    rd0 = f"{rcept[:4]}-{rcept[4:6]}-{rcept[6:8]}"
    _m = re.search(r"\((\d{4})\.(\d{2})\)", nm or "")
    rep_end = f"{_m.group(1)}-{_m.group(2)}-31" if _m else rd0          # 보고서 기준 월말
    got = {(r["kind"], str(_tm_of(r["name"]) or "")) for r in rows}
    wd = {str(e.get("round") or "") for e in events if e.get("kind") == "철회" and e.get("round")}
    wd_keys = set()
    for e in events:                                       # 회차를 못 읽은 철회 공시: 제목의 종류(전환→CB·신주인수권→BW·교환→EB)로, 철회일 이전 가장 최근 발행결정에 귀속(태광산업·형지I&C 2026-11-29)
        if e.get("kind") != "철회" or e.get("round"):
            continue
        k = _classify(e.get("report_nm") or "")
        prior = [i for i in issues if i["kind"] == k and (i.get("bddd") or i.get("pymd") or "") <= (e.get("rcept_dt") or "")]
        if prior:
            latest = max(prior, key=lambda i: i.get("bddd") or i.get("pymd") or "")
            redo = [i for i in issues if i["kind"] == k and str(i.get("tm") or "") == str(latest.get("tm") or "") and i["rcept_no"] != latest["rcept_no"]
                    and (i.get("bddd") or i.get("pymd") or "") > (e.get("rcept_dt") or "")]
            if redo:                                       # 같은 회차를 철회 뒤 다시 결의(형지I&C 10회) → 회차명이 같아 0으로 덮이면 안 되므로 보류
                continue
            wd_keys.add((latest["kind"], str(latest.get("tm") or ""), latest["rcept_no"]))
    for iss in issues:                                     # 발행결정 철회 공시(수시공시 스캔)가 있는 회차 → 잔액 0 '발행 철회'
        key = (iss["kind"], str(iss.get("tm") or ""))
        hit = (iss.get("tm") and str(iss["tm"]) in wd) or (key[0], key[1], iss["rcept_no"]) in wd_keys
        if key in got or not hit:
            continue
        got.add(key)
        rows.append({"kind": iss["kind"], "name": (f"제{iss.get('tm')}회 {iss.get('bd_knd') or iss['kind']} (발행 철회 공시)")[:80],
                     "isu_dd": iss.get("pymd"), "exprd_dd": iss.get("mtd"), "face_amt": iss.get("face_amt") or None, "cv_rt": iss.get("cv_rt"), "cv_prc": iss.get("cv_prc"),
                     "remndr_amt": 0, "remndr_stock": 0, "period": None})
        if "※" not in src:
            src = f"{nm} ※발행결정 공시 기준"
    for iss in [dict(r) for r in con.execute("SELECT * FROM mezz_issue WHERE corp_code=? AND kind IN ('CB','BW','EB') AND pymd > ?", (corp_code, rep_end))]:
        key = (iss["kind"], str(iss.get("tm") or ""))
        if key in got:
            continue
        face = iss.get("face_amt") or 0
        issued = (iss["pymd"] or "") <= now()[:10]
        rows.append({"kind": iss["kind"], "name": (f"제{iss.get('tm')}회 {iss.get('bd_knd') or iss['kind']}" + (" (보고서 이후 발행 — 발행결정 권면 기준)" if issued else " (납입 예정)"))[:80],
                     "isu_dd": iss["pymd"], "exprd_dd": iss.get("mtd"), "face_amt": face or None, "cv_rt": iss.get("cv_rt"), "cv_prc": iss.get("cv_prc"),
                     "remndr_amt": (face or None) if issued else None, "remndr_stock": (round(face / iss["cv_prc"]) if issued and face and iss.get("cv_prc") else None),
                     "period": (f"{iss['cv_bgd']}~{iss.get('cv_edd') or ''}" if iss.get("cv_bgd") else None)})
        if rows and "※" not in src and len(rows) == 1:
            src = f"{nm} ※발행결정 공시 기준"
    print(f"[mezz] {names[0] if names else corp_code}({corp_code}) {nm}: {len(rows)}행"
          + (f" · {src.split('※')[-1]}" if "※" in src else "")
          + (" · " + "; ".join(f"{r['kind']}{r['name'][:14]} {(r['remndr_amt'] or 0)/1e8:,.1f}억" + ("" if r["remndr_amt"] is not None else "(미기재)") for r in rows[:4]) if rows else ""), flush=True)
    con.execute("DELETE FROM mezz_outstanding WHERE corp_code=?", (corp_code,))
    for r in rows:
        con.execute("""INSERT INTO mezz_outstanding (corp_code, rcept_no, report_nm, kind, name, isu_dd, exprd_dd, face_amt, cv_rt, cv_prc,
                       remndr_amt, remndr_stock, period, fetched_at, issuer, base_dd) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (corp_code, rcept, src, r["kind"], r["name"], r["isu_dd"], r["exprd_dd"], r["face_amt"], r["cv_rt"], r["cv_prc"],
                     r["remndr_amt"], r["remndr_stock"], r["period"], now(), r.get("issuer"), r.get("base_dd") or rep_dd))
    con.execute("INSERT OR REPLACE INTO mezz_checked VALUES (?,?,?,?)", (corp_code, rcept, f"{nm}#v{PARSER_VER}", now()))
    con.commit()
    return len(rows)


def run(corp_codes=None, years=3, new_only=False, issues=True, budget_sec=None):
    """issues=False: 발행결정 API(회사당 4~5회)를 건너뛰고 미상환 현황만(회사당 2회) 다시 읽는다 — v6 재파싱용.
    budget_sec: 시간 예산(초). 2026-11-30: v6 승격(11-27) 뒤 catchup이 매일 밤 mezz 단계에서만 200분을 다 쓰고 강제 종료(exit 137)돼
    biz·summarize·rating·fin·quarters가 사흘째 미실행 → 예산 안에서만 돌고, 미상환 잔액 보유사·발행결정 보유사를 먼저 본다(잔액 최우선)."""
    import time as _time
    t0 = _time.time()
    con = connect()
    cs = [r[0] for r in con.execute("SELECT corp_code FROM company ORDER BY corp_name")]
    if corp_codes:
        cs = [c for c in cs if c in corp_codes]
    if new_only:
        done = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_checked WHERE report_nm LIKE ?", (f"%#v{PARSER_VER}",))}
        cs = [c for c in cs if c not in done]
        print(f"[mezz] --new-only: 미수집 {len(cs)}사", flush=True)
    held = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_outstanding WHERE COALESCE(remndr_amt,0) > 0")}
    has_iss = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM mezz_issue WHERE kind IN ('CB','BW','EB')")}
    listed = {r[0] for r in con.execute("SELECT corp_code FROM company WHERE COALESCE(market,'') IN ('KOSDAQ','KOSPI','KONEX')")}
    cs.sort(key=lambda c: (0 if c in held else 1, 0 if c in has_iss else 1, 0 if c in listed else 1))   # 잔액 보유 → 발행결정 보유 → 상장 → 나머지(순서는 안정 정렬로 회사명순 유지)
    if budget_sec:
        print(f"[mezz] 시간 예산 {int(budget_sec // 60)}분 · 우선 대상: 잔액 보유 {sum(1 for c in cs if c in held)}사 · 발행결정 보유 {sum(1 for c in cs if c in has_iss and c not in held)}사", flush=True)
    iss = outs = 0
    conn_fail = 0                                          # 연속 연결 실패(ConnectTimeout 등) — 5회면 DART 장애로 보고 단계 종료(2026-11-29 밤 3시간 무진행)
    recent = {r[0] for r in con.execute("SELECT corp_code FROM fetch_log WHERE job='mezz_issue' AND status='ok' AND at >= date('now','-30 days')")}   # 2026-12-01: 7→30일(신규 발행결정은 delta가 당일 수집) — v6 재파싱 회사당 20초→7초
    for i, cc in enumerate(cs, 1):
        if budget_sec and _time.time() - t0 > budget_sec:
            print(f"[mezz] 시간 예산 소진 — {i - 1}/{len(cs)}에서 중단(남은 {len(cs) - i + 1}사는 다음 실행)", flush=True)
            break
        if issues and cc not in recent:                    # 발행결정 API 4종은 7일 내 조회했으면 생략(한도 절약)
            try:
                iss += fetch_issue_decisions(con, cc, years)
                log(con, cc, "mezz_issue", "ok")
            except Exception as e:  # noqa
                log(con, cc, "mezz_issue", "fail", e)
                if "한도" in str(e):
                    print(f"[mezz] DART 일일 한도 도달 — {i}/{len(cs)}에서 중단(내일 --new-only로 이어서)", flush=True)
                    break
                if "연결 실패" in str(e) or "HTTP 실패" in str(e):
                    conn_fail += 1
                    if conn_fail >= 5:
                        print(f"[mezz] DART 연결 실패 5회 연속 — {i}/{len(cs)}에서 중단(장애로 판단, 다음 실행에 이어서)", flush=True)
                        break
                    continue
        try:
            n = fetch_outstanding(con, cc)
            if n > 0:
                outs += 1
            log(con, cc, "mezz", "ok", n)
            conn_fail = 0
        except Exception as e:  # noqa
            log(con, cc, "mezz", "fail", e)
            if "한도" in str(e):
                print(f"[mezz] DART 일일 한도 도달 — {i}/{len(cs)}에서 중단(내일 --new-only로 이어서)", flush=True)
                break
            if "연결 실패" in str(e) or "HTTP 실패" in str(e):
                conn_fail += 1
                if conn_fail >= 5:
                    print(f"[mezz] DART 연결 실패 5회 연속 — {i}/{len(cs)}에서 중단(장애로 판단, 다음 실행에 이어서)", flush=True)
                    break
        if i % 100 == 0:
            print(f"[mezz] {i}/{len(cs)}, 발행결정 {iss}건, 미상환 보유 {outs}사", flush=True)
    log(con, "-", "mezz", "ok", f"{len(cs)} companies / issues {iss} / outstanding {outs}")
    return con


def debug(con, stock_codes):
    """특정 종목의 미상환 표 추출 진단: 어떤 정기보고서를 골랐는지, 섹션 후보·추출 행 수를 출력하고 강제 재추출"""
    for sc in stock_codes:
        row = con.execute("SELECT corp_code, corp_name FROM company WHERE stock_code=?", (sc,)).fetchone()
        if not row:
            print(f"[mezz-debug] {sc}: company 없음"); continue
        cc, nm = row["corp_code"], row["corp_name"]
        rcept, rnm = latest_periodic_report(cc)
        print(f"[mezz-debug] {nm}({sc}) 최신 정기보고서: {rnm} rcept={rcept}")
        if not rcept:
            continue
        xml = fetch_document_xml(rcept)
        print(f"[mezz-debug]   원문 {len(xml):,}자 · 단위 추정: {_unit(xml) if '_unit' in globals() else '-'}")
        titles = re.findall(r"<TITLE[^>]*>(.*?)</TITLE>", xml, flags=re.S | re.I)
        hits = [re.sub(r"<[^>]+>", "", t).strip() for t in titles if re.search(r"자금조달|자본금|증권의\s*발행|미상환|전환사채|신주인수권", t)]
        print(f"[mezz-debug]   관련 제목 {len(hits)}개: {hits[:8]}")
        for kw in ("미상환", "전환사채", "신주인수권부사채", "교환사채"):
            print(f"[mezz-debug]   '{kw}' 출현 {xml.count(kw)}회")
        rows = extract_outstanding(xml)
        print(f"[mezz-debug]   추출 행 {len(rows)}: {[(r['kind'], r['name'], r['remndr_amt']) for r in rows][:6]}")
        tab = issue_table_rows(xml)
        tsel = [t for t in tab if "미상환" in t["rec"] or re.search(r"전환|교환|신주", t["knd"])] or tab
        print(f"[mezz-debug]   발행실적표(BSS_PIS) {len(tab)}행(미상환·메자닌 {len(tsel)}): " + " | ".join(f"{t['cmpy']}/{t['knd']}/{t['isu']}/{t['amt']/1e8:,.1f}억/{t['rate'][:12]}/{t['rec']}" for t in tsel[:20]), flush=True)
        issues, events = _issues_events(con, cc)
        print(f"[mezz-debug]   발행결정 {len(issues)}건: " + " | ".join(f"{i['kind']}{i.get('tm')}회 {i.get('pymd')} {(i.get('face_amt') or 0)/1e8:,.1f}억" for i in issues[:8]), flush=True)
        for i in issues[:8]:
            near = [t for t in tab if t["isu"] and i.get("pymd") and _dd(i["pymd"], t["isu"]) <= 15]
            print(f"[mezz-debug]     {i['kind']}{i.get('tm')}회 납입일 ±15일 표 행 {len(near)}: " + " | ".join(f"{t['cmpy'][:14]}/{t['knd'][:10]}/{t['isu']}/{t['amt']/1e8:,.1f}억/{t['rate'][:10]}/{t['rec']}" for t in near[:6]), flush=True)
        fb = outstanding_from_issue_table(xml, issues, own={"names": [_norm_co(nm)], "first": None}, events=events, rcept_dt=f"{rcept[:4]}-{rcept[4:6]}-{rcept[6:8]}")
        print(f"[mezz-debug]   v6 폴백 행 {len(fb)}: {[(r['kind'], r['name'], r['remndr_amt'], r['cv_prc']) for r in fb]}", flush=True)
        nseg = notes_segment(xml)
        nrows = notes_mezz_rows(xml)
        print(f"[mezz-debug]   주석 구간 {nseg} · 주석 메자닌 행 {len(nrows)}: {[(n['tm'], n['kind'], round(n['val']/1e8,2), n['face_col']) for n in nrows[:10]]}", flush=True)
        if nseg and not nrows:                               # 주석에서 행을 못 찾으면 표 머리글·첫 행을 덤프(올릭스 2026-11-27)
            body = xml[nseg[0]:nseg[1]]; k = 0
            for tm in re.finditer(r"<TABLE[^>]*>(.*?)</TABLE>", body, flags=re.S | re.I):
                if not re.search(r"전환사채|신주인수권부사채|교환사채", tm.group(1)):
                    continue
                trs = re.findall(r"<TR[^>]*>(.*?)</TR>", tm.group(1), flags=re.S | re.I)
                deep = bool(re.search(r"내역|상세|발행조건|발행사항|교환사채의|전환사채의|신주인수권부사채의", _strip(tm.group(1))[:400]))   # 내역 표는 깊게(12행·40자) 덤프
                rws = [[_strip(c[2]).replace("\n", " ").strip()[:40 if deep else 30] for c in CELL_RE.findall(tr)] for tr in trs[:12 if deep else 4]]
                print(f"[mezz-debug]   주석표@{tm.start()} 단위 {_unit(_strip(body[max(0, tm.start()-1500):tm.start()]))}{' [내역]' if deep else ''}: {rws}", flush=True)
                if deep and len(trs) <= 2:                   # 제목만 있는 stub 표 → 바로 다음 표를 덤프(XBRL은 제목·단위·본표가 분리됨)
                    nx = re.search(r"<TABLE[^>]*>(.*?)</TABLE>", body[tm.end():], flags=re.S | re.I)
                    if nx:
                        trs2 = re.findall(r"<TR[^>]*>(.*?)</TR>", nx.group(1), flags=re.S | re.I)
                        rws2 = [[_strip(c[2]).replace("\n", " ").strip()[:40] for c in CELL_RE.findall(tr)] for tr in trs2[:14]]
                        print(f"[mezz-debug]   ↳다음표@{tm.end()+nx.start()}: {rws2}", flush=True)
                k += 1
                if k >= 12:
                    break
        fb3 = outstanding_from_notes(xml, issues, events, f"{rcept[:4]}-{rcept[4:6]}-{rcept[6:8]}", notes=nrows)
        print(f"[mezz-debug]   주석 폴백 행 {len(fb3)}: {[(r['kind'], r['name'], r['remndr_amt']) for r in fb3]}", flush=True)
        # 2026-11-27 진단: 2026년 정기보고서 양식에서 '미상환 전환사채 발행현황' 제목(TITLE)이 사라짐 → 전환·교환·신주인수권 문구가 나오는 자리(직전 제목·문단/표 머리)를 덤프
        tpos = [(m.start(), _strip(m.group(1)).replace("\n", " ").strip()) for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml, flags=re.S | re.I)]
        seen = 0
        for m in re.finditer(r"<(P|TH|TD|TE)[^>]*>(.*?)</\1>", xml, flags=re.S | re.I):
            txt = _strip(m.group(2)).replace("\n", " ").strip()
            if not re.search(r"전환사채|교환사채|신주인수권부사채", txt) or len(txt) > 160:
                continue
            prev_t = [t for pos, t in tpos if pos < m.start()]
            print(f"[mezz-debug]   @{m.start()} <{m.group(1)}> 「{txt[:120]}」 ← 제목 {prev_t[-1][:40] if prev_t else '-'}", flush=True)
            seen += 1
            if seen >= 30:
                break
        # 원문 구조 덤프: '미상환 전환사채 발행현황' 제목 뒤 첫 표의 원시 XML 2,500자 + 셀 파싱 결과 → 파서 보정용
        mpos = xml.find("미상환 전환사채")
        if mpos < 0:
            mpos = xml.find("미상환")
        if mpos >= 0:
            raw = xml[mpos:mpos + 2500]
            print("[mezz-debug]   RAW>>> " + raw.replace("\n", "⏎")[:2500])
            tmatch = re.search(r"<TABLE[^>]*>(.*?)</TABLE>", xml[mpos:mpos + 60000], flags=re.S | re.I)
            if tmatch:
                trs = re.findall(r"<TR[^>]*>(.*?)</TR>", tmatch.group(1), flags=re.S | re.I)
                print(f"[mezz-debug]   첫 표 TR {len(trs)}개")
                for tr in trs[:6]:
                    cells = [_strip(c).replace("\n", " ").strip() for c in re.findall(r"<T[DHE][^>]*>(.*?)</T[DHE]>", tr, flags=re.S | re.I)]
                    print(f"[mezz-debug]     cells={cells}")
            # 섹션 구조: 해당 위치를 감싸는 SECTION 태그 종류
            before = xml[:mpos]
            print("[mezz-debug]   앞쪽 SECTION 태그:", re.findall(r"<(SECTION-\d)", before)[-5:])
        con.execute("DELETE FROM mezz_checked WHERE corp_code=?", (cc,))
        con.commit()
        n = fetch_outstanding(con, cc)
        print(f"[mezz-debug]   강제 재추출 저장: {n}행")


if __name__ == "__main__":
    print(extract_outstanding(open(sys.argv[1], encoding="utf-8").read()))
