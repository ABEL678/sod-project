/**
 * Контрактная проверка формы канонического графа (волна 9, шаг 9.3).
 *
 * Type-guard для общих JSON-примеров `agent_builder/contracts/graphs/*.json`:
 * `parseGraphDocument()` проверяет документ как `GraphJson` (канонический
 * ответ API), `parseEditorGraphDocument()` — как `EditorGraphJson`
 * (у узлов обязательна `position`). Метаданные контракта
 * (`SETTINGS_FIELD_KINDS`, `NODE_DATA_RULES`, `NODE_LIMIT_FIELDS`) сверяются
 * с общим `agent_builder/contracts/graph_contract.json` тестом
 * `contract.test.ts`; исчерпывающие `Record<keyof GraphSettings, ...>` и
 * `Record<NodeType, ...>` не дают типам разойтись с проверками.
 *
 * Серверная валидация (`validate_graph`/`normalize_graph`) — источник истины;
 * этот модуль описывает только ФОРМУ документа для контрактных примеров.
 */

import {
  GRAPH_MODES,
  NODE_TYPES,
  isGraphMode,
  isNodeType,
  type GraphMode,
  type NodeType,
} from '../schema/constants';
import type {
  EditorGraphJson,
  EditorGraphNode,
  GraphEdge,
  GraphJson,
  GraphNode,
  GraphSettings,
  HandoffPort,
} from './types';

export type SettingKind = 'number' | 'number|null' | 'stop-rule';
export type FieldKind =
  | 'string'
  | 'number'
  | 'boolean'
  | 'string[]'
  | 'json-object'
  | 'handoff[]'
  | `enum:${string}`;

export interface NodeDataRule {
  required: readonly string[];
  anyOf?: readonly (readonly string[])[];
  fields: Readonly<Record<string, FieldKind>>;
}

/** Лимиты узла (NODE_LIMIT_KEYS доменной схемы) — числа, наследуются из settings. */
export const NODE_LIMIT_FIELDS = ['max_steps', 'max_tokens', 'timeout_ms', 'retries'] as const;

/** Ключи и виды значений канонических settings (SETTINGS_KEYS доменной схемы). */
export const SETTINGS_FIELD_KINDS: Record<keyof GraphSettings, SettingKind> = {
  max_steps: 'number',
  max_tokens: 'number',
  timeout_ms: 'number',
  retries: 'number',
  max_handoffs: 'number',
  max_cost: 'number|null',
  stop_rule: 'stop-rule',
};

/** Обязательные поля и виды значений data по типам узлов (контракт graph_contract.json). */
export const NODE_DATA_RULES: Record<NodeType, NodeDataRule> = {
  start: { required: [], fields: {} },
  llm: {
    required: ['model', 'prompt'],
    fields: {
      model: 'string',
      prompt: 'string',
      system_prompt: 'string',
      output_schema: 'json-object',
      tools: 'string[]',
      temperature: 'number',
      handoffs: 'handoff[]',
    },
  },
  tool: {
    required: ['tool_name', 'input_schema'],
    fields: {
      tool_name: 'string',
      input_schema: 'json-object',
      dangerous: 'boolean',
      requires_approval: 'boolean',
      idempotent: 'boolean',
      config: 'json-object',
    },
  },
  router: {
    required: [],
    fields: {
      conditions: 'string[]',
      default_edge: 'string',
    },
  },
  memory: {
    required: ['key'],
    fields: {
      key: 'string',
      operation: 'enum:read|write|append',
    },
  },
  guardrail: {
    required: [],
    anyOf: [['rule', 'rules']],
    fields: {
      rule: 'string',
      rules: 'string[]',
      stage: 'enum:input|output|tool',
      action: 'enum:block|mask',
    },
  },
  'human-in-the-loop': {
    required: ['message'],
    fields: {
      message: 'string',
      approval_timeout_ms: 'number',
      options: 'string[]',
    },
  },
  end: { required: [], fields: {} },
};

/** Список допустимых типов узлов/режимов — реэкспорт для теста контракта. */
export const CONTRACT_NODE_TYPES: readonly NodeType[] = NODE_TYPES;
export const CONTRACT_MODES: readonly GraphMode[] = GRAPH_MODES;

export class GraphContractError extends Error {
  readonly issues: string[];

