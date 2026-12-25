/**
 * Панель выполнения в острове (волна 7, шаг 7.11): «Запустить» (недоступно
 * при ошибках валидации; при dirty — выбор «сохранить и запустить» или
 * «запустить сохранённую версию»), форма входа JSON, «Остановить» → cancel,
 * статус, опрос событий с after_seq (хук useRunExecution), панель трассы,
 * форма HITL при paused_human и блок воспроизведения завершённого запуска.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import type { GraphEdge } from '../graph/types';
import type { EditorApi } from '../api/EditorApi';
import type { ApiErrorHandler } from '../api/types';
import { HitlForm } from './HitlForm';
import { ReplayPanel } from './ReplayPanel';
import { TraceList } from './TraceList';
import {
  describeRunEvent,
  formatNumber,
  humanRequestFromEvents,
} from './runEvents';
import type { HumanRequest } from './runEvents';
import { useRunExecution } from './useRunExecution';
import { runStatusLabel } from './types';
import type { HumanResumePayload, RunHighlight } from './types';

export interface ExecutionPanelProps {
  api: EditorApi;
  graphId: number;
  version: number | null;
  canWrite: boolean;
  dirty: boolean;
  errorCount: number;
  graphEdges: readonly GraphEdge[];
  onHighlight: (highlight: RunHighlight | null) => void;
  /** Сохранить граф перед запуском; возвращает номер сохранённой версии или null. */
  onSaveForRun: () => Promise<number | null>;
  pollIntervalMs?: number;
  onApiError?: ApiErrorHandler;
}

function parseRunInput(text: string): { ok: true; value: Record<string, unknown> } | { ok: false; message: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, message: 'Входные данные должны быть корректным JSON.' };
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    return { ok: false, message: 'Входные данные должны быть JSON-объектом, например {"query": "…"}.' };
  }
  return { ok: true, value: parsed as Record<string, unknown> };
}

const EMPTY_HUMAN_REQUEST: HumanRequest = { nodeId: null, message: '', options: [], data: null };

