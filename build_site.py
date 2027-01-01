"""정적 사이트 빌더: kosdaq.db → site/ (Cloudflare Pages 배포 단위)
  site/index.html            앱(검색·프로필 렌더)
  site/data/companies.json   검색 인덱스(전종목 요약 1행)
  site/data/c/{stock_code}.json  기업별 상세
"""
import json
import re
import shutil
import sys
from pathlib import Path

from common import ROOT, connect

SITE = ROOT / "site"
TEMPLATE = ROOT / "site_template" / "index.html"


def q(con, sql, *a):
    return [dict(r) for r in con.execute(sql, a)]


def _safe_q(con, sql, *a):
    try:
        return q(con, sql, *a)
    except Exception:  # noqa
        return []


def _dividend(con, cc, ps):
    """2026-12-16 사용자 '최근 1년 배당금 → 현 주가 기준 배당률': collect/dividend.py의 TTM 주당 현금배당금(보통주) ÷ 최신 종가.
    주가가 매일 바뀌므로 배당률은 빌드 때 계산(저장값 아님)."""
    r = _safe_q(con, "SELECT basis, ttm_dps, fy, fy_dps, yld_disc, payout, note, detail, window FROM dividend WHERE corp_code=? AND ver='2'", cc)   # 12-17 재설계(배당결정 공시 기준)분만
    if not r:
        return None
    r = dict(r[0])
    px = (ps or {}).get("close")
    r["close"], r["asof"] = px, (ps or {}).get("asof")
    r["yield"] = round(r["ttm_dps"] / px * 100, 2) if r.get("ttm_dps") is not None and px else None
    return r


def _with_ifsr(con, cc, rows):
    """2026-12-16 보험사 본등급: 금감원에 보험금지급능력평가가 따로 공시되지 않는 보험사(코리안리·ABL생명 등)는 신종·후순위 평가서 본문에 적힌
    보험금지급능력 등급(collect/ifsr.py가 원문 문구와 함께 저장)을 '보험금지급능력평가(평가서 기재)' 행으로 더한다 — 대표 등급(issuer) 후보가 됨"""
    extra = _safe_q(con, """SELECT agency, CASE WHEN method='노칭' THEN '보험금지급능력평가(평가서 노칭 기재로 산출)' ELSE '보험금지급능력평가(평가서 기재)' END AS target_type,
                              '평가서 기재' AS eval_kind, disc_dt, grade, NULL AS watch, outlook,
                              src_url AS file_url, NULL AS valid_to, snip FROM rating_ifsr WHERE corp_code=? AND COALESCE(method,'기재')<>'노칭'""", cc)
    # 2026-12-16 사용자: 노칭 역산 본등급은 쓰지 않음 — 공시(또는 평가서에 등급 자체가 적힌) 값만, 나머지는 '신종 AA(본등급 아님)' 참고 표시
    if not extra:
        return rows
    return sorted(list(rows) + list(extra), key=lambda r: str(r.get("disc_dt") or ""), reverse=True)


def _fva(con, sc):
    try:
        import sys
        sys.path.insert(0, str(ROOT))
        from analyze_report import forecast_vs_actual
        return forecast_vs_actual(con, sc)
    except Exception:  # noqa
        return []


def _shareholders(con, cc):
    """최근 사업보고서 기준 최대주주·특수관계인: 상위 5명 + 합계('계' 행이 있으면 그 값, 없으면 합산)"""
    rows = q(con, """SELECT nm, relate, stock_knd, trmend_posesn_stock_co, trmend_posesn_stock_qota_rt, bsns_year FROM shareholder
                     WHERE corp_code=? AND bsns_year=(SELECT MAX(bsns_year) FROM shareholder WHERE corp_code=?)""", cc, cc)
    if not rows:
        return {"year": None, "top": [], "total": None}
    year = rows[0]["bsns_year"]
    total_rows = [r for r in rows if (r["nm"] or "").strip() in ("계", "합계", "총계")]
    body = [r for r in rows if r not in total_rows and (r["stock_knd"] or "보통주").startswith("보통")]
    if not body:          # 2026-12-27: 주식 종류를 '의결권 있는 주식'·'기명식 보통주' 등으로 적은 회사(SK하이닉스 등)가 통째로 빠지던 문제 — 우선주·무의결권만 제외
        _v = lambda r: not re.search(r"우선|없는|무의결|종류주|상환|전환", r["stock_knd"] or "")
        body = [r for r in rows if r not in total_rows and _v(r)]
        total_rows = [r for r in total_rows if _v(r)] or total_rows
    body.sort(key=lambda r: r["trmend_posesn_stock_qota_rt"] or 0, reverse=True)
    if total_rows:
        t = next((r for r in total_rows if (r["stock_knd"] or "보통주").startswith("보통")), total_rows[0])
        total = {"co": t["trmend_posesn_stock_co"], "rt": t["trmend_posesn_stock_qota_rt"]}
    else:
        total = {"co": sum(r["trmend_posesn_stock_co"] or 0 for r in body), "rt": round(sum(r["trmend_posesn_stock_qota_rt"] or 0 for r in body), 2)}
    # 외부 5% 이상 주주 합류 (이름 정규화로 중복 제거), 지분율 순 상위 5
    norm = lambda x: re.sub(r"\s|\(주\)|주식회사|㈜", "", x or "")
    merged = [{"nm": r["nm"], "relate": r["relate"] or "특수관계인", "co": r["trmend_posesn_stock_co"], "rt": r["trmend_posesn_stock_qota_rt"], "ins": True} for r in body]
    seen = {norm(r["nm"]) for r in body}
    for r in q(con, "SELECT nm, stock_co, rate FROM major_holder WHERE corp_code=? AND bsns_year=?", cc, year):
        if norm(r["nm"]) not in seen:
            merged.append({"nm": r["nm"], "relate": "외부(5%↑)", "co": r["stock_co"], "rt": r["rate"], "ins": False})
    merged.sort(key=lambda r: r["rt"] or 0, reverse=True)
    return {"year": year, "top": merged[:5], "n": len(body), "total": total}


def _fs_memo():
    """재무 비교 시 꼭 알아야 할 사항(합병으로 기준 회사가 바뀐 경우 등) — fs_memo.json, DART 원문에서 확인한 것만"""
    global _FS_MEMO
    if _FS_MEMO is None:
        f = Path(__file__).resolve().parent / "fs_memo.json"
        _FS_MEMO = json.loads(f.read_text(encoding="utf-8"))["items"] if f.exists() else {}
    return _FS_MEMO


_FS_MEMO = None


def _fs_break(con, cc):
    """감사보고서 연도 연쇄 검증 경고(올해 보고서의 전기 ≠ 전년 보고서의 당기, 합병·분할 등 법인 연속성 단절) → {fs: 단절 직전 연도}.
    예: 삼표산업 2023년 (주)삼표와 합병 — 2023년 보고서의 전기(2022)는 (주)삼표 수치, 2022년 보고서는 舊 삼표산업 → {'OFS': '2022'} (2026-10-26)"""
    out = {}
    try:
        for (msg,) in con.execute("SELECT msg FROM fetch_log WHERE corp_code=? AND job='audit_fs_warn' AND msg LIKE '%연도연쇄 불일치%'", (cc,)):
            m = re.match(r"(\d{4}) (CFS|OFS)", msg or "")
            y = re.search(r"연도연쇄 불일치\((\d{4}) 당기", msg or "")
            if m and y:
                out[m.group(2)] = max(out.get(m.group(2), "0000"), y.group(1))
    except Exception:  # noqa
        pass
    return out


def _ltm(rows):
    """연간 2개년 + 분기(전년동기, 최근) 행에서 LTM(최근 4분기 합산) 손익 근사.
    최근 분기 누적이 있으면: 직전 연간 + 최근 누적 - 전년 동기 누적. 없으면 최근 연간."""
    ann = [r for r in rows if r.get("kind") == "annual"]
    cur = next((r for r in rows if r.get("kind") == "interim"), None)
    prev = next((r for r in rows if r.get("kind") == "prev_interim"), None)
    if not ann:
        return None, None
    base = ann[-1]
    out = {}
    for k in ("revenue", "op_income", "net_income", "ebitda"):
        if cur and prev and cur.get(k) is not None and prev.get(k) is not None and base.get(k) is not None:
            out[k] = base[k] + cur[k] - prev[k]
        else:
            out[k] = base.get(k)
    label = f"LTM {cur['label']}" if cur and prev else f"FY{base['bsns_year']}"
    return out, label




def _safe(fn):
    try:
        return fn()
    except Exception:
        return []


def _mezz_ver():
    """collect/mezz.py의 PARSER_VER — import 실패 시 6(2026-11-27 v6)."""
    try:
        from collect.mezz import PARSER_VER
        return PARSER_VER
    except Exception:
        return 6

def _quarters(con, cc):
    """fin_kpi의 연간·분기(누적) 행에서 분기별 손익을 복원 → 최근 최대 12분기 [{label, rev, op, cogs, nd, ltm_rev, ltm_op, ltm_cogs, ltm_ebitda}].
    라벨: 12월 결산은 '25.3Q', 비12월 결산(8월 결산 리츠 등)은 분기말 월 '26.08' — 2026-12-01 사용자 지적(대신밸류리츠 "25.4Q"가 2026.08 기간인데 2025년 실적으로 읽힘).
    1Q=1Q누적, 2Q=반기−1Q, 3Q=3Q누적−반기, 4Q=연간−3Q누적. 누락 분기는 None. LTM은 연속 4분기 합(없으면 None)."""
    out = {}
    _a = q(con, "SELECT acc_mt FROM company WHERE corp_code=?", cc)
    acc = int(_a[0]["acc_mt"]) if _a and str(_a[0]["acc_mt"] or "").strip().isdigit() else 12

    def qlabel(y, qn):                            # 비12월 결산: 사업연도 시작 연도(DART 표기) + 분기 번호 → 분기말 'YY.MM'
        if acc == 12:
            return f"{y[2:]}.{qn}Q"
        mm = ((acc + 3 * int(qn) - 1) % 12) + 1
        yy = int(y) + (1 if mm <= acc else 0)
        return f"{str(yy)[2:]}.{mm:02d}"
    for fs in ("CFS", "OFS"):
        rows = q(con, "SELECT bsns_year, reprt_code, revenue, op_income, ebitda, net_borrowings, cogs, rcept_no, da, da_src FROM fin_kpi WHERE corp_code=? AND fs_div=? ORDER BY bsns_year, reprt_code", cc, fs)
        if not rows:
            continue
        by = {(r["bsns_year"], r["reprt_code"]): r for r in rows}
        years = sorted({r["bsns_year"] for r in rows})
        qs = []
        for y in years:
            cum = {"1": by.get((y, "11013")), "2": by.get((y, "11012")), "3": by.get((y, "11014")), "4": by.get((y, "11011"))}
            prevc = None
            for qn in ("1", "2", "3", "4"):
                r = cum[qn]
                if r is None:
                    prevc = None if qn != "1" else prevc
                    qs.append({"label": qlabel(y, qn), "rev": None, "op": None, "ebitda": None, "cogs": None, "nd": None, "_y": y, "_q": qn})
                    continue
                # 2026-11-02: 누적이 줄어든 구간(3Q누적 < 반기 등)에서 한쪽이 '다음 해 보고서 전기 열'(':전기')·접수번호 없음이면 기준이 달라 차감값이 틀림 → 그 분기는 비움
                mixed = bool(prevc and qn != "1" and r["revenue"] is not None and prevc["revenue"] and r["revenue"] < prevc["revenue"] * 0.98
                             and (r["revenue"] < prevc["revenue"] * 0.95 or any((not (x["rcept_no"] or "")) or (x["rcept_no"] or "").endswith(":전기") for x in (r, prevc))))
                # 2026-12-24 쌍용씨앤이 별도 25.4Q 매출 -7,101억: 역합병 등으로 기준 회사가 바뀌면 누적 매출이 5% 넘게 줄어 음수 분기가 나옴 → 접수번호와 무관하게 비움(위 조건)
                # 같은 회사 25.1Q: 다음 해 보고서의 전기 열(합병 전 지주회사, 매출 0)로 채워진 1분기는 뒤 분기와 다른 회사 숫자 → 없는 것으로 봄
                if qn == "1" and (r["rcept_no"] or "").endswith(":전기") and not r["revenue"] and cum["2"] and (cum["2"]["revenue"] or 0) > 1e9:
                    qs.append({"label": qlabel(y, qn), "rev": None, "op": None, "ebitda": None, "cogs": None, "nd": None, "_y": y, "_q": qn})
                    prevc = None
                    continue
                def diff(k):
                    if r[k] is None or mixed:
                        return None
                    if qn == "1":
                        return r[k]
                    if prevc is None or prevc[k] is None:
                        return None
                    return r[k] - prevc[k]
                _e, _o = diff("ebitda"), diff("op_income")
                if _e is not None and _o is not None and _e - _o < -5e7:
                    _e = None   # 2026-12-22 사용자 '다른 회사도 이런 데가 많다': 누적 상각비가 앞 분기보다 줄어 분기 상각비가 음수(=EBITDA<영업이익, 상장사 207건)면 기간 간 출처가 달라 틀린 값 → 보여주지 않음(LTM도 빈칸)
                # 2026-12-24 제일기획 26.3Q 547억·대상 25.4Q 38억: 한쪽 누적에만 사용권 상각비가 들어 있음 → 월평균이 20% 넘게 다르면 그 분기는 비움(보고서를 다시 읽어 기준이 맞으면 자동으로 채워짐)
                if _e is not None and qn != "1" and prevc and r["da"] and prevc["da"]:
                    if ("사용권포함" in (r["da_src"] or "")) != ("사용권포함" in (prevc["da_src"] or "")) and "원문확인" not in (r["da_src"] or "") + (prevc["da_src"] or ""):
                        _a, _b = r["da"] / int(qn), prevc["da"] / (int(qn) - 1)
                        if abs(_a - _b) > max(abs(_a), abs(_b)) * 0.2:
                            _e = None
                qs.append({"label": qlabel(y, qn), "rev": diff("revenue"), "op": _o, "ebitda": _e, "cogs": diff("cogs"), "nd": r["net_borrowings"], "_y": y, "_q": qn})
                # 기준이 다른 쪽이 이번 행이면 다음 분기 차감에도 쓰지 않음(24.3Q 전기 열 → 24.4Q = 연간 − 3Q도 틀림)
                prevc = None if (mixed and ((not (r["rcept_no"] or "")) or (r["rcept_no"] or "").endswith(":전기"))) else r
        # 뒤에서부터 값 있는 분기만 남기되 순서 유지, 최근 12개
        while qs and qs[-1]["rev"] is None:
            qs.pop()
        qs = qs[-12:]
        while qs and qs[0]["rev"] is None:
            qs.pop(0)
        for i, qx in enumerate(qs):
            win = qs[i - 3:i + 1] if i >= 3 else []
            if len(win) == 4 and all(w["rev"] is not None and w["op"] is not None for w in win):
                qx["ltm_rev"] = sum(w["rev"] for w in win); qx["ltm_op"] = sum(w["op"] for w in win)
                qx["ltm_ebitda"] = sum(w["ebitda"] for w in win) if all(w["ebitda"] is not None for w in win) else None
                qx["ltm_cogs"] = sum(w["cogs"] for w in win) if all(w["cogs"] is not None for w in win) else None
            else:
                qx["ltm_rev"] = qx["ltm_op"] = qx["ltm_ebitda"] = qx["ltm_cogs"] = None
            qx.pop("_y", None); qx.pop("_q", None)
        if any(qx["rev"] is not None for qx in qs):
            out[fs] = qs
    return out

def _ltm_op5(qs):
    """quarters(연결 우선)에서 LTM 영업이익이 있는 최근 5개 분기를 억원 정수 리스트로. 5개 미만이면 None(스크리닝에서 '추세 판단 불가')."""
    rows = (qs or {}).get("CFS") or (qs or {}).get("OFS") or []
    v = [r["ltm_op"] for r in rows if r.get("ltm_op") is not None]
    return [round(x / 1e8) for x in v[-5:]] if len(v) >= 5 else None


def _valuation(kpi, ps):
    rows = kpi.get("CFS") or kpi.get("OFS") or []
    if not rows or not ps or not ps.get("mcap"):
        return None
    ltm, label = _ltm(rows)
    if not ltm:
        return None
    latest = rows[-1]                         # 최근 분기말(없으면 연간) BS
    mcap = ps["mcap"]
    nb = latest.get("net_borrowings")
    ev = mcap + (nb or 0)
    v = {"basis": label, "fs": "연결" if kpi.get("CFS") else "별도", "mcap": mcap, "ev": ev, "net_borrowings": nb,
         "ltm_net_income": ltm.get("net_income"), "ltm_op_income": ltm.get("op_income"), "ltm_ebitda": ltm.get("ebitda"),
         "per": None, "pbr": None, "ev_ebitda": None, "ev_basis": None, "psr": None}
    ni, op, eb, rev, eq = ltm.get("net_income"), ltm.get("op_income"), ltm.get("ebitda"), ltm.get("revenue"), latest.get("equity")
    if ni and ni > 0:
        v["per"] = round(mcap / ni, 1)
    if eq and eq > 0:
        v["pbr"] = round(mcap / eq, 2)
    if rev and rev > 0:
        v["psr"] = round(mcap / rev, 2)
    if eb and eb > 0:
        v["ev_ebitda"], v["ev_basis"] = round(ev / eb, 1), "EBITDA"
    elif op and op > 0:
        v["ev_ebitda"], v["ev_basis"] = round(ev / op, 1), "영업이익"
    return v


IND_STATS = {}



_NAME_IDX = None
_KO_LETTER = [("더블유", "W"), ("에이치", "H"), ("에이", "A"), ("에프", "F"), ("에스", "S"), ("엑스", "X"), ("브이", "V"), ("와이", "Y"), ("제이", "J"), ("제트", "Z"), ("케이", "K"), ("아이", "I"),
              ("비", "B"), ("씨", "C"), ("디", "D"), ("이", "E"), ("지", "G"), ("엘", "L"), ("엠", "M"), ("엔", "N"), ("오", "O"), ("피", "P"), ("큐", "Q"), ("알", "R"), ("티", "T"), ("유", "U")]


