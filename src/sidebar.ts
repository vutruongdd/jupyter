import {
  AIMode,
  AISettingsPublic,
  AISpeedMode,
  ChatImagePayload,
  ChatTurn,
  ContextScope,
  NotebookContext,
  getChatHistory,
  saveChatHistory,
  sendChat,
  uploadDataFile
} from './api';
import { computeLineDiff } from './diff';
import { renderMarkdownSafe } from './markdown';

export interface SidebarCallbacks {
  getContext: (scope: ContextScope) => NotebookContext | undefined;
  getActiveCellSource: () => string;
  applyToActiveCell: (code: string) => void;
  insertNewCellBelow: (code: string) => void;
  openSettings: () => void;
  switchToGemini?: () => Promise<AISettingsPublic>;
  restoreLatestBackup?: () => Promise<{
    ok: boolean;
    message: string;
    openUrl?: string;
  }>;
}

interface PendingImage extends ChatImagePayload {
  previewUrl: string;
}

interface MessageRecord {
  kind: 'user' | 'assistant' | 'error';
  text: string;
  suggestedCode?: string;
  originalCodeSnapshot?: string;
  meta?: string;
  imagePreviews?: string[];
}

const STORAGE_PREFIX = 'jain_chat_v1::';
const GLOBAL_CHAT_KEY = '__global__';
const SPEED_STORAGE_KEY = 'jain_speed_mode_v1';
const MAX_STORED_MESSAGES = 120;
const MAX_STORED_HISTORY = 24;
const MAX_PENDING_IMAGES = 3;

function copyTextSafe(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(() => {
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    });
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  document.body.appendChild(ta);
  ta.select();
  document.execCommand('copy');
  ta.remove();
  return Promise.resolve();
}

function readAndResizeImage(file: File): Promise<PendingImage> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Không đọc được ảnh từ clipboard.'));
    reader.onload = () => {
      const dataUrl = String(reader.result || '');
      const img = new Image();
      img.onerror = () => reject(new Error('Định dạng ảnh không hợp lệ.'));
      img.onload = () => {
        const maxDim = 1280;
        let { width, height } = img;
        const needsResize = width > maxDim || height > maxDim;
        if (needsResize) {
          const scale = maxDim / Math.max(width, height);
          width = Math.round(width * scale);
          height = Math.round(height * scale);
        }
        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          const [header, b64] = dataUrl.split(';base64,');
          resolve({
            mime_type: header.slice(5) || file.type || 'image/png',
            data: b64 || '',
            previewUrl: dataUrl
          });
          return;
        }
        ctx.drawImage(img, 0, 0, width, height);
        const preferJpeg = file.size > 350 * 1024 || needsResize;
        const outMime = preferJpeg ? 'image/jpeg' : file.type === 'image/webp' ? 'image/webp' : 'image/png';
        const outUrl = preferJpeg
          ? canvas.toDataURL('image/jpeg', 0.85)
          : canvas.toDataURL(outMime);
        const b64 = outUrl.split(';base64,')[1] || '';
        resolve({ mime_type: outMime, data: b64, previewUrl: outUrl });
      };
      img.src = dataUrl;
    };
    reader.readAsDataURL(file);
  });
}

export class AISidebar {
  readonly node: HTMLElement;
  private _isOpen = false;
  private _busy = false;
  private _scope: ContextScope = 'selected';
  private _speedMode: AISpeedMode = 'fast';
  private _username = '';
  private _settings: AISettingsPublic | null = null;
  private _history: ChatTurn[] = [];
  private _messages: MessageRecord[] = [];
  private _pendingImages: PendingImage[] = [];
  private _abortController: AbortController | null = null;
  private _syncInitialized = false;
  private _callbacks: SidebarCallbacks;

  private _userBadge!: HTMLSpanElement;
  private _logoutBtn!: HTMLButtonElement;
  private _statusBadge!: HTMLSpanElement;
  private _scopeSelect!: HTMLSelectElement;
  private _speedSelect!: HTMLSelectElement;
  private _messagesEl!: HTMLDivElement;
  private _imagePreviewBar!: HTMLDivElement;
  private _textarea!: HTMLTextAreaElement;
  private _sendBtn!: HTMLButtonElement;
  private _uploadBtn!: HTMLButtonElement;
  private _fileInput!: HTMLInputElement;
  private _chipsEl!: HTMLDivElement;
  private _onOpenChange?: (open: boolean) => void;

