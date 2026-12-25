import { describe, expect, it } from 'vitest';
import {
  declaredHandoffs,
  findHandoffDeclaration,
  formatHandoffsText,
  handoffHandleId,
  parseHandoffDeclaration,
  parseHandoffHandleId,
  parseHandoffsText,
} from './handoffs';
import {
  createEdgeFromConnection,
  reconnectEdgeLogic,
  updateEdgeFields,
  validateConnection,
} from './edges';
import { DEFAULT_GRAPH_SETTINGS, toEditorGraph } from './defaults';
import { localValidateGraph } from './localValidation';
import { createGraphState, deepEqual, graphReducer } from './reducer';
import type { EditorGraphJson, GraphEdge, GraphJson, GraphMode } from './types';

function multiGraph(): EditorGraphJson {
  return {
    schema_version: 1,
    id: null,
    name: 'Multi-agent',
    mode: 'multi-agent',
    nodes: [
      { id: 'start_1', type: 'start', data: {}, position: { x: 0, y: 0 } },
      {
        id: 'researcher',
        type: 'llm',
        data: {
          model: 'm',
          prompt: 'Исследуй',
          handoffs: [{ target: 'writer', port: 'review', label: 'Черновик' }],
        },
        position: { x: 300, y: 0 },
      },
      {
        id: 'writer',
        type: 'llm',
        data: { model: 'm', prompt: 'Напиши', handoffs: [{ target: 'researcher', port: 'draft' }] },
        position: { x: 600, y: 0 },
      },
      { id: 'end_1', type: 'end', data: {}, position: { x: 900, y: 0 } },
    ],
    edges: [
      { id: 'edge_1', source: 'start_1', target: 'researcher', condition: null, label: null },
      { id: 'edge_2', source: 'researcher', target: 'writer', condition: null, label: null },
      { id: 'edge_3', source: 'writer', target: 'end_1', condition: null, label: null },
    ],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function withEditorAgent(graph: EditorGraphJson): EditorGraphJson {
  const copy = structuredClone(graph);
  copy.nodes.push({
    id: 'editor',
    type: 'llm',
    data: { model: 'm', prompt: 'Отредактируй', handoffs: [] },
    position: { x: 600, y: 200 },
  });
  return copy;
}

const MODE: { mode: GraphMode } = { mode: 'multi-agent' };

describe('handoffs: разбор объявлений и портов', () => {
  it('parseHandoffDeclaration: строка, объект target/to, битые элементы', () => {
    expect(parseHandoffDeclaration(' writer ')).toEqual({ target: 'writer', port: null, label: null });
    expect(parseHandoffDeclaration({ target: 'writer', port: ' review ', label: ' Черновик ' })).toEqual({
      target: 'writer',
      port: 'review',
      label: 'Черновик',
    });
    expect(parseHandoffDeclaration({ to: 'writer', port: 'review' })).toEqual({
      target: 'writer',
      port: 'review',
      label: null,
    });
    expect(parseHandoffDeclaration('')).toBeNull();
    expect(parseHandoffDeclaration(42)).toBeNull();
    expect(parseHandoffDeclaration({})).toBeNull();
    expect(parseHandoffDeclaration({ target: '   ' })).toBeNull();
  });

  it('declaredHandoffs: пропускает битые, убирает дубли target+port, различает порты', () => {
    const data = {
      handoffs: [
        'writer',
        { target: 'writer', port: 'draft' },
        { target: 'writer', port: 'draft', label: 'дубль' },
        null,
        { port: 'x' },
        42,
        { target: 'editor', port: '' },
      ],
    };
    expect(declaredHandoffs(data)).toEqual([
      { target: 'writer', port: null, label: null },
      { target: 'writer', port: 'draft', label: null },
      { target: 'editor', port: null, label: null },
    ]);
    expect(declaredHandoffs({})).toEqual([]);
    expect(declaredHandoffs(undefined)).toEqual([]);
    expect(findHandoffDeclaration(data, 'editor')?.target).toBe('editor');
    expect(findHandoffDeclaration(data, 'нет')).toBeNull();
  });

  it('id handoff-ручки кодирует target и port и обратимо декодируется', () => {
    expect(handoffHandleId({ target: 'writer', port: 'review' })).toBe('handoff:writer:review');
    expect(handoffHandleId({ target: 'writer', port: null })).toBe('handoff:writer:');
    for (const declaration of [
      { target: 'writer', port: 'review' },
      { target: 'writer', port: null },
      { target: 'agent:1', port: 'порт 1' },
      { target: 'a/b', port: 'c/d' },
    ]) {
      expect(parseHandoffHandleId(handoffHandleId(declaration))).toEqual(declaration);
    }
    expect(parseHandoffHandleId('out')).toBeNull();
    expect(parseHandoffHandleId('handoff')).toBeNull();
    expect(parseHandoffHandleId('handoff:writer')).toBeNull();
    expect(parseHandoffHandleId(null)).toBeNull();
  });

  it('текст инспектора: получатель | порт | подпись | условие — round-trip', () => {
    const items = ['writer', { target: 'reviewer', port: 'review', label: 'Черновик', condition: 'score > 0.5' }];
    const text = formatHandoffsText(items);
    expect(text).toBe('writer\nreviewer | review | Черновик | score > 0.5');
    const parsed = parseHandoffsText(text);
    expect(parsed).toEqual([
      { target: 'writer' },
      { target: 'reviewer', port: 'review', label: 'Черновик', condition: 'score > 0.5' },
    ]);
    expect(parseHandoffsText(formatHandoffsText(parsed))).toEqual(parsed);
    expect(parseHandoffsText('\n  \n')).toEqual([]);
    expect(formatHandoffsText(undefined)).toBe('');
  });
});

describe('handoff-связи в multi-agent: только объявленные порты', () => {
  it('связь по объявленной handoff-ручке разрешена и создаёт ребро', () => {
    const graph = multiGraph();
    const connection = {
      source: 'researcher',
      target: 'writer',
      sourceHandle: 'handoff:writer:review',
      targetHandle: 'in',
    };
    const edges = graph.edges.filter((edge) => edge.id !== 'edge_2');
    expect(validateConnection(graph.nodes, edges, connection, MODE)).toEqual({ ok: true });
    const result = createEdgeFromConnection(graph.nodes, edges, connection, MODE);
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.edge).toMatchObject({ source: 'researcher', target: 'writer' });
      expect(result.edge.id).toBe('edge_2');
    }
  });

  it('связь по ручке out к объявленному получателю разрешена', () => {
    const graph = multiGraph();
    const edges = graph.edges.filter((edge) => edge.id !== 'edge_2');
    const result = createEdgeFromConnection(
      graph.nodes,
      edges,
      { source: 'researcher', target: 'writer', sourceHandle: 'out', targetHandle: 'in' },
      MODE,
    );
    expect(result.ok).toBe(true);
  });

  it('необъявленный получатель — отказ handoff_not_declared с причиной', () => {
    const graph = withEditorAgent(multiGraph());
    const result = createEdgeFromConnection(
      graph.nodes,
      graph.edges,
      { source: 'researcher', target: 'editor', sourceHandle: 'out', targetHandle: 'in' },
      MODE,
    );
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe('handoff_not_declared');
      expect(result.message).toContain('researcher');
      expect(result.message).toContain('editor');
      expect(result.message).toContain('data.handoffs');
    }
  });

  it('необъявленный порт к объявленному получателю — handoff_not_declared', () => {
    const graph = multiGraph();
    const result = validateConnection(
      graph.nodes,
      graph.edges,
      { source: 'researcher', target: 'writer', sourceHandle: 'handoff:writer:approve', targetHandle: 'in' },
      MODE,
    );
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe('handoff_not_declared');
      expect(result.message).toContain('approve');
    }
  });

  it('порт другого агента — handoff_port_mismatch', () => {
    const graph = multiGraph();
    const result = validateConnection(
      graph.nodes,
      graph.edges,
      { source: 'researcher', target: 'writer', sourceHandle: 'handoff:editor:review', targetHandle: 'in' },
      MODE,
    );
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.code).toBe('handoff_port_mismatch');
      expect(result.message).toContain('editor');
      expect(result.message).toContain('writer');
    }
  });

  it('порт handoff к не-агенту — handoff_to_non_agent', () => {
    const graph = multiGraph();
    const result = validateConnection(
      graph.nodes,
      graph.edges,
      { source: 'researcher', target: 'end_1', sourceHandle: 'handoff:writer:review', targetHandle: 'in' },
      MODE,
    );
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.code).toBe('handoff_to_non_agent');
  });

  it('обычные связи multi-agent (start → агент, агент → end по out) разрешены', () => {
    const graph = multiGraph();
    expect(
      validateConnection(
        graph.nodes,
        [],
        { source: 'start_1', target: 'researcher', sourceHandle: 'out', targetHandle: 'in' },
        MODE,
      ).ok,
    ).toBe(true);
    expect(
      validateConnection(
        graph.nodes,
        [],
        { source: 'researcher', target: 'end_1', sourceHandle: 'out', targetHandle: 'in' },
        MODE,
      ).ok,
    ).toBe(true);
  });

  it('вне multi-agent связи llm → llm проверяются по-прежнему (без handoff-правил)', () => {
    const graph = withEditorAgent(multiGraph());
    expect(
      validateConnection(graph.nodes, graph.edges, {
        source: 'researcher',
        target: 'editor',
        sourceHandle: 'out',
        targetHandle: 'in',
      }).ok,
    ).toBe(true);
    expect(
      validateConnection(
        graph.nodes,
        graph.edges,
        { source: 'researcher', target: 'writer', sourceHandle: 'handoff:writer:review', targetHandle: 'in' },
        { mode: 'workflow' },
      ),
    ).toMatchObject({ ok: false, code: 'invalid_source_port' });
  });

  it('reconnect: перенос ребра на необъявленного получателя отклоняется', () => {
    const graph = withEditorAgent(multiGraph());
    const edges = graph.edges.filter((edge) => edge.id !== 'edge_2');
    const bad = reconnectEdgeLogic(
      graph.nodes,
      edges,
      'edge_1',
      { source: 'researcher', target: 'editor', sourceHandle: 'out', targetHandle: 'in' },
      MODE,
    );
    expect(bad).toMatchObject({ ok: false, code: 'handoff_not_declared' });
    const good = reconnectEdgeLogic(
      graph.nodes,
      edges,
      'edge_1',
      { source: 'researcher', target: 'writer', sourceHandle: 'handoff:writer:review', targetHandle: 'in' },
      MODE,
    );
    expect(good.ok).toBe(true);
    if (good.ok) expect(good.edge.target).toBe('writer');
  });

  it('updateEdgeFields: метка объявленной handoff-связи обновляется, необъявленной — отказ', () => {
    const graph = multiGraph();
    const ok = updateEdgeFields(graph.nodes, graph.edges, 'edge_2', { label: 'Передача черновика' }, MODE);
    expect(ok.ok).toBe(true);
    const badGraph = structuredClone(graph);
    const badEdge: GraphEdge = {
      id: 'edge_4',
      source: 'researcher',
      target: 'writer',
      condition: null,
      label: null,
    };
    badGraph.nodes.push({
      id: 'editor',
      type: 'llm',
      data: { model: 'm', prompt: 'p', handoffs: [] },
      position: { x: 0, y: 0 },
    });
    badGraph.edges.push({ ...badEdge, target: 'editor' });
    const bad = updateEdgeFields(badGraph.nodes, badGraph.edges, 'edge_4', { label: 'x' }, MODE);
    expect(bad).toMatchObject({ ok: false, code: 'handoff_not_declared' });
  });
});

