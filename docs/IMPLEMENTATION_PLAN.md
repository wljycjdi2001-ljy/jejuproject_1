# 🛠️ 탐나워치 (TamnaWatch) 시스템 상세 구축방안 v7.1

> **목표 환경:** 제주빅데이터센터 분석 PC (`Intel i7-8700 / GTX 1060 / 32GB RAM`, 폐쇄망) 및 일반 인터넷 환경
> **데이터 규격:** 제주빅데이터센터 데이터명세서 v12 (2026.1.28)
> **설계 원칙:** ① 숫자는 SQL 집계에서만 ② 외부 AI 없이도 전 기능 동작 ③ 운영 데이터로 입력만 바꾸면 그대로 동작

---

## 1. 시스템 구조

```mermaid
flowchart TD
    subgraph L1 ["1. 데이터 계층 (DuckDB, 읽기 전용)"]
        DB1[("1-32 탐나는전")]
        DB2[("1-08 비씨카드 읍면동")]
        MAP[("지역·업종 연결표")]
        CSV[("추가 CSV<br>(같은 형식)")]
        Guard["🔒 조회 잠금<br>SELECT만 · 허용 목록 · 1만 행 · 10초"]
        DB1 & DB2 & MAP & CSV --> Guard
    end

    subgraph L2 ["2. 에이전트"]
        Planner["🧭 실행 계획"]
        Tools["🛠️ 도구 6종"]
        Check{"🔍 스스로 점검"}
        Planner --> Tools --> Check
        Check -- "조건 바꿔 재실행" --> Tools
        Guard <--> Tools
    end

    subgraph L3 ["3. 출력"]
        Bus["📦 표준 JSON 결과"]
        Writer["✍️ 문장 작성<br>Gemini 또는 양식"]
        Verify["✅ 숫자 대조"]
        Check --> Bus --> Writer --> Verify
    end

    UI["🏛️ Streamlit 실무자 화면<br>+ 실행 과정 보기 + docx/xlsx 내려받기"]
    Verify --> UI
```

---

## 2. 데이터 설계 (`src/data_pipeline.py`)

### 2.1 원본 테이블

| 구분 | 테이블명 | 컬럼 (개수) | 단위 |
| :--- | :--- | :--- | :--- |
| 1-32 | `tb_local_currency` | `pt_year`, `pt_month`(`'01'`), `base_ymd`, `zip_code`, `card_cd`, `card_nm`, `biz_cd`, `biz_nm`, `induty`, `amount`, `cnt`, `emd`, `mrkt_nm` (13) | 일 × 우편번호 × 매입사 × 업종 |
| 1-08 | `tb_bc_jeju_emd_v02` | `base_year_month`, `pt_year`, `pt_month`(`'1'`), `dstrct_se`, `city`, `area_type`, `bjd`, `biz_cd`, `biz_nm`, `user_type`, `tour_type`, `age`, `sex`, `user_cnt`, `use_cnt`, `use_amt` (16) | 월 × 법정동 × 업종 × 이용자 속성 |

### 2.2 정리된 뷰
| 뷰 | 내용 |
| :--- | :--- |
| `vw_lc_daily` | 1-32 정리: 월 표기 통일(`LPAD(TRIM(pt_month),2,'0')`), `cnt <= 0`·음수 금액 제외, 건당 단가 |
| `vw_lc_monthly_area` | 1-32를 **월 × 법정동 × 42업종**으로 다시 집계 → 1-08과 같은 단위 |
| `vw_bc_monthly_area` | 1-08 월 × 법정동 × 업종, 관광객 이용액·비중 포함 |
| `vw_crosswalk_region` | 행정동 ↔ 법정동 연결 (N:M이면 가맹점 수 비례 배분) |
| `vw_crosswalk_biz` | 1-32 세부업종 → 1-08 42개 업종 |
| `vw_data_quality` | 연결 실패율, 제외 행 수 → 화면과 결과 설명자료에 표시 |

### 2.3 추가 CSV 입력
- 1-32와 같은 컬럼의 CSV를 화면에서 올리면 `vw_lc_daily`에 합쳐 분석합니다. 당월 데이터나 운영 데이터로 교체하는 경로입니다.
- 컬럼 이름과 형식을 검사하고, 맞지 않으면 어느 컬럼이 문제인지 알려 줍니다.

