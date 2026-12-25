"""Tax study v11: CSV plan, detailed progress and bounded catch-up. Stdlib only."""
import argparse
import csv
import datetime as dt
import json
import os
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parent
KST = dt.timezone(dt.timedelta(hours=9))
HEADERS = ["날짜", "요일", "시간", "집중 학습 과목 및 진도", "단계", "보충분", "단계별분"]
WEEKDAYS = "월화수목금토일"
SUBJECTS = ("세법학개론", "재무회계", "세법학개론", "원가관리회계",
            "세법학개론", "세법학개론", "재정학")
HOURS = (3, 3, 3, 3, 3, 4, 3)
STATUS = {"완료": "done", "부분": "partial", "미완료": "missed"}


def load_schedule(path=ROOT / "schedule.csv"):
    schedule = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if reader.fieldnames != HEADERS:
            raise ValueError("schedule.csv: invalid schedule header")
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"schedule.csv: invalid column count at line {reader.line_num}")
            day = dt.date.fromisoformat(row["날짜"])
            hours = int(row["시간"])
            detail = row[HEADERS[3]]
            lines = detail.splitlines()
            subject = lines[0].split(" | ")[0] if lines else ""
            reserve = int(row["보충분"])
            minutes = tuple(map(int, row["단계별분"].split("/")))
            phase = row["단계"]
            if day in schedule or row["요일"] != WEEKDAYS[day.weekday()] or hours != HOURS[day.weekday()] or subject != SUBJECTS[day.weekday()]:
                raise ValueError(f"schedule.csv: invalid date, weekday, hours or subject for {day}")
            if (phase not in ("정규", "최종복습") or reserve != (30 if phase == "정규" else 0)
                    or len(minutes) != 3 or min(minutes) <= 0 or sum(minutes) + reserve != hours * 60
                    or len(lines) != 4):
                raise ValueError(f"schedule.csv: invalid task times or phase for {day}")
            # Textbook names and chapter mappings belong exclusively to the CSV.
            # Enforce a meaningful task label, the planned minutes, and task content.
            for i, (line, expected) in enumerate(zip(lines[1:], minutes), 1):
                match = re.fullmatch(r"\S.*?\s*\((\d+)분\)(?:\s*:\s*\S.*)?", line.strip())
                if not match or int(match[1]) != expected:
                    raise ValueError(f"schedule.csv: invalid task {i} description/minutes for {day}")
            schedule[day] = dict(hours=hours, subject=subject, detail=detail, phase=phase,
                                 reserve=reserve, minutes=minutes, tasks=lines[1:])
    dates = sorted(schedule)
    if not dates or dates != [dates[0] + dt.timedelta(days=i) for i in range(len(dates))]:
        raise ValueError("schedule.csv: dates missing or not consecutive")
    # The final 14 days are protected and must remain the last 14 rows.
    if len(dates) <= 14 or any(schedule[d]["phase"] != ("최종복습" if d >= dates[-14] else "정규") for d in dates):
        raise ValueError("schedule.csv: must end with exactly 14 protected review days")
    return dict(sorted(schedule.items()))


def load_state(path):
    state = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {"offset": 0, "days": {}}
    if (not isinstance(state, dict) or not isinstance(state.get("offset"), int)
            or state["offset"] < 0 or not isinstance(state.get("days"), dict)):
        raise ValueError("progress.json schema unsupported; original preserved")
    # Preserve old and unknown fields. Never reset existing study history.
    for key in ("records", "allocations", "catchup"):
        state.setdefault(key, {})
        if not isinstance(state[key], dict):
            raise ValueError("progress.json extension schema unsupported; original preserved")
    return state


