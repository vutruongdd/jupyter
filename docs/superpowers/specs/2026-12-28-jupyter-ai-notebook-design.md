# Design Document: Jupyter AI Notebook (Notebook 7 + AI Extension)

**Date:** 2026-12-28  
**Project Directory:** `C:\Users\ADMIN\.gemini\antigravity\scratch\jupyter-ai-notebook`  
**Status:** Approved (user delegated technical decisions; updated for online Docker deployment)

---

## 1. Intent & Why

The user wants a web-based clone of Jupyter Notebook with built-in AI assistance that looks **at least 90% identical to real Jupyter Notebook**, to **practice as effectively as possible on school computers** (which behave like normal PCs with Python/browser access, though they may be shared across students and reset between sessions).

Using the real **Jupyter Notebook 7** web app extended with a custom AI plugin gives **99–100% UI fidelity**, 100% `.ipynb` compatibility with coursework, native Python kernel execution for every data science/ML library (`numpy`, `pandas`, `matplotlib`, `scikit-learn`, `torch`, `ipywidgets`), and fast, low-friction setup on school PCs.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Authentic Jupyter Notebook 7 web experience (≥ 90% UI match — actually 99–100%):** Unmodified Notebook 7 menus, toolbar, Code/Markdown cells, keyboard shortcuts (`Shift+Enter`, `A/B`, `DD`, `M/Y`), rich outputs, DataFrames, plots, and `.ipynb` file handling.
- **Practical AI workflows built directly into the notebook UI:**
  1. **AI Chat Sidebar** (right slide-out panel, toggled from a button in the Notebook toolbar): ask questions in Vietnamese or English, automatically aware of the active notebook's context (current cell, recent cells/outputs, or full notebook summary toggle).
  2. **Generate Code into Cell:** write a prompt to generate Python code into a new cell below or replace the current empty cell.
  3. **Explain Cell:** one-click button on code cells to explain what the code does (in Vietnamese by default, matching prompt language).
  4. **Fix Error (Inline):** detect traceback/error outputs in a code cell and surface a **Fix with AI** button right next to the error; shows the proposed fix + short explanation before applying (never blindly overwrites student code).
  5. **Refactor / Add Comments / Debug:** quick action chips inside the AI sidebar operating on the selected cell.
- **Flexible AI providers (no lock-in, works online or offline):**
  - **Google Gemini API** (REST API — works well with Gemini free tier).
  - **OpenAI-compatible REST API** (`/v1/chat/completions`) covering **OpenAI**, **Ollama** (`http://localhost:11434/v1`), **LM Studio**, **Groq**, **OpenRouter**, **DeepSeek**, etc.
- **Safe for shared school computers:**
  - Settings default to **session-only (in-memory on the backend)** so API keys are never written to disk on a shared lab PC unless the user explicitly enables *"Save settings on this machine"*.
  - Clear "Clear API Key / Reset Session" button.
- **Easy school-PC deployment:**
  - Prebuilt frontend bundle included in the repository/package so school computers **do not need Node.js**.
  - One-command launchers: `start.bat` (Windows), `start.sh` (macOS/Linux), and `python start.py`.
  - Zero extra heavy Python runtime dependencies beyond Jupyter Notebook itself (uses `tornado.httpclient` / Python stdlib).

### Non-Goals
- Building a custom Jupyter Notebook clone from scratch in React/FastAPI.
- Hosting a multi-user cloud SaaS platform with user accounts, billing, or authentication servers.
- Executing arbitrary AI-suggested code automatically without user confirmation (safety and learning focus).
- Full inline ghost-text tab autocomplete inside CodeMirror (can be considered a future v2 feature).
- Training, fine-tuning, or bundling local LLM weights inside the repo.

### Anti-Goals
- **Breaking or cluttering the classic Jupyter UI:** The AI panel must stay cleanly hidden/collapsed until opened, and inline controls must be subtle so the page still feels like standard Jupyter Notebook during practice or class demos.
- **Leaking API keys to shared machines or `.ipynb` files:** Keys must NEVER be stored inside notebook metadata, cell outputs, browser URLs, or committed files.
- **Blindly overwriting student code:** Any AI code edit must either insert into a new cell or ask for explicit Apply confirmation with a preview/diff.
- **Requiring Node.js / npm build steps on the school computer.**

---

## 3. Constraints

- **Target platform:** Web browser on localhost (Jupyter Notebook 7).
- **Verified dev environment:**
  - Python `3.11.9`, pip `24.0`
  - Node `v24.20.0`, npm `12.2.3` (used only at build time)
  - `notebook 7.6.0`, `jupyterlab 4.6.1`, `jupyter_server 2.20.0`, `ipykernel 7.3.0`, `ipywidgets 8.1.8`, `nbformat 5.10.4`
