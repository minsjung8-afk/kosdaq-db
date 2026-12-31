"""오프라인 스모크 테스트: DART 호출 없이 파서·KPI·요약·렌더 검증"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / "collect")]

import common  # noqa
common.DB_PATH = ROOT / "test_smoke.db"
if common.DB_PATH.exists():
    common.DB_PATH.unlink()

from common import connect, now  # noqa
import business, financials, prices, profile  # noqa

con = connect()
CC, SC = "00999999", "999999"
con.execute("INSERT INTO company (corp_code, stock_code, corp_name, market, sector_krx, induty_code, ceo_nm, est_dt, listed_dt, acc_mt, adres, hm_url, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (CC, SC, "테스트전자", "KOSDAQ", "반도체", "26110", "홍길동", "19990301", "20100615", "12", "경기 성남시", "https://x.test", now()))

# 1) 사업의 내용 파서 (DART 원문 구조 모사)
xml = """<DOCUMENT><BODY>
<SECTION-1><TITLE>I. 회사의 개요</TITLE><P>생략</P></SECTION-1>
<SECTION-1><TITLE>II. 사업의 내용</TITLE>
<SECTION-2><TITLE>1. 사업의 개요</TITLE><P>당사는 반도체 &amp; 디스플레이용 검사장비를 제조합니다.</P>
<TABLE><TR><TD>제품</TD><TD>비중</TD></TR><TR><TD>검사장비</TD><TD>82%</TD></TR></TABLE></SECTION-2>
<SECTION-2><TITLE>2. 주요 제품 및 서비스</TITLE><P>주요 고객은 S사, L사입니다.</P></SECTION-2>
</SECTION-1>
<SECTION-1><TITLE>III. 재무에 관한 사항</TITLE><P>생략</P></SECTION-1>
</BODY></DOCUMENT>"""
full, ov = business.extract_business_section(xml)
assert full and "검사장비" in full and "재무에 관한" not in full, full
assert ov and "82%" in ov, ov
con.execute("INSERT INTO business (corp_code,bsns_year,rcept_no,reprt_code,overview_text,full_text,char_len,fetched_at) VALUES (?,?,?,?,?,?,?,?)",
            (CC, "2025", "20260315000001", "11011", ov, full, len(full), now()))
print("[OK] 사업의 내용 파서:", len(full), "chars / 개요:", ov.replace("\n", " ")[:60])

# 2) KPI (fin_raw 모사)
raw = [("BS", "ifrs-full_Assets", "자산총계", 1500e8), ("BS", "ifrs-full_Liabilities", "부채총계", 900e8),
       ("BS", "ifrs-full_Equity", "자본총계", 600e8), ("BS", "ifrs-full_CashAndCashEquivalents", "현금및현금성자산", 100e8),
       ("BS", "-표준계정코드 미사용-", "단기차입금", 300e8), ("BS", "-표준계정코드 미사용-", "장기차입금", 200e8),
       ("IS", "ifrs-full_Revenue", "매출액", 2000e8), ("IS", "dart_OperatingIncomeLoss", "영업이익", 150e8),
       ("IS", "ifrs-full_ProfitLoss", "당기순이익", 100e8), ("CF", "ifrs-full_CashFlowsFromUsedInOperatingActivities", "영업활동현금흐름", 180e8)]
for y in ("2024", "2025"):
    for sj, aid, nm, amt in raw:
        con.execute("INSERT INTO fin_raw VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (CC, y, "11011", "CFS", sj, aid, nm, amt * (1.1 if y == "2025" else 1), None, None, 0, None))
con.commit()
for y in ("2024", "2025"):
    financials.build_kpi(con, CC, y)
k = con.execute("SELECT * FROM fin_kpi WHERE corp_code=? AND bsns_year='2025'", (CC,)).fetchone()
assert abs(k["debt_ratio"] - 150.0) < 0.1 and abs(k["borrowings"] - 550e8) < 1, dict(k)
assert abs(k["net_borrow_ratio"] - 66.7) < 0.1  # (550-110)/660
print("[OK] KPI: 부채비율", k["debt_ratio"], "순차입금/자본", k["net_borrow_ratio"], "영업이익률", k["op_margin"])

# 3) 주가 요약
import random, datetime  # noqa
random.seed(1)
d, p = datetime.date(2023, 10, 20), 10000.0
rows = []
while d <= datetime.date(2026, 10, 16):
    if d.weekday() < 5:
        p *= 1 + random.gauss(0, 0.02)
        rows.append((SC, d.isoformat(), p, p * 1.01, p * 0.99, p, random.randint(50000, 300000)))
    d += datetime.timedelta(days=1)
con.executemany("INSERT INTO price_daily VALUES (?,?,?,?,?,?,?)", rows)
con.commit()
asof = prices.build_summary(con, SC, shares_out=20_000_000)
ps = con.execute("SELECT * FROM price_summary WHERE stock_code=?", (SC,)).fetchone()
assert ps["mcap"] and ps["high_52w"] >= ps["close"] >= ps["low_52w"] and ps["vol_60d"]
print("[OK] 주가요약:", asof, "시총", round(ps["mcap"] / 1e8), "억, 1Y", ps["chg_1y"], "%, vol60", ps["vol_60d"])

# 4) 이벤트/감사의견/주주
con.execute("INSERT INTO audit_opinion VALUES (?,?,?,?,?,?,?)", (CC, "2025", "삼일회계법인", "적정", None, "계속기업 관련 중요한 불확실성", None))
con.execute("INSERT INTO shareholder VALUES (?,?,?,?,?,?,?,?)", (CC, "2025", "홍길동", "본인", "보통주", 6000000, 6000000, 30.0))
con.execute("INSERT INTO shareholder VALUES (?,?,?,?,?,?,?,?)", (CC, "2025", "김배우", "배우자", "보통주", 1000000, 1000000, 5.0))
con.execute("INSERT INTO shareholder VALUES (?,?,?,?,?,?,?,?)", (CC, "2025", "계", "-", "보통주", 7000000, 7000000, 35.0))
con.execute("INSERT INTO minor_shareholder VALUES (?,?,?,?,?,?)", (CC, "2025", 12000, 11000000, 55.0, 99.5))
con.execute("INSERT INTO disclosure_event VALUES (?,?,?,?,?)", (CC, "20260701000001", "20260701", "주요사항보고서(전환사채권발행결정)", "CB"))
con.commit()

# 5) 렌더
md = profile.render(con, CC)
out = ROOT / "profiles"; out.mkdir(exist_ok=True)
(out / "SAMPLE_테스트전자.md").write_text(md, encoding="utf-8")
assert "## 3. 재무현황" in md and "150.0%" in md and "전환사채" in md
print("[OK] 프로필 렌더 → profiles/SAMPLE_테스트전자.md", len(md), "chars")
con.execute("""INSERT INTO report_meta (stock_code, source, source_id, title, publisher, analyst, pub_dt, opinion, target_price, old_target_price, url, fetched_at)
    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (SC, "HK", "1", "테스트전자(999999) 수주 회복", "테스트증권", "김분석", "20250315", "Buy", 15000, 13000, "https://example.test/1", now()))
