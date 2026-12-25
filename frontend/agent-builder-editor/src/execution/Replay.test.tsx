// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { GraphEditor } from '../canvas/GraphEditor';
import { installFlowMocks } from '../canvas/flowTestSetup';
import { createTestApi } from '../testing/fetchEditorApi';
import type { TestConfig as IslandConfig } from '../testing/fetchEditorApi';
import { RUNS_URL, VALIDATE_URL, VERSIONS_URL, createRunBackend, humanApprovalGraph } from './testBackend';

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

function renderEditor() {
  return render(<GraphEditor api={api} config={config} initialGraph={humanApprovalGraph()} canWrite />);
}

async function flush(ms = 0): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function highlightedEdges(container: HTMLElement): Element[] {
  return Array.from(container.querySelectorAll('.react-flow__edge.is-replay-edge'));
}

function edgeElement(container: HTMLElement, id: string): Element {
  const element =
    container.querySelector(`.react-flow__edge[data-id="${id}"]`) ??
    container.querySelector(`.react-flow__edge[data-testid="rf__edge-${id}"]`);
  if (!element) throw new Error(`Ребро ${id} не найдено на холсте`);
  return element;
}

describe('Воспроизведение завершённого запуска (replay)', () => {
  it('список завершённых → трасса по GET → шаги, подсветка узла и связи, данные шага; только GET', async () => {
    const backend = createRunBackend({ phase: 'succeeded' });
    backend.stub();
    const { container } = renderEditor();

    fireEvent.click(screen.getByTestId('replay-runs-toggle'));
    const run11 = await screen.findByTestId('replay-run-11');
    expect(backend.calls.some((call) => call.url === '/api/runs/?graph=7' && call.method === 'GET')).toBe(true);
    expect(screen.getByTestId('replay-run-12')).toBeTruthy();
    expect(screen.queryByTestId('replay-run-13')).toBeNull(); // running — не завершённый
    expect(run11.textContent).toContain('Запуск #11');

    fireEvent.click(run11);
    const panel = await screen.findByTestId('replay-panel');
    expect(panel.textContent).toContain('Воспроизведение запуска #11');
    expect(panel.textContent).toContain('инструменты и LLM не вызываются');
    expect(backend.calls.some((call) => call.url === '/api/runs/11/trace/' && call.method === 'GET')).toBe(true);
    expect(screen.getByTestId('replay-progress').textContent).toBe('Шаг 1 из 17');
    expect(screen.getByTestId('replay-step').dataset.type).toBe('run.started');
    expect(screen.getByTestId('replay-step').dataset.seq).toBe('1');
    expect(document.querySelectorAll('[data-run-state]').length).toBe(0);
    expect((screen.getByTestId('replay-prev') as HTMLButtonElement).disabled).toBe(true);

    const next = () => fireEvent.click(screen.getByTestId('replay-next'));
    const step = () => screen.getByTestId('replay-step');

    next(); // seq 2: node.started start_1
    expect(step().dataset.seq).toBe('2');
    expect(step().dataset.type).toBe('node.started');
    expect(step().dataset.nodeId).toBe('start_1');
    expect(screen.getByTestId('agent-node-start_1').dataset.runState).toBe('replay');
    expect(highlightedEdges(container)).toHaveLength(0);

    next(); // seq 3: node.finished start_1
    next(); // seq 4: node.started draft_reply — переход start_1 → draft_reply
    expect(step().dataset.seq).toBe('4');
    expect(step().dataset.nodeId).toBe('draft_reply');
    expect(screen.getByTestId('agent-node-draft_reply').dataset.runState).toBe('replay');
    expect(screen.getByTestId('agent-node-start_1').dataset.runState).toBeUndefined();
    expect(highlightedEdges(container)).toHaveLength(1);
    expect(edgeElement(container, 'edge_1').classList.contains('is-replay-edge')).toBe(true);

    next(); // seq 5: token.usage — токены/модель из события и спана
    expect(step().dataset.seq).toBe('5');
    expect(step().dataset.type).toBe('token.usage');
    expect(step().textContent).toContain('10 (вход 4, выход 6)');
    expect(step().textContent).toContain('gpt-4o-mini');
    expect(highlightedEdges(container)).toHaveLength(0);

    next(); // seq 6: node.finished draft_reply
    next(); // seq 7: node.started approve_reply — переход draft_reply → approve_reply
    expect(step().dataset.seq).toBe('7');
    expect(screen.getByTestId('agent-node-approve_reply').dataset.runState).toBe('replay');
    expect(highlightedEdges(container)).toHaveLength(1);
    expect(edgeElement(container, 'edge_2').classList.contains('is-replay-edge')).toBe(true);

    for (let guard = 0; guard < 20 && step().dataset.seq !== '11'; guard += 1) next();
    expect(step().dataset.seq).toBe('11');
    expect(step().dataset.nodeId).toBe('send_reply');
    expect(screen.getByTestId('agent-node-send_reply').dataset.runState).toBe('replay');
    expect(highlightedEdges(container)).toHaveLength(1);
    expect(edgeElement(container, 'edge_3').classList.contains('is-replay-edge')).toBe(true);

    next(); // seq 12: tool.called — вход шага из сохранённого payload
    expect(step().dataset.seq).toBe('12');
    expect(step().textContent).toContain('http_request');
    expect(screen.getByTestId('replay-step-input').textContent).toContain(
      'https://example.com/api/support/reply',
    );
    expect(screen.getByTestId('agent-node-send_reply').dataset.runState).toBe('replay');
    expect(highlightedEdges(container)).toHaveLength(0);

    next(); // seq 13: tool.result — выход шага и статус ok
    expect(step().dataset.seq).toBe('13');
    expect(step().dataset.status).toBe('ok');
    expect(step().textContent).toContain('http_request');
    expect(screen.getByTestId('replay-step-output').textContent).toContain('http_status');
    expect(screen.getByTestId('replay-step-output').textContent).toContain('200');

    for (let guard = 0; guard < 20 && step().dataset.seq !== '15'; guard += 1) next();
    expect(step().dataset.seq).toBe('15');
    expect(step().dataset.nodeId).toBe('end_1');
    expect(screen.getByTestId('agent-node-end_1').dataset.runState).toBe('replay');
    expect(edgeElement(container, 'edge_4').classList.contains('is-replay-edge')).toBe(true);

    next(); // seq 16
    next(); // seq 17: run.finished — подсветка снята, шаг последний
    expect(step().dataset.seq).toBe('17');
    expect(step().dataset.type).toBe('run.finished');
    expect(step().textContent).toContain('succeeded');
    expect(document.querySelectorAll('[data-run-state]').length).toBe(0);
    expect(highlightedEdges(container)).toHaveLength(0);
    expect(screen.getByTestId('replay-progress').textContent).toBe('Шаг 17 из 17');
    expect((screen.getByTestId('replay-next') as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByTestId('replay-prev'));
    expect(step().dataset.seq).toBe('16');
    expect(screen.getByTestId('agent-node-end_1').dataset.runState).toBe('replay');

    // Ни одного POST за всё воспроизведение: только GET сохранённых данных.
    expect(backend.calls.filter((call) => call.method !== 'GET')).toEqual([]);
    expect(backend.state.createCalls).toBe(0);
    expect(backend.state.cancelCalls).toBe(0);
    expect(backend.state.resumePayloads).toEqual([]);

    fireEvent.click(screen.getByTestId('replay-close'));
    expect(screen.queryByTestId('replay-panel')).toBeNull();
    expect(document.querySelectorAll('[data-run-state]').length).toBe(0);
    expect(backend.calls.filter((call) => call.method !== 'GET')).toEqual([]);
  });

  it('«Воспроизвести запуск» после завершения живого запуска: только GET trace, без cancel/resume', async () => {
    vi.useFakeTimers();
    const backend = createRunBackend({ phase: 'paused' });
    backend.stub();
    const { container } = renderEditor();

    fireEvent.click(screen.getByTestId('run-start'));
    await flush(0);
    await flush(0);
    await flush(1500);
    expect(screen.getByTestId('run-status').dataset.status).toBe('paused_human');
    fireEvent.click(screen.getByTestId('hitl-submit'));
    await flush(0);
    await flush(0);
    await flush(1500);
    expect(screen.getByTestId('run-status').dataset.status).toBe('succeeded');

    const postCallsBefore = backend.calls.filter((call) => call.method === 'POST').length;
    expect(postCallsBefore).toBe(2); // создание запуска + resume
    const eventsBeforeReplay = backend.eventsRequests.length;

    const replayButton = screen.getByTestId('replay-run');
    expect(replayButton.textContent).toContain('Воспроизвести запуск #42');
    fireEvent.click(replayButton);
    await flush(0);

    expect(screen.getByTestId('replay-panel').textContent).toContain('Воспроизведение запуска #42');
    expect(backend.calls.some((call) => call.url === '/api/runs/42/trace/' && call.method === 'GET')).toBe(true);
    expect(screen.getByTestId('replay-progress').textContent).toBe('Шаг 1 из 17');

    fireEvent.click(screen.getByTestId('replay-next'));
    fireEvent.click(screen.getByTestId('replay-next'));
    fireEvent.click(screen.getByTestId('replay-next'));
    expect(screen.getByTestId('replay-step').dataset.seq).toBe('4');
    expect(screen.getByTestId('agent-node-draft_reply').dataset.runState).toBe('replay');
    expect(highlightedEdges(container)).toHaveLength(1);

    // За всё воспроизведение — ни одного нового POST, отмены и resume не было.
    expect(backend.calls.filter((call) => call.method === 'POST')).toHaveLength(postCallsBefore);
    expect(backend.state.cancelCalls).toBe(0);
    expect(backend.state.resumePayloads).toHaveLength(1);
    expect(backend.eventsRequests).toHaveLength(eventsBeforeReplay); // опрос живого запуска больше не идёт
  });
});
