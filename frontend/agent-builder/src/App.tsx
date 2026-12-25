import { useMemo } from 'react';
import type { GraphJson } from './graph/types';
import { readInitialGraph, readIslandConfig } from './island/config';
import type { IslandConfig } from './island/config';
import { GRAPH_MODE_LABELS } from './schema/constants';

type IslandLoadResult =
  | { ok: true; config: IslandConfig; initialGraph: GraphJson | null }
  | { ok: false; message: string };

/**
 * Заглушка React-острова (волна 7, шаги 7.1–7.2): монтируется в
 * #agent-builder-root, читает data-* контейнера и встроенный graph_json.
 * Холст, палитра, инспектор и сохранение — шаги 7.3+.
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
  const result = useMemo(loadIsland, []);

  if (!result.ok) {
    return (
      <section className="agent-builder" role="alert">
        <p className="alert alert-danger mb-0">{result.message}</p>
      </section>
    );
  }

  const { config, initialGraph } = result;
  const versionLabel =
    config.graphVersion === null ? 'версий ещё нет' : `версия ${config.graphVersion}`;

  return (
    <section className="agent-builder card" aria-labelledby="agent-builder-title">
      <div className="card-body">
        <h2 id="agent-builder-title" className="h5">
          Редактор графа «{config.graphName}»
        </h2>
        <dl className="row small mb-0">
          <dt className="col-sm-3">Граф</dt>
          <dd className="col-sm-9">
            № {config.graphId} · {GRAPH_MODE_LABELS[config.graphMode]} · {versionLabel}
          </dd>
          <dt className="col-sm-3">Доступ</dt>
          <dd className="col-sm-9">
            {config.userRole} · {config.canWrite ? 'редактирование' : 'только просмотр'}
          </dd>
          <dt className="col-sm-3">Исходный документ</dt>
          <dd className="col-sm-9">
            {initialGraph === null
              ? 'граф ещё не сохранён'
              : `${initialGraph.nodes.length} узлов, ${initialGraph.edges.length} связей`}
          </dd>
        </dl>
        <p className="text-secondary small mb-0 mt-2" role="status">
          Остров смонтирован. Холст, палитра и инспектор появятся в следующих шагах волны 7.
        </p>
      </div>
    </section>
  );
}
