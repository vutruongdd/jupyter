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


def test_previews_python_docx_and_zip_files(tmp_path: Path) -> None:
    import zipfile

    (tmp_path / "helper.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    zip_path = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("data.csv", "x,y\n1,2\n")
    docx_path = tmp_path / "report.docx"
    with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Bao cao thuc hanh Python</w:t></w:r></w:p></w:body></w:document>",
        )

    summary = build_workspace_files_summary(tmp_path, "main.ipynb", "report helper bundle")
    assert "helper.py" in summary
    assert "def add(a, b)" in summary
    assert "report.docx" in summary
    assert "Bao cao thuc hanh Python" in summary
    assert "bundle.zip" in summary
    assert "data.csv" in summary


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
