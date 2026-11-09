"""결과물 파일 만들기: 보고서 초안(Word), 응용집계 표(엑셀).

반출 정책에 맞춰
- Word: 가린 표(합계 포함)와 개조식 문장. 소스코드·원본 행은 넣지 않는다.
- 엑셀: 응용집계(비중·증감률·순위)만 넣는다. 합계·건수는 넣지 않는다.
"""
from __future__ import annotations

import io
from datetime import date

import pandas as pd
from docx import Document
from docx.shared import Cm, Pt

from . import charts

from .reports import ReportResult

SOURCE = "출처: 제주빅데이터센터, 「탐나는전 이용 현황」"
DRAFT = "자동 작성 초안 — 반출 신청 전 담당자 검토 필요"


def _ym(ym: str) -> str:
    return f"{ym[:4]}.{ym[4:]}"


def _fmt(v, col: str = "") -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float):
        return f"{v:,.1f}" if "%" in col else f"{v:,.0f}"
    return str(v)


def _table(doc: Document, df: pd.DataFrame) -> None:
    t = doc.add_table(rows=1, cols=len(df.columns))
    t.style = "Light Grid Accent 1"
    for cell, col in zip(t.rows[0].cells, df.columns):
        cell.text = str(col)
    for row in df.itertuples(index=False):
        cells = t.add_row().cells
        for cell, v, col in zip(cells, row, df.columns):
            cell.text = _fmt(v, col)
    for r in t.rows:
        for c in r.cells:
            for p in c.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(8)


def report_docx(r: ReportResult) -> bytes:
    start, end = r.period
    doc = Document()
    doc.add_heading(f"{r.title} ({_ym(start)}~{_ym(end)})", level=1)
    doc.add_paragraph(f"{DRAFT} · 작성일 {date.today():%Y.%m.%d}").runs[0].italic = True

    doc.add_heading("1. 요약", level=2)
    for b in r.bullets:
        doc.add_paragraph(b, style="List Bullet")

    doc.add_heading("2. 그래프", level=2)
    for png in (charts.monthly_png(r), charts.share_png(r)):
        if png:
            doc.add_picture(io.BytesIO(png), width=Cm(15.5))

    doc.add_heading("3. 월별 비중·증감률", level=2)
    a = r.applied.copy()
    a["ym"] = a["ym"].map(_ym)
    _table(doc, a.rename(columns={"ym": "월"}))

    doc.add_heading("4. 월별 결제액(원)·건수", level=2)
    s = r.simple.copy()
    s["ym"] = s["ym"].map(_ym)
    _table(doc, s.rename(columns={"ym": "월"}))

    doc.add_heading("5. 참고", level=2)
    for n in [r.source + f", {_ym(start)}~{_ym(end)}",
              "10 미만인 칸은 '10 미만', 합계로 역산될 수 있어 함께 가린 칸은 '비공개'로 표시했습니다.",
              *r.notes]:
        doc.add_paragraph(n, style="List Bullet")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def applied_xlsx(r: ReportResult) -> bytes:
    a = r.applied.copy()
    a["ym"] = a["ym"].map(_ym)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        a.rename(columns={"ym": "월"}).to_excel(w, sheet_name="비중·증감률", index=False)
        pd.DataFrame({"안내": [r.source + f", {_ym(r.period[0])}~{_ym(r.period[1])}",
                               "응용집계(비중·증감률·순위)만 담았습니다.", DRAFT]}
                     ).to_excel(w, sheet_name="출처", index=False)
    return buf.getvalue()


def budget_docx(rb, cmp_df: pd.DataFrame, events=None) -> bytes:
    """예산 소진 계산 보고서 초안: 요약 → 그래프 → 적립률별 비교 → 계산 방법·한계."""
    from . import budget as B

    doc = Document()
    doc.add_heading(f"탐나는전 적립 예산 소진 계산 ({rb.as_of:%Y.%m.%d} 기준)", level=1)
    doc.add_paragraph(f"{DRAFT} · 작성일 {date.today():%Y.%m.%d}").runs[0].italic = True
    doc.add_heading("1. 요약", level=2)
    for line in B.summary_lines(rb):
        doc.add_paragraph(line, style="List Bullet")
    doc.add_heading("2. 남은 예산 추이", level=2)
    doc.add_picture(io.BytesIO(charts.budget_png(rb, events)), width=Cm(15.5))
    doc.add_heading("3. 적립률별 소진 예상일", level=2)
    _table(doc, cmp_df)
    doc.add_heading("4. 계산 방법과 한계", level=2)
    for n in ["이미 쓴 예산 = 적립 시작일~기준일 실제 결제액 × 적립률",
              "앞으로의 결제액 = 작년 같은 요일의 결제액 × 최근 8주 작년 대비 증감 (요일·명절 흐름 반영)",
              "빠름·느림 = 최근 12주 주별 증감의 상위 80%·하위 20%",
              "넣지 않은 것: 1인 월 한도, 적립 대상 가맹점 조건, 적립률 변경에 따른 결제 감소 → 실제 소진은 더 늦을 수 있음",
              SOURCE + " 기반 계산", *rb.notes]:
        doc.add_paragraph(n, style="List Bullet")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
