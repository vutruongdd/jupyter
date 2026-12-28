"""Jupyter Notebook 7 AI Assistant extension."""

from __future__ import annotations

from .config_store import ConfigStore
from .handlers import setup_handlers

__version__ = "0.1.0"


def _jupyter_labextension_paths() -> list[dict[str, str]]:
    return [
        {
            "src": "labextension",
            "dest": "jupyter-ai-notebook",
        }
    ]


def _jupyter_server_extension_points() -> list[dict[str, object]]:
    return [{"module": "jupyter_ai_notebook"}]


def _load_jupyter_server_extension(server_app) -> None:
    """Register the /jupyter-ai-notebook API routes on the Jupyter Server."""
    web_app = server_app.web_app
    if "jupyter_ai_notebook_config" not in web_app.settings:
        web_app.settings["jupyter_ai_notebook_config"] = ConfigStore()
    setup_handlers(web_app)
    server_app.log.info("Registered jupyter_ai_notebook server extension.")
