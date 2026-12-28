"""의심 숫자 AI 원문 판정(Sonnet) — 2026-11-09 사용자 승인: '1번(의심 숫자 원문 대조)부터, 예산 50달러 이내'

설계
  ① 대상은 규칙으로 이미 걸러 둔 의심 행만: 사이트 상각비가 주석 '비용의 성격별 분류/현금흐름 조정' 직접값보다 1% 넘게 큰 행
     (보정 규칙은 '작으면 주석값으로'만 하고 큰 쪽은 그대로 뒀음 — 영업외 상각인지 오독인지 판단 불가였던 행)
  ② 보고서 원문(DART 1콜)에서 현금흐름표 본문의 상각 줄 + 주석(현금흐름·성격별·유형/무형/사용권/투자부동산 변동표)의 상각 행만 추려 Sonnet에 준다
  ③ 모델은 주어진 원문 숫자만으로 그 기간 누적 상각비 합계(유형 감가 + 사용권 + 무형 + 투자부동산)와 근거 문구를 JSON으로 낸다
  ④ 결과는 ai_verify 표에만 기록 — 사이트 값은 자동으로 바꾸지 않음(표본 검토 후 반영 여부를 사용자와 정함)
  ⑤ 예산: 호출마다 실제 토큰으로 비용 누적, VERIFY_AI_BUDGET(기본 50달러, 전 실행 누적) 넘으면 시작/계속하지 않음
"""
import json
import os
import re
import threading

from common import connect, now

MODEL = os.environ.get("VERIFY_AI_MODEL", "claude-sonnet-5-5")
PRICE_IN, PRICE_OUT = {"claude-haiku-4-5": (1.0, 5.0), "claude-sonnet-4-5": (3.0, 15.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.1, 0.5)}.get(MODEL, (3.0, 15.0))
BUDGET = float(os.environ.get("VERIFY_AI_BUDGET", "30"))   # 11-10 $20 단계 감사 10/10 일치·달러당 11.6건 → $30 단계   # 2026-11-09 사용자 "10달러 예산 범위 내에서 한번 해봐"(전 실행 누적) → $10 감사 통과 후 $20 단계(11-09 승인: 20→30→50 순차, 11-10 "유지 + 이중계상 차단")

PROMPT = """당신은 회계 감사인이다. 아래는 한 회사 {period} {fs} 재무제표의 원문 발췌(현금흐름표 본문의 상각 관련 줄, 주석 중 상각이 들어간 표 전체와 사용권·리스·상각 문장)다.
이 기간 누적(분기·반기는 '누적' 열, 연간은 당기 열) 상각비 합계 = 유형자산 감가상각비 + 사용권자산 상각비 + 무형자산 상각비 + 투자부동산 감가상각비 를 구하라.
규칙:
- 주어진 원문 숫자만 쓴다. 추측·외부 지식 금지. 전기(비교기간) 열·3개월 열을 쓰지 않는다.
- 같은 금액이 여러 표에 중복될 수 있다(예: 사용권자산이 유형자산 변동표의 한 종류로 이미 포함). 이중으로 더하지 않는다.
- [재무상태표 본문]에 사용권자산 줄이 따로 없고 유형자산만 있으면 유형자산 변동표의 감가상각비에 사용권 상각이 이미 들어 있을 수 있다. 현금흐름 조정 표의 감가상각비가 유형 변동표 합계와 같으면 사용권을 따로 더하지 않는다.
- 현금흐름 조정 표가 있으면 네 항목 합계가 그 표의 상각 항목 합계와 맞는지 확인하고, 다르면 reason에 이유를 적는다.
- 대손상각비·손상차손·처분손실·사채할인발행차금 상각·이자비용은 제외.
- 표의 단위(원·천원·백만원)를 확인해 원 단위로 환산한다.
- 사용권자산(리스) 상각비가 원문 어디에든(표의 '상각' 열, 문장) 있으면 반드시 포함한다. 리스 주석·사용권자산 변동표가 있는데 이 기간 사용권 상각비를 찾지 못하면 da_won을 null, verdict를 '판단불가'로 한다.
- 무형자산 상각비도 같다: 무형자산 변동표가 있는데 상각액을 찾지 못하면 null.
- 참고로 사이트 값 A={a}원, 주석 성격별/현금흐름 표 값 B={b}원이다. 둘 중 하나에 맞추려 하지 말고 원문으로 독립적으로 계산하라.
다음 JSON으로만 답하라:
{{"da_won": 숫자 또는 null, "components": {{"유형": 숫자|null, "사용권": 숫자|null, "무형": 숫자|null, "투자부동산": 숫자|null}},
 "source": "현금흐름표 본문|현금흐름 주석|성격별 주석|변동표", "evidence": "근거가 된 원문 행을 그대로 1~3줄",
 "verdict": "A|B|둘다아님|판단불가", "reason": "한 문장"}}

원문 발췌:
"""

_KEEP = re.compile(r"상각|감가")
_DROP = re.compile(r"대손|손상|처분|이자|사채|할인|누계액")



def _think(model):
    """2026-12-05: 5.5 모델은 thinking이 기본 ON이라 max_tokens를 생각에 다 써 text 블록이 비는 사고(haiku-5-5 20사 전부 실패, $0.53).
    haiku-5-5는 disabled, sonnet-5-5는 disabled 거부 → between_tools(도구 없으면 text만). 4.5 모델은 기본 OFF라 그대로."""
    m = str(model)
    if "haiku-5-5" in m:
        return {"thinking": {"type": "disabled"}}
    if "sonnet-5-5" in m or "opus-4-8" in m:
        return {"thinking": {"type": "between_tools"}} if "sonnet-5-5" in m else {}
    return {}

def _sections(xml_text):
    """절 본문 목록(안쪽 절부터). 정기보고서는 SECTION-1 'III. 재무에 관한 사항' 안에 재무제표 절이 들어 있어, 한 정규식으로 훑으면 바깥 절에 먹혀 재무상태표·현금흐름표 본문을 못 봤음(2026-12-26)"""
    return [m.group(1) for lv in (3, 2, 1) for m in re.finditer(rf"<SECTION-{lv}\b[^>]*>(.*?)</SECTION-{lv}>", xml_text, flags=re.S | re.I)]


def _tlines(sec):
    """절 본문을 표의 한 행 = 한 줄('칸 | 칸 | …')로. business._strip은 칸 안의 <P>에서 줄을 바꿔 계정명과 금액이 갈라지고 <TE> 칸도 못 갈라,
    재무상태표·현금흐름표 본문 줄이 한 건도 안 잡혔음(2026-12-28 사용자 지적: 사용권 판별이 전부 None)"""
    from business import _strip
    def tr(m):
        cells = [re.sub(r"\s+", " ", _strip(c)).strip() for c in re.findall(r"<T[DHEU]\b[^>]*>(.*?)</T[DHEU]>", m.group(1), flags=re.S | re.I)]
        return "<P>" + " | ".join(cells).replace("<", "&lt;") + "</P>" if any(cells) else ""
    return _strip(re.sub(r"<TR\b[^>]*>(.*?)</TR>", tr, sec, flags=re.S | re.I)).splitlines()


def _unit_of(lines):
    m = re.search(r"단위\s*[:：]?\s*\(?\s*(백만원|천원|억원|원)", "\n".join(lines))
    return {"원": 1.0, "천원": 1e3, "백만원": 1e6, "억원": 1e8}[m.group(1)] if m else None


def _cf_body(xml_text, fs):
    """현금흐름표 본문에서 상각 줄만 → (제목, 단위, 줄들) 또는 None. 절 제목이 '재무제표' 하나로 묶인 보고서는 본문의 '현금흐름표' 제목 뒤부터"""
    from business import _strip
    for sec in _sections(xml_text):
        t = re.search(r"<TITLE[^>]*>(.*?)</TITLE>", sec, flags=re.S | re.I)
        tt = _strip(t.group(1)).replace(" ", "") if t else ""
        if not re.search(r"현금흐름표|재무제표", tt) or re.search(r"주석|기타|요약|작성", tt) or (("연결" in tt) != (fs == "CFS")):
            continue
        ls = _tlines(sec)
        if "현금흐름표" not in tt:
            h = [i for i, ln in enumerate(ls) if re.fullmatch(r"[\W\d]*(연결|별도|분기|반기|중간|포괄)*현금흐름표[\W]*", ln.split("|")[0].replace(" ", ""))]
            if not h:
                continue
            ls = ls[h[-1]:]
        note = any("주석" in ln.replace(" ", "").split("|")[1:3] for ln in ls[:15] if "|" in ln)
        rows = []
        for ln in ls:
            c = [x.strip() for x in ln.split("|")]
            if len(c) > 1 and _KEEP.search(c[0]) and not _DROP.search(c[0]):
                c = [c[0]] + c[2:] if note and len(c) > 2 else c           # '주석' 번호 칸은 금액이 아님
                if any(re.search(r"\d", x) for x in c[1:]):
                    rows.append(" | ".join(c))
        u = _unit_of(ls[:15]) or _unit_of(_tlines(sec)[:40])
        if rows and u:
            return _strip(t.group(1)), u, rows[:20]
    return None


