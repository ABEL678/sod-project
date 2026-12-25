import { describe, expect, it } from 'vitest';
import { NODE_TYPE_DEFAULTS } from './defaults';
import { createNode, defaultNodeData, NODE_ID_PREFIX, nextNodeId } from './nodes';
import { NODE_TYPES } from '../schema/constants';

describe('nodes: фабрика узлов палитры', () => {
  it('создаёт узел каждого из 8 типов с уникальным id в нужной позиции', () => {
    const created = [] as { id: string }[];
    for (const type of NODE_TYPES) {
      const node = createNode(type, { x: 10.4, y: 20.6 }, created);
      created.push(node);
      expect(node.type).toBe(type);
      expect(node.id).toBe(`${NODE_ID_PREFIX[type]}_1`);
      expect(node.position).toEqual({ x: 10, y: 21 });
    }
    expect(new Set(created.map((node) => node.id)).size).toBe(NODE_TYPES.length);
  });

  it('nextNodeId не конфликтует с существующими id (llm_1, llm_2 → llm_3)', () => {
    const existing = [{ id: 'llm_1' }, { id: 'llm_2' }, { id: 'other' }];
    expect(nextNodeId(existing, 'llm')).toBe('llm_3');
    expect(nextNodeId(existing, 'tool')).toBe('tool_1');
  });

  it('nextNodeId учитывает чужой префикс и id не по шаблону', () => {
    const existing = [{ id: 'llm_1' }, { id: 'start' }, { id: 'llm_10' }];
    expect(nextNodeId(existing, 'llm')).toBe('llm_2');
  });

  it('human-in-the-loop получает префикс hitl, end — end', () => {
    expect(nextNodeId([], 'human-in-the-loop')).toBe('hitl_1');
    expect(nextNodeId([], 'end')).toBe('end_1');
  });

  it('data по умолчанию совпадает с NODE_TYPE_DEFAULTS для tool/memory/guardrail', () => {
    expect(createNode('tool', { x: 0, y: 0 }, []).data).toEqual(NODE_TYPE_DEFAULTS.tool);
    expect(createNode('memory', { x: 0, y: 0 }, []).data).toEqual(NODE_TYPE_DEFAULTS.memory);
    expect(createNode('guardrail', { x: 0, y: 0 }, []).data).toEqual(NODE_TYPE_DEFAULTS.guardrail);
  });

  it('у start/llm/router/end/human-in-the-loop data по умолчанию пустая', () => {
    for (const type of ['start', 'llm', 'router', 'end', 'human-in-the-loop'] as const) {
      expect(createNode(type, { x: 0, y: 0 }, []).data).toEqual({});
    }
  });

  it('defaultNodeData возвращает копию: мутация не меняет NODE_TYPE_DEFAULTS', () => {
    const data = defaultNodeData('tool');
    data.dangerous = true;
    expect(NODE_TYPE_DEFAULTS.tool.dangerous).toBe(false);
    expect(defaultNodeData('tool').dangerous).toBe(false);
  });
});
