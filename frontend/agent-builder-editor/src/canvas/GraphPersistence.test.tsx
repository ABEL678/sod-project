// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphEditor } from './GraphEditor';
import { installFlowMocks } from './flowTestSetup';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
import { draftStorageKey, writeDraft } from '../graph/draft';
import type { EditorGraphJson, GraphJson } from '../graph/types';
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
  api: { graph: '/g', versions: '/v', validate: '/val', export: '/e', import: '/i', runs: '/r' },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

function makeNodes(prompt = 'p'): EditorGraphJson['nodes'] {
  return [
    { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
    { id: 'llm_1', type: 'llm', data: { model: 'm', prompt }, position: { x: 300, y: 0 } },
    { id: 'end', type: 'end', data: {}, position: { x: 600, y: 0 } },
  ];
}

function makeGraph(prompt = 'p'): GraphJson {
  return {
    schema_version: 1, id: '7', name: 'Поддержка', mode: 'workflow',
    nodes: makeNodes(prompt), edges: [], settings: { ...DEFAULT_GRAPH_SETTINGS },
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

function renderEditor() {
  return render(<GraphEditor api={api} config={config} initialGraph={makeGraph()} canWrite />);
}

async function editPrompt(value: string) {
  fireEvent.click(screen.getByTestId('agent-node-llm_1'));
  const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
  fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value } });
}

describe('Сохранение версии', () => {
  it('успешное сохранение: POST versions с base_version, dirty сбрасывается, показаны версия и время', async () => {
    const { calls } = stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/v' && init.method === 'POST') {
        return jsonResponse({
          graph: { id: 7 },
          version: { version: 2, created_at: '2026-12-25T10:00:00+00:00', created_by: 'gip' },
        }, 201);
      }
      return jsonResponse({}, 404);
    });
    renderEditor();
    await editPrompt('Новый промпт');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');

    // черновик пишется сразу и не содержит CSRF/токенов
    const draftRaw = localStorage.getItem(draftStorageKey(7, 1));
    expect(draftRaw).not.toBeNull();
    expect(draftRaw).toContain('Новый промпт');
    expect(draftRaw).not.toContain(config.csrfToken);
    expect(draftRaw).not.toContain('csrf');

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() => expect(screen.getByTestId('save-result').textContent).toContain('версия 2'));
    expect(screen.getByTestId('save-result').textContent).toContain('2026');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(screen.getByTestId('agent-builder').textContent).toContain('версия 2');
    expect(screen.queryByTestId('version-conflict')).toBeNull();

    const saveCalls = calls.filter((call) => call.url === '/v' && call.init.method === 'POST');
    expect(saveCalls).toHaveLength(1);
    const headers = saveCalls[0].init.headers as Record<string, string>;
    expect(headers['X-CSRFToken']).toBe('csrf-token-secret');
    const body = JSON.parse(String(saveCalls[0].init.body));
    expect(body.base_version).toBe(1);
    expect(body.graph_json.nodes[1].data.prompt).toBe('Новый промпт');

    // после сохранения черновик удалён; токенов/CSRF в localStorage нет
    expect(localStorage.getItem(draftStorageKey(7, 1))).toBeNull();
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i) as string;
      expect(localStorage.getItem(key)).not.toContain(config.csrfToken);
    }
  });

  it('сетевая ошибка сохранения показывается, dirty остаётся', async () => {
    stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/v' && init.method === 'POST') throw new TypeError('Failed to fetch');
      return jsonResponse({}, 404);
    });
    renderEditor();
    await editPrompt('Будет ошибка');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() =>
      expect(screen.getByTestId('save-error').textContent).toContain('Не удалось сохранить граф'),
    );
    expect(screen.getByTestId('save-error').textContent).toContain('Failed to fetch');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    expect(screen.queryByTestId('version-conflict')).toBeNull();
  });

  it('422 invalid_graph: сообщение и список серверных замечаний, поле размечено, dirty остаётся', async () => {
    const serverIssues = [{
      severity: 'error', code: 'invalid_field',
      message: 'Сервер отклонил промпт', node_id: 'llm_1', path: 'data.prompt',
    }];
    stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: false, issues: serverIssues });
      if (url === '/v' && init.method === 'POST') {
        return jsonResponse({
          code: 'invalid_graph', message: 'Граф не прошёл валидацию: Сервер отклонил промпт.', issues: serverIssues,
        }, 422);
      }
      return jsonResponse({}, 404);
    });
    renderEditor();
    await editPrompt('Плохой промпт');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() =>
      expect(screen.getByTestId('save-error').textContent).toContain('Граф не прошёл валидацию'),
    );
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect(within(form).getByTestId('field-error-llm_1-prompt').textContent).toContain('Сервер отклонил промпт');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });
});

