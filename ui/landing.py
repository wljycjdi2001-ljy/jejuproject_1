"""처음 화면: 데이터 고르기 (내 파일 / 시험용 / 공개 실데이터)."""
from __future__ import annotations

import duckdb
import streamlit as st

from src import public_data
from src.config import get_paths
from src.data_pipeline import SchemaError, build_from_files

from . import state

FILE_HELP = (
    "- **탐나는전 이용 현황 (1-32)**: 센터 데이터 화면에서 표를 고르고 기간을 한 달씩 지정해 CSV로 받습니다.\n"
    "- **카드 이용 현황(읍면동)_v02 (1-08)**: 같은 방법으로 받습니다. 있으면 '일반 카드와 비교'가 가능해집니다.\n"
    "- 읍면동은 지정하지 말고 **전체**, 컬럼도 **전체**로 받으세요. 파일 이름은 바꾸지 않아도 됩니다.\n"
    "- 여러 달이 필요하면 센터 운영자에게 미리 내려받기를 요청할 수 있습니다.")


def start_upload(uploaded) -> None:
    sess = state.session()
    state.claim()
    state.reset_results()
    sess.clear_uploads()          # 화면의 업로드 목록과 폴더 내용을 똑같이 맞춘다(뺀 파일은 남지 않음)
    skipped = 0
    try:
        for f in uploaded:
            if sess.save_upload(f.name, f.getvalue()) is None:
                skipped += 1
        with st.spinner("파일을 확인하고 합치는 중입니다..."):
            st.session_state.built = sess.build()
            st.session_state.demo = False
        if skipped:
            st.session_state.flash = ("info", f"똑같은 파일 {skipped}개는 한 번만 넣었습니다.")
        st.rerun()
    except (SchemaError, ValueError) as e:
        sess.clear_uploads()
        st.session_state.built = None
        st.error(f"{e}\n\n문제가 있는 파일을 목록에서 빼고 다시 [올린 파일로 시작]을 눌러 주세요.")
    except duckdb.Error as e:
        sess.clear_uploads()
        st.session_state.built = None
        st.error("파일 안의 값 형식이 센터 데이터와 다릅니다(예: 금액에 쉼표, 날짜에 '-'). "
                 "센터 화면에서 받은 CSV를 고치지 말고 그대로 올려 주세요.")
        with st.expander("자세한 오류 (센터 담당자용)"):
            st.code(str(e)[:800])


def start_demo() -> None:
    syn = get_paths().synthetic
    lc, bc = syn / "tb_local_currency.parquet", syn / "tb_bc_jeju_emd_v02.parquet"
    if not lc.exists():
        st.error("시험용 데이터가 없습니다. 먼저 `python -m src.seeder`를 실행해 주세요.")
        return
    with st.spinner("시험용 데이터를 불러오는 중입니다 (약 10초)..."):
        state.claim()
        state.reset_results()
        st.session_state.built = build_from_files([lc], [bc], state.session().db,
                                                  region_xwalk=syn / "region_crosswalk.csv", source="synthetic")
        st.session_state.demo = True
    st.rerun()


def upload_box(key: str = "up") -> None:
    """파일 올리기 칸 + [올린 파일로 시작]. 처음 화면과 '다른 파일로 다시 시작'에서 함께 쓴다."""
    uploaded = st.file_uploader("CSV 파일", type=["csv"], accept_multiple_files=True,
                                label_visibility="collapsed", key=f"{key}_files")
    if st.button("올린 파일로 시작", type="primary", use_container_width=True, disabled=not uploaded,
                 key=f"{key}_start"):
        start_upload(uploaded)


def render() -> None:
    st.markdown("<div class='tw-steps'>① 데이터 고르기 → ② 한 장 브리핑 보기 → ③ 종합 보고서 받기</div>",
                unsafe_allow_html=True)
    st.markdown("#### 어떤 데이터로 시작할까요?")
    c1, c2, c3 = st.columns([1.35, 1, 1])
    with c1.container(border=True):
        st.markdown("<div class='tw-feature-title'>📁 내 파일로 시작</div>", unsafe_allow_html=True)
        st.caption("센터에서 내려받은 **월별 CSV**를 한꺼번에 올리세요. 탐나는전·카드 파일은 자동으로 구분합니다.")
        upload_box("land")
        with st.expander("어떤 파일을 올리나요?"):
            st.markdown(FILE_HELP)
    with c2.container(border=True):
        st.markdown("<div class='tw-feature-title'>🧪 시험용 데이터로 둘러보기</div>", unsafe_allow_html=True)
        st.caption("센터 데이터와 형식이 같은 가상 데이터로 모든 기능을 미리 써 봅니다. **수치는 실제가 아닙니다.**")
        if st.button("시험용 데이터로 둘러보기", use_container_width=True):
            start_demo()
    with c3.container(border=True):
        st.markdown("<div class='tw-feature-title'>📂 공개 실데이터로 보기</div>", unsafe_allow_html=True)
        if public_data.available():
            st.caption("제주데이터허브 「업종별 성별 카드 이용 정보」(제공: 제주빅데이터센터, 2018.01~2025.06)로 "
                       "도민·도외 내국인·외국인·법인 카드 소비 보고서를 만듭니다.")
            if st.button("공개 데이터로 시작", use_container_width=True):
                state.claim()
                st.session_state.hub_only = True
                st.rerun()
        else:
            st.caption("공개 데이터 파일(data/public)이 없습니다.")

    st.markdown("#### 무엇을 받나요?")
    st.markdown("데이터를 고르면 **한 화면**에 세 가지 결과가 바로 나옵니다. 지역·기간은 한 번만 고르면 됩니다.")
    g1, g2, g3 = st.columns(3)
    g1.markdown("**① 이용 현황** — 결제가 얼마나, 어디서 쓰였나 (동네·전통시장·배달앱별)")
    g2.markdown("**② 확인 필요 구역** — 평소보다 결제가 크게 늘어난 곳과 고른 이유 (부정 여부 판단 아님)")
    g3.markdown("**③ 예산 소진 전망** — 이대로 가면 적립 예산이 언제 바닥나나, 적립률을 바꾸면 어떻게 되나")
    st.caption("📄 세 가지를 묶은 **종합 보고서(Word)** 한 개와, 부분별 그래프(PNG)·비중표(엑셀)를 받을 수 있습니다.")
    st.caption("🔒 올린 데이터는 이 PC 안에서만 계산하고, [🧹 작업 종료]를 누르면 모두 지웁니다. "
               "결과물은 센터 반출 기준(10 미만 가림, 합계는 그림·보고서로만)에 맞춰 만듭니다.")