def _bs_lines(xml_text, fs):
    """재무상태표 본문의 유형·사용권·투자부동산·무형자산 줄 — 사용권자산이 따로 표시되는지(= 유형자산에 안 들었는지) 가르는 근거 (2026-12-26)"""
    from business import _strip
    for sec in _sections(xml_text):
        t = re.search(r"<TITLE[^>]*>(.*?)</TITLE>", sec, flags=re.S | re.I)
        tt = _strip(t.group(1)).replace(" ", "") if t else ""
        if not re.search(r"재무제표|재무상태표", tt) or re.search(r"주석|기타|요약|작성", tt) or (("연결" in tt) != (fs == "CFS")):
            continue
        out = []
        for ln in _tlines(sec):
            lab = re.sub(r"[\s\d().,ⅠⅡⅢⅣⅤ가-하]{0,4}(?=유형자산|사용권자산|투자부동산|무형자산)", "", ln.strip(), count=1)
            if re.search(r"사용권", ln.split("|")[0]) and not re.search(r"취득|처분|상각|손상|증가|감소|부채", ln.split("|")[0]) and re.search(r"\d{1,3}(,\d{3})+", ln):
                out.append(ln.strip()[:160]); continue            # '리스사용권자산'·'기타비유동자산(사용권…)'처럼 이름이 달라도 별도 표시로 봄
            if re.match(r"(유형자산|사용권자산|투자부동산|무형자산)", lab) and not re.search(r"취득|처분|상각|손상|증가|감소|이익|손실", lab[:24]) and re.search(r"\d{1,3}(,\d{3})+", ln):
                out.append(ln.strip()[:160])
            if len(out) >= 6:
                break
        if out:
            return out
    return []


def _rou_place(xml_text, fs, ctx):
    """사용권자산이 재무상태표에 '별도'로 있으면 'sep', 유형자산에 '포함'이면 'in', 모르면 None"""
    bs = _bs_lines(xml_text, fs)
    if not any("유형자산" in x for x in bs):
        return None
    if any("사용권" in x for x in bs):
        return "sep"
    return "in"


def _resolve(comp, cf, place):
    """구성항목 합과 현금흐름 조정 합계(cf)를 맞춰 확정값을 정함 → (값, 근거) 또는 (None, 이유)
    - 합 = cf → 그대로
    - 합 − 사용권 = cf: 재무상태표에 사용권자산이 따로 있으면 cf가 사용권을 빠뜨린 것(현대리바트) → 합, 유형자산에 포함이면 이중계상(대한제분·KTcs) → 합 − 사용권"""
    comp = {k: float(v) for k, v in (comp or {}).items() if v not in (None, "", 0)}
    tot = sum(comp.values()); rou = comp.get("사용권", 0.0)
    if not tot or not cf:
        return None, "현금흐름 조정 표 없음"
    near = lambda a, b: abs(a - b) <= max(min(1e6, b * 0.02), b * 0.005)      # 금액이 작을 때 100만원 허용이 과하지 않게
    if near(tot, cf):
        return tot, "합계 = 현금흐름 조정"
    if rou and near(tot - rou, cf):
        if place == "in":
            return tot - rou, "사용권 상각이 유형자산에 이미 포함(재무상태표에 사용권자산 줄 없음)"
        if place == "sep":
            return tot, "현금흐름 조정에 사용권 상각 누락(재무상태표에 사용권자산 별도)"
        return None, "사용권 포함 여부 불명"
    return None, f"현금흐름 조정 {cf/1e8:,.1f}억과 불일치"


def recheck_jump(con, field="jump2"):
    """합계만 맞고 근거확인이 안 된 AI 답을 원문의 현금흐름 조정 합계·재무상태표로 다시 검산(AI 0원, DART 원문만). 확정된 행은 reason에 [근거확인] 표시 → apply_jump 대상"""
    from business import fetch_document_xml
    from notes_v2 import extract_notes_v2
    kp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "da_ok_keys.json")
    keep = {tuple(k) for k in json.load(open(kp, encoding="utf-8"))} if os.path.exists(kp) else set()
    rows = [r for r in con.execute("SELECT * FROM ai_verify WHERE field=? AND reason LIKE '[합계확인]%' AND ai_val > 0 ORDER BY rcept_no", (field,)).fetchall()
            if (r[12], r[3]) not in keep and "[근거확인]" not in (r[10] or "")]
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    print(f"[verify_ai] 재검산 대상 {len(rows)}행 · 보고서 {len({r[12] for r in rows})}건", flush=True)
    cache, st = {}, {}
    for r in rows:
        rn, fs = r[12], r[3]
        try:
            if rn not in cache:
                cache.clear()
                xml = fetch_document_xml(rn); cache[rn] = (xml, extract_notes_v2(xml))
            xml, secs = cache[rn]
        except Exception as e:  # noqa
            print(f"  [원문실패] {nm.get(r[0], r[0])} {rn}: {str(e)[:80]}", flush=True); continue
        ctx = _render(secs, fs, xml); cf = _cf_sum(ctx); place = _rou_place(xml, fs, ctx)
        v, why = _resolve(json.loads(r[11] or "{}"), cf, place)
        st[why.split("(")[0][:14] if v else "미확정"] = st.get(why.split("(")[0][:14] if v else "미확정", 0) + 1
        print(f"  [{'확정' if v else '보류'}] {nm.get(r[0], r[0])} {r[1]} {r[2]} {fs} {rn} 사이트 {r[5]/1e8:,.1f} · AI {r[7]/1e8:,.1f} → {'-' if not v else f'{v/1e8:,.1f}'} · 조정 {'-' if not cf else f'{cf/1e8:,.1f}'} · 사용권 {place} · {why}", flush=True)
        if v:
            con.execute("UPDATE ai_verify SET ai_val=?, reason=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND field=?",
                        (v, f"[합계확인] [근거확인] [재검산: {why}] " + str(r[10] or "").replace("[합계확인] ", ""), *tuple(r)[:4], field))
    con.commit()
    print(f"[verify_ai] 재검산 결과 {st}", flush=True)


def _render(secs, fs, xml_text):
    """원문에서 상각 관련 줄만 — 현금흐름표 본문(재무제표 절) + 주석 표(fs 일치)"""
    from business import _strip
    out = []
    cb = _cf_body(xml_text, fs)
    if cb:
        out.append(f"[{cb[0]} 본문 현금흐름] (표 단위 배수 {cb[1]}원)\n" + "\n".join(cb[2]))
    for s in secs:
        if s.get("fs") != fs:
            continue
        tt = s.get("t", "").replace(" ", "")
        if not re.search(r"현금흐름|성격|유형자산|무형자산|사용권|리스|투자부동산", tt):
            continue
        for b in s.get("blocks", []):
            tb = b.get("tbl")
            if not tb:
                continue
            rows = tb.get("rows", [])
            # 2026-11-09 개선: 예전엔 첫 칸에 '상각'이 있는 행만 → 머리글에 '상각' 열이 있는 변동표(제이티비씨 '사용권자산 | 기초 | 증가 | 감소 | 상각 | 기말')를 놓쳐 사용권 누락
            #   → 표 어디든 상각·감가가 있으면 표 전체(최대 30행)
            if not any(_KEEP.search(str(c)) for r in rows for c in r):
                continue
            unit = tb.get("unit") or 1
            out.append(f"[{s.get('t')}] (표 단위 배수 {unit}원)\n" + "\n".join(" | ".join(str(c) for c in r) for r in rows[:30]))
        for b in s.get("blocks", []):              # 문장 속 사용권·리스 상각 금액(상보·제이티비씨처럼 표 밖에 적힌 경우)
            p = b.get("p") or ""
            for m in re.finditer(r"[^.。]{0,120}(사용권|리스|상각)[^.。]{0,200}", p):
                seg = m.group(0)
                if re.search(r"상각|감가", seg) and re.search(r"\d{1,3}(,\d{3})+", seg):
                    out.append(f"[{s.get('t')}] 문장: {seg.strip()}")
    bs = _bs_lines(xml_text, fs)
    if bs:                                          # 12-26: 사용권자산이 유형자산에 포함 표시되는 회사의 이중계상(대한제분·KTcs)을 모델이 스스로 가르게 함
        out.insert(0, "[재무상태표 본문] 자산 표시 줄(사용권자산 줄이 없으면 유형자산에 포함해 표시하는 회사)\n" + "\n".join(bs))
    txt = "\n\n".join(out)
    return txt[:30000]


def dist(con):
    """대상 분포(비용 0) — 연도·보고서·차이 폭별"""
    import collections
    c = collections.Counter()
    for r in targets(con):
        g = r[4] / r[5] - 1
        c[(r[1], {"11011": "연간", "11012": "반기", "11013": "1Q", "11014": "3Q"}.get(r[2], r[2]),
           "1~5%" if g <= 0.05 else "5~20%" if g <= 0.2 else "20~100%" if g <= 1 else "2배+")] += 1
    for k in sorted(c, reverse=True):
        print(f"  [분포] {k[0]} {k[1]} {k[2]}: {c[k]}", flush=True)
    return c


def targets(con, limit=None, min_gap=0.01, since=None, kinds=None, redo=False):
    """사이트 상각비가 주석 직접값보다 1% 넘게 큰 행(아직 판정 안 한 것) — 최근 연도·연간/반기 먼저"""
    con.execute("""CREATE TABLE IF NOT EXISTS ai_verify (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, field TEXT,
                   site_val REAL, alt_val REAL, ai_val REAL, verdict TEXT, evidence TEXT, reason TEXT, comp TEXT, rcept_no TEXT,
                   model TEXT, tin INTEGER, tout INTEGER, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div, field))""")
    rows = con.execute("""SELECT k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, k.da, d.da, COALESCE(d.rcept_no, k.rcept_no), k.da_src
                          FROM fin_kpi k JOIN da_direct d USING(corp_code, bsns_year, reprt_code, fs_div)
                          WHERE k.da > d.da * 1.01 AND d.da > 0
                            AND NOT EXISTS (SELECT 1 FROM ai_verify v WHERE v.corp_code=k.corp_code AND v.bsns_year=k.bsns_year
                                            AND v.reprt_code=k.reprt_code AND v.fs_div=k.fs_div AND v.field='da' AND (? = 0 OR v.reason LIKE '[원문확인]%'))
                          ORDER BY k.bsns_year DESC, CASE k.reprt_code WHEN '11011' THEN 0 WHEN '11012' THEN 1 ELSE 2 END, k.corp_code""", (1 if redo else 0,)).fetchall()
    rows = [r for r in rows if r[6] and ":" not in r[6] and r[4] > r[5] * (1 + min_gap)
            and (not since or r[1] >= since) and (not kinds or r[2] in kinds)]
    return rows[:limit] if limit else rows


