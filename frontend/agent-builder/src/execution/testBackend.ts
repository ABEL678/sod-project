/**
 * Фейковый бэкенд запусков для компонентных тестов (волна 7, шаги 7.11, 7.13):
 * мокирует `fetch` по URL и ведёт состояние запуска #42 (создание → опрос
 * событий по after_seq → paused_human → resume → succeeded / cancel / ошибки).
 * Никакой сети: ответы — из фиксированных событий формы `agent_builder`.
 */

import { vi } from 'vitest';
import { GRAPH_TEMPLATES } from '../templates/library';
import type { GraphJson } from '../graph/types';
import type { RunEvent, RunSummary, TraceResponse } from './types';

export const RUNS_URL = '/api/runs/';
export const VALIDATE_URL = '/api/validate/';
export const VERSIONS_URL = '/api/versions/';

export function humanApprovalGraph(): GraphJson {
  const template = GRAPH_TEMPLATES.find((item) => item.id === 'human-approval');
  if (!template) throw new Error('Шаблон human-approval не найден');
  return template.graph as unknown as GraphJson;
}

export const RUN_EVENTS_BEFORE: RunEvent[] = [
  { seq: 1, type: 'run.started', payload: { mode: 'workflow', graph_id: '7' } },
  { seq: 2, type: 'node.started', payload: { node_id: 'start_1', node_type: 'start' } },
  { seq: 3, type: 'node.finished', payload: { node_id: 'start_1', node_type: 'start', status: 'ok', duration_ms: 2 } },
  { seq: 4, type: 'node.started', payload: { node_id: 'draft_reply', node_type: 'llm' } },
  {
    seq: 5,
    type: 'token.usage',
    payload: {
      node_id: 'draft_reply',
      model: 'gpt-4o-mini',
      prompt_tokens: 4,
      completion_tokens: 6,
      total_tokens: 10,
      cost_estimate: null,
      duration_ms: 120,
    },
  },
  { seq: 6, type: 'node.finished', payload: { node_id: 'draft_reply', node_type: 'llm', status: 'ok', duration_ms: 125 } },
  { seq: 7, type: 'node.started', payload: { node_id: 'approve_reply', node_type: 'human-in-the-loop' } },
  {
    seq: 8,
    type: 'human.requested',
    payload: {
      node_id: 'approve_reply',
      message: 'Проверьте черновик ответа клиенту.',
      options: ['approve', 'reject', 'edit'],
      data: { draft: 'Здравствуйте! Ваша заявка принята.' },
    },
  },
];

export const RUN_EVENTS_AFTER: RunEvent[] = [
  { seq: 9, type: 'human.decision', payload: { node_id: 'approve_reply', decision: 'approve', actor: 'gip', comment: 'Согласовано' } },
  { seq: 10, type: 'node.finished', payload: { node_id: 'approve_reply', node_type: 'human-in-the-loop', status: 'ok', duration_ms: 1000 } },
  { seq: 11, type: 'node.started', payload: { node_id: 'send_reply', node_type: 'tool' } },
  {
    seq: 12,
    type: 'tool.called',
    payload: {
      node_id: 'send_reply',
      tool_name: 'http_request',
      arguments: { url: 'https://example.com/api/support/reply', method: 'POST' },
      attempt: 1,
    },
  },
  {
    seq: 13,
    type: 'tool.result',
    payload: {
      node_id: 'send_reply',
      tool_name: 'http_request',
      ok: true,
      status: 'ok',
      duration_ms: 30,
      attempts: 1,
      error_code: null,
      error_message: '',
      output: { http_status: 200 },
    },
  },
  { seq: 14, type: 'node.finished', payload: { node_id: 'send_reply', node_type: 'tool', status: 'ok', duration_ms: 40 } },
  { seq: 15, type: 'node.started', payload: { node_id: 'end_1', node_type: 'end' } },
  { seq: 16, type: 'node.finished', payload: { node_id: 'end_1', node_type: 'end', status: 'ok', duration_ms: 1 } },
  {
    seq: 17,
    type: 'run.finished',
    payload: {
      status: 'succeeded',
      duration_ms: 1500,
      tokens_in: 4,
      tokens_out: 6,
      total_tokens: 10,
      error_code: '',
      steps: 4,
    },
  },
];

