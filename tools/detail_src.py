"""상세자료용 공시 원문 받기 — DART 문서 API(document.xml)로 회사별 최근 정기보고서·감사보고서 원문만 받아 src/ 에 둔다.
DB·사이트·배포를 건드리지 않는다. 키는 출력하지 않는다(오류도 종류만 적음). 호출 상한 MAX_CALLS."""
import io, json, os, sys, time, urllib.parse, urllib.request, zipfile
from pathlib import Path
KEY = os.environ["DART_API_KEY"]; MAX = int(os.environ.get("MAX_CALLS", "90")); N = 0
OUT = Path("src"); OUT.mkdir(exist_ok=True); LOG = []
class Quota(Exception): pass
def get(ep, **p):
    global N
    if N >= MAX: raise Quota("상한")
    N += 1; time.sleep(0.4)
    try:
        with urllib.request.urlopen("https://opendart.fss.or.kr/api/" + ep + "?" + urllib.parse.urlencode({"crtfc_key": KEY, **p}), timeout=60) as r:
            b = r.read()
    except Exception as e:  # noqa  주소에 키가 들어 있어 종류만 남김
        raise RuntimeError("연결 실패 " + type(e).__name__) from None
    if b[:200].find(b"<status>020") >= 0 or b[:200].find(b'"020"') >= 0: raise Quota("DART 일일 한도")
    return b
def rows(corp, ty):
    j = json.loads(get("list.json", corp_code=corp, bgn_de="20260101", end_de="20261231", pblntf_ty=ty, page_count=100))
    return j.get("list") or []
def doc(code, tag, rc):
    b = get("document.xml", rcept_no=rc)
    if b[:2] != b"PK": raise RuntimeError("zip 아님")
    z = zipfile.ZipFile(io.BytesIO(b)); (OUT / f"{code}_{tag}_{rc}.zip").write_bytes(b)
    return [(n, z.getinfo(n).file_size) for n in z.namelist()]
for x in json.load(open("tools/detail_src.json", encoding="utf-8")):
    try:
        todo = [("p", x["rcept"])] if x.get("rcept") else []
        if x.get("audit"):
            L = rows(x["corp"], "F"); seen = {}
            for r in L:                                          # 최신순: 별도·연결 하나씩
                k = "c" if "연결" in r["report_nm"] else "s"
                if "감사보고서" in r["report_nm"] and "제출" not in r["report_nm"] and k not in seen: seen[k] = r["rcept_no"]; LOG.append(f'{x["name"]} {r["report_nm"]} {r["rcept_no"]}')
            todo = list(seen.items())
        if x.get("check"):
            L = [r for r in rows(x["corp"], "A")]; LOG.append(x["name"] + " 정기보고서: " + ", ".join(r["report_nm"] + " " + r["rcept_no"] for r in L[:4]))
            if L: todo = [("p", L[0]["rcept_no"])]
        if x.get("find"):                                      # 메자닌 발행결정 공시 찾기(발행일 앞뒤). 정정 포함 최신 것
            j = json.loads(get("list.json", corp_code=x["corp"], bgn_de=x["find"][0], end_de=x["find"][1], page_count=100))
            L = [r for r in (j.get("list") or []) if any(w in r["report_nm"].replace(" ", "") for w in ("전환사채", "신주인수권부사채", "교환사채", "종류주식")) and "결정" in r["report_nm"]]
            LOG.append(x["name"] + " 찾음: " + ", ".join(r["report_nm"].strip() + " " + r["rcept_no"] for r in L[:8])); todo = [("p", r["rcept_no"]) for r in L[:4]]
        for tag, rc in todo: LOG.append(f'{x["code"]} {x["name"]} {tag} {rc} {doc(x["code"], tag, rc)}')
    except Quota as e: LOG.append(f"중단: {e} ({x['name']}부터)"); break
    except Exception as e: LOG.append(f'{x["name"]} 실패: {type(e).__name__} {e}')
print("\n".join(LOG)); print("DART 호출", N); (OUT / "log.txt").write_text("\n".join(LOG) + f"\nDART 호출 {N}\n", encoding="utf-8")
