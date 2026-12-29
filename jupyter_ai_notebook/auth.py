"""Lightweight multi-account authentication & per-user workspace isolation.

Activated when the environment variable `JUPYTER_USERS` is set, e.g.:
    JUPYTER_USERS="vu:MatKhau1,ban2:MatKhau2"
or JSON:
    JUPYTER_USERS='{"vu":"MatKhau1","ban2":"MatKhau2"}'

When `JUPYTER_USERS` is unset/empty, Jupyter falls back seamlessly to the
existing single-user `JUPYTER_PASSWORD` / `JUPYTER_TOKEN` mode.

Security note:
This provides application-level isolation (separate logins, directories,
uploaded files, AI settings, and chat histories with path-traversal guards)
inside one container — NOT separate Linux OS users/VMs.
"""

from __future__ import annotations

import contextvars
import hmac
import html
import json
import os
import re
from pathlib import Path
from typing import Any

from jupyter_server.auth.identity import PasswordIdentityProvider, User
from jupyter_server.auth.login import LoginHandler
from jupyter_server.auth.security import passwd_check
from jupyter_server.services.contents.largefilemanager import LargeFileManager
from jupyter_server.services.kernels.kernelmanager import MappingKernelManager
from jupyter_server.utils import to_os_path
from tornado import web
from tornado.escape import url_escape

USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_current_username: contextvars.ContextVar[str] = contextvars.ContextVar(
    "jupyter_ai_notebook_username", default=""
)


def parse_users_env(raw: str | None = None) -> dict[str, str]:
    """Parse JUPYTER_USERS into {username: password_or_hash}."""
    text = (os.environ.get("JUPYTER_USERS", "") if raw is None else raw).strip()
    if not text:
        return {}

    users: dict[str, str] = {}
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JUPYTER_USERS JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("JUPYTER_USERS JSON must be an object mapping username -> password.")
        items = data.items()
    else:
        items = []
        for entry in text.replace("\n", ",").split(","):
            part = entry.strip()
            if not part:
                continue
            if ":" not in part:
                raise ValueError(
                    f"Invalid JUPYTER_USERS entry {part!r}; expected 'username:password'."
                )
            uname, pwd = part.split(":", 1)
            items.append((uname, pwd))

    for raw_user, raw_pass in items:
        uname = str(raw_user).strip()
        pwd = str(raw_pass).strip()
        if not USERNAME_RE.match(uname):
            raise ValueError(
                f"Invalid username {uname!r}; use only letters, digits, '_' or '-' (1-32 chars)."
            )
        if not pwd:
            raise ValueError(f"Password for user {uname!r} cannot be empty.")
        users[uname] = pwd
    return users


def is_multi_user_enabled() -> bool:
    return bool(os.environ.get("JUPYTER_USERS", "").strip())


def get_current_username() -> str:
    uname = _current_username.get()
    return uname if uname and USERNAME_RE.match(uname) else ""


def set_current_username(username: str) -> None:
    _current_username.set(username if username and USERNAME_RE.match(username) else "")


def verify_user_password(stored: str, candidate: str) -> bool:
    """Verify plaintext or Jupyter-hashed (argon2:/sha1:) password safely."""
    if not stored or not candidate:
        return False
    if stored.startswith(("argon2:", "sha1:", "sha256:")):
        return bool(passwd_check(stored, candidate))
    return hmac.compare_digest(stored.encode("utf-8"), candidate.encode("utf-8"))


