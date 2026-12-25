// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { NodeInspector } from './NodeInspector';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
import type { EditorGraphJson, EditorGraphNode } from '../graph/types';
import type { ApiIssue } from '../island/api';

afterEach(() => cleanup());

function makeGraph(node: EditorGraphNode, extra: Partial<EditorGraphJson> = {}): EditorGraphJson {
  return {
    schema_version: 1,
    id: '7',
    name: 'Поддержка',
    mode: 'workflow',
    nodes: [node],
    edges: [],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
    ...extra,
  };
}

function renderInspector(node: EditorGraphNode, overrides: {
  issues?: ApiIssue[];
  canWrite?: boolean;
  graph?: EditorGraphJson;
} = {}) {
  const onChange = vi.fn();
  const graph = overrides.graph ?? makeGraph(node);
  render(
    <NodeInspector
      node={node}
      graph={graph}
      issues={overrides.issues ?? []}
      canWrite={overrides.canWrite ?? true}
      onChange={onChange}
    />,
  );
  return { onChange, graph };
}

const llmNode: EditorGraphNode = {
  id: 'llm_1',
  type: 'llm',
  data: { model: 'gpt', prompt: 'Ответь', tools: ['calc'], temperature: 0.2 },
  position: { x: 0, y: 0 },
};

describe('NodeInspector: поля по типу узла', () => {
  it('llm: model, prompt, system_prompt, temperature, tools и лимиты', () => {
    renderInspector(llmNode);
    expect((screen.getByLabelText('Модель') as HTMLInputElement).value).toBe('gpt');
    expect((screen.getByLabelText('Промпт') as HTMLTextAreaElement).value).toBe('Ответь');
    expect(screen.getByLabelText('Системный промпт')).toBeTruthy();
    expect((screen.getByLabelText('Температура') as HTMLInputElement).value).toBe('0.2');
    expect((screen.getByLabelText('Инструменты (по одному в строке)') as HTMLTextAreaElement).value).toBe('calc');
    expect(screen.getByLabelText('Макс. шагов')).toBeTruthy();
    expect(screen.getByLabelText('Макс. токенов')).toBeTruthy();
    expect(screen.getByLabelText('Таймаут, мс')).toBeTruthy();
    expect(screen.getByLabelText('Повторы')).toBeTruthy();
  });

  it('tool: tool_name, input_schema, флаги и лимиты', () => {
    renderInspector({
      id: 'tool_1',
      type: 'tool',
      data: { tool_name: 'calc', input_schema: { type: 'object' }, dangerous: true, requires_approval: false },
      position: { x: 0, y: 0 },
    });
    expect((screen.getByLabelText('Название инструмента') as HTMLInputElement).value).toBe('calc');
    expect((screen.getByLabelText('JSON-схема входа') as HTMLTextAreaElement).value).toContain('"type": "object"');
    expect((screen.getByLabelText('Опасный инструмент') as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText('Требует подтверждения') as HTMLInputElement).checked).toBe(false);
    expect(screen.getByLabelText('Идемпотентный')).toBeTruthy();
    expect(screen.getByLabelText('Повторы')).toBeTruthy();
  });

  it('router: условия, ребро по умолчанию и условия исходящих рёбер', () => {
    const node: EditorGraphNode = { id: 'router_1', type: 'router', data: { conditions: ['x > 1'] }, position: { x: 0, y: 0 } };
    const graph = makeGraph(node, {
      edges: [{ id: 'edge_1', source: 'router_1', target: 'end', condition: 'x > 1', label: null }],
    });
    renderInspector(node, { graph });
    expect((screen.getByLabelText('Условия (по одному в строке)') as HTMLTextAreaElement).value).toBe('x > 1');
    expect(screen.getByLabelText('Ребро по умолчанию (id)')).toBeTruthy();
    const outgoing = screen.getByTestId('router-outgoing');
    expect(outgoing.textContent).toContain('edge_1 → end: x > 1');
  });

  it('memory: ключ и операция', () => {
    renderInspector({ id: 'memory_1', type: 'memory', data: { key: 'ctx', operation: 'write' }, position: { x: 0, y: 0 } });
    expect((screen.getByLabelText('Ключ') as HTMLInputElement).value).toBe('ctx');
    expect((screen.getByLabelText('Операция') as HTMLSelectElement).value).toBe('write');
  });

  it('guardrail: правило, этап, действие', () => {
    renderInspector({ id: 'guardrail_1', type: 'guardrail', data: { rule: 'no-secrets', stage: 'output', action: 'mask' }, position: { x: 0, y: 0 } });
    expect((screen.getByLabelText('Правило') as HTMLTextAreaElement).value).toBe('no-secrets');
    expect((screen.getByLabelText('Этап') as HTMLSelectElement).value).toBe('output');
    expect((screen.getByLabelText('Действие') as HTMLSelectElement).value).toBe('mask');
  });

  it('human-in-the-loop: сообщение, таймаут, варианты', () => {
    renderInspector({
      id: 'hitl_1',
      type: 'human-in-the-loop',
      data: { message: 'Подтвердить?', approval_timeout_ms: 30000, options: ['yes', 'no'] },
      position: { x: 0, y: 0 },
    });
    expect((screen.getByLabelText('Сообщение') as HTMLTextAreaElement).value).toBe('Подтвердить?');
    expect((screen.getByLabelText('Таймаут подтверждения, мс') as HTMLInputElement).value).toBe('30000');
    expect((screen.getByLabelText('Варианты (по одному в строке)') as HTMLTextAreaElement).value).toBe('yes\nno');
  });

  it('start/end: дополнительных свойств нет', () => {
    renderInspector({ id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } });
    expect(screen.getByText('У этого типа узла нет дополнительных свойств.')).toBeTruthy();
  });
});

