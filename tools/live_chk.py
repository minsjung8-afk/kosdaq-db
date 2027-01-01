"""공개 사이트에 새 값이 나오는지 확인: tools/live.json [[주소, [찾을 글,…]],…]"""
import json, re, html, urllib.request, concurrent.futures as cf
L = json.load(open("tools/live.json"))
def get(u):
    try:
        r = urllib.request.Request("https://kosdaq-db.pages.dev/" + u, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
        t = urllib.request.urlopen(r, timeout=60).read().decode("utf-8", "replace")
        return json.dumps(json.loads(t), ensure_ascii=False) if u.endswith(".json") else re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
    except Exception as e:
        return "ERR " + repr(e)
ok = n = 0
with cf.ThreadPoolExecutor(8) as p:
    for (u, W), t in zip(L, p.map(get, [x[0] for x in L])):
        m = [w for w in W if w not in t]; n += len(W); ok += len(W) - len(m)
        if m or t.startswith("ERR"): print("X", u, len(t), t[:80] if t.startswith("ERR") else "", m)
print("맞음", ok, "/", n, "쪽", len(L))
