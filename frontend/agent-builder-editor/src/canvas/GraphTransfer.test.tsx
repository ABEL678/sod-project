// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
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
  csrfToken: 'csrf-token-secret',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: { graph: '/g', versions: '/v', validate: '/val', export: '/e', import: '/i', runs: '/r' },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

function makeGraph(prompt = 'p'): GraphJson {
  return {
    schema_version: 1, id: '7', name: 'Поддержка', mode: 'workflow',
    nodes: [
      { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
      { id: 'llm_1', type: 'llm', data: { model: 'm', prompt }, position: { x: 300, y: 0 } },
      { id: 'end', type: 'end', data: {}, position: { x: 600, y: 0 } },
    ],
    edges: [], settings: { ...DEFAULT_GRAPH_SETTINGS },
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

function blobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

function jsonFile(content: unknown, name = 'graph.json'): File {
  const text = typeof content === 'string' ? content : JSON.stringify(content);
  return new File([text], name, { type: 'application/json' });
}

async function uploadFile(file: File) {
  const input = screen.getByTestId('import-file-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [file] } });
}

describe('Экспорт JSON', () => {
  it('скачивает текущий граф с именем <name>-v<version>.json', async () => {
    let capturedBlob: Blob | null = null;
    const createObjectURL = vi.fn((blob: Blob) => {
      capturedBlob = blob;
      return 'blob:export-url';
    });
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const clicked: { download: string; href: string }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ download: this.download, href: this.href });
    });
    stubFetch((url) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      return jsonResponse({}, 404);
    });
    renderEditor();

    // несохранённая правка тоже попадает в экспорт текущего графа
    const user = userEvent.setup();
    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value: 'Без сохранения' } });
    await user.click(screen.getByRole('button', { name: 'Экспорт JSON' }));

    expect(clicked).toEqual([{ download: 'Поддержка-v1.json', href: 'blob:export-url' }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:export-url');
    expect(capturedBlob).not.toBeNull();
    const blob = capturedBlob as unknown as Blob;
    expect(blob.type).toBe('application/json');
    const parsed = JSON.parse(await blobText(blob));
    expect(parsed.name).toBe('Поддержка');
    expect(parsed.version).toBe(1);
    expect(parsed.graph_id).toBe(7);
    expect(typeof parsed.exported_at).toBe('string');
    expect(parsed.schema_version).toBe(1);
    expect(parsed.nodes[1].data.prompt).toBe('Без сохранения');
    expect(parsed.nodes[1].position).toEqual({ x: 300, y: 0 });
    expect(screen.getByTestId('transfer-result').textContent).toContain('Поддержка-v1.json');
  });
});

