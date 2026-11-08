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
from src import charts, documents, reports, screening
from src.export_guard import APPLIED, SIMPLE, export_decision, is_masked, suppress
from src.session import CleanupError, new_session, purge_all

st.set_page_config(page_title="TamnaWatch", page_icon="📊", layout="wide",
                   initial_sidebar_state="collapsed")
RESULT_KEYS = ("con", "report", "screen", "demo", "r_kind", "r_area", "period_value", "feature")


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
st.markdown("<style>.block-container{padding-top:2rem;max-width:1400px}</style>", unsafe_allow_html=True)
head, end_col = st.columns([5, 1], vertical_alignment="center")
with head:
    st.markdown("### 📊 TamnaWatch")
    st.caption("탐나는전·카드 CSV를 올리면 요약하고, 센터 반출 기준에 맞는 결과물로 만들어 드립니다.")
with end_col:
    st.button("🧹 작업 종료 (데이터 삭제)", on_click=_end_session, use_container_width=True,
              help="올린 데이터와 결과를 모두 지웁니다. 센터 규칙에 따라 퇴실 전에 꼭 눌러 주세요.")

if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)

sess = _session()

# ---------------------------------------------------------------------------
FEATURES = ["📝 현황 보고서", "🔎 급증 구역 확인", "⏱️ 예산 소진 계산"]
PALETTE = ["#1F6F8B", "#E07A5F", "#3D9970", "#F2B134", "#8E6C8A", "#4F86C6", "#B5654B", "#6B8F71"]
GREY = "#C9CED6"


def _step(n: str, title: str):
    st.markdown(f"#### {n} {title}")


def _colors(cats) -> dict:
    """'기타'류는 회색, 나머지는 차분한 색 순서대로."""
    out, i = {}, 0
    for c in cats:
        if c in reports.RESIDUAL:
            out[c] = GREY
        else:
            out[c] = PALETTE[i % len(PALETTE)]
            i += 1
    return out


def _style(fig, height=340):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=10), legend_title_text="",
                      legend=dict(orientation="h", y=-0.25), plot_bgcolor="white")
    fig.update_xaxes(type="category", title_text="")
    fig.update_yaxes(gridcolor="#EEF1F4")
    return fig


def _card(col, label, value, sub=""):
    with col.container(border=True):
        st.caption(label)
        st.markdown(f"<div style='font-size:1.9rem;font-weight:700;line-height:1.2'>{value}</div>",
                    unsafe_allow_html=True)
        st.caption(sub or " ")


def _default_period(ms):
    return (ms[max(0, len(ms) - 12)], ms[-1])


def _suggest_report(kind, area=None):
    ms = reports.months(_con())
    st.session_state.feature = FEATURES[0]
    st.session_state.r_kind = kind
    if area:
        st.session_state.r_area = area
    start, end = st.session_state.get("period_value") or _default_period(ms)
    st.session_state.report = reports.build_report(_con(), kind, start, end, area)


def _suggest_screen():
    st.session_state.feature = FEATURES[1]
    st.session_state.screen = screening.run(_con())


# ① 올리기 -------------------------------------------------------------------
built = bool(st.session_state.get("built"))
_step("①", "데이터 올리기")
if built:
    src_note = "시험용(가상) 데이터" if st.session_state.get("demo") else f"올린 파일 {len(sess.files())}개"
    st.success(f"✓ {src_note}를 불러왔습니다. 아래에서 요약을 확인하고 할 일을 고르세요.")
box = st.expander("다른 파일로 다시 시작", expanded=False) if built else st.container()
with box:
    st.write("센터 화면에서 내려받은 **월별 CSV**를 한꺼번에 끌어다 놓으세요. "
             "탐나는전·카드 이용 현황 파일은 자동으로 구분합니다.")
    col_up, col_demo = st.columns([3, 1])
    with col_up:
        uploaded = st.file_uploader("CSV 파일", type=["csv"], accept_multiple_files=True,
                                    label_visibility="collapsed")
    with col_demo:
        demo = st.button("시험용 데이터로 둘러보기", use_container_width=True,
                         help="실제 데이터와 형식이 같은 가상 데이터입니다. 결과 수치는 실제가 아닙니다.")
    start_upload = bool(uploaded) and st.button("올린 파일로 시작", type="primary")

if start_upload:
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
        st.rerun()

if not st.session_state.get("built"):
    st.stop()

# ② 자동 요약 -----------------------------------------------------------------
_step("②", "한눈에 보기")
if st.session_state.get("demo"):
    st.warning("시험용(가상) 데이터입니다. 아래 수치는 실제 제주 데이터가 아닙니다.")