### 2.4 시험용 데이터 생성기 (`src/seeder.py`)
- 실제 데이터가 없을 때 같은 형식으로 생성합니다. 랜덤 시드는 고정합니다.
- **정답 위치를 아는 이상 패턴을 심습니다:** 단가 급등, 결제 채널 비중 급변, 관광 수요 없는 급증. 대조군으로 **관광 성수기의 정상 급증**도 심습니다. 정답은 `data/synthetic/labels.csv`에 저장합니다.
- 시험용 데이터로 실행 중이면 화면 상단에 항상 표시합니다.

---

## 3. 핵심 알고리즘

### 3.1 점검 우선순위 후보 (`src/fraud_detector.py`)

**도구 ② 일반 카드와 비교 (`compare_with_card`)** — 월 × 법정동 × 업종
- 증감률: 이번 달 금액 ÷ 직전 6개월 중앙값을 로그로 계산합니다. 탐나는전($g^{LC}$)과 비씨카드($g^{BC}$) 각각 계산합니다.
- 차이 $d = g^{LC} - g^{BC}$ 를 전체 구역에서 비교해, 중앙값 기준 표준화 점수(robust Z, $\frac{d - \text{median}}{1.4826 \cdot \text{MAD}}$)가 3을 넘는 구역을 고릅니다.
- **관광 수요 확인:** 같은 구역의 관광객 이용액 증가율이 탐나는전 증가율의 절반 이상이면 "관광 수요로 설명 가능"으로 표시하고 순위를 내립니다.

**도구 ③ 일별 이상 확인 (`check_daily`)** — 고른 구역 안의 우편번호 × 업종 × 매입사
| 지표 | 계산 | 기준 |
| :--- | :--- | :--- |
| 단가 급등 | 같은 업종 안에서 건당 단가(로그)의 robust Z | > 3.5 |
| 결제 채널 비중 급변 | 매입사별 결제 비중이 평소(직전 28일)와 비교해 가장 크게 변한 폭(%p) | > 30%p |
| 결제액 급증 | 하루 결제액 ÷ 직전 28일 중앙값 | > 5배 (최소 금액 조건 포함) |

- 종합 점수 = 지표별 순위(백분위)의 평균. 기준값은 `config/detector.yaml`에 두고 **화면에 노출하지 않습니다.**
- 특정 매입사를 미리 의심하지 않고, **평소와 비교해 변했는지**만 봅니다.
- 결과마다 `이유` 문장을 만듭니다(예: "탐나는전 평소 대비 6.2배, 비씨카드 변화 없음, 관광 소비 변화 없음, 건당 단가 급등").

### 3.2 예산 예측 (`src/budget_simulator.py`)
- 일 소진액: $S_d = \sum \text{amount}_d \times r_d \times e$
  - $r_d$: 그날의 적립률 (`config/policy_history.csv`, 출처 표기)
  - $e$: 적립 대상 비율 (연매출 10억 원 이하 가맹점 결제 등). 데이터로 구분할 수 없으면 입력값으로 받습니다.
- 예측: 요일·월초·명절 효과를 반영한 일별 예측을 반복 시뮬레이션해, 10%/50%/90% 지점을 **빠름·보통·느림** 소진일로 냅니다.
- 조정안 비교: 적립률 변경, 1인 한도 변경(가정값 기반), 착한가격업소 별도 적립률.
- **백테스트:** 2024.12.12 중단에 대해 11/30까지의 데이터로 예측 → 실제와의 차이(일). 2026년 데이터가 있으면 2026.07.13도 수행.

### 3.3 의회 통계 (`src/report_generator.py`)
- 단골 질의 3종: ① 전통시장(`mrkt_nm`) 유입 비중 ② 제주시 동지역 대 읍·면(`emd`) 균형 ③ 공공배달앱 실적(명세서상 구분 방법 확인 후 `card_nm` 등 사용)
- 출력: CSV 통계표 + 개조식 공문서 양식 답변서(docx, 한글 붙여넣기용 텍스트), "AI 작성 초안 — 검토 필요" 문구 포함

---

## 4. 에이전트 (`src/agent/`)

### 4.1 실행 계획 (`planner.py`)
- 기능별 **기본 실행 계획(playbook)** 을 정의합니다. 예: 점검 후보 = ② → ③ → ⑥
- AI 모드: Gemini의 도구 호출(function calling)로 자유 질문에 맞는 도구와 조건을 고릅니다. 프롬프트에 기본 실행 계획을 함께 넣어 순서를 안정시킵니다.
- 기본 모드: 버튼으로 고른 기능의 실행 계획을 그대로 실행합니다.
- 한 요청에 최대 8단계. 모든 단계는 `run_log`에 기록되어 화면의 "실행 과정 보기"에 나옵니다.

