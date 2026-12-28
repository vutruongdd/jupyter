import { Dialog } from '@jupyterlab/apputils';
import { Widget } from '@lumino/widgets';

import {
  AILanguage,
  AIProviderName,
  AISettingsPublic,
  listModels,
  testConnection,
  updateSettings
} from './api';

class SettingsFormWidget extends Widget {
  private _state: AISettingsPublic;
  private _selectedProvider: AIProviderName;
  private _language: AILanguage;
  private _persist: boolean;

  private _providerSelect!: HTMLSelectElement;
  private _langSelect!: HTMLSelectElement;
  private _presetRow!: HTMLDivElement;
  private _modelChipsRow!: HTMLDivElement;
  private _baseUrlInput!: HTMLInputElement;
  private _modelInput!: HTMLInputElement;
  private _modelList!: HTMLDataListElement;
  private _apiKeyInput!: HTMLInputElement;
  private _keyStatus!: HTMLDivElement;
  private _persistCheckbox!: HTMLInputElement;
  private _testStatus!: HTMLDivElement;
  private _clearKeyPending = false;

  constructor(initial: AISettingsPublic) {
    super();
    this._state = initial;
    this._selectedProvider = initial.active_provider;
    this._language = initial.language;
    this._persist = initial.persist;
    this.addClass('jain-settings-form');
    this._build();
    this._syncProfileFields();
  }

  private _t(vi: string, en: string): string {
    return this._language === 'vi' ? vi : en;
  }

  private _build(): void {
    const root = this.node;

    // Provider row
    const providerField = document.createElement('div');
    providerField.className = 'jain-field';
    const providerLabel = document.createElement('label');
    providerLabel.textContent = 'Nhà cung cấp AI / Provider';
    this._providerSelect = document.createElement('select');
    this._providerSelect.className = 'jain-input';
    this._providerSelect.innerHTML = `
      <option value="gemini">Google Gemini (Khuyên dùng - có gói miễn phí)</option>
      <option value="openai_compatible">OpenAI-compatible (Ollama, OpenAI, Groq, LM Studio...)</option>
    `;
    this._providerSelect.value = this._selectedProvider;
    this._providerSelect.addEventListener('change', () => {
      this._selectedProvider = this._providerSelect.value as AIProviderName;
      this._clearKeyPending = false;
      this._apiKeyInput.value = '';
      this._testStatus.textContent = '';
      this._testStatus.className = 'jain-test-status';
      this._syncProfileFields();
    });
    providerField.append(providerLabel, this._providerSelect);
    root.appendChild(providerField);

    // Preset chips (shown for OpenAI-compatible)
    this._presetRow = document.createElement('div');
    this._presetRow.className = 'jain-row';
    this._presetRow.style.flexWrap = 'wrap';
    const presets = [
      {
        label: 'OpenRouter (Claude/GPT)',
        url: 'https://openrouter.ai/api/v1',
        model: 'anthropic/claude-opus-5.6'
      },
      {
        label: 'OpenAI',
        url: 'https://api.openai.com/v1',
        model: 'gpt-4o'
      },
      {
        label: 'Groq',
        url: 'https://api.groq.com/openai/v1',
        model: 'llama-3.3-70b-versatile'
      },
      {
        label: 'Ollama Local',
        url: 'http://localhost:11434/v1',
        model: 'qwen2.5-coder:7b'
      }
    ];
    for (const preset of presets) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'jain-chip';
      btn.textContent = preset.label;
      btn.addEventListener('click', () => {
        this._baseUrlInput.value = preset.url;
        this._modelInput.value = preset.model;
      });
      this._presetRow.appendChild(btn);
    }
    root.appendChild(this._presetRow);

    // Base URL
    const urlField = document.createElement('div');
    urlField.className = 'jain-field';
    const urlLabel = document.createElement('label');
    urlLabel.textContent = 'Base URL';
    this._baseUrlInput = document.createElement('input');
    this._baseUrlInput.type = 'text';
    this._baseUrlInput.className = 'jain-input';
    urlField.append(urlLabel, this._baseUrlInput);
    root.appendChild(urlField);

    // Model + load list button
    const modelField = document.createElement('div');
    modelField.className = 'jain-field';
    const modelLabel = document.createElement('label');
    modelLabel.textContent = 'Model';
    const modelRow = document.createElement('div');
    modelRow.className = 'jain-row';
    this._modelInput = document.createElement('input');
    this._modelInput.type = 'text';
    this._modelInput.className = 'jain-input';
    this._modelList = document.createElement('datalist');
    this._modelList.id = 'jain-model-datalist';
    this._modelInput.setAttribute('list', this._modelList.id);
    const loadModelsBtn = document.createElement('button');
    loadModelsBtn.type = 'button';
    loadModelsBtn.className = 'jain-btn';
    loadModelsBtn.textContent = 'Tải danh sách';
    loadModelsBtn.addEventListener('click', async () => {
      await this._handleLoadModels(loadModelsBtn);
    });
    modelRow.append(this._modelInput, loadModelsBtn, this._modelList);
    this._modelChipsRow = document.createElement('div');
    this._modelChipsRow.className = 'jain-row';
    this._modelChipsRow.style.flexWrap = 'wrap';
    modelField.append(modelLabel, modelRow, this._modelChipsRow);
    root.appendChild(modelField);

