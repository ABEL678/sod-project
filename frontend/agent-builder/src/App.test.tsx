// @vitest-environment jsdom
// Хост-обёртка СОД (волна 2.4A): читает data-* контейнера #agent-builder-root,
// создаёт SOD-адаптер EditorApi и рендерит AgentBuilderEditor из пакета
// @sod/agent-builder-editor. Здесь же — что ошибки API доходят до обработчика
// onApiError хоста и показываются баннером хоста.
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { App } from './App';
import type { ApiErrorReport } from '@sod/agent-builder-editor';
import { installFlowMocks } from './test/flowTestSetup';

beforeAll(() => installFlowMocks());
afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const GRAPH = {
  schema_version: 1,
  id: '7',
  name: 'Поддержка',
  mode: 'workflow',
  nodes: [
    { id: 'start', type: 'start', data: {}, position: { x: 40, y: 60 } },
    { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'p' }, position: { x: 300, y: 60 } },
  ],
  edges: [],
  settings: { max_steps: 20, max_tokens: 100000, timeout_ms: 60000, retries: 1, max_handoffs: 5, max_cost: null, stop_rule: null },
};

function mountIsland(canWrite: boolean): void {
  document.body.innerHTML = [
    `<div id="agent-builder-root"`,
    ' data-graph-id="7" data-graph-name="Поддержка" data-graph-mode="workflow" data-graph-version="1"',
    ' data-graph-url="/g" data-versions-url="/v" data-validate-url="/val" data-export-url="/e"',
    ' data-import-url="/i" data-runs-url="/r" data-csrf-token="csrf" data-user-id="3"',
    ` data-user-role="gip" data-can-write="${canWrite}" data-initial-graph-el="agent-builder-initial-graph"></div>`,
    `<script id="agent-builder-initial-graph" type="application/json">${JSON.stringify(GRAPH)}</script>`,
  ].join('');
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe('App: контракт data-* и монтирование острова', () => {
  it('читает data-* и graph_json, показывает холст с палитрой и узлом start', () => {
    mountIsland(true);
    render(<App />);
    expect(screen.getByRole('heading', { name: /Редактор графа «Поддержка»/ })).toBeTruthy();
    expect(screen.getByRole('complementary', { name: 'Палитра узлов' })).toBeTruthy();
    expect(screen.getByTestId('agent-node-start')).toBeTruthy();
    expect(screen.getByTestId('agent-canvas').querySelector('.react-flow')).not.toBeNull();
    expect(screen.getByTestId('agent-builder').getAttribute('data-ab-theme')).toBe('light');
  });

  it('viewer получает холст без палитры', () => {
    mountIsland(false);
    render(<App />);
    expect(screen.queryByRole('complementary', { name: 'Палитра узлов' })).toBeNull();
    expect(screen.getByTestId('agent-node-start')).toBeTruthy();
  });

  it('без контейнера #agent-builder-root показывает alert с понятной ошибкой', () => {
    render(<App />);
    expect(screen.getByRole('alert').textContent).toContain('#agent-builder-root');
  });

  it('ошибка API сохранения доходит до onApiError и показывается баннером хоста', async () => {
    mountIsland(true);
    const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
      if (input === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (input === '/v' && init?.method === 'POST') {
        return jsonResponse(
          {
            code: 'server_error',
            message: 'Сервер не смог сохранить граф.',
            issues: [{ severity: 'error', code: 'storage', message: 'Хранилище недоступно.' }],
          },
          500,
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);
    const reports: ApiErrorReport[] = [];
    render(<App onApiError={(report) => reports.push(report)} />);

    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value: 'Новый' } });
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() => expect(reports).toHaveLength(1));
    expect(reports[0]).toMatchObject({
      operation: 'save',
      status: 500,
      code: 'server_error',
      message: 'Сервер не смог сохранить граф.',
    });
    expect(reports[0].issues).toHaveLength(1);
    const banner = await screen.findByTestId('host-api-errors');
    expect(banner.getAttribute('data-operation')).toBe('save');
    expect(banner.textContent).toContain('Сервер не смог сохранить граф.');

    // SOD-адаптер: POST /v с CSRF из data-* и телом контракта; /val — тоже POST с CSRF
    const saveCall = fetchMock.mock.calls.find(
      (call) => call[0] === '/v' && (call[1] as RequestInit | undefined)?.method === 'POST',
    );
    expect(saveCall).toBeTruthy();
    const headers = (saveCall?.[1] as RequestInit).headers as Record<string, string>;
    expect(headers['X-CSRFToken']).toBe('csrf');
    const body = JSON.parse(String((saveCall?.[1] as RequestInit).body));
    expect(body.base_version).toBe(1);
    expect(body.graph_json.nodes[1].data.prompt).toBe('Новый');
  });
});
