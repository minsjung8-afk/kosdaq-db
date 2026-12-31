"""수집 규칙 단위 시험(2026-12-31) — python3 tools/rule_unit.py. 네트워크·심사DB 없이 메모리 DB로만 돈다.
줄 이름·금액은 공시 원문 대조에서 실제로 틀렸던 모양을 줄인 것이다(1억 단위). --old 폴더를 주면 그 폴더의 financials.py로 돌려 옛 규칙에서 몇 개가 틀리는지 보여 준다."""
import importlib.util
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "collect")]
OLD = sys.argv[sys.argv.index("--old") + 1] if "--old" in sys.argv else None
spec = importlib.util.spec_from_file_location("financials", Path(OLD) / "financials.py" if OLD else ROOT / "collect" / "financials.py")
F = importlib.util.module_from_spec(spec); sys.modules["financials"] = F; spec.loader.exec_module(F)
F._DA_MANUAL = {}
N = "-표준계정코드 미사용-"
R, U = [], 1e8


def ok(name, got, want):
    """기대값과 견줌(--old에서는 빈칸을 0으로 봄)"""
    R.append(got == want); print(("[OK] " if got == want else "[틀림] ") + name + ("" if got == want else f": {got} ≠ {want}"))


def db():
    c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row; c.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    have = {r[1] for r in c.execute("PRAGMA table_info(fin_kpi)")}
    for col in ("contract_assets contract_liab advances nwc_proj cogs cogs_ratio cfi cff capex capex_ppe capex_int fcf capex_disp tax_paid payables nwc net_margin borrow_op").split():
        if col not in have:
            c.execute(f"ALTER TABLE fin_kpi ADD COLUMN {col} REAL")
    c.execute("INSERT INTO company (corp_code, corp_name) VALUES ('1','시험')")
    F._DA_SRC_COL["ok"] = False
    return c


def api(rows, sj="BS"):
    """[(이름, 당기, 전기, 계정ID)] → DART 목록 모양"""
    s = lambda v: "" if v is None else str(int(v * U))
    return [{"sj_div": sj, "account_id": (r[3] if len(r) > 3 else N), "account_nm": r[0], "thstrm_amount": s(r[1]), "frmtrm_amount": s(r[2]), "ord": str(i), "rcept_no": "1"} for i, r in enumerate(rows, 1)]


def kpi(lst, y="2025"):
    c = db(); F.store_raw(c, "1", y, "11011", "CFS", lst); F.build_kpi(c, "1", y)
    return c, {k: 0 if v is None and OLD else v for k, v in dict(c.execute("SELECT * FROM fin_kpi WHERE bsns_year=?", (y,)).fetchone()).items()}


def bor(rows):
    it = F.borrow_items([{"sj_div": "BS", "account_id": N, "account_nm": n, "thstrm_amount": v * U, "ord": o} for o, (n, v) in enumerate(rows, 1)])
    return round(sum(i["amt"] for i in it) / U, 1), {i["nm"]: i["cur"] for i in it}


