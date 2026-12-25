/**
 * Чистая логика воспроизведения завершённого запуска (волна 7, шаг 7.13).
 * Строит шаги только из сохранённых событий и спанов (`GET .../trace/`):
 * один шаг = одно событие (по возрастанию seq); данные шага — из payload
 * события и парного спана (длительность/токены/модель). Никаких вызовов
 * инструментов и LLM модуль не делает — это чистые функции.
 */

import type { GraphEdge } from '../graph/types';
import {
  asNumber,
  asRecord,
  asText,
  describeRunEvent,
  eventTypeLabel,
} from './runEvents';
import type { EventDescription } from './runEvents';
import type { RunEvent, TraceSpan } from './types';

export interface ReplayStep extends EventDescription {
  index: number;
  seq: number;
  type: string;
  nodeType: string | null;
  /** Вход шага из сохранённого payload: аргументы инструмента или данные эскалации. */
  input: unknown;
  /** Выход шага из сохранённого payload: результат инструмента (уже маскирован сервером). */
  output: unknown;
  /** Комментарий человека (human.decision). */
  comment: string | null;
  /** Решение человека (human.decision). */
  decision: string | null;
  toolName: string | null;
  errorCode: string | null;
  errorMessage: string | null;
  /** Связи графа, по которым трасса перешла в узел этого шага (для подсветки). */
  edgeIds: string[];
  /** Сводка парного спана (kind/name/status/длительность/токены/модель). */
  span: ReplaySpanInfo | null;
  runStatus: string | null;
}

export interface ReplaySpanInfo {
  kind: string;
  name: string;
  status: string;
  tokensIn: number | null;
  tokensOut: number | null;
  model: string | null;
  durationMs: number | null;
}

const SPAN_KIND_BY_EVENT: Record<string, string> = {
  'token.usage': 'llm',
  'tool.result': 'tool',
  'guardrail.triggered': 'guardrail',
  'human.requested': 'human',
};

function findSpan(
  spans: readonly TraceSpan[],
  nodeId: string | null,
  eventType: string,
): TraceSpan | null {
  if (!nodeId) return null;
  const forNode = spans.filter((span) => span.node_id === nodeId);
  if (forNode.length === 0) return null;
  const kind = SPAN_KIND_BY_EVENT[eventType];
  if (kind) {
    const matched = forNode.filter((span) => span.kind === kind);
    if (matched.length > 0) return matched[matched.length - 1];
  }
  const nodes = forNode.filter((span) => span.kind === 'node');
  return nodes.length > 0 ? nodes[nodes.length - 1] : forNode[forNode.length - 1];
}

function spanInfo(span: TraceSpan | null): ReplaySpanInfo | null {
  if (!span) return null;
  return {
    kind: span.kind,
    name: span.name,
    status: span.status,
    tokensIn: asNumber(span.tokens_in),
    tokensOut: asNumber(span.tokens_out),
    model: asText(span.model),
    durationMs: asNumber(span.duration_ms),
  };
}

function stepInput(event: RunEvent, payload: Record<string, unknown>): unknown {
  if (event.type === 'tool.called') return payload.arguments ?? null;
  if (event.type === 'human.requested') return payload.data ?? null;
  return null;
}

function stepOutput(event: RunEvent, payload: Record<string, unknown>): unknown {
  if (event.type === 'tool.result') return payload.output ?? null;
  return null;
}

/**
 * Шаги воспроизведения по сохранённым событиям/спанам.
 * `edges` — рёбра графа для подсветки перехода «предыдущий узел → текущий узел».
 */
export function buildReplaySteps(
  events: readonly RunEvent[],
  spans: readonly TraceSpan[],
  edges: readonly Pick<GraphEdge, 'id' | 'source' | 'target'>[],
): ReplayStep[] {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const steps: ReplayStep[] = [];
  let previousNodeId: string | null = null;
  for (const event of ordered) {
    const payload = asRecord(event.payload);
    const base = describeRunEvent(event);
    const nodeId = base.nodeId;
    const edgeIds: string[] = [];
    if (nodeId && previousNodeId && nodeId !== previousNodeId) {
      for (const edge of edges) {
        if (edge.source === previousNodeId && edge.target === nodeId) edgeIds.push(edge.id);
      }
    }
    if (nodeId) previousNodeId = nodeId;
    const span = findSpan(spans, nodeId, event.type);
    const info = spanInfo(span);
    const tokensIn = base.tokensIn ?? info?.tokensIn ?? null;
    const tokensOut = base.tokensOut ?? info?.tokensOut ?? null;
    let tokensTotal = base.tokensTotal;
    if (tokensTotal === null && (tokensIn !== null || tokensOut !== null)) {
      tokensTotal = (tokensIn ?? 0) + (tokensOut ?? 0);
    }
    steps.push({
      ...base,
      index: steps.length,
      seq: event.seq,
      type: event.type,
      label: eventTypeLabel(event.type),
      nodeType: asText(payload.node_type),
      durationMs: base.durationMs ?? info?.durationMs ?? null,
      tokensIn,
      tokensOut,
      tokensTotal,
      model: base.model ?? info?.model ?? null,
      input: stepInput(event, payload),
      output: stepOutput(event, payload),
      comment: asText(payload.comment),
      decision: asText(payload.decision),
      toolName: asText(payload.tool_name),
      edgeIds,
      span: info,
      runStatus: event.type === 'run.finished' ? asText(payload.status) : null,
    });
  }
  return steps;
}
