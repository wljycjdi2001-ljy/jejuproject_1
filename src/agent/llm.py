"""Gemini 연결 (AI 모드).

- API 키는 환경변수 GEMINI_API_KEY 또는 프로젝트의 .env 에서 읽는다. 키는 화면·로그에 쓰지 않는다.
- 접속 주소: generativelanguage.googleapis.com (기획서에 미리 밝힌 주소)만 쓴다.
- 한 요청당 호출 최대 3회(센터가 비용 부담). 연결·차단(DLP) 오류가 나면 호출한 쪽이 기본 모드로 전환한다.
- 보낸 내용은 작업 폴더의 ai_log.jsonl에 남긴다(작업 종료 시 함께 삭제).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ..config import ROOT

# 쓸 모델 순서: 앞의 모델이 없어지면(404) 다음 모델로 넘어간다. .env의 GEMINI_MODEL로 바꿀 수 있다.
# (2026.11 확인: gemini-2.5-flash는 신규 사용자에게 더 이상 제공되지 않음)
MODELS = ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash")
MODEL = MODELS[0]
MAX_CALLS = 3
TIMEOUT_MS = 30_000
# 생각하는 양: 도구 고르기는 단순한 판단이라 LOW로 충분(응답이 빨라지고 비용도 줄어듦). .env의 GEMINI_THINKING으로 바꿀 수 있다.
THINKING = "LOW"


class LLMUnavailable(RuntimeError):
    """키가 없거나, 패키지가 없거나, 연결이 막혔을 때."""


def _env(name: str) -> str | None:
    v = os.environ.get(name, "").strip()
    if v:
        return v
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None


def api_key() -> str | None:
    return _env("GEMINI_API_KEY")


def models() -> list[str]:
    first = _env("GEMINI_MODEL")
    return ([first] if first else []) + [m for m in MODELS if m != first]


def available() -> bool:
    if os.environ.get("TAMNA_AI", "").lower() == "off":     # 시험·오프라인 실행용 스위치
        return False
    if not api_key():
        return False
    try:
        import google.genai  # noqa: F401
    except ImportError:
        return False
    return True


def explain(e: Exception) -> str:
    """오류를 이용자가 알아들을 말로 (키 값은 넣지 않는다)."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    msg = str(e)
    if code == 404 or "NOT_FOUND" in msg:
        return "지정한 AI 모델을 쓸 수 없습니다(.env의 GEMINI_MODEL 확인)"
    if code in (401, 403) or "API_KEY_INVALID" in msg or "PERMISSION_DENIED" in msg:
        return "AI 키가 올바르지 않거나 권한이 없습니다(.env의 GEMINI_API_KEY 확인)"
    if code == 402 or "credits are depleted" in msg:
        return "AI 사용 크레딧이 없습니다(Google AI Studio에서 결제·크레딧 확인)"
    if code == 429 or "RESOURCE_EXHAUSTED" in msg:
        return "AI 사용 한도를 넘었습니다(잠시 뒤 다시 시도)"
    if "timed out" in msg.lower() or "timeout" in type(e).__name__.lower():
        return "AI 응답이 늦어 시간이 초과됐습니다"
    return f"AI에 연결하지 못했습니다(인터넷·보안 프로그램 차단 가능, {type(e).__name__})"


class Gemini:
    def __init__(self, log_path: Path | None = None):
        key = api_key()
        if not key:
            raise LLMUnavailable("GEMINI_API_KEY가 설정되지 않았습니다.")
        try:
            from google import genai
            from google.genai import types
        except ImportError as e:
            raise LLMUnavailable("google-genai 패키지가 설치되지 않았습니다.") from e
        self.types = types
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_MS))
        self.calls = 0
        self.log_path = log_path
        self.models = models()
        self.model = self.models[0]

    def _log(self, kind: str, payload) -> None:
        if not self.log_path:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "kind": kind, "payload": payload},
                               ensure_ascii=False, default=str) + "\n")

    def generate(self, contents, system: str, tools=None, force_text: bool = False):
        if self.calls >= MAX_CALLS:
            raise LLMUnavailable("한 요청당 AI 호출 한도(3회)를 넘었습니다.")
        t = self.types
        cfg = t.GenerateContentConfig(
            system_instruction=system, temperature=0.2,
            tools=None if force_text or not tools else tools,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=t.ThinkingConfig(thinking_level=(_env("GEMINI_THINKING") or THINKING).upper()),
        )
        self.calls += 1
        self._log("send", [c.model_dump(exclude_none=True) if hasattr(c, "model_dump") else c for c in contents][-3:])
        while True:
            try:
                resp = self.client.models.generate_content(model=self.model, contents=contents, config=cfg)
                break
            except Exception as e:  # noqa: BLE001 — 네트워크·DLP·키 오류 모두 기본 모드로 전환
                gone = getattr(e, "code", None) == 404 or "NOT_FOUND" in str(e)
                nxt = self.models.index(self.model) + 1
                if gone and nxt < len(self.models):        # 모델이 없어졌으면 다음 모델로 (호출 수는 그대로)
                    self.model = self.models[nxt]
                    continue
                raise LLMUnavailable(explain(e)) from e
        self._log("recv", resp.text if not resp.function_calls else [fc.model_dump() for fc in resp.function_calls])
        return resp

    def declarations(self, specs: dict):
        t = self.types
        decls = []
        for name, spec in specs.items():
            props = {k: t.Schema(type=typ.upper(), description=desc) for k, (typ, desc) in spec["params"].items()}
            decls.append(t.FunctionDeclaration(
                name=name, description=spec["description"],
                parameters=t.Schema(type="OBJECT", properties=props) if props else None))
        return [t.Tool(function_declarations=decls)]
