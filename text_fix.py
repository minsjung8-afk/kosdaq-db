"""요약자료 글의 사실 오류 바로잡기(2026-12-30 사용자 '요약자료도 고쳐줘')

text_fix.json 한 곳에 '회사 · 칸 · 지금 글 · 고칠 글 · 근거(공시 원문)'를 적는다. 추정값 금지.
  ① business·review(AI가 쓴 글)는 DB의 원본(business.summary_json, review_points.json)을 고친다. 고치기 전 값은 text_fix_log에 남긴다.
  ② json·unit·da·kpi·fill·notes(규칙으로 만들어지는 칸)는 DB에 저장된 글이 없으므로 사이트를 만들 때마다 고친다.
  ③ 지금 글이 old와 정확히 같을 때만 바꾼다. 새 보고서로 글이 다시 만들어져 달라졌으면 건너뛴다(옛 근거로 새 글을 덮지 않음).
되돌리기: python text_fix.py revert kosdaq.db (①), ②는 text_fix.json에서 항목을 지운다.
scan()은 같은 종류의 오류가 의심되는 회사를 세어 로그에만 남긴다(고치지 않음)."""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

F = Path(__file__).resolve().parent / "text_fix.json"
_C = {}
SUS = defaultdict(set)


def cfg():
    if not _C:
        j = json.loads(F.read_text(encoding="utf-8")) if F.exists() else {}
        by = defaultdict(list)
        for x in j.get("items") or []:
            by[x["corp"]].append(x)
        _C.update(items=by, drop={x["corp"] for x in j.get("drop_interim") or []}, net_bond={x["corp"] for x in j.get("net_bond") or []}, n=defaultdict(int), skip=[])
    return _C


def _put(root, x):
    """path 자리의 값을 바꾼다. 문자열이면 old 부분만, 아니면 값 전체가 같을 때만. 이미 고쳐져 있으면 None, 다르면 False"""
    p, o = x["path"], root
    try:
        for k in p[:-1]:
            o = o[k]
        v = o[p[-1]]
    except (KeyError, IndexError, TypeError):
        return None if x["new"] is None else False      # 지우기로 한 자리가 이미 없음
    a, b = x["old"], x["new"]
    if isinstance(v, str) and isinstance(a, str) and isinstance(b, str) and not x.get("whole"):
        if b in v and (a not in v or a in b):
            return None
        if a not in v:
            return False
        o[p[-1]] = v.replace(a, b)
        return True
    if v == b and b is not None:
        return None
    if v != a:
        return None if b is None and isinstance(o, list) and a not in o else False      # 지우기로 한 줄이 이미 없음
    if b is None and isinstance(o, list):
        o.pop(p[-1])
    else:
        o[p[-1]] = b
    return True


def apply_db(con):
    """① AI 글 원본 고침. 여러 번 돌려도 같은 결과(이미 고친 것은 건너뜀)"""
    c = cfg(); done = same = 0
    con.execute("CREATE TABLE IF NOT EXISTS text_fix_log (corp_code TEXT, at TEXT, k TEXT, before TEXT, after TEXT, n INTEGER, done_at TEXT)")
    for cc, L in c["items"].items():
        for at, sel, upd in (("business", "SELECT bsns_year, summary_json FROM business WHERE corp_code=? ORDER BY bsns_year DESC LIMIT 1", "UPDATE business SET summary_json=? WHERE corp_code=? AND bsns_year=?"),
                             ("review", "SELECT rcept_no, json FROM review_points WHERE corp_code=?", "UPDATE review_points SET json=? WHERE corp_code=? AND rcept_no=?")):
            X = [x for x in L if x["at"] == at]
            if not X:
                continue
            r = con.execute(sel, (cc,)).fetchone()
            if not r or not r[1]:
                c["skip"] += [(x["name"], x["path"], "DB에 글 없음") for x in X]; continue
            j = json.loads(r[1]); n = 0
            for x in X:
                s = _put(j, x)
                if s:
                    n += 1
                    if at == "review":            # '원문에서 못 찾은 금액' 표시는 글에서 사라진 숫자면 함께 지움
                        try:
                            pt = j["points"][x["path"][1]]
                            if pt.get("unverified"):
                                pt["unverified"] = [u for u in pt["unverified"] if str(u) in (pt.get("text") or "") + (pt.get("need_check") or "")] or None
                        except (KeyError, IndexError, TypeError):
                            pass
                elif s is None:
                    same += 1
                else:
                    c["skip"].append((x["name"], x["path"], "지금 글이 다름"))
            if n:
                new = json.dumps(j, ensure_ascii=False)
                con.execute("INSERT INTO text_fix_log VALUES (?,?,?,?,?,?,datetime('now','localtime'))", (cc, at, r[0], r[1], new, n))
                con.execute(upd, (new, cc, r[0])); done += n
    con.commit()
    try:
        _bond_db(con)
    except Exception as e:  # noqa
        print("[text_fix] 총차입금 다시 계산 실패:", repr(e), flush=True)
    try:
        for n, in con.execute("SELECT DISTINCT c.corp_name||'('||COALESCE(NULLIF(c.stock_code,''),c.corp_code)||')' FROM fin_raw f JOIN company c USING(corp_code) WHERE f.sj_div='CF' AND f.reprt_code='11011' AND (f.account_nm LIKE '%공기구비품%취득%' OR f.account_nm LIKE '%공기구비품%증가%')"):
            SUS["재무: 현금흐름표의 공기구비품 취득이 Capex에서 빠졌을 수 있음"].add(n)
    except Exception as e:  # noqa
        print("[text_fix] 공기구비품 점검 실패:", e, flush=True)
    print(f"[text_fix] DB 글 고침 {done}건 · 이미 고쳐짐 {same}건 · 건너뜀 {len(c['skip'])}건 {c['skip'][:20]}", flush=True)
    return done


