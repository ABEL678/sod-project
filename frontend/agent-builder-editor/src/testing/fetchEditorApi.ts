/**
 * ТЕСТОВЫЙ транспорт `EditorApi` (не входит в публичный экспорт пакета).
 *
 * Повторяет поведение настоящего HTTP-адаптера (СОД: `frontend/agent-builder/
 * src/sodApi.ts`): fetch, JSON, CSRF-заголовок для POST, конверт ошибок
 * `{code, message, issues}` → `EditorApiError`. URL-ы и токены — только
 * параметры; конкретных адресов СОД здесь нет, их задаёт тест.
 *
 * Нужен, чтобы прежние компонентные тесты (моки `fetch` по URL) проверяли
 * ядро без настоящего бэкенда: `createTestApi(config)` собирает `EditorApi`
 * из тестовой конфигурации с полями `api`/`csrfToken`.
 */

import { EditorApiError } from '../api/types';
import type { EditorApi, CreateRunPayload } from '../api/EditorApi';
import type {
  ApiIssue,
  GraphDetailResponse,
  ImportPayload,
  ImportResponse,
  SaveVersionResponse,
  ValidationResponse,
  VersionDetail,
} from '../api/types';
import type { EditorGraphJson, GraphMode } from '../graph/types';
import type {
  EventsResponse,
  HumanResumePayload,
  RunListResponse,
  RunSummary,
  TraceResponse,
} from '../execution/types';

/** Конфигурация редактора в тестах: ядро + параметры тестового транспорта. */
export interface TestConfig {
  graphId: number;
  graphName: string;
  graphMode: GraphMode;
  graphVersion: number | null;
  userId?: number;
  userRole: string;
  canWrite: boolean;
  csrfToken: string;
  api: {
    graph: string;
    versions: string;
    validate: string;
    import: string;
    runs: string;
    export?: string;
  };
  initialGraphElementId?: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isIssue(value: unknown): value is ApiIssue {
  return isRecord(value) && typeof value.code === 'string' && typeof value.message === 'string';
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

interface RequestOptions {
  method?: 'GET' | 'POST';
  body?: unknown;
  csrfToken?: string;
  signal?: AbortSignal;
}

async function request<T>(url: string, options: RequestOptions = {}): Promise<T> {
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

export function testEditorUrlForGraph(graphApiUrl: string, graphId: number): string {
  const match = /^(.*)\/api\/graphs\/[^/]+\/?$/.exec(graphApiUrl);
  const base = match ? match[1] : graphApiUrl.replace(/\/+$/, '').replace(/\/api\/graphs\/[^/]+$/, '');
  return `${base}/graphs/${graphId}/edit/`;
}

/** Собирает тестовый `EditorApi` по конфигурации компонентных тестов. */
export function createTestApi(config: TestConfig): EditorApi {
  const { api, csrfToken, graphId } = config;
  const runsUrl = api.runs;
  const runBase = (id: number) => `${trimSlash(runsUrl)}/${id}`;
  return {
    validateGraph(graph: EditorGraphJson, signal?: AbortSignal): Promise<ValidationResponse> {
      return request<ValidationResponse>(api.validate, {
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
      return request<SaveVersionResponse>(api.versions, {
        method: 'POST',
        body: { graph_json: graph, base_version: baseVersion },
        csrfToken,
        signal,
      });
    },
    getGraphDetail(signal?: AbortSignal): Promise<GraphDetailResponse> {
      return request<GraphDetailResponse>(api.graph, { signal });
    },
    getGraphVersion(version: number, signal?: AbortSignal): Promise<{ version: VersionDetail }> {
      return request<{ version: VersionDetail }>(
        `${trimSlash(api.versions)}/${version}/`,
        { signal },
      );
    },
    importGraph(payload: ImportPayload, signal?: AbortSignal): Promise<ImportResponse> {
      return request<ImportResponse>(api.import, {
        method: 'POST',
        body: payload,
        csrfToken,
        signal,
      });
    },
    createRun(payload: CreateRunPayload, signal?: AbortSignal): Promise<{ run: RunSummary }> {
      return request<{ run: RunSummary }>(`${trimSlash(runsUrl)}/`, {
        method: 'POST',
        body: payload,
        csrfToken,
        signal,
      });
    },
    listRuns(signal?: AbortSignal): Promise<RunListResponse> {
      return request<RunListResponse>(`${trimSlash(runsUrl)}/?graph=${graphId}`, { signal });
    },
    getRunEvents(runId: number, afterSeq: number, signal?: AbortSignal): Promise<EventsResponse> {
      return request<EventsResponse>(
        `${runBase(runId)}/events/?after_seq=${Math.max(0, Math.floor(afterSeq))}`,
        { signal },
      );
    },
    cancelRun(runId: number, signal?: AbortSignal): Promise<{ run: RunSummary }> {
      return request<{ run: RunSummary }>(`${runBase(runId)}/cancel/`, {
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
      return request<{ run: RunSummary }>(`${runBase(runId)}/resume/`, {
        method: 'POST',
        body: payload,
        csrfToken,
        signal,
      });
    },
    getRunTrace(runId: number, signal?: AbortSignal): Promise<TraceResponse> {
      return request<TraceResponse>(`${runBase(runId)}/trace/`, { signal });
    },
    editorUrlForGraph(id: number): string {
      return testEditorUrlForGraph(api.graph, id);
    },
    navigate(url: string): void {
      if (typeof window !== 'undefined' && window.location) window.location.assign(url);
    },
  };
}
