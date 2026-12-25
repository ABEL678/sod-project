/**
 * Чистые правила связей графа (волна 7, шаг 7.5).
 *
 * Правила совместимости портов (единый источник для холста и тестов):
 * - у узла есть вход, если тип !== 'start'; у узла есть выход, если тип !== 'end';
 * - связь всегда идёт от выходного порта (`out`) к входному (`in`): источник не
 *   может быть `end`, приёмник не может быть `start`, выход→выход и вход→вход
 *   запрещены (проверяются и типы узлов, и id handle);
 * - петля (source === target) запрещена;
 * - дубль — связь с теми же source, target и нормализованными condition и label
 *   (нормализация: trim + схлопывание повторных пробелов); при переподвязке и
 *   редактировании сама изменяемая связь исключается из проверки дублей;
 * - оба конца должны существовать в графе.
 *
 * Все функции не мутируют входные данные и возвращают `{ok: true, edge}` либо
 * `{ok: false, code, message}` с понятной пользователю причиной отказа.
 */

import type { EditorGraphNode, GraphEdge, NodeType } from './types';

export const INPUT_PORT = 'in';
export const OUTPUT_PORT = 'out';

export interface ConnectionInput {
  source?: string | null;
  target?: string | null;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  condition?: string | null;
  label?: string | null;
}

export type EdgeErrorCode =
  | 'missing_node'
  | 'missing_edge'
  | 'self_loop'
  | 'source_is_end'
  | 'target_is_start'
  | 'invalid_source_port'
  | 'invalid_target_port'
  | 'duplicate_edge';

export interface EdgeError {
  ok: false;
  code: EdgeErrorCode;
  message: string;
}

export type EdgeResult = { ok: true; edge: GraphEdge } | EdgeError;

export const EDGE_ERROR_MESSAGES: Record<EdgeErrorCode, string> = {
  missing_node: 'Нельзя создать связь: один из узлов не найден.',
  missing_edge: 'Изменяемая связь не найдена в графе.',
  self_loop: 'Нельзя соединить узел с самим собой: петля не допускается.',
  source_is_end: 'Узел «Завершение» не имеет выхода — связь из него невозможна.',
  target_is_start: 'Узел «Старт» не имеет входа — связь в него невозможна.',
  invalid_source_port: 'Связь должна начинаться с выходного порта.',
  invalid_target_port: 'Связь должна заканчиваться на входном порте.',
  duplicate_edge:
    'Такая связь уже есть: источник, приёмник, метка и условие совпадают с существующей связью.',
};

function fail(code: EdgeErrorCode): EdgeError {
  return { ok: false, code, message: EDGE_ERROR_MESSAGES[code] };
}

export function hasInputPort(type: NodeType): boolean {
  return type !== 'start';
}

export function hasOutputPort(type: NodeType): boolean {
  return type !== 'end';
}

/** Нормализация текста для сравнения дублей: trim + схлопывание пробелов. */
export function normalizeEdgeText(value: string | null | undefined): string {
  return (value ?? '').trim().replace(/\s+/g, ' ');
}

/** Значение для хранения в графе: trim, пустая строка → null. */
export function cleanEdgeText(value: string | null | undefined): string | null {
  const trimmed = (value ?? '').trim();
  return trimmed === '' ? null : trimmed;
}

export function isDuplicateEdge(
  edges: readonly GraphEdge[],
  candidate: { source: string; target: string; condition?: string | null; label?: string | null },
  ignoreEdgeId?: string,
): boolean {
  const condition = normalizeEdgeText(candidate.condition);
  const label = normalizeEdgeText(candidate.label);
  return edges.some(
    (edge) =>
      edge.id !== ignoreEdgeId &&
      edge.source === candidate.source &&
      edge.target === candidate.target &&
      normalizeEdgeText(edge.condition) === condition &&
      normalizeEdgeText(edge.label) === label,
  );
}

export type ConnectionCheck = { ok: true } | EdgeError;

