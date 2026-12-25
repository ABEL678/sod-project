/**
 * Импорт/экспорт JSON графа в острове (волна 7, шаг 7.8).
 *
 * Экспорт — сериализация ТЕКУЩЕГО графа редактора (включая несохранённые
 * правки и позиции узлов) в документ того же вида, что отдаёт
 * `GET .../export/`: документ графа + `name`, `version`, `graph_id`,
 * `exported_at` (README, «Графы, версии, validate, импорт/экспорт»).
 * Имя файла — `<имя графа>-v<версия>.json` (без версии — `v0`).
 *
 * Импорт — разбор и структурная проверка файла до обращения к API: ошибки
 * возвращаются списком и открытый граф не меняются. Валидный файл уходит в
 * `POST /import/` с `target_graph_id` и `base_version` — сервер атомарно
 * создаёт новую версию открытого графа (ошибка любой проверки откатывает
 * транзакцию, граф и версии не меняются).
 */

import { isGraphMode, isNodeType } from '../schema/constants';
import { createEmptyGraph, toEditorGraph } from '../graph/defaults';
import type {
  EditorGraphJson,
  GraphEdge,
  GraphJson,
  GraphNode,
  GraphSettings,
} from '../graph/types';

export interface ExportOptions {
  name: string;
  graphId: number;
  version: number | null;
  exportedAt?: string;
}

export interface ExportDocument extends Record<string, unknown> {
  schema_version: 1;
  name: string;
  version?: number;
  graph_id: number;
  exported_at: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Имя файла экспорта: `<name>-v<version|0>.json`, опасные символы заменены на `-`. */
export function buildExportFileName(name: string, version: number | null): string {
  const base =
    (name || '')
      .trim()
      .replace(/[\\/:*?"<>|\s]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'graph';
  return `${base}-v${version ?? 0}.json`;
}

/** Документ экспорта: текущий граф + метаданные (как у `GET .../export/`). */
export function buildExportDocument(
  graph: EditorGraphJson,
  options: ExportOptions,
): ExportDocument {
  return {
    ...structuredClone(graph),
    name: options.name,
    version: options.version ?? undefined,
    graph_id: options.graphId,
    exported_at: options.exportedAt ?? new Date().toISOString(),
  };
}

/** Скачивает JSON-файл через Blob + скрытую ссылку; URL освобождается. */
export function downloadJsonFile(fileName: string, payload: unknown): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.style.display = 'none';
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    URL.revokeObjectURL(url);
  }
}

/** Чтение текста выбранного файла (File.text с запасным FileReader). */
export function readFileText(file: File): Promise<string> {
  if (typeof file.text === 'function') return file.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error ?? new Error('Не удалось прочитать файл.'));
    reader.readAsText(file);
  });
}

export type ImportParseResult =
  | { ok: true; document: Record<string, unknown> }
  | { ok: false; errors: string[] };

/**
 * Разбор JSON-файла графа: синтаксис, корень-объект, `nodes`/`edges`,
 * известные типы узлов, ссылки рёбер на существующие узлы, петли.
 * При ошибках возвращает список сообщений; документ не применяется.
 */
