# 세무사 학습 알림 v6 수정안

대상: kimchanggu-Karl81/popper의 main 브랜치. 기존 .github/workflows/tax-study-reminder.yml을 교체하고 ZIP 내 study.py, schedule.csv, tests/test_tax_study.py, README-tax-study.md를 추가한다. 기존 README.md, 다른 Workflow와 프로젝트 파일, 기존 progress.json, Secrets는 변경하지 않는다. 기존 Workflow와 동일한 경로를 사용하므로 새 study.yml은 만들지 않는다.

- GitHub 공개 main에서 확인한 기존 오류 원인: 인라인 Python이 index, 날짜, 요일, 시간, 과목, 단원, 학습방법, 학습목표의 8개 헤더를 요구하지만 v6은 날짜, 요일, 시간, 집중 학습 과목 및 진도의 4개 헤더를 사용한다. 기존 Secret의 실제 내용은 조회하지 않았다.
- 기존 전용 봇 Secret TAX_TELEGRAM_BOT_TOKEN과 TELEGRAM_CHAT_ID를 그대로 사용한다. TAX_STUDY_SCHEDULE Secret은 더 이상 읽지 않되 삭제하지 않는다.
- KST 19:00 예약 발송, 01:15 무음 완료 수집. Actions cron 지연 가능. 세법 152시간, 재무회계 36시간, 원가관리회계 36시간, 재정학 33시간. 2027-02-01~04-23 82일·257시간. 시험일 기본 04-24(가정). EXAM_DATE는 D-day만 변경하며 CSV 종료일은 변경하지 않는다.
- Actions > Tax Study Reminder > Run workflow 선택. test_date 비워도 시작일 전에는 첫날 일정으로 테스트 발송한다. 입력 시 CSV 내 날짜만 허용한다. 테스트는 완료 버튼·기록 변경·콜백 수집 없이 전송한다.
- 실제 알림의 완료 버튼은 다음 수집 시 progress.json에 반영된다. 기존 v6 형식(offset, days) 및 기타 최상위 필드를 보존한다. 형식이 다르면 자동 교체하지 않고 오류를 발생시킨다. 시험 이후 종료. 월간/주간 요약 유지. 기존 수동 야간 점검 메시지는 v6의 무음 수집으로 대체한다.
- 교재별 테마는 제공된 v6의 개념 기준이며 실제 2027년 교재의 문제번호나 공식 시험일 확인은 별도 필요.
- 로컬 검증: python -m py_compile study.py ; python study.py --validate ; python -m unittest discover -s tests -p 'test_tax_study.py' -v
- GitHub 인증 연결 후 기존 Actions의 다른 세무사 Workflow 활성 상태를 확인하고 해당 중복만 비활성화한다. 실제 Telegram 테스트와 Actions 실행 결과는 원격 확인 필요.
