from __future__ import annotations

import asyncio
import json

import pytest

from jupyter_ai_notebook.config_store import ProviderProfile
from jupyter_ai_notebook.providers import (
    HttpResult,
    ProviderError,
    extract_suggested_code,
    generate_reply,
    list_models,
)


def test_extract_suggested_code_prefers_python_fence() -> None:
    reply = (
        "Nguyên nhân là sai tên hàm.\n"
        "```text\nold output\n```\n"
        "```python\nimport pandas as pd\ndf.head()\n```\n"
    )
    assert extract_suggested_code(reply) == "import pandas as pd\ndf.head()"


def test_gemini_adapter_uses_header_not_query_param() -> None:
    captured = {}

    async def fake_fetch(url, method, headers, body, timeout):
        captured["url"] = url
        captured["method"] = method
        captured["headers"] = headers
        captured["body"] = json.loads(body)
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "Đây là code:\n```python\nprint(42)\n```"}
                                ]
                            }
                        }
                    ]
                }
            ),
        )

    profile = ProviderProfile(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-3.8-flash",
        session_api_key="AIzaSECRET123456",
    )
    result = asyncio.run(
        generate_reply("gemini", profile, "sys", "user", [], "vi", fake_fetch)
    )
    assert "AIzaSECRET123456" not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "AIzaSECRET123456"
    assert result["suggested_code"] == "print(42)"
    assert result["model"] == "gemini-3.8-flash"


def test_openai_compatible_local_ollama_allows_no_api_key() -> None:
    captured = {}

    async def fake_fetch(url, method, headers, body, timeout):
        captured["url"] = url
        captured["headers"] = headers
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {
                    "choices": [
                        {"message": {"content": "```python\nx = [1, 2, 3]\n```"}}
                    ]
                }
            ),
        )

    profile = ProviderProfile(
        base_url="http://localhost:11434/v1",
        model="qwen2.5-coder:7b",
    )
    result = asyncio.run(
        generate_reply("openai_compatible", profile, "sys", "user", [], "vi", fake_fetch)
    )
    assert captured["url"] == "http://localhost:11434/v1/chat/completions"
    assert "Authorization" not in captured["headers"]
    assert result["suggested_code"] == "x = [1, 2, 3]"


def test_error_mapping_401_and_ollama_offline() -> None:
    async def fetch_401(url, method, headers, body, timeout):
        return HttpResult(status_code=401, body='{"error":{"message":"bad key"}}')

    profile = ProviderProfile(
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        session_api_key="sk-bad",
    )
    with pytest.raises(ProviderError) as exc_info:
        asyncio.run(generate_reply("openai_compatible", profile, "sys", "hi", [], "vi", fetch_401))
    assert exc_info.value.status_code == 401
    assert "API key" in exc_info.value.message

    async def fetch_timeout(url, method, headers, body, timeout):
        return HttpResult(status_code=599, body="Connection refused")

    local = ProviderProfile(base_url="http://localhost:11434/v1", model="llama3.2")
    with pytest.raises(ProviderError) as exc_info2:
        asyncio.run(generate_reply("openai_compatible", local, "sys", "hi", [], "vi", fetch_timeout))
    assert "Ollama" in exc_info2.value.message


def test_gemini_auto_fallback_on_503() -> None:
    tried: list[str] = []

    async def fake_fetch(url, method, headers, body, timeout):
        tried.append(url)
        if "gemini-3.8-flash" in url:
            return HttpResult(
                status_code=503,
                body='{"error":{"message":"high demand"}}',
            )
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {"candidates": [{"content": {"parts": [{"text": "Chào bạn!"}]}}]}
            ),
        )

    profile = ProviderProfile(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-3.8-flash",
        session_api_key="AIzaSECRET123456",
    )
    result = asyncio.run(
        generate_reply("gemini", profile, "sys", "alo", [], "vi", fake_fetch)
    )
    assert len(tried) == 2
    assert "gemini-3.8-flash" in tried[0]
    assert result["model"] == "gemini-3.5-flash-lite"
    assert result["fallback_from"] == "gemini-3.8-flash"
    assert result["reply"] == "Chào bạn!"


