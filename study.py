"""Tax study v17: CSV plan, detailed progress and bounded catch-up. Stdlib only."""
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
HOURS = (3, 3, 3, 3, 3, 4, 2)
REVIEW_SUBJECT = "전과목(상법 제외)"
REVIEW_SUBJECTS = ("세법학개론", "재무회계", "원가관리회계", "재정학")
MEMORY_SUBJECT = "재정학·상법"
ALL_REVIEW_SUBJECT = "전과목(상법 포함)"
ALL_SUBJECTS = REVIEW_SUBJECTS + ("상법",)
START_DATE = dt.date(2027,1,4)
MARCH_START = dt.date(2027,3,1)
INTENSIVE_START = dt.date(2027, 4, 10)
FINAL_START = dt.date(2027, 4, 22)
FINAL_END = dt.date(2027, 4, 23)


def planned_day(day):
    """Return (phase, label, hours, reserve, subject split) for the V17 calendar."""
    wd = day.weekday()
    if day < MARCH_START:
        return "정규", SUBJECTS[wd], HOURS[wd], 30, {}
    if day < INTENSIVE_START:
        if wd in (4,6):
            mins = 90 if wd == 4 else 60
            return "정규", MEMORY_SUBJECT, mins*2//60, 0, {"재정학":mins,"상법":mins}
        return "정규", SUBJECTS[wd], HOURS[wd], 30, {}
    if day < FINAL_START:
        if wd == 6:
            return "집중복습", MEMORY_SUBJECT, 2, 0, {"재정학":60,"상법":60}
        if wd == 4:
            return "집중복습", ALL_REVIEW_SUBJECT, 4, 0, dict(zip(ALL_SUBJECTS,(70,50,40,30,50)))
        return "집중복습", REVIEW_SUBJECT, 4, 0, dict(zip(REVIEW_SUBJECTS,(90,60,45,45)))
    if day == FINAL_START:
        return "최종복습", REVIEW_SUBJECT, 3, 0, dict(zip(REVIEW_SUBJECTS,(60,45,40,35)))
    return "최종복습", ALL_REVIEW_SUBJECT, 2, 0, dict(zip(ALL_SUBJECTS,(30,25,20,20,25)))


def review_parts(task, subjects):
    """Parse time-labelled blocks for the subjects scheduled on this date."""
    body = task.split(": ", 1)[1]
    result = {}
    for part in body.split(" ｜ "):
        m = re.fullmatch(r"(세법학개론|재무회계|원가관리회계|재정학|상법) ([1-9]\d*)분: (\S.*)", part)
        if not m or m[1] in result:
            raise ValueError("Invalid multi-subject block")
        result[m[1]] = (int(m[2]), m[3])
    if tuple(result) != tuple(subjects):
        raise ValueError("Multi-subject stage does not match scheduled subjects")
    return result


def row_subjects(row):
    return tuple(row["subject_minutes"]) if row.get("subject_minutes") else (row["subject"],)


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
            expected_phase, expected_subject, expected_hours, expected_reserve, expected_split = planned_day(day)
            if day in schedule or row["요일"] != WEEKDAYS[day.weekday()] or hours != expected_hours or subject != expected_subject:
                raise ValueError(f"schedule.csv: invalid date, weekday, hours or subject for {day}")
            invalid_phase = phase != expected_phase
            invalid_reserve = reserve != expected_reserve
            invalid_minutes = len(minutes) != 3 or min(minutes) <= 0 or sum(minutes) + reserve != hours * 60
            invalid_lines = len(lines) != 4
            if invalid_phase or invalid_reserve or invalid_minutes or invalid_lines:
                raise ValueError(f"schedule.csv: invalid task times or phase for {day}")
            # Textbook names and chapter mappings belong exclusively to the CSV.
            # Enforce a meaningful task label, the planned minutes, and task content.
            for i, (line, expected) in enumerate(zip(lines[1:], minutes), 1):
                match = re.fullmatch(r"\S.*?\s*\((\d+)분\)(?:\s*:\s*\S.*)?", line.strip())
                if not match or int(match[1]) != expected:
                    raise ValueError(f"schedule.csv: invalid task {i} description/minutes for {day}")
            subject_minutes = {}
            if expected_split:
                subject_minutes = dict.fromkeys(expected_split, 0)
                for task, expected in zip(lines[1:], minutes):
                    parts = review_parts(task, expected_split)
                    if sum(m for m, _ in parts.values()) != expected:
                        raise ValueError(f"schedule.csv: review stage time mismatch for {day}")
                    for sub, (mins, _) in parts.items():
                        subject_minutes[sub] += mins
                if subject_minutes != expected_split:
                    raise ValueError(f"schedule.csv: review subject time mismatch for {day}")
            schedule[day] = dict(hours=hours, subject=subject, detail=detail, phase=phase,
                                 reserve=reserve, minutes=minutes, tasks=lines[1:], subject_minutes=subject_minutes)
    dates = sorted(schedule)
    if not dates or dates != [dates[0] + dt.timedelta(days=i) for i in range(len(dates))]:
        raise ValueError("schedule.csv: dates missing or not consecutive")
    # The final 14 days are protected and must remain the last 14 rows.
    if len(dates) != 110 or dates[0] != START_DATE or dates[-14] != INTENSIVE_START or dates[-2] != FINAL_START or dates[-1] != FINAL_END:
        raise ValueError("schedule.csv: must end with 12 intensive review days and 2 final review days")
    return dict(sorted(schedule.items()))