describe('Конфликт версий 409', () => {
  it('показывает выбор; «Загрузить актуальную версию» заменяет состояние актуальной версией', async () => {
    let saveAttempts = 0;
    const { calls } = stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/v' && init.method === 'POST') {
        saveAttempts += 1;
        return jsonResponse({
          code: 'version_conflict',
          message: 'Конфликт версий: base_version=1, текущая версия графа — 5.',
          issues: [],
        }, 409);
      }
      if (url === '/g') return jsonResponse({ graph: { id: 7 }, current_version: 5, versions: [] });
      if (url === '/v/5/') {
        return jsonResponse({
          version: {
            version: 5, created_at: '2026-12-26T12:00:00+00:00', created_by: 'gip',
            graph_json: makeGraph('Промпт с сервера'),
          },
        });
      }
      return jsonResponse({}, 404);
    });
    renderEditor();
    await editPrompt('Локальная правка');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    const conflict = await screen.findByTestId('version-conflict');
    expect(conflict.getAttribute('role')).toBe('alertdialog');
    expect(within(conflict).getByRole('button', { name: 'Загрузить актуальную версию' })).toBeTruthy();
    expect(within(conflict).getByRole('button', { name: 'Сохранить как новую' })).toBeTruthy();
    expect(conflict.textContent).toContain('Конфликт версий');
    expect(saveAttempts).toBe(1);

    await user.click(within(conflict).getByRole('button', { name: 'Загрузить актуальную версию' }));

    await waitFor(() =>
      expect(screen.getByTestId('save-result').textContent).toContain('актуальная версия 5'),
    );
    expect(screen.queryByTestId('version-conflict')).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(screen.getByTestId('agent-builder').textContent).toContain('версия 5');
    expect(calls.some((call) => call.url === '/g')).toBe(true);
    expect(calls.some((call) => call.url === '/v/5/')).toBe(true);
    // состояние заменено графом версии 5
    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Промпт с сервера');
    // черновик старой версии отброшен
    expect(localStorage.getItem(draftStorageKey(7, 1))).toBeNull();
  });

  it('ветка «Сохранить как новую»: берёт актуальный base_version и сохраняет локальные правки', async () => {
    const { calls } = stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/g') return jsonResponse({ graph: { id: 7 }, current_version: 5, versions: [] });
      if (url === '/v' && init.method === 'POST') {
        const body = JSON.parse(String(init.body));
        if (body.base_version === 1) {
          return jsonResponse({
            code: 'version_conflict',
            message: 'Конфликт версий: base_version=1, текущая версия графа — 5.',
            issues: [],
          }, 409);
        }
        return jsonResponse({
          graph: { id: 7 },
          version: { version: 6, created_at: '2026-12-26T13:00:00+00:00', created_by: 'gip' },
        }, 201);
      }
      return jsonResponse({}, 404);
    });
    renderEditor();
    await editPrompt('Локальная правка');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    const conflict = await screen.findByTestId('version-conflict');

    await user.click(within(conflict).getByRole('button', { name: 'Сохранить как новую' }));

    await waitFor(() =>
      expect(screen.getByTestId('save-result').textContent).toContain('Конфликт обработан'),
    );
    expect(screen.getByTestId('save-result').textContent).toContain('версия 6');
    expect(screen.queryByTestId('version-conflict')).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(screen.getByTestId('agent-builder').textContent).toContain('версия 6');

    const saveCalls = calls.filter((call) => call.url === '/v' && call.init.method === 'POST');
    expect(saveCalls).toHaveLength(2);
    const secondBody = JSON.parse(String(saveCalls[1].init.body));
    expect(secondBody.base_version).toBe(5);
    expect(secondBody.graph_json.nodes[1].data.prompt).toBe('Локальная правка');
    expect(calls.some((call) => call.url === '/g')).toBe(true);
  });
});

describe('Черновик в localStorage', () => {
  function storeDraft(prompt = 'Из черновика') {
    const draftGraph = { ...makeGraph(prompt), nodes: makeNodes(prompt) } as EditorGraphJson;
    writeDraft(7, 1, draftGraph);
  }

  it('при загрузке предлагает восстановить; восстановление даёт dirty=true и данные черновика', async () => {
    storeDraft();
    renderEditor();
    const offer = screen.getByTestId('draft-offer');
    expect(offer.textContent).toContain('Найден несохранённый черновик');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');

    const user = userEvent.setup();
    await user.click(within(offer).getByRole('button', { name: 'Восстановить черновик' }));

    expect(screen.queryByTestId('draft-offer')).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Из черновика');
    expect(localStorage.getItem(draftStorageKey(7, 1))).not.toBeNull();
  });

  it('«Отбросить» удаляет черновик и оставляет сохранённый граф', async () => {
    storeDraft();
    renderEditor();
    const offer = screen.getByTestId('draft-offer');
    const user = userEvent.setup();
    await user.click(within(offer).getByRole('button', { name: 'Отбросить' }));

    expect(screen.queryByTestId('draft-offer')).toBeNull();
    expect(localStorage.getItem(draftStorageKey(7, 1))).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('p');
  });

  it('черновик, совпадающий с сохранённым графом, не предлагается и удаляется', () => {
    writeDraft(7, 1, makeGraph('p') as EditorGraphJson);
    renderEditor();
    expect(screen.queryByTestId('draft-offer')).toBeNull();
    expect(localStorage.getItem(draftStorageKey(7, 1))).toBeNull();
  });
});
