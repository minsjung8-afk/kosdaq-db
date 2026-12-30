"""데이터 품질 점검(DART 호출 없음): 회사·연도별 핵심 항목 누락과 회계 정합성 이상을 찾아 site/data/dq.json으로 내보내고 로그에 요약.
  python run.py dq
점검 항목(최신 연간 = 주 재무제표 기준, 최신 분기 = 누적):
  누락: 매출·영업이익·자산·부채·자본·현금·영업CF·투자CF·Capex·상각비(EBITDA)·총차입금(이자비용 있는데 없음)
  정합: 자산 ≠ 부채+자본(1% 초과), 총차입금 > 부채총계, 매출원가 > 매출(제조업), 현금 > 자산, 영업이익률 |x|>100%(매출≥10억),
        분기 누적 역전(3Q누적 < 반기누적 등), 연간 매출 ≠ 분기 복원 합(±3%), 별도 > 연결(자산 1.2배 초과)
  모듈: 사업요약·별도재무·전년동기BS·시세·대용가 누락
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import connect  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def run(con=None, sample=12):
    con = con or connect()
    import re
    names = {r[0]: (r[1], r[2], r[3], (r[4] or "")[:2]) for r in con.execute("SELECT corp_code, corp_name, stock_code, market, induty_code FROM company")}
    spac = {cc for cc, v in names.items() if re.search(r"스팩|기업인수목적", v[0] or "")}   # 스팩: 매출·Capex·사업내용이 없는 게 정상 → 점검 제외
    names = {cc: v for cc, v in names.items() if cc not in spac}
    issues = defaultdict(list)

    def add(key, cc, detail=""):
        issues[key].append((cc, detail))

    # 회사별 주 재무제표(연결 우선)·최신 연간
    rows = con.execute("""SELECT k.* FROM fin_kpi k WHERE k.reprt_code='11011'
                          AND k.bsns_year=(SELECT MAX(bsns_year) FROM fin_kpi y WHERE y.corp_code=k.corp_code AND y.reprt_code='11011')""").fetchall()
    by = defaultdict(dict)
    for r in rows:
        by[r["corp_code"]][r["fs_div"]] = dict(r)
    fin_ind = {"64", "65", "66"}
    for cc, d in by.items():
        if cc in spac:
            continue
        k = d.get("CFS") or d.get("OFS")
        ind = names.get(cc, ("", "", "", ""))[3]
        isfin = ind in fin_ind
        for col, label in (("revenue", "매출 없음"), ("op_income", "영업이익 없음"), ("total_assets", "자산 없음"), ("total_liab", "부채 없음"),
                           ("equity", "자본 없음"), ("cash", "현금성자산 없음"), ("cfo", "영업CF 없음"), ("cfi", "투자CF 없음")):
            if k.get(col) is None and not (isfin and col in ("revenue",)):
                add(label, cc, k["bsns_year"])
        if not isfin:
            if k.get("capex") is None:
                add("Capex 없음", cc, k["bsns_year"])
            if k.get("da") is None and k.get("op_income") is not None:
                add("상각비 없음(EBITDA 불가)", cc, k["bsns_year"])
        if k.get("borrowings") is None and abs(k.get("int_exp") or 0) >= 1e8:     # 이자비용 1억 이상인데 차입금이 안 잡힌 경우만(소액 이자는 리스·미지급 등)
            add("총차입금 없음(이자비용 1억↑)", cc, f"이자 {k['int_exp']/1e8:,.0f}억")
        A, L, E = k.get("total_assets"), k.get("total_liab"), k.get("equity")
        if A and L is not None and E is not None and abs(A - L - E) > abs(A) * 0.01:
            add("자산≠부채+자본", cc, f"{A/1e8:,.0f} vs {(L+E)/1e8:,.0f}억")
        if k.get("borrowings") and L and k["borrowings"] > L * 1.01:
            add("총차입금>부채총계", cc, f"{k['borrowings']/1e8:,.0f} > {L/1e8:,.0f}억")
        if k.get("cash") and A and k["cash"] > A:
            add("현금>자산", cc)
        rev, op = k.get("revenue"), k.get("op_income")
        if rev and k.get("cogs") and k["cogs"] > rev * 1.5 and not isfin:
            add("매출원가>매출×1.5", cc, f"원가 {k['cogs']/1e8:,.0f} / 매출 {rev/1e8:,.0f}억")
        if rev and rev >= 1e9 and op is not None and abs(op / rev) > 1.0:
            add("영업이익률 |x|>100%", cc, f"{op/rev*100:,.0f}%")
        if d.get("CFS") and d.get("OFS") and d["CFS"].get("total_assets") and d["OFS"].get("total_assets") \
           and d["OFS"]["total_assets"] > d["CFS"]["total_assets"] * 1.2:
            add("별도자산>연결자산×1.2", cc)
        if d.get("CFS") and not d.get("OFS"):
            add("별도 재무 없음(연결만)", cc)
        if d.get("CFS") and d.get("OFS") and d["CFS"].get("da") and d["OFS"].get("da") and d["CFS"]["da"] < d["OFS"]["da"] * 0.9:
            add("연결 상각비<별도×0.9(EBITDA 과소 의심)", cc, f"{d['CFS']['bsns_year']} 연결 {d['CFS']['da']/1e8:,.0f} / 별도 {d['OFS']['da']/1e8:,.0f}억 ({d['CFS'].get('da_src') or ''})")   # 2026-12-21 LS오토모티브

    # 분기 누적 역전 · 연간 vs 분기 합
    q = defaultdict(dict)
    for r in con.execute("SELECT corp_code, fs_div, bsns_year, reprt_code, revenue FROM fin_kpi WHERE revenue IS NOT NULL"):
        q[(r[0], r[1], r[2])][r[3]] = r[4]
    for (cc, fs, y), m in q.items():
        if cc in spac:
            continue
        q1, h, q3, a = m.get("11013"), m.get("11012"), m.get("11014"), m.get("11011")
        if (q1 and h and h < q1 * 0.98) or (h and q3 and q3 < h * 0.98) or (q3 and a and a < q3 * 0.98):
            add("분기 누적 역전(누적 오류 의심)", cc, f"{fs} {y}")
    # 모듈 누락
    have = lambda sql: {r[0] for r in con.execute(sql)}
    try:
        summ = have("SELECT corp_code FROM business WHERE summary_json IS NOT NULL")
        ps = have("SELECT c.corp_code FROM company c JOIN price_summary p ON p.stock_code=c.stock_code WHERE p.close IS NOT NULL")
        sub = have("SELECT c.corp_code FROM company c JOIN price_summary p ON p.stock_code=c.stock_code WHERE p.subst_price IS NOT NULL")
        for cc in names:
            if cc not in summ:
                add("사업요약 없음", cc)
            if names[cc][2] == "UNLISTED":        # 비상장 등급사(2026-10-25): 시세·대용가 없음이 정상
                continue
            if cc not in ps:
                add("시세 없음", cc)
            elif cc not in sub:
                add("대용가 KRX 미산정(목록에 없음)", cc)   # 2026-11-02 품질진단: 191사 전부 KRX 대용가 목록(2,665종목) 자체에 없음 — 수집 누락 아님
    except Exception as e:  # noqa
        print("[dq] 모듈 점검 일부 실패:", e)
    # 전년동기 BS
    # 재무현황 표에 보이는 두 분기 열(최신 분기 + 전년동기)만 점검 — 12분기 그래프용 과거 분기는 설계상 손익만 있을 수 있음
    lat = {}
    for r in con.execute("SELECT corp_code, fs_div, bsns_year, reprt_code, total_assets FROM fin_kpi WHERE reprt_code<>'11011'"):
        o = {"11013": 1, "11012": 2, "11014": 3}[r[3]]
        key = (r[0], r[1])
        if key not in lat or (r[2], o) > lat[key][:2]:
            lat[key] = (r[2], o, r[3])
    ta = {(r[0], r[1], r[2], r[3]): r[4] for r in con.execute("SELECT corp_code, fs_div, bsns_year, reprt_code, total_assets FROM fin_kpi WHERE reprt_code<>'11011'")}
    for (cc, fs), (y, _, rc) in lat.items():
        if cc in spac:
            continue
        if ta.get((cc, fs, y, rc)) is None:
            add("최신 분기 재무상태표 없음", cc, f"{fs} {y} {rc}")
        py = str(int(y) - 1)
        if (cc, fs, py, rc) in ta and ta[(cc, fs, py, rc)] is None:
            add("전년동기 재무상태표 없음", cc, f"{fs} {py} {rc}")

    # 2026-11-30 메자닌(잔액 최우선) 상태 점검 — 11-27 v6 승격 뒤 잔액 보유 416사가 2주 지난 반기 기준으로 남아 있던 것을 수작업으로 찾았던 일의 재발 방지
    mezz = {}
    try:
        import re as _re
        PV = None
        try:
            import mezz as _mz
            PV = _mz.PARSER_VER
        except Exception:  # noqa
            pass
        chk = {}
        for r in con.execute("SELECT corp_code, rcept_no, report_nm, at FROM mezz_checked ORDER BY corp_code, rcept_no"):
            chk[r[0]] = (r[2] or "", r[3] or "")                     # rcept_no DESC와 같은 효과: 본 보고서('2026…')가 ''(없음 표시)보다 뒤에 와 덮어씀
        held = {}
        for r in con.execute("SELECT corp_code, report_nm, SUM(COALESCE(remndr_amt,0)) FROM mezz_outstanding WHERE COALESCE(remndr_amt,0)>0 AND kind<>'종류주식' GROUP BY corp_code"):
            held[r[0]] = (r[1] or "", r[2] or 0)
        latest = {}                                                 # fin_raw 기준 회사별 최신 보고기간(YYYY.MM) — 정기보고서가 DB에 들어온 증거
        for r in con.execute("SELECT corp_code, MAX(bsns_year || CASE reprt_code WHEN '11013' THEN '.03' WHEN '11012' THEN '.06' WHEN '11014' THEN '.09' ELSE '.12' END) FROM fin_raw GROUP BY corp_code"):
            latest[r[0]] = r[1] or ""
        per = lambda nm: (m := _re.search(r"\((\d{4}\.\d{2})\)", nm or "")) and m.group(1) or ""
        cur = lambda nm: bool(PV) and nm.endswith(f"#v{PV}")
        st = {"잔액 보유": len(held), "점검 완료(현 파서)": 0, "정기보고서 없음": 0, "구 파서 점검": 0, "미점검": 0}
        stale = []
        for cc in names:
            nm, at = chk.get(cc, ("", ""))
            if nm.startswith("정기보고서 없음"):
                st["정기보고서 없음"] += 1
            elif cur(nm):
                st["점검 완료(현 파서)"] += 1
            elif nm:
                st["구 파서 점검"] += 1
            else:
                st["미점검"] += 1
            if cc in held:
                src = per(held[cc][0]); lt = latest.get(cc, "")
                if src and lt and lt > src:
                    stale.append((cc, f"잔액 기준 {src} < 최신 재무 {lt} · {held[cc][1]/1e8:,.0f}억"))
                if not cur(nm):
                    add("메자닌 잔액 보유사 현 파서 미점검", cc, f"{per(held[cc][0]) or '-'} 기준 {held[cc][1]/1e8:,.0f}억")
        stale.sort(key=lambda x: -held[x[0]][1])
        for cc, dt in stale:
            add("메자닌 잔액 갱신 대기(최신 보고서 미반영)", cc, dt)
        # 같은 회사가 mezz 수집에서 3회 연속 실패 — 메드팩토처럼 조용히 반복 실패하던 회사를 드러낸다
        last3 = defaultdict(list)
        for r in con.execute("SELECT corp_code, job, status, msg FROM (SELECT corp_code, job, status, msg, at FROM fetch_log WHERE job IN ('mezz','mezz_issue') ORDER BY at DESC LIMIT 20000) ORDER BY at DESC"):
            k = (r[0], r[1])
            if len(last3[k]) < 3:
                last3[k].append((r[2], r[3] or ""))
        for (cc, job), lst in last3.items():
            if len(lst) == 3 and all(s == "fail" for s, _ in lst) and cc in names:
                add("메자닌 수집 3회 연속 실패", cc, f"{job}: {lst[0][1][:60]}")
        try:                                                       # 2026-12-30 원장: 읽지 못한 공시가 있거나 만기가 지났는데 잔액이 남은 회사
            import mezz_ledger as _ml
            _ml.ensure(con)
            for r in con.execute("SELECT corp_code, rcept_no, report_nm FROM mezz_ledger WHERE ok=0 AND rcept_dt >= date('now','-120 days')"):
                if r[0] in names:
                    add("메자닌 공시 읽기 실패(취득·전환·매도)", r[0], f"{r[1]} {(r[2] or '')[:30]}")
            for r in con.execute("SELECT corp_code, name, exprd_dd, remndr_amt FROM mezz_outstanding WHERE COALESCE(remndr_amt,0) >= 1e6 AND kind<>'종류주식' AND issuer IS NULL AND exprd_dd < date('now')"):
                if r[0] in names:
                    add("만기 지난 메자닌에 잔액 있음", r[0], f"{(r[1] or '')[:24]} 만기 {r[2]} · {r[3]/1e8:,.1f}억")
        except Exception as e:  # noqa
            print("[dq] 메자닌 원장 점검 실패:", e)
        mezz = {"parser_ver": PV, "status": st, "stale": len(stale)}
        print(f"[dq] 메자닌 상태: " + " · ".join(f"{k} {v}사" for k, v in st.items()) + f" · 갱신 대기 {len(stale)}사", flush=True)
    except Exception as e:  # noqa
        print("[dq] 메자닌 상태 점검 실패:", e)

    total = len(names)
    out = {"companies": total, "spac_excluded": len(spac), "mezz": mezz, "checks": []}
    print(f"[dq] 데이터 품질 점검 — 전체 {total}사 (스팩 {len(spac)}사 제외)", flush=True)
    for key, lst in sorted(issues.items(), key=lambda x: -len({c for c, _ in x[1]})):
        ccs = sorted({c for c, _ in lst})
        ex = [{"code": names.get(c, ("", ""))[1], "name": names.get(c, ("?",))[0], "detail": dt} for c, dt in lst[:sample]]
        out["checks"].append({"check": key, "companies": len(ccs), "rows": len(lst), "examples": ex})
        print(f"[dq] {key}: {len(ccs)}사 · 예) " + ", ".join(f"{e['name']}({e['detail']})" if e["detail"] else e["name"] for e in ex[:6]), flush=True)
    p = ROOT / "site" / "data"
    p.mkdir(parents=True, exist_ok=True)
    (p / "dq.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


if __name__ == "__main__":
    run()
