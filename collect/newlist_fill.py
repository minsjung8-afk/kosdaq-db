"""신규 상장사 공백 채우기 (2026-12-14 사용자 '넣어줘').

배경: 신규 상장사는 첫 사업보고서(다음 해 3월)까지 OpenDART 정기보고서 XBRL(fnlttSinglAcntAll)이 없어
재무(fin)·사업내용(biz) 단계가 모두 '없음'으로 끝난다(엔키화이트햇 2026-12-11 상장 → 재무 0·사업내용 없음).
그러나 상장 전에도 외부감사 대상이면 감사보고서(F)가 DART에 있고(엔키화이트햇: 감사보고서(2025.12) 2026-04-07 제출),
사업내용은 투자설명서·증권신고서(지분증권)에 'II. 사업의 내용'이 그대로 들어 있다.

하는 일(회사별, DART 약 5~10콜):
  ① 연간 KPI(fin_kpi 11011)가 없으면 → audit_fs.run(감사보고서 본문 파서, 비상장과 같은 경로) 전년·전전년 2개년
  ② business 원문이 없으면 → business.fetch_business_newlist(최신 분기·반기보고서 → 투자설명서·증권신고서) 후 Haiku 요약
대상: 상장(KOSPI·KOSDAQ·KONEX) · 스팩 제외 · 상장일 400일 이내 또는 지정 코드.
증권신고서의 반기(2026.06) 요약재무는 다음 단계(별도 파서 필요)로 미룸 — 추정값 없이 감사받은 연간만 적재.
"""
from datetime import date, timedelta

from common import connect, log


def targets(con, days=400, limit=20):
    """상장 days일 이내 상장사 중 연간 KPI 또는 사업내용 원문이 없는 회사 [(corp_code, corp_name, listed_dt)]"""
    since = (date.today() - timedelta(days=days)).strftime("%Y%m%d")
    rows = con.execute("""SELECT c.corp_code, c.corp_name, c.listed_dt FROM company c
        WHERE c.delisted_dt IS NULL AND c.market IN ('KOSPI','KOSDAQ','KONEX')
          AND c.listed_dt IS NOT NULL AND c.listed_dt >= ?
          AND c.corp_name NOT LIKE '%스팩%' AND c.corp_name NOT LIKE '%기업인수목적%'
          AND (NOT EXISTS (SELECT 1 FROM fin_kpi k WHERE k.corp_code=c.corp_code AND k.reprt_code='11011')
               OR NOT EXISTS (SELECT 1 FROM business b WHERE b.corp_code=c.corp_code AND (b.full_z IS NOT NULL OR b.full_text IS NOT NULL)))
        ORDER BY c.listed_dt DESC LIMIT ?""", (since, limit)).fetchall()
    return rows


def run(corp_codes=None, con=None, year=None, dry=False, limit=20, days=400):
    import audit_fs, business, summarize
    con = con or connect()
    year = year or date.today().year - 1
    if corp_codes:
        names = dict(con.execute("SELECT corp_code, corp_name FROM company"))
        tg = [(c, names.get(c, c), None) for c in corp_codes]
    else:
        tg = targets(con, days=days, limit=limit)
    print(f"[newlist_fill] 대상 {len(tg)}사 · 기준연도 {year} · {'점검만' if dry else '적재'}: " + ", ".join(f"{n}({d or '-'})" for _, n, d in tg), flush=True)
    done_fin, done_biz = [], []
    for cc, nm, _ in tg:
        has_kpi = con.execute("SELECT 1 FROM fin_kpi WHERE corp_code=? AND reprt_code='11011'", (cc,)).fetchone()
        if not has_kpi:
            try:
                ok = audit_fs.run([cc], year=year, con=con, dry=dry, new_only=False, years_back=2)
                if ok:
                    done_fin.append(nm)
                print(f"[newlist_fill] {nm} 감사보고서 재무 {'적재' if ok else '없음'}", flush=True)
            except Exception as e:  # noqa
                print(f"[newlist_fill] {nm} 감사보고서 재무 실패: {e}", flush=True)
                if not dry:
                    log(con, cc, "newlist_fill", "fail", f"fin: {e}")
        has_biz = con.execute("SELECT 1 FROM business WHERE corp_code=? AND (full_z IS NOT NULL OR full_text IS NOT NULL)", (cc,)).fetchone()
        if not has_biz and not dry:
            try:
                rn, src = business.fetch_business_newlist(con, cc)
                con.commit()
                print(f"[newlist_fill] {nm} 사업내용: {src}", flush=True)
                if rn:
                    done_biz.append(cc)
            except Exception as e:  # noqa
                print(f"[newlist_fill] {nm} 사업내용 실패: {e}", flush=True)
                log(con, cc, "newlist_fill", "fail", f"biz: {e}")
        elif not has_biz:
            print(f"[newlist_fill] {nm} 사업내용 없음(점검만)", flush=True)
    if done_biz:
        try:
            summarize.run_all(set(done_biz), model="haiku55", force=False, workers=4, limit=len(done_biz))
        except Exception as e:  # noqa
            print(f"[newlist_fill] 요약 실패: {e}", flush=True)
    if not dry:
        con.commit()
    print(f"[newlist_fill] 완료 · 재무 {len(done_fin)}사 {done_fin} · 사업내용 {len(done_biz)}사", flush=True)
    return len(done_fin) + len(done_biz)