def revert(con):
    n = 0
    for rid, cc, at, k, before, after in con.execute("SELECT rowid, corp_code, at, k, before, after FROM text_fix_log ORDER BY rowid DESC").fetchall():
        t, col, key = ("business", "summary_json", "bsns_year") if at == "business" else ("review_points", "json", "rcept_no")
        n += con.execute(f"UPDATE {t} SET {col}=? WHERE corp_code=? AND {key}=? AND {col}=?", (before, cc, k, after)).rowcount
        con.execute("DELETE FROM text_fix_log WHERE rowid=?", (rid,))
    con.commit(); print(f"[text_fix] 되돌림 {n}건")


def _log(f):
    def g(d):
        try:
            f(d)
        except Exception as e:  # noqa — 한 회사가 실패해도 사이트는 만든다
            cfg()["skip"].append(((d.get("company") or {}).get("corp_name"), f.__name__, repr(e)))
    return g


def _dup_bonds(detail):
    """같은 이름의 사채 줄 두 개(액면·순액, 차이 2% 이내) → 큰 쪽(액면) 줄 번호"""
    out = []
    for i, a in enumerate(detail):
        for j, b in enumerate(detail):
            if i != j and a[0] == b[0] and "사채" in a[0] and a[2] == b[2] and a[3] and b[3] and (a[3] > b[3] or (a[3] == b[3] and i < j)) and a[3] <= b[3] * 1.02 and j not in out and i not in out:
                out.append(i)
    return out


def net_bond_corps():
    """사채 액면과 순액(할인발행차금을 뺀 금액)을 재무상태표에 같은 이름으로 함께 적는 회사 — financials.borrow_items가 액면 줄을 뺀다"""
    return cfg()["net_bond"]


def _bond_db(con):
    """그 회사들의 fin_kpi 총차입금과 거기서 나온 값만 다시 계산(다른 칸은 손대지 않음)"""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).resolve().parent / "collect"))
    from financials import _borrowings
    n = 0
    con.execute("CREATE TABLE IF NOT EXISTS text_fix_kpi (corp_code TEXT, fs_div TEXT, bsns_year TEXT, reprt_code TEXT, before TEXT, done_at TEXT)")
    for cc in cfg()["net_bond"]:
        for fs, y, rc, b0, cash, ta, e, op, nb, bd, nd, bo in con.execute("SELECT fs_div, bsns_year, reprt_code, borrowings, cash, total_assets, ebitda, op_income, net_borrowings, borrow_dep, nd_ebitda, borrow_op FROM fin_kpi WHERE corp_code=?", (cc,)).fetchall():
            rows = [dict(zip(("corp_code", "sj_div", "account_id", "account_nm", "thstrm_amount", "ord"), r)) for r in con.execute(
                "SELECT corp_code, sj_div, account_id, account_nm, thstrm_amount, ord FROM fin_raw WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=?", (cc, fs, y, rc)).fetchall()]
            b1 = _borrowings(rows)[0]
            if b0 is None or b1 is None or b1 >= b0:
                continue
            net = b1 - (cash or 0)
            con.execute("INSERT INTO text_fix_kpi VALUES (?,?,?,?,?,datetime('now','localtime'))", (cc, fs, y, rc, json.dumps([b0, nb, bd, nd, bo])))
            con.execute("UPDATE fin_kpi SET borrowings=?, net_borrowings=?, borrow_dep=?, nd_ebitda=?, borrow_op=? WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=?",
                        (b1, net, round(b1 / ta * 100, 1) if ta else None, round(net / e, 1) if e and e > 0 else None, round(b1 / op, 1) if op and op > 0 else None, cc, fs, y, rc)); n += 1
            print(f"[text_fix] 총차입금 {cc} {fs} {y} {rc}: {b0 / 1e8:,.0f}억 → {b1 / 1e8:,.0f}억", flush=True)
    con.commit()
    return n


