"""블라인드 테스트(1·2차, 2026-11-19)에서 사람이 브라우저로 찾은 버그를 그대로 다시 해 보는 시험.

유닛 테스트로는 못 잡는 것(두 번 클릭, 탭 두 개, 키보드 입력, 칸이 닫히는지, 화면에 보이는 글자)을 확인한다.
실행: python -m pytest tests/e2e  (Playwright 설치 필요: pip install -r requirements-dev.txt)
"""
from __future__ import annotations

import re

import pytest

pw = pytest.importorskip("playwright.sync_api")
expect = pw.expect


# ---------------------------------------------------------------------------
# 도우미
def idle(page) -> None:
    """Streamlit 실행이 끝날 때까지 기다린다(오른쪽 위 'Running...' 표시가 사라질 때)."""
    page.wait_for_timeout(400)
    page.locator('[data-testid="stStatusWidget"]').wait_for(state="hidden")
    page.wait_for_timeout(200)


def no_crash(page) -> None:
    """빨간 오류 상자(파이썬 예외)가 화면에 없어야 한다."""
    assert page.locator('[data-testid="stException"]').count() == 0, page.locator(
        '[data-testid="stException"]').first.inner_text()


def open_app(page, url) -> None:
    page.goto(url)
    expect(page.get_by_text("어떤 데이터로 시작할까요?")).to_be_visible()


def start_demo(page, url) -> None:
    open_app(page, url)
    page.get_by_role("button", name="시험용 데이터로 둘러보기").first.click()
    expect(page.get_by_text("② 확인 필요 구역").first).to_be_visible(timeout=120_000)
    idle(page)
    no_crash(page)


def ask(page, question: str) -> None:
    page.get_by_placeholder(re.compile("예:")).fill(question)
    page.get_by_role("button", name="질문하기").click()
    expect(page.get_by_text("🤖 에이전트 답변")).to_be_visible()
    idle(page)
    no_crash(page)


def answer_text(page) -> str:
    """🤖 에이전트 답변 상자 안의 글자(답변 머리 ~ '실행 과정 보기'를 모두 담은 가장 안쪽 칸)."""
    return page.locator('[data-testid="stVerticalBlock"]').filter(has_text="🤖 에이전트 답변").filter(
        has_text="실행 과정 보기").last.inner_text()


def region(page) -> str:
    """'지역' 고르기 칸에 지금 보이는 값."""
    return page.get_by_role("combobox", name="지역").input_value()


def num(page, label):
    """숫자 칸(도움말 ? 단추와 이름이 겹치지 않게 spinbutton으로 찾는다)."""
    return page.get_by_role("spinbutton", name=label)


def open_budget_panel(page):
    panel = page.locator('[data-testid="stExpander"]').filter(has_text="계산 조건 바꾸기")
    panel.locator("summary").click()
    rate = num(page, "적립률 (%)")
    expect(rate).to_be_visible()
    return rate


# ---------------------------------------------------------------------------
# 1차 — 버튼을 빠르게 두 번 누르면 ResourceInUseException 오류로 멈췄다
def test_double_click_does_not_crash(page, app_url):
    start_demo(page, app_url)
    page.get_by_placeholder(re.compile("예:")).fill("노형동 업종별 현황")
    page.get_by_role("button", name="질문하기").dblclick()
    idle(page)
    no_crash(page)
    assert "ResourceInUse" not in page.content()


# 1차 — '확인 필요한 곳'·동네를 못 알아들었다 / 2차 — ② 화면이 질문 속 동네를 따르지 않았다
def test_area_question_goes_to_screen_and_sets_region(page, app_url):
    start_demo(page, app_url)
    ask(page, "애월읍에서 확인 필요한 곳 알려줘")
    text = answer_text(page)
    assert "애월읍" in text and "노형동" not in text
    assert "애월읍" in region(page)


# 1차 — 데이터에 없는 해를 물으면 '자료 없음' 대신 일반 안내만 나왔다
def test_out_of_range_year_says_no_data(page, app_url):
    start_demo(page, app_url)
    ask(page, "2030년 결제액 보여줘")
    text = answer_text(page)
    assert "2030" in text and ("없" in text or "밖" in text)


