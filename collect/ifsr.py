"""보험사 본등급(보험금지급능력 IFSR) — 신종·후순위 평가서 본문에서 읽기 (2026-12-16 사용자: 생명·화재보험사 등재, 본등급이 뱃지에)

배경: 금감원 신용평가공시에 보험금지급능력평가가 따로 올라오지 않는 보험사가 있다(코리안리·ABL생명 등 — 신종자본증권·후순위채 평가만 공시).
신종·후순위 등급은 본등급보다 1~2노치 낮아 대표 등급으로 쓰지 않는데, 그러면 이들 보험사는 뱃지가 비거나 '본등급 아님' 참고 표시뿐이다.
신종·후순위 평가서 본문에는 보통 그 회사의 보험금지급능력 등급이 적혀 있다 → 평가서 원문에서 그 문구를 읽어 저장한다(추정·노칭 역산 없음, 원문 문구를 snip으로 보관).

  rating_ifsr(src_url PK, corp_code, agency, disc_dt, grade, outlook, snip, fetched_at)
  python run.py chain --steps "ifsr:[--codes ...] [--dry-run]"
대상: 보험사(이름·업종) 중 credit_rating에 보험금지급능력평가·기업신용평가가 없고 신종·후순위 평가서가 있는 회사 — 평가사별 최신 1건.
"""
import io
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import connect, log, now, UA  # noqa: E402

GR = r"(AAA|AA\+|AA-|AA|A\+|A-|A|BBB\+|BBB-|BBB|BB\+|BB-|BB|B\+|B-|B|CCC|CC|C|D)(?![A-Za-z0-9+\-])"
# 공백을 모두 지운 본문에서 찾는다(나이스 PDF는 글자 사이에도 공백). 등급 앞 연결어(은/는/이/:/'/“/( 등)는 몇 글자까지 허용
PATS = [re.compile(r"보험금지급능력(?:평가)?(?:등급)?(?:\(IFSR\)|\(InsurerFinancialStrengthRating\))?[은는이을를의:：=]?[\(\[‘'“\"]?" + GR),
        re.compile(r"IFSR(?:등급)?[은는이:：=]?[\(\[‘'“\"]?" + GR)]
INS_RE = r"생명|손해보험|화재|재보험|보증보험|해상보험|라이프|코리안리"


def ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS rating_ifsr (src_url TEXT PRIMARY KEY, corp_code TEXT, agency TEXT, disc_dt TEXT,
                   grade TEXT, outlook TEXT, snip TEXT, fetched_at TEXT)""")
    if "method" not in [r[1] for r in con.execute("PRAGMA table_info(rating_ifsr)")]:
        con.execute("ALTER TABLE rating_ifsr ADD COLUMN method TEXT")   # 기재(등급 문구) / 노칭(평가서가 밝힌 'IFSR 대비 N notch down' + 그 평가서의 등급)


_GL = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-", "CCC", "CC", "C", "D"]
# 2026-12-16 첫 실행: 한신평 신종·후순위 평가서는 IFSR 등급 자체 대신 '보험금지급능력평가 신용등급 대비 2notch down'을 적는다(코리안리 신종 AA, ABL 후순위 A+)
NOTCH = re.compile(r"보험금지급능력(?:평가)?(?:신용)?등급(?:\(IFSR\))?대비(\d)\s*(?:notch|노치)(?:down|하향|낮)")


def notch_up(text, grade):
    """평가서가 밝힌 노칭 폭으로 본등급 계산 — 평가사 자신의 기재(IFSR 대비 N notch down)와 그 평가서의 등급만 사용. → (등급, 문구) | (None, None)"""
    t = re.sub(r"\s+", "", text or "")
    ns = {int(m.group(1)) for m in NOTCH.finditer(t)}
    g = (grade or "").strip().split(" ")[0]
    if len(ns) != 1 or g not in _GL:
        return None, None
    n = ns.pop()
    i = _GL.index(g) - n
    if i < 0 or n > 3:
        return None, None
    m = NOTCH.search(t)
    return _GL[i], f"{g} + {n}notch | " + t[max(0, m.start() - 20): m.end() + 10]


def extract(text):
    """→ (등급, 근거 문구) | (None, None). 본문 여러 곳에 나오면 가장 많이 나온 등급(동수면 먼저 나온 것)."""
    t = re.sub(r"\s+", "", text or "")
    hits = []
    for p in PATS:
        for m in p.finditer(t):
            hits.append((m.start(), m.group(1), t[max(0, m.start() - 30): m.end() + 20]))
    if not hits:
        return None, None
    hits.sort()
    cnt = Counter(h[1] for h in hits)
    best = max(cnt.items(), key=lambda kv: (kv[1], -min(h[0] for h in hits if h[1] == kv[0])))[0]
    snip = next(h[2] for h in hits if h[1] == best)
    if len(cnt) > 1:
        snip += f" (다른 표기 {dict(cnt)})"
    return best, snip[:200]


def targets(con, corp_codes=None):
    rows = con.execute(f"""SELECT r.corp_code, r.agency, r.target_type, r.eval_kind, r.disc_dt, r.grade, r.outlook, r.file_url, c.corp_name
        FROM credit_rating r JOIN company c ON c.corp_code=r.corp_code
        WHERE r.file_url IS NOT NULL AND (r.target_type LIKE '%신종%' OR r.target_type LIKE '%후순위%')
          AND COALESCE(r.eval_kind,'') NOT LIKE '%정정%' AND COALESCE(r.eval_kind,'') NOT LIKE '%취소%'
          AND COALESCE(r.grade,'') NOT IN ('취소','철회','WD','NR','-') AND r.target_type NOT LIKE '%보증%'
          AND r.disc_dt >= date('now','-2 years') AND r.file_url NOT IN (SELECT src_url FROM rating_ifsr)
          AND r.corp_code NOT IN (SELECT corp_code FROM credit_rating WHERE target_type LIKE '%보험금지급능력%' OR target_type LIKE '%기업신용평가%')
        ORDER BY r.corp_code, r.agency, r.disc_dt DESC""").fetchall()
    seen, out = set(), []
    for r in rows:
        if corp_codes and r[0] not in corp_codes:
            continue
        if not corp_codes and not re.search(INS_RE, r[8] or ""):
            continue
        if (r[0], r[1]) in seen:
            continue
        seen.add((r[0], r[1]))
        out.append(r)
    return out


def run(corp_codes=None, con=None, dry=False):
    import requests
    import rating_valid
    con = con or connect()
    ensure(con)
    todo = targets(con, set(corp_codes) if corp_codes else None)
    print(f"[ifsr] 대상 {len(todo)}건(보험사 · 평가사별 최신 신종·후순위 평가서) · {'점검만' if dry else '저장'}", flush=True)
    got = 0
    for r in todo:
        cc, ag, tt, ek, dt, gr, ol, url, nm = r
        try:
            data = requests.get(url, headers=UA, timeout=(15, 60)).content
            if data[:4] != b"%PDF":
                raise RuntimeError("PDF 아님")
            g = snip = None
            method = "기재"
            ctx, tlen = [], 0
            for name, fn in rating_valid._pdf_texts(data, pages=8):
                try:
                    txt = fn()
                    g, snip = extract(txt)
                except Exception:  # noqa
                    continue
                if not g:
                    g, snip = notch_up(txt, gr)
                    method = "노칭" if g else None
                if g:
                    break
                if not ctx:                              # 못 찾으면 관련 낱말 주변을 로그로(문구 패턴 보완용)
                    t2 = re.sub(r"\s+", "", txt or "")
                    tlen = len(t2)
                    ctx = [t2[max(0, m.start() - 25): m.end() + 25] for m in re.finditer(r"지급능력|IFSR|FinancialStrength|본등급|선순위|기업신용", t2)][:4]
            if not g:
                snip = f"[{tlen}자] " + " ‖ ".join(ctx) if ctx or tlen else "(글자 없음 — 그림 PDF?)"
            print(f"  {nm} · {ag} {dt} {tt} {gr} → 본등급 {g or '못 찾음'}{'(노칭)' if g and method == '노칭' else ''} | {(snip or '-')[:400]}", flush=True)
            if g and not dry:
                con.execute("INSERT OR REPLACE INTO rating_ifsr (src_url, corp_code, agency, disc_dt, grade, outlook, snip, fetched_at, method) VALUES (?,?,?,?,?,?,?,?,?)",
                            (url, cc, ag, dt, g, ol, snip, now(), method))
            got += bool(g)
        except Exception as e:  # noqa
            print(f"  {nm} · {ag} {dt} 실패: {e}", flush=True)
            if not dry:
                log(con, cc, "ifsr", "fail", e)
    if not dry:
        con.commit()
    print(f"[ifsr] 완료 · 본등급 찾음 {got}/{len(todo)}", flush=True)
    return got
