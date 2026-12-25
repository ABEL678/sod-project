/**
 * Контракт React-острова с Django-шаблоном `agent_builder/editor.html`.
 *
 * Источник данных — атрибуты `data-*` контейнера `#agent-builder-root`
 * (dataset: `data-graph-id` → `graphId`, `data-api…` → `api…`):
 *
 *   data-graph-id, data-graph-name, data-graph-mode, data-graph-version
 *   data-graph-url, data-versions-url, data-validate-url,
 *   data-export-url, data-import-url, data-runs-url
 *   data-csrf-token, data-user-id, data-user-role, data-can-write
 *   data-initial-graph-el
 *
 * Канонический graph_json текущей версии встроен через json_script в
 * элемент с id из `data-initial-graph-el`
 * (`#agent-builder-initial-graph`); при отсутствии версии — `{}`.
 *
 * Внимание: CSRF-токен используется только в заголовке X-CSRFToken и
 * никогда не выводится в разметку и не сохраняется в localStorage.
 */

import { isGraphMode } from '@sod/agent-builder-editor';
import type { GraphJson, GraphMode } from '@sod/agent-builder-editor';

export type IslandDataset = Record<string, string | undefined>;

export interface IslandApiUrls {
  graph: string;
  versions: string;
  validate: string;
  export: string;
  import: string;
  runs: string;
}

export interface IslandConfig {
  graphId: number;
  graphName: string;
  graphMode: GraphMode;
  graphVersion: number | null;
  csrfToken: string;
  userId: number;
  userRole: string;
  canWrite: boolean;
  api: IslandApiUrls;
  initialGraphElementId: string;
}

function dataAttributeName(key: string): string {
  return `data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`;
}

function requireValue(dataset: IslandDataset, key: string): string {
  const value = dataset[key];
  if (value === undefined) {
    throw new Error(`Конструктор ИИ-агентов: в контейнере нет атрибута ${dataAttributeName(key)}.`);
  }
  return value;
}

function parsePositiveInt(dataset: IslandDataset, key: string): number {
  const raw = requireValue(dataset, key).trim();
  const value = Number(raw);
  if (!/^\d+$/.test(raw) || !Number.isSafeInteger(value) || value <= 0) {
    throw new Error(`Конструктор ИИ-агентов: ${dataAttributeName(key)} должно быть положительным целым числом.`);
  }
  return value;
}

/** Разбирает dataset контейнера в конфиг острова; при нарушении контракта бросает Error. */
export function parseIslandConfig(dataset: IslandDataset): IslandConfig {
  const graphId = parsePositiveInt(dataset, 'graphId');
  const graphName = requireValue(dataset, 'graphName');
  const graphModeRaw = requireValue(dataset, 'graphMode');
  if (!isGraphMode(graphModeRaw)) {
    throw new Error(
      `Конструктор ИИ-агентов: неизвестный режим графа в ${dataAttributeName('graphMode')}: «${graphModeRaw}».`,
    );
  }
  const graphMode: GraphMode = graphModeRaw;

  const versionRaw = requireValue(dataset, 'graphVersion').trim();
  let graphVersion: number | null = null;
  if (versionRaw !== '') {
    graphVersion = parsePositiveInt(dataset, 'graphVersion');
  }

  const csrfToken = requireValue(dataset, 'csrfToken').trim();
  if (csrfToken === '') {
    throw new Error(`Конструктор ИИ-агентов: пустой ${dataAttributeName('csrfToken')}.`);
  }

  const userId = parsePositiveInt(dataset, 'userId');
  const userRole = requireValue(dataset, 'userRole');

  const canWriteRaw = requireValue(dataset, 'canWrite').trim();
  if (canWriteRaw !== 'true' && canWriteRaw !== 'false') {
    throw new Error(`Конструктор ИИ-агентов: ${dataAttributeName('canWrite')} должно быть true или false.`);
  }
  const canWrite = canWriteRaw === 'true';

  const api: IslandApiUrls = {
    graph: requireValue(dataset, 'graphUrl'),
    versions: requireValue(dataset, 'versionsUrl'),
    validate: requireValue(dataset, 'validateUrl'),
    export: requireValue(dataset, 'exportUrl'),
    import: requireValue(dataset, 'importUrl'),
    runs: requireValue(dataset, 'runsUrl'),
  };
  const initialGraphElementId = requireValue(dataset, 'initialGraphEl');

  return {
    graphId,
    graphName,
    graphMode,
    graphVersion,
    csrfToken,
    userId,
    userRole,
    canWrite,
    api,
    initialGraphElementId,
  };
}

/** Читает data-* контейнера #agent-builder-root. */
export function readIslandConfig(root: HTMLElement): IslandConfig {
  return parseIslandConfig(root.dataset as unknown as IslandDataset);
}

/**
 * Читает встроенный json_script с каноническим graph_json.
 * Возвращает null, если элемента нет или в нём `{}` (у графа ещё нет версий).
 */
export function readInitialGraph(elementId: string, doc: Document = document): GraphJson | null {
  const element = doc.getElementById(elementId);
  if (!element) {
    throw new Error(`Конструктор ИИ-агентов: не найден элемент #${elementId} с исходным графом.`);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(element.textContent ?? 'null');
  } catch {
    throw new Error(`Конструктор ИИ-агентов: некорректный JSON в #${elementId}.`);
  }
  if (parsed === null || (typeof parsed === 'object' && Object.keys(parsed).length === 0)) {
    return null;
  }
  if (
    typeof parsed !== 'object' ||
    Array.isArray(parsed) ||
    !Array.isArray((parsed as { nodes?: unknown }).nodes) ||
    !Array.isArray((parsed as { edges?: unknown }).edges)
  ) {
    throw new Error(`Конструктор ИИ-агентов: в #${elementId} не документ графа.`);
  }
  return parsed as GraphJson;
}