rid = con.execute("SELECT id FROM report_meta").fetchone()[0]
con.execute("INSERT INTO report_analysis VALUES (?,?,?,?,?,?,?,?,?)", (rid, SC,
    '[{"year":"2025","revenue":2.3e11,"op_income":2.0e10,"net_income":1.5e10,"is_estimate":true}]',
    '{"method":"PER","multiple":12,"base_eps":1250,"base_year":"2025"}',
    '[{"point":"검사장비 수주 회복","evidence":"수주잔고 전년比 +30%"}]', '["고객 집중"]',
    "애널리스트는 2025년 영업이익 200억을 전망. 실제 165억으로 달성률 83%.", 12, now()))
con.commit()
from analyze_report import forecast_vs_actual  # noqa
fva = forecast_vs_actual(con, SC)
assert fva and fva[0]["ach_op"] == 82.5, fva
print("[OK] 전망 vs 실적:", fva[0]["ach_rev"], fva[0]["ach_op"])
for i,(dt,t,src) in enumerate([("2026-10-15","테스트전자, 3분기 영업이익 30% 증가","A경제"),("2026-10-15","테스트전자 3분기 영업익 30%↑…시장 기대 상회","B일보"),("2026-10-14","테스트전자 영업이익 30% 늘어","C뉴스"),("2026-10-10","테스트전자, 신규 검사장비 공급계약 체결","D경제"),("2026-10-02","테스트전자 CB 200억 발행 결정","E뉴스")]):
    con.execute("INSERT INTO news VALUES (?,?,?,?,?,?)", (CC, dt, t, src, f"https://example.test/n{i}", now()))
con.commit()
import build_site  # noqa
build_site.build()
assert (ROOT / "site" / "data" / "c" / f"{SC}.json").exists()
print("[OK] site/ 빌드")

# 8) 상각비 정답 시험(2026-12-24): 원문 표 구조로 파서가 정답을 내는지 + 배포 전 비교가 급변을 막는지
import notes_v2 as _nv, da_guard as _dg  # noqa
_S = lambda t, rows, u, fs="CFS": {"fs": fs, "t": t, "blocks": [{"tbl": {"unit": u, "rows": rows}}]}
_v, _ = _nv.direct_from_secs([_S("비용의 성격별 분류", [["", "공시금액"], ["원재료의 사용액", "4,449,221,988"], ["종업원급여", "2,445,829,559"], ["감가상각비 및 무형자산상각비", "924,679,415"], ["감가상각비", "883,549,830"], ["무형자산상각비", "41,129,585"]], 1000)], "CFS", False)
assert abs(_v - 924679415000) < 1e6, ("삼성전기 2025 소계 이중합산", _v)
_v, _h = _nv.direct_from_secs([_S("비용의 성격별 분류", [["", "공시금액"], ["감가상각 및 무형자산 상각", "127,909"]], 10**6), _S("현금흐름 정보", [["감가상각비", "120,321"], ["사용권자산상각비", "37,608"], ["무형자산상각비", "7,588"], ["투자부동산상각비", "411"]], 10**6)], "CFS", False)
assert abs(_v - 165928e6) < 1e6 and "사용권" in _h, ("대상 2025 사용권 누락", _v, _h)
_n0 = _dg.check(con)
for _i in range(120):
    con.execute("INSERT INTO company (corp_code, stock_code, corp_name, market) VALUES (?,?,?,'KOSPI')", (f"7{_i:07d}", f"7{_i:05d}", f"가드{_i}"))
    for _fs, _da, _rv in (("CFS", 100e8, 1000e8), ("OFS", 15e8, 200e8)):
        con.execute("INSERT INTO fin_kpi (corp_code,bsns_year,reprt_code,fs_div,revenue,op_income,da,ebitda,da_src) VALUES (?,'2025','11011',?,?,1e8,?,?,'본문')", (f"7{_i:07d}", _fs, _rv, _da, _da + 1e8))
_dg.accept(con)
assert _dg.check(con) == 0
con.execute("UPDATE fin_kpi SET da=100e8, ebitda=101e8 WHERE fs_div='OFS' AND corp_code LIKE '7%'")   # 연결 값이 별도 칸에 들어간 사고 재현
assert _dg.check(con) == 120
_c2 = connect(); _dg.apply_hold(_c2)
assert _c2.execute("SELECT da, ebitda FROM fin_kpi WHERE corp_code='70000000' AND fs_div='OFS'").fetchone()[:] == (15e8, 16e8)
assert _c2.execute("SELECT da FROM main.fin_kpi WHERE corp_code='70000000' AND fs_div='OFS'").fetchone()[0] == 100e8
_dg.accept(con); assert _dg.check(con) == 0
print("[OK] 상각비 정답 시험·배포 전 비교")

# 9) 재무 API가 빈 비상장 분기보고서 → 원문 적재(2026-12-24 대주코레스 2026.09)
import periodic_new as _pn, interim_doc as _id, financials as _fi  # noqa
from datetime import date as _date, timedelta as _td  # noqa
_ago = (_date.today() - _td(days=20)).strftime("%Y%m%d")
con.execute("INSERT INTO company (corp_code, stock_code, corp_name, market, acc_mt) VALUES ('80000001','U80000001','원문적재','UNLISTED','12')")
_pn._ensure(con)
for _rn, _dt in (("20261116000803", _ago), ("20261116000899", _date.today().strftime("%Y%m%d"))):      # 뒤쪽은 접수 당일 → 아직 원문을 읽지 않음
    con.execute("INSERT INTO periodic_new (corp_code, rcept_no, rcept_dt, report_nm, bsns_year, reprt_code, status) VALUES ('80000001',?,?,'분기보고서 (2026.09)','2026',?,'대기')", (_rn, _dt, "11014" if _dt == _ago else "11012"))