def _ko_letters(n):
    """이름 머리의 한글 영문자 표기 → 영문(2글자 이상 연속일 때만): '에이치디현대중공업'→'HD현대중공업', '에이치엘비'→'HLB', '에스케이'→'SK'.
    2026-11-01 사용자: 교환사채는 교환대상 회사 주가로 판단 — 공시의 교환대상이 '에이치디현대중공업 주식회사'로 적혀 DB의 'HD현대중공업'과 안 맞아 판단보류되던 것 수정"""
    out, i = "", 0
    while i < len(n):
        for ko, en in _KO_LETTER:
            if n.startswith(ko, i):
                out += en; i += len(ko); break
        else:
            break
    return (out + n[i:]) if len(out) >= 2 else n


def _norm_name(n):
    n = re.sub(r"\(주\)|㈜|주식회사|\(유\)|\s+", "", n or "").strip()
    return _ko_letters(n).upper()

def _eb_target(con, c, rows):
    """EB(교환사채)는 교환대상 주식 기준으로 내가격/외가격을 봐야 함. 교환대상이 자기주식이면 발행사 주가,
    타사 상장주식이면 그 회사의 최근 종가를 ex_close로 붙인다(비상장·미매칭이면 ex_close 없음 → 화면에서 판단 보류)."""
    global _NAME_IDX
    for r in rows:
        if r.get("kind") != "EB":
            continue
        tgt = r.get("stock_knd") or ""
        r["ex_tgt"] = tgt
        key = _norm_name(re.sub(r"의$", "", re.sub(r"보통주식|보통주|우선주|기명식|무기명식|주권|주식|발행회사가\s*보유한|보유한|발행한|발행|\d+주|자기주식|자사주|\(\s*\)|[\"'“”]", "", re.sub(r"주식회사|\(주\)|㈜|\(유\)|\s+", "", tgt))))   # 2026-11-01 2차: '발행회사가 보유한 "(주)에스에프에이', '디아이의' 꼴
        # 2026-11-01: '포함' 판정이던 것을 '일치'로 — HD현대의 EB(교환대상 HD현대마린솔루션·HD현대일렉트릭)가 발행사명 'HD현대'를 포함한다는 이유로 자기주식 처리되던 오류
        if "자기주식" in tgt or "자사주" in tgt or (key and key == _norm_name(c["corp_name"])):
            r["ex_self"] = 1
            continue
        if _NAME_IDX is None:
            _NAME_IDX = {}
            for x in q(con, "SELECT corp_name, corp_name_full, stock_code FROM company WHERE stock_code IS NOT NULL AND stock_code NOT LIKE 'U%'"):
                for nm0 in (x["corp_name"], x["corp_name_full"]):     # 2026-12-02 HLB생명과학 EB: 교환대상 '에이치엘비 주식회사'가 DART 약칭 'HLB'와 달라 비상장 처리 → 법인 정식명칭(한글)도 색인
                    k0 = _norm_name(re.sub(r"주식회사|\(주\)|㈜|\s+", "", nm0 or ""))
                    if k0 and k0 not in _NAME_IDX:
                        _NAME_IDX[k0] = x["stock_code"]
        sc2 = _NAME_IDX.get(key)
        if not sc2 and len(key) >= 3:              # 부분일치는 '가장 긴 이름' 우선 — 'HD현대마린솔루션'이 'HD현대'에 먼저 걸리지 않게(2026-11-01)
            ks = [k for k in _NAME_IDX if len(k) >= 3 and k in key]
            if ks:
                sc2 = _NAME_IDX[max(ks, key=len)]
            else:
                ks = [k for k in _NAME_IDX if key in k]
                sc2 = _NAME_IDX[min(ks, key=len)] if ks else None
        if sc2:
            px = q(con, "SELECT dt, close FROM price_daily WHERE stock_code=? AND close>0 ORDER BY dt DESC LIMIT 1", sc2)
            if px:
                r["ex_code"], r["ex_close"], r["ex_asof"] = sc2, px[0]["close"], px[0]["dt"]
    return rows

def _peers(con, c, ps):
    """같은 시장·KSIC 중분류 내 시총이 가장 가까운 3곳 (최근 연간 KPI 비교)"""
    ind = (c.get("induty_code") or "")[:2]
    if not ind:
        return []
    rows = q(con, """SELECT c.corp_code, c.stock_code, c.corp_name, p.mcap, k.revenue, k.op_income, k.op_margin, k.debt_ratio, k.ebitda, k.net_borrowings, k.bsns_year
                     FROM company c LEFT JOIN price_summary p ON p.stock_code=c.stock_code
                       AND p.asof=(SELECT MAX(asof) FROM price_summary z WHERE z.stock_code=c.stock_code)
                     LEFT JOIN fin_kpi k ON k.corp_code=c.corp_code AND k.reprt_code='11011'
                       AND k.fs_div=(SELECT CASE WHEN EXISTS(SELECT 1 FROM fin_kpi x WHERE x.corp_code=c.corp_code AND x.fs_div='CFS' AND x.reprt_code='11011') THEN 'CFS' ELSE 'OFS' END)
                       AND k.bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi y WHERE y.corp_code=c.corp_code AND y.reprt_code='11011')
                     WHERE substr(c.induty_code,1,2)=? AND c.market=? AND c.corp_code!=? AND k.revenue IS NOT NULL""", ind, c.get("market"), c["corp_code"])
    if _CUR:
        return []                                   # 외화 공시 회사: 원화 회사와 금액 비교 불가(2026-11-12)
    rows = [r for r in rows if r["corp_code"] not in FXC]
    me = (ps or {}).get("mcap")
    if me:
        rows.sort(key=lambda r: abs((r["mcap"] or 0) - me))
    else:
        rows.sort(key=lambda r: -(r["mcap"] or 0))
    return rows[:3]



def _compact_prices(rows, cut):
    """최근 3년은 일봉 그대로, 그 이전은 주봉(월요일 기준)으로 축약 — 전체기간 차트용 용량 절감"""
    import datetime as _dt
    old, new = [r for r in rows if r["dt"] < cut], [r for r in rows if r["dt"] >= cut]
    out, cur, key = [], None, None
    for r in old:
        d = _dt.date.fromisoformat(r["dt"]); k = (d - _dt.timedelta(days=d.weekday())).isoformat()
        if k != key:
            if cur: out.append(cur)
            cur = dict(r); key = k
        else:
            cur["high"] = max(cur["high"] or 0, r["high"] or 0); cur["low"] = min(cur["low"] or 1e18, r["low"] or 1e18)
            cur["close"] = r["close"]; cur["volume"] = (cur["volume"] or 0) + (r["volume"] or 0)
    if cur: out.append(cur)
    return out + new

def kpi_periods(con, c):
    """재무현황 표의 기간 세트(연간 2개년 + 전년 동기 + 최근 분기, 분기 없으면 연간 3개년) — company_detail·fn_ai 공용(2026-11-19 분리)"""
    cc = c["corp_code"]
    kpi = {}
    Q = {"11013": 1, "11012": 2, "11014": 3}
    acc = int(c.get("acc_mt") or 12) if str(c.get("acc_mt") or "").strip().isdigit() else 12

    def plabel(year, rc):                       # 분기말 월 기준 라벨: 2025.06 (결산월 반영)
        mm = ((acc + 3 * Q.get(rc, 0) - 1) % 12) + 1
        yy = int(year) + (1 if (acc != 12 and mm <= acc) else 0)   # 2026-11-27: 비12월 결산은 사업연도 표기(시작 연도)와 기간말 연도가 다름 (8월 결산 FY2025 반기 = 2026.02)
        return f"{yy}.{mm:02d}"
    for fs in ("CFS", "OFS"):
        latest = q(con, "SELECT * FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code!='11011' ORDER BY bsns_year DESC, CASE reprt_code WHEN '11014' THEN 3 WHEN '11012' THEN 2 ELSE 1 END DESC LIMIT 1", cc, fs)   # 3Q>반기>1Q (코드 순서와 다름)
        # 분기·반기 재무가 없는 회사(감사보고서만 있는 비상장사 등)는 최근 감사보고서 연도 포함 3개년(2026-10-26), 그 외 연간 2개년 + 최근 분기
        if latest and cc in __import__("text_fix").cfg()["drop"]:   # 2026-12-30 연간 감사보고서보다 오래된 분기(디엘건설 2024.09)는 최신으로 쓰지 않음 — text_fix.json에 적은 회사만
            y = q(con, "SELECT MAX(bsns_year) y FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code='11011'", cc, fs)[0]["y"]
            if y and str(latest[0]["bsns_year"]) < str(y):
                latest = []
        ann = q(con, "SELECT * FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code='11011' ORDER BY bsns_year DESC LIMIT ?", cc, fs, 2 if latest else 3)
        ann = sorted(ann, key=lambda r: r["bsns_year"])
        rows = []
        for r in ann:
            rows.append({**r, "label": r["bsns_year"], "kind": "annual"})
        if latest:
            L = latest[0]
            prev = q(con, "SELECT * FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code=? AND bsns_year=?", cc, fs, L["reprt_code"], str(int(L["bsns_year"]) - 1))
            if prev:
                rows.append({**prev[0], "label": plabel(prev[0]["bsns_year"], L["reprt_code"]), "kind": "prev_interim"})
            rows.append({**L, "label": plabel(L["bsns_year"], L["reprt_code"]), "kind": "interim"})
        if rows:
            kpi[fs] = [{k: v for k, v in r.items() if k not in ("corp_code", "fs_div")} for r in rows]
    return kpi


def company_detail(con, c):
    cc, sc = c["corp_code"], c["stock_code"]
    biz = q(con, "SELECT bsns_year, rcept_no, overview_text, summary_json, summary_md, rating_text FROM business WHERE corp_code=? ORDER BY bsns_year DESC LIMIT 1", cc)
    b = biz[0] if biz else {}
    kpi = kpi_periods(con, c)
    Q = {"11013": 1, "11012": 2, "11014": 3}
    acc = int(c.get("acc_mt") or 12) if str(c.get("acc_mt") or "").strip().isdigit() else 12

    def plabel(year, rc):                       # 분기말 월 기준 라벨: 2025.06 (결산월 반영)
        mm = ((acc + 3 * Q.get(rc, 0) - 1) % 12) + 1
        yy = int(year) + (1 if (acc != 12 and mm <= acc) else 0)   # 2026-11-27: 비12월 결산은 사업연도 표기(시작 연도)와 기간말 연도가 다름 (8월 결산 FY2025 반기 = 2026.02)
        return f"{yy}.{mm:02d}"
    ann5 = {}                                    # 분기 재무가 없는 회사의 연간 손익 추이 그래프용 최근 5개년(2026-10-26, 가벼운 필드만)
    for fs in ("CFS", "OFS"):
        a5 = q(con, "SELECT bsns_year, revenue, op_income, net_borrowings, ebitda FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code='11011' AND revenue IS NOT NULL ORDER BY bsns_year DESC LIMIT 5", cc, fs)
        if len(a5) >= 2:
            ann5[fs] = sorted(a5, key=lambda r: r["bsns_year"])
    from prices import adjusted_rows  # noqa  수정주가(분할·병합 반영)
    prices = _compact_prices(adjusted_rows(con, sc), con.execute("SELECT date('now','-3 years')").fetchone()[0])   # 최근 3년 일봉 + 그 이전 주봉
    ps = q(con, "SELECT * FROM price_summary WHERE stock_code=? ORDER BY asof DESC LIMIT 1", sc)
    # 대용가는 subst_price(적용일별 이력)에서 최신값 — price_summary는 시세 수집 때 새 asof 행이 생기며 대용가가 비는 문제(2026-10-22) 방지
    try:
        sp = con.execute("SELECT sb_prc, trd_dd FROM subst_price WHERE stock_code=? ORDER BY trd_dd DESC LIMIT 1", (sc,)).fetchone()
        if ps and sp:
            ps[0] = dict(ps[0]); ps[0]["subst_price"], ps[0]["subst_dd"] = sp[0], sp[1]
    except Exception:  # noqa
        pass
    try:                                        # 2026-11-27: 3·6개월 결산 리츠 — 화면에 결산주기 안내(손익·현금흐름은 결산월 기준 12개월 누적으로 합산)
        sf = con.execute("SELECT fy_months FROM short_fy WHERE corp_code=?", (cc,)).fetchone()
    except Exception:  # noqa
        sf = None
    d = {
        "company": {**c, "adres": re.sub(r"&nbsp;?|\s+", " ", c.get("adres") or "").strip(), "fy_months": (sf[0] if sf else None)},   # DART 주소의 &nbsp 제거
        "audit": q(con, "SELECT bsns_year, adtor, adt_opinion, emphs_matter, core_adt_matter FROM audit_opinion WHERE corp_code=? ORDER BY bsns_year DESC LIMIT 3", cc),
        "review": _review(con, cc),
        "shareholders": _shareholders(con, cc),
        "minor": (q(con, "SELECT * FROM minor_shareholder WHERE corp_code=? ORDER BY bsns_year DESC LIMIT 1", cc) or [None])[0],
        "business": {"year": b.get("bsns_year"), "rcept_no": b.get("rcept_no"),
                     "dart_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={b['rcept_no']}" if b.get("rcept_no") else None,
                     "overview": (b.get("overview_text") or "")[:12000], "summary": json.loads(b["summary_json"]) if b.get("summary_json") else None},
        "kpi": kpi,
        "annual5": ann5,
        "fs_break": _fs_break(con, cc),
        "fs_memo": _fs_memo().get(c.get("stock_code")),
        "quarters": _quarters(con, cc),
        "major_reports": q(con, "SELECT rcept_no, rcept_dt, repror, report_resn, stkrt, stkrt_irds, ctr_stkqy, ctr_stkrt FROM major_report WHERE corp_code=? ORDER BY rcept_dt DESC LIMIT 12", cc),
        "price_summary": ps[0] if ps else None,
        "dividend": _dividend(con, cc, ps[0] if ps else None),
        "ibk_fin": _ibk_fin(con, cc, kpi),
        "brief": __import__("brief_extra").view(con, cc),   # 요약자료용 사진 주소·부문별 매출(2026-12-27)
        "fn_ai": _safe(lambda: q(con, "SELECT fs, nm, label, reason, quote, rcept_no FROM fn_ai WHERE corp_code=? AND reason IS NOT NULL AND (model LIKE '%|v2' OR model LIKE '%|v3')", cc)),   # v2(숫자·방향 대조 통과)만 — v1 표본 20사 결과는 오류가 많아 표시하지 않음(fn_ai.VER와 맞출 것)   # 2026-11-19 사용자 승인 ②: 주석 인용이 있는 변동 사유(Haiku)
        "notes_raw": _notes_raw(con, cc),
        "stale": _safe(lambda: __import__("health").stale_map(con).get(cc)),   # DART에 더 최신 정기보고서가 있는데 아직 반영 전(2026-12-30)
        "borrow_bd": _safe(lambda: _borrow_bd(con, cc)),
        "notes_struct": (lambda r: {"rcept_no": r[0]["rcept_no"], "report_nm": r[0]["report_nm"], **json.loads(r[0]["json"])} if r else None)(
            _safe_q(con, "SELECT rcept_no, report_nm, json FROM notes_struct WHERE corp_code=?", cc)),
        "valuation": None if _CUR else _valuation(kpi, ps[0] if ps else None),   # 외화 공시: 원화 시총과 섞이는 PER·EV/EBITDA 계산 안 함
        "currency": _CUR,
        "flags": None,   # 아래에서 채움
        "industry_pos": None,
        "prices": [[p["dt"], p["open"], p["high"], p["low"], p["close"], p["volume"]] for p in prices],
        "rating_text": b.get("rating_text"),
        "rating_summary": (lambda rs: {**rs[0], "summary": json.loads(rs[0]["summary_json"])} if rs else None)(
            q(con, "SELECT agency, disc_dt, grade, file_url, summary_json, summary_md FROM rating_summary WHERE corp_code=? AND COALESCE(grade,'') NOT IN ('취소','철회','WD','NR','-')", cc)),   # 등급취소 요약은 사용 안 함(사업보고서 요약/원문으로 대체)
        "ratings": _with_ifsr(con, cc, _safe_q(con, """SELECT r.agency, r.target_type, r.eval_kind, r.disc_dt, r.grade, r.watch, r.outlook, r.file_url, v.valid_to
                                   FROM credit_rating r LEFT JOIN rating_valid v ON v.file_url = r.file_url WHERE r.corp_code=? ORDER BY r.disc_dt DESC""", cc)
                   or q(con, "SELECT agency, target_type, eval_kind, disc_dt, grade, watch, outlook, file_url FROM credit_rating WHERE corp_code=? ORDER BY disc_dt DESC", cc)),   # valid_to: 평가서 기재 유효기간(2026-10-26)
        "events": q(con, "SELECT rcept_dt, flag, report_nm, rcept_no FROM disclosure_event WHERE corp_code=? ORDER BY rcept_dt DESC LIMIT 20", cc),
        "reports": q(con, """SELECT m.pub_dt, m.source, m.publisher, m.analyst, m.title, m.url, m.pdf_url, m.opinion, m.target_price, m.old_target_price,
                             a.forecast_json, a.valuation_json, a.points_json, a.risks_json, a.memo_md
                             FROM report_meta m LEFT JOIN report_analysis a ON a.report_id=m.id
                             WHERE m.stock_code=? ORDER BY m.pub_dt DESC LIMIT 20""", sc),
        "forecast_vs_actual": _fva(con, sc),
        "conv_bonds": [],
        "mezz_out": q(con, "SELECT * FROM mezz_outstanding WHERE corp_code=? ORDER BY kind, exprd_dd", cc),
        "mezz_chk": _safe(lambda: (q(con, "SELECT report_nm, at FROM mezz_checked WHERE corp_code=? AND report_nm LIKE ? ORDER BY rcept_no DESC LIMIT 1", cc, f"%#v{_mezz_ver()}") or [None])[0]),   # 2026-11-29 사용자('전환사채 잔액 없는 것도 봐야'): 현행 파서(v6 발행실적표·주석 폴백)로 점검한 것만 '점검 완료' — 구버전(#v5)은 2026 양식에서 표가 없어 헛점검이므로 '미점검'으로 둠
        "mezz_events": _safe(lambda: q(con, "SELECT rcept_no, rcept_dt, kind, round, amount, shares, price, remaining, report_nm FROM mezz_event WHERE corp_code=? ORDER BY rcept_dt DESC LIMIT 60", cc)),   # 아래 _mezz_now에서 원장 행과 합침
        "mezz_issue": _eb_target(con, c, q(con, "SELECT * FROM mezz_issue WHERE corp_code=? ORDER BY COALESCE(bddd, pymd, rcept_no) DESC", cc)),
        "audit_bonds": _safe(lambda: q(con, "SELECT rcept_no, kind, name, face_amt, remndr_amt, basis, maturity, rate, src, model, at FROM audit_mezz WHERE corp_code=? ORDER BY COALESCE(maturity,'9999'), kind, name", cc)) or [],   # 2026-12-06 3-2-1 일반사채·신종자본증권(감사보고서 주석 AI 추출)
        "review_points": _safe(lambda: (lambda r: {**json.loads(r[0]["json"]), "rcept_no": r[0]["rcept_no"]} if r else None)(_safe_q(con, "SELECT rcept_no, json FROM review_points WHERE corp_code=?", cc))),   # 2026-12-09 심사 포인트 시안
        "audit_bonds_chk": _safe(lambda: (q(con, "SELECT rcept_no, ok, n_items, tin, at FROM audit_mezz_log WHERE corp_code=? AND rcept_no<>''", cc) or [None])[0]),
        "news": q(con, "SELECT dt, title, source, url FROM news WHERE corp_code=? ORDER BY dt DESC LIMIT 60", cc),
        "peers": _peers(con, c, ps[0] if ps else None),
        "other_invest": q(con, """SELECT * FROM other_invest WHERE corp_code=? AND COALESCE(rcept_no,'')||bsns_year||COALESCE(reprt_code,'11011') =
                               (SELECT COALESCE(rcept_no,'')||bsns_year||COALESCE(reprt_code,'11011') FROM other_invest WHERE corp_code=?
                                ORDER BY COALESCE(rcept_no,'') DESC, bsns_year DESC, CASE COALESCE(reprt_code,'11011') WHEN '11014' THEN 3 WHEN '11012' THEN 2 WHEN '11013' THEN 1 ELSE 0 END DESC LIMIT 1)
                               ORDER BY trmend_book_amt DESC LIMIT 8""", cc, cc),   # 최신 보고서(접수번호 최대) 세트
    }
    try:
        __import__("mezz_ledger").attach(con, cc, d)         # 2026-12-30 사용자 '상환이력 로직 재구성': 보고서 잔액 → 오늘 기준 잔액(cur_*), 합계 d["mezz_now"]
    except Exception as e:  # noqa
        print("[site] mezz_now 실패", c.get("stock_code"), e); d["mezz_now"] = None
    # 2026-10-29 사용자 결정: 타사 보증부 등급(은행·계열사 지급보증·신용보강 사채·CP)은 대상회사 신용도가 아니므로 대표 등급·플래그·평가서 요약에서 제외(이력 표에는 '보증부'로 남김)
    _guar_pdf(con)
    mark_guar(d["ratings"] or [], (c.get("stock_code"), c.get("corp_code")))
    gfiles = {r.get("file_url") for r in d["ratings"] or [] if r["guar"] and r.get("file_url")}
    if d.get("rating_summary") and d["rating_summary"].get("file_url") in gfiles:
        d["rating_summary"] = None
    d["flags"] = _flags(c, kpi, d["price_summary"], d["audit"], d["events"], [r for r in d["ratings"] or [] if not r["guar"]])
    try:
        d["listing_risk"] = _listing_risk(c, kpi, prices, d["price_summary"], d["audit"], d.get("review"), d["events"], own_eq=_owner_equity(con, cc, [r["bsns_year"] for r in (kpi.get("CFS") or []) if r.get("kind") == "annual"])) if (c.get("market") or "").upper() in ("KOSPI", "KOSDAQ") else None
    except Exception as e:  # noqa
        print("[site] listing_risk 실패", c.get("stock_code"), e); d["listing_risk"] = None
    LR_IDX[c["stock_code"]] = d.get("listing_risk")
    try:   # 2026-11-20 일일 표본 검증(verify) 최근 결과 — 회사 화면 "표본 검증" 줄
        import verify as _vf
        d["verify"] = _vf.summary(con, cc)
    except Exception:  # noqa
        d["verify"] = None
    try:
        RT_UPD.extend((dt, c["corp_name"], c["stock_code"], ag, x, y, k) for dt, ag, x, y, k in _rt_changes(d["ratings"]))
    except Exception:  # noqa
        pass
    rv = d.get("review")
    if rv and rv.get("opinion") and not re.match(r"^\s*적정", rv["opinion"]):     # 반기·분기 검토의견 비적정 — 다음 연말 감사의견의 선행 신호
        d["flags"].insert(0, (f"{rv['period']} 검토의견 비적정", "red", f"{rv['bsns_year']} {rv['period']} {rv['opinion']} ({rv.get('adtor') or ''})"))
    halt = [r for r in prices[-60:] if r["close"] and not r["volume"] and r["open"] == r["high"] == r["low"] == r["close"]]   # 거래정지일(시·고·저 평탄화된 행)
    if prices and prices[-1] in halt:
        n = 0
        for r in reversed(prices):
            if r in halt: n += 1
            else: break
        d["flags"].insert(0, ("거래정지", "red", f"{prices[-n]['dt']}부터 {n}거래일 연속 거래 없음(종가 {prices[-1]['close']:,.0f}원 고정)"))
    _cur = lambda r: r.get("cur_amt") if d.get("mezz_now") else r["remndr_amt"]   # 2026-12-30 오늘 기준 잔액으로 판정(상환·전환이 끝난 사채로 경고가 뜨지 않게)
    cb_tot = sum(_cur(r) or 0 for r in d["mezz_out"] if r["kind"] != "종류주식" and not r.get("issuer"))   # 2026-11-29 실리콘투 RCS 3,000억: 종류주식은 자본이라 사채 잔액 플래그에서 제외
    ps0 = d["price_summary"] or {}
    if cb_tot and ps0.get("mcap") and cb_tot > ps0["mcap"] * 0.2:
        d["flags"].append(("CB·BW 잔액 > 시총 20%", "amber", f"잔액 {cb_tot/1e8:,.0f}억 / 시총 {ps0['mcap']/1e8:,.0f}억"))
    if ps0.get("close") and any((r["cv_prc"] or 0) > ps0["close"] * 1.5 and (_cur(r) or 0) > 0 and r["kind"] not in ("EB", "종류주식") and not r.get("issuer") for r in d["mezz_out"]):   # 2026-11-27 사용자: EB 교환가는 교환대상(타사 주식) 기준이라 발행사 주가와 비교하지 않음
        d["flags"].append(("전환가 > 주가×1.5 메자닌 보유", "amber", "전환 유인 낮음 → 조기상환(풋)·리픽싱 부담"))
    if ps0.get("close") and any((r["lw_prc"] or 0) and r["lw_prc"] < ps0["close"] * 0.8 and r["kind"] in ("CB", "BW") for r in d["mezz_issue"]):
        d["flags"].append(("리픽싱 최저가 < 주가×0.8", "amber", "하향 리픽싱 여지 → 희석 가능"))
    ind = (c.get("induty_code") or "")[:2]
    st = IND_STATS.get((c.get("market"), ind))
    rows = kpi.get("CFS") or kpi.get("OFS") or []
    ann = [r for r in rows if r.get("kind") == "annual"]
    if st and ann:
        last = ann[-1]
        d["industry_pos"] = {"ind": ind, "name": c.get("sector_krx"), "n": len(st["debt_ratio"]), "market": c.get("market"),
                             "debt_ratio": _rank(st["debt_ratio"], last.get("debt_ratio"), lower_better=True),
                             "op_margin": _rank(st["op_margin"], last.get("op_margin")),
                             "cur_ratio": _rank(st["cur_ratio"], last.get("cur_ratio")),
                             "borrow_dep": _rank(st["borrow_dep"], last.get("borrow_dep"), lower_better=True),
                             "net_margin": _rank(st.get("net_margin", []), last.get("net_margin")),
                             "borrow_op": _rank(st.get("borrow_op", []), last.get("borrow_op"), lower_better=True),
                             "mcap": _rank(st["mcap"], (d["price_summary"] or {}).get("mcap"))}
    return d


