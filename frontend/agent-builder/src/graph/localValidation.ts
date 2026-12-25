/**
 * Мгновенные локальные правила валидации (волна 7, шаг 7.6).
 *
 * Зеркалят ключевые проверки `agent_builder/domain/validation/fields.py`
 * (обязательные поля по типу узла, положительность лимитов), чтобы инспектор
 * подсвечивал ошибки сразу, не дожидаясь ответа сервера. Полная проверка
 * (топология, циклы, секреты, ограждения) остаётся за `POST /validate/`.
 *
 * Формат замечаний — как у сервера: `{severity, code, message, node_id, path}`;
 * `path` у узловых полей — `data.<field>`, у настроек — `settings.<key>`.
 */

import type { ApiIssue } from '../island/api';
import { declaredHandoffs } from './handoffs';
import type { EditorGraphJson, GraphEdge } from './types';

const NODE_LIMIT_KEYS = ['max_steps', 'max_tokens', 'timeout_ms', 'retries'] as const;
const SETTINGS_REQUIRED_LIMITS = ['max_steps', 'max_tokens', 'timeout_ms', 'retries'] as const;
const SETTINGS_OPTIONAL_LIMITS = ['max_handoffs', 'max_cost'] as const;
const MEMORY_OPERATIONS = ['read', 'write', 'append'];
const GUARDRAIL_STAGES = ['input', 'output', 'tool'];
const GUARDRAIL_ACTIONS = ['block', 'mask'];

function issue(
  code: string,
  message: string,
  nodeId: string | null,
  path: string,
): ApiIssue {
  return { severity: 'error', code, message, node_id: nodeId, path };
}

function nonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim() !== '';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Положительное конечное число (числовая строка приводится) или null. */
export function positiveNumber(value: unknown): number | null {
  if (value === null || value === undefined || typeof value === 'boolean') return null;
  const numeric = typeof value === 'string' ? (value.trim() === '' ? NaN : Number(value)) : value;
  return typeof numeric === 'number' && Number.isFinite(numeric) && numeric > 0 ? numeric : null;
}