- **Target school-PC compatibility (Builder Call):**
  - `Python >= 3.10`, `notebook >= 7.0, < 8`, `jupyter_server >= 2.7, < 3`.
  - Classic Notebook 6 is explicitly out of scope (cannot load Notebook 7 / JupyterLab 4 federated extensions).
  - `pyproject.toml` declares `notebook>=7.0,<8` and `jupyter_server>=2.7,<3` without pinning exact patch versions so `pip install` does **not** force-upgrade a school PC's existing Jupyter/Conda environment.
  - Frontend uses only stable `@jupyterlab/*@^4.0.0` APIs so the prebuilt `labextension/` loads cleanly across Notebook 7.x releases.
- **School PC environment:** Behaves like a normal computer (can run Python and install pip packages), may be shared/reset on reboot.
- **Delivery & launcher behavior (Builder Call):**
  - Repo is self-contained with the prebuilt `labextension/` committed so it can be distributed via `git clone`, ZIP download, or USB drive with **zero Node.js required** on the school PC.
  - `start.py` (invoked by `start.bat` on Windows and `start.sh` on macOS/Linux) checks that Python and Notebook 7 are available, checks whether `jupyter_ai_notebook` is already installed (if not, runs `pip install --no-build-isolation --no-deps .` — and if permission errors occur on shared PCs, retries with `--user` — without downloading external runtime packages), and then launches `python -m notebook`.
- **School PC access (online link):** Accessible via a single HTTPS URL (e.g., Hugging Face Spaces Docker Space `https://<user>-jupyter-ai-notebook.hf.space`, or any Docker host like Railway/Render/VPS) with **no files or installs required on the school computer**.
- **Password/token protection for online hosting:** `docker-entrypoint.sh` requires `JUPYTER_PASSWORD` or `JUPYTER_TOKEN` when binding `0.0.0.0` (refuses to expose an unauthenticated Python execution server to the internet).
- **Local fallback preserved:** Same repo still includes `start.py` / `start.bat` / `start.sh` for running locally without Docker if desired.
- **Network:** May be online (Gemini / OpenAI-compatible APIs) or offline in local mode (Ollama local server).

---

## 4. Approaches Considered

| Approach | UI Fidelity | Real Libraries (`pandas`/`torch`) | School PC Setup | Trade-offs |
|---|---|---|---|---|
| **1. Real Jupyter Notebook 7 + Prebuilt AI Extension (CHOSEN)** | **99–100%** (actual Notebook 7) | 100% native `ipykernel` | `pip install .` + `start.bat` (no Node needed on school PC) | Tightly follows Notebook 7/JupyterLab 4 extension APIs; requires compiling the JS bundle once during development. |
| **2. Custom Web App Clone (FastAPI + React/CodeMirror + `jupyter_client`)** | ~90–93% | 100% native `ipykernel` | `python app.py` | Full UI control, no Jupyter version coupling, but harder to match every menu, shortcut, `ipywidgets`, and MIME output identically. |
| **3. Browser-only (Pyodide / JupyterLite)** | ~90% | Limited (no full PyTorch / C extensions) | Open HTML / URL | Slow startup, CORS limits for AI APIs, fails on heavy ML coursework. |

**Why Approach 1 was chosen:** The user explicitly requested **web-based + ≥ 90% UI match + best practice experience on normal school computers**. Extending real Notebook 7 guarantees exact parity with classroom `.ipynb` files, shortcuts, widgets, and outputs, while keeping the AI deeply integrated and zero-friction to launch.

---

## 5. Architecture & Key Components

