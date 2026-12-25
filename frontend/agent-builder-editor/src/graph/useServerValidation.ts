/**
 * Debounce-проверка графа на сервере (волна 7, шаг 7.6; пакет 5.1–5.2):
 * изменение графа → пауза `VALIDATE_DEBOUNCE_MS` → `api.validateGraph(graph,
 * signal)` (адаптер СОД шлёт `POST /validate/` с телом `{graph_json}`).
 * Предыдущий запрос отменяется (AbortController), устаревший ответ не
 * применяется. Первый рендер не проверяется: граф только что получен с
 * сервера (включая повторный запуск эффекта в StrictMode на том же стартовом
 * графе). Сетевые ошибки не блокируют работу — показывается сообщение,
 * локальные правила продолжают работать; ошибка уходит в `onApiError`.
 */

import { useEffect, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import { EditorApiError, describeError, reportApiError } from '../api/types';
import type { ApiErrorHandler, ApiIssue } from '../api/types';
import type { EditorApi } from '../api/EditorApi';
import type { EditorGraphJson } from './types';

export const VALIDATE_DEBOUNCE_MS = 400;

export type ValidationStatus = 'idle' | 'pending' | 'ok' | 'error' | 'skipped';

export interface ServerValidation {
  issues: ApiIssue[];
  status: ValidationStatus;
  error: string | null;
  setIssues: Dispatch<SetStateAction<ApiIssue[]>>;
}

export function useServerValidation(
  api: EditorApi,
  graph: EditorGraphJson,
  enabled: boolean,
  onApiError?: ApiErrorHandler,
): ServerValidation {
  const [issues, setIssues] = useState<ApiIssue[]>([]);
  const [status, setStatus] = useState<ValidationStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const firstRender = useRef(true);
  const initialGraph = useRef(graph);
  const graphChanged = useRef(false);

  useEffect(() => {
    if (!enabled) return;
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    // StrictMode в dev дважды запускает эффект на монтировании: без этой
    // проверки «первый рендер» пропускался бы только один раз, и остров
    // отправлял бы POST /validate/ на граф, только что полученный с сервера.
    if (graph === initialGraph.current && !graphChanged.current) return;
    if (graph !== initialGraph.current) graphChanged.current = true;
    setIssues([]);
    setError(null);
    setStatus('pending');
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api
        .validateGraph(graph, controller.signal)
        .then((response) => {
          if (controller.signal.aborted) return;
          setIssues(Array.isArray(response.issues) ? response.issues : []);
          setError(null);
          setStatus('ok');
        })
        .catch((reason: unknown) => {
          if (controller.signal.aborted) return;
          if (reason instanceof DOMException && reason.name === 'AbortError') return;
          reportApiError(onApiError, 'validate', reason);
          if (reason instanceof EditorApiError && reason.issues.length > 0) {
            setIssues(reason.issues);
            setError(reason.message);
          } else {
            setError(`Не удалось проверить граф на сервере: ${describeError(reason)}`);
          }
          setStatus('error');
        });
    }, VALIDATE_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [api, graph, enabled, onApiError]);

  return { issues, status, error, setIssues };
}