  constructor(
    callbacks: SidebarCallbacks,
    onOpenChange?: (open: boolean) => void
  ) {
    this._callbacks = callbacks;
    this._onOpenChange = onOpenChange;
    this.node = document.createElement('aside');
    this.node.className = 'jain-drawer jain-drawer--closed';
    this.node.setAttribute('aria-label', 'AI Assistant');
    try {
      const savedSpeed = window.localStorage?.getItem(SPEED_STORAGE_KEY);
      if (
        savedSpeed === 'fast' ||
        savedSpeed === 'balanced' ||
        savedSpeed === 'deep'
      ) {
        this._speedMode = savedSpeed;
      }
    } catch {
      /* ignore */
    }
    this._build();
    this._loadChat();
    this._renderMessages();
  }

  get isOpen(): boolean {
    return this._isOpen;
  }

  setSettings(settings: AISettingsPublic): void {
    this._settings = settings;
    const savedSpeed = (() => {
      try {
        return window.localStorage?.getItem(SPEED_STORAGE_KEY);
      } catch {
        return null;
      }
    })();
    if (
      savedSpeed !== 'fast' &&
      savedSpeed !== 'balanced' &&
      savedSpeed !== 'deep' &&
      settings.speed_mode
    ) {
      this._speedMode = settings.speed_mode;
      this._speedSelect.value = settings.speed_mode;
    }
    const nextUser = (settings.username || '').trim();
    const userChanged = nextUser !== this._username;
    this._username = nextUser;
    if (this._username) {
      this._userBadge.textContent = `👤 ${this._username}`;
      this._userBadge.style.display = 'inline-block';
      this._logoutBtn.style.display = 'inline-block';
    } else {
      this._userBadge.style.display = 'none';
      this._logoutBtn.style.display = 'none';
    }
    if (userChanged || !this._syncInitialized) {
      this._syncInitialized = true;
      this._loadChat();
      this._renderMessages();
      void this._syncChatFromServer(GLOBAL_CHAT_KEY);
    }
    this._updateStatusBadge();
  }

  setNotebookKey(_path: string): void {
    // Chat history is now unified across all notebooks for this user/session.
  }

  private async _syncChatFromServer(chatKey: string): Promise<void> {
    const syncKey = chatKey || GLOBAL_CHAT_KEY;
    const expectedUser = this._username;
    try {
      const remote = await getChatHistory(syncKey);
      if (this._username !== expectedUser) {
        return;
      }
      if (remote.messages.length > 0) {
        this._messages = remote.messages.slice(-MAX_STORED_MESSAGES);
        this._history = remote.history.slice(-MAX_STORED_HISTORY);
        this._writeLocalChat();
        this._renderMessages();
      } else if (this._messages.some(m => m.kind === 'user' || m.kind === 'assistant')) {
        // Server restarted and wiped disk: push browser cache back up to server
        void this._pushServerChat(syncKey);
      }
    } catch {
      /* Offline or unauthenticated — keep local cache cleanly */
    }
  }

  private _writeLocalChat(): void {
    try {
      const persistableMessages = this._messages
        .filter(m => m.kind === 'user' || m.kind === 'assistant')
        .slice(-MAX_STORED_MESSAGES);
      if (persistableMessages.length === 0) {
        window.localStorage?.removeItem(this._storageKey());
        return;
      }
      const payload = {
        messages: persistableMessages,
        history: this._history.slice(-MAX_STORED_HISTORY)
      };
      window.localStorage?.setItem(this._storageKey(), JSON.stringify(payload));
    } catch {
      /* Ignore storage quota or private-mode errors */
    }
  }

  private async _pushServerChat(notebookKey: string): Promise<void> {
    const persistableMessages = this._messages
      .filter(m => m.kind === 'user' || m.kind === 'assistant')
      .map(({ kind, text, suggestedCode, originalCodeSnapshot, meta }) => ({
        kind,
        text,
        ...(suggestedCode ? { suggestedCode } : {}),
        ...(originalCodeSnapshot ? { originalCodeSnapshot } : {}),
        ...(meta ? { meta } : {})
      }))
      .slice(-MAX_STORED_MESSAGES);
    try {
      const res = await saveChatHistory(
        notebookKey,
        persistableMessages,
        this._history.slice(-MAX_STORED_HISTORY)
      );
      if (res.storage === 'gist' && res.synced === false) {
        this._statusBadge.title = `⚠ Đồng bộ Gist lỗi: ${res.sync_error || 'kiểm tra CHAT_GIST_TOKEN / CHAT_GIST_ID'}`;
      } else if (res.storage === 'gist' && res.synced) {
        this._statusBadge.title = '☁ Đã đồng bộ lịch sử chat lên GitHub Secret Gist';
      }
    } catch {
      /* Ignore transient sync failures */
    }
  }

