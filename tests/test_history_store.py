from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from jupyter_ai_notebook.history_store import (
    gist_filename,
    load_chat_history,
    save_chat_history,
)
from jupyter_ai_notebook.providers import HttpResult


def test_gist_sync_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAT_GIST_TOKEN", "ghp_test_token_123")
    monkeypatch.setenv("CHAT_GIST_ID", "abc123gist")
    settings = {"jupyter_ai_notebook_chats_dir": str(tmp_path / "chats")}
    remote_files: dict[str, dict[str, str]] = {}

    async def fake_fetch(url, method, headers, body, timeout):
        assert url == "https://api.github.com/gists/abc123gist"
        assert headers["Authorization"] == "Bearer ghp_test_token_123"
        if method == "PATCH":
            data = json.loads(body)
            remote_files.update(data["files"])
            return HttpResult(status_code=200, body=json.dumps({"files": remote_files}))
        return HttpResult(status_code=200, body=json.dumps({"files": remote_files}))

    res = asyncio.run(
        save_chat_history(
            settings,
            "welcome.ipynb",
            [{"kind": "user", "text": "hello"}, {"kind": "assistant", "text": "world"}],
            [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "world"}],
            fake_fetch,
        )
    )
    assert res["storage"] == "gist"
    assert res["synced"] is True
    assert gist_filename("welcome.ipynb") in remote_files

    # Simulate a brand-new server/container with empty local disk
    fresh_settings = {"jupyter_ai_notebook_chats_dir": str(tmp_path / "fresh_chats")}
    loaded = asyncio.run(load_chat_history(fresh_settings, "welcome.ipynb", fake_fetch))
    assert loaded["storage"] == "gist"
    assert len(loaded["messages"]) == 2
    assert loaded["messages"][1]["text"] == "world"


def test_gist_clear_writes_empty_file_and_local_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHAT_GIST_TOKEN", "ghp_test_token_123")
    monkeypatch.setenv("CHAT_GIST_ID", "abc123gist")
    settings = {"jupyter_ai_notebook_chats_dir": str(tmp_path / "chats")}

    async def ok_fetch(url, method, headers, body, timeout):
        return HttpResult(status_code=200, body=json.dumps({"files": {}}))

    cleared = asyncio.run(save_chat_history(settings, "nb.ipynb", [], [], ok_fetch))
    assert cleared["count"] == 0
    assert cleared["synced"] is True

    # If GitHub errors, load falls back to local disk cleanly
    monkeypatch.delenv("CHAT_GIST_TOKEN", raising=False)
    asyncio.run(
        save_chat_history(
            settings,
            "nb.ipynb",
            [{"kind": "user", "text": "offline msg"}],
            [{"role": "user", "content": "offline msg"}],
            ok_fetch,
        )
    )
    monkeypatch.setenv("CHAT_GIST_TOKEN", "ghp_test_token_123")

    async def fail_fetch(url, method, headers, body, timeout):
        return HttpResult(status_code=503, body="down")

    fallback = asyncio.run(load_chat_history(settings, "nb.ipynb", fail_fetch))
    assert fallback["storage"] == "local"
    assert fallback["messages"][0]["text"] == "offline msg"