export function ExecutionPanel({
  api,
  graphId,
  version,
  canWrite,
  dirty,
  errorCount,
  graphEdges,
  onHighlight,
  onSaveForRun,
  pollIntervalMs,
  onApiError,
}: ExecutionPanelProps) {
  const execution = useRunExecution({
    api,
    graphId,
    pollIntervalMs,
    onApiError,
  });
  const [inputText, setInputText] = useState('{}');
  const [inputError, setInputError] = useState<string | null>(null);
  const [pendingInput, setPendingInput] = useState<Record<string, unknown> | null>(null);
  const [dirtyDialog, setDirtyDialog] = useState(false);
  const [savingForRun, setSavingForRun] = useState(false);
  const [dirtyError, setDirtyError] = useState<string | null>(null);
  const [replayHighlight, setReplayHighlight] = useState<RunHighlight | null>(null);

  const handleReplayHighlight = useCallback((highlight: RunHighlight | null) => {
    setReplayHighlight(highlight);
  }, []);

  useEffect(() => {
    if (replayHighlight) {
      onHighlight(replayHighlight);
      return;
    }
    onHighlight(execution.activeNodeId ? { nodeId: execution.activeNodeId, tone: 'run' } : null);
  }, [replayHighlight, execution.activeNodeId, onHighlight]);

  useEffect(() => () => onHighlight(null), [onHighlight]);

  const running = execution.runId !== null && !execution.terminal;
  const startDisabled =
    !canWrite || errorCount > 0 || version === null || execution.starting || running;
  const startTitle =
    errorCount > 0
      ? 'Исправьте ошибки валидации перед запуском'
      : version === null
        ? 'Сначала сохраните граф — запуск идёт по сохранённой версии'
        : !canWrite
          ? 'Недостаточно прав для запуска'
          : running
            ? 'Запуск уже выполняется'
            : undefined;

  const humanRequest = useMemo(
    () => humanRequestFromEvents(execution.events) ?? EMPTY_HUMAN_REQUEST,
    [execution.events],
  );

  const tokensSummary = useMemo(() => {
    let tokensIn = 0;
    let tokensOut = 0;
    let has = false;
    let finished: ReturnType<typeof describeRunEvent> | null = null;
    for (const event of execution.events) {
      if (event.type === 'token.usage') {
        const d = describeRunEvent(event);
        if (d.tokensIn !== null) {
          tokensIn += d.tokensIn;
          has = true;
        }
        if (d.tokensOut !== null) {
          tokensOut += d.tokensOut;
          has = true;
        }
      }
      if (event.type === 'run.finished') finished = describeRunEvent(event);
    }
    if (finished) {
      if (finished.tokensIn !== null) {
        tokensIn = finished.tokensIn;
        has = true;
      }
      if (finished.tokensOut !== null) {
        tokensOut = finished.tokensOut;
        has = true;
      }
    }
    return has ? { tokensIn, tokensOut, total: tokensIn + tokensOut } : null;
  }, [execution.events]);

  function handleStartClick(): void {
    if (startDisabled) return;
    const parsed = parseRunInput(inputText);
    if (!parsed.ok) {
      setInputError(parsed.message);
      return;
    }
    setInputError(null);
    setDirtyError(null);
    if (dirty) {
      setPendingInput(parsed.value);
      setDirtyDialog(true);
      return;
    }
    void execution.start(parsed.value, version as number);
  }

  async function handleSaveAndStart(): Promise<void> {
    if (pendingInput === null || savingForRun) return;
    setSavingForRun(true);
    setDirtyError(null);
    try {
      const savedVersion = await onSaveForRun();
      if (savedVersion === null) {
        setDirtyError('Не удалось сохранить граф — запуск не создан.');
        return;
      }
      setDirtyDialog(false);
      setPendingInput(null);
      await execution.start(pendingInput, savedVersion);
    } finally {
      setSavingForRun(false);
    }
  }

  function handleStartSaved(): void {
    if (pendingInput === null || version === null) return;
    setDirtyDialog(false);
    setPendingInput(null);
    void execution.start(pendingInput, version);
  }

  function handleResume(payload: HumanResumePayload): void {
    void execution.resume(payload);
  }

  const showHitl = execution.status === 'paused_human' && !execution.terminal;

  return (
    <section
      className="agent-builder__execution card card-body"
      data-testid="execution-panel"
      aria-label="Выполнение запуска"
    >
      <div className="agent-builder__execution-head d-flex flex-wrap gap-2 align-items-center">
        <h3 className="h6 mb-0">Выполнение запуска</h3>
        <p
          className="agent-builder__run-status small mb-0"
          role="status"
          data-testid="run-status"
          data-status={execution.status ?? undefined}
          data-run-id={execution.runId ?? undefined}
          data-terminal={execution.terminal ? 'true' : 'false'}
        >
          {execution.runId === null
            ? 'Запуск ещё не создан'
            : `Запуск #${execution.runId}: ${runStatusLabel(execution.status)} (${execution.status ?? '—'})`}
          {execution.runId !== null
            ? execution.terminal
              ? ' · опрос остановлен'
              : ' · опрос событий…'
            : ''}
        </p>
      </div>

      <label className="agent-builder__run-input d-block mb-2">
        <span className="small">Входные данные запуска (JSON-объект)</span>
        <textarea
          className="form-control form-control-sm agent-builder__code"
          data-testid="run-input"
          rows={2}
          value={inputText}
          spellCheck={false}
          aria-invalid={inputError ? true : undefined}
          onChange={(event) => setInputText(event.target.value)}
        />
      </label>
      {inputError ? (
        <p className="text-danger small mb-2" role="alert" data-testid="run-input-error">
          {inputError}
        </p>
      ) : null}

      <div className="agent-builder__run-actions d-flex flex-wrap gap-2 align-items-center mb-2">
        <button
          type="button"
          className="btn btn-sm btn-primary"
          data-testid="run-start"
          onClick={handleStartClick}
          disabled={startDisabled}
          title={startTitle}
        >
          {execution.starting ? 'Запуск…' : 'Запустить'}
        </button>
        {running ? (
          <button
            type="button"
            className="btn btn-sm btn-outline-danger"
            data-testid="run-stop"
            onClick={() => void execution.stop()}
            disabled={!canWrite || execution.stopping}
          >
            {execution.stopping ? 'Остановка…' : 'Остановить'}
          </button>
        ) : null}
        {version !== null ? (
          <span className="small text-secondary" data-testid="run-version">
            Запуск по сохранённой версии {version}
          </span>
        ) : null}
      </div>

      {dirtyDialog ? (
        <div
          className="agent-builder__warning alert alert-warning py-2 px-3 mb-2"
          role="alertdialog"
          aria-label="Несохранённые изменения перед запуском"
          data-testid="run-dirty-dialog"
        >
          <p className="small mb-2">
            Есть несохранённые изменения. Запуск выполняется по сохранённой версии графа.
          </p>
          <div className="d-flex flex-wrap gap-2">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              data-testid="run-save-and-start"
              onClick={() => void handleSaveAndStart()}
              disabled={savingForRun}
            >
              Сохранить и запустить
            </button>
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              data-testid="run-start-saved"
              onClick={handleStartSaved}
              disabled={savingForRun || version === null}
              title={version === null ? 'Сохранённых версий ещё нет' : undefined}
            >
              Запустить сохранённую версию{version !== null ? ` v${version}` : ''}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-outline-secondary"
              data-testid="run-dirty-cancel"
              onClick={() => {
                setDirtyDialog(false);
                setPendingInput(null);
                setDirtyError(null);
              }}
              disabled={savingForRun}
            >
              Отмена
            </button>
          </div>
          {dirtyError ? (
            <p className="text-danger small mb-0 mt-2" role="alert" data-testid="run-dirty-error">
              {dirtyError}
            </p>
          ) : null}
        </div>
      ) : null}

      {execution.actionError ? (
        <p className="text-danger small mb-2" role="alert" data-testid="run-error">
          {execution.actionError}
        </p>
      ) : null}
      {execution.pollError ? (
        <p className="text-danger small mb-2" role="alert" data-testid="run-poll-error">
          {execution.pollError}{' '}
          <button
            type="button"
            className="btn btn-sm btn-link"
            data-testid="run-poll-retry"
            onClick={execution.retryPoll}
          >
            Повторить опрос
          </button>
        </p>
      ) : null}

      {showHitl ? (
        <HitlForm
          key={`${execution.runId ?? 'run'}-${humanRequest.nodeId ?? ''}`}
          request={humanRequest}
          resuming={execution.resuming}
          error={execution.actionError}
          onSubmit={handleResume}
        />
      ) : null}

      {execution.runId !== null ? (
        <div className="agent-builder__run-results">
          {tokensSummary ? (
            <p className="small mb-1" data-testid="run-tokens">
              Токены: вход {formatNumber(tokensSummary.tokensIn)}, выход{' '}
              {formatNumber(tokensSummary.tokensOut)}, всего {formatNumber(tokensSummary.total)}
            </p>
          ) : null}
          <TraceList events={execution.events} />
        </div>
      ) : null}

      <ReplayPanel
        key={execution.runId ?? 'no-run'}
        api={api}
        graphEdges={graphEdges}
        onHighlight={handleReplayHighlight}
        completedRunId={execution.runId !== null && execution.terminal ? execution.runId : null}
        onApiError={onApiError}
      />
    </section>
  );
}
