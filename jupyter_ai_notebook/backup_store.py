"""Optional permanent .ipynb backup/restore using the user's private GitHub Secret Gist.

Reuses `CHAT_GIST_TOKEN` + `CHAT_GIST_ID` (or optional `BACKUP_GIST_ID`) so
saved `.ipynb` notebooks automatically survive Render Free OOM restarts and
15-minute spin-downs with zero extra accounts.

Never stores API keys or passwords.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .providers import HttpFetch, default_http_fetch

GITHUB_API_BASE = "https://api.github.com"
MAX_BACKUP_BYTES = 1_500_000  # 1.5 MB per notebook (keeps Gist fast & light)
BACKUP_PREFIX = "nb_"


def _backup_gist_config() -> tuple[str, str]:
    token = os.environ.get("CHAT_GIST_TOKEN", "").strip()
    gist_id = (
        os.environ.get("BACKUP_GIST_ID", "").strip()
        or os.environ.get("CHAT_GIST_ID", "").strip()
    )
    return token, gist_id


def _gist_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "jupyter-ai-notebook",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _backup_filename(scoped_rel_path: str) -> str:
    clean = scoped_rel_path.replace("\\", "/").lstrip("/")
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:16]
    return f"{BACKUP_PREFIX}{digest}.json"


def _strip_large_outputs_if_needed(nb_json_str: str) -> str:
    if len(nb_json_str.encode("utf-8")) <= MAX_BACKUP_BYTES:
        return nb_json_str
    try:
        nb = json.loads(nb_json_str)
    except json.JSONDecodeError:
        return nb_json_str
    for cell in nb.get("cells") or []:
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        new_outputs = []
        for out in cell.get("outputs") or []:
            if not isinstance(out, dict):
                continue
            data = out.get("data")
            if isinstance(data, dict):
                trimmed = {
                    k: v
                    for k, v in data.items()
                    if not str(k).startswith("image/") and k != "text/html"
                }
                if trimmed:
                    out = dict(out)
                    out["data"] = trimmed
                    new_outputs.append(out)
            else:
                new_outputs.append(out)
        cell["outputs"] = new_outputs
    return json.dumps(nb, ensure_ascii=False)


async def backup_notebook_to_gist(
    scoped_rel_path: str,
    nb_content: Any,
    http_fetch: HttpFetch = default_http_fetch,
) -> dict[str, Any]:
    token, gist_id = _backup_gist_config()
    if not token or not gist_id:
        return {"ok": True, "cloud_synced": False, "reason": "no_gist_configured"}

    raw = (
        nb_content
        if isinstance(nb_content, str)
        else json.dumps(nb_content, ensure_ascii=False)
    )
    compact = _strip_large_outputs_if_needed(raw)
    if len(compact.encode("utf-8")) > MAX_BACKUP_BYTES:
        return {"ok": False, "cloud_synced": False, "reason": "notebook_too_large"}

    envelope = json.dumps(
        {
            "path": scoped_rel_path.replace("\\", "/").lstrip("/"),
            "encoding": "utf-8",
            "content": compact,
        },
        ensure_ascii=False,
    )
    fname = _backup_filename(scoped_rel_path)
    body = json.dumps({"files": {fname: {"content": envelope}}}, ensure_ascii=False)
    url = f"{GITHUB_API_BASE}/gists/{gist_id}"
    try:
        res = await http_fetch(url, "PATCH", _gist_headers(token), body, 15.0)
        return {"ok": res.status_code == 200, "cloud_synced": res.status_code == 200}
    except Exception:
        return {"ok": False, "cloud_synced": False, "reason": "network_error"}


def restore_notebooks_from_gist_sync(notebook_dir: str | Path) -> int:
    """Called once at container startup to restore backed-up .ipynb files."""
    token, gist_id = _backup_gist_config()
    if not token or not gist_id:
        return 0

    req = urllib.request.Request(
        f"{GITHUB_API_BASE}/gists/{gist_id}",
        headers=_gist_headers(token),
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return 0

    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        return 0

    base = Path(notebook_dir).resolve()
    base.mkdir(parents=True, exist_ok=True)
    restored = 0
    for fname, fobj in files.items():
        if not fname.startswith(BACKUP_PREFIX) or not fname.endswith(".json"):
            continue
        raw_content = str((fobj or {}).get("content") or "").strip()
        if not raw_content:
            continue
        try:
            env = json.loads(raw_content)
            rel = str(env.get("path") or "").replace("\\", "/").lstrip("/")
            content = str(env.get("content") or "")
            if not rel or not rel.endswith(".ipynb") or not content:
                continue
            if env.get("encoding") == "base64":
                content = base64.b64decode(content).decode("utf-8")
            dest = (base / rel).resolve()
            dest.relative_to(base)
            # Only restore if missing so we never overwrite newer local files
            if dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            restored += 1
        except Exception:
            continue
    return restored