_row = lambda n, c, p: (n, c, p)
_st = {"OFS": {"BS": {"rows": [("자산총계", 224517375360, 220766122970), ("부채총계", 147183276303, 144469007454), ("자본총계", 77334099057, 76297115516)]},
               "IS": {"rows": [("매출액", 113312814003, 109530523538), ("영업이익", 4328456776, -2779522657), ("당기순이익", 1036983541, -5777035235)]}}}
_id.fetch_document_xml = lambda rn: rn
_id.parse = lambda x: {k2: dict(v2) for k2, v2 in _st.items()}
assert _pn._from_docs(con, _date.today()) == 1
_r = con.execute("SELECT revenue, op_income, equity FROM fin_kpi WHERE corp_code='80000001' AND bsns_year='2026' AND reprt_code='11014' AND fs_div='OFS'").fetchone()
assert _r and tuple(_r) == (113312814003, 4328456776, 77334099057), (tuple(_r) if _r else None)
assert [tuple(x) for x in con.execute("SELECT reprt_code, status FROM periodic_new WHERE corp_code='80000001' ORDER BY 1")] == [("11012", "대기"), ("11014", "반영")]
assert _pn._from_docs(con, _date.today()) == 0
_h2 = '<TABLE><TR><TD ROWSPAN="2">과 목</TD><TD COLSPAN="4">제79(당)기 3분기</TD><TD COLSPAN="4">제78(전)기 3분기</TD></TR><TR>' + '<TD COLSPAN="2">3 개 월</TD><TD COLSPAN="2">누 적</TD>' * 2 + '</TR>' + "".join(
    "<TR>" + "".join(f"<TD>{x}</TD>" for x in r) + "</TR>" for r in [
        ("Ⅰ. 매출액", "", "48,548,253,247", "", "173,664,121,127", "", "33,932,325,140", "", "146,923,571,750"),
        ("1. 제품매출", "47,111,324,104", "", "167,605,505,909", "", "32,729,242,037", "", "142,509,780,208", ""),
        ("가", "1", "", "2", "", "3", "", "4", ""), ("나", "1", "", "2", "", "3", "", "4", ""), ("다", "1", "", "2", "", "3", "", "4", "")]) + "</TABLE>"
_p2 = _id._parse_table_interim(_h2, 1)
assert _p2[0] == ("매출액", 173664121127, 146923571750) and _p2[1][1:] == (167605505909, 142509780208), _p2[:2]
print("[OK] 재무 API가 빈 분기보고서 원문 적재")

# 10) 메자닌 원장(2026-12-30 사용자 '상환이력 로직 재구성') — 값은 모두 공시 원문(표 구조 그대로)
import mezz_ledger as _ml  # noqa
def _T(rows):
    return "<TABLE>" + "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows) + "</TABLE>"
