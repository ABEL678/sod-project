import { describe, expect, it } from 'vitest';
import { buildReplaySteps } from './replay';
import { humanApprovalGraph, ALL_RUN_EVENTS, traceResponse } from './testBackend';
import type { RunEvent } from './types';

const graph = humanApprovalGraph();
const trace = traceResponse(42);

function steps() {
  return buildReplaySteps(ALL_RUN_EVENTS, trace.spans, graph.edges);
}

describe('replay: шаги из сохранённых событий и спанов', () => {
  it('один шаг на событие, по возрастанию seq, с подписями и узлами', () => {
    const result = steps();
    expect(result).toHaveLength(ALL_RUN_EVENTS.length);
    expect(result.map((step) => step.seq)).toEqual(ALL_RUN_EVENTS.map((item) => item.seq));
    expect(result.map((step) => step.index)).toEqual(ALL_RUN_EVENTS.map((_, index) => index));
    expect(result[0].type).toBe('run.started');
    expect(result[0].nodeId).toBeNull();
    expect(result[3].label).toBe('Узел запущен');
    expect(result[3].nodeId).toBe('draft_reply');
    expect(result[3].nodeType).toBe('llm');
  });

  it('подсветка связи: переход предыдущий узел → текущий узел по рёбрам графа', () => {
    const result = steps();
    const edgeOf = (seq: number) => result.find((step) => step.seq === seq)?.edgeIds;
    expect(edgeOf(2)).toEqual([]); // start_1 — первый узел
    expect(edgeOf(4)).toEqual(['edge_1']); // start_1 → draft_reply
    expect(edgeOf(7)).toEqual(['edge_2']); // draft_reply → approve_reply
    expect(edgeOf(11)).toEqual(['edge_3']); // approve_reply → send_reply
    expect(edgeOf(15)).toEqual(['edge_4']); // send_reply → end_1
    expect(edgeOf(17)).toEqual([]); // run.finished — без узла
  });

  it('данные шага: токены/модель/длительность из события и спана', () => {
    const result = steps();
    const usage = result.find((step) => step.type === 'token.usage');
    expect(usage?.tokensIn).toBe(4);
    expect(usage?.tokensOut).toBe(6);
    expect(usage?.tokensTotal).toBe(10);
    expect(usage?.model).toBe('gpt-4o-mini');
    expect(usage?.durationMs).toBe(120);
    expect(usage?.span?.kind).toBe('llm');
    const finished = result.find((step) => step.seq === 6);
    expect(finished?.durationMs).toBe(125);
    expect(finished?.span?.kind).toBe('node');
  });

  it('данные шага: вход/выход инструмента только из сохранённого (маскированного) payload', () => {
    const result = steps();
    const called = result.find((step) => step.type === 'tool.called');
    expect(called?.toolName).toBe('http_request');
    expect(called?.input).toEqual({
      url: 'https://example.com/api/support/reply',
      method: 'POST',
    });
    expect(called?.output).toBeNull();
    const toolResult = result.find((step) => step.type === 'tool.result');
    expect(toolResult?.output).toEqual({ http_status: 200 });
    expect(toolResult?.status).toBe('ok');
    expect(toolResult?.durationMs).toBe(30);
    expect(toolResult?.span?.kind).toBe('tool');
  });

  it('human.decision: решение и комментарий; run.finished: итоговый статус', () => {
    const result = steps();
    const decision = result.find((step) => step.type === 'human.decision');
    expect(decision?.decision).toBe('approve');
    expect(decision?.comment).toBe('Согласовано');
    const finalStep = result[result.length - 1];
    expect(finalStep.type).toBe('run.finished');
    expect(finalStep.runStatus).toBe('succeeded');
    expect(finalStep.tokensTotal).toBe(10);
  });

  it('пустые события — пустой список; события без спанов допустимы', () => {
    expect(buildReplaySteps([], [], graph.edges)).toEqual([]);
    const simple: RunEvent[] = [
      { seq: 1, type: 'node.started', payload: { node_id: 'draft_reply' } },
      { seq: 2, type: 'tool.result', payload: { node_id: 'draft_reply', ok: false, output: '***' } },
    ];
    const result = buildReplaySteps(simple, [], graph.edges);
    expect(result).toHaveLength(2);
    expect(result[1].status).toBe('error');
    expect(result[1].output).toBe('***');
    expect(result[1].span).toBeNull();
  });
});