@_log
def pre(d):
    """② 재무 특이사항을 만들기 전에: 회사·감사·주주·메자닌·상각비·Capex·빈칸 채움"""
    c = cfg(); K = d.get("kpi") or {}
    ann = [r for f in ("OFS", "CFS") for r in K.get(f) or [] if r.get("kind") == "annual"]
    last = max((r["bsns_year"] for r in ann), default=None)
    for x in c["items"].get(d["company"].get("corp_code"), []):
        s = "-"
        if x["at"] == "json":
            s = _put(d, x)
        elif x["at"] == "fill":
            s = x.get("year") == last
            if s:
                d.setdefault("brief_fill", {})[x["path"][0]] = x["new"]
        elif x["at"] == "kpi":                   # Capex(처분을 뺀 순액) → FCF
            fs, y = x["path"]; s = False
            for r in K.get(fs) or []:
                if r.get("kind") == "annual" and r["bsns_year"] == y and r.get("capex") == x["old"]:
                    r["capex"] = x["new"]; s = True
                    if r.get("cfo") is not None:
                        r["fcf"] = r["cfo"] - x["new"]
        elif x["at"] == "da":
            fs, y = x["path"]; s = False
            for r in K.get(fs) or []:
                if r.get("kind") == "annual" and r["bsns_year"] == y and r.get("da") == x["old"]:
                    e0 = r.get("ebitda")
                    r["da"], r["da_src"], r["ebitda"] = x["new"], "원문확인", r["op_income"] + x["new"]
                    if e0 and r.get("interest_cover") is not None:
                        den = (r.get("int_paid") or 0) + (r.get("hybrid_dist") or 0)
                        r["interest_cover"] = round(r["ebitda"] / den, 2) if den > 0 and abs(e0 / den - r["interest_cover"]) < .1 else round(r["interest_cover"] * r["ebitda"] / e0, 2)
                    if r.get("net_borrowings") is not None and r["ebitda"] > 0:
                        r["nd_ebitda"] = round(r["net_borrowings"] / r["ebitda"], 1)
                    for a in (d.get("annual5") or {}).get(fs) or []:
                        if a["bsns_year"] == y:
                            a["ebitda"] = r["ebitda"]
                    B = (d.get("ibk_fin") or {}).get(fs)
                    if B and (B.get("base") or {}).get("ebitda"):
                        for i, cl in enumerate(B["cols"]):
                            if str(cl.get("label")) == y:
                                B["base"]["ebitda"][i] = r["ebitda"]
                    s = True
        if s != "-":
            c["n"][x["at"]] += bool(s)
            if s is False:
                c["skip"].append((x["name"], x["path"], "지금 값이 다름"))


@_log
def post(d):
    """② 재무 특이사항 글과 소송 표 단위(단위 검증 뒤에 고침)"""
    c = cfg()
    for x in c["items"].get(d["company"].get("corp_code"), []):
        if x["at"] == "unit":
            s = False
            for sec in (d.get("notes_raw") or {}).get("sections") or []:
                for b in sec.get("blocks") or []:
                    t = b.get("tbl")
                    if t and t.get("unit") == x["old"] and any(x.get("key", "소송가액") in str(v) for r in t["rows"][:4] for v in r):
                        t["unit"] = x["new"]; s = True
            c["n"]["unit"] += s
            if not s:
                c["skip"].append((x["name"], x["path"], "단위가 다름"))
        if x["at"] == "notes":
            s = False
            for n in d.get("fin_notes") or []:
                if x["old"] in (n.get(x["path"][0]) or ""):
                    n[x["path"][0]] = n[x["path"][0]].replace(x["old"], x["new"]); s = True
            c["n"]["notes"] += s
            if not s:
                c["skip"].append((x["name"], x["path"], "특이사항 글이 다름"))


_AMT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+)\s*억")


