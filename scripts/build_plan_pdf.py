"""기획서 PDF 만들기: docs/MASTER_PLAN.md → docs/탐나워치_기획서_캉캉이들.pdf

    python scripts/build_plan_pdf.py

- 표지 1쪽을 앞에 붙이고, 본문은 MASTER_PLAN.md를 그대로 옮긴다(각주는 맨 끝 '참고 자료'로).
- Mermaid 그림은 브라우저에서 그려서 넣는다.
- 설치된 Chrome(또는 Edge)을 화면 없이 띄워 A4로 인쇄한다. 인터넷이 필요하다(마크다운·Mermaid·글꼴을 CDN에서 받음).
- 개발 PC 전용 도구라 제출용 zip에는 넣지 않는다.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "MASTER_PLAN.md"
OUT = ROOT / "docs" / "탐나워치_기획서_캉캉이들.pdf"
TEAM = "캉캉이들"
MEMBERS = "이준영(팀장) · 박경환"
DATE = "2026. 11. 19."

CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
           r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
           "google-chrome", "chromium"]

CSS = """
@page { size: A4; margin: 16mm 15mm 16mm 15mm; }
:root { --ink:#1B2A33; --muted:#5B6B75; --line:#D6DEE3; --accent:#1F6F8B; --soft:#EAF3F6; }
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font-family: "Pretendard", "Apple SD Gothic Neo", "Malgun Gothic", sans-serif; color: var(--ink);
       font-size: 9.6pt; line-height: 1.58; margin: 0; word-break: keep-all; }
.cover { height: 263mm; display: flex; flex-direction: column; justify-content: space-between; page-break-after: always; }
.cover .top { border-top: 6px solid var(--accent); padding-top: 14mm; }
.cover .eyebrow { color: var(--accent); font-weight: 700; letter-spacing: .04em; font-size: 10.5pt; }
.cover h1 { font-size: 34pt; margin: 6mm 0 2mm; line-height: 1.15; }
.cover h1 small { display: block; font-size: 15pt; color: var(--muted); font-weight: 600; margin-top: 2mm; }
.cover .lede { font-size: 13pt; line-height: 1.6; margin-top: 8mm; max-width: 165mm; }
.cover img { width: 100%; border: 1px solid var(--line); border-radius: 4px; margin-top: 8mm; }
.cover .meta { display: grid; grid-template-columns: auto 1fr; gap: 2mm 8mm; font-size: 11pt;
               border-top: 1px solid var(--line); padding-top: 6mm; }
.cover .meta b { color: var(--muted); font-weight: 600; }
h2 { font-size: 15pt; color: var(--accent); border-bottom: 2px solid var(--accent); padding-bottom: 2mm;
     margin: 0 0 4mm; page-break-after: avoid; }
h2.first { margin-top: 7mm; }
p > img.wide { max-height: 105mm; width: auto; }
h3 { font-size: 11.5pt; margin: 5mm 0 2mm; page-break-after: avoid; }
p { margin: 1.5mm 0; }
ul, ol { margin: 1.5mm 0; padding-left: 5.5mm; }
li { margin: .6mm 0; }
table { border-collapse: collapse; width: 100%; margin: 2.5mm 0; font-size: 8.8pt; page-break-inside: auto; }
tr { page-break-inside: avoid; }
th { background: var(--soft); color: var(--ink); font-weight: 700; text-align: left; }
th, td { border: 1px solid var(--line); padding: 1.6mm 2.2mm; vertical-align: top; }
blockquote { margin: 2.5mm 0; padding: 2mm 4mm; background: var(--soft); border-left: 3px solid var(--accent); }
blockquote p { margin: .8mm 0; }
code { font-family: "SFMono-Regular", Menlo, Consolas, monospace; font-size: 8.4pt; background: #F1F4F6;
       padding: 0 1mm; border-radius: 2px; }
img { max-width: 100%; }
p > img { display: block; margin: 2mm auto; border: 1px solid var(--line); border-radius: 3px; }
td img { border: 1px solid var(--line); border-radius: 3px; }
hr { display: none; }
pre.mermaid { text-align: center; margin: 3mm 0; background: none; }
sup { font-size: 7pt; color: var(--accent); }
.refs { font-size: 8pt; color: var(--muted); }
.refs li { word-break: break-all; }
"""

HTML = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>탐나워치 기획서</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css">
<style>__CSS__</style></head><body>
<section class="cover">
  <div class="top">
    <div class="eyebrow">제주 AI·빅데이터 활용 AI Agent 개발 챌린지 · 기획서</div>
    <h1>탐나워치 <small>TamnaWatch</small></h1>
    <div class="lede">제주빅데이터센터를 찾은 기관 실무자가 탐나는전·카드 데이터를 올리면,
      <b>반출 신청까지 가능한 보고서·그래프를 몇 분 만에</b> 만들어 주는 AI 에이전트</div>
    <img src="__HOME__" alt="한 장 브리핑 화면">
  </div>
  <div class="meta"><b>팀</b><span>__TEAM__ (__MEMBERS__)</span><b>작성일</b><span>__DATE__</span>
    <b>데이터</b><span>제주빅데이터센터 1-32 탐나는전 이용 현황 · 1-08 카드 이용 현황(읍면동) · 제주데이터허브 「업종별 성별 카드 이용 정보」</span></div>
</section>
<main id="doc"></main>
<script src="https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"></script>
<script>
const md = __MD__;
document.getElementById('doc').innerHTML = marked.parse(md);
const h1st = [...document.querySelectorAll('#doc h2')].find(h => h.textContent.startsWith('①'));
if (h1st) h1st.classList.add('first');                       // 요약 뒤 ①부터 새 쪽, 나머지는 이어서
document.querySelectorAll('#doc thead').forEach(t => { if (!t.textContent.trim()) t.remove(); });   // 빈 머리줄
document.querySelectorAll('#doc p > img').forEach(im => im.classList.add('wide'));
mermaid.initialize({ startOnLoad: false, theme: 'neutral', fontFamily: 'Pretendard, Apple SD Gothic Neo, Malgun Gothic' });
(async () => {
  try { await mermaid.run({ querySelector: 'pre.mermaid' }); } catch (e) { console.error(e); }
  await document.fonts.ready;
  await Promise.all([...document.images].map(im => im.complete ? 0 : new Promise(r => { im.onload = im.onerror = r; })));
  window.__ready = true;
})();
</script></body></html>"""


