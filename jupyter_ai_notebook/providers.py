"""Async AI provider adapters (Gemini REST & OpenAI-compatible REST).

Uses Tornado's AsyncHTTPClient (already installed with jupyter_server) so this
extension has zero extra runtime dependencies.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from tornado.httpclient import AsyncHTTPClient, HTTPClientError, HTTPRequest

from .config_store import ProviderProfile

_CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)\s*\n(.*?)```", re.DOTALL)

# Ordered fallback chain for Gemini when the selected model hits 503/429/404/timeout.
# Prefers strong, fast models verified live on Google's Generative Language API.
GEMINI_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-flash-lite-latest",
    "gemini-3.8-flash",
)
_RETRYABLE_STATUS_CODES = {404, 429, 500, 502, 503, 504, 599}
_SPEED_TO_THINKING_LEVEL = {
    "fast": "minimal",
    "balanced": "low",
    "deep": "high",
}

# Lightweight in-memory circuit breaker so models hitting 429/404 are temporarily
# skipped instead of wasting a round-trip on every single message.
_MODEL_COOLDOWNS: dict[str, float] = {}
_COOLDOWN_SECONDS = {
    404: 3600.0,  # retired model
    429: 300.0,   # quota/rate limit
    503: 45.0,    # high-demand spike
}


def reset_model_cooldowns() -> None:
    _MODEL_COOLDOWNS.clear()


def _is_model_cooling_down(model_name: str, now: float | None = None) -> bool:
    ts = _MODEL_COOLDOWNS.get(model_name)
    if ts is None:
        return False
    cur = time.monotonic() if now is None else now
    if cur >= ts:
        _MODEL_COOLDOWNS.pop(model_name, None)
        return False
    return True


def _mark_model_cooldown(model_name: str, status_code: int) -> None:
    ttl = _COOLDOWN_SECONDS.get(status_code)
    if ttl:
        _MODEL_COOLDOWNS[model_name] = time.monotonic() + ttl


class ProviderError(Exception):
    """User-facing error raised by AI provider calls."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass
class HttpResult:
    status_code: int
    body: str


HttpFetch = Callable[[str, str, dict[str, str], str | None, float], Awaitable[HttpResult]]


async def default_http_fetch(
    url: str,
    method: str,
    headers: dict[str, str],
    body: str | None,
    timeout: float = 60.0,
) -> HttpResult:
    client = AsyncHTTPClient()
    req = HTTPRequest(
        url=url,
        method=method,
        headers=headers,
        body=body.encode("utf-8") if body is not None and method != "GET" else None,
        connect_timeout=15.0,
        request_timeout=timeout,
    )
    try:
        resp = await client.fetch(req, raise_error=False)
    except HTTPClientError as exc:
        if exc.response is not None:
            return HttpResult(
                status_code=exc.code,
                body=exc.response.body.decode("utf-8", errors="replace"),
            )
        raise ProviderError(str(exc), status_code=502) from exc
    except OSError as exc:
        raise ProviderError(str(exc), status_code=502) from exc

    return HttpResult(
        status_code=resp.code,
        body=resp.body.decode("utf-8", errors="replace") if resp.body else "",
    )


def extract_suggested_code(text: str) -> str:
    """Extract the most relevant Python code block from an AI reply."""
    matches = _CODE_FENCE_RE.findall(text or "")
    if not matches:
        return ""
    python_blocks = [code.strip("\n") for lang, code in matches if lang.lower() in ("python", "py")]
    if python_blocks:
        return python_blocks[-1]
    generic_blocks = [code.strip("\n") for lang, code in matches if lang.strip() == ""]
    if generic_blocks:
        return generic_blocks[-1]
    return ""


