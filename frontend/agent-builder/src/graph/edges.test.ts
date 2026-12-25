import { describe, expect, it } from 'vitest';
import {
  cleanEdgeText,
  createEdgeFromConnection,
  EDGE_ERROR_MESSAGES,
  formatEdgeLabel,
  hasInputPort,
  hasOutputPort,
  isDuplicateEdge,
  nextEdgeId,
  normalizeEdgeText,
  reconnectEdgeLogic,
  updateEdgeFields,
  validateConnection,
} from './edges';
import type { EditorGraphNode, GraphEdge } from './types';
import { NODE_TYPES } from '../schema/constants';

const nodes = [
  { id: 'start', type: 'start' },
  { id: 'llm_1', type: 'llm' },
  { id: 'llm_2', type: 'llm' },
  { id: 'end', type: 'end' },
] as readonly Pick<EditorGraphNode, 'id' | 'type'>[];

function connection(overrides: Record<string, unknown> = {}) {
  return {
    source: 'start',
    target: 'llm_1',
    sourceHandle: 'out',
    targetHandle: 'in',
    ...overrides,
  };
}

function edge(overrides: Partial<GraphEdge> = {}): GraphEdge {
  return { id: 'edge_1', source: 'start', target: 'llm_1', condition: null, label: null, ...overrides };
}

describe('edges: порты узлов', () => {
  it('start без входа, end без выхода, остальные типы имеют оба порта', () => {
    for (const type of NODE_TYPES) {
      expect(hasInputPort(type)).toBe(type !== 'start');
      expect(hasOutputPort(type)).toBe(type !== 'end');
    }
  });
});

describe('edges: нормализация текста', () => {
  it('normalizeEdgeText: trim + схлопывание пробелов, null/undefined → пустая строка', () => {
    expect(normalizeEdgeText('  a   b  ')).toBe('a b');
    expect(normalizeEdgeText(null)).toBe('');
    expect(normalizeEdgeText(undefined)).toBe('');
    expect(normalizeEdgeText('   ')).toBe('');
  });

  it('cleanEdgeText: trim, пустая строка → null', () => {
    expect(cleanEdgeText('  да  ')).toBe('да');
    expect(cleanEdgeText('   ')).toBeNull();
    expect(cleanEdgeText('')).toBeNull();
    expect(cleanEdgeText(null)).toBeNull();
  });
});

describe('edges: создание допустимой связи (onConnect)', () => {
  it('start → llm_1: допустимая связь получает уникальный id и пустые метку/условие', () => {
    const result = createEdgeFromConnection(nodes, [], connection());
    expect(result).toEqual({
      ok: true,
      edge: { id: 'edge_1', source: 'start', target: 'llm_1', condition: null, label: null },
    });
  });

  it('id ребра не конфликтует с существующими: edge_1, edge_2 → edge_3', () => {
    expect(nextEdgeId([edge({ id: 'edge_1' }), edge({ id: 'edge_2' })])).toBe('edge_3');
    const result = createEdgeFromConnection(
      nodes,
      [edge({ id: 'edge_1', label: 'A' }), edge({ id: 'edge_2', target: 'llm_2' })],
      connection(),
    );
    expect(result.ok && result.edge.id).toBe('edge_3');
  });

  it('условие и метка из connection очищаются от пробелов, пустые → null', () => {
    const result = createEdgeFromConnection(
      nodes,
      [],
      connection({ condition: '  score > 0.5  ', label: '  Да  ' }),
    );
    expect(result.ok && result.edge.condition).toBe('score > 0.5');
    expect(result.ok && result.edge.label).toBe('Да');
    const empty = createEdgeFromConnection(nodes, [], connection({ condition: '   ', label: '' }));
    expect(empty.ok && empty.edge.condition).toBeNull();
    expect(empty.ok && empty.edge.label).toBeNull();
  });

  it('любая пара типов с совместимыми портами допустима (llm → tool, tool → end, router → router)', () => {
    const extra = [
      { id: 'tool_1', type: 'tool' },
      { id: 'router_1', type: 'router' },
      { id: 'router_2', type: 'router' },
    ] as const;
    const all = [...nodes, ...extra];
    expect(createEdgeFromConnection(all, [], connection({ source: 'llm_1', target: 'tool_1' })).ok).toBe(true);
    expect(createEdgeFromConnection(all, [], connection({ source: 'tool_1', target: 'end' })).ok).toBe(true);
    expect(createEdgeFromConnection(all, [], connection({ source: 'router_1', target: 'router_2' })).ok).toBe(true);
    expect(createEdgeFromConnection(all, [], connection({ source: 'start', target: 'end' })).ok).toBe(true);
  });
});

