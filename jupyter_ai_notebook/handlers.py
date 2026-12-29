"""Tornado API handlers registered under {base_url}/jupyter-ai-notebook/."""

from __future__ import annotations

import json
from typing import Any

from jupyter_server.base.handlers import APIHandler
from jupyter_server.utils import url_path_join
from tornado import web

from .config_store import ConfigStore
from .data_context import build_workspace_files_summary
from .prompts import (
    VALID_MODES,
    build_system_prompt,
    build_user_prompt,
    normalize_history,
)
from .providers import ProviderError, default_http_fetch, generate_reply, list_models


class _BaseAIHandler(APIHandler):
    @property
    def store(self) -> ConfigStore:
        store = self.settings.get("jupyter_ai_notebook_config")
        if store is None:
            store = ConfigStore()
            self.settings["jupyter_ai_notebook_config"] = store
        return store

    @property
    def http_fetch(self):
        return self.settings.get("jupyter_ai_notebook_http_fetch", default_http_fetch)

    def _read_json_body(self) -> dict[str, Any]:
        raw = self.get_json_body()
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("Request JSON body must be an object.")
        return raw

    def _write_error_json(self, status_code: int, message: str) -> None:
        self.set_status(status_code)
        self.finish(json.dumps({"error": message}, ensure_ascii=False))


class SettingsHandler(_BaseAIHandler):
    @web.authenticated
    def get(self) -> None:
        self.finish(json.dumps(self.store.to_public_dict(), ensure_ascii=False))

    @web.authenticated
    def post(self) -> None:
        try:
            body = self._read_json_body()
            updated = self.store.update(body)
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return
        self.finish(json.dumps(updated, ensure_ascii=False))


class SettingsTestHandler(_BaseAIHandler):
    @web.authenticated
    async def post(self) -> None:
        try:
            body = self._read_json_body()
            provider_override = body.get("provider")
            provider, profile = self.store.get_active_profile(
                str(provider_override).strip().lower() if provider_override else None
            )
            result = await generate_reply(
                provider=provider,
                profile=profile,
                system_prompt="Reply with exactly: OK",
                user_prompt="ping",
                history=[],
                language=self.store.language,
                http_fetch=self.http_fetch,
                allow_fallback=False,
            )
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return
        except ProviderError as exc:
            self._write_error_json(exc.status_code, exc.message)
            return

        self.finish(
            json.dumps(
                {
                    "ok": True,
                    "provider": result["provider"],
                    "model": result["model"],
                    "reply": result["reply"][:120],
                },
                ensure_ascii=False,
            )
        )


class ModelsHandler(_BaseAIHandler):
    @web.authenticated
    async def post(self) -> None:
        try:
            body = self._read_json_body()
            provider_override = body.get("provider")
            provider, profile = self.store.get_active_profile(
                str(provider_override).strip().lower() if provider_override else None
            )
            models = await list_models(
                provider=provider,
                profile=profile,
                language=self.store.language,
                http_fetch=self.http_fetch,
            )
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return
        except ProviderError as exc:
            self._write_error_json(exc.status_code, exc.message)
            return

        self.finish(json.dumps({"provider": provider, "models": models}, ensure_ascii=False))


class ChatHandler(_BaseAIHandler):
    @web.authenticated
    async def post(self) -> None:
        try:
            body = self._read_json_body()
            mode = str(body.get("mode") or "chat").strip().lower()
            if mode not in VALID_MODES:
                raise ValueError(f"Unsupported mode: {mode}")
            message = str(body.get("message") or "")
            notebook_context = body.get("notebook_context")
            if isinstance(notebook_context, dict):
                cm = self.settings.get("contents_manager")
                root_dir = getattr(cm, "root_dir", None) or self.settings.get("server_root_dir")
                active_src = ""
                if isinstance(notebook_context.get("active_cell"), dict):
                    active_src = str(notebook_context["active_cell"].get("source") or "")
                ws_summary = build_workspace_files_summary(
                    root_dir=root_dir,
                    notebook_name=str(notebook_context.get("notebook_name") or ""),
                    query_hint=f"{message}\n{active_src}",
                )
                if ws_summary:
                    notebook_context = dict(notebook_context)
                    notebook_context["workspace_files"] = ws_summary
            history = normalize_history(body.get("history"))
            language = str(body.get("language") or self.store.language).strip().lower()
            if language not in ("vi", "en"):
                language = self.store.language
            speed_mode = str(body.get("speed_mode") or self.store.speed_mode).strip().lower()
            if speed_mode not in ("fast", "balanced", "deep"):
                speed_mode = self.store.speed_mode

            provider, profile = self.store.get_active_profile()
            system_prompt = build_system_prompt(mode, language)
            user_prompt = build_user_prompt(mode, message, notebook_context, language)
            result = await generate_reply(
                provider=provider,
                profile=profile,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                history=history,
                language=language,
                http_fetch=self.http_fetch,
                speed_mode=speed_mode,
            )
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return
        except ProviderError as exc:
            self._write_error_json(exc.status_code, exc.message)
            return

        self.finish(json.dumps(result, ensure_ascii=False))


def setup_handlers(web_app) -> None:
    host_pattern = r".*$"
    base_url = web_app.settings["base_url"]
    prefix = url_path_join(base_url, "jupyter-ai-notebook")
    handlers = [
        (url_path_join(prefix, "settings"), SettingsHandler),
        (url_path_join(prefix, "settings", "test"), SettingsTestHandler),
        (url_path_join(prefix, "models"), ModelsHandler),
        (url_path_join(prefix, "chat"), ChatHandler),
    ]
    web_app.add_handlers(host_pattern, handlers)
