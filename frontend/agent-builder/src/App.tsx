import { useMemo } from 'react';
import { GraphEditor } from './canvas/GraphEditor';
import type { GraphJson } from './graph/types';
import { readInitialGraph, readIslandConfig } from './island/config';
import type { IslandConfig } from './island/config';

type IslandLoadResult =
  | { ok: true; config: IslandConfig; initialGraph: GraphJson | null }
  | { ok: false; message: string };

/**
 * Точка входа React-острова (волна 7): монтируется в #agent-builder-root,
 * читает data-* контейнера и встроенный graph_json, передаёт их в GraphEditor
 * (холст React Flow, кастомные узлы, палитра, связи). Инспектор и сохранение —
 * шаги 7.6+.
 */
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

export function App() {
  const result = useMemo(() => loadIsland(), []);

  if (!result.ok) {
    return (
      <section className="agent-builder" role="alert">
        <p className="alert alert-danger mb-0">{result.message}</p>
      </section>
    );
  }

  const { config, initialGraph } = result;
  return <GraphEditor config={config} initialGraph={initialGraph} canWrite={config.canWrite} />;
}