def _grounded(js, ctx):
    """AI가 낸 구성항목이 원문 발췌에 실제 있는 숫자인지(원·천원·백만원 환산) + 합계가 구성항목 합과 맞는지 — 둘 다 맞아야 반영 후보"""
    try:
        comp = {k: float(v) for k, v in (js.get("components") or {}).items() if v not in (None, "", 0)}
        tot = float(js.get("da_won"))
    except Exception:  # noqa
        return False
    if not comp or abs(sum(comp.values()) - tot) > max(1.0, tot * 0.002):
        return False
    if (re.search(r"사용권", ctx) and not comp.get("사용권") and not re.search(r"사용권.{0,20}포함", ctx)
            and not (comp.get("유형") and _rou_in_ppe(ctx, comp["유형"]))):
        return False                                        # 2026-11-09: 원문에 사용권자산이 있는데 사용권 상각을 빼면 불완전(제이티비씨·상보 오정정 원인)
        #   단 유형자산 변동표 안에 '사용권자산' 행이 있어 유형 합계에 이미 든 경우(오이솔루션)는 빼는 게 맞음
    nums = {int(x.replace(",", "")) for x in re.findall(r"\d{1,3}(?:,\d{3})+|\d{4,}", ctx)}
    for v in comp.values():
        if not any(abs(v / u - n) <= 1 for u in (1, 1e3, 1e6) for n in nums):
            return False
    # 2026-11-10 감사(오이솔루션 반기 별도 14.0억, 원문 13.7억): 유형자산 변동표 합계 감가상각비(1,334,922)에 '사용권자산' 행(23,393)이 이미 들어 있는데
    #   사용권을 따로 또 더함 → 같은 변동표(기초·기말 행이 있는 표) 안에 유형 합계와 '사용권…' 행의 그 금액이 함께 있으면 이중계상으로 보고 반영 안 함
    if comp.get("유형") and comp.get("사용권") and _rou_in_ppe(ctx, comp["유형"], comp["사용권"]):
        return False
    # 2026-11-10 $30 단계 감사(코위버 투자부동산 이중계상 +3%, 디케이락 정부보조금 상계 전 +1.7%): 현금흐름 조정 표가 발췌에 있으면
    #   그 표의 상각 항목 합계(당기 열)와 0.5% 안에서 맞을 때만 반영 — 현금흐름 조정이 손익에 실제 반영된 상각비의 기준
    cf = _cf_sum(ctx)
    if cf and abs(tot - cf) > cf * 0.005:
        return False
    return True


def _cf_sum(ctx):
    """발췌 중 현금흐름 조정 표(제목에 '현금흐름')에서 상각 항목 행의 첫 숫자(당기) 합 × 표 단위. 없으면 None"""
    B = [b for b in ctx.split("\n\n") if "현금흐름" in b.split("\n", 1)[0]]
    for blk in sorted(B, key=lambda b: "본문 현금흐름" in b.split("\n", 1)[0]):
        head = blk.split("\n", 1)[0]
        m = re.search(r"표 단위 배수 ([\d.e+]+)원", head)
        unit = float(m.group(1)) if m else 1.0
        tot, hit = 0.0, 0
        for ln in blk.splitlines()[1:]:
            cells = [c.strip() for c in ln.split("|")]
            lab = cells[0].replace(" ", "")
            if not re.search(r"감가|상각", lab) or re.search(r"대손|할인|금융|손상|후원가|환입|채권|사채|이익", lab):
                continue
            nums = [c for c in cells[1:] if re.fullmatch(r"\(?-?[\d,]+\)?", c or "")]
            if not nums:
                continue
            tot += abs(float(nums[0].strip("()").replace(",", ""))) * unit
            hit += 1
        if hit:
            return tot
    return None


def _has_num(txt, v):
    ns = {int(x.replace(",", "")) for x in re.findall(r"\d{1,3}(?:,\d{3})+|\d{4,}", txt)}
    return any(abs(v / u - n) <= 1 for u in (1, 1e3, 1e6) for n in ns)


def _rou_in_ppe(ctx, ppe, rou=None):
    """유형자산 변동표(기초·기말이 있는 표) 안에 유형 합계 금액과 '사용권…' 행이 함께 있으면 사용권 상각은 유형 합계에 이미 포함.
    rou를 주면 그 '사용권' 행에 그 금액이 있을 때만 참"""
    for blk in ctx.split("\n\n"):
        if not re.search(r"기초|기말", blk) or not _has_num(blk, ppe):
            continue
        for ln in blk.splitlines():
            if re.match(r"\s*사용권", ln) and (rou is None or _has_num(ln, rou)):
                return True
    return False


def _spent(con):
    """실제 누적 지출. 2026-11-10: 재판정이 ai_verify 행을 덮어써 예전 호출 토큰이 사라져 누적이 과소(표시 $10.16, 실제 약 $10.61)
    → 실행별 지출 장부(ai_verify_spend)를 따로 두고, 장부가 없던 11-10 이전 지출은 실측 합계 $10.61로 한 번 기록"""
    con.execute("CREATE TABLE IF NOT EXISTS ai_verify_spend (at TEXT, usd REAL, note TEXT)")
    if not con.execute("SELECT 1 FROM ai_verify_spend").fetchone():
        con.execute("INSERT INTO ai_verify_spend VALUES (?, ?, ?)", (now(), 10.61, "11-09 표본 $0.49 + 재표본 $1.06 + 11-10 전체 $9.06(로그 실측)"))
        con.commit()
    return con.execute("SELECT COALESCE(SUM(usd),0) FROM ai_verify_spend").fetchone()[0]


def _cached_secs(con):
    """보관된 최신 보고서 주석(notes_latest.notes_j) — rcept_no → secs (DART 호출 없이 판정할 수 있는 행)"""
    from common import ztext
    out = {}
    try:
        rows = con.execute("SELECT rcept_no, notes_j FROM notes_latest WHERE notes_j IS NOT NULL").fetchall()
    except Exception:  # noqa
        rows = []
    for rn, blob in rows:
        try:
            out[rn] = json.loads(ztext(blob) or "[]")
        except Exception:  # noqa
            pass
    return out


_ORD = ["11013", "11012", "11014", "11011"]


def jump_quarters(con):
    """상장사 최근 4개 분기 중 분기 상각비가 다른 분기 중앙값의 2.5배 초과·40% 미만(차이 10억↑)인 칸 → [(차이, cc, fs, 연도, q순번, 분기값, 중앙값)] 큰 순 (2026-12-26)"""
    import collections
    from statistics import median_high
    cum = collections.defaultdict(dict)
    for cc, fs, y, rc, da, rev in con.execute("""SELECT k.corp_code, k.fs_div, k.bsns_year, k.reprt_code, k.da, k.revenue FROM fin_kpi k JOIN company c USING(corp_code)
                                                 WHERE c.market IN ('KOSPI','KOSDAQ','KONEX') AND k.bsns_year >= '2023'"""):
        cum[(cc, fs)][(int(y), _ORD.index(rc))] = (da, rev)
    out = []
    for (cc, fs), m in cum.items():
        qs = []
        for (y, i) in sorted(m)[-9:]:
            da, rev = m[(y, i)]
            pv = (0.0, 0.0) if i == 0 else m.get((y, i - 1), (None, None))
            bad = da is None or pv[0] is None or (rev and pv[1] and rev < pv[1] * 0.98)
            qs.append((y, i, None if bad else da - pv[0]))
        qs = qs[-8:]
        for k, (y, i, v) in enumerate(qs):
            o = [z[2] for j, z in enumerate(qs) if j != k and z[2] is not None]
            if k < len(qs) - 4 or v is None or len(o) < 3:
                continue
            md = median_high(o)
            if (v > md * 2.5 or v < md * 0.4) and abs(v - md) > 1e9:
                out.append((abs(v - md), cc, fs, y, i, v, md))
    return sorted(out, reverse=True)


