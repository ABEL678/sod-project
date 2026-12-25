/**
 * Типы данных API редактора и ошибки API (контракт `EditorApi`).
 *
 * Ядро не знает конкретных URL, токенов и CSRF: адаптер (СОД, GIP, тестовый)
 * реализует `EditorApi` и сам отвечает за транспорт, а сюда лишь возвращает
 * данные или бросает `EditorApiError` (ошибка с HTTP-статусом, кодом и
 * списком замечаний).
 *
 * Внимание: CSRF-токен используется только в заголовке X-CSRFToken и
 * никогда не выводится в разметку и не сохраняется в localStorage.
 */

import type { GraphJson } from '../graph/types';

/** Замечание валидации графа (формат `validate_graph` / конверта ошибок API). */
export interface ApiIssue {
  severity: string;
  code: string;
  message: string;
  node_id?: string | null;
  path?: string;
  edge_id?: string | null;
  nodes?: string[];
  [key: string]: unknown;
}

export interface ValidationResponse {
  is_valid: boolean;
  issues: ApiIssue[];
}

export interface VersionSummary {
  version: number;
  created_at?: string | null;
  created_by?: string | null;
}

export interface VersionDetail extends VersionSummary {
  graph_id?: number;
  graph_json: GraphJson;
}

export interface SaveVersionResponse {
  graph: Record<string, unknown>;
  version: VersionSummary;
}

export interface GraphDetailResponse {
  graph: Record<string, unknown>;
  current_version: number | null;
  versions: VersionSummary[];
}

export interface ImportResponse {
  graph: Record<string, unknown>;
  version: VersionDetail;
  created: boolean;
}

export interface ImportPayload {
  graph: Record<string, unknown>;
  /** Без `target_graph_id` импорт создаёт НОВЫЙ граф (`created: true`). */
  target_graph_id?: number;
  base_version?: number;
  name?: string;
}

/** Ошибка API с HTTP-статусом, кодом и списком замечаний. */
export class EditorApiError extends Error {
  status: number;
  code: string;
  issues: ApiIssue[];

  constructor(status: number, code: string, message: string, issues: ApiIssue[] = []) {
    super(message);
    this.name = 'EditorApiError';
    this.status = status;
    this.code = code;
    this.issues = issues;
  }
}

/** Текст ошибки для показа пользователю (сеть, таймаут, прочее). */
export function describeError(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return 'неизвестная ошибка';
}

/** Операция, в которой адаптер вернул ошибку (для обработчика хоста). */
export type EditorApiOperation =
  | 'validate'
  | 'save'
  | 'load'
  | 'load-version'
  | 'import'
  | 'template-save'
  | 'template-create'
  | 'run-start'
  | 'run-events'
  | 'run-cancel'
  | 'run-resume'
  | 'runs-list'
  | 'run-trace';

/** Структурированное описание ошибки API, передаваемое обработчику хоста. */
export interface ApiErrorReport {
  operation: EditorApiOperation;
  message: string;
  status?: number;
  code?: string;
  issues?: ApiIssue[];
  /** Исходная ошибка (EditorApiError, ошибка сети и т.п.). */
  error: unknown;
}

export type ApiErrorHandler = (report: ApiErrorReport) => void;

/** Превращает любую ошибку API в отчёт для обработчика хоста. */
export function toApiErrorReport(operation: EditorApiOperation, error: unknown): ApiErrorReport {
  if (error instanceof EditorApiError) {
    return {
      operation,
      message: error.message,
      status: error.status,
      code: error.code,
      issues: error.issues,
      error,
    };
  }
  return { operation, message: describeError(error), error };
}

/**
 * Сообщает об ошибке API обработчику хоста, если он передан. Исключение в
 * самом обработчике не должно ломать редактор — оно гасится.
 */
export function reportApiError(
  handler: ApiErrorHandler | undefined,
  operation: EditorApiOperation,
  error: unknown,
): ApiErrorReport {
  const report = toApiErrorReport(operation, error);
  if (handler) {
    try {
      handler(report);
    } catch {
      // обработчик хоста не должен ронять редактор
    }
  }
  return report;
}