dq = dict(_q("SELECT metric, value FROM vw_data_quality").itertuples(index=False))


def _f(key, default=0.0):
    try:
        return float(dq.get(key) or default)
    except ValueError:
        return default


def _ym(v):
    v = (v or "").replace("-", "")
    return f"{v[:4]}.{v[4:6]}" if len(v) >= 6 else "-"


monthly = _q("SELECT ym, SUM(amount) AS amount, SUM(cnt) AS cnt FROM vw_lc_daily GROUP BY ym ORDER BY ym")
bc_months = int(_q("SELECT count(DISTINCT ym) n FROM vw_bc_monthly_area")["n"][0])
c1, c2, c3, c4 = st.columns(4)
_card(c1, "탐나는전 데이터", f"{int(_f('lc_months'))}개월",
      f"{_ym(dq.get('lc_date_min'))} ~ {_ym(dq.get('lc_date_max'))}")
_card(c2, "카드 이용 현황 데이터", f"{bc_months}개월" if bc_months else "없음",
      f"{_ym(dq.get('bc_ym_min'))} ~ {_ym(dq.get('bc_ym_max'))}" if bc_months
      else "올리면 '일반 카드와 비교'가 가능합니다")
_card(c3, "탐나는전 결제액(전체 기간)", f"{monthly['amount'].sum() / 1e8:,.0f}억 원",
      f"월평균 {monthly['amount'].mean() / 1e8:,.0f}억 원")
_card(c4, "일반 카드와 비교 가능한 업종", f"{1 - _f('biz_noncomparable_share'):.0%}",
      "결제액 기준. 나머지(귀금속점 등)는 일별 확인으로 봅니다")

checks = []
if _f("lc_excluded_rows"):
    checks.append(f"금액·건수가 0이거나 빈 행 {int(_f('lc_excluded_rows')):,}개는 계산에서 뺐습니다.")
if bc_months and _f("region_unmatched_share") > 0.01:   # 지역 연결은 1-08과 비교할 때만 필요
    checks.append(f"지역 연결표에 없는 읍면동 결제액이 {_f('region_unmatched_share'):.1%}입니다.")
if _f("biz_unlisted_share") > 0.01:
    checks.append(f"업종 연결표에 없는 업종 결제액이 {_f('biz_unlisted_share'):.1%}입니다. 연결표 보완이 필요합니다.")
if checks:
    with st.expander(f"⚠️ 데이터 점검: 확인할 것 {len(checks)}건", expanded=True):
        for c in checks:
            st.write("• " + c)

left, right = st.columns([2, 1])
with left:
    plot = monthly.assign(월=monthly["ym"].str[:4] + "." + monthly["ym"].str[4:],
                          결제액=monthly["amount"] / 1e8)
    fig = px.bar(plot, x="월", y="결제액", title="월별 탐나는전 결제액 (억 원)",
                 color_discrete_sequence=[PALETTE[0]])
    st.plotly_chart(_style(fig, 320), use_container_width=True)
with right:
    top = _q("""SELECT emd AS 읍면동, SUM(amount) AS amount, SUM(cnt) AS cnt
                FROM vw_lc_daily GROUP BY emd ORDER BY amount DESC LIMIT 8""")
    top_m, _ = suppress(top, ["cnt"], ["amount"])
    top_m["결제액(억 원)"] = [v if isinstance(v, str) else round(v / 1e8, 1) for v in top_m["amount"]]
    st.markdown("**결제액 상위 읍면동**")
    st.dataframe(top_m[["읍면동", "결제액(억 원)"]], hide_index=True, use_container_width=True, height=300)
st.caption("🔒 이 요약은 센터 안 화면 확인용입니다. 반출할 결과물은 ③에서 받으세요.")

top_area = top["읍면동"].iloc[0] if not top.empty else None
st.markdown("**이 데이터로 바로 해 볼 수 있는 일**")
s1, s2, s3 = st.columns(3)
if top_area:
    s1.button(f"📝 {top_area} 업종별 현황 보기", use_container_width=True,
              on_click=_suggest_report, args=("area", top_area))
s2.button("📝 전통시장 결제 비중 추이 보기", use_container_width=True,
          on_click=_suggest_report, args=("market",))
s3.button("🔎 확인이 필요한 구역 찾기", use_container_width=True, on_click=_suggest_screen)