```
jupyter-ai-notebook/
├── pyproject.toml                  # Python package + jupyter_server + labextension data_files
├── jupyter-config/
│   └── server-config/
│       └── jupyter_ai_notebook.json  # Auto-enables jupyter_server extension
├── jupyter_ai_notebook/            # Backend Python package (zero heavy external deps)
│   ├── __init__.py                 # _jupyter_server_extension_points & _jupyter_labextension_paths
│   ├── handlers.py                 # Tornado APIHandler routes under /jupyter-ai-notebook/
│   ├── providers.py                # Gemini REST & OpenAI-compatible (Ollama/OpenAI/etc.) clients
│   ├── config_store.py             # Session-memory config + optional opt-in local JSON persistence
│   ├── prompts.py                  # Focused system prompts (chat, generate, explain, fix, refactor)
│   └── labextension/               # Prebuilt federated Notebook 7 / JupyterLab 4 extension (committed/packaged)
├── src/                            # TypeScript frontend source (built once via npm/jupyter labextension build)
│   ├── index.ts                    # Plugin entry: toolbar button, sidebar, cell action bar, error watcher
│   ├── api.ts                      # Typed calls using @jupyterlab/services ServerConnection (handles XSRF/baseUrl)
│   ├── sidebar.tsx / sidebar.ts    # Slide-out AI Chat panel, quick chips, context selector, Apply/Insert buttons
│   ├── cellActions.ts              # Subtle inline actions (Explain, Fix Error, Generate) on cells
│   ├── diffPreview.ts              # Simple side-by-side / unified line diff view before applying edits
│   └── settingsDialog.ts           # Provider/model/API key/Ollama URL modal with session-only toggle
├── style/
│   └── index.css                   # Scoped styles respecting JupyterLab CSS variables (Light/Dark theme)
├── package.json                    # Frontend build dependencies (dev only)
├── tsconfig.json
├── Dockerfile                      # Production container (port $PORT or 7860, non-root UID 1000, HF Spaces ready)
├── .dockerignore                   # Keeps image small and excludes secrets/node_modules
├── docker-entrypoint.sh            # Enforces JUPYTER_PASSWORD/JUPYTER_TOKEN, starts Notebook 7 securely
├── start.py                        # Cross-platform local launcher (checks install, starts jupyter notebook)
├── start.bat                       # Windows double-click launcher
├── start.sh                        # macOS/Linux launcher
├── tests/                          # pytest unit tests for backend handlers, providers, config_store, prompts
└── README.md                       # Vietnamese + quick English guide for running on school PCs
```

### UI Sketch

```
┌───────────────────────────────────────────────────────────────────────────┐
│ [Jupyter]  File  Edit  View  Run  Kernel  Settings  Help      [Python 3]  │
├───────────────────────────────────────────────────────────────────────────┤
│ [+][✂][⧉][📋][▶][■][↻][Code ▾]                  [✨ AI Assistant] [⚙ AI]  │
├──────────────────────────────────────────────┬────────────────────────────┤
│                                              │ ✨ AI Assistant      [×]   │
│  [1]: import pandas as pd                    │ Context: [Active cell ▾]   │
│       df = pd.read_csv("scores.csv")         │ ────────────────────────── │
│       df.headd()                             │ You: Sửa lỗi giúp mình     │
│                                    [✨]      │                            │
│  ┌────────────────────────────────────────┐  │ AI: Hàm đúng là `head()`,  │
│  │ AttributeError: 'DataFrame' object has │  │ bạn bị dư 1 chữ `d`.       │
│  │ no attribute 'headd'                   │  │ ┌────────────────────────┐ │
│  │                        [✨ Fix Error]  │  │ │ - df.headd()           │ │
│  └────────────────────────────────────────┘  │ │ + df.head()            │ │
│                                              │ └────────────────────────┘ │
│  [ ]: # Normal empty code cell (unmodified)   │ [Apply to Cell] [New Cell] │
│                                              │ ────────────────────────── │
│                                              │ [Explain] [Fix] [Optimize] │
│                                              │ ┌────────────────────────┐ │
│                                              │ │ Hỏi AI hoặc mô tả code │ │
│                                              │ └────────────────── [Gửi]│
└──────────────────────────────────────────────┴────────────────────────────┘
```

### Backend API Endpoints (all protected by Jupyter `APIHandler` XSRF & auth)

Base path: `{base_url}/jupyter-ai-notebook/`

| Method | Path | Purpose |
|---|---|---|
| `GET` | `settings` | Returns active provider name (`gemini` \| `openai_compatible`), `language` (`vi` \| `en`), `persist` (`bool`), and **per-provider profiles** (`profiles.gemini`, `profiles.openai_compatible`) with `base_url`, `model`, `has_api_key: true/false`, `api_key_source` (`session` \| `env` \| `none`), and masked preview — **never** exposing raw API keys. |
| `POST` | `settings` | Updates active provider, `language`, `persist`, and/or a specific provider profile (`base_url`, `model`, optional `api_key`, optional `clear_api_key: true`). When `openai_compatible` `base_url` origin changes without providing a new `api_key`, the stored session key for that profile is automatically cleared so a key (e.g. OpenAI) is never forwarded to a different host. |
| `POST` | `settings/test` | Sends a lightweight ping/test request to verify connectivity and key validity for the selected provider profile. |
| `POST` | `chat` | Handles chat, generate, explain, fix, refactor actions. Accepts `{ mode, message, notebook_context, history }`. Returns `{ reply, suggested_code, explanation, provider, model }`. |
| `POST` | `models` | Optional helper to list available models from Ollama (`GET {base_url}/models`) or Gemini so users can pick a model easily. |

