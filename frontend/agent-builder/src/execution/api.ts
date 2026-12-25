/**
 * HTTP-запросы запусков (волна 7, шаги 7.11 и 7.13) поверх `island/api.ts`.
 *
 * Все URL строятся от `config.api.runs` (`/agent-builder/api/runs/`):
 * - POST runs/ — создание запуска (`{graph, version, input}`);
 * - GET runs/<id>/events/?after_seq=N — порция событий по курсору;
 * - POST runs/<id>/cancel/ — отмена; POST runs/<id>/resume/ — решение HITL;
 * - GET runs/<id>/trace/ — сохранённая трасса (спаны, события, итог);
 * - GET runs/?graph=<id> — список запусков графа (фильтр по статусу — на клиенте).
 * GET-запросы для воспроизведения не создают запусков и не вызывают инструменты.
 */

import { apiRequest } from '../island/api';
import type {
  EventsResponse,
  HumanResumePayload,
  RunListResponse,
  RunSummary,
  TraceResponse,
} from './types';

function trimSlash(url: string): string {
  return url.replace(/\/+$/, '');
}

export function runDetailUrl(runsUrl: string, runId: number): string {
  return `${trimSlash(runsUrl)}/${runId}/`;
}

export function runEventsUrl(runsUrl: string, runId: number, afterSeq: number): string {
  return `${runDetailUrl(runsUrl, runId)}events/?after_seq=${Math.max(0, Math.floor(afterSeq))}`;
}

export function runCancelUrl(runsUrl: string, runId: number): string {
  return `${runDetailUrl(runsUrl, runId)}cancel/`;
}

export function runResumeUrl(runsUrl: string, runId: number): string {
  return `${runDetailUrl(runsUrl, runId)}resume/`;
}

export function runTraceUrl(runsUrl: string, runId: number): string {
  return `${runDetailUrl(runsUrl, runId)}trace/`;
}

export function runsListUrl(runsUrl: string, graphId?: number): string {
  const base = `${trimSlash(runsUrl)}/`;
  return graphId === undefined ? base : `${base}?graph=${graphId}`;
}

export interface CreateRunPayload {
  graph: number;
  version: number;
  input: Record<string, unknown>;
}

/** `POST runs/` — создать запуск версии графа. */
export function createRun(
  runsUrl: string,
  csrfToken: string,
  payload: CreateRunPayload,
): Promise<{ run: RunSummary }> {
  return apiRequest<{ run: RunSummary }>(`${trimSlash(runsUrl)}/`, {
    method: 'POST',
    body: payload,
    csrfToken,
  });
}

/** `GET runs/<id>/events/?after_seq=N` — события после курсора. */
export function fetchRunEvents(
  runsUrl: string,
  runId: number,
  afterSeq: number,
  signal?: AbortSignal,
): Promise<EventsResponse> {
  return apiRequest<EventsResponse>(runEventsUrl(runsUrl, runId, afterSeq), { signal });
}

/** `POST runs/<id>/cancel/` — отменить активный запуск. */
export function cancelRun(
  runsUrl: string,
  csrfToken: string,
  runId: number,
): Promise<{ run: RunSummary }> {
  return apiRequest<{ run: RunSummary }>(runCancelUrl(runsUrl, runId), {
    method: 'POST',
    body: {},
    csrfToken,
  });
}

/** `POST runs/<id>/resume/` — решение человека (approve/reject/edit). */
export function resumeRun(
  runsUrl: string,
  csrfToken: string,
  runId: number,
  payload: HumanResumePayload,
): Promise<{ run: RunSummary }> {
  return apiRequest<{ run: RunSummary }>(runResumeUrl(runsUrl, runId), {
    method: 'POST',
    body: payload,
    csrfToken,
  });
}

/** `GET runs/<id>/trace/` — сохранённая трасса (только чтение). */
export function fetchRunTrace(
  runsUrl: string,
  runId: number,
  signal?: AbortSignal,
): Promise<TraceResponse> {
  return apiRequest<TraceResponse>(runTraceUrl(runsUrl, runId), { signal });
}

/** `GET runs/?graph=<id>` — запуски графа (только чтение). */
export function listGraphRuns(
  runsUrl: string,
  graphId: number,
  signal?: AbortSignal,
): Promise<RunListResponse> {
  return apiRequest<RunListResponse>(runsListUrl(runsUrl, graphId), { signal });
}
