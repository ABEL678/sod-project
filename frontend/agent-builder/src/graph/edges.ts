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
 * - multi-agent (шаг 7.10): связь между двумя агентами (llm → llm) — это
 *   handoff, и она допустима только к получателю, объявленному в
 *   `data.handoffs` узла-источника. Порт-ручка `handoff:<target>:<port>`
 *   дополнительно требует совпадения получателя и объявленного порта;
 *   порт handoff нельзя вести к не-агенту. Связи start → агент, агент → end,
 *   агент → не-агент по ручке `out` проверяются как обычные.
 *
 * Все функции не мутируют входные данные и возвращают `{ok: true, edge}` либо
 * `{ok: false, code, message}` с понятной пользователю причиной отказа.
 */

import type { GraphMode } from '../schema/constants';
import { declaredHandoffs, findHandoffDeclaration, parseHandoffHandleId } from './handoffs';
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

/** Узел для проверки связи: id, тип и (для multi-agent) data с handoffs. */
export type ConnectionNode = Pick<EditorGraphNode, 'id' | 'type'> & {
  data?: Record<string, unknown>;
};

export interface ConnectionOptions {
  mode?: GraphMode;
}

export type EdgeErrorCode =
  | 'missing_node'
  | 'missing_edge'
  | 'self_loop'
  | 'source_is_end'
  | 'target_is_start'
  | 'invalid_source_port'
  | 'invalid_target_port'
  | 'duplicate_edge'
  | 'handoff_not_declared'
  | 'handoff_port_mismatch'
  | 'handoff_to_non_agent';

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
  handoff_not_declared:
    'Связь handoff не разрешена: узел-источник не объявил получателя в data.handoffs.',
  handoff_port_mismatch: 'Порт handoff объявлен для другого агента или другого порта.',
  handoff_to_non_agent:
    'Порт handoff можно вести только к агенту-получателю (узел llm) в режиме multi-agent.',
};

function fail(code: EdgeErrorCode, message?: string): EdgeError {
  return { ok: false, code, message: message ?? EDGE_ERROR_MESSAGES[code] };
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
  nodes: readonly ConnectionNode[],
  edges: readonly GraphEdge[],
  connection: ConnectionInput,
  options: ConnectionOptions & { ignoreEdgeId?: string } = {},
): ConnectionCheck {
  const { source, target } = connection;
  if (!source || !target) return fail('missing_node');
  const sourceNode = nodes.find((node) => node.id === source);
  const targetNode = nodes.find((node) => node.id === target);
  if (!sourceNode || !targetNode) return fail('missing_node');
  if (source === target) return fail('self_loop');
  if (!hasOutputPort(sourceNode.type)) return fail('source_is_end');
  if (!hasInputPort(targetNode.type)) return fail('target_is_start');
  if ((connection.targetHandle ?? null) !== INPUT_PORT) return fail('invalid_target_port');
  const sourceHandle = connection.sourceHandle ?? null;
  const handoffHandle = parseHandoffHandleId(sourceHandle);
  const multiAgent = options.mode === 'multi-agent';
  const bothAgents = sourceNode.type === 'llm' && targetNode.type === 'llm';
  if (multiAgent && bothAgents) {
    const sourceData = sourceNode.data as Record<string, unknown> | undefined;
    if (handoffHandle) {
      if (handoffHandle.target !== target) {
        return fail(
          'handoff_port_mismatch',
          `Порт handoff узла «${source}» объявлен для агента «${handoffHandle.target}», а не для «${target}».`,
        );
      }
      const declared = declaredHandoffs(sourceData).some(
        (item) => item.target === target && item.port === handoffHandle.port,
      );
      if (!declared) {
        return fail(
          'handoff_not_declared',
          `Порт handoff «${handoffHandle.port ?? 'любой'}» к агенту «${target}» не объявлен в data.handoffs узла «${source}».`,
        );
      }
    } else if (sourceHandle !== OUTPUT_PORT) {
      return fail('invalid_source_port');
    } else if (!findHandoffDeclaration(sourceData, target)) {
      return fail(
        'handoff_not_declared',
        `Связь handoff «${source}» → «${target}» не разрешена: узел «${source}» не объявил получателя «${target}» в data.handoffs. Добавьте порт в инспекторе узла-источника.`,
      );
    }
  } else if (handoffHandle) {
    if (!multiAgent) return fail('invalid_source_port');
    if (!bothAgents) {
      return fail(
        'handoff_to_non_agent',
        `Порт handoff узла «${source}» ведёт только к агенту-получателю (узел llm), а не к узлу «${target}» (${targetNode.type}).`,
      );
    }
    return fail('invalid_source_port');
  } else if (sourceHandle !== OUTPUT_PORT) {
    return fail('invalid_source_port');
  }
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
  nodes: readonly ConnectionNode[],
  edges: readonly GraphEdge[],
  connection: ConnectionInput,
  options: ConnectionOptions = {},
): EdgeResult {
  const check = validateConnection(nodes, edges, connection, options);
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
  nodes: readonly ConnectionNode[],
  edges: readonly GraphEdge[],
  edgeId: string,
  connection: ConnectionInput,
  options: ConnectionOptions = {},
): EdgeResult {
  const current = edges.find((edge) => edge.id === edgeId);
  if (!current) return fail('missing_edge');
  const check = validateConnection(
    nodes,
    edges,
    { ...connection, label: current.label, condition: current.condition },
    { ...options, ignoreEdgeId: edgeId },
  );
  if (!check.ok) return check;
  return {
    ok: true,
    edge: { ...current, source: connection.source as string, target: connection.target as string },
  };
}

/** Редактирование метки/условия выбранной связи с проверкой дублей. */
export function updateEdgeFields(
  nodes: readonly ConnectionNode[],
  edges: readonly GraphEdge[],
  edgeId: string,
  patch: { label?: string | null; condition?: string | null },
  options: ConnectionOptions = {},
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
    { ...options, ignoreEdgeId: edgeId },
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
