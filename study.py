"""Tax study v14: CSV plan, detailed progress and bounded catch-up. Stdlib only."""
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
