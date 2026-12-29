from __future__ import annotations

from pathlib import Path

from jupyter_ai_notebook.data_context import build_workspace_files_summary
from jupyter_ai_notebook.prompts import format_notebook_context


def test_discovers_csv_and_previews_columns(tmp_path: Path) -> None:
    csv_file = tmp_path / "covid-19-all.csv"
    csv_file.write_text(
        "Country,Date,Confirmed,Deaths\n"
        "Vietnam,2026-01-01,100,1\n"
        "Japan,2026-01-01,500,5\n"
        "Korea,2026-01-01,300,2\n",
        encoding="utf-8",
    )
    (tmp_path / "notes.ipynb").write_text("{}", encoding="utf-8")

    summary = build_workspace_files_summary(tmp_path, "notes.ipynb", "phan tich covid")
    assert "covid-19-all.csv" in summary
    assert "Country" in summary
    assert "Confirmed" in summary
    assert "Vietnam" in summary
    assert "notes.ipynb" not in summary


def test_blocks_path_traversal_outside_root(tmp_path: Path) -> None:
    secret_dir = tmp_path.parent / f"{tmp_path.name}_outside"
    secret_dir.mkdir(exist_ok=True)
    secret_csv = secret_dir / "secret.csv"
    secret_csv.write_text("password\n1234\n", encoding="utf-8")
    try:
        summary = build_workspace_files_summary(tmp_path, f"../{secret_dir.name}/nb.ipynb")
        assert summary == ""
    finally:
        secret_csv.unlink(missing_ok=True)
        secret_dir.rmdir()


def test_format_notebook_context_includes_workspace_files() -> None:
    ctx = {
        "scope": "selected",
        "notebook_name": "Untitled.ipynb",
        "workspace_files": "### Workspace data files\n- `covid-19-all.csv` (5.0 MB)",
        "active_cell": {"index": 0, "cell_type": "code", "source": ""},
    }
    text = format_notebook_context(ctx)
    assert "covid-19-all.csv" in text
    assert "Workspace data files" in text
