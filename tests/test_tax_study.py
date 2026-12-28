import argparse
import csv
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io
import study

D = dt.date.fromisoformat
EXAM = D("2027-04-24")
START = D("2027-01-11")
END = D("2027-04-23")
FIRST_REVIEW = D("2027-04-10")

def state():
    return {"offset": 0, "days": {}, "records": {}, "allocations": {}, "catchup": {}}

def args(**kwargs):
    return argparse.Namespace(**({"validate": False, "test": False, "collect": False, "test_date": None} | kwargs))

class TaxStudyTests(unittest.TestCase):
    def setUp(self):
        self.schedule = study.load_schedule()
        self.state = state()
        self.env = patch.dict(os.environ, {"EXAM_DATE": "", "TELEGRAM_CHAT_ID": "mock"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_totals_and_cutoff(self):
        s = self.schedule
        self.assertEqual((min(s),max(s),len(s)), (START,END,103))
        self.assertEqual(sum(r["hours"] for r in s.values()),323)
        core=[r for r in s.values() if r["phase"]=="정규"]
        review=[r for r in s.values() if r["phase"]=="최종복습"]