export function localValidateGraph(graph: EditorGraphJson): ApiIssue[] {
  const issues: ApiIssue[] = [];
  const data = (node: { id: string; data: Record<string, unknown> }) => node.data;

  const missing = (nodeId: string, field: string, text?: string) =>
    issues.push(
      issue(
        'missing_required_field',
        text ?? `Узел ${nodeId}: обязательное поле data.${field} не задано.`,
        nodeId,
        `data.${field}`,
      ),
    );
  const invalid = (nodeId: string, field: string, text: string) =>
    issues.push(issue('invalid_field', `Узел ${nodeId}: ${text}`, nodeId, `data.${field}`));

  for (const node of graph.nodes) {
    const d = data(node);
    const id = node.id;
    switch (node.type) {
      case 'llm': {
        if (!nonEmptyString(d.model)) missing(id, 'model');
        if (!nonEmptyString(d.prompt)) missing(id, 'prompt');
        if (d.system_prompt !== undefined && d.system_prompt !== null && typeof d.system_prompt !== 'string') {
          invalid(id, 'system_prompt', 'system_prompt должен быть строкой.');
        }
        if (d.tools !== undefined && !Array.isArray(d.tools)) {
          invalid(id, 'tools', 'tools должен быть списком имён инструментов.');
        } else if (Array.isArray(d.tools)) {
          d.tools.forEach((item, index) => {
            if (!nonEmptyString(item)) {
              invalid(
                id,
                `tools[${index}]`,
                `элемент data.tools[${index}] должен быть непустой строкой (имя инструмента).`,
              );
            }
          });
        }
        if (graph.mode === 'multi-agent') {
          const handoffs = d.handoffs;
          if (!Array.isArray(handoffs)) {
            issues.push(
              issue(
                'missing_required_field',
                `Узел llm «${id}»: в режиме multi-agent обязателен список портов передачи работы data.handoffs.`,
                id,
                'data.handoffs',
              ),
            );
          } else {
            const nodeIds = new Set(graph.nodes.map((node) => node.id));
            handoffs.forEach((item, index) => {
              let target: string | null = null;
              if (typeof item === 'string') target = item;
              else if (isRecord(item) && typeof item.target === 'string') target = item.target;
              if (!nonEmptyString(target)) {
                issues.push(
                  issue(
                    'invalid_handoff',
                    `Узел llm «${id}»: элемент data.handoffs[${index}] должен быть id узла или объектом с непустым target.`,
                    id,
                    `data.handoffs[${index}]`,
                  ),
                );
              } else if (!nodeIds.has(target.trim())) {
                issues.push(
                  issue(
                    'invalid_handoff',
                    `Узел llm «${id}»: порт передачи работы data.handoffs[${index}] указывает на несуществующий узел «${target}».`,
                    id,
                    `data.handoffs[${index}].target`,
                  ),
                );
              }
            });
          }
        }
        break;
      }
      case 'tool': {
        if (!nonEmptyString(d.tool_name)) missing(id, 'tool_name');
        if (!isRecord(d.input_schema)) missing(id, 'input_schema');
        for (const flag of ['dangerous', 'requires_approval', 'idempotent']) {
          if (flag in d && d[flag] !== undefined && typeof d[flag] !== 'boolean') {
            invalid(id, flag, `${flag} должен быть boolean.`);
          }
        }
        break;
      }
      case 'router': {
        const hasEdgeCondition = graph.edges.some(
          (edge: GraphEdge) => edge.source === id && nonEmptyString(edge.condition),
        );
        const conditions = d.conditions;
        const hasDataCondition =
          Array.isArray(conditions) && conditions.some((item) => nonEmptyString(item));
        if (!hasEdgeCondition && !hasDataCondition) {
          missing(
            id,
            'conditions',
            `Узел router «${id}»: нужно хотя бы одно условие перехода (condition на исходящем ребре или data.conditions).`,
          );
        }
        if (conditions !== undefined && !Array.isArray(conditions)) {
          invalid(id, 'conditions', 'conditions должен быть списком непустых строк.');
        } else if (Array.isArray(conditions)) {
          conditions.forEach((item, index) => {
            if (!nonEmptyString(item)) {
              invalid(id, `conditions[${index}]`, `элемент data.conditions[${index}] должен быть непустой строкой.`);
            }
          });
        }
        break;
      }
      case 'memory': {
        if (!nonEmptyString(d.key)) missing(id, 'key');
        if (d.operation !== undefined && d.operation !== null && !MEMORY_OPERATIONS.includes(String(d.operation))) {
          invalid(id, 'operation', 'operation должен быть одним из: read, write, append.');
        }
        break;
      }
      case 'guardrail': {
        const hasRule = nonEmptyString(d.rule);
        const hasRules = Array.isArray(d.rules) && d.rules.some((item) => nonEmptyString(item));
        if (!hasRule && !hasRules) {
          missing(
            id,
            'rule',
            `Узел guardrail «${id}»: нужно правило проверки — непустое data.rule или непустой список data.rules.`,
          );
        }
        if (d.rule !== undefined && d.rule !== null && typeof d.rule !== 'string') {
          invalid(id, 'rule', 'rule должен быть строкой.');
        }
        if (d.rules !== undefined && !Array.isArray(d.rules)) {
          invalid(id, 'rules', 'rules должен быть списком строк.');
        } else if (Array.isArray(d.rules)) {
          d.rules.forEach((item, index) => {
            if (!nonEmptyString(item)) {
              invalid(id, `rules[${index}]`, `элемент data.rules[${index}] должен быть непустой строкой.`);
            }
          });
        }
        if (d.stage !== undefined && d.stage !== null && !GUARDRAIL_STAGES.includes(String(d.stage))) {
          invalid(id, 'stage', 'stage должен быть одним из: input, output, tool.');
        }
        if (d.action !== undefined && d.action !== null && !GUARDRAIL_ACTIONS.includes(String(d.action))) {
          invalid(id, 'action', 'action должен быть одним из: block, mask.');
        }
        break;
      }
      case 'human-in-the-loop': {
        if (!nonEmptyString(d.message)) missing(id, 'message');
        if (
          d.options !== undefined &&
          d.options !== null &&
          (!Array.isArray(d.options) || !d.options.every((item) => typeof item === 'string'))
        ) {
          invalid(id, 'options', 'options должен быть списком строк.');
        }
        break;
      }
      default:
        break;
    }

    if (node.type !== 'start' && node.type !== 'end') {
      for (const key of NODE_LIMIT_KEYS) {
        const value = d[key];
        if (value === undefined || value === null) continue;
        if (positiveNumber(value) === null) {
          issues.push(
            issue(
              'invalid_limit',
              `Узел ${id}: data.${key} должен быть положительным числом.`,
              id,
              `data.${key}`,
            ),
          );
        }
      }
    }
    if (node.type === 'human-in-the-loop') {
      const value = d.approval_timeout_ms;
      if (value !== undefined && value !== null && positiveNumber(value) === null) {
        issues.push(
          issue(
            'invalid_limit',
            `Узел ${id}: data.approval_timeout_ms должен быть положительным числом.`,
            id,
            'data.approval_timeout_ms',
          ),
        );
      }
    }
  }

  if (graph.mode === 'multi-agent') {
    const byId = new Map(graph.nodes.map((node) => [node.id, node]));
    for (const edge of graph.edges) {
      const source = byId.get(edge.source);
      const target = byId.get(edge.target);
      if (!source || !target || source.type !== 'llm' || target.type !== 'llm') continue;
      const declared = declaredHandoffs(source.data as Record<string, unknown>).some(
        (item) => item.target === target.id,
      );
      if (!declared) {
        issues.push(
          issue(
            'handoff_not_declared',
            `Связь handoff ${edge.id} («${source.id}» → «${target.id}») не разрешена: узел «${source.id}» не объявил получателя «${target.id}» в data.handoffs.`,
            source.id,
            'data.handoffs',
          ),
        );
      }
    }
  }

  const settings = graph.settings as unknown as Record<string, unknown>;
  if (isRecord(settings)) {
    for (const key of SETTINGS_REQUIRED_LIMITS) {
      const value = settings[key];
      if (value === undefined || value === null) continue;
      if (positiveNumber(value) === null) {
        issues.push(
          issue(
            'invalid_limit',
            `Лимит графа settings.${key} должен быть положительным числом.`,
            null,
            `settings.${key}`,
          ),
        );
      }
    }
    for (const key of SETTINGS_OPTIONAL_LIMITS) {
      const value = settings[key];
      if (value === undefined || value === null) continue;
      if (positiveNumber(value) === null) {
        issues.push(
          issue(
            'invalid_limit',
            `Лимит графа settings.${key} должен быть положительным числом.`,
            null,
            `settings.${key}`,
          ),
        );
      }
    }
  }

  return issues;
}

