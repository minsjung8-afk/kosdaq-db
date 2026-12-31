"""재무 핵심값 자동 검산(시험, 2027-01-01) — 총차입금·이자비용이 그럴듯한지 따져 걸린 값에 「확인 필요」와 까닭을 붙인다. 값은 지우거나 바꾸지 않는다.

check(rows, fin) : 한 회사·한 기준(연결 또는 별도)의 기간들 → {기간열쇠: {"borrowings": [[규칙, 까닭], …], "int_exp": […]}}
  rows = [{key, y, rc, label, k:{fin_kpi 값}, items:[[계정, 종류, 유동구분, 금액]], raw:[[재무제표, 계정, 금액, …]]}]  금액은 원
문턱값(H)은 전체 회사 분포와 이미 바로잡은 값으로 정함. 걸렸다고 틀린 값은 아니다(실제로 급변한 회사도 걸린다)."""
import re
from itertools import combinations

H = dict(rate_hi=15.0, rate_ex=3e8, rate_ref=10.0,   # 이자비용 ÷ 평균 차입금(연환산)이 15%를 넘고, 10%로 셈한 이자보다 3억원 이상 많을 때
         none_b=1e10,                                    # 이자비용이 비어 있는데 차입금 100억원 이상
         only=1e8,                                       # 총차입금 0인데 이자비용 1억원 이상
         miss=0.10, miss_min=1e9,                        # 빠진 차입 줄: 총차입금의 10%, 10억원 이상
         fl=0.2, fl_ok=(2.0, 8.0), fl_out=0.5, fl_tl=0.15, fl_rate=10.0,    # 「금융부채」 한 줄 / 「기타금융부채」
         lease=0.05, lease_min=3e8,                      # 리스부채 상환액
         jump=5.0, jump_ta=0.20, jump_min=1e10,          # 직전 연말의 5배(5분의 1), 자산의 20%, 100억원
         ij=3.0, ij_min=3e8, ij_hi=12.0)                 # 차입금은 비슷한데 이자비용만 3배 늘고 이자율이 12%를 넘을 때
Q = {"11013": 1, "11012": 2, "11014": 3, "11011": 4}
_N = lambda s: re.sub(r"\((주석|주|Note|\*)[^)]*\)|<[^>]*>|\[[^\]]*\]|\s|^[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX\d]+[.)]", "", s or "")
_DEBT = re.compile(r"차입금|차입부채|사채|리스부채|유동성장기부채|기업어음|금융리스|주택도시기금|유동화채무")
_CUT = re.compile(r"할인|차금|조정|누계|현재가치")
_NOT = re.compile(r"할인|조정|할증|이자|미지급|충당|파생|평가|매입채무|채권|대여|보증|선급|이연|자산|수익|비용|손익|신주인수권대가|전환권|공사채|상환|투자|금융리스미지급|합계|총계|자본|잉여")
_FIN = re.compile(r"(유동성?|비유동성?|단기|장기)?금융부채")
_FOUT = re.compile(r"(기타)?(유동성?|비유동성?|단기|장기)?(기타)?(상각후원가(측정|로측정하는)?)?금융부채")


def won(v):
    if not v:
        return "0원"
    n = round(abs(v) / 1e8); s = "△" if v < 0 else ""
    if n < 1:
        return f"{s}{abs(v) / 1e8:.1f}억원"
    j, e = divmod(n, 10000)
    return s + (f"{j:,}조" + (f" {e:,}억원" if e else "원") if j else f"{e:,}억원")


def _subtotal(a, amts, bs=None):
    """a가 소계 줄인가: 다른 차입 줄 2~5개의 합과 같으면 소계로 본다. 재무상태표 전체 줄(bs=[(이름, 금액)] 순서대로)이 있으면
    그 줄을 넣어야 유동·비유동부채 소계가 맞는지 따져, 우연히 합과 같은 실제 차입금(예: 「사채」)은 소계로 보지 않는다"""
    pool = sorted((x for x in amts if x > 0), reverse=True)[:12]
    if not any(abs(sum(c) - a) <= a * 1e-4 + 1e5 for n in range(2, min(len(pool), 5) + 1) for c in combinations(pool, n)):
        return False
    nm = [n for n, _ in bs or []]
    if "유동부채" in nm and "비유동부채" in nm:
        i, j = sorted((nm.index("유동부채"), nm.index("비유동부채"))); e = next((x for x in range(j + 1, len(nm)) if re.match(r"부채총계|자본|지배기업", nm[x])), len(nm))
        for lo, hi in ((i, j), (j, e)):
            v = [x or 0 for _, x in bs[lo + 1:hi]]
            if any(abs(x - a) <= 1 for x in v):
                t, tot = bs[lo][1] or 0, sum(v)
                return not abs(tot - t) <= abs(t) * 1e-5 + 1e6      # 넣은 채로 소계와 같으면 실제 줄
    return True


