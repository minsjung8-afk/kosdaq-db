"""주석 v2 (2026-10-24): 표 구조를 살려 보관 + 유형·무형·사용권자산 변동표에서 상각비 추출 — AI 비용 0, DART 호출만.
  notes_latest.notes_j : zlib(JSON) — [{t: 절 제목, blocks: [{p: 문단} | {tbl: {unit, rows: [[셀…]…]}}]}]
  da_notes             : (corp_code, bsns_year, reprt_code, fs_div, dep, amort, rou, da, rcept_no, src, fetched_at)
    - 연결/별도 구분: 정기보고서 주석은 연결 주석(연결재무제표 주석)과 별도 주석이 따로 있어 절 제목 앞 상위 섹션으로 구분한다.
      구분이 불가능하면 'CFS'로 두고 build_kpi 에서 CFS·OFS 모두의 폴백으로 쓴다.
  python run.py da_notes [--limit N]   # 연간(사업보고서, business.rcept_no) + 최신 분기(notes_latest.rcept_no) 변동표 → da_notes
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import connect, log, now, zpack, ztext  # noqa: E402
from business import _strip, fetch_document_xml, NOTE_KEYS  # noqa: E402

# v2 수집 절: 기존 심사 절 + 상각비용 변동표 절
NOTE_KEYS_V2 = tuple(NOTE_KEYS) + ("유형자산", "무형자산", "사용권자산", "투자부동산", "현금흐름", "창출된현금", "비용의성격", "성격별")   # 창출된현금(2026-12-30 카카오: 표 제목이 「영업으로부터 창출된 현금」이라 저장되지 않아 상각비 과소) / 비용의 성격별 분류(2026-10-26): 상각비 1순위 근거
UNIT = {"원": 1, "천원": 1_000, "백만원": 1_000_000, "십억원": 1_000_000_000, "억원": 100_000_000, "만원": 10_000}
CELL_RE = re.compile(r"<T[DHEU]\b[^>]*>(.*?)</T[DHEU]>", re.S | re.I)
TR_RE = re.compile(r"<TR[^>]*>(.*?)</TR>", re.S | re.I)
TABLE_RE = re.compile(r"<TABLE[^>]*>(.*?)</TABLE>", re.S | re.I)
MAX_ROWS, MAX_P, MAX_SEC = 80, 3000, 90
PARSER_VER = 4          # 4: 비용의 성격별 분류 절 추가 수집(2026-10-26 HL D&I 반기 연결 상각비 공백) / 3: 주석 항목을 TITLE 기준으로 분할(2026-10-24) — 이보다 낮은 버전으로 보관된 notes_j·notes_annual은 재수집


def _unit_of(text):
    """표 앞 문구의 '(단위: 천원)' → 배수. 여러 개면 표에 가장 가까운(마지막) 것(2026-10-30 소노인터내셔널: 앞쪽 다른 단위 문구를 집어 1,094억을 1.09억으로 저장 → 상식 점검에 걸려 KPI 공백)"""
    ms = re.findall(r"단위\s*[:：]?\s*([천백십억만]*원)", text or "")
    return UNIT.get(ms[-1], 1) if ms else 1


def _tbl_unit(rows):
    """표 안(머리글·첫 행)에 적힌 '(단위: 천원)' — 없으면 None"""
    for r in rows[:3]:
        for c in r:
            m = re.search(r"단위\s*[:：]?\s*([천백십억만]*원)", c or "")
            if m:
                return UNIT.get(m.group(1), 1)
    return None


def _num(cell):
    """'(1,234)' '-1,234' '△1,234' → float, 비숫자는 None"""
    c = (cell or "").replace(",", "").replace(" ", "").replace("△", "-").replace("▲", "-")
    neg = c.startswith("(") and c.endswith(")")
    c = c.strip("()")
    if not re.fullmatch(r"-?\d+(\.\d+)?", c):
        return None
    v = float(c)
    return -v if neg else v


def _blocks(sec_xml, cap=True):
    """절 XML → 문단·표 블록 (표는 행렬 유지). cap=False면 문단을 자르지 않음(주석 항목 분할용)."""
    out = []
    pos = 0
    for tm in TABLE_RE.finditer(sec_xml):
        before = _strip(sec_xml[pos:tm.start()])
        if before:
            out.append({"p": before[:MAX_P] if cap else before})
        rows = []
        for tr in TR_RE.findall(tm.group(1)):
            cells = [_strip(c).replace("\n", " ").strip() for c in CELL_RE.findall(tr)]
            if any(cells):
                rows.append(cells)
            if len(rows) >= MAX_ROWS:
                break
        if rows:
            unit = _tbl_unit(rows) or _unit_of(_strip(sec_xml[max(0, tm.start() - 1500):tm.start()]))   # 600→1500자: 제목·설명 문단의 XML 태그가 길면 단위 문구가 창 밖으로 밀림
            out.append({"tbl": {"unit": unit, "rows": rows}})
        pos = tm.end()
    tail = _strip(sec_xml[pos:])
    if tail:
        out.append({"p": tail[:MAX_P] if cap else tail})
    return out


# 주석 항목 제목: 'N. 제목' 한 줄(문장 아님) — DART 원문에서 주석 항목(1. 회사의 개요 … 15. 유형자산 …)은 별도 SECTION이 아니라
# '재무제표 주석' 절 본문의 <P> 제목으로만 구분된다(2026-10-24 확인: SECTION 제목만 보면 주석 항목이 하나도 안 잡힘).
_HEAD_RE = re.compile(r"^\s*(\d{1,2})\s*[.．]\s*(?![\d.)])(\S.{0,70}?)\s*$")
_HEAD_FUSED = re.compile(r"^\s*(\d{1,2})\s*[.．]\s*((?:유형자산|무형자산|사용권자산|투자부동산|비용의\s*성격별\s*분류|현금흐름표?)(?:\s*(?:및|과|와)\s*[가-힣]{2,10})?)")
# 2026-11-27 fn_ai 진단(동원건설산업·씨제이포디플렉스·동희산업 등 16사 발췌 0자): 감사보고서·구형 사업보고서는 'N. 차입금(1) 당기말 현재 …'처럼 제목과 본문이 한 <P>에 붙어 있어
#   위 상각비 키워드 외(차입금·사채·매출채권·매입채무·관계기업·충당부채 …)는 영영 절로 안 잘리고 앞 절(리스 등)에 묻힘 → 각주 사유를 찾을 자료가 없었다.
#   → 일반형: 'N. ' + 짧은 제목(한글·영문·중점, 2~30자) 뒤에 '(', 숫자, '당기/당반기/당분기/보고기간/전기/회사/연결/당사' 가 이어지면 제목으로 본다. 연번은 직전+1~3만 인정(본문 속 숫자 오인 방지)
_HEAD_FUSED2 = re.compile(r"^\s*(\d{1,2})\s*[.．]\s*([가-힣A-Za-z][가-힣A-Za-z·,\s]{1,29}?)(?=\s*(?:\(|\d|당기|당반기|당분기|보고기간|전기|회사|연결|당사|종속|지배))")
_NOTES_TITLE_RE = re.compile(r"((연결|별도)?재무제표(에대한)?주석|^(\d+\.)?주석)$")


def _split_notes(sec_xml, fs):
    """주석 절 본문 → 항목별 [{t, fs, blocks}].
    ① 본문 안에 <TITLE>(ATOC 목차 항목: '12. 유형자산 (연결)', '17-1. 차입금 (연결)')이 3개 이상이면 그 제목 사이로 분할(DART 표준 — 항목은 SECTION이 아니라 TITLE만 있음)
    ② 없으면 연번(직전+1~2)으로 이어지는 'N. 제목' 문단으로 분할(구형 원문)"""
    titles = list(re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", sec_xml, flags=re.S | re.I))
    if len(titles) >= 3:
        secs = []
        for i, m in enumerate(titles):
            end = titles[i + 1].start() if i + 1 < len(titles) else len(sec_xml)
            t = _strip(m.group(1)).replace("\n", " ").strip()
            if not t:
                continue
            blocks = _blocks(sec_xml[m.end():end])
            secs.append({"t": t, "fs": fs, "blocks": blocks})
        return secs
    secs, cur, last = [], None, 0
    for b in _blocks(sec_xml, cap=False):
        if "tbl" in b:
            if cur is not None:
                cur["blocks"].append(b)
            continue
        buf = []
        for line in b["p"].split("\n"):
            m = _HEAD_RE.match(line)
            n = int(m.group(1)) if m else None
            rest = None
            if not (m and last < n <= last + 2 and not re.search(r"(니다|습니다|음|함|임)\s*[.．]?$", m.group(2))):
                # 2026-10-31 우진비앤지 등 ~600사: 원문 <P>가 "13. 유형자산(1) 당반기말과 전기말 현재 …" 처럼 제목과 본문이 줄바꿈 없이 한 덩어리
                # (DART 뷰어에는 <br>이 있으나 공시 API XML에는 없음) → 제목 줄 패턴이 영영 안 맞아 절이 통째로 사라짐.
                # 상각비에 필요한 항목(유형·무형·사용권·투자부동산·성격별·현금흐름)만이라도 줄 머리의 'N. 키워드'로 잘라내고 나머지는 본문으로
                mf = _HEAD_FUSED.match(line)
                if mf and int(mf.group(1)) > last:
                    m, n, rest = mf, int(mf.group(1)), line[mf.end():].strip()
                else:
                    mf2 = _HEAD_FUSED2.match(line)      # 2026-11-27 일반형 붙은 제목(연번 직전+1~3)
                    if mf2 and last < int(mf2.group(1)) <= last + 3 and not re.search(r"(니다|습니다|음|함|임)\s*$", mf2.group(2)):
                        m, n, rest = mf2, int(mf2.group(1)), line[mf2.end():].strip()
                    else:
                        m = None
            if m:
                if cur is not None:
                    if buf:
                        cur["blocks"].append({"p": "\n".join(buf)[:MAX_P]})
                    secs.append(cur)
                buf = [rest] if rest else []
                cur = {"t": f"{n}. {m.group(2).strip()}", "fs": fs, "blocks": []}
                last = n
            else:
                buf.append(line)
        if buf and cur is not None:
            cur["blocks"].append({"p": "\n".join(buf)[:MAX_P]})
    if cur is not None:
        secs.append(cur)
    return secs


def _sec_size(blocks):
    return sum(len(b.get("p", "")) + sum(len(" ".join(r)) for r in b.get("tbl", {}).get("rows", [])) for b in blocks)


def extract_notes_v2(xml_text, keys=None, max_sec=None):
    """정기보고서 원문 → [{t, fs, blocks}].
    ① '연결재무제표 주석'/'재무제표 주석' 절 본문을 항목(N. 제목)으로 분할해 심사·상각비 관련 항목만(fs: CFS/OFS)
    ② 그 밖의 제목 있는 절(재무에 관한 사항의 차입금·우발부채 등)은 종전처럼 SECTION 단위(fs: 상위 제목으로 추정)"""
    K = tuple(keys) if keys else NOTE_KEYS_V2      # 2026-11-19 fn_ai(각주 사유): 현금·매출채권·재고·관계기업 등 더 넓은 절이 필요할 때 keys로 지정(기본 동작은 그대로)
    secs = []
    bounds = []
    for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml_text, flags=re.S | re.I):
        t = _strip(m.group(1)).replace(" ", "")
        if re.search(r"연결재무제표주석|연결재무제표에대한주석", t):
            bounds.append((m.start(), "CFS"))
        elif re.search(r"^(\d+\.)?(별도)?재무제표주석|재무제표에대한주석", t):
            bounds.append((m.start(), "OFS"))
    def fs_at(pos):
        cur = None
        for b, fs in bounds:
            if b <= pos:
                cur = fs
            else:
                break
        return cur
    others = []
    found_notes = set()
    # 2026-12-21 LS오토모티브: 연결감사보고서는 목차가 '(첨부)연결재무제표 / 주석'이라 주석 제목에 '연결'이 없어 별도(OFS)로 분류됨
    #   → 연결 주석의 현금흐름 조정 표 대조(da_direct)가 연결에 한 번도 안 걸렸고, 연결 값이 별도 칸에 들어갈 위험도 있었다.
    #   문서에 연결재무제표 제목만 있고 별도(그냥 '재무제표') 제목이 없으면 '주석'·'재무제표 주석'은 연결 주석으로 본다
    _tts = [_strip(m.group(1)).replace(" ", "") for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml_text, flags=re.S | re.I)]
    _cfs_only = any(re.search(r"연결재무제표$", t) for t in _tts) and not any(re.search(r"(^|[^결])재무제표$", t) for t in _tts)

    def _note_fs(tt):
        return "CFS" if ("연결" in tt or (_cfs_only and "별도" not in tt)) else "OFS"
    for lv in ("1", "2", "3", "4", "5"):
        for m in re.finditer(rf"<SECTION-{lv}[^>]*>(.*?)</SECTION-{lv}>", xml_text, flags=re.S | re.I):
            sec = m.group(1)
            if re.search(r"<SECTION-\d", sec, flags=re.I):
                continue
            t = re.search(r"<TITLE[^>]*>(.*?)</TITLE>", sec, flags=re.S | re.I)
            title = _strip(t.group(1)) if t else ""
            tt = title.replace(" ", "")
            if not title:
                continue
            body = re.sub(r"<TITLE[^>]*>.*?</TITLE>", "", sec, count=1, flags=re.S | re.I)
            if _NOTES_TITLE_RE.search(tt):
                fs = _note_fs(tt)
                found_notes.add(fs)
                for s in _split_notes(body, fs):
                    if any(k in s["t"].replace(" ", "") for k in K) and _sec_size(s["blocks"]) >= 60:
                        secs.append(s)
                continue
            if any(k in tt for k in K):
                blocks = _blocks(body)
                if _sec_size(blocks) >= 60:
                    others.append({"t": title, "fs": None, "blocks": blocks})          # 재무에 관한 사항 등 — 연결·별도 구분 없음
    # 2026-10-31: 주석이 자기 SECTION 없이 상위 절(III. 재무에 관한 사항) 안에 TITLE로만 들어 있는 원문(우진비앤지 등 '절있음_상각없음' 2,400여 건)
    # → SECTION 단위로는 절대 안 잡힘. '…재무제표 주석' TITLE부터 다음 TITLE(또는 SECTION 끝)까지를 주석 본문으로 보고 같은 방식으로 분할
    if len(found_notes) < 2:
        tms = list(re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml_text, flags=re.S | re.I))
        for i, m in enumerate(tms):
            tt = _strip(m.group(1)).replace(" ", "")
            if not _NOTES_TITLE_RE.search(tt):
                continue
            fs = _note_fs(tt)
            if fs in found_notes:
                continue
            end = tms[i + 1].start() if i + 1 < len(tms) else len(xml_text)
            mend = re.search(r"</SECTION-\d>", xml_text[m.end():end], flags=re.I)
            if mend:
                end = m.end() + mend.start()
            body = xml_text[m.end():end]
            if len(body) < 800:
                continue
            found_notes.add(fs)
            for s in _split_notes(body, fs):
                if any(k in s["t"].replace(" ", "") for k in K) and _sec_size(s["blocks"]) >= 60:
                    secs.append(s)
    secs += others
    return secs[:(max_sec or MAX_SEC)]


def to_text(secs):
    """v2 블록 → 기존 notes_z 호환 평문(### 제목 + 표는 ' | ' 구분)"""
    out = []
    for s in secs:
        lines = []
        for b in s["blocks"]:
            if "p" in b:
                lines.append(b["p"])
            else:
                lines += [" | ".join(r) for r in b["tbl"]["rows"]]
        out.append(f"### {s['t']}\n" + "\n".join(lines))
    return "\n\n".join(out)


# ---------- 상각비(변동표) ----------
_ROW_DA = re.compile(r"(감가상각|상각비|상각액|상각)")
_ROW_EX = re.compile(r"(누계|충당|손상|환입|누적|취득|처분|대체|기초|기말|평가|재분류|환율|외화|매각|계정|이연)")


def _hdr_match(cell):
    c = (cell or "").replace(" ", "")
    return bool(_ROW_DA.search(c)) and not _ROW_EX.search(c)


_PER_HDR = re.compile(r"^(당|전)(기|반기|분기)(말|누적)?$|^제\d+(\(당\)|\(전\))?기")


def _da_from_table(tbl, period_fix=True):
    """변동표 1개 → 상각비(원 단위 절대값) 또는 None.
    ① 열 방향(흔함): 머리글(1~2행)에 '감가상각비/상각' 열이 있고 행이 자산 종류 → '합계/계' 행의 그 열, 없으면 자산 행 합산
    ② 행 방향: 첫 열이 '감가상각비/상각' 인 행 → '합계/계' 열, 없으면 마지막 숫자 열"""
    rows, unit = tbl["rows"], tbl.get("unit", 1) or 1
    if not rows:
        return None
    # ① 열 방향
    for hi in (0, 1):
        if hi >= len(rows):
            break
        hdr = rows[hi]
        cols = [i for i, h in enumerate(hdr) if _hdr_match(h)]
        if not cols:
            continue
        ci = cols[0]
        body = rows[hi + 1:]
        tot = next((r for r in body if r and re.search(r"^(합\s*계|총\s*계|계)$", r[0].replace(" ", "")) or (r and re.search(r"합계|총계", r[0].replace(" ", "")))), None)
        if tot and ci < len(tot) and _num(tot[ci]) is not None:
            return abs(_num(tot[ci]) * unit)
        vals = [_num(r[ci]) for r in body if ci < len(r) and _num(r[ci]) is not None and not re.search(r"기초|기말|취득원가|장부금액", (r[0] or "").replace(" ", ""))]
        if vals:
            return abs(sum(vals) * unit)
    # ② 행 방향
    hdr = rows[0]
    tot_idx = next((i for i, h in enumerate(hdr) if i > 0 and re.search(r"합계|총계|^계$", h.replace(" ", ""))), None)
    # 2026-11-09 티맥스소프트 2026 반기 별도: 사용권자산 표 '구분 | 당반기 | 전반기' · '감가상각비 | (122,313) | (944,079)' — 합계 열이 없는데
    # 마지막 숫자(전반기 9.4억)를 집어 상각비가 18.3억(실제 13.7억)이 됨 → 머리글이 기간(당기·전기…)이면 당기 열을 씀
    per = [i for i, h in enumerate(hdr) if i > 0 and _PER_HDR.search((h or "").replace(" ", ""))] if period_fix else []
    for r in rows[1:]:
        if not r or not _hdr_match(r[0]):
            continue
        if tot_idx is not None and tot_idx < len(r) and _num(r[tot_idx]) is not None:
            return abs(_num(r[tot_idx]) * unit)
        nums = [_num(c) for c in r[1:] if _num(c) is not None]
        if nums and per and tot_idx is None and len(nums) in (len(per), 2 * len(per)):
            # 기간 열마다 '3개월 | 누적' 두 칸이면(숫자 수 = 기간 수×2) 당기 누적 = 둘째 칸, 아니면 당기 = 첫 칸
            # 숫자 수가 기간 구조와 안 맞으면(칩스앤미디어: 첫 줄 '구분 | 당반기'는 제목이고 실제 열은 자산 종류 + 합계) 기존 규칙 유지
            return abs((nums[1] if len(nums) == 2 * len(per) else nums[0]) * unit)
        if nums:
            return abs(nums[-1] * unit)
    return None


_NAT_ROW = re.compile(r"(감가상각|상각비)")
_NAT_EX = re.compile(r"(대손|손상|환입|충당|누계|합계|총계)")


def _sum_da(vals):
    """상각 행 합. 2026-12-23 삼성전기 2025 연결: '감가상각비 및 무형자산상각비 924,679'(소계) + '감가상각비 883,549' + '무형자산상각비 41,129'를 모두 더해 2배(18,494억, 실제 9,247억)
    → 가장 큰 행이 나머지 행의 합과 같으면(±0.2%) 소계이므로 그 행만 쓴다"""
    vals = [abs(v) for v in vals if v]
    if len(vals) >= 3:
        m = max(vals); rest = sum(vals) - m
        if abs(m - rest) <= m * 0.002:
            return m
    return sum(vals)


def _da_from_nature(tbl, interim=False):
    """'비용의 성격별 분류' 표 1개 → 상각비 합(원). 행: 감가상각비·무형자산상각비·사용권자산상각비·투자부동산상각비(대손상각비 제외).
    열: 머리글에 '누적'이 있으면 그 열(분기·반기 누적), 없으면 첫 숫자 열(당기). 2026-10-26 HL D&I 2026 반기 연결: 83.1+2.9+2.4=88.5억 확인"""
    rows, unit = tbl["rows"], tbl.get("unit", 1) or 1
    if not rows:
        return None
    ci, hlen = None, 0
    q3 = any("3개월" in (h or "").replace(" ", "") for hdr in rows[:4] for h in hdr)
    for hdr in rows[:4]:
        for i, h in enumerate(hdr):
            if "누적" in (h or "").replace(" ", ""):
                ci, hlen = i, len(hdr)
                break
        if ci is not None:
            break
    if ci is None:                                     # 2026-12-21: 열이 '판매비와관리비 | 매출원가 | 합계'(성격별 표의 흔한 양식)면 첫 숫자 열(판관비분)이 아니라 합계 열
        for hdr in rows[:3]:
            hs = [(h or "").replace(" ", "") for h in hdr]
            if any(re.search(r"매출원가|판매비|관리비|제조원가|연구개발", h) for h in hs):
                ti = next((i for i, h in enumerate(hs) if i > 0 and re.fullmatch(r"(합계|총계|계|합|총비용)", h)), None)
                if ti is not None:
                    ci, hlen = ti, len(hdr)
                break
    vals = []
    for r in rows:
        if not r or not _NAT_ROW.search((r[0] or "").replace(" ", "")) or _NAT_EX.search((r[0] or "").replace(" ", "")):
            continue
        nums = [(i, _num(c)) for i, c in enumerate(r) if i > 0 and _num(c) is not None]
        if not nums:
            continue
        if ci is not None:
            # 2026-11-04 대림통상 2026 반기: 둘째 머리글 행 ['3개월','누적','3개월','누적']에 항목명 칸이 없어 데이터 행보다 짧음 → '누적' 열 위치를 오른쪽으로 맞춤(안 맞추면 3개월 값 10.4억을 집음, 실제 누적 19.7억)
            cj = ci + (len(r) - hlen) if hlen and len(r) > hlen else ci
            v = next((x for i, x in nums if i == cj), None)
            if v is None and interim and q3 and len(nums) >= 2:
                v = nums[-1][1]
        else:                                          # '누적' 머리글이 없으면: 분기·반기에 '3개월' 열이 있을 때만 마지막 열(누적), 그 외엔 첫 열(당기·당반기 누적)
            v = nums[-1][1] if (interim and q3 and len(nums) >= 2) else nums[0][1]
        if v is not None:
            vals.append(v)
    return (_sum_da(vals) * unit) or None


_SGA_SIG = re.compile(r"^(급여|직원급여|임원급여|퇴직급여|복리후생비|여비교통비|접대비|기업업무추진비|광고선전비|판매촉진비|운반비|지급수수료|경상연구개발비|대손상각비|통신비|세금과공과|보험료|소모품비|수선비|도서인쇄비|교육훈련비|차량유지비|수도광열비|견본비|판매수수료)$")
_NAT_ONLY = re.compile(r"(재고자산|원재료|원부재료|상품의?매입|제품의?변동|상품의?변동|외주가공|저장품|매출원가|종업원급여|종업원\s*급여|기타비용|사용된원재료)")


def _sga_only(tbl):
    """판관비 내역 표인가 — 판관비 계정(급여·접대비·광고선전비 …)이 3개 이상이고, 성격별 표에만 나오는 항목(재고자산 변동·원재료·종업원급여·매출원가 열)이 없으면 True.
    성격별 표는 '판관비 | 매출원가 | 합계' 열이거나 재고자산 변동·원재료 사용 행이 있어 걸리지 않는다(2026-12-21 LS오토모티브 연결·별도 원문 대조)"""
    rows = tbl.get("rows") or []
    if any(_NAT_ONLY.search((c or "").replace(" ", "")) for hdr in rows[:3] for c in hdr):
        return False
    names = [(r[0] or "").replace(" ", "") for r in rows if r]
    if any(_NAT_ONLY.search(n) for n in names):
        return False
    return sum(1 for n in names if _SGA_SIG.match(n)) >= 3


def _nat_tables(blocks, title=""):
    """성격별 주석 절의 표 중 '판관비 내역' 표를 뺀 나머지(순서 유지).
    2026-12-21 LS오토모티브 연결: 「24. 판매비와관리비 및 비용의 성격별 분류」의 첫 표가 판관비 내역(감가 37억·사용권 33억·무형 136억 = 206억)이라
    연결 상각비가 실제 1,049억(성격별 표 합계 열)의 1/5로 잡힘. 판단: 표 바로 앞 문장(마지막 '(n)' 뒤)이 판관비 내역이면 제외, 성격별이면 사용,
    문장이 없으면 표 내용(_sga_only)으로 — 서비스업 성격별 표(급여·복리후생비 …뿐)를 판관비 표로 오인하지 않도록 문장을 먼저 본다"""
    tt = (title or "").replace(" ", "")
    dedicated = "성격" in tt and not re.search(r"판매비|판관비", tt)     # 성격별 전용 절(판관비가 같이 든 절이 아님)이면 표 내용만으로는 거르지 않음(서비스업 성격별 표 = 급여·복리후생비 …)
    ctx = ""
    for b in blocks or []:
        if "p" in b:
            ctx = (b["p"] or "").replace(" ", "").replace("\n", "")
            continue
        if "tbl" not in b:
            continue
        if not any(_num(c) is not None for r in (b["tbl"].get("rows") or []) for c in r[1:]):
            continue                                   # '(단위 : 천원)'만 든 작은 표 — 앞 문장을 그대로 다음 표에 넘김(DART 원문은 단위를 별도 표로 둠)
        tail = re.split(r"\(\d+\)", ctx[-300:])[-1]
        if re.search(r"판매비|판관비", tail) and "성격" not in tail:
            pass
        elif "성격" in tail or dedicated or not _sga_only(b["tbl"]):
            yield b["tbl"]
        ctx = ""


_CF_ROW = re.compile(r"(감가상각|무형자산상각|사용권자산상각|투자부동산상각|^상각비)")
_CF_EX = re.compile(r"(대손|손상|환입|처분|충당|누계|채권|할인|현재가치|평가|이연)")


def _da_from_cf(tbl):
    """'현금흐름표' 주석의 '당기순이익 조정' 표 1개 → 상각비 합(원). 행: 감가상각비(에 대한 조정)·무형자산상각비·사용권자산상각비 등, 열: 첫 숫자 열(당기·당반기 누적).
    2026-10-29 동부건설 2026 반기: 현금흐름표 본문은 '영업에서 창출된 현금' 한 줄 · 변동표 없음 → 주석 37 '감가상각비에 대한 조정 7,408 + 무형자산상각비 255'(백만원)"""
    rows, unit = tbl["rows"], tbl.get("unit", 1) or 1
    vals = []
    for r in rows or []:
        nm = (r[0] or "").replace(" ", "") if r else ""
        if not _CF_ROW.search(nm) or _CF_EX.search(nm):
            continue
        nums = [_num(c) for c in r[1:] if _num(c) is not None]
        if nums:
            vals.append(nums[0])
    return (_sum_da(vals) * unit) or None


def da_from_secs(secs, fs=None, interim=False, period_fix=True):
    """[{t, fs, blocks}] → {dep, amort, rou, da}. 각 절에서 상각비 행이 있는 첫 표(=당기 변동표)만 사용. fs 지정 시 그 구분 절만(구분 없는 절은 포함)."""
    res = {"dep": None, "amort": None, "rou": None, "inv": None}
    for s in secs:
        if fs and s.get("fs") and s["fs"] != fs:
            continue
        t = s["t"].replace(" ", "")
        key = ("rou" if ("사용권" in t or (re.search(r"리스", t) and "리스부채" not in t))
               else "amort" if "무형" in t else "inv" if "투자부동산" in t else "dep" if "유형자산" in t else None)
        if not key or res[key] is not None:
            continue
        for b in s["blocks"]:
            if "tbl" in b:
                v = _da_from_table(b["tbl"], period_fix)
                if v:
                    res[key] = v
                    break
    dep = (res["dep"] or 0) + (res["inv"] or 0)
    out = {"dep": dep or None, "amort": res["amort"], "rou": res["rou"]}
    parts = [v for v in out.values() if v]
    out["da"] = sum(parts) if parts else None
    # 현금흐름표 주석의 조정 항목(감가상각비 등)이 있으면 변동표보다 우선(현금흐름 조정 = 당기 비용으로 확정된 금액, 2026-10-29)
    for s in secs:
        if fs and s.get("fs") and s["fs"] != fs:
            continue
        if "현금흐름" in s["t"].replace(" ", ""):
            for b in s["blocks"]:
                if "tbl" in b:
                    v = _da_from_cf(b["tbl"])
                    if v:
                        out["da"], out["src"] = v, "현금흐름"
                        break
            if out.get("src"):
                break
    # 비용의 성격별 분류가 있으면 그 값을 최우선(손익계산서 비용 기준으로 명시된 금액 — 변동표 오독 위험이 없음)
    for s in secs:
        if fs and s.get("fs") and s["fs"] != fs:
            continue
        if re.search(r"비용의성격|성격별", s["t"].replace(" ", "")):
            for tb in _nat_tables(s["blocks"], s.get("t", "")):
                v = _da_from_nature(tb, interim)
                if v:
                    out["da"], out["src"] = v, "성격별"
                    break
            if out.get("src") == "성격별":
                break
    return out


def ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS da_notes (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT,
                   dep REAL, amort REAL, rou REAL, da REAL, rcept_no TEXT, src TEXT, fetched_at TEXT,
                   PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))""")
    con.execute("""CREATE TABLE IF NOT EXISTS notes_annual (corp_code TEXT PRIMARY KEY, rcept_no TEXT, report_nm TEXT, secs_j BLOB, fetched_at TEXT)""")   # 사업보고서 변동표 절(유형·무형·사용권·투자부동산)만 캐시 — 파서 개선 시 재다운로드 없이 재계산
    for sql in ("ALTER TABLE notes_latest ADD COLUMN notes_j BLOB", "ALTER TABLE notes_latest ADD COLUMN notes_v INTEGER",
                "ALTER TABLE notes_annual ADD COLUMN ver INTEGER"):
        try:
            con.execute(sql)
        except Exception:  # noqa
            pass


def _report_key(report_nm):
    """'사업보고서 (2025.12)' → ('2025','11011'); '반기보고서 (2026.06)' → ('2026','11012'); 분기 → 03→11013, 09→11014"""
    m = re.search(r"\((\d{4})\.(\d{2})\)", report_nm or "")
    if not m:
        return None, None
    y, mm = m.group(1), m.group(2)
    if "사업" in report_nm or "감사보고서" in report_nm:      # 감사보고서(비상장사 주석) = 연간
        return y, "11011"
    return y, {"03": "11013", "06": "11012", "09": "11014"}.get(mm)


def _store_da(con, cc, y, rc, secs, rcept, src):
    """연결/별도 구분이 있으면 각각, 없으면 같은 값을 CFS·OFS 양쪽에(폴백용). 반환: 저장 건수"""
    tagged = any(s.get("fs") for s in secs)
    n = 0
    for fs in ("CFS", "OFS"):
        r = da_from_secs(secs, fs=fs, interim=rc != "11011") if tagged else da_from_secs(secs, interim=rc != "11011")
        if r["da"]:
            con.execute("INSERT OR REPLACE INTO da_notes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (cc, y, rc, fs, r["dep"], r["amort"], r["rou"], r["da"], rcept, src, now()))
            n += 1
        if tagged:                            # 2026-11-04: 성격별/현금흐름 조정 표 값은 따로 보관 → build_kpi가 고른 상각비보다 크면 보정(da_direct)
            try:
                dv, how = direct_from_secs(secs, fs, rc != "11011")
                if dv:
                    con.execute("""CREATE TABLE IF NOT EXISTS da_direct (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, how TEXT, rcept_no TEXT, at TEXT,
                                   PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))""")
                    con.execute("INSERT OR REPLACE INTO da_direct VALUES (?,?,?,?,?,?,?,?)", (cc, y, rc, fs, dv, how, rcept, now()))
            except Exception:  # noqa
                pass
    return n


def _fix_unit(tbl):
    """10-30 이전 보관 주석: 표 안 '(단위: 천원)'을 못 읽어 unit=1로 저장된 표 보정(대림통상 2026 반기 1,965,920천원 → 0.02억)"""
    u = tbl.get("unit") or 1
    return dict(tbl, unit=(_tbl_unit(tbl["rows"]) or 1)) if u == 1 else tbl


def direct_from_secs(secs, fs, interim):
    """주석의 '비용의 성격별 분류' > '현금흐름표 조정' 표에서 공시된 상각비 합(원) — (값, 'how') 또는 (None, None). 자산 변동표는 쓰지 않음(오독 위험)"""
    got = {}
    for key, fn in (("성격별", lambda t: _da_from_nature(t, interim)), ("현금흐름", _da_from_cf)):
        for s in secs:
            if key in got:
                break
            if s.get("fs") != fs:
                continue
            t = s.get("t", "").replace(" ", "")
            if not (re.search(r"비용의성격|성격별", t) if key == "성격별" else re.search(r"현금흐름|창출된현금", t)):
                continue
            tbls = _nat_tables(s.get("blocks", []), s.get("t", "")) if key == "성격별" else (b["tbl"] for b in s.get("blocks", []) if "tbl" in b)
            for tb in tbls:
                v = fn(_fix_unit(tb))
                if v:
                    got[key] = v
                    break
    nat, cf = got.get("성격별"), got.get("현금흐름")
    # 2026-12-23 원문 대조(대상·제일기획 2025): 성격별 표의 상각비가 사용권자산 상각비를 뺀 금액(대상 1,279억 vs 현금흐름 조정 1,659억, 제일기획 342억 vs 843억)
    #   → 같은 보고서의 현금흐름 조정 합이 더 크면 그 값. 3배를 넘으면 다른 표를 읽은 것으로 보고 성격별 유지
    if nat and cf and nat * 1.01 < cf <= nat * 3:
        return cf, CF_ROU
    if nat:
        return nat, "성격별"
    return (cf, "현금흐름") if cf else (None, None)


def build_direct(con):
    """2026-11-04 사용자 승인: 보관된 주석(notes_latest·notes_annual)에서 성격별/현금흐름 조정 표 상각비 → da_direct, 바뀐 행 KPI 재계산. DART 0콜.
    연결/별도 구분이 있는 절만 사용(구분 없는 절은 어느 쪽인지 몰라 제외)."""
    from financials import build_kpi
    con.execute("""CREATE TABLE IF NOT EXISTS da_direct (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, how TEXT, rcept_no TEXT, at TEXT,
                   PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))""")
    old = {(r[0], r[1], r[2], r[3]): r[4] for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da FROM da_direct")}
    srcs = [("SELECT corp_code, rcept_no, report_nm, notes_j FROM notes_latest WHERE notes_j IS NOT NULL")]
    if con.execute("SELECT name FROM sqlite_master WHERE name='notes_annual'").fetchone():
        srcs.append("SELECT corp_code, rcept_no, report_nm, secs_j FROM notes_annual WHERE secs_j IS NOT NULL")
    seen, keys, n = set(), set(), 0
    # 2026-12-24 태림페이퍼 등: 보관 주석(notes_annual)의 연결감사보고서 절이 예전 분류(별도)로 남아 있어 별도 칸에 연결 상각비(1,046억)가 들어감
    #   → 그 접수번호가 같은 기간 다른 구분의 보고서이고 자기 구분 보고서가 아니면 저장하지 않음
    rc_of = {(r[0], r[1], r[2], r[3]): r[4] for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no FROM fin_kpi WHERE rcept_no IS NOT NULL")}
    for sql in srcs:
        for cc, rn, rnm, blob in con.execute(sql).fetchall():
            try:
                secs = json.loads(ztext(blob) or "[]")
            except Exception:  # noqa
                continue
            y, rc = _report_key(rnm)
            if not (y and rc):
                continue
            for fs in ("CFS", "OFS"):
                k = (cc, y, rc, fs)
                if k in seen:
                    continue
                if rc_of.get((cc, y, rc, "CFS" if fs == "OFS" else "OFS")) == rn and rc_of.get(k) != rn:
                    continue
                v, how = direct_from_secs(secs, fs, rc != "11011")
                if not v:
                    continue
                seen.add(k); n += 1
                con.execute("INSERT OR REPLACE INTO da_direct VALUES (?,?,?,?,?,?,?,?)", (*k, v, how, rn, now()))
                if old.get(k) != v:
                    keys.add(k[:3])
    con.commit()
    before = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")}
    for cc, y, rc in sorted(keys):
        build_kpi(con, cc, y, rc)
    con.commit()
    after = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")}
    chg = [(k, before.get(k, (None, None)), v) for k, v in after.items() if k[:3] in keys and before.get(k, (None, None))[0] != v[0]]
    print(f"[da-direct] 주석 직접값 {n}행 · KPI 재계산 {len(keys)}건 · 상각비 바뀜 {len(chg)}행", flush=True)
    return chg


def rebuild_period_fix(con, apply=False, show=40):
    """2026-11-09 사용자 '규칙 수정 해봐': 보관 주석으로 변동표 상각비를 옛 규칙·새 규칙(기간 열 = 당기) 둘 다 다시 계산. DART 0콜.
    옛 규칙 결과가 저장값과 정확히 같은 행만(=이 수정 말고 다른 차이가 없는 행) 새 값으로 바꾼다. apply=False면 목록만."""
    from financials import build_kpi
    cur = {(r[0], r[1], r[2], r[3]): r[4:] for r in con.execute(
        "SELECT corp_code, bsns_year, reprt_code, fs_div, dep, amort, rou, da, rcept_no, src FROM da_notes")}
    srcs = ["SELECT corp_code, rcept_no, report_nm, notes_j FROM notes_latest WHERE notes_j IS NOT NULL"]
    if con.execute("SELECT name FROM sqlite_master WHERE name='notes_annual'").fetchone():
        srcs.append("SELECT corp_code, rcept_no, report_nm, secs_j FROM notes_annual WHERE secs_j IS NOT NULL")
    chg, seen, same, nomatch = [], set(), 0, 0
    for sql in srcs:
        for cc, rn, rnm, blob in con.execute(sql).fetchall():
            try:
                secs = json.loads(ztext(blob) or "[]")
            except Exception:  # noqa
                continue
            y, rc = _report_key(rnm)
            if not (y and rc):
                continue
            tagged = any(s.get("fs") for s in secs)
            for fs in ("CFS", "OFS"):
                k = (cc, y, rc, fs)
                if k in seen or k not in cur or cur[k][4] != rn:
                    continue
                seen.add(k)
                kw = dict(fs=fs) if tagged else {}
                o = da_from_secs(secs, interim=rc != "11011", period_fix=False, **kw)
                n = da_from_secs(secs, interim=rc != "11011", period_fix=True, **kw)
                if o["da"] == n["da"]:
                    same += 1; continue
                if not cur[k][3] or abs((o["da"] or 0) - cur[k][3]) > 1:
                    nomatch += 1; continue
                chg.append((k, cur[k], n))
    print(f"[기간열수정] 비교 {len(seen)}행 · 결과 같음 {same} · 옛 규칙이 저장값 재현 못함(제외) {nomatch} · 바뀜 {len(chg)}", flush=True)
    names = dict(con.execute("SELECT corp_code, corp_name FROM company").fetchall())
    eok = lambda v: f"{v/1e8:,.1f}" if v else "-"   # noqa: E731
    # 독립 기준: 주석 직접값(성격별/현금흐름 조정 표 — 이 수정과 무관한 파서) · AI 원문확인 값
    ref = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, how FROM da_direct WHERE da > 0")}
    try:
        for r in con.execute("""SELECT corp_code, bsns_year, reprt_code, fs_div, ai_val FROM ai_verify WHERE field='da' AND ai_val > 0
                                AND (reason LIKE '[원문확인]%' OR reason LIKE '[근거확인v2]%')"""):
            ref[(r[0], r[1], r[2], r[3])] = (r[4], "AI원문")
    except Exception:  # noqa
        pass
    tally, far = {"가까워짐": 0, "멀어짐": 0, "같음": 0, "기준없음": 0}, set()
    for k, c, n in chg:
        rv = ref.get(k)
        if not rv:
            tally["기준없음"] += 1; continue
        d0, d1 = abs(c[3] - rv[0]), abs((n["da"] or 0) - rv[0])
        t = "가까워짐" if d1 < d0 - 1 else "멀어짐" if d1 > d0 + 1 else "같음"
        tally[t] += 1
        if t == "멀어짐":
            far.add(k)                                  # 독립 기준에서 멀어지는 행은 반영하지 않음
    print(f"[기간열수정] 독립 기준(주석 직접값·AI 원문확인)과 비교: {tally}", flush=True)
    for k, c, n in chg[:show]:
        rv = ref.get(k)
        print(f"  {names.get(k[0], k[0])} {k[1]} {k[2]} {k[3]}: {eok(c[3])}억(유형 {eok(c[0])}·무형 {eok(c[1])}·사용권 {eok(c[2])})"
              f" → {eok(n['da'])}억(유형 {eok(n['dep'])}·무형 {eok(n['amort'])}·사용권 {eok(n['rou'])})"
              + (f" · 기준 {eok(rv[0])}억[{rv[1]}]" if rv else ""), flush=True)
    chg = [x for x in chg if x[0] not in far] if apply else chg
    if apply and chg:
        for k, c, n in chg:
            con.execute("UPDATE da_notes SET dep=?, amort=?, rou=?, da=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?",
                        (n["dep"], n["amort"], n["rou"], n["da"], *k))
        con.commit()
        before = {(r[0], r[1], r[2], r[3]): (r[4], r[5]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")}
        for key in sorted({k[:3] for k, _, _ in chg}):
            build_kpi(con, *key)
        con.commit()
        site = [(k, before.get(k), v) for k, v in ((r[:4], r[4:]) for r in con.execute(
            "SELECT corp_code, bsns_year, reprt_code, fs_div, da, da_src FROM fin_kpi")) if before.get(k) and before[k][0] != v[0]]
        print(f"[기간열수정] 반영 da_notes {len(chg)}행 · 사이트 상각비 바뀜 {len(site)}행", flush=True)
        for k, b, a in site[:show]:
            print(f"  [사이트] {names.get(k[0], k[0])} {k[1]} {k[2]} {k[3]}: {eok(b[0])}억[{b[1]}] → {eok(a[0])}억[{a[1]}]", flush=True)
    return chg


def direct_backfill(con, years=4, limit=None, budget_sec=None, workers=8, dry=False):
    """2026-11-04 사용자 '알아서': 주석이 보관되지 않은 과거 보고서(사업·반기·분기)의 성격별/현금흐름 조정 표 상각비를 받아 da_direct 채우고 KPI 재계산.
    보고서당 DART 1콜. 사이트에 보이는 연간·반기·최근 연도 먼저. 이미 da_direct가 있거나 시도한 보고서는 건너뜀(da_dtry). 원문 전체는 보관하지 않음."""
    import common
    import time as _time
    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
    from datetime import date
    from financials import build_kpi
    t0 = _time.time()
    con.execute("""CREATE TABLE IF NOT EXISTS da_direct (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, how TEXT, rcept_no TEXT, at TEXT,
                   PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))""")
    con.execute("CREATE TABLE IF NOT EXISTS da_dtry (rcept_no TEXT PRIMARY KEY, n INTEGER, at TEXT)")
    y0 = str(date.today().year - years)
    # 2026-12-21: 구분(연결/별도)별로 — 감사보고서 제출사는 연결·별도가 다른 문서라, 별도 문서로 직접값을 얻으면 연결 문서를 영영 안 읽었다(LS오토모티브)
    have = {(r[0], r[1], r[2], r[3]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div FROM da_direct")}
    # 수정(성격별 판관비 표 제외·연결감사보고서 주석=연결) 전에 시도한 감사보고서는 한 번 다시 읽음 — 감사보고서 파싱 회사만(사업보고서 제출사는 build_direct가 보관 주석으로 DART 없이 재계산)
    audit_cos = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fin_raw WHERE account_id='-표준계정코드 미사용-'")}
    tried = {r[0] for r in con.execute("SELECT rcept_no FROM da_dtry")}
    tried_old = {r[0] for r in con.execute("SELECT rcept_no FROM da_dtry WHERE at < ?", (DA_FIX_AT,))}
    # 2026-12-22 애니플러스 2025 연결: 수정 전(11-05) 판관비 열로 읽은 성격별 직접값 44.7억(원문 합계 열 313억)이 사업보고서 제출사라 다시 읽히지 않음
    #   → 수정 전에 '성격별'로 저장된 보고서는 회사 구분 없이 한 번 다시 읽음(수정 뒤 시도 기록이 생기면 다시 안 읽음)
    old_nat = {r[0] for r in con.execute("SELECT DISTINCT rcept_no FROM da_direct WHERE how='성격별' AND at < ? AND rcept_no NOT LIKE '%:%'", (DA_FIX_AT,))}
    tried_new = {r[0] for r in con.execute("SELECT rcept_no FROM da_dtry WHERE at >= ?", (DA_FIX_AT,))}
    # 2026-12-23: 사용권 상각비가 성격별 표에 빠지는 회사(CF_ROU가 한 번이라도 나온 회사)는 수정 전에 '성격별'로 읽은 과거 보고서를 한 번 다시 읽음 — 기간마다 기준이 섞이지 않게
    rou_cos = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM da_direct WHERE how=?", (CF_ROU,))}
    rou_rn = {r[0] for r in con.execute("""SELECT DISTINCT d.rcept_no FROM da_direct d LEFT JOIN da_dtry t ON t.rcept_no=d.rcept_no
                WHERE d.how='성격별' AND d.at < ? AND d.rcept_no NOT LIKE '%:%' AND (t.at IS NULL OR t.at < ?)""", (DA_FIX2_KST, DA_FIX2_AT))}
    redo = lambda rn, cc: (rn in tried_old and cc in audit_cos) or (rn in old_nat and rn not in tried_new) or (cc in rou_cos and rn in rou_rn)
    todo, seen = [], set()
    body = {}                                              # (cc,y,rc) → 모든 구분이 현금흐름표 본문 값인지(본문은 1,700여 행 대조에서 오류 약 1% → DART 호출 아끼려 제외)
    for cc, y, rc, src in con.execute("SELECT corp_code, bsns_year, reprt_code, da_src FROM fin_kpi WHERE bsns_year >= ?", (y0,)):
        body[(cc, y, rc)] = body.get((cc, y, rc), True) and src == "본문"
    for cc, y, rc, rn, fs in con.execute("""SELECT corp_code, bsns_year, reprt_code, rcept_no, fs_div FROM fin_kpi
                                        WHERE bsns_year >= ? AND op_income IS NOT NULL AND rcept_no IS NOT NULL AND rcept_no NOT LIKE '%:%'""", (y0,)):
        if rn in seen or body.get((cc, y, rc)):
            continue
        if rn in tried and not redo(rn, cc):
            continue
        if (cc, y, rc, fs) in have and not redo(rn, cc):
            continue
        seen.add(rn); todo.append((cc, y, rc, rn))
    pri = {"11011": 0, "11012": 1, "11014": 2, "11013": 3}
    todo.sort(key=lambda t: (t[0] not in rou_cos, -int(t[1]) if t[2] in ("11011", "11012") else -int(t[1]) + 1.5, pri.get(t[2], 9)))   # 연간·반기는 그 해 순서대로, 분기는 한 해 늦게
    import collections as _co
    cnt = _co.Counter((t[1], t[2]) for t in todo)
    print(f"[da-dback] 대상 보고서 {len(todo)}건(최근 {years}개 사업연도, 주석 직접값 없는 것) · 기간별 " + " ".join(f"{y}/{rc}:{n}" for (y, rc), n in sorted(cnt.items(), reverse=True)), flush=True)
    if dry:
        return []
    if limit:
        todo = todo[:limit]

    def work(t):
        if common.QUOTA_HIT:
            return t, None
        xml = fetch_document_xml(t[3])
        return t, extract_notes_v2(xml)

    chg, n_ok, i = [], 0, 0
    with ThreadPoolExecutor(workers) as ex:
        pending, nxt, stop = set(), 0, False
        while (pending or nxt < len(todo)) and not stop:
            while nxt < len(todo) and len(pending) < workers * 2:
                pending.add(ex.submit(_safe, work, todo[nxt])); nxt += 1
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for f in done:
                r = f.result()
                if len(r) == 3:                                # _safe 오류 반환 (t, ""|None, None)
                    if r[1] == "":
                        con.execute("INSERT OR REPLACE INTO da_dtry VALUES (?,?,datetime('now'))", (r[0][3], -1))   # 한도 아닌 오류는 시도 기록(반복 호출 방지)
                    continue
                if r[1] is None:
                    continue                                   # 한도 — 기록 없이 다음 실행에서 다시
                (cc, y, rc, rn), secs = r
                i += 1
                got = 0
                own_fs = {x[0] for x in con.execute("SELECT fs_div FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND rcept_no=?", (cc, y, rc, rn))}
                doc_fs = {s_.get("fs") for s_ in (secs or []) if s_.get("fs")}
                for fs in ("CFS", "OFS"):
                    if not (doc_fs >= {"CFS", "OFS"}) and own_fs and fs not in own_fs:
                        continue                               # 2026-12-21: 구분 하나뿐인 문서(감사보고서)는 그 문서를 접수번호로 가진 구분에만
                    v, how = direct_from_secs(secs, fs, rc != "11011")
                    if v:
                        con.execute("INSERT OR REPLACE INTO da_direct VALUES (?,?,?,?,?,?,?,?)", (cc, y, rc, fs, v, how, rn, now())); got += 1
                con.execute("INSERT OR REPLACE INTO da_dtry VALUES (?,?,datetime('now'))", (rn, got))
                if got:
                    n_ok += 1
                    b = {x[0]: (x[1], x[2]) for x in con.execute("SELECT fs_div, da, da_src FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=?", (cc, y, rc))}
                    build_kpi(con, cc, y, rc)
                    for x in con.execute("SELECT fs_div, da, da_src FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=?", (cc, y, rc)):
                        if b.get(x[0], (None, None))[0] != x[1]:
                            chg.append(((cc, y, rc, x[0]), b.get(x[0], (None, None)), (x[1], x[2])))
            con.commit()
            if i % 200 < len(done):
                print(f"[da-dback] {i}/{len(todo)} · 직접값 확보 {n_ok} · 상각비 바뀜 {len(chg)} · DART {common.CALLS}콜", flush=True)
            if common.QUOTA_HIT:
                print(f"[da-dback] DART 한도 — {i}/{len(todo)}에서 중단(다음 실행에서 이어감)", flush=True); stop = True
            if budget_sec and _time.time() - t0 > budget_sec:
                print(f"[da-dback] 시간 예산 도달 — {i}/{len(todo)}에서 중단(다음 실행에서 이어감)", flush=True); stop = True
        if stop:
            for f in pending:
                f.cancel()
    print(f"[da-dback] 완료 {i}/{len(todo)} · 직접값 확보 보고서 {n_ok} · 상각비 바뀜 {len(chg)}행", flush=True)
    return chg


def _worker(cc, rcept):
    xml = fetch_document_xml(rcept)
    return extract_notes_v2(xml)


def run(corp_codes=None, limit=None, con=None, workers=4):
    """① notes_latest(최신 정기보고서)를 v2(표 보존)로 재수집·상각비 추출 ② 연간 상각비가 없는 회사는 사업보고서(business.rcept_no)에서 변동표만 추출.
    회사당 1~2콜. 이미 v2(notes_j)가 있고 같은 보고서면 건너뜀."""
    import common
    from concurrent.futures import ThreadPoolExecutor
    from financials import build_kpi
    con = con or connect()
    ensure(con)
    cs = corp_codes or [r[0] for r in con.execute("SELECT corp_code FROM company ORDER BY corp_name")]
    # ①a 이미 v2(notes_j)로 보관된 최신 보고서 → 다운로드 없이 상각비만 계산
    have_q = {(r[0], r[1]) for r in con.execute("SELECT corp_code, rcept_no FROM da_notes")}
    k0 = 0
    for r in con.execute("SELECT corp_code, rcept_no, report_nm, notes_j FROM notes_latest WHERE notes_j IS NOT NULL"):
        if (not corp_codes or r[0] in corp_codes) and (corp_codes or (r[0], r[1]) not in have_q):   # --codes 지정 시 파서 개선분 반영 위해 다시 계산
            try:
                secs = json.loads(ztext(r[3]) or "[]")
                y, rc = _report_key(r[2])
                if y and rc and _store_da(con, r[0], y, rc, secs, r[1], "latest"):
                    build_kpi(con, r[0], y, rc); k0 += 1
            except Exception as e:  # noqa
                log(con, r[0], "notes_v2", "fail", e)
    have_a = {(r[0], r[1]) for r in con.execute("SELECT corp_code, rcept_no FROM da_notes WHERE src='annual'")}
    for r in con.execute("SELECT corp_code, rcept_no, report_nm, secs_j FROM notes_annual WHERE secs_j IS NOT NULL"):
        if (not corp_codes or r[0] in corp_codes) and (corp_codes or (r[0], r[1]) not in have_a):
            try:
                secs = json.loads(ztext(r[3]) or "[]")
                y, rc = _report_key(r[2])
                if y and rc and _store_da(con, r[0], y, rc, secs, r[1], "annual"):
                    build_kpi(con, r[0], y, rc); k0 += 1
            except Exception as e:  # noqa
                log(con, r[0], "notes_v2", "fail", e)
    con.commit()
    if k0:
        print(f"[notes-v2] 보관된 주석에서 상각비 {k0}건 계산(호출 0)", flush=True)
    # ①b 최신 정기보고서 v2 재수집(notes_j 없는 회사)
    latest = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, rcept_no, report_nm FROM notes_latest WHERE rcept_no IS NOT NULL AND (notes_j IS NULL OR COALESCE(notes_v,0) < ?)", (PARSER_VER,))}
    todo1 = [(cc, latest[cc][0], latest[cc][1], "latest") for cc in cs if cc in latest]
    # ② 연간: 사업보고서 변동표 (da_notes 11011 없는 회사)
    have_ann = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM da_notes WHERE reprt_code='11011'")} | {r[0] for r in con.execute("SELECT corp_code FROM notes_annual WHERE COALESCE(ver,0) >= ?", (PARSER_VER,))}
    ann = {}
    for r in con.execute("SELECT corp_code, bsns_year, rcept_no FROM business WHERE rcept_no IS NOT NULL ORDER BY bsns_year"):
        ann[r[0]] = (r[1], r[2])
    todo2 = [(cc, ann[cc][1], f"사업보고서 ({ann[cc][0]}.12)", "annual") for cc in cs if cc in ann and cc not in have_ann
             and con.execute("SELECT 1 FROM fin_kpi WHERE corp_code=? AND reprt_code='11011' AND da IS NULL AND op_income IS NOT NULL LIMIT 1", (cc,)).fetchone()]
    todo = (todo1 + todo2)[:limit] if limit else todo1 + todo2
    print(f"[notes-v2] 최신보고서 표보존 {len(todo1)}건 + 연간 변동표 {len(todo2)}건 = {len(todo)} · 병렬 {workers}", flush=True)
    n = got = i = 0
    with ThreadPoolExecutor(workers) as ex:
        for b in range(0, len(todo), workers * 5):
            batch = todo[b:b + workers * 5]
            futs = [(t, ex.submit(_worker, t[0], t[1])) for t in batch]
            stop = False
            for (cc, rcept, nm, kind), f in futs:
                i += 1
                try:
                    secs = f.result()
                    y, rc = _report_key(nm)
                    if kind == "latest":
                        con.execute("UPDATE notes_latest SET notes_j=?, notes_z=?, char_len=?, notes_v=? WHERE corp_code=? AND rcept_no=?",
                                    (zpack(json.dumps(secs, ensure_ascii=False)), zpack(to_text(secs)), len(to_text(secs)), PARSER_VER, cc, rcept))
                        n += 1
                    else:
                        asset = [x for x in secs if re.search(r"유형자산|무형자산|사용권자산|투자부동산|비용의성격|성격별", x["t"].replace(" ", ""))]
                        con.execute("INSERT OR REPLACE INTO notes_annual (corp_code, rcept_no, report_nm, secs_j, fetched_at, ver) VALUES (?,?,?,?,?,?)",
                                    (cc, rcept, nm, zpack(json.dumps(asset, ensure_ascii=False)), now(), PARSER_VER))
                    if y and rc and _store_da(con, cc, y, rc, secs, rcept, kind):
                        got += 1
                        build_kpi(con, cc, y, rc)
                except Exception as e:  # noqa
                    log(con, cc, "notes_v2", "fail", e)
                    if common.QUOTA_HIT or "한도" in str(e):
                        stop = True
            con.commit()
            if i % 200 < workers * 5:
                print(f"[notes-v2] {i}/{len(todo)} · 표보존 {n} · 상각비 {got} · DART {common.CALLS}콜", flush=True)
            if stop:
                print(f"[notes-v2] DART 한도 도달 — {i}/{len(todo)}에서 중단", flush=True); break
    print(f"[notes-v2] 완료 {i}/{len(todo)} · 표보존 {n} · 상각비 확보 {got}", flush=True)
    return got


# ───────── 2026-10-29: 과거 기간 상각비 보강(소노인터내셔널 2024·2025, 대한유화 2024·2025 반기 EBITDA 공백) ─────────
# 원인: run()의 연간 경로는 회사당 '최신 사업보고서 1건'만, 그것도 연간 상각비가 하나도 없는 회사만 읽음 → 그 전 연도·지난 반기는 영영 비어 있었음.
#       감사보고서 제출 비상장사는 business.rcept_no 가 없어 아예 대상에서 빠짐.
# 절차: fin_kpi 에서 영업이익은 있는데 상각비가 빈 행(최근 4개 사업연도) → 그 행의 접수번호 보고서 원문 1콜 → 주석(성격별 > 현금흐름 조정 > 변동표) → da_notes → build_kpi
#   - 접수번호가 '…:전기'(다음 해 보고서의 전기 열로 채운 행)이면 같은 기간 다른 구분(연결/별도) 행의 접수번호, 없으면 DART 목록(1콜)에서 그 기간 보고서를 찾음
#   - 주석에 연결/별도 구분이 없는 문서(감사보고서는 연결·별도가 따로 나옴)는 그 문서를 접수번호로 가진 구분에만 저장 — 연결감사보고서 값을 별도에 넣지 않음
#   - 시도 기록(da_try)을 남겨 못 찾은 보고서는 30일 동안 다시 받지 않음
_RPT_ANN = r"(사업보고서|(연결)?감사보고서)\s*\({y}\.\d{{2}}\)"
_RPT_INT = {"11012": "06", "11013": "03", "11014": "09"}
DIAG = {}
CF_ROU = "현금흐름(사용권포함)"
DA_FIX2_KST = "2026-12-24 06:30"                           # 같은 시점, 한국시간 — da_direct.at은 러너 TZ=Asia/Seoul의 now()라 UTC와 비교하면 다시 읽을 보고서가 0건이 됨(12/24 발견)
DA_FIX2_AT = "2026-12-23 21:00"                            # 소계 이중합산·사용권 누락 수정(UTC) — 12/24 00:10 야간 수집은 수정 전 코드라 그 뒤 시각
DA_FIX_AT = "2026-12-21 06:00"                             # 상각비 파서 수정(판관비 표 제외·연결감사보고서 주석 구분) 시각(UTC) — 그 전 시도 기록은 감사보고서에 한해 무효
_rn_nm = {}                                                # 접수번호 → 보고서명(DART 목록으로 찾은 경우) — 구분 판정용(2026-12-21)
SCAN = {}                                                  # (cc,y,rc,접수번호) → 원문 직접 탐색 상각비(절 구분 실패 대비)
XML = {}                                                   # 묶음 안에서만 보관, 처리 뒤 제거


def _resolve_rcept(cc, y, rc, fs):
    from common import dart_get
    y = int(y)
    if rc == "11011":
        js = dart_get("list", corp_code=cc, bgn_de=f"{y}0101", end_de=f"{y + 1}1231", page_count=100)
        pat = re.compile(_RPT_ANN.format(y=y))
    else:
        js = dart_get("list", corp_code=cc, bgn_de=f"{y}0101", end_de=f"{y + 1}0331", pblntf_ty="A", page_count=100)
        pat = re.compile(rf"(반기|분기)보고서\s*\({y}\.{_RPT_INT.get(rc, '06')}\)")
    best = None
    for r in sorted(js.get("list", []) or [], key=lambda r: r["rcept_dt"]):   # 정정본은 뒤에 오므로 마지막 것
        m = pat.search((r.get("report_nm") or "").strip())
        if not m:
            continue
        nm = r["report_nm"]
        if rc == "11011" and "감사보고서" in nm and ("연결" in nm) != (fs == "CFS"):
            if best and "사업보고서" in best[1]:
                continue
            best = best or (r["rcept_no"], nm)            # 구분이 안 맞는 감사보고서는 다른 후보가 없을 때만
            continue
        if best and "사업보고서" in best[1] and "사업보고서" not in nm:
            continue
        best = (r["rcept_no"], nm)
    return best


def backfill(con=None, limit=None, years=4, workers=4, codes=None, budget_sec=None):
    """→ 상각비를 새로 채운 (회사, 기간) 수. budget_sec: 이 시간(초)이 지나면 묶음 경계에서 멈춤(2026-10-30: 야간 수집이 4,500건에 170분을 다 써 다른 단계·사이트 반영이 끊김)"""
    import common
    import time as _time
    t0 = _time.time()
    from concurrent.futures import ThreadPoolExecutor
    from datetime import date
    from financials import build_kpi
    con = con or connect()
    ensure(con)
    con.execute("CREATE TABLE IF NOT EXISTS da_try (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, rcept_no TEXT, ok INTEGER, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, rcept_no))")
    y0 = str(date.today().year - years)
    tried = {(r[0], r[1], r[2]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code FROM da_try WHERE ok=0 AND at >= date('now','-30 day') AND at >= '2026-10-31 03:30'")}   # 붙은 제목 분리(10-31 12:40 KST) 전 실패 기록은 무효(그 전: 단위 수정 patch219 10-30 07:30)
    rows = con.execute("""SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no FROM fin_kpi
                          WHERE da IS NULL AND op_income IS NOT NULL AND bsns_year >= ? ORDER BY bsns_year, reprt_code""", (y0,)).fetchall()
    own = {}                                               # (cc,y,rc) → {fs: 접수번호}
    for cc, y, rc, fs, rn in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no FROM fin_kpi WHERE bsns_year >= ?", (y0,)):
        own.setdefault((cc, y, rc), {})[fs] = rn
    # 2026-12-23 사용자 '빈칸 보강 집중': 한 구분만 채워지면(ok=1) 그 기간이 매일 밤 다시 대상이 되어 같은 문서를 또 받고(DART 낭비)
    #   빈 구분은 그 문서에 없어서(연결감사보고서에 별도 주석 없음) 끝내 안 채워짐 — 12/23 하루 '확보 3,267건'에도 최근 4분기 빈칸은 1,170→1,042
    #   → (기간·구분·문서) 단위로 30일 안에 읽은 조합은 건너뛰고, 그 문서에 해당 구분이 없었으면 구분에 맞는 문서를 DART 목록에서 다시 찾음
    con.execute("CREATE TABLE IF NOT EXISTS da_try_fs (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, rcept_no TEXT, res TEXT, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div, rcept_no))")
    if not con.execute("SELECT 1 FROM da_try_fs LIMIT 1").fetchone():
        # 첫 실행: 지금까지 읽은 결과로 채워 둠 — ① 주석값은 있는데 KPI가 상식 점검으로 버린 구분: 같은 문서 재독 불필요('read')
        #   ② 같은 문서에서 다른 구분만 나온 빈 구분: 그 문서엔 이 구분 주석이 없음('nofs' → 다음에 구분에 맞는 문서를 찾음)
        con.execute("""INSERT OR IGNORE INTO da_try_fs SELECT k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, n.rcept_no, 'read', datetime('now')
                       FROM fin_kpi k JOIN da_notes n ON n.corp_code=k.corp_code AND n.bsns_year=k.bsns_year AND n.reprt_code=k.reprt_code AND n.fs_div=k.fs_div
                       WHERE k.da IS NULL AND n.src='backfill' AND n.fetched_at >= datetime('now','-30 day')""")
        con.execute("""INSERT OR IGNORE INTO da_try_fs SELECT k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, n.rcept_no, 'nofs', datetime('now')
                       FROM fin_kpi k JOIN da_notes n ON n.corp_code=k.corp_code AND n.bsns_year=k.bsns_year AND n.reprt_code=k.reprt_code AND n.fs_div<>k.fs_div
                       WHERE k.da IS NULL AND n.src='backfill' AND n.fetched_at >= datetime('now','-30 day')
                         AND NOT EXISTS (SELECT 1 FROM da_notes m WHERE m.corp_code=k.corp_code AND m.bsns_year=k.bsns_year AND m.reprt_code=k.reprt_code AND m.fs_div=k.fs_div)""")
        con.commit()
    tfs = {}
    for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no, res FROM da_try_fs WHERE at >= datetime('now','-30 day')"):
        tfs[(r[0], r[1], r[2], r[3], r[4])] = r[5]
    listed = {r[0] for r in con.execute("SELECT corp_code FROM company WHERE market IN ('KOSPI','KOSDAQ','KONEX')")}
    need = {}
    for cc, y, rc, fs, rn in rows:
        if ((cc, y, rc) in tried and not codes) or (codes and cc not in codes):
            continue
        need.setdefault((cc, y, rc), set()).add(fs)
    todo = []                                              # (cc, y, rc, rcept, {fs들}) — 같은 문서는 한 번만
    skipped = 0
    for (cc, y, rc), fss in need.items():
        by = {}
        for fs in fss:
            rn = (own.get((cc, y, rc), {}).get(fs) or "")
            if not rn or ":" in rn:
                alt = [v for k, v in own.get((cc, y, rc), {}).items() if v and ":" not in v]
                rn = alt[0] if alt else None
            if rn and tfs.get((cc, y, rc, fs, rn)) == "nofs":
                rn = None                                  # 빌린 문서에 이 구분 주석이 없었음 → 구분에 맞는 문서를 새로 찾음
            if not codes and tfs.get((cc, y, rc, fs, rn or "")) in ("read", "nofs"):
                skipped += 1                               # 같은 문서를 30일 안에 이미 읽음 — 다시 받아도 같은 결과
                continue
            by.setdefault((rn, None if rn else fs), set()).add(fs)
        for (rn, _), s_ in by.items():
            todo.append((cc, y, rc, rn, s_))
    _y1 = __import__("datetime").date.today().year - 1   # 2026-12-22 사용자: 최근 분기 EBITDA·LTM 빈칸이 많음 → 작년·올해 분기(LTM에 쓰는 기간)를 오래된 연간보다 먼저
    todo.sort(key=lambda t: (t[0] not in listed, int(t[1]) < _y1, t[2] not in ("11011", "11012"), -int(t[1]), t[2]))   # 사이트에 보이는 연간·반기 먼저(분기는 뒤), 최근 연도부터(2026-10-29 23:50: 2022부터 채우니 화면에 안 보이는 연도에 한도를 먼저 씀 → 2026 반기·2025·2024 순)
    if limit:
        todo = todo[:limit]
    print(f"[da_backfill] 상각비 빈 행 {len(rows)}건 → 보고서 {len(todo)}건(최근 {years}개 사업연도, 30일 내 실패분·같은 문서 재독 {skipped}건 제외, 상장사 먼저) · 병렬 {workers}", flush=True)

    def work(t):
        cc, y, rc, rn, fss = t
        if common.QUOTA_HIT:
            return t, None, None
        nm = None
        if not rn:
            hit = _resolve_rcept(cc, y, rc, sorted(fss)[0])
            if not hit:
                return t, "", None
            rn, nm = hit
            if all(tfs.get((cc, y, rc, f, rn)) == "nofs" for f in fss):
                return t, "", None                         # 다시 찾아도 같은(이 구분 주석이 없는) 문서 — 받지 않음
            _rn_nm[rn] = nm
        xml = fetch_document_xml(rn)
        secs = extract_notes_v2(xml)
        XML[(cc, y, rc, rn)] = xml                         # 직접 탐색은 필요할 때만(2026-10-30: 매번 돌리니 건당 4초 → 야간 2,400건에 170분)
        if codes:                                          # --codes(소수 진단) 실행이면 못 찾은 원인 파악용 구조 요약
            DIAG[(cc, y, rc, rn)] = (f"TITLE {len(re.findall(r'<TITLE', xml, flags=re.I))} · SECTION {len(re.findall(r'<SECTION-', xml, flags=re.I))} · "
                                     f"{len(xml) // 1000}KB · 절 {len(secs)}: " + " / ".join(f"{s['t'][:20]}({s.get('fs')})" for s in secs[:25])
                                     + " · 성격별 문구 " + str(len(re.findall(r'성격별', xml))) + " · " + _diag_notes_struct(xml))
        return t, rn, secs

    got = i = 0
    got_kpi = [0]
    stat = {}                                              # (y, rc) → {ok, 절없음, 절있음_상각없음, 보고서없음, 오류}
    # 2026-10-30: 20건씩 묶어 가장 느린 1건을 기다리던 구조(대형사 사업보고서 1건 20~30초 → 분당 14건) → 끝나는 순서대로 처리하고 빈자리를 채움, 병렬 8
    from concurrent.futures import wait, FIRST_COMPLETED
    workers = max(workers, 8)
    with ThreadPoolExecutor(workers) as ex:
        pending, nxt, stop = set(), 0, False
        while (pending or nxt < len(todo)) and not stop:
            while nxt < len(todo) and len(pending) < workers * 2:
                pending.add(ex.submit(_safe, work, todo[nxt])); nxt += 1
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            res = [f.result() for f in done]
            for t, rn, secs in res:
                i += 1
                cc, y, rc, _rn0, fss = t
                if rn is None:
                    continue                                # 한도·오류 — 기록 없이 다음 실행에서 다시
                ok = 0
                if True:
                    # 연결·별도 주석이 둘 다 있는 문서(사업·반기보고서)만 구분별로 읽음. 감사보고서는 주석 제목이 '주석' 하나라 별도로 표시되므로
                    # 구분을 무시하고 읽어, 그 문서를 접수번호로 가진 구분(연결감사보고서 → 연결)에만 저장
                    doc_fs = {s.get("fs") for s in (secs or []) if s.get("fs")}
                    tagged = doc_fs >= {"CFS", "OFS"}
                    mine = {fs for fs, v in own.get((cc, y, rc), {}).items() if v == rn}
                    if not tagged and not mine:
                        # 2026-12-21 LS오토모티브 2023: 연결·별도 행 접수번호가 둘 다 '…:전기'라 DART 목록에서 찾은 보고서는 어느 구분 것인지(mine)가 비어
                        #   연결감사보고서 값(935억)이 별도 칸에도 그대로 들어감 → 문서의 주석 구분(연결감사보고서 '주석' = 연결) 또는 보고서명으로 정함
                        mine = set(doc_fs) if len(doc_fs) == 1 else ({"CFS"} if (_rn_nm.get(rn) or "").find("연결") >= 0 else {"OFS"} if "감사보고서" in (_rn_nm.get(rn) or "") else set())
                        if not mine:
                            mine = {"_없음"}                # 구분을 못 정하면 어느 칸에도 넣지 않음(종전: 양쪽에 같은 값)
                    if doc_fs:                              # 2026-11-04: 받은 원문의 성격별/현금흐름 조정 표 값도 보관(da_direct) — build_kpi가 고른 값보다 크면 보정
                        #   2026-12-21: 연결·별도가 한 문서에 다 있을 때만 하던 것을 구분이 표시된 주석이면 그 구분에 대해 — 감사보고서(연결·별도 따로)도 연결 대조가 걸리게
                        try:
                            con.execute("""CREATE TABLE IF NOT EXISTS da_direct (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, da REAL, how TEXT, rcept_no TEXT, at TEXT,
                                           PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))""")
                            for _fs in sorted(doc_fs & {"CFS", "OFS"}):
                                _v, _how = direct_from_secs(secs, _fs, rc != "11011")
                                if _v:
                                    con.execute("INSERT OR REPLACE INTO da_direct VALUES (?,?,?,?,?,?,?,?)", (cc, y, rc, _fs, _v, _how, rn, now()))
                        except Exception:  # noqa
                            pass
                    for fs in sorted(fss):
                        if not tagged and mine and fs not in mine:
                            continue                        # 구분 하나뿐인 문서(감사보고서)는 자기 구분에만
                        r = da_from_secs(secs or [], fs=fs if tagged else None, interim=rc != "11011")
                        if not r["da"] and not tagged and ((mine == {fs}) or (not mine and fs == "CFS")):
                            if (cc, y, rc, rn) not in SCAN:
                                SCAN[(cc, y, rc, rn)] = _da_scan(XML.get((cc, y, rc, rn)), interim=rc != "11011")
                            if SCAN[(cc, y, rc, rn)]:
                                r = {"dep": None, "amort": None, "rou": None, "da": SCAN[(cc, y, rc, rn)]}   # 구분 하나뿐인 문서만 — 사업보고서는 연결·별도 표가 둘 다 있어 첫 표가 어느 쪽인지 모름
                        if r["da"]:
                            con.execute("INSERT OR REPLACE INTO da_notes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                        (cc, y, rc, fs, r["dep"], r["amort"], r["rou"], r["da"], rn, "backfill", now()))
                            ok = 1
                    for fs in sorted(fss):
                        _res = "nofs" if (not tagged and mine and fs not in mine) else "read"
                        con.execute("INSERT OR REPLACE INTO da_try_fs VALUES (?,?,?,?,?,?,datetime('now'))", (cc, y, rc, fs, rn or "", _res))
                    if ok:
                        build_kpi(con, cc, y, rc)
                        _new = con.execute(f"SELECT COUNT(*) FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND da IS NOT NULL AND fs_div IN ({','.join('?' * len(fss))})",
                                           (cc, y, rc, *sorted(fss))).fetchone()[0]
                        got_kpi[0] += _new                  # 실제로 KPI 빈칸이 채워진 구분 수(종전 '확보'는 주석에서 값을 찾은 문서 수 — 상식 점검에 걸려도 셈)
                        got += 1
                        if codes:                                   # 진단: 주석에서 찾았는데 KPI에 안 들어간 경우(2026-10-30 소노인터내셔널) — build_kpi 판정 근거 출력
                            for fs in sorted(fss):
                                kp = con.execute("SELECT da, total_assets, op_income, typeof(bsns_year) FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, y, rc, fs)).fetchone()
                                dn = con.execute("SELECT da, typeof(bsns_year), src FROM da_notes WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, y, rc, fs)).fetchone()
                                pr = con.execute("SELECT bsns_year, da FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code='11011' AND bsns_year<? AND da IS NOT NULL ORDER BY bsns_year DESC LIMIT 1", (cc, fs, y)).fetchone()
                                nraw = con.execute("SELECT COUNT(*) FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, y, rc, fs)).fetchone()[0]
                                print(f"[da_backfill] 진단 {cc} {y}/{rc}/{fs}: fin_kpi={tuple(kp) if kp else None} · da_notes={tuple(dn) if dn else None} · 직전연간={tuple(pr) if pr else None} · fin_raw {nraw}행 · y타입 {type(y).__name__}", flush=True)
                st = stat.setdefault((y, rc), {"ok": 0, "절없음": 0, "절있음_상각없음": 0, "보고서없음": 0, "오류": 0})
                kind = "ok" if ok else "보고서없음" if not rn else "오류" if secs is None else "절없음" if not secs else "절있음_상각없음"
                st[kind] += 1
                if kind == "절있음_상각없음" and len(st.setdefault("_ex", [])) < 12:   # 표본(접수번호·절 제목) — 다음 파서 개선 대상 고르기용(2026-10-30: 2024 연간 421건)
                    st["_ex"].append(f"{cc}:{rn}:" + "/".join(x["t"][:12] for x in secs if re.search(r"유형|무형|사용권|성격|현금흐름", x["t"]))[:160])
                if not ok and codes:
                    print(f"[da_backfill] 못 찾음 {cc} {y}/{rc} {rn or '보고서 없음'} — {DIAG.get((cc, y, rc, rn), '')}", flush=True)
                con.execute("INSERT OR REPLACE INTO da_try VALUES (?,?,?,?,?,datetime('now'))", (cc, y, rc, rn or "", ok))
                XML.pop((cc, y, rc, rn), None); SCAN.pop((cc, y, rc, rn), None)
            con.commit()
            if i % 200 < len(res):
                print(f"[da_backfill] {i}/{len(todo)} · 상각비 확보 {got}(KPI 채움 {got_kpi[0]}) · DART {common.CALLS}콜", flush=True)
            if common.QUOTA_HIT:
                print(f"[da_backfill] DART 한도 도달 — {i}/{len(todo)}에서 중단(다음 실행에서 이어감)", flush=True)
                stop = True
            if budget_sec and _time.time() - t0 > budget_sec:
                print(f"[da_backfill] 시간 예산 {budget_sec // 60}분 소진 — {i}/{len(todo)}에서 중단(다음 실행에서 이어감)", flush=True)
                stop = True
        for f in pending:                                  # 중단 시 아직 안 끝난 다운로드는 결과만 버림(저장 안 함 → 다음 실행에서 다시)
            f.cancel()
    print(f"[da_backfill] 완료 {i}/{len(todo)} · 상각비 확보 {got} · KPI 빈칸 채움 {got_kpi[0]}", flush=True)
    for k in sorted(stat):                                 # 기간별 성공·실패 원인(2026-10-29: 400~1000번째 600건 중 1건 성공 — 원인 추적용)
        print(f"[da_backfill]   {k[0]}/{k[1]}: " + " · ".join(f"{a} {b}" for a, b in stat[k].items() if b and a != "_ex"), flush=True)
        for ex_ in stat[k].get("_ex", []):
            print(f"[da_backfill]     표본 {ex_}", flush=True)
    return got


def _diag_notes_struct(xml):
    """진단용(2026-10-31): '주석' TITLE이 어떤 SECTION 안에 있고, 그 SECTION에 하위 SECTION·TITLE이 몇 개인지 + 주석 본문 첫 600자의 태그 모양.
    우진비앤지 등 '절있음_상각없음' 보고서는 TITLE 70개·SECTION 52개로 주석 TITLE이 자기 SECTION 없이 상위 절 안에 묻혀 있을 가능성 점검"""
    out = []
    try:
        for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml, flags=re.S | re.I):
            t = _strip(m.group(1)).replace(" ", "")
            if not re.search(r"재무제표주석", t) or len(out) >= 2:
                continue
            opens = [(mm.start(), mm.group(1)) for mm in re.finditer(r"<SECTION-(\d)[^>]*>", xml[:m.start()], flags=re.I)]
            closes = [(mm.start(), mm.group(1)) for mm in re.finditer(r"</SECTION-(\d)>", xml[:m.start()], flags=re.I)]
            depth = {}
            for _, lv in opens:
                depth[lv] = depth.get(lv, 0) + 1
            for _, lv in closes:
                depth[lv] = depth.get(lv, 0) - 1
            enclosing = sorted(lv for lv, n in depth.items() if n > 0)
            nxt = re.search(r"<(SECTION-\d|TITLE)[^>]*>", xml[m.end():m.end() + 400000], flags=re.I)
            body = xml[m.end():m.end() + 700]
            tags = re.findall(r"<([A-Z][A-Z0-9-]*)", body, flags=re.I)[:14]
            raw = xml[m.end():m.end() + 4000]
            k = raw.find("1. ")                                  # 첫 항목 제목('1. 일반사항' 등) 주변 원문 그대로(태그 포함) — 제목 줄 패턴(_HEAD_RE)이 왜 안 맞는지 확인용
            raw = raw[max(0, k - 200):k + 600] if k >= 0 else raw[:800]
            heads = [ln[:40] for ln in _strip(xml[m.end():m.end() + 150000]).split("\n") if re.match(r"\s*\d{1,2}\s*[.．]\s*\S", ln)][:14]
            out.append(f"{t[:14]}: 감싼 SECTION 레벨 {enclosing or '없음'} · 다음 태그 {nxt.group(1) if nxt else '없음'}@{nxt.start() if nxt else -1} · 본문 태그 {','.join(tags)} · {_strip(body)[:120]!r} · 숫자줄 {heads} · 원문 {raw!r}")
    except Exception as e:  # noqa
        out.append(f"진단 오류 {e}")
    return " ‖ ".join(out) or "주석 TITLE 없음"


def _safe(fn, t):
    try:
        return fn(t)
    except Exception as e:  # noqa
        import common
        if common.QUOTA_HIT or "한도" in str(e):
            common.QUOTA_HIT = True
            return t, None, None                            # 한도 — 기록 없이 다음 실행에서
        print(f"[da_backfill] {t[0]} {t[1]}/{t[2]} 실패: {str(e)[:60]}", flush=True)
        return t, "", None                                  # 그 밖의 오류는 시도 기록(30일 뒤 재시도)


_NAT_HEAD = re.compile(r"비\s*용\s*의\s*성\s*격\s*별\s*분\s*류")
_NAT_SIG = re.compile(r"(급여|퇴직급여|복리후생|지급수수료|원재료|상품|재고자산의?변동)")


def _da_scan(xml, interim=False):
    """주석 절 구분을 못 하는 원문(감사보고서 등 — 2026-10-29 소노인터내셔널: 절 0개)용 직접 탐색.
    '비용의 성격별 분류' 문구 뒤 표 3개 안에서, 급여·지급수수료 등 성격별 항목과 상각비 행이 함께 있는 첫 표(=당기) → 상각비 합.
    유형자산 변동표의 '감가상각비' 행을 잘못 집지 않도록 성격별 항목 2개 이상을 요구."""
    for m in _NAT_HEAD.finditer(xml or ""):
        seg = xml[m.start():m.start() + 60000]
        bl = _blocks(seg)
        first3 = [id(b["tbl"]) for b in bl if "tbl" in b][:3]
        for tb in _nat_tables(bl):                     # 2026-12-21: 판관비 내역 표 제외(LS오토모티브)
            if id(tb) not in first3:
                break
            rows = tb["rows"]
            sig = sum(1 for r in rows if r and _NAT_SIG.search((r[0] or "").replace(" ", "")))
            if sig < 2:
                continue
            v = _da_from_nature(tb, interim)
            if v:
                return v
    return None


def fix_1235(con, force=False):
    """2026-12-21 사용자 승인('1235 먼저'): 상각비 오독 정리 — 한 번만(da_fix_done 표에 기록), DART 0콜·AI 0.
    LS오토모티브 원문 대조로 확인한 세 가지 오류의 기존 저장분을 지우고 KPI를 다시 계산한다. 지운 칸은 뒤 단계(da_backfill·da_direct)가 고친 파서로 다시 채움.
      ① 연결감사보고서 주석이 '주석' 제목이라 별도로 분류돼 연결 값이 별도 칸 da_direct에 들어간 행 → 삭제(그 문서가 별도 행의 접수번호가 아닐 때)
      ② ':전기' 행에서 DART 목록으로 찾은 감사보고서 값이 연결·별도 양쪽에 같은 값으로 들어간 행(da_notes backfill, 같은 접수번호·같은 값) → 둘 다 삭제
      ③ 보관 주석(사업·분기보고서)의 성격별 직접값을 고친 파서로 재계산(build_direct)
      ④ 연결 상각비 < 별도×0.9 인 행을 새 상식 점검으로 재계산(주석 값이면 버려지고 빈칸 → da_backfill이 다시 읽음)"""
    from financials import build_kpi
    con.execute("CREATE TABLE IF NOT EXISTS da_fix_done (name TEXT PRIMARY KEY, at TEXT, note TEXT)")
    if not force and con.execute("SELECT 1 FROM da_fix_done WHERE name='1235'").fetchone():
        print("[da-fix1235] 이미 실행됨 — 건너뜀", flush=True)
        return 0
    keys = set()
    # ①
    n1 = 0
    if con.execute("SELECT name FROM sqlite_master WHERE name='da_direct'").fetchone():
        bad = con.execute("""SELECT d.corp_code, d.bsns_year, d.reprt_code, d.fs_div FROM da_direct d
                             JOIN fin_kpi mine ON mine.corp_code=d.corp_code AND mine.bsns_year=d.bsns_year AND mine.reprt_code=d.reprt_code AND mine.fs_div=d.fs_div
                             JOIN fin_kpi oth ON oth.corp_code=d.corp_code AND oth.bsns_year=d.bsns_year AND oth.reprt_code=d.reprt_code AND oth.fs_div<>d.fs_div
                             WHERE d.rcept_no=oth.rcept_no AND COALESCE(mine.rcept_no,'')<>d.rcept_no AND mine.rcept_no NOT LIKE '%:%'""").fetchall()
        for k in bad:
            con.execute("DELETE FROM da_direct WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", k)
            keys.add(tuple(k[:3])); n1 += 1
    # ②
    dup = con.execute("""SELECT c.corp_code, c.bsns_year, c.reprt_code FROM da_notes c JOIN da_notes o
                         ON o.corp_code=c.corp_code AND o.bsns_year=c.bsns_year AND o.reprt_code=c.reprt_code AND o.fs_div='OFS'
                         WHERE c.fs_div='CFS' AND c.src='backfill' AND o.src='backfill' AND c.rcept_no=o.rcept_no AND c.da=o.da""").fetchall()
    for k in dup:
        con.execute("DELETE FROM da_notes WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND src='backfill'", tuple(k))
        con.execute("DELETE FROM da_try WHERE corp_code=? AND bsns_year=? AND reprt_code=?", tuple(k)) if con.execute("SELECT name FROM sqlite_master WHERE name='da_try'").fetchone() else None
        keys.add(tuple(k))
    con.commit()
    for k in sorted(keys):
        build_kpi(con, *k)
    con.commit()
    # ③
    try:
        chg3 = build_direct(con)
    except Exception as e:  # noqa
        print(f"[da-fix1235] build_direct 오류: {e}", flush=True); chg3 = []
    # ④
    low = con.execute("""SELECT c.corp_code, c.bsns_year, c.reprt_code FROM fin_kpi c JOIN fin_kpi o
                         ON o.corp_code=c.corp_code AND o.bsns_year=c.bsns_year AND o.reprt_code=c.reprt_code AND o.fs_div='OFS'
                         WHERE c.fs_div='CFS' AND c.da IS NOT NULL AND o.da IS NOT NULL AND c.da < o.da*0.9 AND COALESCE(c.da_src,'')<>'본문'""").fetchall()
    for k in low:
        build_kpi(con, *k)
    con.commit()
    still = con.execute("""SELECT COUNT(*) FROM fin_kpi c JOIN fin_kpi o ON o.corp_code=c.corp_code AND o.bsns_year=c.bsns_year AND o.reprt_code=c.reprt_code AND o.fs_div='OFS'
                           WHERE c.fs_div='CFS' AND c.da < o.da*0.9""").fetchone()[0]
    note = f"①별도칸 연결값 {n1} · ②양쪽복사 {len(dup)}기간 · ③직접값 재계산 바뀜 {len(chg3)} · ④연결<별도 재점검 {len(low)}건(남은 {still}, 본문값)"
    print(f"[da-fix1235] {note}", flush=True)
    con.execute("INSERT OR REPLACE INTO da_fix_done VALUES ('1235', datetime('now'), ?)", (note,))
    con.commit()
    return len(keys) + len(low)


def fix_1224(con, force=False):
    """2026-12-23 상각비 정합성 점검(한 분기만 4배 이상·1/4 이하 244건) 원인 정리 — 1회, DART 0:
    보관된 주석(최신·연간)을 고친 파서로 다시 계산(소계 이중합산 제거, 사용권 상각비 포함)하고 바뀐 기간의 KPI를 다시 계산"""
    con.execute("CREATE TABLE IF NOT EXISTS da_fix_done (name TEXT PRIMARY KEY, at TEXT, note TEXT)")
    if not force and con.execute("SELECT 1 FROM da_fix_done WHERE name='1224'").fetchone():
        print("[da_fix1224] 이미 실행됨 — 건너뜀", flush=True)
        return 0
    # 잘못된 칸에 든 행 때문에 덮어써진 그 구분 보고서는 시도 기록을 지워 다시 읽게 함
    redo = [r[0] for r in con.execute("""SELECT DISTINCT m.rcept_no FROM da_direct d
              JOIN fin_kpi o ON o.corp_code=d.corp_code AND o.bsns_year=d.bsns_year AND o.reprt_code=d.reprt_code AND o.fs_div<>d.fs_div AND o.rcept_no=d.rcept_no
              JOIN fin_kpi m ON m.corp_code=d.corp_code AND m.bsns_year=d.bsns_year AND m.reprt_code=d.reprt_code AND m.fs_div=d.fs_div
              WHERE m.rcept_no IS NOT NULL AND m.rcept_no<>d.rcept_no AND m.rcept_no NOT LIKE '%:%'""")]
    con.execute("CREATE TABLE IF NOT EXISTS da_dtry (rcept_no TEXT PRIMARY KEY, n INTEGER, at TEXT)")
    con.executemany("DELETE FROM da_dtry WHERE rcept_no=?", [(x,) for x in redo])
    print(f"[da_fix1224] 다른 구분 보고서 값이 든 직접값 {len(redo)}건 → 정리", flush=True)
    fix_1222(con, force=True)
    chg = build_direct(con)
    from financials import rebuild_kpi_all
    print("[da_fix1224] KPI 전체 재계산:", rebuild_kpi_all(con), "건", flush=True)   # 상식 점검 규칙도 바뀌어 전 기간 재계산 필요
    for k, b, a in chg[:40]:
        print(f"[da_fix1224]   {'/'.join(k)}: {(b[0] or 0)/1e8:.1f}({b[1]}) → {(a[0] or 0)/1e8:.1f}({a[1]})", flush=True)
    con.execute("INSERT OR REPLACE INTO da_fix_done VALUES ('1224', datetime('now'), ?)", (f'상각비 바뀜 {len(chg)}행',))
    con.commit()
    return len(chg)


def fix_1222(con, force=False):
    """2026-12-22 사용자 '문제 계속 찾아' — 원문 대조(하나손해보험·한국도심공항): 연결감사보고서 주석으로 만든 상각비가 별도(OFS)로 저장된 기존 행 정리. 1회, DART 0.
    판단: 그 행의 접수번호가 같은 기간 다른 구분(연결) KPI의 접수번호와 같고 자기 구분 KPI의 접수번호와 다르면 → 다른 구분으로 옮김(그 구분에 이미 행이 있으면 삭제). 이후 KPI 재계산."""
    from financials import build_kpi
    con.execute("CREATE TABLE IF NOT EXISTS da_fix_done (name TEXT PRIMARY KEY, at TEXT, note TEXT)")
    if not force and con.execute("SELECT 1 FROM da_fix_done WHERE name='1222'").fetchone():
        print("[da-fix1222] 이미 실행됨 — 건너뜀", flush=True)
        return 0
    rc_of = {(r[0], r[1], r[2], r[3]): r[4] for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no FROM fin_kpi WHERE rcept_no IS NOT NULL")}
    keys, moved, dropped = set(), 0, 0
    for tbl in ("da_notes", "da_direct"):
        if not con.execute("SELECT name FROM sqlite_master WHERE name=?", (tbl,)).fetchone():
            continue
        rows = con.execute(f"SELECT corp_code, bsns_year, reprt_code, fs_div, rcept_no FROM {tbl} WHERE rcept_no IS NOT NULL AND rcept_no NOT LIKE '%:%'").fetchall()
        have = {tuple(r[:4]) for r in rows}
        for cc, y, rc, fs, rn in rows:
            oth = "CFS" if fs == "OFS" else "OFS"
            mine, other = rc_of.get((cc, y, rc, fs)), rc_of.get((cc, y, rc, oth))
            if not other or other != rn or mine == rn:
                continue
            if (cc, y, rc, oth) in have:
                con.execute(f"DELETE FROM {tbl} WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, y, rc, fs)); dropped += 1
            else:
                con.execute(f"UPDATE {tbl} SET fs_div=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (oth, cc, y, rc, fs)); moved += 1
                have.add((cc, y, rc, oth))
            have.discard((cc, y, rc, fs)); keys.add((cc, y, rc))
    con.commit()
    for k in sorted(keys):
        build_kpi(con, *k)
    note = f"연결 보고서 값을 별도 칸에서 연결 칸으로 이동 {moved} · 중복 삭제 {dropped} · KPI 재계산 {len(keys)}기간"
    print(f"[da-fix1222] {note}", flush=True)
    con.execute("INSERT OR REPLACE INTO da_fix_done VALUES ('1222', datetime('now'), ?)", (note,))
    con.commit()
    return len(keys)
