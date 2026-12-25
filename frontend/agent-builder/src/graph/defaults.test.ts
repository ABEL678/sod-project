import { describe, expect, it } from 'vitest';
import { GRAPH_MODES, NODE_TYPES } from '../schema/constants';
import {
  AUTO_LAYOUT,
  DEFAULT_GRAPH_SETTINGS,
  LIMIT_DEFAULTS,
  NODE_TYPE_DEFAULTS,
  autoPosition,
  createEmptyGraph,
  toEditorGraph,
} from './defaults';
import type { EditorGraphNode, GraphEdge, GraphJson } from './types';

function allTypesGraph(): GraphJson {
  const nodes = NODE_TYPES.map((type, index) => ({
    id: `n_${index}`,
    type,
    data: {},
    position: { x: index * 10, y: index * 5 },
  })) as GraphJson['nodes'];
  const edges: GraphEdge[] = [
    { id: 'e1', source: 'n_0', target: 'n_1', condition: null, label: null },
  ];
  return {
    schema_version: 1,
    id: null,
    name: 'Все типы',
    mode: 'multi-agent',
    nodes,
    edges,
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

describe('graph/defaults — соответствие доменной схеме', () => {
  it('LIMIT_DEFAULTS совпадает с LIMIT_DEFAULTS из graph_schema.py', () => {
    expect(LIMIT_DEFAULTS).toEqual({
      max_steps: 20,
      max_tokens: 100_000,
      timeout_ms: 60_000,
      retries: 1,
      max_handoffs: 5,
    });
  });

  it('DEFAULT_GRAPH_SETTINGS содержит все SETTINGS_KEYS нормализованного графа', () => {
    expect(Object.keys(DEFAULT_GRAPH_SETTINGS).sort()).toEqual(
      ['max_cost', 'max_handoffs', 'max_steps', 'max_tokens', 'retries', 'stop_rule', 'timeout_ms'],
    );
    expect(DEFAULT_GRAPH_SETTINGS.max_cost).toBeNull();
    expect(DEFAULT_GRAPH_SETTINGS.stop_rule).toBeNull();
    for (const key of ['max_steps', 'max_tokens', 'timeout_ms', 'retries', 'max_handoffs'] as const) {
      expect(DEFAULT_GRAPH_SETTINGS[key]).toBe(LIMIT_DEFAULTS[key]);
    }
  });

  it('NODE_TYPE_DEFAULTS совпадает с NODE_TYPE_DEFAULTS из graph_schema.py', () => {
    expect(NODE_TYPE_DEFAULTS).toEqual({
      tool: { dangerous: false, requires_approval: false, idempotent: false },
      memory: { operation: 'read' },
      guardrail: { stage: 'input', action: 'block' },
    });
  });

  it('createEmptyGraph возвращает schema_version 1, workflow и свежие settings', () => {
    const first = createEmptyGraph('A');
    const second = createEmptyGraph();
    expect(first).toEqual({
      schema_version: 1,
      id: null,
      name: 'A',
      mode: 'workflow',
      nodes: [],
      edges: [],
      settings: { ...DEFAULT_GRAPH_SETTINGS },
    });
    expect(second.name).toBe('');
    expect(first.settings).not.toBe(second.settings);
  });

  it('типы описывают все 8 типов узлов и 3 режима графа', () => {
    expect(NODE_TYPES).toHaveLength(8);
    expect([...GRAPH_MODES]).toEqual(['workflow', 'agent', 'multi-agent']);
    const graph = allTypesGraph();
    expect(graph.nodes.map((item) => item.type)).toEqual([...NODE_TYPES]);
    expect(graph.mode).toBe('multi-agent');
    const editorNodes: EditorGraphNode[] = toEditorGraph(graph).nodes;
    expect(editorNodes).toHaveLength(8);
  });
});

describe('graph/defaults — toEditorGraph', () => {
  it('сохраняет существующие координаты и data без изменений', () => {
    const graph = allTypesGraph();
    const editor = toEditorGraph(graph);
    expect(editor.nodes.map((item) => item.position)).toEqual(
      graph.nodes.map((item) => item.position),
    );
    expect(editor).toEqual(graph);
  });

  it('узлам без position назначает позиции по сетке AUTO_LAYOUT', () => {
    const graph: GraphJson = {
      ...createEmptyGraph('Сетка'),
      nodes: [
        { id: 'a', type: 'start', data: {} },
        { id: 'b', type: 'llm', data: { model: 'm', prompt: 'p' } },
        { id: 'c', type: 'end', data: {}, position: { x: 7, y: 8 } },
        { id: 'd', type: 'end', data: {} },
      ],
    };
    const editor = toEditorGraph(graph);
    expect(editor.nodes[0].position).toEqual({
      x: AUTO_LAYOUT.originX,
      y: AUTO_LAYOUT.originY,
    });
    expect(editor.nodes[1].position).toEqual(autoPosition(1));
    expect(editor.nodes[2].position).toEqual({ x: 7, y: 8 });
    expect(editor.nodes[3].position).toEqual(autoPosition(3));
    // исходник не мутирован
    expect(graph.nodes[0].position).toBeUndefined();
  });

  it('autoPosition раскладывает по columns колонок с шагом columnGap', () => {
    const columns = AUTO_LAYOUT.columns;
    const nextRow = autoPosition(columns);
    expect(nextRow.x).toBe(AUTO_LAYOUT.originX);
    expect(nextRow.y).toBe(AUTO_LAYOUT.originY + AUTO_LAYOUT.rowGap);
    expect(autoPosition(1).x - autoPosition(0).x).toBe(AUTO_LAYOUT.columnGap);
  });

  it('редакторный граф — глубокая копия: правка результата не меняет исходник', () => {
    const graph = allTypesGraph();
    const editor = toEditorGraph(graph);
    const llm = editor.nodes[1];
    (llm.data as Record<string, unknown>).model = 'изменено';
    expect(graph.nodes[1].data).toEqual({});
  });
});