def check(rows, fin=False):
    by = {(r["y"], r["rc"]): r for r in rows}; out = {}
    for r in rows:
        k, it, raw = r["k"], r.get("items") or [], r.get("raw") or []; B, I, TL, TA = k.get("borrowings"), k.get("int_exp"), k.get("total_liab"), k.get("total_assets"); F = {"borrowings": [], "int_exp": []}
        b, i = F["borrowings"], F["int_exp"]; ann = 4 / Q[r["rc"]]; prev = by.get((str(int(r["y"]) - 1), "11011")); same = by.get((str(int(r["y"]) - 1), r["rc"]))
        P = (prev or {}).get("k") or {}; S = (same or {}).get("k") or {}; bs = [(_N(x[1]), x[2]) for x in raw if x[0] == "BS"]; got = {(_N(x[0]), x[3]) for x in it}; amts = [x[3] for x in it]
        pb = P.get("borrowings") if prev is not r else None; avg = 0 if B is None else (max(B, 0) + max(pb if pb is not None else B, 0)) / 2; rt = abs(I) * ann / avg * 100 if I is not None and avg > 0 else None
        # ── 총차입금 ──
        neg = [x for x in it if x[3] < 0 and not _CUT.search(x[0])]
        if neg or (B is not None and B < 0):
            b.append(["음수", f"재무상태표의 「{neg[0][0]}」이 음수({won(neg[0][3])})로 더해짐" if neg else "총차입금이 음수임"])
        if B and TL and B > TL * 1.005:
            b.append(["부채초과", f"총차입금 {won(B)}이 부채총계 {won(TL)}보다 큼"])
        if it and B is not None and abs(sum(amts) - B) > max(1e7, abs(B) * .001):
            b.append(["합계", f"구성 항목의 합 {won(sum(amts))}과 총차입금 {won(B)}이 다름"])
        if not fin and B is not None:
            lost = [(n, a) for n, a in bs if a > 0 and _DEBT.search(n) and not _NOT.search(n) and (n, a) not in got and a not in amts and a >= max(H["miss_min"], H["miss"] * abs(B)) and abs(a - B) > a * .002]
            same_nm = lambda n, a: any(_N(x[0]) == n and abs(x[3] - a) <= a * .02 for x in it)            # 사채 액면과 순액을 같은 이름으로 함께 적은 회사
            lost = [x for x in lost if not same_nm(*x) and not _subtotal(x[1], amts, r.get("bs"))]
            if lost:
                b.append(["빠진 줄", f"재무상태표의 「{lost[0][0]}」 {won(lost[0][1])}이 총차입금에 없음"])
            fl = [x for x in it if _FIN.fullmatch(_N(x[0]))]
            if fl and not (rt is not None and H["fl_ok"][0] <= rt <= H["fl_ok"][1]) and sum(x[3] for x in fl) >= max(H["miss_min"], H["fl"] * abs(B)):
                b.append(["금융부채 줄", f"「{fl[0][0]}」 {won(sum(x[3] for x in fl))}이 통째로 들어갔는데 이자율이 맞지 않음. 차입금이 아닌 부채가 섞였을 수 있음"])
            fo = [(n, a) for n, a in bs if a > 0 and _FOUT.fullmatch(n) and "금융부채" in n and (n, a) not in got and a not in amts]
            hint = not any(x[1] != "리스" for x in it) and abs(I or 0) >= 3e7 or avg > 0 and rt is not None and rt > H["fl_rate"] or avg <= 0 and abs(I or 0) >= 3e7
            if fo and TL and hint and sum(a for _, a in fo) >= max(H["miss_min"], H["fl_out"] * abs(B), H["fl_tl"] * TL):
                b.append(["기타금융부채", f"「{fo[0][0]}」 {won(sum(a for _, a in fo))}이 총차입금에 없음. 차입금이 섞였을 수 있음"])
            dep = [x for x in it if "보증금" in x[0]]
            if dep:
                b.append(["보증금", f"「{dep[0][0]}」이 들어감. 보증금은 차입금이 아님"])
            ls = [abs(x[2]) for x in raw if x[0] == "CF" and re.search(r"리스부채", _N(x[1])) and re.search(r"상환|지급|감소|원금", _N(x[1])) and "이자" not in x[1]]
            if ls and not any("리스" in x[0] or x[1] == "리스" for x in it) and max(ls) * ann >= max(H["lease_min"], H["lease"] * abs(B)):
                b.append(["리스 누락", f"리스부채를 {won(max(ls))} 상환했는데 총차입금에 리스부채가 없음"])
        if not fin and B is not None and pb is not None and (B > 0 or pb > 0):
            d, hi, lo = B - pb, max(B, pb), min(B, pb); base = max(P.get("total_assets") or 0, TA or 0); cff = k.get("cff")
            if hi and lo > 0 and 700 <= hi / lo <= 1400:
                b.append(["단위", f"직전 연말의 {'1,000배' if d > 0 else '1,000분의 1'} 수준({won(pb)} → {won(B)}). 단위 확인"])
            elif abs(d) >= max(H["jump_min"], H["jump_ta"] * base) and hi >= H["jump"] * max(lo, 1) and (cff is None or abs(d - cff) > .7 * abs(d)):
                b.append(["급변", f"직전 연말 {won(pb)}에서 {won(B)}으로 급변했으나 재무활동현금흐름({won(cff) if cff is not None else '없음'})으로 설명되지 않음"])
        # ── 이자비용(연환산 ÷ 기초·기말 평균 차입금) ──
        if not fin and I is not None and B is not None:
            ai = abs(I) * ann; conv = sum(x[3] for x in it if x[1] in ("CB", "BW", "EB", "리스"))
            if abs(I) >= H["only"] and avg <= 0:
                b.append(["이자만 있음", f"총차입금이 0인데 이자비용이 {won(I)}임"]); i.append(["이자만 있음", f"총차입금이 0인데 이자비용이 {won(I)}임"])
            elif avg > 0:
                amort = k.get("int_src") == "이자비용" and conv >= .5 * B and rt < 40       # 전환사채 할인 상각이 든 발생 이자비용은 이자율이 높게 나옴
                if rt > H["rate_hi"] and not amort and abs(I) - avg * H["rate_ref"] / 100 / ann >= H["rate_ex"]:
                    t = f"이자비용이 평균 차입금의 {rt:,.0f}%(연환산). " + ("금융비용 총액을 쓴 값이라 외환·평가손실이 섞였을 수 있음" if k.get("int_src") == "금융비용" else "이자비용이 많게 또는 차입금이 적게 잡혔을 수 있음")
                    i.append(["이자율 높음", t])
                    if k.get("int_src") != "금융비용":
                        b.append(["이자율 높음", t])
        elif not fin and I is None and B and min(B, pb if pb is not None else B) >= H["none_b"]:
            i.append(["이자 없음", f"총차입금이 {won(B)}인데 이자비용이 비어 있음"])
        si = S.get("int_exp")
        if not fin and I and si and same is not r:
            hi, lo = max(abs(I), abs(si)), max(min(abs(I), abs(si)), 1); sb = S.get("borrowings")
            odd = rt is not None and rt > H["ij_hi"] and abs(I) > abs(si)
            if 700 <= hi / lo <= 1400 and hi >= 1e8 and odd:
                i.append(["단위", f"전년 같은 기간의 1,000배 수준. 단위 확인"])
            elif hi / lo >= H["ij"] and hi - lo >= H["ij_min"] and odd and sb and B and max(sb, B) / max(min(sb, B), 1) < 1.5:
                i.append(["급변", f"차입금은 비슷한데 이자비용이 전년 같은 기간 {won(si)}에서 {won(I)}으로 급증"])
        if b or i:
            out[r["key"]] = {x: v for x, v in F.items() if v}
    return out


