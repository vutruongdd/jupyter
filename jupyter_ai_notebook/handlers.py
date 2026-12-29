"""Tornado API handlers registered under {base_url}/jupyter-ai-notebook/."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jupyter_server.base.handlers import APIHandler
from jupyter_server.utils import url_path_join
from tornado import web

from .auth import get_current_username, is_multi_user_enabled, resolve_user_root_dir
from .backup_store import backup_notebook_to_gist
from .config_store import ConfigStore
from .data_context import (
    BLOCKED_EXTENSIONS,
    DATA_EXTENSIONS,
    _format_size,
    _safe_notebook_dir,
    build_workspace_files_summary,
)
from .history_store import load_chat_history, save_chat_history
from .prompts import (
    VALID_MODES,
    build_system_prompt,
    build_user_prompt,
    normalize_history,
)
from .providers import ProviderError, default_http_fetch, generate_reply, list_models

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_HISTORY_BODY_BYTES = 1_024 * 1024
MAX_CHAT_IMAGES = 3
MAX_IMAGE_BASE64_CHARS = 4 * 1024 * 1024
ALLOWED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\s()]")


def _parse_chat_images(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    images: list[dict[str, str]] = []
    for item in raw[:MAX_CHAT_IMAGES]:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mime_type") or "").strip().lower()
        data = str(item.get("data") or "").strip()
        if data.startswith("data:") and ";base64," in data:
            header, data = data.split(";base64,", 1)
            mime = header[5:].lower()
        if mime not in ALLOWED_IMAGE_MIMES or not data:
            continue
        if len(data) > MAX_IMAGE_BASE64_CHARS:
            raise ValueError("Ảnh đính kèm quá lớn (tối đa ~3 MB mỗi ảnh).")
        images.append({"mime_type": mime, "data": data})
    return images


def _ephemeral_profile_override(base_profile, body: dict[str, Any]):
    """Build a non-persisted profile clone for Test/List Models without saving."""
    from .config_store import ProviderProfile, _clean_base_url, _origin

    raw_url = str(body.get("base_url") or "").strip()
    new_url = _clean_base_url(raw_url, base_profile.base_url) if raw_url else base_profile.base_url
    raw_model = str(body.get("model") or "").strip()
    new_model = raw_model or base_profile.model
    raw_key = str(body.get("api_key") or "").strip()
    if raw_key:
        session_key = raw_key
    elif body.get("clear_api_key"):
        session_key = ""
    elif _origin(new_url) != _origin(base_profile.base_url):
        # Never forward an existing key to a different host during test
        session_key = ""
    else:
        session_key = base_profile.session_api_key

    return ProviderProfile(
        base_url=new_url,
        model=new_model,
        session_api_key=session_key,
        env_var_name=base_profile.env_var_name
        if _origin(new_url) == _origin(base_profile.base_url)
        else "",
    )


class _BaseAIHandler(APIHandler):
    @property
    def current_username(self) -> str:
        uname = get_current_username()
        if uname:
            return uname
        user = getattr(self, "current_user", None)
        if is_multi_user_enabled() and user is not None:
            raw = getattr(user, "username", "")
            if raw and raw != "anonymous":
                return str(raw)
        return ""

    @property
    def user_root_dir(self) -> str | None:
        cm = self.settings.get("contents_manager")
        base_root = getattr(cm, "root_dir", None) or self.settings.get("server_root_dir")
        return resolve_user_root_dir(base_root, self.current_username)

    @property
    def user_chat_key_prefix(self) -> str:
        uname = self.current_username
        return f"{uname}::" if uname else ""

    @property
    def store(self) -> ConfigStore:
        uname = self.current_username
        if uname:
            configs = self.settings.setdefault("jupyter_ai_notebook_configs", {})
            if uname not in configs:
                per_user_settings = (
                    Path.home() / ".jupyter" / f"jupyter_ai_notebook_settings_{uname}.json"
                )
                configs[uname] = ConfigStore(settings_path=per_user_settings)
            return configs[uname]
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
    def _public_with_user(self, data: dict[str, Any]) -> dict[str, Any]:
        out = dict(data)
        out["username"] = self.current_username
        out["multi_user"] = bool(self.current_username) or is_multi_user_enabled()
        return out

    @web.authenticated
    def get(self) -> None:
        self.finish(json.dumps(self._public_with_user(self.store.to_public_dict()), ensure_ascii=False))

    @web.authenticated
    def post(self) -> None:
        try:
            body = self._read_json_body()
            updated = self.store.update(body)
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return
        self.finish(json.dumps(self._public_with_user(updated), ensure_ascii=False))


class SettingsTestHandler(_BaseAIHandler):
    @web.authenticated
    async def post(self) -> None:
        try:
            body = self._read_json_body()
            provider_override = body.get("provider")
            provider, base_profile = self.store.get_active_profile(
                str(provider_override).strip().lower() if provider_override else None
            )
            profile = _ephemeral_profile_override(base_profile, body)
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
            provider, base_profile = self.store.get_active_profile(
                str(provider_override).strip().lower() if provider_override else None
            )
            profile = _ephemeral_profile_override(base_profile, body)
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
                root_dir = self.user_root_dir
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
            images = _parse_chat_images(body.get("images"))
            if not message.strip() and images:
                message = (
                    "Hãy đọc và phân tích ảnh chụp màn hình này giúp mình."
                    if self.store.language == "vi"
                    else "Please read and analyze this screenshot."
                )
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
                images=images,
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
        if ext in BLOCKED_EXTENSIONS or (ext and ext not in DATA_EXTENSIONS):
            self._write_error_json(
                400,
                f"Định dạng `{ext}` bị chặn hoặc chưa được hỗ trợ. Hỗ trợ: CSV, Excel, JSON, PDF, DOCX, TXT, MD, PY, IPYNB, ảnh (PNG/JPG/WEBP), ZIP, SQL, YAML...",
            )
            return

        body_bytes = file_info.get("body") or b""
        if len(body_bytes) == 0:
            self._write_error_json(400, "File rỗng.")
            return
        if len(body_bytes) > MAX_UPLOAD_BYTES:
            self._write_error_json(
                413,
                "File quá lớn (tối đa 15 MB để tránh tràn RAM 512 MB trên Render Free).",
            )
            return

        root_dir = self.user_root_dir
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
    async def get(self) -> None:
        notebook = self.get_query_argument("notebook", default="default")
        scoped_key = f"{self.user_chat_key_prefix}{notebook}"
        data = await load_chat_history(self.settings, scoped_key, self.http_fetch)
        data["notebook"] = notebook
        self.finish(json.dumps(data, ensure_ascii=False))

    @web.authenticated
    async def post(self) -> None:
        if len(self.request.body or b"") > MAX_HISTORY_BODY_BYTES:
            self._write_error_json(413, "Lịch sử chat quá lớn.")
            return
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return

        notebook = str(body.get("notebook") or "default").strip() or "default"
        scoped_key = f"{self.user_chat_key_prefix}{notebook}"
        try:
            result = await save_chat_history(
                self.settings,
                scoped_key,
                body.get("messages"),
                body.get("history"),
                self.http_fetch,
            )
        except OSError as exc:
            self._write_error_json(500, f"Không lưu được lịch sử chat: {exc}")
            return

        self.finish(json.dumps(result, ensure_ascii=False))


class BackupHandler(_BaseAIHandler):
    @web.authenticated
    async def post(self) -> None:
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return

        rel_path = str(body.get("path") or "").strip().replace("\\", "/").lstrip("/")
        if not rel_path or not rel_path.endswith(".ipynb"):
            self._write_error_json(400, "Chỉ sao lưu file .ipynb.")
            return
        content = body.get("content")
        if content is None:
            self._write_error_json(400, "Thiếu nội dung notebook.")
            return

        uname = self.current_username
        scoped = f"{uname}/{rel_path}" if uname else rel_path
        result = await backup_notebook_to_gist(scoped, content, self.http_fetch)
        self.finish(json.dumps(result, ensure_ascii=False))


class RestoreHandler(_BaseAIHandler):
    @web.authenticated
    def post(self) -> None:
        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._write_error_json(400, str(exc))
            return

        rel_path = str(body.get("path") or "").strip().replace("\\", "/").lstrip("/")
        if not rel_path or not rel_path.endswith(".ipynb"):
            self._write_error_json(400, "Đường dẫn notebook không hợp lệ.")
            return
        content = body.get("content")
        if content is None:
            self._write_error_json(400, "Thiếu nội dung notebook cần khôi phục.")
            return

        root_dir = self.user_root_dir
        if not root_dir:
            self._write_error_json(500, "Không xác định được thư mục notebook.")
            return
        base = Path(root_dir).resolve()
        dest = (base / rel_path).resolve()
        try:
            dest.relative_to(base)
        except ValueError:
            self._write_error_json(400, "Đường dẫn không hợp lệ.")
            return

        raw = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2)
        try:
            # Validate JSON before writing
            json.loads(raw)
        except json.JSONDecodeError:
            self._write_error_json(400, "Nội dung sao lưu .ipynb bị lỗi JSON.")
            return

        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(raw, encoding="utf-8")
        except OSError as exc:
            self._write_error_json(500, f"Không ghi được file khôi phục: {exc}")
            return

        self.finish(json.dumps({"ok": True, "path": rel_path}, ensure_ascii=False))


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
        (url_path_join(prefix, "backup"), BackupHandler),
        (url_path_join(prefix, "restore"), RestoreHandler),
    ]
    web_app.add_handlers(host_pattern, handlers)