  private _storageKey(): string {
    const scope = this._username
      ? `${this._username}::${GLOBAL_CHAT_KEY}`
      : GLOBAL_CHAT_KEY;
    return `${STORAGE_PREFIX}${scope}`;
  }

  private _loadChat(): void {
    try {
      const raw = window.localStorage?.getItem(this._storageKey());
      if (!raw) {
        // One-time migration: carry over the most recent legacy per-notebook chat if present
        let bestParsed: any = null;
        let bestLen = 0;
        const prefix = this._username
          ? `${STORAGE_PREFIX}${this._username}::`
          : STORAGE_PREFIX;
        for (let i = 0; i < (window.localStorage?.length || 0); i++) {
          const k = window.localStorage.key(i);
          if (!k || !k.startsWith(prefix) || k === this._storageKey()) {
            continue;
          }
          const candidateRaw = window.localStorage.getItem(k);
          if (!candidateRaw) {
            continue;
          }
          try {
            const p = JSON.parse(candidateRaw);
            const len = Array.isArray(p?.messages) ? p.messages.length : 0;
            if (len > bestLen) {
              bestLen = len;
              bestParsed = p;
            }
          } catch {
            /* ignore malformed legacy entry */
          }
        }
        if (bestParsed) {
          this._messages = bestParsed.messages.slice(-MAX_STORED_MESSAGES);
          this._history = Array.isArray(bestParsed.history)
            ? bestParsed.history.slice(-MAX_STORED_HISTORY)
            : [];
          this._writeLocalChat();
          return;
        }
        this._messages = [];
        this._history = [];
        return;
      }
      const parsed = JSON.parse(raw);
      this._messages = Array.isArray(parsed?.messages)
        ? parsed.messages.slice(-MAX_STORED_MESSAGES)
        : [];
      this._history = Array.isArray(parsed?.history)
        ? parsed.history.slice(-MAX_STORED_HISTORY)
        : [];
    } catch {
      this._messages = [];
      this._history = [];
    }
  }

  private _saveChat(): void {
    this._writeLocalChat();
    void this._pushServerChat(GLOBAL_CHAT_KEY);
  }

  showNotice(kind: 'assistant' | 'error', text: string): void {
    this.setOpen(true);
    this._messages.push({ kind, text });
    this._renderMessages();
  }

  toggle(): void {
    this.setOpen(!this._isOpen);
  }

  setOpen(open: boolean): void {
    this._isOpen = open;
    this.node.classList.toggle('jain-drawer--closed', !open);
    this._onOpenChange?.(open);
    if (open) {
      this._textarea.focus();
    }
  }

  async runQuickAction(mode: AIMode, message = ''): Promise<void> {
    this.setOpen(true);
    await this._submit(mode, message);
  }

