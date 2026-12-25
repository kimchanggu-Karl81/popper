"""CSV-driven tax study reminder. Standard library only."""
import argparse
import csv
import datetime as dt
import json
import os
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parent
KST = dt.timezone(dt.timedelta(hours=9))
HEADERS = ["날짜", "요일", "시간", "집중 학습 과목 및 진도"]
WEEKDAYS = "월화수목금토일"
SUBJECTS = ("세법학개론", "재무회계", "세법학개론", "원가관리회계",
            "세법학개론", "세법학개론", "재정학")
HOURS = (3, 3, 3, 3, 3, 4, 3)


def load_schedule(path=ROOT / "schedule.csv"):
    schedule = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if reader.fieldnames != HEADERS:
            raise ValueError("schedule.csv: invalid header; expected four v6 columns")
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"schedule.csv: invalid column count at line {reader.line_num}")
            day = dt.date.fromisoformat(row["날짜"])
            hours = int(row["시간"])
            detail = row[HEADERS[3]]
            subject = detail.splitlines()[0].split(" | ")[0].split(":")[0] if detail.strip() else ""
            if day in schedule:
                raise ValueError(f"schedule.csv: duplicate date {day}")
            if (row["요일"] != WEEKDAYS[day.weekday()] or hours != HOURS[day.weekday()]
                    or subject != SUBJECTS[day.weekday()]):
                raise ValueError(f"schedule.csv: invalid weekday, hours or subject for {day}")
            if subject == "세법학개론" and not all(x in detail for x in ("세법엔딩", "김영서 기출테마")):
                raise ValueError(f"schedule.csv: missing linked tax study for {day}")
            schedule[day] = {"hours": hours, "subject": subject, "detail": detail}
    if not schedule:
        raise ValueError("schedule.csv: no study dates")
    dates = sorted(schedule)
    if dates != [dates[0] + dt.timedelta(days=i) for i in range(len(dates))]:
        raise ValueError("schedule.csv: dates are not consecutive")
    return dict(sorted(schedule.items()))


def load_state(path):
    if not path.exists():
        return {"offset": 0, "days": {}}
    state = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(state, dict) or not isinstance(state.get("offset"), int)
            or state["offset"] < 0 or not isinstance(state.get("days"), dict)):
        raise ValueError("progress.json schema is not supported; original file preserved")
    return state