def _industry_stats(con):
    """(시장, KSIC 중분류)별 최근 연간 지표 분포 → 백분위 계산용 정렬 리스트"""
    rows = q(con, """SELECT c.corp_code, c.market, substr(c.induty_code,1,2) AS ind, k.debt_ratio, k.op_margin, k.cur_ratio, k.borrow_dep, k.net_margin, k.borrow_op
                     FROM company c JOIN fin_kpi k ON k.corp_code=c.corp_code AND k.reprt_code='11011'
                     AND k.fs_div=(SELECT CASE WHEN EXISTS(SELECT 1 FROM fin_kpi x WHERE x.corp_code=c.corp_code AND x.fs_div='CFS' AND x.reprt_code='11011') THEN 'CFS' ELSE 'OFS' END)
                     AND k.bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi y WHERE y.corp_code=c.corp_code AND y.reprt_code='11011')""")
    mc = {r["stock_code"]: r["mcap"] for r in q(con, "SELECT stock_code, mcap FROM price_summary ORDER BY asof")}   # 뒤(최신 asof)가 덮어씀
    code2stock = {r["corp_code"]: r["stock_code"] for r in q(con, "SELECT corp_code, stock_code FROM company")}
    stats = {}
    for r in rows:
        d = stats.setdefault((r["market"], r["ind"]), {"debt_ratio": [], "op_margin": [], "cur_ratio": [], "borrow_dep": [], "net_margin": [], "borrow_op": [], "mcap": []})
        for k in ("debt_ratio", "op_margin", "cur_ratio", "borrow_dep", "net_margin", "borrow_op"):
            if r[k] is not None:
                d[k].append(r[k])
        m = mc.get(code2stock.get(r["corp_code"]))
        if m:
            d["mcap"].append(m)
    for d in stats.values():
        for k in d:
            d[k].sort()
    return stats


def _rank(sorted_vals, v, lower_better=False):
    """같은 시장·업종 내 순위. 1위 = 가장 양호. 반환 {"rank", "n"} (모수 5 미만이면 None)"""
    if v is None or not sorted_vals or len(sorted_vals) < 5:
        return None
    import bisect
    n = len(sorted_vals)
    if lower_better:
        rank = bisect.bisect_left(sorted_vals, v) + 1          # 자기보다 작은 값의 수 + 1
    else:
        rank = (n - bisect.bisect_right(sorted_vals, v)) + 1   # 자기보다 큰 값의 수 + 1
    return {"rank": min(rank, n), "n": n, "v": v}


_RC_NM = {"11012": "반기", "11013": "1분기", "11014": "3분기"}


def _review(con, cc):
    """최근 분기·반기 검토의견(2026-10-26) — audit_review 없으면 None"""
    try:
        r = con.execute("""SELECT bsns_year, reprt_code, adtor, opinion FROM audit_review WHERE corp_code=? AND opinion IS NOT NULL
                           ORDER BY bsns_year DESC, CASE reprt_code WHEN '11014' THEN 3 WHEN '11012' THEN 2 ELSE 1 END DESC LIMIT 1""", (cc,)).fetchone()
    except Exception:  # noqa
        return None
    if not r:
        return None
    return {"bsns_year": r[0], "period": _RC_NM.get(r[1], r[1]), "adtor": r[2], "opinion": r[3]}


_CUR = None        # 2026-11-12: 현재 빌드 중인 회사의 재무 공시 통화(원화면 None)
FXC = {}           # corp_code → 원화 아닌 공시 통화


def _amt(v):
    """플래그 문구 금액: 원화는 억, 외화 공시는 원통화 백만(환율 가정 없음)"""
    if v is None:
        return "-"
    return f"{v / 1e6:,.1f}백만 {_CUR}" if _CUR else f"{v / 1e8:,.0f}억"


def _flags(c, kpi, ps, audit, events, ratings):
    """심사 1차 스크리닝 경고 플래그. (코드, 수준 red/amber, 설명)"""
    rows = kpi.get("CFS") or kpi.get("OFS") or []
    ann = [r for r in rows if r.get("kind") == "annual"]
    last = ann[-1] if ann else None
    latest = rows[-1] if rows else None
    out = []
    if last and last.get("capital") and last.get("equity") is not None:
        if last["equity"] < 0:
            out.append(("완전자본잠식", "red", f"자본총계 {_amt(last['equity'])}"))
        elif last["equity"] < last["capital"]:
            out.append(("부분자본잠식", "red", f"자본총계 {_amt(last['equity'])} < 자본금 {_amt(last['capital'])}"))
    if len(ann) >= 2 and all((r.get("op_income") or 0) < 0 for r in ann[-2:]):
        out.append(("연속 영업적자", "red" if (latest and (latest.get("op_income") or 0) < 0) else "amber", f"{ann[-2]['bsns_year']}~{ann[-1]['bsns_year']} 연간 영업적자"))
    elif last and (last.get("op_income") or 0) < 0:
        out.append(("최근 연간 영업적자", "amber", f"{last['bsns_year']} 영업이익 {_amt(last['op_income'])}"))
    if last and last.get("interest_cover") is not None and last["interest_cover"] < 1:
        out.append(("EBITDA/이자비용 < 1", "red", f"{last['interest_cover']}x" + ("(신종 분배금 포함)" if last.get("hybrid_dist") else "")))
    if last and last.get("debt_ratio") is not None and last["debt_ratio"] > 300:
        out.append(("부채비율 300% 초과", "amber", f"{last['debt_ratio']}%"))
    if last and last.get("cur_ratio") is not None and last["cur_ratio"] < 80:
        out.append(("유동비율 80% 미만", "amber", f"{last['cur_ratio']}%"))
    if last and last.get("cfo") is not None and last["cfo"] < 0 and (last.get("op_income") or 0) < 0:
        out.append(("영업CF·영업이익 동반 음수", "amber", f"영업CF {_amt(last['cfo'])}"))
    if audit:
        a = audit[0]
        op = a.get("adt_opinion") or ""
        if op and "적정" not in op or op.startswith("한정") or "부적정" in op or "거절" in op:
            out.append(("감사의견 비적정", "red", f"{a['bsns_year']} {op}"))
        if "계속기업" in (a.get("emphs_matter") or ""):
            out.append(("계속기업 불확실성 강조", "red", f"{a['bsns_year']} 감사보고서 강조사항"))
    st = c.get("sect_tp") or ""
    if "관리" in st or "환기" in st:
        out.append((st, "red", "KRX 소속부"))
    if ps:
        if ps.get("chg_1y") is not None and ps["chg_1y"] <= -50:
            out.append(("주가 1년 −50% 이하", "amber", f"{ps['chg_1y']}%"))
        if ps.get("mcap") and last and last.get("equity") and ps["mcap"] < last["equity"] * 0.5:
            out.append(("PBR 0.5배 미만", "amber", "시총 < 자본총계×0.5"))
    from datetime import date, timedelta
    cut = (date.today() - timedelta(days=365)).strftime("%Y%m%d")
    recent = [e for e in events if (e.get("rcept_dt") or "") >= cut]
    fund = [e for e in recent if e.get("flag") in ("유상증자", "CB", "BW", "EB")]
    if len(fund) >= 2:
        out.append(("1년 내 자금조달 공시 2건+", "amber", ", ".join(sorted({e['flag'] for e in fund}))))
    elif fund:
        out.append(("1년 내 자금조달 공시", "amber", fund[0]["flag"]))
    for f, lab in (("최대주주변경", "최대주주 변경"), ("횡령배임", "횡령·배임"), ("거래정지", "거래정지"), ("회생", "회생절차"), ("소송", "소송")):
        if any(e.get("flag") == f for e in recent):
            out.append((lab + " 공시(1년)", "red" if f != "소송" else "amber", ""))
    if ratings:
        cr = current_rating(ratings)
        g = (cr.get("grade") or "").strip() if cr else ""
        if g in ("D", "SD", "RD"):          # 부도 등급(중앙일보 2026-06 최종부도 사례)
            out.insert(0, ("신용등급 D (부도)", "red", f"{cr['agency']} {cr['disc_dt']} {cr.get('target_type') or ''}"))
        elif re.match(r"^C{1,3}([+-]|$)", g):
            out.insert(0, (f"신용등급 {g} (CCC 이하)", "red", f"{cr['agency']} {cr['disc_dt']}"))
        dg = _downgrades(ratings)       # 2026-11-13 사용자 '등급도 잘 모니터링': 최근 1년 같은 평가사·같은 등급체계에서 내려간 경우
        if dg:
            big = any(d[3] >= 2 for d in dg)
            out.insert(0, ("최근 1년 신용등급 하향" + (" (2노치+)" if big else ""), "red" if big else "amber",
                           " · ".join(f"{a} {g0}→{g1} ({dt[:4]}-{dt[4:6]}-{dt[6:]})" if len(dt) == 8 else f"{a} {g0}→{g1} ({dt})" for a, g0, g1, _n, dt in dg[:3])))
        r0 = ratings[0]
        if r0.get("watch") or (r0.get("outlook") and "부정" in r0["outlook"]):
            out.append(("등급전망 부정적/감시", "amber", f"{r0['agency']} {r0['grade']} {r0.get('outlook') or ''} {r0.get('watch') or ''}"))
    return out


_NOTES_SKIP = ("특수관계자", "계열회사", "매입채무", "제재", "위험관리")   # 위험관리 및 파생거래 절 제외(사용자 결정 2026-10-25)      # 3-1 원문 발췌에서 제외(사용자 결정 2026-10-23: 특수관계자·계열 불필요)
_NOTES_ORDER = ("차입금", "사채", "우발", "담보", "보증", "약정", "소송", "리스", "파생", "금융부채")