def _friendly_http_error(
    provider: str,
    status_code: int,
    body: str,
    base_url: str,
    language: str = "vi",
) -> ProviderError:
    detail = ""
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif isinstance(err, str):
                detail = err
    except json.JSONDecodeError:
        detail = body.strip()[:240]

    is_vi = language == "vi"
    if status_code in (401, 403):
        msg = (
            "API key không hợp lệ hoặc không có quyền truy cập. Kiểm tra lại trong phần Cài đặt AI."
            if is_vi
            else "Invalid or unauthorized API key. Please check your AI Settings."
        )
    elif status_code == 404:
        msg = (
            f"Không tìm thấy model hoặc endpoint ({base_url}). Kiểm tra lại tên model và Base URL."
            if is_vi
            else f"Model or endpoint not found ({base_url}). Check model name and Base URL."
        )
    elif status_code == 429:
        msg = (
            "Đã vượt giới hạn gọi API (rate limit). Hãy chờ một lát rồi thử lại."
            if is_vi
            else "API rate limit exceeded. Please wait a moment and try again."
        )
    elif status_code == 599:
        if "localhost" in base_url or "127.0.0.1" in base_url:
            msg = (
                f"Không kết nối được tới server AI local tại {base_url}. Hãy chắc chắn Ollama/LM Studio đang chạy."
                if is_vi
                else f"Could not connect to local AI server at {base_url}. Make sure Ollama/LM Studio is running."
            )
        else:
            msg = (
                "Hết thời gian chờ hoặc không kết nối được tới máy chủ AI. Kiểm tra mạng và thử lại."
                if is_vi
                else "Request timed out or could not reach the AI server. Check your network and retry."
            )
    else:
        msg = (
            f"Lỗi từ nhà cung cấp AI ({provider}, HTTP {status_code})."
            if is_vi
            else f"AI provider error ({provider}, HTTP {status_code})."
        )

    if detail:
        msg = f"{msg} ({detail[:200]})"
    return ProviderError(msg, status_code=status_code if 400 <= status_code < 600 else 502)


async def call_gemini(
    profile: ProviderProfile,
    system_prompt: str,
    user_prompt: str,
    history: list[dict[str, str]],
    language: str = "vi",
    http_fetch: HttpFetch = default_http_fetch,
    model_override: str | None = None,
    timeout: float = 30.0,
    speed_mode: str = "fast",
    images: list[dict[str, str]] | None = None,
) -> str:
    api_key, _ = profile.effective_api_key()
    if not api_key:
        raise ProviderError(
            "Chưa cấu hình Gemini API key. Mở nút Cài đặt AI (⚙) để nhập key."
            if language == "vi"
            else "Gemini API key is not configured. Open AI Settings (⚙) to enter a key.",
            status_code=400,
        )

    model_name = (model_override or profile.model).strip()
    contents: list[dict[str, Any]] = []
    for turn in history:
        role = "model" if turn["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": turn["content"]}]})
    user_parts: list[dict[str, Any]] = [{"text": user_prompt}]
    for img in images or []:
        user_parts.append(
            {
                "inline_data": {
                    "mime_type": img["mime_type"],
                    "data": img["data"],
                }
            }
        )
    contents.append({"role": "user", "parts": user_parts})

    thinking_level = _SPEED_TO_THINKING_LEVEL.get(speed_mode, "minimal")
    gen_config: dict[str, Any] = {"temperature": 0.2}
    if thinking_level:
        gen_config["thinkingConfig"] = {"thinkingLevel": thinking_level}

    payload: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": gen_config,
    }
    url = f"{profile.base_url}/models/{model_name}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    result = await http_fetch(url, "POST", headers, json.dumps(payload), timeout)

    # Some models (e.g., older or Pro variants) reject minimal thinkingLevel with 400.
    # Retry cleanly without thinkingConfig instead of failing.
    if (
        result.status_code == 400
        and "thinkingConfig" in gen_config
        and "thinking" in result.body.lower()
    ):
        gen_config.pop("thinkingConfig", None)
        result = await http_fetch(url, "POST", headers, json.dumps(payload), timeout)

    if result.status_code != 200:
        raise _friendly_http_error("gemini", result.status_code, result.body, profile.base_url, language)

    try:
        data = json.loads(result.body)
        candidates = data.get("candidates") or []
        parts = candidates[0]["content"]["parts"]
        text = "".join(str(p.get("text") or "") for p in parts if not p.get("thought")).strip()
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError(
            "Phản hồi từ Gemini không đúng định dạng mong đợi."
            if language == "vi"
            else "Unexpected response format from Gemini.",
            status_code=502,
        ) from exc

    if not text:
        raise ProviderError(
            "Gemini trả về phản hồi rỗng. Thử hỏi lại rõ ràng hơn."
            if language == "vi"
            else "Gemini returned an empty response. Try rephrasing your prompt.",
            status_code=502,
        )
    return text


