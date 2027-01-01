"""반영 전 점검(2027-01-01): 백업 DB로 사이트를 통째로 만들어 보고, 표시를 붙이기 전후로 회사 자료의 다른 값이 한 글자도 달라지지 않는지 전 회사에서 대조한다. R2 저장·배포·DART 호출 없음"""
import base64, json, lzma, sys, time
from pathlib import Path
R = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(R), str(R / "collect")]
import build_site as B, valchk
real, st, H, err, t = valchk.attach, {"n": 0, "same": 0, "diff": 0}, [], [], [0.0]


def wrap(con, d):
    a = json.dumps(d, ensure_ascii=False); n0 = con.total_changes; t0 = time.time()
    try:
        real(con, d)
    except Exception as e:  # noqa
        err.append([d["company"]["corp_name"], repr(e)[:200]]); d.pop("chk", None)
    t[0] += time.time() - t0; b = json.dumps({k: v for k, v in d.items() if k != "chk"}, ensure_ascii=False); st["n"] += 1; st["same" if a == b and con.total_changes == n0 else "diff"] += 1
    c = d["company"]; H.append([c["stock_code"], c["corp_name"], c["market"], c["induty_code"], d.get("chk"), {f: [[r["label"], r["reprt_code"], r["borrowings"], r["int_exp"], r["total_assets"], r["total_liab"]] for r in L] for f, L in d["kpi"].items()}])


def out(tag, o):
    b = base64.b64encode(lzma.compress(json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode())).decode(); n = 60000
    for i in range((len(b) + n - 1) // n):
        print(f"@@{tag}:{i:04d}:{b[i*n:i*n+n]}", flush=True)


valchk.attach = wrap; t0 = time.time(); B.build(); S = R / "site"
print("점검", st, "실패", len(err), err[:10], "검산", round(t[0]), "초, 전체", round(time.time() - t0), "초")
print("파일", (S / "chk.js").exists(), 'chk.js"' in (S / "index.html").read_text(encoding="utf-8"), "chk.js" in (S / "detail" / "page.js").read_text(encoding="utf-8"), len(list((S / "data" / "c").glob("*.json"))))
J = lambda c: json.loads((S / "data" / "c" / f"{c}.json").read_text(encoding="utf-8"))
for c in "139480 015760 267250 079940 097950".split():
    print(c, json.dumps(J(c).get("chk"), ensure_ascii=False)[:600])
miss = [f.stem for f in (S / "data" / "c").glob("*.json") if '"chk": ' not in f.read_text(encoding="utf-8")[-6000000:]]; print("표시 자료 없는 회사", len(miss), miss[:20]); out("ALL", H)
