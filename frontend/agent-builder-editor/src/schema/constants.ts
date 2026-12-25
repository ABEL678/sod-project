/**
 * Базовые константы схемы графа ИИ-агента.
 * Должны совпадать с доменной схемой agent_builder (tasks.md, шаг 3.1):
 * schema_version: 1 и типы узлов start/llm/tool/router/memory/guardrail/
 * human-in-the-loop/end.
 */

export const SUPPORTED_SCHEMA_VERSION = 1 as const;

export const NODE_TYPES = [
  'start',
  'llm',
  'tool',
  'router',
  'memory',
  'guardrail',
  'human-in-the-loop',
  'end',
] as const;

export type NodeType = (typeof NODE_TYPES)[number];

export function isNodeType(value: unknown): value is NodeType {
  return typeof value === 'string' && (NODE_TYPES as readonly string[]).includes(value);
}

/** Режимы графа (GRAPH_MODES доменной схемы, порядок сохранён). */
export const GRAPH_MODES = ['workflow', 'agent', 'multi-agent'] as const;

export type GraphMode = (typeof GRAPH_MODES)[number];

export function isGraphMode(value: unknown): value is GraphMode {
  return typeof value === 'string' && (GRAPH_MODES as readonly string[]).includes(value);
}

/** Человекочитаемые подписи типов узлов (для палитры и инспектора). */
export const NODE_TYPE_LABELS: Record<NodeType, string> = {
  start: 'Старт',
  llm: 'LLM',
  tool: 'Инструмент',
  router: 'Маршрутизатор',
  memory: 'Память',
  guardrail: 'Ограждение',
  'human-in-the-loop': 'Подтверждение человеком',
  end: 'Завершение',
};

/** Человекочитаемые подписи режимов графа. */
export const GRAPH_MODE_LABELS: Record<GraphMode, string> = {
  workflow: 'Сценарий (workflow)',
  agent: 'Агент (agent)',
  'multi-agent': 'Мультиагент (multi-agent)',
};