describe('edges: запрет петли', () => {
  it('узел сам на себя (llm_1 → llm_1) отклоняется с подсказкой о петле', () => {
    const result = createEdgeFromConnection(nodes, [], connection({ source: 'llm_1', target: 'llm_1' }));
    expect(result).toEqual({ ok: false, code: 'self_loop', message: EDGE_ERROR_MESSAGES.self_loop });
    expect(result.ok === false && result.message).toContain('петля');
  });

  it('start → start отклоняется как петля (проверка петли раньше проверки портов)', () => {
    const result = createEdgeFromConnection(nodes, [], connection({ source: 'start', target: 'start' }));
    expect(result.ok === false && result.code).toBe('self_loop');
  });
});

describe('edges: запрет дублирующей связи', () => {
  it('точный дубль (source, target, condition, label) отклоняется', () => {
    const existing = [edge({ condition: 'x > 1', label: 'Да' })];
    const result = validateConnection(
      nodes,
      existing,
      connection({ condition: 'x > 1', label: 'Да' }),
    );
    expect(result.ok === false && result.code).toBe('duplicate_edge');
  });

  it('дубль с ненормализованными пробелами в условии/метке отклоняется', () => {
    const existing = [edge({ condition: 'x  >  1', label: ' Да ' })];
    expect(isDuplicateEdge(existing, { source: 'start', target: 'llm_1', condition: ' x > 1 ', label: 'Да' })).toBe(true);
    const result = createEdgeFromConnection(
      nodes,
      existing,
      connection({ condition: 'x > 1', label: 'Да' }),
    );
    expect(result.ok === false && result.code).toBe('duplicate_edge');
  });

  it('пустая строка и null считаются одинаковыми при проверке дубля', () => {
    const existing = [edge({ condition: null, label: null })];
    expect(isDuplicateEdge(existing, { source: 'start', target: 'llm_1', condition: '  ', label: '' })).toBe(true);
  });

  it('другое условие при тех же концах допустимо (ветвление router)', () => {
    const existing = [edge({ condition: 'x > 1' })];
    const result = createEdgeFromConnection(nodes, existing, connection({ condition: 'x <= 1' }));
    expect(result.ok).toBe(true);
  });

  it('другая метка при том же условии допустима', () => {
    const existing = [edge({ condition: 'x > 1', label: 'Да' })];
    const result = createEdgeFromConnection(nodes, existing, connection({ condition: 'x > 1', label: 'Нет' }));
    expect(result.ok).toBe(true);
  });

  it('другие концы при тех же метке/условии допустимы', () => {
    const existing = [edge({ target: 'llm_2', condition: 'x > 1' })];
    const result = createEdgeFromConnection(nodes, existing, connection({ target: 'llm_1', condition: 'x > 1' }));
    expect(result.ok).toBe(true);
  });

  it('ignoreEdgeId исключает саму редактируемую связь из проверки дублей', () => {
    const existing = [edge({ condition: 'x > 1' })];
    expect(
      isDuplicateEdge(existing, { source: 'start', target: 'llm_1', condition: 'x > 1' }, 'edge_1'),
    ).toBe(false);
    expect(validateConnection(nodes, existing, connection({ condition: 'x > 1' }), { ignoreEdgeId: 'edge_1' }).ok).toBe(true);
  });
});