### Context Handling & Privacy Rules
- **Context selector** in the AI panel with 3 explicit modes:
  1. `Selected cell` (default — fast, minimal tokens, includes source + error/output text truncated safely).
  2. `Selected + recent cells` (up to 5 preceding code/markdown cells for variable awareness, outputs capped).
  3. `Notebook overview` (all cell sources truncated to a safe character budget, e.g., 16,000 chars, excluding base64 images).
- Binary/image outputs (e.g., `image/png` from matplotlib) are stripped before sending to AI to avoid wasting tokens or breaking text-only endpoints.
- **API Key Safety on Shared PCs (Builder Call):**
  - Separate per-provider profiles (`gemini`, `openai_compatible`) prevent switching providers from wiping configs or sending one provider's key to another host.
  - **Raw API keys are NEVER written to disk** — not even when *"Save preferences on this machine"* (`persist: true`) is enabled. `persist: true` saves **only non-secret preferences** (`active_provider`, `language`, `base_url`, `model`) to `~/.jupyter/jupyter_ai_notebook_settings.json`.
  - Keys live strictly in backend process memory (cleared automatically when Jupyter closes, or via **Clear API Key**), with optional fallback to environment variables (`GEMINI_API_KEY` / `OPENAI_API_KEY`) if the user sets them externally. This guarantees zero plaintext key leaks on Windows/POSIX shared lab machines without adding OS-keychain dependencies.
- **Empty Cell Appearance (Builder Call):**
  - Empty code cells remain completely clean and unmodified (just like standard Jupyter Notebook 7) — no injected `# Click here...` placeholder text or CodeMirror overlay inside empty cells. Code generation lives cleanly in the AI sidebar and subtle cell toolbar action button so the default notebook UI stays 99–100% authentic.

### Provider Abstraction (`providers.py`)
- **`gemini`:** Calls `https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` with API key in header `x-goog-api-key` (never in query string/logs). Default model: configurable, starting with `gemini-2.5-flash`.
- **`openai_compatible`:** Calls `{base_url}/chat/completions` with optional `Authorization: Bearer {api_key}` (not required for Ollama). Default base URL preset chips in Settings UI:
  - Ollama Local: `http://localhost:11434/v1` (e.g., `qwen2.5-coder:7b` / `llama3.2`)
  - OpenAI: `https://api.openai.com/v1` (e.g., `gpt-4o-mini`)
  - Custom: any OpenAI-compatible URL
- Structured error mapping for common school-PC issues: missing API key, invalid key (401/403), rate limit (429), Ollama not running (connection refused), timeout, and network offline — shown in clear Vietnamese/English with actionable next steps.

### Streaming vs Non-Streaming (Builder Call)
- **Non-streaming JSON response for v1** (with a clear loading indicator and cancel button in the UI). Why: keeps Tornado backend, Gemini/OpenAI adapters, error handling, and code-block extraction dramatically simpler and rock-solid, with zero extra dependencies. Can upgrade to SSE streaming later if desired.

### Frontend Integration Approach (Builder Call)
- Build as a standard **JupyterLab 4 / Notebook 7 prebuilt federated extension** using `@jupyterlab/application`, `@jupyterlab/notebook`, `@jupyterlab/cells`, `@jupyterlab/services`, and `@jupyterlab/apputils` (compiled with webpack via `jupyter labextension build`).
- **Notebook 7 compatibility note:** Notebook 7 (`notebook 7.6.0`) renders one notebook document per tab using the same `@jupyterlab/notebook` widget stack as JupyterLab, but has a single-document layout (`NotebookShell`) rather than JupyterLab's multi-tab dock area. The AI sidebar should be mounted as a lightweight **right-side overlay/collapsible panel** (using the `@jupyterlab/application` `'right'` shell area when available, OR falling back gracefully to a Notebook 7 right-docked flex/drawer container attached to the notebook panel) so it looks crisp and never overlaps the cell scrollbar unexpectedly. We will verify this in the real `notebook 7.6.0` browser UI!
- All code insertions/updates go through Jupyter's shared model (`cell.model.sharedModel.setSource(...)` / `NotebookActions.insertBelow(...)`), ensuring full compatibility with **Ctrl+Z undo/redo**, autosave, and `.ipynb` integrity.
- Extracted code blocks are parsed cleanly from `suggested_code` (with markdown fence fallback) and shown with a clean **unified diff preview** before replacing an existing cell.

---

## 6. Decisions Summary

