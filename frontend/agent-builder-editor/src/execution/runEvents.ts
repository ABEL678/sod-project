/**
 * Чистые функции разбора событий запуска (волна 7, шаги 7.11 и 7.13):
 * подписи типов, описание события для списка трассы, активный узел по
 * node.started/node.finished, последний запрос HITL (human.requested).
 * Формы payload — `agent_builder/domain/runtime/engine.py` и `tooling.py`.
 */

import type { HumanDecision, RunEvent } from './types';

export const EVENT_TYPE_LABELS: Record<string, string> = {
  'run.started': 'Запуск начат',
  'run.finished': 'Запуск завершён',
  'node.started': 'Узел запущен',
  'node.finished': 'Узел завершён',
  'tool.called': 'Вызов инструмента',
  'tool.result': 'Результат инструмента',
  'token.usage': 'Расход токенов',
  'human.requested': 'Запрошено решение человека',
  'human.decision': 'Решение человека принято',
  'guardrail.triggered': 'Сработало ограждение',
};

export interface EventDescription {
  label: string;
  nodeId: string | null;
  status: string | null;
  durationMs: number | null;
  tokensIn: number | null;
  tokensOut: number | null;
  tokensTotal: number | null;
  model: string | null;
  errorCode: string | null;
  errorMessage: string | null;
}

export function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function asText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value : null;
}

export function asNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

export function eventTypeLabel(type: string): string {
  return EVENT_TYPE_LABELS[type] ?? type;
}

/** Описание события для панели трассы и данных шага воспроизведения. */
export function describeRunEvent(event: RunEvent): EventDescription {
  const payload = asRecord(event.payload);
  const type = event.type;
  const nodeId = asText(payload.node_id);
  let status: string | null = null;
  if (type === 'node.finished' || type === 'run.finished') {
    status = asText(payload.status);
  } else if (type === 'tool.result') {
    status = asText(payload.status) ?? (payload.ok === true ? 'ok' : payload.ok === false ? 'error' : null);
  } else if (type === 'human.decision') {
    status = asText(payload.decision);
  } else if (type === 'guardrail.triggered') {
    status = asText(payload.rule) ?? asText(payload.code);
  }

  let tokensIn = asNumber(payload.prompt_tokens) ?? asNumber(payload.tokens_in);
  let tokensOut = asNumber(payload.completion_tokens) ?? asNumber(payload.tokens_out);
  let tokensTotal = asNumber(payload.total_tokens);
  if (type === 'token.usage' || type === 'run.finished') {
    if (tokensTotal === null && (tokensIn !== null || tokensOut !== null)) {
      tokensTotal = (tokensIn ?? 0) + (tokensOut ?? 0);
    }
  } else {
    tokensIn = null;
    tokensOut = null;
    tokensTotal = null;
  }

  return {
    label: eventTypeLabel(type),
    nodeId,
    status,
    durationMs: asNumber(payload.duration_ms),
    tokensIn,
    tokensOut,
    tokensTotal,
    model: asText(payload.model),
    errorCode: asText(payload.error_code),
    errorMessage: asText(payload.error_message),
  };
}

/**
 * Активный узел: последний node.started без парного node.finished;
 * run.started/run.finished снимают подсветку.
 */
export function activeNodeIdFromEvents(events: readonly RunEvent[]): string | null {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  let active: string | null = null;
  for (const event of ordered) {
    if (event.type === 'run.started' || event.type === 'run.finished') {
      active = null;
      continue;
    }
    const nodeId = asText(asRecord(event.payload).node_id);
    if (!nodeId) continue;
    if (event.type === 'node.started') active = nodeId;
    else if (event.type === 'node.finished' && active === nodeId) active = null;
  }
  return active;
}

export interface HumanRequest {
  nodeId: string | null;
  message: string;
  options: string[];
  data: unknown;
}

/** Последний запрос human.requested (сообщение, доступные решения, данные). */
export function humanRequestFromEvents(events: readonly RunEvent[]): HumanRequest | null {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  for (let index = ordered.length - 1; index >= 0; index -= 1) {
    const event = ordered[index];
    if (event.type !== 'human.requested') continue;
    const payload = asRecord(event.payload);
    const options = Array.isArray(payload.options)
      ? payload.options.filter((item): item is string => typeof item === 'string')
      : [];
    return {
      nodeId: asText(payload.node_id),
      message: typeof payload.message === 'string' ? payload.message : '',
      options,
      data: payload.data ?? null,
    };
  }
  return null;
}

export const HUMAN_DECISION_LABELS: Record<HumanDecision, string> = {
  approve: 'Одобрить',
  reject: 'Отклонить',
  edit: 'Отредактировать',
};

export const HUMAN_DECISION_ORDER: readonly HumanDecision[] = ['approve', 'reject', 'edit'];

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return `${Math.round(ms)} мс`;
  return `${(ms / 1000).toFixed(1)} с`;
}

export function formatNumber(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value) ? '—' : String(value);
}

/** Склеивает порции событий: без дублей по seq, по возрастанию seq. */
export function mergeRunEvents(previous: readonly RunEvent[], incoming: readonly RunEvent[]): RunEvent[] {
  const bySeq = new Map<number, RunEvent>();
  for (const event of previous) bySeq.set(event.seq, event);
  for (const event of incoming) bySeq.set(event.seq, event);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}