  private _build(): void {
    // Header
    const header = document.createElement('div');
    header.className = 'jain-header';
    const title = document.createElement('div');
    title.className = 'jain-title';
    const titleText = document.createElement('span');
    titleText.textContent = '✨ AI Assistant';
    this._userBadge = document.createElement('span');
    this._userBadge.className = 'jain-user-pill';
    this._userBadge.style.display = 'none';
    title.append(titleText, this._userBadge);

    const headerActions = document.createElement('div');
    headerActions.className = 'jain-header-actions';

    this._logoutBtn = document.createElement('button');
    this._logoutBtn.type = 'button';
    this._logoutBtn.className = 'jain-icon-btn';
    this._logoutBtn.title = 'Đăng xuất tài khoản';
    this._logoutBtn.textContent = '↪';
    this._logoutBtn.style.display = 'none';
    this._logoutBtn.addEventListener('click', () => {
      window.location.href = '/logout';
    });

    const restoreBtn = document.createElement('button');
    restoreBtn.type = 'button';
    restoreBtn.className = 'jain-icon-btn';
    restoreBtn.title = 'Khôi phục bài làm .ipynb từ bản sao lưu trình duyệt (sau khi Render restart)';
    restoreBtn.textContent = '💾';
    restoreBtn.addEventListener('click', () => {
      if (!this._callbacks.restoreLatestBackup) {
        return;
      }
      restoreBtn.disabled = true;
      void this._callbacks
        .restoreLatestBackup()
        .then(res => {
          this.showNotice(res.ok ? 'assistant' : 'error', res.message);
          if (res.ok && res.openUrl) {
            const linkCard = document.createElement('div');
            linkCard.className = 'jain-code-actions';
            const a = document.createElement('a');
            a.href = res.openUrl;
            a.className = 'jain-btn jain-btn--primary';
            a.style.textDecoration = 'none';
            a.textContent = 'Mở lại file đã khôi phục';
            linkCard.appendChild(a);
            this._messagesEl.lastElementChild?.appendChild(linkCard);
          }
        })
        .catch(err => {
          this.showNotice(
            'error',
            `Không khôi phục được: ${err instanceof Error ? err.message : String(err)}`
          );
        })
        .finally(() => {
          restoreBtn.disabled = false;
        });
    });

    const clearChatBtn = document.createElement('button');
    clearChatBtn.type = 'button';
    clearChatBtn.className = 'jain-icon-btn';
    clearChatBtn.title = 'Xóa hội thoại';
    clearChatBtn.textContent = '🗑';
    clearChatBtn.addEventListener('click', () => {
      this._history = [];
      this._messages = [];
      try {
        const prefix = this._username
          ? `${STORAGE_PREFIX}${this._username}::`
          : STORAGE_PREFIX;
        const toRemove: string[] = [];
        for (let i = 0; i < (window.localStorage?.length || 0); i++) {
          const k = window.localStorage.key(i);
          if (k && k.startsWith(prefix)) {
            toRemove.push(k);
          }
        }
        toRemove.forEach(k => window.localStorage.removeItem(k));
      } catch {
        /* ignore */
      }
      this._saveChat();
      this._renderMessages();
    });

    const settingsBtn = document.createElement('button');
    settingsBtn.type = 'button';
    settingsBtn.className = 'jain-icon-btn';
    settingsBtn.title = 'Cài đặt AI';
    settingsBtn.textContent = '⚙';
    settingsBtn.addEventListener('click', () => this._callbacks.openSettings());

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'jain-icon-btn';
    closeBtn.title = 'Đóng (Alt+A)';
    closeBtn.textContent = '×';
    closeBtn.addEventListener('click', () => this.setOpen(false));

    headerActions.append(
      restoreBtn,
      clearChatBtn,
      settingsBtn,
      this._logoutBtn,
      closeBtn
    );
    header.append(title, headerActions);

    // Status + context bar
    const statusBar = document.createElement('div');
    statusBar.className = 'jain-status-bar';

    const scopeWrap = document.createElement('div');
    scopeWrap.className = 'jain-row';
    this._scopeSelect = document.createElement('select');
    this._scopeSelect.className = 'jain-select';
    this._scopeSelect.title = 'Phạm vi ngữ cảnh gửi kèm cho AI';
    this._scopeSelect.innerHTML = `
      <option value="selected">Cell đang chọn</option>
      <option value="recent">Cell + 5 trước</option>
      <option value="overview">Cả notebook</option>
    `;
    this._scopeSelect.addEventListener('change', () => {
      this._scope = this._scopeSelect.value as ContextScope;
    });
    this._speedSelect = document.createElement('select');
    this._speedSelect.className = 'jain-select';
    this._speedSelect.title = 'Tốc độ vs độ suy luận (Gemini)';
    this._speedSelect.innerHTML = `
      <option value="fast">⚡ Nhanh</option>
      <option value="balanced">⚖ Cân bằng</option>
      <option value="deep">🧠 Sâu</option>
    `;
    this._speedSelect.value = this._speedMode;
    this._speedSelect.addEventListener('change', () => {
      this._speedMode = this._speedSelect.value as AISpeedMode;
      try {
        window.localStorage?.setItem(SPEED_STORAGE_KEY, this._speedMode);
      } catch {
        /* ignore */
      }
    });
    scopeWrap.append(this._scopeSelect, this._speedSelect);

    this._statusBadge = document.createElement('span');
    this._statusBadge.className = 'jain-badge';
    this._statusBadge.textContent = '...';
    this._statusBadge.title = 'Bấm ⚙ để thay đổi cấu hình AI';
    this._statusBadge.style.cursor = 'pointer';
    this._statusBadge.addEventListener('click', () =>
      this._callbacks.openSettings()
    );

    statusBar.append(scopeWrap, this._statusBadge);

    // Messages area
    this._messagesEl = document.createElement('div');
    this._messagesEl.className = 'jain-messages';

    // Quick action chips
    this._chipsEl = document.createElement('div');
    this._chipsEl.className = 'jain-chips';
    const actions: Array<{ label: string; mode: AIMode }> = [
      { label: 'Giải thích', mode: 'explain' },
      { label: 'Sửa lỗi', mode: 'fix' },
      { label: 'Tối ưu code', mode: 'refactor' },
      { label: 'Tạo code', mode: 'generate' }
    ];
    for (const act of actions) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'jain-chip';
      chip.textContent = act.label;
      chip.addEventListener('click', () => {
        if (act.mode === 'generate') {
          const prompt = this._textarea.value.trim();
          if (!prompt) {
            this._textarea.placeholder =
              'Mô tả code bạn muốn tạo rồi bấm Enter...';
            this._textarea.focus();
            return;
          }
          this._textarea.value = '';
          void this._submit('generate', prompt);
        } else {
          const prompt = this._textarea.value.trim();
          this._textarea.value = '';
          void this._submit(act.mode, prompt);
        }
      });
      this._chipsEl.appendChild(chip);
    }