export const ALL_RUN_EVENTS: RunEvent[] = [...RUN_EVENTS_BEFORE, ...RUN_EVENTS_AFTER];

export function traceResponse(runId: number): TraceResponse {
  return {
    run: { id: runId, status: 'succeeded', is_terminal: true, graph_id: 7, graph_version: 1 },
    spans: [
      { id: 1, parent_id: null, node_id: 'start_1', kind: 'node', name: 'start', status: 'ok', duration_ms: 2 },
      { id: 2, parent_id: 1, node_id: 'draft_reply', kind: 'node', name: 'llm', status: 'ok', duration_ms: 125 },
      {
        id: 3,
        parent_id: 2,
        node_id: 'draft_reply',
        kind: 'llm',
        name: 'llm',
        status: 'ok',
        duration_ms: 120,
        model: 'gpt-4o-mini',
        tokens_in: 4,
        tokens_out: 6,
      },
      { id: 4, parent_id: null, node_id: 'approve_reply', kind: 'node', name: 'human-in-the-loop', status: 'ok', duration_ms: 1000 },
      { id: 5, parent_id: null, node_id: 'send_reply', kind: 'node', name: 'tool', status: 'ok', duration_ms: 40 },
      { id: 6, parent_id: 5, node_id: 'send_reply', kind: 'tool', name: 'http_request', status: 'ok', duration_ms: 30 },
      { id: 7, parent_id: null, node_id: 'end_1', kind: 'node', name: 'end', status: 'ok', duration_ms: 1 },
    ],
    events: ALL_RUN_EVENTS,
    summary: { tokens_in: 4, tokens_out: 6, duration_ms: 1500, cost_estimate: null, spans_count: 7, events_count: 17 },
  };
}

export const FINISHED_RUNS: RunSummary[] = [
  { id: 42, status: 'succeeded', graph_id: 7, graph_version: 1, created_at: '2026-01-01T10:00:00+00:00' },
  { id: 11, status: 'succeeded', graph_id: 7, graph_version: 1, created_at: '2026-01-01T09:00:00+00:00' },
  { id: 12, status: 'failed', graph_id: 7, graph_version: 1, created_at: '2026-01-01T08:00:00+00:00' },
  { id: 13, status: 'running', graph_id: 7, graph_version: 1, created_at: '2026-01-01T11:00:00+00:00' },
];

export interface BackendCall {
  url: string;
  method: string;
  body: unknown;
  csrf: string | null;
}

export type BackendPhase = 'paused' | 'hold' | 'instant' | 'succeeded' | 'cancelled' | 'failed';

export interface FakeBackendOptions {
  phase?: BackendPhase;
  failEventsTimes?: number;
}

