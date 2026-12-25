/**
 * Хук выполнения запуска (волна 7, шаг 7.11): создание запуска, опрос событий
 * по курсору `after_seq` (интервал ~1.5 с), отмена, решение HITL.
 *
 * Правила опроса:
 * - курсор — последний полученный `next_after_seq` (>= максимального seq);
 * - порция с `has_more=true` продолжается сразу (таймер 0 мс);
 * - терминальный статус (`is_terminal` или статус из TERMINAL_RUN_STATUSES)
 *   останавливает опрос и снимает активный узел;
 * - сетевая ошибка останавливает цепочку опроса и показывает сообщение с
 *   кнопкой «Повторить опрос» (без бесконечной загрузки);
 * - `stop()` шлёт POST cancel; успех/терминальный 409 останавливают опрос.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, describeError } from '../island/api';
import { cancelRun, createRun, fetchRunEvents, resumeRun } from './api';
import { activeNodeIdFromEvents, mergeRunEvents } from './runEvents';
import { isTerminalStatus } from './types';
import type { HumanResumePayload, RunEvent } from './types';

export const RUN_POLL_INTERVAL_MS = 1500;

export interface UseRunExecutionOptions {
  runsUrl: string;
  csrfToken: string;
  graphId: number;
  pollIntervalMs?: number;
}

export interface RunExecution {
  runId: number | null;
  status: string | null;
  events: RunEvent[];
  activeNodeId: string | null;
  terminal: boolean;
  starting: boolean;
  stopping: boolean;
  resuming: boolean;
  actionError: string | null;
  pollError: string | null;
  start: (input: Record<string, unknown>, version: number) => Promise<boolean>;
  stop: () => Promise<void>;
  resume: (payload: HumanResumePayload) => Promise<boolean>;
  retryPoll: () => void;
}

export function useRunExecution(options: UseRunExecutionOptions): RunExecution {
  const { runsUrl, csrfToken, graphId, pollIntervalMs = RUN_POLL_INTERVAL_MS } = options;

  const [runId, setRunId] = useState<number | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [terminal, setTerminal] = useState(false);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [resuming, setResuming] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const runIdRef = useRef<number | null>(null);
  const afterSeqRef = useRef(0);
  const terminalRef = useRef(false);
  const startingRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pollRef = useRef<(id: number) => void>(() => undefined);

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const abortRequest = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  const schedulePoll = useCallback(
    (id: number, delay: number) => {
      clearTimer();
      timerRef.current = setTimeout(() => {
        timerRef.current = null;
        pollRef.current(id);
      }, delay);
    },
    [clearTimer],
  );

  const markTerminal = useCallback(
    (nextStatus: string | null) => {
      terminalRef.current = true;
      setTerminal(true);
      if (nextStatus !== null) setStatus(nextStatus);
      clearTimer();
      abortRequest();
    },
    [abortRequest, clearTimer],
  );

  const pollOnce = useCallback(
    async (id: number) => {
      if (!mountedRef.current || runIdRef.current !== id || terminalRef.current) return;
      abortRequest();
      const controller = new AbortController();
      abortRef.current = controller;
      try {
        const response = await fetchRunEvents(runsUrl, id, afterSeqRef.current, controller.signal);
        if (!mountedRef.current || runIdRef.current !== id || controller.signal.aborted) return;
        abortRef.current = null;
        setPollError(null);
        if (typeof response.next_after_seq === 'number' && Number.isFinite(response.next_after_seq)) {
          afterSeqRef.current = Math.max(afterSeqRef.current, response.next_after_seq);
        } else if (response.events.length > 0) {
          afterSeqRef.current = Math.max(afterSeqRef.current, ...response.events.map((item) => item.seq));
        }
        if (response.events.length > 0) {
          const fresh = response.events;
          setEvents((previous) => mergeRunEvents(previous, fresh));
        }
        if (typeof response.status === 'string') setStatus(response.status);
        if (response.is_terminal || isTerminalStatus(response.status)) {
          markTerminal(typeof response.status === 'string' ? response.status : null);
          return;
        }
        schedulePoll(id, response.has_more ? 0 : pollIntervalMs);
      } catch (error) {
        if (controller.signal.aborted || !mountedRef.current || runIdRef.current !== id) return;
        abortRef.current = null;
        setPollError(`Не удалось получить события запуска: ${describeError(error)}`);
      }
    },
    [abortRequest, markTerminal, pollIntervalMs, runsUrl, schedulePoll],
  );

  useEffect(() => {
    pollRef.current = (id: number) => {
      void pollOnce(id);
    };
  }, [pollOnce]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearTimer();
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [clearTimer]);

  const start = useCallback(
    async (input: Record<string, unknown>, version: number): Promise<boolean> => {
      if (startingRef.current) return false;
      startingRef.current = true;
      setStarting(true);
      setActionError(null);
      setPollError(null);
      clearTimer();
      abortRequest();
      try {
        const response = await createRun(runsUrl, csrfToken, { graph: graphId, version, input });
        if (!mountedRef.current) return false;
        const run = response.run;
        runIdRef.current = run.id;
        afterSeqRef.current = 0;
        terminalRef.current = false;
        setRunId(run.id);
        setStatus(typeof run.status === 'string' ? run.status : null);
        setEvents([]);
        setTerminal(false);
        schedulePoll(run.id, 0);
        return true;
      } catch (error) {
        if (mountedRef.current) setActionError(`Не удалось запустить граф: ${describeError(error)}`);
        return false;
      } finally {
        startingRef.current = false;
        if (mountedRef.current) setStarting(false);
      }
    },
    [abortRequest, clearTimer, csrfToken, graphId, runsUrl, schedulePoll],
  );

  const stop = useCallback(async (): Promise<void> => {
    const id = runIdRef.current;
    if (id === null || terminalRef.current) return;
    setStopping(true);
    setActionError(null);
    try {
      const response = await cancelRun(runsUrl, csrfToken, id);
      if (!mountedRef.current || runIdRef.current !== id) return;
      if (isTerminalStatus(response.run.status)) {
        markTerminal(response.run.status);
      } else {
        setStatus(response.run.status);
      }
    } catch (error) {
      if (!mountedRef.current) return;
      if (error instanceof ApiError && error.code === 'run_terminal') {
        markTerminal(null);
        setActionError(error.message);
      } else {
        setActionError(`Не удалось остановить запуск: ${describeError(error)}`);
      }
    } finally {
      if (mountedRef.current) setStopping(false);
    }
  }, [csrfToken, markTerminal, runsUrl]);

  const resume = useCallback(
    async (payload: HumanResumePayload): Promise<boolean> => {
      const id = runIdRef.current;
      if (id === null) return false;
      setResuming(true);
      setActionError(null);
      try {
        const response = await resumeRun(runsUrl, csrfToken, id, payload);
        if (!mountedRef.current || runIdRef.current !== id) return false;
        const nextStatus = response.run.status;
        if (isTerminalStatus(nextStatus)) {
          markTerminal(nextStatus);
          return true;
        }
        setStatus(nextStatus);
        clearTimer();
        abortRequest();
        schedulePoll(id, 0);
        return true;
      } catch (error) {
        if (mountedRef.current) setActionError(`Не удалось отправить решение: ${describeError(error)}`);
        return false;
      } finally {
        if (mountedRef.current) setResuming(false);
      }
    },
    [abortRequest, clearTimer, csrfToken, markTerminal, runsUrl, schedulePoll],
  );

  const retryPoll = useCallback(() => {
    const id = runIdRef.current;
    if (id === null || terminalRef.current) return;
    setPollError(null);
    schedulePoll(id, 0);
  }, [schedulePoll]);

  const activeNodeId = useMemo(
    () => (terminal ? null : activeNodeIdFromEvents(events)),
    [events, terminal],
  );

  return {
    runId,
    status,
    events,
    activeNodeId,
    terminal,
    starting,
    stopping,
    resuming,
    actionError,
    pollError,
    start,
    stop,
    resume,
    retryPoll,
  };
}
