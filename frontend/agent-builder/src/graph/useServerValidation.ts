/**
 * Debounce-проверка графа на сервере (волна 7, шаг 7.6):
 * изменение графа → пауза `VALIDATE_DEBOUNCE_MS` → `POST /validate/`
 * с телом `{graph_json}`. Предыдущий запрос отменяется (AbortController),
 * устаревший ответ не применяется. Первый рендер не проверяется: граф только
 * что получен с сервера. Сетевые ошибки не блокируют работу — показывается
 * сообщение, локальные правила продолжают работать.
 */

import { useEffect, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import { ApiError, describeError, validateGraphRequest } from '../island/api';
import type { ApiIssue } from '../island/api';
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
  url: string,
  csrfToken: string,
  graph: EditorGraphJson,
  enabled: boolean,
): ServerValidation {
  const [issues, setIssues] = useState<ApiIssue[]>([]);
  const [status, setStatus] = useState<ValidationStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const firstRender = useRef(true);

  useEffect(() => {
    if (!enabled) return;
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    if (typeof fetch !== 'function') {
      // Единственный синхронный setState в эффекте: констатация факта окружения
      // (fetch недоступен), а не каскадный рендер по изменившимся данным.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setStatus('skipped');
      return;
    }
    setIssues([]);
    setError(null);
    setStatus('pending');
    const controller = new AbortController();
    const timer = setTimeout(() => {
      validateGraphRequest(url, csrfToken, graph, controller.signal)
        .then((response) => {
          if (controller.signal.aborted) return;
          setIssues(Array.isArray(response.issues) ? response.issues : []);
          setError(null);
          setStatus('ok');
        })
        .catch((reason: unknown) => {
          if (controller.signal.aborted) return;
          if (reason instanceof DOMException && reason.name === 'AbortError') return;
          if (reason instanceof ApiError && reason.issues.length > 0) {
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
  }, [url, csrfToken, graph, enabled]);

  return { issues, status, error, setIssues };
}
