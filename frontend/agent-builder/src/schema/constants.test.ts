import { describe, expect, it } from 'vitest';
import { NODE_TYPES, SUPPORTED_SCHEMA_VERSION, isNodeType } from './constants';

describe('schema/constants', () => {
  it('поддерживаемая версия схемы — 1', () => {
    expect(SUPPORTED_SCHEMA_VERSION).toBe(1);
  });

  it('список типов узлов содержит ровно 8 типов в порядке спецификации', () => {
    expect([...NODE_TYPES]).toEqual([
      'start',
      'llm',
      'tool',
      'router',
      'memory',
      'guardrail',
      'human-in-the-loop',
      'end',
    ]);
  });

  it('типы узлов не повторяются', () => {
    expect(new Set(NODE_TYPES).size).toBe(NODE_TYPES.length);
  });

  it('isNodeType принимает известный тип и отклоняет неизвестный', () => {
    for (const type of NODE_TYPES) {
      expect(isNodeType(type)).toBe(true);
    }
    expect(isNodeType('unknown')).toBe(false);
    expect(isNodeType('')).toBe(false);
  });

  it('isNodeType отклоняет не-строки', () => {
    expect(isNodeType(undefined)).toBe(false);
    expect(isNodeType(null)).toBe(false);
    expect(isNodeType(1)).toBe(false);
    expect(isNodeType({ type: 'start' })).toBe(false);
  });
});
