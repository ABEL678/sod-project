// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';
import { createGraphState, graphReducer } from './reducer';
import { draftStorageKey, readDraft, removeDraft, writeDraft } from './draft';
import { DEFAULT_GRAPH_SETTINGS } from './defaults';
import type { EditorGraphJson } from './types';

beforeEach(() => localStorage.clear());

const graph: EditorGraphJson = {
  schema_version: 1,
  id: '7',
  name: 'Поддержка',
  mode: 'workflow',
  nodes: [
    { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
    { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'p' }, position: { x: 200, y: 0 } },
  ],
  edges: [],
  settings: { ...DEFAULT_GRAPH_SETTINGS },
};

describe('Черновик в localStorage', () => {
  it('ключ привязан к graph id и версии', () => {
    expect(draftStorageKey(7, 2)).toBe('agent-builder:draft:7:v2');
    expect(draftStorageKey(7, null)).toBe('agent-builder:draft:7:v0');
  });

  it('writeDraft → readDraft: граф и позиции возвращаются, в записи только граф и метаданные', () => {
    expect(writeDraft(7, 2, graph)).toBe(true);
    const raw = localStorage.getItem('agent-builder:draft:7:v2');
    expect(raw).not.toBeNull();
    const parsed = JSON.parse(raw as string);
    expect(Object.keys(parsed).sort()).toEqual(['format', 'graph', 'graphId', 'savedAt', 'version']);
    expect(Object.keys(parsed.graph).sort()).toEqual(['edges', 'id', 'mode', 'name', 'nodes', 'schema_version', 'settings']);
    expect(raw).not.toContain('csrf');
    expect(raw).not.toContain('secret');
    expect(Object.keys(parsed)).not.toContain('token');
    expect(Object.keys(parsed.graph)).not.toContain('token');

    const draft = readDraft(7, 2);
    expect(draft).not.toBeNull();
    expect(draft?.graph.nodes[1].position).toEqual({ x: 200, y: 0 });
    expect(draft?.graph.nodes[1].data.prompt).toBe('p');
  });

  it('черновик другой версии/графа не читается', () => {
    writeDraft(7, 2, graph);
    expect(readDraft(7, 3)).toBeNull();
    expect(readDraft(8, 2)).toBeNull();
  });

  it('битая запись и неверный формат → null', () => {
    localStorage.setItem('agent-builder:draft:7:v2', '{oops');
    expect(readDraft(7, 2)).toBeNull();
    localStorage.setItem('agent-builder:draft:7:v2', JSON.stringify({ format: 99, graphId: 7, version: 2, savedAt: 'x', graph }));
    expect(readDraft(7, 2)).toBeNull();
    localStorage.setItem('agent-builder:draft:7:v2', JSON.stringify({ format: 1, graphId: 7, version: 2, savedAt: 'x', graph: { nodes: [{ id: 'x', type: 'quantum' }], edges: [] } }));
    expect(readDraft(7, 2)).toBeNull();
  });

  it('removeDraft удаляет запись', () => {
    writeDraft(7, 2, graph);
    removeDraft(7, 2);
    expect(readDraft(7, 2)).toBeNull();
  });
});

describe('reducer: restoreDraft', () => {
  it('подставляет черновик, сохраняет сохранённый снимок и ставит dirty=true', () => {
    const state = createGraphState(graph);
    const draftGraph: EditorGraphJson = {
      ...graph,
      nodes: graph.nodes.map((node) => (node.id === 'llm_1' ? { ...node, data: { ...node.data, prompt: 'черновик' } } : node)),
    };
    const next = graphReducer(state, { type: 'restoreDraft', graph: draftGraph });
    expect(next.dirty).toBe(true);
    expect(next.graph.nodes[1].data.prompt).toBe('черновик');
    expect(next.savedGraph.nodes[1].data.prompt).toBe('p');
    expect(next.past).toEqual([]);
    expect(next.future).toEqual([]);
    // undo после восстановления не откатывает черновик
    expect(graphReducer(next, { type: 'undo' })).toBe(next);
    // markSaved фиксирует черновик как сохранённый
    const saved = graphReducer(next, { type: 'markSaved' });
    expect(saved.dirty).toBe(false);
  });

  it('черновик, совпадающий с сохранённым графом, не поднимает dirty', () => {
    const state = createGraphState(graph);
    const next = graphReducer(state, { type: 'restoreDraft', graph });
    expect(next.dirty).toBe(false);
  });
});