    // Composer
    const composer = document.createElement('div');
    composer.className = 'jain-composer';
    this._imagePreviewBar = document.createElement('div');
    this._imagePreviewBar.className = 'jain-image-strip';
    this._imagePreviewBar.style.display = 'none';

    this._textarea = document.createElement('textarea');
    this._textarea.className = 'jain-textarea';
    this._textarea.placeholder =
      'Hỏi AI hoặc Ctrl+V dán ảnh chụp màn hình... (Enter gửi, Shift+Enter xuống dòng)';
    this._textarea.addEventListener('keydown', ev => {
      if (ev.key === 'Enter' && !ev.shiftKey) {
        ev.preventDefault();
        void this._submitFromTextarea();
      }
    });
    this._textarea.addEventListener('paste', ev => {
      const items = ev.clipboardData?.items;
      if (!items) {
        return;
      }
      const imageFiles: File[] = [];
      for (let i = 0; i < items.length; i++) {
        const item = items[i];
        if (item.kind === 'file' && item.type.startsWith('image/')) {
          const f = item.getAsFile();
          if (f) {
            imageFiles.push(f);
          }
        }
      }
      if (imageFiles.length > 0) {
        ev.preventDefault();
        void this._addImages(imageFiles);
      }
    });
    composer.addEventListener('dragover', ev => {
      if (ev.dataTransfer?.types.includes('Files')) {
        ev.preventDefault();
      }
    });
    composer.addEventListener('drop', ev => {
      const files = ev.dataTransfer?.files;
      if (!files || files.length === 0) {
        return;
      }
      const imgs: File[] = [];
      for (let i = 0; i < files.length; i++) {
        if (files[i].type.startsWith('image/')) {
          imgs.push(files[i]);
        }
      }
      if (imgs.length > 0) {
        ev.preventDefault();
        void this._addImages(imgs);
      }
    });

    const footer = document.createElement('div');
    footer.className = 'jain-composer-footer';

    const leftActions = document.createElement('div');
    leftActions.className = 'jain-row';
    this._fileInput = document.createElement('input');
    this._fileInput.type = 'file';
    this._fileInput.style.display = 'none';
    this._fileInput.addEventListener('change', () => {
      const file = this._fileInput.files?.[0];
      this._fileInput.value = '';
      if (file) {
        void this._handleUpload(file);
      }
    });

    this._uploadBtn = document.createElement('button');
    this._uploadBtn.type = 'button';
    this._uploadBtn.className = 'jain-btn';
    this._uploadBtn.title =
      'Tải file lên cho AI đọc: CSV, Excel, PDF, DOCX, TXT, MD, PY, IPYNB, JSON, ảnh, ZIP... (tối đa 25 MB)';
    this._uploadBtn.textContent = '📎 Tải file';
    this._uploadBtn.addEventListener('click', () => {
      this._fileInput.click();
    });
    const hint = document.createElement('span');
    hint.textContent = 'Alt+A';
    leftActions.append(this._fileInput, this._uploadBtn, hint);

    this._sendBtn = document.createElement('button');
    this._sendBtn.type = 'button';
    this._sendBtn.className = 'jain-btn jain-btn--primary';
    this._sendBtn.textContent = 'Gửi';
    this._sendBtn.addEventListener('click', () => {
      if (this._busy && this._abortController) {
        this._abortController.abort();
        return;
      }
      void this._submitFromTextarea();
    });
    footer.append(leftActions, this._sendBtn);
    composer.append(this._imagePreviewBar, this._textarea, footer);

