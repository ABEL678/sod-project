/**
 * Публичный компонент пакета: редактор графа ИИ-агента (React Flow).
 *
 * Хост передаёт:
 * - `api` — реализацию `EditorApi` (транспорт/навигация приложения; ядро не
 *   знает URL, токенов и CSRF);
 * - `config` — граф (id, имя, режим, версия), пользователь и право записи;
 * - `initialGraph` — канонический graph_json текущей версии (или null);
 * - `canWrite`, `onNavigate`, `onApiError`, `draftStore`, `pollIntervalMs`,
 *   `theme` — необязательные настройки.
 *
 * Корневой элемент — `<section class="agent-builder card" data-ab-theme=...>`;
 * стили подключаются отдельно: `import '@sod/agent-builder-editor/style.css'`.
 */

import { GraphEditor } from '../canvas/GraphEditor';
import type { GraphEditorProps } from '../canvas/GraphEditor';

export type AgentBuilderEditorProps = GraphEditorProps;

export function AgentBuilderEditor(props: AgentBuilderEditorProps) {
  return <GraphEditor {...props} />;
}