def _borrow_bd(con, cc):
    """3-1 차입금 현황(사용자 요청 2026-10-24): 재무상태표 계정으로 차입금·사채·리스 × 유동/비유동을 연간 3개년 + 최근 분기로.
    DART 호출 0 — fin_raw(BS) 재분류. 합계는 KPI 총차입금과 같은 규칙(financials.borrow_items)."""
    from financials import borrow_items
    out = {}
    acc = 12
    try:
        a = con.execute("SELECT acc_mt FROM company WHERE corp_code=?", (cc,)).fetchone()
        acc = int(a[0]) if a and a[0] else 12
    except Exception:  # noqa
        pass
    Q = {"11013": 1, "11012": 2, "11014": 3}
    def plabel(year, rc):
        if rc == "11011":
            return year
        mm = ((acc + 3 * Q.get(rc, 0) - 1) % 12) + 1
        yy = int(year) + (1 if (acc != 12 and mm <= acc) else 0)   # 2026-11-27: 비12월 결산은 사업연도 표기(시작 연도)와 기간말 연도가 다름 (8월 결산 FY2025 반기 = 2026.02)
        return f"{yy}.{mm:02d}"
    for fs in ("CFS", "OFS"):
        per = con.execute("""SELECT bsns_year, reprt_code, MAX(rcept_no) rc FROM fin_raw WHERE corp_code=? AND fs_div=? AND sj_div='BS'
                             GROUP BY bsns_year, reprt_code""", (cc, fs)).fetchall()
        if not per:
            continue
        ann = sorted([p for p in per if p[1] == "11011"], key=lambda p: p[0])[-3:]
        inter = sorted([p for p in per if p[1] != "11011"], key=lambda p: (p[0], Q.get(p[1], 0)))
        cols = ann + ([inter[-1]] if inter and (not ann or (inter[-1][0], 1) >= (ann[-1][0], 1)) else [])
        res = []
        for y, rc, rcept in cols:
            rows = [dict(r) for r in con.execute("SELECT corp_code, sj_div, account_id, account_nm, thstrm_amount, ord FROM fin_raw WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=?", (cc, fs, y, rc))]
            items = borrow_items(rows)
            if not items:
                continue
            agg = {}
            for it in items:
                k = "사채" if it["kind"] in ("일반사채", "CB", "BW", "EB", "CP") else it["kind"]
                c = it["cur"] or "미구분"
                agg.setdefault(k, {}); agg[k][c] = agg[k].get(c, 0) + it["amt"]
            cash = con.execute("SELECT cash, ebitda FROM fin_kpi WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=?", (cc, fs, y, rc)).fetchone()
            res.append({"label": plabel(y, rc), "year": y, "rc": rc, "rcept_no": rcept, "interim": rc != "11011",
                        "k": agg, "total": sum(i["amt"] for i in items), "cash": cash[0] if cash else None, "ebitda": cash[1] if cash else None,
                        "detail": [[i["nm"], i["kind"], i["cur"], i["amt"]] for i in items]})
        if res:
            out[fs] = res
    return out or None


def _notes_raw(con, cc, per_sec=7000, total=30000):
    """notes_latest → 절별 발췌 — 비용 0.
    v2(notes_j, 표 구조 보존)가 있으면 [{t, g, fs, blocks:[{p}|{tbl:{unit,rows}}]}], 없으면 평문 [{t, g, b}].
    g: 'debt'(3-1) | 'mezz'(3-2) | 'asset'(표시 안 함, 상각비 추출용). 특수관계자·계열·매입채무·제재 절은 제외(사용자 결정 2026-10-23)."""
    try:
        r = con.execute("SELECT rcept_no, report_nm, notes_z, notes_j FROM notes_latest WHERE corp_code=?", (cc,)).fetchone()
    except Exception:  # noqa
        try:
            r = con.execute("SELECT rcept_no, report_nm, notes_z, NULL AS notes_j FROM notes_latest WHERE corp_code=?", (cc,)).fetchone()
        except Exception:  # noqa
            return None
    if not r:
        return None
    from common import ztext
    def grp(t):
        tt = t.replace(" ", "")
        if any(k in tt for k in _NOTES_SKIP):
            return None
        if "파생" in tt and not re.search(r"전환사채|신주인수권|교환사채|전환우선주|상환전환|복합금융", tt):
            return None                      # 파생금융상품 절은 표시 안 함(사용자 결정 2026-10-26: 메자닌 칸만 남김)
        if re.search(r"전환사채|신주인수권|교환사채|전환우선주|상환전환|복합금융", tt):
            return "mezz"
        if re.search(r"유형자산|무형자산|사용권자산|투자부동산|현금흐름", tt):
            return "asset"
        return "debt"
    def pri(t):
        tt = t.replace(" ", "")
        return next((i for i, k in enumerate(_NOTES_ORDER) if k in tt), 99)
    if r["notes_j"]:
        try:
            secs = json.loads(ztext(r["notes_j"]) or "[]")
        except Exception:  # noqa
            secs = []
        out, used, trunc = [], 0, False
        # 연결 주석 우선, 같은 제목의 별도 절은 뒤에(둘 다 표시 — 제목에 [연결]/[별도] 표기)
        items = []
        for sc in secs:
            g = grp(sc.get("t", ""))
            if not g or g == "asset":
                continue
            items.append((0 if sc.get("fs") in (None, "CFS") else 1, pri(sc["t"]), sc, g))
        items.sort(key=lambda x: (x[0], x[1]))
        for _, _, sc, g in items:
            if used >= total:
                trunc = True; break
            blocks, size = [], 0
            for b in sc.get("blocks", []):
                if "p" in b:
                    txt = b["p"][:2500]; blocks.append({"p": txt}); size += len(txt)
                else:
                    rows = b["tbl"]["rows"][:40]
                    if len(b["tbl"]["rows"]) > 40:
                        trunc = True
                    blocks.append({"tbl": {"unit": b["tbl"].get("unit", 1), "rows": rows}}); size += sum(len(" ".join(x)) for x in rows)
                if size > per_sec:
                    trunc = True; break
            t = sc["t"] + ("" if re.search(r"\((연결|별도)\)", sc["t"]) else " [별도]" if sc.get("fs") == "OFS" else " [연결]" if sc.get("fs") == "CFS" else "")   # 제목에 (연결)/(별도)가 있으면 꼬리표 생략
            out.append({"t": t, "g": g, "fs": sc.get("fs"), "blocks": blocks}); used += size
        return {"rcept_no": r["rcept_no"], "report_nm": r["report_nm"], "sections": out, "truncated": trunc, "v": 2} if out else None
    if not r["notes_z"]:
        return None
    txt = ztext(r["notes_z"]) or ""
    secs = []
    for part in txt.split("\n### ")[0:]:
        part = part[4:] if part.startswith("### ") else part
        t, _, b = part.partition("\n")
        t = t.strip(); b = b.strip()
        g = grp(t) if t else None
        if not t or not b or not g or g == "asset":
            continue
        secs.append((pri(t), t, b, g))
    secs.sort(key=lambda x: x[0])
    out, used, trunc = [], 0, False
    for _, t, b, g in secs:
        if used >= total:
            trunc = True; break
        if len(b) > per_sec:
            b = b[:per_sec] + " …(이하 생략)"; trunc = True
        out.append({"t": t, "b": b, "g": g}); used += len(b)
    return {"rcept_no": r["rcept_no"], "report_nm": r["report_nm"], "sections": out, "truncated": trunc} if out else None


def _site_meta(con, index):
    """상단 기준·출처 띠용 집계(실패해도 빌드는 계속)"""
    m = {}
    def one(sql, *a):
        try:
            r = con.execute(sql, a).fetchone(); return r[0] if r else None
        except Exception:  # noqa
            return None
    try:
        m["by_market"] = {}
        for it in index:
            m["by_market"][it.get("market") or "-"] = m["by_market"].get(it.get("market") or "-", 0) + 1
        m["delisted"] = sum(1 for it in index if it.get("delisted"))
    except Exception:  # noqa
        pass
    m["fin_annual"] = one("SELECT COUNT(DISTINCT corp_code) FROM fin_kpi WHERE reprt_code='11011' AND (revenue IS NOT NULL OR total_assets IS NOT NULL)")
    m["fin_year"] = one("SELECT MAX(bsns_year) FROM fin_kpi WHERE reprt_code='11011'")
    m["fin_q"] = one("SELECT COUNT(*) FROM (SELECT corp_code FROM fin_cum_ok GROUP BY corp_code HAVING COUNT(*)>=10)")
    try:
        lq = con.execute("""SELECT bsns_year, reprt_code, COUNT(DISTINCT corp_code) n FROM fin_kpi WHERE reprt_code<>'11011'
                            GROUP BY 1,2 HAVING n>=100 ORDER BY 1 DESC,
                            CASE reprt_code WHEN '11014' THEN 3 WHEN '11012' THEN 2 ELSE 1 END DESC LIMIT 1""").fetchone()
        if lq:
            m["latest_q"] = lq[0] + "." + {"11013": "03", "11012": "06", "11014": "09"}.get(lq[1], "")
    except Exception:  # noqa
        pass
    m["rated"] = sum(1 for i in index if i.get("rating") or i.get("rt_sub")) if index else one("SELECT COUNT(DISTINCT corp_code) FROM credit_rating")   # 2026-11-18: 보증부 등급만 있는 회사는 등급보유에서 제외(대표 등급과 같은 기준)
    m["rating_asof"] = one("SELECT MAX(disc_dt) FROM credit_rating")
    m["subst_dd"] = one("SELECT MAX(trd_dd) FROM subst_price") or one("SELECT MAX(subst_dd) FROM price_summary")
    m["mezz"] = one("SELECT COUNT(DISTINCT corp_code) FROM mezz_outstanding") or one("SELECT COUNT(DISTINCT corp_code) FROM mezzanine")
    m["disc_asof"] = one("SELECT MAX(rcept_dt) FROM disclosure_event")
    return {k: v for k, v in m.items() if v is not None}


def _is_cancel(r):
    return bool(re.search(r"취소|철회|WD|^NR$", (r.get("grade") or "") + " " + (r.get("eval_kind") or "")))


_SUB_RE = re.compile(r"신종자본|후순위|조건부자본|영구채|하이브리드")
_SHORT_RE = re.compile(r"기업어음|단기사채|CP|전단채")


_GUAR_RE = re.compile(r"(?<!무)보증|신용보강|지급확약|담보부")
_ISSUE_RE = re.compile(r"제\s*(\d+(?:\s*-\s*\d+)?)\s*(?:\([^)]*\))?\s*회")


def _guar(r):
    """타사 보증부 등급인지: 평가대상 종류에 '보증'(무보증 제외)·'신용보강'·'지급확약'·'담보부'가 있으면 True — 예: '제57(ORIX 지급보증)회 외 금융채', '보증사채'
    2026-11-18: 담보부사채(자산·보증 담보) 등급도 회사 신용도가 아님(이랜드리테일 KAMCO 보증 담보부사채 AAA)"""
    return bool(_GUAR_RE.search(r.get("target_type") or ""))


def _issue_no(r):
    m = _ISSUE_RE.search(r.get("target_type") or "")
    return re.sub(r"\s", "", m.group(1)) if m else None


def _guar_manual():
    """rating_guar_manual.json — 평가대상 이름에 보증 표시가 없지만 실제로는 타사 보증 기준인 등급(사용자 확인분).
    2026-11-18 사용자: NICE인프라 기업어음 A1은 신한은행 보증 기준 등급(공시 평가대상은 '기업어음'뿐이라 자동 판별 불가)"""
    try:
        return {k: v for k, v in json.loads((ROOT / "rating_guar_manual.json").read_text(encoding="utf-8")).items() if not k.startswith("_")}
    except Exception:  # noqa  파일 없음
        return {}


_GUAR_MANUAL = _guar_manual()
_GUAR_PDF = None
_GUAR_PDF_NOT = re.compile(r"보증\s*제공\s*자료|사채\s*\(\s*보증\s*\)\s*는")


def _guar_pdf(con):
    """rating_guar(평가서 본문 스캔, 2026-11-18) — {(corp_code, 평가사): (공시일, 근거 문맥)}: 그 평가사의 최신 단기 평가서 개요에 보증 표기가 있는 경우"""
    global _GUAR_PDF
    if _GUAR_PDF is None:
        _GUAR_PDF = {}
        try:
            for cc, ag, dt, sn in con.execute("SELECT corp_code, agency, disc_dt, strong_snip FROM rating_guar WHERE strong=1 AND agency IS NOT NULL"):
                if _GUAR_PDF_NOT.search(sn or ""):      # 2026-11-18 v2 점검: 한국금융지주('…CP에 대해 지급보증 제공자료') = 보증 제공자, 아이엠캐피탈('무보증사채(보증)는 …지급보증이 감안') = 사채만 보증부
                    continue
                if (cc, ag) not in _GUAR_PDF or dt > _GUAR_PDF[(cc, ag)][0]:
                    _GUAR_PDF[(cc, ag)] = (dt, re.sub(r"\s+", " ", sn or "").strip()[:120])
        except Exception:  # noqa  표 없음(스캔 전)
            pass
    return _GUAR_PDF


def mark_guar(ratings, codes=()):
    """보증부 표시. 2026-11-18 사용자 지적(이랜드리테일): 같은 회차를 한 평가사는 '제124-1회(한국자산관리공사 지급보증) 담보부사채',
    다른 평가사는 '제124-1회 일반사채'로 공시해 뒤쪽이 대표 등급 AAA로 잡힘 → 한 곳이라도 보증부로 적힌 회차는 같은 회차 전부 보증부로
    codes: 종목코드·고유번호 — rating_guar_manual.json에 있으면 지정한 평가대상(정규식)을 보증부로"""
    for r in ratings:
        r["guar"] = _guar(r)
    gno = {_issue_no(r) for r in ratings if r["guar"]} - {None}
    for r in ratings:
        if not r["guar"] and _issue_no(r) in gno:
            r["guar"] = True
    for (cc, ag), (dt, sn) in (_GUAR_PDF or {}).items():   # 평가서 본문에 보증 표기 → 그 평가사의 그 날짜까지 단기(CP·전단채) 등급 전부 보증부
        if cc not in codes:
            continue
        for r in ratings:
            if r.get("agency") == ag and re.search(r"기업어음|단기사채", r.get("target_type") or "") and (r.get("disc_dt") or "") <= dt and not r.get("guar"):
                r["guar"] = True
                r["guar_note"] = f"평가서 본문 보증 표기(자동 판독): …{sn}…"
    for k in codes:
        m = _GUAR_MANUAL.get(k or "")
        if not m:
            continue
        for r in ratings:
            if re.search(m.get("target") or ".", r.get("target_type") or "") and (not m.get("agency") or r.get("agency") in m["agency"]):
                r["guar"] = True
                r["guar_note"] = m.get("note")
    return ratings


def _cls(r):
    """평가대상 분류(2026-10-28 한화투자증권: 신종자본증권 A가 대표, 만기 ELB '취소'가 장기 AA- 취소로 표시되던 문제)
    ① 기업신용평가 → issuer ② 신종자본·후순위·조건부자본 → sub(선순위보다 낮게 매겨지는 노칭 등급) ③ CP·전단채 → short
    ④ 그 밖의 사채(회사채·금융채·파생결합사채) → senior ⑤ 나머지 → other"""
    t = r.get("target_type") or ""
    if "기업신용평가" in t or "보험금지급능력" in t:   # 2026-12-16 사용자(생명·화재보험사 등재): 보험사의 본등급은 보험금지급능력평가(IFSR) — 후순위·신종 등급이 뱃지에 오르던 문제
        return "issuer"
    if _SHORT_RE.search(t):
        return "short"
    if _SUB_RE.search(t):
        return "sub"
    if re.search(r"사채|금융채|채권", t):
        return "senior"
    return "other"


def _is_long(r):
    return _cls(r) in ("issuer", "senior", "sub")


def _tkey(r):
    return (r.get("agency") or "", re.sub(r"\s+", "", r.get("target_type") or ""))


def _issue_cancelled(r, cancels):
    """같은 평가사·같은 평가대상(같은 회차)에 그 뒤 취소 공시가 있으면 True — 만기상환된 개별 사채(ELB·DLB 등)의 등급 취소"""
    k = _tkey(r)
    return any(_tkey(c) == k and (c.get("disc_dt") or "") >= (r.get("disc_dt") or "") for c in cancels)


def rating_status(ratings, today=None):
    """대표 등급의 유효 상태(2026-10-25 사용자 요청: 유효 등급 없는 회사는 회사명 옆 등급 오른쪽에 '취소'·'유효기간 만료' 표시).
    ① 대표 등급과 같은 종류(장기/단기)에서 그 뒤 '취소·철회' 공시가 있으면 → 등급 취소
    ② 대표 등급 공시일로부터 1년 넘게 새 공시가 없으면 → 유효기간 만료(추정 — 신용평가 유효기간은 통상 1년, 정확한 기한은 평가서 기재)"""
    from datetime import date, datetime
    cur = current_rating(ratings)
    today = today or date.today()
    cancels = [r for r in ratings if _is_cancel(r)]
    if cur:
        # 회사 단위 취소로 보는 경우: 대표 등급과 같은 평가대상(같은 회차)이 취소됐거나, 기업신용평가가 취소됐을 때만 — 다른 회차 사채의 만기 취소는 무시(2026-10-28)
        same = [r for r in cancels if (_tkey(r) == _tkey(cur) or (_cls(r) == "issuer" and _cls(cur) == "issuer")) and (r.get("disc_dt") or "") >= (cur.get("disc_dt") or "")]
        if same:
            return {"kind": "cancel", "label": "등급 취소", "date": same[0]["disc_dt"], "tip": f"{same[0]['agency']} {same[0]['disc_dt']} {same[0].get('target_type') or ''} 등급 취소 공시"}
        if cur.get("valid_to") and (cur["valid_to"][:10] > (cur.get("disc_dt") or "")[:10]):   # 평가서에 기재된 유효기간이 있으면 그 날짜로 판단(2026-10-26 씨제이포디플렉스 CP 6개월)
            # 2026-10-31 전수 점검: 롯데캐피탈 제509-1회 금융채(공시 10-29)의 valid_to가 10-27로 공시일보다 앞 → '만료'로 오판돼 CP A2+가 대표가 됨. 공시일 이전 유효기간은 무시
            try:
                vt = datetime.strptime(cur["valid_to"][:10], "%Y-%m-%d").date()
                if today > vt:
                    return {"kind": "expired", "label": "유효기간 만료", "date": cur["valid_to"], "tip": f"평가서 기재 유효기간 {cur['valid_to']} 경과 · 새 평가 공시 없음"}
                return None
            except Exception:  # noqa
                pass
        try:
            dd = datetime.strptime(cur["disc_dt"][:10], "%Y-%m-%d").date()
            if (today - dd).days > 365:
                return {"kind": "expired", "label": "유효기간 만료", "date": cur["disc_dt"], "tip": f"최근 공시 {cur['disc_dt']} 후 1년 경과 · 새 평가 공시 없음(유효기간 통상 1년, 정확한 기한은 평가서 확인)"}
        except Exception:  # noqa
            pass
    elif [c for c in cancels if _cls(c) != "sub"]:
        c0 = [c for c in cancels if _cls(c) != "sub"][0]
        return {"kind": "cancel", "label": "등급 취소", "date": c0["disc_dt"], "tip": f"{c0['agency']} {c0['disc_dt']} 등급 취소 공시"}
    return None


