/**
 * TypeScript-типы канонического JSON-документа графа ИИ-агента.
 *
 * Источник истины — доменная схема `agent_builder/domain/graph_schema.py`
 * (`schema_version: 1`): `parse_graph()` / `normalize_graph()` — то, что
 * реально принимает и отдаёт API `/agent-builder/api/...`.
 *
 * Что важно знать о контракте:
 * - `GraphJson` описывает КАНОНИЧЕСКИЙ документ (как его отдаёт API):
 *   `normalize_graph()` всегда возвращает все ключи `settings`
 *   (`max_steps`, `max_tokens`, `timeout_ms`, `retries`, `max_handoffs`,
 *   `max_cost`, `stop_rule`), поэтому в `GraphSettings` они обязательны.
 * - На входе API поля `schema_version`, `name`, `mode`, `settings` и
 *   `condition`/`label` у рёбер могут отсутствовать — `parse_graph()` их
 *   дополняет (`workflow`, `''`, `null`). Для входных документов достаточно
 *   `GraphJsonInput` (поля необязательны).
 * - `position` узла в доменной схеме НЕОБЯЗАТЕЛЬНА: `normalize_graph()`
 *   сохраняет её, только если она была передана (числа `x`, `y`). Редактору
 *   координаты нужны всегда, поэтому для состояния редактора есть
 *   `EditorGraphJson` / `EditorGraphNode` с обязательной `position`;
 *   `toEditorGraph()` (см. `defaults.ts`) детерминированно расставляет узлы
 *   без координат по сетке.
 * - `data` узла — открытый JSON-объект: доменная схема сохраняет в нём и
 *   неизвестные поля, поэтому у `BaseNodeData` есть индексная подпись
 *   `unknown`. Обязательные поля лимитов после нормализации приходят, но в
 *   исходном документе необязательны — отсюда `?` у всех полей.
 */

import type { GraphMode, NodeType } from '../schema/constants';

export type { GraphMode, NodeType };

export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };
export type JsonObject = { [key: string]: JsonValue };

/** Координаты узла на холсте (числа; normalize_graph приводит целые float к int). */
export interface Position {
  x: number;
  y: number;
}

/** Общие поля лимитов узла (NODE_LIMIT_KEYS: наследуются из settings, узел переопределяет). */
export interface NodeLimitFields {
  max_steps?: number;
  max_tokens?: number;
  timeout_ms?: number;
  retries?: number;
}

/** Базовые data узла: лимиты + открытые поля (доменная схема хранит data целиком). */
export interface BaseNodeData extends NodeLimitFields {
  [key: string]: unknown;
}

/**
 * Порт передачи работы multi-agent (data.handoffs у llm в режиме multi-agent):
 * либо id узла-получателя строкой, либо объект с target/to, port, label, condition.
 */
export type HandoffPort =
  | string
  | {
      target?: string;
      to?: string;
      port?: string;
      label?: string;
      condition?: string;
    };

/** llm: model и prompt обязательны (валидатор), остальное — по режиму и потребности. */
export interface LlmNodeData extends BaseNodeData {
  model?: string;
  prompt?: string;
  system_prompt?: string;
  output_schema?: JsonObject;
  /** В режиме agent обязателен (список может быть пустым). */
  tools?: string[];
  temperature?: number;
  /** Объявленные порты передачи работы (режим multi-agent). */
  handoffs?: HandoffPort[];
}

/** tool: tool_name и input_schema обязательны, флаги по умолчанию false. */
export interface ToolNodeData extends BaseNodeData {
  tool_name?: string;
  input_schema?: JsonObject;
  dangerous?: boolean;
  requires_approval?: boolean;
  idempotent?: boolean;
  /** Только имена переменных окружения/идентификаторы конфигураций, не секреты. */
  config?: JsonObject;
}

/** router: condition на исходящих рёбрах и/или conditions в data; default_edge — id ребра. */
export interface RouterNodeData extends BaseNodeData {
  conditions?: string[];
  default_edge?: string;
}

export type MemoryOperation = 'read' | 'write' | 'append';

/** memory: key обязателен, operation по умолчанию read. */
export interface MemoryNodeData extends BaseNodeData {
  key?: string;
  operation?: MemoryOperation;
}

export type GuardrailStage = 'input' | 'output' | 'tool';
export type GuardrailAction = 'block' | 'mask';

/** guardrail: rule или rules обязательны; stage по умолчанию input, action — block. */
export interface GuardrailNodeData extends BaseNodeData {
  rule?: string;
  rules?: string[];
  stage?: GuardrailStage;
  action?: GuardrailAction;
}

/** human-in-the-loop: message обязателен. */
export interface HumanInTheLoopNodeData extends BaseNodeData {
  message?: string;
  approval_timeout_ms?: number;
  options?: string[];
}

/** Соответствие «тип узла → форма data» (контракт data по типам из graph_schema.py). */
export interface NodeDataMap {
  start: BaseNodeData;
  llm: LlmNodeData;
  tool: ToolNodeData;
  router: RouterNodeData;
  memory: MemoryNodeData;
  guardrail: GuardrailNodeData;
  'human-in-the-loop': HumanInTheLoopNodeData;
  end: BaseNodeData;
}

/** data любого узла (объединение по типам). */
export type AnyNodeData = NodeDataMap[NodeType];

/** Узел канонического графа: position необязательна (см. шапку файла). */
export type GraphNode = {
  [K in NodeType]: {
    id: string;
    type: K;
    data: NodeDataMap[K];
    position?: Position;
  };
}[NodeType];

/** Узел редактора: координаты на холсте обязательны. */
export type EditorGraphNode = {
  [K in NodeType]: {
    id: string;
    type: K;
    data: NodeDataMap[K];
    position: Position;
  };
}[NodeType];

/**
 * Ребро графа. `condition` и `label` в каноническом документе всегда есть
 * (строка после trim или null); на входе API их можно не передавать.
 */
export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  condition: string | null;
  label: string | null;
}

/** Допустимые значения settings.stop_rule (строка | объект | список | null). */
export type StopRule = string | JsonObject | JsonValue[] | null;

/** Лимиты графа (SETTINGS_KEYS доменной схемы) — как их отдаёт normalize_graph. */
export interface GraphSettings {
  max_steps: number;
  max_tokens: number;
  timeout_ms: number;
  retries: number;
  max_handoffs: number;
  max_cost: number | null;
  stop_rule: StopRule;
}

/** Канонический документ графа (ответ API; schema_version 1). */
export interface GraphJson {
  schema_version: 1;
  id: string | null;
  name: string;
  mode: GraphMode;
  nodes: GraphNode[];
  edges: GraphEdge[];
  settings: GraphSettings;
}

/**
 * Входной документ графа (то, что API принимает): необязательные поля
 * дополняются parse_graph()/normalize_graph(). `id` — строковый или null.
 */
export interface GraphJsonInput {
  schema_version?: 1;
  id?: string | null;
  name?: string;
  mode?: GraphMode;
  nodes: GraphNode[];
  edges: Omit<GraphEdge, 'condition' | 'label'> & {
    condition?: string | null;
    label?: string | null;
  }[];
  settings?: Partial<GraphSettings>;
}

/** Граф в представлении редактора: у каждого узла обязательна position. */
export interface EditorGraphJson extends Omit<GraphJson, 'nodes'> {
  nodes: EditorGraphNode[];
}
