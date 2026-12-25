/**
 * Информационные панели редактора (волна 7, шаги 7.6–7.8): предложение
 * восстановить черновик, выбор при конфликте версий 409, результаты и ошибки
 * сохранения/импорта, сводка валидации. Чистое представление — состояние и
 * обработчики живут в GraphEditor.
 */

import type { ApiIssue } from '../island/api';
import type { DraftRecord } from '../graph/draft';

export interface EditorNoticesProps {
  draftOffer: DraftRecord | null;
  onRestoreDraft: () => void;
  onDiscardDraft: () => void;
  conflict: { message: string } | null;
  busy: boolean;
  onLoadActual: () => void;
  onSaveAsNew: () => void;
  saveError: string | null;
  saveMessage: string | null;
  transferMessage: string | null;
  importErrors: string[];
  validationStatus: string;
  validationError: string | null;
  issues: readonly ApiIssue[];
}

/** Человекочитаемое время (ISO → локальное); нераспознанное — как есть. */
export function formatSavedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return date.toLocaleString('ru-RU', { dateStyle: 'medium', timeStyle: 'medium' });
  } catch {
    return iso;
  }
}

export function EditorNotices({
  draftOffer,
  onRestoreDraft,
  onDiscardDraft,
  conflict,
  busy,
  onLoadActual,
  onSaveAsNew,
  saveError,
  saveMessage,
  transferMessage,
  importErrors,
  validationStatus,
  validationError,
  issues,
}: EditorNoticesProps) {
  return (
    <>
      {draftOffer ? (
        <section
          className="agent-builder__draft alert alert-info py-2 px-3 mb-0"
          aria-label="Найден черновик"
          data-testid="draft-offer"
        >
          <span>
            Найден несохранённый черновик от {formatSavedAt(draftOffer.savedAt)}. Восстановить его?
          </span>
          <span className="agent-builder__actions">
            <button type="button" className="btn btn-sm btn-primary" onClick={onRestoreDraft}>
              Восстановить черновик
            </button>
            <button type="button" className="btn btn-sm btn-outline-secondary" onClick={onDiscardDraft}>
              Отбросить
            </button>
          </span>
        </section>
      ) : null}

      {conflict ? (
        <div
          className="agent-builder__conflict alert alert-warning py-2 px-3 mb-0"
          role="alertdialog"
          aria-label="Конфликт версий"
          data-testid="version-conflict"
        >
          <p className="mb-2">
            <strong>Конфликт версий.</strong> {conflict.message} На сервере уже есть более новая
            версия. Выберите действие:
          </p>
          <div className="agent-builder__actions">
            <button
              type="button"
              className="btn btn-sm btn-warning"
              onClick={onLoadActual}
              disabled={busy}
            >
              Загрузить актуальную версию
            </button>
            <button
              type="button"
              className="btn btn-sm btn-outline-primary"
              onClick={onSaveAsNew}
              disabled={busy}
            >
              Сохранить как новую
            </button>
          </div>
        </div>
      ) : null}

      {saveError ? (
        <p className="agent-builder__error alert alert-danger py-2 px-3 mb-0" role="alert" data-testid="save-error">
          {saveError}
        </p>
      ) : null}
      {saveMessage ? (
        <p className="agent-builder__success alert alert-success py-2 px-3 mb-0" role="status" data-testid="save-result">
          {saveMessage}
        </p>
      ) : null}
      {transferMessage ? (
        <p className="agent-builder__success alert alert-success py-2 px-3 mb-0" role="status" data-testid="transfer-result">
          {transferMessage}
        </p>
      ) : null}
      {importErrors.length > 0 ? (
        <div className="agent-builder__error alert alert-danger py-2 px-3 mb-0" role="alert" data-testid="import-errors">
          <p className="mb-1">Импорт не выполнен, открытый граф не изменён:</p>
          <ul className="mb-0">
            {importErrors.map((message, index) => (
              <li key={`${index}-${message}`}>{message}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="agent-builder__validation" data-testid="validation-summary">
        <p className="agent-builder__status small mb-0" data-testid="validation-status">
          {validationStatus}
        </p>
        {validationError ? (
          <p className="agent-builder__warning small mb-0" role="alert" data-testid="validation-error">
            {validationError}
          </p>
        ) : null}
        {issues.length > 0 ? (
          <ul className="agent-builder__issues small mb-0" data-testid="validation-issues">
            {issues.map((item, index) => (
              <li
                key={`${item.code}-${item.node_id ?? ''}-${item.path ?? ''}-${index}`}
                className={item.severity === 'error' ? 'is-error' : 'is-warning'}
                data-issue-code={item.code}
              >
                <span className="agent-builder__issue-severity">
                  {item.severity === 'error' ? 'Ошибка' : item.severity === 'warning' ? 'Предупреждение' : item.severity}
                </span>
                {item.node_id ? ` · узел ${item.node_id}` : ''}: {item.message}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </>
  );
}
