import { describe, expect, it } from 'vitest';
import {
  activeNodeIdFromEvents,
  describeRunEvent,
  formatDuration,
  humanRequestFromEvents,
  mergeRunEvents,
} from './runEvents';
import { isTerminalStatus, runStatusLabel } from './types';
import type { RunEvent } from './types';
import { ALL_RUN_EVENTS, RUN_EVENTS_BEFORE } from './testBackend';

function event(seq: number, type: string, payload: Record<string, unknown> = {}): RunEvent {
  return { seq, type, payload };
}

describe('runEvents: описание событий', () => {
  it('token.usage: подпись, узел, токены и модель', () => {
    const d = describeRunEvent(RUN_EVENTS_BEFORE[4]);
    expect(d.label).toBe('Расход токенов');
    expect(d.nodeId).toBe('draft_reply');
    expect(d.tokensIn).toBe(4);
    expect(d.tokensOut).toBe(6);
    expect(d.tokensTotal).toBe(10);
    expect(d.model).toBe('gpt-4o-mini');
    expect(d.durationMs).toBe(120);
  });

  it('node.finished: статус и длительность; tool.result: статус ok/error', () => {
    const finished = describeRunEvent(RUN_EVENTS_BEFORE[5]);
    expect(finished.label).toBe('Узел завершён');
    expect(finished.nodeId).toBe('draft_reply');
    expect(finished.status).toBe('ok');
    expect(finished.durationMs).toBe(125);
    const tool = describeRunEvent(ALL_RUN_EVENTS[12]);
    expect(tool.label).toBe('Результат инструмента');
    expect(tool.status).toBe('ok');
    expect(tool.durationMs).toBe(30);
  });

  it('run.finished: итоговый статус и токены; неизвестный тип не ломает разбор', () => {
    const d = describeRunEvent(ALL_RUN_EVENTS[16]);
    expect(d.status).toBe('succeeded');
    expect(d.tokensIn).toBe(4);
    expect(d.tokensOut).toBe(6);
    expect(d.tokensTotal).toBe(10);
    const unknown = describeRunEvent({ seq: 1, type: 'custom.event', payload: {} });
    expect(unknown.label).toBe('custom.event');
    expect(unknown.nodeId).toBeNull();
    expect(unknown.status).toBeNull();
  });
});

describe('runEvents: активный узел по node.started/node.finished', () => {
  it('пустой список — нет активного узла', () => {
    expect(activeNodeIdFromEvents([])).toBeNull();
  });

  it('node.started подсвечивает узел, node.finished снимает подсветку', () => {
    expect(activeNodeIdFromEvents([event(1, 'run.started'), event(2, 'node.started', { node_id: 'start_1' })])).toBe('start_1');
    expect(
      activeNodeIdFromEvents([
        event(1, 'node.started', { node_id: 'start_1' }),
        event(2, 'node.finished', { node_id: 'start_1' }),
      ]),
    ).toBeNull();
  });

  it('paused_human: незакрытый human-in-the-loop остаётся активным', () => {
    expect(activeNodeIdFromEvents(RUN_EVENTS_BEFORE)).toBe('approve_reply');
  });

  it('run.finished снимает подсветку даже при незакрытом узле', () => {
    expect(
      activeNodeIdFromEvents([
        event(1, 'node.started', { node_id: 'end_1' }),
        event(2, 'run.finished', { status: 'succeeded' }),
      ]),
    ).toBeNull();
  });
});

describe('runEvents: запрос HITL и слияние порций', () => {
  it('human.requested: последний запрос с сообщением, опциями и данными', () => {
    const request = humanRequestFromEvents(RUN_EVENTS_BEFORE);
    expect(request).not.toBeNull();
    expect(request?.nodeId).toBe('approve_reply');
    expect(request?.message).toBe('Проверьте черновик ответа клиенту.');
    expect(request?.options).toEqual(['approve', 'reject', 'edit']);
    expect(request?.data).toEqual({ draft: 'Здравствуйте! Ваша заявка принята.' });
    expect(humanRequestFromEvents([event(1, 'run.started')])).toBeNull();
  });

  it('mergeRunEvents убирает дубли по seq и сортирует по возрастанию', () => {
    const merged = mergeRunEvents([event(2, 'node.started'), event(1, 'run.started')], [event(2, 'node.finished'), event(3, 'run.finished')]);
    expect(merged.map((item) => item.seq)).toEqual([1, 2, 3]);
    expect(merged[1].type).toBe('node.finished');
  });

  it('статусы: терминальные и подписи', () => {
    expect(isTerminalStatus('succeeded')).toBe(true);
    expect(isTerminalStatus('paused_human')).toBe(false);
    expect(isTerminalStatus(null)).toBe(false);
    expect(runStatusLabel('paused_human')).toBe('Ждёт решения человека');
    expect(formatDuration(1500)).toBe('1.5 с');
    expect(formatDuration(null)).toBe('—');
  });
});
