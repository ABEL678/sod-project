/**
 * Форма решения HITL (волна 7, шаг 7.11): одобрить / отклонить /
 * отредактировать + данные (JSON) и комментарий → POST resume.
 * Доступные решения — из `options` события human.requested (если заданы).
 */

import { useState } from 'react';
import type { FormEvent } from 'react';
import { HUMAN_DECISION_LABELS, HUMAN_DECISION_ORDER } from './runEvents';
import type { HumanRequest } from './runEvents';
import type { HumanDecision, HumanResumePayload } from './types';

export interface HitlFormProps {
  request: HumanRequest;
  resuming: boolean;
  error: string | null;
  onSubmit: (payload: HumanResumePayload) => void;
}

function parseEditData(text: string): { ok: true; value: unknown } | { ok: false; message: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, message: 'Данные шага должны быть корректным JSON.' };
  }
  if (parsed === null) {
    return { ok: false, message: 'Для редактирования нужны данные шага (JSON, не null).' };
  }
  return { ok: true, value: parsed };
}

export function HitlForm({ request, resuming, error, onSubmit }: HitlFormProps) {
  const allowed =
    request.options.length > 0
      ? HUMAN_DECISION_ORDER.filter((item) => request.options.includes(item))
      : HUMAN_DECISION_ORDER;
  const decisions = allowed.length > 0 ? allowed : HUMAN_DECISION_ORDER;
  const [decision, setDecision] = useState<HumanDecision>(decisions[0]);
  const [comment, setComment] = useState('');
  const [dataText, setDataText] = useState(() =>
    JSON.stringify(request.data ?? {}, null, 2),
  );
  const [dataError, setDataError] = useState<string | null>(null);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const payload: HumanResumePayload = { decision };
    if (decision === 'edit') {
      const parsed = parseEditData(dataText);
      if (!parsed.ok) {
        setDataError(parsed.message);
        return;
      }
      setDataError(null);
      payload.data = parsed.value;
    }
    const trimmed = comment.trim();
    if (trimmed !== '') payload.comment = trimmed;
    onSubmit(payload);
  }

  const heading = request.nodeId
    ? `Требуется решение человека · узел ${request.nodeId}`
    : 'Требуется решение человека';

  return (
    <form
      className="agent-builder__hitl card card-body"
      data-testid="hitl-form"
      aria-label="Решение человека"
      onSubmit={handleSubmit}
    >
      <h3 className="h6 mb-1">{heading}</h3>
      {request.message ? (
        <p className="mb-2" data-testid="hitl-message">
          {request.message}
        </p>
      ) : null}
      {request.data !== null && request.data !== undefined ? (
        <div className="mb-2">
          <div className="small text-secondary">Данные для проверки (маскированы сервером)</div>
          <pre className="agent-builder__json" data-testid="hitl-data">
            {JSON.stringify(request.data, null, 2)}
          </pre>
        </div>
      ) : null}
      <fieldset className="mb-2">
        <legend className="small mb-1">Решение</legend>
        <div className="d-flex flex-wrap gap-3">
          {decisions.map((item) => (
            <label key={item} className="form-check-label agent-builder__choice">
              <input
                type="radio"
                name="hitl-decision"
                value={item}
                checked={decision === item}
                disabled={resuming}
                onChange={() => {
                  setDecision(item);
                  setDataError(null);
                }}
              />{' '}
              {HUMAN_DECISION_LABELS[item]}
            </label>
          ))}
        </div>
      </fieldset>
      {decision === 'edit' ? (
        <label className="mb-2 d-block">
          <span className="small">Новые данные шага (JSON)</span>
          <textarea
            className="form-control form-control-sm agent-builder__code"
            data-testid="hitl-data-input"
            rows={4}
            value={dataText}
            aria-invalid={dataError ? true : undefined}
            onChange={(event) => setDataText(event.target.value)}
          />
        </label>
      ) : null}
      {dataError ? (
        <p className="text-danger small mb-2" role="alert" data-testid="hitl-data-error">
          {dataError}
        </p>
      ) : null}
      <label className="mb-2 d-block">
        <span className="small">Комментарий (необязательно)</span>
        <textarea
          className="form-control form-control-sm"
          data-testid="hitl-comment"
          rows={2}
          value={comment}
          onChange={(event) => setComment(event.target.value)}
        />
      </label>
      {error ? (
        <p className="text-danger small mb-2" role="alert" data-testid="hitl-error">
          {error}
        </p>
      ) : null}
      <div>
        <button
          type="submit"
          className="btn btn-sm btn-primary"
          data-testid="hitl-submit"
          disabled={resuming}
        >
          {resuming ? 'Отправка…' : 'Отправить решение'}
        </button>
      </div>
    </form>
  );
}
