# 탐나워치 (TamnaWatch)

제주 지역화폐 '탐나는전' 담당 주무관을 위한 AI 에이전트입니다. 세 가지 일을 합니다.
- **적립 예산 소진 예측:** 적립 예산이 언제 바닥날지 예측합니다.
- **점검 우선순위 후보:** 일반 카드·관광객 소비로 설명되지 않는 급증 구역을 골라 줍니다.
- **도의회 답변서 초안:** 의원 질의에 필요한 통계와 답변서 초안을 만듭니다.

> 「제주 AI·빅데이터 활용 AI Agent 개발 챌린지」 출품작 · 기획서: [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md) · 구축방안: [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md)

## 진행 상황
| 단계 | 내용 | 상태 |
| :--- | :--- | :---: |
| 1 | 데이터 엔진(DuckDB), 시험용 데이터 생성기, 조회 잠금 | ✅ |
| 2 | 점검 후보 선별, 예산 예측, 의회 통계 | ⏳ |
| 3 | 에이전트(실행 계획·스스로 점검·숫자 대조), 화면 | ⏳ |

## 빠른 실행

```bash
./run.sh            # macOS / Linux
run.bat             # Windows (센터 PC)
```

1. 처음 실행하면 가상환경을 만들고 패키지를 설치합니다.
2. `data/raw/`에 원본이 없으면 **시험용 데이터**를 만들어 데이터베이스(`data/processed/tamna.duckdb`)를 생성합니다.
3. 마지막에 데이터 품질 요약을 출력합니다.

옵션은 `--source auto|raw|synthetic`입니다(기본 `auto`).

테스트 실행:
```bash
.venv/bin/python -m pytest -q
```

## 데이터

| 데이터 | 출처 | 반출 | 이 저장소에서 |
| :--- | :--- | :--- | :--- |
| 1-32 탐나는전 이용 현황 (`tb_local_currency`) | 제주빅데이터센터 | 불가 (가공 결과만) | 센터 PC의 `data/raw/`에만 둠 · git 제외 |
| 1-08 카드 이용 현황(읍면동)_v02 (`tb_bc_jeju_emd_v02`) | 제주빅데이터센터 | 불가 (가공 결과만) | 위와 같음 |
| 제주사랑상품권 가맹점 현황 | 제주데이터허브 (공개) | — | `data/public/` (형식 확인 후 연결) |
| 지역·업종 연결표 | 직접 작성 | — | `data/mapping/` |

### 센터 PC에서 원본으로 실행하기
1. 센터에서 두 테이블을 명세서 컬럼 그대로 CSV로 내려받습니다. 파일 이름은 `data/raw/tb_local_currency.csv`, `data/raw/tb_bc_jeju_emd_v02.csv`로 저장합니다.
2. 1-32의 읍면동이 행정동이면 `data/mapping/region_crosswalk.csv`(emd, city, bjd, weight)를 채웁니다. 없으면 이름이 같은 동만 자동으로 연결합니다.
3. 실제 업종명에 맞춰 `data/mapping/biz_crosswalk.csv`를 보완합니다.
4. `./run.sh --source raw`를 실행합니다. 출력되는 `biz_unlisted_share`, `region_unmatched_share`가 0에 가까워야 합니다.

### 시험용 데이터
- 명세서 v13과 같은 형식이며 시드가 고정되어 있어 재현할 수 있습니다(`python -m src.seeder`).
- **실제 제주 상황이 아닙니다.**
- 정답을 아는 이상 패턴 4건과 관광 성수기 정상 급증 2건을 심어 두었습니다. 위치는 `data/synthetic/labels.csv`에 있습니다.
- 금액 규모는 2024년 적립 예산(154억 원, 적립률 10%)에 맞췄습니다.

## 폴더
```text
src/
  config.py          경로·테이블 정의
  seeder.py          시험용 데이터 생성
  data_pipeline.py   적재·분석 뷰·품질 지표·CSV 추가
  agent/sql_guard.py 조회 잠금 (SELECT만, 허용 테이블만, 1만 행, 10초)
config/              선별 기준값, 적립률 정책 이력
data/mapping/        업종 연결표
tests/               자동 테스트
docs/                기획서·구축방안·확인 목록
```

## 제약사항
- 원본 데이터는 반출할 수 없어서, 센터 밖에서 보이는 결과는 모두 시험용 데이터 기준입니다.
- `config/policy_history.csv`의 2024년 12월 적립 중단·재개는 보도로 확인했습니다. 그 밖의 기간 적립률은 가정값입니다.
- 「제주데이터허브 데이터 목록」 등 대회 제공 자료는 외부 배포가 금지되어 있어 `.gitignore`로 제외했습니다.

## 사용 기술
Python 3.12 · DuckDB · pandas · NumPy · (예정) Streamlit · Plotly · Google Gemini(선택)
