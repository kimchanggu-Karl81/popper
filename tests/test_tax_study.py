import csv
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import argparse
import shutil
import study


class TaxStudyTests(unittest.TestCase):
    def setUp(self):
        self.schedule = study.load_schedule()

    def test_v6_totals(self):
        self.assertEqual(len(self.schedule), 82)
        self.assertEqual(sum(r["hours"] for r in self.schedule.values()), 257)
        self.assertEqual(min(self.schedule), dt.date(2027, 2, 1))
        self.assertEqual(max(self.schedule), dt.date(2027, 4, 23))
        counts = {}
        for row in self.schedule.values():
            counts[row["subject"]] = counts.get(row["subject"], 0) + row["hours"]
        self.assertEqual(counts, {"세법학개론": 152, "재무회계": 36,
                                  "원가관리회계": 36, "재정학": 33})
        for day, row in self.schedule.items():
            if row["subject"] == "세법학개론":
                self.assertEqual(len(row["detail"].splitlines()), 4)

    def test_bom_and_multiline(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "schedule.csv"
            for encoding in ("utf-8", "utf-8-sig"):
                with path.open("w", encoding=encoding, newline="") as f:
                    w = csv.writer(f)
                    w.writerow(study.HEADERS)
                    w.writerow(["2027-02-01", "월", "3",
                                '세법학개론 | 3시간\n세법엔딩, "예제"\n김영서 기출테마'])
                self.assertEqual(study.load_schedule(path)[dt.date(2027, 2, 1)]["detail"],
                                 '세법학개론 | 3시간\n세법엔딩, "예제"\n김영서 기출테마')

    def test_messages(self):
        for day in self.schedule:
            msg = study.make_message(self.schedule, {"days": {}}, day, dt.date(2027, 4, 24))
            self.assertLess(len(msg.encode("utf-16-le")) // 2, 4096)

    def test_prestart_test_does_not_touch_progress(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy(study.ROOT / "schedule.csv", root)
            state = root / "progress.json"
            state.write_text(json.dumps({"offset": 123, "days": {"2026-12-20": "done"},
                                         "other": "retained"}))
            original = state.read_bytes()
            calls = []
            def mock_api(method, **data):
                calls.append((method, data))
                return {}
            args = argparse.Namespace(validate=False, test=True, collect=False, test_date=None)
            with patch.dict(os.environ, {"EXAM_DATE": "", "TELEGRAM_CHAT_ID": "mock"}):
                study.run(args, dt.date(2026, 12, 25), root, mock_api)
            self.assertEqual([c[0] for c in calls], ["sendMessage"])
            self.assertIn("2027년 2월 1일", calls[0][1]["text"])
            self.assertIn("테스트", calls[0][1]["text"])
            self.assertNotIn("reply_markup", calls[0][1])
            self.assertEqual(original, state.read_bytes())

    def test_scheduled_prestart_skips_and_callback_preserves(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copy(study.ROOT / "schedule.csv", root)
            state = root / "progress.json"
            existing = {"offset": 5, "days": {"2026-12-20": "done"}, "other": "retained"}
            study.save_state(state, existing)
            calls = []
            def mock_api(method, **data):
                calls.append(method)
                if method == "getUpdates":
                    return [{"update_id": 5, "callback_query": {"id": "mock",
                            "message": {"chat": {"id": "mock"}}, "data": "study:2027-02-01:done"}}]
                return {}
            args = argparse.Namespace(validate=False, test=False, collect=False, test_date=None)
            with patch.dict(os.environ, {"EXAM_DATE": "", "TELEGRAM_CHAT_ID": "mock"}):
                study.run(args, dt.date(2026, 12, 25), root, mock_api)
                self.assertEqual(calls, [])
                study.run(args, dt.date(2027, 2, 1), root, mock_api)
            self.assertEqual(calls, ["getUpdates", "answerCallbackQuery", "sendMessage"])
            updated = study.load_state(state)
            self.assertEqual(updated["days"], {"2026-12-20": "done", "2027-02-01": "done"})
            self.assertEqual(updated["offset"], 6)
            self.assertEqual(updated["other"], "retained")


if __name__ == "__main__":
    unittest.main()