describe('edges: запрет несовместимых портов и отсутствующих узлов', () => {
  it('end → llm отклоняется: у end нет выхода', () => {
    const result = createEdgeFromConnection(nodes, [], connection({ source: 'end', target: 'llm_1' }));
    expect(result.ok === false && result.code).toBe('source_is_end');
    expect(result.ok === false && result.message).toContain('Завершение');
  });

  it('llm → start отклоняется: у start нет входа', () => {
    const result = createEdgeFromConnection(nodes, [], connection({ source: 'llm_1', target: 'start' }));
    expect(result.ok === false && result.code).toBe('target_is_start');
    expect(result.ok === false && result.message).toContain('Старт');
  });

  it('выход → выход (sourceHandle = in) отклоняется', () => {
    const result = createEdgeFromConnection(nodes, [], connection({ sourceHandle: 'in', targetHandle: 'in' }));
    expect(result.ok === false && result.code).toBe('invalid_source_port');
  });

  it('вход → вход (targetHandle = out) отклоняется', () => {
    const result = createEdgeFromConnection(nodes, [], connection({ sourceHandle: 'out', targetHandle: 'out' }));
    expect(result.ok === false && result.code).toBe('invalid_target_port');
  });

  it('отсутствующие handle (null/undefined) отклоняются как несовместимые порты', () => {
    expect(createEdgeFromConnection(nodes, [], connection({ sourceHandle: null })).ok).toBe(false);
    expect(createEdgeFromConnection(nodes, [], connection({ targetHandle: undefined })).ok).toBe(false);
  });

  it('несуществующий источник или приёмник отклоняется', () => {
    expect(createEdgeFromConnection(nodes, [], connection({ source: 'nope' })).ok).toBe(false);
    const result = createEdgeFromConnection(nodes, [], connection({ target: 'nope' }));
    expect(result.ok === false && result.code).toBe('missing_node');
    expect(createEdgeFromConnection(nodes, [], connection({ source: null, target: null })).ok).toBe(false);
  });
});

describe('edges: переподключение связи (onReconnect)', () => {
  it('допустимая переподвязка меняет конец, сохраняя id, метку и условие', () => {
    const existing = [edge({ condition: 'x > 1', label: 'Да' })];
    const result = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ target: 'llm_2', condition: null, label: null }));
    expect(result).toEqual({
      ok: true,
      edge: { id: 'edge_1', source: 'start', target: 'llm_2', condition: 'x > 1', label: 'Да' },
    });
  });

  it('переподвязка на те же концы допустима (связь не дубль сама себе)', () => {
    const existing = [edge()];
    expect(reconnectEdgeLogic(nodes, existing, 'edge_1', connection()).ok).toBe(true);
  });

  it('переподвязка источника к llm_1 → end допустима', () => {
    const existing = [edge()];
    const result = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ source: 'llm_1', target: 'end' }));
    expect(result.ok && result.edge).toMatchObject({ id: 'edge_1', source: 'llm_1', target: 'end' });
  });

  it('переподвязка в петлю отклоняется', () => {
    const existing = [edge({ source: 'llm_1', target: 'end' })];
    const result = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ source: 'llm_1', target: 'llm_1' }));
    expect(result.ok === false && result.code).toBe('self_loop');
  });

  it('переподвязка источника end отклоняется', () => {
    const existing = [edge()];
    const result = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ source: 'end', target: 'llm_2' }));
    expect(result.ok === false && result.code).toBe('source_is_end');
  });

  it('переподвязка приёмника start отклоняется', () => {
    const existing = [edge({ source: 'llm_1', target: 'end' })];
    const result = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ source: 'llm_1', target: 'start' }));
    expect(result.ok === false && result.code).toBe('target_is_start');
  });

  it('переподвязка в несовместимый порт отклоняется', () => {
    const existing = [edge()];
    const wrongTarget = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ target: 'llm_2', targetHandle: 'out' }));
    expect(wrongTarget.ok === false && wrongTarget.code).toBe('invalid_target_port');
    const wrongSource = reconnectEdgeLogic(nodes, existing, 'edge_1', connection({ source: 'llm_2', sourceHandle: null }));
    expect(wrongSource.ok === false && wrongSource.code).toBe('invalid_source_port');
  });

  it('переподвязка, создающая дубль с другой связью, отклоняется', () => {
    const existing = [
      edge({ id: 'edge_1', source: 'start', target: 'llm_1', condition: 'a' }),
      edge({ id: 'edge_2', source: 'start', target: 'llm_2', condition: 'a' }),
    ];
    const result = reconnectEdgeLogic(nodes, existing, 'edge_2', connection({ source: 'start', target: 'llm_1', condition: 'a' }));
    expect(result.ok === false && result.code).toBe('duplicate_edge');
  });

  it('переподвязка несуществующей связи → missing_edge', () => {
    const result = reconnectEdgeLogic(nodes, [edge()], 'edge_99', connection());
    expect(result.ok === false && result.code).toBe('missing_edge');
  });
});

