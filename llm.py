"""llm.py — 9~14주차 공통 LLM 래퍼 (openai | ollama | mock)

chat(messages, stream=True, temperature=0.2, json_mode=False) -> str | Iterator[str]
get_provider() -> str   # st.secrets → 환경변수 PROVIDER → "mock"

14주차 mock: 받은(=마스킹된) 마지막 사용자 문장을 그대로 인용해
"다음 내용을 받았습니다: …" 라고 답합니다. LLM에 원문이 아니라 마스킹본이
전달되는지 눈으로 확인하는 용도입니다.
"""
from __future__ import annotations

import json
import os
import time
from typing import Iterator

OPENAI_MODEL_DEFAULT = "gpt-4o-mini"
OLLAMA_MODEL_DEFAULT = "qwen2.5:1.5b"
# 127.0.0.1 을 기본으로: Windows 에서 localhost 는 IPv6 를 먼저 시도해 요청마다 약 2초 늦어짐
# 다른 주소·포트의 Ollama 는 환경변수 OLLAMA_HOST (예: http://127.0.0.1:11434) 로 지정
def _ollama_url() -> str:
    host = (os.environ.get("OLLAMA_HOST") or "127.0.0.1:11434").strip().rstrip("/")
    host = host.split("://", 1)[-1].replace("0.0.0.0", "127.0.0.1")  # 서버용 설정 0.0.0.0 대비
    return f"http://{host if ':' in host else host + ':11434'}/api/chat"


OLLAMA_URL = _ollama_url()


def _secret(key: str, default: str | None = None) -> str | None:
    """st.secrets → 환경변수 순서로 값을 찾는다. secrets.toml이 없어도 오류 없이 넘어감."""
    try:
        import streamlit as st
        if key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.environ.get(key, default)


def get_provider() -> str:
    """사용할 LLM 공급자: openai | ollama | mock (알 수 없는 값은 mock)."""
    p = (_secret("PROVIDER", "mock") or "mock").strip().lower()
    return p if p in ("openai", "ollama", "mock") else "mock"


def _mock_text(messages: list[dict]) -> str:
    """마지막 사용자 메시지를 그대로 인용(마스킹 확인용)."""
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    return (f"다음 내용을 받았습니다: \"{last}\"\n"
            "(mock 모드 응답입니다. [가려짐] 표시가 보이면 LLM에 마스킹본만 전달된 것입니다.)")


def _mock_stream(text: str) -> Iterator[str]:
    for ch in text:  # 한 글자씩 yield → 스트리밍 흉내
        time.sleep(0.003)
        yield ch


def error_message(e: Exception) -> str:
    """LLM 호출 예외 → 화면용 한국어 안내. 예외 원문에는 키·입력 일부가 섞일 수 있어 '종류'만 쓴다."""
    name = type(e).__name__
    if name == "AuthenticationError":
        hint = "OPENAI_API_KEY 가 올바르지 않습니다(401). secrets 의 키를 확인하세요."
    elif "Timeout" in name:
        hint = "응답 시간이 초과되었습니다. 잠시 후 다시 시도하세요."
    elif get_provider() == "openai":
        hint = "인터넷 연결과 OPENAI_API_KEY·OPENAI_BASE_URL 을 확인하세요."
    else:
        hint = "Ollama 실행·모델(ollama pull qwen2.5:1.5b)을 확인하세요."
    return f"LLM 호출 실패({name}). {hint} 또는 PROVIDER=mock 으로 실습하세요."


def _openai(messages, stream, temperature, json_mode):
    from openai import OpenAI
    # OPENAI_BASE_URL(선택): 학교 프록시나 Ollama(http://127.0.0.1:11434/v1) 같은 OpenAI 호환 서버
    base_url = _secret("OPENAI_BASE_URL") or None
    # timeout 60초 + 재시도 1번 → 서버가 멈춰도 약 2분 안에 끝남(SDK 기본은 600초 × 3번)
    client = OpenAI(api_key=_secret("OPENAI_API_KEY"), base_url=base_url, timeout=60, max_retries=1)
    kw = {"model": _secret("OPENAI_MODEL", OPENAI_MODEL_DEFAULT), "messages": messages,
          "temperature": temperature, "stream": stream,
          # 출력 상한 400토큰(비용 관리, Ollama num_predict 와 같음): OpenAI 최신 모델은 max_completion_tokens,
          # Ollama·프록시 등 호환 서버는 max_tokens 를 읽는다
          ("max_tokens" if base_url else "max_completion_tokens"): 400}
    if json_mode:
        kw["response_format"] = {"type": "json_object"}
    resp = client.chat.completions.create(**kw)
    if not stream:
        return resp.choices[0].message.content or ""
    return (c.choices[0].delta.content or "" for c in resp if c.choices)


def _ollama(messages, stream, temperature, json_mode):
    import requests
    body = {"model": _secret("OLLAMA_MODEL", OLLAMA_MODEL_DEFAULT), "messages": messages,
            "stream": stream, "options": {"temperature": temperature, "num_ctx": 2048,
                        "num_predict": 400}}  # 답 길이 상한: 작은 모델의 반복 폭주 방지
    if json_mode:
        body["format"] = "json"
    r = requests.post(OLLAMA_URL, json=body, stream=stream, timeout=120)
    r.raise_for_status()
    if not stream:
        return r.json()["message"]["content"]
    return (json.loads(ln).get("message", {}).get("content", "") for ln in r.iter_lines() if ln)


def chat(messages: list[dict], stream: bool = True, temperature: float = 0.2,
         json_mode: bool = False) -> str | Iterator[str]:
    """공통 진입점. stream=True면 글자 조각 Iterator, False면 전체 문자열."""
    provider = get_provider()
    if provider == "openai":
        return _openai(messages, stream, temperature, json_mode)
    if provider == "ollama":
        return _ollama(messages, stream, temperature, json_mode)
    text = _mock_text(messages)
    return _mock_stream(text) if stream else text


if __name__ == "__main__":
    print(get_provider(), "→", chat([{"role": "user", "content": "안녕하세요"}], stream=False))
