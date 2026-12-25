/**
 * Панель «Шаблоны» в редакторе (волна 7, шаг 7.9).
 *
 * Поток применения:
 * - шаблон выбран, несохранённых изменений нет → сразу `POST /import/` без
 *   `target_graph_id` (новый граф компании, `created: true`), затем переход на
 *   страницу редактора нового графа; открытый граф не меняется;
 * - есть несохранённые изменения → `role="alertdialog"` с выбором:
 *   «Сохранить и применить» (`POST versions` открытого графа, затем импорт
 *   шаблона), «Продолжить без сохранения» (импорт шаблона как есть) или
 *   «Отменить» (ничего не меняется);
 * - ошибка сохранения/импорта показывается в `role="alert"`, граф редактора
 *   и его dirty-флаг не меняются, переход не выполняется.
 *
 * Токены/CSRF в localStorage не пишутся; CSRF уходит только заголовком.
 */

import { useState } from 'react';
import type { EditorGraphJson } from '../graph/types';
import type { IslandConfig } from '../island/config';
import {
  ApiError,
  describeError,
  graphEditUrl,
  importGraphDocument,
  saveGraphVersion,
} from '../island/api';
import type { SaveVersionResponse } from '../island/api';
import { GRAPH_MODE_LABELS } from '../schema/constants';
import { buildTemplateImportPayload, GRAPH_TEMPLATES } from './library';
import type { GraphTemplate } from './library';

export interface TemplateLibraryProps {
  config: IslandConfig;
  graph: EditorGraphJson;
  dirty: boolean;
  version: number | null;
  busy: boolean;
  onSaved: (response: SaveVersionResponse, oldVersion: number | null) => void;
  onNavigate?: (url: string) => void;
}

function templateErrorMessage(error: unknown, prefix: string): string {
  if (error instanceof ApiError && error.issues.length > 0) {
    const details = error.issues.map((item) => item.message).join(' ');
    return `${prefix}: ${error.message} ${details}`.trim();
  }
  return `${prefix}: ${describeError(error)}`;
}

export function TemplateLibrary({
  config,
  graph,
  dirty,
  version,
  busy,
  onSaved,
  onNavigate,
}: TemplateLibraryProps) {
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState<GraphTemplate | null>(null);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function navigate(url: string): void {
    if (onNavigate) onNavigate(url);
    else window.location.assign(url);
  }

  async function createFromTemplate(template: GraphTemplate): Promise<void> {
    setError(null);
    try {
      const response = await importGraphDocument(
        config.api.import,
        config.csrfToken,
        buildTemplateImportPayload(template),
      );
      const newId = response.graph ? response.graph.id : undefined;
      if (typeof newId !== 'number' || !Number.isSafeInteger(newId) || newId <= 0) {
        throw new Error('Сервер не вернул идентификатор нового графа.');
      }
      setPending(null);
      setOpen(false);
      navigate(graphEditUrl(config.api.graph, newId));
    } catch (caught) {
      setError(templateErrorMessage(caught, 'Не удалось создать граф из шаблона'));
    }
  }

  async function applyTemplate(template: GraphTemplate): Promise<void> {
    if (working) return;
    setWorking(true);
    try {
      await createFromTemplate(template);
    } finally {
      setWorking(false);
    }
  }

  function handleSelect(template: GraphTemplate): void {
    setError(null);
    if (dirty) {
      setPending(template);
      return;
    }
    void applyTemplate(template);
  }

  async function saveAndApply(): Promise<void> {
    const template = pending;
    if (!template || working || busy) return;
    setWorking(true);
    setError(null);
    try {
      const response = await saveGraphVersion(
        config.api.versions,
        config.csrfToken,
        graph,
        version ?? 0,
      );
      onSaved(response, version);
      setPending(null);
      await createFromTemplate(template);
    } catch (caught) {
      setError(templateErrorMessage(caught, 'Не удалось сохранить текущий граф — шаблон не применён'));
    } finally {
      setWorking(false);
    }
  }

  function continueWithoutSaving(): void {
    const template = pending;
    if (!template) return;
    setPending(null);
    void applyTemplate(template);
  }

  return (
    <div className="agent-templates">
      <button
        type="button"
        className="btn btn-sm btn-outline-secondary"
        aria-expanded={open}
        aria-controls="agent-template-panel"
        onClick={() => setOpen((value) => !value)}
        disabled={busy || working}
        data-testid="template-library-toggle"
      >
        Шаблоны
      </button>
      {open ? (
        <section
          id="agent-template-panel"
          className="agent-templates__panel"
          role="region"
          aria-label="Библиотека шаблонов"
          data-testid="template-library"
        >
          <h3 className="h6 mb-1">Библиотека шаблонов</h3>
          <p className="small mb-2">
            Применение шаблона создаёт новый граф; открытый граф и его версии не изменяются.
          </p>
          <ul className="agent-templates__list list-unstyled mb-0">
            {GRAPH_TEMPLATES.map((template) => (
              <li
                key={template.id}
                className="agent-templates__item"
                data-testid={`template-${template.id}`}
              >
                <div className="agent-templates__title">
                  <strong>{template.title}</strong>{' '}
                  <span className="badge text-bg-light">
                    {GRAPH_MODE_LABELS[template.graph.mode ?? 'workflow']}
                  </span>
                </div>
                <p className="small mb-1">{template.description}</p>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busy || working}
                  onClick={() => handleSelect(template)}
                  data-testid={`template-apply-${template.id}`}
                >
                  Применить шаблон «{template.title}»
                </button>
              </li>
            ))}
          </ul>
          {working ? (
            <p className="small mb-0" role="status">
              Создаю граф из шаблона…
            </p>
          ) : null}
          {error ? (
            <p className="agent-templates__error" role="alert" data-testid="template-error">
              {error}
            </p>
          ) : null}
          {pending ? (
            <div
              className="agent-templates__dialog"
              role="alertdialog"
              aria-label="Несохранённые изменения"
              data-testid="template-dirty-dialog"
            >
              <p className="mb-1">
                <strong>Есть несохранённые изменения.</strong> Перед применением шаблона «
                {pending.title}» сохраните текущий граф или отмените изменения.
              </p>
              <div className="agent-templates__actions">
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={busy || working}
                  onClick={() => void saveAndApply()}
                >
                  Сохранить и применить
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-outline-danger"
                  disabled={busy || working}
                  onClick={() => setPending(null)}
                >
                  Отменить
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-outline-secondary"
                  disabled={busy || working}
                  onClick={continueWithoutSaving}
                >
                  Продолжить без сохранения
                </button>
              </div>
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
