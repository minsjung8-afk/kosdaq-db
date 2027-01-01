"""배포 뒤 공개 사이트를 읽기만 해서 표시가 들어갔는지 확인"""
import json, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
U = "https://kosdaq-db.pages.dev/"


def g(p):
    for i in range(3):
        try:
            return urllib.request.urlopen(urllib.request.Request(U + p, headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read().decode("utf-8")
        except Exception as e:  # noqa
            x = e; time.sleep(3)
    return "ERR " + repr(x)


h = g(""); print("index", 'chk.js"' in h, "VCHK.run" in h, "| page.js", "chk.js" in g("detail/page.js"), "| chk.js", g("chk.js")[:60].replace("\n", " "))
m = json.loads(g("data/companies.json")); print("만든 시각", m["meta"]["built_at"], "회사", m["meta"]["count"])
for c in "139480 015760 267250 079940 097950".split():
    d = json.loads(g(f"data/c/{c}.json")); k = (d["kpi"].get("OFS") or d["kpi"]["CFS"])[-1]; print(c, d["company"]["corp_name"], k["label"], k["borrowings"], json.dumps(d.get("chk"), ensure_ascii=False)[:420])


def one(i):
    try:
        x = json.loads(g(f"data/c/{i['code']}.json")).get("chk")
    except Exception:  # noqa
        return "err"
    s = json.dumps(x); return ("f" if '"f":' in s else "") + ("v" if '"v":' in s else "") or ("none" if x is None else "-")


import collections
with ThreadPoolExecutor(24) as e:
    print("전체", collections.Counter(e.map(one, m["items"])))