# ③ 무엇을 할까요? ------------------------------------------------------------
st.divider()
_step("③", "무엇을 할까요?")
st.session_state.setdefault("feature", FEATURES[0])
feature = st.segmented_control("기능", FEATURES, key="feature", label_visibility="collapsed") or FEATURES[0]

if feature == FEATURES[0]:
    ms = reports.months(_con())
    a, b, c, go = st.columns([2, 2, 3, 1.2], vertical_alignment="bottom")
    kind = a.selectbox("보고서 종류", list(reports.REPORTS), format_func=reports.REPORTS.get, key="r_kind")
    area = None
    if kind == "area":
        area = b.selectbox("읍면동", reports.areas(_con()), key="r_area", help="결제액이 많은 순서입니다.")
    pv = st.session_state.get("period_value")
    if not pv or pv[0] not in ms or pv[1] not in ms:
        pv = _default_period(ms)
    start, end = c.select_slider("기간", options=ms, value=tuple(pv), format_func=lambda v: f"{v[:4]}.{v[4:]}")
    st.session_state.period_value = (start, end)
    if go.button("보고서 만들기", type="primary", use_container_width=True):
        st.session_state.report = reports.build_report(_con(), kind, start, end, area)

    r = st.session_state.get("report")
    if r is not None:
        p0, p1 = r.period
        st.markdown(f"##### {r.title}  ·  {p0[:4]}.{p0[4:]} ~ {p1[:4]}.{p1[4:]}")
        if r.all_masked:
            st.error("10 미만 칸이 많아 보여 줄 수 있는 결과가 없습니다. 기간을 늘리거나 더 넓은 지역으로 다시 만들어 주세요.")
        else:
            with st.container(border=True):
                st.markdown("\n".join(f"- {line}" for line in r.bullets))
                for n in r.notes:
                    st.caption("🔒 " + n)
            shown = r.simple[~is_masked(r.simple["건수"])].copy()
            shown["월"] = shown["ym"].str[:4] + "." + shown["ym"].str[4:]
            shown["결제액"] = shown["결제액"].astype(float) / 1e8
            cmap = _colors(r.simple["구분"].unique())
            g1, g2 = st.columns([3, 2])
            with g1:
                fig = px.bar(shown, x="월", y="결제액", color="구분", title="월별 결제액 (억 원)",
                             color_discrete_map=cmap)
                fig = _style(fig, 380)          # 축을 '범주'로 먼저 고정한 뒤 표시를 붙인다
                if r.highlight:
                    hm = f"{r.highlight[0][:4]}.{r.highlight[0][4:]}"
                    top_y = shown.groupby("월")["결제액"].sum().get(hm)
                    cats = list(dict.fromkeys(shown["월"]))
                    if top_y is not None and hm in cats:
                        # '2024.05' 같은 글자는 숫자로 읽혀 축이 망가지므로 몇 번째 막대인지로 지정
                        fig.add_annotation(x=cats.index(hm), y=top_y, xref="x", yref="y", showarrow=True, arrowhead=0, ay=-30,
                                           text=f"{r.highlight[1]} 전월 대비 {r.highlight[2]:+.0f}%",
                                           font=dict(color="#B91C1C"))
                st.plotly_chart(fig, use_container_width=True)
                png = charts.monthly_png(r)
                if png:
                    st.download_button("🖼️ 이 그래프 그림 받기 (PNG)", png, file_name=f"월별결제액_{r.kind}_{p0}_{p1}.png",
                                       mime="image/png", key="png_monthly")
            with g2:
                ps = r.period_share[~is_masked(r.period_share["비중(%)"])].copy()
                ps["비중(%)"] = ps["비중(%)"].astype(float)
                fig2 = px.bar(ps, x="비중(%)", y="구분", orientation="h", text="비중(%)",
                              color="구분", color_discrete_map=cmap, title="구분별 결제 비중 (기간 전체, %)")
                fig2.update_traces(texttemplate="%{text:.1f}%", textposition="outside", cliponaxis=False)
                fig2.update_layout(showlegend=False)
                fig2 = _style(fig2, 380)
                fig2.update_xaxes(type="linear", visible=False)
                fig2.update_yaxes(title_text="", type="category", categoryorder="total ascending")
                st.plotly_chart(fig2, use_container_width=True)
                png2 = charts.share_png(r)
                if png2:
                    st.download_button("🖼️ 이 그래프 그림 받기 (PNG)", png2, file_name=f"구분별비중_{r.kind}_{p0}_{p1}.png",
                                       mime="image/png", key="png_share")
            with st.expander("비중·증감률 표 보기"):
                st.dataframe(r.applied.rename(columns={"ym": "월"}), hide_index=True, use_container_width=True)
            d1, d2, d3 = st.columns([1, 1, 1.4], vertical_alignment="center")
            d1.download_button("📄 보고서 초안 (Word)", documents.report_docx(r), type="primary",
                               file_name=f"현황보고서_{r.kind}_{p0}_{p1}.docx", use_container_width=True)
            d2.download_button("📊 비중·증감률 표 (엑셀)", documents.applied_xlsx(r),
                               file_name=f"비중증감률_{r.kind}_{p0}_{p1}.xlsx", use_container_width=True)
            ok = all(export_decision(k, f, "emd").allowed
                     for k, f in [(SIMPLE, "report"), (APPLIED, "xlsx"), (SIMPLE, "png")])
            d3.caption(("✅ Word(그래프 포함)·엑셀·그래프 그림 모두 반출 신청 가능한 형태입니다." if ok
                        else "⛔ 반출 기준을 확인하세요."))

