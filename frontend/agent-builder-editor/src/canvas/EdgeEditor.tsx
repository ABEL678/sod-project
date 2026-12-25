/**
 * Мини-форма выбранной связи (волна 7, шаг 7.5): метка и условие ребра.
 * Родитель передаёт onUpdate, возвращающий результат проверки (дубли и т.п.);
 * при отказе значение в графе не меняется, а причина показывается в форме.
 */

import { useState } from 'react';
import type { ChangeEvent } from 'react';
import type { GraphEdge } from '../graph/types';

export interface EdgeEditorProps {
  edge: GraphEdge;
  onUpdate: (patch: { label?: string | null; condition?: string | null }) => {
    ok: boolean;
    error?: string;
  };
  onDelete: () => void;
}

export function EdgeEditor({ edge, onUpdate, onDelete }: EdgeEditorProps) {
  const [label, setLabel] = useState(edge.label ?? '');
  const [condition, setCondition] = useState(edge.condition ?? '');
  const [error, setError] = useState<string | null>(null);

  const apply = (patch: { label?: string | null; condition?: string | null }) => {
    const result = onUpdate(patch);
    setError(result.ok ? null : result.error ?? 'Недопустимое изменение связи.');
  };

  return (
    <form
      className="agent-edge-editor"
      aria-label={`Свойства связи ${edge.id}`}
      onSubmit={(event) => event.preventDefault()}
    >
      <h3 className="agent-edge-editor__title">Связь {edge.source} → {edge.target}</h3>
      <label className="agent-edge-editor__field" htmlFor="agent-edge-label">
        Метка
        <input
          id="agent-edge-label"
          type="text"
          value={label}
          onChange={(event: ChangeEvent<HTMLInputElement>) => {
            setLabel(event.target.value);
            apply({ label: event.target.value });
          }}
        />
      </label>
      <label className="agent-edge-editor__field" htmlFor="agent-edge-condition">
        Условие
        <input
          id="agent-edge-condition"
          type="text"
          value={condition}
          onChange={(event: ChangeEvent<HTMLInputElement>) => {
            setCondition(event.target.value);
            apply({ condition: event.target.value });
          }}
        />
      </label>
      {error ? (
        <p className="agent-edge-editor__error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="agent-edge-editor__actions">
        <button type="button" className="btn btn-sm btn-outline-danger" onClick={onDelete}>
          Удалить связь
        </button>
      </div>
    </form>
  );
}