describe('NodeInspector: изменения и подсветка ошибок', () => {
  it('изменение prompt отдаёт patch {prompt} без потери остальных полей', () => {
    const { onChange } = renderInspector(llmNode);
    fireEvent.change(screen.getByLabelText('Промпт'), { target: { value: 'Новый промпт' } });
    expect(onChange).toHaveBeenCalledWith({ prompt: 'Новый промпт' });
  });

  it('очистка model отдаёт {model: ""}', () => {
    const { onChange } = renderInspector(llmNode);
    fireEvent.change(screen.getByLabelText('Модель'), { target: { value: '' } });
    expect(onChange).toHaveBeenCalledWith({ model: '' });
  });

  it('ошибка data.model подсвечивает поле и показывает сообщение', () => {
    const issues: ApiIssue[] = [{
      severity: 'error', code: 'missing_required_field',
      message: 'Узел llm «llm_1»: обязательное поле data.model не задано.',
      node_id: 'llm_1', path: 'data.model',
    }];
    renderInspector(llmNode, { issues });
    const input = screen.getByLabelText('Модель');
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByTestId('field-error-llm_1-model').textContent).toContain('data.model');
    // чужое поле не подсвечено
    expect(screen.queryByTestId('field-error-llm_1-prompt')).toBeNull();
  });

  it('серверное замечание по пути data.prompt размечает поле prompt', () => {
    const issues: ApiIssue[] = [{
      severity: 'warning', code: 'invalid_field', message: 'Сервер: проверьте prompt',
      node_id: 'llm_1', path: 'data.prompt',
    }];
    renderInspector(llmNode, { issues });
    expect(screen.getByTestId('field-error-llm_1-prompt').textContent).toContain('Сервер: проверьте prompt');
    expect(screen.getByLabelText('Промпт').getAttribute('aria-invalid')).toBeNull();
  });

  it('невалидный JSON в input_schema не уходит в onChange и показывает локальную ошибку', () => {
    const { onChange } = renderInspector({
      id: 'tool_1', type: 'tool', data: { tool_name: 'calc', input_schema: { type: 'object' } }, position: { x: 0, y: 0 },
    });
    fireEvent.change(screen.getByLabelText('JSON-схема входа'), { target: { value: '{битый' } });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByTestId('field-error-tool_1-input_schema').textContent).toContain('корректным JSON');
    fireEvent.change(screen.getByLabelText('JSON-схема входа'), { target: { value: '{"type":"object"}' } });
    expect(onChange).toHaveBeenCalledWith({ input_schema: { type: 'object' } });
  });

  it('checkbox dangerous отдаёт boolean', () => {
    const { onChange } = renderInspector({
      id: 'tool_1', type: 'tool', data: { tool_name: 'calc' }, position: { x: 0, y: 0 },
    });
    fireEvent.click(screen.getByLabelText('Опасный инструмент'));
    expect(onChange).toHaveBeenCalledWith({ dangerous: true });
  });

  it('строковое поле лимита: отрицательное значение → число', () => {
    const node: EditorGraphNode = { ...llmNode, data: { ...llmNode.data, max_tokens: 5 } };
    const { onChange } = renderInspector(node);
    expect((screen.getByLabelText('Макс. токенов') as HTMLInputElement).value).toBe('5');
    fireEvent.change(screen.getByLabelText('Макс. токенов'), { target: { value: '-5' } });
    expect(onChange).toHaveBeenCalledWith({ max_tokens: -5 });
  });

  it('строковое поле лимита: пусто → undefined', () => {
    const node: EditorGraphNode = { ...llmNode, data: { ...llmNode.data, max_tokens: 5 } };
    const { onChange } = renderInspector(node);
    fireEvent.change(screen.getByLabelText('Макс. токенов'), { target: { value: '' } });
    expect(onChange).toHaveBeenCalledWith({ max_tokens: undefined });
  });

  it('viewer: поля только для чтения', () => {
    renderInspector(llmNode, { canWrite: false });
    expect((screen.getByLabelText('Модель') as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByLabelText('Промпт') as HTMLTextAreaElement).disabled).toBe(true);
    expect(screen.getByText('Только просмотр')).toBeTruthy();
  });
});
