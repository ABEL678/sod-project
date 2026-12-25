/**
 * SOD-адаптер `EditorApi` (волна 2.4A, задача 5.2): транспорт к внутреннему
 * API конструктора СОД (`/agent-builder/api/...`) поверх `fetch`.
 *
 * - URL-ы берутся из data-* контейнера `#agent-builder-root` (см. island/config.ts);
 * - ошибки приходят в конверте `{code, message, issues: [...]}` → `EditorApiError`
 *   (статус, код, замечания) — ядро показывает их и передаёт в `onApiError`;
 * - POST требует CSRF: заголовок `X-CSRFToken` (токен из data-csrf-token,
 *   не сохраняется в localStorage и не выводится в разметку);
 * - cookies сессии уходят с `credentials: 'same-origin'`.
 *
 * GIP-адаптер (волна 2.4B) реализует тот же интерфейс `EditorApi` в GIP-репо
 * поверх BFF `/api/agent-builder/*` — ядро пакета от этого не меняется.
 */

import { EditorApiError } from '@sod/agent-builder-editor';
import type {
  ApiIssue,
  CreateRunPayload,
  EditorApi,
  EventsResponse,
  GraphDetailResponse,
  HumanResumePayload,
  ImportPayload,
  ImportResponse,
  RunListResponse,
  RunSummary,
  SaveVersionResponse,
  TraceResponse,
  ValidationResponse,
  VersionDetail,
} from '@sod/agent-builder-editor';
import type { EditorGraphJson } from '@sod/agent-builder-editor';
import type { IslandConfig } from './island/config';

export interface SodApiRequestOptions {
  method?: 'GET' | 'POST';
  body?: unknown;
  csrfToken?: string;
  signal?: AbortSignal;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isIssue(value: unknown): value is ApiIssue {
  return isRecord(value) && typeof value.code === 'string' && typeof value.message === 'string';
}

/** Разбирает тело ответа; не-JSON (например HTML ошибки) → null. */
async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

/** Базовый запрос к API СОД: JSON, CSRF для POST, единый разбор конверта ошибок. */
export async function sodApiRequest<T>(url: string, options: SodApiRequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (method === 'POST' && options.csrfToken) headers['X-CSRFToken'] = options.csrfToken;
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
    throw new EditorApiError(response.status, code, message, issues);
  }
  return data as T;
}

function trimSlash(url: string): string {
  return url.replace(/\/+$/, '');
}

/** URL версии по номеру: `<versionsUrl><n>/`. */
export function versionDetailUrl(versionsUrl: string, version: number): string {
  return `${trimSlash(versionsUrl)}/${version}/`;
}

/**
 * URL страницы редактора графа по URL API графа (маршруты
 * `agent_builder:api-graph-detail` и `agent_builder:editor`):
 * `/agent-builder/api/graphs/<id>/` → `/agent-builder/graphs/<newId>/edit/`.
 */
export function graphEditUrl(graphApiUrl: string, graphId: number): string {
  const match = /^(.*)\/api\/graphs\/[^/]+\/?$/.exec(graphApiUrl);
  const base = match ? match[1] : graphApiUrl.replace(/\/+$/, '').replace(/\/api\/graphs\/[^/]+$/, '');
  return `${base}/graphs/${graphId}/edit/`;
}

export function runDetailUrl(runsUrl: string, runId: number): string {
  return `${trimSlash(runsUrl)}/${runId}/`;
}

export function runEventsUrl(runsUrl: string, runId: number, afterSeq: number): string {
  return `${runDetailUrl(runsUrl, runId)}events/?after_seq=${Math.max(0, Math.floor(afterSeq))}`;
}

export function runCancelUrl(runsUrl: string, runId: number): string {
  return `${runDetailUrl(runsUrl, runId)}cancel/`;
}

export function runResumeUrl(runsUrl: string, runId: number): string {
  return `${runDetailUrl(runsUrl, runId)}resume/`;
}

export function runTraceUrl(runsUrl: string, runId: number): string {
  return `${runDetailUrl(runsUrl, runId)}trace/`;
}

export function runsListUrl(runsUrl: string, graphId?: number): string {
  const base = `${trimSlash(runsUrl)}/`;
  return graphId === undefined ? base : `${base}?graph=${graphId}`;
}

/** Строит SOD-адаптер `EditorApi` по конфигурации острова (data-*). */
export function createSodEditorApi(config: IslandConfig): EditorApi {
  const { api, csrfToken, graphId } = config;
  return {
    validateGraph(graph: EditorGraphJson, signal?: AbortSignal): Promise<ValidationResponse> {
      return sodApiRequest<ValidationResponse>(api.validate, {
        method: 'POST',
        body: { graph_json: graph },
        csrfToken,
        signal,
      });
    },
    saveGraphVersion(
      graph: EditorGraphJson,
      baseVersion: number,
      signal?: AbortSignal,
    ): Promise<SaveVersionResponse> {
      return sodApiRequest<SaveVersionResponse>(api.versions, {
        method: 'POST',
        body: { graph_json: graph, base_version: baseVersion },
        csrfToken,
        signal,
      });
    },
    getGraphDetail(signal?: AbortSignal): Promise<GraphDetailResponse> {
      return sodApiRequest<GraphDetailResponse>(api.graph, { signal });
    },
    getGraphVersion(version: number, signal?: AbortSignal): Promise<{ version: VersionDetail }> {
      return sodApiRequest<{ version: VersionDetail }>(versionDetailUrl(api.versions, version), {
        signal,
      });
    },
    importGraph(payload: ImportPayload, signal?: AbortSignal): Promise<ImportResponse> {
      return sodApiRequest<ImportResponse>(api.import, {
        method: 'POST',
        body: payload,
        csrfToken,
        signal,
      });
    },
    createRun(payload: CreateRunPayload, signal?: AbortSignal): Promise<{ run: RunSummary }> {
      return sodApiRequest<{ run: RunSummary }>(`${trimSlash(api.runs)}/`, {
        method: 'POST',
        body: payload,
        csrfToken,
        signal,
      });
    },
    listRuns(signal?: AbortSignal): Promise<RunListResponse> {
      return sodApiRequest<RunListResponse>(runsListUrl(api.runs, graphId), { signal });
    },
    getRunEvents(runId: number, afterSeq: number, signal?: AbortSignal): Promise<EventsResponse> {
      return sodApiRequest<EventsResponse>(runEventsUrl(api.runs, runId, afterSeq), { signal });
    },
    cancelRun(runId: number, signal?: AbortSignal): Promise<{ run: RunSummary }> {
      return sodApiRequest<{ run: RunSummary }>(runCancelUrl(api.runs, runId), {
        method: 'POST',
        body: {},
        csrfToken,
        signal,
      });
    },
    resumeRun(
      runId: number,
      payload: HumanResumePayload,
      signal?: AbortSignal,
    ): Promise<{ run: RunSummary }> {
      return sodApiRequest<{ run: RunSummary }>(runResumeUrl(api.runs, runId), {
        method: 'POST',
        body: payload,
        csrfToken,
        signal,
      });
    },
    getRunTrace(runId: number, signal?: AbortSignal): Promise<TraceResponse> {
      return sodApiRequest<TraceResponse>(runTraceUrl(api.runs, runId), { signal });
    },
    editorUrlForGraph(id: number): string {
      return graphEditUrl(api.graph, id);
    },
    navigate(url: string): void {
      window.location.assign(url);
    },
  };
}