# ── 회사 화면 자료(data/c/코드.json)에 붙이기 ──────────────────────────────────────────────
_SRC = {}
ITEMS = ("borrowings", "int_exp")


def src():
    """val_src.json: 공시 원문에서 실제로 대조한 칸의 기록 {코드: {"OFS|2026|11014|borrowings": [대조한 값(억원), 계산 횟수, 대조일]}}"""
    if not _SRC:
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parent / "val_src.json"
        _SRC.update(json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"-": {}})
    return _SRC


def load(con, cc, fs, periods):
    """그 회사·기준의 기간들(직전 연말 포함) → check()에 넣을 줄. 총차입금은 화면과 같은 규칙(text_fix.json으로 바로잡은 값)"""
    import sys
    from pathlib import Path
    root = str(Path(__file__).resolve().parent)
    for x in (root, root + "/collect"):
        if x not in sys.path:
            sys.path.append(x)
    from financials import borrow_items
    import text_fix as T
    fx = T.cfg()["bor"].get(cc); want = set(periods) | {(str(int(y) - 1), "11011") for y, _ in periods}; out = []
    cols = ("corp_code", "fs_div", "bsns_year", "reprt_code", "sj_div", "account_id", "account_nm", "thstrm_amount", "ord"); K = ("borrowings", "int_exp", "total_liab", "total_assets", "cff", "int_src")
    for y, rc in sorted(want):
        k = con.execute(f"SELECT {','.join(K)} FROM fin_kpi WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=?", (cc, fs, y, rc)).fetchone()
        if not k:
            continue
        rows = [dict(zip(cols, r)) for r in con.execute(f"SELECT {','.join(cols)} FROM fin_raw WHERE corp_code=? AND fs_div=? AND bsns_year=? AND reprt_code=?", (cc, fs, y, rc))]
        it = borrow_items(rows); it = T.bor_apply(fx, rows, it) if fx and rows else it; bs = sorted((r for r in rows if r["sj_div"] == "BS"), key=lambda r: r["ord"] if r["ord"] is not None else 1e9); kk = dict(zip(K, tuple(k)))
        if it and kk["borrowings"] is not None and abs(sum(i["amt"] for i in it) - kk["borrowings"]) > 1e6 and fx:
            it = []                                             # 회사별 바로잡기가 다른 단계에서 적용된 기간: 구성은 따지지 않고 합계만 봄
        out.append({"key": (y, rc), "y": y, "rc": rc, "k": kk, "items": [[i["nm"], i["kind"], i["cur"], i["amt"]] for i in it],
                    "raw": [[r["sj_div"], r["account_nm"], r["thstrm_amount"]] for r in rows if r["thstrm_amount"]], "bs": [(_N(r["account_nm"]), r["thstrm_amount"]) for r in bs]})
    return out


