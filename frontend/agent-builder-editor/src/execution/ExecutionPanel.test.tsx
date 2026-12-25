// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { GraphEditor } from '../canvas/GraphEditor';
import { installFlowMocks } from '../canvas/flowTestSetup';
import type { GraphJson } from '../graph/types';
import { createTestApi } from '../testing/fetchEditorApi';
import type { TestConfig as IslandConfig } from '../testing/fetchEditorApi';
import {
  RUNS_URL,
  VALIDATE_URL,
  VERSIONS_URL,
  createRunBackend,
  humanApprovalGraph,
} from './testBackend';

beforeAll(() => installFlowMocks());
beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const config: IslandConfig = {
  graphId: 7,
  graphName: 'Поддержка',
  graphMode: 'workflow',
  graphVersion: 1,
  csrfToken: 'csrf-token-secret',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: {
    graph: '/api/graphs/7/',
    versions: VERSIONS_URL,
    validate: VALIDATE_URL,
    export: '/api/export/',
    import: '/api/import/',
    runs: RUNS_URL,
  },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

function renderEditor(graph: GraphJson = humanApprovalGraph(), canWrite = true) {
  return render(
    <GraphEditor api={api} config={{ ...config, canWrite }} initialGraph={graph} canWrite={canWrite} />,
  );
}

async function flush(ms = 0): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function startAndReachPaused(): Promise<ReturnType<typeof createRunBackend>> {
  const backend = createRunBackend({ phase: 'paused' });
  backend.stub();
  renderEditor();
  fireEvent.click(screen.getByTestId('run-start'));
  await flush(0);
  await flush(0);
  await flush(1500);
  expect(screen.getByTestId('run-status').dataset.status).toBe('paused_human');
  return backend;
}

describe('Панель выполнения: запуск, опрос after_seq, подсветка, HITL', () => {
  it('запуск → опрос по курсору → подсветка узла → форма HITL → approve → succeeded', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    renderEditor();

    fireEvent.change(screen.getByTestId('run-input'), {
      target: { value: '{"query": "привет"}' },
    });
    fireEvent.click(screen.getByTestId('run-start'));
    await flush(0);
    await flush(0);
    await flush(1500);

    expect(backend.state.createCalls).toBe(1);
    const created = backend.calls.find((call) => call.url === RUNS_URL && call.method === 'POST');
    expect(created?.body).toEqual({ graph: 7, version: 1, input: { query: 'привет' } });
    expect(created?.csrf).toBe('csrf-token-secret');
    expect(backend.eventsRequests[0]).toBe('/api/runs/42/events/?after_seq=0');
    expect(backend.eventsRequests.some((url) => url.endsWith('after_seq=5'))).toBe(true);

    const status = screen.getByTestId('run-status');
    expect(status.dataset.status).toBe('paused_human');
    expect(status.textContent).toContain('Ждёт решения человека');
    expect(status.dataset.terminal).toBe('false');

    const hitl = screen.getByTestId('hitl-form');
    expect(within(hitl).getByTestId('hitl-message').textContent).toContain(
      'Проверьте черновик ответа клиенту',
    );
    expect(within(hitl).getByTestId('hitl-data').textContent).toContain('Ваша заявка принята');

    const activeNode = screen.getByTestId('agent-node-approve_reply');
    expect(activeNode.dataset.runState).toBe('running');
    expect(activeNode.className).toContain('is-run-active');
    expect(screen.getByTestId('agent-node-draft_reply').dataset.runState).toBeUndefined();

    expect(screen.getByTestId('trace-event-5').textContent).toContain('токены: 10');
    expect(screen.getByTestId('trace-event-8').dataset.type).toBe('human.requested');
    expect(screen.getByTestId('run-tokens').textContent).toContain('всего 10');

    fireEvent.change(within(hitl).getByTestId('hitl-comment'), {
      target: { value: 'Согласовано' },
    });
    fireEvent.click(within(hitl).getByTestId('hitl-submit'));
    await flush(0);
    await flush(0);
    await flush(1500);

    expect(backend.state.resumePayloads).toEqual([
      { decision: 'approve', comment: 'Согласовано' },
    ]);
    const resumeCall = backend.calls.find((call) => call.url === '/api/runs/42/resume/');
    expect(resumeCall?.method).toBe('POST');
    expect(resumeCall?.csrf).toBe('csrf-token-secret');
    expect(backend.eventsRequests.some((url) => url.endsWith('after_seq=8'))).toBe(true);

    const finalStatus = screen.getByTestId('run-status');
    expect(finalStatus.dataset.status).toBe('succeeded');
    expect(finalStatus.dataset.terminal).toBe('true');
    expect(finalStatus.textContent).toContain('Успешно завершён');
    expect(screen.queryByTestId('hitl-form')).toBeNull();
    expect(screen.queryByTestId('run-stop')).toBeNull();
    expect(document.querySelectorAll('[data-run-state]').length).toBe(0);
    expect(screen.getByTestId('trace-event-17').dataset.type).toBe('run.finished');
    expect(screen.getByTestId('trace-event-13').textContent).toContain('http_request');

    const requestsAfterTerminal = backend.eventsRequests.length;
    await flush(6000);
    expect(backend.eventsRequests.length).toBe(requestsAfterTerminal);
  });

  it('кнопка «Запустить» недоступна при ошибках валидации', () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    const graph = humanApprovalGraph();
    const invalid = {
      ...graph,
      nodes: graph.nodes.map((node) => (node.id === 'draft_reply' ? { ...node, data: {} } : node)),
    } as GraphJson;
    renderEditor(invalid);

    const start = screen.getByTestId('run-start') as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    expect(start.title).toContain('ошибки валидации');
    fireEvent.click(start);
    expect(backend.state.createCalls).toBe(0);
    expect(backend.calls.some((call) => call.url === RUNS_URL)).toBe(false);
  });

  it('viewer без прав: кнопка запуска недоступна с пояснением', () => {
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    renderEditor(humanApprovalGraph(), false);
    const start = screen.getByTestId('run-start') as HTMLButtonElement;
    expect(start.disabled).toBe(true);
    expect(start.title).toContain('Недостаточно прав');
  });

  it('dirty: выбор «Запустить сохранённую версию» запускает сохранённую версию без сохранения', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    renderEditor();
    fireEvent.click(screen.getByTestId('agent-node-draft_reply'));
    const form = screen.getByRole('form', { name: 'Свойства узла draft_reply' });
    fireEvent.change(within(form).getByLabelText('Промпт'), {
      target: { value: 'Новый промпт' },
    });
    expect(screen.getByTestId('dirty-status').textContent).toContain('несохранённые');

    fireEvent.click(screen.getByTestId('run-start'));
    expect(screen.getByTestId('run-dirty-dialog')).toBeTruthy();
    expect(backend.state.createCalls).toBe(0);

    fireEvent.click(screen.getByTestId('run-start-saved'));
    await flush(0);
    await flush(0);
    await flush(1500);

    expect(backend.state.createCalls).toBe(1);
    const created = backend.calls.find((call) => call.url === RUNS_URL && call.method === 'POST');
    expect(created?.body).toEqual({ graph: 7, version: 1, input: {} });
    expect(backend.calls.some((call) => call.url === VERSIONS_URL)).toBe(false);
    expect(screen.getByTestId('run-status').dataset.status).toBe('paused_human');
  });

  it('dirty: «Сохранить и запустить» сохраняет версию и запускает её', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    renderEditor();
    fireEvent.click(screen.getByTestId('agent-node-draft_reply'));
    const form = screen.getByRole('form', { name: 'Свойства узла draft_reply' });
    fireEvent.change(within(form).getByLabelText('Промпт'), {
      target: { value: 'Новый промпт' },
    });

    fireEvent.click(screen.getByTestId('run-start'));
    fireEvent.click(screen.getByTestId('run-save-and-start'));
    await flush(0);
    await flush(0);
    await flush(1500);

    const saved = backend.calls.find((call) => call.url === VERSIONS_URL && call.method === 'POST');
    expect(saved?.body).toMatchObject({ base_version: 1 });
    expect(saved?.csrf).toBe('csrf-token-secret');
    const created = backend.calls.find((call) => call.url === RUNS_URL && call.method === 'POST');
    expect(created?.body).toEqual({ graph: 7, version: 2, input: {} });
    expect(backend.calls.indexOf(saved!)).toBeLessThan(backend.calls.indexOf(created!));
    expect(screen.getByTestId('run-status').dataset.status).toBe('paused_human');
  });

  it('некорректный вход: не-JSON и не-объект не создают запуск', () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    renderEditor();
    const input = screen.getByTestId('run-input');

    fireEvent.change(input, { target: { value: '{не json' } });
    fireEvent.click(screen.getByTestId('run-start'));
    expect(screen.getByTestId('run-input-error').textContent).toContain('корректным JSON');

    fireEvent.change(input, { target: { value: '[1, 2]' } });
    fireEvent.click(screen.getByTestId('run-start'));
    expect(screen.getByTestId('run-input-error').textContent).toContain('JSON-объектом');

    expect(backend.state.createCalls).toBe(0);
    expect(backend.eventsRequests).toHaveLength(0);
  });

  it('«Остановить» шлёт cancel и останавливает опрос', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'hold' });
    backend.stub();
    renderEditor();
    fireEvent.click(screen.getByTestId('run-start'));
    await flush(0);
    await flush(0);

    expect(screen.getByTestId('run-status').dataset.status).toBe('running');
    expect(screen.getByTestId('agent-node-draft_reply').dataset.runState).toBe('running');
    const requestsBefore = backend.eventsRequests.length;

    fireEvent.click(screen.getByTestId('run-stop'));
    await flush(0);

    expect(backend.state.cancelCalls).toBe(1);
    const cancel = backend.calls.find((call) => call.url === '/api/runs/42/cancel/');
    expect(cancel?.method).toBe('POST');
    expect(cancel?.csrf).toBe('csrf-token-secret');
    expect(screen.getByTestId('run-status').dataset.status).toBe('cancelled');
    expect(screen.getByTestId('run-status').dataset.terminal).toBe('true');
    expect(screen.queryByTestId('run-stop')).toBeNull();
    expect(document.querySelectorAll('[data-run-state]').length).toBe(0);

    await flush(10000);
    expect(backend.eventsRequests.length).toBe(requestsBefore);
  });

  it('терминальный статус в ответе событий останавливает опрос', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'instant' });
    backend.stub();
    renderEditor();
    fireEvent.click(screen.getByTestId('run-start'));
    await flush(0);
    await flush(0);
    await flush(1500);

    expect(screen.getByTestId('run-status').dataset.status).toBe('succeeded');
    expect(screen.getByTestId('run-status').dataset.terminal).toBe('true');
    expect(screen.getByTestId('agent-node-end_1').dataset.runState).toBeUndefined();
    const requests = backend.eventsRequests.length;
    await flush(10000);
    expect(backend.eventsRequests.length).toBe(requests);
  });

  it('сетевая ошибка опроса: сообщение и кнопка повтора вместо бесконечной загрузки', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused', failEventsTimes: 1 });
    backend.stub();
    renderEditor();
    fireEvent.click(screen.getByTestId('run-start'));
    await flush(0);
    await flush(0);

    expect(screen.getByTestId('run-poll-error').textContent).toContain(
      'Не удалось получить события запуска',
    );
    const failedRequests = backend.eventsRequests.length;
    expect(failedRequests).toBe(1);
    await flush(5000);
    expect(backend.eventsRequests.length).toBe(failedRequests);

    fireEvent.click(screen.getByTestId('run-poll-retry'));
    await flush(0);
    await flush(0);
    await flush(1500);
    expect(screen.queryByTestId('run-poll-error')).toBeNull();
    expect(screen.getByTestId('run-status').dataset.status).toBe('paused_human');
    expect(screen.getByTestId('hitl-form')).toBeTruthy();
  });

  it('HITL «Отредактировать»: невалидный JSON не отправляется, валидный уходит в resume как data', async () => {
    vi.useFakeTimers();
    const backend = await startAndReachPaused();
    const hitl = screen.getByTestId('hitl-form');
    fireEvent.click(within(hitl).getByRole('radio', { name: /Отредактировать/ }));
    const dataInput = within(hitl).getByTestId('hitl-data-input');
    expect((dataInput as HTMLTextAreaElement).value).toContain('Ваша заявка принята');

    fireEvent.change(dataInput, { target: { value: '{битый' } });
    fireEvent.click(within(hitl).getByTestId('hitl-submit'));
    await flush(0);
    expect(within(hitl).getByTestId('hitl-data-error').textContent).toContain('корректным JSON');
    expect(backend.state.resumePayloads).toEqual([]);

    fireEvent.change(dataInput, { target: { value: '{"draft": "Исправленный текст"}' } });
    fireEvent.click(within(hitl).getByTestId('hitl-submit'));
    await flush(0);
    await flush(0);

    expect(backend.state.resumePayloads).toEqual([
      { decision: 'edit', data: { draft: 'Исправленный текст' } },
    ]);
    expect(screen.getByTestId('run-status').dataset.status).toBe('succeeded');
    expect(screen.queryByTestId('hitl-form')).toBeNull();
  });

  it('HITL «Отклонить»: reject уходит в resume, запуск терминально failed и опрос остановлен', async () => {
    vi.useFakeTimers();
    const backend = await startAndReachPaused();
    const hitl = screen.getByTestId('hitl-form');
    fireEvent.click(within(hitl).getByRole('radio', { name: /Отклонить/ }));
    fireEvent.change(within(hitl).getByTestId('hitl-comment'), {
      target: { value: 'Не согласовано' },
    });
    fireEvent.click(within(hitl).getByTestId('hitl-submit'));
    await flush(0);
    await flush(0);

    expect(backend.state.resumePayloads).toEqual([
      { decision: 'reject', comment: 'Не согласовано' },
    ]);
    const status = screen.getByTestId('run-status');
    expect(status.dataset.status).toBe('failed');
    expect(status.dataset.terminal).toBe('true');
    expect(screen.queryByTestId('hitl-form')).toBeNull();
    const requests = backend.eventsRequests.length;
    await flush(8000);
    expect(backend.eventsRequests.length).toBe(requests);
    expect(screen.getByTestId('run-status').dataset.status).toBe('failed');
  });
});
