"""Lightweight, memory-safe workspace file discovery & preview for AI context.

Supports data files (CSV/TSV/Excel/JSON/Parquet/SQL/DB), code & notebooks
(PY/IPYNB/MD/YAML/XML/HTML/CSS/JS), documents (TXT/PDF/DOCX), images
(PNG/JPG/WEBP/GIF), and archives (ZIP) — without loading large files into RAM.
"""

from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

DATA_EXTENSIONS = frozenset(
    {
        # Tabular & data
        ".csv",
        ".tsv",
        ".xlsx",
        ".xls",
        ".json",
        ".jsonl",
        ".parquet",
        ".feather",
        ".xml",
        ".sql",
        ".sqlite",
        ".db",
        # Text & code
        ".txt",
        ".md",
        ".py",
        ".ipynb",
        ".r",
        ".js",
        ".ts",
        ".html",
        ".css",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".log",
        # Documents
        ".pdf",
        ".docx",
        ".pptx",
        ".rtf",
        # Images
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".svg",
        # Archives
        ".zip",
        ".tar",
        ".gz",
    }
)

BLOCKED_EXTENSIONS = frozenset(
    {".exe", ".dll", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs"}
)

TEXT_PREVIEW_EXTS = frozenset(
    {
        ".json",
        ".jsonl",
        ".txt",
        ".md",
        ".py",
        ".r",
        ".js",
        ".ts",
        ".html",
        ".css",
        ".xml",
        ".sql",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".log",
        ".svg",
        ".rtf",
    }
)

MAX_LISTED_FILES = 20
MAX_PREVIEWED_FILES = 3
MAX_PREVIEW_ROWS = 3
MAX_PREVIEW_COLS = 25
MAX_CELL_CHARS = 50
MAX_WORKSPACE_CHARS = 4_500


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _clip(value: Any, limit: int = MAX_CELL_CHARS) -> str:
    text = str(value if value is not None else "").replace("\n", " ").replace("\r", " ").strip()
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _safe_notebook_dir(root_dir: str | Path | None, notebook_name: str | None) -> Path | None:
    if not root_dir:
        return None
    try:
        root = Path(root_dir).resolve()
    except OSError:
        return None
    if not root.is_dir():
        return None

    rel = (notebook_name or "").strip().replace("\\", "/").lstrip("/")
    if not rel:
        return root

    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None

    target_dir = candidate if candidate.is_dir() else candidate.parent
    try:
        target_dir.relative_to(root)
    except ValueError:
        return None
    return target_dir if target_dir.is_dir() else None


def _preview_delimited(path: Path, delimiter: str) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with path.open("r", encoding=encoding, errors="replace", newline="") as f:
                reader = csv.reader(f, delimiter=delimiter)
                header = next(reader, None)
                if not header:
                    return "(empty file)"
                cols = [_clip(c, 40) for c in header[:MAX_PREVIEW_COLS]]
                extra_cols = f" (+{len(header) - MAX_PREVIEW_COLS} more cols)" if len(header) > MAX_PREVIEW_COLS else ""
                lines = [f"columns ({len(header)}): {cols}{extra_cols}"]
                samples: list[str] = []
                for _ in range(MAX_PREVIEW_ROWS):
                    row = next(reader, None)
                    if row is None:
                        break
                    samples.append(str([_clip(c) for c in row[:MAX_PREVIEW_COLS]]))
                if samples:
                    lines.append("sample rows:")
                    lines.extend(f"  - {s}" for s in samples)
                return "\n".join(lines)
        except OSError:
            return "(unreadable)"
        except UnicodeDecodeError:
            continue
    return "(unreadable encoding)"


def _preview_xlsx(path: Path) -> str:
    try:
        import openpyxl  # type: ignore[import-untyped]
    except ImportError:
        return "(openpyxl not installed; use pd.read_excel after installing openpyxl)"

    wb = None
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheets = list(wb.sheetnames)
        if not sheets:
            return "(no sheets)"
        ws = wb[sheets[0]]
        rows_iter = ws.iter_rows(values_only=True)
        header = next(rows_iter, None)
        lines = [f"sheets: {sheets[:10]}"]
        if not header:
            lines.append("(first sheet is empty)")
            return "\n".join(lines)
        cols = [_clip(c, 40) for c in list(header)[:MAX_PREVIEW_COLS]]
        extra_cols = f" (+{len(header) - MAX_PREVIEW_COLS} more cols)" if len(header) > MAX_PREVIEW_COLS else ""
        lines.append(f"sheet '{sheets[0]}' columns ({len(header)}): {cols}{extra_cols}")
        samples: list[str] = []
        for _ in range(MAX_PREVIEW_ROWS):
            row = next(rows_iter, None)
            if row is None:
                break
            samples.append(str([_clip(c) for c in list(row)[:MAX_PREVIEW_COLS]]))
        if samples:
            lines.append("sample rows:")
            lines.extend(f"  - {s}" for s in samples)
        return "\n".join(lines)
    except Exception as exc:
        return f"(failed to preview xlsx: {_clip(exc, 80)})"
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass


def _preview_text(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            snippet = f.read(1600).strip().replace("\r\n", "\n")
        return f"preview: {_clip(snippet, 900)}" if snippet else "(empty file)"
    except OSError:
        return "(unreadable)"


def _preview_docx(path: Path) -> str:
    """Extract opening text from a .docx file using only Python stdlib."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return "(invalid docx)"
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
        combined = " ".join(texts).strip()
        return f"docx text preview: {_clip(combined, 900)}" if combined else "(empty docx)"
    except Exception as exc:
        return f"(failed to preview docx: {_clip(exc, 80)})"


def _preview_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore[import-untyped]
    except ImportError:
        return "(PDF uploaded; install pypdf to extract text)"
    try:
        reader = PdfReader(str(path))
        num_pages = len(reader.pages)
        excerpt = ""
        for page in reader.pages[:4]:
            excerpt += " " + (page.extract_text() or "")
            if len(excerpt) >= 950:
                break
        excerpt = excerpt.strip()
        if excerpt:
            return f"pdf ({num_pages} page(s)) preview: {_clip(excerpt, 900)}"
        return f"pdf ({num_pages} page(s), no extractable text — may be scanned image)"
    except Exception as exc:
        return f"(failed to preview pdf: {_clip(exc, 80)})"


def _preview_ipynb(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        cells = data.get("cells") or []
        summary = f"notebook ({len(cells)} cells)"
        snippets = []
        for c in cells[:3]:
            src = "".join(c.get("source") or []) if isinstance(c.get("source"), list) else str(c.get("source") or "")
            if src.strip():
                snippets.append(f"[{c.get('cell_type', 'code')}] {_clip(src, 100)}")
        if snippets:
            summary += ": " + " | ".join(snippets)
        return summary
    except Exception:
        return "(unreadable notebook)"


def _preview_zip(path: Path) -> str:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")][:12]
        if not names:
            return "(empty zip)"
        return f"zip contents ({len(names)}+ shown): {names}"
    except Exception as exc:
        return f"(failed to preview zip: {_clip(exc, 80)})"


def _preview_file(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".csv":
        return _preview_delimited(path, ",")
    if ext == ".tsv":
        return _preview_delimited(path, "\t")
    if ext == ".xlsx":
        return _preview_xlsx(path)
    if ext == ".docx":
        return _preview_docx(path)
    if ext == ".pdf":
        return _preview_pdf(path)
    if ext == ".ipynb":
        return _preview_ipynb(path)
    if ext == ".zip":
        return _preview_zip(path)
    if ext in TEXT_PREVIEW_EXTS:
        return _preview_text(path)
    if ext == ".xls":
        return "(legacy Excel .xls uploaded — install xlrd or save as .xlsx for best compatibility)"
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}:
        return (
            f"(image file {ext} saved in same folder — note: AI cannot see pixels unless pasted "
            "via Ctrl+V in chat; in Python load with PIL.Image.open or matplotlib.image.imread)"
        )
    return ""


def build_workspace_files_summary(
    root_dir: str | Path | None,
    notebook_name: str | None,
    query_hint: str = "",
) -> str:
    """Return a compact, safe text summary of files in the notebook's folder."""
    target_dir = _safe_notebook_dir(root_dir, notebook_name)
    if target_dir is None:
        return ""

    active_nb_name = Path((notebook_name or "").replace("\\", "/")).name.lower()
    entries: list[tuple[bool, float, Path, int]] = []
    hint_lower = (query_hint or "").lower()
    try:
        for item in target_dir.iterdir():
            if not item.is_file() or item.name.startswith("."):
                continue
            if item.name.lower() == active_nb_name:
                continue
            if item.suffix.lower() not in DATA_EXTENSIONS:
                continue
            try:
                stat = item.stat()
            except OSError:
                continue
            mentioned = item.name.lower() in hint_lower or item.stem.lower() in hint_lower
            entries.append((mentioned, stat.st_mtime, item, stat.st_size))
    except OSError:
        return ""

    if not entries:
        return ""

    # Prioritize files explicitly mentioned in the user message/cell, then newest uploads
    entries.sort(key=lambda t: (t[0], t[1]), reverse=True)
    selected = entries[:MAX_LISTED_FILES]

    lines = [f"### Workspace data files (same folder: {len(entries)} file(s))"]
    for idx, (_mentioned, _mtime, path, size) in enumerate(selected):
        lines.append(f"- `{path.name}` ({_format_size(size)})")
        if idx < MAX_PREVIEWED_FILES:
            preview = _preview_file(path)
            if preview:
                for p_line in preview.splitlines():
                    lines.append(f"  {p_line}")

    if len(entries) > MAX_LISTED_FILES:
        lines.append(f"- ... and {len(entries) - MAX_LISTED_FILES} more file(s)")

    summary = "\n".join(lines).strip()
    if len(summary) > MAX_WORKSPACE_CHARS:
        return summary[:MAX_WORKSPACE_CHARS] + "\n... [file preview truncated]"
    return summary
