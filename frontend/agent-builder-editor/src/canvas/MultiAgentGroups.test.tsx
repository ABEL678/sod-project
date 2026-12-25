// @vitest-environment jsdom
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { GraphEditor } from './GraphEditor';
import { installFlowMocks } from './flowTestSetup';
import { DEFAULT_GRAPH_SETTINGS, toEditorGraph } from '../graph/defaults';
import { localValidateGraph } from '../graph/localValidation';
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
  graphId: 9,
  graphName: 'Команда агентов',
  graphMode: 'multi-agent',
  graphVersion: 1,
  csrfToken: 'csrf-token-secret',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: {
    graph: '/agent-builder/api/graphs/9/',
    versions: '/agent-builder/api/graphs/9/versions/',
    validate: '/agent-builder/api/validate/',
    export: '/agent-builder/api/graphs/9/export/',
    import: '/agent-builder/api/import/',
    runs: '/agent-builder/api/runs/',
  },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

function multiGraph(): GraphJson {
  return {
    schema_version: 1,
    id: '9',
    name: 'Команда агентов',
    mode: 'multi-agent',
    nodes: [
      { id: 'start_1', type: 'start', data: {}, position: { x: 0, y: 0 } },
      {
        id: 'researcher',
        type: 'llm',
        data: {
          model: 'gpt-4o-mini',
          prompt: 'Исследуй вопрос',
          max_steps: 8,
          handoffs: [{ target: 'writer', port: 'review', label: 'Черновик' }],
        },
        position: { x: 260, y: 0 },
      },
      {
        id: 'writer',
        type: 'llm',
        data: {
          model: 'gpt-4o-mini',
          prompt: 'Напиши ответ',
          max_steps: 8,
          handoffs: [{ target: 'researcher', port: 'draft' }],
        },
        position: { x: 560, y: 0 },
      },
      { id: 'end_1', type: 'end', data: {}, position: { x: 900, y: 0 } },
    ],
    edges: [
      { id: 'edge_1', source: 'start_1', target: 'researcher', condition: null, label: null },
      { id: 'edge_2', source: 'researcher', target: 'writer', condition: null, label: 'handoff · review' },
      { id: 'edge_3', source: 'writer', target: 'end_1', condition: null, label: null },
    ],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

function stubFetch() {
  const calls: { url: string; init: RequestInit }[] = [];
  const fn = vi.fn(async (input: string, init?: RequestInit) => {
    const safeInit = init ?? {};
    calls.push({ url: String(input), init: safeInit });
    if (String(input) === config.api.validate) return jsonResponse({ is_valid: true, issues: [] });
    return jsonResponse({}, 404);
  });
  vi.stubGlobal('fetch', fn);
  return { fn, calls };
}

function renderEditor(initialGraph: GraphJson = multiGraph(), onNavigate?: (url: string) => void) {
  return render(
    <GraphEditor api={api} config={config} initialGraph={initialGraph} canWrite onNavigate={onNavigate ?? vi.fn()} />,
  );
}

function handleIds(element: HTMLElement): string[] {
  return Array.from(element.querySelectorAll('[data-handleid]')).map(
    (handle) => handle.getAttribute('data-handleid') ?? '',
  );
}

function handoffField(): HTMLTextAreaElement {
  const form = screen.getByRole('form', { name: 'Свойства узла researcher' });
  return within(form).getByLabelText(
    'Handoff-порты (получатель | порт | подпись | условие)',
  ) as HTMLTextAreaElement;
}

function blobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

describe('Визуальные группы multi-agent (7.10)', () => {
  it('узлы-агенты показаны группами с объявленными handoff-портами и ручками', () => {
    stubFetch();
    renderEditor();

    const researcher = screen.getByTestId('agent-node-researcher');
    expect(researcher.getAttribute('data-group')).toBe('true');
    expect(researcher.getAttribute('data-node-type')).toBe('llm');
    expect(researcher.textContent).toContain('Агент');
    expect(researcher.textContent).toContain('gpt-4o-mini');
    const port = screen.getByTestId('handoff-port-researcher-writer-review');
    expect(port.getAttribute('data-handoff-target')).toBe('writer');
    expect(port.getAttribute('data-handoff-port')).toBe('review');
    expect(port.textContent).toContain('writer');
    expect(port.textContent).toContain('порт review');
    expect(port.textContent).toContain('Черновик');
    expect(new Set(handleIds(researcher))).toEqual(
      new Set(['in', 'out', 'handoff:writer:review']),
    );

    const writer = screen.getByTestId('agent-node-writer');
    expect(writer.getAttribute('data-group')).toBe('true');
    expect(writer.textContent).toContain('порт draft');
    expect(new Set(handleIds(writer))).toEqual(
      new Set(['in', 'out', 'handoff:researcher:draft']),
    );

    // не-агенты группами не становятся
    const start = screen.getByTestId('agent-node-start_1');
    expect(start.getAttribute('data-group')).toBeNull();
    expect(start.getAttribute('data-node-type')).toBe('start');
    expect(handleIds(start)).toEqual(['out']);
    expect(screen.getByTestId('agent-node-end_1').getAttribute('data-group')).toBeNull();
  });

  it('агент без объявленных портов показывает пустое состояние портов', () => {
    stubFetch();
    const graph = multiGraph();
    const writer = graph.nodes.find((node) => node.id === 'writer');
    (writer!.data as Record<string, unknown>).handoffs = [];
    renderEditor(graph);
    const group = screen.getByTestId('agent-node-writer');
    expect(group.textContent).toContain('Handoff-порты не объявлены');
    expect(new Set(handleIds(group))).toEqual(new Set(['in', 'out']));
  });

  it('в режиме workflow/agent узел llm остаётся обычной карточкой без группы', () => {
    stubFetch();
    const graph = multiGraph();
    graph.mode = 'agent';
    graph.edges = graph.edges.filter((edge) => edge.id !== 'edge_2');
    renderEditor(graph);
    const researcher = screen.getByTestId('agent-node-researcher');
    expect(researcher.getAttribute('data-group')).toBeNull();
    expect(handleIds(researcher)).toEqual(['in', 'out']);
    expect(screen.queryByTestId('handoff-port-researcher-writer-review')).toBeNull();
  });
});

describe('Инспектор и сериализация handoff-портов', () => {
  it('инспектор показывает и редактирует data.handoffs; группа и ручки обновляются', () => {
    stubFetch();
    renderEditor();
    fireEvent.click(screen.getByTestId('agent-node-researcher'));

    const field = handoffField();
    expect(field.value).toBe('writer | review | Черновик');
    fireEvent.change(field, {
      target: { value: 'writer | approve | Согласование\nwriter' },
    });

    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    const group = screen.getByTestId('agent-node-researcher');
    expect(screen.queryByTestId('handoff-port-researcher-writer-review')).toBeNull();
    const approve = screen.getByTestId('handoff-port-researcher-writer-approve');
    expect(approve.textContent).toContain('порт approve');
    expect(approve.textContent).toContain('Согласование');
    expect(screen.getByTestId('handoff-port-researcher-writer').textContent).toContain('любой порт');
    expect(new Set(handleIds(group))).toEqual(
      new Set(['in', 'out', 'handoff:writer:approve', 'handoff:writer:']),
    );
    expect(handoffField().value).toBe('writer | approve | Согласование\nwriter');
  });

  it('несуществующий получатель в handoffs — локальная ошибка и блокировка сохранения', () => {
    stubFetch();
    renderEditor();
    fireEvent.click(screen.getByTestId('agent-node-researcher'));
    fireEvent.change(handoffField(), {
      target: { value: 'writer | review | Черновик\nghost | approve' },
    });

    const issues = screen.getByTestId('validation-issues');
    expect(issues.textContent).toContain('несуществующий узел «ghost»');
    expect(screen.getByTestId('validation-status').textContent).toContain('Ошибок валидации: 1');
    const save = screen.getByRole('button', { name: 'Сохранить' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(fieldError('researcher', 'handoffs')).toContain('несуществующий узел «ghost»');
  });

  it('необъявленная handoff-связь агент → агент подсвечивается локальной ошибкой', () => {
    stubFetch();
    const graph = multiGraph();
    graph.nodes.push({
      id: 'outsider',
      type: 'llm',
      data: { model: 'm', prompt: 'p', max_steps: 4, handoffs: [] },
      position: { x: 560, y: 220 },
    });
    graph.edges.push({
      id: 'edge_4',
      source: 'researcher',
      target: 'outsider',
      condition: null,
      label: null,
    });
    renderEditor(graph);
    fireEvent.click(screen.getByTestId('agent-node-researcher'));
    const issues = screen.getByTestId('validation-issues');
    expect(issues.textContent).toContain('не объявил получателя «outsider»');
    expect(issues.textContent).toContain('data.handoffs');

    // ошибка локальная: сервер handoff-связи не проверяет, но сохранение блокируется
    fireEvent.change(screen.getByRole('form', { name: 'Свойства узла researcher' }).querySelector('textarea[id$="-prompt"]') as HTMLTextAreaElement, {
      target: { value: 'Исследуй вопрос подробнее' },
    });
    const save = screen.getByRole('button', { name: 'Сохранить' }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
  });

  it('round-trip: правка handoffs → экспорт JSON → повторное открытие JSON даёт те же порты', async () => {
    stubFetch();
    let capturedBlob: Blob | null = null;
    Object.assign(URL, {
      createObjectURL: vi.fn((blob: Blob) => {
        capturedBlob = blob;
        return 'blob:graph-url';
      }),
      revokeObjectURL: vi.fn(),
    });
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    renderEditor();

    fireEvent.click(screen.getByTestId('agent-node-researcher'));
    fireEvent.change(handoffField(), { target: { value: 'writer | approve | Согласование' } });
    fireEvent.click(screen.getByRole('button', { name: 'Экспорт JSON' }));

    await waitFor(() => expect(capturedBlob).not.toBeNull());
    const parsed = JSON.parse(await blobText(capturedBlob as unknown as Blob)) as GraphJson;
    const researcher = parsed.nodes.find((node) => node.id === 'researcher');
    expect((researcher?.data as Record<string, unknown>).handoffs).toEqual([
      { target: 'writer', port: 'approve', label: 'Согласование' },
    ]);
    expect(researcher?.data).toMatchObject({ model: 'gpt-4o-mini', prompt: 'Исследуй вопрос' });
    expect(Object.keys(researcher ?? {}).sort()).toEqual(['data', 'id', 'position', 'type']);
    const text = JSON.stringify(parsed);
    expect(text).not.toContain('issueLevel');
    expect(text).not.toContain('isMultiAgent');
    expect(text).not.toContain('"selected"');
    expect(text).not.toContain('handoff:writer:approve');
    expect(text).not.toContain('handoffHandleId');
    expect(parsed.mode).toBe('multi-agent');
    expect(localValidateGraph(toEditorGraph(parsed))).toEqual([]);

    // graph → JSON → graph: повторное открытие экспортированного документа
    cleanup();
    renderEditor(parsed);
    const group = screen.getByTestId('agent-node-researcher');
    expect(group.getAttribute('data-group')).toBe('true');
    expect(screen.getByTestId('handoff-port-researcher-writer-approve').textContent).toContain(
      'порт approve',
    );
    expect(new Set(handleIds(group))).toEqual(new Set(['in', 'out', 'handoff:writer:approve']));
  });
});

function fieldError(nodeId: string, field: string): string {
  return screen.getByTestId(`field-error-${nodeId}-${field}`).textContent ?? '';
}
