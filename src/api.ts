import { URLExt } from '@jupyterlab/coreutils';
import { ServerConnection } from '@jupyterlab/services';

export type AIProviderName = 'gemini' | 'openai_compatible';
export type AILanguage = 'vi' | 'en';
export type AISpeedMode = 'fast' | 'balanced' | 'deep';
export type AIMode = 'chat' | 'generate' | 'explain' | 'fix' | 'refactor';
export type ContextScope = 'selected' | 'recent' | 'overview';

export interface ProviderProfilePublic {
  base_url: string;
  model: string;
  has_api_key: boolean;
  api_key_source: 'session' | 'env' | 'none';
  api_key_preview: string;
}

export interface AISettingsPublic {
  active_provider: AIProviderName;
  language: AILanguage;
  speed_mode: AISpeedMode;
  persist: boolean;
  username?: string;
  multi_user?: boolean;
  profiles: Record<AIProviderName, ProviderProfilePublic>;
}

export interface AISettingsUpdate {
  active_provider?: AIProviderName;
  language?: AILanguage;
  speed_mode?: AISpeedMode;
  persist?: boolean;
  provider?: AIProviderName;
  base_url?: string;
  model?: string;
  api_key?: string;
  clear_api_key?: boolean;
}

export interface CellContext {
  index: number;
  cell_type: string;
  source: string;
  output_text?: string;
  error_text?: string;
}

export interface NotebookContext {
  scope: ContextScope;
  notebook_name?: string;
  recent_cells?: CellContext[];
  active_cell?: CellContext;
}

export interface ChatTurn {
  role: 'user' | 'assistant';
  content: string;
}

export interface ChatResponse {
  reply: string;
  suggested_code: string;
  provider: AIProviderName;
  model: string;
  fallback_from?: string;
}

export interface TestResponse {
  ok: boolean;
  provider: AIProviderName;
  model: string;
  reply: string;
}

export interface ModelsResponse {
  provider: AIProviderName;
  models: string[];
}

async function requestAPI<T>(
  endPoint: string,
  init: RequestInit = {}
): Promise<T> {
  const settings = ServerConnection.makeSettings();
  const requestUrl = URLExt.join(
    settings.baseUrl,
    'jupyter-ai-notebook',
    endPoint
  );

  const response = await ServerConnection.makeRequest(
    requestUrl,
    init,
    settings
  );

  let data: any = {};
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { error: text };
    }
  }

  if (!response.ok) {
    let msg: string;
    if (response.status === 403 || response.status === 401) {
      msg =
        'Phiên đăng nhập đã hết hạn hoặc máy chủ vừa khởi động lại (HTTP ' +
        response.status +
        '). Hãy bấm Ctrl+F5 để tải lại trang và đăng nhập lại!';
    } else if (typeof data?.error === 'string' && data.error) {
      msg = data.error;
    } else {
      msg = `HTTP ${response.status} ${response.statusText}`;
    }
    throw new Error(msg);
  }
  return data as T;
}

export function getSettings(): Promise<AISettingsPublic> {
  return requestAPI<AISettingsPublic>('settings', { method: 'GET' });
}

export function updateSettings(
  update: AISettingsUpdate
): Promise<AISettingsPublic> {
  return requestAPI<AISettingsPublic>('settings', {
    method: 'POST',
    body: JSON.stringify(update),
    headers: { 'Content-Type': 'application/json' }
  });
}

export interface TestPayload {
  provider?: AIProviderName;
  base_url?: string;
  model?: string;
  api_key?: string;
  clear_api_key?: boolean;
}

export function testConnection(
  payload?: AIProviderName | TestPayload
): Promise<TestResponse> {
  const body =
    typeof payload === 'string'
      ? { provider: payload }
      : payload || {};
  return requestAPI<TestResponse>('settings/test', {
    method: 'POST',
    body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json' }
  });
}

export function listModels(
  payload?: AIProviderName | TestPayload
): Promise<ModelsResponse> {
  const body =
    typeof payload === 'string'
      ? { provider: payload }
      : payload || {};
  return requestAPI<ModelsResponse>('models', {
    method: 'POST',
    body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json' }
  });
}

export interface UploadResponse {
  ok: boolean;
  filename: string;
  size_bytes: number;
  size_label: string;
  preview: string;
}

export function uploadDataFile(
  file: File,
  notebookName: string
): Promise<UploadResponse> {
  const form = new FormData();
  form.append('file', file, file.name);
  form.append('notebook_name', notebookName || '');
  return requestAPI<UploadResponse>('upload', {
    method: 'POST',
    body: form
  });
}

export interface SyncedChatResponse {
  notebook: string;
  storage?: 'gist' | 'local';
  messages: Array<{
    kind: 'user' | 'assistant';
    text: string;
    suggestedCode?: string;
    originalCodeSnapshot?: string;
    meta?: string;
  }>;
  history: ChatTurn[];
}

export function getChatHistory(
  notebookName: string
): Promise<SyncedChatResponse> {
  const q = encodeURIComponent(notebookName || 'default');
  return requestAPI<SyncedChatResponse>(`history?notebook=${q}`, {
    method: 'GET'
  });
}

export function saveChatHistory(
  notebookName: string,
  messages: Array<{
    kind: 'user' | 'assistant' | 'error';
    text: string;
    suggestedCode?: string;
    originalCodeSnapshot?: string;
    meta?: string;
  }>,
  history: ChatTurn[]
): Promise<{
  ok: boolean;
  count: number;
  storage?: 'gist' | 'local';
  synced?: boolean;
  sync_error?: string;
}> {
  return requestAPI<{
    ok: boolean;
    count: number;
    storage?: 'gist' | 'local';
    synced?: boolean;
    sync_error?: string;
  }>('history', {
    method: 'POST',
    body: JSON.stringify({
      notebook: notebookName || 'default',
      messages,
      history
    }),
    headers: { 'Content-Type': 'application/json' }
  });
}

export interface ChatImagePayload {
  mime_type: string;
  data: string;
}

export function backupNotebookCloud(
  path: string,
  content: string
): Promise<{ ok: boolean; cloud_synced: boolean; reason?: string }> {
  return requestAPI<{ ok: boolean; cloud_synced: boolean; reason?: string }>(
    'backup',
    {
      method: 'POST',
      body: JSON.stringify({ path, content }),
      headers: { 'Content-Type': 'application/json' }
    }
  );
}

export function restoreNotebookFile(
  path: string,
  content: string
): Promise<{ ok: boolean; path: string }> {
  return requestAPI<{ ok: boolean; path: string }>('restore', {
    method: 'POST',
    body: JSON.stringify({ path, content }),
    headers: { 'Content-Type': 'application/json' }
  });
}

export function sendChat(
  payload: {
    mode: AIMode;
    message: string;
    notebook_context?: NotebookContext;
    history: ChatTurn[];
    language?: AILanguage;
    speed_mode?: AISpeedMode;
    images?: ChatImagePayload[];
  },
  signal?: AbortSignal
): Promise<ChatResponse> {
  return requestAPI<ChatResponse>('chat', {
    method: 'POST',
    body: JSON.stringify(payload),
    headers: { 'Content-Type': 'application/json' },
    signal
  });
}
