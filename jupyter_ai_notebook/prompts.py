"""Prompt construction and safe notebook context sanitization."""

from __future__ import annotations

import re
from typing import Any

VALID_MODES = ("chat", "generate", "explain", "fix", "refactor")
MAX_CONTEXT_CHARS = 16_000
MAX_CELL_OUTPUT_CHARS = 2_000
MAX_HISTORY_MESSAGES = 24

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_DATA_URI_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+")


def strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub("", text)


def _sanitize_text(text: Any, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = _DATA_URI_RE.sub("[image omitted]", strip_ansi(text))
    if len(cleaned) > limit:
        return cleaned[:limit] + "\n... [truncated]"
    return cleaned


def _format_cell(cell: dict[str, Any], label: str) -> str:
    cell_type = str(cell.get("cell_type") or "code")
    source = _sanitize_text(cell.get("source") or "", 4_000)
    parts = [f"### {label} ({cell_type})", f"```{'python' if cell_type == 'code' else 'markdown'}", source, "```"]

    output_text = _sanitize_text(cell.get("output_text") or "", MAX_CELL_OUTPUT_CHARS)
    if output_text.strip():
        parts.extend(["Output:", "```text", output_text, "```"])

    error_text = _sanitize_text(cell.get("error_text") or "", MAX_CELL_OUTPUT_CHARS)
    if error_text.strip():
        parts.extend(["Error:", "```text", error_text, "```"])

    return "\n".join(parts)


def format_notebook_context(notebook_context: dict[str, Any] | None) -> str:
    """Format sanitized notebook context within MAX_CONTEXT_CHARS."""
    if not isinstance(notebook_context, dict):
        return ""

    sections: list[str] = []
    scope = str(notebook_context.get("scope") or "selected")
    if scope:
        sections.append(f"Context scope: {scope}")

    notebook_name = notebook_context.get("notebook_name")
    if isinstance(notebook_name, str) and notebook_name.strip():
        sections.append(f"Notebook: {notebook_name.strip()}")

    workspace_files = notebook_context.get("workspace_files")
    if isinstance(workspace_files, str) and workspace_files.strip():
        sections.append(_sanitize_text(workspace_files.strip(), 2_600))

    recent_cells = notebook_context.get("recent_cells")
    if isinstance(recent_cells, list):
        for idx, cell in enumerate(recent_cells):
            if isinstance(cell, dict):
                cell_idx = cell.get("index", idx)
                sections.append(_format_cell(cell, f"Cell {cell_idx}"))

    active_cell = notebook_context.get("active_cell")
    if isinstance(active_cell, dict):
        idx = active_cell.get("index", "?")
        sections.append(_format_cell(active_cell, f"Active Cell {idx}"))

    combined = "\n\n".join(sections).strip()
    if len(combined) > MAX_CONTEXT_CHARS:
        return combined[:MAX_CONTEXT_CHARS] + "\n\n... [notebook context truncated]"
    return combined


def build_system_prompt(mode: str, language: str = "vi") -> str:
    """Build a concise, learning-friendly system prompt for the requested mode."""
    lang_line = (
        "Trả lời ngắn gọn, rõ ràng bằng tiếng Việt (giữ nguyên tên hàm, biến, lỗi Python bằng tiếng Anh)."
        if language == "vi"
        else "Respond concisely and clearly in English."
    )

    base = (
        "You are an AI coding tutor embedded inside Jupyter Notebook 7 helping a student practice Python, "
        "data science, and machine learning.\n"
        f"{lang_line}\n"
        "If 'Workspace data files' are provided in the context, those files ALREADY exist in the same folder "
        "as the notebook — use their exact filenames, sheet names, and column names in your Python code "
        "(e.g. pd.read_csv('file.csv') or pd.read_excel('file.xlsx')).\n"
        "When proposing Python code to put into a cell, always wrap the complete runnable cell code inside "
        "a single ```python ... ``` fenced block so the user can preview and apply it cleanly."
    )

    mode_instructions = {
        "chat": (
            "Answer the student's question accurately using the provided notebook context. "
            "Include a ```python``` block only when helpful."
        ),
        "generate": (
            "Generate clean, idiomatic, runnable Python code matching the student's request and existing "
            "variables in the notebook context. Add a brief 1–2 sentence explanation after the code block."
        ),
        "explain": (
            "Explain step-by-step what the active cell's code does, including key inputs, outputs, and "
            "any potential pitfalls for a learner. Do not unnecessarily rewrite the code."
        ),
        "fix": (
            "Diagnose the exact cause of the error in the active cell, explain it briefly in plain language, "
            "and provide the corrected complete cell code inside a single ```python ... ``` block."
        ),
        "refactor": (
            "Improve the active cell's readability, performance, or structure without changing its intended "
            "behavior. Summarize what you changed and provide the full updated code in a single ```python ... ``` block."
        ),
    }
    return f"{base}\n\nTask: {mode_instructions.get(mode, mode_instructions['chat'])}"


def build_user_prompt(
    mode: str,
    message: str,
    notebook_context: dict[str, Any] | None = None,
    language: str = "vi",
) -> str:
    """Combine sanitized context and user message."""
    default_prompts = {
        "vi": {
            "explain": "Hãy giải thích chi tiết cell hiện tại giúp mình.",
            "fix": "Hãy tìm nguyên nhân lỗi và sửa giúp mình cell hiện tại.",
            "refactor": "Hãy tối ưu và làm sạch code trong cell hiện tại (giữ nguyên chức năng).",
        },
        "en": {
            "explain": "Please explain the active cell step by step.",
            "fix": "Please diagnose the error and fix the active cell.",
            "refactor": "Please refactor and clean up the active cell while preserving behavior.",
        },
    }
    user_text = (message or "").strip()
    if not user_text:
        user_text = default_prompts.get(language, default_prompts["vi"]).get(
            mode, "Hãy giúp mình với cell này." if language == "vi" else "Help me with this cell."
        )

    context_block = format_notebook_context(notebook_context)
    if not context_block:
        return user_text
    return f"{context_block}\n\n---\nUser request:\n{user_text}"


def normalize_history(history: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Keep only recent safe user/assistant turns."""
    if not isinstance(history, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in history[-MAX_HISTORY_MESSAGES:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            cleaned.append({"role": role, "content": _sanitize_text(content, 4_000)})
    return cleaned