describe('localValidateGraph multi-agent: handoffs и handoff-связи', () => {
  it('корректный multi-agent граф без замечаний', () => {
    expect(localValidateGraph(multiGraph())).toEqual([]);
  });

  it('у llm в multi-agent без списка handoffs — missing_required_field data.handoffs', () => {
    const graph = multiGraph();
    const researcher = graph.nodes.find((node) => node.id === 'researcher');
    delete (researcher?.data as Record<string, unknown>).handoffs;
    const issues = localValidateGraph(graph);
    expect(issues).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          code: 'missing_required_field',
          node_id: 'researcher',
          path: 'data.handoffs',
          severity: 'error',
        }),
      ]),
    );
  });

  it('битый элемент и несуществующий target — invalid_handoff с путями как у сервера', () => {
    const graph = multiGraph();
    const researcher = graph.nodes.find((node) => node.id === 'researcher');
    (researcher!.data as Record<string, unknown>).handoffs = [42, { target: 'ghost', port: 'x' }];
    const issues = localValidateGraph(graph);
    expect(issues).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ code: 'invalid_handoff', path: 'data.handoffs[0]' }),
        expect.objectContaining({
          code: 'invalid_handoff',
          path: 'data.handoffs[1].target',
          node_id: 'researcher',
        }),
      ]),
    );
    expect(issues[1].message).toContain('ghost');
  });

  it('ребро агент → агент без объявления получателя — ошибка handoff_not_declared', () => {
    const graph = withEditorAgent(multiGraph());
    graph.edges.push({
      id: 'edge_4',
      source: 'researcher',
      target: 'editor',
      condition: null,
      label: null,
    });
    const issues = localValidateGraph(graph);
    expect(issues).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          severity: 'error',
          code: 'handoff_not_declared',
          node_id: 'researcher',
          path: 'data.handoffs',
        }),
      ]),
    );
    expect(issues.find((item) => item.code === 'handoff_not_declared')?.message).toContain('editor');
  });
});