_m_han = _T([["1. 사채의 종류","회차","6","종류","무기명식 이권부 무보증 사모 전환사채"],["2. 사채발행일자","2024년 10월 15일"],["3. 사채발행방법","사모"],["4. 사채만기일","2029년 10월 15일"],["5. 사채의 권면(전자등록) 총액(원)","10,000,000,000"],["6. 취득 대상 사채의 권면(전자등록) 금액(원)","10,000,000,000"],["7. 취득 결정일","2026년 10월 07일"],["8. 취득금액","금액(원)","10,407,070,000"],["산정근거","원금 및 이자"],["지급(예정)일","2026년 10월 15일"],["10. 만기전 취득사유","사채권자의 조기상환청구권(풋옵션) 행사"],["11. 향후 처리계획","사채취득 후 소각예정"],["13. 취득후 사채의 권면(전자등록) 잔액(원)","-"]])
_m_cq = _T([["전환사채(해외전환사채)","3","회차"]])+_T([["1. 만기전 취득 사채에 관한 사항","사채의 종류","무기명식 이권부 무보증 사모 전환사채"],["발행일자","2024-06-28"],["만기일","2027-06-28"],["2. 사채 취득금액 (통화단위)","333,608,100","KRW : South-Korean Won"],["- 취득한 사채의 권면(전자등록)총액 (통화단위)","300,000,000","KRW : South-Korean Won"],["- 취득일자","2026-12-28"],["3. 취득후 사채의 권면(전자등록)총액 (통화단위)","2,200,000,000","KRW : South-Korean Won"],["4. 만기전 취득사유 및 향후 처리방법","- 취득사유 : 풋옵션<P>- 향후 처리방법 : 취득 후 소각(예정)</P>"]])
_m_at = _T([["1. 전환청구권 행사주식수 누계 (주)","179,373"],["※관련공시","2025-02-24 전환사채권발행결정(제2회차)"]])+_T([["청구일자","사채의 명칭","청구금액","전환가액","발행한 주식수","상장일 또는 예정일"],["회차","종류"],["2026-10-21","2","국내 무기명식 이권부 무보증 사모 전환사채","700,000,000원","4,993","140,196","2026-11-06"],["2026-10-21","4","국내 무기명식 이권부 무보증 사모 전환사채","200,000,000원","5,105","39,177","2026-11-06"]])+_T([["회차","발행당시 사채의 권면(전자등록)총액(통화단위)","신고일 현재 미전환사채 잔액 (통화단위)","전환가액(원)","전환가능 주식수"],["2","4,000,000,000","KRW : South-Korean Won","1,216","KRW : South-Korean Won","4,993","0"],["4","1,000,000,000","KRW : South-Korean Won","800,000,000","KRW : South-Korean Won","5,105","156,709"]])
_m_bw = _T([["행사일","사채의 종류","행사금액","신주인수권 행사가액","발행주식수(주)","상장예정일"],["회차","종류"],["2026-11-27","4","무기명식 무보증 사모 신주인수권부사채","1,641,040,000","4,776","343,601","2026-12-18"],["2026-11-30","4","무기명식 무보증 사모 신주인수권부사채","1,000,000,000","4,776","209,380"]])
_m_kh = _T([["1. 구분","전환사채권의 전환청구권 행사"]])+_T([["청구일자","사채의 명칭","청구금액","전환가액","발행한 주식수(주)","상장일 또는 예정일"],["회차","종류"],["2026-09-14","52","제13회 무기명식 무보증 사모 전환사채","600,000,000","5,986","100,233","2026-09-28"],["2026-10-15","52","제13회 무기명식 무보증 사모 전환사채","500,000,000","5,032","99,364","2026-10-29"]])
_m_sell = _T([["1. 사채의 종류","회차","9","종류","무기명식 이권부 무보증 사모 전환사채"],["2. 사채발행일자","2023년 05월 04일"],["4. 사채만기일","2028년 05월 04일"],["5. 사채의 권면(전자등록) 총액(원)","20,000,000,000"],["6. 매도 대상 사채의 만기전 취득내역","매도 대상 사채의 권면(전자등록) 금액(원)","4,625,000,000"],["취득금액(원)","4,982,383,400"],["7. 매도 결정일","2026년 12월 15일"],["8. 매도금액","금액(원)","4,000,000,000"],["9. 매도대금 수령(예정)일","2027년 01월 15일"]])+_T([["매수자명","회사 또는 최대주주와의 관계","선정경위","매도결정 전후 6월이내 거래내역 및 계획","매수한 사채의 권면 금액(원)","비고"],["매수자A","-","x","-","1,300,000,000","-"],["매수자B","-","x","-","1,300,000,000","-"],["매수자C","-","x","-","1,400,000,000","-"]])
_m_eb = _T([["정정일자","2026-12-22"]])+_T([["2. 정정관련 공시서류제출일","2026-12-01"],["3. 정정사유","교환대상주식 환입 수량 정정"],["정정항목","정정전","정정후"],["12. 교환에 관한 사항","621,241","621,242"]])+_T([["1. 사채의 종류","회차","-","종류","외화 해외 교환사채"],["2. 사채발행일자","2023-04-26"],["4. 사채만기일","2030-04-26"],["5. 사채의 권면(전자등록) 총액(원)","662,850,000,000"],["6. 취득 대상 사채의 권면(전자등록) 금액(원)","273,808,610,000"],["지급(예정)일","2026-12-17"],["13. 취득후 사채의 권면(전자등록) 잔액(원)","217,057,390,000"]])
_wd = _T([["2. 정정대상 공시서류의 최초제출일", "2026-09-30"], ["3. 정정사유", "철회"], ["정정항목", "정정전", "정정후"]]) + _T([["1. 만기전 취득 사채에 관한 사항", "사채의 종류", "제11회 무기명식 전환사채"], ["- 취득한 사채의 권면(전자등록)총액 (통화단위)", "-"]])
_nm = {"결정": "주요사항보고서(자기전환사채만기전취득결정)", "취득": "전환사채(해외전환사채포함)발행후만기전사채취득", "매도": "주요사항보고서(자기전환사채매도결정)"}
_P = lambda x, nm, rn: _ml.parse(x, nm, rn)
_g = lambda r, *k: tuple(r[x] for x in k)
assert _g(_P(_m_han, _nm["결정"], "20261007000206")[0], "act", "bond", "round", "amount", "remaining", "eff_dt") == ("취득", "CB", "6", 1e10, 0.0, "2026-10-15")      # 한세엠케이: 결정 10/7, 지급 10/15, '-' = 전량
assert _g(_P(_m_cq, _nm["취득"], "20261228900438")[0], "round", "amount", "remaining", "eff_dt") == ("3", 3e8, 22e8, "2026-12-28")                                    # 씨큐브: 라벨이 '취득후 …총액'
_a = _P(_m_at, "전환청구권행사 (제2회차, 제4회차)", "20261021900548")
assert [_g(r, "act", "round", "amount", "remaining") for r in _a] == [("전환", "2", 7e8, None), ("전환", "4", 2e8, None), ("잔액", "2", None, 1216.0), ("잔액", "4", None, 8e8)], _a   # 에이텀: 한 공시에 두 회차
assert [_g(r, "act", "round", "amount", "eff_dt") for r in _P(_m_kh, "전환청구권ㆍ신주인수권ㆍ교환청구권행사", "20261015800623")] == [("전환", "13", 6e8, "2026-09-14"), ("전환", "13", 5e8, "2026-10-15")]   # 금호전기: 회차 칸 52는 오기, 명칭 제13회
assert _g(_P(_m_sell, _nm["매도"], "20261215000454")[0], "act", "round", "amount", "eff_dt") == ("매도", "9", 4e9, "2027-01-15")                                       # 파인테크닉스: 보유 46.25억 중 40억만 매도
assert _g(_P(_m_eb, "[기재정정]자기교환사채만기전취득결정", "20261222800569")[0], "bond", "round", "remaining", "corr", "orig_dt", "void") == ("EB", None, 217057390000.0, 1, "2026-12-01", 0)
assert _P(_wd, "[기재정정]" + _nm["취득"], "20261012900783")[0]["void"] == 1                                                                                           # 모아라이프플러스: 철회
for _t, _w in (("전환가액ㆍ신주인수권행사가액ㆍ교환가액의조정(안내공시)", None), ("신주인수권행사가액의조정", None), ("전환주식의전환청구권행사(전환우선주)", None), ("주요사항보고서(제3자의전환사채매수선택권행사)", None),
               ("자기교환사채만기전취득결정(자회사의 주요경영사항)", None), ("기타주요경영사항 (자기 전환사채 매도 결정(제9회차) 철회의 건)", "매도철회"), ("신주인수권행사", "행사"), ("전환청구권행사", "행사")):
    assert _ml.classify(_t) == _w, (_t, _ml.classify(_t))
import delta as _dl  # noqa
assert _dl._kind("신주인수권행사가액의조정") == "리픽싱" and _dl._kind("전환가액ㆍ신주인수권행사가액ㆍ교환가액의조정(안내공시)") == "리픽싱"

_E8 = 1e8
def _L(rn, doc, act, amt=None, rem=None, eff=None, **k):
    d = f"{rn[:4]}-{rn[4:6]}-{rn[6:8]}"
    return {**{c: None for c in _ml.COLS}, **dict(rcept_no=rn, seq=0, rcept_dt=d, doc=doc, act=act, bond="CB", round="1", amount=amt, remaining=rem, eff_dt=eff or d, corr=0, void=0, ok=1, ver=1), **k}