describe('edges: редактирование label и condition', () => {
  it('устанавливает метку и условие с trim', () => {
    const result = updateEdgeFields(nodes, [edge()], 'edge_1', { label: '  Да  ', condition: '  score > 0.5 ' });
    expect(result.ok && result.edge).toEqual({
      id: 'edge_1', source: 'start', target: 'llm_1', condition: 'score > 0.5', label: 'Да',
    });
  });

  it('пустые значения очищают метку/условие в null', () => {
    const existing = [edge({ label: 'Да', condition: 'x > 1' })];
    const result = updateEdgeFields(nodes, existing, 'edge_1', { label: '   ', condition: '' });
    expect(result.ok && result.edge.label).toBeNull();
    expect(result.ok && result.edge.condition).toBeNull();
  });

  it('непереданное поле сохраняется', () => {
    const existing = [edge({ label: 'Да', condition: 'x > 1' })];
    const result = updateEdgeFields(nodes, existing, 'edge_1', { label: 'Нет' });
    expect(result.ok && result.edge).toMatchObject({ label: 'Нет', condition: 'x > 1' });
  });

  it('редактирование, создающее дубль с другой связью, отклоняется', () => {
    const existing = [
      edge({ id: 'edge_1', condition: 'a' }),
      edge({ id: 'edge_2', condition: 'b' }),
    ];
    const result = updateEdgeFields(nodes, existing, 'edge_2', { condition: '  a  ' });
    expect(result.ok === false && result.code).toBe('duplicate_edge');
  });

  it('изменение метки или условия, отличающее связь от соседней, допустимо', () => {
    const existing = [
      edge({ id: 'edge_1', condition: 'a', label: null }),
      edge({ id: 'edge_2', condition: 'a', label: 'Нет' }),
    ];
    expect(updateEdgeFields(nodes, existing, 'edge_2', { label: 'Да' }).ok).toBe(true);
  });

  it('несуществующая связь → missing_edge', () => {
    const result = updateEdgeFields(nodes, [edge()], 'edge_99', { label: 'x' });
    expect(result.ok === false && result.code).toBe('missing_edge');
  });
});

describe('edges: подпись ребра', () => {
  it('formatEdgeLabel: метка, условие или оба значения', () => {
    expect(formatEdgeLabel({ label: 'Да', condition: 'x > 1' })).toBe('Да · x > 1');
    expect(formatEdgeLabel({ label: 'Да', condition: null })).toBe('Да');
    expect(formatEdgeLabel({ label: null, condition: 'x > 1' })).toBe('x > 1');
    expect(formatEdgeLabel({ label: null, condition: null })).toBe('');
  });
});
