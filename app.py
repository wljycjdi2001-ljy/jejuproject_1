"""TamnaWatch 화면: ① 데이터 올리기 → ② 자동 요약 → ③ 기능(보고서·급증 구역·예산) → 작업 종료(데이터 삭제).

실행: streamlit run app.py   (Windows는 run.bat, macOS는 run.sh)
"""
from __future__ import annotations

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

from src.config import get_paths
from src.data_pipeline import SchemaError, build_from_files, connect_readonly
from src import documents, reports, screening
from src.export_guard import APPLIED, SIMPLE, export_decision, is_masked, suppress
from src.session import CleanupError, new_session, purge_all

st.set_page_config(page_title="TamnaWatch", page_icon="📊", layout="wide",
                   initial_sidebar_state="collapsed")
RESULT_KEYS = ("con", "report", "screen", "demo")


# ---------------------------------------------------------------------------
# 작업 공간
def _session():
    if "sess" not in st.session_state:
        st.session_state.sess = new_session()
        st.session_state.built = None
    return st.session_state.sess


def _reset_results():
    con = st.session_state.pop("con", None)
    if con is not None:
        con.close()
    for k in RESULT_KEYS:
        st.session_state.pop(k, None)


def _end_session():
    _reset_results()
    sess = st.session_state.pop("sess", None)
    st.session_state.built = None
    try:
        if sess is not None:
            sess.close()
        left = purge_all()
        if left:
            raise CleanupError("일부 작업 폴더를 지우지 못했습니다. 프로그램을 닫은 뒤 직접 지워 주세요: "
                               + ", ".join(str(p) for p in left))
        st.session_state.flash = ("success", "작업을 마쳤습니다. 올린 데이터와 결과를 모두 지웠습니다.")
    except CleanupError as e:
        st.session_state.flash = ("error", str(e))


def _con():
    if "con" not in st.session_state:
        st.session_state.con = connect_readonly(db_path=_session().db)
    return st.session_state.con


def _q(sql: str) -> pd.DataFrame:
    return _con().execute(sql).df()


# ---------------------------------------------------------------------------
head, end_col = st.columns([5, 1])
with head:
    st.title("📊 TamnaWatch")
    st.caption("탐나는전·카드 CSV를 올리면 요약하고, 센터 반출 기준에 맞는 결과물로 만들어 드립니다.")
with end_col:
    st.write("")
    st.button("🧹 작업 종료", on_click=_end_session, type="primary", use_container_width=True,
              help="올린 데이터와 결과를 모두 지웁니다. 센터 규칙에 따라 퇴실 전에 꼭 눌러 주세요.")
    st.caption("퇴실 전 꼭 눌러 주세요")

if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)

sess = _session()

# ① 올리기 -------------------------------------------------------------------
st.header("① 데이터 올리기")
st.write("센터 화면에서 내려받은 **월별 CSV**를 한꺼번에 올려 주세요. "
         "탐나는전(1-32)과 카드 이용 현황(1-08)은 컬럼을 보고 자동으로 구분합니다.")

col_up, col_demo = st.columns([3, 1])
with col_up:
    uploaded = st.file_uploader("CSV 파일", type=["csv"], accept_multiple_files=True,
                                label_visibility="collapsed")
with col_demo:
    demo = st.button("시험용 데이터로 둘러보기", use_container_width=True,
                     help="실제 데이터와 형식이 같은 가상 데이터입니다. 결과 수치는 실제가 아닙니다.")

if uploaded and st.button("올린 파일로 시작", type="primary"):
    _reset_results()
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
            st.info(f"똑같은 파일 {skipped}개는 한 번만 넣었습니다.")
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

if demo:
    syn = get_paths().synthetic
    lc, bc = syn / "tb_local_currency.parquet", syn / "tb_bc_jeju_emd_v02.parquet"
    if not lc.exists():
        st.error("시험용 데이터가 없습니다. 먼저 `python -m src.seeder`를 실행해 주세요.")
    else:
        with st.spinner("시험용 데이터를 불러오는 중입니다 (약 10초)..."):
            _reset_results()
            st.session_state.built = build_from_files([lc], [bc], sess.db,
                                                      region_xwalk=syn / "region_crosswalk.csv",
                                                      source="synthetic")
            st.session_state.demo = True

if not st.session_state.get("built"):
    st.stop()

# ② 자동 요약 -----------------------------------------------------------------
st.header("② 자동 요약")
if st.session_state.get("demo"):
    st.warning("시험용(가상) 데이터입니다. 아래 수치는 실제 제주 데이터가 아닙니다.")

dq = dict(_q("SELECT metric, value FROM vw_data_quality").itertuples(index=False))


def _f(key, default=0.0):
    try:
        return float(dq.get(key) or default)
    except ValueError:
        return default