def _now(rem, evs, today="2026-12-30", **k):
    return _ml.reconcile({"kind": "CB", "round": "1", "isu_dd": "2024-01-10", "exprd_dd": "2029-01-10", "face": 100 * _E8, "rem": rem, "base_dd": "2026-09-30", **k}, evs, today)
_x = [_L("20261007000001", "취득결정", "취득", 30 * _E8, None, "2026-10-15")]
assert _now(100 * _E8, _x, "2026-10-10")["cur"] == 100 * _E8 and _now(100 * _E8, _x, "2026-10-10")["plan"][0]["dt"] == "2026-10-15"      # 지급일 전 = 예정만 표시, 잔액 그대로
assert _now(100 * _E8, _x)["cur"] == 70 * _E8 and "결정" in _now(100 * _E8, _x)["tag"]                                                    # 지급일 지남 = 일부 취득 차감
assert _now(100 * _E8, _x + [_L("20261015000002", "취득", "취득", 30 * _E8, None)])["cur"] == 70 * _E8                                       # 결정 + 결과 = 한 번만
_c = [_L("20261109000001", "취득", "취득", 10 * _E8, 12 * _E8), _L("20261109000002", "취득", "취득", 10 * _E8, 12 * _E8, corr=1, orig_dt="2026-11-09")]
assert _now(22 * _E8, _c)["cur"] == 12 * _E8 and _now(22 * _E8, [{**e, "remaining": None} for e in _c])["cur"] == 12 * _E8                  # 디에스엠: 정정본을 또 빼지 않음
assert _now(50 * _E8, [_L("20260930000001", "취득", "취득", 20 * _E8, None, "2026-10-05"), _L("20261012000001", "취득", "취득", corr=1, void=1, orig_dt="2026-09-30")])["cur"] == 50 * _E8   # 철회
assert _now(20 * _E8, [_L("20261201000001", "매도결정", "매도", 15 * _E8, None, "2026-12-14"), _L("20261215000001", "행사", "전환", 5 * _E8)])["cur"] == 30 * _E8     # 재매각은 잔액이 늘고 전환은 줄어듦
assert _now(20 * _E8, [_L("20260914000001", "행사", "전환", 6 * _E8, None, "2026-09-14")])["cur"] == 20 * _E8                               # 기준일 전 전환은 이미 보고서에 반영됨
_u = _now(20 * _E8, [_L("20261014000001", "행사", None, ok=0)]); assert _u["cur"] == 20 * _E8 and _u["chk"]                                 # 못 읽은 공시 → 0이 아니라 확인 필요
_b = _now(35 * _E8, [_L("20240902000001", "취득", "취득", 35 * _E8, 0.0)]); assert _b["cur"] == 35 * _E8 and "보유" in _b["chk"]             # 더코디: 이미 되산 사채를 보고서가 잔액에 넣음
_o = _now(35 * _E8, [], exprd_dd="2026-06-30"); assert _o["cur"] == 35 * _E8 and "만기 경과" in _o["chk"]                                     # 만기 지난 사채: 0으로 단정하지 않음
_w = _ml.reconcile({"kind": "BW", "round": "4", "isu_dd": None, "exprd_dd": None, "face": 234 * _E8, "rem": 234 * _E8, "base_dd": "2026-09-30"}, [_L("20261130000001", "행사", "행사", 10 * _E8, bond="BW", round="4")], "2026-12-30")
assert _w["cur"] == 234 * _E8 and "신주인수권" in _w["chk"]                                                                                  # 신주인수권 행사: 현금 납입이면 사채는 남음
assert _now(100 * _E8, [_L("20261030000001", "취득결정", "취득", 100 * _E8, 0.0, bond="EB")])["cur"] == 100 * _E8                           # 같은 회차라도 종류가 다르면 반영하지 않음

_hj = lambda *r: "".join("<tr>" + "".join(f"<td>{c}</td>" for c in x) + "</tr>" for x in r)
_hz = _ml.parse(_hj(["2. 정정대상 공시서류의 최초제출일 :", "2026년 07월 21일"], ["항 목", "정정사유", "정 정 전", "정 정 후"], ["1. 사채의 종류 ~ 13. 기타", "계약 해지", "주1)", "주2)"],
                    ["1. 사채의 종류", "회차", "9", "종류", "무기명식 이권부 무보증 사모 전환사채"], ["2. 사채발행일자", "2023년 05월 04일"], ["매도 대상 사채의 권면(전자등록) 금액(원)", "2,000,000,000"], ["9. 매도대금 수령(예정)일", "2026년 10월 21일"],
                    ["1. 사채의 종류", "회차", "-", "종류", "-"], ["2. 사채발행일자", "-"], ["매도 대상 사채의 권면(전자등록) 금액(원)", "-"], ["9. 매도대금 수령(예정)일", "-"]),
                "[기재정정]주요사항보고서(자기전환사채매도결정)", "20261021000227")
assert len(_hz) == 1 and _hz[0]["void"] == 1 and _hz[0]["round"] == "9", _hz                                                                  # 파인테크닉스: 매도 계약 해지 정정 → 정정 전 금액을 매도로 읽지 않음
_si = _now(0.003 * _E8, [_L("20261029000001", "취득", "취득", 0.003 * _E8, 0.0), _L("20261214000001", "매도결정", "매도", 21.5 * _E8), _L("20261215000001", "행사", "전환", 21.5 * _E8), _L("20261215000001", "행사", "잔액", rem=8.5 * _E8)])
assert _si["cur"] == 8.5 * _E8 and "보유" in _si["chk"], _si                                                                                # 시선AI 4회: 전환 공시 잔액에 회사 보유분이 섞였을 때
assert _ml.legacy([{"rcept_no": "20261209900374", "kind": "전환", "report_nm": "전환주식의전환청구권행사", "amount": None}], []) == []             # 전환주식은 사채가 아님
_st = _now(75 * _E8, [_L("20261012000471", "취득결정", "취득", 75 * _E8, 0.0, "2026-10-13"), _L("20261013000416", "취득결정", "취득", None, None, "2026-10-23", corr=1, orig_dt="2026-10-13"), _L("20261019000339", "취득결정", "취득", 50 * _E8, 25 * _E8, "2026-10-20", corr=1, orig_dt="2026-10-12")])
assert _st["cur"] == 25 * _E8 and _st["flow"] == {"acq": -50 * _E8}, _st                                                                    # STX그린로지스: '미정' 중간 정정

