/**
 * Описание графа/пользователя для ядра редактора (без URL и токенов).
 * Хост передаёт его из своих данных (в СОД — data-* контейнера #agent-builder-root).
 */

import type { GraphMode } from '../graph/types';

export interface EditorConfig {
  graphId: number;
  graphName: string;
  graphMode: GraphMode;
  graphVersion: number | null;
  userId?: number;
  userRole: string;
  canWrite: boolean;
}
