"""대조 기록 엑셀(심사DB_다시계산_전후값) → val_src.json. 두 차례 따로 계산해 같았던 칸만 담는다. python3 tools/mk_valsrc.py 파일.xlsx 대조일"""
import json, re, sys
import openpyxl
W = openpyxl.load_workbook(sys.argv[1], read_only=True); DAY = sys.argv[2]; R = lambda n: list(W[n].iter_rows(values_only=True))[2:]
FS, IT, M = {"별도": "OFS", "연결": "CFS"}, {"총차입금": "borrowings", "이자비용": "int_exp"}, {3: "11013", 6: "11012", 9: "11014", 12: "11011"}


def per(t):
    m = re.search(r"(20\d\d)년", t); r = t[m.end():]; q = re.search(r"(?:1~)?(\d+)월", r)
    return m[1], M[int(q[1])] if q else "11011"


hold = set()                                    # 추정이 들어갔거나 판단이 남은 회사는 총차입금 대조 표시를 하지 않음
for k, names, _ in R("예외와 확인할 것"):
    if k in ("추정이 들어간 값", "판단이 필요함", "확인하지 못함"):
        hold |= {re.sub(r"\(.*?\)", "", x).strip() for x in re.sub(r"\([^)]*\)", "", names or "").split(",")}
O, n = {}, 0
for r in R("새로 찾아 고친 값"):
    if r[2] in IT and r[6] == r[7] == r[8] and r[8] is not None and not (r[0] in hold and r[2] == "총차입금"):
        O.setdefault(r[1], {})["|".join((FS[r[3]], *per(r[4]), IT[r[2]]))] = [r[8], 2, DAY]; n += 1
for r in R("다시 계산한 칸"):
    if r[2] in IT and r[9] is not None and not (r[0] in hold and r[2] == "총차입금") and ((r[10] == "같음" and r[7] == r[9]) or (r[10] == "틀려서 바로잡음" and r[7] == r[9] and r[8] in (None, r[9]))):
        O.setdefault(r[1], {})["|".join((FS[r[3]], *per(r[4]), IT[r[2]]))] = [r[9], 3 if r[8] is not None else 2, DAY]; n += 1
json.dump(O, open("val_src.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":")); print("회사", len(O), "칸", n, "뺀 회사", sorted(hold))