elif feature == FEATURES[1]:
    a, go = st.columns([5, 1.2], vertical_alignment="center")
    a.write("탐나는전 결제가 **평소와 다르게 늘어난 구역**을 골라 이유와 함께 보여 줍니다. "
            "적발이 아니라 **현장 확인이 필요한 후보**입니다.")
    if go.button("구역 찾기", type="primary", use_container_width=True):
        with st.spinner("일반 카드와 비교하고, 일별로 확인하는 중입니다..."):
            st.session_state.screen = screening.run(_con())
    res = st.session_state.get("screen")
    if res is not None:
        for msg in res.skipped:
            st.warning("판단 불가: " + msg)
        if res.candidates.empty and res.skipped:
            st.info("데이터가 부족해 판단하지 못한 단계가 있습니다. 위 안내대로 파일을 더 올린 뒤 다시 실행해 주세요.")
        elif res.candidates.empty:
            st.success("확인이 필요한 구역이 없습니다.")
        else:
            st.markdown(f"##### 확인이 필요한 구역 {len(res.candidates)}곳")
            cols = st.columns(2)
            for i, c in enumerate(res.candidates.itertuples(), 1):
                with cols[(i - 1) % 2].container(border=True):
                    st.markdown(f"**{i}. {c.읍면동} · {c.업종}**  \n"
                                f"<span style='color:#6B7280;font-size:0.85rem'>{c.기간} · {c.구분}</span>",
                                unsafe_allow_html=True)
                    st.write(c.이유)
                    ds = screening.daily_series(_con(), c.q_emds, c.q_bizs, c.q_start, c.q_end, c.q_zip)
                    if not ds.empty:
                        ds["만원"] = ds["amount"] / 1e4
                        ds["구간"] = ds["in_period"].map({True: "해당 기간", False: "평소"})
                        figd = px.bar(ds, x="d", y="만원", color="구간",
                                      color_discrete_map={"해당 기간": "#B91C1C", "평소": GREY})
                        figd.update_layout(height=170, margin=dict(l=0, r=0, t=6, b=0), bargap=0.1,
                                           legend=dict(orientation="h", y=1.15, x=0, title_text=""),
                                           plot_bgcolor="white", xaxis_title="", yaxis_title="일 결제액(만 원)")
                        figd.update_yaxes(gridcolor="#EEF1F4")
                        st.plotly_chart(figd, use_container_width=True, key=f"daily_{i}",
                                        config={"displayModeBar": False})
            st.caption("⛔ 세부 구역·결제 채널이 들어 있어 센터 안 화면에서만 볼 수 있습니다. "
                       "반출이 필요하면 읍면동 단위 증감률·순위로 요약해 신청하세요.")
        with st.expander("어떻게 골랐나요?"):
            for line in res.steps:
                st.write("• " + line)
            st.caption("기준값은 config/detector.yaml에서 바꿀 수 있습니다.")
        if not res.explained.empty:
            with st.expander(f"늘었지만 관광 수요로 설명되는 구역 {len(res.explained)}곳"):
                st.dataframe(res.explained, hide_index=True, use_container_width=True)
        if st.session_state.get("demo"):
            st.caption("ℹ️ 시험용 데이터에는 정답(일부러 심은 이상 패턴 4곳, 관광 성수기 정상 증가 2곳)이 있습니다. "
                       "실제 성능은 센터 실데이터로만 확인할 수 있습니다.")
else:
    st.info("예산 소진 계산은 다음 단계에서 추가됩니다.")
