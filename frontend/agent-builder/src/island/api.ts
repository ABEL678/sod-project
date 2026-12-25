/**
 * HTTP-клиент внутреннего API конструктора (волна 7, шаги 7.6–7.8).
 *
 * Контракт — `agent_builder/README.md`, разделы «Формат ошибок», «Эндпоинты»:
 * - ошибки приходят в конверте `{code, message, issues: [...]}`;
 * - POST требует CSRF: заголовок `X-CSRFToken` (токен берётся из data-атрибута
 *   контейнера и НЕ сохраняется в localStorage);
 * - cookies сессии уходят с `credentials: 'same-origin'`.
 */

import type { EditorGraphJson, GraphJson } from '../graph/types';

/** Замечание валидации графа (формат `validate_graph` / конверта ошибок API). */
export interface ApiIssue {
  severity: string;
  code: string;
  message: string;
  node_id?: string | null;
  path?: string;
  edge_id?: string | null;
  nodes?: string[];
  [key: string]: unknown;
}

export interface ValidationResponse {
  is_valid: boolean;
  issues: ApiIssue[];
}

export interface VersionSummary {
  version: number;
  created_at?: string | null;
  created_by?: string | null;
}

export interface VersionDetail extends VersionSummary {
  graph_id?: number;
  graph_json: GraphJson;
}

export interface SaveVersionResponse {
  graph: Record<string, unknown>;
  version: VersionSummary;
}

export interface GraphDetailResponse {
  graph: Record<string, unknown>;
  current_version: number | null;
  versions: VersionSummary[];
}

export interface ImportResponse {
  graph: Record<string, unknown>;
  version: VersionDetail;
  created: boolean;
}

/** Ошибка API с HTTP-статусом, кодом и списком замечаний. */
export class ApiError extends Error {
  status: number;
  code: string;
  issues: ApiIssue[];

  constructor(status: number, code: string, message: string, issues: ApiIssue[] = []) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.issues = issues;
  }
}

export interface ApiRequestOptions {
  method?: 'GET' | 'POST';
  body?: unknown;
  csrfToken?: string;
  signal?: AbortSignal;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isIssue(value: unknown): value is ApiIssue {
  return (
    isRecord(value) &&
    typeof value.code === 'string' &&
    typeof value.message === 'string'
  );
}

/** Разбирает тело ответа; не-JSON (например HTML ошибки) → null. */
async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

/** Базовый запрос к API: JSON, CSRF для POST, единый разбор ошибок. */
export async function apiRequest<T>(url: string, options: ApiRequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (method === 'POST' && options.csrfToken) {
    headers['X-CSRFToken'] = options.csrfToken;
  }
  const response = await fetch(url, {
    method,
    headers,
    credentials: 'same-origin',
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  });
  const data = await readJson(response);
  if (!response.ok) {
    const payload = isRecord(data) ? data : {};
    const code = typeof payload.code === 'string' ? payload.code : `http_${response.status}`;
    const message =
      typeof payload.message === 'string'
        ? payload.message
        : `Сервер вернул ошибку ${response.status}.`;
    const issues = Array.isArray(payload.issues) ? payload.issues.filter(isIssue) : [];
    throw new ApiError(response.status, code, message, issues);
  }
  return data as T;
}

/** Текст ошибки для показа пользователю (сеть, таймаут, прочее). */
export function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message) return error.message;
  return 'неизвестная ошибка';
}

/** `POST /agent-builder/api/validate/` — тело `{graph_json}`. */
export function validateGraphRequest(
  url: string,
  csrfToken: string,
  graph: EditorGraphJson,
  signal?: AbortSignal,
): Promise<ValidationResponse> {
  return apiRequest<ValidationResponse>(url, {
    method: 'POST',
    body: { graph_json: graph },
    csrfToken,
    signal,
  });
}

/** `POST /agent-builder/api/graphs/<id>/versions/` — тело `{graph_json, base_version}`. */
export function saveGraphVersion(
  url: string,
  csrfToken: string,
  graph: EditorGraphJson,
  baseVersion: number,
): Promise<SaveVersionResponse> {
  return apiRequest<SaveVersionResponse>(url, {
    method: 'POST',
    body: { graph_json: graph, base_version: baseVersion },
    csrfToken,
  });
}

/** `GET /agent-builder/api/graphs/<id>/` — сводка графа и номер текущей версии. */
export function fetchGraphDetail(url: string): Promise<GraphDetailResponse> {
  return apiRequest<GraphDetailResponse>(url);
}

/** `GET /agent-builder/api/graphs/<id>/versions/<n>/` — версия целиком. */
export function fetchGraphVersion(url: string): Promise<{ version: VersionDetail }> {
  return apiRequest<{ version: VersionDetail }>(url);
}

/** URL версии по номеру: `<versionsUrl><n>/`. */
export function versionDetailUrl(versionsUrl: string, version: number): string {
  return `${versionsUrl.replace(/\/+$/, '')}/${version}/`;
}

export interface ImportPayload {
  graph: Record<string, unknown>;
  /** Без `target_graph_id` импорт создаёт НОВЫЙ граф компании (`created: true`). */
  target_graph_id?: number;
  base_version?: number;
  name?: string;
}

/** `POST /agent-builder/api/import/` — атомарный импорт (новая версия или новый граф). */
export function importGraphDocument(
  url: string,
  csrfToken: string,
  payload: ImportPayload,
): Promise<ImportResponse> {
  return apiRequest<ImportResponse>(url, {
    method: 'POST',
    body: payload,
    csrfToken,
  });
}

/**
 * URL страницы редактора нового графа по URL API графа (шаг 7.9):
 * `/agent-builder/api/graphs/<id>/` → `/agent-builder/graphs/<newId>/edit/`
 * (маршруты `agent_builder:api-graph-detail` и `agent_builder:editor`).
 */
export function graphEditUrl(graphApiUrl: string, graphId: number): string {
  const match = /^(.*)\/api\/graphs\/[^/]+\/?$/.exec(graphApiUrl);
  const base = match ? match[1] : graphApiUrl.replace(/\/+$/, '').replace(/\/api\/graphs\/[^/]+$/, '');
  return `${base}/graphs/${graphId}/edit/`;
}
