// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphEditor } from './GraphEditor';
import { installFlowMocks } from './flowTestSetup';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
import type { GraphJson } from '../graph/types';
import { createTestApi } from '../testing/fetchEditorApi';
import type { TestConfig as IslandConfig } from '../testing/fetchEditorApi';

beforeAll(() => installFlowMocks());
beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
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
    graph: '/agent-builder/api/graphs/7/',
    versions: '/agent-builder/api/graphs/7/versions/',
    validate: '/agent-builder/api/validate/',
    export: '/agent-builder/api/graphs/7/export/',
    import: '/agent-builder/api/import/',
    runs: '/agent-builder/api/runs/',
  },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

const VERSIONS_URL = config.api.versions;
const IMPORT_URL = config.api.import;
const VALIDATE_URL = config.api.validate;

function makeGraph(): GraphJson {
  return {
    schema_version: 1,
    id: '7',
    name: 'Поддержка',
    mode: 'workflow',
    nodes: [
      { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
      { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'Исходный промпт' }, position: { x: 300, y: 0 } },
      { id: 'end', type: 'end', data: {}, position: { x: 600, y: 0 } },
    ],
    edges: [],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

type Handler = (url: string, init: RequestInit) => Response | Promise<Response>;

function stubFetch(handler: Handler) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fn = vi.fn(async (input: string, init?: RequestInit) => {
    const safeInit = init ?? {};
    calls.push({ url: String(input), init: safeInit });
    return handler(String(input), safeInit);
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

function defaultHandler(overrides: Partial<Record<'versions' | 'import', Handler>> = {}): Handler {
  return (url, init) => {
    if (url === VALIDATE_URL) return jsonResponse({ is_valid: true, issues: [] });
    if (url === VERSIONS_URL) {
      if (overrides.versions) return overrides.versions(url, init);
      return jsonResponse(
        { graph: { id: 7 }, version: { version: 2, created_at: null, created_by: 'gip' } },
        201,
      );
    }
    if (url === IMPORT_URL) {
      if (overrides.import) return overrides.import(url, init);
      return jsonResponse(
        {
          graph: { id: 42, name: 'Новый граф', mode: 'agent', current_version: 1 },
          version: {
            version: 1,
            graph_id: 42,
            graph_json: { schema_version: 1, id: '42', name: 'Новый граф', mode: 'agent', nodes: [], edges: [], settings: { ...DEFAULT_GRAPH_SETTINGS } },
            created_at: null,
            created_by: 'gip',
          },
          created: true,
        },
        201,
      );
    }
    return jsonResponse({}, 404);
  };
}

function renderEditor(options: { canWrite?: boolean } = {}) {
  const onNavigate = vi.fn();
  const canWrite = options.canWrite ?? true;
  render(<GraphEditor api={api} config={config} initialGraph={makeGraph()} canWrite={canWrite} onNavigate={onNavigate} />);
  return { onNavigate };
}

function editPrompt(value = 'Локальная правка') {
  fireEvent.click(screen.getByTestId('agent-node-llm_1'));
  const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
  fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value } });
  return form;
}

function openTemplates() {
  fireEvent.click(screen.getByTestId('template-library-toggle'));
  expect(screen.getByTestId('template-library')).toBeTruthy();
}

function requestsTo(calls: { url: string; init: RequestInit }[], url: string) {
  return calls.filter((call) => call.url === url);
}

function bodyOf(call: { init: RequestInit }): Record<string, unknown> {
  return JSON.parse(String(call.init.body)) as Record<string, unknown>;
}

function headersOf(call: { init: RequestInit }): Record<string, string> {
  return (call.init.headers ?? {}) as Record<string, string>;
}

describe('Библиотека шаблонов: предупреждение о несохранённых изменениях', () => {
  it('при несохранённых изменениях показывает диалог и не вызывает /import', async () => {
    const { calls } = stubFetch(defaultHandler());
    renderEditor();
    editPrompt();
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-rag-agent'));

    const dialog = screen.getByTestId('template-dirty-dialog');
    expect(dialog.getAttribute('role')).toBe('alertdialog');
    expect(dialog.textContent).toContain('Есть несохранённые изменения.');
    expect(dialog.textContent).toContain('RAG-агент');
    expect(within(dialog).getByRole('button', { name: 'Сохранить и применить' })).toBeTruthy();
    expect(within(dialog).getByRole('button', { name: 'Отменить' })).toBeTruthy();
    expect(within(dialog).getByRole('button', { name: 'Продолжить без сохранения' })).toBeTruthy();
    expect(requestsTo(calls, IMPORT_URL)).toHaveLength(0);
    expect(requestsTo(calls, VERSIONS_URL)).toHaveLength(0);
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });

  it('«Отменить»: диалог закрыт, импорт не вызывается, граф и правки на месте', () => {
    const { calls } = stubFetch(defaultHandler());
    const { onNavigate } = renderEditor();
    editPrompt('Моя правка');
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-support-bot'));
    fireEvent.click(within(screen.getByTestId('template-dirty-dialog')).getByRole('button', { name: 'Отменить' }));

    expect(screen.queryByTestId('template-dirty-dialog')).toBeNull();
    expect(screen.getByTestId('template-library')).toBeTruthy();
    expect(requestsTo(calls, IMPORT_URL)).toHaveLength(0);
    expect(requestsTo(calls, VERSIONS_URL)).toHaveLength(0);
    expect(onNavigate).not.toHaveBeenCalled();
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Моя правка');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });

  it('«Продолжить без сохранения»: POST /import создаёт НОВЫЙ граф, открытый граф не меняется', async () => {
    const { calls } = stubFetch(defaultHandler());
    const { onNavigate } = renderEditor();
    editPrompt('Моя правка');
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-rag-agent'));
    fireEvent.click(
      within(screen.getByTestId('template-dirty-dialog')).getByRole('button', {
        name: 'Продолжить без сохранения',
      }),
    );

    await waitFor(() =>
      expect(onNavigate).toHaveBeenCalledWith('/agent-builder/graphs/42/edit/'),
    );
    const importCalls = requestsTo(calls, IMPORT_URL);
    expect(importCalls).toHaveLength(1);
    const importCall = importCalls[0];
    expect(importCall.init.method).toBe('POST');
    expect(headersOf(importCall)['X-CSRFToken']).toBe('csrf-token-secret');
    const body = bodyOf(importCall);
    expect(Object.keys(body).sort()).toEqual(['graph', 'name']);
    expect(body.name).toBe('RAG-агент');
    expect('target_graph_id' in body).toBe(false);
    expect('base_version' in body).toBe(false);
    const document = body.graph as { schema_version: number; name: string; mode: string; nodes: unknown[] };
    expect(document.schema_version).toBe(1);
    expect(document.name).toBe('RAG-агент');
    expect(document.mode).toBe('agent');
    expect(Array.isArray(document.nodes)).toBe(true);
    expect(document.nodes.length).toBeGreaterThan(0);

    // открытый граф не сохранялся и не подменялся шаблоном
    expect(requestsTo(calls, VERSIONS_URL)).toHaveLength(0);
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Моя правка');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    expect(screen.queryByTestId('template-library')).toBeNull();
  });

  it('«Сохранить и применить»: сначала POST versions открытого графа, затем импорт шаблона', async () => {
    const { calls } = stubFetch(defaultHandler());
    const { onNavigate } = renderEditor();
    editPrompt('Сохранённая правка');
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-human-approval'));
    fireEvent.click(
      within(screen.getByTestId('template-dirty-dialog')).getByRole('button', {
        name: 'Сохранить и применить',
      }),
    );

    await waitFor(() =>
      expect(onNavigate).toHaveBeenCalledWith('/agent-builder/graphs/42/edit/'),
    );
    const saveCalls = requestsTo(calls, VERSIONS_URL);
    const importCalls = requestsTo(calls, IMPORT_URL);
    expect(saveCalls).toHaveLength(1);
    expect(importCalls).toHaveLength(1);
    expect(calls.indexOf(saveCalls[0])).toBeLessThan(calls.indexOf(importCalls[0]));
    expect(saveCalls[0].init.method).toBe('POST');
    expect(headersOf(saveCalls[0])['X-CSRFToken']).toBe('csrf-token-secret');
    const saveBody = bodyOf(saveCalls[0]);
    expect(saveBody.base_version).toBe(1);
    const savedGraph = saveBody.graph_json as { nodes: { id: string; data: { prompt?: string } }[] };
    expect(savedGraph.nodes.find((node) => node.id === 'llm_1')?.data.prompt).toBe('Сохранённая правка');
    const importBody = bodyOf(importCalls[0]);
    expect(importBody.name).toBe('Подтверждение человеком');
    expect('target_graph_id' in importBody).toBe(false);
  });

  it('ошибка сохранения: импорт не вызывается, ошибка показана, диалог остаётся', async () => {
    const { calls } = stubFetch(
      defaultHandler({
        versions: () =>
          jsonResponse({ code: 'version_conflict', message: 'Версия устарела.', issues: [] }, 409),
      }),
    );
    const { onNavigate } = renderEditor();
    editPrompt('Моя правка');
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-support-bot'));
    fireEvent.click(
      within(screen.getByTestId('template-dirty-dialog')).getByRole('button', {
        name: 'Сохранить и применить',
      }),
    );

    await waitFor(() => expect(screen.getByTestId('template-error')).toBeTruthy());
    expect(screen.getByTestId('template-error').textContent).toContain('Не удалось сохранить текущий граф');
    expect(screen.getByTestId('template-error').textContent).toContain('Версия устарела.');
    expect(requestsTo(calls, IMPORT_URL)).toHaveLength(0);
    expect(onNavigate).not.toHaveBeenCalled();
    expect(screen.getByTestId('template-dirty-dialog')).toBeTruthy();
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Моя правка');
  });

  it('ошибка импорта 422: сообщение с замечаниями, граф не изменён, перехода нет', async () => {
    const { calls } = stubFetch(
      defaultHandler({
        import: () =>
          jsonResponse(
            {
              code: 'invalid_graph',
              message: 'Граф не прошёл валидацию.',
              issues: [
                { severity: 'error', code: 'missing_start', message: 'Граф не содержит узла start.', node_id: null, path: 'nodes' },
              ],
            },
            422,
          ),
      }),
    );
    const { onNavigate } = renderEditor();
    editPrompt('Моя правка');
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-support-bot'));
    fireEvent.click(
      within(screen.getByTestId('template-dirty-dialog')).getByRole('button', {
        name: 'Продолжить без сохранения',
      }),
    );

    await waitFor(() => expect(screen.getByTestId('template-error')).toBeTruthy());
    expect(screen.getByTestId('template-error').textContent).toContain('Не удалось создать граф из шаблона');
    expect(screen.getByTestId('template-error').textContent).toContain('Граф не содержит узла start.');
    expect(requestsTo(calls, IMPORT_URL)).toHaveLength(1);
    expect(onNavigate).not.toHaveBeenCalled();
    expect(screen.getByTestId('template-library')).toBeTruthy();
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Моя правка');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });
});

describe('Библиотека шаблонов: применение без несохранённых изменений и права', () => {
  it('без правок диалог не показывается — сразу импорт шаблона «Чат-бот поддержки»', async () => {
    const { calls } = stubFetch(defaultHandler());
    const { onNavigate } = renderEditor();
    openTemplates();
    fireEvent.click(screen.getByTestId('template-apply-support-bot'));

    await waitFor(() =>
      expect(onNavigate).toHaveBeenCalledWith('/agent-builder/graphs/42/edit/'),
    );
    expect(screen.queryByTestId('template-dirty-dialog')).toBeNull();
    const importCalls = requestsTo(calls, IMPORT_URL);
    expect(importCalls).toHaveLength(1);
    const body = bodyOf(importCalls[0]);
    expect(body.name).toBe('Чат-бот поддержки');
    expect((body.graph as { mode: string }).mode).toBe('agent');
    expect(requestsTo(calls, VERSIONS_URL)).toHaveLength(0);
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
  });

  it('viewer не видит кнопку «Шаблоны»', () => {
    stubFetch(defaultHandler());
    renderEditor({ canWrite: false });
    expect(screen.queryByTestId('template-library-toggle')).toBeNull();
  });

  it('панель закрывается повторным нажатием «Шаблоны»', () => {
    stubFetch(defaultHandler());
    renderEditor();
    const toggle = screen.getByTestId('template-library-toggle');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(toggle);
    expect(screen.getByTestId('template-library')).toBeTruthy();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    fireEvent.click(toggle);
    expect(screen.queryByTestId('template-library')).toBeNull();
  });

  it('кнопки работают с клавиатуры (Enter на «Применить шаблон»)', async () => {
    const user = userEvent.setup();
    const { calls } = stubFetch(defaultHandler());
    const { onNavigate } = renderEditor();
    openTemplates();
    const applyButton = screen.getByTestId('template-apply-support-bot');
    applyButton.focus();
    await user.keyboard('{Enter}');
    await waitFor(() =>
      expect(onNavigate).toHaveBeenCalledWith('/agent-builder/graphs/42/edit/'),
    );
    expect(requestsTo(calls, IMPORT_URL)).toHaveLength(1);
  });
});
