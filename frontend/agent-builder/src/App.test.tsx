// @vitest-environment jsdom
import { afterEach, beforeAll, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { App } from './App';
import { installFlowMocks } from './canvas/flowTestSetup';

beforeAll(() => installFlowMocks());
afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
});

const GRAPH = {
  schema_version: 1,
  id: '7',
  name: 'Поддержка',
  mode: 'workflow',
  nodes: [{ id: 'start', type: 'start', data: {}, position: { x: 40, y: 60 } }],
  edges: [],
  settings: { max_steps: 20, max_tokens: 100000, timeout_ms: 60000, retries: 1, max_handoffs: 5, max_cost: null, stop_rule: null },
};

function mountIsland(canWrite: boolean): void {
  document.body.innerHTML = [
    `<div id="agent-builder-root"`,
    ' data-graph-id="7" data-graph-name="Поддержка" data-graph-mode="workflow" data-graph-version="1"',
    ' data-graph-url="/g" data-versions-url="/v" data-validate-url="/val" data-export-url="/e"',
    ' data-import-url="/i" data-runs-url="/r" data-csrf-token="csrf" data-user-id="3"',
    ` data-user-role="gip" data-can-write="${canWrite}" data-initial-graph-el="agent-builder-initial-graph"></div>`,
    `<script id="agent-builder-initial-graph" type="application/json">${JSON.stringify(GRAPH)}</script>`,
  ].join('');
}

describe('App: контракт data-* и монтирование острова', () => {
  it('читает data-* и graph_json, показывает холст с палитрой и узлом start', () => {
    mountIsland(true);
    render(<App />);
    expect(screen.getByRole('heading', { name: /Редактор графа «Поддержка»/ })).toBeTruthy();
    expect(screen.getByRole('complementary', { name: 'Палитра узлов' })).toBeTruthy();
    expect(screen.getByTestId('agent-node-start')).toBeTruthy();
    expect(screen.getByTestId('agent-canvas').querySelector('.react-flow')).not.toBeNull();
  });

  it('viewer получает холст без палитры', () => {
    mountIsland(false);
    render(<App />);
    expect(screen.queryByRole('complementary', { name: 'Палитра узлов' })).toBeNull();
    expect(screen.getByTestId('agent-node-start')).toBeTruthy();
  });

  it('без контейнера #agent-builder-root показывает alert с понятной ошибкой', () => {
    render(<App />);
    expect(screen.getByRole('alert').textContent).toContain('#agent-builder-root');
  });
});
