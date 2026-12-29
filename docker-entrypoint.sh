#!/usr/bin/env bash
set -euo pipefail

PORT="${PORT:-7860}"
NOTEBOOK_DIR="${NOTEBOOK_DIR:-/home/user/notebooks}"
mkdir -p "$NOTEBOOK_DIR"

# Refuse to expose an unauthenticated Python execution server on 0.0.0.0
if [[ -z "${JUPYTER_USERS:-}" && -z "${JUPYTER_PASSWORD:-}" && -z "${JUPYTER_TOKEN:-}" ]]; then
  echo "ERROR: Set JUPYTER_USERS (multi-user) or JUPYTER_PASSWORD / JUPYTER_TOKEN (single-user) before running online." >&2
  exit 1
fi

AUTH_ARGS=()
if [[ -n "${JUPYTER_USERS:-}" ]]; then
  echo "Starting in MULTI-USER mode (separate folder, AI settings & chat history per account)."
  AUTH_ARGS+=(
    "--ServerApp.identity_provider_class=jupyter_ai_notebook.auth.MultiUserIdentityProvider"
    "--ServerApp.contents_manager_class=jupyter_ai_notebook.auth.PerUserContentsManager"
    "--ServerApp.kernel_manager_class=jupyter_ai_notebook.auth.PerUserMappingKernelManager"
  )
elif [[ -n "${JUPYTER_PASSWORD:-}" ]]; then
  HASHED_PASSWORD="$(python -c 'import os; from jupyter_server.auth import passwd; print(passwd(os.environ["JUPYTER_PASSWORD"]))')"
  AUTH_ARGS+=(
    "--IdentityProvider.hashed_password=${HASHED_PASSWORD}"
    "--IdentityProvider.token="
  )
else
  AUTH_ARGS+=("--IdentityProvider.token=${JUPYTER_TOKEN}")
fi

# Create a welcome notebook in single-user mode when directory is empty
if [[ -z "${JUPYTER_USERS:-}" && -z "$(ls -A "$NOTEBOOK_DIR" 2>/dev/null || true)" ]]; then
  python - <<'PY'
import json
from pathlib import Path

welcome = {
    "cells": [
        {
            "cell_type": "markdown",
            "metadata": {},
            "source": [
                "# Chào mừng tới Jupyter AI Notebook\n",
                "\n",
                "- Bấm nút **`✨ AI`** trên thanh công cụ (hoặc **`Alt+A`**) để mở trợ lý AI.\n",
                "- Bấm **`⚙`** trong panel AI để chọn **Gemini**, **OpenAI** hoặc **Ollama** (nếu đã cấu hình Secret thì dùng ngay!).\n",
                "- **Thư viện cài sẵn:** `numpy`, `pandas`, `matplotlib`, `scipy`, `scikit-learn`, `seaborn`, `plotly`, `networkx`, `wordcloud`, `statsmodels`, `openpyxl`, `pypdf`.\n",
                "- **Lưu ý:** Khi xong buổi thực hành trên server miễn phí, nhớ vào **File → Download** để lưu file `.ipynb` về máy / Google Drive."
            ],
        },
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": [
                "import numpy as np\n",
                "import pandas as pd\n",
                "\n",
                "df = pd.DataFrame({'mon': ['Toan', 'Ly', 'Hoa'], 'diem': [8.5, 9.0, 8.0]})\n",
                "df"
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
Path("/home/user/notebooks/welcome.ipynb").write_text(
    json.dumps(welcome, ensure_ascii=False, indent=2), encoding="utf-8"
)
PY
fi

# Derive a stable cookie secret so open browser tabs do not hit HTTP 403 after restarts
COOKIE_SECRET_FILE="/home/user/.jupyter/cookie_secret"
mkdir -p /home/user/.jupyter
python - <<'PY'
import hashlib, os
from pathlib import Path

secret_src = (
    os.environ.get("JUPYTER_USERS")
    or os.environ.get("JUPYTER_PASSWORD")
    or os.environ.get("JUPYTER_TOKEN")
    or ""
)
digest = hashlib.sha256(f"jupyter-ai-notebook:{secret_src}".encode("utf-8")).digest()
p = Path("/home/user/.jupyter/cookie_secret")
p.write_bytes(digest)
p.chmod(0o600)
PY

# Restore backed-up .ipynb notebooks from GitHub Secret Gist on fresh container startup
if [[ -n "${CHAT_GIST_TOKEN:-}" && -n "${CHAT_GIST_ID:-}" ]]; then
  python - <<'PY' || true
import os
from jupyter_ai_notebook.backup_store import restore_notebooks_from_gist_sync
restored = restore_notebooks_from_gist_sync(os.environ.get("NOTEBOOK_DIR", "/home/user/notebooks"))
if restored:
    print(f"Restored {restored} notebook(s) from GitHub Secret Gist.")
PY
fi

# Disable heavy unused jupyter_lsp extension cleanly via Jupyter config drop-in
mkdir -p /home/user/.jupyter/jupyter_server_config.d
cat > /home/user/.jupyter/jupyter_server_config.d/disable_lsp.json <<'JSON'
{
  "ServerApp": {
    "jpserver_extensions": {
      "jupyter_lsp": false
    }
  }
}
JSON

exec python -m notebook \
  --no-browser \
  --ip=0.0.0.0 \
  --port="$PORT" \
  --notebook-dir="$NOTEBOOK_DIR" \
  --ServerApp.cookie_secret_file="$COOKIE_SECRET_FILE" \
  --ServerApp.allow_remote_access=True \
  --ServerApp.trust_xheaders=True \
  --ServerApp.disable_check_xsrf=False \
  --MappingKernelManager.cull_idle_timeout=600 \
  --MappingKernelManager.cull_interval=60 \
  --MappingKernelManager.cull_connected=False \
  "${AUTH_ARGS[@]}"
