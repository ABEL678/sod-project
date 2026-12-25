/**
 * Фабрика узлов для палитры (волна 7, шаг 7.4).
 * id уникален относительно существующих узлов; data — значения по умолчанию из
 * NODE_TYPE_DEFAULTS (defaults.ts), синхронные с NODE_TYPE_DEFAULTS доменной схемы.
 */

import { NODE_TYPE_DEFAULTS } from './defaults';
import type { EditorGraphNode, NodeType, Position } from './types';

/** Префиксы id узлов по типу (человекочитаемые и стабильные). */
export const NODE_ID_PREFIX: Record<NodeType, string> = {
  start: 'start',
  llm: 'llm',
  tool: 'tool',
  router: 'router',
  memory: 'memory',
  guardrail: 'guardrail',
  'human-in-the-loop': 'hitl',
  end: 'end',
};

/** MIME-тип переноса узла из палитры на холст. */
export const NODE_DRAG_MIME = 'application/x-agent-builder-node';

/** Смещение точки сброса к центру узла (курсор попадает в центр карточки). */
export const NODE_DROP_OFFSET = { x: 90, y: 24 } as const;

/** Следующий свободный id узла данного типа: `<prefix>_1`, `<prefix>_2`, ... */
export function nextNodeId(nodes: readonly { id: string }[], type: NodeType): string {
  const ids = new Set(nodes.map((node) => node.id));
  const prefix = NODE_ID_PREFIX[type];
  let n = 1;
  while (ids.has(`${prefix}_${n}`)) n += 1;
  return `${prefix}_${n}`;
}

/** Значения data по умолчанию для типа узла (копия, чтобы не мутировать константы). */
export function defaultNodeData(type: NodeType): Record<string, unknown> {
  const table = NODE_TYPE_DEFAULTS as Record<string, Readonly<Record<string, unknown>>>;
  return table[type] ? structuredClone(table[type]) as Record<string, unknown> : {};
}

/** Создаёт узел типа type в позиции position с уникальным id. */
export function createNode(
  type: NodeType,
  position: Position,
  existing: readonly { id: string }[],
): EditorGraphNode {
  return {
    id: nextNodeId(existing, type),
    type,
    data: defaultNodeData(type),
    position: { x: Math.round(position.x), y: Math.round(position.y) },
  } as EditorGraphNode;
}