/** Проверяет допустимость связи (создание или переподвязка) без изменения графа. */
export function validateConnection(
  nodes: readonly Pick<EditorGraphNode, 'id' | 'type'>[],
  edges: readonly GraphEdge[],
  connection: ConnectionInput,
  options: { ignoreEdgeId?: string } = {},
): ConnectionCheck {
  const { source, target } = connection;
  if (!source || !target) return fail('missing_node');
  const sourceNode = nodes.find((node) => node.id === source);
  const targetNode = nodes.find((node) => node.id === target);
  if (!sourceNode || !targetNode) return fail('missing_node');
  if (source === target) return fail('self_loop');
  if (!hasOutputPort(sourceNode.type)) return fail('source_is_end');
  if (!hasInputPort(targetNode.type)) return fail('target_is_start');
  if ((connection.sourceHandle ?? null) !== OUTPUT_PORT) return fail('invalid_source_port');
  if ((connection.targetHandle ?? null) !== INPUT_PORT) return fail('invalid_target_port');
  if (
    isDuplicateEdge(
      edges,
      { source, target, condition: connection.condition ?? null, label: connection.label ?? null },
      options.ignoreEdgeId,
    )
  ) {
    return fail('duplicate_edge');
  }
  return { ok: true };
}

/** Следующий свободный id ребра: edge_1, edge_2, ... (не конфликтует с существующими). */
export function nextEdgeId(edges: readonly Pick<GraphEdge, 'id'>[]): string {
  const ids = new Set(edges.map((edge) => edge.id));
  let n = 1;
  while (ids.has(`edge_${n}`)) n += 1;
  return `edge_${n}`;
}

/** Логика onConnect: проверить связь и вернуть новое ребро (id уникален). */
export function createEdgeFromConnection(
  nodes: readonly Pick<EditorGraphNode, 'id' | 'type'>[],
  edges: readonly GraphEdge[],
  connection: ConnectionInput,
): EdgeResult {
  const check = validateConnection(nodes, edges, connection);
  if (!check.ok) return check;
  return {
    ok: true,
    edge: {
      id: nextEdgeId(edges),
      source: connection.source as string,
      target: connection.target as string,
      condition: cleanEdgeText(connection.condition),
      label: cleanEdgeText(connection.label),
    },
  };
}

/** Логика onReconnect: меняет концы связи, сохраняя id, метку и условие. */
export function reconnectEdgeLogic(
  nodes: readonly Pick<EditorGraphNode, 'id' | 'type'>[],
  edges: readonly GraphEdge[],
  edgeId: string,
  connection: ConnectionInput,
): EdgeResult {
  const current = edges.find((edge) => edge.id === edgeId);
  if (!current) return fail('missing_edge');
  const check = validateConnection(
    nodes,
    edges,
    { ...connection, label: current.label, condition: current.condition },
    { ignoreEdgeId: edgeId },
  );
  if (!check.ok) return check;
  return {
    ok: true,
    edge: { ...current, source: connection.source as string, target: connection.target as string },
  };
}

/** Редактирование метки/условия выбранной связи с проверкой дублей. */
export function updateEdgeFields(
  nodes: readonly Pick<EditorGraphNode, 'id' | 'type'>[],
  edges: readonly GraphEdge[],
  edgeId: string,
  patch: { label?: string | null; condition?: string | null },
): EdgeResult {
  const current = edges.find((edge) => edge.id === edgeId);
  if (!current) return fail('missing_edge');
  const candidate: GraphEdge = {
    ...current,
    label: patch.label === undefined ? current.label : cleanEdgeText(patch.label),
    condition: patch.condition === undefined ? current.condition : cleanEdgeText(patch.condition),
  };
  const check = validateConnection(
    nodes,
    edges,
    { ...candidate, sourceHandle: OUTPUT_PORT, targetHandle: INPUT_PORT },
    { ignoreEdgeId: edgeId },
  );
  if (!check.ok) return check;
  return { ok: true, edge: candidate };
}

/** Подпись ребра на холсте: метка и/или условие. */
export function formatEdgeLabel(edge: Pick<GraphEdge, 'label' | 'condition'>): string {
  const label = (edge.label ?? '').trim();
  const condition = (edge.condition ?? '').trim();
  if (label && condition) return `${label} · ${condition}`;
  return label || condition;
}