def save_state(path, state):
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def telegram_api(token, method, **data):
    try:
        req = urllib.request.Request("https://api.telegram.org/bot" + token + "/" + method,
            data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.load(response)
        if not result.get("ok"):
            raise ValueError("API error")
        return result["result"]
    except Exception:
        raise RuntimeError(f"Telegram {method} failed; check connection/Secrets") from None


def day_key(day):
    return day.isoformat()


def record_for(schedule, state, day):
    key = day_key(day)
    record = state.get("records", {}).get(key)
    if record is not None:
        return record
    old = state["days"].get(key)
    if old in ("done", "missed"):
        return {"steps": [old] * 3, "actual": None, "solved": None, "target": None, "correct": None}
    return None


def remaining_base(schedule, state, day):
    """Unfinished workload in estimated planned minutes, not measured time."""
    row = schedule[day]
    record = record_for(schedule, state, day)
    if not record:
        return None  # no report is not automatically a missed day
    remaining = []
    for i, (status, planned) in enumerate(zip(record["steps"], row["minutes"])):
        if status == "done":
            remaining.append(0)
        elif status == "missed":
            remaining.append(planned)
        elif i == 1 and record.get("target") and record.get("solved") is not None:
            # Use question completion ratio only for step 2, never guess actual minutes.
            remaining.append((planned * (record["target"] - record["solved"]) + record["target"] - 1) // record["target"])
        else:
            remaining.append((planned + 1) // 2)
    return remaining


def credited_minutes(state, before=None):
    """Catch-up reports are cumulative per allocation date, counted once FIFO."""
    credited = {}
    for key, chunks in sorted(state.get("allocations", {}).items()):
        if before is not None and key >= day_key(before):
            continue
        left = state.get("catchup", {}).get(key, 0)
        for item in chunks:
            credit = min(max(left, 0), item["minutes"])
            pair = (item["origin"], item["step"])
            credited[pair] = credited.get(pair, 0) + credit
            left -= credit
    return credited


def pending_tasks(schedule, state, before, phase="정규"):
    credits = credited_minutes(state, before)
    pending = []
    for day, row in schedule.items():
        if day >= before or row["phase"] != phase:
            continue
        remaining = remaining_base(schedule, state, day)
        if remaining is None:
            continue
        for i, mins in enumerate(remaining):
            left = max(0, mins - credits.get((day_key(day), i), 0))
            if left:
                pending.append(dict(origin=day_key(day), step=i, minutes=left, subject=row["subject"]))
    return pending


def allocation_for(schedule, state, day):
    row = schedule[day]
    if row["phase"] != "정규":
        return []
    previous = state.get("allocations", {}).get(day_key(day))
    if previous is not None:
        return previous  # fixed when first sent, not silently changed later
    available = row["reserve"]
    result = []
    for item in pending_tasks(schedule, state, day):
        if item["subject"] != row["subject"] or available <= 0:
            continue
        mins = min(item["minutes"], available)
        result.append({"origin": item["origin"], "step": item["step"], "minutes": mins})
        available -= mins
    return result


def stats(schedule, state, prefix="", through=None, phase=None, since=None):
    credit = credited_minutes(state)
    totals = dict(planned=0, done=0, actual=0, actual_days=0, full=0, partial=0,
                  missed=0, unreported=0, correct=0, solved_with_score=0)
    for day, row in schedule.items():
        key = day_key(day)
        if (not key.startswith(prefix) or (through and day > through) or (since and day < since)
                or (phase and row["phase"] != phase)):
            continue
        totals["planned"] += sum(row["minutes"])
        record = record_for(schedule, state, day)
        if record is None:
            totals["unreported"] += 1
            continue
        remaining = remaining_base(schedule, state, day)
        leftover = sum(max(0, m - credit.get((key, i), 0)) for i, m in enumerate(remaining))
        totals["done"] += sum(row["minutes"]) - leftover
        totals["full" if leftover == 0 else ("missed" if leftover == sum(row["minutes"]) else "partial")] += 1
        if record.get("actual") is not None:
            totals["actual"] += record["actual"]
            totals["actual_days"] += 1
        if record.get("correct") is not None:
            totals["correct"] += record["correct"]
            totals["solved_with_score"] += record["solved"]
    return totals


def weak_topics(schedule, state, before):
    result = []
    for day, row in schedule.items():
        if day >= before:
            continue
        r = record_for(schedule, state, day)
        if r and r.get("correct") is not None and r["solved"] and r["correct"] / r["solved"] < .7:
            result.append((day, row["subject"], r["correct"], r["solved"]))
    return result[-5:]


def record_text(text, schedule, state, today, sent_day=None):
    """Structured Korean input. Return acknowledgment, no raw input stored."""
    tokens = text.strip().split()
    if not tokens:
        return None
    cmd = tokens[0].lstrip("/")
    if cmd in ("도움말", "help", "start"):
        return help_text()
    if cmd in ("현황", "status"):
        return status_text(schedule, state, today)
    if cmd not in ("기록", "record", "보충", "catchup"):
        return None
    try:
        sent = sent_day or today
        raw_date = tokens[1]
        day = sent if raw_date == "오늘" else (sent-dt.timedelta(days=1) if raw_date == "어제" else dt.date.fromisoformat(raw_date))
    except (IndexError, ValueError):
        return "⚠️ 학습일을 YYYY-MM-DD로 입력하세요.\n" + help_text()
    if day not in schedule or day > today:
        return "⚠️ 일정에 없는 날짜 또는 미래 날짜는 기록할 수 없습니다."
    key = day_key(day)
    if cmd in ("보충", "catchup"):
        try:
            if len(tokens) != 3:
                raise ValueError()
            mins = int(tokens[2].removesuffix("분"))
            limit = sum(i["minutes"] for i in state["allocations"].get(key, []))
            if not 0 <= mins <= limit or not limit:
                raise ValueError()
        except (ValueError, IndexError):
            return "⚠️ 해당 날짜에 배정된 보충과제 범위 내에서 누적 완료 분을 입력하세요."
        state["catchup"][key] = mins
        return f"✅ {key} 보충 완료 {mins}/{limit}분 기록 (누적값, 재입력 가능)"
    # Optional constrained, human-readable Korean syntax; ambiguous text is rejected.
    if len(tokens) > 2 and tokens[2] == "실제":
        natural = re.fullmatch(r"실제 (?:(\d+)시간(?: (\d+)분)?|(\d+)분),\s*이론 (완료|부분|미완료),\s*(?:계산|객관식|문제풀이) (완료|부분|미완료),\s*오답 (완료|부분|미완료)(?:,\s*(\d+)문제 중 (\d+)문제(?:,\s*정답 (\d+)개)?)?", " ".join(tokens[2:]))
        if not natural:
            return "⚠️ 상세 입력 형식을 확인하세요.\n" + help_text()
        h,m,only,one,two,three,target,solved,correct = natural.groups()
        tokens = [cmd, key, str(int(h or 0)*60 + int(m or only or 0)), "1"+one,"2"+two,"3"+three]
        if target is not None:
            tokens.append(f"{solved}/{target}")
        if correct is not None:
            tokens.append("정답"+correct)
    try:
        if len(tokens) not in (6, 7, 8):
            raise ValueError()
        actual = int(tokens[2].removesuffix("분"))
        if not 0 <= actual <= 1440:
            raise ValueError()
        steps = []
        for i in range(1, 4):
            match = re.fullmatch(r"([123])(완료|부분|미완료)", tokens[i+2])
            if not match or int(match[1]) != i:
                raise ValueError()
            steps.append(STATUS[match[2]])
        solved = target = correct = None
        if len(tokens) >= 7:
            match = re.fullmatch(r"(\d+)/(\d+)", tokens[6])
            if not match:
                raise ValueError()
            solved, target = map(int, match.groups())
            if not 0 <= solved <= target <= 1000 or not target:
                raise ValueError()
            if (steps[1] == "done" and solved != target or steps[1] == "missed" and solved != 0
                    or steps[1] == "partial" and not 0 < solved < target):
                raise ValueError()
        if len(tokens) == 8:
            match = re.fullmatch(r"정답(\d+)", tokens[7])
            if not match:
                raise ValueError()
            correct = int(match[1])
            if not 0 <= correct <= solved:
                raise ValueError()
    except (ValueError, IndexError):
        return "⚠️ 입력값을 확인하세요.\n" + help_text()
    state["records"][key] = {"steps": steps, "actual": actual, "solved": solved, "target": target, "correct": correct}
    state["days"][key] = "done" if all(s == "done" for s in steps) else ("missed" if all(s == "missed" for s in steps) else "partial")
    rem = sum(remaining_base(schedule, state, day))
    return (f"✅ {key} 상세 학습 기록 완료\n⏱ 실제 {actual}분 / 미완료 추정 {rem}분\n"
            + ("같은 과목의 정규학습 보충시간에 자동 배정됩니다." if schedule[day]["phase"] == "정규" else "최종 복습 기록은 별도 관리하며 자동 이월하지 않습니다."))


def help_text():
    return ("📝 학습결과 입력 방법\n"
            "기록 2027-01-18 140분 1완료 2부분 3미완료 4/6 정답3\n"
            "실제시간, 1·2·3단계 상태, 풀이/목표, 정답수 순서입니다. 문제 수·정답수 생략 가능.\n"
            "또는: 기록 오늘 실제 2시간 20분, 이론 완료, 계산 부분, 오답 미완료, 6문제 중 4문제, 정답 3개\n"
            "오늘/어제는 텔레그램 메시지 발송일(KST) 기준입니다. 정해진 문장 형식만 지원합니다.\n"
            "보충 2027-01-20 30분 (그날 배정된 보충과제 누적 완료 분)\n"
            "현황 (누적 진도 및 취약 과목)\n"
            "같은 날짜를 다시 기록하면 수정됩니다. 실제시간에는 보충시간도 포함하세요.")


def status_text(schedule, state, today):
    s = stats(schedule, state, through=today)
    rate = s["done"] / s["planned"] if s["planned"] else 0
    core = stats(schedule, state, through=today, phase="정규")
    pending = pending_tasks(schedule, state, today + dt.timedelta(days=1))
    unreported_dates = sum(record_for(schedule, state, d) is None for d in schedule if d < today)
    lines = [f"📊 {today}까지 학습 현황", f"진도율 {rate:.1%} (경과일 필수과제 기준)",
             f"완료 {s['full']}일 · 부분 {s['partial']}일 · 미완료 {s['missed']}일 · 미기록(오늘 제외) {unreported_dates}일",
             f"실제 누적 {s['actual']}분 ({s['actual_days']}일 입력)",
             f"정규 미완료 추정 {sum(x['minutes'] for x in pending)}분",
             f"정규 완료 {core['done']} / {core['planned']}분 (경과일 기준)"]
    if s["solved_with_score"]:
        lines.append(f"기록된 문제 정답률 {s['correct']/s['solved_with_score']:.1%}")
    weak = weak_topics(schedule, state, today+dt.timedelta(days=1))
    if weak:
        lines += ["⚠️ 최근 정답률 70% 미만 학습일"] + [f"{d:%m/%d} {sub}: {c}/{n}" for d, sub, c, n in weak]
    return "\n".join(lines)


def safe_send(api, chat, text):
    try:
        api("sendMessage", chat_id=chat, text=text)
    except RuntimeError:
        pass  # progress must not be lost because an acknowledgment failed


def collect(api, chat, state, path, schedule, today):
    while True:
        updates = api("getUpdates", offset=state["offset"], timeout=0, limit=100,
                      allowed_updates=["callback_query", "message"])
        if not updates:
            return
        for update in updates:
            uid = update.get("update_id")
            if not isinstance(uid, int) or uid < state["offset"]:
                continue
            state["offset"] = uid + 1
            q = update.get("callback_query")
            msg = update.get("message")
            answer = None
            if q and str(q.get("message", {}).get("chat", {}).get("id")) == chat:
                data = q.get("data", "").split(":")
                if len(data) == 3 and data[0] == "study":
                    try:
                        day = dt.date.fromisoformat(data[1])
                    except ValueError:
                        day = None
                    if day in schedule and day <= today:
                        key = day_key(day)
                        if data[2] in ("done", "missed"):
                            existing = state["records"].get(key, {})
                            # A coarse button cannot destroy an already-entered detailed report.
                            if existing.get("actual") is not None:
                                answer = "상세 기록이 이미 있습니다. 수정하려면 기록 명령을 다시 보내세요."
                            else:
                                state["days"][key] = data[2]
                                state["records"][key] = {"steps": [data[2]] * 3, "actual": None,
                                    "solved": None, "target": None, "correct": None}
                                answer = "✅ 학습 결과 기록 완료. 상세 기록은 기록 명령을 이용하세요."
                        elif data[2] == "detail":
                            answer = help_text()
                save_state(path, state)
                try:
                    api("answerCallbackQuery", callback_query_id=q["id"], text="처리했습니다")
                except RuntimeError:
                    pass
            elif msg and str(msg.get("chat", {}).get("id")) == chat and not msg.get("from", {}).get("is_bot"):
                sent_day = dt.datetime.fromtimestamp(msg["date"], KST).date() if isinstance(msg.get("date"), int) else today
                answer = record_text(msg.get("text", ""), schedule, state, today, sent_day)
                save_state(path, state)
            else:
                save_state(path, state)
            if answer:
                safe_send(api, chat, answer)
        if len(updates) < 100:
            return


def integrated_cost(row):
    """Recognize the integrated chapter display without altering the record schema."""
    return (row["subject"] == "원가관리회계"
            and row["tasks"][0].startswith("공영묵 원가관리(객관식) 통합학습 (")
            and row["tasks"][1].startswith("통합학습 문제 기록 (")
            and " ｜ " in row["tasks"][1])


def make_message(schedule, state, day, exam, test=False, allocation=None):
    row = schedule[day]
    allocation = allocation_for(schedule, state, day) if allocation is None else allocation
    s = stats(schedule, state)
    core = stats(schedule, state, phase="정규")
    rate = core["done"] / core["planned"] if core["planned"] else 0
    bar = "█" * min(10, int(rate*10)) + "░" * (10-min(10, int(rate*10)))
    sep = "━━━━━━━━━━━━━━━━━"
    lines = ["🧪 테스트 알림 (학습기록 미반영)", ""] if test else []
    lines += ["🎯 2027 세무사 합격 프로젝트", "",
              f"📅 {day.year}년 {day.month}월 {day.day}일 ({WEEKDAYS[day.weekday()]})",
              f"🔥 DAY {list(schedule).index(day)+1}/{len(schedule)} ｜ 시험 D-{(exam-day).days}",
              f"🛡 {'최종 복습 전용 · 신규 학습 금지' if row['phase']=='최종복습' else '정규학습 · 4월 9일 마감' if exam==dt.date(2027,4,24) else '정규학습 · 시험 2주 전 마감'}",
              sep, f"📚 오늘의 집중 과목 : {row['subject']}",
              f"⏰ 목표 {row['hours']}시간 ｜ 19:00 알림", sep, ""]
    labels = ("📘 STEP 1. 핵심이론", "🧮 STEP 2. 객관식·계산", "📝 STEP 3. 오답정리")
    if integrated_cost(row):
        # The first two weights remain internal for existing progress/feedback.
        # Study theory and problems together by chapter; do not split the displayed time.
        chapter = row["tasks"][0].split(": ", 1)[1]
        instruction = row["tasks"][1].split(" ｜ ", 1)[1]
        lines += [f"📘 챕터 통합학습 | {sum(row['minutes'][:2])}분",
                  "공영묵 원가관리(객관식)", chapter, instruction, "",
                  f"📝 오답정리 | {row['minutes'][2]}분",
                  row["tasks"][2].split(": ", 1)[1],
                  "기록은 기존 방식대로 이론·계산·오답의 완료 여부만 입력하세요.", ""]
    else:
        for label, task in zip(labels, row["tasks"]):
            lines += [label, task, ""]
    if row["reserve"]:
        lines.append(f"🛠 보충·취약점 점검 | {row['reserve']}분")
        if not allocation:
            lines.append("이월 과제 없음: 오늘 오답·취약개념 추가 복습")
        else:
            lines.append(f"보충 완료 입력: 보충 {day} {sum(item['minutes'] for item in allocation)}분 (실제 완료분에 맞게 수정)")
        for item in allocation:
            origin = dt.date.fromisoformat(item["origin"])
            source = schedule[origin]
            brief = source["tasks"][item["step"]]
            if integrated_cost(source) and item["step"] < 2:
                label = ("통합학습·이론 확인", "통합학습·문제 확인")[item["step"]]
                brief = brief.split(": ", 1)[1].split(" ｜ ", 1)[0]
            else:
                label = f"STEP {item['step']+1}"
            lines.append(f"• {origin:%m/%d} {label} · {item['minutes']}분: {brief[:120]}")
    pending = pending_tasks(schedule, state, day)
    if pending:
        total = sum(x["minutes"] for x in pending)
        lines += ["", f"⚠️ 정규 미완료 추정 {total}분 (오늘 이전 기록 기준)"]
        capacity = {sub: sum(r["reserve"] for d,r in schedule.items() if d >= day and r["subject"]==sub)
                    for sub in set(SUBJECTS)}
        excess = sum(max(0, sum(x["minutes"] for x in pending if x["subject"]==sub)-cap) for sub,cap in capacity.items())
        if excess:
            lines.append(f"🚨 마감 전 보충시간 부족 추정 {excess}분: 별도 조정 필요. 최종 복습기간은 자동 침범하지 않습니다.")
    unreported = sum(record_for(schedule, state, d) is None for d in schedule if d < day)
    if unreported:
        lines.append(f"📌 이전 학습일 미기록 {unreported}일: 기록 필요")
    lines += ["", sep, "📊 정규 필수과제 진행률", f"{bar} {rate:.1%}",
              f"완료 추정 {core['done']}/{core['planned']}분",
              f"⏱ 전체 실제 학습 {s['actual']}분 ({s['actual_days']}일 기록)"]
    if s["solved_with_score"]:
        lines.append(f"🎯 기록된 정답률 {s['correct']/s['solved_with_score']:.1%}")
    if day.weekday() == 6:
        ws = stats(schedule, state, since=day-dt.timedelta(days=6), through=day-dt.timedelta(days=1))
        lines += ["", "📈 이번 주 월~토 학습 성과",
                  f"완료 {ws['full']}일 · 부분 {ws['partial']}일 · 실제 {ws['actual']}분"]
        if ws["solved_with_score"]:
            lines.append(f"기록된 정답률 {ws['correct']/ws['solved_with_score']:.1%}")
        lines += ["", "📆 다음 주 계획"]
        for i in range(1, 8):
            future = day + dt.timedelta(days=i)
            if future in schedule:
                r = schedule[future]
                lines.append(f"▪️ {future:%m/%d} {r['subject']} {r['hours']}시간 · {r['phase']}")
        weak = weak_topics(schedule, state, day)
        if weak:
            lines += ["⚠️ 최근 취약 학습일"] + [f"{d:%m/%d} {sub}: {c}/{n}" for d,sub,c,n in weak]
    if day.day == 1:
        previous = (day - dt.timedelta(days=1)).strftime("%Y-%m")
        ps = stats(schedule, state, prefix=previous)
        if ps["planned"]:
            lines += ["", "🏆 지난달 학습 성과",
                      f"완료 {ps['full']}일 · 부분 {ps['partial']}일 · 실제 {ps['actual']}분"]
            if ps["solved_with_score"]:
                lines.append(f"기록된 정답률 {ps['correct']/ps['solved_with_score']:.1%}")
    lines += ["", sep, "💪 하루 한 과목, 오늘의 목표를 완수하세요!", "",
              "📝 상세 입력: 기록 날짜 실제분 1완료 2부분 3미완료 4/6 정답3"]
    message = "\n".join(lines)
    if len(message.encode("utf-16-le"))//2 > 4096:
        raise ValueError("Telegram message exceeds safe length")
    return message


def run(args, today=None, root=ROOT, api=None):
    schedule = load_schedule(root / "schedule.csv")
    first, last = min(schedule), max(schedule)
    exam = dt.date.fromisoformat((os.getenv("EXAM_DATE") or (last + dt.timedelta(days=1)).isoformat()).strip())
    if exam != last + dt.timedelta(days=1):
        raise ValueError("EXAM_DATE differs from CSV; regenerate schedule to keep final 14 days protected")
    if args.validate:
        print(f"CSV OK: {len(schedule)} days, {sum(r['hours'] for r in schedule.values())} hours; "
              f"core ends {exam-dt.timedelta(days=15)}, final review {exam-dt.timedelta(days=14)} to {last}")
        return
    today = today or dt.datetime.now(KST).date()
    if args.test:
        date_text = (args.test_date or "").strip()
        day = dt.date.fromisoformat(date_text) if date_text else (today if today in schedule else first)
        if day not in schedule:
            raise ValueError("test date outside schedule.csv")
    else:
        day = today
        if args.collect:
            if not first <= today <= last + dt.timedelta(days=1):
                print("Outside collection period; skipped.")
                return
        elif day not in schedule:
            print("No study scheduled today; skipped.")
            return
    path = root / "progress.json"
    state = load_state(path)
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    if api is None:
        token = os.getenv("TELEGRAM_BOT_TOKEN", "")
        if not token or not chat:
            raise RuntimeError("Missing Telegram Secrets")
        def api(method, **data):
            return telegram_api(token, method, **data)
    if not args.test:
        collect(api, chat, state, path, schedule, today)
    if args.collect:
        print("Study completion collection finished.")
        return
    allocation = allocation_for(schedule, state, day)
    message = make_message(schedule, state, day, exam, args.test, allocation)
    params = {"chat_id": chat, "text": message}
    if not args.test:
        # Do not freeze the schedule until the real reminder is about to send.
        state["allocations"][day_key(day)] = allocation
        save_state(path, state)
        params["reply_markup"] = {"inline_keyboard": [[
            {"text": "✅ 완료", "callback_data": f"study:{day}:done"},
            {"text": "❌ 미완료", "callback_data": f"study:{day}:missed"}],
            [{"text": "📝 부분 완료/상세 입력 안내", "callback_data": f"study:{day}:detail"}]]}
    api("sendMessage", **params)
    print("Telegram test delivery confirmed." if args.test else "Telegram delivery confirmed.")


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    for flag in ("validate", "test", "collect"):
        group.add_argument("--"+flag, action="store_true")
    parser.add_argument("--test-date")
    args = parser.parse_args()
    if args.test_date and not args.test:
        parser.error("--test-date requires --test")
    run(args)


if __name__ == "__main__":
    main()