export function parseImportDocument(text: string): ImportParseResult {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch (error) {
    return {
      ok: false,
      errors: [
        `Файл не является корректным JSON: ${error instanceof Error ? error.message : String(error)}`,
      ],
    };
  }
  if (!isRecord(raw)) {
    return { ok: false, errors: ['Корневой элемент файла должен быть JSON-объектом.'] };
  }
  const doc = raw;
  const errors: string[] = [];

  if (doc.schema_version !== undefined && doc.schema_version !== 1) {
    errors.push('Поддерживается только schema_version: 1.');
  }
  if (doc.name !== undefined && typeof doc.name !== 'string') {
    errors.push('Поле name должно быть строкой.');
  }
  if (doc.mode !== undefined && !isGraphMode(doc.mode)) {
    errors.push(`Неизвестный режим графа: «${String(doc.mode)}».`);
  }
  if (doc.settings !== undefined && !isRecord(doc.settings)) {
    errors.push('Поле settings должно быть объектом.');
  }
  const nodes = doc.nodes;
  const edges = doc.edges;
  if (!Array.isArray(nodes)) errors.push('Поле nodes должно быть массивом узлов.');
  if (!Array.isArray(edges)) errors.push('Поле edges должно быть массивом связей.');
  if (!Array.isArray(nodes) || !Array.isArray(edges)) return { ok: false, errors };

  const nodeIds = new Set<string>();
  nodes.forEach((item, index) => {
    if (!isRecord(item)) {
      errors.push(`nodes[${index}]: узел должен быть объектом.`);
      return;
    }
    if (typeof item.id !== 'string' || item.id.trim() === '') {
      errors.push(`nodes[${index}].id: не задан идентификатор узла.`);
    } else if (nodeIds.has(item.id)) {
      errors.push(`nodes[${index}].id: повторяющийся идентификатор узла «${item.id}».`);
    } else {
      nodeIds.add(item.id);
    }
    if (typeof item.type !== 'string' || !isNodeType(item.type)) {
      errors.push(`nodes[${index}].type: неизвестный тип узла «${String(item.type)}».`);
    }
    if (!isRecord(item.data)) {
      errors.push(`nodes[${index}].data: данные узла должны быть объектом.`);
    }
    if (item.position !== undefined) {
      const position = item.position;
      if (
        !isRecord(position) ||
        typeof position.x !== 'number' ||
        typeof position.y !== 'number' ||
        !Number.isFinite(position.x) ||
        !Number.isFinite(position.y)
      ) {
        errors.push(`nodes[${index}].position: координаты узла должны быть числами x и y.`);
      }
    }
  });

  const edgeIds = new Set<string>();
  edges.forEach((item, index) => {
    if (!isRecord(item)) {
      errors.push(`edges[${index}]: связь должна быть объектом.`);
      return;
    }
    if (typeof item.id !== 'string' || item.id.trim() === '') {
      errors.push(`edges[${index}].id: не задан идентификатор связи.`);
    } else if (edgeIds.has(item.id)) {
      errors.push(`edges[${index}].id: повторяющийся идентификатор связи «${item.id}».`);
    } else {
      edgeIds.add(item.id);
    }
    if (typeof item.source !== 'string' || !nodeIds.has(item.source)) {
      errors.push(`edges[${index}].source: узел «${String(item.source)}» не найден.`);
    }
    if (typeof item.target !== 'string' || !nodeIds.has(item.target)) {
      errors.push(`edges[${index}].target: узел «${String(item.target)}» не найден.`);
    }
    if (typeof item.source === 'string' && item.source === item.target) {
      errors.push(`edges[${index}]: петля source === target не допускается.`);
    }
    for (const field of ['condition', 'label'] as const) {
      const value = item[field];
      if (value !== undefined && value !== null && typeof value !== 'string') {
        errors.push(`edges[${index}].${field}: должно быть строкой или null.`);
      }
    }
  });

  return errors.length > 0 ? { ok: false, errors } : { ok: true, document: doc };
}

/**
 * Приводит импортированный документ к редакторному графу: недостающие
 * канонические поля — по умолчанию, узлам без координат — авто-раскладка.
 * Смысловая проверка — `localValidateGraph` и сервер.
 */
export function documentToEditorGraph(doc: Record<string, unknown>): EditorGraphJson {
  const base = createEmptyGraph(typeof doc.name === 'string' ? doc.name : '');
  const settings = isRecord(doc.settings) ? (doc.settings as Partial<GraphSettings>) : {};
  const nodes = (doc.nodes as GraphNode[]).map((node) => structuredClone(node));
  const edges = (doc.edges as GraphEdge[]).map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    condition: edge.condition ?? null,
    label: edge.label ?? null,
  }));
  const graph: GraphJson = {
    schema_version: 1,
    id: typeof doc.id === 'string' || doc.id === null ? (doc.id as string | null) : base.id,
    name: typeof doc.name === 'string' ? doc.name : base.name,
    mode: isGraphMode(doc.mode) ? doc.mode : base.mode,
    nodes,
    edges,
    settings: { ...base.settings, ...settings },
  };
  return toEditorGraph(graph);
}
