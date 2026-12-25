/**
 * Воспроизведение завершённого запуска (волна 7, шаг 7.13): выбор запуска из
 * списка завершённых либо кнопка «Воспроизвести» для только что завершённого,
 * загрузка сохранённой трассы `GET .../trace/`, шаги вперёд/назад, данные шага
 * (вход/выход/длительность/токены) и подсветка узла/связи на холсте.
 *
 * Во время воспроизведения выполняются ТОЛЬКО GET-запросы сохранённых данных:
 * инструменты, LLM и POST-запросы запуска/отмены/resume не вызываются.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { GraphEdge } from '../graph/types';
import { describeError, reportApiError } from '../api/types';
import type { ApiErrorHandler } from '../api/types';
import type { EditorApi } from '../api/EditorApi';
import { formatDuration, formatNumber } from './runEvents';
import { buildReplaySteps } from './replay';
import type { ReplayStep } from './replay';
import { isTerminalStatus, runStatusLabel } from './types';
import type { RunHighlight, RunSummary, TraceResponse } from './types';

export interface ReplayPanelProps {
  api: EditorApi;
  graphEdges: readonly GraphEdge[];
  onHighlight: (highlight: RunHighlight | null) => void;
  /** Завершённый запуск текущей сессии — быстрая кнопка «Воспроизвести». */
  completedRunId: number | null;
  onApiError?: ApiErrorHandler;
}

