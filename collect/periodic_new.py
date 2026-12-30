"""새로 공시된 정기보고서(분기·반기·사업) 즉시 반영 — 2026-11-13 사용자 "3Q 분기보고서가 공시되고 있다 업데이트 해줄거지?"
문제: 분기 수집(quarters·latest_interim_plan)은 제출 마감일(3Q 11/15, 반기 8/15, 1Q 5/16)이 지나야 새 분기를 찾기 시작하고,
      그때 아직 안 낸 회사는 quarters_done 'empty'로 영구 표시돼 마감 직후(공휴일 이월 등)에 낸 회사는 다시 받지 않았다.
해결: DART 공시목록(정기공시 pblntf_ty=A)에서 대상회사의 새 정기보고서를 잡아 그 보고서를 바로 받는다(마감일과 무관).
  1) list(pblntf_ty=A) — 마지막 조회일 하루 전부터(첫 실행은 14일 전부터), 100건/콜
  2) 보고서명 '(YYYY.MM)' + 결산월 → (사업연도, 보고서코드). 그 보고서의 'empty' 표시를 지우고 전체 재무제표(연결·별도) 적재 + KPI 재계산
  3) 받은 회사는 주석 원문(차입금·우발채무 등)을 새 보고서 기준으로 갱신(야간 catchup). 상각비는 catchup의 da 단계가 최신 분기를 자동으로 잡음
  4) 재무 API에 아직 안 올라온 보고서(공시 직후 시차)는 대기로 두고 다음 실행에서 재시도, 7일 지나면 포기
  python run.py periodic_new
"""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import connect, dart_get, log, now  # noqa: E402


