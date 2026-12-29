from __future__ import annotations

from jupyter_ai_notebook.prompts import (
    MAX_CONTEXT_CHARS,
    build_system_prompt,
    build_user_prompt,
    format_notebook_context,
    normalize_history,
    strip_ansi,
)


def test_strip_ansi_removes_terminal_codes() -> None:
    colored = "\x1b[1;31mAttributeError\x1b[0m: no attribute 'headd'"
    assert strip_ansi(colored) == "AttributeError: no attribute 'headd'"


def test_format_context_strips_base64_images_and_truncates() -> None:
    context = {
        "scope": "selected",
        "notebook_name": "lab1.ipynb",
        "active_cell": {
            "index": 2,
            "cell_type": "code",
            "source": "x = 1\n" * 5000,
            "output_text": "plot: data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUA",
            "error_text": "\x1b[31mNameError\x1b[0m: name 'y' is not defined",
        },
    }
    formatted = format_notebook_context(context)
    assert "iVBORw0KGgo" not in formatted
    assert "NameError" in formatted
    assert len(formatted) <= MAX_CONTEXT_CHARS + 64


def test_build_prompts_respect_mode_and_language() -> None:
    sys_vi = build_system_prompt("fix", "vi")
    assert "tiếng Việt" in sys_vi
    assert "```python" in sys_vi

    sys_en = build_system_prompt("explain", "en")
    assert "English" in sys_en

    user_default = build_user_prompt("fix", "", None, "vi")
    assert "sửa" in user_default.lower()


def test_normalize_history_keeps_up_to_24_turns() -> None:
    raw = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(30)]
    cleaned = normalize_history(raw)
    assert len(cleaned) == 24
    assert cleaned[0]["content"] == "m6"
    assert cleaned[-1]["content"] == "m29"


def test_normalize_history_filters_invalid_entries() -> None:
    raw = [
        {"role": "system", "content": "hack"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": ""},
    ]
    cleaned = normalize_history(raw)
    assert cleaned == [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