describe('сериализация multi-agent в graph_json: round-trip', () => {
  it('handoffs хранятся в data, служебные поля редактора не попадают в JSON', () => {
    const state = createGraphState(multiGraph());
    const next = graphReducer(state, {
      type: 'updateNodeData',
      id: 'researcher',
      patch: {
        handoffs: [
          { target: 'writer', port: 'review', label: 'Черновик' },
          { target: 'writer', port: 'escalate', condition: 'score < 0.3' },
        ],
      },
    });
    expect(next.dirty).toBe(true);
    const json = JSON.stringify(next.graph);
    expect(json).not.toContain('issueLevel');
    expect(json).not.toContain('isMultiAgent');
    expect(json).not.toContain('"selected"');
    expect(json).not.toContain('handoffHandleId');

    const parsed = JSON.parse(json) as GraphJson;
    expect(deepEqual(parsed, JSON.parse(JSON.stringify(next.graph)))).toBe(true);
    const researcher = parsed.nodes.find((node) => node.id === 'researcher');
    expect((researcher?.data as Record<string, unknown>).handoffs).toEqual([
      { target: 'writer', port: 'review', label: 'Черновик' },
      { target: 'writer', port: 'escalate', condition: 'score < 0.3' },
    ]);
    expect(Object.keys(researcher ?? {}).sort()).toEqual(['data', 'id', 'position', 'type']);
    for (const node of parsed.nodes) {
      expect(Object.keys(node).sort()).toEqual(['data', 'id', 'position', 'type']);
    }

    const restored = toEditorGraph(parsed);
    expect(deepEqual(restored, next.graph)).toBe(true);
    expect(localValidateGraph(restored)).toEqual([]);

    const replaced = graphReducer(next, { type: 'replaceGraph', graph: parsed });
    expect(deepEqual(replaced.graph, next.graph)).toBe(true);
    expect(replaced.dirty).toBe(false);
  });

  it('после правки handoffs в data невалидная связь ловится локальным валидатором, JSON остаётся корректным', () => {
    const state = createGraphState(withEditorAgent(multiGraph()));
    const graph = structuredClone(state.graph);
    graph.edges.push({
      id: 'edge_4',
      source: 'researcher',
      target: 'editor',
      condition: null,
      label: null,
    });
    const next = graphReducer(state, { type: 'replaceGraph', graph });
    const parsed = JSON.parse(JSON.stringify(next.graph)) as GraphJson;
    expect(toEditorGraph(parsed).mode).toBe('multi-agent');
    const issues = localValidateGraph(toEditorGraph(parsed));
    expect(issues.some((item) => item.code === 'handoff_not_declared')).toBe(true);
  });
});
