"""밤 정기 작업(catchup)의 시간 배분·기록 — 2026-12-31 사용자 '비상장사 시간제한 오류 등 안돌아가는 문제는 수정 필요' · '필요시 로직을 개편해'

실측(12-21~12-31, 11일): 200분 중 57~94분을 '단계가 끝날 때마다 사이트 새로 만들기'(최대 12번, 번당 5~8.5분)에 써서 뒤 단계가 밤마다 잘리거나 건너뛰어짐.
  비상장 추가(audit_add)는 7일 연속 못 돎. 끊긴 뒤 이어하기도 03:30 verify가 늘 대기 중이라 매번 생략됨.
바꾼 점: ① 사이트는 마지막에 한 번만(워크플로 build site 단계) ② 다음 정기 작업 시각에서 거꾸로 센 마감 전에 스스로 멈춤(강제 종료 없음)
  ③ 뒤 단계(TAIL)는 못 돈 날이 많은 순서로, 뒤에 남은 단계 몫을 떼어 놓고 예산 배정 ④ 못 돈 단계는 verify(03:30)가 끝난 뒤 이어서 ⑤ 단계별 결과를 night_step 표에 남기고 3일 넘게 못 돌면 알림
"""
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
FINAL_MIN = 17          # 수집 뒤 저장·백업·사이트 빌드·배포(12-31 실측 12분) + 여유
MAX_MIN = 185           # 워크플로 수집 상한(200분)보다 먼저 멈춤
RESUME_MIN = 40         # 이어하기는 이만큼 시간이 있을 때만
ALERT = 3               # 연속 며칠 못 돌면 알릴지
RESUME_ARG = "이어하기"

# worker/scheduler.js의 TABLE과 같아야 함(smoke_test가 대조). dow: 0=일 … 6=토
TABLE = [
    {"hh": 7, "mm": 0, "dow": [1, 2, 3, 4, 5], "job": "daily"}, {"hh": 7, "mm": 30, "dow": [1, 2, 3, 4, 5], "job": "subst"},
    {"hh": 8, "mm": 30, "dow": [1, 2, 3, 4, 5], "job": "daily"}, {"hh": 0, "mm": 10, "job": "catchup"},
    {"hh": 10, "mm": 20, "job": "da_backfill"}, {"hh": 3, "mm": 30, "job": "verify"},
    {"hh": 10, "mm": 0, "dom": [2], "job": "fin"}, {"hh": 5, "mm": 30, "dom": [1, 15], "job": "rating"},
    {"hh": 20, "mm": 0, "dow": [0, 2, 4], "job": "news"}, {"hh": 10, "mm": 0, "dom": [17], "mon": [5, 8, 11], "job": "fin"},
    {"hh": 5, "mm": 0, "dom": [5], "mon": [4], "job": "biz"}]

# 뒤 단계: 날마다 조금씩 채우면 되는 보강. 값 = 이 단계 몫으로 남겨 둘 최소 시간(분)
TAIL = {"audit_add": 20, "da_backfill": 10, "da_direct": 10, "da_ai": 1, "hk": 1, "hybrid_out": 3, "da": 1, "da_notes": 1, "audit_scan": 1, "price_backfill": 6}
LABEL = {"audit_add": "비상장사 추가", "da_backfill": "과거 상각비 보강", "da_direct": "상각비 원문 보강", "da_ai": "상각비 AI 판독", "hk": "증권사 리포트 목록",
         "hybrid_out": "신종자본증권 잔액", "da": "상각비(XBRL)", "da_notes": "상각비 주석", "audit_scan": "감사보고서 회사 찾기", "price_backfill": "과거 시세 보강",
         "periodic": "새 정기보고서", "mezz": "메자닌", "mezz_ledger": "메자닌 상환 공시", "biz": "사업내용", "summarize": "사업내용 요약", "fin": "연간 재무",
         "quarters": "분기 재무", "kpi": "재무지표 재계산", "notes": "주석 원문", "review_points": "심사 포인트", "dividend": "배당", "invest": "타법인 출자",
         "periodic_gap": "빠진 보고서 찾기", "audit_fix": "감사의견", "review": "검토의견", "rating_delta": "새 신용평가서", "rating_resume": "신용등급 전수 조회", "rating_guar": "보증부 등급 확인",
         "rating_valid": "등급 유효기간", "fin_ofs": "별도 재무", "fin_yoy": "전년 동기 재무", "short_fy": "단기 결산 리츠", "newlist_fill": "신규 상장사 채우기", "ifsr": "보험사 등급"}
