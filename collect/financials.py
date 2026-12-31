"""DART 재무: 전체 재무제표(long) 적재 + 심사용 KPI 산출"""
from common import connect, dart_get, log, to_num

REPRT = {"11011": "사업", "11012": "반기", "11013": "1Q", "11014": "3Q"}

# KPI 매핑: (우선 account_id 리스트, 보조 account_nm 키워드)
KPI_MAP = {
    "revenue":      (["ifrs-full_Revenue", "ifrs-full_RevenueFromContractsWithCustomers"],
                     ["매출액", "수익(매출액)", "영업수익", "매출", "수익", "영업수익(매출액)", "매출액(영업수익)", "매출액(수익)", "매출및지분법손익", "순영업수익"]),
    "op_income":    (["dart_OperatingIncomeLoss"], ["영업이익", "영업이익(손실)", "영업손익", "영업손실"]),
    "cogs":         (["ifrs-full_CostOfSales"], ["매출원가", "영업원가"]),
    "net_income":   (["ifrs-full_ProfitLoss"], ["당기순이익", "당기순이익(손실)", "당기순손익", "당기순손실", "연결당기순이익", "연결당기순이익(손실)",
                                               "연결당기순손익", "당기순이익(순손실)", "당기순손실(이익)", "연결당기순손실",
                                               "분기순이익", "분기순이익(손실)", "분기순손실", "반기순이익", "반기순이익(손실)", "반기순손실",
                                               "당기연결순이익(손실)", "당기연결순이익", "당기연결순손실", "당기이익", "당기손실", "당기이익(손실)", "당기손익"]),   # 2026-11-23 kpi진단 56행: 노랑풍선 당기연결순이익(손실), 순 없는 당기이익   # 감사보고서 표(표준계정코드 없음) 대응. 2026-11-23 분·반기 보고서의 '분기순이익' 추가
    "pretax":       (["ifrs-full_ProfitLossBeforeTax"], ["법인세비용차감전순이익", "법인세비용차감전순이익(손실)", "법인세비용차감전순손익", "법인세비용차감전순손실", "법인세차감전순이익", "법인세차감전순이익(손실)",
                                                       "법인세비용차감전계속사업이익", "법인세비용차감전계속사업이익(손실)", "법인세비용차감전계속사업손익", "법인세비용차감전이익", "법인세비용차감전이익(손실)", "법인세차감전계속사업이익"]),   # 2026-11-19 관리종목 요건(법차손) 산출용
    "total_assets": (["ifrs-full_Assets"], ["자산총계", "자산합계", "자산총액", "총자산"]),
    "total_liab":   (["ifrs-full_Liabilities"], ["부채총계", "부채합계", "부채총액", "총부채"]),
    "equity":       (["ifrs-full_Equity"], ["자본총계", "자본합계", "자본총액", "총자본"]),
    "cash":         (["ifrs-full_CashAndCashEquivalents"], ["현금및현금성자산", "현금성자산"]),   # 2026-12-31 티씨케이 2024·2025: 「현금성자산」(CashEquivalents)으로 적혀 현금이 비고 순차입금 = 총차입금으로 나옴
    "cfo":          (["ifrs-full_CashFlowsFromUsedInOperatingActivities"], ["영업활동현금흐름", "영업활동으로 인한 현금흐름"]),
    "cfi":          (["ifrs-full_CashFlowsFromUsedInInvestingActivities"], ["투자활동현금흐름", "투자활동으로 인한 현금흐름", "투자활동으로인한현금흐름"]),
    "cff":          (["ifrs-full_CashFlowsFromUsedInFinancingActivities"], ["재무활동현금흐름", "재무활동으로 인한 현금흐름", "재무활동으로인한현금흐름"]),
    "capex_ppe":    (["ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "ifrs-full_PurchaseOfPropertyPlantAndEquipment"],
                     ["유형자산의 취득", "유형자산의취득", "유형자산 취득", "유형자산취득"]),
    "capex_int":    (["ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities", "ifrs-full_PurchaseOfIntangibleAssets"],
                     ["무형자산의 취득", "무형자산의취득", "무형자산 취득", "무형자산취득"]),
    "tax_paid":     (["ifrs-full_IncomeTaxesPaidRefundClassifiedAsOperatingActivities", "ifrs-full_IncomeTaxesPaidRefund"],
                     ["법인세의 납부", "법인세납부", "법인세의납부", "법인세 납부", "법인세의 환급(납부)", "법인세환급(납부)", "법인세 납부액", "법인세의 납부(환급)"]),
    "disp_ppe":     (["ifrs-full_ProceedsFromSalesOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", "ifrs-full_ProceedsFromSalesOfPropertyPlantAndEquipment"],
                     ["유형자산의 처분", "유형자산의처분", "유형자산 처분", "유형자산처분"]),
    "disp_int":     (["ifrs-full_ProceedsFromSalesOfIntangibleAssetsClassifiedAsInvestingActivities", "ifrs-full_ProceedsFromSalesOfIntangibleAssets"],
                     ["무형자산의 처분", "무형자산의처분", "무형자산 처분", "무형자산처분"]),
    "dep":          (["ifrs-full_DepreciationExpense", "ifrs-full_AdjustmentsForDepreciationExpense"], ["감가상각비", "유형자산감가상각비", "감가상각"]),
    "amort":        (["ifrs-full_AmortisationExpense", "ifrs-full_AdjustmentsForAmortisationExpense"], ["무형자산상각비", "무형자산상각"]),
    "rou_dep":      ([], ["사용권자산상각비", "사용권자산감가상각비"]),
    "int_exp":      (["ifrs-full_InterestExpense"], ["이자비용", "이자비용(금융비용)", "이자비용등"]),   # 2026-11-19 풀무원식품: 금융비용 소계가 이자비용으로 잡힘 → 금융비용은 _int_fallback 3순위로만
    "fin_cost":     (["ifrs-full_FinanceCosts"], ["금융비용", "금융원가", "금융비용(원가)"]),
    "int_paid":     (["ifrs-full_InterestPaidClassifiedAsOperatingActivities", "ifrs-full_InterestPaidClassifiedAsFinancingActivities", "ifrs-full_InterestPaid"],
                     ["이자의 지급", "이자지급", "이자지급액", "이자의지급액", "이자비용의 지급", "이자비용지급", "이자 지급", "이자지급(영업)",
                      "이자납부", "이자의납부", "이자납부액"]),   # 2026-12-31 에이치에스효성인포메이션시스템 2023·2024: 「이자납부」를 못 읽어 외환손실이 섞인 금융비용 총액이 이자비용으로 들어감
    "cur_assets":   (["ifrs-full_CurrentAssets"], ["유동자산"]),
    "cur_liab":     (["ifrs-full_CurrentLiabilities"], ["유동부채"]),
    "receivables":  (["ifrs-full_TradeAndOtherCurrentReceivables", "ifrs-full_CurrentTradeReceivables"], ["매출채권", "매출채권및기타채권", "매출채권 및 기타채권", "매출채권및기타유동채권"]),
    "inventory":    (["ifrs-full_Inventories"], ["재고자산"]),
    "capital":      (["ifrs-full_IssuedCapital"], ["자본금"]),
    "payables":     (["ifrs-full_TradeAndOtherCurrentPayables", "ifrs-full_TradeAndOtherPayables", "ifrs-full_TradeAndOtherCurrentPayablesToTradeSuppliers"],
                     ["매입채무", "매입채무및기타채무", "매입채무 및 기타채무", "매입채무및기타유동채무", "매입채무및기타유동부채"]),
    # 건설·조선 등 수주산업: IFRS15 계약자산/계약부채(= 미청구공사/초과청구공사) + 선수금
    "contract_assets": (["ifrs-full_CurrentContractAssets", "ifrs-full_ContractAssets"], ["미청구공사", "계약자산", "유동계약자산", "미청구공사(계약자산)"]),
    "contract_liab":   (["ifrs-full_CurrentContractLiabilities", "ifrs-full_ContractLiabilities"], ["초과청구공사", "계약부채", "유동계약부채", "초과청구공사(계약부채)"]),
    "advances":        ([], ["선수금", "유동선수금", "분양선수금", "선수금및선수수익"]),
}
BORROW_KEYS = ["단기차입금", "장기차입금", "유동성장기부채", "유동성장기차입금", "사채", "전환사채", "신주인수권부사채",
               "유동성사채", "유동성전환사채", "유동성신주인수권부사채", "교환사채", "유동성교환사채", "단기사채", "유동차입금", "비유동차입금",
               "유동성리스부채", "단기차입금및유동성장기부채", "장기차입금및사채",
               "리스부채", "유동리스부채", "비유동리스부채", "장기사채"]


def _cum(r, key):
    """분기·반기보고서 손익계산서는 thstrm_amount=3개월, thstrm_add_amount=누적 → 누적을 쓴다(사업보고서·BS·CF는 그대로)"""
    add = r.get(key.replace("_amount", "_add_amount"))
    if r.get("sj_div") in ("IS", "CIS") and add not in (None, "", "-"):
        return to_num(add)
    return to_num(r.get(key))


def ensure_cum_table(con):
    con.execute("CREATE TABLE IF NOT EXISTS fin_cum_ok (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code))")


def _fetch_list(corp_code, bsns_year, reprt_code, fs_div):
    """HTTP만(스레드 안전) — DB 접근 없음"""
    return dart_get("fnlttSinglAcntAll", corp_code=corp_code, bsns_year=str(bsns_year), reprt_code=reprt_code, fs_div=fs_div).get("list", [])


def _sce_pick(lst):
    """자본변동표는 같은 계정이 열(account_detail: 자본금·이익잉여금·비지배지분·합계 …)마다 반복되는데 fin_raw 키에는 열이 없어 마지막 행만 남는다.
    2026-11-19 실측(신한지주 '신종자본증권배당' 1,979억이 빈 열에 덮여 사라짐, SK이노베이션은 지배지분 열 183억만 남음 ↔ 합계 905억)
    → (account_id, account_nm)당 1행만 남긴다: 합계 열('연결/별도재무제표 [member]')에 금액이 있으면 그 행, 없으면 절대값이 가장 큰 열."""
    out, best = [], {}
    for r in lst:
        if r.get("sj_div") != "SCE":
            out.append(r); continue
        key = (r.get("account_id"), r.get("account_nm"))
        v = to_num(r.get("thstrm_amount"))
        tot = "재무제표 [member]" in (r.get("account_detail") or "")
        score = (2 if (tot and v) else 1 if v else 0, abs(v or 0))
        if key not in best or score > best[key][0]:
            best[key] = (score, r)
    return out + [r for _, r in best.values()]


def _split_dup_liab(lst):
    """2026-12-31 한국타이어·세아베스틸·한화모멘텀·지에스이피에스 등(공시 원문 대조): 재무상태표의 유동·비유동 「차입금」·「차입금및사채」가 이름도 계정ID('-표준계정코드 미사용-')도 같으면
    fin_raw 키가 겹쳐 뒤(비유동) 줄이 앞(유동) 줄을 덮어써 총차입금이 크게 적게 나옴 → 키가 겹치는 부채 줄에만 '유동'·'비유동'을 붙여 둘 다 남긴다(감사보고서 경로 audit_fs._dup_names와 같은 방식).
    구간은 유동부채·비유동부채 소계 줄의 위치(ord)로 정하고, 구간마다 한 줄씩일 때만 이름을 바꾼다. 못 가르는 겹침은 그대로 두되 금액 없는 줄이 금액 있는 줄을 덮어쓰지는 않게 한다"""
    bs = sorted([r for r in lst if r.get("sj_div") == "BS"], key=lambda r: int(r.get("ord") or 0))
    grp = {}
    for r in bs:
        grp.setdefault((r.get("account_id"), r.get("account_nm")), []).append(r)
    dup = {k: v for k, v in grp.items() if len(v) > 1}
    if not dup:
        return lst
    at = lambda *k: next((i for i, r in enumerate(bs) if _norm_nm(r.get("account_nm")) in k), None)
    pos = {id(r): i for i, r in enumerate(bs)}
    cl, ncl, ca = at("유동부채"), at("비유동부채", "고정부채"), at("유동자산")
    cash = next((i for i, r in enumerate(bs) if "현금및현금성자산" in _norm_nm(r.get("account_nm"))), None)
    new, skip, names = {}, set(), {_norm_nm(r.get("account_nm")) for r in bs}
    if cl is not None and ncl is not None and not (ca is not None and cash is not None and ca > cash):   # 소계가 세부보다 앞에 오는 양식만(뒤에 오면 구간이 뒤바뀜)
        a0, b0 = min(cl, ncl), max(cl, ncl)
        end = next((i for i, r in enumerate(bs) if i > b0 and _re.match(r"부채(총계|합계|총액)|자본(총계|금)?$", _norm_nm(r.get("account_nm")))), len(bs))
        first, second = ("유동", "비유동") if cl < ncl else ("비유동", "유동")
        for (aid, nm), rows in dup.items():
            n = _norm_nm(nm)
            a = [r for r in rows if a0 < pos[id(r)] < b0]
            b = [r for r in rows if b0 < pos[id(r)] < end]
            if len(a) == 1 and len(b) == 1 and len(rows) == 2 and "유동" not in n and "유동" + n not in names and "비유동" + n not in names:
                new[id(a[0])], new[id(b[0])] = first + n, second + n
    for rows in dup.values():
        if id(rows[0]) not in new and any(to_num(r.get("thstrm_amount")) is not None for r in rows):
            skip |= {id(r) for r in rows if to_num(r.get("thstrm_amount")) is None and to_num(r.get("frmtrm_amount")) is None}
    return [{**r, "account_nm": new[id(r)]} if id(r) in new else r for r in lst if id(r) not in skip]


SHORT_FY_WRITER = False      # short_fy.rebuild()가 적재할 때만 True


def _is_short_fy(con, corp_code):
    try:
        return con.execute("SELECT 1 FROM short_fy WHERE corp_code=?", (corp_code,)).fetchone() is not None
    except Exception:  # noqa  (표 없음 = 등록 없음)
        return False


def store_raw(con, corp_code, bsns_year, reprt_code, fs_div, lst, prev=True):
    """받은 목록 저장(손익은 누적). prev=True면 같은 보고서의 '전기' 열로 전년 같은 기간도 채운다(이미 그 보고서를 받았으면 건드리지 않음).
    - 연간: 전기 = 전년 사업보고서와 같은 기준(BS 포함) → 전 계정 저장
    - 분기·반기: 전기 손익·현금흐름 = 전년 같은 기간 누적, BS 전기 = 전년 말(분기말 아님) → BS는 저장하지 않음(분기말 순차입금은 해당 보고서에서만)
    반환: (당기 저장 행 수, 전기 보충 여부)"""
    ensure_cum_table(con)
    if not SHORT_FY_WRITER and _is_short_fy(con, corp_code):   # 2026-11-27: 3·6개월 결산사(리츠)는 short_fy가 기간 합산으로 적재 — API·감사보고서 경로가 덮어쓰지 않게
        return 0, False
    y = str(bsns_year)
    lst = _split_dup_liab(_sce_pick(lst))
    con.execute("DELETE FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (corp_code, y, reprt_code, fs_div))
    ins = """INSERT OR REPLACE INTO fin_raw (corp_code, bsns_year, reprt_code, fs_div, sj_div, account_id, account_nm,
             thstrm_amount, frmtrm_amount, bfefrmtrm_amount, ord, rcept_no) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"""
    for r in lst:
        con.execute(ins, (corp_code, y, reprt_code, fs_div, r.get("sj_div"), r.get("account_id"), r.get("account_nm"),
                          _cum(r, "thstrm_amount"), _cum(r, "frmtrm_amount"), to_num(r.get("bfefrmtrm_amount")),
                          int(r.get("ord") or 0), r.get("rcept_no")))
    con.execute("INSERT OR IGNORE INTO fin_cum_ok VALUES (?,?,?)", (corp_code, y, reprt_code))
    cur = next((r.get("currency") for r in lst if r.get("currency")), None)
    if cur:   # 2026-11-12: 외국 상장사 20사가 USD·CNY·JPY로 공시 — 통화를 함께 저장(사이트는 원통화 표시, 환율 가정 없음)
        con.execute("CREATE TABLE IF NOT EXISTS fin_currency (corp_code TEXT PRIMARY KEY, currency TEXT, bsns_year TEXT, at TEXT)")
        con.execute("INSERT OR REPLACE INTO fin_currency VALUES (?,?,?,datetime('now'))", (corp_code, cur, y))
    filled = False
    if prev and lst:
        py = str(int(y) - 1)
        have = (reprt_code == "11011" or con.execute("SELECT 1 FROM fin_cum_ok WHERE corp_code=? AND bsns_year=? AND reprt_code=?", (corp_code, py, reprt_code)).fetchone()) and \
               con.execute("SELECT 1 FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? LIMIT 1",
                           (corp_code, py, reprt_code, fs_div)).fetchone()
        if not have:     # 없거나 누적 오류(패치68 이전 3개월치) 행이면 손익·현금흐름만 교체(분기말 BS는 보존)
            if reprt_code == "11011":
                con.execute("DELETE FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (corp_code, py, reprt_code, fs_div))
            else:
                con.execute("DELETE FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND sj_div IN ('IS','CIS','CF')", (corp_code, py, reprt_code, fs_div))
            for r in lst:
                if reprt_code != "11011" and r.get("sj_div") in ("BS", "SCE"):
                    continue
                con.execute(ins, (corp_code, py, reprt_code, fs_div, r.get("sj_div"), r.get("account_id"), r.get("account_nm"),
                                  _cum(r, "frmtrm_amount"), to_num(r.get("bfefrmtrm_amount")), None, int(r.get("ord") or 0),
                                  (r.get("rcept_no") or "") + ":전기"))
            con.execute("INSERT OR IGNORE INTO fin_cum_ok VALUES (?,?,?)", (corp_code, py, reprt_code))
            filled = True
    return len(lst), filled


def fetch_fin_raw(con, corp_code, bsns_year, reprt_code="11011", fs_divs=("CFS", "OFS"), prev=False):
    n = 0
    for fs_div in fs_divs:
        lst = _fetch_list(corp_code, bsns_year, reprt_code, fs_div)
        if lst:
            n += store_raw(con, corp_code, bsns_year, reprt_code, fs_div, lst, prev=prev)[0]
    con.commit()
    return n


_DA_EXCL = ("채권", "할인", "현재가치", "충당", "환입", "손상", "처분", "누계")


def _da_from_rows(rows, k):
    """CF(간접법 조정) → 없으면 IS에서 상각비 탐색. 결과를 k['dep'], k['amort'], k['rou_dep']에 반영"""
    for sj in (("CF",), ("IS", "CIS")):
        cand = [(r["account_nm"].replace(" ", ""), r["thstrm_amount"], r["account_id"] or "")
                for r in rows if r["sj_div"] in sj and r["account_nm"] and "상각" in r["account_nm"] and r["thstrm_amount"]]
        cand = [c for c in cand if not any(x in c[0] for x in _DA_EXCL)]
        if not cand:
            continue
        # 2026-12-22 한국도심공항 2025 연결: '무형자산감가상각비'(0.5억)를 감가+무형 합산 계정으로 오인 → 감가상각비 84.6억이 빠짐. 합산 계정은 '감가…무형' 순서이거나 유·무형 표기만
        comb = [c for c in cand if (_re.search(r"감가상각비?(와|및|과|,|·)?무형", c[0]) and not c[0].startswith("무형")) or "DepreciationAndAmortisation" in c[2]
                or c[0] in ("상각비", "감가상각비등", "유무형자산상각비", "유·무형자산상각비")]
        if comb:
            k["dep"], k["amort"], k["rou_dep"] = abs(comb[0][1]), None, None
            return
        # 2026-12-22 원문 대조(고려산업 2025 연결: 감가상각비 43.1억·생물자산감가상각비 1.2억 → 사이트 1억): 범주별 '첫 줄'만 쓰던 것을
        #   '가장 큰 줄'로 바꾸고, 생물자산·투자부동산 감가상각비는 별도 범주로 더한다(같은 범주 안의 중복·소계 줄은 최댓값 하나만 씀)
        bio = [c for c in cand if "생물자산" in c[0]]
        dep = [c for c in cand if "감가" in c[0] and "사용권" not in c[0] and "투자부동산" not in c[0] and "생물자산" not in c[0] and "무형" not in c[0]]
        amo = [c for c in cand if "무형" in c[0]]
        rou = [c for c in cand if "사용권" in c[0]]
        inv = [c for c in cand if "투자부동산" in c[0]]
        mx = lambda xs: max(abs(c[1]) for c in xs) if xs else None
        if dep or amo or rou or bio:
            k["dep"] = (mx(dep) or 0) + (mx(inv) or 0) + (mx(bio) or 0) or None
            k["amort"] = mx(amo)
            k["rou_dep"] = mx(rou)
            return


import re as _re
_BOR_NM = _re.compile(r"(차입금|차입급|차입채무|차입부채|사채|리스부채|유동성장기부채|금융리스|어음|전자단기사채|기업어음)")   # 2026-11-19 전수 점검: '단기차입급'(귀뚜라미홀딩스 오타)·'유동성장기차입채무'(이지홀딩스) 추가   # 2026-10-31 '차입부채'(금융사 계정명) 추가 — 전에는 account_id로만 잡혀 id 없는 보고서에서 빠짐
_BOR_EX = _re.compile(r"(할인발행차금|전환권조정|교환권조정|신주인수권조정|상환할증금|할증금|이자(?!부)|미지급|충당|파생|평가|조정|매입채무|미수|대여|보증|선급|이연|자산(?!유동화)|수익|비용|손익|지급어음|받을어음|매출채권|리스채권|청구공사|공사채|투자사채|의상환|의차입)")
# 2026-11-19 전수 점검: '이자부차입금'(SK디스커버리 3.6조)·'자산유동화차입금'(대한항공)이 '이자'·'자산' 제외어에 걸려 빠짐 → (?!부)·(?!유동화)
# 2026-10-31 전수 점검: '금융리스채권'(리스 채권 = 자산, 414행)·'미청구공사채권'(공'사채'권, 28행)·'초과청구공사채무'가 차입금으로 합산되던 오류 → 제외
# 2026-12-31 특수건설 2025 반기 연결: 매출채권인 '받을어음'(자산)이 '어음'에 걸려 총차입금에 더해짐 → 제외
# 투자사채(하나에프앤아이: 채권 투자자산)·'단기차입금의상환/차입'(이엠티: 현금흐름 항목이 BS로 태깅) 제외. ('채권할인차입금'은 차입금이므로 '채권' 전체를 막지 않고 리스채권·청구공사·공사채만 막음)
_BOR_ID = _re.compile(r"(Borrowing|BondsIssued|Debenture|LeaseLiabilit|ConvertibleBond|ExchangeableBond|BondsWithWarrant|CommercialPaper|ShortTermBond)", _re.I)
_BOR_ID_EX = _re.compile(r"(Interest|Discount|Premium|Adjust|Conversion|Payable|Receivable|Proceeds|Repayment|Asset|Expense|Cost|Gain|Loss)", _re.I)
_BOR_AGG = _re.compile(r"(및|합계|총계)")
# '금융부채'로만 표시하는 회사(LG디스플레이 등: 유동 금융부채·비유동금융부채 = 차입금·사채). '기타금융부채'·파생은 제외
# 2026-12-27 감사보고서 300건 원문 대조에서 찾은 누락 이름(전체 이름이 일치할 때만): 주택도시기금(동광주택 4,055억)·리스유동부채/리스비유동부채(인스파이어 2,820억)·금융리스미지급금(한진부산컨테이너 986억)
_BOR_ADD = _re.compile(r"(유동성|비유동|유동|단기|장기)?(주택도시기금|국민주택기금)(융자금|대출금)?|리스(비)?유동(성)?부채|(유동성|비유동|유동|단기|장기)?(금융)?리스미지급금"
                       r"|(유동성|비유동|유동)?(단기|장기)?(자산)?유동화(채무|부채)(\((유동|비유동)\))?")
# 2026-12-31 공시 원문 대조(두산·두산퓨얼셀·신성통상·가나안·티에이치엔·광진기계): 표준계정코드 없이 올라온 「유동성장기유동화채무」·「자산유동화채무(유동)」가 빠짐 → 추가(표준코드가 있을 때는 전부터 차입금으로 잡던 줄)
_BOR_FIN = _re.compile(r"^(유동|비유동|단기|장기)?금융부채$")
_BOR_MIX = _re.compile(r"(?!.*(비금융|파생|보증|공정가치)).*(기타.*금융부채|복합금융부채|상각후원가.*금융부채).*")   # borrow_doubt 전용: 차입금이 섞여 있을 수 있는 묶음 줄


_BOR_CUR = _re.compile(r"(유동성|단기|^유동|당좌|전자단기|기업어음)")
_BOR_NON = _re.compile(r"(비유동|장기)")


def _bor_kind(nm):
    """차입성 계정 → 종류: 차입금 | 일반사채 | CB | BW | EB | CP | 리스 (사용자 요청 2026-10-24: 사채는 일반/CB/BW/EB로 표기)"""
    if "리스부채를포함한" in nm and "차입금" in nm:
        return "차입금·사채"                   # 2026-12-31 성우하이텍 '유동 리스부채를 포함한 유동 차입금 및 … 합계' — 차입금·사채·리스를 합친 줄이 이름의 '리스' 때문에 모두 리스로 표시됨(총액은 맞음)
    if "리스" in nm:
        return "리스"
    if "사채제외" in nm:                       # '비유동금융기관차입금(사채제외)…' (AJ네트웍스 2024 표준계정명) → 차입금
        return "차입금"
    if "차입금" in nm and "사채" in nm:       # '단기차입금및사채'·'유동차입금(사채포함)' 등 합산 계정(대동 등) — 재무상태표로는 분리 불가
        return "차입금·사채"
    if "전환사채" in nm or "상환전환" in nm:
        return "CB"
    if "신주인수권" in nm:
        return "BW"
    if "교환사채" in nm:
        return "EB"
    if "기업어음" in nm or "전자단기사채" in nm or "단기사채" in nm:
        return "CP"
    if "사채" in nm:
        return "일반사채"
    return "차입금"


_BOR_SUB = _re.compile(r"(차입부채|합계|총계|및)")
_BOR_BARE = _re.compile(r"(유동|비유동)?(차입금|사채|리스부채|금융부채|차입금및사채)")   # 수식어 없는(또는 유동/비유동만 붙은) 이름 — 세부와 함께 적히면 소계. 조일알미늄 2023 '유동차입금'=단기차입금+유동성장기차입금(2026-11-01). 단기·장기 접두는 실제 계정이라 제외


def _sub_ok(nm, sec, comb):
    """소계 줄 nm이 comb(구성 줄들)의 합일 수 있는가 — 금액이 맞은 뒤에 한 번 더 보는 이름·구간 점검(2026-12-31 공시 원문 대조).
    금액만 보면 우연히 맞는 실제 계정을 지운다: 두산 2024 별도 '비유동리스부채' 1,572.8억 = 유동리스부채 286.9 + 사채 1,285.9, 태왕이앤씨 2024 비유동 '사채' 80억 = 유동성장기부채 10 + 유동성사채 70,
    현대제철·호텔롯데 '사채', 디와이에이·대호특수강 '유동차입금', JW중외제약 2024 연결 비유동 '차입부채' 251억 ≒ 단기리스 43.5 + 장기리스 208.7(±0.5%)
    ① 구간: 소계와 구성 줄의 유동·비유동이 둘 다 알려져 있으면 같아야 함 ② 종류: '리스부채'는 리스끼리, '사채'는 사채끼리, '차입금·차입부채'는 차입금·사채가 하나라도 있어야 함"""
    if sec and any(c[4] and c[4] != sec for c in comb):
        return False
    base = _re.sub(r"^(비유동|유동)", "", nm)
    if base == "리스부채":
        return all("리스" in c[0] for c in comb)
    if base == "사채":
        return all("사채" in c[0] for c in comb)
    if base in ("차입금", "차입부채", "차입금및사채"):
        return any("리스" not in c[0] for c in comb)
    return True


def _sub_same(nm, other):
    """금액이 같은 두 줄 가운데 소계형 이름 nm을 지워도 되는가. '및'으로 이은 이름은 그 구성 이름이 상대 줄과 겹칠 때만 —
    2026-12-31 LS 2026 3Q 별도: '유동성장기차입금및유동성사채' 1,000억이 금액만 같은 '단기차입금' 1,000억 때문에 지워짐"""
    if _re.search(r"차입부채|합계|총계", nm) or "및" not in nm:
        return True
    return any(p and (p in other or other in p) for p in nm.split("및"))


def _drop_subtotals(cand, sec=None):
    """소계 줄 제거(2026-10-31 전수 점검: BNK캐피탈·롯데캐피탈 등 금융사는 '차입부채'(=사채+차입금 소계)와 구성항목을 함께 적어
    총차입금이 실제의 1.8배로 나옴 — 43개사 148행). 이름이 아니라 금액으로 판정한다:
    ① 소계형 이름(차입부채·합계·총계·및, 또는 수식어 없는 차입금·사채 등)의 금액이 다른 줄 2개 이상의 합과 일치(±0.01%)하면 제외
    ② 두 줄 금액이 같고 이름이 다르면(스팩: '전환사채'='차입부채') 소계형 이름(차입부채·합계·총계·및) 쪽을 제외
    ('단기차입부채'처럼 소계가 아닌 실제 계정은 금액이 다른 줄의 합과 맞지 않으므로 그대로 남는다)
    2026-12-31: 금액이 맞아도 구간(유동·비유동)이나 종류가 어긋나면 우연으로 보고 남긴다(_sub_ok·_sub_same). sec(이름, ord) → '유동'|'비유동'|None"""
    from itertools import combinations
    n = len(cand)
    if n < 2:
        return cand
    cs = [(c[0], c[1], c[2], c[3], sec(c[0], c[3]) if sec else None) for c in cand]
    drop = set()
    for i, (nm, v, _, _, sc) in enumerate(cs):
        if not v or not (_BOR_SUB.search(nm) or _BOR_BARE.fullmatch(nm)):
            continue      # 소계일 수 있는 이름에만 적용 — 네패스 '단기차입금'이 다른 세 줄 합과 우연히 일치해 지워진 사례(2026-10-31 사전검증)
        others = [(j, c[1]) for j, c in enumerate(cs) if j != i and j not in drop and c[1]]
        tol = abs(v) * (0.005 if nm == "차입부채" else 0.0001) + 1   # 이름이 정확히 '차입부채'인 줄만 ±0.5%('단기차입부채' 같은 실제 계정이 우연히 맞는 것 방지): DB캐피탈·RCI파이낸셜 '차입부채'가 사채+차입금과 0.06% 차이(발행비용 차감)로 안 지워짐(2026-11-01 배포 후 검증)
        # ② 같은 금액·다른 이름
        same = [j for j, w in others if abs(w - v) <= tol and cs[j][0] != nm]
        if same and _BOR_SUB.search(nm) and not all(_BOR_SUB.search(cs[j][0]) for j in same) and any(_sub_same(nm, cs[j][0]) and _sub_ok(nm, sc, [cs[j]]) for j in same):
            drop.add(i); continue
        # ① 다른 줄 2개 이상의 합(줄 수가 많으면 조합 폭발 방지: 상위 12개만)
        pool = sorted(others, key=lambda x: -abs(x[1]))[:12]
        hit = False
        for k in range(2, min(len(pool), 6) + 1):
            for comb in combinations(pool, k):
                if abs(sum(w for _, w in comb) - v) <= tol and _sub_ok(nm, sc, [cs[j] for j, _ in comb]):
                    hit = True; break
            if hit:
                break
        if hit:
            drop.add(i)
    return [c for i, c in enumerate(cand) if i not in drop]


def _bor_sign(cand):
    """2026-12-31 차입금 줄의 부호(공시 원문 대조): 부채는 음수일 수 없는데 전산자료에서 부호가 뒤집혀 총차입금에서 빼지던 줄을 양수로 —
    한진칼 2025 별도 '유동성장기차입금' −350억, 로젠 2025 별도 '장기차입금' −2,532억, 에스케이쉴더스 '현재가치할인차금,장기차입금' −23,534억(장기차입금을 차감 계정으로 공시).
    진짜 할인차금(같은 이름의 본계정 줄이 따로 있고 그보다 작음: 중앙일보 '장기차입금현재가치할인차금' −6.6억)은 빼는 항목이므로 음수로 — 로젠 2024.3월 연결은 양수로 적혀 더해지던 것"""
    out = []
    for nm, v, aid, o in cand:
        if "할인차금" in nm:
            base = _re.sub(r"현재가치할인차금|[,·]", "", nm)
            v = -abs(v) if any(c[0] == base and c[1] > abs(v) for c in cand) else abs(v)
        elif v < 0:
            v = abs(v)
        out.append((nm, v, aid, o))
    return out


def borrow_items(rows):
    """재무상태표 차입성 부채 세부 → [{nm, amt, kind, cur}] (cur: '유동'|'비유동'|None).
    총차입금(_borrowings)과 같은 후보·중복 규칙을 쓰므로 합계가 KPI 총차입금과 일치한다.
    유동/비유동: ① 계정명(유동성·단기 / 장기·비유동) ② 없으면 재무상태표의 유동부채·비유동부채 구간 위치(ord)로 판정"""
    cand = []
    bs = [r for r in rows if r.get("sj_div") == "BS"]
    for r in bs:
        if not r.get("thstrm_amount"):
            continue
        nm = _norm_nm(r.get("account_nm")); aid = r.get("account_id") or ""
        by_id = bool(_BOR_ID.search(aid)) and not _BOR_ID_EX.search(aid)
        by_nm = (bool(_BOR_NM.search(nm)) and not _BOR_EX.search(nm)) or bool(_BOR_FIN.match(nm)) or bool(_BOR_ADD.fullmatch(nm))
        if by_id or by_nm:
            cand.append((nm, r["thstrm_amount"], aid, r.get("ord")))
    if not cand:
        return []
    cand = _bor_sign(cand)
    # 2026-11-19 켄코아에어로스페이스: '단기차입금및사채'·'장기차입금및사채'가 소계가 아니라 실제 계정(그 아래 구성항목 없음)인데
    # 이름에 '및'이 있다는 이유로 버려져 총차입금이 2025년 441억 → 241억으로 과소. 소계 여부는 _drop_subtotals가 금액(구성항목 합 일치)으로 판정하므로 이름 기준 제거는 하지 않는다
    # 유동/비유동 구간(ord): DART 재무상태표 행은 소계(유동부채·비유동부채)가 먼저 오고 세부가 뒤따름(헤더 선행) — 아니면 반대로 해석
    def _ord(name):
        for r in bs:
            if _norm_nm(r.get("account_nm")) == name and r.get("ord") is not None:
                return r["ord"]
        return None
    o_cl, o_ncl, o_tl = _ord("유동부채"), _ord("비유동부채"), _ord("부채총계")
    if o_tl is not None and o_ncl is not None and o_tl < o_ncl:
        o_tl = None                                    # 2026-10-30 대한항공: XBRL 순번이 유동부채 42 → 부채총계 51 → 비유동부채 52 로 소계가 세부보다 앞에 와 비유동 차입금(53·56)이 '구분불명'이 됨 → 부채총계 상한을 쓰지 않음
    o_ca = _ord("유동자산"); o_cash = next((r["ord"] for r in bs if "현금및현금성자산" in _norm_nm(r.get("account_nm")) and r.get("ord") is not None), None)
    hdr_first = True if (o_ca is None or o_cash is None) else o_ca < o_cash
    def pos_cur(o):
        if o is None or o_cl is None or o_ncl is None:
            return None
        if hdr_first:
            return "유동" if o_cl < o < o_ncl else "비유동" if o > o_ncl and (o_tl is None or o < o_tl) else None
        return "유동" if o < o_cl else "비유동" if o_cl < o < o_ncl else None
    def cur_of(nm, o):
        # 순서: '비유동'(…의비유동성부분 포함) → '유동성·단기·유동'('유동성장기부채'는 유동) → 재무상태표 위치
        # 2026-12-21 초록뱀미디어: '유동차입금및비유동차입금(사채포함)의유동성대체부분'(XBRL 표준 유동 차입금 계정)이 이름의 '비유동' 때문에 비유동으로 분류됨 → '…유동성(대체)부분'으로 끝나면 유동
        # 2026-12-31 성우하이텍: '유동리스부채를포함한유동차입금및비유동차입금의유동성대체부분합계'도 유동. 가비아·티에이치엔·스모트로닉·제이앤티씨·한진: '…의비유동성대체부분'(장기차입금)까지 유동으로 분류됨 → 앞에 '비'가 없을 때만
        nm = nm.replace("유동화", "")            # '유동화채무'·'자산유동화차입금'의 '유동'은 유동부채라는 뜻이 아님(2026-12-31)
        return "유동" if _re.search(r"(?<!비)유동성(대체)?부분(합계)?$", nm) else "비유동" if "비유동" in nm else "유동" if ("유동성" in nm or _BOR_CUR.search(nm)) else "비유동" if _BOR_NON.search(nm) else pos_cur(o)
    use = _drop_subtotals(cand, cur_of)
    seen, out = set(), []
    for nm, v, aid, o in use:
        if (nm, v) in seen:
            continue
        seen.add((nm, v))
        cur = cur_of(nm, o)
        if cur is None and _bor_kind(nm) in ("일반사채", "CB", "BW", "EB"):
            cur = "비유동"                        # 위치 판정 불가(ord 없음)한 '사채'류 — 1년 내 만기분은 '유동성사채'로 따로 공시되므로 본계정은 비유동
        out.append({"nm": nm, "amt": v, "kind": _bor_kind(nm), "cur": cur})
    # 2026-12-30 KCC건설: 사채 액면과 순액(할인발행차금 차감)을 같은 이름으로 함께 적어 총차입금이 두 번 더해짐 → text_fix.json net_bond에 적은 회사만 액면 줄을 뺀다
    if rows and rows[0].get("corp_code"):
        try:
            import sys as _sys
            _root = str(__import__("pathlib").Path(__file__).resolve().parent.parent)
            if _root not in _sys.path:
                _sys.path.append(_root)
            import text_fix as _tf
            if rows[0]["corp_code"] in _tf.net_bond_corps():
                x = _tf._dup_bonds([[i["nm"], i["kind"], i["cur"], i["amt"]] for i in out])
                out = [i for n, i in enumerate(out) if n not in x]
        except Exception as e:  # noqa
            print("[text_fix] 사채 액면 제외 실패:", repr(e), flush=True)
    return out


def borrow_doubt(rows, items=None):
    """총차입금 「확인 필요」 까닭(2026-12-31). 주석을 봐야 가를 수 있어 규칙으로는 값을 바꾸지 않고 세기만 한다. 반환 [까닭]
      묶음: 차입금·사채 줄이 하나도 없는데(리스만 있거나 없음) 「기타금융부채」처럼 차입금이 섞여 있을 수 있는 줄이 부채총계의 5%가 넘음(현대리바트·LF·일동제약).
            「매입채무 및 기타채무」에 묶은 회사(에이치피오·성우전자)는 정상 회사와 이름이 같아 여기서 가르지 못함
      섞임: 총차입금에 「(비)유동금융부채」·「단기·장기금융부채」 줄이 통째로 들어감 — 미지급금·보증금·금융보증·파생상품이 섞여 있을 수 있음(SBS·원텍·코스맥스)"""
    items = borrow_items(rows) if items is None else items
    bs = [(_norm_nm(r.get("account_nm")), r.get("thstrm_amount") or 0) for r in rows if r.get("sj_div") == "BS"]
    tl = next((v for n, v in bs if n in ("부채총계", "부채합계", "부채") and v), 0)
    out = []
    fin = [i for i in items if _BOR_FIN.match(i["nm"])]
    if fin:
        out.append("섞임")
    if tl > 0 and not any(i["kind"] != "리스" for i in items) and sum(v for n, v in bs if v > 0 and _BOR_MIX.fullmatch(n)) > tl * 0.05:
        out.append("묶음")
    return out


def _borrowings(rows):
    """총차입금(근사) v2: 재무상태표에서 차입성 부채를 모은다(세부는 borrow_items). 반환 (금액 or None, 근거 문자열)"""
    items = borrow_items(rows)
    if not items:
        return None, ""
    return sum(i["amt"] for i in items), "+".join(sorted({i["nm"] for i in items}))[:300]


def _norm_nm(nm):
    """계정명 정규화: 공백·주석표시 '(주석15)'·앞 번호 'Ⅰ.','1.','(1)' 제거 — 정확 일치 매칭 누락 방지"""
    import re
    s = (nm or "").replace(" ", "").replace("\u3000", "")
    s = re.sub(r"\((주석|주|Note|\*)[^)]*\)|<[^>]*>|\[[^\]]*\]", "", s)
    s = re.sub(r"^(\(\d+\)|([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+|[IVXㅣl]+|\d+|[가-하])[.)])", "", s)   # 'ㅣ.영업활동…'(자모 ㅣ를 로마자 Ⅰ로 쓴 표, 에스피엘)
    s = re.sub(r"^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫIVX]+[.)]?(?=[가-힣])|^[.·]+(?=[가-힣])", "", s)          # 'III영업이익(손실)'·'ⅩII.당기순손실'·'.매출액'(2026-12-26)
    s = re.sub(r"\([A-Za-z&,\-/']+\)$", "", s)                                               # '영업수익(Operatingincome)'
    if s.endswith(")") and "(" not in s:
        s = s[:-1]                                                                          # '매출액)'
    return s


_REV_PARTS = ("이자수익", "수수료수익", "리스수익", "할부금융수익", "할부수익", "렌탈수익", "임대료수익", "기타영업수익", "보험수익", "신용카드수익", "카드수익",
              "수수료매출", "기타매출", "상품매출", "제품매출", "용역매출", "임대수익", "금융상품관련순손익", "유가증권관련수익", "배당수익", "배당금수익")


def _rev_fallback(rows, op):
    """매출(영업수익) 합계 줄이 없을 때(2026-10-28 삼성카드·신한카드·빗썸 반기):
    ① 손익계산서에 '영업비용' 합계 줄이 있으면 영업이익 + 영업비용 (항등식)
    ② 아니면 '영업이익·영업비용' 줄보다 위(영업 구간)에 있는 수익 구성 줄의 합 — 영업외 구간의 이자·배당수익은 제외
    → (값, 출처) 또는 (None, None)"""
    d = {}
    for r in rows:                                          # ⓪ 매출원가 + 매출총이익(항등식) — 매출 줄 이름이 제각각인 감사보고서('고객과의계약에서생기는수익'·'매출액및지분법이익'·'.매출액', 2026-12-26)
        if r["sj_div"] in ("IS", "CIS") and r.get("thstrm_amount") is not None:
            d.setdefault(_norm_nm(r["account_nm"]), r["thstrm_amount"])
    cg = next((v for n, v in d.items() if n.startswith(("매출원가", "영업원가"))), None)
    gp = next((v for n, v in d.items() if _re_mod.fullmatch(r"매출총(이익|손익|손실|이익\(손실\))", n)), None)
    if cg and gp is not None:
        return abs(cg) + gp, "매출원가+매출총이익"
    isr = sorted([r for r in rows if r["sj_div"] in ("IS", "CIS")], key=lambda r: (r["sj_div"] != "IS", r.get("ord") if r.get("ord") is not None else 10**6))
    if not isr:
        return None, None
    for sj in ("IS", "CIS"):
        part = [r for r in isr if r["sj_div"] == sj]
        exp = [r for r in part if _norm_nm(r["account_nm"]) in ("영업비용", "영업비용합계", "영업비용계", "영업비용총계")]
        if exp and op is not None and exp[0].get("thstrm_amount") is not None:
            return op + abs(exp[0]["thstrm_amount"]), "영업이익+영업비용"
    for sj in ("IS", "CIS"):
        part = [r for r in isr if r["sj_div"] == sj]
        if not part or any(r.get("ord") is None for r in part):
            continue
        head = []
        for r in part:
            if _norm_nm(r["account_nm"]) in ("영업비용", "영업이익", "영업이익(손실)", "영업손익", "영업손실", "영업비용합계"):
                break
            head.append(r)
        vals = [r["thstrm_amount"] for r in head if _norm_nm(r["account_nm"]) in _REV_PARTS and r.get("thstrm_amount")]
        if vals and len(head) < len(part):
            return sum(vals), "영업수익 구성 합"
    return None, None


import re as _re_mod
# ── 신종자본증권(2026-11-19 전 회사 계정명 전수 점검: 재무상태표 7종·현금흐름표 87종·자본변동표 80종 계정명 기준) ──
# 종류: 신종자본증권 / 하이브리드증권 / 영구채·영구사채·영구전환사채·영구교환사채 (아이톡시 '신종배당증권' 오기 포함)
_HY_NM = _re_mod.compile(r"신종자본증권|신종자본|신종배당증권|하이브리드(자본)?증권|하이브리드채권|영구채|영구사채|영구전환사채|영구교환사채|영구후순위채")
# 분배금 표기: 배당(47사)·이자지급(32사)·분배금(10사)·수익분배금·이익분배금·이익분여 …
_HY_DIST = _re_mod.compile(r"수익분배|이익분배|분배|배당|이자|이익분여")
# 분배가 아닌 거래: 발행·상환·발행비용·전환·교환·행사·상환손실·환입·증감·반환·거래원가·수수료, (금융사 투자자산) 취득·매입·수취
_HY_NOTDIST = _re_mod.compile(r"발행|상환|취득|매입|수취|수입|전환|교환|행사|손실|환입|증가|감소|반환|거래원가|수수료")
_HY_CF_IDS = {"dart_DividendsPaidToHybridBond", "dart_InterestPaidToHybridBond"}          # 표준계정코드: 계정명이 '신종자본증권 현금유출'(롯데카드)처럼 모호할 때만 보조
_HY_SCE_IDS = {"dart_DividendToHybridBond", "dart_InterestExpenseForHybridBond"}         # 자본변동표 '신종자본증권 손익'(한국가스공사)
_HY_EQ = _re_mod.compile(r"^(연결)?(신종자본증권|신종자본|하이브리드(자본)?증권|하이브리드채권|영구채|영구사채|영구전환사채|영구교환사채|영구후순위채)(\(자본\))?$")
_HYBRID_RE, _HYBRID_EX, _HYBRID_EQ_RE, _HYBRID_EQ_EX = _HY_NM, _HY_NOTDIST, _HY_EQ, _re_mod.compile(r"$^")   # 진단(신종점검) 호환용 별칭


def _hy_kind(nm, aid, sj):
    """신종자본증권 관련 줄의 성격: 'dist'(분배금·배당·이자) | 'other'(발행·상환 등) | None(신종 아님).
    종류 이름(예: 영구'전환'사채)을 먼저 떼고 나머지 말로 판정한다 — '영구전환사채 이자지급'이 '전환' 제외어에 걸리지 않게."""
    m = _HY_NM.search(nm or "")
    if not m:
        return None
    rest = nm[:m.start()] + nm[m.end():]
    if _HY_NOTDIST.search(rest):
        return "other"
    if _HY_DIST.search(rest):
        return "dist"
    if (sj == "CF" and aid in _HY_CF_IDS) or (sj == "SCE" and aid in _HY_SCE_IDS):
        return "dist"
    return "other"


def _int_fallback(rows, k):
    """이자비용 출처 체인(2026-11-19 사용자 지적: 풀무원식품 금융비용 소계 138.6억이 이자비용으로 표시됨).
    ① 손익계산서 본문 이자비용(발생) ② 현금흐름표 이자의 지급(현금) ③ 금융비용(출처 표기)
    신종자본증권: hybrid_dist = 분배금(① 현금흐름표 ② 없으면 자본변동표 — hybrid_src에 출처), hybrid_eq = 재무상태표 잔액,
    hybrid_note = 신종 흔적(발행·상환·분배)은 있는데 잔액·분배금이 계정명으로 분리되지 않은 경우의 안내(추정 금액은 넣지 않는다)"""
    if k.get("int_exp") is not None:
        k["int_src"] = "이자비용"
    elif k.get("int_paid") is not None:
        k["int_exp"], k["int_src"] = abs(k["int_paid"]), "이자지급(CF)"
    elif k.get("fin_cost") is not None:
        k["int_exp"], k["int_src"] = k["fin_cost"], "금융비용"
    else:
        k["int_src"] = None
    cf, sce, trace, flow = {}, {}, False, set()
    for r in rows:
        sj = r.get("sj_div")
        if sj not in ("CF", "SCE") or r.get("thstrm_amount") in (None, 0):
            continue
        nm = _norm_nm(r["account_nm"])
        kind = _hy_kind(nm, r.get("account_id") or "", sj)
        if kind is None:
            continue
        trace = True
        _m = _HY_NM.search(nm); _rest = nm[:_m.start()] + nm[_m.end():]
        if _re_mod.search(r"상환|감소|반환|매입", _rest) and "손실" not in _rest:
            flow.add("상환")
        elif _re_mod.search(r"발행(?!비|수수료)|증가", _rest) and "환입" not in _rest:
            flow.add("발행")
        if kind == "dist":
            d = cf if sj == "CF" else sce
            d[nm] = max(d.get(nm, 0), abs(r["thstrm_amount"]))      # 같은 이름이 여러 줄이면(자본변동표 열 반복) 큰 값 하나
    if cf:
        k["hybrid_dist"], k["hybrid_src"] = sum(cf.values()), "CF"
    elif sce:
        k["hybrid_dist"], k["hybrid_src"] = sum(sce.values()), "SCE"
    else:
        k["hybrid_dist"], k["hybrid_src"] = None, None
    in_bor = {i["nm"] for i in borrow_items(rows)}                    # '영구전환사채'·'영구사채'는 이름의 '사채'로 이미 총차입금에 들어감 → 잔액에서 제외(이중 계상 방지)
    he, inb = None, False
    for r in rows:
        if r.get("sj_div") != "BS" or r.get("thstrm_amount") in (None, 0):
            continue
        nm = _norm_nm(r["account_nm"])
        if _HY_EQ.match(nm):
            trace = True
            if nm in in_bor:
                inb = True
            else:
                he = (he or 0) + r["thstrm_amount"]
    k["hybrid_eq"] = he
    miss = [t for t, v in (("잔액", he if not inb else 1), ("분배금", k["hybrid_dist"])) if v is None]
    note = [("·".join(miss) + " 미분리")] if (trace and miss) else []
    if inb:
        note.append("잔액은 총차입금에 포함")
    if note and he is None and not inb:              # 2026-11-19 사용자 '그런 건은 신종이 있다고 표시만': 잔액이 본문에 없을 때 화면에 '있음'으로 표시 — 당기 발행·상환 여부를 함께 남긴다(상환만 있으면 잔존 여부 불명)
        note += [f"당기 {t}" for t in ("발행", "상환") if t in flow]
    k["hybrid_note"] = " · ".join(note) or None


_NA = object()


def _other_dist(con, cc, y, rc, fs):
    """다른 기준(연결↔별도) 재무제표의 신종자본증권 분배금 — 그 기준 재무제표가 없으면 _NA"""
    o = "OFS" if fs == "CFS" else "CFS"
    rows = [dict(r) for r in con.execute("SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (cc, str(y), rc, o))]
    if not rows:
        return _NA
    k2 = {}
    _int_fallback(rows, k2)
    return k2.get("hybrid_dist")


def _hybrid_disclosed(con, cc, y, rc, fs, k):
    """재무상태표에 신종자본증권 줄이 없을 때(풀무원식품·SK텔레콤 등 과반) 정기보고서 「신종자본증권 미상환 잔액」 표(hybrid_out, 액면)로 잔액을 채운다.
    ① 그 기준(연결/별도)으로 명시된 금액 ② 연결: 기준 표시 없는 표(ANY, 관행상 연결) / 별도: 자기 회사 표(OWN)
    ③ 별도에 ANY, 연결에 OWN은 두 기준의 분배금이 같을 때만(= 같은 증권) — 풀무원(별도)에 연결 합계 3,985억이 들어가는 것을 막는다. 연결 재무제표가 없는 회사는 ANY를 별도에 그대로.
    금액 0은 '잔액 공시 0'으로만 남긴다(화면 '공시 0'). 재무상태표 금액이 있으면 손대지 않는다."""
    note = k.get("hybrid_note") or ""
    if k.get("hybrid_eq") is not None or "총차입금에 포함" in note:
        return
    try:
        rows = {r[0]: r[1] for r in con.execute("SELECT fs_div, amt FROM hybrid_out WHERE corp_code=? AND bsns_year=? AND reprt_code=?", (cc, str(y), rc))}
    except Exception:  # noqa — 표가 아직 없음
        return
    if not rows:
        return
    d = k.get("hybrid_dist")
    def same():
        o = _other_dist(con, cc, y, rc, fs)
        if o is _NA:
            return fs == "OFS"                      # 연결 재무제표가 없는 회사: 기준 없는 표 = 별도
        return d is not None and o is not None and abs(d - o) <= 0.02 * max(d, o)
    amt = rows.get(fs)
    if amt is None:
        first, second = ("ANY", "OWN") if fs == "CFS" else ("OWN", "ANY")
        if rows.get(first) is not None:
            amt = rows[first]
        elif rows.get(second) is not None and same():
            amt = rows[second]
    if amt is None:
        return
    keep = ["분배금 미분리"] if (d is None and "분배금" in note) else []
    ta = k.get("total_assets")
    if amt > 0 and ta and amt > ta:                   # 공시 액면이 자산총계보다 크면 단위·표 오독 → 쓰지 않는다(화면은 '있음' 유지)
        return
    if amt > 0:
        k["hybrid_eq"] = amt
        k["hybrid_note"] = " · ".join(["잔액 공시"] + keep)
    elif note:                                        # 신종 흔적은 있는데 표상 기말 잔액 0(기중 상환·전환)
        k["hybrid_note"] = " · ".join(["잔액 공시 0"] + keep)


def _pick(rows, ids, names, sj=None):
    """rows: fin_raw dict 목록. account_id 우선, 없으면 계정명 정확/포함 매칭."""
    for r in rows:                            # 행 순서(재무제표에 먼저 나온 줄) 우선 — 2026-11-19 ids 순서 우선으로 바꿨다가 되돌림: 이자비용은 ids를 하나로 줄여 해결했고, 다른 계정(매출·채권·매입채무 등)의 검증된 동작을 바꿀 이유가 없음
        if r["account_id"] in ids and (sj is None or r["sj_div"] in sj) and r["thstrm_amount"] is not None:   # 2026-11-23: 금액 빈 제목 행(클로봇 '당기순이익(손실)' 귀속 헤더)은 건너뜀
            return r["thstrm_amount"]
    for nm in names:
        for r in rows:
            an = _norm_nm(r["account_nm"])
            if an == nm.replace(" ", "") and (sj is None or r["sj_div"] in sj) and r["thstrm_amount"] is not None:
                return r["thstrm_amount"]
    pat = _FALLBACK_RE.get(tuple(ids))
    if pat and "ifrs-full_CashFlowsFromUsedInOperatingActivities" in ids:
        # 2026-12-31 감사보고서 회사(2025년 영업CF 4,938억 ↔ 원문 4,659억): 이자·법인세를 내기 전인 「영업활동에서 창출된 현금흐름」이 먼저 나와 영업CF로 잡힘 → 그 줄은 다른 영업활동 현금흐름 줄이 없을 때만
        rows = sorted(rows, key=lambda r: "창출" in (r["account_nm"] or ""))
    if pat:                                   # 감사보고서 표의 변형 계정명(2026-10-25: '영업활동으로인한순현금흐름' 등으로 영업CF 누락 6사)
        for r in rows:
            if (sj is None or r["sj_div"] in sj) and r.get("thstrm_amount") is not None and pat.fullmatch(_norm_nm(r["account_nm"])):
                return r["thstrm_amount"]
    return None


def _ni_from_attrib(rows):
    """당기순이익 합계 행이 없을 때 ① '지배기업소유주 귀속' + '비지배지분 귀속'(없으면 지배 귀속만) — 귀속 행이 「당기순이익(손실)의 귀속」 제목 아래 '지배기업의소유주지분'·'비지배지분'으로만 적힌 표(클로봇)도 처리,
    ② 그것도 없으면 법인세비용차감전순이익 − 법인세비용(수익이면 +). 주당순이익·포괄손익 행은 제외. 2026-11-23 kpi진단 56행→38행 뒤 보강"""
    own = nci = None; under = False
    for r in rows:
        if r["sj_div"] not in ("IS", "CIS"):
            continue
        an = _norm_nm(r["account_nm"]); v = r.get("thstrm_amount")
        if "주당" in an or "포괄" in an:
            under = False; continue
        if _re.search(r"순(이익|손실|손익)", an) and (v is None or "귀속" in an) and not _re.search(r"^(지배|비지배|모회사)", an):
            under = True            # 「당기순이익(손실)」 제목 행 또는 「…의 귀속」 행 → 아래 지배/비지배 행이 귀속분
            continue
        if v is None:
            continue
        if own is None and _re.search(r"^(지배기업|지배주주|지배회사|모회사)", an) and ("귀속" in an or under):
            own = v
        elif nci is None and an.startswith("비지배") and ("귀속" in an or under):
            nci = v
        elif under and not _re.search(r"^(지배|비지배)", an):
            under = False
    if own is not None:
        return own + (nci or 0)
    pre = tax = None; tax_sign = -1
    for r in rows:
        if r["sj_div"] not in ("IS", "CIS") or r.get("thstrm_amount") is None:
            continue
        an = _norm_nm(r["account_nm"])
        if pre is None and _re.search(r"^법인세(비용)?차감전(순|계속사업|계속영업)?(이익|손실|손익)", an):
            pre = r["thstrm_amount"]
        elif tax is None and _re.fullmatch(r"법인세(비용|수익|비용\(수익\)|수익\(비용\)|비용\(이익\)|비용\(효익\))?(\(.*\))?", an) and an != "법인세":
            tax = r["thstrm_amount"]; tax_sign = 1 if ("수익" in an and "비용" not in an) else -1
    if pre is not None and tax is not None:
        return pre + tax_sign * tax
    return None


import re as _re
_FALLBACK_RE = {
    ("ifrs-full_CashFlowsFromUsedInOperatingActivities",): _re.compile(r"영업활동(으로|에서|으로부터|으로부터의)?(인한|의|발생한|창출된|조달된)?(순)?현금(흐름|유입|유출|유입\(유출\)|흐름합계)"),
    ("ifrs-full_CashFlowsFromUsedInInvestingActivities",): _re.compile(r"투자활동(으로|에서|으로부터)?(인한|의|발생한)?(순)?현금(흐름|유입|유출|유입\(유출\)|흐름합계)"),
    ("ifrs-full_CashFlowsFromUsedInFinancingActivities",): _re.compile(r"재무활동(으로|에서|으로부터)?(인한|의|발생한)?(순)?현금(흐름|유입|유출|유입\(유출\)|흐름합계)"),
    ("ifrs-full_Assets",): _re.compile(r"(자산|총자산)(총계|합계|총액|계)?(\(.*\))?"),
    ("ifrs-full_ProfitLoss",): _re.compile(r"(?:(연결)?(당기|당해연도|당기의|분기|반기|당분기|당반기|누적분기|누적반기|분기누적|반기누적)(연결)?순?|(연결)?순)(이익|손실|손익)(\(.*\))?"),   # 2026-11-23 '당기연결순이익'·'당기이익'(순 없음)도   # 2026-11-23 태림포장 26.3Q: 표준코드 없이 '분기순이익(손실)'로 올라와 N/A
}


_DA_SRC_COL = {"ok": False}


_DA_MANUAL = None


def _da_manual(con):
    """da_manual.json(저장소 루트) → {(corp_code, 연도, 보고서코드, fs): 상각비(원)}. 종목코드로 적힌 항목은 company 표로 corp_code 변환.
    값은 DART 원문(현금흐름표·주석)을 직접 읽어 확인한 것만 넣는다(추정값 금지)."""
    global _DA_MANUAL
    if _DA_MANUAL is None:
        _DA_MANUAL = {}
        try:
            import json as _j
            from pathlib import Path as _P
            f = _P(__file__).resolve().parent.parent / "da_manual.json"
            for e in (_j.loads(f.read_text(encoding="utf-8")).get("items") or []) if f.exists() else []:
                cc = e.get("corp_code")
                if not cc and e.get("stock_code"):
                    r = con.execute("SELECT corp_code FROM company WHERE stock_code=?", (e["stock_code"],)).fetchone()
                    cc = r[0] if r else None
                if not cc and e.get("name"):                 # 비상장(종목코드 없음)은 회사명이 정확히 하나일 때만
                    r = con.execute("SELECT corp_code FROM company WHERE corp_name=?", (e["name"],)).fetchall()
                    cc = r[0][0] if len(r) == 1 else None
                    if not cc:
                        print(f"[da_manual] 회사 못 찾음: {e['name']} ({len(r)}건)", flush=True)
                if cc and e.get("da"):
                    _DA_MANUAL[(cc, str(e["year"]), e["reprt"], e["fs"])] = float(e["da"])
        except Exception as ex:  # noqa
            print("[kpi] da_manual.json 읽기 실패:", ex)
    return _DA_MANUAL


def build_kpi(con, corp_code, bsns_year, reprt_code="11011"):
    if not _DA_SRC_COL["ok"]:
        for _ddl in ("ALTER TABLE fin_kpi ADD COLUMN da_src TEXT", "ALTER TABLE fin_kpi ADD COLUMN pretax REAL",
                     "ALTER TABLE fin_kpi ADD COLUMN int_src TEXT", "ALTER TABLE fin_kpi ADD COLUMN int_paid REAL", "ALTER TABLE fin_kpi ADD COLUMN hybrid_dist REAL", "ALTER TABLE fin_kpi ADD COLUMN fin_cost REAL", "ALTER TABLE fin_kpi ADD COLUMN hybrid_eq REAL",
                     "ALTER TABLE fin_kpi ADD COLUMN hybrid_src TEXT", "ALTER TABLE fin_kpi ADD COLUMN hybrid_note TEXT"):
            try:
                con.execute(_ddl)
            except Exception:  # noqa — 이미 있음
                pass
        _DA_SRC_COL["ok"] = True
    for fs_div in ("CFS", "OFS"):
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM fin_raw WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?",
            (corp_code, bsns_year, reprt_code, fs_div))]
        if not rows:
            continue
        k = {}
        for key, (ids, names) in KPI_MAP.items():
            sj = ("BS",) if key in ("total_assets", "total_liab", "equity", "cash", "cur_assets", "cur_liab", "receivables", "inventory", "capital", "payables", "contract_assets", "contract_liab", "advances") else \
                 ("CF",) if key in ("cfo", "dep", "amort", "rou_dep", "cfi", "cff", "capex_ppe", "capex_int", "disp_ppe", "disp_int", "tax_paid", "int_paid") else ("IS", "CIS")
            k[key] = _pick(rows, ids, names, sj)
        if k.get("cash") is None and k.get("total_assets") is not None:
            # 2026-12-31 미래에셋컨설팅: 재무상태표 이름이 「현금및예치금」이라 현금이 빔. 그 줄에는 현금이 아닌 예치금이 섞여 있어(연결 2024: 1,492억 중 현금 1,454억) 그대로 쓰지 않고 현금흐름표의 기말 현금 줄이 있을 때만 그 금액을 쓴다
            dep = next((r["thstrm_amount"] for r in rows if r["sj_div"] == "BS" and _norm_nm(r["account_nm"]) in ("현금및예치금", "현금과예치금") and r["thstrm_amount"]), None)
            end = next((r["thstrm_amount"] for r in rows if r["sj_div"] == "CF" and _re.fullmatch(r"(당기말|기말|분기말|반기말)의?(현금및현금성자산|현금)|현금및현금성자산의?기말(잔액)?", _norm_nm(r["account_nm"])) and r["thstrm_amount"]), None)
            if dep and end and 0 < end <= dep * 1.001:
                k["cash"] = end
        # 2026-12-31 이수화학 연결: 재무활동의 「신종자본증권 이자의 지급」이 먼저 나와 이자지급액으로 잡힘(신종 이자는 hybrid_dist에 따로 있어 두 번 셈) → 신종이 아닌 이자 지급 줄이 있으면 그것을 쓴다
        ip = _pick([r for r in rows if not (r["sj_div"] == "CF" and _hy_kind(_norm_nm(r["account_nm"]), r["account_id"] or "", "CF"))], *KPI_MAP["int_paid"], ("CF",))
        if ip is not None:
            k["int_paid"] = ip
        if k.get("net_income") is None:            # 2026-11-23 kpi진단: 합계 행 없이 귀속 행만 있는 연결(엔젯·펌텍코리아·라이온켐텍 등 56행) → 지배 귀속 + 비지배 귀속
            k["net_income"] = _ni_from_attrib(rows)
        _int_fallback(rows, k)                     # 2026-11-19 이자비용 출처 체인 + 신종자본증권 분배금
        _hybrid_disclosed(con, corp_code, bsns_year, reprt_code, fs_div, k)
        if k.get("revenue") is None:              # 2026-10-28: 금융업(카드·캐피탈)·일부 비상장은 매출 합계 줄이 없음 → 영업이익+영업비용 또는 영업수익 구성 합
            k["revenue"], k["_rev_src"] = _rev_fallback(rows, k.get("op_income"))
        # 상각비: 계정명 패턴으로 재탐색 (합산 계정 '감가상각비와무형자산상각비' 우선, 없으면 감가+무형+사용권 합)
        _da_from_rows(rows, k)
        # 차입금 근사: BS 계정명 키워드 합(중복 방지: 정확 일치만)
        k["borrowings"], k["_bor_src"] = _borrowings(rows)
        if k["borrowings"] is None and k.get("total_liab") is not None:
            # 2026-10-25 확인(고영·PN풍년·YW·KNN 등 사업보고서 원문 대조): 재무상태표에 차입성 계정이 아예 없거나 금액이 0이면 '차입금 없음' = 0.
            # 차입성으로 보이는 계정에 금액이 있는데 못 잡은 경우는 비워 둔다(진단 대상)
            hit = [r for r in rows if r["sj_div"] == "BS" and (r.get("thstrm_amount") or 0) != 0
                   and _re.search(r"차입|사채|리스부채|어음|유동화", _norm_nm(r["account_nm"])) and not _re.search(r"매입채무|미지급|선수|충당|이연|채권", _norm_nm(r["account_nm"]))]
            if not hit:
                k["borrowings"], k["_bor_src"] = 0, "차입성 계정 없음"
        eq, rev = k.get("equity"), k.get("revenue")
        k["debt_ratio"] = round(k["total_liab"] / eq * 100, 1) if k.get("total_liab") and eq else None
        k["op_margin"] = round(k["op_income"] / rev * 100, 1) if k.get("op_income") is not None and rev else None
        k["cogs_ratio"] = round(k["cogs"] / rev * 100, 1) if k.get("cogs") is not None and rev else None
        k["net_borrow_ratio"] = round((k["borrowings"] - (k.get("cash") or 0)) / eq * 100, 1) \
            if k.get("borrowings") is not None and eq else None
        k["net_borrowings"] = (k["borrowings"] - (k.get("cash") or 0)) if k.get("borrowings") is not None else None
        da = [abs(x) for x in (k.get("dep"), k.get("amort"), k.get("rou_dep")) if x is not None]
        cands = [("본문", sum(da) if da else None)]
        for tbl in ("da_xbrl", "da_notes"):            # XBRL 주석 → 주석 변동표(2026-10-24) 순 폴백
            try:
                x = con.execute(f"SELECT da, dep, amort, rou FROM {tbl} WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND da IS NOT NULL",
                                (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
                v = abs(x[0]) if x else None
                if x and tbl == "da_notes" and x[1] and v is not None and v < abs(x[1]) * 0.999:
                    # 2026-12-22 사용자 '분기 EBITDA<영업이익 207건 바로 착수': 주석 변동표 합계가 유형자산 감가상각비보다 작음(무형·사용권만 합계로 저장 — HL만도 별도 2026 3Q 합계 112억 vs 유형 471·무형 112·사용권 71억)
                    #   → 합계 대신 구성요소 합(유형+무형+사용권). 반기 합계(311+74+47=433억)도 같은 방식이라 기간 간 일관
                    v = sum(abs(c) for c in x[1:] if c)
                cands.append((tbl, v))
            except Exception:  # noqa
                cands.append((tbl, None))
        # 상식 점검(2026-10-26 HL D&I 2026 반기: 주석 변동표 오독으로 상각비 3,195억(실제 약 90억) → EBITDA 왜곡):
        # 직전 연간 상각비를 기간 비율로 환산한 값의 1/4~4배 밖이거나 총자산의 25% 초과면 버리고 다음 후보
        ref = pa = None
        growth = 1.0
        try:
            # 2026-10-30 소노인터내셔널: 직전 연간이 비어 2021(232억)을 기준으로 삼아 2023·2024(1,029억·1,094억, 실제 증가)를 버림 → 바로 전 해만 기준으로
            pr = con.execute("""SELECT da, revenue FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code='11011' AND bsns_year=? AND da IS NOT NULL""",
                             (corp_code, fs_div, str(int(bsns_year) - 1))).fetchone()
            if pr and pr[0]:
                pa = abs(pr[0])
                _mm = {"11013": 3, "11012": 6, "11014": 9}.get(reprt_code)
                if _mm and pr[1] and k.get("revenue") and pr[1] > 0:
                    growth = max(1.0, k["revenue"] / (pr[1] * _mm / 12))   # 2026-12-22 HD건설기계(합병)·HD현대마린엔진: 매출이 커진 만큼 상각비도 커짐 → 분기 상한을 매출 증가율만큼 늘림
                ref = abs(pr[0]) * {"11013": 0.25, "11012": 0.5, "11014": 0.75}.get(reprt_code, 1.0)
        except Exception:  # noqa
            pass
        cap = None                                     # 같은 사업연도 연간 상각비가 있으면 분기·반기 누적은 그 비율 이내(2026-10-29 동부건설 2025 반기 156억 > 연간 152억 오독)
        if reprt_code != "11011":
            try:
                sa = con.execute("SELECT da FROM fin_kpi WHERE corp_code=? AND fs_div=? AND reprt_code='11011' AND bsns_year=? AND da IS NOT NULL",
                                 (corp_code, fs_div, bsns_year)).fetchone()
                if sa and sa[0]:
                    cap = abs(sa[0]) * 1.05                 # 2026-10-31: 0.5/0.8 비율은 상반기 비중이 큰 회사·연간값이 일부 항목만 잡힌 경우(미래에셋증권·현대해상 반기 ≒ 연간 81%)를 잘못 버림(375행) → 누적 분기·반기는 연간을 넘을 수 없다는 상한만
            except Exception:  # noqa
                pass
        ta = k.get("total_assets")
        ofs_da = None                                  # 2026-12-21 LS오토모티브: 연결 상각비(주석 파서 194·206억)가 별도(631·647억)보다 작게 잡혀도 통과 → 연결은 별도를 포함하므로 별도×0.9 미만이면 오독
        if fs_div == "CFS" and reprt_code == "11011":   # 2026-12-22 강남제비스코 2026 1분기: 별도 분기값(XBRL 오독 154억 ≒ 연간 160억)이 틀리면 맞는 연결값(57억)까지 버려 LTM EBITDA가 빔 → 연간에만 적용
            try:
                _o = con.execute("SELECT da FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div='OFS' AND da IS NOT NULL",
                                 (corp_code, bsns_year, reprt_code)).fetchone()
                ofs_da = abs(_o[0]) if _o and _o[0] else None
            except Exception:  # noqa
                ofs_da = None
        prev_cum = None                                # 같은 해 앞 분기 누적 상각비(3Q→반기, 반기→1Q)
        _pv = {"11014": "11012", "11012": "11013"}.get(reprt_code)
        if _pv:
            try:
                _p = con.execute("SELECT da FROM fin_kpi WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=? AND da IS NOT NULL",
                                 (corp_code, fs_div, bsns_year, _pv)).fetchone()
                prev_cum = abs(_p[0]) if _p and _p[0] else None
            except Exception:  # noqa
                prev_cum = None
        _others = [(t, x) for t, x in cands if x and t != "본문"]
        try:
            _dx = con.execute("SELECT da FROM da_direct WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND da > 0",
                              (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
            if _dx:
                _others.append(("da_direct", _dx[0]))
        except Exception:  # noqa
            pass
        # 2026-12-23 KT·NAVER 2025 반기·3Q, 2026 1Q: XBRL 분기 보고서의 유형자산 감가상각비가 여러 기간에 원 단위까지 똑같음(직전 연간 열을 읽음 — KT 별도 24,647억)
        #   → 같은 회사·구분의 다른 기간과 구성요소 금액이 완전히 같으면 그 분기 XBRL 값은 버림(총액만 비교하던 전기열 점검은 사용권만 바뀌면 못 잡음)
        stale_x = False
        if reprt_code != "11011":
            try:
                _c = con.execute("SELECT dep, amort, rou FROM da_xbrl WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND da IS NOT NULL",
                                 (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
                for _i, _col in enumerate(("dep", "amort", "rou")):
                    if _c and _c[_i] and abs(_c[_i]) >= 1e8 and con.execute(
                            f"SELECT 1 FROM da_xbrl WHERE corp_code=? AND fs_div=? AND {_col}=? AND NOT (bsns_year=? AND reprt_code=?) LIMIT 1",
                            (corp_code, fs_div, _c[_i], bsns_year, reprt_code)).fetchone():
                        stale_x = True
            except Exception:  # noqa
                pass
        _dv = next((x for t, x in _others if t == "da_direct"), None)
        _nsrc = None
        try:
            _r = con.execute("SELECT src FROM da_notes WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
            _nsrc = _r[0] if _r else None
        except Exception:  # noqa
            pass
        _prev_ann = []                                 # 직전 사업연도 연간 상각비 — KPI 값뿐 아니라 모든 출처 후보(전기열 판별용)
        if reprt_code != "11011":
            for _t in ("fin_kpi", "da_xbrl", "da_notes", "da_direct"):
                try:
                    _r = con.execute(f"SELECT da FROM {_t} WHERE corp_code=? AND bsns_year=? AND reprt_code='11011' AND fs_div=? AND da > 0",
                                     (corp_code, str(int(bsns_year) - 1), fs_div)).fetchone()
                    if _r and _r[0]:
                        _prev_ann.append(abs(_r[0]))
                except Exception:  # noqa
                    pass
        def _agree(src, v):
            """다른 출처(XBRL·주석 변동표·주석 직접표) 값이 ±3% 안에서 같으면 독립 확인된 값 — 합병 등으로 실제로 커진 경우(2026-12-22 HD건설기계 반기 1,282억: XBRL·주석 일치)"""
            return any(t != src and abs(x - v) <= v * 0.05 for t, x in _others)   # 2026-12-23 에코프로비엠 2025 3Q: XBRL 840·주석 814억(3.2% 차) → 5%
        k["da"] = None
        rejects = []                                   # (src, v, 사유) — 왜 비었는지 추적용(2026-10-30: AI 보완 1,188건이 사이트에 안 보임)
        def _bad(src, v):
            """상식 점검 — 통과하면 None, 걸리면 사유(2026-11-04: 주석 직접값 보정에도 같은 점검을 쓰려고 함수로 분리, 내용은 그대로)"""
            nonlocal_ref = ref
            if src == "da_xbrl" and stale_x:
                return "XBRL 구성요소가 다른 기간과 동일(전기열)"
            if src != "본문" and any(t != src and x and abs(v - 2 * x) <= v * 0.006 for t, x in _others):
                return "다른 출처의 정확히 2배(소계 이중합산)"   # 2026-12-23 삼성전기 2025 연결 18,494억 = 9,247억×2
            if src == "da_notes" and _nsrc == "ai" and _dv and v > _dv * 1.5:
                return "AI 추출값이 주석 직접값의 1.5배 초과"   # 2026-12-23 디케이티 별도 2026 반기 AI 84.5억(연결 금액) vs 직접표 12.5억
            if src != "본문":
                _lo = [x for t, x in _others if t != src and x]
                if len(_lo) >= 2 and max(_lo) <= min(_lo) * 1.02 and v > max(_lo) * 3:
                    return "나머지 두 출처가 일치하는 값의 3배 초과"   # 2026-12-23 펌텍코리아 2025 연결 XBRL 938억 vs 주석·직접표 139억
            _mq = {"11013": 0.25, "11012": 0.5, "11014": 0.75}.get(reprt_code)
            _ya = (cap / 1.05) if cap else pa
            if _mq and _ya and src == "da_notes" and v < _ya * _mq * 0.35 and not _agree(src, v):
                return f"연간 환산의 35% 미만(연간 {_ya:.0f})"   # 2026-12-23 삼양사 별도 2025 3Q 74억 vs 연간 492억(변동표 일부만 읽음) → 틀린 값 대신 빈칸
            if ta and v > ta * 0.25:
                return "총자산25%초과"
            if ta and src != "본문" and v < ta * 0.000001:
                return "총자산0.0001%미만"   # 2026-10-30 18:40: 0.02% 기준은 지주·증권·보험·건설(자산 대비 상각비 극소)과 1분기 값 754건을 잘못 버림 → 사실상 0인 값만 거르고, 단위 누락은 파서(patch219)와 직전 연간 대조로 막는다
            if nonlocal_ref and ta and pa < ta * 0.0002:
                nonlocal_ref = None              # 2026-10-31: 기준이 되는 직전 연간값 자체가 총자산 대비 0.02% 미만이면(HD현대 2023 연결 12억 — 오독) 기준으로 못 씀 → 점검 생략
            if nonlocal_ref and src != "본문" and not (nonlocal_ref / 8 <= v <= nonlocal_ref * 8):
                return f"직전연간 1/8~8배 밖(ref {nonlocal_ref:.0f})"   # 본문(현금흐름표) 값은 기준 점검 없이 신뢰 — 점검은 주석 오독 방지용(2026-10-26 HL D&I). 1/4~4배는 연결범위 변동·리스 도입·기준값이 일부 항목뿐인 경우 806행을 잘못 버림(2026-10-31) → 1/8~8배(단위 오류 1,000배는 여전히 걸러짐)
            if cap and reprt_code in ("11013", "11012") and v > cap / 1.05 * {"11013": 0.6, "11012": 0.9}[reprt_code] and not _agree(src, v):
                return "같은해 연간 대비 과대(1Q>60%·반기>90%)"   # 2026-12-23 카카오페이 2025 반기 연결 XBRL 449억 vs 연간 495억 → 3Q 369억이 '누적<앞분기'로 빈칸
            if cap and v > cap and not _agree(src, v):   # 2026-12-23 삼성바이오로직스 2025 3Q 연결 5,205억(XBRL·주석·직접표 일치)이 틀린 연간값(3,699억) 상한에 걸려 빈칸
                return f"같은해 연간 비율 초과(cap {cap:.0f})"
            _m = {"11013": 3, "11012": 6, "11014": 9}.get(reprt_code)
            if _m and pa and src != "본문" and v > abs(pa) * _m / 12 * 1.8 * growth and not _agree(src, v):
                return f"분기누적>직전연간×{_m}/12×1.8(ref {abs(pa):.0f})"   # 2026-12-22 강남제비스코 별도 2026 1분기 154억(XBRL 유형자산 변동표 오독) vs 직전 연간 160억
            if prev_cum and src != "본문" and v < prev_cum * 0.98 and not _agree(src, v):
                return f"누적<앞분기누적(앞 {prev_cum:.0f})"   # 2026-12-22: 3Q 누적이 반기 누적보다 작으면 분기 상각비가 음수(EBITDA<영업이익) → 틀린 출처, 다음 후보
            if ofs_da and src != "본문" and v < ofs_da * 0.9:
                return f"연결<별도×0.9(별도 {ofs_da:.0f})"
            if reprt_code != "11011" and any(abs(v - x) <= x * 0.0005 for x in _prev_ann) and not _agree(src, v):   # 2026-12-23 SK하이닉스 별도 2026 3Q 100,204억(주석·직접표 일치)이 2025 연간 주석값 100,040억과 0.16% 차로 오판 → 0.05%·출처 일치 시 제외
                return "직전연간 후보와 동일(전기열)"   # 2026-12-23 LG이노텍 2025 반기 연결 XBRL 10,457억 = 2024 연간 XBRL값(KPI는 직접표 12,800억이라 못 잡음) → 3Q 8,628억이 '누적<앞분기'로 빈칸
            if reprt_code != "11011" and pa and abs(v - pa) <= pa * 0.003:
                return "직전연간과 동일(전기열)"   # 분기·반기 값이 직전 연간과 똑같으면 전기(연간) 열을 읽은 것(2026-10-29 CJ대한통운 별도 2026 반기 1,996억 = 2025 연간)
            return None
        for src, v in cands:
            if v is None:
                continue
            why = _bad(src, v)
            if why:
                rejects.append((src, v, why)); continue
            k["da"] = v
            k["da_src"] = src                      # 2026-10-31 사용자 결정(A안): 상각비 출처를 KPI에 남겨 사이트에서 '추정' 표시 — 본문(현금흐름표)이 아니면 주석 파서/AI 값
            break
        # 2026-11-04 사용자 승인: 같은 보고서 주석의 '비용의 성격별 분류'·'현금흐름표 조정' 표 값(da_direct)이 고른 값보다 1% 넘게 크면 그 값으로 보정.
        #   XBRL이 사용권·무형 상각을 회사 자체 태그로 공시해 유형자산분만 잡히거나(노루홀딩스 2026 반기 연결 104.9억 vs 원문 140.9억),
        #   본문 값이 깨진 경우(삼표시멘트 별도 3.0억 vs 245.7억)를 바로잡음. 고른 값이 더 크면 그대로(영업외 상각·표 오독 가능성) — 주석 값도 같은 상식 점검 통과해야 함
        try:
            dd = con.execute("SELECT da, how FROM da_direct WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND da > 0",
                             (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
        except Exception:  # noqa
            dd = None
        if dd and (not k.get("da") or k["da"] < dd[0] * 0.99) and not _bad("da_direct", dd[0]):   # 다른 후보가 모두 없거나 버려진 경우도 주석 직접값으로 채움
            if k.get("da"):
                rejects.append((k.get("da_src"), k["da"], f"주석 직접값보다 작음({dd[1]} {dd[0]:.0f})"))
            k["da"], k["da_src"] = dd[0], f"da_direct:{dd[1]}"
        # 2026-11-09 사용자 승인('2번까지 진행해'): AI 원문 판정(verify_ai, Sonnet) 정정 — 아래를 모두 만족할 때만
        #   ① 근거 숫자가 원문에 있고 구성항목 합 = 합계([근거확인]) ② AI 값 < 판정 당시 사이트 값(과대 계상만 정정) ③ AI 값 ≥ 주석 직접값×0.99(과소 오독 방지)
        #   ④ 판정 당시 사이트 값이 지금 고른 값과 같음(입력이 바뀌었으면 무효) ⑤ 상식 점검 통과 — 표본 원문 대조 3/3 일치(티맥스소프트·INVENI·대동)
        try:
            av = con.execute("""SELECT ai_val, site_val, alt_val, reason FROM ai_verify WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND field='da'
                                AND (reason LIKE '[원문확인]%' OR reason LIKE '[근거확인v2]%') AND ai_val > 0""", (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
            # 2026-11-09 재시도: 발췌 확대(상각 들어간 표 전체·사용권 문장)+사용권 누락 차단 후 재판정 표본에서 반영 후보 7건 모두 원문과 일치(직접 대조 5건)
            #   → 개선판 판정('[근거확인v2]')은 자동 반영, 반영 뒤 무작위 10건을 원문 대조해 1건이라도 틀리면 v2 반영 전부 되돌림
            # 2026-11-09 수정: '[근거확인]'만으로 반영했더니 10건 중 3건(제이티비씨 연결·별도, 상보 연결)이 사용권 상각비를 빠뜨려 오히려 틀어짐
            #   → 사람이 DART 원문으로 대조해 맞다고 표시한 '[원문확인]' 행만 반영(자동 반영 중단)
        except Exception:  # noqa
            av = None
        # 2026-11-09 기간열수정 뒤 상보 연결: 사이트 값이 판정 당시(8.7억)와 달라져(6.1억) 원문확인 값 6.8억이 빠짐
        #   → 사람이 원문 대조한 '[원문확인]'은 현재 값과 무관하게 반영, 자동 판정(v2)은 판정 당시 값과 같을 때만
        human = bool(av and str(av[3] or "").startswith("[원문확인]"))
        if (av and k.get("da") and (abs(k["da"] - av[0]) > av[0] * 0.005 if human else (abs(k["da"] - av[1]) <= av[1] * 0.005 and av[0] < av[1] * 0.99))
                and (not av[2] or av[0] >= av[2] * 0.99) and not _bad("da_ai_verify", av[0])):
            rejects.append((k.get("da_src"), k["da"], f"AI 원문 판정으로 정정({av[0]:.0f})"))
            k["da"], k["da_src"] = av[0], "da_ai_verify"
        # 2026-12-26 사용자 "1번 당장 하고": 분기 상각비가 튀는 칸을 Sonnet이 원문과 대조(30건 표본 29건 원문 일치, 틀린 1건은 합계 검산에서 걸러짐) → 합계확인 행만 교체
        try:
            jv = con.execute("SELECT ai_val FROM ai_verify WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND field='da_ok' AND ai_val > 0",
                             (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
        except Exception:  # noqa
            jv = None
        if jv and not (ta and jv[0] > ta * 0.25) and (k.get("da") is None or abs(k["da"] - jv[0]) > jv[0] * 0.005):
            if k.get("da"):
                rejects.append((k.get("da_src"), k["da"], f"AI 원문 대조로 정정({jv[0]:.0f})"))
            k["da"], k["da_src"] = jv[0], "da_ai_verify:원문"
        # 2026-12-30 사용자 승인('그렇게 해'): 주석을 넓은 제목으로 다시 읽은 현금흐름 조정 표(da_cfx). ① 저장값이 조정 표보다 작고 직접 규칙도 같은 값 ② 저장값이 크면 '성격별' 표와 조정 표가 서로 일치할 때만
        try:
            cx = con.execute("SELECT v, nat, how FROM da_cfx WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=? AND v > 0 AND nat > 0",
                             (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
        except Exception:  # noqa
            cx = None
        if cx and abs(cx[1] - cx[0]) <= cx[0] * 0.03 and not (ta and cx[0] > ta * 0.25):
            _d0 = k.get("da")
            if _d0 is None or _d0 < cx[0] * 0.97 or (_d0 > cx[0] * 1.03 and cx[2] == "성격별"):
                if _d0:
                    rejects.append((k.get("da_src"), _d0, f"현금흐름 조정 표로 정정({cx[0]:.0f})"))
                k["da"], k["da_src"] = cx[0], "da_direct:조정표(원문확인)"
        _mv = _da_manual(con).get((corp_code, str(bsns_year), reprt_code, fs_div))
        if _mv is not None:
            # 2026-12-23 사용자 승인('그렇게 해'): DART 원문을 사람이 직접 읽어 확인한 상각비(da_manual.json) — 자동 후보·상식 점검보다 우선
            if k.get("da") is not None and abs(k["da"] - _mv) > _mv * 0.005:
                rejects.append((k.get("da_src"), k["da"], f"원문확인값으로 교체({_mv:.0f})"))
            k["da"], k["da_src"] = _mv, "원문확인"
        if k.get("da") is None:
            _amt = lambda sj, pat: [abs(r.get("thstrm_amount") or 0) for r in rows if r["sj_div"] in sj and _re.search(pat, _norm_nm(r["account_nm"] or "")) and (r.get("thstrm_amount") or 0)]
            _nmc = con.execute("SELECT corp_name FROM company WHERE corp_code=?", (corp_code,)).fetchone()
            if _nmc and _re.search(r"(?<!메)리츠|REIT|부동산투자회사", _nmc[0] or ""):
                # 2026-12-28 사용자 'ESR켄달스퀘어리츠 EBITDA 비어있네': 별도 재무상태표에 자회사·관계기업 지분만 있고 상각할 자산(투자부동산·유형·무형·사용권)이 없으면 상각비는 0
                _bs, _dep = [r for r in rows if r["sj_div"] == "BS"], _amt(("BS",), r"투자부동산|유형자산|무형자산|사용권|건물|임차권|영업권")
                # 투자부동산을 공정가치모형으로 평가하는 리츠는 감가상각을 하지 않음 — 보고서 원문으로 확인한 회사·적용 시작 사업연도만(2026-12-28: 제이알 '2025년 6월 말 원가모형→공정가치모형 전환', SK리츠 2025.06 분기부터 공정가치모형 주석)
                _fv = {"SK리츠": "2025", "제이알글로벌리츠": "2025"}.get((_nmc[0] or "").strip())
                if _fv and str(bsns_year) >= _fv:
                    k["da"], k["da_src"] = 0.0, "투자부동산 공정가치모형(감가상각 없음)"
                elif ta and len(_bs) >= 8 and sum(_dep) < ta * 0.001 and not _amt(("IS", "CIS", "CF"), r"상각"):
                    k["da"], k["da_src"] = 0.0, "상각 대상 자산 없음"
                else:                                  # 손익계산서와 현금흐름표에 같은 감가상각비가 적혀 있으면 직전 기간과 차이가 커도 원문값(NH올원리츠 2026 반기 37.0억)
                    _i, _c = _amt(("IS", "CIS"), r"^감가상각비$"), _amt(("CF",), r"^감가상각비$")
                    if _i and _c and abs(_i[0] - _c[0]) <= _c[0] * 0.001 and cands[0][1]:
                        k["da"], k["da_src"] = cands[0][1], "본문(손익·현금흐름 일치)"
        if k.get("da_src") == "da_notes":
            try:
                ns = con.execute("SELECT src FROM da_notes WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
                k["da_src"] = f"da_notes:{ns[0]}" if ns and ns[0] else "da_notes"
            except Exception:  # noqa
                pass
        try:
            con.execute("CREATE TABLE IF NOT EXISTS da_reject (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, src TEXT, v REAL, reason TEXT, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
            con.execute("DELETE FROM da_reject WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (corp_code, bsns_year, reprt_code, fs_div))
            if k["da"] is None and rejects:
                con.execute("INSERT INTO da_reject VALUES (?,?,?,?,?,?,?,datetime('now'))", (corp_code, bsns_year, reprt_code, fs_div, rejects[0][0], rejects[0][1], " / ".join(f"{s}:{r}" for s, _, r in rejects)))
        except Exception:  # noqa
            pass
        k["ebitda"] = (k["op_income"] + k["da"]) if k.get("op_income") is not None and k["da"] is not None else None
        ie = abs(k["int_exp"]) if k.get("int_exp") else None
        hy = abs(k["hybrid_dist"]) if k.get("hybrid_dist") else 0
        k["interest_cover"] = round(k["ebitda"] / (ie + hy), 1) if k.get("ebitda") is not None and (ie or hy) else None   # EBITDA/(이자비용+신종자본증권 분배금) 2026-11-19
        k["borrow_dep"] = round(k["borrowings"] / k["total_assets"] * 100, 1) \
            if k.get("borrowings") is not None and k.get("total_assets") else None
        k["cur_ratio"] = round(k["cur_assets"] / k["cur_liab"] * 100, 1) if k.get("cur_assets") and k.get("cur_liab") else None
        k["recv_turn"] = round(rev / k["receivables"], 1) if rev and k.get("receivables") else None       # 연환산은 사이트에서 분기 보정
        k["inv_turn"] = round(rev / k["inventory"], 1) if rev and k.get("inventory") else None
        k["nd_ebitda"] = round(k["net_borrowings"] / k["ebitda"], 1) if k.get("net_borrowings") is not None and k.get("ebitda") and k["ebitda"] > 0 else None
        k["net_margin"] = round(k["net_income"] / rev * 100, 1) if k.get("net_income") is not None and rev else None
        k["borrow_op"] = round(k["borrowings"] / k["op_income"], 1) if k.get("borrowings") is not None and k.get("op_income") and k["op_income"] > 0 else None   # 총차입금/영업이익(배), 적자면 N/A
        k["nwc"] = ((k.get("receivables") or 0) + (k.get("inventory") or 0) - (k.get("payables") or 0)) \
            if any(k.get(x) is not None for x in ("receivables", "inventory", "payables")) else None      # 순운전자본 근사(매출채권+재고−매입채무)
        k["nwc_proj"] = (k["nwc"] + (k.get("contract_assets") or 0) - (k.get("contract_liab") or 0) - (k.get("advances") or 0)) \
            if k.get("nwc") is not None else None        # 수주산업형: +미청구공사 −초과청구공사 −선수금
        # 현금흐름: CAPEX(순액) = 유·무형자산 취득 − 유·무형자산 처분(절대값 기준), FCF = 영업활동CF − CAPEX(순액)
        # 2026-10-24: 계정명 변형·자산별 세분 표시(토지의 취득, 기계장치의 취득 …) 폴백 — dq 'Capex 없음' 180사 대응
        if k.get("capex_ppe") is None or k.get("capex_int") is None or k.get("disp_ppe") is None:
            cf = [(_norm_nm(r["account_nm"]), r["thstrm_amount"]) for r in rows if r["sj_div"] == "CF" and r["account_nm"] and r["thstrm_amount"] is not None]
            # 2026-12-31 에이케이플라자(집기비품·장치장식물·임차자산개량권·호텔비품)·에이치에스효성더클래스(임차자산개량권)·한국파렛트풀(파렛트대여자산): 자산별로 나눠 적은 유형자산 줄이 이름 목록에 없어 설비투자가 적게 나옴
            _ppe = (r"유형자산|기타의?유형자산|토지|건물|구축물|기계장치|차량운반구|비품|집기|집기비품|공기구|공기구비품|공구기구비품|공구와기구비품|기구비품|호텔비품|공구와기구|공구기구|공구|"
                    r"시설장치|시설물|장치장식물|임차자산개량권?|임차자산개량비|임차개량자산|금형|선박|항공기|파렛트대여자산")
            def _sum(pat, excl=r"(처분|매각|감소|회수|보증금|대여(?!자산)|상환|배당|이자|차입|예금|주식|채권|출자|지분|파생|리스부채)"):
                vals = [v for nm, v in cf if _re.search(pat, nm) and not _re.search(excl, nm)]
                return sum(abs(v) for v in vals) if vals else None
            if k.get("capex_ppe") is None:
                k["capex_ppe"] = _sum(rf"^({_ppe}|건설중인자산|임차시설|투자부동산|사용권자산)(의|에대한)?(취득|증가|매입|구입)")
            if k.get("capex_int") is None:
                k["capex_int"] = _sum(r"^(무형자산|산업재산권|소프트웨어|개발비|회원권|영업권|기타의?무형자산|특허권|상표권|라이선스|라이센스)(의|에대한)?(취득|증가|매입|구입)")
            if k.get("disp_ppe") is None:
                k["disp_ppe"] = _sum(rf"^({_ppe}|투자부동산)(의|에대한)?(처분|매각|감소)", excl=r"(손실|이익|취득|증가|보증금)")
        cp = [abs(k[x]) for x in ("capex_ppe", "capex_int") if k.get(x) is not None]
        dp = [abs(k[x]) for x in ("disp_ppe", "disp_int") if k.get(x) is not None]
        k["capex_disp"] = sum(dp) if dp else None
        k["capex"] = (sum(cp) - sum(dp)) if cp else None
        k["fcf"] = (k["cfo"] - k["capex"]) if k.get("cfo") is not None and k["capex"] is not None else None
        # 2026-10-31 보고서 자체의 단위 오류(이큐셀 2025 반기 총자산 1,486,253,622억 = 100만 배, 디와이에이·CMG제약·이트론·에프알텍·진코스텍·다원넥스뷰·대산FB·신영스팩11호 등 26행):
        # DART가 제출된 XBRL 값을 그대로 주므로 우리 쪽 파싱 문제가 아님. 앞뒤 기간 총자산과 50배 이상 차이(또는 0)면 그 기간 KPI 숫자를 전부 비우고 kpi_flag에 기록 — 틀린 숫자보다 빈칸
        bad = _ta_outlier(con, corp_code, fs_div, bsns_year, reprt_code, k.get("total_assets"))
        if not bad:
            bad = _ta_identity(k.get("total_assets"), k.get("total_liab"), k.get("equity"))
        if bad:
            con.execute("CREATE TABLE IF NOT EXISTS kpi_flag (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, reason TEXT, at TEXT, PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div))")
            con.execute("INSERT OR REPLACE INTO kpi_flag VALUES (?,?,?,?,?,datetime('now'))", (corp_code, bsns_year, reprt_code, fs_div, bad))
            k = {}
            ie = None
        else:
            try:
                con.execute("DELETE FROM kpi_flag WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?", (corp_code, bsns_year, reprt_code, fs_div))
            except Exception:  # noqa
                pass
        rcept = next((r["rcept_no"] for r in rows if r.get("rcept_no")), None)
        if rcept is None:   # 기존 행에 저장된 접수번호 유지
            old = con.execute("SELECT rcept_no FROM fin_kpi WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND fs_div=?",
                              (corp_code, bsns_year, reprt_code, fs_div)).fetchone()
            rcept = old["rcept_no"] if old else None
        con.execute("""INSERT OR REPLACE INTO fin_kpi (corp_code, bsns_year, reprt_code, fs_div, revenue, op_income, net_income,
            total_assets, total_liab, equity, cash, borrowings, cfo, debt_ratio, op_margin, net_borrow_ratio,
            net_borrowings, da, ebitda, int_exp, interest_cover, borrow_dep, rcept_no,
            cur_assets, cur_liab, receivables, inventory, capital, cur_ratio, recv_turn, inv_turn, nd_ebitda,
            payables, nwc, net_margin, borrow_op, contract_assets, contract_liab, advances, nwc_proj, cogs, cogs_ratio,
            cfi, cff, capex, capex_ppe, capex_int, fcf, capex_disp, tax_paid, da_src, pretax, int_src, int_paid, hybrid_dist, fin_cost, hybrid_eq, hybrid_src, hybrid_note)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (corp_code, bsns_year, reprt_code, fs_div, k.get("revenue"), k.get("op_income"),
                     k.get("net_income"), k.get("total_assets"), k.get("total_liab"), k.get("equity"),
                     k.get("cash"), k.get("borrowings"), k.get("cfo"), k.get("debt_ratio"),
                     k.get("op_margin"), k.get("net_borrow_ratio"), k.get("net_borrowings"), k.get("da"),
                     k.get("ebitda"), ie, k.get("interest_cover"), k.get("borrow_dep"), rcept,
                     k.get("cur_assets"), k.get("cur_liab"), k.get("receivables"), k.get("inventory"), k.get("capital"),
                     k.get("cur_ratio"), k.get("recv_turn"), k.get("inv_turn"), k.get("nd_ebitda"),
                     k.get("payables"), k.get("nwc"), k.get("net_margin"), k.get("borrow_op"),
                     k.get("contract_assets"), k.get("contract_liab"), k.get("advances"), k.get("nwc_proj"), k.get("cogs"), k.get("cogs_ratio"),
                     k.get("cfi"), k.get("cff"), k.get("capex"), k.get("capex_ppe"), k.get("capex_int"), k.get("fcf"), k.get("capex_disp"), (abs(k["tax_paid"]) if k.get("tax_paid") is not None else None), k.get("da_src"), k.get("pretax"),
                     k.get("int_src"), (abs(k["int_paid"]) if k.get("int_paid") is not None else None), (abs(k["hybrid_dist"]) if k.get("hybrid_dist") is not None else None), (abs(k["fin_cost"]) if k.get("fin_cost") is not None else None), k.get("hybrid_eq"), k.get("hybrid_src"), k.get("hybrid_note")))
    con.commit()


_PORD = {"11013": 1, "11012": 2, "11014": 3, "11011": 4}


def _ta_identity(ta, tl, eq):
    """회계 항등식 점검(2026-10-31 전수 점검): 자산총계와 부채+자본이 5% 넘게 다르면 한쪽이 단위·전기값 오류 —
    우리기술투자 2025 별도 자산총계가 정확히 1/10(934억 vs 부채+자본 9,346억), 900250 반기 5배.
    값을 바꿔 넣지 않고(어느 쪽이 틀렸는지 확정 불가) 사유만 돌려줘 그 기간을 비운다. 1~2% 차이(비지배지분 표시 차이)는 통과"""
    if ta is None or tl is None or eq is None:
        return None
    le = tl + eq
    if le == 0 or ta == 0:
        return None
    if abs(ta - le) > abs(le) * 0.05:
        return f"자산총계≠부채+자본 ({ta:.0f} vs {le:.0f}, {ta / le:.2f}배)"
    return None


def _ta_outlier(con, corp_code, fs_div, bsns_year, reprt_code, ta):
    """총자산이 바로 앞·뒤 기간(둘 다 있으면 둘 다, 하나뿐이면 그 하나)과 50배 이상 차이거나 0이면 사유 문자열, 아니면 None.
    스팩 합병처럼 진짜로 급변하면 다음 기간이 쌓이는 순간 한쪽 이웃과 비슷해져 자동 해제"""
    try:
        rows = con.execute("SELECT bsns_year, reprt_code, total_assets FROM fin_kpi WHERE corp_code=? AND fs_div=? AND total_assets IS NOT NULL AND total_assets > 0 AND NOT (bsns_year=? AND reprt_code=?)",
                           (corp_code, fs_div, bsns_year, reprt_code)).fetchall()
    except Exception:  # noqa
        return None
    if not rows:
        return None
    try:   # 이미 단위 오류로 표시된 기간은 이웃으로 쓰지 않음
        flagged = {(r[0], r[1]) for r in con.execute("SELECT bsns_year, reprt_code FROM kpi_flag WHERE corp_code=? AND fs_div=?", (corp_code, fs_div))}
        rows = [r for r in rows if (r[0], r[1]) not in flagged]
    except Exception:  # noqa
        pass
    if not rows:
        return None
    me = (int(bsns_year), _PORD.get(reprt_code, 4))
    pts = sorted(((int(r[0]), _PORD.get(r[1], 4)), r[2]) for r in rows)
    prev = max((p for p in pts if p[0] < me), default=None)
    nxt = min((p for p in pts if p[0] > me), default=None)
    nb = [p[1] for p in (prev, nxt) if p]
    if not nb:
        return None
    if ta is None:
        return None                                    # 재무상태표가 아직 안 받아진 행(총자산 없음)은 오류가 아님 — 손익 등 다른 값은 그대로 둔다(2026-10-31 다원넥스뷰 2025 1Q가 통째로 지워진 뒤 수정)
    if ta == 0:
        return f"총자산 0(이웃 {nb[0]:.0f})"
    if all(ta >= v * 50 or ta * 50 <= v for v in nb):
        return f"총자산 이웃 기간 대비 50배 이상 차이({ta:.0f} vs {','.join(f'{v:.0f}' for v in nb)})"
    return None


from datetime import date


def latest_interim_plan(today: date | None = None):
    """오늘 기준으로 '최근 분기' 후보 (bsns_year, reprt_code) 를 최신순으로. 제출마감 기준:
    1Q 5/15, 반기 8/14, 3Q 11/14, 사업보고서 3/31(전년도)."""
    d = today or date.today()
    y = d.year
    cands = []
    if d >= date(y, 11, 15):
        cands += [(y, "11014"), (y, "11012"), (y, "11013")]
    elif d >= date(y, 8, 15):
        cands += [(y, "11012"), (y, "11013")]
    elif d >= date(y, 5, 16):
        cands += [(y, "11013")]
    cands += [(y - 1, "11014"), (y - 1, "11012"), (y - 1, "11013")]   # 전년도 분기(연도 초반 대비)
    return cands


def fetch_latest_interim(con, cc, plan):
    """plan 순서로 시도해 처음 데이터가 있는 분기보고서 + 전년 동기 적재. 반환 (year, reprt_code) or None"""
    for y, rc in plan:
        n = fetch_fin_raw(con, cc, str(y), rc)
        if n:
            build_kpi(con, cc, str(y), rc)
            try:
                n2 = fetch_fin_raw(con, cc, str(y - 1), rc)   # 전년 동기
                if n2:
                    build_kpi(con, cc, str(y - 1), rc)
            except Exception as e:  # noqa
                log(con, cc, f"fin_{y-1}_{rc}", "fail", e)
            return y, rc
    return None


import re as _re

_RN = _re.compile(r"(사업보고서|반기보고서|분기보고서)\s*\((\d{4})\.(\d{2})\)")


def resolve_rcepts(cc, acc_mt):
    """DART 공시목록(정기보고서) 1콜 → {(bsns_year, reprt_code): rcept_no}. 보고서명 '(YYYY.MM)'과 결산월로 역산(정정본이 뒤에 오면 최신으로 덮음).
    2026-12-06 da_xbrl에서도 사용(fin_kpi를 갱신하지 않고 접수번호만 알아낼 때 — ':전기' 표시는 build_site 분기 차감 판정에 쓰여 덮어쓰면 안 됨)"""
    from common import dart_get
    acc = int(acc_mt) if str(acc_mt or "").strip().isdigit() else 12
    js = dart_get("list", corp_code=cc, bgn_de="20220101", end_de="20991231", pblntf_ty="A", page_count=100)
    found = {}
    for r in sorted(js.get("list", []), key=lambda r: r["rcept_dt"]):
        m = _RN.search(r["report_nm"])
        if not m:
            continue
        kind, yy, mm = m.group(1), int(m.group(2)), int(m.group(3))
        if kind == "사업보고서":
            by, rc = (yy if acc == 12 else yy - 1), "11011"
        else:
            by = yy if (acc == 12 or mm > acc) else yy - 1
            qn = ((mm - acc - 1) % 12) // 3 + 1          # 결산월 기준 몇 번째 분기말인지
            rc = {1: "11013", 2: "11012", 3: "11014"}.get(qn)
            if not rc or (kind == "반기보고서") != (rc == "11012"):
                continue
        found[(str(by), rc)] = r["rcept_no"]
    return found


def backfill_rcept(con, corp_codes=None):
    """fin_kpi.rcept_no가 비어 있는 회사에 대해 DART 공시목록(정기보고서) 1회 호출로 접수번호 채움.
    보고서명 '(YYYY.MM)'과 결산월로 (bsns_year, reprt_code)를 역산."""
    from common import dart_get, log
    q = """SELECT DISTINCT k.corp_code, c.acc_mt FROM fin_kpi k JOIN company c USING(corp_code) WHERE k.rcept_no IS NULL"""
    targets = [(r["corp_code"], r["acc_mt"]) for r in con.execute(q)]
    if corp_codes:
        targets = [t for t in targets if t[0] in corp_codes]
    n = 0
    for cc, acc_mt in targets:
        try:
            found = resolve_rcepts(cc, acc_mt)
        except Exception as e:  # noqa
            log(con, cc, "rcept", "fail", e)
            continue
        for (by, rc), rn in found.items():
            cur = con.execute("UPDATE fin_kpi SET rcept_no=? WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND rcept_no IS NULL", (rn, cc, by, rc))
            n += cur.rowcount
        con.commit()
    return n


def rebuild_kpi_all(con):
    """fin_raw에서 fin_kpi 전부 재계산 (DART 호출 없음). KPI 정의 변경 시 사용"""
    keys = con.execute("""SELECT DISTINCT corp_code, bsns_year, reprt_code FROM fin_raw
                          ORDER BY corp_code, bsns_year, CASE reprt_code WHEN '11011' THEN 0 WHEN '11013' THEN 1 WHEN '11012' THEN 2 ELSE 3 END""").fetchall()
    # 2026-12-22: 같은 해 연간(상한 기준) → 1Q → 반기 → 3Q 순으로 계산해야 '누적<앞분기누적' 점검이 방금 계산한 앞 분기 값과 비교됨
    for r in keys:
        build_kpi(con, r["corp_code"], r["bsns_year"], r["reprt_code"])
    return len(keys)


def _annual_worker(cc, year):
    """스레드: 최근 사업보고서(연결→별도), 없으면 전년도 — HTTP만. 반환 [(year, fs, list)] 또는 예외"""
    for y in (year, year - 1):
        for fs in ("CFS", "OFS"):
            lst = _fetch_list(cc, y, "11011", fs)
            if lst:
                return [(y, fs, lst)]
    return []


def run_annual_fast(corp_codes, year, con=None, workers=4):
    """연간 재무 빠른 수집: 최근 사업보고서 1건(전체 재무제표, 연결 우선→없으면 별도)으로 당기·전기 2개년을 함께 적재.
    회사당 1~4콜, HTTP는 workers개 병렬(DB 쓰기는 메인 스레드). 시도 결과는 fetch_log(fin_fast)에 남겨 재시도하지 않음. DART 한도 도달 시 중단."""
    import common
    from concurrent.futures import ThreadPoolExecutor
    con = con or connect()
    ensure_cum_table(con)
    cs = list(corp_codes)
    print(f"[fin] 연간 재무 대상 {len(cs)}사 · 병렬 {workers}", flush=True)
    n = i = 0
    with ThreadPoolExecutor(workers) as ex:
        for b in range(0, len(cs), workers * 5):
            batch = cs[b:b + workers * 5]
            futs = [(cc, ex.submit(_annual_worker, cc, year)) for cc in batch]
            stop = False
            for cc, f in futs:
                i += 1
                try:
                    got = f.result()
                    for y, fs, lst in got:
                        store_raw(con, cc, y, "11011", fs, lst, prev=True)
                        build_kpi(con, cc, str(y), "11011")
                        build_kpi(con, cc, str(y - 1), "11011")
                    log(con, cc, "fin_fast", "ok" if got else "empty")
                    n += bool(got)
                except Exception as e:  # noqa
                    log(con, cc, "fin_fast", "fail", e)
                    if common.QUOTA_HIT or "한도" in str(e):
                        stop = True
            con.commit()
            if i % 50 < workers * 5:
                print(f"[fin] {i}/{len(cs)} · 적재 {n} · DART {common.CALLS}콜", flush=True)
            if stop:
                print(f"[fin] DART 한도 도달 — {i}/{len(cs)}에서 중단", flush=True); break
    print(f"[fin] 완료 {i}/{len(cs)} · 적재 {n} · DART {common.CALLS}콜", flush=True)
    return n


def _ofs_worker(cc, year, interim_rc):
    """스레드(HTTP만): 별도(OFS) 연간 최신 1건 + 최신 분기 1건(각 보고서의 전기 열로 전년도·전년동기 보충)"""
    out = []
    for y in (year, year - 1):
        lst = _fetch_list(cc, y, "11011", "OFS")
        if lst:
            out.append((y, "11011", lst)); break
    if interim_rc:
        y, rc = interim_rc
        lst = _fetch_list(cc, y, rc, "OFS")
        if lst:
            out.append((y, rc, lst))
    return out


def run_ofs(corp_codes, year, con=None, workers=4):
    """연결만 있고 별도가 없는 회사의 별도 재무 보강(심사는 연결·별도 병기). 회사당 2콜(연간+최신분기, 전기 열 재사용)."""
    import common
    from concurrent.futures import ThreadPoolExecutor
    con = con or connect()
    ensure_cum_table(con)
    have_ofs = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fin_raw WHERE fs_div='OFS' AND reprt_code='11011'")}
    has_cfs = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fin_raw WHERE fs_div='CFS' AND reprt_code='11011'")}
    tried = {r[0] for r in con.execute("SELECT DISTINCT corp_code FROM fetch_log WHERE job='fin_ofs' AND status IN ('ok','empty')")}
    cs = [c for c in corp_codes if c in has_cfs and c not in have_ofs and c not in tried]
    # 최신 분기: 연결 기준으로 가장 최근에 받은 분기보고서와 같은 보고서
    def latest_q(cc):
        r = con.execute("""SELECT bsns_year, reprt_code FROM fin_raw WHERE corp_code=? AND fs_div='CFS' AND reprt_code<>'11011'
                           AND (rcept_no IS NULL OR rcept_no NOT LIKE '%:전기') GROUP BY 1,2
                           ORDER BY bsns_year DESC, CASE reprt_code WHEN '11014' THEN 3 WHEN '11012' THEN 2 ELSE 1 END DESC LIMIT 1""", (cc,)).fetchone()
        return (r[0], r[1]) if r else None
    print(f"[fin-ofs] 별도 재무 보강 대상 {len(cs)}사 · 회사당 2콜 · 병렬 {workers}", flush=True)
    n = i = 0
    with ThreadPoolExecutor(workers) as ex:
        for b in range(0, len(cs), workers * 5):
            batch = cs[b:b + workers * 5]
            futs = [(cc, ex.submit(_ofs_worker, cc, year, latest_q(cc))) for cc in batch]
            stop = False
            for cc, f in futs:
                i += 1
                try:
                    got = f.result()
                    for y, rc, lst in got:
                        _, filled = store_raw(con, cc, y, rc, "OFS", lst, prev=True)
                        build_kpi(con, cc, str(y), rc)
                        if filled:
                            build_kpi(con, cc, str(int(y) - 1), rc)
                    log(con, cc, "fin_ofs", "ok" if got else "empty")
                    n += bool(got)
                except Exception as e:  # noqa
                    log(con, cc, "fin_ofs", "fail", e)
                    if common.QUOTA_HIT or "한도" in str(e):
                        stop = True
            con.commit()
            if i % 100 < workers * 5:
                print(f"[fin-ofs] {i}/{len(cs)} · 적재 {n} · DART {common.CALLS}콜", flush=True)
            if stop:
                print(f"[fin-ofs] DART 한도 도달 — {i}/{len(cs)}에서 중단", flush=True); break
    print(f"[fin-ofs] 완료 {i}/{len(cs)} · 적재 {n}", flush=True)
    return n


def run_yoy(corp_codes, con=None, workers=4, force=False):
    """전년동기 열 재무상태표 보강: 최신 분기보고서의 '전년 같은 분기'가 전기 열 재사용(손익만)이라 BS가 빈 경우,
    그 분기보고서를 직접 받아 BS 포함 전체로 교체. 연결·별도 각각 1콜.
    force=True(2026-11-20 사용자 '2026.3Q는 있는데 2025.3Q가 비어있다'): 이미 ok/empty로 기록된 건도 다시 조회 — DART가 013(자료 없음)을 돌려준 적 있어도
    (연결 미작성 회사는 그대로 empty) 재확인. --codes로 범위를 좁혀 쓴다."""
    import common
    from concurrent.futures import ThreadPoolExecutor
    con = con or connect()
    ensure_cum_table(con)
    cs = set(corp_codes)
    todo = []
    latest = {}
    for r in con.execute("""SELECT corp_code, fs_div, bsns_year, reprt_code FROM fin_raw
                            WHERE reprt_code<>'11011' AND (rcept_no IS NULL OR rcept_no NOT LIKE '%:전기')
                            GROUP BY corp_code, fs_div, bsns_year, reprt_code"""):
        k = (r[0], r[1]); o = {"11013": 1, "11012": 2, "11014": 3}[r[3]]
        if k not in latest or (r[2], o) > (latest[k][0], latest[k][2]):
            latest[k] = (r[2], r[3], o)
    for (cc, fs), (y, rc, _) in latest.items():
        if cc not in cs:
            continue
        py = str(int(y) - 1)
        has_bs = con.execute("SELECT 1 FROM fin_raw WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=? AND sj_div='BS' LIMIT 1",
                             (cc, fs, py, rc)).fetchone()
        if not has_bs:
            todo.append((cc, fs, py, rc))
    tried = {(r[0], r[1]) for r in con.execute("SELECT corp_code, msg FROM fetch_log WHERE job='fin_yoy' AND status IN ('ok','empty')")}
    if not force:
        todo = [t for t in todo if (t[0], f"{t[1]} {t[2]} {t[3]}") not in tried]
    print(f"[fin-yoy] 전년동기 재무상태표 보강 대상 {len(todo)}건(연결·별도) · 병렬 {workers}{' · 강제 재조회' if force else ''}", flush=True)
    n = i = 0
    with ThreadPoolExecutor(workers) as ex:
        for b in range(0, len(todo), workers * 5):
            batch = todo[b:b + workers * 5]
            futs = [(t, ex.submit(_fetch_list, t[0], t[2], t[3], t[1])) for t in batch]
            stop = False
            for (cc, fs, py, rc), f in futs:
                i += 1
                try:
                    lst = f.result()
                    if lst:
                        store_raw(con, cc, py, rc, fs, lst, prev=False)
                        build_kpi(con, cc, py, rc)
                        n += 1
                    log(con, cc, "fin_yoy", "ok" if lst else "empty", f"{fs} {py} {rc}")
                except Exception as e:  # noqa
                    log(con, cc, "fin_yoy", "fail", e)
                    if common.QUOTA_HIT or "한도" in str(e):
                        stop = True
            con.commit()
            if i % 200 < workers * 5:
                print(f"[fin-yoy] {i}/{len(todo)} · 보강 {n} · DART {common.CALLS}콜", flush=True)
            if stop:
                print(f"[fin-yoy] DART 한도 도달 — {i}/{len(todo)}에서 중단", flush=True); break
    print(f"[fin-yoy] 완료 {i}/{len(todo)} · 보강 {n}", flush=True)
    return n


def run(corp_codes, years, reprt_code="11011", interim=True, annual_years=None):
    """years: 연간(사업보고서) 적재 연도. interim=True면 최근 분기 + 전년 동기 추가.
    오늘 기준 기본: 직전 2개년 연간 + 최근분기·전년동기 = 회사당 (2+2)×2(연결/별도) = 8호출"""
    con = connect()
    if annual_years is None:
        annual_years = years
    plan = latest_interim_plan()
    cs = list(corp_codes)
    quota = False
    for i, cc in enumerate(cs, 1):
        for y in annual_years:
            try:
                n = fetch_fin_raw(con, cc, str(y), "11011")
                if n:
                    build_kpi(con, cc, str(y), "11011")
                log(con, cc, f"fin_{y}", "ok" if n else "empty", f"{n} rows")
            except Exception as e:  # noqa
                log(con, cc, f"fin_{y}", "fail", e)
                if "한도" in str(e):
                    quota = True
                    break
        if not quota and interim:
            try:
                r = fetch_latest_interim(con, cc, plan)
                log(con, cc, "fin_interim", "ok" if r else "empty", str(r))
            except Exception as e:  # noqa
                log(con, cc, "fin_interim", "fail", e)
                if "한도" in str(e):
                    quota = True
        if quota:
            print(f"[fin] DART 일일 한도 도달 — {i}/{len(cs)}에서 중단(내일 --new-only로 이어서)", flush=True)
            break
        if i % 100 == 0:
            print(f"[fin] {i}/{len(cs)}", flush=True)
    try:
        backfill_rcept(con, set(corp_codes))
    except Exception as e:  # noqa
        log(con, "-", "rcept", "fail", e)
    return con
