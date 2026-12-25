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
START = D("2027-01-18")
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
        self.assertEqual((min(s),max(s),len(s)), (START,END,96))
        self.assertEqual(sum(r["hours"] for r in s.values()),301)
        core=[r for r in s.values() if r["phase"]=="정규"]
        review=[r for r in s.values() if r["phase"]=="최종복습"]
        self.assertEqual((len(core),sum(r["hours"] for r in core),sum(r["reserve"] for r in core)),(82,257,2460))
        self.assertEqual((len(review),sum(r["hours"] for r in review),sum(r["reserve"] for r in review)),(14,44,0))
        self.assertEqual(max(d for d,r in s.items() if r["phase"]=="정규"),D("2027-04-09"))
        self.assertEqual(min(d for d,r in s.items() if r["phase"]=="최종복습"),FIRST_REVIEW)
        counts={}
        for row in s.values():
            counts[row["subject"]]=counts.get(row["subject"],0)+row["hours"]
            self.assertEqual(sum(row["minutes"])+row["reserve"],row["hours"]*60)
        self.assertEqual(counts,{"세법학개론":178,"재무회계":42,"원가관리회계":42,"재정학":39})
        self.assertEqual(sum(sum(r["minutes"]) for r in core),216*60)
        self.assertIn("부가가치세",s[START]["detail"])
        self.assertIn("최종 진단",s[D("2027-04-09")]["detail"])

    def test_integrated_cost_display(self):
        for day, row in self.schedule.items():
            if row["subject"] != "원가관리회계":
                continue
            self.assertTrue(study.integrated_cost(row))
            message=study.make_message(self.schedule,self.state,day,EXAM)
            self.assertIn(f"챕터 통합학습 | {sum(row['minutes'][:2])}분",message)
            self.assertIn("CH ",message)
            self.assertNotIn("STEP 1. 핵심이론",message)
            self.assertNotIn("STEP 2. 객관식·계산",message)
            self.assertNotIn("p.",row["detail"])
        day=D("2027-01-21")
        reply=study.record_text("기록 오늘 실제 160분, 이론 완료, 계산 부분, 오답 완료, 10문제 중 8문제, 정답 6개",self.schedule,self.state,day)
        self.assertIn("상세 학습 기록 완료",reply)
        self.assertEqual(self.state["records"][str(day)]["steps"],["done","partial","done"])
        self.assertIn("통합학습·문제 확인",study.make_message(self.schedule,self.state,D("2027-01-28"),EXAM))

    def test_financial_best_only(self):
        for day,row in self.schedule.items():
            if row["subject"] != "재무회계":
                continue
            self.assertIn("정윤돈 키핸드북",row["tasks"][0])
            self.assertTrue(row["tasks"][1].startswith(f"김재호 기출BEST ({row['minutes'][1]}분)"))
            self.assertNotIn("재무회계연습",row["detail"])

    def test_wrong_notes_deduplicate_and_preserve_daily_record(self):
        day=D("2027-01-19")
        study.record_text("기록 오늘 160분 1완료 2완료 3완료 10/10 정답7",self.schedule,self.state,day)
        before=self.state["records"].copy()
        cmd="오답 오늘 | 김재호 기출BEST | CH 02 | 3,7,9,9 | 계산 실수"
        self.assertIn("3문제",study.record_text(cmd,self.schedule,self.state,day))
        study.record_text(cmd,self.schedule,self.state,day)
        self.assertEqual(before,self.state["records"])
        self.assertEqual(len(self.state["wrong_notes"]),3)
        self.assertTrue(all(study.note_summary(n,day)[0]==1 for n in self.state["wrong_notes"].values()))
        later=D("2027-01-26")
        study.record_text("오답 오늘 | 김재호 기출BEST | CH 2 | 7 | 계산 실수",self.schedule,self.state,later)
        self.assertIn("7번 | 오답 2일",study.record_text("취약문제 재무회계",self.schedule,self.state,later))
        self.assertEqual(len(self.state["wrong_notes"]),3)

    def test_wrong_retries_consecutive_dates_and_reopen(self):
        a,b,c,d,e=map(D,["2027-01-19","2027-01-26","2027-02-02","2027-02-09","2027-02-16"])
        tail=" | 김재호 기출BEST | CH 02 | 7"
        study.record_text("오답 오늘"+tail,self.schedule,self.state,a)
        for _ in range(2):
            study.record_text("오답재풀이 오늘"+tail+" | 정답",self.schedule,self.state,b)
        note=next(iter(self.state["wrong_notes"].values()))
        self.assertEqual(study.note_summary(note,b)[:2],(1,1))
        study.record_text("오답극복 오늘"+tail,self.schedule,self.state,c)
        self.assertEqual(study.note_summary(note,c)[:2],(1,2))
        self.assertFalse(study.notes_sorted(self.state,c,active_only=True))
        study.record_text("오답재풀이 오늘"+tail+" | 오답",self.schedule,self.state,d)
        self.assertEqual(study.note_summary(note,d)[:2],(2,0))
        study.record_text("오답재풀이 오늘"+tail+" | 정답",self.schedule,self.state,d)
        self.assertEqual(study.note_summary(note,d)[:2],(2,1))
        study.record_text("오답재풀이 오늘"+tail+" | 정답",self.schedule,self.state,e)
        self.assertEqual(study.note_summary(note,e)[:2],(2,2))
        self.assertEqual(study.note_summary(note,b)[:2],(1,1))

    def test_wrong_validation_atomicity_cancel_tax_scope_and_time(self):
        day=D("2027-01-18")
        a="오답 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 7"
        for command in ("오답 오늘 | 객관식세법1 | CH 02 | 7",
                        "오답 오늘 | 김재호 기출BEST | CH 02 | 7",
                        "오답 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 7,abc",
                        "오답재풀이 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 7 | 정답"):
            self.assertIn("⚠️",study.record_text(command,self.schedule,self.state,day))
        self.assertFalse(self.state.get("wrong_notes"))
        self.assertIn("✅",study.record_text(a,self.schedule,self.state,day))
        self.assertIn("⚠️",study.record_text("오답재풀이 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 7,8 | 정답",self.schedule,self.state,day))
        self.assertEqual(study.note_summary(next(iter(self.state["wrong_notes"].values())),day)[:2],(1,0))
        self.assertIn("✅",study.record_text(a.replace("오답 오늘","오답취소 오늘"),self.schedule,self.state,day))
        self.assertFalse(self.state["wrong_notes"])
        self.assertIn("⚠️",study.record_text(a.replace("오늘","2027-01-20"),self.schedule,self.state,day))
        self.assertIn("✅",study.record_text(a,self.schedule,self.state,day+dt.timedelta(days=1),sent_day=day))

    def test_wrong_review_same_subject_limits_and_protected_review(self):
        first=D("2027-01-19")
        for ch in range(1,5):
            cmd=f"오답 오늘 | 김재호 기출BEST | CH {ch:02d} | "+",".join(map(str,range(1,31)))
            self.assertIn("✅",study.record_text(cmd,self.schedule,self.state,first))
        self.assertEqual(len(self.state["wrong_notes"]),120)
        self.assertIn("12/12p",study.record_text("오답현황 재무회계 12",self.schedule,self.state,first))
        self.assertIn("⚠️",study.record_text("오답현황 재무회계 13",self.schedule,self.state,first))
        later=D("2027-01-26")
        msg=study.make_message(self.schedule,self.state,later,EXAM)
        self.assertIn("오늘의 누적 오답 복습",msg)
        self.assertIn("추가 학습시간 없음",msg)
        self.assertNotIn("김재호 기출BEST CH",study.make_message(self.schedule,self.state,D("2027-01-21"),EXAM))
        self.state["days"][str(first)]="missed"
        later_msg=study.make_message(self.schedule,self.state,later,EXAM)
        self.assertNotIn("남은 보충 30분",later_msg)
        self.assertIn("최종 복습 전용",study.make_message(self.schedule,self.state,D("2027-04-13"),EXAM))
        for d in self.schedule:
            self.assertLessEqual(len(study.make_message(self.schedule,self.state,d,EXAM).encode("utf-16-le"))//2,4096)

    def test_wrong_notebook_existing_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"progress.json"
            old={"offset":4,"days":{"2027-01-18":"done"},"other":"keep"}
            p.write_text(json.dumps(old),encoding="utf-8")
            st=study.load_state(p)
            self.assertEqual(st["wrong_notes"],{})
            study.record_text("오답 오늘 | 김재호 기출BEST | CH 02 | 3",self.schedule,st,D("2027-01-19"))
            study.save_state(p,st)
            self.assertEqual(st,study.load_state(p))
            self.assertEqual(st["days"],old["days"])
            self.assertEqual(st["other"],old["other"])

    def test_bom_and_multiline(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"schedule.csv"
            for enc in ("utf-8","utf-8-sig"):
                with (study.ROOT/"schedule.csv").open(encoding="utf-8-sig",newline="") as f:
                    rows=list(csv.reader(f))
                lines=rows[1][3].splitlines()
                lines[2] += ', "예제"'
                rows[1][3]="\n".join(lines)
                with p.open("w",encoding=enc,newline="") as f:
                    csv.writer(f).writerows(rows)
                self.assertIn(', "예제"',study.load_schedule(p)[START]["tasks"][1])

    def test_textbook_independent_csv_validation(self):
        # Changing textbook names or titles alone must not require changing Python.
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"schedule.csv"
            with (study.ROOT/"schedule.csv").open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.reader(f))
            lines=rows[1][3].splitlines()
            lines[1]="대체 이론교재 (65분): 예제 단원"
            lines[2]="대체 객관식교재 (60분): 예제 단원"
            rows[1][3]="\n".join(lines)
            with p.open("w",encoding="utf-8-sig",newline="") as f:
                csv.writer(f).writerows(rows)
            self.assertIn("대체 객관식교재",study.load_schedule(p)[START]["detail"])
            lines[2]="대체 객관식교재 (10분): 예제 단원"
            rows[1][3]="\n".join(lines)
            with p.open("w",encoding="utf-8-sig",newline="") as f:
                csv.writer(f).writerows(rows)
            with self.assertRaises(ValueError):
                study.load_schedule(p)

    def test_objective_feedback_alias(self):
        reply=study.record_text("기록 오늘 실제 2시간 20분, 이론 완료, 객관식 부분, 오답 미완료, 6문제 중 4문제, 정답 3개",
                                self.schedule,self.state,START)
        self.assertIn("완료",reply)
        self.assertEqual(self.state["records"][str(START)]["steps"],["done","partial","missed"])

    def test_all_messages_and_backlog_stress(self):
        for d in self.schedule:
            self.state["days"][str(d)]="missed"
        for day in self.schedule:
            message=study.make_message(self.schedule,self.state,day,EXAM)
            self.assertLessEqual(len(message.encode("utf-16-le"))//2,4096)
            self.assertIn("🎯 2027 세무사 합격 프로젝트",message)
        self.assertIn("최종 복습 전용",study.make_message(self.schedule,self.state,FIRST_REVIEW,EXAM))

    def test_detailed_record(self):
        reply=study.record_text("기록 2027-01-18 140분 1완료 2부분 3미완료 4/6 정답3",self.schedule,self.state,START)
        self.assertIn("완료",reply)
        self.assertEqual(self.state["days"][str(START)],"partial")
        r=self.state["records"][str(START)]
        self.assertEqual((r["actual"],r["solved"],r["target"],r["correct"]),(140,4,6,3))
        self.assertEqual(study.remaining_base(self.schedule,self.state,START),[0,20,25])
        self.assertIn("75.0%",study.status_text(self.schedule,self.state,START))

    def test_structured_korean_and_sent_date(self):
        reply=study.record_text("기록 오늘 실제 2시간 20분, 이론 완료, 계산 부분, 오답 미완료, 6문제 중 4문제, 정답 3개",
                                self.schedule,self.state,D("2027-01-19"),sent_day=START)
        self.assertIn("2027-01-18",reply)
        self.assertEqual(self.state["records"][str(START)]["actual"],140)
        self.assertEqual(self.state["records"][str(START)]["solved"],4)
        self.assertNotIn("2027-01-19",self.state["records"])

    def test_bad_or_future_input_unchanged(self):
        snapshot=json.dumps(self.state)
        for line in ["기록 2027-01-18 140분 1완료 2부분 3미완료 7/6 정답3",
                     "기록 2027-01-19 140분 1완료 2부분 3미완료",
                     "기록 2027-01-18 -1분 1완료 2완료 3완료",
                     "기록 2027-01-18 90분 1완료 2완료 3완료 4/6"]:
            self.assertTrue(study.record_text(line,self.schedule,self.state,START).startswith("⚠️"))
            self.assertEqual(json.dumps(self.state),snapshot)

    def test_same_subject_fifo_and_correction(self):
        study.record_text("기록 2027-01-18 140분 1완료 2부분 3미완료 4/6 정답3",self.schedule,self.state,START)
        self.assertEqual(study.allocation_for(self.schedule,self.state,D("2027-01-19")),[])
        d=D("2027-01-20")
        a=study.allocation_for(self.schedule,self.state,d)
        self.assertEqual([i["minutes"] for i in a],[20,10])
        self.assertEqual([i["step"] for i in a],[1,2])
        self.state["allocations"][str(d)]=a
        self.assertIn("30/30",study.record_text("보충 2027-01-20 30분",self.schedule,self.state,d))
        study.record_text("보충 2027-01-20 30분",self.schedule,self.state,d)
        next_a=study.allocation_for(self.schedule,self.state,D("2027-01-22"))
        self.assertEqual(sum(x["minutes"] for x in next_a),15)
        self.assertEqual(study.stats(self.schedule,self.state,phase="정규")["done"],135)
        # Changing cumulative catch-up down restores pending workload; never double-count.
        study.record_text("보충 2027-01-20 10분",self.schedule,self.state,d)
        self.assertEqual(sum(x["minutes"] for x in study.pending_tasks(self.schedule,self.state,D("2027-01-22"))),35)

    def test_protected_final_review_and_overflow(self):
        self.state["days"]["2027-04-09"]="missed"
        self.assertEqual(study.allocation_for(self.schedule,self.state,FIRST_REVIEW),[])
        message=study.make_message(self.schedule,self.state,FIRST_REVIEW,EXAM)
        self.assertIn("최종 복습기간은 자동 침범하지 않습니다",message)
        self.assertIn("보충시간 부족",message)

    def test_unreported_not_inferred_as_missed(self):
        self.assertEqual(study.pending_tasks(self.schedule,self.state,D("2027-01-20")),[])
        self.assertIn("미기록 2일",study.make_message(self.schedule,self.state,D("2027-01-20"),EXAM))

    def test_weak_topic(self):
        study.record_text("기록 2027-01-18 140분 1완료 2부분 3미완료 4/6 정답2",self.schedule,self.state,START)
        self.assertEqual(study.weak_topics(self.schedule,self.state,D("2027-01-19"))[0][2:],(2,4))

    def test_test_before_start_and_whitespace_no_state_change(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shutil.copy(study.ROOT/"schedule.csv",root)
            p=root/"progress.json"
            p.write_text(json.dumps({"offset":123,"days":{"2026-12-20":"done"},"other":"retained"}))
            original=p.read_bytes()
            calls=[]
            def mock(method,**data):
                calls.append((method,data));return {}
            with contextlib.redirect_stdout(io.StringIO()):
                study.run(args(test=True,test_date=" 2027-01-18 "),D("2026-12-25"),root,mock)
            self.assertEqual([c[0] for c in calls],["sendMessage"])
            self.assertIn("2027년 1월 18일",calls[0][1]["text"])
            self.assertNotIn("reply_markup",calls[0][1])
            self.assertEqual(p.read_bytes(),original)

    def test_collect_preserves_history_and_filters_chat(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shutil.copy(study.ROOT/"schedule.csv",root)
            p=root/"progress.json"
            study.save_state(p,{"offset":5,"days":{"2026-12-20":"done"},"other":"retained"})
            updates=[
                {"update_id":5,"message":{"chat":{"id":"other"},"text":"기록 2027-01-18 1분 1미완료 2미완료 3미완료"}},
                {"update_id":6,"message":{"chat":{"id":"mock"},"text":"기록 2027-01-18 140분 1완료 2부분 3미완료 4/6 정답3"}},
                {"update_id":7,"callback_query":{"id":"x","message":{"chat":{"id":"mock"}},"data":"study:2027-01-18:done"}},
            ]
            def mock(method,**data):
                return updates if method=="getUpdates" else {}
            with contextlib.redirect_stdout(io.StringIO()):
                study.run(args(collect=True),START,root,mock)
            updated=study.load_state(p)
            self.assertEqual(updated["offset"],8)
            self.assertEqual(updated["days"],{"2026-12-20":"done","2027-01-18":"partial"})
            self.assertEqual(updated["other"],"retained")
            self.assertEqual(updated["records"][str(START)]["actual"],140)

    def test_legacy_buttons_and_schedule(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shutil.copy(study.ROOT/"schedule.csv",root)
            calls=[]
            def mock(method,**data):
                calls.append((method,data))
                if method=="getUpdates":
                    return [{"update_id":0,"callback_query":{"id":"x","message":{"chat":{"id":"mock"}},"data":"study:2027-01-18:done"}}]
                return {}
            with contextlib.redirect_stdout(io.StringIO()):
                study.run(args(),D("2026-12-25"),root,mock)
                self.assertEqual(calls,[])
                study.run(args(),START,root,mock)
            stat=study.load_state(root/"progress.json")
            self.assertEqual(stat["days"][str(START)],"done")
            self.assertIn("reply_markup",calls[-1][1])
            self.assertEqual(study.stats(self.schedule,stat)["actual_days"],0)

    def test_exam_date_variable_guard(self):
        with patch.dict(os.environ,{"EXAM_DATE":"2027-04-25"}):
            with self.assertRaises(ValueError):
                study.run(args(validate=True))

if __name__=="__main__":
    unittest.main()