WHY = {"time": "시간 부족", "cut": "중간에 끊김", "run": "중간에 끊김", "wait": "시작 못 함", "quota": "DART 한도", "error": "오류"}


def now_kst():
    return datetime.now(KST)


def next_job(t):
    """t 뒤 첫 정기 작업의 (시각, 이름)"""
    t = t.replace(second=0, microsecond=0)
    best = None
    for d in range(0, 3):
        day = (t + timedelta(days=d)).date()
        for r in TABLE:
            if "dow" in r and (day.weekday() + 1) % 7 not in r["dow"] or "dom" in r and day.day not in r["dom"] or "mon" in r and day.month not in r["mon"]:
                continue
            x = datetime(day.year, day.month, day.day, r["hh"], r["mm"], tzinfo=KST)
            if x > t and (best is None or x < best[0]):
                best = (x, r["job"])
    return best


def minutes_left(t):
    """지금 시작하는 밤 작업이 수집에 쓸 수 있는 시간(분) — 다음 정기 작업 전에 저장·배포까지 끝나도록"""
    return min(MAX_MIN, (next_job(t)[0] - t).total_seconds() / 60 - FINAL_MIN)


def ensure(con):
    con.execute("CREATE TABLE IF NOT EXISTS night_step (dt TEXT, step TEXT, status TEXT, sec REAL, calls INTEGER, note TEXT, at TEXT, PRIMARY KEY (dt, step))")


def mark(con, dt, step, status, sec=None, calls=None, note=None):
    """status: wait(예정) run(실행 중) ok cut time quota error. 이어하기 실행의 시간·호출 수는 더함"""
    con.execute("""INSERT INTO night_step VALUES (?,?,?,?,?,?,?) ON CONFLICT(dt, step) DO UPDATE SET status=excluded.status,
                   sec=COALESCE(night_step.sec,0)+COALESCE(excluded.sec,0), calls=COALESCE(night_step.calls,0)+COALESCE(excluded.calls,0),
                   note=COALESCE(excluded.note, night_step.note), at=excluded.at""",
                (dt, step, status, sec, calls, (str(note)[:200] if note else None), now_kst().strftime("%Y-%m-%d %H:%M")))
    con.commit()


def streaks(con):
    """{단계: (연속으로 못 돈 밤 수, 마지막 까닭)} — 가장 최근 밤부터 거꾸로, ok를 만나면 끝"""
    ensure(con); out, done = {}, set()
    for dt, st, s in con.execute("SELECT dt, step, status FROM night_step ORDER BY dt DESC"):
        if st in done:
            continue
        if s == "ok":
            done.add(st); out.setdefault(st, (0, None))
        else:
            n, w = out.get(st, (0, None)); out[st] = (n + 1, w or s)
    return out


def arrange(names, con):
    """앞 단계는 그대로, 뒤 단계(TAIL)는 못 돈 밤이 많은 순서로(같으면 원래 순서)"""
    s = streaks(con); i = [n in TAIL for n in names]
    if True not in i:
        return list(names)
    head = [n for n in names if n not in TAIL]
    return head + sorted([n for n in names if n in TAIL], key=lambda n: -s.get(n, (0, None))[0])


def leftover(con, dt):
    """그 밤에 시간 때문에 못 끝낸 단계(DART 한도·오류는 이어서 돌려도 같으므로 제외)"""
    ensure(con)
    return [r[0] for r in con.execute("SELECT step FROM night_step WHERE dt=? AND status IN ('wait','run','cut','time') ORDER BY rowid", (dt,))]


def resume_line(con, t=None):
    """verify가 끝날 때 부름: 밤 작업에 못 끝낸 단계가 있고 다음 정기 작업까지 시간이 되면 이어하기 인자, 아니면 None"""
    t = t or now_kst()
    left = leftover(con, t.date().isoformat())
    if not left or not 1 <= t.hour < 7 or minutes_left(t) - 3 < RESUME_MIN:      # 3분: 다음 실행의 준비 시간
        return None
    return f"--hop 1 --steps 'catchup:--type {RESUME_ARG}'"


class Later(Exception):
    """이번 밤에는 시간이 모자라 이 단계를 미룸(못 돈 것으로 기록 → 이어하기·다음 밤 우선)"""


