"""제주데이터허브 공개 실데이터(업종별 성별 카드 이용 정보) 보고서."""
import io

import pytest
from docx import Document

from src import public_data, reports
from src.documents import report_docx

pytestmark = pytest.mark.skipif(not public_data.available(), reason="공개 데이터 파일 없음")


def test_public_file_shape():
    ms = public_data.months()
    assert ms[0] == "201801" and ms[-1] >= "202506"
    assert len(public_data.biz_list()) >= 40


def test_user_mix_report_shares_sum_to_100():
    r = reports.build_report(None, "hub_users", "202401", "202506", "면세점")
    last = r.applied[r.applied["ym"] == "202506"]["비중(%)"]
    assert abs(sum(float(v) for v in last if not isinstance(v, str)) - 100) < 1.0 or last.astype(str).str.contains("비공개|10 미만").any()
    assert set(r.simple["구분"]) <= set(public_data.GROUPS)
    assert "제주데이터허브" in r.source and "면세점" in r.title


def test_biz_report_and_word_cite_hub_source():
    r = reports.build_report(None, "hub_biz", "202401", "202506", "도외 내국인")
    assert r.bullets and r.highlight
    text = "\n".join(p.text for p in Document(io.BytesIO(report_docx(r))).paragraphs)
    assert "제주데이터허브" in text and "탐나는전" not in text


def test_unknown_target_is_rejected_not_replaced():
    """모르는 업종 이름을 '전체'로 몰래 바꾸지 않고 이유와 함께 실패한다. 앞뒤 빈칸은 무시한다."""
    from src.agent import tools
    res = tools.run_tool(None, "make_report", {"kind": "hub_users", "area": "없는업종"})
    assert not res.ok and "찾지 못했습니다" in res.summary
    biz = tools.public_data.biz_list()[0]
    assert tools.run_tool(None, "make_report", {"kind": "hub_users", "area": f"{biz} "}).ok
