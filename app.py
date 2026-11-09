"""TamnaWatch 화면.

구조 (위에서 아래, 왼쪽에서 오른쪽으로 읽으면 끝):
  [머리글]  TamnaWatch · 진행 단계(① 데이터 올리기 → ② 기능 고르기 → ③ 결과 받기) · 작업 종료
  [메뉴]    🏠 한눈에 보기 | 📝 현황 보고서 | 🔎 급증 구역 | ⏱️ 예산 소진
  [화면]    기능 화면은 모두 같은 모양: 왼쪽 '조건' → 오른쪽 '결과(요약 → 그래프 → 받기)'

실행: streamlit run app.py   (Windows는 run.bat, macOS는 run.sh)
"""
from __future__ import annotations

from datetime import date

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

from src import budget, charts, documents, public_data, reports, screening
from src.agent import llm, planner, tools as agent_tools
from src.config import get_paths
from src.data_pipeline import SchemaError, build_from_files, connect_readonly
from src.export_guard import APPLIED, SIMPLE, export_decision, is_masked, suppress
from src.session import CleanupError, new_session, purge_all

st.set_page_config(page_title="TamnaWatch", page_icon="📊", layout="wide",
                   initial_sidebar_state="collapsed")

# 화면(메뉴)을 옮겨도 조건 칸 값이 기본값으로 돌아가지 않게 붙잡아 둔다
# (Streamlit은 그려지지 않은 위젯의 값을 지우므로, 매 실행 맨 앞에서 다시 넣어 준다)
for _k in [k for k in st.session_state
           if k in ("r_kind", "b_total", "b_rate", "b_asof", "b_start") or str(k).startswith("r_area_")]:
    st.session_state[_k] = st.session_state[_k]

HOME, REPORT, SCREEN, BUDGET = "🏠 한눈에 보기", "📝 현황 보고서", "🔎 급증 구역 확인", "⏱️ 예산 소진 계산"
PAGES = [HOME, REPORT, SCREEN, BUDGET]
RESULT_KEYS = ("con", "report", "screen", "budget", "agent_run", "pending_page", "hub_only", "ai_down", "b_total", "b_rate", "b_asof", "b_start", "demo", "r_kind", "r_area", "period_value", "feature")
PALETTE = ["#1F6F8B", "#E07A5F", "#3D9970", "#F2B134", "#8E6C8A", "#4F86C6", "#B5654B", "#6B8F71"]
GREY = "#C9CED6"
RED = "#B91C1C"

st.markdown("""
<style>
.block-container {padding-top: 1.6rem; max-width: 1440px;}
.tw-steps {display:flex; gap:.5rem; align-items:center; margin:.2rem 0 .6rem 0; flex-wrap:wrap;}
.tw-step {padding:.35rem .9rem; border-radius:999px; background:#EEF2F5; color:#6B7280; font-size:.92rem;}
.tw-step.on {background:#1F6F8B; color:white; font-weight:600;}
.tw-step.done {background:#DCEFF4; color:#1F6F8B;}
.tw-arrow {color:#9CA3AF;}
.tw-big {font-size:1.85rem; font-weight:700; line-height:1.2;}
.tw-feature-title {font-size:1.15rem; font-weight:700; margin-bottom:.2rem;}
</style>
""", unsafe_allow_html=True)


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
    for k in [k for k in st.session_state if str(k).startswith("r_area_")]:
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
# 그리기 도우미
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


def _mlabel(ym: str) -> str:
    """'202406' → '24.06'"""
    return f"{ym[2:4]}.{ym[4:6]}"


def _base(fig, height=330, legend=True):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=44, b=10), legend_title_text="",
                      plot_bgcolor="white", showlegend=legend,
                      legend=dict(orientation="h", y=-0.18, x=0), title_font_size=15)
    fig.update_yaxes(gridcolor="#EEF1F4", title_text="")
    return fig


