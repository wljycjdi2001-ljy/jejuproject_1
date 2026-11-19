"""결과물 파일 만들기: 보고서 초안(Word), 응용집계 표(엑셀).

반출 정책에 맞춰
- Word: 한눈 요약, 개조식 문장, 그래프, 비중표(업종 × 달). 소스코드·원본 행은 넣지 않는다.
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
WORD_MONTHS = 6


def _ym(ym: str) -> str:
    return f"{ym[:4]}.{ym[4:]}"


def _fmt(v, col: str = "", pct: bool = False) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    if isinstance(v, float):
        return f"{v:,.1f}" if pct or "%" in col else f"{v:,.0f}"
    return str(v)


def _table(doc: Document, df: pd.DataFrame, size: float = 9.5, pct: bool = False) -> None:
    """pct=True: 비중·증감률 표 — 화면·엑셀과 같게 소수점 한 자리로 쓴다."""
    t = doc.add_table(rows=1, cols=len(df.columns))
    t.style = "Light Grid Accent 1"
    for cell, col in zip(t.rows[0].cells, df.columns, strict=True):
        cell.text = str(col)
    for row in df.itertuples(index=False):
        cells = t.add_row().cells
        for cell, v, col in zip(cells, row, df.columns, strict=True):
            cell.text = _fmt(v, col, pct)
    for r in t.rows:
        for c in r.cells:
            for p in c.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(size)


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
    from .reports import wide_table, yearly_table
    w = wide_table(r, "비중(%)")
    fixed = list(w.columns[:3])
    months = list(w.columns[3:])
    keep = WORD_MONTHS          # A4 세로에 글씨 9pt로 들어가는 칸 수(순위·이름·기간 전체 + 6개월)
    doc.add_heading(f"{n + 2}. 월별 비중(%)" + (f" — 최근 {keep}개월" if len(months) > keep else ""), level=lv)
    _table(doc, w[fixed + months[-keep:]], size=9, pct=True)
    doc.add_paragraph("줄 순서는 기간 전체 비중 순위입니다(가린 칸이 있는 줄과 '기타'는 순위 없이 아래). "
                      + ("모든 달의 비중과 " if len(months) > keep else "") + "달마다의 전월 대비는 함께 받는 엑셀에 있습니다.")
    nxt = n + 3
    if r.year_share is not None and r.year_share["year"].nunique() > 1:
        yt = yearly_table(r)
        has_yoy = any("대비" in c for c in yt.columns)
        doc.add_heading(f"{nxt}. 연도별 비중(%)" + ("과 작년 대비(%p)" if has_yoy else ""), level=lv)
        _table(doc, yt, size=9, pct=True)
        if not has_yoy:
            doc.add_paragraph("두 해에 들어 있는 달이 달라(계절 차이) 작년 대비는 계산하지 않았습니다.")
        nxt += 1
    doc.add_heading(f"{nxt}. 참고", level=lv)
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


def _headline(doc: Document, lines: list[str]) -> None:
    """맨 앞 '한눈 요약' 상자(옅은 바탕 한 칸 표)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    t = doc.add_table(rows=1, cols=1)
    t.style = "Table Grid"
    cell = t.rows[0].cells[0]
    shade = OxmlElement("w:shd")
    shade.set(qn("w:val"), "clear")
    shade.set(qn("w:fill"), "EEF5F8")
    cell._tc.get_or_add_tcPr().append(shade)
    p = cell.paragraphs[0]
    run = p.add_run("한눈 요약")
    run.bold = True
    run.font.size = Pt(12)
    for line in lines:
        q = cell.add_paragraph()
        head, _, rest = line.partition(":")
        b = q.add_run(head + (":" if rest else ""))
        b.bold = True
        b.font.size = Pt(11)
        if rest:
            q.add_run(rest).font.size = Pt(11)
    doc.add_paragraph()


def briefing_docx(r: ReportResult, focus: str | None, screen_counts: dict | None, rb, cmp_df: pd.DataFrame,
                  events=None, headline: list[str] | None = None) -> bytes:
    """종합 보고서: Ⅰ 이용 현황 → Ⅱ 확인 필요 구역(개수만) → Ⅲ 예산 소진 전망.

    급증 구역의 세부(구역 이름·결제 채널·일별 흐름)는 센터 안 화면 전용이므로 넣지 않고, 개수만 적는다.
    """
    start, end = r.period
    doc = _new(f"탐나는전 이용 현황 브리핑 — {r.title.split(' — ')[-1]} ({_ym(start)}~{_ym(end)})")
    if headline:
        _headline(doc, headline)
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
    """보기 좋은 순서: 월별 비중(가로) → 전월 대비 → 연도별 → 긴 표(분석용) → 출처. 응용집계만 담는다."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from .reports import wide_table, yearly_table
    a = r.applied.copy()
    a["ym"] = a["ym"].map(_ym)
    sheets = {"비중(월별)": wide_table(r, "비중(%)"), "전월 대비(월별)": wide_table(r, "전월 대비(%)"),
              "연도별": yearly_table(r), "긴 표(분석용)": a.rename(columns={"ym": "월"}),
              "출처": pd.DataFrame({"안내": [r.source + f", {_ym(r.period[0])}~{_ym(r.period[1])}",
                                           "응용집계(비중·증감률·순위)만 담았습니다. 단위: %, 작년 대비는 %p",
                                           "'비공개'는 10 미만이거나 역산될 수 있어 가린 칸, '-'는 값이 없는 칸입니다.",
                                           DRAFT]})}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name, index=False)
            ws = w.sheets[name]
            ws.freeze_panes = "C2" if name != "출처" and name != "긴 표(분석용)" else "A2"
            for i, col in enumerate(df.columns, 1):
                width = max([len(str(col))] + [len(str(v)) for v in df[col].head(50)]) * 1.6 + 2
                ws.column_dimensions[get_column_letter(i)].width = min(max(width, 7), 60)
            for cell in ws[1]:
                cell.font = Font(bold=True)
                cell.fill = PatternFill("solid", fgColor="EEF2F5")
                cell.alignment = Alignment(horizontal="center")
    return buf.getvalue()


def budget_docx(rb, cmp_df: pd.DataFrame, events=None) -> bytes:
    """예산 소진 계산 보고서 초안: 요약 → 그래프 → 적립률별 비교 → 계산 방법·한계."""
    doc = _new(f"탐나는전 적립 예산 소진 계산 ({rb.as_of:%Y.%m.%d} 기준)")
    _budget_body(doc, rb, cmp_df, events)
    return _save(doc)
