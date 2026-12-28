"""Session-safe configuration store for Jupyter AI Notebook.

Design guarantees:
- Separate profiles per provider (`gemini` and `openai_compatible`).
- Raw API keys are NEVER written to disk — only kept in backend process memory
  or read from environment variables (`GEMINI_API_KEY`, `OPENAI_API_KEY`).
- When `openai_compatible` base_url origin changes without a new key, the
  in-memory session key is automatically cleared so keys are never leaked
  to a different host.
- `GET /settings` only returns masked key previews and `api_key_source`.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SUPPORTED_PROVIDERS = ("gemini", "openai_compatible")
SUPPORTED_LANGUAGES = ("vi", "en")
SUPPORTED_SPEED_MODES = ("fast", "balanced", "deep")

DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

DEFAULT_OPENAI_COMPAT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_OPENAI_COMPAT_MODEL = "qwen2.5-coder:7b"

DEFAULT_SETTINGS_PATH = Path.home() / ".jupyter" / "jupyter_ai_notebook_settings.json"


def _origin(url: str) -> tuple[str, str]:
    parsed = urlsplit(url.strip())
    return (parsed.scheme.lower(), parsed.netloc.lower())


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}...{key[-4:]}"


def _clean_base_url(url: str, fallback: str) -> str:
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return fallback
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Base URL must start with http:// or https:// and include a host.")
    return cleaned


@dataclass
class ProviderProfile:
    base_url: str
    model: str
    session_api_key: str = ""
    env_var_name: str = ""

    def effective_api_key(self) -> tuple[str, str]:
        """Return (api_key, source) where source is 'session' | 'env' | 'none'."""
        if self.session_api_key:
            return self.session_api_key, "session"
        if self.env_var_name:
            env_val = os.environ.get(self.env_var_name, "").strip()
            if env_val:
                return env_val, "env"
        return "", "none"

    def to_public_dict(self) -> dict[str, Any]:
        key, source = self.effective_api_key()
        return {
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": bool(key),
            "api_key_source": source,
            "api_key_preview": _mask_key(key) if key else "",
        }


@dataclass
class ConfigStore:
    settings_path: Path = field(default_factory=lambda: DEFAULT_SETTINGS_PATH)
    active_provider: str = "gemini"
    language: str = "vi"
    speed_mode: str = "fast"
    persist: bool = False
    profiles: dict[str, ProviderProfile] = field(init=False)

    def __post_init__(self) -> None:
        self.profiles = {
            "gemini": ProviderProfile(
                base_url=DEFAULT_GEMINI_BASE_URL,
                model=DEFAULT_GEMINI_MODEL,
                env_var_name="GEMINI_API_KEY",
            ),
            "openai_compatible": ProviderProfile(
                base_url=DEFAULT_OPENAI_COMPAT_BASE_URL,
                model=DEFAULT_OPENAI_COMPAT_MODEL,
                env_var_name="OPENAI_API_KEY",
            ),
        }
        self._load_persisted_preferences()
        self._apply_env_overrides()

    def _load_persisted_preferences(self) -> None:
        if not self.settings_path.is_file():
            return
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return

        provider = data.get("active_provider")
        if provider in SUPPORTED_PROVIDERS:
            self.active_provider = provider
        lang = data.get("language")
        if lang in SUPPORTED_LANGUAGES:
            self.language = lang
        speed = data.get("speed_mode")
        if speed in SUPPORTED_SPEED_MODES:
            self.speed_mode = speed

        raw_profiles = data.get("profiles")
        if isinstance(raw_profiles, dict):
            for name, profile in self.profiles.items():
                raw = raw_profiles.get(name)
                if not isinstance(raw, dict):
                    continue
                if isinstance(raw.get("base_url"), str) and raw["base_url"].strip():
                    try:
                        profile.base_url = _clean_base_url(raw["base_url"], profile.base_url)
                    except ValueError:
                        pass
                if isinstance(raw.get("model"), str) and raw["model"].strip():
                    profile.model = raw["model"].strip()
        self.persist = True

    def _apply_env_overrides(self) -> None:
        env_provider = os.environ.get("AI_PROVIDER", "").strip().lower()
        if env_provider in SUPPORTED_PROVIDERS:
            self.active_provider = env_provider
        elif (
            not os.environ.get("GEMINI_API_KEY", "").strip()
            and os.environ.get("OPENAI_API_KEY", "").strip()
            and not self.settings_path.is_file()
        ):
            self.active_provider = "openai_compatible"

        env_lang = os.environ.get("AI_LANGUAGE", "").strip().lower()
        if env_lang in SUPPORTED_LANGUAGES:
            self.language = env_lang

        env_base_url = os.environ.get("AI_BASE_URL", "").strip()
        env_model = os.environ.get("AI_MODEL", "").strip()
        active = self.profiles[self.active_provider]
        if env_base_url:
            try:
                active.base_url = _clean_base_url(env_base_url, active.base_url)
            except ValueError:
                pass
        if env_model:
            active.model = env_model

    def _save_preferences_only(self) -> None:
        payload = {
            "active_provider": self.active_provider,
            "language": self.language,
            "speed_mode": self.speed_mode,
            "profiles": {
                name: {
                    "base_url": profile.base_url,
                    "model": profile.model,
                }
                for name, profile in self.profiles.items()
            },
        }
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _remove_persisted_preferences(self) -> None:
        if self.settings_path.exists():
            try:
                self.settings_path.unlink()
            except OSError:
                pass

    def get_active_profile(self, provider: str | None = None) -> tuple[str, ProviderProfile]:
        name = provider or self.active_provider
        if name not in SUPPORTED_PROVIDERS:
            raise ValueError(f"Unsupported provider: {name}")
        return name, self.profiles[name]

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        if "active_provider" in payload:
            provider = str(payload["active_provider"]).strip().lower()
            if provider not in SUPPORTED_PROVIDERS:
                raise ValueError(f"Unsupported provider: {provider}")
            self.active_provider = provider

        if "language" in payload:
            language = str(payload["language"]).strip().lower()
            if language not in SUPPORTED_LANGUAGES:
                raise ValueError(f"Unsupported language: {language}")
            self.language = language

        if "speed_mode" in payload:
            speed = str(payload["speed_mode"]).strip().lower()
            if speed not in SUPPORTED_SPEED_MODES:
                raise ValueError(f"Unsupported speed_mode: {speed}")
            self.speed_mode = speed

        if "persist" in payload:
            self.persist = bool(payload["persist"])

        # Accept either nested `profiles` or flat update targeting `provider` / active provider
        updates: dict[str, dict[str, Any]] = {}
        raw_profiles = payload.get("profiles")
        if isinstance(raw_profiles, dict):
            for name, raw in raw_profiles.items():
                if name in SUPPORTED_PROVIDERS and isinstance(raw, dict):
                    updates[name] = raw

        flat_keys = ("base_url", "model", "api_key", "clear_api_key")
        if any(k in payload for k in flat_keys):
            target = str(payload.get("provider") or self.active_provider).strip().lower()
            if target not in SUPPORTED_PROVIDERS:
                raise ValueError(f"Unsupported provider: {target}")
            merged = dict(updates.get(target, {}))
            for k in flat_keys:
                if k in payload:
                    merged[k] = payload[k]
            updates[target] = merged

        for name, data in updates.items():
            profile = self.profiles[name]
            old_origin = _origin(profile.base_url)

            if "base_url" in data and data["base_url"] is not None:
                fallback = (
                    DEFAULT_GEMINI_BASE_URL
                    if name == "gemini"
                    else DEFAULT_OPENAI_COMPAT_BASE_URL
                )
                new_url = _clean_base_url(str(data["base_url"]), fallback)
                new_origin = _origin(new_url)
                profile.base_url = new_url
                # Clear stored session key when switching hosts without supplying a new key
                if (
                    name == "openai_compatible"
                    and old_origin != new_origin
                    and not str(data.get("api_key") or "").strip()
                ):
                    profile.session_api_key = ""

            if "model" in data and isinstance(data["model"], str) and data["model"].strip():
                profile.model = data["model"].strip()

            if data.get("clear_api_key"):
                profile.session_api_key = ""
            elif "api_key" in data and data["api_key"] is not None:
                new_key = str(data["api_key"]).strip()
                if new_key:
                    profile.session_api_key = new_key

        if self.persist:
            self._save_preferences_only()
        else:
            self._remove_persisted_preferences()

        return self.to_public_dict()

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "active_provider": self.active_provider,
            "language": self.language,
            "speed_mode": self.speed_mode,
            "persist": self.persist,
            "profiles": {
                name: profile.to_public_dict() for name, profile in self.profiles.items()
            },
        }
