/**
 * Библиотека шаблонов графов (волна 7, шаг 7.9).
 *
 * Данные шаблонов — отдельные JSON-файлы `src/templates/data/*.json`
 * (канонические документы `schema_version: 1` по доменной схеме
 * `agent_builder/domain/graph_schema.py`). Те же файлы проверяет
 * Django-тест `agent_builder/tests/test_template_library.py` доменным
 * валидатором `validate_graph`, а фронтенд — локальным `localValidateGraph`.
 *
 * Применение шаблона создаёт НОВЫЙ граф через `POST /agent-builder/api/import/`
 * без `target_graph_id` (сервер атомарно создаёт граф и версию 1, `created: true`);
 * открытый граф и его версии не изменяются.
 */

import supportBot from './data/support-bot.json';
import ragAgent from './data/rag-agent.json';
import humanApproval from './data/human-approval.json';
import type { GraphJsonInput } from '../graph/types';

export interface GraphTemplate {
  id: string;
  title: string;
  description: string;
  graph: GraphJsonInput;
}

export const GRAPH_TEMPLATES: readonly GraphTemplate[] = [
  {
    id: 'support-bot',
    description:
      'Агент-чат поддержки: приветствие, уточняющие вопросы и ответ клиенту без инструментов (режим agent).',
    graph: supportBot as unknown as GraphJsonInput,
  },
  {
    id: 'rag-agent',
    description:
      'Агент по документам проекта: ограждение от инъекций на входе, инструмент search_project_documents, ответ со ссылками на источники (режим agent).',
    graph: ragAgent as unknown as GraphJsonInput,
  },
  {
    id: 'human-approval',
    description:
      'Сценарий с подтверждением человеком: черновик ответа, одобрение человеком и опасный инструмент http_request только после него (режим workflow).',
    graph: humanApproval as unknown as GraphJsonInput,
  },
].map((item): GraphTemplate => ({
  id: item.id,
  title: item.graph.name ?? item.id,
  description: item.description,
  graph: item.graph,
}));

/** Ищет шаблон по id. */
export function findTemplate(id: string): GraphTemplate | null {
  return GRAPH_TEMPLATES.find((template) => template.id === id) ?? null;
}

export interface TemplateImportPayload {
  graph: Record<string, unknown>;
  name: string;
}

/**
 * Тело `POST /import/` для создания НОВОГО графа из шаблона: только документ
 * шаблона и имя; без `target_graph_id`/`base_version`, чтобы не затронуть
 * открытый граф и его версии.
 */
export function buildTemplateImportPayload(template: GraphTemplate): TemplateImportPayload {
  return {
    graph: structuredClone(template.graph) as unknown as Record<string, unknown>,
    name: template.title,
  };
}