  constructor(issues: string[]) {
    super(issues.join('; '));
    this.name = 'GraphContractError';
    this.issues = issues;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function isHandoffPort(value: unknown): value is HandoffPort {
  if (typeof value === 'string') return value.trim().length > 0;
  if (!isRecord(value)) return false;
  return ['target', 'to', 'port', 'label', 'condition'].every(
    (key) => value[key] === undefined || typeof value[key] === 'string',
  );
}

function isStopRule(value: unknown): boolean {
  if (value === null) return true;
  if (typeof value === 'string') return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  return isRecord(value) && Object.keys(value).length > 0;
}

function valueMatchesKind(kind: string, value: unknown): boolean {
  if (kind === 'string') return typeof value === 'string';
  if (kind === 'number') return isFiniteNumber(value);
  if (kind === 'boolean') return typeof value === 'boolean';
  if (kind === 'string[]') {
    return Array.isArray(value) && value.every((item) => typeof item === 'string');
  }
  if (kind === 'json-object') return isRecord(value);
  if (kind === 'handoff[]') return Array.isArray(value) && value.every(isHandoffPort);
  if (kind.startsWith('enum:')) {
    return typeof value === 'string' && kind.slice('enum:'.length).split('|').includes(value);
  }
  return false;
}

function checkNodeData(
  nodeType: NodeType,
  data: Record<string, unknown>,
  path: string,
  issues: string[],
): void {
  const rule = NODE_DATA_RULES[nodeType];
  for (const key of NODE_LIMIT_FIELDS) {
    if (key in data && data[key] !== undefined && !isFiniteNumber(data[key])) {
      issues.push(`${path}.${key}: ожидается число`);
    }
  }
  for (const key of rule.required) {
    const value = data[key];
    if (value === undefined || value === null) {
      issues.push(`${path}.${key}: обязательное поле отсутствует`);
      continue;
    }
    const kind = rule.fields[key];
    const ok =
      kind === 'string'
        ? isNonEmptyString(value)
        : kind !== undefined && valueMatchesKind(kind, value);
    if (!ok) issues.push(`${path}.${key}: неверный тип/значение`);
  }
  for (const group of rule.anyOf ?? []) {
    const ok = group.some((key) => {
      const value = data[key];
      if (value === undefined || value === null) return false;
      const kind = rule.fields[key];
      if (kind === 'string') return isNonEmptyString(value);
      return kind !== undefined && valueMatchesKind(kind, value);
    });
    if (!ok) issues.push(`${path}: требуется одно из полей ${group.join(' / ')}`);
  }
  for (const [key, kind] of Object.entries(rule.fields)) {
    const value = data[key];
    if (value === undefined) continue;
    if (!valueMatchesKind(kind, value)) issues.push(`${path}.${key}: ожидается ${kind}`);
  }
}

/**
 * Проверить документ как канонический `GraphJson`; вернуть его же типизированным.
 * Бросает `GraphContractError` со списком замечаний.
 */
export function parseGraphDocument(value: unknown): GraphJson {
  if (!isRecord(value)) throw new GraphContractError(['граф должен быть JSON-объектом']);
  const issues: string[] = [];
  if (value.schema_version !== 1) issues.push('schema_version: ожидается 1');
  if (!(value.id === null || typeof value.id === 'string')) issues.push('id: строка или null');
  if (typeof value.name !== 'string') issues.push('name: ожидается строка');
  if (!isGraphMode(value.mode)) {
    issues.push(`mode: недопустимый режим ${JSON.stringify(value.mode)}`);
  }
  const nodesRaw = value.nodes;
  const edgesRaw = value.edges;
  if (!Array.isArray(nodesRaw)) issues.push('nodes: ожидается массив');
  if (!Array.isArray(edgesRaw)) issues.push('edges: ожидается массив');
  if (!Array.isArray(nodesRaw) || !Array.isArray(edgesRaw)) {
    throw new GraphContractError(issues);
  }

  const nodeIds = new Set<string>();
  const nodes: GraphNode[] = [];
  nodesRaw.forEach((raw, index) => {
    const path = `nodes[${index}]`;
    if (!isRecord(raw)) {
      issues.push(`${path}: ожидается объект`);
      return;
    }
    if (!isNonEmptyString(raw.id)) {
      issues.push(`${path}.id: непустая строка`);
      return;
    }
    if (nodeIds.has(raw.id)) {
      issues.push(`${path}.id: дубль ${raw.id}`);
      return;
    }
    nodeIds.add(raw.id);
    if (!isNodeType(raw.type)) {
      issues.push(`${path}.type: неизвестный тип ${JSON.stringify(raw.type)}`);
      return;
    }
    if (!isRecord(raw.data)) {
      issues.push(`${path}.data: ожидается объект`);
      return;
    }
    checkNodeData(raw.type, raw.data, `${path}.data`, issues);
    if (raw.position !== undefined) {
      if (
        !isRecord(raw.position) ||
        !isFiniteNumber(raw.position.x) ||
        !isFiniteNumber(raw.position.y)
      ) {
        issues.push(`${path}.position: ожидается {x, y} числа`);
      }
    }
    nodes.push(raw as unknown as GraphNode);
  });

  const edges: GraphEdge[] = [];
  edgesRaw.forEach((raw, index) => {
    const path = `edges[${index}]`;
    if (!isRecord(raw)) {
      issues.push(`${path}: ожидается объект`);
      return;
    }
    if (!isNonEmptyString(raw.id)) issues.push(`${path}.id: непустая строка`);
    if (!isNonEmptyString(raw.source) || !nodeIds.has(raw.source)) {
      issues.push(`${path}.source: несуществующий узел`);
    }
    if (!isNonEmptyString(raw.target) || !nodeIds.has(raw.target)) {
      issues.push(`${path}.target: несуществующий узел`);
    }
    for (const field of ['condition', 'label']) {
      if (!(raw[field] === null || typeof raw[field] === 'string')) {
        issues.push(`${path}.${field}: строка или null`);
      }
    }
    edges.push(raw as unknown as GraphEdge);
  });

  for (const node of nodes) {
    if (node.type !== 'router') continue;
    const data = node.data as Record<string, unknown>;
    const conditions = data.conditions;
    const hasDataCondition =
      Array.isArray(conditions) && conditions.some((item) => isNonEmptyString(item));
    const hasEdgeCondition = edges.some(
      (edge) =>
        edge.source === node.id &&
        typeof edge.condition === 'string' &&
        edge.condition.trim().length > 0,
    );
    if (!hasDataCondition && !hasEdgeCondition) {
      issues.push(`nodes[${node.id}]: router без условия перехода`);
    }
  }

  const settingsRaw = value.settings;
  if (!isRecord(settingsRaw)) {
    issues.push('settings: ожидается объект');
  } else {
    for (const key of Object.keys(SETTINGS_FIELD_KINDS)) {
      if (!(key in settingsRaw)) issues.push(`settings.${key}: обязательный ключ отсутствует`);
    }
    for (const key of Object.keys(settingsRaw)) {
      if (!(key in SETTINGS_FIELD_KINDS)) issues.push(`settings.${key}: неизвестный ключ`);
    }
    for (const [key, kind] of Object.entries(SETTINGS_FIELD_KINDS)) {
      if (!(key in settingsRaw)) continue;
      const val = settingsRaw[key];
      const ok =
        kind === 'number'
          ? isFiniteNumber(val)
          : kind === 'number|null'
            ? val === null || isFiniteNumber(val)
            : isStopRule(val);
      if (!ok) issues.push(`settings.${key}: неверный тип (${kind})`);
    }
  }

  if (issues.length > 0) throw new GraphContractError(issues);

  const result: GraphJson = {
    schema_version: 1,
    id: typeof value.id === 'string' ? value.id : null,
    name: value.name as string,
    mode: value.mode as GraphMode,
    nodes,
    edges,
    settings: settingsRaw as GraphSettings,
  };
  return result;
}

/**
 * Проверить документ как `EditorGraphJson`: то же, что `parseGraphDocument`,
 * плюс обязательная `position: {x, y}` у каждого узла.
 */
export function parseEditorGraphDocument(value: unknown): EditorGraphJson {
  const graph = parseGraphDocument(value);
  const issues: string[] = [];
  const nodes = graph.nodes.map((node, index) => {
    const position = (node as { position?: unknown }).position;
    if (
      !isRecord(position) ||
      !isFiniteNumber(position.x) ||
      !isFiniteNumber(position.y)
    ) {
      issues.push(`nodes[${index}].position: у узла редактора обязательны координаты {x, y}`);
    }
    return node as unknown as EditorGraphNode;
  });
  if (issues.length > 0) throw new GraphContractError(issues);
  const result: EditorGraphJson = { ...graph, nodes };
  return result;
}