def rating_view(ratings, today=None):
    """화면용 대표 등급(2026-10-26 효성화학: 장기 BBB는 만료인데 단기 A3가 유효 → 'BBB 만료'만 보여 착오).
    장기 등급이 만료·취소이고 유효한 단기 등급(CP·전단채)이 있으면 단기 등급을 대표로, 만료된 장기 등급은 보조 표시(aux)로."""
    cur = current_rating(ratings)
    st = rating_status(ratings, today)
    # 2026-10-31 전수 점검: 콘텐트리중앙 — CP·전단채가 2026-06~07 B+→D(부도)인데 대표는 2026-01 일반사채 BBB-(장기 우선 규칙).
    # 대표 등급보다 뒤에 공시된 무보증 등급이 D·C(부도·채무불이행 수준)이면 그 등급을 대표로 하고 상태를 '부도'로 표시 — 심사 DB에서 가장 먼저 보여야 할 정보
    dflt = [r for r in ratings if not _is_cancel(r) and _cls(r) != "sub" and re.fullmatch(r"(D|C)", (r.get("grade") or "").strip())
            and "정정" not in (r.get("eval_kind") or "")]
    if dflt and (not cur or (dflt[0].get("disc_dt") or "") > (cur.get("disc_dt") or "")):
        d0 = dflt[0]
        aux = ({"grade": cur.get("grade"), "label": f"{re.sub(r'\s+', '', cur.get('target_type') or '')} {cur.get('disc_dt')}", "date": cur.get("disc_dt"), "kind": "pre_default",
                "tip": f"부도 등급 전 마지막 대표 등급: {cur.get('agency')} {cur.get('disc_dt')} {cur.get('target_type') or ''} {cur.get('grade')}"} if cur else None)
        return d0, {"kind": "default", "label": "부도·채무불이행", "date": d0.get("disc_dt"),
                    "tip": f"{d0.get('agency')} {d0.get('disc_dt')} {d0.get('target_type') or ''} {d0.get('eval_kind') or ''} 등급 {d0.get('grade')}"}, aux
    if not cur:                                   # 본등급(선순위·단기) 공시가 없고 신종자본·후순위 등급만 있으면 → 대표 없음 + 참고 표시(본등급 아님)
        cancels = [r for r in ratings if _is_cancel(r)]
        subs = [r for r in ratings if _cls(r) == "sub" and not _is_cancel(r) and not _issue_cancelled(r, cancels)]
        if subs:
            s = subs[0]
            return None, st, {"kind": "sub", "grade": s.get("grade"), "label": re.sub(r"\s+", "", s.get("target_type") or ""), "date": s.get("disc_dt"),
                              "tip": f"{s.get('agency')} {s.get('disc_dt')} {s.get('target_type') or ''} — 신종자본·후순위 등급은 본등급보다 1~2노치 낮게 매겨져 대표 등급으로 쓰지 않음"}
        return None, st, None
    if st and _is_long(cur):
        shorts = [r for r in ratings if _cls(r) == "short"]
        s0 = current_rating(shorts)
        aux = {"grade": cur.get("grade"), "label": st["label"], "date": st.get("date"), "kind": st["kind"], "tip": st.get("tip")}
        if s0 and not _is_cancel(s0):
            s_st = rating_status(shorts, today)
            if not s_st:
                return s0, None, aux
            if (s0.get("disc_dt") or "") > (cur.get("disc_dt") or ""):   # 둘 다 만료면 더 최근 평가(단기)를 대표로 — 씨제이포디플렉스 A3-(~2026.06.30) 만료가 보이도록(2026-10-26)
                return s0, s_st, aux
    return cur, st, None


_GL = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-", "CCC+", "CCC", "CCC-", "CC", "C", "D"]
_GS = ["A1", "A2+", "A2", "A2-", "A3+", "A3", "A3-", "B+", "B", "B-", "C", "D"]


LR_IDX = {}   # 상장유지 위험(2026-11-19): 종목코드 → listing_risk (목록 뱃지용)
RT_UPD = []   # 업데이트 소식(2026-11-18 사용자): 최근 14일 신용등급 변동 [(공시일, 회사, 종목코드, 평가사, 이전, 이후, 방향)]


def _rt_changes(ratings, days=14):
    """최근 days일 공시 중 같은 평가사·같은 등급체계(장기/단기)·보증 아닌 평가의 등급 변동(상향/하향/신규)"""
    from datetime import date, timedelta
    cut = (date.today() - timedelta(days=days)).isoformat()
    last, out = {}, []
    for r in sorted(ratings or [], key=lambda x: str(x.get("disc_dt") or "")):
        tt = r.get("target_type") or ""
        if r.get("guar") or "신종" in tt or "후순위" in tt or "파생" in tt or "정정" in (r.get("eval_kind") or "") or "평가서 기재" in (r.get("eval_kind") or ""):
            continue
        g = (r.get("grade") or "").strip().split(" ")[0]
        short = bool(re.search(r"기업어음|전자단기|단기사채|CP", tt))
        sc = _GS if short else _GL
        if g not in sc:
            continue
        k = (r.get("agency"), short)
        v = len(sc) - sc.index(g)
        dt = str(r.get("disc_dt") or "")[:10]
        # 2026-12-03 사용자 '등급전망 하향도 포함되나': 장기 등급의 전망(긍정적/안정적/부정적)·감시(상향검토/하향검토) 변화도 변동으로 — 등급이 같아도 전망이 내려가면 '전망하향'
        ol = _ol_score(r.get("outlook"), r.get("watch")) if not short else None
        olab = (("감시 " + str(r.get("watch")).strip()) if r.get("watch") else (str(r.get("outlook") or "").strip() or None)) if not short else None
        if dt >= cut:
            if k not in last:
                out.append((dt, r.get("agency"), None, g, "신규"))
            elif v != last[k][0]:
                out.append((dt, r.get("agency"), last[k][1], g, "상향" if v > last[k][0] else "하향"))
            elif ol is not None and last[k][2] is not None and ol != last[k][2]:
                out.append((dt, r.get("agency"), f"{g} {last[k][3]}", f"{g} {olab}", "전망상향" if ol > last[k][2] else "전망하향"))
        last[k] = (v, g, ol if ol is not None else (last[k][2] if k in last else None), olab if ol is not None else (last[k][3] if k in last else None))
    return out


def _ol_score(outlook, watch):
    """등급전망·감시 → 점수(높을수록 좋음). 둘 다 없으면 None(비교 불가). 상향검토 3 > 긍정적 2 > 안정적 1 > 부정적 0 > 하향검토 -1, 유동적·불확실은 0.5"""
    w = str(watch or "").strip()
    if w:
        if "상향" in w: return 3
        if "하향" in w: return -1
        if "불확실" in w or "유동" in w: return 0.5
    o = str(outlook or "").strip()
    if not o: return None
    if "긍정" in o: return 2
    if "안정" in o: return 1
    if "부정" in o: return 0
    if "유동" in o or "불확실" in o: return 0.5
    return None


def mark_seen(con):
    """회사별 처음 수록된 날. 사이트 빌드는 DB 업로드 뒤에 돌아 여기서만 적으면 남지 않으므로, 밤 작업(catchup)도 저장 전에 부름(2026-12-31)"""
    from datetime import date
    con.execute("CREATE TABLE IF NOT EXISTS company_seen (corp_code TEXT PRIMARY KEY, first_seen TEXT)")
    ccs = [r[0] for r in con.execute("SELECT corp_code FROM company")]
    if not con.execute("SELECT 1 FROM company_seen LIMIT 1").fetchone():      # 첫 빌드: 기존 회사는 기준선(신규로 표시하지 않음)
        con.executemany("INSERT OR IGNORE INTO company_seen VALUES (?, '2000-01-01')", [(cc,) for cc in ccs])
    con.executemany("INSERT OR IGNORE INTO company_seen VALUES (?, ?)", [(cc, date.today().isoformat()) for cc in ccs])
    con.commit()


