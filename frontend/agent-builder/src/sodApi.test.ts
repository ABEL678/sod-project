// SOD-адаптер EditorApi (задача 5.2): URL-ы, CSRF, конверт ошибок → EditorApiError,
// 409 version_conflict, маппинг URL/навигации СОД.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { EditorApiError } from '@sod/agent-builder-editor';
import {
  createSodEditorApi,
  graphEditUrl,
  runCancelUrl,
  runEventsUrl,
  runResumeUrl,
  runTraceUrl,
  runsListUrl,
  versionDetailUrl,
} from './sodApi';
import type { IslandConfig } from './island/config';

const config: IslandConfig = {
  graphId: 12,
  graphName: 'Поддержка',
  graphMode: 'workflow',
  graphVersion: 3,
  csrfToken: 'csrf-secret',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: {
    graph: '/agent-builder/api/graphs/12/',
    versions: '/agent-builder/api/graphs/12/versions/',
    validate: '/agent-builder/api/validate/',
    export: '/agent-builder/api/graphs/12/export/',
    import: '/agent-builder/api/import/',
    runs: '/agent-builder/api/runs/',
  },
  initialGraphElementId: 'agent-builder-initial-graph',
};

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

type FetchCall = [string, RequestInit | undefined];

function stubFetch(handler: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: FetchCall[] = [];
  const fn = vi.fn(async (input: string, init?: RequestInit) => {
    calls.push([String(input), init]);
    return handler(String(input), init ?? {});
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const graph = {
  schema_version: 1,
  id: '12',
  name: 'Поддержка',
  mode: 'workflow',
  nodes: [],
  edges: [],
  settings: {},
} as unknown as Parameters<ReturnType<typeof createSodEditorApi>['saveGraphVersion']>[0];

describe('sodApi: URL-хелперы СОД', () => {
  it('версия, запуски, редактор графа', () => {
    expect(versionDetailUrl(config.api.versions, 4)).toBe('/agent-builder/api/graphs/12/versions/4/');
    expect(versionDetailUrl('/v/', 2)).toBe('/v/2/');
    expect(runEventsUrl('/agent-builder/api/runs/', 42, 5)).toBe('/agent-builder/api/runs/42/events/?after_seq=5');
    expect(runEventsUrl('/r', 42, -3)).toBe('/r/42/events/?after_seq=0');
    expect(runCancelUrl('/r/', 42)).toBe('/r/42/cancel/');
    expect(runResumeUrl('/r/', 42)).toBe('/r/42/resume/');
    expect(runTraceUrl('/r/', 42)).toBe('/r/42/trace/');
    expect(runsListUrl('/r/', 12)).toBe('/r/?graph=12');
    expect(runsListUrl('/r/')).toBe('/r/');
    expect(graphEditUrl('/agent-builder/api/graphs/12/', 42)).toBe('/agent-builder/graphs/42/edit/');
    expect(graphEditUrl('/prefix/api/graphs/12', 7)).toBe('/prefix/graphs/7/edit/');
  });
});

describe('sodApi: транспорт адаптера', () => {
  it('saveGraphVersion: POST с CSRF и телом {graph_json, base_version}; credentials same-origin', async () => {
    const { calls } = stubFetch(() =>
      jsonResponse({ graph: { id: 12 }, version: { version: 4 } }, 201),
    );
    const api = createSodEditorApi(config);
    const saved = await api.saveGraphVersion(graph, 3);
    expect(saved.version.version).toBe(4);
    const [url, init] = calls[0];
    expect(url).toBe('/agent-builder/api/graphs/12/versions/');
    expect(init?.method).toBe('POST');
    expect(init?.credentials).toBe('same-origin');
    const headers = init?.headers as Record<string, string>;
    expect(headers['X-CSRFToken']).toBe('csrf-secret');
    expect(headers['Content-Type']).toBe('application/json');
    expect(JSON.parse(String(init?.body))).toEqual({ graph_json: graph, base_version: 3 });
  });

  it('конверт ошибки 409 version_conflict → EditorApiError со статусом, кодом и issues', async () => {
    stubFetch(() =>
      jsonResponse(
        {
          code: 'version_conflict',
          message: 'Граф изменён другим пользователем.',
          issues: [{ severity: 'error', code: 'version_conflict', message: 'Актуальная версия 5.' }],
        },
        409,
      ),
    );
    const api = createSodEditorApi(config);
    const caught = await api.saveGraphVersion(graph, 3).catch((error: unknown) => error);
    expect(caught).toBeInstanceOf(EditorApiError);
    const error = caught as EditorApiError;
    expect(error.status).toBe(409);
    expect(error.code).toBe('version_conflict');
    expect(error.message).toBe('Граф изменён другим пользователем.');
    expect(error.issues).toHaveLength(1);
    expect(error.issues[0].message).toBe('Актуальная версия 5.');
  });

  it('не-JSON ошибка → EditorApiError с кодом http_<status> и понятным сообщением', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: false,
        status: 502,
        json: async () => {
          throw new Error('bad gateway');
        },
      })),
    );
    const api = createSodEditorApi(config);
    const caught = await api.getGraphDetail().catch((error: unknown) => error);
    expect(caught).toBeInstanceOf(EditorApiError);
    expect((caught as EditorApiError).status).toBe(502);
    expect((caught as EditorApiError).code).toBe('http_502');
    expect((caught as EditorApiError).issues).toEqual([]);
  });

  it('GET-запросы без CSRF; validate — POST с CSRF; runs — контрактные URL и after_seq', async () => {
    const { calls } = stubFetch((url, init) => {
      if (url === '/agent-builder/api/validate/') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/agent-builder/api/graphs/12/') {
        return jsonResponse({ graph: { id: 12 }, current_version: 3, versions: [] });
      }
      if (url === '/agent-builder/api/graphs/12/versions/3/') {
        return jsonResponse({ version: { version: 3, graph_json: graph } });
      }
      if (url === '/agent-builder/api/import/') {
        return jsonResponse({ graph: { id: 42 }, version: { version: 1, graph_json: graph }, created: true });
      }
      if (url === '/agent-builder/api/runs/' && init.method === 'POST') {
        return jsonResponse({ run: { id: 42, status: 'queued' } }, 201);
      }
      if (url === '/agent-builder/api/runs/42/events/?after_seq=5') {
        return jsonResponse({ run_id: 42, status: 'running', is_terminal: false, events: [], next_after_seq: 5, has_more: false });
      }
      if (url === '/agent-builder/api/runs/42/cancel/') return jsonResponse({ run: { id: 42, status: 'cancelled' } });
      if (url === '/agent-builder/api/runs/42/resume/') return jsonResponse({ run: { id: 42, status: 'running' } });
      if (url === '/agent-builder/api/runs/42/trace/') return jsonResponse({ run: { id: 42 }, events: [], spans: [], summary: {} });
      if (url === '/agent-builder/api/runs/?graph=12') return jsonResponse({ runs: [], count: 0 });
      return jsonResponse({}, 404);
    });
    const api = createSodEditorApi(config);

    expect((await api.validateGraph(graph)).is_valid).toBe(true);
    expect((await api.getGraphDetail()).current_version).toBe(3);
    expect((await api.getGraphVersion(3)).version.version).toBe(3);
    expect((await api.importGraph({ graph: graph as unknown as Record<string, unknown> })).created).toBe(true);
    expect((await api.createRun({ graph: 12, version: 3, input: {} })).run.id).toBe(42);
    expect((await api.getRunEvents(42, 5)).next_after_seq).toBe(5);
    expect((await api.cancelRun(42)).run.status).toBe('cancelled');
    expect((await api.resumeRun(42, { decision: 'approve' })).run.status).toBe('running');
    expect((await api.getRunTrace(42)).run.id).toBe(42);
    expect((await api.listRuns()).count).toBe(0);

    const csrfOf = (url: string) =>
      ((calls.find((call) => call[0] === url)?.[1]?.headers ?? {}) as Record<string, string>)['X-CSRFToken'];
    expect(csrfOf('/agent-builder/api/validate/')).toBe('csrf-secret');
    expect(csrfOf('/agent-builder/api/import/')).toBe('csrf-secret');
    expect(csrfOf('/agent-builder/api/runs/')).toBe('csrf-secret');
    expect(csrfOf('/agent-builder/api/runs/42/cancel/')).toBe('csrf-secret');
    expect(csrfOf('/agent-builder/api/runs/42/resume/')).toBe('csrf-secret');
    expect(csrfOf('/agent-builder/api/graphs/12/')).toBeUndefined();
    expect(csrfOf('/agent-builder/api/runs/42/events/?after_seq=5')).toBeUndefined();
    expect(csrfOf('/agent-builder/api/runs/42/trace/')).toBeUndefined();
  });

  it('editorUrlForGraph и navigate: маршрут редактора СОД и переход', async () => {
    const assign = vi.fn();
    vi.stubGlobal('window', { location: { assign } });
    stubFetch(() => jsonResponse({ graph: { id: 42 }, version: { version: 1, graph_json: graph }, created: true }));
    const api = createSodEditorApi(config);
    expect(api.editorUrlForGraph(42)).toBe('/agent-builder/graphs/42/edit/');
    const imported = await api.importGraph({ graph: graph as unknown as Record<string, unknown> });
    api.navigate(api.editorUrlForGraph(imported.graph.id as number));
    expect(assign).toHaveBeenCalledWith('/agent-builder/graphs/42/edit/');
  });
});