    // API Key
    const keyField = document.createElement('div');
    keyField.className = 'jain-field';
    const keyLabel = document.createElement('label');
    keyLabel.textContent = 'API Key (chỉ giữ trong bộ nhớ phiên chạy)';
    const keyRow = document.createElement('div');
    keyRow.className = 'jain-row';
    this._apiKeyInput = document.createElement('input');
    this._apiKeyInput.type = 'password';
    this._apiKeyInput.autocomplete = 'off';
    this._apiKeyInput.className = 'jain-input';
    this._apiKeyInput.placeholder = 'Để trống nếu giữ key hiện tại hoặc dùng Ollama';
    const clearBtn = document.createElement('button');
    clearBtn.type = 'button';
    clearBtn.className = 'jain-btn';
    clearBtn.textContent = 'Xóa Key';
    clearBtn.addEventListener('click', () => {
      this._clearKeyPending = true;
      this._apiKeyInput.value = '';
      this._keyStatus.textContent = this._t(
        'Sẽ xóa session key khi bấm Lưu (env var nếu có vẫn dùng được).',
        'Session key will be cleared on Save (env var still applies if set).'
      );
    });
    keyRow.append(this._apiKeyInput, clearBtn);
    this._keyStatus = document.createElement('div');
    this._keyStatus.className = 'jain-hint';
    keyField.append(keyLabel, keyRow, this._keyStatus);
    root.appendChild(keyField);

    // Language
    const langField = document.createElement('div');
    langField.className = 'jain-field';
    const langLabel = document.createElement('label');
    langLabel.textContent = 'Ngôn ngữ trả lời / Language';
    this._langSelect = document.createElement('select');
    this._langSelect.className = 'jain-input';
    this._langSelect.innerHTML = `
      <option value="vi">Tiếng Việt</option>
      <option value="en">English</option>
    `;
    this._langSelect.value = this._language;
    this._langSelect.addEventListener('change', () => {
      this._language = this._langSelect.value as AILanguage;
    });
    langField.append(langLabel, this._langSelect);
    root.appendChild(langField);

    // Persist non-secret preferences toggle
    const persistRow = document.createElement('label');
    persistRow.className = 'jain-row jain-hint';
    this._persistCheckbox = document.createElement('input');
    this._persistCheckbox.type = 'checkbox';
    this._persistCheckbox.checked = this._persist;
    persistRow.append(
      this._persistCheckbox,
      document.createTextNode(
        'Lưu tùy chọn provider/model/ngôn ngữ (KHÔNG bao giờ lưu API key xuống ổ đĩa)'
      )
    );
    root.appendChild(persistRow);