_ru = _now(1056 * _E8, [_L("20261002000001", "취득", "취득", 430 * _E8, 1056 * _E8), _L("20261103000001", "취득", "취득", 276 * _E8, 780 * _E8)], face=1665 * _E8)
assert _ru["cur"] == 780 * _E8 and _ru["flow"] == {"acq": -276 * _E8} and not _ru["chk"], _ru                                                 # 루닛: 보고서가 10/2 취득까지 이미 반영 → 이후 변동에 두 번 세지 않음
_hc = _now(0.0, [_L("20261002000001", "행사", "교환", 40 * _E8), _L("20261002000001", "행사", "잔액", rem=481 * _E8)], face=581 * _E8)
assert _hc["cur"] == 481 * _E8 and _hc["chk"] and _hc["keep"], _hc                                                                             # 한국화장품제조: 보고서 표 0인데 공시에는 잔액이 남음 → 0으로 단정하지 않음
_sh = _now(485 * _E8, [_L("20261008000001", "취득결정", "취득", 97 * _E8, 388 * _E8, "2026-10-29"), _L("20261030000001", "행사", "전환", 170 * _E8), _L("20261030000001", "행사", "잔액", rem=315 * _E8)], face=485 * _E8)
assert _sh["cur"] == 315 * _E8 and "218.0억" in _sh["chk"], _sh                                                                              # 삼현: 전환 공시 잔액에 되산 97억이 섞임
_pt = lambda t, **k: _ml.apply([{"kind": "EB", "name": f"제1회 교환사채 (발행실적표 '{t}')", "isu_dd": "2025-03-28", "exprd_dd": "2030-03-28", "face_amt": 6000 * _E8, "remndr_amt": 0, "report_nm": "분기보고서 (2026.09)", "rcept_no": "20261116000939"}], [], k.get("ev", []), "2026-12-30")
assert _pt("일부상환")[0][0]["cur_amt"] is None and "미확인" in _pt("일부상환")[0][0]["cur_chk"] and _pt("상환전")[0][0]["cur_amt"] == 6000 * _E8 and _pt("전액상환")[0][0]["cur_amt"] == 0   # HD한국조선해양·삼보산업
import mezz  # noqa
_t1 = {"cmpy": "", "knd": "교환사채", "isu": "2025-03-28", "amt": 6000 * _E8, "unit": 1e6, "rate": "", "mtd": "2030-03-28"}; _ot = mezz.issue_table_rows
for _rc, _want in (("일부상환", None), ("상환전", 6000 * _E8), ("전액상환", 0), ("미상환", 6000 * _E8)):
    mezz.issue_table_rows = lambda x, _r=_rc: [{**_t1, "rec": _r}]
    assert mezz.outstanding_from_issue_table("", [{"rcept_no": "1", "kind": "EB", "pymd": "2025-03-28", "face_amt": 6000 * _E8, "tm": "1", "bd_knd": "교환사채"}])[0]["remndr_amt"] == _want, _rc
mezz.issue_table_rows = _ot
_dk = _now(35 * _E8, [_L("20261029000551", "매도결정", "매도", 35 * _E8, None, "2026-11-10"), _L("20261110900774", "매도결정", "매도", void=1, corr=1, orig_dt="2026-10-29")], face=35 * _E8)
assert _dk["cur"] == 35 * _E8 and "보유 중인 35.0억" in _dk["chk"], _dk                                                                        # 더코디 9회: 매도 철회 = 회사가 계속 보유
import tempfile as _tf0  # noqa
_ml.SEED = __import__("pathlib").Path(_tf0.mkdtemp()) / "none.jsonl"                                                                         # 저장소의 실제 재사용 파일이 시험에 섞이지 않게
# 저장 → 채우기(이어하기) → 화면 JSON
con.execute("INSERT INTO company (corp_code, stock_code, corp_name, market, acc_mt) VALUES ('90000001','069640','원장시험','KOSPI','12')")
con.execute("INSERT INTO mezz_outstanding (corp_code, rcept_no, report_nm, kind, name, isu_dd, exprd_dd, face_amt, remndr_amt) VALUES ('90000001','20261116001661','분기보고서 (2026.09)','CB','제6회 무기명식 이권부무보증 사모 전환사채','2024-10-15','2029-10-15',1e10,1e10)")
for _rn, _pd in (("20261016000522", "2026-11-13"), ("20261214000483", "2999-01-14")):                                                     # 시선AI 8회: 납입일이 밀리면 최신 결정만
    con.execute("INSERT INTO mezz_issue (corp_code, rcept_no, kind, tm, face_amt, pymd) VALUES ('90000001',?,'CB','8',5e9,?)", (_rn, _pd))
_docs = {"20261007000206": (_nm["결정"], _m_han), "20261020000001": ("전환가액의조정", ""), "20261021000001": ("신주인수권행사", "<p>표 없음</p>")}
_ml.dart_get = lambda api, **k: {"list": [{"corp_code": "90000001", "rcept_no": r, "report_nm": n} for r, (n, _) in _docs.items()] if k["pblntf_ty"] == "B" else [], "total_page": 1}
_calls = []
_ml.fetch_document_xml = lambda rn: (_calls.append(rn), _docs[rn][1])[1]
_ml.backfill(con, bgn="2026-10-01", limit=1); assert _calls == ["20261007000206"]
_ml.backfill(con, bgn="2026-10-01"); assert _calls == ["20261007000206", "20261021000001"]                                                 # 읽은 공시는 다시 읽지 않음, 가격 조정은 대상 아님
_dj = _ml._load(con, "90000001"); _ml.attach(con, "90000001", _dj)
_s6 = next(o for o in _dj["mezz_out"] if "6회" in o["name"]); _s8 = [o for o in _dj["mezz_out"] if "8회" in o["name"]]
assert _s6["remndr_amt"] == 1e10 and _s6["cur_amt"] == 0 and _s6["cur_dt"] == "2026-10-15" and _s6["cur_src"] == ["20261007000206"], _s6
assert len(_s8) == 1 and "납입 예정" in _s8[0]["name"] and _s8[0]["cur_amt"] is None and _dj["mezz_now"]["cur"] == 0 and _dj["mezz_now"]["base"] == 1e10
assert _ml.compare(con)[0][5] == 0
_nr = _now(20 * _E8, [_L("20261014000001", "행사", None, ok=0, round=None)]); assert _nr["cur"] == 20 * _E8 and _nr["chk"]                    # 회차를 모르는 못 읽은 공시도 확인 필요
con.execute("INSERT INTO disclosure_event (corp_code, rcept_no, rcept_dt, report_nm, flag) VALUES ('90000001','20261201000009','20261201','주요사항보고서(자기전환사채매도결정)','x')")
con.execute("UPDATE mezz_ledger SET ok=0, amount=NULL, remaining=NULL WHERE rcept_no='20261007000206'")
_dj = _ml._load(con, "90000001"); _ml.attach(con, "90000001", _dj); _s6 = next(o for o in _dj["mezz_out"] if "6회" in o["name"])
assert _s6["cur_amt"] == 1e10 and _s6["cur_chk"] and "20261201000009" in _s6["cur_src"]                                                       # 목록에만 있고 못 읽은 공시 → 옛 잔액을 확정값으로 보이지 않음
def _lim(*a, **k):
    raise RuntimeError("DART 자체 일일 한도 8,500콜 도달 — 한도")