/**
 * Узел, к которому относится замечание: `node_id`, либо индекс из
 * `path = nodes[i]...` (структурные замечания схемы).
 */
export function issueNodeId(issue: ApiIssue, graph: EditorGraphJson): string | null {
  if (typeof issue.node_id === 'string' && issue.node_id !== '') return issue.node_id;
  const match = /^nodes\[(\d+)\]/.exec(issue.path ?? '');
  if (!match) return null;
  return graph.nodes[Number(match[1])]?.id ?? null;
}

/** Замечания, относящиеся к полю `data.<field>` узла. */
export function fieldIssues(
  issues: readonly ApiIssue[],
  graph: EditorGraphJson,
  nodeId: string,
  field: string,
): ApiIssue[] {
  const prefix = `data.${field}`;
  return issues.filter((item) => {
    if (issueNodeId(item, graph) !== nodeId) return false;
    const path = item.path ?? '';
    return path === prefix || path.startsWith(`${prefix}.`) || path.startsWith(`${prefix}[`);
  });
}

/** Объединяет локальные и серверные замечания; при совпадении кода/поля — серверное. */
export function mergeIssues(local: readonly ApiIssue[], server: readonly ApiIssue[]): ApiIssue[] {
  const key = (item: ApiIssue) => `${item.node_id ?? ''}|${item.path ?? ''}|${item.code}`;
  const serverKeys = new Set(server.map(key));
  return [...server, ...local.filter((item) => !serverKeys.has(key(item)))];
}

/** Есть ли блокирующие ошибки (severity === 'error'); предупреждения не блокируют. */
export function countErrors(issues: readonly ApiIssue[]): number {
  return issues.filter((item) => item.severity === 'error').length;
}
