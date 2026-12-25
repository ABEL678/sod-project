/**
 * Чистый reducer-хранилище графа ИИ-агента (волна 7, шаг 7.2).
 *
 * Состояние: `{ graph, savedGraph, dirty, past, future }`.
 * - `graph` — текущий граф в редакторном представлении (у узлов есть position);
 * - `savedGraph` — снимок последнего сохранённого/загруженного графа;
 * - `dirty = !deepEqual(graph, savedGraph)` — флаг несохранённых изменений,
 *   поэтому undo/redo, вернувшие содержимое к сохранённому, снимают флаг;
 * - `past` / `future` — стеки отмены/повтора (снимки графа), не более
 *   `HISTORY_LIMIT` = 100 шагов (требование — не менее 50).
 *
 * Семантика действий:
 * - `addNode` — добавляет узел; повторный id игнорируется (состояние то же);
 * - `updateNodeData` — поверхностно сливает patch в data узла;
 * - `updateNodePosition` — меняет координаты узла;
 * - `removeNode` — удаляет узел И ВСЕ ИНЦИДЕНТНЫЕ РЁБРА (source или target);
 *   `undo` возвращает узел вместе с этими рёбрами (снимок);
 * - `addEdge` — добавляет ребро; дубль id или ссылка на несуществующий
 *   узел игнорируются. Петля (source === target) на уровне reducer
 *   допустима: её запрещает UI-соединение (шаг 7.5) и валидатор графа;
 * - `updateEdge` — меняет source/target/condition/label; новые концы должны
 *   существовать, иначе состояние не меняется;
 * - `removeEdge` — удаляет ребро по id;
 * - `replaceGraph` — загружает другой граф (новая версия/импорт): история
 *   очищается, dirty = false;
 * - `restoreDraft` — подставляет черновик из localStorage (шаг 7.7):
 *   savedGraph остаётся сохранённым графом, dirty пересчитывается (обычно true),
 *   история очищается;
 * - `markSaved` — запоминает текущий граф как сохранённый (dirty = false),
 *   история отмены/повтора сохраняется;
 * - `undo` / `redo` — переход по истории; пустая история — состояние то же.
 *
 * Любое изменяющее действие, не изменившее граф (no-op), не пишет шаг в
 * историю и возвращает исходный state. Входные объекты не мутируются.
 */

import { createEmptyGraph, toEditorGraph } from './defaults';
import type {
  EditorGraphJson,
  EditorGraphNode,
  GraphEdge,
  GraphJson,
  Position,
} from './types';

/** Максимум шагов отмены/повтора (требование tasks.md 7.2 — не менее 50). */
export const HISTORY_LIMIT = 100;

export interface GraphState {
  graph: EditorGraphJson;
  savedGraph: EditorGraphJson;
  dirty: boolean;
  past: EditorGraphJson[];
  future: EditorGraphJson[];
}

/** Изменяемые поля ребра (id не меняется). */
export type GraphEdgePatch = Partial<Pick<GraphEdge, 'source' | 'target' | 'condition' | 'label'>>;

export type GraphAction =
  | { type: 'addNode'; node: EditorGraphNode }
  | { type: 'updateNodeData'; id: string; patch: Record<string, unknown> }
  | { type: 'updateNodePosition'; id: string; position: Position }
  | { type: 'removeNode'; id: string }
  | { type: 'addEdge'; edge: GraphEdge }
  | { type: 'updateEdge'; id: string; patch: GraphEdgePatch }
  | { type: 'removeEdge'; id: string }
  | { type: 'replaceGraph'; graph: GraphJson | EditorGraphJson }
  | { type: 'restoreDraft'; graph: GraphJson | EditorGraphJson }
  | { type: 'markSaved' }
  | { type: 'undo' }
  | { type: 'redo' };

/** Структурное равенство JSON-значений (порядок ключей не важен; undefined = отсутствие). */
export function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) {
    return false;
  }
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((item, index) => deepEqual(item, b[index]));
  }
  const left = a as Record<string, unknown>;
  const right = b as Record<string, unknown>;
  const leftKeys = Object.keys(left).filter((key) => left[key] !== undefined);
  const rightKeys = Object.keys(right).filter((key) => right[key] !== undefined);
  if (leftKeys.length !== rightKeys.length) return false;
  return leftKeys.every(
    (key) =>
      Object.prototype.hasOwnProperty.call(right, key) && deepEqual(left[key], right[key]),
  );
}

/** Начальное состояние: граф загружен, история пуста, dirty = false. */
export function createGraphState(graph?: GraphJson | EditorGraphJson | null): GraphState {
  const editorGraph = toEditorGraph(graph ?? createEmptyGraph());
  return {
    graph: editorGraph,
    savedGraph: structuredClone(editorGraph),
    dirty: false,
    past: [],
    future: [],
  };
}

function commit(state: GraphState, nextGraph: EditorGraphJson): GraphState {
  if (deepEqual(nextGraph, state.graph)) return state;
  const past = [...state.past, state.graph].slice(-HISTORY_LIMIT);
  return {
    graph: nextGraph,
    savedGraph: state.savedGraph,
    dirty: !deepEqual(nextGraph, state.savedGraph),
    past,
    future: [],
  };
}

function hasNode(graph: EditorGraphJson, id: string): boolean {
  return graph.nodes.some((node) => node.id === id);
}