def save_state(path, state):
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def telegram_api(token, method, **data):
    try:
        req = urllib.request.Request(
            "https://api.telegram.org/bot" + token + "/" + method,
            data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.load(response)
        if not result.get("ok"):
            raise ValueError("API rejected request")
        return result["result"]
    except Exception:
        # Never print URLs, response bodies, token, chat ID or exception contents.
        raise RuntimeError(f"Telegram {method} failed; see connection/Secret settings") from None


def collect(api, chat, state, path, schedule):
    # Save each batch before confirming its offset on the next getUpdates call.
    while True:
        updates = api("getUpdates", offset=state["offset"], timeout=0,
                      limit=100, allowed_updates=["callback_query"])
        if not updates:
            return
        for update in updates:
            state["offset"] = max(state["offset"], update["update_id"] + 1)
            q = update.get("callback_query", {})
            if str(q.get("message", {}).get("chat", {}).get("id")) != chat:
                continue
            parts = q.get("data", "").split(":")
            if len(parts) != 3 or parts[0] != "study" or parts[2] not in ("done", "missed"):
                continue
            # Only real scheduled days can affect progress.
            try:
                day = dt.date.fromisoformat(parts[1])
            except ValueError:
                continue
            if day not in schedule:
                continue
            state["days"][day.isoformat()] = parts[2]
            try:
                api("answerCallbackQuery", callback_query_id=q["id"], text="기록했습니다")
            except RuntimeError:
                pass  # Callback can expire before scheduled collection.
        save_state(path, state)
        if len(updates) < 100:
            return


def completed_hours(schedule, state, prefix=""):
    return sum(row["hours"] for day, row in schedule.items()
               if day.isoformat().startswith(prefix)
               and state["days"].get(day.isoformat()) == "done")



def make_message(schedule, state, day, exam, test=False):
    row = schedule[day]
    planned = sum(r["hours"] for r in schedule.values())
    completed = completed_hours(schedule, state)
    rate = completed / planned
    filled = min(10, int(rate * 10))
    bar = "█" * filled + "░" * (10 - filled)
    day_num = list(schedule).index(day) + 1
    weekday = WEEKDAYS[day.weekday()]

    lines = []

    if test:
        lines += ["🧪 테스트 알림 (학습기록 미반영)", ""]

    lines += [
        "🎯 2027 세무사 합격 프로젝트",
        "",
        f"📅 {day.year}년 {day.month}월 {day.day}일 ({weekday})",
        f"🔥 DAY {day_num}/{len(schedule)} ｜ 시험 D-{(exam-day).days}",
        "",
        "━━━━━━━━━━━━━━━━━",
        "📚 오늘의 집중 학습",
        "",
        f"📖 과목 : {row['subject']}",
        f"⏰ 목표 : {row['hours']}시간",
        "🕖 공부 알림 : 오후 7시",
        "",
        "━━━━━━━━━━━━━━━━━",
        ""
    ]

    detail = row["detail"].splitlines()

    if row["subject"] == "세법학개론":
        lines += [
            "📘 STEP 1. 핵심이론",
            detail[1],
            "",
            "🧮 STEP 2. 기출계산",
            detail[2],
            "",
            "📝 STEP 3. 오답정리",
            detail[3],
        ]
    else:
        lines += [
            "📘 오늘의 학습 단원",
            row["detail"],
            "",
            "📝 핵심 개념 및 오답 정리"
        ]

    lines += [
        "",
        "━━━━━━━━━━━━━━━━━",
        "📊 전체 학습 달성률",
        "",
        f"{bar} {rate:.1%}",
        f"⏱ 누적 완료 : {completed}/{planned}시간",
        "※ 완료 버튼 기준 예정시간",
    ]

    if day.weekday() == 6:
        lines += [
            "",
            "━━━━━━━━━━━━━━━━━",
            "📆 다음 주 학습계획",
            ""
        ]

        for i in range(1, 8):
            future = day + dt.timedelta(days=i)

            if future in schedule:
                r = schedule[future]
                lines.append(
                    f"▪️ {future:%m/%d} "
                    f"{WEEKDAYS[future.weekday()]}요일 : "
                    f"{r['subject']} ({r['hours']}시간)"
                )

    if day.day == 1:
        previous = (day - dt.timedelta(days=1)).strftime("%Y-%m")

        done = sum(
            d.isoformat().startswith(previous)
            and state["days"].get(d.isoformat()) == "done"
            for d in schedule
        )

        lines += [
            "",
            "━━━━━━━━━━━━━━━━━",
            "🏆 지난달 학습 성과",
            f"✅ 완료 : {done}일",
            f"⏱ 학습시간 : {completed_hours(schedule, state, previous)}시간"
        ]

    lines += [
        "",
        "━━━━━━━━━━━━━━━━━",
        "💪 하루 한 과목, 오늘의 목표를 완수하세요!"
    ]

    return "\n".join(lines)


def run(args, today=None, root=ROOT, api=None):
    schedule = load_schedule(root / "schedule.csv")
    first, last = min(schedule), max(schedule)
    exam = dt.date.fromisoformat(os.getenv("EXAM_DATE") or (last + dt.timedelta(days=1)).isoformat())
    if exam <= last:
        raise ValueError("EXAM_DATE must be after the last CSV study date")
    if args.validate:
        print(f"CSV OK: {len(schedule)} days, {sum(r['hours'] for r in schedule.values())} hours; {first} to {last}")
        return
    today = today or dt.datetime.now(KST).date()
    if args.test:
        # A test previews an actual CSV day, never modifies completion state or polls Telegram.
        day = dt.date.fromisoformat(args.test_date.strip()) if args.test_date and args.test_date.strip() else (
            today if today in schedule else first)
        if day not in schedule:
            raise ValueError("test date is outside schedule.csv")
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
        collect(api, chat, state, path, schedule)
    if args.collect:
        print("Study completion collection finished.")
        return
    message = make_message(schedule, state, day, exam, test=args.test)
    params = {"chat_id": chat, "text": message}
    if not args.test:
        params["reply_markup"] = {"inline_keyboard": [[
            {"text": "완료", "callback_data": f"study:{day}:done"},
            {"text": "미완료", "callback_data": f"study:{day}:missed"},
        ]]}
    api("sendMessage", **params)
    print("Telegram test delivery confirmed." if args.test else "Telegram delivery confirmed.")


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--validate", action="store_true")
    group.add_argument("--test", action="store_true")
    group.add_argument("--collect", action="store_true")
    parser.add_argument("--test-date")
    args = parser.parse_args()
    if args.test_date and not args.test:
        parser.error("--test-date requires --test")
    run(args)


if __name__ == "__main__":
    main()
