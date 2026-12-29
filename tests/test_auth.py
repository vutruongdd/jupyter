from __future__ import annotations

from pathlib import Path

import pytest
from tornado import web

from jupyter_ai_notebook.auth import (
    PerUserContentsManager,
    PerUserMappingKernelManager,
    ensure_user_dir,
    parse_users_env,
    resolve_user_root_dir,
    set_current_username,
    verify_user_password,
)


def test_parse_users_env_csv_and_json() -> None:
    assert parse_users_env("alice:pass1, bob:pass:with:colon") == {
        "alice": "pass1",
        "bob": "pass:with:colon",
    }
    assert parse_users_env('{"vu": "1234", "minh": "5678"}') == {
        "vu": "1234",
        "minh": "5678",
    }
    assert parse_users_env("") == {}


def test_parse_users_env_rejects_bad_usernames() -> None:
    with pytest.raises(ValueError):
        parse_users_env("../evil:secret")
    with pytest.raises(ValueError):
        parse_users_env("alice:")


def test_verify_user_password() -> None:
    assert verify_user_password("MatKhau!1", "MatKhau!1") is True
    assert verify_user_password("MatKhau!1", "wrong") is False
    assert verify_user_password("", "") is False


def test_per_user_workspace_isolation_and_path_guard(tmp_path: Path) -> None:
    alice_dir = ensure_user_dir(tmp_path, "alice")
    bob_dir = ensure_user_dir(tmp_path, "bob")
    assert alice_dir != bob_dir
    assert (alice_dir / "welcome.ipynb").is_file()
    assert (bob_dir / "welcome.ipynb").is_file()

    assert resolve_user_root_dir(tmp_path, "alice") == str(alice_dir)

    cm = PerUserContentsManager(root_dir=str(tmp_path))
    km = PerUserMappingKernelManager(root_dir=str(tmp_path))
    try:
        set_current_username("alice")
        assert Path(cm._get_os_path("lab1.ipynb")) == alice_dir / "lab1.ipynb"
        assert Path(km.cwd_for_path("lab1.ipynb")) == alice_dir
        with pytest.raises(web.HTTPError):
            cm._get_os_path("../bob/welcome.ipynb")

        set_current_username("bob")
        assert Path(cm._get_os_path("lab1.ipynb")) == bob_dir / "lab1.ipynb"
        assert Path(km.cwd_for_path("lab1.ipynb")) == bob_dir
    finally:
        set_current_username("")