_ml.dart_get = _lim; assert _ml.list_window(con, "2026-10-01", "2026-12-30") == []                                                            # 한도에 걸려도 비교는 계속
# 분기말 → 이후 변동 → 현재: 성격별 합이 맞아야 하고, 분기말 뒤 발행분은 보고서 표에 있어도 분기말 잔액에 넣지 않음(이연제약 4·5회)
_ro = lambda n, isu, rem: {"kind": "CB", "name": f"제{n}회 전환사채", "isu_dd": isu, "exprd_dd": "2030-01-10", "face_amt": rem, "remndr_amt": rem, "report_nm": "분기보고서 (2026.09)", "rcept_no": "20261113000001"}
_, _t = _ml.apply([_ro(1, "2024-01-10", 100 * _E8), _ro(4, "2026-10-16", 30 * _E8)], [], [_L("20261015000001", "취득", "취득", 20 * _E8), _L("20261101000001", "행사", "전환", 5 * _E8), _L("20261110000001", "매도결정", "매도", 8 * _E8)], "2026-12-30")
assert (_t["end"], _t["q"], _t["acq"], _t["conv"], _t["sold"], _t["iss"], _t["etc"], _t["cur"]) == ("2026-09-30", 100 * _E8, -20 * _E8, -5 * _E8, 8 * _E8, 30 * _E8, 0, 113 * _E8), _t
con.execute("DELETE FROM fetch_log WHERE job IN ('delta','mezz_ledger_scan')"); _ml._SCAN.clear()
assert _ml.scan_info(con, "2026-12-30") == {"asof": None, "lag": None}
con.execute("INSERT INTO fetch_log (corp_code, job, status, msg, at) VALUES ('-','delta','ok','2026-12-24','2026-12-24 08:31:07')"); con.execute("INSERT INTO fetch_log (corp_code, job, status, msg, at) VALUES ('-','delta','fail','x','2026-12-30 08:31:07')"); _ml._SCAN.clear()
assert _ml.scan_info(con, "2026-12-30") == {"asof": "2026-12-24 08:31", "lag": 6}                                                             # 사이트를 만든 날이 아니라 공시 목록을 끝까지 받은 날
import json as _js, tempfile as _tf  # noqa
from pathlib import Path as _Pa  # noqa
_ml.SEED = _Pa(_tf.mkdtemp()) / "seed.jsonl"; _x1 = {**{c: None for c in _ml.COLS}, "corp_code": "90000001", "rcept_no": "20261030000099", "seq": 0, "ok": 1, "void": 0, "corr": 0, "ver": _ml.LEDGER_VER}
_ml.SEED.write_text(_js.dumps([_x1[c] for c in _ml.COLS], ensure_ascii=False) + "\n", encoding="utf-8")
assert _ml.seed(con) == 1 and _ml.have(con, "20261030000099") and _ml.seed(con) == 0                                                          # 읽어 둔 공시 재사용
# 발행결정만 있고 보고서에서 잔액을 못 찾은 사채는 '합계에서 빠짐'으로 셈(HD한국조선해양 2회). 미상환 표가 있는 종류·만기 경과·철회·전량 취득은 제외
_iu = [{"kind": "EB", "tm": "2", "rcept_no": "20260401002847", "pymd": "2026-05-04", "mtd": "2999-05-04", "face_amt": 23722 * _E8}, {"kind": "EB", "tm": "9", "rcept_no": "20200401000001", "pymd": "2020-05-04", "mtd": "2023-05-04", "face_amt": _E8 * 50}]
_ru = lambda nm: [{**_ro(1, "2025-03-28", 100 * _E8), "kind": "EB", "name": "제1회 교환사채", "report_nm": nm}]
assert _ml.apply(_ru("분기보고서 (2026.09) ※발행실적표 상환여부 기준"), _iu, [], today="2026-12-30")[1].get("miss") == 1
assert _ml.apply(_ru("분기보고서 (2026.09)"), _iu, [], today="2026-12-30")[1].get("miss") is None
assert _ml.apply(_ru("분기보고서 (2026.09) ※발행실적표 상환여부 기준"), _iu, [], today="2026-12-30", withdrawn={("EB", "2")})[1].get("miss") is None
_rx = _ml.apply([{**_ro(7, "2025-09-09", 878 * _E8), "kind": "BW", "name": "제7회 무기명식 신주인수권부사채", "face_amt": None, "cv_prc": 3000 * _E8}], [], [], today="2026-12-30")[0][0]
assert (_rx["face_amt"], _rx["cv_prc"], _rx["cur_amt"]) == (3000 * _E8, None, 878 * _E8)                                                         # 칸이 밀린 표(엘앤에프 7회)
# 배포한 날 못 읽은 보고서: 이미 읽었다는 표시가 있어도 다시 읽고, 못 읽으면 표시를 되돌려 다음 실행에서 이어 함
import mezz as _mz2  # noqa
con.execute("INSERT INTO company (corp_code, stock_code, corp_name, market, acc_mt) VALUES ('90000002','999902','재독시험','KOSPI','12')")
con.execute("INSERT INTO mezz_outstanding (corp_code, rcept_no, report_nm, kind, name, isu_dd, face_amt, remndr_amt) VALUES ('90000002','20261116000001','분기보고서 (2026.09)','EB','제1회 교환사채 (발행실적표 ''일부상환'')','2025-01-10',6e11,0)")
con.execute("INSERT OR REPLACE INTO mezz_checked VALUES ('90000002','20261116000001',?,'x')", (f"분기보고서 (2026.09)#v{_mz2.PARSER_VER}",)); con.commit()
_sv = (_mz2.latest_periodic_report, _mz2.fetch_document_xml, _mz2.extract_outstanding)
_mz2.latest_periodic_report = _lim
assert _ml.refit(con) == (1, 0) and con.execute("SELECT COUNT(*) FROM mezz_checked WHERE corp_code='90000002'").fetchone()[0] == 1
_mz2.latest_periodic_report = lambda cc: ("20261116000001", "분기보고서 (2026.09)"); _mz2.fetch_document_xml = lambda rn: ""
_mz2.extract_outstanding = lambda xml, names=None: [{"kind": "EB", "name": "제1회 교환사채 (발행실적표 '일부상환')", "isu_dd": "2025-01-10", "exprd_dd": None, "face_amt": 6e11, "cv_rt": None, "cv_prc": None, "remndr_amt": None, "remndr_stock": None, "period": None}]
assert _ml.refit(con) == (1, 1) and tuple(con.execute("SELECT remndr_amt, base_dd FROM mezz_outstanding WHERE corp_code='90000002'").fetchone()) == (None, "2026-09-30")
assert _ml.refit(con) == (0, 0)                                                                                                              # 한 번 읽은 회사는 다시 부르지 않음
_mz2.latest_periodic_report, _mz2.fetch_document_xml, _mz2.extract_outstanding = _sv
print("[OK] 메자닌 원장: 공시 7종 읽기, 잔액 계산 13사례, 이어서 채우기")