def load_state(path):
    state = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {"offset": 0, "days": {}}
    if (not isinstance(state, dict) or not isinstance(state.get("offset"), int)
            or state["offset"] < 0 or not isinstance(state.get("days"), dict)):
        raise ValueError("progress.json schema unsupported; original preserved")
    # Preserve old and unknown fields. Never reset existing study history.
    for key in ("records", "allocations", "catchup", "wrong_notes"):
        state.setdefault(key, {})
        if not isinstance(state[key], dict):
            raise ValueError("progress.json extension schema unsupported; original preserved")
    state.setdefault("lecture_log", {})
    state.setdefault("lecture_total", 120)
    total = state["lecture_total"]
    if (type(total) is not int or not 1 <= total <= 999
            or not isinstance(state["lecture_log"], dict)):
        raise ValueError("progress.json lecture schema unsupported; original preserved")
    for key, numbers in state["lecture_log"].items():
        dt.date.fromisoformat(key)
        if (not isinstance(numbers, list)
                or any(type(n) is not int or not 1 <= n <= total for n in numbers)):
            raise ValueError("progress.json lecture record invalid; original preserved")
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
            # Lecture numbers are rescheduled separately, not as minute-based backlog.
            if (i == 0 and lecture_day(row)
                    and len(lecture_completed(state, day-dt.timedelta(days=1))) < state.get("lecture_total", 120)):
                continue
            left = max(0, mins - credits.get((day_key(day), i), 0))
            if left:
                pending.append(dict(origin=day_key(day), step=i, minutes=left, subject=row["subject"]))
    return pending


def allocation_for(schedule, state, day):
    row = schedule[day]
    if row["phase"] != "정규" or not row["reserve"]:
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


# V12: structured error notebook, kept in the existing progress.json.
BOOKS = {
    "객관식세법1": "세법학개론", "세법엔딩": "세법학개론", "기타 세법 자료": "세법학개론",
    "김재호 기출BEST": "재무회계", "공영묵 원가관리": "원가관리회계",
    "정병열 재정학연습": "재정학", "하영태 상법": "상법",
}
BOOK_ALIASES = {
    "2027 객관식세법1": "객관식세법1", "원재훈 세법엔딩": "세법엔딩",
    "공영묵 원가관리(객관식)": "공영묵 원가관리", "김재호 기출베스트": "김재호 기출BEST", "상법": "하영태 상법",
}
REASONS = ("개념 이해 부족", "공식 및 조문 암기 부족", "계산 실수", "문제 해석 오류", "시간 부족", "별도 분류 안 함")
WRONG_HELP = (
    "오답 오늘 | 김재호 기출BEST | CH 02 | 3,7,9 | 계산 실수\n"
    "오답재풀이 오늘 | 김재호 기출BEST | CH 02 | 3,7 | 정답\n"
    "재풀이 결과: 정답 또는 오답. 같은 날짜는 한 번만 계산됩니다.\n"
    "오답현황 [과목] [페이지] / 취약문제 [과목] [페이지] / 오답복습 [과목] [페이지]\n"
    "세법 객관식세법1은 세목과 챕터를 모두 입력하세요 (예: 부가가치세법 CH 02)."
)


def normalize_chapter(chapter):
    chapter = " ".join(chapter.split()).upper()
    if not re.fullmatch(r"[가-힣A-Z0-9 .()\-]{1,40}", chapter):
        raise ValueError()
    chapter = re.sub(r"\bCH\s*0*(\d+)\b", lambda m: f"CH {int(m[1]):02d}", chapter)
    return chapter


def note_summary(note, through=None):
    cutoff = day_key(through) if through else "9999-12-31"
    events = [(d,e) for d,e in sorted(note["events"].items()) if d <= cutoff]
    wrongs = 0
    streak = 0
    last_wrong = ""
    for date, event in events:
        if event.get("wrong") or event.get("result") == "오답":
            wrongs += 1
            last_wrong = date
            streak = 0
        # A correct retry on the same day can count as the first of two distinct days.
        if event.get("result") == "정답":
            streak += 1
    return wrongs, streak, last_wrong


