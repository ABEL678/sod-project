import { describe, expect, it } from 'vitest';
import {
  GRAPH_MODES,
  GRAPH_MODE_LABELS,
  NODE_TYPES,
  NODE_TYPE_LABELS,
  SUPPORTED_SCHEMA_VERSION,
  isGraphMode,
  isNodeType,
} from './constants';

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

  it('режимы графа совпадают с GRAPH_MODES доменной схемы', () => {
    expect([...GRAPH_MODES]).toEqual(['workflow', 'agent', 'multi-agent']);
  });

  it('isGraphMode принимает известный режим и отклоняет неизвестный', () => {
    for (const mode of GRAPH_MODES) expect(isGraphMode(mode)).toBe(true);
    expect(isGraphMode('chat')).toBe(false);
    expect(isGraphMode('')).toBe(false);
    expect(isGraphMode(undefined)).toBe(false);
    expect(isGraphMode(null)).toBe(false);
    expect(isGraphMode(1)).toBe(false);
  });

  it('подписи заданы для каждого типа узла и режима', () => {
    for (const type of NODE_TYPES) {
      expect(typeof NODE_TYPE_LABELS[type]).toBe('string');
      expect(NODE_TYPE_LABELS[type].length).toBeGreaterThan(0);
    }
    expect(Object.keys(NODE_TYPE_LABELS).sort()).toEqual([...NODE_TYPES].sort());
    for (const mode of GRAPH_MODES) {
      expect(typeof GRAPH_MODE_LABELS[mode]).toBe('string');
      expect(GRAPH_MODE_LABELS[mode].length).toBeGreaterThan(0);
    }
    expect(Object.keys(GRAPH_MODE_LABELS).sort()).toEqual([...GRAPH_MODES].sort());
  });
});