common.DB_PATH.unlink()

# 밤 작업 시간 배분(collect/night.py, 2026-12-31)
import re as _re2, sqlite3 as _sq, night  # noqa
from datetime import datetime as _DT  # noqa
_js = (ROOT / "worker" / "scheduler.js").read_text(encoding="utf-8")
_js = _js[_js.index("const TABLE = ["):]; _js = _js[:_js.index("];")]
_tab = []
for _ln in _js.splitlines():
    _m = _re2.match(r"\s*\{(.+?)\}", _ln)
    if _m:
        _tab.append(eval("{" + _re2.sub(r"(\w+):", r'"\1":', _m[1]) + "}"))
_key = lambda L: sorted(repr(sorted(x.items())) for x in L)
assert _key(_tab) == _key(night.TABLE), "scheduler.js와 night.TABLE이 다름"
_k = lambda *a: _DT(*a, tzinfo=night.KST)
assert round(night.minutes_left(_k(2026, 12, 31, 0, 12))) == 181 and night.next_job(_k(2026, 12, 31, 0, 12))[1] == "verify"
assert night.next_job(_k(2027, 1, 1, 4, 5))[1] == "rating" and night.next_job(_k(2027, 1, 5, 4, 5))[1] == "daily" and night.next_job(_k(2027, 4, 5, 4, 5))[1] == "biz"
assert night.next_job(_k(2027, 1, 2, 4, 5))[0].hour == 10      # 토요일은 07:00 daily 없음(2일 10:00 fin)


class _Clk:
    t = 0.0
    def __call__(self): return self.t


def _night(c, names, secs, t, resume=False):
    ck = _Clk(); p = night.Plan(c, names, resume=resume, t=t, clock=ck)
    for n in p.order:
        if p.start(n):
            s = secs.get(n, 0)
            ck.t += min(s, p.budget(s)) if n in ("audit_add", "da_backfill", "da_direct", "hybrid_out") else s
            p.end(n)
    return p, ck.t


_c = _sq.connect(":memory:")
_names = ["periodic", "kpi", "invest"] + list(night.TAIL)
_p, _t = _night(_c, _names, {"periodic": 600, "kpi": 1800, "invest": 1600, "audit_add": 3750, "da_backfill": 5400, "da_direct": 3000, "price_backfill": 300}, _k(2026, 12, 31, 0, 12))
assert not night.leftover(_c, "2026-12-31") and _t <= _p.limit, (_t / 60, night.leftover(_c, "2026-12-31"))
# 앞 단계가 아주 길어진 밤: 남은 시간 안에서만 돌고, 못 돈 단계는 verify 뒤 이어하기 → 그래도 남으면 다음 밤 먼저
_c = _sq.connect(":memory:")
_p, _t = _night(_c, _names, {"periodic": 6000, "kpi": 4700}, _k(2026, 12, 31, 0, 12))
_left = night.leftover(_c, "2026-12-31")
assert "audit_add" in _left and "periodic" not in _left
assert night.resume_line(_c, _k(2026, 12, 31, 4, 0)) == "--hop 1 --steps 'catchup:--type 이어하기'"
assert night.resume_line(_c, _k(2026, 12, 31, 6, 20)) is None and night.resume_line(_c, _k(2026, 12, 31, 14, 0)) is None
_p2, _t2 = _night(_c, _names, {"audit_add": 3750}, _k(2026, 12, 31, 4, 5), resume=True)
assert set(_p2.order) == set(_left) and not night.leftover(_c, "2026-12-31") and night.resume_line(_c, _k(2026, 12, 31, 5, 0)) is None
_c = _sq.connect(":memory:"); night.ensure(_c)
for _d in (28, 29, 30):
    for _n in _names:
        night.mark(_c, f"2026-12-{_d}", _n, "time" if _n in ("audit_add", "price_backfill") and not (_n == "price_backfill" and _d == 28) else "ok")
assert [x[:2] for x in night.alerts(_c)] == [("audit_add", 3)] and night.board_row(_c)["n"] == 1
assert night.arrange(_names, _c)[:5] == ["periodic", "kpi", "invest", "audit_add", "price_backfill"]
print("[OK] 밤 작업: 스케줄표 일치 · 마감 전 종료 · 못 돈 단계 이어하기/다음 밤 우선 · 사흘 밀리면 알림")
