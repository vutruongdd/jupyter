"""Cross-platform local launcher for Jupyter AI Notebook."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def ensure_notebook_installed() -> None:
    if importlib.util.find_spec("notebook") is None:
        print("Chua tim thay 'notebook'. Hay cai dat truoc: pip install \"notebook>=7,<8\"")
        sys.exit(1)


def ensure_extension_installed() -> None:
    if importlib.util.find_spec("jupyter_ai_notebook") is not None:
        return
    print("Dang cai dat jupyter_ai_notebook (khong can Node.js)...")
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-deps",
        str(ROOT),
    ]
    res = subprocess.run(cmd)
    if res.returncode != 0:
        print("Thu cai dat lai voi quyen --user...")
        res = subprocess.run(cmd + ["--user"])
        if res.returncode != 0:
            sys.exit(res.returncode)


def main() -> None:
    ensure_notebook_installed()
    ensure_extension_installed()
    print("Khoi dong Jupyter AI Notebook tren trinh duyet...")
    extra_args = sys.argv[1:]
    raise SystemExit(
        subprocess.call([sys.executable, "-m", "notebook", *extra_args])
    )


if __name__ == "__main__":
    main()
