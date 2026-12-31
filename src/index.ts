import {
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';
import { Cell, CodeCell } from '@jupyterlab/cells';
import {
  INotebookTracker,
  NotebookActions,
  NotebookPanel
} from '@jupyterlab/notebook';
import { IError, IOutput, IStream } from '@jupyterlab/nbformat';
import { Widget } from '@lumino/widgets';

import {
  AISettingsPublic,
  CellContext,
  ContextScope,
  NotebookContext,
  backupNotebookCloud,
  getSettings,
  restoreNotebookFile,
  updateSettings
} from './api';

const NB_BACKUP_PREFIX = 'jain_nb_backup_v1::';
const MAX_LOCAL_NB_BYTES = 1_500_000;

function stripHeavyOutputsForBackup(nb: any): string {
  const full = JSON.stringify(nb);
  if (full.length <= MAX_LOCAL_NB_BYTES) {
    return full;
  }
  const cloned = JSON.parse(full);
  for (const cell of cloned.cells || []) {
    if (cell.cell_type !== 'code' || !Array.isArray(cell.outputs)) {
      continue;
    }
    cell.outputs = cell.outputs
      .map((out: any) => {
        if (!out?.data) {
          return out;
        }
        const trimmed: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(out.data)) {
          if (!k.startsWith('image/') && k !== 'text/html') {
            trimmed[k] = v;
          }
        }
        return Object.keys(trimmed).length > 0 ? { ...out, data: trimmed } : null;
      })
      .filter(Boolean);
  }
  return JSON.stringify(cloned);
}

function listBrowserBackups(): Array<{
  path: string;
  savedAt: string;
  savedAtMs: number;
  content: string;
}> {
  const items: Array<{
    path: string;
    savedAt: string;
    savedAtMs: number;
    content: string;
  }> = [];
  try {
    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i);
      if (!k || !k.startsWith(NB_BACKUP_PREFIX)) {
        continue;
      }
      const raw = window.localStorage.getItem(k);
      if (!raw) {
        continue;
      }
      const parsed = JSON.parse(raw);
      if (parsed?.path && parsed?.content) {
        items.push({
          path: String(parsed.path),
          savedAt: String(parsed.savedAt || ''),
          savedAtMs: Number(parsed.savedAtMs || 0),
          content: String(parsed.content)
        });
      }
    }
  } catch {
    /* ignore */
  }
  items.sort((a, b) => b.savedAtMs - a.savedAtMs || b.savedAt.localeCompare(a.savedAt));
  return items;
}

function encodeNotebookPath(relPath: string): string {
  return relPath
    .split('/')
    .map(seg => encodeURIComponent(seg))
    .join('/');
}
import { openSettingsDialog } from './settingsDialog';
import { AISidebar } from './sidebar';

const TOGGLE_CMD = 'jupyter-ai-notebook:toggle-sidebar';
const FIX_BANNER_CLASS = 'jain-fix-banner';

function extractCellTexts(cell: Cell): {
  outputText: string;
  errorText: string;
  hasError: boolean;
} {
  if (cell.model.type !== 'code') {
    return { outputText: '', errorText: '', hasError: false };
  }
  const codeCell = cell as CodeCell;
  const outputs = codeCell.model.outputs;
  const outParts: string[] = [];
  const errParts: string[] = [];
  let hasError = false;

  for (let i = 0; i < outputs.length; i++) {
    const raw = outputs.get(i).toJSON() as IOutput;
    if (raw.output_type === 'error') {
      hasError = true;
      const err = raw as IError;
      const tb = Array.isArray(err.traceback) ? err.traceback.join('\n') : '';
      errParts.push(tb || `${err.ename}: ${err.evalue}`);
    } else if (raw.output_type === 'stream') {
      const stream = raw as IStream;
      const text = Array.isArray(stream.text)
        ? stream.text.join('')
        : String(stream.text || '');
      if (stream.name === 'stderr') {
        errParts.push(text);
      } else {
        outParts.push(text);
      }
    } else if (
      raw.output_type === 'execute_result' ||
      raw.output_type === 'display_data'
    ) {
      const data = raw.data as Record<string, unknown> | undefined;
      const plain = data?.['text/plain'];
      if (plain !== undefined) {
        outParts.push(Array.isArray(plain) ? plain.join('') : String(plain));
      }
    }
  }

  return {
    outputText: outParts.join('\n').trim(),
    errorText: errParts.join('\n').trim(),
    hasError
  };
}