def _updates(con, index, days=14):
    """data/updates.json — 날짜별 업데이트 소식: 기능·수정(updates_manual.json) + 새 정기보고서 반영 + 신용등급 변동 + 신규 수록 회사"""
    from datetime import date, timedelta
    names = {i["code"]: i["name"] for i in index}
    by_cc = {}
    for r in con.execute("SELECT corp_code, stock_code FROM company"):
        by_cc[r[0]] = r[1]
    today = date.today()
    cut = (today - timedelta(days=days)).isoformat()
    out = {}
    def day(d):
        return out.setdefault(d, {"date": d, "notes": [], "reports": {}, "ratings": [], "new": []})
    try:
        man = json.loads((ROOT / "updates_manual.json").read_text(encoding="utf-8"))
        for m in man:
            if m.get("date", "") >= cut:
                day(m["date"])["notes"].append(m.get("text", ""))
    except Exception as e:  # noqa
        print("[site] updates_manual.json 없음/오류:", e)
    try:
        for cc, dt, rc in con.execute("SELECT corp_code, substr(done_at,1,10), reprt_code FROM periodic_new WHERE status='반영' AND done_at >= ?", (cut,)):
            sc = by_cc.get(cc)
            if sc in names:
                k = {"11013": "1분기", "11012": "반기", "11014": "3분기", "11011": "사업"}.get(rc, rc)
                day(dt)["reports"].setdefault(k, []).append([sc, names[sc]])
    except Exception as e:  # noqa
        print("[site] 업데이트 소식 — 정기보고서 집계 실패:", e)
    for dt, nm, sc, ag, a, b, kind in RT_UPD:
        if dt >= cut:
            day(dt)["ratings"].append({"code": sc, "name": nm, "agency": ag, "from": a, "to": b, "kind": kind})
    try:
        mark_seen(con)
        for cc, dt in con.execute("SELECT corp_code, first_seen FROM company_seen WHERE first_seen >= ?", (cut,)):
            sc = by_cc.get(cc)
            if sc in names:
                day(dt)["new"].append([sc, names[sc]])
    except Exception as e:  # noqa
        print("[site] 업데이트 소식 — 신규 수록 집계 실패:", e)
    try:                                       # 2026-12-31: 밤 작업 단계가 사흘 넘게 밀리면 업데이트 소식 맨 위에도 알림
        import night
        for st, n, w in night.alerts(con):
            day(today.isoformat())["notes"].insert(0, f"점검 필요: 밤 작업의 '{night.LABEL.get(st, st)}' 단계가 {n}일째 못 돌았습니다({night.WHY.get(w, w)})")
    except Exception as e:  # noqa
        print("[site] 업데이트 소식 — 밤 작업 알림 실패:", e)
    rows = []
    for d in sorted(out, reverse=True):
        x = out[d]
        if not (x["notes"] or x["reports"] or x["ratings"] or x["new"]):
            continue
        x["ratings"].sort(key=lambda r: ({"하향": 0, "전망하향": 1, "상향": 2, "전망상향": 3, "신규": 4}.get(r["kind"], 5), r["name"]))
        rows.append(x)
    (SITE / "data" / "updates.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"[site] 업데이트 소식 {len(rows)}일치 · 등급 변동 {sum(len(x['ratings']) for x in rows)}건 · 신규 수록 {sum(len(x['new']) for x in rows)}사", flush=True)
    return rows[0]["date"] if rows else None


_SKIP_NM = re.compile(r"합계|소계|총계|^자산$|^부채$|^자본$|^유동자산$|^비유동자산$|^유동부채$|^비유동부채$|자본과부채|부채와자본|자본및부채|부채및자본|^총자산$|^총부채$|^총자본$|공정가치$|현재가치$|할인발행차금|할증발행차금|상환할증금|전환권조정|신주인수권조정|사채발행비|^총액$|^순액$|^소계$")   # 2026-12-03 전수점검: 사외적립자산의공정가치·확정급여채무의현재가치·…의유동성대체부분·전환사채할인발행차금은 주석 수준 구성요소 → 세부 표에서 제외   # 2026-12-02 INVENI: '총자산'이 유동자산 세부로, '총부채'가 비유동부채 세부로 들어감
_EQ_NM = re.compile(r"자본금|자본잉여금|이익잉여금|결손금|기타자본|자본조정|기타포괄손익누계|자기주식|주식발행초과금|비지배지분|지배기업|신종자본증권|자본구성요소|재평가잉여금|적립금|잉여금|총자본|지배주주|소유주지분|주주지분|지배지분|자본총계|불입자본|납입자본|전환권대가|신주인수권대가")   # 2026-12-03 전수점검: 기타불입자본이 비유동자산 묶음 계정으로, 전환권대가가 유동자산으로 들어가던 27사·8사   # 2026-12-02 INVENI: 재평가잉여금·기타법정적립금이 유동부채로 / 금융사: 지배주주지분이 부채총계 세부로 들어감   # 별도 재무제표에서 자본 항목이 비유동자산 뒤에 붙는 표 → 자산·부채 그룹에서 제외(2026-11-19)


_IBK_SYN = [{"순확정급여부채", "확정급여부채", "퇴직급여충당부채", "퇴직급여채무", "확정급여채무", "순확정급여채무"},
            {"관계기업투자", "지분법을사용하여회계처리하는관계기업투자", "관계기업및공동기업투자", "지분법적용투자주식", "지분법적용투자지분", "관계기업에대한투자자산", "관계기업투자주식", "관계기업및공동기업에대한투자자산"},
            {"매출채권및기타채권", "매출채권", "매출채권및기타유동채권", "유동매출채권"}, {"매입채무및기타채무", "매입채무", "매입채무및기타유동채무", "유동매입채무"},
            {"유동성장기부채", "유동성장기차입금"}, {"유동차입금및비유동차입금(사채포함)의유동성대체부분", "단기차입금및장기차입금(사채포함)의유동성대체부분", "유동차입금및비유동차입금의유동성대체부분", "단기차입금및장기차입금의유동성대체부분", "단기차입금및유동성장기차입금"},   # 2026-12-21 초록뱀미디어: 보고서마다 XBRL 표준 라벨이 달라 연간 열이 '-'
            {"이연법인세부채", "이연법인세부채(비유동)"}, {"사용권자산", "리스사용권자산"}, {"무형자산", "무형자산및영업권", "영업권이외의무형자산"}]   # 2026-11-23


def _ibk_fin(con, cc, kpi):
    """당사 양식 재무현황(체크리스트 ⑥, 2026-11-18 사용자): 재무현황 표와 같은 기간(연간 2개년 + 전년 동기 + 최근 분기, 분기 없으면 연간 3개년)에 대해
    재무상태표 원문(fin_raw BS)에서 유동자산·비유동자산·유동부채·비유동부채별 규모 큰 계정을 뽑는다(최근 기간 기준 상위 4개, 그룹 합계의 1% 미만 제외·최소 2개). 전년 대비 유의미한 변동 각주는 화면(index.html ibkNotes)에서 계산.
    계정 그룹은 XBRL 순번(ord)으로 판정: 소계(유동자산 등)가 세부보다 앞에 오는 표(헤더 선행)와 뒤에 오는 표 모두 처리(financials.borrow_items와 같은 규칙)"""
    from financials import _norm_nm
    out = {}
    for fs, rows in (kpi or {}).items():
        if not rows:
            continue
        per = []
        for r in rows:
            bs = [dict(x) for x in con.execute("SELECT account_nm, thstrm_amount AS v, frmtrm_amount AS pv, ord FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div='BS' AND thstrm_amount IS NOT NULL ORDER BY ord",
                                              (cc, r["bsns_year"], r["reprt_code"], fs))]
            for x in bs:
                x["nm"] = _norm_nm(x["account_nm"])
            HDR = {"유동자산": "ca", "비유동자산": "nca", "자산총계": "ta", "자산": "ta", "자산합계": "ta", "유동부채": "cl", "비유동부채": "ncl", "부채총계": "tl", "부채": "tl", "부채합계": "tl",
                   "자본": "eq", "자본총계": "eq", "자본합계": "eq", "지배기업소유주지분": "eq", "지배기업의소유주에게귀속되는자본": "eq"}
            hdrs = sorted(((x["ord"], HDR[x["nm"]]) for x in bs if x["nm"] in HDR and x["ord"] is not None), key=lambda t: t[0])
            o_items = [x["ord"] for x in bs if x["nm"] not in HDR and x["ord"] is not None and not _SKIP_NM.search(x["nm"])]
            hdr_first = bool(hdrs) and bool(o_items) and hdrs[0][0] < min(o_items)      # 첫 행이 소계(헤더)면 헤더 선행형, 아니면 소계 후행형
            nocur = not any(k in ("ca", "cl") for _, k in hdrs)                           # 유동·비유동 구분 없는 표(은행·보험·여전사 등) → 자산·부채 바로 아래 주요 계정
            allow = ("ta", "tl") if nocur else ("ca", "nca", "cl", "ncl")
            def grp(x):
                """2026-11-19: 바로 앞(헤더 선행) 또는 바로 뒤(소계 후행)의 소계 행으로 그룹 판정 — CJ CGV처럼 자산총계 순번이 비유동자산보다 앞에 오는 표도 처리"""
                oo = x["ord"]
                if oo is None or _SKIP_NM.search(x["nm"]) or x["nm"] in HDR or _EQ_NM.search(x["nm"]):
                    return None
                if hdr_first:
                    prev = [k for o, k in hdrs if o < oo]
                    k = prev[-1] if prev else None
                else:
                    nxt = [k for o, k in hdrs if o > oo]
                    k = nxt[0] if nxt else None
                if k not in allow:
                    return None
                # 2026-12-02 INVENI(015360): 순번이 표시 순서와 달라 현금·유동매출채권이 비유동자산에, 유동성사채·단기사채가 비유동부채에 들어감 → 계정명 접두로 유동/비유동 교정
                nm = x["nm"]
                if not nocur:
                    if re.match(r"^(유동|단기|당기법인세|현금및현금성|현금)", nm) or re.search(r"유동성(장기|사채|리스)", nm):   # 2026-12-03 전수점검: '당기' 접두가 당기손익-공정가치측정금융자산(비유동)까지 유동으로 밀어 넣음 → 당기법인세로 한정
                        k = "ca" if k in ("ca", "nca") else "cl"
                    elif re.match(r"^(비유동|장기)", nm) or re.search(r"(종속|관계|공동)기업|투자부동산|^유형자산|^무형자산|영업권|사용권자산|이연법인세", nm):
                        k = "nca" if k in ("ca", "nca") else "ncl"
                # 2026-12-21 사용자(초록뱀미디어 '부채에 차입금 내역이 빠져 있다'): XBRL 표준 계정 '유동차입금및비유동차입금(사채포함)의유동성대체부분'은
                #   유동부채의 실제 차입금 행인데 12-03 규칙('…유동성대체' 전부 제외)에 걸려 빠졌음 → 유동부채에 있을 때만 남기고(비유동 쪽 차감 행·음수는 아래에서 제외)
                if "유동성대체" in nm and k != "cl":
                    return None
                return k
            items, prev = {}, {}   # prev: 같은 보고서의 전기(frmtrm) 금액 — 연간 보고서면 전년말(2026-11-23: 전년 보고서와 계정명이 달라 N/A가 나던 것 보완)
            tot = {"ca": r.get("cur_assets"), "nca": (r["total_assets"] - r["cur_assets"]) if r.get("total_assets") and r.get("cur_assets") else None,
                   "cl": r.get("cur_liab"), "ncl": (r["total_liab"] - r["cur_liab"]) if r.get("total_liab") and r.get("cur_liab") else None,
                   "ta": r.get("total_assets"), "tl": r.get("total_liab")}
            for x in bs:
                g = grp(x)
                if g and x["v"] is not None and tot.get(g) and abs(x["v"]) > abs(tot[g]) * 1.0001:   # 2026-12-02: 그룹 합계보다 큰 세부 계정은 잘못 들어온 소계/총계 → 제외
                    continue
                if g and x["v"] is not None and x["v"] < 0 and "유동성대체" in x["nm"]:   # 2026-12-21: 차감 표시(음수) 행은 구성요소
                    continue
                if g and x["v"] is not None:   # 2026-11-23: 0원 행도 보존(N/A가 아니라 '-'로 표시)
                    items.setdefault(g, {})
                    if x["nm"] not in items[g]:
                        items[g][x["nm"]] = x["v"]
                        if x.get("pv"): prev.setdefault(g, {})[x["nm"]] = x["pv"]
            per.append({"label": r.get("label"), "kind": r.get("kind"), "items": items, "prev": prev, "tot": tot, "nocur": nocur, "year": r.get("bsns_year")})
        if not per:
            continue
        last = per[-1]
        nocur = all(p["nocur"] for p in per)
        GK = ("ta", "tl") if nocur else ("ca", "nca", "cl", "ncl")
        pick = {}
        for g in GK:
            cand = sorted(last["items"].get(g, {}).items(), key=lambda kv: -abs(kv[1]))
            if not cand:      # 최근 분기 BS가 없으면(감사보고서만 등) 그 앞 기간에서
                for pp in reversed(per[:-1]):
                    cand = sorted(pp["items"].get(g, {}).items(), key=lambda kv: -abs(kv[1]))
                    if cand: break
            T = last["tot"].get(g) or (cand[0][1] if cand else 0)
            chosen = []
            for nm, v in cand:
                if len(chosen) >= (6 if nocur else 4): break          # 2026-11-19 사용자: 유동·비유동 각 그룹 비중 큰 4개 고정(금융사 자산·부채는 6개)
                if len(chosen) >= 2 and T and abs(v) < 0.01 * abs(T): break   # 1% 미만 잔챙이만 제외
                chosen.append(nm)
            pick[g] = chosen
        cols = [{"label": p["label"], "kind": p["kind"]} for p in per]
        def _val(i, g, nm):
            """기간 i의 그룹 g에서 계정 nm 값. 2026-11-23 사용자 'APS N/A가 왜 이렇게 많아': 보고서마다 계정명이 달라(매출채권↔유동매출채권, 무형자산↔무형자산및영업권) 같은 계정이 N/A로 나오던 것을
            ① 정확히 같은 이름 → ② 유동/비유동 접두·순액 표기를 뗀 이름이 같거나 한쪽이 다른 쪽을 포함(그룹 안에서 유일할 때만) → ③ 연간 열이면 다음 연간 보고서의 전기(frmtrm) 금액 순으로 채움"""
            p = per[i]; d = p["items"].get(g, {})
            if nm in d: return d[nm]
            for syn in _IBK_SYN:   # 동의 계정(표본 80사 N/A 상위: 순확정급여부채↔퇴직급여충당부채, 관계기업투자 표기 차이 등)
                if nm in syn:
                    hit = [k for k in d if k in syn]
                    if len(hit) == 1: return d[hit[0]]
                    break
            rx = lambda t: re.sub(r"^(유동|비유동|당기|장기|단기)?|\(순액\)|\(순\)|순액|및기타", "", t)
            key = rx(nm)
            if len(key) >= 4:
                hit = [k for k in d if rx(k) == key] or [k for k in d if len(rx(k)) >= 4 and not k.startswith("기타") and not nm.startswith("기타") and (key in rx(k) or rx(k) in key)]
                if len(hit) == 1: return d[hit[0]]
            if p["kind"] == "annual":
                for q in per[i + 1:]:
                    if q["kind"] == "annual" and q.get("year") and p.get("year") and int(q["year"]) == int(p["year"]) + 1:
                        pv = q["prev"].get(g, {}).get(nm)
                        if pv: return pv
                        break
            return None
        # 2026-12-02 사용자(에이치에스효성): 상품(재고자산 하위)·건설중인자산(유형자산 하위)·당좌자산(유동자산 소계)이 같은 단계로 보여 합산 착시 → 하위계정은 lv 2(한 단 더 들여쓰기), 소계는 note
        _CHILD = {"재고자산": r"^(상품|제품|반제품|재공품|원재료|부재료|저장품|미착품|미착상품|용지|완성건물|미완성|건설용지|완성주택|미완성공사|완성공사|분양용지|건설중인주택)",
                  "유형자산": r"^(토지|건물|구축물|기계장치|차량운반구|공구와기구|공구|기구|비품|건설중인자산|선박|항공기|시설장치|임차자산개량|기타의유형자산|기타유형자산|코스|금형|공기구|리스임대주택|임대주택|골프장|설비|장치|집기|사용권자산을제외한|인테리어|금융리스자산|시설물|리스자산|기구비품)",   # 2026-12-03 전수점검: 골프장 '코스' 34사, 금형·공기구비품·리스임대주택
                  "무형자산": r"^(영업권|산업재산권|개발비|소프트웨어|회원권|라이선스|고객관계|기타의무형자산)",
                  "매출채권": r"^(받을어음|외상매출금)", "매입채무": r"^(지급어음|외상매입금)",
                  # 2026-12-04 사용자(대한토지신탁 '계정 정비'): 금융·신탁사 묶음 계정 — 차입부채 ⊃ 차입금·사채(사채는 차입금의 하위가 아님), 대출채권 ⊃ 신탁계정대·대여금(충당금 차감 전 총액이라 상위보다 클 수 있음),
                  #   현금및예치금 ⊃ 현금및현금성자산·예치금, 유가증권 ⊃ 당기손익·기타포괄·상각후원가 금융자산. 차입금 규칙보다 앞에 두어 사채가 먼저 차입부채에 붙게 한다.
                  "차입부채": r"(차입금|사채)", "예수부채": r"(예수금|예금|적금|부금)", "대출채권": r"(대출|할인어음|팩토링|신용카드채권|신탁계정대|대여금)",
                  "현금및예치금": r"^(현금및현금성자산|예치금|현금)", "유가증권": r"(당기손익|기타포괄|상각후원가|공정가치측정|채무증권|지분증권|매도가능|만기보유)",
                  "차입금": r"^(단기차입금|장기차입금|유동성장기차입금|사채|유동성사채)",   # 2026-12-03 2차 스캔: 저축은행 대출채권 ⊃ 일반자금대출·종합통장대출   # 2026-12-03 전수점검: 은행·저축은행 자산·부채 표
                  "및기타": r"(매입채무|미지급|선수|초과청구|리스부채|예수|미수|선급|대여|보증금|매출채권)"}   # 매입채무및기타유동채무 ⊃ 단기미지급금·단기선수금·초과청구공사, 매출채권및기타채권 ⊃ 매출채권·미수수익
        # 2026-12-02 사용자(에이치에스효성 2차): 미수금은 당좌자산(소계) 안, 임차보증금은 기타비유동자산 안인데 같은 단에 놓여 합이 그룹 합계를 넘음.
        #   이 묶음 계정들은 회사마다 포함 범위가 달라(에코프로는 이연법인세자산이 기타비유동자산 밖의 독립 행) 이름만으로 단정하지 않고,
        #   1단 합이 그룹 합계를 넘을 때만(아래 폴백) 우선 후보로 쓴다.
        _SOFT = {"당좌자산": r"(^현금|^단기금융|^단기투자|매출채권|미수금|미수수익|^선급|단기대여|^당기손익|^당기법인세|기타유동금융|^유동금융|기타당좌|단기매매|부가세대급금|^주임종)",
                 "기타비유동자산": r"(보증금|장기대여|장기미수|장기선급)", "투자자산": r"(보증금|장기대여|장기금융|장기투자|매도가능|상각후원가|지분법)",
                 "기타유동자산": r"(선급|미수수익|단기대여)", "기타비유동부채": r"(장기선수|장기미지급|충당부채)", "기타유동부채": r"(선수금|미지급|예수금|충당부채)"}
        _SUBTOT = {"당좌자산": "유동자산 소계(재고 제외)", "투자자산": "비유동자산 소계", "기타비유동자산": None}
        _CONTAINER = re.compile(r"^(기타|당좌|투자자산)")
        _NOT_IN = {"당좌자산": r"재고|상품|제품|용지|유형|무형|기계|건물|토지|투자부동산|사용권|영업권|종속|관계|투자자산|주택",   # 당좌자산(=유동자산−재고)에 재고·유형이 들어갈 수 없음
                   "투자자산": r"유형|무형|기계|건물|토지|사용권|재고|영업권|비품|차량|코스|기타비유동자산", "기타": r"유형자산$|무형자산$|^투자자산$|^당좌자산$"}
        def _lv(g, nm):
            names = set(pick.get(g, []))
            for parent, rx in _CHILD.items():
                if parent == "및기타":
                    if re.search(rx, nm) and "및기타" not in nm:
                        P = [o for o in names if "및기타" in o and o != nm and (re.search(r"(매입채무|미지급|선수|초과청구|리스부채|예수)", nm) and "채무" in o or re.search(r"(미수|매출채권|선급|대여|보증금)", nm) and "채권" in o)]
                        if P: return 2, P[0]
                    continue
                if (re.match(rx, nm) if parent not in ("차입부채", "예수부채", "대출채권", "유가증권") else re.search(rx, nm)) and any(parent in o and o != nm for o in names):
                    return 2, next(o for o in names if parent in o and o != nm)
            return 1, None
        groups = {}
        for g in ("ca", "nca", "cl", "ncl") + (("ta", "tl") if nocur else ()):
            its = []
            for nm in pick.get(g, []):
                lv, parent = _lv(g, nm)
                it = {"nm": nm, "v": [_val(i, g, nm) for i in range(len(per))]}
                if lv == 2:
                    it["lv"] = 2; it["parent"] = parent
                    pv = [_val(i, g, parent) for i in range(len(per))]
                    if any(a is not None and b is not None and abs(b) > abs(a) * 1.001 for a, b in zip(pv, it["v"])):
                        it["note"] = f"{parent}의 구성 항목 — 충당금·현재가치할인 등 차감 전 총액이라 상위({parent}, 순액)보다 클 수 있음"
                if nm in _SUBTOT and _SUBTOT[nm]: it["note"] = _SUBTOT[nm]
                its.append(it)
            # 2026-12-02: 이름 규칙이 못 잡은 포함 관계 — 마지막 기간 기준 1단 항목 합이 그룹 합계를 넘으면, 작은 항목부터 더 큰 1단 항목(기타·당좌·투자자산 같은 묶음 계정 우선) 아래로 내린다.
            #   값은 바꾸지 않고 들여쓰기·표시만 바꾸며 note에 근거를 남긴다. 합이 맞아떨어지거나 후보가 없으면 중단.
            groups_tot = [p["tot"].get(g) for p in per]
            li = len(per) - 1
            tl = groups_tot[li] if li >= 0 else None
            def _lv1sum():   # 부호 그대로 합산(퇴직연금운용자산 같은 차감 계정이 있어 절대값 합은 쓰면 안 됨 — 에이치에스효성 비유동부채에서 오판)
                return sum((x["v"][li] or 0) for x in its if x.get("lv", 1) == 1 and x["v"][li] is not None)
            guard = 0
            while tl and tl > 0 and _lv1sum() > tl * 1.005 and guard < 4:
                guard += 1
                l1 = [x for x in its if x.get("lv", 1) == 1 and x["v"][li] is not None and x["v"][li] > 0]
                if len(l1) < 2: break
                pair = None
                for x in l1:   # ① 이름 규칙(묶음 계정 + 그 안에 흔히 드는 계정)이 맞는 쌍
                    for parent, rx in _SOFT.items():
                        if re.search(rx, x["nm"]):
                            P = [y for y in l1 if y is not x and parent in y["nm"] and y["v"][li] >= x["v"][li]]
                            if P: pair = (x, P[0]); break
                    if pair: break
                if not pair:   # ② 가장 작은 항목을, 모든 기간에서 그보다 큰 묶음 계정(기타·당좌·투자자산 우선) 아래로 — 단 그 묶음에 들어갈 수 없는 계정(재고→당좌 등)·묶음끼리는 금지
                    def _ok(child, pnt):
                        if _CONTAINER.match(child["nm"]) and _CONTAINER.match(pnt["nm"]): return False
                        for key, rx in _NOT_IN.items():
                            if key in pnt["nm"] and re.search(rx, child["nm"]): return False
                        return True
                    l1s = sorted(l1, key=lambda x: x["v"][li])
                    for child in l1s:
                        cands = [x for x in l1 if x is not child and x["v"][li] >= child["v"][li] and _CONTAINER.match(x["nm"]) and _ok(child, x)
                                 and all((a is None or b is None or a >= b) for a, b in zip(x["v"], child["v"]))]
                        if cands:
                            cands.sort(key=lambda x: x["v"][li]); pair = (child, cands[0]); break
                    if not pair: break   # 묶음 계정이 없으면 추정하지 않고 그대로 둔다(아래 over 플래그로 경고)
                c, pnt = pair
                c["lv"] = 2; c["parent"] = pnt["nm"]; c["note"] = f"{pnt['nm']}에 포함된 것으로 표시 — 1단 항목 합이 그룹 합계를 넘어 하위로 내림(금액 불변)"
            # 2026-12-04: 하위 항목이 상위보다 큰 경우(신탁계정대 > 대출채권) 금액순 정렬 때문에 상위보다 먼저 놓임 → 상위 바로 뒤로 재배열
            by_parent = {}
            for x in its:
                if x.get("lv") == 2: by_parent.setdefault(x.get("parent"), []).append(x)
            ordered = []
            for x in its:
                if x.get("lv") == 2: continue
                ordered.append(x); ordered.extend(by_parent.pop(x["nm"], []))
            for rest in by_parent.values(): ordered.extend(rest)   # 상위가 표에 없는 하위(있을 수 없지만 안전)
            its = ordered
            G = {"total": groups_tot, "items": its}
            if tl and tl > 0 and _lv1sum() > tl * 1.005:   # 2026-12-03 전수점검: 규칙으로 못 푼 초과(766사) → 숨기지 말고 표에 경고
                G["over"] = round(_lv1sum() / tl, 3)
            groups[g] = G
        base = {k: [r.get(k) for r in rows] for k in ("total_assets", "total_liab", "equity", "capital", "borrowings", "cash", "revenue", "op_income", "ebitda", "int_exp", "int_src", "hybrid_dist", "hybrid_eq", "hybrid_src", "hybrid_note", "net_income", "cfo")}
        out[fs] = {"cols": cols, "groups": groups, "base": base, "nocur": nocur}   # nocur: 유동·비유동 구분 없는 표(금융사) → 자산·부채 주요 계정(ta/tl)
    return out or None


_MGMT_RULES = None


def _mgmt_rules():
    global _MGMT_RULES
    if _MGMT_RULES is None:
        try:
            _MGMT_RULES = json.loads((ROOT / "mgmt_rules.json").read_text(encoding="utf-8"))
        except Exception as e:  # noqa
            print("[site] mgmt_rules.json 없음/오류:", e); _MGMT_RULES = {}
    return _MGMT_RULES


def _rule_at(lst, day, nxt=False):
    """적용일자별 기준 목록에서 day에 적용되는 값(nxt=True면 그 다음 단계)"""
    cur = [x for x in (lst or []) if x["from"] <= day]
    fut = [x for x in (lst or []) if x["from"] > day]
    if nxt:
        return fut[0] if fut else None
    return cur[-1] if cur else None


def _lr_compact(lr):
    if not lr:
        return None
    o = lr.get("official") or {}
    out = {}
    if o.get("mgmt"): out["m"] = 1
    if o.get("review") and o["review"].get("status") != "종료": out["r"] = o["review"]["status"]
    if o.get("caution"): out["c"] = 1
    if o.get("mgmt_warn") and not o.get("mgmt"): out["u"] = o["mgmt_warn"].get("dt") or 1     # 거래소 '관리종목 지정 우려' 공시(최근 150일)
    if lr.get("own") == "위험": out["w"] = "위험"                                              # 2026-11-19 실측 710사 → 목록 뱃지는 자체 판정 '위험'만('주의' 417사는 회사 화면에서만)
    return out or None


_OWN_EQ_NM = re.compile(r"^지배(기업|회사|주주)(의)?(소유주|소유지분|주주|소유주지분)?(에게|에)?(귀속되는|귀속)?(자본|지분)?(합계|총계)?$")


def _owner_equity(con, cc, years):
    """연결 재무상태표의 지배기업 소유주지분(사업보고서, 연도별) — 거래소 기준: 자본잠식·자기자본·법차손은 연결 재무제표, 자기자본은 비지배지분 제외.
    연도를 지정해 기본키 앞부분(corp_code, bsns_year, reprt_code, fs_div, sj_div)으로 바로 찾는다 — 회사 전체 행을 훑는 조회를 넣은 실행은 수집·빌드 단계가 8분 → 20분 이상으로 늘었다(2026-11-19)."""
    out = {}
    for y in years:
        try:
            for nm, aid, amt in con.execute("""SELECT account_nm, account_id, thstrm_amount FROM fin_raw
                    WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div='CFS' AND sj_div='BS' AND thstrm_amount IS NOT NULL""", (cc, str(y))):
                if aid == "ifrs-full_EquityAttributableToOwnersOfParent" or _OWN_EQ_NM.match(re.sub(r"\s", "", nm or "")):
                    out.setdefault(str(y), amt)
        except Exception:  # noqa
            pass
    return out


def _listing_risk(c, kpi, prices, ps, audit, review, events, own_eq=None):
    """상장유지 위험 분석(2026-11-19 사용자·GPT 의견 반영): ① 공식 상태(KRX 소속부·거래소공시) ② 요건별 자체 판정(mgmt_rules.json)
    ③ 시총·주가는 기준 미달 연속 거래일 수 ④ 연도별 추세. 공식(관리종목·실질심사·환기)과 자체 추정(위험·주의)을 분리해 표시한다.
    적용 재무제표(거래소 2026.2 결산 유의사항): 매출액 = 별도(지주회사는 연결) / 자본잠식·자기자본·법차손 = 연결(지배지분, 종속회사 없으면 개별).
    법차손은 기술성장기업 유예(신규상장 사업연도 포함 3개 사업연도 미적용) 반영. 리츠·인프라펀드·스팩은 일반 요건 대상이 아니라 공식 상태만.
    (2026-11-19 실측: 전 항목 별도 기준이던 때 '요건 미달' 117사 중 법차손 25사가 대부분 기술성장기업 유예 대상·지주회사 별도 매출 등 오판)
    반환 {official:{mgmt,caution,review:{status,dt,title,rcept_no}}, level, items:[{k,label,value,judge,note}], trend:[...], asof}"""
    from datetime import date, timedelta
    mkt = (c.get("market") or "").upper()
    R = _mgmt_rules().get(mkt)
    today = date.today().isoformat()
    st = c.get("sect_tp") or ""
    if "SPAC" in st.upper() or re.search(r"스팩|기업인수목적", c.get("corp_name") or ""):
        R = None                                  # 2026-11-19 실측: 스팩 72사가 전부 시총·매출 '위험' — 스팩은 매출·시총 요건 적용 대상이 아님(공식 상태만 표시)
    elif re.search(r"(?<!메)리츠|부동산투자회사|인프라투융자|인프라$|선박투자", c.get("corp_name") or ""):
        R = None                                  # 리츠·인프라펀드: 결산기가 6개월이고 매출 요건이 달라 일반 기준으로 판정하면 오판(NH프라임리츠 반기 매출 40억 → '위험') — 공식 상태만
    off = {"mgmt": "관리종목" in st, "caution": "환기" in st, "review": None}
    cut = (date.today() - timedelta(days=400)).strftime("%Y%m%d")
    rv = sorted([e for e in events or [] if e.get("flag") == "실질심사" and (e.get("rcept_dt") or "") >= cut], key=lambda e: e.get("rcept_dt") or "")
    if rv:
        e = rv[-1]; t = (e.get("report_nm") or "").replace(" ", "")
        status = "종료" if re.search(r"해제|미해당|제외|종료|상장유지|유지결정|미진행", t) else "검토 중" if "대상여부" in t or "사유발생" in t else "심사 중"   # 2026-11-19 '절차 미진행 안내'는 심사로 가지 않은 것 → 종료
        off["review"] = {"status": status, "dt": e.get("rcept_dt"), "title": (e.get("report_nm") or "").strip(), "rcept_no": e.get("rcept_no")}
    # 2026-11-19 실측: 제목에 '관리종목'이 들어간 거래소공시 대부분이 '지정 우려 안내·투자유의안내·해제·미진행'이라 그대로 쓰면 오지정 94사.
    # 코스닥은 KRX 소속부(관리종목(소속부없음))가 공식 상태 → 공시로는 지정하지 않는다. 소속부가 없는 시장(코스피)만 '관리종목지정' 공시 중 우려·예고·해제·미진행·내부결산을 뺀 최신 건으로 판단.
    mg = sorted([e for e in events or [] if e.get("flag") == "관리종목" and (e.get("rcept_dt") or "") >= cut], key=lambda e: e.get("rcept_dt") or "")
    def _mt(e):
        return (e.get("report_nm") or "").replace(" ", "")
    if not off["mgmt"] and mkt != "KOSDAQ":
        fin = [e for e in mg if re.search(r"관리종목(지정|해제)", _mt(e)) and not re.search(r"우려|예고|미진행|내부결산|유의|사유발생|안내\(.*가능", _mt(e))]
        if fin and "해제" not in _mt(fin[-1]):
            off["mgmt"] = True
    wcut = (date.today() - timedelta(days=150)).strftime("%Y%m%d")   # 우려 예고 → 90일 안에 지정 여부가 갈리므로 150일 지난 예고는 뱃지에서 제외
    warn = [e for e in mg if re.search(r"우려|예고|내부결산|사유발생", _mt(e)) and "해제" not in _mt(e) and (e.get("rcept_dt") or "") >= wcut]
    off["mgmt_warn"] = ({"dt": warn[-1].get("rcept_dt"), "title": (warn[-1].get("report_nm") or "").strip(), "rcept_no": warn[-1].get("rcept_no")} if warn and not off["mgmt"] else None)   # 거래소의 '지정 우려' 공시(공식 지정은 아님)
    items, trend = [], []
    if not R:
        return {"official": off, "level": "관리종목" if off["mgmt"] else ("실질심사" if off["review"] and off["review"]["status"] != "종료" else ("환기종목" if off["caution"] else None)), "items": items, "trend": trend, "asof": today, "rules": None}
    rows = kpi.get("OFS") or kpi.get("CFS") or []
    basis = "별도" if kpi.get("OFS") else "연결"
    ann = [r for r in rows if r.get("kind") == "annual"]
    last = ann[-1] if ann else None
    cons = bool([r for r in (kpi.get("CFS") or []) if r.get("kind") == "annual"])     # 연결 재무제표 작성 법인(연간 연결 행이 있을 때)
    ann_c = [r for r in (kpi.get("CFS") or rows) if r.get("kind") == "annual"] or ann      # 자본잠식·자기자본·법차손 판정 행(연결 우선, 연결에 연간 행이 없으면 별도 — 알지노믹스: 연결은 분기만)
    last_c = ann_c[-1] if ann_c else None
    hold = str(c.get("induty_code") or "").startswith("64992")                       # 지주회사(KSIC 64992): 매출액은 연결 기준
    def eq_of(r):                                 # 연결이면 지배기업 소유주지분(비지배지분 제외), 못 찾으면 연결 자본총계
        v = (own_eq or {}).get(str(r.get("bsns_year"))) if cons else None
        return v if v is not None else r.get("equity")
    eq_lab = ("연결 지배지분" if (cons and last_c and (own_eq or {}).get(str(last_c.get("bsns_year"))) is not None) else "연결 자본총계(비지배지분 포함)" if cons else "별도")
    basis = f"매출액 {'연결(지주회사)' if (hold and cons) else basis} · 자본·손실 {'연결' if cons else basis}"
    def add(k, label, value, judge, note=""):
        items.append({"k": k, "label": label, "value": value, "judge": judge, "note": note})
    # ① 시가총액 · 주가(연속 거래일)
    mc = _rule_at(R.get("mcap"), today); mc_n = _rule_at(R.get("mcap"), today, nxt=True)
    pr = _rule_at(R.get("price"), today)
    sh = ps.get("shares_out") if ps else None
    daily = [r for r in (prices or []) if r.get("close")][-250:]
    rs0 = R.get("streak_reset") if R.get("streak_reset", "9999") <= today else None   # 2026-12-18 개정 제2524호 부칙: 2027-01-01부터 시총·주가 미달 연속일수 처음부터
    def streak(fn):
        n = 0
        for r in reversed(daily):
            if rs0 and str(r.get("dt") or "") < rs0: break
            if fn(r): n += 1
            else: break
        return n
    rc = R.get("recover") if (R.get("recover") or {}).get("from", "9999") <= today else None
    rs_note = (f" · {R['streak_reset'][:4]}.{R['streak_reset'][5:7]}.{R['streak_reset'][8:]}부터 연속일수 처음부터 재산정(개정 제2524호)") if (R.get("streak_reset") and not rs0) else ""
    rc_note = (f" · 지정 후 {rc['window']}거래일 안에 기준 이상 {rc['consec']}일 연속·누적 {rc['cum']}일이면 해제") if rc else ""
    if ps and ps.get("mcap") and mc:
        m = ps["mcap"]; need = mc["min"]
        n = streak(lambda r: sh and r["close"] * sh < need) if sh else 0
        j = "red" if (m < need and n >= R.get("mcap_watch_days", 20)) else "amber" if (m < need or m < need * 1.2) else "ok"
        # 2026-12-02 거래소 개정 예고(27.1.1 시행 예정): 시총 미달이어도 최근 사업연도 법인세차감전이익이 코스닥 10억·코스피 30억 이상이면 제외
        pe = R.get("mcap_profit_exempt") or {}
        pt = ((last_c or last) or {}).get("pretax")   # 법차손 판정과 같은 행(연결 우선)
        pnote = ""
        if pe and pt is not None:
            on = str(pe.get("from", "")) <= today
            if pt >= pe["pretax_min"]:
                pnote = f" · 법인세차감전계속사업이익 {pt/1e8:,.0f}억 ≥ {pe['pretax_min']/1e8:,.0f}억 → {'시총 미달 연속일수 산정 제외' if on else pe['from'][:7].replace('-', '.') + '부터 시총 미달 연속일수 산정 제외(개정 제2524호)'}"
                if on and j != "ok":
                    j = "ok"
        add("mcap", "시가총액", f"{m/1e8:,.0f}억", j, f"기준 {need/1e8:,.0f}억" + (f" · 미달 {n}거래일 연속(지정 {R.get('mcap_days',30)}일)" if m < need else "") + (f" · {mc_n['from'][:4]}년부터 {mc_n['min']/1e8:,.0f}억" if mc_n else "") + pnote + (rs_note if m < need else "") + (rc_note if off["mgmt"] else ""))
    if ps and ps.get("close") and pr:
        pc = ps["close"]; n = streak(lambda r: r["close"] < pr["min"])
        add("price", "주가", f"{pc:,.0f}원", "red" if (pc < pr["min"] and n >= R.get("mcap_watch_days", 20)) else "amber" if pc < pr["min"] * 1.2 else "ok",
            f"기준 {pr['min']:,}원(동전주)" + (f" · 미달 {n}거래일 연속" if pc < pr["min"] else "") + (rs_note if pc < pr["min"] else "") + (rc_note if off["mgmt"] else ""))
    # 2026-12-18 사용자 요청: 개정 제2524호 부칙 경과조치 참고 표시(공식 상태는 KRX 소속부 그대로, 자동 해제하지 않음)
    tr = R.get("transition") or {}
    if off["mgmt"] and tr and today <= tr.get("show_until", ""):
        why = " ".join(_mt(e) for e in mg)
        ann25 = [r for r in ann_c if str(r.get("bsns_year")) == tr.get("fy")]
        pt25 = ann25[-1].get("pretax") if ann25 else None
        pmin = (R.get("mcap_profit_exempt") or {}).get("pretax_min", 0)
        d1 = tr.get("first_day", "")
        if "시가총액" in why:
            if pt25 is not None and pt25 >= pmin:
                add("amend_mcap", "개정 부칙(시총)", f"{pt25/1e8:,.0f}억", "info",
                    f"지정 사유가 시총 미달이면 {d1} 지정 해제 예상: {tr['fy']} 사업연도 법인세비용차감전계속사업이익 ≥ {pmin/1e8:,.0f}억(부칙 제2조② 단서). 다른 지정 사유가 있으면 그 사유로는 지정 유지 · 공식 상태는 거래소 소속부 기준")
            else:
                add("amend_mcap", "개정 부칙(시총)", "-" if pt25 is None else f"{pt25/1e8:,.0f}억", "info",
                    f"지정 사유가 시총 미달이면 {d1}부터 개정규정상 지정으로 간주(부칙 제2조②) — 회복 120거래일 안에 기준 이상 연속 10일·누적 30일. 종전 시총 미달 상장폐지 사유는 2027.01.01부터 효력 상실(④)"
                    + (f" · {tr['fy']} 사업연도 법인세비용차감전계속사업이익 {pt25/1e8:,.0f}억 < {pmin/1e8:,.0f}억" if pt25 is not None else f" · {tr['fy']} 사업연도 연간 재무 없음"))
        if "주가" in why or "1,000원" in why:
            add("amend_price", "개정 부칙(주가)", "-", "info",
                f"지정 사유가 주가 미달이면 {d1}부터 개정규정상 지정으로 간주(부칙 제3조②) — 회복 120거래일 안에 1,000원 이상 연속 10일·누적 30일. 종전 주가 미달 상장폐지 사유는 2027.01.01부터 효력 상실(④). 이익 예외는 주가에 미적용")
    # ② 매출액(별도 최근 사업연도)
    rr = _rule_at(R.get("revenue"), today); rr_n = _rule_at(R.get("revenue"), today, nxt=True)
    rlast, rbasis = (last_c, "연결·지주회사") if (hold and cons and last_c) else (last, "별도" if kpi.get("OFS") else "연결")
    if rlast and rlast.get("revenue") is not None and rr:
        last_rev = rlast
        rev = last_rev["revenue"]
        ex_sect = any(x in st for x in R.get("revenue_exempt_sect", []))
        ex_mcap = bool(ps and ps.get("mcap") and R.get("revenue_exempt_mcap") and ps["mcap"] >= R["revenue_exempt_mcap"])
        exempt = ex_sect or ex_mcap
        # 2026-12-02 사용자(HB솔루션 616억이 '해당없음'): 매출이 기준을 넘으면 면제 여부와 무관하게 '정상'으로 두고, 면제는 기준 미달일 때만 '해당없음'(사유 명시)
        j = "red" if rev < rr["min"] else "amber" if (rr_n and rev < rr_n["min"]) else "ok"
        if exempt and j != "ok":
            j = "na"
        why = ("기술성장·이익미실현 특례(소속부)" if ex_sect else f"시가총액 {R['revenue_exempt_mcap']/1e8:,.0f}억 이상") if exempt else ""
        rnote = f"기준 {rr['min']/1e8:,.0f}억" + (f" · {rr_n['from'][:4]}년 {rr_n['min']/1e8:,.0f}억" if rr_n else "") + (f" · {why}이라 매출액 요건 미적용" if exempt else "")
        if j == "red" and not hold and cons and last_c and re.search(r"홀딩스|지주", c.get("corp_name") or "") and (last_c.get("revenue") or 0) >= rr["min"]:
            j = "amber"; rnote += f" · 지주회사면 연결 매출액 기준(연결 {last_c['revenue']/1e8:,.0f}억) — 업종코드가 지주회사(64992)가 아니라 확인 필요"   # 신송홀딩스(46201)
        add("revenue", f"매출액({last_rev['bsns_year']} {rbasis})", f"{rev/1e8:,.0f}억", j, rnote)
    # ③ 자본잠식 · 자기자본
    if last_c and last_c.get("capital") and eq_of(last_c) is not None:
        cap, eq = last_c["capital"], eq_of(last_c); ir = (cap - eq) / cap if cap else None
        ly_ = last_c["bsns_year"]
        if eq < 0:
            add("impair", f"자본잠식({ly_})", "완전잠식", "red", f"{eq_lab} {eq/1e8:,.0f}억 — 사업연도 말 완전잠식은 즉시 상장폐지 사유")
        elif ir is not None and ir > 0:
            add("impair", f"자본잠식률({ly_})", f"{ir*100:.1f}%", "red" if ir >= R.get("impair_ratio", 0.5) else "amber" if ir >= R.get("impair_watch", 0.3) else "ok", f"자본금 {cap/1e8:,.0f}억 · {eq_lab} {eq/1e8:,.0f}억 (기준 50%)")
        else:
            add("impair", f"자본잠식률({ly_})", "0%", "ok", f"{eq_lab} {eq/1e8:,.0f}억 ≥ 자본금 {cap/1e8:,.0f}억")
        if R.get("equity_min"):
            add("equity", f"자기자본({ly_})", f"{eq/1e8:,.0f}억", "red" if eq < R["equity_min"] else "amber" if (R.get("equity_watch") and eq < R["equity_watch"]) else "ok", f"기준 {R['equity_min']/1e8:,.0f}억 · {eq_lab}")
    # ④ 법차손(코스닥): 최근 3년 중 2회 자기자본 50% 초과
    if R.get("pretax_ratio") and ann_c:
        last3 = ann_c[-3:]
        ld = str(c.get("listed_dt") or "")
        ly = int(ld[:4]) if re.match(r"(19|20)\d{2}", ld) else None
        tech = "기술성장" in st
        ex_until = (ly + 2) if (tech and ly) else None          # 기술성장기업: 신규상장일이 속한 사업연도 포함 3개 사업연도 미적용(2020년 상장 → 2023 사업연도부터 적용)
        appl = [r for r in last3 if not (ex_until and int(r["bsns_year"]) <= ex_until)]
        ex_note = (f" · 기술성장기업 유예: {ly}년 상장 → {ex_until} 사업연도까지 미적용" if (ex_until and len(appl) < len(last3)) else "")
        if any(r.get("pretax") is None for r in appl):
            add("pretax", "법차손/자기자본", "확인 필요", "na", "세전손익 계정 미수집 연도 있음" + ex_note)
        elif not appl:
            add("pretax", "법차손/자기자본 50%↑", "유예", "na", ex_note.lstrip(" ·"))
        else:
            def _hit(r):
                e = eq_of(r)
                return (r["pretax"] or 0) < 0 and bool(e) and abs(r["pretax"]) > R["pretax_ratio"] * e and abs(r["pretax"]) >= R.get("pretax_abs", 0)
            hits = [r for r in appl if _hit(r)]
            cnt = len(hits); lastc = ann_c[-1] in hits
            v = " · ".join(f"{r['bsns_year']} {r['pretax']/1e8:,.0f}억({abs(r['pretax'])/eq_of(r)*100:.0f}%)" for r in last3 if eq_of(r)) + f" · {eq_lab}" + ex_note
            j = "red" if (cnt >= 2 and lastc) else "amber" if cnt >= 1 else "ok"
            if tech and not ly and j == "red":
                j = "amber"; v += " · 기술성장기업 — 상장일 미확인으로 유예 여부 확인 필요"
            elif j == "red" and not tech and ly and any(int(r["bsns_year"]) <= ly + 2 for r in hits):
                j = "amber"; v += f" · {ly}년 상장 후 3개 사업연도 안의 손실 포함 — 기술특례 상장이면 유예 대상(확인 필요)"
            add("pretax", "법차손/자기자본 50%↑", f"{cnt}회/{len(appl)}개 연도" if ex_note else f"{cnt}회/3년", j, v)
    # ⑤ 감사의견 · 검토의견
    if audit:
        a = audit[0]; op = a.get("adt_opinion") or ""
        bad = bool(op) and ("적정" not in op or op.startswith("한정") or "부적정" in op or "거절" in op)
        add("audit", f"감사의견({a.get('bsns_year')})", op or "-", "red" if bad else "ok", "비적정은 즉시 상장폐지 절차(2회 연속)·관리종목 사유" if bad else "")
    if review and review.get("opinion") and not re.match(r"^\s*적정", review["opinion"]):
        add("review", f"{review.get('period','')} 검토의견", review["opinion"], "red", f"{review.get('bsns_year')} — 반기 검토의견 비적정은 관리종목 사유")
    # 추세(연간 3개년)
    rev_by = {r["bsns_year"]: r.get("revenue") for r in (ann_c if (hold and cons) else ann)}
    for r in ann_c[-3:]:
        cap, eq = r.get("capital"), eq_of(r)
        trend.append({"y": r["bsns_year"], "equity": eq, "impair": ((cap - eq) / cap * 100) if cap and eq is not None and eq < cap else 0, "op": r.get("op_income"), "revenue": rev_by.get(r["bsns_year"]), "pretax": r.get("pretax"),
                      "pretax_ratio": (abs(r["pretax"]) / eq * 100) if r.get("pretax") is not None and r["pretax"] < 0 and eq else None})
    judges = [i["judge"] for i in items]
    own = "위험" if "red" in judges else "주의" if "amber" in judges else None
    level = "관리종목" if off["mgmt"] else ("실질심사" if off["review"] and off["review"]["status"] != "종료" else own or ("환기종목" if off["caution"] else None))
    # 2026-12-08 서한(011370): 8/5 '관리종목지정우려(주가 1,000원 미달)' 안내 뒤 8/31 액면병합 변경상장으로 주가 3,970원 — 거래소는 해소 공시를 내지 않아 150일간 뱃지가 남음.
    # 안내문의 사유(괄호)를 자체 점검 항목에 대응시켜 그 항목이 지금 '정상'이면 해소로 보고 뱃지에서 뺀다(official.mgmt_warn_resolved에 사유 기록). 사유를 못 읽으면 종전대로 유지.
    w = off.get("mgmt_warn")
    if w:
        wt = (w.get("title") or "").replace(" ", "")
        key = ("price" if re.search(r"주가|1,?000원|동전", wt) else "mcap" if "시가총액" in wt else "revenue" if "매출" in wt
               else "impair" if "잠식" in wt else "pretax" if re.search(r"법인세|손실", wt) else "audit" if "감사" in wt else None)
        cur = next((it for it in items if it["k"] == key), None) if key else None
        merged = key == "price" and any((e.get("rcept_dt") or "") > (w.get("dt") or "") and re.search(r"병합.*변경상장|변경상장.*병합", (e.get("report_nm") or "").replace(" ", ""))
                                        for e in events or [])
        if cur and cur["judge"] == "ok":
            off["mgmt_warn_resolved"] = dict(w, why=f"{cur['label']} {cur['value']} 정상" + (" · 액면병합 변경상장" if merged else ""))
            off["mgmt_warn"] = None
    return {"official": off, "level": level, "own": own, "items": items, "trend": trend, "asof": today, "basis": basis,
            "rules": {"mcap": mc and mc["min"], "price": pr and pr["min"], "revenue": rr and rr["min"]}}


def _downgrades(ratings, days=365):
    """최근 days일 안에 같은 평가사·같은 등급체계(장기/단기)·보증 아닌 평가에서 직전보다 낮아진 건 → [(평가사, 이전, 이후, 노치, 공시일)]"""
    from datetime import date, timedelta
    cut = (date.today() - timedelta(days=days)).strftime("%Y%m%d")
    last, out = {}, []
    for r in sorted(ratings, key=lambda x: str(x.get("disc_dt") or "").replace("-", "")):
        tt = r.get("target_type") or ""
        if r.get("guar") or _guar(r) or "신종" in tt or "후순위" in tt or "파생" in tt:
            continue
        g = (r.get("grade") or "").strip().split(" ")[0] if r.get("grade") else ""
        short = bool(re.search(r"기업어음|전자단기|단기사채|CP", tt))
        sc = _GS if short else _GL
        if g not in sc:
            continue
        k = (r.get("agency"), short)
        v = len(sc) - sc.index(g)
        dt = str(r.get("disc_dt") or "").replace("-", "")
        if k in last and v < last[k][0] and dt >= cut:
            out.append((r.get("agency"), last[k][1], g, last[k][0] - v, dt))
        last[k] = (v, g)
    return sorted(out, key=lambda x: x[4], reverse=True)


def current_rating(ratings):
    """대표 등급(공시일 내림차순 목록에서): ① 장기(기업신용평가·회사채, 단기사채 제외) 중 '정정' 아닌 최신 ② 단기(CP·전단채) 중 정정 아닌 최신 ③ 정정 포함.
    2026-10-25: '전자단기사채'가 '사채'에 걸려 장기로 잡히고, 옛 평가의 '본평가(정정)' 재공시(공시일만 최신)가 대표가 되어 부도(D)난 중앙일보가 A3로 표시되던 문제 수정"""
    # 2026-10-28: 순서 ① 기업신용평가·선순위 사채 ② 단기(CP·전단채) ③ 그 밖 — 각 단계에서 정정 아닌 최신, 이미 취소된 회차는 건너뜀
    # 신종자본·후순위는 본등급보다 1~2노치 낮게 매겨지므로 대표 등급으로 쓰지 않음(사용자 지적) → rating_view가 '본등급 아님' 참고 표시로만
    cancels = [r for r in ratings if _is_cancel(r)]
    alive = [r for r in ratings if not _is_cancel(r) and _cls(r) != "sub"]
    live = [r for r in alive if not _issue_cancelled(r, cancels)] or alive
    plain = [r for r in live if "정정" not in (r.get("eval_kind") or "")]
    ifs = [r for r in plain if "보험금지급능력" in (r.get("target_type") or "")]
    if ifs:                                       # 2026-12-16 보험사: 본등급은 보험금지급능력(IFSR) — 기업신용평가(ICR)와 함께 있어도 IFSR을 대표로(KB손보 ICR AA+가 대표가 되던 문제)
        return _split_low(ifs)
    main = lambda r: _cls(r) in ("issuer", "senior")
    for pool in ([r for r in plain if main(r)], [r for r in plain if _cls(r) == "short"], plain,
                 [r for r in live if main(r)], live):
        if pool:
            return _split_low(pool)
    return None


def _split_low(pool):
    """2026-12-03 사용자(에코프로 NICE A- vs 한기평 BBB+): 평가사 간 스플릿이면 낮은 등급을 대표로. 일반사채·기업신용평가(ICR) 장기 등급만 비교,
    신종·후순위는 current_rating 단계에서 이미 제외. 최신 공시 기준 1년 안의 평가사별 최신 등급끼리 비교하고, 결과 dict에 split(다른 평가사 등급)을 붙인다."""
    from datetime import date, timedelta
    top = pool[0]
    if _cls(top) not in ("issuer", "senior"):
        return top
    dt0 = str(top.get("disc_dt") or "")[:10]
    try:
        cut = (date.fromisoformat(dt0) - timedelta(days=365)).isoformat()
    except Exception:  # noqa
        return top
    latest = {}
    for r in pool:   # 공시일 내림차순 → 평가사별 첫 행이 최신
        if _cls(r) not in ("issuer", "senior"):
            continue
        g = (r.get("grade") or "").strip().split(" ")[0]
        if g not in _GL or str(r.get("disc_dt") or "")[:10] < cut:
            continue
        latest.setdefault(r.get("agency"), r)
    if len(latest) < 2:
        return top
    low = max(latest.values(), key=lambda r: _GL.index((r.get("grade") or "").strip().split(" ")[0]))
    gl = (low.get("grade") or "").strip().split(" ")[0]
    others = [r for r in latest.values() if (r.get("grade") or "").strip().split(" ")[0] != gl]
    if not others:
        return top
    out = dict(low)
    out["split"] = [{"agency": r.get("agency"), "grade": r.get("grade"), "disc_dt": r.get("disc_dt"), "target_type": r.get("target_type")} for r in others]
    out["split_note"] = "평가사 스플릿 — 낮은 등급을 대표로 표시(일반사채·ICR 기준, 신종·후순위 미감안): " + " / ".join(f"{r.get('agency')} {r.get('grade')} ({r.get('disc_dt')})" for r in others)
    return out


def build():
    con = connect()
    try:
        from collect import da_guard
        da_guard.apply_hold(con)                                    # 2026-12-24: 상각비가 한꺼번에 크게 바뀌어 보류된 칸은 직전 값으로
    except Exception as e:  # noqa
        print("[da_guard] 보류 적용 실패:", e, flush=True)
    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "data" / "c").mkdir(parents=True)
    shutil.copy(TEMPLATE, SITE / "index.html")
    shutil.copytree(TEMPLATE.parent / "lib", SITE / "lib")          # 차트 라이브러리(Lightweight Charts, Apache-2.0)
    for fn in ("intro.mp4", "intro.jpg", "brief.js", "detail.js", "chk.js"):                                  # 첫 화면 소개 영상(2026-11-18)
        if (TEMPLATE.parent / fn).exists():
            shutil.copy(TEMPLATE.parent / fn, SITE / fn)
    if (TEMPLATE.parent / "detail").is_dir():                              # 회사별 상세자료(2026-12-30): 저장소에 있는 파일을 그대로 복사 → 매일 배포에도 남음
        shutil.copytree(TEMPLATE.parent / "detail", SITE / "detail")
    if (TEMPLATE.parent / "intro").is_dir():                               # 첫 화면 소개 슬라이드(HTML, 2026-11-18 — 영상 대체)
        shutil.copytree(TEMPLATE.parent / "intro", SITE / "intro")
    for fn in ("manifest.webmanifest", "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"):   # PWA(2026-10-29, 앱 이름 '심사DB')
        shutil.copy(TEMPLATE.parent / fn, SITE / fn)
    (SITE / "sw.js").write_text((TEMPLATE.parent / "sw.js").read_text(encoding="utf-8").replace("__BUILD__", __import__("datetime").datetime.now().strftime("%Y%m%d%H%M")), encoding="utf-8")
    fdir = ROOT / "functions" / "api"                                   # Pages Functions(회사 추가: /api/corp 검색, /api/add 등록) — pages deploy가 저장소 루트 functions/를 함께 올림(2026-10-26)
    fdir.mkdir(parents=True, exist_ok=True)
    for src in TEMPLATE.parent.glob("fn_api_*.js"):
        shutil.copy(src, fdir / src.name.replace("fn_api_", ""))
    (SITE / "_headers").write_text("/*\n  Cache-Control: no-cache\n", encoding="utf-8")   # 매 요청 ETag 재검증 → 배포 즉시 반영

    import text_fix as _tf, valchk
    _safe(lambda: _tf.apply_db(con))           # AI 글 원본(DB) 고침 — 회사 화면·요약자료·검색이 같은 글을 읽음
    global IND_STATS
    IND_STATS = _industry_stats(con)
    global UNIT_FIX
    UNIT_FIX = []
    index = []
    try:
        MANUAL = {r[0]: i for i, r in enumerate(con.execute("SELECT corp_code FROM manual_company ORDER BY added_at, rowid"), 1)}   # 사이트 '회사 추가'로 넣은 회사(2026-10-26) — 값 = 추가 순번(2026-11-02 사용자: 추가한 순서대로 보기)
    except Exception:  # noqa
        MANUAL = {}
    global FXC, _CUR
    try:
        FXC = {r[0]: r[1] for r in con.execute("SELECT corp_code, currency FROM fin_currency WHERE currency IS NOT NULL AND currency != 'KRW'")}
    except Exception:  # noqa
        FXC = {}
    print(f"[site] 외화 공시 {len(FXC)}사: {sorted(set(FXC.values()))}", flush=True)
    for c in q(con, "SELECT * FROM company ORDER BY corp_name"):
        _CUR = FXC.get(c["corp_code"])
        try:
            import fin_notes as _fn
            _fn.CUR = _CUR
        except Exception:  # noqa
            pass
        d = company_detail(con, c)
        _safe(lambda: _tf.pre(d))              # 요약자료 사실 오류 바로잡기(2026-12-30, text_fix.json)
        try:                                   # 재무 특이사항(규칙 기반) + 반기·분기 순차입금/EBITDA LTM 보정(2026-10-28)
            import fin_notes
            fin_notes.fix_ltm(d["kpi"])
            d["fin_notes"] = fin_notes.build(d, c)
            import fin_ai                      # AI 종합 의견·원인(Haiku) — 현재 특이사항과 같은 근거로 만든 것만
            d["fin_ai"] = None if _CUR else fin_ai.view(con, c["corp_code"], d["fin_notes"], d["kpi"].get("CFS") or d["kpi"].get("OFS") or [])   # 외화 공시: 억 단위로 쓰인 AI 의견 숨김
        except Exception as e:  # noqa
            d["fin_notes"] = []
            print(f"[site] 특이사항 실패 {c.get('corp_name')}: {e}")
        try:                                   # AI 요약 금액 단위 검증(억↔조 자릿수 오류 보정, 2026-10-29)
            import unit_check
            _uf = unit_check.apply(d)
            if _uf:
                UNIT_FIX.append((c["corp_name"], _uf))
        except Exception as e:  # noqa
            print(f"[site] 단위 검증 실패 {c.get('corp_name')}: {e}")
        _safe(lambda: (_tf.post(d), _tf.scan(d)))
        _safe(lambda: valchk.attach(con, d))   # 자동 검산·원문 대조 표시(값은 바꾸지 않음)
        _rows = d["kpi"].get("CFS") or d["kpi"].get("OFS") or [{}]
        k = next((r for r in reversed(_rows) if r.get("kind") == "annual"), _rows[-1])   # 검색 인덱스는 최근 연간 기준
        ps = d["price_summary"] or {}
        ao = d["audit"][0] if d["audit"] else {}
        cur_rt, d["rating_status"], d["rating_aux"] = rating_view([r for r in d["ratings"] or [] if not r.get("guar")])   # 보증부 등급 제외(2026-10-29)
        d["rating_cur"] = cur_rt
        (SITE / "data" / "c" / f"{c['stock_code']}.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        index.append({"code": c["stock_code"], "name": c["corp_name"], "sector": c["sector_krx"], "sect": c.get("sect_tp"), "market": c["market"], "delisted": c.get("delisted_dt"),
                      "rev": k.get("revenue"), "op": k.get("op_income"), "debt": k.get("debt_ratio"),
                      "mcap": ps.get("mcap"), "opinion": ao.get("adt_opinion"), "year": k.get("bsns_year"),
                      "industry": (d["business"]["summary"] or {}).get("industry") if d["business"]["summary"] else None,
                      "rating": cur_rt["grade"] if cur_rt else None, "rt_split": ("/".join(x["grade"] for x in cur_rt["split"]) if cur_rt and cur_rt.get("split") else None), "rt_st": (d.get("rating_status") or {}).get("label"), "rt_aux": (f"{d['rating_aux']['grade']} {d['rating_aux']['label'].replace('유효기간 ', '').replace('등급 ', '')}" if d.get("rating_aux") and d["rating_aux"].get("kind") != "sub" else None),
                      "rt_sub": (d["rating_aux"]["grade"] if d.get("rating_aux") and d["rating_aux"].get("kind") == "sub" else None), "manual": MANUAL.get(c["corp_code"]),
                      "rt_guar": (None if cur_rt else next((r["grade"] for r in d["ratings"] or [] if r.get("guar") and r.get("grade") not in ("취소", "철회", "WD", "NR", "-")), None)),   # 2026-11-18 사용자: 보증부 등급만 있는 회사는 등급 뱃지 대신 '보증부 A1'로
                      "per": (d["valuation"] or {}).get("per"), "ev_ebitda": (d["valuation"] or {}).get("ev_ebitda"), "cur": _CUR,
                      "pbr": (d["valuation"] or {}).get("pbr"), "l5": _ltm_op5(d.get("quarters")),   # 2026-11-20 사용자 '쿠쿠홈시스·매일유업형 스크리닝': PBR + 최근 5분기 LTM 영업이익(억) — 목록 화면 스크리닝 필터용
                      "red": sum(1 for f in d["flags"] if f[1] == "red"), "amber": sum(1 for f in d["flags"] if f[1] == "amber"),
                      "lr": _lr_compact(d.get("listing_risk"))})   # 2026-11-19 상장유지 위험 뱃지: m 관리종목 · r 실질심사(상태) · c 환기 · w 위험/주의
    _safe(_tf.report)
    meta = {"built_at": con.execute("SELECT datetime('now','localtime')").fetchone()[0], "count": len(index),
            "price_asof": max((r["asof"] for r in q(con, "SELECT asof FROM price_summary")), default=None)}
    meta.update(_site_meta(con, index))
    try:
        meta["upd_latest"] = _updates(con, index)
    except Exception as e:  # noqa
        print("[site] 업데이트 소식 생성 실패:", e)
    (SITE / "data" / "imgs.json").write_text(json.dumps(sorted(__import__("brief_extra").IMGS)), encoding="utf-8")      # /api/img가 중계해도 되는 http 사진 주소
    (SITE / "data" / "companies.json").write_text(json.dumps({"meta": meta, "items": index}, ensure_ascii=False), encoding="utf-8")
    try:   # 데이터 품질 점검 결과(site/data/dq.json) + 점검 페이지(dq.html)
        sys.path.insert(0, str(Path(__file__).resolve().parent / "collect"))
        import dq
        _dqo = dq.run(con)
        try:   # 2026-11-20 표본 검증 승인 큐(최근 30일) + 통계를 dq.json에 붙임
            import verify as _vf
            _dqo["verify"] = _vf.queue(con)
            try:
                _dqo["health"] = __import__("health").board(con)
            except Exception as e:  # noqa
                print("[site] 점검 현황판 생성 실패:", e)
            (SITE / "data" / "dq.json").write_text(json.dumps(_dqo, ensure_ascii=False), encoding="utf-8")
        except Exception as e:  # noqa
            print("[site] 검증 큐 생성 실패:", e)
        if (TEMPLATE.parent / "dq.html").exists():
            shutil.copy(TEMPLATE.parent / "dq.html", SITE / "dq.html")
    except Exception as e:  # noqa
        print("[site] 품질 점검 실패:", e)
    n_fix = sum(1 for _, l in UNIT_FIX for x in l if x["to"] and x["to"] != "삭제"); n_del = sum(1 for _, l in UNIT_FIX for x in l if x["to"] == "삭제")
    print(f"[site] AI 요약 단위 검증: 정정 {n_fix}건 · 삭제 {n_del}건 · {len(UNIT_FIX)}사", flush=True)
    for nm, l in UNIT_FIX:          # 2026-11-02: 전수 출력(교정 규칙 검증용) — 키워드·연도·부분금액 여부·DB 후보(억)·상한 함께
        print(f"[unit] {nm}: " + " / ".join(f"{x['ctx']} {x['from']}→{x.get('to')} [kw={x.get('kw')} yr={x.get('yr')} part={int(bool(x.get('part')))} ref={x.get('ref')} cap={x.get('cap')}]" for x in l), flush=True)
    print(f"site/ 생성: {len(index)}개사")


if __name__ == "__main__":
    build()
