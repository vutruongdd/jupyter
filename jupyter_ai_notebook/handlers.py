"""Tornado API handlers registered under {base_url}/jupyter-ai-notebook/."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from jupyter_server.base.handlers import APIHandler
from jupyter_server.utils import url_path_join
from tornado import web

from .config_store import ConfigStore
from .data_context import (
    DATA_EXTENSIONS,
    _format_size,
    _safe_notebook_dir,
    build_workspace_files_summary,
)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_HISTORY_BODY_BYTES = 256 * 1024
MAX_SYNC_MESSAGES = 60
MAX_SYNC_TURNS = 20
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\s()]")


def _chat_file_path(settings: dict[str, Any], notebook_key: str) -> Path:
    base = settings.get("jupyter_ai_notebook_chats_dir")
    chats_dir = Path(base) if base else Path.home() / ".jupyter" / "jupyter_ai_notebook_chats"
    key = (notebook_key or "").strip() or "default"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return chats_dir / f"{digest}.json"


def _sanitize_sync_messages(raw: Any) -> list[dict[str, str]]:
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


class UploadHandler(_BaseAIHandler):
    @web.authenticated
    def post(self) -> None:
        files = self.request.files.get("file")
        if not files:
            self._write_error_json(400, "Chưa chọn file để tải lên.")
            return

        file_info = files[0]
        raw_name = str(file_info.get("filename") or "").replace("\\", "/")
        base_name = Path(raw_name).name.strip()
        safe_name = _SAFE_FILENAME_RE.sub("_", base_name).lstrip(".").strip()
        if not safe_name:
            self._write_error_json(400, "Tên file không hợp lệ.")
            return

        ext = Path(safe_name).suffix.lower()
        if ext not in DATA_EXTENSIONS:
            allowed = ", ".join(sorted(DATA_EXTENSIONS))
            self._write_error_json(
                400,
                f"Định dạng `{ext or '(không có đuôi)'}` chưa được hỗ trợ. Chỉ nhận: {allowed}.",
            )
            return

        body_bytes = file_info.get("body") or b""
        if len(body_bytes) == 0:
            self._write_error_json(400, "File rỗng.")
            return
        if len(body_bytes) > MAX_UPLOAD_BYTES:
            self._write_error_json(
                413,
                "File quá lớn (tối đa 25 MB để đảm bảo ổn định trên máy chủ miễn phí).",
            )
            return

        cm = self.settings.get("contents_manager")
        root_dir = getattr(cm, "root_dir", None) or self.settings.get("server_root_dir")
        notebook_name = self.get_body_argument("notebook_name", default="")
        target_dir = _safe_notebook_dir(root_dir, notebook_name)
        if target_dir is None:
            self._write_error_json(500, "Không xác định được thư mục lưu file của notebook.")
            return

        dest = (target_dir / safe_name).resolve()
        try:
            dest.relative_to(target_dir.resolve())
        except ValueError:
            self._write_error_json(400, "Đường dẫn file không hợp lệ.")
            return

        try:
            dest.write_bytes(body_bytes)
        except OSError as exc:
            self._write_error_json(500, f"Không lưu được file: {exc}")
            return

        preview = build_workspace_files_summary(
            root_dir=root_dir,
            notebook_name=notebook_name,
            query_hint=safe_name,
        )
        self.finish(
            json.dumps(
                {
                    "ok": True,
                    "filename": safe_name,
                    "size_bytes": len(body_bytes),
                    "size_label": _format_size(len(body_bytes)),
                    "preview": preview,
                },
                ensure_ascii=False,
            )
        )


class HistoryHandler(_BaseAIHandler):
    @web.authenticated
    def get(self) -> None:
        notebook = self.get_query_argument("notebook", default="default")
        path = _chat_file_path(self.settings, notebook)
        if not path.is_file():
            self.finish(json.dumps({"notebook": notebook, "messages": [], "history": []}, ensure_ascii=False))
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        self.finish(
            json.dumps(
                {
                    "notebook": notebook,
                    "messages": _sanitize_sync_messages(data.get("messages")),
                    "history": normalize_history(data.get("history")),
                },
                ensure_ascii=False,
            )
        )

    @web.authenticated
    def post(self) -> None:
        if len(self.request.body or b"") > MAX_HISTORY_BODY_BYTES:
            self._write_error_json(413, "Lịch sử chat quá lớn.")
            return
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return

        notebook = str(body.get("notebook") or "default").strip() or "default"
        messages = _sanitize_sync_messages(body.get("messages"))
        history = normalize_history(body.get("history"))[-MAX_SYNC_TURNS:]
        path = _chat_file_path(self.settings, notebook)

        try:
            if not messages:
                if path.exists():
                    path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps({"messages": messages, "history": history}, ensure_ascii=False),
                    encoding="utf-8",
                )
        except OSError as exc:
            self._write_error_json(500, f"Không lưu được lịch sử chat: {exc}")
            return

        self.finish(json.dumps({"ok": True, "count": len(messages)}, ensure_ascii=False))


def setup_handlers(web_app) -> None:
    host_pattern = r".*$"
    base_url = web_app.settings["base_url"]
    prefix = url_path_join(base_url, "jupyter-ai-notebook")
    handlers = [
        (url_path_join(prefix, "settings"), SettingsHandler),
        (url_path_join(prefix, "settings", "test"), SettingsTestHandler),
        (url_path_join(prefix, "models"), ModelsHandler),
        (url_path_join(prefix, "chat"), ChatHandler),
        (url_path_join(prefix, "upload"), UploadHandler),
        (url_path_join(prefix, "history"), HistoryHandler),
    ]
    web_app.add_handlers(host_pattern, handlers)