    this.node.append(
      header,
      statusBar,
      this._messagesEl,
      this._chipsEl,
      composer
    );
  }

  private _updateStatusBadge(): void {
    if (!this._settings) {
      this._statusBadge.textContent = 'Chưa tải cấu hình';
      this._statusBadge.className = 'jain-badge';
      return;
    }
    const provider = this._settings.active_provider;
    const profile = this._settings.profiles[provider];
    const isLocal =
      provider === 'openai_compatible' &&
      (profile.base_url.includes('localhost') ||
        profile.base_url.includes('127.0.0.1'));

    if (profile.has_api_key || isLocal) {
      this._statusBadge.className = 'jain-badge jain-badge--ok';
      this._statusBadge.textContent = profile.model;
    } else {
      this._statusBadge.className = 'jain-badge jain-badge--warn';
      this._statusBadge.textContent = 'Chưa nhập key ⚙';
    }
  }

  private async _handleUpload(file: File): Promise<void> {
    if (this._busy) {
      return;
    }
    this._busy = true;
    this._uploadBtn.disabled = true;
    this._sendBtn.disabled = true;
    this._uploadBtn.textContent = 'Đang tải...';
    const nbName = this._callbacks.getContext('selected')?.notebook_name || '';

    try {
      const res = await uploadDataFile(file, nbName);
      this._messages.push({
        kind: 'assistant',
        text: `📎 Đã tải lên **\`${res.filename}\`** (${res.size_label}) vào cùng thư mục với notebook!\n\nBạn có thể hỏi ngay để AI đọc, phân tích, tóm tắt hoặc viết code xử lý file này.`,
        meta: 'Đã nhận diện file'
      });
      this._history.push({
        role: 'user',
        content: `Tôi vừa tải lên file dữ liệu ${res.filename} (${res.size_label}).`
      });
      this._history.push({
        role: 'assistant',
        content: `Tôi đã nhận file ${res.filename}. Thông tin cấu trúc:\n${res.preview}`
      });
      this._saveChat();
    } catch (err) {
      this._messages.push({
        kind: 'error',
        text: err instanceof Error ? err.message : String(err)
      });
    } finally {
      this._busy = false;
      this._uploadBtn.disabled = false;
      this._sendBtn.disabled = false;
      this._uploadBtn.textContent = '📎 Tải file';
      this._renderMessages();
    }
  }

  private async _addImages(files: File[]): Promise<void> {
    const remaining = MAX_PENDING_IMAGES - this._pendingImages.length;
    if (remaining <= 0) {
      this.showNotice(
        'error',
        `Tối đa ${MAX_PENDING_IMAGES} ảnh cho mỗi tin nhắn.`
      );
      return;
    }
    for (const file of files.slice(0, remaining)) {
      try {
        const prepared = await readAndResizeImage(file);
        this._pendingImages.push(prepared);
      } catch (err) {
        this.showNotice(
          'error',
          err instanceof Error ? err.message : String(err)
        );
      }
    }
    this._renderPendingImages();
    this._textarea.focus();
  }

  private _renderPendingImages(): void {
    this._imagePreviewBar.innerHTML = '';
    if (this._pendingImages.length === 0) {
      this._imagePreviewBar.style.display = 'none';
      return;
    }
    this._imagePreviewBar.style.display = 'flex';
    this._pendingImages.forEach((img, idx) => {
      const wrap = document.createElement('div');
      wrap.className = 'jain-image-thumb';
      const el = document.createElement('img');
      el.src = img.previewUrl;
      el.alt = `Ảnh ${idx + 1}`;
      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'jain-image-remove';
      rm.title = 'Gỡ ảnh';
      rm.textContent = '×';
      rm.addEventListener('click', () => {
        this._pendingImages.splice(idx, 1);
        this._renderPendingImages();
      });
      wrap.append(el, rm);
      this._imagePreviewBar.appendChild(wrap);
    });
  }

  private async _submitFromTextarea(): Promise<void> {
    const text = this._textarea.value.trim();
    if (!text && this._pendingImages.length === 0) {
      return;
    }
    this._textarea.value = '';
    await this._submit('chat', text);
  }

  private async _submit(mode: AIMode, message: string): Promise<void> {
    if (this._busy) {
      return;
    }
    const attached = this._pendingImages.splice(0, this._pendingImages.length);
    this._renderPendingImages();
    const effectiveMsg =
      message ||
      (attached.length > 0
        ? 'Hãy đọc và phân tích ảnh chụp màn hình này giúp mình.'
        : '');
    const labels: Record<AIMode, string> = {
      chat: effectiveMsg,
      generate: effectiveMsg || 'Tạo code cho cell hiện tại',
      explain: effectiveMsg || 'Giải thích cell hiện tại',
      fix: effectiveMsg || 'Sửa lỗi cell hiện tại',
      refactor: effectiveMsg || 'Tối ưu code trong cell hiện tại'
    };

    const userText = labels[mode];
    const displayText =
      attached.length > 0
        ? `${userText}\n[Đã đính kèm ${attached.length} ảnh]`
        : userText;
    const originalSnapshot = this._callbacks.getActiveCellSource();
    const context = this._callbacks.getContext(this._scope);

    this._messages.push({
      kind: 'user',
      text: displayText,
      imagePreviews: attached.map(a => a.previewUrl)
    });
    this._busy = true;
    this._abortController = new AbortController();
    this._sendBtn.disabled = false;
    this._sendBtn.textContent = 'Dừng';
    this._renderMessages();

    try {
      const res = await sendChat(
        {
          mode,
          message: effectiveMsg,
          notebook_context: context,
          history: this._history.slice(-20),
          language: this._settings?.language,
          speed_mode: this._speedMode,
          images: attached.map(({ mime_type, data }) => ({ mime_type, data }))
        },
        this._abortController.signal
      );

      this._history.push({ role: 'user', content: displayText });
      this._history.push({ role: 'assistant', content: res.reply });
      this._messages.push({
        kind: 'assistant',
        text: res.reply,
        suggestedCode: res.suggested_code || undefined,
        originalCodeSnapshot: originalSnapshot,
        meta: res.fallback_from
          ? `${res.model} (tự chuyển từ ${res.fallback_from})`
          : `${res.provider} · ${res.model}`
      });
      this._saveChat();
    } catch (err) {
      if (err instanceof Error && err.name === 'AbortError') {
        this._messages.push({
          kind: 'error',
          text: 'Đã dừng yêu cầu đang chờ.'
        });
      } else {
        this._messages.push({
          kind: 'error',
          text: err instanceof Error ? err.message : String(err)
        });
      }
    } finally {
      this._busy = false;
      this._abortController = null;
      this._sendBtn.disabled = false;
      this._sendBtn.textContent = 'Gửi';
      this._renderMessages();
    }
  }

  private _renderMessages(): void {
    this._messagesEl.innerHTML = '';

    if (this._messages.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'jain-empty';
      empty.innerHTML =
        '<strong>Xin chào!</strong><br/>Mình có thể giúp bạn <b>giải thích code</b>, <b>sửa lỗi traceback</b>, <b>tối ưu</b> hoặc <b>viết cell mới</b>.<br/><br/>Bấm <b>⚙</b> ở góc trên để chọn Gemini, OpenAI hoặc Ollama trước khi bắt đầu.';
      this._messagesEl.appendChild(empty);
      return;
    }

    for (const msg of this._messages) {
      const card = document.createElement('div');
      card.className = `jain-msg jain-msg--${msg.kind}`;

      if (msg.imagePreviews && msg.imagePreviews.length > 0) {
        const imgsRow = document.createElement('div');
        imgsRow.className = 'jain-msg-images';
        for (const src of msg.imagePreviews) {
          const im = document.createElement('img');
          im.src = src;
          im.alt = 'Ảnh chụp màn hình';
          imgsRow.appendChild(im);
        }
        card.appendChild(imgsRow);
      }

      const body = document.createElement('div');
      body.className = 'jain-msg-body';
      body.innerHTML = renderMarkdownSafe(msg.text);

      // Wire per-block Copy & Insert Cell buttons on every fenced code block
      body.querySelectorAll('.jain-code-block').forEach(block => {
        const codeEl = block.querySelector('pre code');
        const copyBtn = block.querySelector(
          '.jain-mini-copy'
        ) as HTMLButtonElement | null;
        const insertBtn = block.querySelector(
          '.jain-mini-insert'
        ) as HTMLButtonElement | null;
        const codeText = codeEl?.textContent ?? '';
        if (copyBtn) {
          copyBtn.addEventListener('click', () => {
            void copyTextSafe(codeText).then(() => {
              copyBtn.textContent = 'Đã chép ✓';
              setTimeout(() => {
                copyBtn.textContent = 'Sao chép';
              }, 1400);
            });
          });
        }
        if (insertBtn) {
          insertBtn.addEventListener('click', () => {
            this._callbacks.insertNewCellBelow(codeText);
            insertBtn.textContent = 'Đã chèn ✓';
            setTimeout(() => {
              insertBtn.textContent = '+ Chèn cell';
            }, 1400);
          });
        }
      });

      card.appendChild(body);

      if (msg.kind === 'assistant' && msg.meta) {
        const metaEl = document.createElement('div');
        metaEl.className = 'jain-hint';
        metaEl.style.marginTop = '6px';
        metaEl.textContent = msg.meta;
        card.appendChild(metaEl);
      }

      if (
        msg.kind === 'error' &&
        this._settings?.active_provider !== 'gemini' &&
        this._settings?.profiles.gemini.has_api_key &&
        this._callbacks.switchToGemini
      ) {
        const recovery = document.createElement('div');
        recovery.className = 'jain-code-actions';
        const backBtn = document.createElement('button');
        backBtn.type = 'button';
        backBtn.className = 'jain-btn jain-btn--primary';
        backBtn.textContent = 'Quay lại Google Gemini (đã có key)';
        backBtn.addEventListener('click', () => {
          void this._callbacks.switchToGemini?.().then(updated => {
            this.setSettings(updated);
          });
        });
        recovery.appendChild(backBtn);
        card.appendChild(recovery);
      }

      if (msg.kind === 'assistant' && msg.suggestedCode) {
        const current = msg.originalCodeSnapshot ?? '';
        const diffWrap = document.createElement('div');
        diffWrap.className = 'jain-diff';
        const diffHeader = document.createElement('div');
        diffHeader.className = 'jain-diff-header';
        diffHeader.textContent = current.trim()
          ? 'Xem trước thay đổi (Diff với cell lúc hỏi)'
          : 'Code đề xuất cho cell mới';
        const diffBody = document.createElement('div');
        diffBody.className = 'jain-diff-body';

        const lines = computeLineDiff(current, msg.suggestedCode);
        for (const line of lines) {
          const el = document.createElement('div');
          el.className =
            line.type === 'add'
              ? 'jain-diff-line jain-diff-line--add'
              : line.type === 'del'
                ? 'jain-diff-line jain-diff-line--del'
                : 'jain-diff-line';
          const prefix =
            line.type === 'add' ? '+ ' : line.type === 'del' ? '- ' : '  ';
          el.textContent = `${prefix}${line.text}`;
          diffBody.appendChild(el);
        }
        diffWrap.append(diffHeader, diffBody);
        card.appendChild(diffWrap);

        const actions = document.createElement('div');
        actions.className = 'jain-code-actions';

        const code = msg.suggestedCode;
        const applyBtn = document.createElement('button');
        applyBtn.type = 'button';
        applyBtn.className = 'jain-btn jain-btn--primary';
        applyBtn.textContent = 'Áp dụng vào cell';
        applyBtn.addEventListener('click', () => {
          const liveNow = this._callbacks.getActiveCellSource();
          if (
            msg.originalCodeSnapshot !== undefined &&
            liveNow !== msg.originalCodeSnapshot &&
            liveNow.trim() !== '' &&
            !window.confirm(
              'Cell hiện tại đã thay đổi kể từ lúc hỏi AI. Bạn có chắc muốn ghi đè không?'
            )
          ) {
            return;
          }
          this._callbacks.applyToActiveCell(code);
        });

        const insertBtn = document.createElement('button');
        insertBtn.type = 'button';
        insertBtn.className = 'jain-btn';
        insertBtn.textContent = 'Chèn cell mới';
        insertBtn.addEventListener('click', () => {
          this._callbacks.insertNewCellBelow(code);
        });

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'jain-btn';
        copyBtn.textContent = 'Sao chép';
        copyBtn.addEventListener('click', () => {
          void copyTextSafe(code).then(() => {
            copyBtn.textContent = 'Đã chép ✓';
            setTimeout(() => {
              copyBtn.textContent = 'Sao chép';
            }, 1400);
          });
        });

        actions.append(applyBtn, insertBtn, copyBtn);
        card.appendChild(actions);
      }

      this._messagesEl.appendChild(card);
    }

    if (this._busy) {
      const loading = document.createElement('div');
      loading.className = 'jain-hint';
      loading.textContent = '⏳ Đang chờ AI phản hồi...';
      this._messagesEl.appendChild(loading);
    }

    this._messagesEl.scrollTop = this._messagesEl.scrollHeight;
  }
}