def notes_sorted(state, through, subject=None, active_only=False, weak_only=False):
    result = []
    for note in state.get("wrong_notes", {}).values():
        if subject and note["subject"] != subject:
            continue
        count, streak, last_wrong = note_summary(note, through)
        if not count or (active_only and streak >= 2) or (weak_only and count < 2):
            continue
        result.append((note, count, streak, last_wrong))
    return sorted(result, key=lambda x: (x[2] >= 2, -x[1], x[3], x[0]["book"], x[0]["chapter"], x[0]["problem"]))


def note_line(item):
    note, count, streak, _ = item
    label = "극복 완료" if streak >= 2 else ("집중 관리" if count >= 3 else "취약" if count == 2 else "복습 대기")
    reason = note["events"].get(item[3],{}).get("reason")
    return f"• {note['book']} {note['chapter']} {note['problem']}번 | 오답 {count}일 · 연속정답 {min(streak,2)}/2 · {label}" + (f" · {reason}" if reason and reason != REASONS[-1] else "")


def wrong_query(cmd, tokens, schedule, state, today):
    subject = None
    allowed_subjects = None
    page = 1
    args = tokens[1:]
    if args and args[0] in set(ALL_SUBJECTS) | {"세법"}:
        subject = "세법학개론" if args[0] == "세법" else args[0]
        args = args[1:]
    elif cmd == "오답복습" and today in schedule:
        allowed_subjects = row_subjects(schedule[today])
        subject = allowed_subjects[0] if len(allowed_subjects) == 1 else None
    if args:
        if len(args) != 1 or not re.fullmatch(r"[1-9]\d{0,5}", args[0]):
            return "⚠️ 과목명 또는 페이지 번호를 확인하세요.\n" + WRONG_HELP
        page = int(args[0])
    items = notes_sorted(state,today,subject,active_only=cmd!="오답현황",weak_only=cmd=="취약문제")
    if allowed_subjects is not None:
        items = [item for item in items if item[0]["subject"] in allowed_subjects]
    total = len(items)
    pages = max(1,(total+9)//10)
    if page > pages:
        return f"⚠️ 총 {pages}페이지입니다."
    title = f"📕 {cmd} | {subject or ('오늘 과목' if allowed_subjects is not None and len(allowed_subjects) < len(ALL_SUBJECTS) else '전체 과목')} | {page}/{pages}p"
    if not items:
        return title + "\n등록된 해당 문제가 없습니다."
    return "\n".join([title, f"총 {total}문제"] + [note_line(x) for x in items[(page-1)*10:page*10]])


def wrong_command(text, cmd, schedule, state, today, sent_day):
    if cmd in ("오답현황", "취약문제"):
        return wrong_query(cmd,text.strip().split(),schedule,state,today)
    if "|" not in text and cmd == "오답복습":
        return wrong_query(cmd,text.strip().split(),schedule,state,today)
    # Accept the earlier human-readable example as well as the unambiguous pipe syntax.
    if "|" not in text and cmd == "오답":
        match = re.fullmatch(r"오답\s+(\S+)\s+(.+?)\s+(CH\s*\d+)\s+문제\s+([\d, ]+)(?:\s*/\s*(.+))?",text.strip(),re.I)
        if match:
            date,book,ch,nums,reason = match.groups()
            text = " | ".join(["오답 "+date,book,ch,nums,reason or REASONS[-1]])
    parts = [p.strip() for p in text.split("|")]
    try:
        if len(parts) not in (4,5):
            raise ValueError()
        first = parts[0].split()
        if len(first) != 2:
            raise ValueError()
        raw = first[1]
        sent = sent_day or today
        day = sent if raw=="오늘" else sent-dt.timedelta(days=1) if raw=="어제" else dt.date.fromisoformat(raw)
        if day not in schedule or day > today:
            return "⚠️ 일정에 없는 날짜 또는 미래 날짜는 기록할 수 없습니다."
        book = BOOK_ALIASES.get(parts[1],parts[1])
        if book not in BOOKS or BOOKS[book] not in row_subjects(schedule[day]):
            return "⚠️ 해당 학습일의 과목과 교재가 일치하지 않습니다.\n" + WRONG_HELP
        chapter = normalize_chapter(parts[2])
        if book=="객관식세법1" and not re.fullmatch(r"(부가가치세법|법인세법|소득세법) CH \d{2}",chapter):
            return "⚠️ 객관식세법1은 세목과 챕터를 모두 입력하세요. 예: 법인세법 CH 03"
        numbers = [s.strip() for s in parts[3].split(",")]
        if not 1 <= len(numbers) <= 30 or any(not re.fullmatch(r"[0-9]{1,4}",s) or not 1<=int(s)<=9999 for s in numbers):
            raise ValueError()
        numbers = sorted(set(map(int,numbers)))
        value = parts[4] if len(parts)==5 else REASONS[-1]
        if cmd=="오답" and value not in REASONS:
            raise ValueError()
        if cmd in ("오답재풀이","오답복습") and value not in ("정답","오답"):
            raise ValueError()
        if cmd=="오답극복":
            if len(parts)!=4:
                raise ValueError()
            value="정답"
        if cmd=="오답취소" and len(parts)!=4:
            raise ValueError()
    except (ValueError,IndexError,OverflowError):
        return "⚠️ 오답 입력 형식을 확인하세요.\n"+WRONG_HELP
    keys = [json.dumps([book,chapter,n],ensure_ascii=False,separators=(",",":")) for n in numbers]
    notebook = state.get("wrong_notes",{})
    when = day_key(day)
    if cmd != "오답":
        if any(k not in notebook or not note_summary(notebook[k],day)[0] for k in keys):
            return "⚠️ 해당 날짜까지 등록된 오답이 아닌 문제가 포함됩니다. 먼저 오답을 등록하세요."
    if cmd=="오답취소":
        if any(when not in notebook[k]["events"] for k in keys):
            return "⚠️ 취소할 해당 날짜 기록이 없습니다."
        for k in keys:
            del notebook[k]["events"][when]
            if not notebook[k]["events"]:
                del notebook[k]
        return f"✅ {day} 오답/재풀이 기록 {len(keys)}개 취소 (다른 날짜 기록 보존)"
    notebook = state.setdefault("wrong_notes",{})
    count_done = 0
    for k,n in zip(keys,numbers):
        note = notebook.setdefault(k,dict(book=book,subject=BOOKS[book],chapter=chapter,problem=n,events={}))
        event = note["events"].setdefault(when,{})
        if cmd=="오답":
            event["wrong"] = True
            event["reason"] = value
        else:
            event["result"] = value
            if value == "오답":
                event["wrong"] = True
        count_done += note_summary(note,today)[1]>=2
    suffix = "" if cmd=="오답" else f" · 극복 완료 {count_done}문제"
    return f"✅ {day} {book} {chapter} {len(keys)}문제 {'오답' if cmd=='오답' else '재풀이'} 기록{suffix}\n같은 날짜의 중복 입력은 중복 합산하지 않습니다."


def wrong_review_lines(row,state,day,allocation):
    if row.get("subject_minutes"):
        lines = ["", "📕 오늘 과목 누적 오답 우선순위 (기존 학습시간 내에서만)"]
        any_items = False
        for sub in row_subjects(row):
            items = notes_sorted(state, day-dt.timedelta(days=1), sub, active_only=True)
            if items:
                any_items = True
                limit = 2 if row["phase"] == "집중복습" else 1
                lines.append(f"{sub} · 미극복 {len(items)}문제")
                lines.extend(note_line(item) for item in items[:limit])
        if not any_items:
            return []
        lines.append("추가 확인: 오답복습 [과목] / 재풀이 후 오답재풀이 명령")
        return lines
    if lecture_day(row) and len(lecture_completed(state, day-dt.timedelta(days=1))) < state.get("lecture_total", 120):
        return []  # During the lecture phase, register mistakes; full review starts in March.
    items = notes_sorted(state,day-dt.timedelta(days=1),row["subject"],active_only=True)
    if not items:
        return []
    # The existing catch-up allocation stays intact. Use only existing review time
    # plus any unallocated reserve. No extra scheduled minutes or progress credit.
    free = max(0,row["reserve"]-sum(a["minutes"] for a in allocation))
    budget = row["minutes"][2]+free
    limit = min(6,max(1,budget//5))
    lines = ["",f"📕 오늘의 누적 오답 복습 | 미극복 {len(items)}문제",
             f"기존 오답정리 {row['minutes'][2]}분" + (f" + 남은 보충 {free}분" if free else "") + " 안에서 선별 (추가 학습시간 없음)"]
    lines += [note_line(item) for item in items[:limit]]
    if len(items)>limit:
        lines.append(f"나머지 {len(items)-limit}문제: 오답복습 명령으로 조회")
    lines.append("재풀이 후 오답재풀이 명령으로 정답/오답을 기록하세요.")
    return lines


LECTURE_HELP = (
    "🎬 강의 오늘 | 1~5 (실제로 완강한 회차, 쉼표·범위 가능)\n"
    "강의 어제 | 6,8~9 / 강의 오늘 | 0 (미수강 또는 해당 날짜 기록을 0으로 수정)\n"
    "강의현황 / 강의총수 125 (실제 전체 회차로 수정)\n"
    "같은 날짜는 전체 회차를 다시 입력하면 교체됩니다. 강의 기록과 학습시간 기록은 별도입니다."
)


def lecture_completed(state, through):
    return {n for key, numbers in state.get("lecture_log", {}).items()
            if key <= day_key(through) for n in numbers}


def lecture_slots(schedule):
    slots = {}
    for day, row in schedule.items():
        if lecture_day(row):
            m = re.search(r"제 (\d+)~(\d+)강", row["tasks"][0])
            if m:
                slots[day] = int(m[2]) - int(m[1]) + 1
    return slots


def lecture_projection(schedule, state, start, through):
    """Plan only remaining unique episodes, in chronological slots, without editing CSV."""
    slots = lecture_slots(schedule)
    total = state.get("lecture_total", 120)
    done = lecture_completed(state, through)
    original = sum(n for d, n in slots.items() if d < start)
    plan = {}
    for day, base in slots.items():
        if day < start:
            continue
        remaining = [n for n in range(1, total + 1) if n not in done]
        # Catch up by at most one extra episode per lecture day, or lighten the next
        # assignment when ahead. No changes to time budgets or non-tax days.
        gap = original - len(done)
        count = min(len(remaining), max(1, min(base + 1, base + gap)))
        # If the actual course is longer, use one additional episode per remaining
        # slot where needed, without assuming the original total can fit.
        future_base = sum(v for d, v in slots.items() if d >= day)
        if len(remaining) > future_base:
            count = min(len(remaining), base + 1)
        plan[day] = remaining[:count]
        done.update(plan[day])
        original += base
    return plan, total - len(done)


def episode_text(numbers):
    if not numbers:
        return "없음"
    blocks = []
    a = b = numbers[0]
    for n in numbers[1:]:
        if n == b + 1:
            b = n
        else:
            blocks.append(str(a) if a == b else f"{a}~{b}")
            a = b = n
    blocks.append(str(a) if a == b else f"{a}~{b}")
    return ", ".join(blocks) + "강"


def lecture_status(schedule, state, today, next_day=None):
    total = state.get("lecture_total", 120)
    done = lecture_completed(state, today)
    slots = lecture_slots(schedule)
    baseline = min(total, sum(n for d,n in slots.items() if d <= today))
    delta = len(done) - baseline
    start = next_day or today + dt.timedelta(days=1)
    plan, short = lecture_projection(schedule, state, start, today)
    lines = [f"🎬 누적 수강 {len(done)}/{total}강 ({len(done)/total:.1%})",
             f"📈 기존 계획 대비 {delta:+d}강 (경과일 기준)"]
    unreported = sum(d <= today and day_key(d) not in state.get("lecture_log", {}) for d in slots)
    if unreported:
        lines.append(f"📌 강의 미기록 {unreported}일: 완료 회차를 입력하세요.")
    if len(done) == total:
        lines.append("🏆 완강 기록 완료! 남은 세법 강의일은 복습·오답풀이로 전환합니다.")
    elif plan:
        d, numbers = next(iter(plan.items()))
        lines.append(f"📅 다음 세법 강의일 {d:%m/%d}: {episode_text(numbers)} ({len(numbers)}강)")
        if short:
            lines.append(f"🚨 2월 말까지 {short}강 부족 예상: 별도 조정 필요 (3월 일정 자동 침범 금지)")
        else:
            finish = max(d for d, ns in plan.items() if ns)
            lines.append(f"🎯 예상 완강 {finish:%m/%d} (회차 기준, 실제 강의 길이·공개일 미반영)")
    else:
        lines.append(f"🚨 2월 말까지 완강 미확인: {total-len(done)}강 남음. 복습 일정은 유지합니다.")
    return "\n".join(lines)


def lecture_command(text, cmd, schedule, state, today, sent_day):
    tokens = text.strip().split()
    if cmd == "강의현황" and len(tokens) == 1:
        return lecture_status(schedule, state, today)
    if cmd == "강의총수":
        try:
            if len(tokens) != 2 or not re.fullmatch(r"[0-9]{1,3}", tokens[1]):
                raise ValueError()
            total = int(tokens[1])
            recorded = max((n for ns in state.get("lecture_log", {}).values() for n in ns), default=0)
            if not max(1, recorded) <= total <= 999:
                raise ValueError()
        except ValueError:
            return "⚠️ 전체 강의 수는 1~999이며 기록된 최대 회차보다 작을 수 없습니다."
        state["lecture_total"] = total
        return f"✅ 전체 강의 수 {total}강으로 수정\n" + lecture_status(schedule, state, today)
    if cmd != "강의":
        return "⚠️ " + LECTURE_HELP
    try:
        head, raw = (p.strip() for p in text.split("|"))
        _, date = head.split()
        sent = sent_day or today
        day = sent if date == "오늘" else sent - dt.timedelta(days=1) if date == "어제" else dt.date.fromisoformat(date)
        if day not in schedule or day > today or schedule[day]["subject"] != "세법학개론":
            raise ValueError()
        total = state.get("lecture_total", 120)
        numbers = set()
        if raw != "0":
            for item in raw.split(","):
                m = re.fullmatch(r"([0-9]{1,3})(?:\s*[~–-]\s*([0-9]{1,3}))?", item.strip())
                if not m:
                    raise ValueError()
                a, b = int(m[1]), int(m[2] or m[1])
                if not 1 <= a <= b <= total:
                    raise ValueError()
                numbers.update(range(a, b + 1))
    except (ValueError, IndexError, OverflowError):
        return "⚠️ 세법 학습일·실제 완강 회차를 확인하세요.\n" + LECTURE_HELP
    state.setdefault("lecture_log", {})[day_key(day)] = sorted(numbers)
    return f"✅ {day} 강의 {len(numbers)}강 기록 (날짜별 교체, 중복 회차 제외)\n" + lecture_status(schedule, state, today, max(today, day + dt.timedelta(days=1)))


def record_text(text, schedule, state, today, sent_day=None):
    """Structured Korean input. Return acknowledgment, no raw input stored."""
    tokens = text.strip().split()
    if not tokens:
        return None
    cmd = tokens[0].lstrip("/")
    if cmd in ("강의", "강의현황", "강의총수"):
        return lecture_command(text, cmd, schedule, state, today, sent_day)
    if cmd in ("도움말", "help", "start"):
        return help_text()
    if cmd in ("현황", "status"):
        return status_text(schedule, state, today)
    if cmd in ("오답", "오답재풀이", "오답현황", "오답복습", "취약문제", "오답극복", "오답취소"):
        return wrong_command(text,cmd,schedule,state,today,sent_day)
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
        if schedule[day]["phase"] != "정규" or not schedule[day]["reserve"]:
            return "⚠️ 다과목일과 집중·최종 복습기간에는 보충과제를 배정하지 않습니다."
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
    lecture_hint = "\n🎬 강의 회차는 별도 강의 명령으로 입력하세요. 강의 미완료는 회차 계획으로만 이월됩니다." if lecture_day(schedule[day]) else ""
    return (f"✅ {key} 상세 학습 기록 완료\n⏱ 실제 {actual}분 / 미완료 추정 {rem}분\n"
            + ("같은 과목의 정규학습 보충시간에 자동 배정됩니다." if schedule[day]["phase"] == "정규" and schedule[day]["reserve"] else "다과목·집중·최종 복습 기록은 별도 관리하며 자동 이월하지 않습니다.") + lecture_hint)


def record_batch(text, schedule, state, today, sent_day=None):
    """V15: Process newline-separated Telegram commands, in original order.

    Each valid line is independently applied by the existing V14 parser.
    Invalid lines are reported without undoing successful commands.
    """
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    answers = []
    for index, line in enumerate(lines, start=1):
        answer = record_text(line, schedule, state, today, sent_day)
        if answer:
            answers.append(answer)
        elif len(lines) > 1:
            answers.append(f"⚠️ {index}번째 줄: 인식할 수 없는 명령어입니다.")
    return answers


def help_text():
    return ("📝 학습결과 입력 방법\n"
            "기록 2027-01-18 140분 1완료 2부분 3미완료 4/6 정답3\n"
            "실제시간, 1·2·3단계 상태, 풀이/목표, 정답수 순서입니다. 문제 수·정답수 생략 가능.\n"
            "또는: 기록 오늘 실제 2시간 20분, 이론 완료, 계산 부분, 오답 미완료, 6문제 중 4문제, 정답 3개\n"
            "오늘/어제는 텔레그램 메시지 발송일(KST) 기준입니다. 정해진 문장 형식만 지원합니다.\n"
            "보충 2027-01-20 30분 (그날 배정된 보충과제 누적 완료 분)\n"
            "현황 (누적 진도 및 취약 과목)\n"
            "같은 날짜를 다시 기록하면 수정됩니다. 실제시간에는 보충시간도 포함하세요.\n"
            "다과목일: 1=전체 핵심 리콜, 2=전체 객관식·오답 확인, 3=전체 취약점 압축 복습. 실제시간은 당일 과목 합계로 하루 한 번 기록. 오답은 교재별로 입력. 상법 교재명은 하영태 상법.\n"
            "V15 일괄 입력: 기록·강의·오답·보충 명령을 한 줄씩 작성하고 한 메시지로 전송할 수 있습니다. 각 줄은 독립 처리됩니다.\n\n"
            + WRONG_HELP + "\n\n" + LECTURE_HELP)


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
    for phase in ("집중복습", "최종복습"):
        review = stats(schedule, state, through=today, phase=phase)
        if review["planned"]:
            lines.append(f"{phase} 완료 추정 {review['done']}/{review['planned']}분 · 실제 {review['actual']}분")
    if s["solved_with_score"]:
        lines.append(f"기록된 문제 정답률 {s['correct']/s['solved_with_score']:.1%}")
    notes = notes_sorted(state,today)
    if notes:
        lines.append(f"📕 누적 오답 {len(notes)}문제 · 미극복 {sum(x[2]<2 for x in notes)}문제 · 오답현황")
    weak = weak_topics(schedule, state, today+dt.timedelta(days=1))
    if weak:
        lines += ["⚠️ 최근 정답률 70% 미만 학습일"] + [f"{d:%m/%d} {sub}: {c}/{n}" for d, sub, c, n in weak]
    return "\n".join(lines) + "\n\n" + lecture_status(schedule, state, today)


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
                answers = record_batch(msg.get("text") or "", schedule, state, today, sent_day)
                save_state(path, state)
                for reply in answers:
                    safe_send(api, chat, reply)
                continue
            else:
                save_state(path, state)
            if answer:
                safe_send(api, chat, answer)
        if len(updates) < 100:
            return


def lecture_day(row):
    return (row["subject"]=="세법학개론"
            and row["tasks"][0].startswith("원재훈 객관식 강의 ("))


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
    phase_title = {"정규":"정규학습 · 4월 9일 마감", "집중복습":"전과목 집중복습 · 신규 학습 금지", "최종복습":"최종 복습 전용 · 신규 학습 금지"}[row["phase"]]
    if row["subject"] == MEMORY_SUBJECT:
        phase_title = "재정학·상법 집중 복습 · 신규 학습 금지" if row["phase"] != "정규" else "재정학·상법 정규학습"
        if day.weekday()==6:
            phase_title += " · 일요일 가볍게"
    lines += ["🎯 2027 세무사 합격 프로젝트", "",
              f"📅 {day.year}년 {day.month}월 {day.day}일 ({WEEKDAYS[day.weekday()]})",
              f"🔥 DAY {list(schedule).index(day)+1}/{len(schedule)} ｜ 시험 D-{(exam-day).days}",
              f"🛡 {phase_title}",
              sep, f"📚 오늘의 집중 과목 : {row['subject']}",
              f"⏰ 목표 {row['hours']}시간 ｜ 18:00 알림", sep, ""]
    labels = ("📘 STEP 1. 핵심이론", "🧮 STEP 2. 객관식·계산", "📝 STEP 3. 오답정리")
    if row.get("subject_minutes"):
        stage_labels = ("핵심 리콜", "객관식·오답 확인" if row["phase"] == "정규" else "기존 오답 재풀이" if row["phase"] == "집중복습" else "표시 오답 확인", "압축 복습")
        blocks = [review_parts(task, row_subjects(row)) for task in row["tasks"]]
        icons = dict(zip(ALL_SUBJECTS, ("🟥", "🟦", "🟩", "🟪", "🟨")))
        for sub in row_subjects(row):
            icon = icons[sub]
            lines.append(f"{icon} {sub} | {row['subject_minutes'][sub]}분")
            if sub == "원가관리회계":
                m1, detail = blocks[0][sub]
                m2, _ = blocks[1][sub]
                m3, detail3 = blocks[2][sub]
                lines.append(f"• 챕터 통합 복습 {m1+m2}분: {detail} · 해당 챕터 기존 오답 {'재풀이' if row['phase']=='집중복습' else '확인'}")
                lines.append(f"• 압축 복습 {m3}분: {detail3}")
            else:
                for i, block in enumerate(blocks):
                    mins, detail = block[sub]
                    lines.append(f"• {stage_labels[i]} {mins}분: {detail}")
            lines.append("")
        if row["phase"] != "정규":
            lines += ["기존 문제·표시·오답만 확인. 신규 강의·신규 문제 금지."]
        else:
            lines += ["재정학은 그래프·공식, 상법은 조문·판례와 빈출 지문 위주."]
        lines += ["다과목일에는 보충과제 자동 이월 없음.",
                  "STEP 1=오늘 과목 전체 핵심 리콜, STEP 2=오늘 과목 전체 객관식·오답 확인, STEP 3=오늘 과목 전체 압축 복습.",
                  "실제시간은 당일 과목 합계로 한 번 기록하고 오답은 교재별로 기록하세요.",""]
    elif lecture_day(row):
        before = day - dt.timedelta(days=1)
        total = state.get("lecture_total", 120)
        plan, short = lecture_projection(schedule, state, day, before)
        numbers = plan.get(day, [])
        if numbers:
            lines += [f"🎬 STEP 1. 강의 수강 | {row['minutes'][0]}분",
                      f"원재훈 객관식 강의: {episode_text(numbers)} ({len(numbers)}강)", "",
                      "🧮 STEP 2. 강의 예제 확인",row["tasks"][1],"",
                      "📝 STEP 3. 오답 번호 기록",row["tasks"][2],"",
                      "추가 회차는 배정 시간 안에서 가능한 만큼만 수강하세요.",
                      "학습결과 기록과 별도로 실제 완강 회차를 입력하세요.",
                      f"예: 강의 {day} | {episode_text(numbers).removesuffix('강')}",
                      "누적 오답 집중 재풀이는 3월부터 (조기 완강 시 앞당김).",""]
        else:
            lines += ["🏆 완강 기록 확인 · 오늘은 세법 복습 전용",
                      f"📘 STEP 1. 세법엔딩·강의 핵심 복습 | {row['minutes'][0]}분",
                      f"🧮 STEP 2. 객관식세법1 오답 재풀이 | {row['minutes'][1]}분",
                      f"📝 STEP 3. 오답정리 | {row['minutes'][2]}분",""]
        lines += [lecture_status(schedule, state, before, next_day=day),""]
    elif integrated_cost(row):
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
    review_lines = wrong_review_lines(row,state,day,allocation)
    review_index = len(lines)
    pending = pending_tasks(schedule, state, day)
    if pending:
        total = sum(x["minutes"] for x in pending)
        lines += ["", f"⚠️ 정규 미완료 추정 {total}분 (오늘 이전 기록 기준)"]
        capacity = {sub: sum(r["reserve"] for d,r in schedule.items() if d >= day and r["subject"]==sub)
                    for sub in {x["subject"] for x in pending}}
        excess = sum(max(0, sum(x["minutes"] for x in pending if x["subject"]==sub)-cap) for sub,cap in capacity.items())
        if excess:
            lines.append(f"🚨 마감 전 보충시간 부족 추정 {excess}분: 별도 조정 필요. 최종 복습기간은 자동 침범하지 않습니다.")
    unreported = sum(record_for(schedule, state, d) is None for d in schedule if d < day)
    if unreported:
        lines.append(f"📌 이전 학습일 미기록 {unreported}일: 기록 필요")
    if row["phase"] != "정규":
        review = stats(schedule, state, through=day, phase=row["phase"])
        lines += ["", f"📊 {row['phase']} 진행률 (경과일 필수과제 기준)",
                  f"완료 추정 {review['done']}/{review['planned']}분 · 실제 {review['actual']}분"]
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
    lines += ["", sep, "💪 오늘 배정된 과목의 핵심을 빠짐없이 점검하세요!" if row.get("subject_minutes") else "💪 하루 한 과목, 오늘의 목표를 완수하세요!", "",
              "📝 상세 입력: 기록 날짜 실제분 1완료 2부분 3미완료 4/6 정답3"]
    message = "\n".join(lines)
    if review_lines:
        candidate = "\n".join(lines[:review_index] + review_lines + lines[review_index:])
        if len(candidate.encode("utf-16-le"))//2 <= 4096:
            message = candidate
        else:
            candidate = "\n".join(lines[:review_index] + ["📕 누적 오답 복습: 오답복습 명령으로 조회"] + lines[review_index:])
            if len(candidate.encode("utf-16-le"))//2 <= 4096:
                message = candidate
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
        slots = lecture_slots(schedule)
        expected = 1
        for d, count in slots.items():
            if not re.search(rf"제 0*{expected}~0*{expected+count-1}강", schedule[d]["tasks"][0]):
                raise ValueError("Lecture baseline sequence invalid")
            expected += count
        if len(slots) != 32 or expected != 121 or max(slots) != dt.date(2027,2,27):
            raise ValueError("Lecture baseline must be 120 episodes across 32 slots to Feb 27")
        print(f"CSV OK: {len(schedule)} days, {sum(r['hours'] for r in schedule.values())} hours; "
              f"core ends {exam-dt.timedelta(days=15)}, intensive review {INTENSIVE_START} to {FINAL_START-dt.timedelta(days=1)}, final review {FINAL_START} to {last}")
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