HEAD = [("유동자산", 500, 400), ("현금및현금성자산", 50, 40), ("자산총계", 1000, 900)]
TAIL = [("부채총계", 600, 500), ("자본총계", 400, 400)]
# ① 유동·비유동의 이름과 계정ID가 같은 줄
L = HEAD + [("유동부채", 400, 300), ("매입채무", 100, 100), ("차입금", 300, 200), ("비유동부채", 200, 200), ("차입금", 150, 160), ("리스부채", 50, 40)] + TAIL
c, k = kpi(api(L))
ok("① 같은 이름 「차입금」 유동·비유동 둘 다 저장", sorted((r[0], r[1] / U) for r in c.execute("SELECT account_nm, thstrm_amount FROM fin_raw WHERE bsns_year='2025' AND account_nm LIKE '%차입금'")), [("비유동차입금", 150.0), ("유동차입금", 300.0)])
ok("① 총차입금 = 300+150+50", k["borrowings"] / U, 500.0)
ok("① 전기 열로 채운 전년도 둘 다", c.execute("SELECT SUM(thstrm_amount) FROM fin_raw WHERE bsns_year='2024' AND account_nm LIKE '%차입금'").fetchone()[0] / U, 360.0)
_, k = kpi(api(HEAD + [("유동부채", 1500, 0), ("차입금및사채", 1374, 0), ("비유동부채", 0, 0), ("차입금및사채", None, 0)] + TAIL))
ok("① 비유동 줄에 금액이 없어도 유동 줄이 남음(롯데컬처웍스)", k["borrowings"] / U, 1374.0)
rows = api(HEAD + [("유동부채", 400, 300), ("차입금", 300, 200, "ifrs-full_ShorttermBorrowings"), ("비유동부채", 200, 200), ("차입금", 150, 160, "ifrs-full_LongtermBorrowings")] + TAIL)
c, k = kpi(rows)
ok("① 계정ID가 다르면 이름을 바꾸지 않음", [r[0] for r in c.execute("SELECT account_nm FROM fin_raw WHERE bsns_year='2025' AND account_nm LIKE '%차입금' ORDER BY ord")], ["차입금", "차입금"])
c, _ = kpi(api([("현금및현금성자산", 50, 40), ("유동자산", 500, 400), ("자산총계", 1000, 900), ("차입금", 300, 200), ("유동부채", 400, 300), ("차입금", 150, 160), ("비유동부채", 200, 200)] + TAIL))
ok("① 소계가 뒤에 오는 양식은 건드리지 않음", [r[0] for r in c.execute("SELECT account_nm FROM fin_raw WHERE bsns_year='2025' AND account_nm LIKE '%차입금'")], ["차입금"])
# ④ 소계
ok("④ 두산: 비유동리스부채 = 유동리스 + 사채(우연)", bor([("유동부채", 3000), ("유동성사채", 1329.2), ("유동리스부채", 286.9), ("비유동부채", 6000), ("비유동리스부채", 1572.8), ("사채", 1285.9), ("장기차입금", 2775)])[0], 7249.8)
ok("④ 태왕이앤씨: 비유동 사채 = 유동성장기부채 + 유동성사채(우연)", bor([("유동부채", 400), ("단기차입금", 255.6), ("유동성장기부채", 10), ("유동성사채", 70), ("비유동부채", 400), ("장기차입금", 277.5), ("사채", 80)])[0], 693.1)
ok("④ LS: 이름이 다른 같은 금액", bor([("유동부채", 5000), ("단기차입금", 1000), ("유동성사채", 1962.7), ("유동성장기차입금및유동성사채", 1000), ("비유동부채", 6000), ("장기차입금", 5307.5)])[0], 9270.2)
ok("④ 진짜 소계는 여전히 뺌: 조일알미늄 유동차입금", bor([("유동부채", 500), ("유동차입금", 300), ("단기차입금", 200), ("유동성장기차입금", 100), ("비유동부채", 200), ("장기차입금", 150)])[0], 450.0)
ok("④ 진짜 소계는 여전히 뺌: 금융사 차입부채(유동 구분 없음)", bor([("차입부채", 1000), ("차입금", 400), ("사채", 600), ("리스부채", 5)])[0], 1005.0)
ok("④ 진짜 소계는 여전히 뺌: 단기차입부채", bor([("유동부채", 500), ("단기차입부채", 205.7), ("단기차입금", 104.7), ("유동성장기차입금", 101), ("비유동부채", 20), ("리스부채", 15.2)])[0], 220.9)
ok("④ 진짜 소계는 여전히 뺌: 스팩 전환사채 = 차입부채", bor([("부채총계", 20), ("차입부채", 14), ("전환사채", 14)])[0], 14.0)
ok("④ 진짜 소계는 여전히 뺌: 단기차입금및유동성장기부채 = 단기차입금", bor([("유동부채", 50), ("단기차입금및유동성장기부채", 30), ("단기차입금", 30), ("비유동부채", 5)])[0], 30.0)
# ⑤ 부호
ok("⑤ 한진칼: 음수 유동성장기차입금", bor([("단기차입금", 100), ("유동성장기차입금", -350)])[0], 450.0)
ok("⑤ 에스케이쉴더스: 본계정이 없는 「현재가치할인차금, 장기차입금」", bor([("단기차입금", 100), ("현재가치할인차금, 장기차입금", -23533.8)])[0], 23633.8)
ok("⑤ 중앙일보: 진짜 할인차금은 뺌", bor([("장기차입금", 421.7), ("장기차입금현재가치할인차금", -6.6)])[0], 415.1)
ok("⑤ 로젠: 양수로 적힌 할인차금도 뺌", bor([("장기차입금", 2020.4), ("현재가치할인차금, 장기차입금", 4.6)])[0], 2015.8)
# ⑥ 유동·비유동
_, cur = bor([("비유동 금융기관 차입금(사채 제외)의 비유동성 대체 부분", 100), ("비유동차입금의 유동성 대체 부분", 50), ("유동 차입금 및 비유동차입금(사채 포함)의 유동성 대체 부분", 70),
              ("유동 리스부채를 포함한 유동 차입금 및 비유동차입금의 유동성 대체 부분 합계", 80), ("자산유동화채무(비유동)", 90), ("유동성장기유동화채무", 91), ("장기유동화채무", 92)])