def _default_welcome_notebook(username: str) -> dict[str, Any]:
    return {
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    f"# Chào mừng `{username}` tới Jupyter AI Notebook\n",
                    "\n",
                    "- Đây là **thư mục riêng** của tài khoản bạn.\n",
                    "- Bấm **`✨ AI`** (hoặc **`Alt+A`**) để mở trợ lý AI — có thể **dán ảnh `Ctrl+V`**, bấm **`📎 Tải file`** (CSV, Excel, PDF, DOCX, code...) và **sao chép / chèn cell 1 chạm**.\n",
                    "- **Lưu ý:** Trên gói Render Free (512 MB RAM), ổ cứng tạm sẽ reset sau 15 phút không dùng — cuối buổi nhớ **`File → Download`** file `.ipynb` về máy hoặc Google Drive.",
                ],
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "import pandas as pd\n",
                    f"print('Xin chao {username}!')"
                ],
            },
        ],
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3 (ipykernel)",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python", "version": "3.11"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def ensure_user_dir(base_root: str | Path, username: str) -> Path:
    if not USERNAME_RE.match(username):
        raise ValueError(f"Invalid username: {username!r}")
    root = Path(base_root).resolve()
    user_dir = (root / username).resolve()
    user_dir.relative_to(root)
    user_dir.mkdir(parents=True, exist_ok=True)
    welcome = user_dir / "welcome.ipynb"
    if not any(user_dir.iterdir()):
        welcome.write_text(
            json.dumps(_default_welcome_notebook(username), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return user_dir


def resolve_user_root_dir(base_root: str | Path | None, username: str) -> str | None:
    if not base_root:
        return None
    if username and USERNAME_RE.match(username):
        return str(ensure_user_dir(base_root, username))
    return str(Path(base_root).resolve())


def _render_login_html(next_url: str, xsrf_html: str, error_msg: str = "") -> str:
    err_block = (
        f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ""
    )
    safe_next = html.escape(next_url, quote=True)
    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Đăng nhập · Jupyter AI Notebook</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f5f6f8;
      color: #212121;
    }}
    .card {{
      width: 100%;
      max-width: 380px;
      background: #ffffff;
      border: 1px solid #e0e0e0;
      border-radius: 10px;
      padding: 28px 26px;
      box-shadow: 0 6px 24px rgba(0,0,0,0.06);
    }}
    .brand {{
      display: flex;
      align-items: center;
      gap: 10px;
      margin-bottom: 6px;
    }}
    .dot {{
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: #f37626;
      display: inline-block;
    }}
    h1 {{
      font-size: 20px;
      margin: 0;
      font-weight: 600;
    }}
    .sub {{
      font-size: 13px;
      color: #616161;
      margin: 0 0 20px;
    }}
    label {{
      display: block;
      font-size: 12.5px;
      font-weight: 600;
      margin: 12px 0 5px;
    }}
    input[type="text"], input[type="password"] {{
      width: 100%;
      padding: 9px 11px;
      border: 1px solid #c7c7c7;
      border-radius: 6px;
      font-size: 14px;
    }}
    input:focus {{
      outline: none;
      border-color: #1976d2;
      box-shadow: 0 0 0 2px rgba(25,118,210,0.15);
    }}
    button {{
      margin-top: 18px;
      width: 100%;
      padding: 10px;
      background: #1976d2;
      color: #fff;
      border: none;
      border-radius: 6px;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
    }}
    button:hover {{ background: #1565c0; }}
    .err {{
      background: rgba(211,47,47,0.09);
      border: 1px solid rgba(211,47,47,0.35);
      color: #b71c1c;
      padding: 8px 10px;
      border-radius: 6px;
      font-size: 13px;
      margin-bottom: 12px;
    }}
    .note {{
      margin-top: 14px;
      font-size: 11.5px;
      color: #757575;
      text-align: center;
      line-height: 1.4;
    }}
  </style>
</head>
<body>
  <form class="card" method="post" action="/login?next={safe_next}">
    {xsrf_html}
    <div class="brand"><span class="dot"></span><h1>Jupyter AI Notebook</h1></div>
    <p class="sub">Đăng nhập tài khoản riêng để vào không gian thực hành của bạn</p>
    {err_block}
    <label for="username">Tên đăng nhập (Username)</label>
    <input id="username" name="username" type="text" autocomplete="username" required autofocus />
    <label for="password">Mật khẩu (Password)</label>
    <input id="password" name="password" type="password" autocomplete="current-password" required />
    <button type="submit">Đăng nhập</button>
    <div class="note">Mỗi tài khoản có thư mục file, cài đặt AI &amp; lịch sử chat riêng.</div>
  </form>
</body>
</html>"""


class MultiUserLoginHandler(LoginHandler):
    def _render(self, message=None):
        next_url = url_escape(self.get_argument("next", default=self.base_url))
        err = ""
        if message:
            err = "Sai tên đăng nhập hoặc mật khẩu. Vui lòng thử lại."
        self.write(_render_login_html(next_url, self.xsrf_form_html(), err))

    def get(self):
        if self.current_user:
            next_url = self.get_argument("next", default=self.base_url)
            self._redirect_safe(next_url)
            return
        self._render()


class MultiUserIdentityProvider(PasswordIdentityProvider):
    """IdentityProvider authenticating multiple users from JUPYTER_USERS."""

    login_handler_class = MultiUserLoginHandler

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.users: dict[str, str] = parse_users_env()

    @property
    def auth_enabled(self) -> bool:
        return True

    @property
    def login_available(self) -> bool:
        return True

    @property
    def logout_available(self) -> bool:
        return True

    def user_to_cookie(self, user: User) -> str:
        return json.dumps({"username": user.username})

    def user_from_cookie(self, cookie_value: str) -> User | None:
        try:
            data = json.loads(cookie_value)
            username = str(data.get("username") or "").strip()
        except (ValueError, TypeError, AttributeError):
            username = cookie_value.strip()
        if username and username in self.users and USERNAME_RE.match(username):
            return User(username=username, name=username, display_name=username)
        return None

    def process_login_form(self, handler: web.RequestHandler) -> User | None:
        typed_user = handler.get_argument("username", default="").strip()
        typed_pass = handler.get_argument("password", default="")
        stored = self.users.get(typed_user)
        if not stored:
            # Constant-time dummy check to avoid trivial timing leak
            hmac.compare_digest(b"dummy", typed_pass.encode("utf-8"))
            return None
        if verify_user_password(stored, typed_pass):
            set_current_username(typed_user)
            return User(username=typed_user, name=typed_user, display_name=typed_user)
        return None

    async def _get_user(self, handler: web.RequestHandler) -> User | None:
        set_current_username("")
        user = await super()._get_user(handler)
        if user is not None and user.username in self.users:
            set_current_username(user.username)
        return user


class PerUserContentsManager(LargeFileManager):
    """Scopes every user's notebooks & uploads into <root_dir>/<username>/."""

    def _get_os_path(self, path: str) -> str:
        username = get_current_username()
        if not username:
            return super()._get_os_path(path)

        base_root = os.path.abspath(self.root_dir)
        user_root = str(ensure_user_dir(base_root, username))
        if os.path.splitdrive(path)[0]:
            raise web.HTTPError(404, f"{path} is not a relative API path")
        os_path = to_os_path(path, user_root)
        try:
            os.lstat(os_path)
        except OSError:
            pass
        except ValueError:
            raise web.HTTPError(404, f"{path} is not a valid path") from None

        abs_target = os.path.abspath(os_path)
        if not (abs_target + os.path.sep).startswith(os.path.abspath(user_root) + os.path.sep):
            raise web.HTTPError(404, f"{path} is outside user workspace directory")
        return os_path


class PerUserMappingKernelManager(MappingKernelManager):
    """Starts each user's Python kernel inside <root_dir>/<username>/."""

    def cwd_for_path(self, path: str, **kwargs: Any) -> str:
        username = get_current_username()
        if not username:
            return super().cwd_for_path(path, **kwargs)

        user_root = str(ensure_user_dir(self.root_dir, username))
        os_path = to_os_path(path, user_root)
        while not os.path.isdir(os_path) and os_path != user_root:
            os_path = os.path.dirname(os_path)
        return os_path
