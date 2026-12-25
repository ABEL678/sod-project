// @vitest-environment jsdom
import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphEditor } from './GraphEditor';
import { installFlowMocks } from './flowTestSetup';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
import { NODE_DRAG_MIME } from '../graph/nodes';
import type { EditorGraphJson, GraphEdge, GraphJson } from '../graph/types';
import { createTestApi } from '../testing/fetchEditorApi';
import type { TestConfig as IslandConfig } from '../testing/fetchEditorApi';
import { NODE_TYPES, NODE_TYPE_LABELS } from '../schema/constants';

beforeAll(() => installFlowMocks());
afterEach(() => cleanup());

const config: IslandConfig = {
  graphId: 7,
  graphName: 'Поддержка',
  graphMode: 'workflow',
  graphVersion: 1,
  csrfToken: 'csrf-token',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: {
    graph: '/g', versions: '/v', validate: '/val', export: '/e', import: '/i', runs: '/r',
  },
  initialGraphElementId: 'agent-builder-initial-graph',
};
const api = createTestApi(config);

function makeGraph(nodes: EditorGraphJson['nodes'], edges: GraphEdge[] = []): GraphJson {
  return {
    schema_version: 1,
    id: '7',
    name: 'Поддержка',
    mode: 'workflow',
    nodes,
    edges,
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

const baseNodes: EditorGraphJson['nodes'] = [
  { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
  { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'p' }, position: { x: 300, y: 0 } },
  { id: 'end', type: 'end', data: {}, position: { x: 600, y: 0 } },
];

function renderEditor(graph: GraphJson = makeGraph(baseNodes), canWrite = true) {
  return render(<GraphEditor api={api} config={{ ...config, canWrite }} initialGraph={graph} canWrite={canWrite} />);
}

describe('GraphEditor: холст и кастомные узлы', () => {
  it('рендерит холст с фоном, мини-картой и контролами', () => {
    const { container } = renderEditor();
    expect(container.querySelector('.react-flow')).not.toBeNull();
    expect(container.querySelector('.react-flow__background')).not.toBeNull();
    expect(container.querySelector('.react-flow__minimap')).not.toBeNull();
    expect(container.querySelector('.react-flow__controls')).not.toBeNull();
  });

  it('рендерит кастомные узлы всех 8 типов: заголовок типа, id и data-node-type', () => {
    const allNodes = NODE_TYPES.map((type, index) => ({
      id: `${type}-node`,
      type,
      data: {},
      position: { x: index * 200, y: 0 },
    })) as EditorGraphJson['nodes'];
    renderEditor(makeGraph(allNodes));
    for (const type of NODE_TYPES) {
      const node = screen.getByTestId(`agent-node-${type}-node`);
      expect(node.getAttribute('data-node-type')).toBe(type);
      expect(within(node).getByText(NODE_TYPE_LABELS[type])).toBeTruthy();
      expect(within(node).getByText(`${type}-node`)).toBeTruthy();
    }
  });

  it('порты: у start только выход, у end только вход, у остальных — вход и выход', () => {
    const allNodes = NODE_TYPES.map((type, index) => ({
      id: `${type}-node`, type, data: {}, position: { x: index * 200, y: 0 },
    })) as EditorGraphJson['nodes'];
    renderEditor(makeGraph(allNodes));
    for (const type of NODE_TYPES) {
      const node = screen.getByTestId(`agent-node-${type}-node`);
      const input = node.querySelector('.react-flow__handle[data-handleid="in"]');
      const output = node.querySelector('.react-flow__handle[data-handleid="out"]');
      expect(input !== null).toBe(type !== 'start');
      expect(output !== null).toBe(type !== 'end');
      if (input) expect(input.getAttribute('data-handlepos')).toBe('left');
      if (output) expect(output.getAttribute('data-handlepos')).toBe('right');
    }
  });

  it('состояние без несохранённых изменений и заголовок графа', () => {
    renderEditor();
    expect(screen.getByRole('heading', { name: /Редактор графа «Поддержка»/ })).toBeTruthy();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
  });
});

describe('GraphEditor: палитра узлов', () => {
  it('показывает кнопки всех 8 типов', () => {
    renderEditor();
    const palette = screen.getByRole('complementary', { name: 'Палитра узлов' });
    for (const type of NODE_TYPES) {
      expect(within(palette).getByTestId(`palette-${type}`)).toBeTruthy();
    }
    expect(within(palette).getAllByRole('button')).toHaveLength(NODE_TYPES.length);
  });

  it('клик по «LLM» добавляет llm-узел с уникальным id, выделяет его и ставит dirty', async () => {
    const user = userEvent.setup();
    renderEditor();
    await user.click(screen.getByTestId('palette-llm'));
    const created = screen.getByTestId('agent-node-llm_2');
    expect(created.getAttribute('data-node-type')).toBe('llm');
    expect(created.getAttribute('data-selected')).toBe('true');
    expect(screen.getByTestId('agent-node-llm_1')).toBeTruthy();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });

  it('клик по «Router» добавляет router и выделяет только его', async () => {
    const user = userEvent.setup();
    renderEditor();
    await user.click(screen.getByTestId('palette-router'));
    const created = screen.getByTestId('agent-node-router_1');
    expect(created.getAttribute('data-node-type')).toBe('router');
    expect(created.getAttribute('data-selected')).toBe('true');
  });

  it('повторные клики дают уникальные id (tool_1, tool_2)', async () => {
    const user = userEvent.setup();
    renderEditor(makeGraph([]));
    await user.click(screen.getByTestId('palette-tool'));
    await user.click(screen.getByTestId('palette-tool'));
    expect(screen.getByTestId('agent-node-tool_1')).toBeTruthy();
    expect(screen.getByTestId('agent-node-tool_2')).toBeTruthy();
  });

  it('drag-and-drop из палитры на холст добавляет узел нужного типа', () => {
    renderEditor();
    const dataTransfer = {
      data: {} as Record<string, string>,
      effectAllowed: 'none',
      dropEffect: 'none',
      setData(type: string, value: string) { this.data[type] = value; },
      getData(type: string) { return this.data[type] ?? ''; },
      types: [] as string[],
    };
    const button = screen.getByTestId('palette-memory');
    fireEvent.dragStart(button, { dataTransfer });
    expect(dataTransfer.data[NODE_DRAG_MIME]).toBe('memory');
    const canvas = screen.getByTestId('agent-canvas');
    fireEvent.dragOver(canvas, { dataTransfer });
    fireEvent.drop(canvas, { dataTransfer, clientX: 120, clientY: 80 });
    const created = screen.getByTestId('agent-node-memory_1');
    expect(created.getAttribute('data-node-type')).toBe('memory');
    expect(created.getAttribute('data-selected')).toBe('true');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });

  it('drop с неизвестным типом игнорируется', () => {
    renderEditor(makeGraph([]));
    const dataTransfer = {
      data: { [NODE_DRAG_MIME]: 'unknown' } as Record<string, string>,
      setData() {},
      getData(type: string) { return this.data[type] ?? ''; },
    };
    fireEvent.drop(screen.getByTestId('agent-canvas'), { dataTransfer, clientX: 10, clientY: 10 });
    expect(screen.queryByTestId(/^agent-node-/)).toBeNull();
  });
});

describe('GraphEditor: выделение и удаление', () => {
  it('клик по узлу выделяет его, кнопка «Удалить выделенное» удаляет узел', async () => {
    const user = userEvent.setup();
    renderEditor();
    const llm = screen.getByTestId('agent-node-llm_1');
    fireEvent.click(llm);
    expect(llm.getAttribute('data-selected')).toBe('true');
    const deleteButton = screen.getByRole('button', { name: 'Удалить выделенное' });
    expect(deleteButton.hasAttribute('disabled')).toBe(false);
    await user.click(deleteButton);
    expect(screen.queryByTestId('agent-node-llm_1')).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });

  it('без выделения кнопка удаления недоступна', () => {
    renderEditor();
    const deleteButton = screen.getByRole('button', { name: 'Удалить выделенное' });
    expect(deleteButton.hasAttribute('disabled')).toBe(true);
  });
});

describe('GraphEditor: режим только просмотра', () => {
  it('viewer не видит палитру и кнопки удаления; узлы отображаются', () => {
    renderEditor(makeGraph(baseNodes), false);
    expect(screen.queryByRole('complementary', { name: 'Палитра узлов' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Удалить выделенное' })).toBeNull();
    expect(screen.getByTestId('agent-node-llm_1')).toBeTruthy();
    expect(screen.getByText(/только просмотр/)).toBeTruthy();
  });
});

describe('GraphEditor: выбранное ребро — метка, условие, удаление', () => {
  const edgeGraph = () =>
    makeGraph(baseNodes, [
      { id: 'edge_1', source: 'start', target: 'llm_1', label: 'Да', condition: 'x > 1' },
    ]);

  it('ребро отображается с подписью; клик открывает форму метки и условия', async () => {
    const user = userEvent.setup();
    const { container } = renderEditor(edgeGraph());
    const edges = container.querySelectorAll('.react-flow__edge');
    expect(edges).toHaveLength(1);
    expect(screen.getByText('Да · x > 1')).toBeTruthy();

    fireEvent.click(edges[0]);
    const form = screen.getByRole('form', { name: 'Свойства связи edge_1' });
    expect((within(form).getByLabelText('Метка') as HTMLInputElement).value).toBe('Да');
    expect((within(form).getByLabelText('Условие') as HTMLInputElement).value).toBe('x > 1');

    const labelInput = within(form).getByLabelText('Метка');
    await user.clear(labelInput);
    await user.type(labelInput, 'Основной');
    expect(screen.getByText('Основной · x > 1')).toBeTruthy();

    const conditionInput = within(form).getByLabelText('Условие');
    await user.clear(conditionInput);
    await user.type(conditionInput, 'score > 0.8');
    expect(screen.getByText('Основной · score > 0.8')).toBeTruthy();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });

  it('редактирование метки до дубля отклоняется: причина показана, подпись второго ребра прежняя', async () => {
    const graph = makeGraph(baseNodes, [
      { id: 'edge_1', source: 'start', target: 'llm_1', label: 'Да', condition: null },
      { id: 'edge_2', source: 'start', target: 'llm_1', label: 'Нет', condition: null },
    ]);
    const { container } = renderEditor(graph);
    const edges = container.querySelectorAll('.react-flow__edge');
    expect(edges).toHaveLength(2);
    fireEvent.click(edges[1]);
    const form = screen.getByRole('form', { name: 'Свойства связи edge_2' });
    const labelInput = within(form).getByLabelText('Метка');
    fireEvent.change(labelInput, { target: { value: 'Да' } });
    const alerts = within(form).getAllByRole('alert');
    expect(alerts.some((node) => node.textContent?.includes('уже есть'))).toBe(true);
    // Подпись второго ребра осталась «Нет» — дубль в граф не записан.
    expect(screen.getByText('Нет')).toBeTruthy();
  });

  it('кнопка «Удалить связь» удаляет выбранное ребро и закрывает форму', async () => {
    const user = userEvent.setup();
    const { container } = renderEditor(edgeGraph());
    fireEvent.click(container.querySelectorAll('.react-flow__edge')[0]);
    await user.click(screen.getByRole('button', { name: 'Удалить связь' }));
    expect(container.querySelectorAll('.react-flow__edge')).toHaveLength(0);
    expect(screen.queryByRole('form', { name: 'Свойства связи edge_1' })).toBeNull();
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
  });
});

describe('GraphEditor: протягивание связи от выхода к входу (onConnect)', () => {
  function startDrag(container: HTMLElement, sourceId: string, targetId: string) {
    const out = container.querySelector(
      `[data-nodeid="${sourceId}"][data-handleid="out"]`,
    ) as Element;
    const input = container.querySelector(
      `[data-nodeid="${targetId}"][data-handleid="in"]`,
    ) as Element;
    expect(out).not.toBeNull();
    expect(input).not.toBeNull();
    const outRect = out.getBoundingClientRect();
    const inRect = input.getBoundingClientRect();
    const from = { x: outRect.left + outRect.width / 2, y: outRect.top + outRect.height / 2 };
    const to = { x: inRect.left + inRect.width / 2, y: inRect.top + inRect.height / 2 };
    fireEvent.mouseDown(out, { clientX: from.x, clientY: from.y, button: 0, buttons: 1 });
    fireEvent.mouseMove(document, {
      clientX: (from.x + to.x) / 2,
      clientY: (from.y + to.y) / 2,
      buttons: 1,
    });
    fireEvent.mouseMove(input, { clientX: to.x, clientY: to.y, buttons: 1 });
    fireEvent.mouseUp(input, { clientX: to.x, clientY: to.y, button: 0 });
  }

  it('start → llm_1 создаёт ребро с меткой/условием null и ставит dirty', () => {
    const { container } = renderEditor(makeGraph(baseNodes));
    expect(container.querySelectorAll('.react-flow__edge')).toHaveLength(0);
    startDrag(container, 'start', 'llm_1');
    expect(container.querySelectorAll('.react-flow__edge')).toHaveLength(1);
    expect(screen.getByTestId('dirty-status').textContent).toBe('Есть несохранённые изменения');
    expect(screen.queryByTestId('connection-notice')).toBeNull();
  });

  it('петля llm_1 → llm_1 отклоняется: ребро не появляется, показана причина', () => {
    const { container } = renderEditor(makeGraph(baseNodes));
    startDrag(container, 'llm_1', 'llm_1');
    expect(container.querySelectorAll('.react-flow__edge')).toHaveLength(0);
    const notice = screen.getByTestId('connection-notice');
    expect(notice.getAttribute('role')).toBe('alert');
    expect(notice.textContent).toContain('петля');
    expect(screen.getByTestId('dirty-status').textContent).toBe('Изменений нет');
  });
});
