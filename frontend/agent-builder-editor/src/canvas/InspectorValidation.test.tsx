// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { GraphEditor } from './GraphEditor';
import { installFlowMocks } from './flowTestSetup';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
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
  csrfToken: 'csrf-token',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: { graph: '/g', versions: '/v', validate: '/val', export: '/e', import: '/i', runs: '/r' },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

const nodes: EditorGraphJson['nodes'] = [
  { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
  { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'p' }, position: { x: 300, y: 0 } },
  { id: 'end', type: 'end', data: {}, position: { x: 600, y: 0 } },
];

function makeGraph(): GraphJson {
  return {
    schema_version: 1, id: '7', name: 'Поддержка', mode: 'workflow',
    nodes, edges: [], settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

function renderEditor() {
  return render(<GraphEditor api={api} config={config} initialGraph={makeGraph()} canWrite />);
}

async function selectLlm() {
  fireEvent.click(screen.getByTestId('agent-node-llm_1'));
  return screen.getByRole('form', { name: 'Свойства узла llm_1' });
}

describe('Инспектор в редакторе: локальная валидация', () => {
  it('выбор узла открывает инспектор с полями llm; изменение prompt меняет граф и dirty', async () => {
    renderEditor();
    expect(screen.queryByRole('form', { name: 'Свойства узла llm_1' })).toBeNull();
    const form = await selectLlm();
    const prompt = within(form).getByLabelText('Промпт') as HTMLTextAreaElement;
    expect(prompt.value).toBe('p');

    fireEvent.change(prompt, { target: { value: 'Новый промпт' } });
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Новый промпт');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    expect(within(form).getByLabelText('Модель')).toBeTruthy();
    // локальных ошибок нет
    expect(screen.queryByTestId('field-error-llm_1-prompt')).toBeNull();
  });

  it('очистка model у llm сразу показывает ошибку поля, помечает узел и блокирует сохранение', async () => {
    renderEditor();
    const form = await selectLlm();
    fireEvent.change(within(form).getByLabelText('Модель'), { target: { value: '' } });
    expect(within(form).getByTestId('field-error-llm_1-model').textContent).toContain('data.model');
    expect(within(form).getByLabelText('Модель').getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByTestId('agent-node-llm_1').getAttribute('data-issue-level')).toBe('error');
    expect((screen.getByRole('button', { name: 'Сохранить' }) as HTMLButtonElement).disabled).toBe(true);
    const issues = screen.getByTestId('validation-issues');
    expect(issues.textContent).toContain('data.model');
  });

  it('отрицательный лимит подсвечивается локально как invalid_limit', async () => {
    renderEditor();
    const form = await selectLlm();
    fireEvent.change(within(form).getByLabelText('Макс. токенов'), { target: { value: '-5' } });
    expect(within(form).getByTestId('field-error-llm_1-max_tokens').textContent).toContain('положительным числом');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });
});

describe('Инспектор в редакторе: debounce-проверка POST /validate/', () => {
  it('серверные issues размечают поле и узел; запрос содержит актуальный граф и CSRF', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/val') {
        return jsonResponse({
          is_valid: false,
          issues: [{
            severity: 'error', code: 'missing_required_field',
            message: 'Сервер: проверьте промпт', node_id: 'llm_1', path: 'data.prompt',
          }],
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);
    renderEditor();
    const form = await selectLlm();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value: 'Другой промпт' } });

    // Волна 7, шаг 7.16: текст ошибки и подсветка узла (React Flow) могут
    // прийти в разных коммитах рендера после холодного старта — ждём оба
    // признака в одном waitFor, а не читаем атрибут узла сразу после текста.
    await waitFor(
      () => {
        expect(within(form).getByTestId('field-error-llm_1-prompt').textContent).toContain('Сервер: проверьте промпт');
        expect(screen.getByTestId('agent-node-llm_1').getAttribute('data-issue-level')).toBe('error');
      },
      { timeout: 5000 },
    );
    expect(within(form).getByLabelText('Промпт').getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByTestId('validation-issues').textContent).toContain('Сервер: проверьте промпт');

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/val');
    expect(init.method).toBe('POST');
    const headers = init.headers as Record<string, string>;
    expect(headers['X-CSRFToken']).toBe('csrf-token');
    const body = JSON.parse(String(init.body));
    expect(body.graph_json.nodes[1].data.prompt).toBe('Другой промпт');
    expect(body.graph_json.nodes[1].type).toBe('llm');
  });

  it('сетевая ошибка validate показывается, но не ломает редактор', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/val') throw new TypeError('Failed to fetch');
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);
    renderEditor();
    const form = await selectLlm();
    fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value: 'Изменено' } });
    await waitFor(
      () => expect(screen.getByTestId('validation-error').textContent).toContain('Не удалось проверить граф'),
      { timeout: 2500 },
    );
    expect(screen.getByTestId('agent-node-llm_1').getAttribute('data-issue-level')).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });
});