function jsonText(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function stepRows(step: ReplayStep): Array<[string, string]> {
  const rows: Array<[string, string]> = [
    ['Событие', `${step.label} (${step.type})`],
    ['seq', String(step.seq)],
    [
      'Узел',
      step.nodeId ? `${step.nodeId}${step.nodeType ? ` · ${step.nodeType}` : ''}` : '—',
    ],
    ['Статус', step.status ?? '—'],
    ['Длительность', formatDuration(step.durationMs)],
    [
      'Токены',
      step.tokensTotal !== null
        ? `${step.tokensTotal} (вход ${formatNumber(step.tokensIn)}, выход ${formatNumber(step.tokensOut)})`
        : '—',
    ],
  ];
  if (step.model) rows.push(['Модель', step.model]);
  if (step.toolName) rows.push(['Инструмент', step.toolName]);
  if (step.decision) rows.push(['Решение', step.decision]);
  if (step.comment) rows.push(['Комментарий', step.comment]);
  if (step.runStatus) rows.push(['Итоговый статус', runStatusLabel(step.runStatus)]);
  if (step.errorCode) {
    rows.push([
      'Ошибка',
      `${step.errorCode}${step.errorMessage ? `: ${step.errorMessage}` : ''}`,
    ]);
  }
  if (step.span) rows.push(['Спан', `${step.span.kind} · ${step.span.name} · ${step.span.status}`]);
  return rows;
}

export function ReplayPanel({
  api,
  graphEdges,
  onHighlight,
  completedRunId,
  onApiError,
}: ReplayPanelProps) {
  const [listOpen, setListOpen] = useState(false);
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [trace, setTrace] = useState<TraceResponse | null>(null);
  const [steps, setSteps] = useState<ReplayStep[]>([]);
  const [index, setIndex] = useState(0);
  const [activeRunId, setActiveRunId] = useState<number | null>(null);
  const [traceLoading, setTraceLoading] = useState(false);
  const [traceError, setTraceError] = useState<string | null>(null);
  const listAbortRef = useRef<AbortController | null>(null);
  const traceAbortRef = useRef<AbortController | null>(null);

  useEffect(
    () => () => {
      listAbortRef.current?.abort();
      traceAbortRef.current?.abort();
      onHighlight(null);
    },
    [onHighlight],
  );

  async function loadList(): Promise<void> {
    setListLoading(true);
    setListError(null);
    listAbortRef.current?.abort();
    const controller = new AbortController();
    listAbortRef.current = controller;
    try {
      const response = await api.listRuns(controller.signal);
      if (controller.signal.aborted) return;
      const finished = response.runs
        .filter((run) => isTerminalStatus(run.status))
        .sort((a, b) => b.id - a.id);
      setRuns(finished);
    } catch (error) {
      if (!controller.signal.aborted) {
        reportApiError(onApiError, 'runs-list', error);
        setListError(`Не удалось загрузить запуски: ${describeError(error)}`);
      }
    } finally {
      if (!controller.signal.aborted) setListLoading(false);
    }
  }

  function toggleList(): void {
    const next = !listOpen;
    setListOpen(next);
    if (next) void loadList();
  }

  async function openReplay(id: number): Promise<void> {
    setTraceError(null);
    setTraceLoading(true);
    traceAbortRef.current?.abort();
    const controller = new AbortController();
    traceAbortRef.current = controller;
    try {
      const loaded = await api.getRunTrace(id, controller.signal);
      if (controller.signal.aborted) return;
      setTrace(loaded);
      setSteps(buildReplaySteps(loaded.events, loaded.spans, graphEdges));
      setIndex(0);
      setActiveRunId(id);
    } catch (error) {
      if (!controller.signal.aborted) {
        reportApiError(onApiError, 'run-trace', error);
        setTraceError(`Не удалось загрузить трассу запуска #${id}: ${describeError(error)}`);
      }
    } finally {
      if (!controller.signal.aborted) setTraceLoading(false);
    }
  }

  const closeReplay = useCallback(() => {
    traceAbortRef.current?.abort();
    traceAbortRef.current = null;
    setTraceLoading(false);
    setActiveRunId(null);
    setTrace(null);
    setSteps([]);
    setIndex(0);
    onHighlight(null);
  }, [onHighlight]);

  const currentStep =
    activeRunId !== null && steps.length > 0 ? steps[Math.min(index, steps.length - 1)] : null;

  useEffect(() => {
    if (!currentStep) return;
    onHighlight({ nodeId: currentStep.nodeId, tone: 'replay', edgeIds: currentStep.edgeIds });
  }, [currentStep, onHighlight]);

  const rows = useMemo(() => (currentStep ? stepRows(currentStep) : []), [currentStep]);

  return (
    <div className="agent-builder__replay-block" data-testid="replay-block">
      <div className="agent-builder__replay-toolbar d-flex flex-wrap gap-2 align-items-center">
        <button
          type="button"
          className="btn btn-sm btn-outline-secondary"
          data-testid="replay-runs-toggle"
          aria-expanded={listOpen}
          onClick={toggleList}
        >
          Завершённые запуски
        </button>
        {completedRunId !== null ? (
          <button
            type="button"
            className="btn btn-sm btn-outline-primary"
            data-testid="replay-run"
            onClick={() => void openReplay(completedRunId)}
          >
            Воспроизвести запуск #{completedRunId}
          </button>
        ) : null}
        {traceLoading ? (
          <span className="small text-secondary" role="status" data-testid="replay-loading">
            Загрузка трассы…
          </span>
        ) : null}
      </div>

      {listOpen ? (
        <div
          className="agent-builder__replay-list"
          data-testid="replay-runs"
          role="region"
          aria-label="Завершённые запуски"
        >
          {listLoading ? (
            <p className="small text-secondary mb-0" data-testid="replay-runs-loading">
              Загрузка запусков…
            </p>
          ) : null}
          {listError ? (
            <p className="text-danger small mb-0" role="alert" data-testid="replay-runs-error">
              {listError}{' '}
              <button type="button" className="btn btn-sm btn-link" onClick={() => void loadList()}>
                Повторить
              </button>
            </p>
          ) : null}
          {!listLoading && !listError && runs !== null && runs.length === 0 ? (
            <p className="small text-secondary mb-0" data-testid="replay-runs-empty">
              Завершённых запусков нет.
            </p>
          ) : null}
          {runs !== null && runs.length > 0 ? (
            <ul className="list-unstyled mb-0 agent-builder__events">
              {runs.map((run) => (
                <li key={run.id}>
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary agent-builder__replay-run"
                    data-testid={`replay-run-${run.id}`}
                    onClick={() => void openReplay(run.id)}
                  >
                    Запуск #{run.id} · {runStatusLabel(run.status)} · версия{' '}
                    {run.graph_version ?? '—'}
                    {run.created_at ? ` · ${run.created_at}` : ''}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {traceError ? (
        <p className="text-danger small mb-0" role="alert" data-testid="replay-error">
          {traceError}
        </p>
      ) : null}

      {activeRunId !== null && steps.length === 0 && !traceLoading ? (
        <p className="small text-secondary mb-0" data-testid="replay-empty">
          В сохранённой трассе запуска #{activeRunId} нет событий.
        </p>
      ) : null}

      {currentStep && trace ? (
        <section
          className="agent-builder__replay card card-body"
          data-testid="replay-panel"
          aria-label="Воспроизведение запуска"
        >
          <header className="d-flex flex-wrap gap-2 align-items-center justify-content-between mb-1">
            <h3 className="h6 mb-0">
              Воспроизведение запуска #{activeRunId} ·{' '}
              {runStatusLabel(typeof trace.run.status === 'string' ? trace.run.status : null)}
            </h3>
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              data-testid="replay-close"
              onClick={closeReplay}
            >
              Закрыть воспроизведение
            </button>
          </header>
          <p className="small text-secondary mb-2">
            Только чтение сохранённой трассы: инструменты и LLM не вызываются.
          </p>
          <p className="small mb-2" data-testid="replay-summary">
            Итог: токены {formatNumber(trace.summary.tokens_in)} / {formatNumber(trace.summary.tokens_out)},{' '}
            длительность {formatDuration(trace.summary.duration_ms)}, спанов{' '}
            {trace.summary.spans_count}, событий {trace.summary.events_count}
          </p>
          <div className="agent-builder__replay-controls d-flex flex-wrap gap-2 align-items-center mb-2">
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              data-testid="replay-prev"
              disabled={index <= 0}
              onClick={() => setIndex((value) => Math.max(0, value - 1))}
            >
              Шаг назад
            </button>
            <span className="small" role="status" data-testid="replay-progress">
              Шаг {index + 1} из {steps.length}
            </span>
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              data-testid="replay-next"
              disabled={index >= steps.length - 1}
              onClick={() => setIndex((value) => Math.min(steps.length - 1, value + 1))}
            >
              Шаг вперёд
            </button>
          </div>
          <div
            data-testid="replay-step"
            data-seq={currentStep.seq}
            data-type={currentStep.type}
            data-node-id={currentStep.nodeId ?? undefined}
            data-status={currentStep.status ?? undefined}
          >
            <dl className="agent-builder__step-data mb-2">
              {rows.map(([term, value]) => (
                <div key={term} className="agent-builder__step-row">
                  <dt>{term}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
            {currentStep.input !== null && currentStep.input !== undefined ? (
              <div className="mb-2">
                <div className="small text-secondary">Вход шага (сохранённые данные, маскировано)</div>
                <pre className="agent-builder__json" data-testid="replay-step-input">
                  {jsonText(currentStep.input)}
                </pre>
              </div>
            ) : null}
            {currentStep.output !== null && currentStep.output !== undefined ? (
              <div className="mb-2">
                <div className="small text-secondary">
                  Выход шага (сохранённые данные, маскировано)
                </div>
                <pre className="agent-builder__json" data-testid="replay-step-output">
                  {jsonText(currentStep.output)}
                </pre>
              </div>
            ) : null}
          </div>
        </section>
      ) : null}
    </div>
  );
}