def prepare(md: str) -> str:
    lines = md.splitlines()
    # 표지가 대신하는 제목·원본 안내 줄은 뺀다(작성 원칙은 남김)
    out, skip_quote_gap = [], False
    for ln in lines:
        if ln.startswith("# ") or "이 문서는 대회 기획서" in ln:
            skip_quote_gap = "이 문서는" in ln
            continue
        if skip_quote_gap and ln.strip() == ">":
            skip_quote_gap = False
            continue
        out.append(ln)
    md = "\n".join(out).strip()
    # 각주: 본문 [^n] → 위첨자, 정의는 맨 끝 '참고 자료'로
    notes = dict(re.findall(r"^\[\^(\d+)\]:\s*(.+)$", md, flags=re.M))
    md = re.sub(r"^\[\^\d+\]:.*$", "", md, flags=re.M)
    md = re.sub(r"(?:\[\^\d+\])+", lambda m: "<sup>" + ",".join(re.findall(r"\d+", m.group(0))) + "</sup>", md)
    if notes:
        items = "".join(f"<li value='{k}'>{v}</li>" for k, v in sorted(notes.items(), key=lambda x: int(x[0])))
        md += f"\n\n### 참고 자료\n\n<ol class='refs'>{items}</ol>\n"
    # Mermaid 코드 블록 → 브라우저에서 그림으로
    md = re.sub(r"```mermaid\n(.*?)```", lambda m: f"<pre class=\"mermaid\">\n{m.group(1)}</pre>", md, flags=re.S)
    # 그림 경로를 절대 경로로
    md = md.replace("](images/", f"]({(ROOT / 'docs' / 'images').as_uri()}/")
    return md


def chrome() -> str:
    for c in CHROMES:
        if Path(c).exists() or shutil.which(c):
            return c
    sys.exit("Chrome 또는 Edge를 찾지 못했습니다.")


async def print_pdf(html_path: Path, out: Path, prof: Path) -> None:
    import websockets
    proc = subprocess.Popen([chrome(), "--headless=new", "--remote-debugging-port=9334", f"--user-data-dir={prof}",
                             "--no-first-run", "--allow-file-access-from-files", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json"))
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        url = [t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"]
        async with websockets.connect(url, max_size=300_000_000) as ws:
            n = 0

            async def call(method, **params):
                nonlocal n
                n += 1
                await ws.send(json.dumps({"id": n, "method": method, "params": params}))
                while True:
                    m = json.loads(await ws.recv())
                    if m.get("id") == n:
                        if "error" in m:
                            raise RuntimeError(m["error"])
                        return m.get("result", {})
            await call("Page.enable")
            await call("Page.navigate", url=html_path.as_uri())
            for _ in range(120):
                await asyncio.sleep(0.5)
                r = await call("Runtime.evaluate", expression="window.__ready === true", returnByValue=True)
                if r.get("result", {}).get("value"):
                    break
            else:
                sys.exit("페이지를 다 그리지 못했습니다(인터넷 연결 확인).")
            foot = ("<div style='width:100%;font-size:7.5pt;color:#8A99A3;padding:0 15mm;display:flex;"
                    "justify-content:space-between;font-family:Apple SD Gothic Neo,Malgun Gothic,sans-serif'>"
                    f"<span>탐나워치 기획서 · {TEAM}</span><span><span class='pageNumber'></span> / "
                    "<span class='totalPages'></span></span></div>")
            r = await call("Page.printToPDF", preferCSSPageSize=True, printBackground=True,
                           displayHeaderFooter=True, headerTemplate="<span></span>", footerTemplate=foot)
            out.write_bytes(base64.b64decode(r["data"]))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> None:
    md = prepare(SRC.read_text(encoding="utf-8"))
    html = (HTML.replace("__CSS__", CSS).replace("__MD__", json.dumps(md, ensure_ascii=False))
            .replace("__HOME__", (ROOT / "docs" / "images" / "01_home.png").as_uri())
            .replace("__TEAM__", TEAM).replace("__MEMBERS__", MEMBERS).replace("__DATE__", DATE))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        page = Path(tmp) / "plan.html"
        page.write_text(html, encoding="utf-8")
        asyncio.run(print_pdf(page, OUT, Path(tmp) / "chrome"))
    try:
        from pypdf import PdfReader
        pages = len(PdfReader(str(OUT)).pages)
    except ImportError:
        pages = "?"
    print(f"만들었습니다: {OUT} ({pages}쪽, {OUT.stat().st_size / 1e6:.1f}MB)")


if __name__ == "__main__":
    main()