### 4.2 스스로 점검 (`checker.py`)
| 상황 | 행동 |
| :--- | :--- |
| 후보 0건 | 기준을 한 단계 낮춰 1회 재실행, 그래도 없으면 "해당 없음" |
| 후보 30건 초과 | 상위 10건만 남기고 나머지 개수 보고 |
| 연결 실패율 > 20% | 결과에 경고 문구 |
| SQL 오류 | (AI 모드) 오류 내용을 돌려주고 1회 재작성, 실패 시 중단 |

### 4.3 조회 잠금 (`sql_guard.py`)
- DuckDB `read_only=True` 연결 + 구문 검사(SELECT·WITH만, 여러 문장 차단)
- 허용 테이블·뷰 목록, 자동 `LIMIT 10000`, 10초 제한

### 4.4 문장 작성 (`writer.py`)
- `GeminiWriter`(AI 모드)와 `TemplateWriter`(기본 모드) 두 가지. 시작할 때 사용 가능 여부를 확인해 자동 선택합니다.
- 외부 전송 필터: 우편번호 앞 3자리만, 원본 행 차단, 보낸 내용을 로컬 로그에 기록.

### 4.5 숫자 대조 (`verifier.py`)
- 초안 속 숫자(금액·비율·건수·날짜)를 뽑아 JSON 값과 대조합니다(반올림 허용).
- 다르면 1회 다시 쓰고, 그래도 다르면 **양식 문장으로 대체**하고 기록합니다.

### 4.6 프롬프트 (`prompts/`)
| 파일 | 내용 |
| :--- | :--- |
| `system.md` | 역할, 금지사항(단정 표현, 숫자 지어내기), 공문서 문체 |
| `planner.md` | 기능별 실행 계획, 도구 설명 |
| `doc_*.md` | 결재 보고서·점검 계획·답변서 양식 |

---

## 5. 검증 실험 (`eval/`)
| 스크립트 | 측정 |
| :--- | :--- |
| `eval_detector.py` | 심은 패턴 탐지율, 관광 성수기 대조군 오탐률, 일반 카드 비교로 제외된 비율 |
| `eval_backtest.py` | 2024.12 (및 2026.07) 소진일 예측 오차 |
| `eval_numbers.py` | 생성 문서 30건 숫자 불일치율 |
| `eval_agent.py` | 대표 질문 20개의 도구 선택 정답률 (AI 모드) |

---

## 6. 센터 PC 실행
- DuckDB 인메모리, 목표 메모리 2GB 안팎. GPU 미사용.
- 필수 패키지: `duckdb`, `streamlit`, `plotly`, `pandas`, `numpy`, `pyyaml`, `openpyxl`, `python-docx` / 선택: `google-genai`
- 인터넷 없이 설치할 수 있도록 패키지 설치 파일 묶음(`vendor/`)을 함께 제출합니다.

---

## 7. 폴더 구조

```text
jejuproject_1/
├── README.md                 # 1분 요약, 화면 캡처, 원클릭 실행, 제약사항
├── requirements.txt          # 버전 고정
├── .env.example              # GEMINI_API_KEY (없어도 실행됨)
├── run.sh / run.bat          # 원클릭 실행
├── config/
│   ├── detector.yaml         # 선별 기준값 (비공개 운영)
│   └── policy_history.csv    # 적립률·한도 변화 (출처 표기)
├── data/
│   ├── raw/                  # 1-32, 1-08 원본 (제출물 미포함)
│   ├── mapping/              # 지역·업종 연결표
│   └── synthetic/            # 시험용 데이터와 정답
├── src/
│   ├── data_pipeline.py
│   ├── seeder.py
│   ├── fraud_detector.py
│   ├── budget_simulator.py
│   ├── report_generator.py
│   └── agent/
│       ├── planner.py
│       ├── checker.py
│       ├── sql_guard.py
│       ├── writer.py
│       ├── verifier.py
│       └── tools.py          # 도구 6종 등록
├── prompts/
├── eval/
├── app.py                    # Streamlit 실무자 화면
└── docs/
    ├── MASTER_PLAN.md        # 기획서 원본
    ├── IMPLEMENTATION_PLAN.md
    ├── DATA_SPEC.md          # 데이터 활용 명세
    ├── USER_MANUAL.md        # 사용자 매뉴얼, 오류·제약사항
    └── RESULTS.md            # 결과 설명자료
```