# 2차 — 질문 속 링크·굵게가 그대로 해석돼 답변 제목에 링크가 생겼다
def test_question_is_shown_as_plain_text(page, app_url):
    start_demo(page, app_url)
    ask(page, "**굵게** [클릭](https://example.com) 노형동 현황")
    header = page.get_by_text("🤖 에이전트 답변").locator("xpath=ancestor::div[1]")
    assert "**굵게**" in header.inner_text()
    assert page.locator('a[href*="example.com"]').count() == 0


# 2차 — 새 탭을 열기만 해도 다른 탭의 작업 공간이 지워졌다
def test_opening_second_tab_keeps_first_tab_working(context, app_url):
    a = context.new_page()
    a.set_default_timeout(60_000)
    start_demo(a, app_url)
    b = context.new_page()
    open_app(b, app_url)                                   # 열기만 함
    a.bring_to_front()
    open_budget_panel(a).fill("7")
    a.keyboard.press("Enter")
    idle(a)
    no_crash(a)
    assert a.get_by_text("작업 공간이 정리되었습니다").count() == 0
    expect(a.get_by_text(re.compile("적립률 7%"))).to_be_visible()


# 2차 — 예산 조건을 하나 바꿀 때마다 '계산 조건 바꾸기' 칸이 닫혔다 + 키보드로 0을 넣으면 안내 없이 무시됐다
def test_budget_panel_stays_open_and_explains_zero_rate(page, app_url):
    start_demo(page, app_url)
    rate = open_budget_panel(page)
    rate.fill("0")
    rate.press("Enter")
    idle(page)
    no_crash(page)
    expect(page.get_by_text("적립률은 0%보다 크고 100% 이하여야 합니다.")).to_be_visible()
    expect(num(page, "적립률 (%)")).to_be_visible()          # 칸이 닫히지 않았다
    num(page, "적립률 (%)").fill("10")
    num(page, "적립률 (%)").press("Enter")
    idle(page)
    expect(num(page, "총 적립 예산 (억 원)")).to_be_visible()


# 2차 — 예산 0.1억이 '총 0억 원'으로 보였다
def test_small_budget_shows_decimal(page, app_url):
    start_demo(page, app_url)
    open_budget_panel(page)
    total = num(page, "총 적립 예산 (억 원)")
    total.fill("0.1")
    total.press("Enter")
    idle(page)
    no_crash(page)
    expect(page.get_by_text(re.compile(r"총 0\.1억 원")).first).to_be_visible()
    assert page.get_by_text(re.compile(r"총 0억 원")).count() == 0


# 2차 — 데이터가 1개월뿐이어도 소진일을 단정적으로 보여 줬다
def test_thin_upload_marks_budget_as_reference(page, app_url, thin_csvs):
    open_app(page, app_url)
    page.locator('[data-testid="stFileUploaderDropzoneInput"]').first.set_input_files(thin_csvs)
    page.get_by_role("button", name="올린 파일로 시작").first.click()
    expect(page.get_by_text("② 확인 필요 구역").first).to_be_visible(timeout=120_000)
    idle(page)
    no_crash(page)
    expect(page.get_by_text(re.compile("참고용")).first).to_be_visible()


# 2차 — [작업 종료]에 확인이 없었고, 종료 직후에도 내려받기 파일 주소가 살아 있었다
def test_end_session_asks_and_drops_downloads(page, app_url):
    start_demo(page, app_url)
    # 같은 그림은 같은 파일 주소를 쓴다 → 앞 시험의 창이 쓰던 파일과 겹치지 않게 이 시험만의 조건으로 만든다
    rate = open_budget_panel(page)
    rate.fill("7.3")
    rate.press("Enter")
    idle(page)
    with page.expect_response(re.compile(r"/media/.*\.png")) as resp:
        page.get_by_role("button", name=re.compile("남은 예산 그래프")).click()
    media = resp.value.url
    assert page.request.get(media).status == 200
    page.get_by_role("button", name="🧹 작업 종료").click()
    confirm = page.get_by_role("button", name="네, 모두 지우고 끝냅니다")
    expect(confirm).to_be_visible()
    assert page.request.get(media).status == 200                     # 확인 전에는 아무것도 지우지 않는다
    confirm.click()
    expect(page.get_by_text("작업을 마쳤습니다")).to_be_visible()
    assert page.request.get(media).status == 404
