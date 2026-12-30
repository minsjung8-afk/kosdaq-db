"""받아 둔 공시 원문(src/*.zip)에서 표와 본문만 남기고 줄여 out/ 에 압축 저장. 임원·이사회·주주총회·보수 등 개인 정보가 많은 장은 뺀다. 네트워크·DB·사이트 접근 없음."""
import io, lzma, re, sys, zipfile
from pathlib import Path
SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
DROP = re.compile(r"임원|이사회|주주총회|감사제도|전문가의 ?확인|대표이사 등의 ?확인|보수|직원")
KEEP = {"TITLE", "TABLE", "TR", "TD", "TH", "TE", "TU", "P", "TABLE-GROUP", "SECTION-1", "SECTION-2", "SECTION-3", "DOCUMENT-NAME", "COMPANY-NAME"}
def tag(m):
    s, n, a = m.group(1), m.group(2).upper(), m.group(3) or ""
    if n == "BR": return " "
    if n not in KEEP: return ""
    if s: return f"</{n}>"
    sp = "".join(f' {k}="{v}"' for k, v in re.findall(r'\b(COLSPAN|ROWSPAN)\s*=\s*"(\d+)"', a, re.I) if v != "1")
    return f"<{n}{sp}>"
def slim(b):
    for enc in ("utf-8", "cp949"):
        try: t = b.decode(enc); break
        except UnicodeDecodeError: t = None
    if t is None: t = b.decode("utf-8", "replace")
    t = re.sub(r"<!--.*?-->|<\?.*?\?>|<(IMAGE|IMG-CAPTION|SUMMARY)\b.*?</\1>", "", t, flags=re.S | re.I)
    t = re.sub(r"<(/?)([A-Za-z][\w.-]*)((?:\s[^<>]*)?)/?>", tag, t)
    t = re.sub(r"[ \t\r\n\u00a0]+", " ", t); t = re.sub(r"\s*(</?[A-Z0-9-]+[^>]*>)\s*", r"\1", t); t = re.sub(r"<P></P>", "", t)
    parts = re.split(r"(?=<TITLE>)", t)
    return "".join(p for p in parts if not DROP.search(re.match(r"<TITLE>(.*?)</TITLE>", p).group(1) if re.match(r"<TITLE>(.*?)</TITLE>", p) else ""))
tot = 0
for f in sorted(SRC.glob("*.zip")):
    z = zipfile.ZipFile(f); ns = [n for n in z.namelist() if n.lower().endswith(".xml")]
    if f.stem.split("_")[1] == "p": ns = sorted(ns, key=len)[:1]          # 정기보고서는 본문만(첨부 감사보고서 제외)
    s = "\n".join(slim(z.read(n)) for n in ns); x = lzma.compress(s.encode("utf-8"), preset=9)
    (OUT / (f.stem + ".xml.xz")).write_bytes(x); tot += len(x); print(f.stem, len(z.namelist()), len(s), len(x))
print("합계", tot)
