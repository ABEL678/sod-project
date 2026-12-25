import { describe, expect, it } from 'vitest';
import { DEFAULT_GRAPH_SETTINGS, createEmptyGraph, toEditorGraph } from './defaults';
import {
  HISTORY_LIMIT,
  createGraphState,
  deepEqual,
  graphReducer,
} from './reducer';
import type { GraphAction, GraphState } from './reducer';
import type { EditorGraphNode, GraphEdge, GraphJson, NodeType, Position } from './types';

function node(
  id: string,
  type: NodeType,
  data: Record<string, unknown> = {},
  position: Position = { x: 0, y: 0 },
): EditorGraphNode {
  return { id, type, data, position } as EditorGraphNode;
}

function edge(id: string, source: string, target: string, extra: Partial<GraphEdge> = {}): GraphEdge {
  return { id, source, target, condition: null, label: null, ...extra };
}

function baseGraph(): GraphJson {
  return {
    schema_version: 1,
    id: '42',
    name: 'Тестовый граф',
    mode: 'workflow',
    nodes: [
      node('start', 'start', {}, { x: 10, y: 20 }),
      node('llm1', 'llm', { model: 'm1', prompt: 'p' }, { x: 300, y: 20 }),
      node('end', 'end', {}, { x: 600, y: 20 }),
      node('helper', 'tool', { tool_name: 'calculator' }, { x: 300, y: 240 }),
    ],
    edges: [
      edge('e1', 'start', 'llm1'),
      edge('e2', 'llm1', 'end'),
      edge('e3', 'helper', 'end'),
    ],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function baseState(): GraphState {
  return createGraphState(baseGraph());
}

function run(state: GraphState, ...actions: GraphAction[]): GraphState {
  return actions.reduce(graphReducer, state);
}

function nodeById(state: GraphState, id: string) {
  return state.graph.nodes.find((item) => item.id === id);
}

describe('graph/reducer — начальное состояние', () => {
  it('загруженный граф чистый, история пуста, позиции сохранены', () => {
    const state = baseState();
    expect(state.dirty).toBe(false);
    expect(state.past).toEqual([]);
    expect(state.future).toEqual([]);
    expect(state.graph.id).toBe('42');
    expect(state.graph.nodes).toHaveLength(4);
    expect(state.graph.edges).toHaveLength(3);
    expect(nodeById(state, 'start')?.position).toEqual({ x: 10, y: 20 });
    expect(deepEqual(state.graph, state.savedGraph)).toBe(true);
  });

  it('без аргумента — пустой канонический граф (schema_version 1, workflow)', () => {
    const state = createGraphState();
    expect(state.graph.schema_version).toBe(1);
    expect(state.graph.mode).toBe('workflow');
    expect(state.graph.nodes).toEqual([]);
    expect(state.graph.edges).toEqual([]);
    expect(state.graph.settings).toEqual(DEFAULT_GRAPH_SETTINGS);
    expect(state.dirty).toBe(false);
  });

  it('узлам без position назначаются детерминированные координаты по сетке', () => {
    const graph: GraphJson = {
      ...createEmptyGraph('Без координат'),
      nodes: [
        { id: 'a', type: 'start', data: {} },
        { id: 'b', type: 'end', data: {} },
        { id: 'c', type: 'llm', data: { model: 'm', prompt: 'p' } },
      ],
    };
    const first = toEditorGraph(graph);
    const second = toEditorGraph(graph);
    expect(first.nodes.map((item) => item.position)).toEqual(
      second.nodes.map((item) => item.position),
    );
    for (const item of first.nodes) {
      expect(typeof item.position.x).toBe('number');
      expect(typeof item.position.y).toBe('number');
    }
    expect(first.nodes[0].position).not.toEqual(first.nodes[1].position);
    // исходный документ не мутирован
    expect(graph.nodes[0].position).toBeUndefined();
  });

  it('начальный граф копируется: мутация исходного объекта не меняет состояние', () => {
    const graph = baseGraph();
    const state = createGraphState(graph);
    (graph.nodes[1].data as Record<string, unknown>).model = 'изменено снаружи';
    graph.nodes.push(node('late', 'end'));
    expect(nodeById(state, 'llm1')?.data).toMatchObject({ model: 'm1' });
    expect(state.graph.nodes).toHaveLength(4);
  });
});

describe('graph/reducer — узлы', () => {
  it('addNode добавляет узел, ставит dirty и пишет шаг в историю', () => {
    const state = run(baseState(), {
      type: 'addNode',
      node: node('router1', 'router', { conditions: ['score > 0.5'] }, { x: 900, y: 20 }),
    });
    expect(state.graph.nodes).toHaveLength(5);
    expect(nodeById(state, 'router1')).toMatchObject({ type: 'router', position: { x: 900, y: 20 } });
    expect(state.dirty).toBe(true);
    expect(state.past).toHaveLength(1);
    expect(state.future).toEqual([]);
  });

  it('addNode с существующим id — no-op (тот же state)', () => {
    const state = baseState();
    const next = graphReducer(state, { type: 'addNode', node: node('start', 'start') });
    expect(next).toBe(state);
    expect(next.graph.nodes).toHaveLength(4);
    expect(next.past).toEqual([]);
  });

  it('updateNodeData поверхностно сливает patch в data и не трогает прочие поля', () => {
    const state = run(baseState(), {
      type: 'updateNodeData',
      id: 'llm1',
      patch: { prompt: 'новый промпт', temperature: 0.2 },
    });
    expect(nodeById(state, 'llm1')?.data).toEqual({
      model: 'm1',
      prompt: 'новый промпт',
      temperature: 0.2,
    });
    expect(nodeById(state, 'llm1')?.position).toEqual({ x: 300, y: 20 });
    expect(state.dirty).toBe(true);
  });

  it('updateNodeData с тем же значением — no-op без шага истории', () => {
    const state = baseState();
    const next = graphReducer(state, { type: 'updateNodeData', id: 'llm1', patch: { model: 'm1' } });
    expect(next).toBe(state);
    expect(next.dirty).toBe(false);
    expect(next.past).toEqual([]);
  });

  it('updateNodeData/updateNodePosition для неизвестного id — no-op', () => {
    const state = baseState();
    expect(graphReducer(state, { type: 'updateNodeData', id: 'nope', patch: { a: 1 } })).toBe(state);
    expect(
      graphReducer(state, { type: 'updateNodePosition', id: 'nope', position: { x: 1, y: 2 } }),
    ).toBe(state);
  });

  it('updateNodePosition меняет координаты и отменяется', () => {
    const state = run(baseState(), {
      type: 'updateNodePosition',
      id: 'llm1',
      position: { x: 350, y: 90 },
    });
    expect(nodeById(state, 'llm1')?.position).toEqual({ x: 350, y: 90 });
    const undone = run(state, { type: 'undo' });
    expect(nodeById(undone, 'llm1')?.position).toEqual({ x: 300, y: 20 });
    expect(undone.dirty).toBe(false);
  });

  it('removeNode удаляет узел и все инцидентные рёбра, не трогая остальные', () => {
    const state = run(baseState(), { type: 'removeNode', id: 'llm1' });
    expect(state.graph.nodes.map((item) => item.id)).toEqual(['start', 'end', 'helper']);
    expect(state.graph.edges.map((item) => item.id)).toEqual(['e3']);
    expect(state.dirty).toBe(true);
  });

  it('removeNode неизвестного id — no-op', () => {
    const state = baseState();
    expect(graphReducer(state, { type: 'removeNode', id: 'nope' })).toBe(state);
  });

  it('undo после removeNode восстанавливает узел вместе с его связями', () => {
    const initial = baseState();
    const removed = run(initial, { type: 'removeNode', id: 'llm1' });
    const restored = run(removed, { type: 'undo' });
    expect(restored.graph.nodes.map((item) => item.id)).toContain('llm1');
    expect(restored.graph.edges.map((item) => item.id)).toEqual(['e1', 'e2', 'e3']);
    expect(deepEqual(restored.graph, initial.graph)).toBe(true);
    expect(restored.dirty).toBe(false);
    // повтор удаления — redo снова убирает узел и его рёбра
    const redone = run(restored, { type: 'redo' });
    expect(redone.graph.nodes.map((item) => item.id)).not.toContain('llm1');
    expect(redone.graph.edges.map((item) => item.id)).toEqual(['e3']);
    expect(redone.dirty).toBe(true);
  });

  it('предыдущие состояния не мутируются действиями reducer', () => {
    const initial = baseState();
    const snapshot = structuredClone(initial.graph);
    run(
      initial,
      { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'x' } },
      { type: 'removeNode', id: 'helper' },
      { type: 'addNode', node: node('new', 'end') },
    );
    expect(initial.graph).toEqual(snapshot);
  });
});

describe('graph/reducer — рёбра', () => {
  it('addEdge добавляет ребро с условием и меткой', () => {
    const state = run(baseState(), {
      type: 'addEdge',
      edge: edge('e4', 'llm1', 'helper', { condition: 'score > 0.5', label: 'да' }),
    });
    expect(state.graph.edges).toHaveLength(4);
    expect(state.graph.edges[3]).toEqual({
      id: 'e4',
      source: 'llm1',
      target: 'helper',
      condition: 'score > 0.5',
      label: 'да',
    });
    expect(state.dirty).toBe(true);
  });

  it('addEdge: дубль id и ссылка на несуществующий узел игнорируются', () => {
    const state = baseState();
    expect(graphReducer(state, { type: 'addEdge', edge: edge('e1', 'start', 'end') })).toBe(state);
    expect(graphReducer(state, { type: 'addEdge', edge: edge('e9', 'start', 'ghost') })).toBe(state);
    expect(graphReducer(state, { type: 'addEdge', edge: edge('e9', 'ghost', 'end') })).toBe(state);
  });

  it('updateEdge меняет условие/метку/концы и отменяется', () => {
    const state = run(baseState(), {
      type: 'updateEdge',
      id: 'e1',
      patch: { condition: 'score > 0.7', label: 'высокий', target: 'helper' },
    });
    expect(state.graph.edges[0]).toEqual({
      id: 'e1',
      source: 'start',
      target: 'helper',
      condition: 'score > 0.7',
      label: 'высокий',
    });
    expect(state.dirty).toBe(true);
    const undone = run(state, { type: 'undo' });
    expect(undone.graph.edges[0]).toEqual({
      id: 'e1',
      source: 'start',
      target: 'llm1',
      condition: null,
      label: null,
    });
    expect(undone.dirty).toBe(false);
  });

  it('updateEdge на несуществующий конец или неизвестный id — no-op', () => {
    const state = baseState();
    expect(graphReducer(state, { type: 'updateEdge', id: 'e1', patch: { target: 'ghost' } })).toBe(state);
    expect(graphReducer(state, { type: 'updateEdge', id: 'nope', patch: { label: 'x' } })).toBe(state);
  });

  it('removeEdge удаляет ребро и восстанавливается undo', () => {
    const state = run(baseState(), { type: 'removeEdge', id: 'e2' });
    expect(state.graph.edges.map((item) => item.id)).toEqual(['e1', 'e3']);
    const undone = run(state, { type: 'undo' });
    expect(undone.graph.edges.map((item) => item.id)).toEqual(['e1', 'e2', 'e3']);
    expect(undone.dirty).toBe(false);
    expect(graphReducer(baseState(), { type: 'removeEdge', id: 'nope' }).dirty).toBe(false);
  });
});

describe('graph/reducer — dirty, сохранение, undo/redo', () => {
  it('markSaved снимает dirty и сохраняет историю', () => {
    const edited = run(baseState(), { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'A' } });
    const saved = run(edited, { type: 'markSaved' });
    expect(saved.dirty).toBe(false);
    expect(saved.past).toHaveLength(1);
    expect(saved.graph).toEqual(edited.graph);
    expect(graphReducer(saved, { type: 'markSaved' })).toBe(saved);
  });

  it('undo до сохранённого состояния снимает dirty, redo возвращает dirty', () => {
    const saved = run(
      baseState(),
      { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'A' } },
      { type: 'markSaved' },
    );
    const edited = run(saved, { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'B' } });
    expect(edited.dirty).toBe(true);
    const undone = run(edited, { type: 'undo' });
    expect(nodeById(undone, 'llm1')?.data).toMatchObject({ prompt: 'A' });
    expect(undone.dirty).toBe(false);
    const redone = run(undone, { type: 'redo' });
    expect(nodeById(redone, 'llm1')?.data).toMatchObject({ prompt: 'B' });
    expect(redone.dirty).toBe(true);
  });

  it('undo за пределы сохранения делает dirty истинным (содержимое отличается от сохранённого)', () => {
    const initial = baseState();
    const saved = run(
      initial,
      { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'A' } },
      { type: 'markSaved' },
    );
    const back = run(saved, { type: 'undo' });
    expect(nodeById(back, 'llm1')?.data).toMatchObject({ prompt: 'p' });
    expect(back.dirty).toBe(true);
    expect(back.future).toHaveLength(1);
    const forward = run(back, { type: 'redo' });
    expect(forward.dirty).toBe(false);
    expect(deepEqual(forward.graph, saved.savedGraph)).toBe(true);
  });

  it('новое действие после undo очищает redo-стек', () => {
    const state = run(
      baseState(),
      { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'A' } },
      { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'B' } },
      { type: 'undo' },
    );
    expect(state.future).toHaveLength(1);
    const next = run(state, { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'C' } });
    expect(next.future).toEqual([]);
    expect(nodeById(next, 'llm1')?.data).toMatchObject({ prompt: 'C' });
  });

  it('undo/redo на пустой истории — no-op', () => {
    const state = baseState();
    expect(graphReducer(state, { type: 'undo' })).toBe(state);
    expect(graphReducer(state, { type: 'redo' })).toBe(state);
  });

  it('undo и redo взаимно обратны на серии разных операций', () => {
    const initial = baseState();
    const final = run(
      initial,
      { type: 'addNode', node: node('n1', 'memory', { key: 'k' }, { x: 50, y: 50 }) },
      { type: 'addEdge', edge: edge('e10', 'llm1', 'n1') },
      { type: 'updateNodeData', id: 'n1', patch: { operation: 'write' } },
      { type: 'updateNodePosition', id: 'n1', position: { x: 70, y: 70 } },
      { type: 'removeEdge', id: 'e3' },
      { type: 'removeNode', id: 'helper' },
    );
    expect(final.past).toHaveLength(6);
    let back = final;
    for (let i = 0; i < 6; i += 1) back = run(back, { type: 'undo' });
    expect(deepEqual(back.graph, initial.graph)).toBe(true);
    expect(back.dirty).toBe(false);
    expect(back.past).toHaveLength(0);
    let forward = back;
    for (let i = 0; i < 6; i += 1) forward = run(forward, { type: 'redo' });
    expect(deepEqual(forward.graph, final.graph)).toBe(true);
    expect(forward.dirty).toBe(true);
    expect(forward.future).toHaveLength(0);
  });

  it('история выдерживает серию больше 50 шагов: 60 правок отменяются и повторяются', () => {
    expect(HISTORY_LIMIT).toBeGreaterThanOrEqual(50);
    expect(HISTORY_LIMIT).toBe(100);
    const initial = baseState();
    let state = initial;
    for (let i = 1; i <= 60; i += 1) {
      state = run(state, { type: 'updateNodeData', id: 'llm1', patch: { prompt: `p${i}` } });
    }
    expect(state.past).toHaveLength(60);
    expect(nodeById(state, 'llm1')?.data).toMatchObject({ prompt: 'p60' });
    let back = state;
    for (let i = 0; i < 60; i += 1) back = run(back, { type: 'undo' });
    expect(nodeById(back, 'llm1')?.data).toMatchObject({ prompt: 'p' });
    expect(deepEqual(back.graph, initial.graph)).toBe(true);
    expect(back.dirty).toBe(false);
    expect(back.past).toHaveLength(0);
    expect(back.future).toHaveLength(60);
    let forward = back;
    for (let i = 0; i < 60; i += 1) forward = run(forward, { type: 'redo' });
    expect(nodeById(forward, 'llm1')?.data).toMatchObject({ prompt: 'p60' });
    expect(forward.dirty).toBe(true);
    expect(forward.future).toHaveLength(0);
  });

  it('переполнение истории: хранится ровно HISTORY_LIMIT шагов, самые старые отбрасываются', () => {
    const extra = 5;
    let state = baseState();
    for (let i = 1; i <= HISTORY_LIMIT + extra; i += 1) {
      state = run(state, { type: 'updateNodeData', id: 'llm1', patch: { prompt: `p${i}` } });
    }
    expect(state.past).toHaveLength(HISTORY_LIMIT);
    let back = state;
    for (let i = 0; i < HISTORY_LIMIT; i += 1) back = run(back, { type: 'undo' });
    // откатиться дальше шага 5 уже нельзя — остался снимок после 5-й правки
    expect(nodeById(back, 'llm1')?.data).toMatchObject({ prompt: `p${extra}` });
    expect(back.past).toHaveLength(0);
    expect(back.dirty).toBe(true);
    expect(graphReducer(back, { type: 'undo' })).toBe(back);
  });

  it('replaceGraph загружает новый граф, очищает историю и сбрасывает dirty', () => {
    const dirty = run(
      baseState(),
      { type: 'updateNodeData', id: 'llm1', patch: { prompt: 'A' } },
      { type: 'undo' },
      { type: 'redo' },
    );
    const nextGraph: GraphJson = {
      ...createEmptyGraph('Новый'),
      id: '77',
      mode: 'agent',
      nodes: [node('s', 'start'), node('l', 'llm', { model: 'x', prompt: 'y', tools: [] })],
      edges: [edge('e1', 's', 'l')],
    };
    const replaced = graphReducer(dirty, { type: 'replaceGraph', graph: nextGraph });
    expect(replaced.dirty).toBe(false);
    expect(replaced.past).toEqual([]);
    expect(replaced.future).toEqual([]);
    expect(replaced.graph.name).toBe('Новый');
    expect(replaced.graph.id).toBe('77');
    expect(replaced.graph.mode).toBe('agent');
    expect(deepEqual(replaced.graph, replaced.savedGraph)).toBe(true);
  });

  it('deepEqual не зависит от порядка ключей и считает undefined отсутствующим ключом', () => {
    expect(deepEqual({ a: 1, b: { c: [1, 2] } }, { b: { c: [1, 2] }, a: 1 })).toBe(true);
    expect(deepEqual({ a: 1, b: undefined }, { a: 1 })).toBe(true);
    expect(deepEqual({ a: 1 }, { a: 2 })).toBe(false);
    expect(deepEqual([1, 2], [1, 2, 3])).toBe(false);
    expect(deepEqual(null, {})).toBe(false);
  });
});
