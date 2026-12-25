/**
 * Палитра узлов (волна 7, шаг 7.4): все 8 типов, drag-and-drop на холст и
 * добавление кликом. Клик и перетаскивание обрабатывает GraphEditor.
 */

import type { DragEvent } from 'react';
import { NODE_DRAG_MIME } from '../graph/nodes';
import { NODE_TYPES, NODE_TYPE_LABELS } from '../schema/constants';
import type { NodeType } from '../schema/constants';

export interface NodePaletteProps {
  onAdd: (type: NodeType) => void;
}

export function NodePalette({ onAdd }: NodePaletteProps) {
  const handleDragStart = (event: DragEvent<HTMLButtonElement>, type: NodeType) => {
    event.dataTransfer.setData(NODE_DRAG_MIME, type);
    event.dataTransfer.effectAllowed = 'copy';
  };

  return (
    <aside className="agent-builder__palette" aria-label="Палитра узлов">
      <h3 className="agent-builder__palette-title">Палитра узлов</h3>
      <p className="agent-builder__palette-hint small">
        Перетащите узел на холст или нажмите, чтобы добавить его в центр видимой области.
      </p>
      <ul className="agent-palette__list">
        {NODE_TYPES.map((type) => (
          <li key={type}>
            <button
              type="button"
              className={`agent-palette__item agent-palette__item--${type}`}
              draggable
              data-testid={`palette-${type}`}
              aria-label={`Добавить узел «${NODE_TYPE_LABELS[type]}»`}
              onDragStart={(event) => handleDragStart(event, type)}
              onClick={() => onAdd(type)}
            >
              {NODE_TYPE_LABELS[type]}
            </button>
          </li>
        ))}
      </ul>
    </aside>
  );
}