describe('Импорт JSON: ошибки не меняют открытый граф', () => {
  it('битый JSON → список ошибок, граф и dirty не изменены, /import не вызывается', async () => {
    const { calls } = stubFetch((url) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      return jsonResponse({}, 404);
    });
    renderEditor();
    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value: 'Локальная правка' } });

    await uploadFile(jsonFile('{не json'));

    await waitFor(() => expect(screen.getByTestId('import-errors')).toBeTruthy());
    const errors = screen.getByTestId('import-errors');
    expect(errors.textContent).toContain('Импорт не выполнен, открытый граф не изменён');
    expect(errors.textContent).toContain('не является корректным JSON');
    expect(within(form).getByLabelText('Промпт')).toBeTruthy();
    expect((within(form).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Локальная правка');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    expect(calls.some((call) => call.url === '/i')).toBe(false);
  });

  it('неизвестный тип узла → ошибка в списке, граф прежний', async () => {
    const { calls } = stubFetch((url) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      return jsonResponse({}, 404);
    });
    renderEditor();
    const bad = {
      schema_version: 1,
      nodes: [
        { id: 'start', type: 'start', data: {} },
        { id: 'q_1', type: 'quantum', data: {} },
      ],
      edges: [],
    };
    await uploadFile(jsonFile(bad));

    await waitFor(() => expect(screen.getByTestId('import-errors')).toBeTruthy());
    const errors = screen.getByTestId('import-errors');
    expect(errors.textContent).toContain('неизвестный тип узла «quantum»');
    expect(errors.querySelectorAll('li').length).toBeGreaterThan(0);
    expect(screen.queryByTestId('agent-node-q_1')).toBeNull();
    expect(screen.getByTestId('agent-node-llm_1')).toBeTruthy();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(calls.some((call) => call.url === '/i')).toBe(false);
  });

  it('локально невалидный граф (пустая model) → список ошибок без вызова /import', async () => {
    const { calls } = stubFetch((url) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      return jsonResponse({}, 404);
    });
    renderEditor();
    const invalid = {
      schema_version: 1,
      name: 'Битый',
      mode: 'workflow',
      nodes: [{ id: 'llm_1', type: 'llm', data: { model: '', prompt: 'x' }, position: { x: 1, y: 1 } }],
      edges: [],
      settings: { ...DEFAULT_GRAPH_SETTINGS },
    };
    await uploadFile(jsonFile(invalid));

    await waitFor(() => expect(screen.getByTestId('import-errors')).toBeTruthy());
    expect(screen.getByTestId('import-errors').textContent).toContain('data.model');
    expect(screen.getByTestId('agent-node-llm_1')).toBeTruthy();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(calls.some((call) => call.url === '/i')).toBe(false);
  });

  it('сервер отклонил импорт (422 invalid_graph) → список ошибок сервера, граф не изменён', async () => {
    const { calls } = stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/i' && init.method === 'POST') {
        return jsonResponse({
          code: 'invalid_graph',
          message: 'Граф не прошёл валидацию: Граф не содержит узла start.',
          issues: [{ severity: 'error', code: 'missing_start', message: 'Граф не содержит узла start.', node_id: null, path: 'nodes' }],
        }, 422);
      }
      return jsonResponse({}, 404);
    });
    renderEditor();
    const withoutStart = {
      schema_version: 1, name: 'Без старта', mode: 'workflow',
      nodes: [{ id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'x' }, position: { x: 1, y: 1 } }],
      edges: [], settings: { ...DEFAULT_GRAPH_SETTINGS },
    };
    await uploadFile(jsonFile(withoutStart));

    await waitFor(() => expect(screen.getByTestId('import-errors')).toBeTruthy(), { timeout: 2000 });
    expect(screen.getByTestId('import-errors').textContent).toContain('Граф не содержит узла start.');
    expect(calls.filter((call) => call.url === '/i')).toHaveLength(1);
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(screen.getByTestId('agent-node-start')).toBeTruthy();
    expect(screen.getByTestId('agent-node-llm_1').getAttribute('data-issue-level')).toBeNull();
  });
});

describe('Импорт JSON: успех применяет граф как новую версию', () => {
  it('валидный файл → POST /import с target_graph_id и base_version, граф заменён, dirty сброшен', async () => {
    const importedGraph = {
      ...makeGraph('Из файла'),
      nodes: makeGraph('Из файла').nodes.map((node, index) => ({ ...node, position: { x: index * 100, y: 50 } })),
    } as EditorGraphJson;
    const { calls } = stubFetch((url, init) => {
      if (url === '/val') return jsonResponse({ is_valid: true, issues: [] });
      if (url === '/i' && init.method === 'POST') {
        return jsonResponse({
          graph: { id: 7 },
          version: { version: 3, created_at: '2026-12-27T09:00:00+00:00', created_by: 'gip', graph_json: importedGraph },
          created: false,
        }, 201);
      }
      return jsonResponse({}, 404);
    });
    renderEditor();
    // несохранённая локальная правка должна быть отброшена успешным импортом
    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value: 'Локально' } });
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');

    const doc = {
      ...makeGraph('Из файла'),
      name: 'Поддержка',
      version: 2,
      graph_id: 7,
      exported_at: '2026-12-26T10:00:00+00:00',
    };
    await uploadFile(jsonFile(doc, 'support-v2.json'));

    await waitFor(() =>
      expect(screen.getByTestId('transfer-result').textContent).toContain('граф открыт как версия 3'),
      { timeout: 2500 },
    );
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
    expect(screen.getByTestId('agent-builder').textContent).toContain('версия 3');
    expect(screen.queryByTestId('import-errors')).toBeNull();

    const importCalls = calls.filter((call) => call.url === '/i');
    expect(importCalls).toHaveLength(1);
    const headers = importCalls[0].init.headers as Record<string, string>;
    expect(headers['X-CSRFToken']).toBe('csrf-token-secret');
    const body = JSON.parse(String(importCalls[0].init.body));
    expect(body.target_graph_id).toBe(7);
    expect(body.base_version).toBe(1);
    expect(body.graph.nodes[1].data.prompt).toBe('Из файла');

    fireEvent.click(screen.getByTestId('agent-node-llm_1'));
    const importedForm = screen.getByRole('form', { name: 'Свойства узла llm_1' });
    expect((within(importedForm).getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Из файла');
  });
});