def jump_rows(con, n=None):
    """튀는 분기 → 판정할 보고서 행(그 분기 누적 + 직전 누적). n: 보고서 n건이 될 때까지 차이 큰 순 목록에서 고르게 뽑음. 원문확인값·정답표·전기 열 유래는 제외"""
    q = jump_quarters(con)
    info = {(r[0], r[1], r[2], r[3]): r[4:] for r in con.execute("""SELECT k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, k.da, d.da, k.rcept_no, k.da_src, d.rcept_no
              FROM fin_kpi k LEFT JOIN da_direct d USING(corp_code, bsns_year, reprt_code, fs_div) WHERE k.bsns_year >= '2024' AND k.da IS NOT NULL""")}
    def rows_of(c):
        _, cc, fs, y, i, _v, _m = c
        out = []
        for j in ([i, i - 1] if i else [0]):
            k = (cc, str(y), _ORD[j], fs)
            x = info.get(k)
            if not x or "원문확인" in (x[3] or ""):
                continue
            rn = next((z for z in (x[2], x[4]) if z and ":" not in z), None)
            if rn:
                out.append((*k, x[0], x[1] or x[0], rn, x[3]))
        return out
    cand = [(c, rows_of(c)) for c in q]
    cand = [(c, r) for c, r in cand if r]
    print(f"[verify_ai] 튀는 분기 {len(q)}칸 · 판정 가능한 칸 {len(cand)} · 보고서 {len({x[:4] for _, r in cand for x in r})}건", flush=True)
    if n:
        step = max(1, len(cand) // max(1, n // 2))
        cand = cand[::step]
    seen, out = set(), []
    for _, r in cand:
        for x in r:
            if x[:4] not in seen and (not n or len(out) < n):
                seen.add(x[:4]); out.append(x)
    return out


def _sum_ok(js, ctx):
    """12-26 30건 원문 대조(29건 일치): 틀린 1건(HL D&I 반기)은 구성항목 합 89.8억 ≠ 합계 144.3억 → 합이 맞고 각 숫자가 원문 발췌에 있을 때만 반영 후보.
    (_grounded의 '현금흐름 조정과 일치' 조건은 현대리바트처럼 현금흐름 주석에 사용권 상각이 빠진 회사에서 맞는 답을 버려 쓰지 않음)"""
    try:
        comp = {k: float(v) for k, v in (js.get("components") or {}).items() if v not in (None, "", 0)}
        tot = float(js.get("da_won"))
    except Exception:  # noqa
        return False
    if not comp or tot <= 0 or abs(sum(comp.values()) - tot) > tot * 0.005:
        return False
    hit = [_has_num(ctx, v) for v in comp.values()]
    return sum(v for v, h in zip(comp.values(), hit) if h) >= tot * 0.6      # 유형 = 변동표 합계 − 사용권처럼 빼서 만든 항목은 원문에 그대로 없을 수 있음


def _scale_guard(con, rows):
    """단위 오독(천원 표를 원으로 읽어 1/1,000) 차단 — 2026-12-26 아이패밀리에스씨 0.0억·프레스티지바이오파마. 원문에 숫자가 있는지만 보는 검증은 단위를 못 가름.
    ① 가장 큰 구성항목이 1천만원 미만인데 그 보고서 매출이 50억 이상(또는 자산 500억 이상) ② 월평균이 같은 회사·같은 기준 다른 기간(AI 판정 제외) 중앙값의 1/20 미만 또는 20배 초과 → 반영하지 않음"""
    from statistics import median
    mon = {"11013": 3, "11012": 6, "11014": 9, "11011": 12}
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    aik = {tuple(r)[:4] for r in rows}
    base, rev = {}, {}
    for cc, y, rc, fs, da, rv in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da, MAX(COALESCE(revenue,0), COALESCE(total_assets,0)/10) FROM fin_kpi WHERE bsns_year >= '2022'"):
        rev[(cc, y, rc, fs)] = rv
        if da and da > 0 and (cc, y, rc, fs) not in aik:
            base.setdefault((cc, fs), []).append(da / mon[rc])
    out = []
    for r in rows:
        k = tuple(r)[:4]; v = r[7]
        comp = [float(x) for x in (json.loads(r[11] or "{}") or {}).values() if x not in (None, "", 0)]
        b = base.get((k[0], k[3])); q = v / mon[k[2]] / median(b) if b else None
        why = "단위 의심(1천만원 미만)" if comp and max(comp) < 1e7 else f"다른 기간 월평균의 {q:.3g}배" if q is not None and (q < 0.05 or (q > 20 and v > 0.3 * (rev.get(k) or 0))) else None      # 합병 등으로 실제로 커진 경우(에어제타·구다이글로벌)는 매출 대비 30% 이내면 통과 — 단위 오독이면 1,000배라 걸림
        if why:
            print(f"  [보류-단위] {nm.get(k[0])} {k[1]} {k[2]} {k[3]} AI {v/1e8:,.2f}억 · {why}", flush=True)
        else:
            out.append(r)
    print(f"[verify_ai] 단위·규모 방어로 보류 {len(rows) - len(out)}행", flush=True)
    return out


def apply_jump(con, field="jump2"):
    """판정이 '[합계확인]'인 행을 field='da_ok'로 옮기고 KPI 재계산(오래된 기간부터) — financials.build_kpi가 da_ok를 읽음"""
    from financials import build_kpi
    rows = con.execute("SELECT * FROM ai_verify WHERE field=? AND reason LIKE '[합계확인]%' AND ai_val > 0", (field,)).fetchall()
    # 12-26 전체 593건 뒤 원문 대조: 합계만 맞는 건은 20건 중 2건이 틀림(대한제분·KTcs — 유형자산에 이미 든 사용권 상각을 한 번 더 더함).
    #   현금흐름 조정 합계까지 맞는 '근거확인' 건은 32건 모두 일치 → 이 등급만 반영. 이미 판정한 건은 실행 로그에서 뽑은 목록(da_ok_keys.json), 새 판정은 reason의 표시로 가름
    kp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "da_ok_keys.json")
    keep = {tuple(k) for k in json.load(open(kp, encoding="utf-8"))} if os.path.exists(kp) else set()
    n0 = len(rows)
    rows = [r for r in rows if (r[12], r[3]) in keep or "[근거확인]" in (r[10] or "")]
    rows = _scale_guard(con, rows)
    prev = {tuple(r) for r in con.execute("SELECT bsns_year, reprt_code, corp_code FROM ai_verify WHERE field='da_ok'")}   # 이번에 빠진 칸도 KPI를 다시 계산해 옛 값이 남지 않게(12-27)
    con.execute("DELETE FROM ai_verify WHERE field='da_ok'")
    print(f"[verify_ai] 합계확인 {n0}행 중 근거확인 {len(rows)}행만 반영 대상", flush=True)
    before = {(r[0], r[1], r[2], r[3]): r[4] for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da FROM fin_kpi")}
    cum = {}
    for r in rows:
        cum.setdefault((r[0], r[3], r[1]), {})[_ORD.index(r[2])] = r[7]
    skip = 0
    for r in rows:
        m = cum[(r[0], r[3], r[1])]; i = _ORD.index(r[2])
        if any((j < i and v > r[7] * 1.02) or (j > i and v < r[7] * 0.98) for j, v in m.items()):      # 같은 해 누적이 줄어드는 판정은 어느 한쪽이 틀린 것 → 둘 다 보류
            skip += 1; continue
        con.execute("INSERT OR REPLACE INTO ai_verify VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (*tuple(r)[:4], "da_ok", *tuple(r)[5:]))
    con.commit()
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    keys = sorted({(r[1], _ORD.index(r[2]), r[0]) for r in rows} | {(y, _ORD.index(rc), cc) for y, rc, cc in prev})
    for y, i, cc in keys:
        build_kpi(con, cc, y, _ORD[i])
    con.commit()
    n = 0
    for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, da FROM fin_kpi WHERE da_src='da_ai_verify:원문'").fetchall():
        b = before.get(tuple(r)[:4])
        if b is None or abs(b - r[4]) > abs(r[4]) * 0.005:
            n += 1
            print(f"  [AI정정] {nm.get(r[0], r[0])} {r[1]} {r[2]} {r[3]}: {'-' if b is None else f'{b/1e8:,.1f}'} → {r[4]/1e8:,.1f}억", flush=True)
    print(f"[verify_ai] 반영 후보 {len(rows)}행 · 누적 역전 보류 {skip}행 · 값이 바뀐 {n}행 · 남은 튀는 분기 {len(jump_quarters(con))}칸", flush=True)


def redo_rows(con):
    """합계 불일치·값 없음이던 보고서만 — 아직 튀는 칸에 해당하는 것(개선한 발췌로 다시 묻기)"""
    bad = {tuple(r) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div FROM ai_verify WHERE field='jump2' AND (reason LIKE '[합계불일치]%' OR ai_val IS NULL)")}
    return [r for r in jump_rows(con) if r[:4] in bad]


def gap_rows(con, since="2025"):
    """상각비가 비어 EBITDA가 없는 최근 보고서(매출 있음, 금융업·리츠·스팩 제외) — 상장사·정기보고서 제출사·감사보고서 비상장사 전부. 최신·큰 회사 순"""
    import collections
    rows = con.execute("""SELECT k.corp_code, k.bsns_year, k.reprt_code, k.fs_div, k.rcept_no, k.revenue, k.total_assets, c.market, c.corp_name, c.induty_code,
                            (SELECT r.rcept_no FROM fin_raw r WHERE r.corp_code=k.corp_code AND r.bsns_year=k.bsns_year AND r.reprt_code=k.reprt_code AND r.fs_div=k.fs_div AND r.rcept_no NOT LIKE '%:%' LIMIT 1)
                          FROM fin_kpi k JOIN company c USING(corp_code) WHERE k.bsns_year >= ? AND k.da IS NULL AND k.revenue > 0 AND c.delisted_dt IS NULL""", (since,)).fetchall()
    out, st = [], collections.Counter()
    short = {r[0] for r in con.execute("SELECT corp_code FROM short_fy")} if con.execute("SELECT 1 FROM sqlite_master WHERE name='short_fy'").fetchone() else set()
    for r in rows:
        reit = bool(re.search(_REIT, r[8] or ""))
        if (reit and r[0] in short) or (not reit and (str(r[9] or "")[:2] in ("64", "65", "66") or re.search(r"캐피탈|은행|카드|증권|보험|금융|스팩|기업인수목적|유동화", r[8] or ""))):   # 3·6개월 결산 리츠는 reit_rows가 결산기별로
            continue
        rn = r[4] if r[4] and ":" not in r[4] else r[10]
        st[f"{r[7]} {r[1]} {r[2]} {'원문있음' if rn else '접수번호없음'}"] += 1
        if rn:
            out.append((r[0], r[1], r[2], r[3], 0.0, 0.0, rn, "빈칸", r[6] or 0))
    print(f"[verify_ai] 상각비 빈칸 {sum(st.values()):,}칸 · {len({o[0] for o in out}):,}사 · {dict(sorted(st.items()))}", flush=True)
    out.sort(key=lambda o: (o[1], _ORD.index(o[2]), o[8]), reverse=True)
    return [o[:8] for o in out]


def regap(con, fields=("gap1", "jump2")):
    """AI 0원 — 탈락·보류한 답을 고친 읽기 방식(현금흐름표 본문·재무상태표 줄)으로 다시 검산(2026-12-28). 확정 = 구성 합계가 원문 현금흐름의 상각 합계와 일치.
    사용권 상각이 원문에 있는데 답에 없으면 일치해도 보류(현금흐름 표가 사용권을 빠뜨린 회사일 수 있음). '유형에 포함' 판정은 유형 변동표에 사용권 행이 실제로 있을 때만"""
    from collections import Counter
    from business import fetch_document_xml
    from notes_v2 import extract_notes_v2
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    rows = con.execute(f"SELECT * FROM ai_verify WHERE field IN ({','.join('?' * len(fields))}) AND COALESCE(reason,'') NOT LIKE '%[근거확인]%' ORDER BY rcept_no", fields).fetchall()
    print(f"[재검산] 대상 {len(rows)}행 · 보고서 {len({r[12] for r in rows})}건", flush=True)
    st, pl, bd, shown, cache, near = Counter(), Counter(), Counter(), 0, (None, None, None), lambda a, b: abs(a - b) <= max(min(1e6, b * .02), b * .005)
    import time
    from concurrent.futures import ThreadPoolExecutor
    rns = list(dict.fromkeys(r[12] for r in rows)); ex = ThreadPoolExecutor(5); fut = {}; t0 = time.time()
    def _need(k):                                          # 앞으로 볼 원문 12건만 미리 받아 둠(메모리)
        for q in rns[k:k + 12]:
            if q not in fut:
                fut[q] = ex.submit(fetch_document_xml, q)
    for n, r in enumerate(rows):
        try:
            if cache[0] != r[12]:
                k = rns.index(r[12]); _need(k); xml = fut[r[12]].result(); fut[r[12]] = None; cache = (r[12], xml, extract_notes_v2(xml))
            xml, secs = cache[1:]
        except Exception as e:  # noqa
            st["원문실패"] += 1; continue
        if n % 25 == 24:
            con.commit(); print(f"[재검산] {n + 1}/{len(rows)} · {(time.time() - t0) / 60:.0f}분", flush=True)
        fs = r[3]; ctx = _render(secs, fs, xml); cf = _cf_sum(ctx); place = _rou_place(xml, fs, ctx); cb = _cf_body(xml, fs)
        pl[str(place)] += 1; bd["본문 있음" if cb else "본문 없음"] += 1
        if place is None and shown < 6:                      # 아직도 못 읽는 원문 구조 확인용
            shown += 1; T = [re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", x)) for x in re.findall(r"<TITLE[^>]*>(.*?)</TITLE>", xml, flags=re.S | re.I)]
            k = xml.find("유형자산"); print(f"  [판별불가] {nm.get(r[0])} {fs} {r[12]} 제목 {[t[:18] for t in T if '재무' in t or '현금' in t][:10]} · 원문 {xml[max(0, k - 160):k + 160]!r}", flush=True)
        comp = {k: float(v) for k, v in (json.loads(r[11] or "{}") or {}).items() if v not in (None, "", 0)}
        tot = sum(comp.values()); rou, ppe = comp.get("사용권", 0.0), comp.get("유형", 0.0); body = "\n\n".join(b for b in ctx.split("\n\n") if not b.startswith("[재무상태표 본문]")); v = None
        if rou and ppe and _rou_inside(xml, ppe, rou):
            tot -= rou; rou = 0.0; comp = {k: x for k, x in comp.items() if k != "사용권"}; ins = " · 유형 합계에 사용권 포함(원문 표)"
        else:
            ins = ""
        if not comp:
            why = "AI 답 없음"
        elif not cf:
            why = "현금흐름 상각 합계 없음"
        elif near(tot, cf):
            if not rou and "사용권" in body and not ins:
                why = "일치하나 사용권 상각이 답에 없음"
            else:
                v, why = tot, "합계 = 현금흐름 상각" + ins
        elif rou and near(tot - rou, cf):
            if place == "sep":
                v, why = tot, "현금흐름에 사용권 상각 누락(재무상태표에 사용권자산 별도)"
            elif place == "in" and (_rou_in_ppe(body, ppe, rou) or _rou_in_ppe(body, ppe + rou, rou)):
                v, why = tot - rou, "사용권 상각이 유형자산에 포함(이중계상 제거)"
            else:
                why = "사용권 포함 여부 불명"
        else:
            why = "현금흐름 상각 합계와 불일치"
        st[("확정 " if v else "보류 ") + why] += 1
        print(f"  [{'확정' if v else '보류'}] {r[4]} {nm.get(r[0], r[0])} {r[1]} {r[2]} {fs} {r[12]} · 합 {tot/1e8:,.2f} {({k: round(x/1e8, 2) for k, x in comp.items()})} · 현금흐름 {'-' if not cf else f'{cf/1e8:,.2f}'} · 사용권 {place} → {'-' if not v else f'{v/1e8:,.2f}'} · {why}", flush=True)
        if v:
            con.execute("UPDATE ai_verify SET ai_val=?, reason=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND field=?",
                        (v, f"[합계확인] [근거확인] [재검산1228: {why}] " + re.sub(r"^\[합계(확인|불일치)\] ", "", str(r[10] or "")), *tuple(r)[:4], r[4]))
    con.commit()
    print(f"[재검산] 결과 {dict(st)}\n[재검산] 사용권 판별 {dict(pl)} · 현금흐름표 {dict(bd)}", flush=True)


def second_rows(con, k=None):
    """고친 발췌(현금흐름표 본문·재무상태표 줄 포함)로 다시 물을 행: 재검산으로도 확정 못 한 빈칸·튀는 분기 + 아직 묻지 않은 빈칸. k = 고르게 뽑을 표본 수"""
    rows = [(r[0], r[1], r[2], r[3], r[5] or 0.0, r[6] or 0.0, r[12], "2차-" + r[4]) for r in con.execute(
        "SELECT * FROM ai_verify WHERE field IN ('gap1','jump2') AND COALESCE(reason,'') NOT LIKE '%[근거확인]%' ORDER BY field, rcept_no DESC").fetchall()]
    seen = {r[:4] for r in rows} | {tuple(r) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div FROM ai_verify WHERE field IN ('gap1','da_ok')")}
    n1 = len(rows); rows += [r for r in gap_rows(con) if r[:4] not in seen]
    rows = list({r[:4]: r for r in rows}.values())
    print(f"[verify_ai] 2차 대상 {len(rows)}행(다시 묻기 {n1} · 새 빈칸 {len(rows) - n1})", flush=True)
    return rows[::max(1, len(rows) // k)][:k] if k else rows


_REIT = r"(?<!메)리츠|REIT|부동산투자회사|부동산투자$"


def reit_gaps(con, since="2024"):
    """리츠 상각비 빈칸 점검(읽기 전용, AI·DART 0) — 저장된 재무상태표의 상각 대상 자산과 현금흐름표 계정을 그대로 출력(2026-12-28 사용자 'ESR켄달스퀘어리츠 EBITDA 비어있네')"""
    rows = [r for r in con.execute("""SELECT c.corp_code, c.corp_name, k.bsns_year, k.reprt_code, k.fs_div, k.revenue, k.op_income, k.rcept_no FROM fin_kpi k JOIN company c USING(corp_code)
             WHERE k.da IS NULL AND k.revenue > 0 AND k.bsns_year >= ? AND c.delisted_dt IS NULL ORDER BY c.corp_name, k.fs_div, k.bsns_year, k.reprt_code""", (since,)) if re.search(_REIT, r[1] or "")]
    print(f"[리츠상각] 빈칸 {len(rows)}칸 · {len({r[0] for r in rows})}사", flush=True)
    for r in rows:
        F = con.execute("SELECT sj_div, account_nm, thstrm_amount FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (r[0], r[2], r[3], r[4])).fetchall()
        A = [f"{x[1]} {x[2] / 1e8:,.0f}" for x in F if x[0] == "BS" and x[2] and re.search(r"투자부동산|유형자산|무형자산|사용권|종속|관계기업|자산총계", x[1] or "") and not re.search(r"누계|매각예정부채", x[1])]
        C = [f"{x[1]} {x[2] / 1e8:,.1f}" for x in F if x[0] == "CF" and x[2] is not None][:9]
        D = [f"{x[0]}:{x[1]} {(x[2] or 0) / 1e8:,.1f}" for x in F if re.search(r"상각", x[1] or "")]
        I = [f"{x[1]} {x[2] / 1e8:,.1f}" for x in F if x[0] in ("IS", "CIS") and x[2]][:7]
        print(f"[리츠상각] {r[1]} {r[2]} {r[3]} {r[4]} {r[7]} 매출 {r[5]/1e8:,.0f} 영업 {(r[6] or 0)/1e8:,.0f} · 자산: {' / '.join(A)[:260]} · 상각줄: {D[:4]} · 손익: {' / '.join(I)[:220]} · 현금흐름: {' / '.join(C)[:260]}", flush=True)


def _reit_cells(con):
    """상각비가 빈 3·6개월 결산 리츠 칸 → {(cc, y, rc, fs): [(기간말, 개월, 접수번호)]}"""
    import short_fy
    out = {}
    for cc, acc, nm in con.execute("SELECT s.corp_code, s.acc_mt, c.corp_name FROM short_fy s JOIN company c USING(corp_code) WHERE c.delisted_dt IS NULL").fetchall():
        nul = {tuple(r) for r in con.execute("SELECT bsns_year, reprt_code, fs_div FROM fin_kpi WHERE corp_code=? AND da IS NULL AND revenue > 0 AND bsns_year >= '2024'", (cc,))}
        if nul:
            for k, segs in short_fy.cell_segments(con, cc, int(acc or 12)).items():
                if k in nul:
                    out[(cc, *k)] = segs
    return out


def reit_rows(con):
    rows = {(cc, pe, f"P{mo}", fs): (cc, pe, f"P{mo}", fs, 0.0, 0.0, rn, "리츠") for (cc, y, rc, fs), segs in _reit_cells(con).items() for pe, mo, rn in segs}
    print(f"[verify_ai] 리츠 결산기별 판정 대상 {len(rows)}행", flush=True)
    return list(rows.values())


def reit_assemble(con):
    """결산기별로 확정된 상각비를 더해 누적 칸 값을 만듦 — 조각이 모두 확정된 칸만"""
    ok = {tuple(r)[:4]: r[4] for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div, ai_val FROM ai_verify WHERE field='reit1' AND reason LIKE '%[근거확인]%' AND ai_val > 0")}
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}; n = miss = 0
    for (cc, y, rc, fs), segs in _reit_cells(con).items():
        v = [ok.get((cc, pe, f"P{mo}", fs)) for pe, mo, _ in segs]
        if any(x is None for x in v):
            miss += 1; continue
        txt = " + ".join(f"{pe} {x / 1e8:,.1f}" for (pe, _, _), x in zip(segs, v))
        con.execute("INSERT OR REPLACE INTO ai_verify VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (cc, y, rc, fs, "jump2", 0.0, 0.0, sum(v), "A", "", "[합계확인] [근거확인] [리츠 결산기 합산] " + txt, json.dumps({"투자부동산": sum(v)}), segs[0][2], "합산", 0, 0, now()))
        n += 1; print(f"  [리츠합산] {nm.get(cc)} {y} {rc} {fs} {sum(v) / 1e8:,.1f}억 = {txt}", flush=True)
    con.commit(); print(f"[verify_ai] 리츠 합산 {n}칸 · 조각 미확정 {miss}칸", flush=True)


def reit_kpi(con):
    """상각비가 빈 리츠의 KPI 재계산('상각 대상 자산 없음 = 0' 규칙 반영)"""
    from financials import build_kpi
    L = [tuple(r) for r in con.execute("SELECT DISTINCT k.corp_code, k.bsns_year, k.reprt_code, c.corp_name FROM fin_kpi k JOIN company c USING(corp_code) WHERE k.da IS NULL AND k.revenue > 0") if re.search(_REIT, r[3] or "")]
    q = "SELECT COUNT(*) FROM fin_kpi k JOIN company c USING(corp_code) WHERE k.da IS NULL AND k.revenue > 0 AND c.corp_name LIKE '%리츠%'"; b = con.execute(q).fetchone()[0]
    for cc, y, rc, _ in sorted(L, key=lambda x: (x[1], _ORD.index(x[2]))):
        build_kpi(con, cc, y, rc)
    con.commit(); print(f"[verify_ai] 리츠 KPI 재계산 {len(L)}건 · 상각비 빈칸 {b} → {con.execute(q).fetchone()[0]}", flush=True)


def reit_why(con):
    """리츠 결산기별 판정에서 상각비를 못 찾은 이유(읽기 전용) + 단위 방어로 보류된 행의 매출·자산 규모"""
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    for r in con.execute("SELECT * FROM ai_verify WHERE field='reit1' AND COALESCE(ai_val,0)=0 ORDER BY corp_code, fs_div, bsns_year"):
        print(f"[리츠이유] {nm.get(r[0])} {r[1]} {r[2]} {r[3]} {r[12]} · {str(r[10])[:260]}", flush=True)
    import business as _b
    for cc, rn in {(r[0], r[1]) for r in con.execute("SELECT corp_code, MAX(rcept_no) FROM ai_verify WHERE field='reit1' AND COALESCE(ai_val,0)=0 GROUP BY corp_code")}:
        try:
            t = re.sub(r"\s+", " ", _b._strip(_b.fetch_document_xml(rn)))
            for m in list(re.finditer(r"[^.]{0,120}(?:공정가치\s*모형|원가\s*모형|감가상각)[^.]{0,160}\.", t))[:6]:
                print(f"[리츠원문] {nm.get(cc)} {rn} · {m.group(0)[:280]}", flush=True)
        except Exception as e:  # noqa
            print(f"[리츠원문] {nm.get(cc)} 실패 {e}", flush=True)


def _rou_inside(xml_text, ppe, rou):
    """유형자산 표의 합계(ppe) 안에 사용권 상각(rou)이 이미 들어 있는지 — 원문의 같은 행(또는 같은 열)에서 'rou를 포함한 칸들의 합 = ppe'가 성립할 때만 True
    (2026-12-28 LIG디펜스앤에어로스페이스 2026 3Q: 유형 821억 = … + 사용권 226억 + … 인데 226억을 또 더함)"""
    from business import _strip
    num = lambda c: float(re.sub(r"[^\d.]", "", c)) if re.fullmatch(r"[\s(\-△▲−]*\d[\d,]*(?:\.\d+)?[\s)]*", c) else None
    for tb in re.findall(r"<TABLE\b.*?</TABLE>", xml_text, flags=re.S | re.I):
        if "상각" not in tb:
            continue
        G = [[re.sub(r"\s+", " ", _strip(c)).strip() for c in re.findall(r"<T[DHEU]\b[^>]*>(.*?)</T[DHEU]>", r, flags=re.S | re.I)] for r in re.findall(r"<TR\b[^>]*>(.*?)</TR>", tb, flags=re.S | re.I)]
        N = [[num(c) for c in r] for r in G]; w = max((len(r) for r in N), default=0)
        cols = [[r[len(r) - k] if len(r) >= k else None for r in N] for k in range(1, w + 1)]        # 오른쪽 맞춤(병합 셀 대비)
        for u in (1.0, 1e3, 1e6):
            P, R = ppe / u, rou / u; tol = max(1.5, P * 1e-5)
            hit = lambda L, x: any(abs(v - x) <= max(1.0, x * 1e-6) for v in L)
            for L in N + cols:
                L = [v for v in L if v]
                if len(L) >= 3 and hit(L, P) and hit(L, R):
                    k = next(i for i, v in enumerate(L) if abs(v - P) <= max(1.0, P * 1e-6))
                    if abs(sum(L[:k]) - P) <= tol or abs(sum(L) - 2 * P) <= tol or abs(sum(L[k + 1:]) - P) <= tol:
                        return True
    return False


def rou_dup(con):
    """AI 0원 — 반영된 AI 상각비 중 유형·사용권을 함께 더한 값의 이중계상을 원문 표로 점검하고, 확인된 것만 사용권을 빼서 고침"""
    from concurrent.futures import ThreadPoolExecutor
    from business import fetch_document_xml
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}; J = []
    for r in con.execute("SELECT * FROM ai_verify WHERE field IN ('jump2','gap1','gap2') AND ai_val > 0 AND reason LIKE '%[근거확인]%' AND reason NOT LIKE '%이중계상 제거%' AND reason NOT LIKE '%[사용권점검%'").fetchall():
        c = {k: float(v) for k, v in (json.loads(r[11] or "{}") or {}).items() if v not in (None, "", 0)}
        if c.get("유형") and c.get("사용권") and c["유형"] > c["사용권"] and abs(sum(c.values()) - r[7]) <= r[7] * 0.005:
            J.append((tuple(r), c))
    print(f"[사용권점검] 대상 {len(J)}행 · 보고서 {len({r[12] for r, _ in J})}건", flush=True)
    J.sort(key=lambda x: x[0][12]); rns = list(dict.fromkeys(r[12] for r, _ in J)); by = {}
    for r, c in J:
        by.setdefault(r[12], []).append((r, c))
    def one(rn):
        try:
            x = fetch_document_xml(rn); return [(r, c, _rou_inside(x, c["유형"], c["사용권"])) for r, c in by[rn]]
        except Exception as e:  # noqa
            return [(r, c, None) for r, c in by[rn]]
    n = {True: 0, False: 0, None: 0}
    with ThreadPoolExecutor(5) as ex:
        for i, res in enumerate(ex.map(one, rns)):
            for r, c, d in res:
                n[d] += 1
                if d:
                    v = r[7] - c["사용권"]
                    print(f"  [이중계상] {nm.get(r[0])} {r[1]} {r[2]} {r[3]} {r[4]} {r[12]} · {r[7]/1e8:,.1f}억 → {v/1e8:,.1f}억 (유형 {c['유형']/1e8:,.1f} 안에 사용권 {c['사용권']/1e8:,.1f})", flush=True)
                    con.execute("UPDATE ai_verify SET ai_val=?, reason=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND field=?",
                                (v, str(r[10]) + " [사용권점검: 유형 합계에 포함 — 이중계상 제거]", r[0], r[1], r[2], r[3], r[4]))
                elif d is False:
                    con.execute("UPDATE ai_verify SET reason=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND field=?", (str(r[10]) + " [사용권점검: 이상 없음]", r[0], r[1], r[2], r[3], r[4]))
            if i % 50 == 49:
                con.commit(); print(f"[사용권점검] {i + 1}/{len(rns)}", flush=True)
    con.commit(); print(f"[사용권점검] 이중계상 {n[True]} · 이상 없음 {n[False]} · 원문 실패 {n[None]}", flush=True)


def show_rows(con, field="gap1", n=40):
    """근거확인된 답의 원문 상각 행을 그대로 출력 — 사람이 대조하기 위한 것(값 변경 없음, AI 0)"""
    from business import fetch_document_xml
    from notes_v2 import extract_notes_v2
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    for r in con.execute("SELECT * FROM ai_verify WHERE field=? AND reason LIKE '[합계확인] [근거확인]%' LIMIT ?", (field, n)).fetchall():
        try:
            xml = fetch_document_xml(r[12]); ctx = _render(extract_notes_v2(xml), r[3], xml)
        except Exception as e:  # noqa
            print(f"  [원문실패] {r[12]} {str(e)[:60]}", flush=True); continue
        cf = _cf_sum(ctx)
        print(f"[원문행] {nm.get(r[0])} {r[1]} {r[2]} {r[3]} {r[12]} · AI {r[7]/1e8:,.2f}억 {r[11]} · 현금흐름 조정 {'없음' if not cf else f'{cf/1e8:,.2f}억'} · 사용권 {_rou_place(xml, r[3], ctx)}", flush=True)
        lines = [ln for ln in ctx.splitlines() if re.search(r"^\[|상각|단위", ln)]
        print("\n".join("     " + ln[:220] for ln in lines[:28]), flush=True)


def keep_rows(con):
    """안전장치가 묶어 둔 칸(da_keep) — 새 값(사이트 원본)·직전 값을 함께 주고 원문으로 다시 판정"""
    out = []
    for cc, y, rc, fs, da, src, new in con.execute("SELECT * FROM da_keep").fetchall():
        rn = con.execute("SELECT rcept_no FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, y, rc, fs)).fetchone()
        rn = rn[0] if rn and rn[0] and ":" not in rn[0] else next((r[0] for r in con.execute("SELECT rcept_no FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND rcept_no NOT LIKE '%:%' LIMIT 1", (cc, y, rc, fs))), None)
        if rn and new:
            out.append((cc, y, rc, fs, new, da or 0.0, rn, "보류"))
    print(f"[verify_ai] 묶음 보류 {len(out)}칸 원문 재판정", flush=True)
    return out


def diag(con, field="gap1", show=3):
    """빈칸 판정 탈락 사유 집계 + 사유별 발췌 예시 — AI 0, 값 변경 없음"""
    from collections import Counter
    from business import fetch_document_xml
    from notes_v2 import extract_notes_v2
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    st, ex, cache = Counter(), Counter(), (None, None)
    for r in con.execute("SELECT * FROM ai_verify WHERE field=? AND COALESCE(reason,'') NOT LIKE '%[근거확인]%' ORDER BY rcept_no", (field,)).fetchall():
        try:
            if cache[0] != r[12]:
                xml = fetch_document_xml(r[12]); cache = (r[12], xml, extract_notes_v2(xml))
            xml, secs = cache[1:]
        except Exception as e:  # noqa
            st["원문실패"] += 1; continue
        ctx = _render(secs, r[3], xml); cf = _cf_sum(ctx); comp = {k: float(v) for k, v in (json.loads(r[11] or "{}") or {}).items() if v not in (None, "", 0)}
        nfs = Counter(s.get("fs") for s in secs)
        tot = sum(comp.values())
        miss = [k for k, v in comp.items() if not _has_num(ctx, v)]
        why = ("발췌없음(" + ("주석에 기준 없음" if not nfs.get(r[3]) else "상각표 없음") + ")" if len(ctx) < 200 else "값없음" if not comp else "숫자없음" if miss
               else "현금흐름불일치" if cf and abs(tot - cf) > cf * 0.005 else "사용권누락" if "사용권" in ctx and not comp.get("사용권") else "이중계상의심" if comp.get("사용권") and _rou_in_ppe(ctx, comp.get("유형") or 0, comp["사용권"]) else "합계불일치")
        st[why] += 1; ex[why] += 1
        print(f"  [탈락] {why} {nm.get(r[0])} {r[1]} {r[2]} {r[3]} {r[12]} AI {'-' if not r[7] else f'{r[7]/1e8:,.1f}'} 합 {tot/1e8:,.1f} 조정 {'-' if not cf else f'{cf/1e8:,.1f}'} 사용권 {_rou_place(xml, r[3], ctx)} 발췌 {len(ctx)}자 주석 {dict(nfs)} · {(r[10] or '')[:140]}", flush=True)
        if ex[why] <= show:
            print("\n".join("      │" + ln[:170] for ln in ctx.splitlines()[:45]), flush=True)
    print(f"[verify_ai] 탈락 사유 {dict(st)}", flush=True)


def merge_redo(con, fields=("jump3",)):
    """다시 물은 답(jump3) 중 근거확인된 것만 jump2로"""
    n = con.execute(f"""INSERT OR REPLACE INTO ai_verify SELECT corp_code, bsns_year, reprt_code, fs_div, 'jump2', site_val, alt_val, ai_val, verdict, evidence, reason, comp, rcept_no, model, tin, tout, at
                       FROM ai_verify WHERE field IN ({','.join(repr(f) for f in fields)}) AND reason LIKE '[합계확인] [근거확인]%' AND ai_val > 0""").rowcount
    con.commit(); print(f"[verify_ai] 다시 물은 답 중 근거확인 {n}행 → 반영 후보", flush=True)


def run_rows(con, rows, model, usd, field):
    """지정한 보고서 행을 model로 판정 — ai_verify에 field('jump:모델')로만 기록해 사이트 값(field='da'만 사용)에는 영향 없음. usd = 이번 실행 상한"""
    import anthropic
    from concurrent.futures import ThreadPoolExecutor
    from business import fetch_document_xml
    from notes_v2 import extract_notes_v2
    from summarize import _parse_json
    targets(con, 1)                                        # ai_verify 표 보장
    _spent(con)
    pi, po = {"claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.1, 0.5)}[model]
    client = anthropic.Anthropic()
    st = {"tin": 0, "tout": 0}
    done = {tuple(r) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div FROM ai_verify WHERE field=? AND verdict<>'응답오류'", (field,))}
    rows = [r for r in rows if r[:4] not in done]
    cost = lambda: st["tin"] / 1e6 * pi + st["tout"] / 1e6 * po

    def one(r):
        cc, y, rc, fs, site, alt, rn, src = r
        if cost() >= usd:
            return None
        if (rn, fs) not in _CTX:
            xml = fetch_document_xml(rn)
            secs = extract_notes_v2(xml)
            for f in ("CFS", "OFS"):
                _CTX[(rn, f)] = _render(secs, f, xml)
        ctx = _CTX[(rn, fs)]
        if len(ctx) < 50:
            return r, None, "원문 발췌 없음", 0, 0
        period = f"{y[:4]}년 {int(y[5:])}월 말로 끝나는 당기 {rc[1:]}개월(보고서 표의 당기 열)" if rc[0] == "P" else f"{y}년 " + {"11011": "연간", "11012": "반기(1~6월 누적)", "11013": "1분기", "11014": "3분기(1~9월 누적)"}[rc]
        msg = client.messages.create(model=model, **_think(model), max_tokens=4000, messages=[{"role": "user", "content":     # 12-26 1차 시험: 900이면 답이 중간에 잘려 30건 중 20건이 응답오류
              (PROMPT if site else re.sub(r"- 참고로 사이트 값.*\n", "", PROMPT)).format(period=period, fs="연결" if fs == "CFS" else "별도", a=int(site), b=int(alt)) + ctx + "\n\n계산 과정은 쓰지 말고 위 형식의 JSON 하나만 출력하라. evidence는 200자 이내."}])
        st["tin"] += msg.usage.input_tokens; st["tout"] += msg.usage.output_tokens
        out = "".join(getattr(b, "text", "") for b in msg.content)
        try:
            js = _parse_json(out)
            js["_grounded"] = _grounded(js, ctx)
            js["_sum"] = _sum_ok(js, ctx)
        except Exception:  # noqa
            js = None
            print(f"[verify_ai] 응답 해석 실패({msg.stop_reason}, 출력 {msg.usage.output_tokens}): ...{out[-160:]!r}", flush=True)
        return r, js, out[:300], msg.usage.input_tokens, msg.usage.output_tokens

    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    n = same = diff = 0
    with ThreadPoolExecutor(4) as ex:
        for f in [ex.submit(one, r) for r in rows]:
            try:
                x = f.result()
            except Exception as e:  # noqa
                print(f"[verify_ai] 실패: {str(e)[:200]}", flush=True); continue
            if not x:
                continue
            r, js, raw, tin, tout = x
            js = js or {}
            try:
                v = float(js.get("da_won"))
            except (TypeError, ValueError):
                v = None
            g = bool(js.get("_grounded"))
            con.execute("INSERT OR REPLACE INTO ai_verify VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (*r[:4], field, r[4], r[5], v, js.get("verdict") or "응답오류", str(js.get("evidence") or raw), ("[합계확인] " if js.get("_sum") else "[합계불일치] ") + ("[근거확인] " if g else "") + str(js.get("reason") or ""),
                         json.dumps(js.get("components"), ensure_ascii=False), r[6], model, tin, tout, now()))
            con.commit()
            n += 1
            ok = v is not None and abs(v - r[4]) <= abs(r[4]) * 0.02
            same += ok; diff += v is not None and not ok
            print(f"  [{'같음' if ok else 'AI값없음' if v is None else '다름'}|{'합계O' if js.get('_sum') else '합계X'}|{'근거O' if g else '근거X'}] {nm.get(r[0], r[0])} {r[1]} {r[2]} {r[3]} {r[6]} 사이트 {r[4]/1e8:,.1f}[{r[7]}] · AI {'-' if v is None else f'{v/1e8:,.1f}'} · {js.get('source')} · {json.dumps(js.get('components'), ensure_ascii=False)}", flush=True)
    con.execute("INSERT INTO ai_verify_spend VALUES (?, ?, ?)", (now(), cost(), f"{field} {n}건")); con.commit()
    print(f"[verify_ai] {model} {n}건 · 사이트와 같음 {same} · 다름 {diff} · 값없음 {n - same - diff} · 입력 {st['tin']:,} / 출력 {st['tout']:,} · 이번 ${cost():.3f}", flush=True)
    return n


_CTX = {}


def run(con=None, limit=25, workers=4, min_gap=0.05, since="2025", kinds=("11011", "11012", "11014"), cache_only=False, rejudge=False, max_ratio=None):
    import anthropic
    from concurrent.futures import ThreadPoolExecutor
    from business import fetch_document_xml
    from notes_v2 import extract_notes_v2
    from summarize import _parse_json
    con = con or connect()
    allt = targets(con, None, min_gap, since, kinds)
    if max_ratio:                                          # 2026-11-09: '2배+' 구간은 주석 직접값 쪽 오독이 대부분(표본) → 예산 안에서는 제외
        allt = [r for r in allt if r[4] <= r[5] * max_ratio]
    if rejudge:                                            # 2026-11-09: 발췌 개선 후 지난 표본(원문확인 제외)을 같은 행으로 다시 판정 — 원문 대조 결과와 비교용
        old = {(r[0], r[1], r[2], r[3]) for r in con.execute("SELECT corp_code, bsns_year, reprt_code, fs_div FROM ai_verify WHERE field='da' AND reason NOT LIKE '[원문확인]%'")}
        allt = [r for r in targets(con, None, min_gap, since, kinds, redo=True) if (r[0], r[1], r[2], r[3]) in old]
        limit = None
    cache = _cached_secs(con)
    if cache_only:                                         # 2026-11-09: 오늘 DART 한도 초과 — 주석이 보관된 보고서(주로 최신 반기) 행만으로 표본(DART 0콜)
        allt = [r for r in allt if r[6] in cache]
    # 2026-11-09 사용자: 코스피·코스닥·등급보유사·등급없는 회사 등 골고루 → (시장 3군 × 등급 유무 × 차이 폭 3구간) 18칸에서 같은 수씩
    mk = {r[0]: ("코스피" if r[1] == "KOSPI" else "코스닥·코넥스" if r[1] in ("KOSDAQ", "KONEX") else "비상장") for r in con.execute("SELECT corp_code, market FROM company")}
    rated = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM credit_rating")}
    band = lambda r: "5~20%" if r[4] <= r[5] * 1.2 else "20~100%" if r[4] <= r[5] * 2 else "2배+"
    stratum = lambda r: (mk.get(r[0], "비상장"), "등급있음" if r[0] in rated else "등급없음", band(r))
    if limit:
        import collections
        cells = collections.defaultdict(list)
        for r in allt:
            cells[stratum(r)].append(r)
        per = max(1, limit // max(1, len(cells)))
        todo = [r for k in sorted(cells) for r in cells[k][:per]]
        print("[verify_ai] 표본 칸별 " + " · ".join(f"{'/'.join(k)}:{min(per, len(v))}(전체 {len(v)})" for k, v in sorted(cells.items())), flush=True)
    else:
        todo = allt
    _ = todo   # 2026-11-09: 미판정 3,441건 전부는 예산 초과 → 최근(2025~)·연간/반기/3Q·차이 5% 넘는 행만(1~5%는 영업외 상각 가능성 — SGC에너지처럼 원문과 맞는 경우)
    spent0 = _spent(con)
    print(f"[verify_ai] 대상 {len(todo)}건(조건 충족 {len(targets(con, None, min_gap, since, kinds))} · 전체 미판정 {len(targets(con))}) · 누적 ${spent0:.2f} · 예산 ${BUDGET:.0f} · {MODEL}", flush=True)
    if spent0 >= BUDGET:
        print("[verify_ai] 예산 소진 — 실행 안 함", flush=True)
        return []
    client = anthropic.Anthropic()
    lock = threading.Lock()
    st = {"tin": 0, "tout": 0, "stop": False}
    docs = {}

    def one(r):
        cc, y, rc, fs, site, alt, rn, src = r
        if st["stop"]:
            return None
        if cache_only and rn in cache:                     # 보관 주석 사용(DART 0콜) — 현금흐름표 본문 줄은 없음(표본에서 'AI값없음' 48%의 주원인)
            ctx = _render(cache[rn], fs, "")
        else:                                              # 원문(DART 1콜) — 현금흐름표 본문 포함. 원문 전체는 보관하지 않고 연결·별도 발췌만 메모리에(수천 건 메모리 폭증 방지)
            with lock:
                got = docs.get(rn)
            if got is None:
                xml = fetch_document_xml(rn)
                secs = extract_notes_v2(xml)
                got = {f: _render(secs, f, xml) for f in ("CFS", "OFS")}
                del xml
                with lock:
                    docs[rn] = got
            ctx = got[fs]
        if len(ctx) < 50:
            return (r, None, "원문 발췌 없음", 0, 0)
        period = f"{y}년 " + {"11011": "연간", "11012": "반기(1~6월 누적)", "11013": "1분기", "11014": "3분기(1~9월 누적)"}.get(rc, rc)
        msg = client.messages.create(model=MODEL, **_think(MODEL), max_tokens=900, messages=[{"role": "user", "content":
              PROMPT.format(period=period, fs="연결" if fs == "CFS" else "별도", a=int(site), b=int(alt)) + ctx}])
        out = "".join(getattr(b, "text", "") for b in msg.content)
        try:
            js = _parse_json(out)
        except Exception:  # noqa
            js = None
        if js is not None:
            js["_grounded"] = _grounded(js, ctx)
        return (r, js, out[:300], msg.usage.input_tokens, msg.usage.output_tokens)

    res = []
    with ThreadPoolExecutor(workers) as ex:
        for f in [ex.submit(one, r) for r in todo]:
            try:
                x = f.result()
            except Exception as e:  # noqa
                print(f"[verify_ai] 실패: {e}", flush=True)
                continue
            if not x:
                continue
            r, js, raw, tin, tout = x
            cc, y, rc, fs, site, alt, rn, src = r
            with lock:
                st["tin"] += tin; st["tout"] += tout
                cost = spent0 + st["tin"] / 1e6 * PRICE_IN + st["tout"] / 1e6 * PRICE_OUT
                if cost >= BUDGET:
                    st["stop"] = True
            aiv = (js or {}).get("da_won")
            try:
                aiv = float(aiv) if aiv is not None else None
            except (TypeError, ValueError):
                aiv = None
            con.execute("INSERT OR REPLACE INTO ai_verify VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (cc, y, rc, fs, "da", site, alt, aiv, (js or {}).get("verdict") or "응답오류", (js or {}).get("evidence") or raw,
                         ("[근거확인v2] " if (js or {}).get("_grounded") else "[근거불일치] ") + str((js or {}).get("reason") or ""), json.dumps((js or {}).get("components"), ensure_ascii=False), rn, MODEL, tin, tout, now()))
            con.commit()
            res.append((r, aiv, js))
    cost = spent0 + st["tin"] / 1e6 * PRICE_IN + st["tout"] / 1e6 * PRICE_OUT
    con.execute("INSERT INTO ai_verify_spend VALUES (?, ?, ?)", (now(), cost - spent0, f"{len(res)}건"))
    con.commit()
    print(f"[verify_ai] 완료 {len(res)}건 · 이번 입력 {st['tin']:,} / 출력 {st['tout']:,} 토큰 · 이번 ${cost - spent0:.2f} · 누적 ${cost:.2f}", flush=True)
    return res


def report(con, res):
    """판정 요약 — AI 값이 A(사이트)·B(주석 직접값)·둘 다 아님 중 어디에 맞는지(±0.5%)"""
    import collections
    nm = {r[0]: r[1] for r in con.execute("SELECT corp_code, corp_name FROM company")}
    mk = {r[0]: ("코스피" if r[1] == "KOSPI" else "코스닥·코넥스" if r[1] in ("KOSDAQ", "KONEX") else "비상장") for r in con.execute("SELECT corp_code, market FROM company")}
    rated = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM credit_rating")}
    c = collections.Counter()
    seg = collections.Counter()
    for r, aiv, js in res:
        site, alt = r[4], r[5]
        k = ("AI값없음" if not aiv else "A(사이트) 일치" if abs(aiv - site) <= site * 0.005 else
             "B(주석) 일치" if abs(aiv - alt) <= alt * 0.005 else "둘다아님")
        g = "근거확인" if (js or {}).get("_grounded") else "근거불일치"
        c[(k, g)] += 1
        seg[(mk.get(r[0], "비상장"), "등급있음" if r[0] in rated else "등급없음", k, g)] += 1
        print(f"  [{k}|{g}|{'5~20%' if r[4] <= r[5]*1.2 else '20~100%' if r[4] <= r[5]*2 else '2배+'}] {nm.get(r[0], r[0])} {r[1]} {r[2]} {r[3]}: 사이트 {site/1e8:,.1f}억[{r[7]}] · 주석 {alt/1e8:,.1f}억 · AI {aiv and round(aiv/1e8,1)}억"
              f" · {(js or {}).get('source')} · {((js or {}).get('evidence') or '')[:160]!r}", flush=True)
    print(f"[verify_ai] 판정 분포(판정, 근거): {dict(c)}", flush=True)
    for k in sorted(seg):
        print(f"  [칸] {'/'.join(k)}: {seg[k]}", flush=True)
