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
START = D("2027-01-04")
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
        self.assertEqual((min(s),max(s),len(s)), (START,END,110))
        self.assertEqual(sum(r["hours"] for r in s.values()),337)
        core=[r for r in s.values() if r["phase"]=="정규"]
        intensive=[r for r in s.values() if r["phase"]=="집중복습"]
        review=[r for r in s.values() if r["phase"]=="최종복습"]
        self.assertEqual((len(core),sum(r["hours"] for r in core),sum(r["reserve"] for r in core)),(96,288,2550))
        self.assertEqual((len(intensive),sum(r["hours"] for r in intensive),sum(r["reserve"] for r in intensive)),(12,44,0))
        self.assertEqual((len(review),sum(r["hours"] for r in review),sum(r["reserve"] for r in review)),(2,5,0))
        self.assertEqual(max(d for d,r in s.items() if r["phase"]=="정규"),D("2027-04-09"))
        self.assertEqual(min(d for d,r in s.items() if r["phase"]=="집중복습"),FIRST_REVIEW)
        self.assertEqual(min(d for d,r in s.items() if r["phase"]=="최종복습"),D("2027-04-22"))
        counts={}
        for row in s.values():
            if row["phase"] == "정규":
                counts[row["subject"]]=counts.get(row["subject"],0)+row["hours"]
            self.assertEqual(sum(row["minutes"])+row["reserve"],row["hours"]*60)
        self.assertEqual(counts,{"세법학개론":160,"재무회계":42,"원가관리회계":42,"재정학":16,"재정학·상법":28})
        self.assertEqual(sum(sum(r["minutes"]) for r in core),(288*60-2550))
        self.assertIn("제 001~004강",s[START]["detail"])
        self.assertEqual(s[D("2027-04-09")]["subject"],"재정학·상법")

    def test_lecture_sequence_and_march_review(self):
        import re
        lectures=[]
        days=[]
        for day,row in self.schedule.items():
            if study.lecture_day(row):
                days.append(day)
                m=re.search(r"제 (\d+)~(\d+)강",row["tasks"][0])
                self.assertIsNotNone(m)
                lectures.extend(range(int(m[1]),int(m[2])+1))
                self.assertIn("강의 수강",study.make_message(self.schedule,self.state,day,EXAM))
        self.assertEqual(lectures,list(range(1,121)))
        self.assertEqual(len(days),32)
        self.assertEqual(days[-1],D("2027-02-27"))
        study.record_text("오답 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 7",self.schedule,self.state,START)
        self.assertNotIn("오늘의 누적 오답 복습",study.make_message(self.schedule,self.state,D("2027-01-06"),EXAM))
        self.assertIn("오늘의 누적 오답 복습",study.make_message(self.schedule,self.state,D("2027-03-01"),EXAM))
        self.assertFalse(study.lecture_day(self.schedule[D("2027-03-01")]))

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
        self.assertIn("전과목 집중복습",study.make_message(self.schedule,self.state,D("2027-04-13"),EXAM))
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
            lines[1]="대체 이론교재 (135분): 예제 단원"
            lines[2]="대체 객관식교재 (10분): 예제 단원"
            rows[1][3]="\n".join(lines)
            with p.open("w",encoding="utf-8-sig",newline="") as f:
                csv.writer(f).writerows(rows)
            self.assertIn("대체 객관식교재",study.load_schedule(p)[START]["detail"])
            lines[2]="대체 객관식교재 (11분): 예제 단원"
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
        self.assertIn("전과목 집중복습",study.make_message(self.schedule,self.state,FIRST_REVIEW,EXAM))
        self.assertIn("최종 복습 전용",study.make_message(self.schedule,self.state,D("2027-04-22"),EXAM))

    def test_detailed_record(self):
        reply=study.record_text("기록 2027-01-04 140분 1완료 2부분 3미완료 4/6 정답3",self.schedule,self.state,START)
        self.assertIn("완료",reply)
        self.assertEqual(self.state["days"][str(START)],"partial")
        r=self.state["records"][str(START)]
        self.assertEqual((r["actual"],r["solved"],r["target"],r["correct"]),(140,4,6,3))
        self.assertEqual(study.remaining_base(self.schedule,self.state,START),[0,4,5])
        self.assertIn("94.0%",study.status_text(self.schedule,self.state,START))

    def test_structured_korean_and_sent_date(self):
        reply=study.record_text("기록 오늘 실제 2시간 20분, 이론 완료, 계산 부분, 오답 미완료, 6문제 중 4문제, 정답 3개",
                                self.schedule,self.state,D("2027-01-05"),sent_day=START)
        self.assertIn("2027-01-04",reply)
        self.assertEqual(self.state["records"][str(START)]["actual"],140)
        self.assertEqual(self.state["records"][str(START)]["solved"],4)
        self.assertNotIn("2027-01-05",self.state["records"])

    def test_bad_or_future_input_unchanged(self):
        snapshot=json.dumps(self.state)
        for line in ["기록 2027-01-04 140분 1완료 2부분 3미완료 7/6 정답3",
                     "기록 2027-01-05 140분 1완료 2부분 3미완료",
                     "기록 2027-01-04 -1분 1완료 2완료 3완료",
                     "기록 2027-01-04 90분 1완료 2완료 3완료 4/6"]:
            self.assertTrue(study.record_text(line,self.schedule,self.state,START).startswith("⚠️"))
            self.assertEqual(json.dumps(self.state),snapshot)

    def test_same_subject_fifo_and_correction(self):
        first=D("2027-01-05")
        study.record_text("기록 오늘 140분 1미완료 2부분 3미완료 4/6 정답3",self.schedule,self.state,first)
        self.assertEqual(study.allocation_for(self.schedule,self.state,D("2027-01-06")),[])
        d=D("2027-01-19")
        a=study.allocation_for(self.schedule,self.state,d)
        self.assertEqual([i["minutes"] for i in a],[30])
        self.assertEqual([i["step"] for i in a],[0])
        self.state["allocations"][str(d)]=a
        self.assertIn("30/30",study.record_text("보충 오늘 30분",self.schedule,self.state,d))
        study.record_text("보충 오늘 30분",self.schedule,self.state,d)
        self.assertEqual(sum(x["minutes"] for x in study.allocation_for(self.schedule,self.state,D("2027-01-26"))),30)
        self.assertEqual(study.credited_minutes(self.state)[(str(first),0)],30)
        study.record_text("보충 오늘 10분",self.schedule,self.state,d)
        self.assertEqual(study.credited_minutes(self.state)[(str(first),0)],10)

    def test_lecture_adjustment_and_other_subjects(self):
        next_day=D("2027-01-06")
        self.assertIn("6~8강 (3강)",study.record_text("강의 오늘 | 1~5",self.schedule,self.state,START))
        self.assertIn("6~8강 (3강)",study.make_message(self.schedule,self.state,next_day,EXAM))
        self.assertNotIn("STEP 1. 강의 수강",study.make_message(self.schedule,self.state,D("2027-01-05"),EXAM))
        self.assertIn("4~8강 (5강)",study.record_text("강의 오늘 | 1~3",self.schedule,self.state,START))
        self.assertIn("4~8강 (5강)",study.make_message(self.schedule,self.state,next_day,EXAM))
        study.record_text("기록 오늘 140분 1부분 2완료 3완료",self.schedule,self.state,START)
        self.assertFalse(study.pending_tasks(self.schedule,self.state,next_day))
        self.assertEqual(study.lecture_completed(self.state,START),{1,2,3})

    def test_lecture_dedup_correction_gaps_and_validation(self):
        second=D("2027-01-06")
        study.record_text("강의 오늘 | 1~3,5",self.schedule,self.state,START)
        study.record_text("강의 오늘 | 1~3,5",self.schedule,self.state,START)
        study.record_text("강의 오늘 | 3,6~8",self.schedule,self.state,second)
        self.assertEqual(study.lecture_completed(self.state,second),{1,2,3,5,6,7,8})
        plan,_=study.lecture_projection(self.schedule,self.state,D("2027-01-08"),second)
        self.assertEqual(plan[D("2027-01-08")][0],4)
        snapshot=json.dumps(self.state)
        for cmd in ("강의 오늘 | 121","강의 오늘 | 9~2","강의 2027-01-05 | 4","강의 2027-01-08 | 9","강의총수 7"):
            self.assertIn("⚠️",study.record_text(cmd,self.schedule,self.state,second))
            self.assertEqual(json.dumps(self.state),snapshot)
        study.record_text("강의 오늘 | 0",self.schedule,self.state,second)
        self.assertEqual(study.lecture_completed(self.state,second),{1,2,3,5})
        self.assertIn("4/120강",study.record_text("강의현황",self.schedule,self.state,second))

    def test_lecture_early_completion_and_deadline(self):
        study.record_text("강의총수 5",self.schedule,self.state,START)
        study.record_text("강의 오늘 | 1~5",self.schedule,self.state,START)
        msg=study.make_message(self.schedule,self.state,D("2027-01-06"),EXAM)
        self.assertIn("세법 복습 전용",msg)
        self.assertNotIn("STEP 1. 강의 수강",msg)
        self.assertIn("전체 강의 수 200강",study.record_text("강의총수 200",self.schedule,self.state,START))
        msg=study.make_message(self.schedule,self.state,D("2027-02-27"),EXAM)
        self.assertIn("부족 예상",msg)
        self.assertNotIn("STEP 1. 강의 수강",study.make_message(self.schedule,self.state,D("2027-03-01"),EXAM))
        self.assertIn("전과목 집중복습",study.make_message(self.schedule,self.state,FIRST_REVIEW,EXAM))
        self.assertIn("최종 복습 전용",study.make_message(self.schedule,self.state,D("2027-04-22"),EXAM))

    def test_lecture_collection_and_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); shutil.copy(study.ROOT/"schedule.csv",root)
            p=root/"progress.json"
            study.save_state(p,{"offset":0,"days":{"2026-12-20":"done"},"other":"keep"})
            calls=[]
            stamp=int(dt.datetime(2027,1,4,21,tzinfo=study.KST).timestamp())
            def mock(method,**data):
                calls.append((method,data))
                if method=="getUpdates":
                    return [{"update_id":0,"message":{"chat":{"id":"mock"},"date":stamp,"text":"강의 오늘 | 1~5"}}]
                return {}
            study.run(args(collect=True),D("2027-01-05"),root,mock)
            saved=study.load_state(p)
            self.assertEqual(saved["lecture_log"],{str(START):[1,2,3,4,5]})
            self.assertEqual(saved["other"],"keep")
            self.assertEqual(saved["days"],{"2026-12-20":"done"})
            self.assertIn("6~8강",calls[-1][1]["text"])

    def test_protected_final_review_and_overflow(self):
        self.state["days"]["2027-04-09"]="missed"
        self.assertEqual(study.allocation_for(self.schedule,self.state,FIRST_REVIEW),[])
        message=study.make_message(self.schedule,self.state,FIRST_REVIEW,EXAM)
        self.assertIn("최종 복습기간은 자동 침범하지 않습니다",message)
        self.assertIn("보충시간 부족",message)

    def test_unreported_not_inferred_as_missed(self):
        self.assertEqual(study.pending_tasks(self.schedule,self.state,D("2027-01-06")),[])
        self.assertIn("미기록 2일",study.make_message(self.schedule,self.state,D("2027-01-06"),EXAM))

    def test_weak_topic(self):
        study.record_text("기록 2027-01-04 140분 1완료 2부분 3미완료 4/6 정답2",self.schedule,self.state,START)
        self.assertEqual(study.weak_topics(self.schedule,self.state,D("2027-01-05"))[0][2:],(2,4))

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
                study.run(args(test=True,test_date=" 2027-01-04 "),D("2026-12-25"),root,mock)
            self.assertEqual([c[0] for c in calls],["sendMessage"])
            self.assertIn("2027년 1월 4일",calls[0][1]["text"])
            self.assertNotIn("reply_markup",calls[0][1])
            self.assertEqual(p.read_bytes(),original)

    def test_collect_preserves_history_and_filters_chat(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shutil.copy(study.ROOT/"schedule.csv",root)
            p=root/"progress.json"
            study.save_state(p,{"offset":5,"days":{"2026-12-20":"done"},"other":"retained"})
            updates=[
                {"update_id":5,"message":{"chat":{"id":"other"},"text":"기록 2027-01-04 1분 1미완료 2미완료 3미완료"}},
                {"update_id":6,"message":{"chat":{"id":"mock"},"text":"기록 2027-01-04 140분 1완료 2부분 3미완료 4/6 정답3"}},
                {"update_id":7,"callback_query":{"id":"x","message":{"chat":{"id":"mock"}},"data":"study:2027-01-04:done"}},
            ]
            def mock(method,**data):
                return updates if method=="getUpdates" else {}
            with contextlib.redirect_stdout(io.StringIO()):
                study.run(args(collect=True),START,root,mock)
            updated=study.load_state(p)
            self.assertEqual(updated["offset"],8)
            self.assertEqual(updated["days"],{"2026-12-20":"done","2027-01-04":"partial"})
            self.assertEqual(updated["other"],"retained")
            self.assertEqual(updated["records"][str(START)]["actual"],140)

    def test_legacy_buttons_and_schedule(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);shutil.copy(study.ROOT/"schedule.csv",root)
            calls=[]
            def mock(method,**data):
                calls.append((method,data))
                if method=="getUpdates":
                    return [{"update_id":0,"callback_query":{"id":"x","message":{"chat":{"id":"mock"}},"data":"study:2027-01-04:done"}}]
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


    def test_v17_review_and_sunday_exception(self):
        totals = dict.fromkeys(study.ALL_SUBJECTS, 0)
        for d,r in self.schedule.items():
            if d < FIRST_REVIEW:
                continue
            self.assertEqual(r["reserve"],0)
            if d.weekday()==6:
                self.assertEqual(r["subject_minutes"],{"재정학":60,"상법":60})
            elif d.weekday()==4:
                self.assertEqual(tuple(r["subject_minutes"]),study.ALL_SUBJECTS)
            else:
                self.assertEqual(tuple(r["subject_minutes"]),study.REVIEW_SUBJECTS)
            self.assertEqual(sum(r["subject_minutes"].values()),r["hours"]*60)
            self.assertEqual(study.allocation_for(self.schedule,self.state,d),[])
            msg=study.make_message(self.schedule,self.state,d,EXAM)
            for sub,mins in r["subject_minutes"].items():
                self.assertIn(f"{sub} | {mins}분",msg)
                totals[sub]+=mins
            if "원가관리회계" in r["subject_minutes"]:
                self.assertIn("챕터 통합 복습",msg)
            self.assertIn("신규 학습 금지",msg)
            self.assertNotIn("하루 한 과목",msg)
            self.assertLessEqual(len(msg.encode("utf-16-le"))//2,4096)
        self.assertEqual(tuple(totals.values()),(970,660,505,610,195))
        self.assertEqual(sum(totals.values()),49*60)

    def test_v16_mixed_subject_wrong_notes_and_batch(self):
        day=FIRST_REVIEW
        entries=["객관식세법1 | 부가가치세법 CH 02", "김재호 기출BEST | CH 02",
                 "공영묵 원가관리 | CH 03","정병열 재정학연습 | CH 02"]
        batch = "\n".join(["기록 오늘 240분 1완료 2완료 3완료"]+[
            f"오답 오늘 | {entry} | 7 | 계산 실수" for entry in entries])
        replies=study.record_batch(batch,self.schedule,self.state,day)
        self.assertEqual(len(replies),5)
        self.assertTrue(all("✅" in r for r in replies))
        self.assertEqual(study.stats(self.schedule,self.state,phase="집중복습")["actual"],240)
        self.assertEqual(len(self.state["wrong_notes"]),4)
        self.assertIn("오늘 과목",study.record_text("오답복습",self.schedule,self.state,day))
        self.assertIn("총 4문제",study.record_text("오답복습",self.schedule,self.state,day))
        next_day=day+dt.timedelta(days=2)
        message=study.make_message(self.schedule,self.state,next_day,EXAM)
        for entry in entries:
            self.assertIn(entry.replace(" | "," ")+" 7번",message)
        for entry in entries:
            self.assertIn("✅",study.record_text(f"오답재풀이 오늘 | {entry} | 7 | 정답",self.schedule,self.state,next_day))
        self.assertIn("⚠️",study.record_text("보충 오늘 30분",self.schedule,self.state,day))
        self.assertIn("⚠️",study.record_text("강의 오늘 | 1",self.schedule,self.state,day))
        self.assertIn("⚠️",study.record_text("오답 오늘 | 상법 | CH 02 | 7",self.schedule,self.state,day))
        self.assertEqual(study.stats(self.schedule,self.state)["actual"],240)
        self.assertNotIn("보충",self.state["catchup"])

    def test_v16_invalid_subject_time_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"schedule.csv"
            with (study.ROOT/"schedule.csv").open(encoding="utf-8-sig",newline="") as f:
                rows=list(csv.reader(f))
            idx=next(i for i,r in enumerate(rows) if r[0]==str(FIRST_REVIEW))
            rows[idx][3]=rows[idx][3].replace("세법학개론 25분:","세법학개론 26분:",1)
            with p.open("w",encoding="utf-8-sig",newline="") as f:
                csv.writer(f).writerows(rows)
            with self.assertRaises(ValueError):
                study.load_schedule(p)

    def test_v16_review_test_delivery_no_state_change(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);shutil.copy(study.ROOT/"schedule.csv",root)
            p=root/"progress.json";p.write_text('{"offset":3,"days":{},"other":"keep"}')
            original=p.read_bytes()
            calls=[]
            def mock(method,**data):
                calls.append((method,data));return {}
            for d,tag in ((FIRST_REVIEW,"전과목 집중복습"),(D("2027-04-23"),"최종 복습 전용")):
                study.run(args(test=True,test_date=str(d)),D("2026-12-29"),root,mock)
                self.assertIn(tag,calls[-1][1]["text"])
                self.assertNotIn("reply_markup",calls[-1][1])
            self.assertEqual(p.read_bytes(),original)

    def test_v17_weekly_subjects_and_memory_weights(self):
        for w in range(8):
            start=START+dt.timedelta(days=7*w)
            rows=[self.schedule[start+dt.timedelta(days=i)] for i in range(7)]
            self.assertEqual(sum(r["hours"] for r in rows),21)
            self.assertEqual(sum(r["hours"] for r in rows if r["subject"] in study.REVIEW_SUBJECTS[:3]),19)
            self.assertEqual(rows[-1]["subject"],"재정학")
            self.assertEqual(rows[-1]["hours"],2)
        for w in range(5):
            start=D("2027-03-01")+dt.timedelta(days=7*w)
            rows=[self.schedule[start+dt.timedelta(days=i)] for i in range(7)]
            self.assertEqual(sum(r["hours"] for r in rows),21)
            self.assertEqual([i for i,r in enumerate(rows) if "상법" in study.row_subjects(r)],[4,6])
            self.assertEqual([i for i,r in enumerate(rows) if "재정학" in study.row_subjects(r)],[4,6])
            self.assertEqual(rows[4]["subject_minutes"],{"재정학":90,"상법":90})
            self.assertEqual(rows[6]["subject_minutes"],{"재정학":60,"상법":60})
        self.assertIn("상법",study.row_subjects(self.schedule[D("2027-04-09")]))

    def test_v17_law_and_fiscal_mixed_input_and_sunday_scope(self):
        day=D("2027-03-05")
        msg=("기록 오늘 180분 1완료 2완료 3완료\n"
             "오답 오늘 | 하영태 상법 | 주주총회 | 3,7 | 개념 이해 부족\n"
             "오답 오늘 | 정병열 재정학연습 | CH 13 | 2")
        replies=study.record_batch(msg,self.schedule,self.state,day)
        self.assertEqual(len(replies),3)
        self.assertTrue(all("✅" in r for r in replies))
        self.assertEqual(study.stats(self.schedule,self.state)["actual"],180)
        self.assertIn("⚠️",study.record_text("오답 오늘 | 김재호 기출BEST | CH 02 | 7",self.schedule,self.state,day))
        self.assertIn("⚠️",study.record_text("보충 오늘 30분",self.schedule,self.state,day))
        sun=D("2027-03-07")
        self.assertIn("하영태 상법 주주총회 3번",study.make_message(self.schedule,self.state,sun,EXAM))
        self.assertIn("상법 | 60분",study.make_message(self.schedule,self.state,sun,EXAM))
        self.assertIn("재정학 | 60분",study.make_message(self.schedule,self.state,sun,EXAM))
        self.assertNotIn("신규 학습 금지",study.make_message(self.schedule,self.state,sun,EXAM))
        self.assertIn("✅",study.record_text("오답재풀이 오늘 | 하영태 상법 | 주주총회 | 3 | 정답",self.schedule,self.state,sun))
        self.assertIn("총 2문제",study.record_text("오답현황 상법",self.schedule,self.state,sun))
        self.assertEqual(study.allocation_for(self.schedule,self.state,sun),[])

    def test_v17_alert_time(self):
        for d in self.schedule:
            self.assertIn("18:00 알림",study.make_message(self.schedule,self.state,d,EXAM))

    def test_v15_batch_mixed_commands(self):
        message = (
            "기록 오늘 180분 1완료 2완료 3완료\n"
            "강의 오늘 | 1~5\n"
            "오답 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 3,7,12 | 계산 실수"
        )
        answers = study.record_batch(message, self.schedule, self.state, START)
        self.assertEqual(len(answers), 3)
        self.assertTrue(all("✅" in a for a in answers))
        self.assertEqual(self.state["records"][str(START)]["actual"], 180)
        self.assertEqual(study.lecture_completed(self.state, START), {1, 2, 3, 4, 5})
        self.assertEqual(len(self.state["wrong_notes"]), 3)
        self.assertIn("6~8강", study.make_message(
            self.schedule, self.state, D("2027-01-06"), EXAM))

    def test_v15_batch_blank_unknown_invalid_and_valid_lines(self):
        message = (
            " \n기록 오늘 180분 1완료 2완료 3완료\r\n\n"
            "잘못된 명령\n강의 오늘 | 999\n"
            "강의 오늘 | 1~5\n  "
        )
        answers = study.record_batch(message, self.schedule, self.state, START)
        self.assertEqual(len(answers), 4)
        self.assertIn("✅", answers[0])
        self.assertIn("2번째 줄", answers[1])
        self.assertIn("⚠️", answers[2])
        self.assertIn("✅", answers[3])
        self.assertEqual(self.state["lecture_log"][str(START)], [1, 2, 3, 4, 5])
        self.assertEqual(study.record_batch(" \n", self.schedule, self.state, START), [])
        self.assertEqual(study.record_batch(None, self.schedule, self.state, START), [])

    def test_v15_batch_retry_and_date_replacement(self):
        initial = (
            "오답 오늘 | 객관식세법1 | 법인세법 CH 02 | 3,7 | 계산 실수\n"
            "오답재풀이 오늘 | 객관식세법1 | 법인세법 CH 02 | 3,7 | 정답\n"
            "강의 오늘 | 1~5"
        )
        answers = study.record_batch(initial, self.schedule, self.state, START)
        self.assertEqual(len(answers), 3)
        self.assertTrue(all("✅" in a for a in answers))
        self.assertEqual(len(self.state["wrong_notes"]), 2)
        self.assertTrue(all(n["events"][str(START)]["result"] == "정답"
                            for n in self.state["wrong_notes"].values()))
        updated = study.record_batch(
            "강의 오늘 | 1,3~4", self.schedule, self.state, START)
        self.assertEqual(len(updated), 1)
        self.assertEqual(self.state["lecture_log"][str(START)], [1, 3, 4])
        self.assertEqual(study.record_batch(
            "인식하지 않는 메시지", self.schedule, self.state, START), [])

    def test_v15_batch_telegram_collection_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            shutil.copy(study.ROOT / "schedule.csv", root)
            p = root / "progress.json"
            study.save_state(p, {"offset": 0, "days": {}, "other": "keep"})
            calls = []
            stamp = int(dt.datetime(2027, 1, 4, 21, tzinfo=study.KST).timestamp())
            text = (
                "기록 오늘 180분 1완료 2완료 3완료\n"
                "강의 오늘 | 1~5\n"
                "오답 오늘 | 객관식세법1 | 부가가치세법 CH 02 | 3,7,12 | 계산 실수"
            )

            def mock(method, **data):
                calls.append((method, data))
                if method == "getUpdates":
                    return [{"update_id": 0, "message": {
                        "chat": {"id": "mock"}, "date": stamp, "text": text}}]
                return {}

            # Collected next day: 오늘 must use Telegram's original KST message date.
            study.run(args(collect=True), D("2027-01-05"), root, mock)
            saved = study.load_state(p)
            self.assertEqual(saved["offset"], 1)
            self.assertEqual(saved["other"], "keep")
            self.assertEqual(saved["records"][str(START)]["actual"], 180)
            self.assertEqual(saved["lecture_log"], {str(START): [1, 2, 3, 4, 5]})
            self.assertEqual(len(saved["wrong_notes"]), 3)
            replies = [data["text"] for method, data in calls if method == "sendMessage"]
            self.assertEqual(len(replies), 3)
            self.assertTrue(all("✅" in reply for reply in replies))

if __name__=="__main__":
    unittest.main()