class Plan:
    """한 번의 밤 실행. run.py catchup이 단계마다 물어본다"""
    def __init__(self, con, names, resume=False, t=None, clock=None):
        import time
        ensure(con)
        self.con, self.clock, t = con, clock or time.time, t or now_kst()
        self.t0, self.dt, self.limit = self.clock(), t.date().isoformat(), max(0, minutes_left(t)) * 60
        only = set(leftover(con, self.dt)) if resume else set(names)
        self.order = [n for n in arrange(names, con) if n in only]
        self.i = -1
        if not resume:
            con.execute("DELETE FROM night_step WHERE dt=?", (self.dt,))
        for n in self.order:
            mark(con, self.dt, n, "wait")
        con.execute("DELETE FROM night_step WHERE dt < ?", ((t - timedelta(days=60)).date().isoformat(),)); con.commit()
        print(f"[night] 수집 가능 {self.limit / 60:.0f}분(다음 정기 작업 {next_job(t)[1]} {next_job(t)[0]:%H:%M}) · {'이어하기 ' if resume else ''}{len(self.order)}단계", flush=True)

    def remain(self):
        return self.limit - (self.clock() - self.t0)

    def reserve(self):
        """지금 단계 뒤에 남은 단계들의 최소 몫(초)"""
        return sum(TAIL.get(n, 0) for n in self.order[self.i + 1:]) * 60

    def budget(self, want_sec):
        return max(0, int(min(want_sec, self.remain() - self.reserve())))

    def start(self, n):
        """→ True면 실행. 남은 시간이 이 단계 최소 몫보다 적으면 False(다음에)"""
        self.i = self.order.index(n); self.s0 = self.clock()
        if self.remain() < max(1, TAIL.get(n, 1)) * 60:
            mark(self.con, self.dt, n, "time"); print(f"[catchup] {n} 다음으로 미룸 — 남은 시간 {max(0, self.remain()) / 60:.0f}분", flush=True)
            return False
        mark(self.con, self.dt, n, "run")
        return True

    def end(self, n, status="ok", calls=None, note=None):
        mark(self.con, self.dt, n, status, self.clock() - self.s0, calls, note)

    def report(self):
        rows = self.con.execute("SELECT step, status, sec, calls, note FROM night_step WHERE dt=?", (self.dt,)).fetchall()
        bad = [r for r in rows if r[1] != "ok"]
        print("[night] 단계별 시간(분): " + " · ".join(f"{r[0]} {(r[2] or 0) / 60:.1f}" for r in sorted(rows, key=lambda r: -(r[2] or 0)) if (r[2] or 0) >= 30), flush=True)
        print(f"[night] 끝난 단계 {len(rows) - len(bad)}/{len(rows)} · 남은 시간 {self.remain() / 60:.0f}분" + (" · 못 돈 단계: " + ", ".join(f"{r[0]}({WHY.get(r[1], r[1])})" for r in bad) if bad else ""), flush=True)
        for n, k, w in alerts(self.con):
            print(f"::warning::밤 작업 '{LABEL.get(n, n)}' 단계가 {k}일째 못 돌았음({WHY.get(w, w)})", flush=True)


def alerts(con, n=ALERT):
    """[(단계, 연속 밤 수, 까닭)] — n일 이상 못 돈 단계, 오래된 순"""
    return sorted([(s, k, w) for s, (k, w) in streaks(con).items() if k >= n], key=lambda x: -x[1])


def board_row(con):
    a = alerts(con); last = con.execute("SELECT MAX(dt) FROM night_step").fetchone()[0]
    rows = con.execute("SELECT step, status FROM night_step WHERE dt=?", (last,)).fetchall() if last else []
    bad = [f"{LABEL.get(s, s)}({WHY.get(w, w)})" for s, w in rows if w != "ok"]
    note = "밤 작업(00:10)에서 사흘 넘게 못 돈 단계. " + ("; ".join(f"{LABEL.get(s, s)} {k}일째({WHY.get(w, w)})" for s, k, w in a) if a else "없음") + \
           (f" · {last} 밤 {len(rows) - len(bad)}/{len(rows)}단계 완료" + (", 못 돈 단계 " + ", ".join(bad) if bad else "") if last else "")
    return {"k": "밀린 밤 작업 단계", "n": len(a), "note": note, "level": "ok", "examples": []}