c1, c2, c3, c4 = st.columns(4)
def _ym(v):
    v = (v or "").replace("-", "")
    return f"{v[:4]}.{v[4:6]}" if len(v) >= 6 else "-"


c1.metric("탐나는전 기간", f"{_ym(dq.get('lc_date_min'))}~{_ym(dq.get('lc_date_max'))}")
c2.metric("탐나는전 개월 수", f"{int(_f('lc_months'))}개월")
c3.metric("카드(1-08) 기간", f"{_ym(dq.get('bc_ym_min'))}~{_ym(dq.get('bc_ym_max'))}")
c4.metric("카드와 비교 못 하는 업종", f"{_f('biz_noncomparable_share'):.1%}",
          help="1-08 카드 데이터에 없는 업종(귀금속점 등)의 결제액 비중")

checks = []
if _f("lc_excluded_rows"):
    checks.append(f"금액·건수가 0이거나 빈 행 {int(_f('lc_excluded_rows')):,}개는 계산에서 뺐습니다.")
if _f("bc_rows") > 0 and _f("region_unmatched_share") > 0.01:   # 지역 연결은 1-08과 비교할 때만 필요
    checks.append(f"지역 연결표에 없는 읍면동 결제액이 {_f('region_unmatched_share'):.1%}입니다.")
if _f("biz_unlisted_share") > 0.01:
    checks.append(f"업종 연결표에 없는 업종 결제액이 {_f('biz_unlisted_share'):.1%}입니다. 연결표 보완이 필요합니다.")
with st.expander("데이터 점검 결과", expanded=bool(checks)):
    for c in checks or ["특이 사항이 없습니다."]:
        st.write("• " + c)

# 월별 추이: 합계(단순집계) → 그림·보고서로만 반출 가능
monthly = _q("SELECT ym, SUM(amount) AS amount, SUM(cnt) AS cnt FROM vw_lc_daily GROUP BY ym ORDER BY ym")
masked, rep = suppress(monthly, ["cnt"], ["amount"])
left, right = st.columns([2, 1])
with left:
    st.subheader("월별 탐나는전 결제액")
    plot = monthly.assign(월=monthly["ym"].str[:4] + "." + monthly["ym"].str[4:],
                          결제액_억원=monthly["amount"] / 1e8)
    fig = px.bar(plot, x="월", y="결제액_억원", labels={"결제액_억원": "결제액(억 원)"})
    fig.update_xaxes(type="category")
    st.plotly_chart(fig, use_container_width=True)
    d = export_decision(SIMPLE, "png", "all", has_small_cells=rep.primary > 0)
    st.caption(("✅ 반출 가능: " if d.allowed else "⛔ 반출 불가: ") + d.reason)

with right:
    st.subheader("결제액 상위 읍면동")
    top = _q("""SELECT emd AS 읍면동, SUM(amount) AS amount, SUM(cnt) AS cnt
                FROM vw_lc_daily GROUP BY emd ORDER BY amount DESC LIMIT 10""")
    top_m, top_rep = suppress(top, ["cnt"], ["amount"])
    top_m["결제액(억 원)"] = [v if isinstance(v, str) else round(v / 1e8, 1) for v in top_m["amount"]]
    st.dataframe(top_m[["읍면동", "결제액(억 원)"]], hide_index=True, use_container_width=True)
    st.caption("센터 안 화면에서만 볼 수 있습니다. 합계 표는 CSV·엑셀로 반출할 수 없습니다.")

# ③ 무엇을 할까요? ------------------------------------------------------------
st.header("③ 무엇을 할까요?")
tab_report, tab_screen, tab_budget = st.tabs(["📝 현황 보고서", "🔎 급증 구역 확인", "⏱️ 예산 소진 계산"])

