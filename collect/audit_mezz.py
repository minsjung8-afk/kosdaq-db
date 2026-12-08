"""비상장(정기보고서 없음) 감사보고서 주석 → 사채·메자닌 잔액 AI 추출 (2026-12-05 사용자 승인 ③ 파일럿, Haiku)

대상: mezz_checked가 '정기보고서 없음'인 회사(사업보고서 없이 감사보고서만 내는 비상장·SPC 제외) — 등급 보유 → 자산 큰 순.
절차: fin_raw의 감사보고서 접수번호(audit_fs가 적재, 별도 우선) 재사용(없으면 DART list 1콜) → 원문 1콜 → 주석에서 사채·전환사채·신주인수권부사채·
      교환사채·신종자본증권·차입금 관련 표·문단만 발췌(≤1.2만 자) → Haiku가 종류·명칭·액면·기말잔액·만기·금리·근거를 JSON으로.
저장: audit_mezz(결과 행) + audit_mezz_log(회사별 토큰·비용). 사이트 반영은 파일럿 품질을 사용자가 확인한 뒤(별도 작업).
규칙: 표·문장에 적힌 숫자만(단위 환산만 허용), 전기 제외, 확인 안 되면 null — 추정 금지. 잔액이 부채총계를 넘으면 단위 오독으로 보고 저장하지 않음.
비용: 건당 약 8천~1.2만 입력 토큰 → Haiku 약 1센트. AUDIT_MEZZ_BUDGET(기본 5달러) 초과 시 중단(누적 기준).
  python run.py rawdump --type audit_mezz [--limit N] [--codes ...]     (--type audit_mezz_dry: DB 저장 없이 결과 출력)
"""
import json
import os
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import connect, now  # noqa: E402
from business import _strip, fetch_document_xml  # noqa: E402
import notes_v2  # noqa: E402

MODEL = os.environ.get("AUDIT_MEZZ_MODEL", "claude-haiku-4-5")
PRICES = {"claude-haiku-4-5": (1.0, 5.0), "claude-sonnet-4-5": (3.0, 15.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.1, 0.5)}
PRICE_IN, PRICE_OUT = PRICES.get(MODEL, (3.0, 15.0))
_KEY = re.compile(r"사채|신주인수권|전환권|교환권|신종자본|영구채|후순위|차입금|자본증권")
_KEY_TBL = re.compile(r"사채|신주인수권|교환|전환|신종자본|영구|후순위|자본증권")

PROMPT = """당신은 감사보고서 주석에서 사채 잔액을 뽑는 여신심사 보조원이다. 아래는 한 회사 감사보고서(별도 또는 연결)의 사채·차입금 관련 주석 발췌다.
찾을 것: 당기말 현재 회사가 발행한 ① 일반사채(공모·사모 무보증사채, 담보부사채) ② 전환사채(CB) ③ 신주인수권부사채(BW) ④ 교환사채(EB) ⑤ 신종자본증권(영구채·조건부자본증권) 각 건의 액면(발행)금액과 당기말 잔액.
규칙:
- 표의 '(단위: 천원/백만원)'을 반드시 적용해 '원' 단위 정수로 환산한다. 단위 표시가 없으면 원으로 본다.
- 전기(전년) 숫자는 제외. 유동성사채(1년 내 만기)도 사채에 포함하되 같은 건을 두 번 세지 않는다.
- 잔액은 액면(미상환 권면총액)을 우선하고, 액면을 알 수 없고 장부금액만 있으면 basis를 '장부가'로 표시한다. 사채할인발행차금·전환권조정을 뺀 금액은 장부가다.
- 회사가 발행한 것만. 회사가 보유한(투자한) 타사 사채, 종속회사·관계회사가 발행한 사채는 제외.
- 표에 없는 숫자는 만들지 않는다. 확인되지 않는 항목은 null. 사채가 전혀 없으면 items를 빈 목록으로.
JSON으로만 답하라:
{"items": [{"kind": "일반사채|전환사채|신주인수권부사채|교환사채|신종자본증권", "name": "제N회 무보증 사모사채 등 표기 그대로", "face_amt": 원 또는 null, "remaining": 당기말 잔액(원) 또는 null, "basis": "액면|장부가|미확인", "maturity": "YYYY-MM-DD 또는 null", "rate": "연 이자율 문자열 또는 null", "src": "근거가 된 표·문장 30자 이내"}],
 "total_bonds": 당기말 사채 합계(원, 주석 합계 행이 있을 때만) 또는 null, "unit_seen": "표에서 본 단위 문구"}

"""