    // Test connection button + status
    const testRow = document.createElement('div');
    testRow.className = 'jain-row';
    const testBtn = document.createElement('button');
    testBtn.type = 'button';
    testBtn.className = 'jain-btn';
    testBtn.textContent = 'Kiểm tra kết nối';
    testBtn.addEventListener('click', async () => {
      await this._handleTest(testBtn);
    });
    testRow.appendChild(testBtn);
    this._testStatus = document.createElement('div');
    this._testStatus.className = 'jain-hint';
    root.append(testRow, this._testStatus);
  }

  private _syncProfileFields(): void {
    const profile = this._state.profiles[this._selectedProvider];
    this._presetRow.style.display =
      this._selectedProvider === 'openai_compatible' ? 'flex' : 'none';
    this._baseUrlInput.value = profile.base_url;
    this._modelInput.value = profile.model;

    // Populate 1-click chips for strongest coding models per provider
    this._modelChipsRow.innerHTML = '';
    const quickModels =
      this._selectedProvider === 'gemini'
        ? [
            { label: '✅ gemini-3-flash-preview', id: 'gemini-3-flash-preview' },
            { label: '⚡ gemini-3.5-flash-lite', id: 'gemini-3.5-flash-lite' },
            { label: '🚀 gemini-4-hydrogen', id: 'gemini-4-hydrogen' },
            { label: '🔥 gemini-3.8-flash', id: 'gemini-3.8-flash' },
            { label: '🧠 gemini-3.1-pro-preview', id: 'gemini-3.1-pro-preview' }
          ]
        : [
            { label: 'Claude Opus 5.6', id: 'anthropic/claude-opus-5.6' },
            { label: 'Claude Opus Latest', id: '~anthropic/claude-opus-latest' },
            { label: 'DeepSeek V4.1 Flash', id: 'deepseek/deepseek-v4.1-flash' },
            { label: 'Gemini 3.1 Pro', id: 'google/gemini-3.1-pro-preview' }
          ];
    for (const m of quickModels) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'jain-chip';
      chip.textContent = m.label;
      chip.title = m.id;
      chip.addEventListener('click', () => {
        this._modelInput.value = m.id;
        if (this._selectedProvider === 'openai_compatible') {
          this._baseUrlInput.value = 'https://openrouter.ai/api/v1';
        }
      });
      this._modelChipsRow.appendChild(chip);
    }

    // Keep provider dropdown labels annotated with key status so users don't switch accidentally
    const gemOpt = this._providerSelect.querySelector('option[value="gemini"]');
    const oaiOpt = this._providerSelect.querySelector(
      'option[value="openai_compatible"]'
    );
    if (gemOpt) {
      gemOpt.textContent = this._state.profiles.gemini.has_api_key
        ? 'Google Gemini [Đã có key ✓]'
        : 'Google Gemini [Chưa có key]';
    }
    if (oaiOpt) {
      oaiOpt.textContent = this._state.profiles.openai_compatible.has_api_key
        ? 'OpenAI-compatible (OpenRouter, OpenAI, Ollama) [Đã có key ✓]'
        : 'OpenAI-compatible (OpenRouter, OpenAI, Ollama) [Cần nhập key]';
    }

    if (profile.has_api_key) {
      const src =
        profile.api_key_source === 'env'
          ? 'biến môi trường / Secrets'
          : 'bộ nhớ phiên này';
      this._keyStatus.textContent = `Đã có key (${profile.api_key_preview}) từ ${src}.`;
    } else {
      this._keyStatus.textContent =
        this._selectedProvider === 'openai_compatible'
          ? '⚠ Chưa có key cho OpenRouter/OpenAI/Groq (chỉ Ollama local không cần key). Nếu chưa có key riêng, chọn lại Google Gemini!'
          : 'Chưa có Gemini API key.';
    }
  }

  private async _saveCurrentValues(): Promise<AISettingsPublic> {
    const updated = await updateSettings({
      active_provider: this._selectedProvider,
      language: this._language,
      persist: this._persistCheckbox.checked,
      provider: this._selectedProvider,
      base_url: this._baseUrlInput.value.trim(),
      model: this._modelInput.value.trim(),
      api_key: this._apiKeyInput.value.trim() || undefined,
      clear_api_key: this._clearKeyPending || undefined
    });
    this._state = updated;
    this._clearKeyPending = false;
    this._apiKeyInput.value = '';
    this._syncProfileFields();
    return updated;
  }

  private async _handleLoadModels(btn: HTMLButtonElement): Promise<void> {
    btn.disabled = true;
    this._testStatus.className = 'jain-test-status';
    this._testStatus.textContent = 'Đang tải danh sách model...';
    try {
      await this._saveCurrentValues();
      const res = await listModels(this._selectedProvider);
      this._modelList.innerHTML = '';
      for (const m of res.models) {
        const opt = document.createElement('option');
        opt.value = m;
        this._modelList.appendChild(opt);
      }
      this._testStatus.className = 'jain-test-status jain-test-status--ok';
      this._testStatus.textContent = `Đã tải ${res.models.length} model. Bấm vào ô Model để chọn.`;
    } catch (err) {
      this._testStatus.className = 'jain-test-status jain-test-status--err';
      this._testStatus.textContent =
        err instanceof Error ? err.message : String(err);
    } finally {
      btn.disabled = false;
    }
  }

  private async _handleTest(btn: HTMLButtonElement): Promise<void> {
    btn.disabled = true;
    this._testStatus.className = 'jain-test-status';
    this._testStatus.textContent = 'Đang kiểm tra kết nối...';
    try {
      await this._saveCurrentValues();
      const res = await testConnection(this._selectedProvider);
      this._testStatus.className = 'jain-test-status jain-test-status--ok';
      this._testStatus.textContent = `Kết nối thành công! (${res.provider} / ${res.model})`;
    } catch (err) {
      this._testStatus.className = 'jain-test-status jain-test-status--err';
      this._testStatus.textContent =
        err instanceof Error ? err.message : String(err);
    } finally {
      btn.disabled = false;
    }
  }

  getValue(): {
    active_provider: AIProviderName;
    language: AILanguage;
    persist: boolean;
    provider: AIProviderName;
    base_url: string;
    model: string;
    api_key?: string;
    clear_api_key?: boolean;
  } {
    return {
      active_provider: this._selectedProvider,
      language: this._language,
      persist: this._persistCheckbox.checked,
      provider: this._selectedProvider,
      base_url: this._baseUrlInput.value.trim(),
      model: this._modelInput.value.trim(),
      api_key: this._apiKeyInput.value.trim() || undefined,
      clear_api_key: this._clearKeyPending || undefined
    };
  }
}

export async function openSettingsDialog(
  current: AISettingsPublic
): Promise<AISettingsPublic | null> {
  const form = new SettingsFormWidget(current);
  const dialog = new Dialog({
    title: 'Cài đặt AI Assistant',
    body: form,
    buttons: [
      Dialog.cancelButton({ label: 'Hủy' }),
      Dialog.okButton({ label: 'Lưu cài đặt' })
    ]
  });

  const result = await dialog.launch();
  if (!result.button.accept) {
    return null;
  }
  const payload = form.getValue();
  return updateSettings(payload);
}