def _month_axis(fig, labels: list[str], max_ticks: int = 12):
    """월 축: 글자를 눕히지 않고, 칸이 많으면 일정 간격으로만 표시."""
    labels = list(dict.fromkeys(labels))
    step = max(1, -(-len(labels) // max_ticks))
    fig.update_xaxes(type="category", tickangle=0, title_text="",
                     tickvals=labels[::step], ticktext=labels[::step])
    return fig


def _date_axis(fig, n_ticks: int = 7):
    """날짜 축: '24.06.12'처럼 짧게, 눕히지 않음."""
    fig.update_xaxes(tickformat="%y.%m.%d", tickangle=0, nticks=n_ticks, title_text="")
    return fig


def _md(text: str) -> str:
    """마크다운에서 '~' 두 개가 취소선이 되지 않도록."""
    return text.replace("~", "\\~")


def _card(col, label, value, sub=""):
    with col.container(border=True):
        st.caption(label)
        st.markdown(f"<div class='tw-big'>{value}</div>", unsafe_allow_html=True)
        st.caption(sub or " ")


def _steps(current: int, slot=None):
    names = ["① 데이터 올리기", "② 기능 고르기", "③ 결과 받기"]
    parts = []
    for i, n in enumerate(names, 1):
        cls = "on" if i == current else ("done" if i < current else "")
        parts.append(f"<span class='tw-step {cls}'>{'✓ ' if i < current else ''}{n}</span>")
    (slot or st).markdown("<div class='tw-steps'>" + "<span class='tw-arrow'>→</span>".join(parts) + "</div>",
                          unsafe_allow_html=True)


def _go(page: str):
    st.session_state.feature = page


def _default_period(ms):
    return (ms[max(0, len(ms) - 12)], ms[-1])


def _quick_report(kind, area=None):
    ms = reports.months(_con())
    st.session_state.feature = REPORT
    st.session_state.r_kind = kind
    if area:
        st.session_state[f"r_area_{kind}"] = area
    pv = st.session_state.get("period_value")
    if not pv or pv[0] not in ms or pv[1] not in ms:      # 공개 데이터 보고서에서 고른 기간이면 쓰지 않음
        pv = _default_period(ms)
        st.session_state.period_value = pv
    st.session_state.report = reports.build_report(_con(), kind, pv[0], pv[1], area)


def _quick_screen():
    st.session_state.feature = SCREEN
    st.session_state.screen = screening.run(_con())


def _quick_budget():
    st.session_state.feature = BUDGET


# ---------------------------------------------------------------------------
# 머리글
sess = _session()
built = bool(st.session_state.get("built"))

head, end_col = st.columns([5, 1.1], vertical_alignment="center")
with head:
    st.markdown("### 📊 TamnaWatch &nbsp;<span style='font-size:.95rem;color:#6B7280;font-weight:400'>"
                "탐나는전 데이터 → 반출 가능한 보고서·그래프</span>", unsafe_allow_html=True)
    steps_slot = st.empty()      # 결과가 만들어진 뒤에 채운다(맨 아래)
with end_col:
    st.button("🧹 작업 종료 (데이터 삭제)", on_click=_end_session, use_container_width=True,
              help="올린 데이터와 결과를 모두 지웁니다. 센터 규칙에 따라 퇴실 전에 꼭 눌러 주세요.")

if "flash" in st.session_state:
    kind, msg = st.session_state.pop("flash")
    getattr(st, kind)(msg)


# ---------------------------------------------------------------------------
# ① 데이터 올리기
def _upload_box():
    st.write("센터에서 내려받은 **월별 CSV**를 한꺼번에 끌어다 놓으세요. "
             "탐나는전·카드 이용 현황 파일은 자동으로 구분합니다.")
    col_up, col_demo = st.columns([3, 1])
    with col_up:
        uploaded = st.file_uploader("CSV 파일", type=["csv"], accept_multiple_files=True,
                                    label_visibility="collapsed")
    with col_demo:
        demo = st.button("시험용 데이터로 둘러보기", use_container_width=True,
                         help="실제 데이터와 형식이 같은 가상 데이터입니다. 결과 수치는 실제가 아닙니다.")
        st.caption("실제 데이터가 없을 때 기능을 미리 볼 수 있습니다.")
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


# ---------------------------------------------------------------------------
# 📝 현황 보고서
def page_report(hub_only: bool = False):
    """hub_only: 업로드 없이 제주데이터허브 공개 실데이터만으로 보고서를 만든다."""
    if not hub_only:
        _agent_panel(REPORT)
    kinds = [k for k in reports.REPORTS
             if (k in reports.HUB_KINDS) == hub_only or (not hub_only and k in reports.HUB_KINDS)]
    if not public_data.available():
        kinds = [k for k in kinds if k not in reports.HUB_KINDS]
    if st.session_state.get("r_kind") not in kinds:
        st.session_state.r_kind = kinds[0]
    side, main = st.columns([1, 3.2], gap="large")
    with side:
        with st.container(border=True):
            st.markdown("**조건**")
            kind = st.selectbox("보고서 종류", kinds, format_func=reports.REPORTS.get, key="r_kind")
            hub = kind in reports.HUB_KINDS
            con = None if hub else _con()
            ms = reports.months(con, kind)
            area = None
            if kind in reports.TARGET_LABEL:
                area = st.selectbox(reports.TARGET_LABEL[kind], reports.areas(con, kind), key=f"r_area_{kind}",
                                    help="결제액이 많은 순서입니다.")
            pv = st.session_state.get("period_value")
            if not pv or pv[0] not in ms or pv[1] not in ms:
                pv = _default_period(ms)
            start, end = st.select_slider("기간", options=ms, value=tuple(pv), format_func=_mlabel)
            st.session_state.period_value = (start, end)
            if hub:
                st.caption(f"📂 제주데이터허브 공개 실데이터 · [출처]({public_data.URL})")
            if st.button("보고서 만들기", type="primary", use_container_width=True):
                st.session_state.report = reports.build_report(con, kind, start, end, area)

    with main:
        r = st.session_state.get("report")
        if r is None:
            st.info("👈 왼쪽에서 조건을 고르고 [보고서 만들기] 버튼을 누르세요.")
            return
        p0, p1 = r.period
        st.markdown(_md(f"#### {r.title} · {_mlabel(p0)} ~ {_mlabel(p1)}"))
        if r.all_masked:
            st.error("10 미만 칸이 많아 보여 줄 수 있는 결과가 없습니다. 기간을 늘리거나 더 넓은 지역으로 다시 만들어 주세요.")
            return
        with st.container(border=True):
            st.markdown("**핵심 요약**")
            st.markdown(_md("\n".join(f"- {line}" for line in r.bullets)))
            for n in r.notes:
                st.caption("🔒 " + n)

        shown = r.simple[~is_masked(r.simple["건수"])].copy()
        shown["월"] = shown["ym"].map(_mlabel)
        shown["결제액"] = shown["결제액"].astype(float) / 1e8
        cmap = _colors(r.simple["구분"].unique())
        g1, g2 = st.columns([3, 2])
        with g1:
            fig = px.bar(shown, x="월", y="결제액", color="구분", title="월별 결제액 (억 원)",
                         color_discrete_map=cmap)
            fig = _month_axis(_base(fig, 380), list(shown["월"]))
            if r.highlight:
                hm = _mlabel(r.highlight[0])
                top_y = shown.groupby("월")["결제액"].sum().get(hm)
                cats = list(dict.fromkeys(shown["월"]))
                if top_y is not None and hm in cats:
                    # '24.05' 같은 글자는 숫자로 읽혀 축이 망가지므로 몇 번째 막대인지로 지정
                    fig.add_annotation(x=cats.index(hm), y=top_y, showarrow=True, arrowhead=0, ay=-28,
                                       text=f"{r.highlight[1]} 전월 대비 {r.highlight[2]:+.0f}%",
                                       font=dict(color=RED))
            st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
        with g2:
            ps = r.period_share[~is_masked(r.period_share["비중(%)"])].copy()
            ps["비중(%)"] = ps["비중(%)"].astype(float)
            fig2 = px.bar(ps, x="비중(%)", y="구분", orientation="h", text="비중(%)",
                          color="구분", color_discrete_map=cmap, title="구분별 결제 비중 (기간 전체)")
            fig2.update_traces(texttemplate="%{text:.1f}%", textposition="outside", cliponaxis=False)
            fig2 = _base(fig2, 380, legend=False)
            fig2.update_xaxes(visible=False, range=[0, float(ps["비중(%)"].max()) * 1.25])   # 값 글자가 잘리지 않게 여유
            fig2.update_yaxes(type="category", categoryorder="total ascending")
            st.plotly_chart(fig2, use_container_width=True, config={"displayModeBar": False})

        with st.container(border=True):
            st.markdown("**③ 결과 받기** — " + ("공개 데이터라 자유롭게 쓸 수 있습니다(출처 표기)" if r.kind in reports.HUB_KINDS
                                               else "모두 반출 신청 가능한 형태입니다"))
            ok = all(export_decision(k, f, "emd").allowed
                     for k, f in [(SIMPLE, "report"), (APPLIED, "xlsx"), (SIMPLE, "png")])
            d1, d2, d3, d4 = st.columns(4)
            d1.download_button("📄 보고서 초안 (Word)", documents.report_docx(r), type="primary",
                               file_name=f"현황보고서_{r.kind}_{p0}_{p1}.docx", use_container_width=True)
            png = charts.monthly_png(r)
            if png:
                d2.download_button("🖼️ 월별 그래프 (PNG)", png, file_name=f"월별결제액_{r.kind}_{p0}_{p1}.png",
                                   mime="image/png", use_container_width=True)
            png2 = charts.share_png(r)
            if png2:
                d3.download_button("🖼️ 비중 그래프 (PNG)", png2, file_name=f"구분별비중_{r.kind}_{p0}_{p1}.png",
                                   mime="image/png", use_container_width=True)
            d4.download_button("📊 비중·증감률 표 (엑셀)", documents.applied_xlsx(r),
                               file_name=f"비중증감률_{r.kind}_{p0}_{p1}.xlsx", use_container_width=True)
            if not ok:
                st.warning("반출 기준을 확인하세요.")
        with st.expander("비중·증감률 표 보기"):
            st.dataframe(r.applied.rename(columns={"ym": "월"}), hide_index=True, use_container_width=True)


if not built:
    _steps(1, steps_slot)
    with st.container(border=True):
        st.markdown("#### ① 데이터 올리기")
        _upload_box()
        with st.expander("어떤 파일을 올리나요? (센터에서 받는 방법)"):
            st.markdown(
                "- **탐나는전 이용 현황 (1-32)**: 센터 데이터 화면에서 표를 고르고 기간을 한 달씩 지정해 CSV로 받습니다.\n"
                "- **카드 이용 현황(읍면동)_v02 (1-08)**: 같은 방법으로 받습니다. 있으면 '일반 카드와 비교'가 가능해집니다.\n"
                "- 읍면동은 지정하지 말고 **전체**, 컬럼도 **전체**로 받으세요. 파일 이름은 바꾸지 않아도 됩니다.\n"
                "- 여러 달이 필요하면 센터 운영자에게 미리 내려받기를 요청할 수 있습니다.")
    if public_data.available():
        with st.container(border=True):
            c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
            c1.markdown("**📂 파일 없이 공개 실데이터로 보기** — 제주데이터허브 「업종별 성별 카드 이용 정보」"
                        "(제공: 제주빅데이터센터, 2018.01~2025.06)로 도민·도외 내국인·외국인·법인 카드 소비 현황 보고서를 만듭니다.")
            if c2.button("공개 데이터로 시작", type="primary" if not st.session_state.get("hub_only") else "secondary",
                         use_container_width=True):
                st.session_state.hub_only = True
                st.rerun()
        if st.session_state.get("hub_only"):
            st.markdown("#### 📊 공개 실데이터 현황 보고서")
            page_report(hub_only=True)
            _steps(3 if st.session_state.get("report") else 2, steps_slot)
    st.stop()

# ---------------------------------------------------------------------------
# 데이터 상태 한 줄 + 메뉴
dq = dict(_q("SELECT metric, value FROM vw_data_quality").itertuples(index=False))


def _f(key, default=0.0):
    try:
        return float(dq.get(key) or default)
    except ValueError:
        return default


def _ym(v):
    v = (v or "").replace("-", "")
    return f"{v[2:4]}.{v[4:6]}" if len(v) >= 6 else "-"


bc_months = int(_q("SELECT count(DISTINCT ym) n FROM vw_bc_monthly_area")["n"][0])
status, again = st.columns([5, 1.1], vertical_alignment="center")
src_note = "시험용(가상) 데이터" if st.session_state.get("demo") else f"올린 파일 {len(sess.files())}개"
status.markdown(_md(
    f"✅ **{src_note}** · 탐나는전 {int(_f('lc_months'))}개월({_ym(dq.get('lc_date_min'))}~{_ym(dq.get('lc_date_max'))})"
    + (f" · 카드 {bc_months}개월({_ym(dq.get('bc_ym_min'))}~{_ym(dq.get('bc_ym_max'))})" if bc_months
       else " · 카드 데이터 없음")
    + ("  <span style='color:#B45309'>· 실제 수치 아님</span>" if st.session_state.get("demo") else "")),
    unsafe_allow_html=True)
with again.popover("📂 다른 파일로 다시 시작", use_container_width=True):
    _upload_box()

# 🤖 질문창 — 어느 화면에서나 같은 자리
PAGE_KEY = {"home": HOME, "report": REPORT, "screen": SCREEN, "budget": BUDGET}
ai_down = st.session_state.get("ai_down")         # 이번 작업에서 AI 연결이 실패했으면 다시 시도하지 않음
ai_on = llm.available() and not ai_down
with st.form("ask", border=True):
    qc, bc, mc = st.columns([6, 1, 1.6], vertical_alignment="bottom")
    question = qc.text_input("🤖 무엇이든 물어보세요", key="question",
                             placeholder="예: 노형동 업종별 현황 · 확인이 필요한 구역 찾아줘 · 적립률 7%면 예산 언제 바닥나?")
    asked = bc.form_submit_button("질문하기", type="primary", use_container_width=True)
    mc.caption((f"🟢 AI 모드 ({llm.models()[0]})" if ai_on else
                ("⚪ 기본 모드 (AI 연결 안 됨)" if ai_down else "⚪ 기본 모드 (외부 AI 없음)"))
               + "\n\n숫자는 모두 이 PC에서 계산합니다")
if asked and question.strip():
    with st.spinner("에이전트가 실행 계획을 세우고 도구를 실행하는 중입니다..."):
        run = planner.ask(_con(), question, db_path=sess.db, log_path=sess.dir / "ai_log.jsonl", use_ai=ai_on)
    if ai_on and run.mode == "기본 모드":
        st.session_state.ai_down = run.note
    st.session_state.agent_run = run
    for name, res in run.results.items():          # 도구 결과를 각 화면에 넘긴다
        if res.local is None:
            continue
        if name == "make_report":
            st.session_state.report = res.local
            st.session_state.r_kind = res.args.get("kind", "market")      # 왼쪽 조건도 결과와 똑같이 맞춘다
            if res.args.get("area"):
                st.session_state[f"r_area_{res.args.get('kind', 'area')}"] = res.args["area"]
            st.session_state.period_value = (res.args["start"], res.args["end"])
        elif name in ("compare_with_card", "check_daily"):
            st.session_state.screen = res.local
        elif name == "budget_calc":
            st.session_state.budget = res.local
            st.session_state.b_total = float(res.args.get("budget_eok", 154.0))
            st.session_state.b_rate = float(res.args.get("rate_pct", 10.0))
            st.session_state.b_asof = date.fromisoformat(res.args["as_of"])
            st.session_state.b_start = date(st.session_state.b_asof.year, 1, 1)
    st.session_state.pending_page = PAGE_KEY.get(run.page, HOME)
    st.rerun()

if "pending_page" in st.session_state:             # 메뉴 위젯을 만들기 전에 화면을 바꾼다
    st.session_state.feature = st.session_state.pop("pending_page")
st.session_state.setdefault("feature", HOME)
page = st.segmented_control("메뉴", PAGES, key="feature", label_visibility="collapsed") or HOME


def _agent_panel(this_page: str):
    run = st.session_state.get("agent_run")
    if run is None or PAGE_KEY.get(run.page, HOME) != this_page:
        return
    with st.container(border=True):
        h1, h2 = st.columns([5, 1.4])
        h1.markdown(_md(f"**🤖 에이전트 답변** — “{run.question}”"))
        h2.caption(f"{run.mode}" + (f" · AI 호출 {run.ai_calls}회" if run.ai_calls else ""))
        if run.note:
            st.caption("ℹ️ " + run.note)
        same_as_page = run.mode == "기본 모드" and run.page in ("report", "budget")
        if same_as_page:
            st.markdown("아래에 결과를 만들었습니다. 왼쪽 조건을 바꿔 다시 계산할 수도 있습니다.")
        else:
            st.markdown(_md("\n".join(f"- {a.lstrip('-• ').strip()}" for a in run.answer)))
        if "query_data" in run.results and run.results["query_data"].ok:
            st.dataframe(run.results["query_data"].local, hide_index=True, use_container_width=True, height=240)
            st.caption("🔒 조회 결과는 화면 확인용입니다(반출·AI 전송 안 함).")
        with st.expander(f"실행 과정 보기 ({len(run.steps)}단계)"):
            for i, s_ in enumerate(run.steps, 1):
                tool = agent_tools.SPECS.get(s_.tool, {}).get("title", "") if s_.tool else ""
                args = ", ".join(f"{k}={v}" for k, v in s_.args.items() if v not in (None, ""))
                line = f"**{i}.** {s_.thought}"
                if tool:
                    line += f"  \n　→ 도구 **{tool}**" + (f" ({args})" if args else "") + f"  \n　→ 결과: {s_.result}"
                st.markdown(_md(line))
            st.caption("외부 AI에는 질문, 컬럼 설명, 비율·증감률·순위·날짜만 보냅니다. 합계·원본은 보내지 않습니다.")



# ---------------------------------------------------------------------------
# 🏠 한눈에 보기
def page_home():
    _agent_panel(HOME)
    monthly = _q("SELECT ym, SUM(amount) AS amount, SUM(cnt) AS cnt FROM vw_lc_daily GROUP BY ym ORDER BY ym")
    top = _q("""SELECT emd AS 읍면동, SUM(amount) AS amount, SUM(cnt) AS cnt
                FROM vw_lc_daily GROUP BY emd ORDER BY amount DESC LIMIT 8""")
    c1, c2, c3, c4 = st.columns(4)
    _card(c1, "탐나는전 결제액 (전체 기간)", f"{monthly['amount'].sum() / 1e8:,.0f}억 원",
          f"월평균 {monthly['amount'].mean() / 1e8:,.0f}억 원")
    last, prev = monthly.iloc[-1], (monthly.iloc[-13] if len(monthly) >= 13 else None)
    yoy = f"작년 같은 달 대비 {(last['amount'] / prev['amount'] - 1) * 100:+.1f}%" if prev is not None else "작년 같은 달 데이터 없음"
    _card(c2, f"최근 달 결제액 ({_mlabel(last['ym'])})", f"{last['amount'] / 1e8:,.0f}억 원", yoy)
    _card(c3, "결제액 1위 읍면동", top["읍면동"].iloc[0] if not top.empty else "-",
          f"{top['amount'].iloc[0] / 1e8:,.0f}억 원" if not top.empty else "")
    _card(c4, "일반 카드와 비교 가능한 업종", f"{1 - _f('biz_noncomparable_share'):.0%}",
          "결제액 기준 (나머지는 일별 확인으로 봅니다)")

    checks = []
    if _f("lc_excluded_rows"):
        checks.append(f"금액·건수가 0이거나 빈 행 {int(_f('lc_excluded_rows')):,}개는 계산에서 뺐습니다.")
    if bc_months and _f("region_unmatched_share") > 0.01:
        checks.append(f"지역 연결표에 없는 읍면동 결제액이 {_f('region_unmatched_share'):.1%}입니다.")
    if _f("biz_unlisted_share") > 0.01:
        checks.append(f"업종 연결표에 없는 업종 결제액이 {_f('biz_unlisted_share'):.1%}입니다. 연결표 보완이 필요합니다.")
    if checks:
        with st.expander(f"⚠️ 데이터 점검: 확인할 것 {len(checks)}건", expanded=True):
            for c in checks:
                st.write("• " + c)

    left, right = st.columns([2.2, 1])
    with left:
        plot = monthly.assign(월=monthly["ym"].map(_mlabel), 결제액=monthly["amount"] / 1e8)
        fig = px.bar(plot, x="월", y="결제액", title="월별 탐나는전 결제액 (억 원)",
                     color_discrete_sequence=[PALETTE[0]])
        st.plotly_chart(_month_axis(_base(fig, 300, legend=False), list(plot["월"])),
                        use_container_width=True, config={"displayModeBar": False})
    with right:
        top_m, _ = suppress(top, ["cnt"], ["amount"])
        top_m["결제액(억 원)"] = [v if isinstance(v, str) else round(v / 1e8, 1) for v in top_m["amount"]]
        st.markdown("**결제액 상위 읍면동**")
        st.dataframe(top_m[["읍면동", "결제액(억 원)"]], hide_index=True, use_container_width=True, height=280)
    st.caption("🔒 이 화면은 센터 안 확인용입니다. 반출할 결과물은 아래 기능에서 만드세요.")

    st.markdown("#### ② 무엇을 할까요?")
    area = top["읍면동"].iloc[0] if not top.empty else None
    f1, f2, f3 = st.columns(3)
    with f1.container(border=True):
        st.markdown("<div class='tw-feature-title'>📝 현황 보고서</div>", unsafe_allow_html=True)
        st.write("동네·전통시장·동/읍/면·배달앱별 결제 현황을 정리합니다.")
        st.caption("받는 것: 보고서 초안(Word, 그래프 포함) · 그래프 그림 · 비중표(엑셀)")
        if area:
            st.button(f"{area} 현황 바로 보기", type="primary", use_container_width=True,
                      on_click=_quick_report, args=("area", area), key="q_area")
        st.button("조건 골라서 만들기", use_container_width=True, on_click=_go, args=(REPORT,), key="go_report")
    with f2.container(border=True):
        st.markdown("<div class='tw-feature-title'>🔎 급증 구역 확인</div>", unsafe_allow_html=True)
        st.write("평소와 다르게 결제가 늘어난 구역을 이유와 함께 골라 줍니다.")
        st.caption("받는 것: 확인이 필요한 구역 목록 · 구역별 일별 그래프 (센터 안 화면)")
        st.button("확인이 필요한 구역 찾기", type="primary", use_container_width=True,
                  on_click=_quick_screen, key="q_screen")
    with f3.container(border=True):
        st.markdown("<div class='tw-feature-title'>⏱️ 예산 소진 계산</div>", unsafe_allow_html=True)
        st.write("적립 예산이 언제 바닥날지, 적립률을 바꾸면 어떻게 되는지 계산합니다.")
        st.caption("받는 것: 소진 예상일 · 남은 예산 그래프 · 적립률별 비교표")
        st.button("예산 계산하러 가기", type="primary", use_container_width=True,
                  on_click=_quick_budget, key="q_budget")


# ---------------------------------------------------------------------------
# 🔎 급증 구역 확인
def page_screen():
    _agent_panel(SCREEN)
    side, main = st.columns([1, 3.2], gap="large")
    with side:
        with st.container(border=True):
            st.markdown("**어떻게 고르나요?**")
            st.caption("① 일반 카드는 그대로인데 탐나는전만 유독 늘어난 구역\n\n"
                       "② 일반 카드에 없는 업종(귀금속점 등)에서 평소와 다른 날이 3일 이상인 곳\n\n"
                       "관광객 소비가 함께 늘어난 곳은 '관광 수요'로 따로 둡니다.")
            if st.button("확인이 필요한 구역 찾기", type="primary", use_container_width=True, key="run_screen"):
                with st.spinner("일반 카드와 비교하고, 일별로 확인하는 중입니다..."):
                    st.session_state.screen = screening.run(_con())

    with main:
        res = st.session_state.get("screen")
        if res is None:
            st.info("👈 왼쪽 [확인이 필요한 구역 찾기] 버튼을 누르세요. 적발이 아니라 **현장 확인이 필요한 후보**를 고릅니다.")
            return
        for msg in res.skipped:
            st.warning("판단 불가: " + msg)
        if res.candidates.empty and res.skipped:
            st.info("데이터가 부족해 판단하지 못한 단계가 있습니다. 위 안내대로 파일을 더 올린 뒤 다시 실행해 주세요.")
        elif res.candidates.empty:
            st.success("확인이 필요한 구역이 없습니다.")
        else:
            st.markdown(f"#### 확인이 필요한 구역 {len(res.candidates)}곳")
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
                                      color_discrete_map={"해당 기간": RED, "평소": GREY})
                        figd.update_layout(height=170, margin=dict(l=0, r=0, t=6, b=0), bargap=0.1,
                                           legend=dict(orientation="h", y=1.18, x=0, title_text=""),
                                           plot_bgcolor="white", yaxis_title="일 결제액(만 원)")
                        figd.update_yaxes(gridcolor="#EEF1F4")
                        st.plotly_chart(_date_axis(figd, 5), use_container_width=True, key=f"daily_{i}",
                                        config={"displayModeBar": False})
            st.caption("⛔ 세부 구역·결제 채널이 들어 있어 센터 안 화면에서만 볼 수 있습니다. "
                       "반출이 필요하면 읍면동 단위 증감률·순위로 요약해 신청하세요.")
        with st.expander("실행 과정 보기"):
            for line in res.steps:
                st.write("• " + line)
            st.caption("기준값은 config/detector.yaml에서 바꿀 수 있습니다.")
        if not res.explained.empty:
            with st.expander(f"늘었지만 관광 수요로 설명되는 구역 {len(res.explained)}곳"):
                st.dataframe(res.explained, hide_index=True, use_container_width=True)
        if st.session_state.get("demo"):
            st.caption("ℹ️ 시험용 데이터에는 정답(일부러 심은 이상 패턴 4곳, 관광 성수기 정상 증가 2곳)이 있습니다. "
                       "실제 성능은 센터 실데이터로만 확인할 수 있습니다.")


# ---------------------------------------------------------------------------
# ⏱️ 예산 소진 계산
def page_budget():
    _agent_panel(BUDGET)
    days = budget.daily_totals(_con())
    d_min, d_max = days.index[0].date(), days.index[-1].date()
    # 기본값: 2024년 상반기 말 → 하반기 소진일을 예측해 실제(2024.12.12 적립 중단)와 비교할 수 있다
    default_as_of = date(2024, 6, 30) if d_min <= date(2024, 6, 30) <= d_max else d_max
    side, main = st.columns([1, 3.2], gap="large")
    with side:
        with st.container(border=True):
            st.markdown("**조건**")
            st.session_state.setdefault("b_total", 154.0)
            st.session_state.setdefault("b_rate", 10.0)
            if not (d_min <= st.session_state.get("b_asof", default_as_of) <= d_max):
                st.session_state.b_asof = default_as_of
            st.session_state.setdefault("b_asof", default_as_of)
            st.session_state.setdefault("b_start", date(st.session_state.b_asof.year, 1, 1))
            total = st.number_input("총 적립 예산 (억 원)", min_value=0.1, step=1.0, key="b_total",
                                    help="2024년 보도 기준 연간 154억 원")
            rate = st.number_input("적립률 (%)", min_value=0.1, max_value=100.0, step=1.0, key="b_rate")
            as_of = st.date_input("기준일", min_value=d_min, max_value=d_max, key="b_asof",
                                  help="이 날까지의 데이터만 써서 계산합니다")
            start = st.date_input("적립 시작일", key="b_start",
                                  help="이 날부터 기준일까지 쓴 예산을 데이터에서 계산합니다")
            manual = st.checkbox("남은 예산을 직접 입력", value=False)
            manual_val = st.number_input("기준일의 남은 예산 (억 원)", min_value=0.0, value=10.0, step=1.0,
                                         disabled=not manual)
            if st.button("계산하기", type="primary", use_container_width=True):
                try:
                    rem = manual_val * 1e8 if manual else None
                    res_b = budget.calculate(_con(), total * 1e8, rate / 100, as_of, start, rem)
                    cmp_rates = sorted({rate / 100, 0.05, 0.07, 0.10})
                    st.session_state.budget = (res_b, budget.compare_rates(_con(), total * 1e8, cmp_rates,
                                                                            as_of, start, rem))
                except ValueError as err:
                    st.error(str(err))

    with main:
        if not st.session_state.get("budget"):
            st.info("👈 왼쪽에 예산·적립률·기준일을 넣고 [계산하기] 버튼을 누르세요. "
                    "앞으로의 결제는 **작년 같은 시기의 흐름**(요일·명절 포함)에 최근 증감을 곱해 계산합니다.")
            return
        rb, cmp_df = st.session_state.budget
        k1, k2, k3 = st.columns(3)
        _card(k1, f"{rb.as_of:%y.%m.%d} 기준 남은 예산", f"{rb.remaining / 1e8:,.1f}억 원",
              f"총 {rb.budget / 1e8:,.0f}억 원 중 {rb.used / 1e8:,.1f}억 원 사용")
        _card(k2, "이미 소진된 날" if rb.already else "소진 예상일", budget.fmt_date(rb.dates.get("보통")),
              budget.range_text(rb))
        if rb.actual_date:
            diff = (rb.dates["보통"] - rb.actual_date).days if rb.dates.get("보통") else None
            tag = "시연 — 시험용 데이터" if st.session_state.get("demo") else "검증"
            _card(k3, "데이터로 본 실제 소진일", budget.fmt_date(rb.actual_date),
                  f"예측과 {diff:+d}일 차이 ({tag})" if diff is not None else "")
        else:
            _card(k3, "데이터로 본 실제 소진일", "-",
                  "기준일 뒤 데이터 끝까지 소진되지 않음" if rb.actual_reached_end else "기준일 뒤 데이터 없음")
        with st.container(border=True):
            st.markdown("**핵심 요약**")
            st.markdown(_md("\n".join(f"- {line}" for line in budget.summary_lines(rb))))
            for n in rb.notes:
                st.caption("ℹ️ " + n)

        style = {"빠름": "#E07A5F", "보통": "#1F6F8B", "느림": "#3D9970", "실제(데이터)": "#1F2933"}
        figb = px.line(rb.curve, x="d", y="남은 예산(억 원)", color="구분", color_discrete_map=style,
                       title="적립 예산 남은 금액 (억 원)")
        figb.update_traces(selector=dict(name="실제(데이터)"), line=dict(dash="dot"))
        for nm in ("빠름", "느림"):
            figb.update_traces(selector=dict(name=nm), line=dict(dash="dash"))
        events = budget.policy_events()
        lo, hi = rb.curve["d"].min(), rb.curve["d"].max()
        for ev in events.itertuples():
            if lo <= ev.date <= hi and "중단" in ev.event:
                figb.add_shape(type="line", x0=ev.date, x1=ev.date, y0=0, y1=1, yref="paper",
                               line=dict(color=RED, dash="dashdot", width=1))
                figb.add_annotation(x=ev.date, y=1, yref="paper", showarrow=False, xanchor="left",
                                    text=f" 보도된 적립 중단 {ev.date:%m.%d}", font=dict(color=RED, size=11))
        figb = _date_axis(_base(figb, 360))
        figb.add_hline(y=0, line_color="#9CA3AF", line_width=1)
        g1, g2 = st.columns([3, 2])
        with g1:
            st.plotly_chart(figb, use_container_width=True, config={"displayModeBar": False})
        with g2:
            st.markdown("**적립률별 소진 예상일**")
            st.dataframe(cmp_df, hide_index=True, use_container_width=True)
            st.caption("적립률만 바꾸고 나머지는 같다고 본 계산입니다(시작일부터 그 적립률이었다고 가정).")

        with st.container(border=True):
            st.markdown("**③ 결과 받기** — 반출 신청 가능한 형태입니다")
            b1, b2, _ = st.columns([1, 1, 2])
            b1.download_button("📄 보고서 초안 (Word)", documents.budget_docx(rb, cmp_df, events), type="primary",
                               file_name=f"예산소진보고서_{rb.as_of:%Y%m%d}.docx", use_container_width=True)
            b2.download_button("🖼️ 남은 예산 그래프 (PNG)", charts.budget_png(rb, events),
                               file_name=f"예산소진_{rb.as_of:%Y%m%d}_{rb.rate * 100:g}pct.png", mime="image/png",
                               use_container_width=True)
        st.caption("⚠️ 넣지 않은 것: 1인 월 한도, 적립 대상 가맹점 조건, 적립률 변경에 따른 결제 감소. "
                   "실제 적립액은 이 계산보다 적을 수 있어 실제 소진은 더 늦어질 수 있습니다. "
                   "데이터 수록 기간 밖의 해(예: 2026년)는 새 데이터가 들어와야 계산할 수 있습니다.")
        if st.session_state.get("demo"):
            st.caption("ℹ️ 시험용 데이터는 2024년 결제액을 보도된 예산(154억 원)에 맞춰 만들었으므로, "
                       "여기서의 '예측과 실제의 차이'는 검증이 아니라 시연입니다. 검증은 센터 실데이터로만 합니다.")


{HOME: page_home, REPORT: page_report, SCREEN: page_screen, BUDGET: page_budget}[page]()

has_result = bool((page == REPORT and st.session_state.get("report")) or
                  (page == SCREEN and st.session_state.get("screen")) or
                  (page == BUDGET and st.session_state.get("budget")))
_steps(3 if has_result else 2, steps_slot)
