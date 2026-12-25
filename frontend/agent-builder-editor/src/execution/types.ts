/**
 * Типы контракта запусков конструктора (волна 7, шаги 7.11 и 7.13).
 * Источник — `agent_builder/README.md`, разделы «Запуски» и «События по курсору
 * и трасса»: статусы машины `agent_builder/domain/runtime/statuses.py`,
 * события `{seq, type, payload, created_at}`, трасса `{run, spans, events, summary}`.
 */

export type RunStatus =
  | 'queued'
  | 'running'
  | 'paused_human'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
  | 'budget_exceeded'
  | 'guardrail_blocked';

export const ACTIVE_RUN_STATUSES: readonly RunStatus[] = ['queued', 'running', 'paused_human'];

export const TERMINAL_RUN_STATUSES: readonly RunStatus[] = [
  'succeeded',
  'failed',
  'cancelled',
  'budget_exceeded',
  'guardrail_blocked',
];

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  queued: 'В очереди',
  running: 'Выполняется',
  paused_human: 'Ждёт решения человека',
  succeeded: 'Успешно завершён',
  failed: 'Завершён с ошибкой',
  cancelled: 'Отменён',
  budget_exceeded: 'Превышен бюджет',
  guardrail_blocked: 'Заблокирован ограждением',
};

export function isTerminalStatus(status: string | null | undefined): boolean {
  return typeof status === 'string' && (TERMINAL_RUN_STATUSES as readonly string[]).includes(status);
}

export function isActiveStatus(status: string | null | undefined): boolean {
  return typeof status === 'string' && (ACTIVE_RUN_STATUSES as readonly string[]).includes(status);
}

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) return 'нет запуска';
  return RUN_STATUS_LABELS[status as RunStatus] ?? status;
}

export interface RunEvent {
  seq: number;
  type: string;
  payload: Record<string, unknown>;
  created_at?: string | null;
}

export interface RunSummary {
  id: number;
  status: string;
  graph_id?: number | null;
  graph_version?: number | null;
  input?: Record<string, unknown>;
  output?: Record<string, unknown>;
  error_code?: string;
  error_message?: string;
  tokens_in?: number;
  tokens_out?: number;
  cost_estimate?: number | null;
  cancel_requested?: boolean;
  created_by?: string | null;
  created_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface RunListResponse {
  runs: RunSummary[];
  count: number;
}

export interface EventsResponse {
  run_id: number;
  status: string;
  is_terminal: boolean;
  events: RunEvent[];
  next_after_seq: number;
  has_more: boolean;
}

export interface TraceSpan {
  id: number;
  parent_id: number | null;
  node_id: string | null;
  kind: string;
  name: string;
  status: string;
  started_at?: string | null;
  ended_at?: string | null;
  duration_ms?: number | null;
  model?: string | null;
  tokens_in?: number | null;
  tokens_out?: number | null;
  meta?: Record<string, unknown>;
}

export interface TraceSummary {
  tokens_in: number;
  tokens_out: number;
  duration_ms: number;
  cost_estimate?: number | string | null;
  spans_count: number;
  events_count: number;
}

export interface TraceRun {
  id: number;
  status: string;
  [key: string]: unknown;
}

export interface TraceResponse {
  run: TraceRun;
  spans: TraceSpan[];
  events: RunEvent[];
  summary: TraceSummary;
}

export type HumanDecision = 'approve' | 'reject' | 'edit';

export interface HumanResumePayload {
  decision: HumanDecision;
  data?: unknown;
  comment?: string;
}

/** Подсветка на холсте: узел и (для воспроизведения) связи шага. */
export interface RunHighlight {
  nodeId: string | null;
  tone: 'run' | 'replay';
  edgeIds?: string[];
}