export interface FakeBackend {
  calls: BackendCall[];
  eventsRequests: string[];
  state: {
    phase: BackendPhase;
    failEvents: number;
    createCalls: number;
    cancelCalls: number;
    resumePayloads: unknown[];
    nextVersion: number;
  };
  fetchFn: ReturnType<typeof vi.fn>;
  handle: (url: string, init?: RequestInit) => Response | Promise<Response>;
  stub: () => void;
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

export function createRunBackend(options: FakeBackendOptions = {}): FakeBackend {
  const state = {
    phase: (options.phase ?? 'paused') as BackendPhase,
    failEvents: options.failEventsTimes ?? 0,
    createCalls: 0,
    cancelCalls: 0,
    resumePayloads: [] as unknown[],
    nextVersion: 2,
  };
  const calls: BackendCall[] = [];
  const eventsRequests: string[] = [];

  function eventsPage(url: string): Response {
    eventsRequests.push(url);
    if (state.failEvents > 0) {
      state.failEvents -= 1;
      return Promise.reject(new Error('сеть недоступна')) as unknown as Response;
    }
    const after = Number(new URL(url, 'http://localhost').searchParams.get('after_seq') ?? '0');
    const page = (list: RunEvent[], status: string, terminal: boolean) => {
      const fresh = list.filter((item) => item.seq > after);
      return jsonResponse({
        run_id: 42,
        status,
        is_terminal: terminal,
        events: fresh,
        next_after_seq: fresh.length > 0 ? fresh[fresh.length - 1].seq : after,
        has_more: false,
      });
    };
    if (state.phase === 'hold') {
      const first = RUN_EVENTS_BEFORE.slice(0, 5);
      return page(first, 'running', false);
    }
    if (state.phase === 'paused') {
      if (after < 5) {
        const first = RUN_EVENTS_BEFORE.slice(0, 5);
        return jsonResponse({
          run_id: 42,
          status: 'running',
          is_terminal: false,
          events: first,
          next_after_seq: 5,
          has_more: true,
        });
      }
      return page(RUN_EVENTS_BEFORE, 'paused_human', false);
    }
    if (state.phase === 'instant' || state.phase === 'succeeded') {
      return page(ALL_RUN_EVENTS, 'succeeded', true);
    }
    if (state.phase === 'cancelled') return page([], 'cancelled', true);
    return page([], 'failed', true);
  }

  function handle(url: string, init: RequestInit = {}): Response | Promise<Response> {
    const method = (init.method ?? 'GET').toUpperCase();
    const headers = (init.headers ?? {}) as Record<string, string>;
    let body: unknown = null;
    if (typeof init.body === 'string') {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    calls.push({
      url,
      method,
      body,
      csrf: headers['X-CSRFToken'] ?? headers['x-csrftoken'] ?? null,
    });

    if (url === VALIDATE_URL) return jsonResponse({ is_valid: true, issues: [] });
    if (url === VERSIONS_URL && method === 'POST') {
      const version = state.nextVersion;
      state.nextVersion += 1;
      return jsonResponse({
        graph: { id: 7, current_version: version },
        version: { version, created_at: '2026-01-01T10:00:00+00:00', created_by: 'gip' },
      });
    }
    if (url === RUNS_URL && method === 'POST') {
      state.createCalls += 1;
      return jsonResponse({ run: { id: 42, status: 'queued', graph_id: 7, graph_version: 1, input: {} } }, 201);
    }
    if (url.startsWith(`${RUNS_URL}42/events/`)) return eventsPage(url);
    if (url === `${RUNS_URL}42/cancel/` && method === 'POST') {
      state.cancelCalls += 1;
      if (state.phase === 'succeeded' || state.phase === 'failed' || state.phase === 'cancelled') {
        return jsonResponse({ code: 'run_terminal', message: 'Нельзя отменить запуск в терминальном статусе.', issues: [] }, 409);
      }
      state.phase = 'cancelled';
      return jsonResponse({ run: { id: 42, status: 'cancelled', cancel_requested: true } });
    }
    if (url === `${RUNS_URL}42/resume/` && method === 'POST') {
      state.resumePayloads.push(body);
      const decision = (body as { decision?: string } | null)?.decision;
      if (decision === 'reject') {
        state.phase = 'failed';
        return jsonResponse({ run: { id: 42, status: 'failed', error_code: 'human_rejected' } });
      }
      state.phase = 'succeeded';
      return jsonResponse({ run: { id: 42, status: 'running' } });
    }
    if (url === `${RUNS_URL}?graph=7` && method === 'GET') {
      return jsonResponse({ runs: FINISHED_RUNS, count: FINISHED_RUNS.length });
    }
    if (url === `${RUNS_URL}42/trace/`) return jsonResponse(traceResponse(42));
    if (url === `${RUNS_URL}11/trace/`) return jsonResponse(traceResponse(11));
    if (url.startsWith(`${RUNS_URL}42/`)) {
      return jsonResponse({ run: { id: 42, status: state.phase === 'paused' ? 'paused_human' : state.phase } });
    }
    throw new Error(`Фейковый бэкенд: неожиданный запрос ${method} ${url}`);
  }

  const fetchFn = vi.fn(async (input: unknown, init?: RequestInit) => handle(String(input), init));

  return {
    calls,
    eventsRequests,
    state,
    fetchFn,
    handle,
    stub: () => vi.stubGlobal('fetch', fetchFn),
  };
}