function buildCellContext(cell: Cell, index: number): CellContext {
  const { outputText, errorText } = extractCellTexts(cell);
  return {
    index,
    cell_type: cell.model.type,
    source: cell.model.sharedModel.getSource(),
    output_text: outputText || undefined,
    error_text: errorText || undefined
  };
}

function syncErrorBanner(
  cell: CodeCell,
  onFixClick: (cell: CodeCell) => void
): void {
  const outputArea = cell.outputArea?.node;
  if (!outputArea) {
    return;
  }
  const { hasError } = extractCellTexts(cell);
  const existing = cell.node.querySelector(`.${FIX_BANNER_CLASS}`);
  if (!hasError) {
    existing?.remove();
    return;
  }
  if (existing) {
    return;
  }
  const banner = document.createElement('div');
  banner.className = FIX_BANNER_CLASS;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'jain-fix-btn';
  btn.textContent = '✨ Sửa lỗi với AI';
  btn.addEventListener('click', ev => {
    ev.stopPropagation();
    onFixClick(cell);
  });
  banner.appendChild(btn);

  // Place cleanly *below* the entire output row (not as a flex sibling column)
  const outputWrapper = cell.node.querySelector('.jp-Cell-outputWrapper');
  if (outputWrapper) {
    outputWrapper.insertAdjacentElement('afterend', banner);
  } else {
    outputArea.insertAdjacentElement('afterend', banner);
  }
}

