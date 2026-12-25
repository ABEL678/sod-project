// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
import type { EditorGraphJson } from '../graph/types';
import {
  buildExportDocument,
  buildExportFileName,
  documentToEditorGraph,
  downloadJsonFile,
  parseImportDocument,
} from './transfer';

afterEach(() => vi.restoreAllMocks());

const graph: EditorGraphJson = {
  schema_version: 1,
  id: '7',
  name: 'Чат-бот поддержки',
  mode: 'workflow',
  nodes: [
    { id: 'start', type: 'start', data: {}, position: { x: 10, y: 20 } },
    { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'p' }, position: { x: 300, y: 20 } },
  ],
  edges: [{ id: 'edge_1', source: 'start', target: 'llm_1', condition: null, label: null }],
  settings: { ...DEFAULT_GRAPH_SETTINGS },
};

const validDoc = {
  schema_version: 1,
  id: 'g1',
  name: 'Импорт',
  mode: 'workflow',
  nodes: [
    { id: 'start', type: 'start', data: {}, position: { x: 1, y: 2 } },
    { id: 'end', type: 'end', data: {} },
  ],
  edges: [{ id: 'edge_1', source: 'start', target: 'end' }],
  settings: { ...DEFAULT_GRAPH_SETTINGS },
  version: 3,
  graph_id: 7,
  exported_at: '2026-12-25T10:00:00+00:00',
};

describe('Экспорт: имя файла и документ', () => {
  it('имя файла содержит название графа и версию', () => {
    expect(buildExportFileName('Чат-бот поддержки', 2)).toBe('Чат-бот-поддержки-v2.json');
    expect(buildExportFileName(' Мой граф ', 12)).toBe('Мой-граф-v12.json');
  });

  it('пустое имя → graph, нет версии → v0, опасные символы заменяются', () => {
    expect(buildExportFileName('', null)).toBe('graph-v0.json');
    expect(buildExportFileName('   ', null)).toBe('graph-v0.json');
    expect(buildExportFileName('a/b:c*d?e"f<g>h|i', 3)).toBe('a-b-c-d-e-f-g-h-i-v3.json');
  });

  it('документ экспорта = текущий граф + name/version/graph_id/exported_at', () => {
    const doc = buildExportDocument(graph, {
      name: 'Чат-бот поддержки', graphId: 7, version: 2, exportedAt: '2026-12-25T10:00:00+00:00',
    });
    expect(doc).toMatchObject({
      schema_version: 1,
      id: '7',
      name: 'Чат-бот поддержки',
      mode: 'workflow',
      version: 2,
      graph_id: 7,
      exported_at: '2026-12-25T10:00:00+00:00',
    });
    expect((doc.nodes as { position?: { x: number } }[])[1].position).toEqual({ x: 300, y: 20 });
    expect((doc.edges as unknown[]).length).toBe(1);
    // исходный граф не мутирован
    expect((graph as unknown as Record<string, unknown>).version).toBeUndefined();
  });

  it('downloadJsonFile: Blob + URL.createObjectURL → ссылка с download → revoke', () => {
    const createObjectURL = vi.fn(() => 'blob:test-url');
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const clicked: { download: string; href: string; inDom: boolean }[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push({ download: this.download, href: this.href, inDom: document.body.contains(this) });
    });

    downloadJsonFile('Чат-бот-поддержки-v2.json', { a: 1 });

    expect(createObjectURL).toHaveBeenCalledTimes(1);
    const blob = (createObjectURL.mock.calls[0] as unknown as [Blob])[0];
    expect(blob).toBeInstanceOf(Blob);
    expect(blob.type).toBe('application/json');
    expect(clicked).toEqual([{ download: 'Чат-бот-поддержки-v2.json', href: 'blob:test-url', inDom: true }]);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:test-url');
    // ссылка удалена из DOM
    expect(document.querySelectorAll('a[download]').length).toBe(0);
  });
});

describe('Импорт: разбор и структурные проверки', () => {
  it('валидный документ разбирается (version/graph_id/exported_at допускаются)', () => {
    const result = parseImportDocument(JSON.stringify(validDoc));
    expect(result.ok).toBe(true);
    if (result.ok) expect(result.document.name).toBe('Импорт');
  });

  it('невалидный JSON → список ошибок, не исключение', () => {
    const result = parseImportDocument('{не json');
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.errors[0]).toContain('не является корректным JSON');
  });

  it('корень не объект → ошибка', () => {
    const result = parseImportDocument('[1, 2]');
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.errors[0]).toContain('JSON-объектом');
  });

  it('неизвестный тип узла → ошибка nodes[1].type', () => {
    const doc = {
      ...validDoc,
      nodes: [...validDoc.nodes, { id: 'q_1', type: 'quantum', data: {} }],
    };
    const result = parseImportDocument(JSON.stringify(doc));
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.errors.some((e) => e.includes('nodes[2].type') && e.includes('quantum'))).toBe(true);
    }
  });

  it('нет nodes/edges → ошибки', () => {
    const result = parseImportDocument(JSON.stringify({ name: 'x' }));
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.errors.some((e) => e.includes('nodes'))).toBe(true);
      expect(result.errors.some((e) => e.includes('edges'))).toBe(true);
    }
  });

  it('ребро на несуществующий узел, петля и дубль id узла → ошибки', () => {
    const doc = {
      schema_version: 1,
      nodes: [
        { id: 'start', type: 'start', data: {} },
        { id: 'start', type: 'end', data: {} },
        { id: 'end', type: 'end', data: {} },
      ],
      edges: [
        { id: 'e1', source: 'start', target: 'missing' },
        { id: 'e2', source: 'end', target: 'end' },
      ],
    };
    const result = parseImportDocument(JSON.stringify(doc));
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.errors.some((e) => e.includes('повторяющийся идентификатор узла'))).toBe(true);
      expect(result.errors.some((e) => e.includes('edges[0].target') && e.includes('missing'))).toBe(true);
      expect(result.errors.some((e) => e.includes('петля'))).toBe(true);
    }
  });

  it('documentToEditorGraph: дефолтные settings, авто-позиции, нормализация рёбер', () => {
    const graphFromDoc = documentToEditorGraph({
      schema_version: 1,
      name: 'Импорт',
      mode: 'agent',
      nodes: [{ id: 'start', type: 'start', data: {} }],
      edges: [],
      settings: { max_steps: 5 },
    });
    expect(graphFromDoc.mode).toBe('agent');
    expect(graphFromDoc.nodes[0].position).toEqual({ x: 80, y: 80 });
    expect(graphFromDoc.settings.max_steps).toBe(5);
    expect(graphFromDoc.settings.max_tokens).toBe(DEFAULT_GRAPH_SETTINGS.max_tokens);
  });
});
