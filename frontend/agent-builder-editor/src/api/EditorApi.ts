/**
 * `EditorApi` — единственная точка внешних эффектов ядра редактора.
 *
 * Редактор не знает ни URL, ни токенов, ни CSRF: адаптер приложения (СОД —
 * `frontend/agent-builder/src/sodApi.ts`, GIP — отдельный адаптер в GIP-репо)
 * реализует этот интерфейс и маппит вызовы на свой транспорт/контракт
 * (в СОД — `/agent-builder/api/...`, в GIP — BFF `/api/agent-builder/*`).
 *
 * Ошибки: методы отклоняют промис с `EditorApiError` (статус, код, issues);
 * ядро показывает сообщение пользователю и уведомляет `onApiError` хоста.
 * 409 при сохранении — `EditorApiError` со `status: 409` и
 * `code: 'version_conflict'` (ядро предлагает загрузить актуальную версию
 * или сохранить как новую).
 *
 * Обновление графа/версий и запусков — только через этот интерфейс; ядро
 * само не вызывает `fetch`, не читает `window.location` (переход передаётся
 * через `onNavigate`/`api.editorUrlForGraph`) и не пишет в `localStorage`
 * ничего, кроме черновика графа (через `DraftStore`, по умолчанию
 * localStorage; токены туда не попадают).
 */

import type { EditorGraphJson } from '../graph/types';
import type {
  EventsResponse,
  HumanResumePayload,
  RunListResponse,
  RunSummary,
  TraceResponse,
} from '../execution/types';
import type {
  ApiIssue,
  GraphDetailResponse,
  ImportPayload,
  ImportResponse,
  SaveVersionResponse,
  ValidationResponse,
  VersionDetail,
} from './types';

export interface CreateRunPayload {
  graph: number;
  version: number;
  input: Record<string, unknown>;
}

export interface EditorApi {
  /** Валидация графа на сервере (`POST .../validate/`). */
  validateGraph(graph: EditorGraphJson, signal?: AbortSignal): Promise<ValidationResponse>;
  /** Сохранение новой версии: `base_version` — версия, с которой начато редактирование. */
  saveGraphVersion(
    graph: EditorGraphJson,
    baseVersion: number,
    signal?: AbortSignal,
  ): Promise<SaveVersionResponse>;
  /** Сводка графа и номер текущей версии (`GET .../graphs/<id>/`). */
  getGraphDetail(signal?: AbortSignal): Promise<GraphDetailResponse>;
  /** Конкретная версия графа целиком (`GET .../versions/<n>/`). */
  getGraphVersion(version: number, signal?: AbortSignal): Promise<{ version: VersionDetail }>;
  /** Атомарный импорт: новая версия открытого графа или новый граф. */
  importGraph(payload: ImportPayload, signal?: AbortSignal): Promise<ImportResponse>;
  /** Создать запуск сохранённой версии графа. */
  createRun(payload: CreateRunPayload, signal?: AbortSignal): Promise<{ run: RunSummary }>;
  /** Запуски графа (только чтение). */
  listRuns(signal?: AbortSignal): Promise<RunListResponse>;
  /** Порция событий запуска по курсору `after_seq` (только чтение). */
  getRunEvents(runId: number, afterSeq: number, signal?: AbortSignal): Promise<EventsResponse>;
  /** Отмена активного запуска. */
  cancelRun(runId: number, signal?: AbortSignal): Promise<{ run: RunSummary }>;
  /** Решение человека (approve/reject/edit) для HITL. */
  resumeRun(
    runId: number,
    payload: HumanResumePayload,
    signal?: AbortSignal,
  ): Promise<{ run: RunSummary }>;
  /** Сохранённая трасса запуска (только чтение, без вызовов инструментов/LLM). */
  getRunTrace(runId: number, signal?: AbortSignal): Promise<TraceResponse>;
  /**
   * URL страницы редактора графа (для перехода после создания графа из
   * шаблона). Ядро не знает маршрутов приложения.
   */
  editorUrlForGraph(graphId: number): string;
  /**
   * Переход на страницу редактора/маршрут приложения (например, после
   * создания графа из шаблона). Ядро не трогает window.location само.
   */
  navigate(url: string): void;
}

/** Ре-экспорт типов замечаний для адаптеров и тестов. */
export type { ApiIssue };
