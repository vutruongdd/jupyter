from __future__ import annotations

import json
import tempfile
from pathlib import Path

from tornado import testing, web

from jupyter_ai_notebook.config_store import ConfigStore
from jupyter_ai_notebook.handlers import setup_handlers
from jupyter_ai_notebook.providers import HttpResult


class TestAIHandlers(testing.AsyncHTTPTestCase):
    def get_app(self) -> web.Application:
        self._tmpdir = tempfile.TemporaryDirectory()
        store = ConfigStore(settings_path=Path(self._tmpdir.name) / "settings.json")
        store.update(
            {
                "active_provider": "gemini",
                "model": "gemini-3.8-flash",
                "api_key": "AIzaHANDLERKEY123456",
            }
        )

        async def fake_fetch(url, method, headers, body, timeout):
            if url.endswith("/models"):
                return HttpResult(
                    status_code=200,
                    body=json.dumps(
                        {
                            "models": [
                                {
                                    "name": "models/gemini-3.8-flash",
                                    "supportedGenerationMethods": ["generateContent"],
                                }
                            ]
                        }
                    ),
                )
            return HttpResult(
                status_code=200,
                body=json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "text": "Sửa lỗi:\n```python\ndf.head()\n```"
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                ),
            )

        app = web.Application(
            base_url="/",
            cookie_secret="test-secret",
            xsrf_cookies=True,
            disable_check_xsrf=False,
            allow_unauthenticated_access=True,
            server_root_dir=self._tmpdir.name,
            jupyter_ai_notebook_chats_dir=str(Path(self._tmpdir.name) / "chats"),
            jupyter_ai_notebook_config=store,
            jupyter_ai_notebook_http_fetch=fake_fetch,
        )
        # Stub minimal server identity provider returning authenticated user
        class _AllowAllIdentity:
            def get_user(self, handler):
                return {"username": "student"}

            def is_token_authenticated(self, handler):
                return False

            def check_xsrf_cookie(self, handler):
                return None

            def should_check_origin(self, handler):
                return False

            @property
            def auth_enabled(self):
                return True

        app.settings["identity_provider"] = _AllowAllIdentity()
        app.settings["authorizer"] = type(
            "_AllowAllAuthorizer", (), {"is_authorized": lambda *a, **k: True}
        )()
        setup_handlers(app)
        return app

    def tearDown(self) -> None:
        self._tmpdir.cleanup()
        super().tearDown()

    def _xsrf_headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Cookie": "_xsrf=2|12345678|abcdef0123456789abcdef0123456789|1700000000",
            "X-XSRFToken": "2|12345678|abcdef0123456789abcdef0123456789|1700000000",
        }

    def test_settings_get_and_post_never_leak_key(self) -> None:
        resp = self.fetch("/jupyter-ai-notebook/settings")
        assert resp.code == 200
        body = resp.body.decode("utf-8")
        assert "AIzaHANDLERKEY123456" not in body
        data = json.loads(body)
        assert data["profiles"]["gemini"]["has_api_key"] is True
        assert data["profiles"]["gemini"]["api_key_preview"] == "AIza...3456"

        # POST without XSRF token MUST be rejected
        denied = self.fetch(
            "/jupyter-ai-notebook/settings",
            method="POST",
            body=json.dumps({"language": "en"}),
            headers={"Content-Type": "application/json"},
        )
        assert denied.code == 403

        post = self.fetch(
            "/jupyter-ai-notebook/settings",
            method="POST",
            body=json.dumps({"language": "en"}),
            headers=self._xsrf_headers(),
        )
        assert post.code == 200
        assert json.loads(post.body)["language"] == "en"

    def test_chat_and_test_and_models_endpoints(self) -> None:
        chat = self.fetch(
            "/jupyter-ai-notebook/chat",
            method="POST",
            body=json.dumps(
                {
                    "mode": "fix",
                    "message": "",
                    "notebook_context": {
                        "scope": "selected",
                        "active_cell": {
                            "index": 0,
                            "cell_type": "code",
                            "source": "df.headd()",
                            "error_text": "AttributeError: no attribute 'headd'",
                        },
                    },
                }
            ),
            headers=self._xsrf_headers(),
        )
        assert chat.code == 200
        result = json.loads(chat.body)
        assert result["suggested_code"] == "df.head()"

        test_resp = self.fetch(
            "/jupyter-ai-notebook/settings/test",
            method="POST",
            body="{}",
            headers=self._xsrf_headers(),
        )
        assert test_resp.code == 200
        assert json.loads(test_resp.body)["ok"] is True

        models_resp = self.fetch(
            "/jupyter-ai-notebook/models",
            method="POST",
            body="{}",
            headers=self._xsrf_headers(),
        )
        assert models_resp.code == 200
        assert json.loads(models_resp.body)["models"] == ["gemini-3.8-flash"]

    def test_invalid_mode_returns_400(self) -> None:
        chat = self.fetch(
            "/jupyter-ai-notebook/chat",
            method="POST",
            body=json.dumps({"mode": "destroy_universe"}),
            headers=self._xsrf_headers(),
        )
        assert chat.code == 400

    def test_upload_csv_and_reject_unsupported_ext(self) -> None:
        boundary = "----TestBoundary123"
        csv_bytes = b"Country,Cases\nVietnam,10\nJapan,20\n"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="notebook_name"\r\n\r\n'
            f"Untitled.ipynb\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="covid.csv"\r\n'
            f"Content-Type: text/csv\r\n\r\n"
        ).encode("utf-8") + csv_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        headers = self._xsrf_headers()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        resp = self.fetch("/jupyter-ai-notebook/upload", method="POST", body=body, headers=headers)
        assert resp.code == 200
        data = json.loads(resp.body)
        assert data["ok"] is True
        assert data["filename"] == "covid.csv"
        assert "Country" in data["preview"]
        assert (Path(self._tmpdir.name) / "covid.csv").is_file()

        bad_body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="malware.exe"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
            f"MZ\r\n--{boundary}--\r\n"
        ).encode("utf-8")
        bad_resp = self.fetch("/jupyter-ai-notebook/upload", method="POST", body=bad_body, headers=headers)
        assert bad_resp.code == 400

    def test_history_sync_roundtrip_and_clear(self) -> None:
        headers = self._xsrf_headers()
        save = self.fetch(
            "/jupyter-ai-notebook/history",
            method="POST",
            body=json.dumps(
                {
                    "notebook": "welcome.ipynb",
                    "messages": [
                        {"kind": "user", "text": "alo"},
                        {"kind": "assistant", "text": "Chào bạn!", "meta": "gemini-3.5-flash-lite"},
                        {"kind": "error", "text": "should be dropped"},
                    ],
                    "history": [
                        {"role": "user", "content": "alo"},
                        {"role": "assistant", "content": "Chào bạn!"},
                    ],
                }
            ),
            headers=headers,
        )
        assert save.code == 200
        assert json.loads(save.body)["count"] == 2

        loaded = self.fetch("/jupyter-ai-notebook/history?notebook=welcome.ipynb")
        assert loaded.code == 200
        data = json.loads(loaded.body)
        assert len(data["messages"]) == 2
        assert data["messages"][1]["text"] == "Chào bạn!"

        cleared = self.fetch(
            "/jupyter-ai-notebook/history",
            method="POST",
            body=json.dumps({"notebook": "welcome.ipynb", "messages": [], "history": []}),
            headers=headers,
        )
        assert cleared.code == 200
        after = json.loads(self.fetch("/jupyter-ai-notebook/history?notebook=welcome.ipynb").body)
        assert after["messages"] == []

    def test_restore_notebook_and_block_traversal(self) -> None:
        headers = self._xsrf_headers()
        nb_json = json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5})
        ok = self.fetch(
            "/jupyter-ai-notebook/restore",
            method="POST",
            body=json.dumps({"path": "lab1/bai1.ipynb", "content": nb_json}),
            headers=headers,
        )
        assert ok.code == 200
        assert (Path(self._tmpdir.name) / "lab1" / "bai1.ipynb").is_file()

        bad = self.fetch(
            "/jupyter-ai-notebook/restore",
            method="POST",
            body=json.dumps({"path": "../evil.ipynb", "content": nb_json}),
            headers=headers,
        )
        assert bad.code == 400

    def test_settings_test_does_not_overwrite_saved_model(self) -> None:
        headers = self._xsrf_headers()
        before = json.loads(self.fetch("/jupyter-ai-notebook/settings").body)
        assert before["profiles"]["gemini"]["model"] == "gemini-3.8-flash"

        resp = self.fetch(
            "/jupyter-ai-notebook/settings/test",
            method="POST",
            body=json.dumps({"provider": "gemini", "model": "gemini-3.5-flash-lite"}),
            headers=headers,
        )
        assert resp.code == 200
        after = json.loads(self.fetch("/jupyter-ai-notebook/settings").body)
        assert after["profiles"]["gemini"]["model"] == "gemini-3.8-flash"