with tab_report:
    ms = reports.months(_con())
    a, b, c = st.columns([2, 2, 3])
    kind = a.selectbox("보고서 종류", list(reports.REPORTS), format_func=reports.REPORTS.get)
    area = None
    if kind == "area":
        area = b.selectbox("읍면동", reports.areas(_con()), help="결제액이 많은 순서입니다.")
    default_start = ms[max(0, len(ms) - 12)]
    start, end = c.select_slider("기간", options=ms, value=(default_start, ms[-1]),
                                 format_func=lambda v: f"{v[:4]}.{v[4:]}")
    if st.button("보고서 만들기", type="primary"):
        st.session_state.report = reports.build_report(_con(), kind, start, end, area)

    r = st.session_state.get("report")
    if r is not None:
        st.subheader(f"{r.title} ({r.period[0][:4]}.{r.period[0][4:]}~{r.period[1][:4]}.{r.period[1][4:]})")
        if r.all_masked:
            st.error("10 미만 칸이 많아 보여 줄 수 있는 결과가 없습니다. 기간을 늘리거나 더 넓은 지역으로 다시 만들어 주세요.")
        else:
            for line in r.bullets:
                st.write("• " + line)
            for n in r.notes:
                st.caption("🔒 " + n)
            shown = r.simple[~is_masked(r.simple["건수"])].copy()
            shown["월"] = shown["ym"].str[:4] + "." + shown["ym"].str[4:]
            shown["결제액(억 원)"] = shown["결제액"].astype(float) / 1e8
            g1, g2 = st.columns(2)
            with g1:
                fig = px.bar(shown, x="월", y="결제액(억 원)", color="구분", title="월별 결제액")
                fig.update_xaxes(type="category")
                st.plotly_chart(fig, use_container_width=True)
                d = export_decision(SIMPLE, "png", "emd")
                st.caption(("✅ " if d.allowed else "⛔ ") + d.reason + " (그래프 오른쪽 위 📷로 PNG 저장)")
            with g2:
                ap = r.applied[~is_masked(r.applied["비중(%)"])].copy()
                ap["월"] = ap["ym"].str[:4] + "." + ap["ym"].str[4:]
                ap["비중(%)"] = ap["비중(%)"].astype(float)
                fig2 = px.line(ap, x="월", y="비중(%)", color="구분", markers=True, title="월별 비중(%)")
                fig2.update_xaxes(type="category")
                st.plotly_chart(fig2, use_container_width=True)
                st.caption("✅ " + export_decision(APPLIED, "png", "emd").reason)
            with st.expander("비중·증감률 표 보기"):
                st.dataframe(r.applied.rename(columns={"ym": "월"}), hide_index=True, use_container_width=True)
            d1, d2 = st.columns(2)
            d1.download_button("📄 보고서 초안 받기 (Word)", documents.report_docx(r),
                               file_name=f"현황보고서_{r.kind}_{r.period[0]}_{r.period[1]}.docx",
                               use_container_width=True)
            d1.caption("✅ " + export_decision(SIMPLE, "report", "emd").reason)
            d2.download_button("📊 비중·증감률 표 받기 (엑셀)", documents.applied_xlsx(r),
                               file_name=f"비중증감률_{r.kind}_{r.period[0]}_{r.period[1]}.xlsx",
                               use_container_width=True)
            d2.caption("✅ " + export_decision(APPLIED, "xlsx", "emd").reason)

with tab_screen:
    st.write("탐나는전 결제가 **평소와 다르게 늘어난 구역**을 골라 이유와 함께 보여 줍니다. "
             "적발이 아니라 **현장 확인이 필요한 후보**입니다.")
    if st.button("확인이 필요한 구역 찾기", type="primary"):
        with st.spinner("일반 카드와 비교하고, 일별로 확인하는 중입니다..."):
            st.session_state.screen = screening.run(_con())
    res = st.session_state.get("screen")
    if res is not None:
        with st.expander("어떻게 골랐나요?", expanded=False):
            for line in res.steps:
                st.write("• " + line)
            st.caption("기준값은 config/detector.yaml에서 바꿀 수 있습니다.")
        for msg in res.skipped:
            st.warning("판단 불가: " + msg)
        if res.candidates.empty and res.skipped:
            st.info("데이터가 부족해 판단하지 못한 단계가 있습니다. 위 안내대로 파일을 더 올린 뒤 다시 실행해 주세요.")
        elif res.candidates.empty:
            st.success("확인이 필요한 구역이 없습니다.")
        else:
            st.subheader(f"확인이 필요한 구역 {len(res.candidates)}곳")
            for i, c in enumerate(res.candidates.itertuples(), 1):
                with st.container(border=True):
                    st.markdown(f"**{i}. {c.읍면동} · {c.업종}** — {c.기간}  \n"
                                f"<small>{c.구분}</small>", unsafe_allow_html=True)
                    st.write(c.이유)
            st.caption("⛔ 이 목록은 센터 안 화면에서만 볼 수 있습니다(세부 구역·결제 채널 정보 포함). "
                       "반출이 필요하면 읍면동 단위 증감률·순위로 요약해 신청하세요.")
        if not res.explained.empty:
            with st.expander(f"늘었지만 관광 수요로 설명되는 구역 {len(res.explained)}곳"):
                st.dataframe(res.explained, hide_index=True, use_container_width=True)
        if st.session_state.get("demo"):
            st.info("시험용 데이터에는 정답(일부러 심은 이상 패턴 4곳, 관광 성수기 정상 증가 2곳)이 있습니다. "
                    "실제 성능은 센터 실데이터로만 확인할 수 있습니다.")
with tab_budget:
    st.info("다음 단계에서 추가됩니다.")
