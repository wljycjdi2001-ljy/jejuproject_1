# 인수인계 — 다른 컴퓨터에서 이어서 작업하기 (2026-11-08 기준)

## 1. 저장소 상태
| 브랜치 | 내용 | 상태 |
| :--- | :--- | :--- |
| `docs/plan-v7.1` (PR #1) | 기획서·구현방안 v7.x | PR 열림, main에 미병합 |
| `feat/data-pipeline` | **기획서 최신본(v7.2) + 코드 전체** | GitHub에 올라가 있음 ← **여기서 이어서 작업** |

저장소는 비공개입니다. 팀원은 GitHub 저장소 설정에서 초대해야 접근할 수 있습니다.

## 2. 새 컴퓨터 준비 (30분)
### Windows (센터 PC와 같은 환경 — 권장)
1. Python 3.12 설치: https://www.python.org/downloads/ → 설치 화면에서 **"Add python.exe to PATH" 체크**
2. Git 설치: https://git-scm.com/download/win (기본값으로 설치)
3. 명령 프롬프트에서:
   ```bat
   git clone https://github.com/wljycjdi2001-ljy/jejuproject_1.git
   cd jejuproject_1
   git checkout feat/data-pipeline
   run.bat
   ```
   처음 실행은 패키지 설치 + 시험용 데이터 생성으로 수 분 걸립니다. 끝나면 브라우저에 화면이 열립니다.

### macOS
```bash
git clone https://github.com/wljycjdi2001-ljy/jejuproject_1.git && cd jejuproject_1
git checkout feat/data-pipeline
./run.sh
```
Python 3.12가 없으면 `brew install python@3.12` 또는 https://docs.astral.sh/uv/ 로 설치합니다.

### 시험 실행 확인
```bash
.venv/bin/python -m pytest -q        # Windows: .venv\Scripts\python -m pytest -q
```
71개가 모두 통과해야 정상입니다.

## 3. 지금까지 된 것
| 파일 | 하는 일 | 상태 |
| :--- | :--- | :---: |
| `app.py` | 화면: ① 데이터 올리기 → ② 자동 요약 → ③ 기능 탭 → 작업 종료(삭제) | ✅ 보고서 탭까지 |
| `src/reports.py` | 현황 보고서 4종(동네별·전통시장·동/읍/면·먹깨비): 월×구분 결제액 + 비중·전월 대비·순위, 가림 적용 | ✅ |
| `src/screening.py` | 급증 구역 확인: ④ 일반 카드와 비교(관광 수요 구분) + ⑤ 비교 불가 업종 일별 이상, 결제 채널 변화, 이유 문장 | ✅ |
| `src/budget.py` | 예산 소진 계산: 사용액·남은 예산, 작년 같은 요일 흐름×작년 대비 증감으로 소진일 3가지, 적립률별 비교, 기준일 뒤 데이터로 실제 소진일 검증 | ✅ |
| `src/charts.py` | 보고서·예산 그래프 그림(PNG) | ✅ |
| `src/agent/` | 에이전트: tools(도구 6종, AI용 요약은 비율·순위·날짜만), planner(AI 모드 Gemini 함수 호출·기본 모드·결과 점검), llm(키·호출 3회 제한·오류 안내), verifier(숫자 대조) | ✅ |
| `src/documents.py` | 보고서 초안(Word), 비중·증감률 표(엑셀 — 응용집계만) | ✅ |
| `src/seeder.py` | 명세서 형식의 시험용(가상) 데이터 + 정답이 있는 이상 패턴 | ✅ |
| `src/data_pipeline.py` | CSV 종류 판별·합치기·중복 제거·분석용 뷰·데이터 점검 | ✅ |
| `src/session.py` | 이용자별 작업 폴더, 종료 시 삭제 | ✅ |
| `src/export_guard.py` | 10 미만 가림(역산 방지 포함), 형식별 반출 판단 | ✅ |
| `src/agent/sql_guard.py` | 읽기 전용 조회만 허용 | ✅ |

## 4. 다음 작업 순서
1. ~~📝 현황 보고서~~ ✅ 완료. 남은 보완: Word 안에 그래프 그림 넣기(현재는 화면에서 📷로 PNG 저장), 동네별 현황에 1-08 관광객 비중 추가.
2. ~~🔎 급증 구역 확인~~ ✅ 완료. 시험용 데이터 정답 4곳 모두 찾음, 관광 성수기 2곳은 고르지 않음(`tests/test_screening.py`). 단, 정답을 우리가 심었으므로 **실제 성능은 센터 실데이터로만** 말할 수 있다. 남은 보완: 반출용 읍면동 단위 요약표.
3. ~~⏱️ 예산 소진 계산~~ ✅ 완료. 센터에서 2024.06.30·11.30 기준(예산 154억, 적립률 10%)으로 실제 중단일(12.12)과 비교해 검증할 것. 남은 보완: 예산 보고서(Word).
4. ~~AI 에이전트~~ ✅ 완료. AI 모드 실제 확인(2026.11.09): gemini-3.8-flash, 생각 수준 LOW에서 대표 질문 8개 도구 선택 8/8·숫자 대조 8/8·평균 7.5초 (`python -m eval.eval_agent`). gemini-2.5-flash는 신규 사용자에게 제공 중단되어 3.8 → 3.7 → 3.5 순서로 자동 선택.
5. 센터 방문(11/10~11 확인, 11/13 실데이터 실행·반출 신청) → 기획서 PDF(11/18) → 제출(11/19).

자세한 설계는 `docs/IMPLEMENTATION_PLAN.md`, 대회 규칙은 `docs/CONTEST_QA.md`, 남은 확인 항목은 `docs/CHECKLIST.md`.

## 5. 반드시 지킬 것
- **「제주데이터허브 데이터 목록」 파일은 GitHub·외부에 올리지 않는다** (`.gitignore` 처리됨).
- **API 키는 채팅·코드에 쓰지 않고 `.env`에만** 넣는다 (`.env.example` 참고, `.env`는 올라가지 않음).
- **센터 실데이터와 그 결과는 센터 밖으로 가져오지 않는다.** 반출 승인된 결과물만 사용.
- 원칙: **직관적으로, 실무에서 실제로 쓰이게, 불확실한 기능·주장은 넣지 않는다.**