const plugin: JupyterFrontEndPlugin<void> = {
  id: 'jupyter-ai-notebook:plugin',
  description: 'Integrated AI Assistant for Jupyter Notebook 7',
  autoStart: true,
  requires: [INotebookTracker],
  activate: (app: JupyterFrontEnd, tracker: INotebookTracker) => {
    let settingsCache: AISettingsPublic | null = null;
    const toolbarButtons = new Set<HTMLButtonElement>();

    const updateToolbarActive = (open: boolean) => {
      document.body.classList.toggle('jain-drawer-open', open);
      toolbarButtons.forEach(btn => {
        btn.classList.toggle('jain-toolbar-btn--active', open);
      });
    };

    const getNotebookContext = (
      scope: ContextScope
    ): NotebookContext | undefined => {
      const panel = tracker.currentWidget;
      if (!panel) {
        return undefined;
      }
      const notebook = panel.content;
      const activeIdx = notebook.activeCellIndex;
      const activeCell = notebook.activeCell;
      const ctx: NotebookContext = {
        scope,
        notebook_name: panel.context.path
      };

      if (scope === 'recent') {
        const start = Math.max(0, activeIdx - 5);
        const recent: CellContext[] = [];
        for (let i = start; i < activeIdx; i++) {
          const w = notebook.widgets[i];
          if (w) {
            recent.push(buildCellContext(w, i));
          }
        }
        ctx.recent_cells = recent;
      } else if (scope === 'overview') {
        const all: CellContext[] = [];
        for (let i = 0; i < notebook.widgets.length; i++) {
          if (i === activeIdx) {
            continue;
          }
          const w = notebook.widgets[i];
          if (w) {
            const c = buildCellContext(w, i);
            // Keep overview compact: omit large non-error outputs
            c.output_text = undefined;
            all.push(c);
          }
        }
        ctx.recent_cells = all;
      }

      if (activeCell) {
        ctx.active_cell = buildCellContext(activeCell, activeIdx);
      }
      return ctx;
    };

    const ensureSettings = async (): Promise<AISettingsPublic> => {
      if (settingsCache) {
        return settingsCache;
      }
      const loaded = await getSettings();
      settingsCache = loaded;
      sidebar.setSettings(loaded);
      return loaded;
    };

    const openSettings = async (): Promise<void> => {
      try {
        const current = await ensureSettings();
        const updated = await openSettingsDialog(current);
        if (updated) {
          settingsCache = updated;
          sidebar.setSettings(updated);
          const p = updated.active_provider;
          const prof = updated.profiles[p];
          const isLocal =
            p === 'openai_compatible' &&
            (prof.base_url.includes('localhost') ||
              prof.base_url.includes('127.0.0.1'));
          if (!prof.has_api_key && !isLocal) {
            sidebar.showNotice(
              'error',
              `Đã lưu cấu hình **${p} / ${prof.model}**, nhưng **chưa có API key** cho endpoint này. Hãy nhập API key riêng (vd từ openrouter.ai/keys) hoặc bấm nút bên dưới để quay lại **Google Gemini**.`
            );
          } else {
            sidebar.showNotice(
              'assistant',
              `Đã lưu cài đặt: **${p}** · \`${prof.model}\``
            );
          }
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        console.error('[jupyter-ai-notebook] Failed to open/save settings:', err);
        settingsCache = null;
        sidebar.showNotice('error', `Không thể lưu cài đặt: ${msg}`);
      }
    };

    const sidebar = new AISidebar(
      {
        getContext: getNotebookContext,
        getActiveCellSource: () =>
          tracker.currentWidget?.content.activeCell?.model.sharedModel.getSource() ??
          '',
        applyToActiveCell: (code: string) => {
          const cell = tracker.currentWidget?.content.activeCell;
          if (!cell) {
            return;
          }
          cell.model.sharedModel.setSource(code);
        },
        insertNewCellBelow: (code: string) => {
          const notebook = tracker.currentWidget?.content;
          if (!notebook) {
            return;
          }
          NotebookActions.insertBelow(notebook);
          notebook.activeCell?.model.sharedModel.setSource(code);
        },
        openSettings: () => {
          void openSettings();
        },
        switchToGemini: async () => {
          const updated = await updateSettings({ active_provider: 'gemini' });
          settingsCache = updated;
          return updated;
        },
        restoreLatestBackup: async () => {
          const backups = listBrowserBackups();
          if (backups.length === 0) {
            return {
              ok: false,
              message:
                'Chưa có bản sao lưu `.ipynb` nào trong trình duyệt này (hãy mở file và bấm Ctrl+S ít nhất 1 lần để tự sao lưu).'
            };
          }
          const latest = backups[0];
          const res = await restoreNotebookFile(latest.path, latest.content);
          const count = backups.length;
          for (const item of backups.slice(1)) {
            try {
              await restoreNotebookFile(item.path, item.content);
            } catch {
              /* ignore secondary failure */
            }
          }
          const openUrl = `/notebooks/${encodeNotebookPath(res.path)}`;
          return {
            ok: true,
            message: `✅ Đã khôi phục **${count} file notebook** từ bộ nhớ trình duyệt (mới nhất: **\`${res.path}\`** lúc ${latest.savedAt}).\n\nBấm [mở lại ${res.path}](${openUrl}) hoặc quay về \`/tree\` để xem lại bài làm!`,
            openUrl
          };
        }
      },
      updateToolbarActive
    );
    document.body.appendChild(sidebar.node);

    // Load initial backend settings silently
    void ensureSettings().catch(() => {
      /* User can open settings later */
    });

    // Register toggle command & Alt+A shortcut
    app.commands.addCommand(TOGGLE_CMD, {
      label: 'Toggle AI Assistant',
      execute: () => {
        sidebar.toggle();
      }
    });
    app.commands.addKeyBinding({
      command: TOGGLE_CMD,
      keys: ['Alt A'],
      selector: 'body'
    });

    const watchedCells = new WeakSet<CodeCell>();
    const watchCodeCell = (panel: NotebookPanel, cell: Cell) => {
      if (cell.model.type !== 'code') {
        return;
      }
      const codeCell = cell as CodeCell;
      if (watchedCells.has(codeCell)) {
        return;
      }
      watchedCells.add(codeCell);
      const handleFix = (target: CodeCell) => {
        const idx = panel.content.widgets.indexOf(target);
        if (idx >= 0) {
          panel.content.activeCellIndex = idx;
        }
        void sidebar.runQuickAction('fix');
      };

      syncErrorBanner(codeCell, handleFix);
      codeCell.model.outputs.changed.connect(() => {
        syncErrorBanner(codeCell, handleFix);
      });
    };

    const attachToNotebook = (panel: NotebookPanel) => {
      sidebar.setNotebookKey(panel.context.path);
      // Add subtle AI button to Notebook toolbar
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'jain-toolbar-btn';
      if (sidebar.isOpen) {
        btn.classList.add('jain-toolbar-btn--active');
      }
      btn.title = 'Toggle panel (Alt+A)';
      btn.setAttribute('aria-label', 'Toggle AI Assistant');
      btn.textContent = '';
      const dot = document.createElement('span');
      dot.className = 'jain-toolbar-dot';
      btn.appendChild(dot);
      btn.addEventListener('click', () => sidebar.toggle());
      toolbarButtons.add(btn);

      const widget = new Widget({ node: btn });
      widget.id = 'jain-toolbar-toggle';
      widget.disposed.connect(() => {
        toolbarButtons.delete(btn);
      });
      panel.toolbar.insertItem(10, 'jupyterAiToggle', widget);

      // Auto-backup notebook on every save (localStorage immediately + cloud Gist if configured)
      let backupTimer: number | null = null;
      const runBackup = () => {
        const path = panel.context.path;
        const model = panel.content.model;
        if (!path || !path.endsWith('.ipynb') || !model) {
          return;
        }
        try {
          const compact = stripHeavyOutputsForBackup(model.toJSON());
          const savedAtMs = Date.now();
          const savedAt = new Date(savedAtMs).toLocaleString('vi-VN', {
            hour: '2-digit',
            minute: '2-digit',
            day: '2-digit',
            month: '2-digit'
          });
          if (compact.length <= MAX_LOCAL_NB_BYTES) {
            window.localStorage?.setItem(
              `${NB_BACKUP_PREFIX}${path}`,
              JSON.stringify({ path, savedAt, savedAtMs, content: compact })
            );
          }
          void backupNotebookCloud(path, compact).catch(() => {
            /* Silent fallback when offline or Gist not configured */
          });
        } catch {
          /* Ignore quota errors */
        }
      };
      panel.context.saveState.connect((_ctx, state) => {
        if (state === 'completed') {
          if (backupTimer) {
            window.clearTimeout(backupTimer);
          }
          backupTimer = window.setTimeout(runBackup, 400);
        }
      });

      // Watch existing & newly added cells for error tracebacks
      const scanCells = () => {
        for (const w of panel.content.widgets) {
          watchCodeCell(panel, w);
        }
      };
      void panel.revealed.then(scanCells);
      panel.content.model?.cells.changed.connect(() => {
        // Wait a tick for widget creation
        setTimeout(scanCells, 0);
      });
    };

    tracker.currentChanged.connect((_sender, panel) => {
      if (panel) {
        sidebar.setNotebookKey(panel.context.path);
      }
    });
    tracker.widgetAdded.connect((_sender, panel) => {
      attachToNotebook(panel);
    });
    tracker.forEach(panel => attachToNotebook(panel));
  }
};

export default plugin;