async def call_openai_compatible(
    profile: ProviderProfile,
    system_prompt: str,
    user_prompt: str,
    history: list[dict[str, str]],
    language: str = "vi",
    http_fetch: HttpFetch = default_http_fetch,
    images: list[dict[str, str]] | None = None,
) -> str:
    api_key, _ = profile.effective_api_key()
    is_local = "localhost" in profile.base_url or "127.0.0.1" in profile.base_url
    if not api_key and not is_local:
        raise ProviderError(
            "Chưa cấu hình API key cho endpoint này. Mở Cài đặt AI (⚙) để nhập key."
            if language == "vi"
            else "API key is not configured for this endpoint. Open AI Settings (⚙) to enter a key.",
            status_code=400,
        )

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    messages.extend(history)
    if images:
        content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
        for img in images:
            data_url = f"data:{img['mime_type']};base64,{img['data']}"
            content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
        messages.append({"role": "user", "content": content_parts})
    else:
        messages.append({"role": "user", "content": user_prompt})

    payload = {
        "model": profile.model,
        "messages": messages,
        "temperature": 0.2,
    }
    url = f"{profile.base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    result = await http_fetch(url, "POST", headers, json.dumps(payload), 90.0)
    if result.status_code != 200:
        raise _friendly_http_error(
            "openai_compatible", result.status_code, result.body, profile.base_url, language
        )

    try:
        data = json.loads(result.body)
        text = str(data["choices"][0]["message"]["content"] or "").strip()
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError(
            "Phản hồi từ server OpenAI-compatible không đúng định dạng mong đợi."
            if language == "vi"
            else "Unexpected response format from OpenAI-compatible server.",
            status_code=502,
        ) from exc

    if not text:
        raise ProviderError(
            "Model trả về phản hồi rỗng."
            if language == "vi"
            else "The model returned an empty response.",
            status_code=502,
        )
    return text


async def generate_reply(
    provider: str,
    profile: ProviderProfile,
    system_prompt: str,
    user_prompt: str,
    history: list[dict[str, str]],
    language: str = "vi",
    http_fetch: HttpFetch = default_http_fetch,
    allow_fallback: bool = True,
    speed_mode: str = "fast",
    images: list[dict[str, str]] | None = None,
) -> dict[str, str]:
    used_model = profile.model
    fallback_from = ""

    if provider == "gemini":
        ordered = [profile.model]
        if allow_fallback:
            for fb in GEMINI_FALLBACK_MODELS:
                if fb not in ordered:
                    ordered.append(fb)

        # Prefer models not currently cooling down; if all are cooling down, try them all
        healthy = [m for m in ordered if not _is_model_cooling_down(m)]
        candidates = healthy if (allow_fallback and healthy) else ordered

        last_error: ProviderError | None = None
        reply = ""
        for idx, candidate in enumerate(candidates):
            try:
                reply = await call_gemini(
                    profile,
                    system_prompt,
                    user_prompt,
                    history,
                    language,
                    http_fetch,
                    model_override=candidate,
                    timeout=18.0 if idx == 0 else 12.0,
                    speed_mode=speed_mode,
                    images=images,
                )
                used_model = candidate
                if candidate != profile.model:
                    fallback_from = profile.model
                break
            except ProviderError as exc:
                last_error = exc
                if allow_fallback and exc.status_code in _COOLDOWN_SECONDS:
                    _mark_model_cooldown(candidate, exc.status_code)
                # Stop immediately on auth/config errors (400, 401, 403)
                if exc.status_code not in _RETRYABLE_STATUS_CODES:
                    raise
        else:
            if last_error is not None:
                raise last_error
            raise ProviderError("No Gemini model responded.", status_code=503)
    elif provider == "openai_compatible":
        reply = await call_openai_compatible(
            profile, system_prompt, user_prompt, history, language, http_fetch, images=images
        )
    else:
        raise ProviderError(f"Unsupported provider: {provider}", status_code=400)

    out: dict[str, str] = {
        "reply": reply,
        "suggested_code": extract_suggested_code(reply),
        "provider": provider,
        "model": used_model,
    }
    if fallback_from:
        out["fallback_from"] = fallback_from
    return out


async def list_models(
    provider: str,
    profile: ProviderProfile,
    language: str = "vi",
    http_fetch: HttpFetch = default_http_fetch,
) -> list[str]:
    api_key, _ = profile.effective_api_key()
    headers = {"Accept": "application/json"}
    if provider == "gemini":
        if not api_key:
            raise ProviderError(
                "Cần Gemini API key để tải danh sách model."
                if language == "vi"
                else "Gemini API key is required to list models.",
                status_code=400,
            )
        headers["x-goog-api-key"] = api_key
        url = f"{profile.base_url}/models"
    elif provider == "openai_compatible":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        url = f"{profile.base_url}/models"
    else:
        raise ProviderError(f"Unsupported provider: {provider}", status_code=400)

    result = await http_fetch(url, "GET", headers, None, 20.0)
    if result.status_code != 200:
        raise _friendly_http_error(provider, result.status_code, result.body, profile.base_url, language)

    try:
        data = json.loads(result.body)
    except json.JSONDecodeError as exc:
        raise ProviderError("Invalid JSON response when listing models.", status_code=502) from exc

    models: list[str] = []
    if provider == "gemini":
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            name = str(item.get("name") or "").removeprefix("models/").strip()
            if name:
                models.append(name)
    else:
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))

    return sorted(set(models))
