/**
 * Панель трассы (волна 7, шаг 7.11): список событий запуска по возрастанию
 * seq — тип, node_id, статус/длительность, токены. Только сохранённые
 * (полученные опросом) данные, payload уже маскирован сервером.
 */

import {
  describeRunEvent,
  formatDuration,
  formatNumber,
} from './runEvents';
import type { RunEvent } from './types';

export interface TraceListProps {
  events: readonly RunEvent[];
}

export function TraceList({ events }: TraceListProps) {
  return (
    <div
      className="agent-builder__trace"
      data-testid="run-trace"
      role="region"
      aria-label="Трасса запуска"
    >
      <h3 className="h6 mb-1">Трасса запуска</h3>
      {events.length === 0 ? (
        <p className="small text-secondary mb-0" data-testid="run-trace-empty">
          Событий пока нет.
        </p>
      ) : (
        <ol className="list-unstyled agent-builder__events mb-0">
          {events.map((event) => {
            const d = describeRunEvent(event);
            const toolName = typeof event.payload.tool_name === 'string' ? event.payload.tool_name : null;
            return (
              <li
                key={event.seq}
                className="agent-builder__event"
                data-testid={`trace-event-${event.seq}`}
                data-type={event.type}
                data-node-id={d.nodeId ?? undefined}
                data-status={d.status ?? undefined}
              >
                <span className="agent-builder__event-seq">#{event.seq}</span>{' '}
                <strong>{d.label}</strong> <code>{event.type}</code>
                {d.nodeId ? (
                  <span>
                    {' '}
                    · узел <code>{d.nodeId}</code>
                  </span>
                ) : null}
                {d.status ? <span> · статус: {d.status}</span> : null}
                {toolName ? (
                  <span>
                    {' '}
                    · инструмент <code>{toolName}</code>
                  </span>
                ) : null}
                {d.durationMs !== null ? <span> · {formatDuration(d.durationMs)}</span> : null}
                {d.tokensTotal !== null ? (
                  <span>
                    {' '}
                    · токены: {d.tokensTotal} (вход {formatNumber(d.tokensIn)}, выход{' '}
                    {formatNumber(d.tokensOut)})
                  </span>
                ) : null}
                {d.errorCode ? <span> · ошибка: {d.errorCode}</span> : null}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