### Decided with the User
- Web-based Jupyter Notebook experience accessible via a **single online HTTPS link** from school computers completely separate from the home PC.
- UI similarity ≥ 90% with real Jupyter Notebook (achieved at 99–100% by extending Notebook 7 directly).
- Integrated AI assistant inside the notebook UI.
- Best practical hosting & implementation decisions delegated to the assistant.

### Hosting Choice (Best Default)
- **Hugging Face Spaces (Docker, Private Space recommended)** — free tier gives 2 vCPU & 16 GB RAM (handles `numpy`, `pandas`, `matplotlib`, `scikit-learn` effortlessly), supports Secrets (`JUPYTER_PASSWORD`, `GEMINI_API_KEY`, `OPENAI_API_KEY`), dynamic `PORT` (default `7860`) also compatible with Railway/Render/VPS.
- **Note:** Free containers sleep when idle and reset local disk on rebuild/restart — README clearly reminds the user to download `.ipynb` files after practice.

### Proposed Defaults (Builder Calls — User Can Change Any of These)
- Target `Python >= 3.10`, `notebook >= 7.0, < 8`, `jupyter_server >= 2.7, < 3` (no force-upgrade on school PCs; Classic Notebook 6 out of scope).
- Support both **Gemini REST API** and **OpenAI-compatible REST APIs** (covering OpenAI, Ollama, Groq, LM Studio, etc.) with **separate per-provider profiles** and automatic key clearing if `openai_compatible` host origin changes.
- **Vietnamese UI hints & AI responses by default**, switchable to English in Settings.
- **API keys are strictly session-only in memory** (with optional `GEMINI_API_KEY` / `OPENAI_API_KEY` env var fallback); *"Save preferences"* (`persist: true`) only writes non-secret preferences (`provider`, `base_url`, `model`, `language`) to disk — never plaintext keys on shared Windows/POSIX lab machines.
- **Zero extra heavy runtime Python packages** (uses Tornado `AsyncHTTPClient` + stdlib).
- **Prebuilt `labextension/` included** so school PCs don't need Node.js; `start.py` / `start.bat` / `start.sh` handle local no-deps install (falling back to `--user` if needed) and launch Notebook 7 cleanly.
- **Clean unmodified empty cells:** code generation lives in the AI sidebar and subtle cell action icon rather than injecting prompt placeholders inside CodeMirror.
- **Non-streaming JSON replies for v1** for simplicity and reliability.
- **Safe Apply flow:** Never silently overwrite cell code; always preview diff (or offer **Insert Below**).

---

## 7. Verification Strategy

1. **Backend unit tests (`pytest`):**
   - `config_store`: session-only default, key masking, clear key, opt-in persistence, never leaking raw key in GET response.
   - `prompts`: context truncation, base64 image stripping, mode-specific prompt building (`chat`, `generate`, `explain`, `fix`, `refactor`).
   - `providers`: mocked HTTP responses for Gemini and OpenAI-compatible endpoints, code-block extraction, and error mapping (401, 429, connection refused, timeout).
   - `handlers`: Tornado handler tests verifying XSRF/auth protection, settings roundtrip, and chat payloads.
2. **Frontend build verification:**
   - TypeScript type-check + `jupyter labextension build .` succeeds cleanly and outputs `jupyter_ai_notebook/labextension/`.
3. **Live Notebook 7 end-to-end verification:**
   - `pip install -e .` and `jupyter server extension list` + `jupyter labextension list` show `jupyter_ai_notebook` enabled and OK.
   - Launch real Notebook 7 in the browser, verify UI fidelity, open AI sidebar, configure mock/real provider, run **Generate**, **Explain**, **Fix Error** on a real `AttributeError` traceback, verify **Apply Diff** & **Insert Below** update the notebook properly and `Ctrl+Z` works.
   - Verify clean visual layout in both Light and Dark themes.
   - Verify `start.py` / `start.bat` launch cleanly.

---

## 8. What's Left to the Builder

- Exact webpack/tsconfig scaffolding matching `jupyterlab 4.6.1` / `notebook 7.6.0` peer dependency versions.
- Exact CSS styling details (icons, spacing, animations) to harmonize with Notebook 7 Light & Dark themes.
- Exact diff algorithm implementation (lightweight LCS line diff in TypeScript with zero extra npm dependencies, or minimal pure-TS helper).
- Exact keyboard shortcuts (optional convenience shortcut such as `Alt+A` to toggle the AI sidebar, avoiding collisions with Jupyter Notebook's built-in shortcuts).
- Error traceback detection regex / MIME check (`output_type === "error"` in `@jupyterlab/nbformat`).