def attach(con, d):
    """d["chk"] = {"OFS": {"2026.09": {"borrowings": {"f": [[규칙, 까닭], …]} 또는 {"v": [계산 횟수, 대조일]}}}} — 값은 바꾸지 않음. 외화 공시 회사는 문턱값(원화)이 맞지 않아 뺌"""
    if d.get("currency") and d["currency"] != "KRW":
        d["chk"] = {"_": "fx"}; return
    c = d["company"]; cc = c["corp_code"]; rec = src().get(c.get("stock_code")) or {}; fin = (c.get("induty_code") or "")[:2] in ("64", "65", "66"); out = {}
    for fs, L in (d.get("kpi") or {}).items():
        lab = {(str(r["bsns_year"]), str(r["reprt_code"])): r for r in L}; bd = {(str(b["year"]), str(b["rc"])): b for b in ((d.get("borrow_bd") or {}).get(fs) or [])}; ps = list(dict.fromkeys(list(lab) + list(bd)))
        F = check(load(con, cc, fs, ps), fin)
        for p in ps:
            r = lab.get(p) or {}; name = str(r.get("label") or bd.get(p, {}).get("label") or p[0]); o = {}; v0 = {}
            for it in ITEMS:
                v = r.get(it) if p in lab else (bd[p]["total"] if it == "borrowings" else None); s = rec.get("|".join((fs, *p, it))); v0[it] = v
                if s and v is not None and abs(v / 1e8 - s[0]) <= .11:                 # 지금 값이 대조한 값과 같을 때만 대조 표시(새 공시로 바뀌면 사라짐)
                    o[it] = {"v": s[1:]}
                elif (F.get(p) or {}).get(it):
                    o[it] = {"f": F[p][it]}
            for it in o:
                o[it]["x"] = round(v0[it] / 1e8, 1) if v0.get(it) is not None else None       # 화면 숫자가 이 값일 때만 표시(따로 만든 상세자료와 어긋나면 표시하지 않음)
            if o:
                o["rn"] = str(r.get("rcept_no") or bd.get(p, {}).get("rcept_no") or "")[:14] or None; out.setdefault(fs, {})[name] = o
    d["chk"] = {"_": "fin" if fin else "ok", **out}
