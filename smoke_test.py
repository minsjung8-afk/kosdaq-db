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

common.DB_PATH.unlink()
