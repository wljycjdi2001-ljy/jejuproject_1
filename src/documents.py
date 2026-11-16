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
    for cell, col in zip(t.rows[0].cells, df.columns, strict=True):
        cell.text = str(col)
    for row in df.itertuples(index=False):
        cells = t.add_row().cells
        for cell, v, col in zip(cells, row, df.columns, strict=True):
            cell.text = _fmt(v, col)
    for r in t.rows:
        for c in r.cells:
            for p in c.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(8)


def _save(doc: Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _new(title: str) -> Document:
    doc = Document()
    doc.add_heading(title, level=1)
    doc.add_paragraph(f"{DRAFT} · 작성일 {date.today():%Y.%m.%d}").runs[0].italic = True
    return doc


def _report_body(doc: Document, r: ReportResult, focus: str | None, n: int = 1, lv: int = 2) -> None:
    """현황 보고서 본문(요약 → 그래프 → 비중·증감률 → 결제액·건수 → 참고). n: 첫 번호."""
    start, end = r.period
    doc.add_heading(f"{n}. 요약", level=lv)
    for b in r.bullets:
        doc.add_paragraph(b, style="List Bullet")
    doc.add_heading(f"{n + 1}. 그래프", level=lv)
    for png in (charts.monthly_png(r, focus), charts.share_png(r, focus)):
        if png:
            doc.add_picture(io.BytesIO(png), width=Cm(15.5))
    doc.add_heading(f"{n + 2}. 월별 비중·증감률", level=lv)
    a = r.applied.copy()
    a["ym"] = a["ym"].map(_ym)
    _table(doc, a.rename(columns={"ym": "월"}))
    doc.add_heading(f"{n + 3}. 월별 결제액(원)·건수", level=lv)
    s = r.simple.copy()
    s["ym"] = s["ym"].map(_ym)
    _table(doc, s.rename(columns={"ym": "월"}))
    doc.add_heading(f"{n + 4}. 참고", level=lv)
    for note in [r.source + f", {_ym(start)}~{_ym(end)}",
                 "10 미만인 칸과 합계로 역산될 수 있어 함께 가린 칸은 모두 '비공개'로 표시했습니다(둘을 구분하지 않음).",
                 *r.notes]:
        doc.add_paragraph(note, style="List Bullet")


def _budget_body(doc: Document, rb, cmp_df: pd.DataFrame, events=None, n: int = 1, lv: int = 2) -> None:
    from . import budget as B
    doc.add_heading(f"{n}. 요약", level=lv)
    for line in B.summary_lines(rb):
        doc.add_paragraph(line, style="List Bullet")
    doc.add_heading(f"{n + 1}. 남은 예산 추이", level=lv)
    doc.add_picture(io.BytesIO(charts.budget_png(rb, events)), width=Cm(15.5))
    doc.add_heading(f"{n + 2}. 적립률별 소진 예상일", level=lv)
    _table(doc, cmp_df)
    doc.add_heading(f"{n + 3}. 계산 방법과 한계", level=lv)
    for note in ["이미 쓴 예산 = 적립 시작일~기준일 실제 결제액 × 적립률",
                 "앞으로의 결제액 = 작년 같은 요일의 결제액 × 최근 8주 작년 대비 증감 (요일·명절 흐름 반영)",
                 "빠름·느림 = 최근 12주 주별 증감의 상위 80%·하위 20%",
                 "넣지 않은 것: 1인 월 한도, 적립 대상 가맹점 조건, 적립률 변경에 따른 결제 감소 → 실제 소진은 더 늦을 수 있음",
                 SOURCE + " 기반 계산", *rb.notes]:
        doc.add_paragraph(note, style="List Bullet")


def report_docx(r: ReportResult, focus: str | None = None) -> bytes:
    start, end = r.period
    doc = _new(f"{r.title} ({_ym(start)}~{_ym(end)})")
    _report_body(doc, r, focus)
    return _save(doc)


def briefing_docx(r: ReportResult, focus: str | None, screen_counts: dict | None, rb, cmp_df: pd.DataFrame,
                  events=None) -> bytes:
    """종합 보고서: Ⅰ 이용 현황 → Ⅱ 확인 필요 구역(개수만) → Ⅲ 예산 소진 전망.

    급증 구역의 세부(구역 이름·결제 채널·일별 흐름)는 센터 안 화면 전용이므로 넣지 않고, 개수만 적는다.
    """
    start, end = r.period
    doc = _new(f"탐나는전 이용 현황 브리핑 — {r.title.split(' — ')[-1]} ({_ym(start)}~{_ym(end)})")
    doc.add_heading(f"Ⅰ. 이용 현황: {r.title.split(' — ')[0]}", level=2)
    if r.all_masked:
        doc.add_paragraph("10 미만 칸이 많아 반출할 수 있는 현황 결과가 없습니다.")
    else:
        _report_body(doc, r, focus, lv=3)
    doc.add_heading("Ⅱ. 확인 필요 구역", level=2)
    if screen_counts is None:
        doc.add_paragraph("이번 작업에서는 계산하지 않았습니다.")
    else:
        doc.add_paragraph("평소보다 결제가 크게 늘어난 곳을 현장 확인 후보로 고른 것이며, 부정 여부를 판단한 것이 아닙니다.")
        for line in screen_counts.get("lines", []):
            doc.add_paragraph(line, style="List Bullet")
        doc.add_paragraph("구역 이름·결제 채널·일별 흐름은 세부 단위 정보가 있어 센터 안 화면에서만 확인합니다.",
                          style="List Bullet")
    doc.add_heading(f"Ⅲ. 예산 소진 전망 (제주 전체, {rb.as_of:%Y.%m.%d} 기준)", level=2)
    _budget_body(doc, rb, cmp_df, events, lv=3)
    return _save(doc)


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
    doc = _new(f"탐나는전 적립 예산 소진 계산 ({rb.as_of:%Y.%m.%d} 기준)")
    _budget_body(doc, rb, cmp_df, events)
    return _save(doc)
