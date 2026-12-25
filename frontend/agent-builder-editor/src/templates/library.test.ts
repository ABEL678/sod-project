import { describe, expect, it } from 'vitest';
import { buildTemplateImportPayload, findTemplate, GRAPH_TEMPLATES } from './library';
import { toEditorGraph } from '../graph/defaults';
import { localValidateGraph } from '../graph/localValidation';
import type { GraphJson } from '../graph/types';

function editorOf(templateIndex: number) {
  const template = GRAPH_TEMPLATES[templateIndex];
  return toEditorGraph(template.graph as unknown as GraphJson);
}

describe('Библиотека шаблонов (7.9)', () => {
  it('содержит минимум 3 шаблона с уникальными id и ожидаемыми названиями', () => {
    expect(GRAPH_TEMPLATES.length).toBeGreaterThanOrEqual(3);
    expect(new Set(GRAPH_TEMPLATES.map((item) => item.id)).size).toBe(GRAPH_TEMPLATES.length);
    expect(GRAPH_TEMPLATES.map((item) => item.title)).toEqual(
      expect.arrayContaining(['Чат-бот поддержки', 'RAG-агент', 'Подтверждение человеком']),
    );
    for (const template of GRAPH_TEMPLATES) {
      expect(template.description.length).toBeGreaterThan(10);
      expect(findTemplate(template.id)).toBe(template);
      expect(template.graph.schema_version).toBe(1);
    }
    expect(findTemplate('нет-такого')).toBeNull();
  });

  it('режимы шаблонов соответствуют смыслу', () => {
    expect(findTemplate('support-bot')?.graph.mode).toBe('agent');
    expect(findTemplate('rag-agent')?.graph.mode).toBe('agent');
    expect(findTemplate('human-approval')?.graph.mode).toBe('workflow');
  });

  it('все шаблоны валидны локальным валидатором (без ошибок и предупреждений)', () => {
    for (const template of GRAPH_TEMPLATES) {
      const graph = toEditorGraph(template.graph as unknown as GraphJson);
      expect(localValidateGraph(graph), template.id).toEqual([]);
    }
  });

  it('RAG-агент объявляет инструмент поиска по документам и ограждение входа', () => {
    const graph = editorOf(GRAPH_TEMPLATES.findIndex((item) => item.id === 'rag-agent'));
    const llm = graph.nodes.find((node) => node.type === 'llm');
    expect(llm).toBeTruthy();
    const data = llm?.data as Record<string, unknown>;
    expect(data.tools).toEqual(['search_project_documents']);
    const guardrail = graph.nodes.find((node) => node.type === 'guardrail');
    expect((guardrail?.data as Record<string, unknown>).rule).toBe('injection_defense');
    expect((guardrail?.data as Record<string, unknown>).stage).toBe('input');
  });

  it('Подтверждение человеком содержит HITL и опасный инструмент после него', () => {
    const graph = editorOf(GRAPH_TEMPLATES.findIndex((item) => item.id === 'human-approval'));
    const hitl = graph.nodes.find((node) => node.type === 'human-in-the-loop');
    expect(hitl).toBeTruthy();
    const tool = graph.nodes.find((node) => node.type === 'tool');
    expect(tool).toBeTruthy();
    const data = tool?.data as Record<string, unknown>;
    expect(data.dangerous).toBe(true);
    expect(data.requires_approval).toBe(true);
    const incoming = graph.edges.find((edge) => edge.target === tool?.id);
    expect(incoming?.source).toBe(hitl?.id);
  });

  it('Чат-бот поддержки — агент без инструментов с одним start и достижимым end', () => {
    const graph = editorOf(GRAPH_TEMPLATES.findIndex((item) => item.id === 'support-bot'));
    expect(graph.nodes.filter((node) => node.type === 'start')).toHaveLength(1);
    expect(graph.nodes.some((node) => node.type === 'end')).toBe(true);
    const llm = graph.nodes.find((node) => node.type === 'llm');
    expect((llm?.data as Record<string, unknown>).tools).toEqual([]);
    expect(graph.edges.some((edge) => edge.source === llm?.id)).toBe(true);
  });

  it('документ шаблона переживает round-trip graph → JSON → graph без служебных полей', () => {
    for (const template of GRAPH_TEMPLATES) {
      const graph = editorOf(GRAPH_TEMPLATES.indexOf(template));
      const parsed: unknown = JSON.parse(JSON.stringify(graph));
      expect(parsed).toEqual(graph);
      const text = JSON.stringify(parsed);
      expect(text).not.toContain('issueLevel');
      expect(text).not.toContain('isMultiAgent');
      expect(text).not.toContain('"selected"');
      expect(localValidateGraph(toEditorGraph(parsed as GraphJson))).toEqual([]);
    }
  });

  it('payload импорта создаёт новый граф: документ + имя, без target_graph_id/base_version', () => {
    const template = findTemplate('support-bot');
    expect(template).not.toBeNull();
    const payload = buildTemplateImportPayload(template!);
    expect(Object.keys(payload).sort()).toEqual(['graph', 'name']);
    expect(payload.name).toBe('Чат-бот поддержки');
    expect(payload.graph.schema_version).toBe(1);
    expect(payload.graph.name).toBe('Чат-бот поддержки');
    expect(payload.graph.mode).toBe('agent');
    expect('target_graph_id' in payload).toBe(false);
    expect('base_version' in payload).toBe(false);
    (payload.graph as { name: string }).name = 'Изменено';
    const fresh = buildTemplateImportPayload(template!);
    expect(fresh.graph.name).toBe('Чат-бот поддержки');
  });
});