def _think(model):
    """2026-12-05: 5.5 모델은 thinking이 기본 ON이라 max_tokens를 생각에 다 써 text 블록이 비는 사고(haiku-5-5 20사 전부 실패, $0.53).
    haiku-5-5는 disabled, sonnet-5-5는 disabled 거부 → between_tools(도구 없으면 text만). 4.5 모델은 기본 OFF라 그대로."""
    m = str(model)
    if "haiku-5-5" in m:
        return {"thinking": {"type": "disabled"}}
    if "sonnet-5-5" in m or "opus-4-8" in m:
        return {"thinking": {"type": "between_tools"}} if "sonnet-5-5" in m else {}
    return {}

def _ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS audit_mezz (corp_code TEXT, rcept_no TEXT, kind TEXT, name TEXT, face_amt REAL, remndr_amt REAL,
                   basis TEXT, maturity TEXT, rate TEXT, src TEXT, model TEXT, at TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS audit_mezz_log (corp_code TEXT PRIMARY KEY, rcept_no TEXT, ok INTEGER, n_items INTEGER, total_bonds REAL,
                   tin INTEGER, tout INTEGER, model TEXT, at TEXT)""")


def _spent(con):
    tot = 0.0
    for m, tin, tout in con.execute("SELECT model, COALESCE(SUM(tin),0), COALESCE(SUM(tout),0) FROM audit_mezz_log GROUP BY model"):
        pi, po = PRICES.get(m or "", (3.0, 15.0))
        tot += tin / 1e6 * pi + tout / 1e6 * po
    return tot


def _notes_body(xml):
    """감사보고서 원문에서 주석 절 이후 본문. 제목이 없으면 전체(감사보고서는 재무제표 뒤가 곧 주석)."""
    tms = [(m.start(), _strip(m.group(1)).replace(" ", "")) for m in re.finditer(r"<TITLE[^>]*>(.*?)</TITLE>", xml, flags=re.S | re.I)]
    pos = [p for p, t in tms if re.search(r"주석$", t) or re.search(r"재무제표(에대한)?주석", t)]
    return xml[pos[0]:] if pos else xml


def _excerpt(xml, limit=12000):
    """사채·차입금 관련 표(행 텍스트) + 그 표 앞 문단. 표가 하나도 없으면 '사채' 문구 주변 창."""
    body = _notes_body(xml)
    blocks = notes_v2._blocks(body, cap=False)
    out, n, hit = [], 0, 0
    for i, b in enumerate(blocks):
        if "tbl" not in b:
            continue
        flat = " ".join(" ".join(r) for r in b["tbl"]["rows"])
        if not _KEY_TBL.search(flat):
            continue
        hit += 1
        lead = ""
        if i > 0 and "p" in blocks[i - 1]:
            p = blocks[i - 1]["p"]
            lead = p[-500:]
        u = b["tbl"].get("unit") or 1
        txt = f"\n### 발췌 {hit}\n{lead}\n(표 단위 배수 {u})\n" + "\n".join(" | ".join(c for c in r) for r in b["tbl"]["rows"][:40])
        if n + len(txt) > limit:
            txt = txt[:max(0, limit - n)]
        out.append(txt); n += len(txt)
        if n >= limit:
            break
    if not out:
        plain = _strip(body)
        last = -1
        for m in re.finditer(r"사채|신종자본증권", plain):
            if m.start() < last or len(out) >= 5:
                continue
            out.append("\n### 발췌(문장)\n" + plain[max(0, m.start() - 700):m.start() + 900]); last = m.start() + 900
    return "".join(out)[:limit]


def _targets(con, codes=None, limit=None):
    """'정기보고서 없음' 회사 중 미처리 — 등급 보유 → 자산 큰 순. 접수번호는 fin_raw(감사보고서 적재분, 별도 우선)"""
    rows = con.execute("""SELECT m.corp_code,
                            EXISTS (SELECT 1 FROM credit_rating r WHERE r.corp_code=m.corp_code AND r.file_url IS NOT NULL) AS rated,
                            (SELECT MAX(k.total_assets) FROM fin_kpi k WHERE k.corp_code=m.corp_code) AS ta
                          FROM mezz_checked m
                          WHERE m.report_nm LIKE '정기보고서 없음%'
                            AND NOT EXISTS (SELECT 1 FROM audit_mezz_log l WHERE l.corp_code=m.corp_code
                                            AND NOT (l.ok=0 AND l.n_items=0 AND COALESCE(l.tin,0)=0))   -- 2026-12-08: 토큰 0 실패(12/7 API 잔액 0으로 352사, 발췌 0자)는 재시도
                          ORDER BY rated DESC, ta DESC""").fetchall()
    out = []
    for r in rows:
        cc = r[0]
        if codes and cc not in codes:
            continue
        rc = con.execute("""SELECT rcept_no, bsns_year, fs_div FROM fin_raw WHERE corp_code=? AND reprt_code='11011' AND rcept_no IS NOT NULL AND rcept_no<>''
                            ORDER BY bsns_year DESC, (fs_div<>'OFS') LIMIT 1""", (cc,)).fetchone()
        out.append((cc, rc[0] if rc else None, rc[1] if rc else None, bool(r[1])))
        if limit and len(out) >= limit:
            break
    return out


def _n(v):
    try:
        return abs(float(v)) if isinstance(v, (int, float)) and v else None
    except Exception:  # noqa
        return None


def run(con=None, limit=None, codes=None, workers=6, dry=False, model=None):
    global MODEL, PRICE_IN, PRICE_OUT
    if model:   # 2026-12-08: run.py --model 로 모델 지정(haiku-5-5 전환 비교용). 가격표도 같이 바꿈
        MODEL = model
        PRICE_IN, PRICE_OUT = PRICES.get(MODEL, (3.0, 15.0))
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("[audit_mezz] ANTHROPIC_API_KEY 없음 — 건너뜀"); return 0
    import anthropic  # noqa
    from concurrent.futures import ThreadPoolExecutor
    con = con or connect()
    _ensure(con)
    budget = float(os.environ.get("AUDIT_MEZZ_BUDGET", "5"))
    spent0 = _spent(con)
    if spent0 >= budget:
        print(f"[audit_mezz] 누적 ${spent0:.2f} ≥ 예산 ${budget:.0f} — 실행 안 함", flush=True)
        return 0
    todo = _targets(con, codes, limit)
    print(f"[audit_mezz] 대상 {len(todo)}사(등급 보유 {sum(1 for t in todo if t[3])} · 접수번호 보유 {sum(1 for t in todo if t[1])}) · 누적 ${spent0:.2f} · 예산 ${budget:.0f} · {MODEL}", flush=True)
    client = anthropic.Anthropic()
    st = {"tin": 0, "tout": 0, "ok": 0, "none": 0, "fail": 0, "stop": False, "items": 0}
    lock = threading.Lock()

    def work(t):
        cc, rn, yr, _ = t
        if st["stop"] or common.QUOTA_HIT:
            return t, None, None, 0, 0, ""
        try:
            if not rn:                                         # 접수번호 없음 → 최근 2년 감사보고서 목록 1~2콜
                import audit_fs
                import datetime as _dt
                for y in (_dt.date.today().year - 1, _dt.date.today().year - 2):
                    reps = audit_fs.find_audit_reports(cc, y)
                    rn = reps.get("OFS") or reps.get("CFS")
                    if rn:
                        break
                if not rn:
                    return t, "", None, 0, 0, ""
            xml = fetch_document_xml(rn)
        except Exception as e:  # noqa
            if common.QUOTA_HIT or "한도" in str(e):
                return t, None, None, 0, 0, ""
            return t, "", None, 0, 0, ""
        ex = _excerpt(xml)
        if len(ex) < 150:
            return t, rn, {"items": [], "total_bonds": None, "unit_seen": "", "_empty": True}, 0, 0, ex
        for k in range(3):
            try:
                msg = client.messages.create(model=MODEL, **_think(MODEL), max_tokens=1500, messages=[{"role": "user", "content": PROMPT + ex}])
                out = "".join(getattr(b, "text", "") for b in msg.content if getattr(b, "type", "") == "text")
                i, j = out.find("{"), out.rfind("}")
                return t, rn, json.loads(out[i:j + 1]), msg.usage.input_tokens, msg.usage.output_tokens, ex
            except Exception as e:  # noqa
                if k == 2:
                    return t, "", None, 0, 0, ex
                import time; time.sleep(15 if "429" in str(e) else 3)

    with ThreadPoolExecutor(workers) as ex:
        for b in range(0, len(todo), 40):
            for t, rn, js, tin, tout, exc in ex.map(work, todo[b:b + 40]):
                cc = t[0]
                if rn is None:
                    continue
                nm = con.execute("SELECT corp_name FROM company WHERE corp_code=?", (cc,)).fetchone()
                nm = nm[0] if nm else cc
                if js is None:
                    st["fail"] += 1
                    if not dry:
                        con.execute("INSERT OR REPLACE INTO audit_mezz_log VALUES (?,?,?,?,?,?,?,?,?)", (cc, rn or "", 0, 0, None, tin, tout, MODEL, now()))
                    continue
                tl = con.execute("SELECT MAX(total_liab) FROM fin_kpi WHERE corp_code=?", (cc,)).fetchone()
                tl = tl[0] if tl and tl[0] else None
                items = []
                for it in (js.get("items") or []):
                    if not isinstance(it, dict):
                        continue
                    rem, face = _n(it.get("remaining")), _n(it.get("face_amt"))
                    if tl and ((rem and rem > tl * 1.05) or (face and face > tl * 3)):
                        continue                                   # 단위 오독 의심
                    kind = str(it.get("kind") or "")[:12]
                    if not re.search(r"사채|신종자본", kind):
                        continue
                    items.append((cc, rn, kind, str(it.get("name") or "")[:80], face, rem, str(it.get("basis") or "미확인")[:6],
                                  (str(it.get("maturity"))[:10] if it.get("maturity") else None), (str(it.get("rate"))[:20] if it.get("rate") else None),
                                  str(it.get("src") or "")[:80], MODEL, now()))
                tb = _n(js.get("total_bonds"))
                if tl and tb and tb > tl * 1.05:
                    tb = None
                st["tin"] += tin; st["tout"] += tout; st["items"] += len(items)
                st["ok" if items else "none"] += 1
                if dry or st["ok"] + st["none"] <= 12:              # 앞 12사는 결과를 로그에 그대로(품질 확인용)
                    print(f"[audit_mezz] {nm}({cc}) rcept={rn} 발췌 {len(exc):,}자 · 입력 {tin:,}/출력 {tout:,} 토큰 · 사채합계 {('%.0f억' % (tb / 1e8)) if tb else '-'} · 단위 '{js.get('unit_seen', '')}'", flush=True)
                    for it in items:
                        print(f"[audit_mezz]    {it[2]} {it[3]} 액면 {('%.0f억' % (it[4] / 1e8)) if it[4] else '-'} 잔액 {('%.0f억' % (it[5] / 1e8)) if it[5] is not None else '-'}({it[6]}) 만기 {it[7] or '-'} 금리 {it[8] or '-'} ← {it[9]}", flush=True)
                if not dry:
                    con.execute("DELETE FROM audit_mezz WHERE corp_code=?", (cc,))
                    con.executemany("INSERT INTO audit_mezz VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", items)
                    con.execute("INSERT OR REPLACE INTO audit_mezz_log VALUES (?,?,?,?,?,?,?,?,?)", (cc, rn, 1 if items else 0, len(items), tb, tin, tout, MODEL, now()))
            if not dry:
                con.commit()
            cost = spent0 + st["tin"] / 1e6 * PRICE_IN + st["tout"] / 1e6 * PRICE_OUT
            print(f"[audit_mezz] {min(b + 40, len(todo))}/{len(todo)} · 사채 있음 {st['ok']}사({st['items']}건) · 없음 {st['none']} · 실패 {st['fail']} · 누적 ${cost:.2f} · DART {common.CALLS}콜", flush=True)
            if cost >= budget:
                print("[audit_mezz] 예산 도달 — 중단", flush=True); st["stop"] = True; break
            if common.QUOTA_HIT:
                print("[audit_mezz] DART 한도 — 중단", flush=True); break
    print(f"[audit_mezz] 완료 · 사채 있음 {st['ok']}사({st['items']}건) · 없음 {st['none']} · 실패 {st['fail']} · 입력 {st['tin']:,} / 출력 {st['tout']:,} 토큰 · 이번 실행 ${st['tin'] / 1e6 * PRICE_IN + st['tout'] / 1e6 * PRICE_OUT:.2f}", flush=True)
    return st["ok"]
