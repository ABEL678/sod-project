/**
 * Черновик несохранённого графа в localStorage (волна 7, шаг 7.7).
 *
 * Ключ: `agent-builder:draft:<graphId>:v<version|0>` — черновик привязан к
 * графу и версии, с которой начато редактирование. В хранилище пишутся ТОЛЬКО
 * граф (узлы с позициями, рёбра, настройки) и служебные поля записи; токены,
 * CSRF, cookie и секреты туда не попадают. Доступ к localStorage обёрнут в
 * try/catch: недоступное хранилище (приватный режим, квота) не ломает редактор.
 */

import { isNodeType } from '../schema/constants';
import type { EditorGraphJson } from './types';

export const DRAFT_KEY_PREFIX = 'agent-builder:draft';
export const DRAFT_FORMAT = 1;

export interface DraftRecord {
  format: 1;
  graphId: number;
  version: number | null;
  savedAt: string;
  graph: EditorGraphJson;
}

export interface DraftMeta {
  format: 1;
  graphId: number;
  version: number | null;
  savedAt: string;
}

export function draftStorageKey(graphId: number, version: number | null): string {
  return `${DRAFT_KEY_PREFIX}:${graphId}:v${version ?? 0}`;
}

function getStorage(): Storage | null {
  try {
    if (typeof localStorage === 'undefined') return null;
    return localStorage;
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function looksLikeEditorGraph(value: unknown): value is EditorGraphJson {
  if (!isRecord(value) || !Array.isArray(value.nodes) || !Array.isArray(value.edges)) return false;
  return value.nodes.every(
    (node) => isRecord(node) && typeof node.id === 'string' && isNodeType(node.type),
  );
}

/** Читает черновик для графа/версии; битая или чужая запись → null. */
export function readDraft(graphId: number, version: number | null): DraftRecord | null {
  const storage = getStorage();
  if (!storage) return null;
  let raw: string | null;
  try {
    raw = storage.getItem(draftStorageKey(graphId, version));
  } catch {
    return null;
  }
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return null;
    if (parsed.format !== DRAFT_FORMAT || parsed.graphId !== graphId || parsed.version !== version) {
      return null;
    }
    if (typeof parsed.savedAt !== 'string' || !looksLikeEditorGraph(parsed.graph)) return null;
    return {
      format: DRAFT_FORMAT,
      graphId,
      version,
      savedAt: parsed.savedAt,
      graph: parsed.graph,
    };
  } catch {
    return null;
  }
}

/** Сохраняет черновик (только граф и служебные поля записи). */
export function writeDraft(graphId: number, version: number | null, graph: EditorGraphJson): boolean {
  const storage = getStorage();
  if (!storage) return false;
  const record: DraftRecord = {
    format: DRAFT_FORMAT,
    graphId,
    version,
    savedAt: new Date().toISOString(),
    graph,
  };
  try {
    storage.setItem(draftStorageKey(graphId, version), JSON.stringify(record));
    return true;
  } catch {
    return false;
  }
}

/** Удаляет черновик графа/версии (сохранение, отказ от восстановления, 409). */
export function removeDraft(graphId: number, version: number | null): void {
  const storage = getStorage();
  if (!storage) return;
  try {
    storage.removeItem(draftStorageKey(graphId, version));
  } catch {
    // недоступное хранилище — удалять нечего
  }
}

/**
 * Хранилище черновиков — внедряемая зависимость редактора. По умолчанию
 * используется localStorage (см. выше); хост может передать своё хранилище
 * (например, sessionStorage или память), не меняя ядро.
 */
export interface DraftStore {
  read(graphId: number, version: number | null): DraftRecord | null;
  write(graphId: number, version: number | null, graph: EditorGraphJson): boolean;
  remove(graphId: number, version: number | null): void;
}

/** Хранилище по умолчанию: localStorage (только граф и служебные поля). */
export const defaultDraftStore: DraftStore = {
  read: readDraft,
  write: writeDraft,
  remove: removeDraft,
};
