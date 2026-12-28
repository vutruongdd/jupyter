from __future__ import annotations

import json
from pathlib import Path

import pytest

from jupyter_ai_notebook.config_store import ConfigStore


def test_defaults_and_no_raw_key_exposed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AI_PROVIDER", raising=False)

    store = ConfigStore(settings_path=tmp_path / "settings.json")
    public = store.to_public_dict()
    assert public["active_provider"] == "gemini"
    assert public["language"] == "vi"
    assert public["persist"] is False
    assert public["profiles"]["gemini"]["has_api_key"] is False
    assert public["profiles"]["gemini"]["api_key_source"] == "none"

    secret = "AIzaSyTESTKEY1234567890"
    updated = store.update({"provider": "gemini", "api_key": secret})
    gem = updated["profiles"]["gemini"]
    assert gem["has_api_key"] is True
    assert gem["api_key_source"] == "session"
    assert gem["api_key_preview"] == "AIza...7890"
    assert secret not in json.dumps(updated)


def test_persist_never_writes_api_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    path = tmp_path / "settings.json"
    store = ConfigStore(settings_path=path)

    secret = "sk-super-secret-value-9999"
    store.update(
        {
            "active_provider": "openai_compatible",
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
            "api_key": secret,
            "persist": True,
            "language": "en",
        }
    )

    assert path.is_file()
    raw = path.read_text(encoding="utf-8")
    assert secret not in raw
    assert "api_key" not in raw

    reloaded = ConfigStore(settings_path=path)
    assert reloaded.active_provider == "openai_compatible"
    assert reloaded.language == "en"
    assert reloaded.profiles["openai_compatible"].model == "gpt-4o-mini"
    assert reloaded.profiles["openai_compatible"].effective_api_key() == ("", "none")


def test_origin_change_clears_openai_compatible_session_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = ConfigStore(settings_path=tmp_path / "settings.json")

    store.update(
        {
            "active_provider": "openai_compatible",
            "base_url": "https://api.openai.com/v1",
            "api_key": "sk-openai-key-123456",
        }
    )
    assert store.profiles["openai_compatible"].effective_api_key()[0] == "sk-openai-key-123456"

    # Switching host without supplying a new key MUST clear the previous key
    store.update({"provider": "openai_compatible", "base_url": "http://localhost:11434/v1"})
    assert store.profiles["openai_compatible"].effective_api_key() == ("", "none")


def test_env_key_fallback_and_session_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaENVKEY123456789")
    store = ConfigStore(settings_path=tmp_path / "settings.json")
    assert store.profiles["gemini"].effective_api_key() == ("AIzaENVKEY123456789", "env")

    store.update({"provider": "gemini", "api_key": "AIzaSESSIONKEY9876"})
    assert store.profiles["gemini"].effective_api_key() == ("AIzaSESSIONKEY9876", "session")

    store.update({"provider": "gemini", "clear_api_key": True})
    assert store.profiles["gemini"].effective_api_key() == ("AIzaENVKEY123456789", "env")


def test_rejects_invalid_base_url(tmp_path: Path) -> None:
    store = ConfigStore(settings_path=tmp_path / "settings.json")
    with pytest.raises(ValueError):
        store.update({"provider": "openai_compatible", "base_url": "ftp://evil.example/v1"})