def scan(d):
    """같은 종류의 오류 의심 — 세기만 함"""
    try:
        co = d["company"]; nm = f"{co.get('corp_name')}({co.get('stock_code')})"
        if co.get("corp_code") in cfg()["items"]:
            return
        K = d.get("kpi") or {}; R = (K.get("CFS") or []) + (K.get("OFS") or [])
        cap = max([abs(r.get(k) or 0) / 1e8 for r in R for k in ("total_assets", "total_liab", "revenue")] or [0]) * 1.5
        P = [p.get("text") or "" for p in (d.get("review_points") or {}).get("points") or []]
        cell = {}
        for s in (d.get("notes_raw") or {}).get("sections") or []:
            for b in s.get("blocks") or []:
                t = b.get("tbl")
                if t:
                    for r in t["rows"]:
                        for v in r:
                            v = str(v).strip("() ")
                            if re.fullmatch(r"\d{1,3}(?:,\d{3})+", v):
                                cell.setdefault(v, t.get("unit"))
        for t in P:
            for m in _AMT.finditer(t):
                if cell.get(m[1]) == 1000000 and (not m[1].endswith("00") or float(m[1].replace(",", "")) > cap > 0):
                    SUS["심사 포인트: 백만원 표의 숫자를 억원으로 적음"].add(nm)
                if cap and float(m[1].replace(",", "")) > cap:
                    SUS["심사 포인트: 자산·매출의 1.5배를 넘는 금액"].add(nm)
        rev = [abs(r["revenue"]) / 1e8 for r in R if r.get("revenue")]
        bs = json.dumps((d.get("business") or {}).get("summary") or {}, ensure_ascii=False)
        for m in re.finditer(r"(?<![\d.,])(\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*억(?:원)?(?:의)?\s*매출|(?<!채권)매출(?:액)?(?:은|이)?\s*(\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*억", bs):
            v = float((m[1] or m[2]).replace(",", ""))
            if v > 5 and any(abs(v * f / x - 1) < .004 for x in rev for f in (10, 100, .1, .01)) and not any(abs(v / x - 1) < .02 for x in rev):
                SUS["사업내용 글: 매출이 10배·100배 어긋남"].add(nm)
        for L in (d.get("borrow_bd") or {}).values():
            if any(_dup_bonds(b["detail"]) for b in L):
                SUS["재무: 사채 액면과 순액이 함께 더해져 총차입금이 커졌을 수 있음"].add(nm)
        for f in ("CFS", "OFS"):
            L = K.get(f) or []; a = [r for r in L if r.get("kind") == "annual"]; q = [r for r in L if r.get("kind") == "interim"]
            if a and q and str(q[-1]["bsns_year"]) < str(a[-1]["bsns_year"]):
                SUS["재무: 연간 보고서보다 오래된 분기를 최신으로 씀"].add(nm)
            if q and not q[-1].get("borrowings") and a and (a[-1].get("borrowings") or 0) > 1e10:
                SUS["재무: 최근 분기 총차입금이 비거나 0인데 직전 연말은 100억원 이상"].add(nm)
            if len(a) > 1 and a[-1].get("revenue") and a[-1]["revenue"] == a[-2].get("revenue") and a[-1].get("total_assets") == a[-2].get("total_assets"):
                SUS["재무: 두 해 숫자가 똑같음"].add(nm)
        live = {(o.get("kind"), re.sub(r"\D", "", str(o.get("name") or ""))) for o in d.get("mezz_out") or []}
        if live and any(i.get("put_dt") and i.get("put_dt") == i.get("cv_bgd") for i in d.get("mezz_issue") or []):
            SUS["메자닌: 조기상환청구일이 전환 시작일과 같음(잔액 있는 회사)"].add(nm)
        for s in (d.get("notes_raw") or {}).get("sections") or []:
            for b in s.get("blocks") or []:
                t = b.get("tbl")
                if t and t.get("unit") in (1, None) and any("소송가액" in str(v) for r in t["rows"][:4] for v in r):
                    V = [int(v.replace(",", "")) for r in t["rows"] for v in map(str, r) if re.fullmatch(r"\d{1,3}(?:,\d{3})+", v)]
                    if not V or max(V) < 10000000:
                        SUS["소송 표: 단위를 못 읽어 「원」으로 표시"].add(nm)
        a0 = (d.get("audit") or [None])[0]
        if a0 and not a0.get("adt_opinion"):
            SUS["감사의견 빈칸"].add(nm)
    except Exception as e:  # noqa
        SUS["점검 실패"].add(f"{(d.get('company') or {}).get('corp_name')}: {e}")


def report():
    c = cfg()
    print(f"[text_fix] 사이트에서 고침 {dict(c['n'])} · 건너뜀 {len(c['skip'])}건: {c['skip'][:30]}", flush=True)
    for k, v in sorted(SUS.items()):
        print(f"[text_fix] 의심(고치지 않음) {k}: {len(v)}곳 | {', '.join(sorted(v)[:400])}", flush=True)


if __name__ == "__main__":
    import sqlite3
    if sys.argv[1:2] == ["revert"]:
        revert(sqlite3.connect(sys.argv[2]))
