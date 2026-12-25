/**
 * Значения по умолчанию и редакторное представление графа.
 *
 * Числа синхронизированы с `agent_builder/domain/graph_schema.py`:
 * `LIMIT_DEFAULTS`, `NODE_TYPE_DEFAULTS`, `SETTINGS_KEYS`.
 */

import type {
  EditorGraphJson,
  EditorGraphNode,
  GraphJson,
  GraphSettings,
  Position,
} from './types';

/** Лимиты графа по умолчанию (LIMIT_DEFAULTS доменной схемы). */
export const LIMIT_DEFAULTS = {
  max_steps: 20,
  max_tokens: 100_000,
  timeout_ms: 60_000,
  retries: 1,
  max_handoffs: 5,
} as const;

/** Полные settings канонического (нормализованного) графа. */
export const DEFAULT_GRAPH_SETTINGS: Readonly<GraphSettings> = {
  max_steps: LIMIT_DEFAULTS.max_steps,
  max_tokens: LIMIT_DEFAULTS.max_tokens,
  timeout_ms: LIMIT_DEFAULTS.timeout_ms,
  retries: LIMIT_DEFAULTS.retries,
  max_handoffs: LIMIT_DEFAULTS.max_handoffs,
  max_cost: null,
  stop_rule: null,
};

/** Дефолты data по типу узла (NODE_TYPE_DEFAULTS доменной схемы). */
export const NODE_TYPE_DEFAULTS = {
  tool: { dangerous: false, requires_approval: false, idempotent: false },
  memory: { operation: 'read' },
  guardrail: { stage: 'input', action: 'block' },
} as const;

/** Пустой документ графа (schema_version 1, режим workflow, полные settings). */
export function createEmptyGraph(name = ''): GraphJson {
  return {
    schema_version: 1,
    id: null,
    name,
    mode: 'workflow',
    nodes: [],
    edges: [],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

/** Параметры детерминированной раскладки узлов без координат. */
export const AUTO_LAYOUT = {
  originX: 80,
  originY: 80,
  columnGap: 280,
  rowGap: 180,
  columns: 4,
} as const;

/** Позиция узла без координат по его индексу в массиве nodes. */
export function autoPosition(index: number): Position {
  const { originX, originY, columnGap, rowGap, columns } = AUTO_LAYOUT;
  return {
    x: originX + (index % columns) * columnGap,
    y: originY + Math.floor(index / columns) * rowGap,
  };
}

/**
 * «Редакторное» представление канонического графа: глубокая копия, у всех
 * узлов есть position (существующая сохраняется, отсутствующая — по сетке).
 * Исходный документ не изменяется.
 */
export function toEditorGraph(graph: GraphJson | EditorGraphJson): EditorGraphJson {
  const copy = structuredClone(graph) as EditorGraphJson;
  const nodes = copy.nodes.map((node, index) => {
    const position =
      node.position !== undefined && node.position !== null ? node.position : autoPosition(index);
    return { ...node, position: { x: position.x, y: position.y } } as EditorGraphNode;
  });
  return { ...copy, nodes };
}