def test_gemini_thinking_config_fallback_on_400() -> None:
    calls: list[dict] = []

    async def fake_fetch(url, method, headers, body, timeout):
        payload = json.loads(body)
        calls.append(payload)
        if "thinkingConfig" in payload.get("generationConfig", {}):
            return HttpResult(
                status_code=400,
                body='{"error":{"message":"thinkingConfig not supported"}}',
            )
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {"candidates": [{"content": {"parts": [{"text": "OK!"}]}}]}
            ),
        )

    profile = ProviderProfile(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-3.5-flash-lite",
        session_api_key="AIzaSECRET123456",
    )
    result = asyncio.run(
        generate_reply(
            "gemini", profile, "sys", "hi", [], "vi", fake_fetch, speed_mode="fast"
        )
    )
    assert len(calls) == 2
    assert calls[0]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "minimal"
    assert "thinkingConfig" not in calls[1]["generationConfig"]
    assert result["reply"] == "OK!"


def test_gemini_and_openai_send_images() -> None:
    captured_gem = {}

    async def fake_gem(url, method, headers, body, timeout):
        captured_gem["body"] = json.loads(body)
        return HttpResult(
            status_code=200,
            body=json.dumps({"candidates": [{"content": {"parts": [{"text": "Thấy lỗi SyntaxError trong ảnh"}]}}]}),
        )

    gem_prof = ProviderProfile(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-3.5-flash-lite",
        session_api_key="AIzaSECRET123456",
    )
    imgs = [{"mime_type": "image/png", "data": "iVBORw0KGgo="}]
    r1 = asyncio.run(
        generate_reply("gemini", gem_prof, "sys", "doc anh", [], "vi", fake_gem, images=imgs)
    )
    assert r1["reply"] == "Thấy lỗi SyntaxError trong ảnh"
    parts = captured_gem["body"]["contents"][-1]["parts"]
    assert parts[1]["inline_data"]["mime_type"] == "image/png"
    assert parts[1]["inline_data"]["data"] == "iVBORw0KGgo="

    captured_oai = {}

    async def fake_oai(url, method, headers, body, timeout):
        captured_oai["body"] = json.loads(body)
        return HttpResult(
            status_code=200,
            body=json.dumps({"choices": [{"message": {"content": "I see the chart"}}]}),
        )

    oai_prof = ProviderProfile(
        base_url="https://openrouter.ai/api/v1",
        model="anthropic/claude-opus-5.6",
        session_api_key="sk-or-v1-test",
    )
    r2 = asyncio.run(
        generate_reply("openai_compatible", oai_prof, "sys", "read", [], "en", fake_oai, images=imgs)
    )
    assert r2["reply"] == "I see the chart"
    content = captured_oai["body"]["messages"][-1]["content"]
    assert content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_gemini_circuit_breaker_skips_429_model() -> None:
    from jupyter_ai_notebook.providers import reset_model_cooldowns

    reset_model_cooldowns()
    calls: list[str] = []

    async def fake_fetch(url, method, headers, body, timeout):
        calls.append(url)
        if "gemini-4-hydrogen" in url:
            return HttpResult(status_code=429, body='{"error":{"message":"quota exceeded"}}')
        return HttpResult(
            status_code=200,
            body=json.dumps(
                {"candidates": [{"content": {"parts": [{"text": "OK!"}]}}]}
            ),
        )

    profile = ProviderProfile(
        base_url="https://generativelanguage.googleapis.com/v1beta",
        model="gemini-4-hydrogen",
        session_api_key="AIzaSECRET123456",
    )
    try:
        r1 = asyncio.run(generate_reply("gemini", profile, "sys", "1", [], "vi", fake_fetch))
        assert r1["model"] == "gemini-3.5-flash-lite"
        assert len(calls) == 2

        calls.clear()
        r2 = asyncio.run(generate_reply("gemini", profile, "sys", "2", [], "vi", fake_fetch))
        assert r2["model"] == "gemini-3.5-flash-lite"
        assert r2["fallback_from"] == "gemini-4-hydrogen"
        # Should skip the cooling-down 429 model directly!
        assert len(calls) == 1
    finally:
        reset_model_cooldowns()


def test_list_models_for_openai_compatible() -> None:
    async def fake_fetch(url, method, headers, body, timeout):
        return HttpResult(
            status_code=200,
            body=json.dumps({"data": [{"id": "qwen2.5-coder:7b"}, {"id": "llama3.2"}]}),
        )

    profile = ProviderProfile(base_url="http://localhost:11434/v1", model="qwen2.5-coder:7b")
    models = asyncio.run(list_models("openai_compatible", profile, "vi", fake_fetch))
    assert models == ["llama3.2", "qwen2.5-coder:7b"]
