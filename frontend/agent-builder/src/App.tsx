/**
 * Тонкая обёртка React-острова СОД (волна 2.4A, задача 5.2): монтируется в
 * `#agent-builder-root`, читает data-* контейнера и встроенный graph_json,
 * создаёт SOD-адаптер `EditorApi` (fetch к `/agent-builder/api/...`, CSRF из
 * data-csrf-token, разбор конверта ошибок) и рендерит `AgentBuilderEditor` из
 * пакета `@sod/agent-builder-editor`. Вся логика редактора — в пакете; здесь
 * только контракт с Django-шаблоном и отображение ошибок API, дошедших до
 * обработчика `onApiError` (плюс проброс наружу через проп `onApiError`).
 */
import { useCallback, useMemo, useState } from 'react';
import { AgentBuilderEditor } from '@sod/agent-builder-editor';
import type { ApiErrorReport, GraphJson } from '@sod/agent-builder-editor';
import { readInitialGraph, readIslandConfig } from './island/config';
import type { IslandConfig } from './island/config';
import { createSodEditorApi } from './sodApi';

type IslandLoadResult =
  | { ok: true; config: IslandConfig; initialGraph: GraphJson | null }
  | { ok: false; message: string };

function loadIsland(): IslandLoadResult {
  const root = document.getElementById('agent-builder-root');
  if (!root) {
    return { ok: false, message: 'Конструктор ИИ-агентов: не найден контейнер #agent-builder-root.' };
  }
  try {
    const config = readIslandConfig(root);
    const initialGraph = readInitialGraph(config.initialGraphElementId);
    return { ok: true, config, initialGraph };
  } catch (error) {
    return {
      ok: false,
      message: error instanceof Error ? error.message : 'Не удалось прочитать параметры страницы.',
    };
  }
}

export interface AppProps {
  /** Дополнительный обработчик ошибок API (для логирования/тестов хоста). */
  onApiError?: (report: ApiErrorReport) => void;
}

export function App({ onApiError }: AppProps = {}) {
  const result = useMemo(() => loadIsland(), []);
  const api = useMemo(
    () => (result.ok ? createSodEditorApi(result.config) : null),
    [result],
  );
  const [hostErrors, setHostErrors] = useState<ApiErrorReport[]>([]);
  const handleApiError = useCallback(
    (report: ApiErrorReport) => {
      setHostErrors((previous) => [...previous.slice(-3), report]);
      onApiError?.(report);
    },
    [onApiError],
  );

  if (!result.ok || api === null) {
    return (
      <section className="agent-builder" role="alert">
        <p className="alert alert-danger mb-0">
          {result.ok ? 'Не удалось создать адаптер API.' : result.message}
        </p>
      </section>
    );
  }

  const { config, initialGraph } = result;
  const lastError = hostErrors.length > 0 ? hostErrors[hostErrors.length - 1] : null;
  return (
    <>
      {lastError ? (
        <div
          className="agent-builder-host-errors"
          data-testid="host-api-errors"
          role="alert"
          data-operation={lastError.operation}
        >
          <p className="alert alert-danger mb-0 py-2 px-3">
            Конструктор ИИ-агентов: ошибка API ({lastError.operation}) — {lastError.message}
          </p>
        </div>
      ) : null}
      <AgentBuilderEditor
        api={api}
        config={config}
        initialGraph={initialGraph}
        canWrite={config.canWrite}
        onApiError={handleApiError}
      />
    </>
  );
}