function mapNode(
  graph: EditorGraphJson,
  id: string,
  transform: (node: EditorGraphNode) => EditorGraphNode,
): EditorGraphJson {
  let changed = false;
  const nodes = graph.nodes.map((node) => {
    if (node.id !== id) return node;
    changed = true;
    return transform(node);
  });
  return changed ? { ...graph, nodes } : graph;
}

function applyUpdateNodeData(
  state: GraphState,
  id: string,
  patch: Record<string, unknown>,
): GraphState {
  const graph = mapNode(state.graph, id, (node) => ({
    ...node,
    data: { ...node.data, ...patch },
  }) as EditorGraphNode);
  return graph === state.graph ? state : commit(state, graph);
}

function applyUpdateNodePosition(state: GraphState, id: string, position: Position): GraphState {
  const graph = mapNode(state.graph, id, (node) => ({
    ...node,
    position: { x: position.x, y: position.y },
  }) as EditorGraphNode);
  return graph === state.graph ? state : commit(state, graph);
}

function applyAddNode(state: GraphState, node: EditorGraphNode): GraphState {
  if (hasNode(state.graph, node.id)) return state;
  const copy = structuredClone(node);
  return commit(state, { ...state.graph, nodes: [...state.graph.nodes, copy] });
}

function applyRemoveNode(state: GraphState, id: string): GraphState {
  if (!hasNode(state.graph, id)) return state;
  const nodes = state.graph.nodes.filter((node) => node.id !== id);
  const edges = state.graph.edges.filter((edge) => edge.source !== id && edge.target !== id);
  return commit(state, { ...state.graph, nodes, edges });
}

function applyAddEdge(state: GraphState, edge: GraphEdge): GraphState {
  if (state.graph.edges.some((item) => item.id === edge.id)) return state;
  if (!hasNode(state.graph, edge.source) || !hasNode(state.graph, edge.target)) return state;
  return commit(state, { ...state.graph, edges: [...state.graph.edges, { ...edge }] });
}

function applyUpdateEdge(state: GraphState, id: string, patch: GraphEdgePatch): GraphState {
  const index = state.graph.edges.findIndex((edge) => edge.id === id);
  if (index < 0) return state;
  const current = state.graph.edges[index];
  const updated: GraphEdge = { ...current, ...patch };
  if (!hasNode(state.graph, updated.source) || !hasNode(state.graph, updated.target)) {
    return state;
  }
  const edges = state.graph.edges.map((edge, i) => (i === index ? updated : edge));
  return commit(state, { ...state.graph, edges });
}

function applyRemoveEdge(state: GraphState, id: string): GraphState {
  if (!state.graph.edges.some((edge) => edge.id === id)) return state;
  return commit(state, {
    ...state.graph,
    edges: state.graph.edges.filter((edge) => edge.id !== id),
  });
}

function applyUndo(state: GraphState): GraphState {
  if (state.past.length === 0) return state;
  const previous = state.past[state.past.length - 1];
  const past = state.past.slice(0, -1);
  const future = [state.graph, ...state.future].slice(0, HISTORY_LIMIT);
  return {
    graph: previous,
    savedGraph: state.savedGraph,
    dirty: !deepEqual(previous, state.savedGraph),
    past,
    future,
  };
}

function applyRedo(state: GraphState): GraphState {
  if (state.future.length === 0) return state;
  const [next, ...rest] = state.future;
  const past = [...state.past, state.graph].slice(-HISTORY_LIMIT);
  return {
    graph: next,
    savedGraph: state.savedGraph,
    dirty: !deepEqual(next, state.savedGraph),
    past,
    future: rest,
  };
}

/** Чистый reducer: возвращает новое состояние либо тот же объект при no-op. */
export function graphReducer(state: GraphState, action: GraphAction): GraphState {
  switch (action.type) {
    case 'addNode':
      return applyAddNode(state, action.node);
    case 'updateNodeData':
      return applyUpdateNodeData(state, action.id, action.patch);
    case 'updateNodePosition':
      return applyUpdateNodePosition(state, action.id, action.position);
    case 'removeNode':
      return applyRemoveNode(state, action.id);
    case 'addEdge':
      return applyAddEdge(state, action.edge);
    case 'updateEdge':
      return applyUpdateEdge(state, action.id, action.patch);
    case 'removeEdge':
      return applyRemoveEdge(state, action.id);
    case 'replaceGraph':
      return createGraphState(action.graph);
    case 'restoreDraft': {
      const restored = toEditorGraph(action.graph);
      if (deepEqual(restored, state.graph)) {
        return { ...state, dirty: !deepEqual(restored, state.savedGraph) };
      }
      return {
        graph: restored,
        savedGraph: state.savedGraph,
        dirty: !deepEqual(restored, state.savedGraph),
        past: [],
        future: [],
      };
    }
    case 'markSaved': {
      if (!state.dirty) return state;
      return { ...state, savedGraph: structuredClone(state.graph), dirty: false };
    }
    case 'undo':
      return applyUndo(state);
    case 'redo':
      return applyRedo(state);
    default:
      return state;
  }
}

export function canUndo(state: GraphState): boolean {
  return state.past.length > 0;
}

export function canRedo(state: GraphState): boolean {
  return state.future.length > 0;
}
