from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from jupyter_ai_notebook.backup_store import (
    _backup_filename,
    backup_notebook_to_gist,
    restore_notebooks_from_gist_sync,
)
from jupyter_ai_notebook.providers import HttpResult


def test_backup_notebook_to_gist_strips_heavy_images_when_large(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHAT_GIST_TOKEN", "ghp_test_token")
    monkeypatch.setenv("CHAT_GIST_ID", "gist_backup_1")
    captured: dict = {}

    async def fake_fetch(url, method, headers, body, timeout):
        captured["url"] = url
        captured["method"] = method
        captured["body"] = json.loads(body)
        return HttpResult(status_code=200, body="{}")

    big_img = "A" * 1_600_000
    nb = {
        "cells": [
            {
                "cell_type": "code",
                "source": ["print(1)"],
                "outputs": [
                    {
                        "output_type": "display_data",
                        "data": {"image/png": big_img, "text/plain": ["<Figure>"]},
                    }
                ],
            }
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    res = asyncio.run(backup_notebook_to_gist("bai1.ipynb", nb, fake_fetch))
    assert res["ok"] is True
    assert res["cloud_synced"] is True
    fname = _backup_filename("bai1.ipynb")
    env = json.loads(captured["body"]["files"][fname]["content"])
    assert env["path"] == "bai1.ipynb"
    assert "image/png" not in env["content"]
    assert "<Figure>" in env["content"]


def test_backup_skips_when_no_gist_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CHAT_GIST_TOKEN", raising=False)
    monkeypatch.delenv("CHAT_GIST_ID", raising=False)
    monkeypatch.delenv("BACKUP_GIST_ID", raising=False)

    async def should_not_call(*args):
        raise AssertionError("Should not call HTTP without Gist config")

    res = asyncio.run(backup_notebook_to_gist("bai1.ipynb", {"cells": []}, should_not_call))
    assert res["ok"] is True
    assert res["cloud_synced"] is False


def test_restore_notebooks_from_gist_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHAT_GIST_TOKEN", "ghp_test_token")
    monkeypatch.setenv("CHAT_GIST_ID", "gist_backup_1")

    nb_json = json.dumps({"cells": [{"cell_type": "markdown", "source": ["# Saved"]}], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
    envelope = json.dumps({"path": "practice/bai1.ipynb", "encoding": "utf-8", "content": nb_json})
    fake_payload = {"files": {"nb_1234567890abcdef.json": {"content": envelope}}}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps(fake_payload).encode("utf-8")

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _FakeResp())
    count = restore_notebooks_from_gist_sync(tmp_path)
    assert count == 1
    assert (tmp_path / "practice" / "bai1.ipynb").is_file()