ok("⑥ 유동성·비유동성 대체 부분", list(cur.values()), ["비유동", "유동", "유동", "유동", "비유동", "유동", "비유동"])
ok("⑬ 자산유동화채무(유동)·받을어음", bor([("받을어음", 3), ("유동부채", 100), ("자산유동화채무(유동)", 60), ("비유동부채", 100), ("유동화채무", 40)]), (100.0, {"자산유동화채무(유동)": "유동", "유동화채무": "비유동"}))
# ⑦ 현금 · ⑧ 이자 · ⑨ 설비투자 · ⑫ 영업CF
B = api(HEAD[:1] + [("현금성자산", 41.8, 33.9, "ifrs-full_CashEquivalents"), ("자산총계", 1000, 900)] + TAIL)
ok("⑦ 현금성자산", round(kpi(B)[1]["cash"] / U, 1), 41.8)
D = api([("유동자산", 500, 400), ("현금및예치금", 1492, 0), ("자산총계", 3000, 900)] + TAIL[1:])
ok("⑦ 현금및예치금은 현금흐름표 기말 현금으로", (kpi(D)[1]["cash"], kpi(D + api([("기말의 현금및현금성자산", 1454, 0)], "CF"))[1]["cash"]), (None, 1454 * U))
I = api(HEAD + TAIL) + api([("신종자본증권 이자의 지급", -21, 0, "ifrs-full_InterestPaidClassifiedAsFinancingActivities"), ("이자지급(영업)", -266, 0, "ifrs-full_InterestPaidClassifiedAsOperatingActivities")], "CF")
ok("⑧ 이수화학: 신종 이자가 아닌 이자지급", kpi(I)[1]["int_exp"] / U, 266.0)
ok("⑧ 신종 이자 줄뿐이면 예전대로", kpi(I[:-1])[1]["int_exp"] / U, 21.0)
ok("⑧ 이자납부", kpi(api(HEAD + TAIL) + api([("이자납부", -3, 0)], "CF") + api([("금융비용", 70, 0)], "IS"))[1]["int_exp"] / U, 3.0)
X = api(HEAD + TAIL) + api([("영업활동에서 창출된 현금흐름", 4938, 0), ("영업활동 순현금흐름", 4659, 0), ("집기비품의 취득", -11, 0), ("장치장식물의 취득", -46, 0), ("임차자산개량권의 취득", -3, 0), ("호텔비품의 취득", -4, 0),
                          ("건설중인자산의 취득", -53, 0), ("파렛트대여자산의 취득", -865, 0), ("장기대여금의 증가", -300, 0), ("임차보증금의 증가", -9, 0), ("파렛트대여자산의 처분", 141, 0)], "CF")
k = kpi(X)[1]
ok("⑫ 창출된 현금흐름이 아닌 영업활동 순현금흐름", k["cfo"] / U, 4659.0)
ok("⑫ 창출된 줄밖에 없으면 예전대로", kpi([r for r in X if "순현금" not in r["account_nm"]])[1]["cfo"] / U, 4938.0)
ok("⑨ 자산별로 나눠 적은 유형자산 취득·처분", (k["capex_ppe"] / U, k["capex_disp"] / U), (982.0, 141.0))
Y = api(HEAD + TAIL) + api([("유형자산의 취득", -100, 0, "ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"), ("집기비품의 취득", -11, 0)], "CF")
ok("⑨ 유형자산 취득 합계 줄이 있으면 세부를 더하지 않음", abs(kpi(Y)[1]["capex_ppe"]) / U, 100.0)
# ② ③ 확인 필요 표시
if hasattr(F, "borrow_doubt"):
    g = lambda L: F.borrow_doubt([{"sj_div": "BS", "account_id": N, "account_nm": n, "thstrm_amount": v * U, "ord": o} for o, (n, v) in enumerate(L, 1)])
    ok("②③ 의심 표시", (g([("부채총계", 100), ("기타유동금융부채", 40), ("리스부채", 5)]), g([("부채총계", 100), ("유동금융부채", 40)]), g([("부채총계", 100), ("기타유동금융부채", 40), ("단기차입금", 5)])), (["묶음"], ["섞임"], []))
print(f"\n{sum(R)}/{len(R)} 통과")
sys.exit(0 if all(R) or OLD else 1)