def _ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS periodic_new (corp_code TEXT, rcept_no TEXT PRIMARY KEY, rcept_dt TEXT, report_nm TEXT,
                   bsns_year TEXT, reprt_code TEXT, status TEXT, tries INTEGER DEFAULT 0, done_at TEXT)""")


def map_report(report_nm, acc_mt):
    """'분기보고서 (2026.09)' + 결산월 12 → ('2026', '11014'). 해당 없으면 None (financials.backfill_rcept와 같은 규칙)"""
    from financials import _RN
    m = _RN.search(report_nm or "")
    if not m:
        return None
    acc = int(acc_mt) if str(acc_mt or "").strip().isdigit() else 12
    kind, yy, mm = m.group(1), int(m.group(2)), int(m.group(3))
    if kind == "사업보고서":
        return (str(yy if acc == 12 else yy - 1), "11011")
    by = yy if (acc == 12 or mm > acc) else yy - 1
    qn = ((mm - acc - 1) % 12) // 3 + 1
    rc = {1: "11013", 2: "11012", 3: "11014"}.get(qn)
    if not rc or (kind == "반기보고서") != (rc == "11012"):
        return None
    return (str(by), rc)


def scan(con, days=None):
    """정기공시 목록 → periodic_new(대기). 반환 새로 잡은 건수"""
    _ensure(con)
    comp = {r[0]: r[1] for r in con.execute("SELECT corp_code, acc_mt FROM company")}
    last = con.execute("SELECT MAX(msg) FROM fetch_log WHERE job='periodic_new' AND status='ok'").fetchone()[0]
    if days:
        b = date.today() - timedelta(days=days)
    elif last:
        b = date.fromisoformat(last) - timedelta(days=1)
    else:
        b = date.today() - timedelta(days=14)
    bgn, end = b.strftime("%Y%m%d"), date.today().strftime("%Y%m%d")
    page, new = 1, 0
    while True:
        js = dart_get("list", bgn_de=bgn, end_de=end, pblntf_ty="A", page_no=page, page_count=100)
        rows = js.get("list", []) or []
        for r in rows:
            cc = r.get("corp_code")
            if cc not in comp:
                continue
            mp = map_report(r.get("report_nm"), comp[cc])
            if not mp:
                continue
            cur = con.execute("INSERT OR IGNORE INTO periodic_new (corp_code, rcept_no, rcept_dt, report_nm, bsns_year, reprt_code, status) VALUES (?,?,?,?,?,?,'대기')",
                              (cc, r["rcept_no"], r.get("rcept_dt"), r.get("report_nm"), mp[0], mp[1]))
            new += cur.rowcount
        con.commit()
        if page >= int(js.get("total_page") or 1) or not rows:
            break
        page += 1
    log(con, "-", "periodic_new", "ok", date.today().isoformat())
    print(f"[periodic] 정기공시 {bgn}~{end} 목록 {page}p · 대상회사 새 보고서 {new}건", flush=True)
    return new


def _fetch_both(cc, y, rc):
    """스레드(HTTP만): 연결·별도 재무 목록. 반환 [(fs, list)]"""
    from financials import _fetch_list
    return [(fs, _fetch_list(cc, y, rc, fs)) for fs in ("CFS", "OFS")]


def _from_docs(con, today):
    """재무 API에 숫자가 없는 새 분기·반기보고서를 원문에서 읽음(2026-12-24 사용자 '대주코레스 3Q까지 공시되어 있다').
    접수 3일이 지나도 API가 비어 있으면 원문 1콜. 보고서당 1회만(doc_at), 통신 실패는 다음 실행에서 다시."""
    if common.QUOTA_HIT:
        return 0
    try:
        con.execute("ALTER TABLE periodic_new ADD COLUMN doc_at TEXT")
    except Exception:  # noqa
        pass
    rows = con.execute("""SELECT corp_code, bsns_year, reprt_code, MAX(rcept_no) FROM periodic_new WHERE status='대기' AND reprt_code<>'11011'
                          AND doc_at IS NULL AND rcept_dt <= ? GROUP BY corp_code, bsns_year, reprt_code""", ((today - timedelta(days=3)).strftime("%Y%m%d"),)).fetchall()
    if not rows:
        return 0
    import interim_doc
    try:
        res = interim_doc.load_docs(con, [tuple(r) for r in rows])
    except Exception as e:  # noqa
        print(f"[periodic] 원문 적재 실패: {e}", flush=True)
        return 0
    n = 0
    for (cc, y, rc), ok in res.items():
        if ok is None:
            continue
        con.execute("UPDATE periodic_new SET doc_at=?" + (", status='반영', done_at=?" if ok else "") + " WHERE status='대기' AND corp_code=? AND bsns_year=? AND reprt_code=?",
                    (now(), *((now(),) if ok else ()), cc, y, rc))
        n += bool(ok)
    con.commit()
    bad = [k[0] for k, ok in res.items() if not ok]
    nm = dict(con.execute("SELECT corp_code, corp_name FROM company").fetchall())
    print(f"[periodic] 재무 API가 빈 보고서 {len(res)}건을 원문에서 읽음 → 반영 {n}건" + (f" · 미반영 {', '.join(nm.get(c, c) for c in bad)}" if bad else ""), flush=True)
    return n


def process(con=None, limit=None, days=None, light=False, workers=4):
    """대기 중인 새 정기보고서 반영. 반환 반영한 회사 수
    light=True(아침 daily): 재무·KPI만. 주석 원문 갱신·XBRL 상각비는 야간 catchup(light=False)에서 — 11-13 첫 실행이 658사에
      재무 1시간 45분(순차) + 주석 40분 + 상각비 → 150분 제한에 걸려, 재무를 병렬로 바꾸고 무거운 단계는 야간으로 넘김"""
    from concurrent.futures import ThreadPoolExecutor
    from financials import store_raw, build_kpi
    con = con or connect()
    _ensure(con)
    try:
        con.execute("ALTER TABLE periodic_new ADD COLUMN notes_at TEXT")
        con.execute("UPDATE periodic_new SET notes_at=done_at WHERE status='반영'")   # 11-13 첫 실행분은 주석까지 갱신 완료
    except Exception:  # noqa
        pass
    try:
        scan(con, days=days)
    except Exception as e:  # noqa
        print(f"[periodic] 목록 조회 실패: {e}", flush=True)
    # 2026-11-17: 첫 실행(14일 소급)에서 7일 넘은 공시 9건이 한 번도 시도되지 않고 바로 '포기'됨(에이치엔에스하이텍 등) — 포기는 3회 이상 시도한 것만, 잘못 포기된 건은 되살림
    con.execute("UPDATE periodic_new SET status='대기' WHERE status='포기' AND COALESCE(tries,0)=0")
    # 2026-12-02 사용자(DB캐피탈 2026.09 분기보고서): 접수 7일 뒤 포기 → 비상장 33사의 3분기 재무가 '포기'로 남음(재무 API 게시가 늦는 회사).
    #   포기는 접수 60일 뒤로 늦추고, 7일이 지난 건은 주 1회(접수일 기준 7일 배수)만 재시도해 콜을 아낀다. 이미 포기된 60일 이내 건은 되살린다.
    today = date.today()
    con.execute("UPDATE periodic_new SET status='대기' WHERE status='포기' AND rcept_dt >= ?", ((today - timedelta(days=60)).strftime("%Y%m%d"),))
    con.execute("UPDATE periodic_new SET status='포기' WHERE status='대기' AND rcept_dt < ? AND COALESCE(tries,0) >= 3", ((today - timedelta(days=60)).strftime("%Y%m%d"),))
    pend = con.execute("""SELECT corp_code, bsns_year, reprt_code, GROUP_CONCAT(rcept_no), MAX(report_nm), MIN(rcept_dt) FROM periodic_new WHERE status='대기'
                          GROUP BY corp_code, bsns_year, reprt_code ORDER BY MIN(rcept_dt)""").fetchall()
    def _due(rd):
        try:
            age = (today - date(int(rd[:4]), int(rd[4:6]), int(rd[6:8]))).days
        except Exception:  # noqa
            return True
        return age <= 7 or age % 7 == 0
    n_skip = sum(1 for r in pend if not _due(r[5]))
    pend = [r[:5] for r in pend if _due(r[5])]
    if n_skip:
        print(f"[periodic] 7일 경과 건 {n_skip}건은 주 1회만 재시도(오늘 제외)", flush=True)
    if limit:
        pend = pend[:limit]
    from collections import Counter
    kinds = Counter(f"{r[1]} {r[2]}" for r in pend)
    print(f"[periodic] 반영 대기 {len(pend)}건 {dict(kinds)} · 병렬 {workers}", flush=True)
    n_ok, n_wait, c0 = 0, 0, common.CALLS
    with ThreadPoolExecutor(workers) as ex:
        for b in range(0, len(pend), workers * 5):
            if common.QUOTA_HIT:
                print("[periodic] DART 한도 도달 — 나머지는 다음 실행에서", flush=True)
                break
            batch = pend[b:b + workers * 5]
            futs = [(r, ex.submit(_fetch_both, r[0], r[1], r[2])) for r in batch]
            for (cc, y, rc, rns, nm), f in futs:
                try:
                    got = f.result()
                except Exception as e:  # noqa
                    log(con, cc, "periodic_new", "fail", f"{y} {rc} {e}")
                    got = []
                ids = rns.split(",")
                q = ",".join("?" * len(ids))
                n = 0
                for fs, lst in got:
                    if lst:
                        n += store_raw(con, cc, y, rc, fs, lst, prev=True)[0]
                if n:
                    con.execute("DELETE FROM quarters_done WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND status='empty'", (cc, y, rc))
                    build_kpi(con, cc, y, rc)
                    build_kpi(con, cc, str(int(y) - 1), rc)
                    con.execute(f"UPDATE periodic_new SET status='반영', done_at=?, tries=tries+1 WHERE rcept_no IN ({q})", (now(), *ids))
                    n_ok += 1
                    try:   # 2026-11-20 사용자(초록뱀미디어 CB): 기발행 메자닌 미상환 표(mezz_out)가 반기보고서에 머물러 있었음 → 새 정기보고서가 반영되면 그 보고서 기준으로 즉시 갱신(문서 1콜)
                        import mezz as _mz
                        _mz.fetch_outstanding(con, cc)
                    except Exception as e:  # noqa
                        log(con, cc, "periodic_mezz", "fail", f"{y} {rc} {e}")
                else:
                    con.execute(f"UPDATE periodic_new SET tries=tries+1 WHERE rcept_no IN ({q})", ids)
                    n_wait += 1
            con.commit()
            if (b // (workers * 5)) % 10 == 9:
                print(f"[periodic] {min(b + workers * 5, len(pend))}/{len(pend)} · 반영 {n_ok}", flush=True)
    print(f"[periodic] 재무 반영 {n_ok}건 · 재무 API 미게시(다음 실행 재시도) {n_wait}건 · DART {common.CALLS - c0}콜", flush=True)
    n_ok += _from_docs(con, today)
    if not common.QUOTA_HIT:
        try:
            import interim_doc
            interim_doc.heal(con)
        except Exception as e:  # noqa
            print(f"[periodic] 원문 분기 재점검 실패: {e}", flush=True)
    if light:
        return n_ok
    todo = [r[0] for r in con.execute("SELECT DISTINCT corp_code FROM periodic_new WHERE status='반영' AND notes_at IS NULL")]
    if todo and not common.QUOTA_HIT:
        try:
            import business
            business.run_notes(con, todo)                  # 주석 원문을 새 보고서 기준으로(새 보고서일 때만 원문 1콜 추가)
            if not common.QUOTA_HIT:
                q = ",".join("?" * len(todo))
                con.execute(f"UPDATE periodic_new SET notes_at=? WHERE status='반영' AND notes_at IS NULL AND corp_code IN ({q})", (now(), *todo))
        except Exception as e:  # noqa
            print(f"[periodic] 주석 갱신 실패: {e}", flush=True)
    con.commit()
    return n_ok


def gaps(con, days=75, fix=True, daily=False):
    """2026-12-30 사용자 '포스코인터 왜 자료가 2분기 기준인가?' — DART 정기공시 목록과 우리 재무(fin_kpi)를 직접 대조해 빠진 보고서를 찾음.
    큐(periodic_new) 상태가 '반영'이어도 실제 재무가 없으면 빠진 것으로 보고 다시 대기로 돌려 반영"""
    from collections import Counter
    _ensure(con)
    try:
        con.execute("ALTER TABLE periodic_new ADD COLUMN notes_at TEXT")
    except Exception:  # noqa
        pass
    comp = {r[0]: (r[1], r[2]) for r in con.execute("SELECT corp_code, acc_mt, corp_name FROM company")}
    Q0 = {r[0]: r[1:] for r in con.execute("SELECT rcept_no, status, tries, rcept_dt, done_at FROM periodic_new")}; L = {}
    for k in range(0, days, 30):                          # 목록 API는 회사 지정이 없으면 3개월까지 — 30일씩
        e = date.today() - timedelta(days=k); b = date.today() - timedelta(days=min(days, k + 30) - 1); page = 1
        while True:
            js = dart_get("list", bgn_de=b.strftime("%Y%m%d"), end_de=e.strftime("%Y%m%d"), pblntf_ty="A", last_reprt_at="Y", page_no=page, page_count=100); rows = js.get("list", []) or []
            for r in rows:
                cc = r.get("corp_code"); mp = map_report(r.get("report_nm"), comp[cc][0]) if cc in comp else None
                if mp:
                    k2 = (cc, *mp)
                    if k2 not in L or r["rcept_no"] > L[k2][0]:
                        L[k2] = (r["rcept_no"], r.get("rcept_dt"), r.get("report_nm"))
            if page >= int(js.get("total_page") or 1) or not rows:
                break
            page += 1
    try:                                                  # 회사 화면 경고·현황판이 읽는 'DART 최신 보고서' 보관
        __import__("health").save_latest(con, L); con.commit()
    except Exception as x:  # noqa
        print(f"[분기누락] 최신 보고서 보관 실패: {x}", flush=True)
    have = {tuple(r) for r in con.execute("SELECT DISTINCT corp_code, bsns_year, reprt_code FROM fin_kpi WHERE total_assets IS NOT NULL")}
    import re
    per_of = lambda n: (re.search(r"\((\d{4}\.\d{2})\)", n or "") or [None, "0000.00"])[1]
    nt = {r[0]: (per_of(r[1]), r[1]) for r in con.execute("SELECT corp_code, report_nm FROM notes_latest")}      # 접수번호가 아니라 보고 기간으로 비교 — 지난 보고서의 정정본이 뒤늦게 나오면 접수번호는 더 크다(삼성증권·피델릭스)
    miss = {k: v for k, v in L.items() if k not in have}; C = Counter(); per = Counter((k[1], k[2]) for k in miss)
    for (cc, y, rc), (rn, dt, nm) in sorted(miss.items(), key=lambda x: x[1][1]):
        q = Q0.get(rn); w = "목록에서 놓침(큐에 없음)" if not q else f"큐 {q[0]}"; C[w] += 1
        print(f"[분기누락] {comp[cc][1]}({cc}) {nm} {dt} {rn} · {w} {q[1:] if q else ''}", flush=True)
        if fix:
            con.execute("INSERT OR IGNORE INTO periodic_new (corp_code, rcept_no, rcept_dt, report_nm, bsns_year, reprt_code, status) VALUES (?,?,?,?,?,?,'대기')", (cc, rn, dt, nm, y, rc))
            con.execute("UPDATE periodic_new SET status='대기', rcept_dt=? WHERE rcept_no=?", (dt, rn))
    if daily and date.today().weekday():                  # 재무 API에 계속 없는 보고서(3회 이상 시도)는 매일이 아니라 월요일에만 다시
        miss = {k: v for k, v in miss.items() if not (Q0.get(v[0]) and Q0[v[0]][0] == "대기" and (Q0[v[0]][1] or 0) >= 3)}
    top = {}
    for k, v in L.items():
        if per_of(v[2]) > per_of(top.get(k[0], ((), ("", "", "")))[1][2]):
            top[k[0]] = (k, v)
    old = [k for k, v in top.values() if (k in have or k in miss) and nt.get(k[0], ("0000.00",))[0] < per_of(v[2])]
    print(f"[분기누락] DART 정기보고서 {len(L)}건 중 재무 없음 {len(miss)}건 {dict(C)} · 기간별 {dict(per)} · 재무는 있는데 주석이 옛 보고서 {len(old)}건: {', '.join(comp[k[0]][1] for k in old[:60])}", flush=True)
    for nm in ("포스코인터내셔널", "한화에어로스페이스", "한국금융지주", "대한항공", "삼성증권") if not daily else ():
        for r in con.execute("SELECT p.rcept_no, p.rcept_dt, p.report_nm, p.status, p.tries, p.done_at FROM periodic_new p JOIN company c USING(corp_code) WHERE c.corp_name=? ORDER BY 1 DESC LIMIT 4", (nm,)):
            print(f"[분기누락] {nm} 큐 {tuple(r)}", flush=True)
        for r in con.execute("SELECT job, status, msg, at FROM fetch_log l JOIN company c USING(corp_code) WHERE c.corp_name=? ORDER BY at DESC LIMIT 12", (nm,)):
            print(f"[분기누락] {nm} 기록 {tuple(str(x)[:110] for x in r)}", flush=True)
    if fix:
        for k in old:
            con.execute("UPDATE periodic_new SET notes_at=NULL WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND status='반영'", k)
    con.commit()
    if not (fix and (miss or old)):
        return
    # 7일 배수 재시도 규칙을 우회하려고 여기서만 접수일과 무관하게 바로 처리
    from financials import store_raw, build_kpi
    ok = []
    for (cc, y, rc), (rn, dt, nm) in miss.items():
        if common.QUOTA_HIT:
            print("[분기누락] DART 한도 — 나머지는 다음 실행", flush=True); break
        try:
            n = sum(store_raw(con, cc, y, rc, fs, lst, prev=True)[0] for fs, lst in _fetch_both(cc, y, rc) if lst)
        except Exception as x:  # noqa
            print(f"[분기누락] {comp[cc][1]} 실패 {str(x)[:120]}", flush=True); continue
        if n:
            con.execute("DELETE FROM quarters_done WHERE corp_code=? AND bsns_year=? AND reprt_code=? AND status='empty'", (cc, y, rc))
            build_kpi(con, cc, y, rc); build_kpi(con, cc, str(int(y) - 1), rc)
            con.execute("UPDATE periodic_new SET status='반영', done_at=?, notes_at=NULL WHERE rcept_no=?", (now(), rn)); ok.append(comp[cc][1])
        else:
            con.execute("UPDATE periodic_new SET tries=COALESCE(tries,0)+1 WHERE rcept_no=?", (rn,))
        con.commit()
    print(f"[분기누락] 재무 반영 {len(ok)}건: {', '.join(ok)}", flush=True)
    if old and not common.QUOTA_HIT:
        import business
        business.run_notes(con, sorted({k[0] for k in old}))
        left = [comp[k[0]][1] for k in old if (per_of((con.execute("SELECT report_nm FROM notes_latest WHERE corp_code=?", (k[0],)).fetchone() or [""])[0])) < per_of(L[k][2])]
        print(f"[분기누락] 주석 갱신 {len(old) - len(left)}건 · 남음 {len(left)}건 {', '.join(left[:40])}", flush=True)
    if not daily:
        process(con)                                      # 원문만 있는 보고서까지


if __name__ == "__main__":
    process()
