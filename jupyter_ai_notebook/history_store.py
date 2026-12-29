"""Persistent per-notebook AI chat history store.

Supports:
- Permanent cloud sync via a private GitHub Secret Gist when `CHAT_GIST_TOKEN`
  and `CHAT_GIST_ID` environment variables are configured (survives Render Free
  15-minute spin-downs, restarts, and redeploys indefinitely across devices).
- Fast local file cache fallback in `~/.jupyter/jupyter_ai_notebook_chats/`
  when Gist env vars are absent or GitHub is temporarily unreachable.

Never stores API keys or passwords.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .prompts import normalize_history
from .providers import HttpFetch, default_http_fetch

MAX_SYNC_MESSAGES = 120
MAX_SYNC_TURNS = 24
GITHUB_API_BASE = "https://api.github.com"


def gist_filename(notebook_key: str) -> str:
    key = (notebook_key or "").strip() or "default"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return f"chat_{digest}.json"


def local_chat_path(settings: dict[str, Any], notebook_key: str) -> Path:
    base = settings.get("jupyter_ai_notebook_chats_dir")
    chats_dir = Path(base) if base else Path.home() / ".jupyter" / "jupyter_ai_notebook_chats"
    key = (notebook_key or "").strip() or "default"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return chats_dir / f"{digest}.json"


def sanitize_sync_messages(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw[-MAX_SYNC_MESSAGES:]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        text = str(item.get("text") or "")
        if kind not in ("user", "assistant") or not text:
            continue
        rec: dict[str, str] = {"kind": kind, "text": text[:16_000]}
        for field_name in ("suggestedCode", "originalCodeSnapshot", "meta"):
            val = item.get(field_name)
            if isinstance(val, str) and val:
                rec[field_name] = val[:16_000]
        out.append(rec)
    return out


def _gist_config() -> tuple[str, str]:
    token = os.environ.get("CHAT_GIST_TOKEN", "").strip()
    gist_id = os.environ.get("CHAT_GIST_ID", "").strip()
    return token, gist_id


def _gist_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "jupyter-ai-notebook",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _read_local(settings: dict[str, Any], notebook_key: str) -> dict[str, Any]:
    path = local_chat_path(settings, notebook_key)
    if not path.is_file():
        return {"messages": [], "history": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"messages": [], "history": []}
    if not isinstance(data, dict):
        return {"messages": [], "history": []}
    return {
        "messages": sanitize_sync_messages(data.get("messages")),
        "history": normalize_history(data.get("history"))[-MAX_SYNC_TURNS:],
    }


def _write_local(
    settings: dict[str, Any],
    notebook_key: str,
    messages: list[dict[str, str]],
    history: list[dict[str, str]],
) -> None:
    path = local_chat_path(settings, notebook_key)
    if not messages:
        if path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"notebook": notebook_key, "messages": messages, "history": history}, ensure_ascii=False),
        encoding="utf-8",
    )


async def load_chat_history(
    settings: dict[str, Any],
    notebook_key: str,
    http_fetch: HttpFetch = default_http_fetch,
) -> dict[str, Any]:
    """Load chat history from GitHub Secret Gist (if configured) or local cache."""
    token, gist_id = _gist_config()
    if token and gist_id:
        url = f"{GITHUB_API_BASE}/gists/{gist_id}"
        try:
            res = await http_fetch(url, "GET", _gist_headers(token), None, 15.0)
            if res.status_code == 200:
                payload = json.loads(res.body)
                files = payload.get("files") if isinstance(payload, dict) else None
                fname = gist_filename(notebook_key)
                if isinstance(files, dict) and fname in files:
                    file_obj = files[fname] or {}
                    raw_content = str(file_obj.get("content") or "").strip()
                    if raw_content:
                        parsed = json.loads(raw_content)
                        msgs = sanitize_sync_messages(parsed.get("messages"))
                        hist = normalize_history(parsed.get("history"))[-MAX_SYNC_TURNS:]
                        try:
                            _write_local(settings, notebook_key, msgs, hist)
                        except OSError:
                            pass
                        return {
                            "notebook": notebook_key,
                            "messages": msgs,
                            "history": hist,
                            "storage": "gist",
                        }
                return {
                    "notebook": notebook_key,
                    "messages": [],
                    "history": [],
                    "storage": "gist",
                }
        except Exception:
            # Fall back to local cache if GitHub is momentarily unreachable
            pass

    local = _read_local(settings, notebook_key)
    return {
        "notebook": notebook_key,
        "messages": local["messages"],
        "history": local["history"],
        "storage": "local",
    }


async def save_chat_history(
    settings: dict[str, Any],
    notebook_key: str,
    raw_messages: Any,
    raw_history: Any,
    http_fetch: HttpFetch = default_http_fetch,
) -> dict[str, Any]:
    """Save chat history to local cache and (if configured) GitHub Secret Gist."""
    messages = sanitize_sync_messages(raw_messages)
    history = normalize_history(raw_history)[-MAX_SYNC_TURNS:]
    _write_local(settings, notebook_key, messages, history)

    token, gist_id = _gist_config()
    storage = "local"
    synced = False
    if token and gist_id:
        storage = "gist"
        fname = gist_filename(notebook_key)
        content = json.dumps(
            {"notebook": notebook_key, "messages": messages, "history": history},
            ensure_ascii=False,
            indent=2,
        )
        body = json.dumps({"files": {fname: {"content": content}}}, ensure_ascii=False)
        url = f"{GITHUB_API_BASE}/gists/{gist_id}"
        try:
            res = await http_fetch(url, "PATCH", _gist_headers(token), body, 15.0)
            synced = res.status_code == 200
            if not synced:
                error_msg = f"HTTP {res.status_code}"
            else:
                error_msg = ""
        except Exception as exc:
            synced = False
            error_msg = str(exc)[:120]
    else:
        error_msg = ""

    out: dict[str, Any] = {
        "ok": True,
        "count": len(messages),
        "storage": storage,
        "synced": synced if storage == "gist" else True,
    }
    if error_msg:
        out["sync_error"] = error_msg
    return out
