import { describe, expect, it } from 'vitest';
import { parseIslandConfig, readInitialGraph } from './config';
import type { IslandDataset } from './config';

function dataset(overrides: IslandDataset = {}): IslandDataset {
  return {
    graphId: '12',
    graphName: 'Граф поддержки',
    graphMode: 'agent',
    graphVersion: '3',
    graphUrl: '/agent-builder/api/graphs/12/',
    versionsUrl: '/agent-builder/api/graphs/12/versions/',
    validateUrl: '/agent-builder/api/validate/',
    exportUrl: '/agent-builder/api/graphs/12/export/',
    importUrl: '/agent-builder/api/import/',
    runsUrl: '/agent-builder/api/runs/',
    csrfToken: 'csrf-token-value',
    userId: '5',
    userRole: 'admin',
    canWrite: 'true',
    initialGraphEl: 'agent-builder-initial-graph',
    ...overrides,
  };
}

function fakeDocument(text: string | null) {
  return {
    getElementById: (id: string) =>
      text === null || id !== 'initial' ? null : { textContent: text },
  } as unknown as Document;
}

describe('island/config — parseIslandConfig', () => {
  it('разбирает полный data-* контракт', () => {
    const config = parseIslandConfig(dataset());
    expect(config).toEqual({
      graphId: 12,
      graphName: 'Граф поддержки',
      graphMode: 'agent',
      graphVersion: 3,
      csrfToken: 'csrf-token-value',
      userId: 5,
      userRole: 'admin',
      canWrite: true,
      api: {
        graph: '/agent-builder/api/graphs/12/',
        versions: '/agent-builder/api/graphs/12/versions/',
        validate: '/agent-builder/api/validate/',
        export: '/agent-builder/api/graphs/12/export/',
        import: '/agent-builder/api/import/',
        runs: '/agent-builder/api/runs/',
      },
      initialGraphElementId: 'agent-builder-initial-graph',
    });
  });

  it('пустая версия означает «версий ещё нет» (null)', () => {
    expect(parseIslandConfig(dataset({ graphVersion: '' })).graphVersion).toBeNull();
  });

  it('принимает все три режима графа', () => {
    expect(parseIslandConfig(dataset({ graphMode: 'workflow' })).graphMode).toBe('workflow');
    expect(parseIslandConfig(dataset({ graphMode: 'agent' })).graphMode).toBe('agent');
    expect(parseIslandConfig(dataset({ graphMode: 'multi-agent' })).graphMode).toBe('multi-agent');
  });

  it('canWrite=false разбирается в false', () => {
    expect(parseIslandConfig(dataset({ canWrite: 'false' })).canWrite).toBe(false);
  });

  it('отсутствующий обязательный атрибут — понятная ошибка с именем data-*', () => {
    const broken = dataset();
    delete broken.csrfToken;
    expect(() => parseIslandConfig(broken)).toThrow(/data-csrf-token/);
  });

  it('нечисловой/нулевой graphId отклоняется', () => {
    expect(() => parseIslandConfig(dataset({ graphId: 'abc' }))).toThrow(/data-graph-id/);
    expect(() => parseIslandConfig(dataset({ graphId: '0' }))).toThrow(/data-graph-id/);
    expect(() => parseIslandConfig(dataset({ graphId: '1.5' }))).toThrow(/data-graph-id/);
  });

  it('неизвестный режим графа отклоняется', () => {
    expect(() => parseIslandConfig(dataset({ graphMode: 'chat' }))).toThrow(/data-graph-mode/);
  });

  it('некорректная версия и canWrite отклоняются', () => {
    expect(() => parseIslandConfig(dataset({ graphVersion: '-1' }))).toThrow(/data-graph-version/);
    expect(() => parseIslandConfig(dataset({ graphVersion: 'x' }))).toThrow(/data-graph-version/);
    expect(() => parseIslandConfig(dataset({ canWrite: 'yes' }))).toThrow(/data-can-write/);
  });

  it('пустой CSRF-токен и нечисловой userId отклоняются', () => {
    expect(() => parseIslandConfig(dataset({ csrfToken: '  ' }))).toThrow(/data-csrf-token/);
    expect(() => parseIslandConfig(dataset({ userId: 'nobody' }))).toThrow(/data-user-id/);
  });
});

describe('island/config — readInitialGraph', () => {
  const graph = {
    schema_version: 1,
    id: null,
    name: 'Из json_script',
    mode: 'workflow',
    nodes: [{ id: 's', type: 'start', data: {} }],
    edges: [],
    settings: {},
  };

  it('читает канонический graph_json из json_script', () => {
    const parsed = readInitialGraph('initial', fakeDocument(JSON.stringify(graph)));
    expect(parsed).toEqual(graph);
  });

  it('пустой объект, null или отсутствие элемента дают пустой граф (null)', () => {
    expect(readInitialGraph('initial', fakeDocument('{}'))).toBeNull();
    expect(readInitialGraph('initial', fakeDocument('null'))).toBeNull();
  });

  it('отсутствующий элемент с графом — ошибка', () => {
    expect(() => readInitialGraph('initial', fakeDocument(null))).toThrow(/initial/);
  });

  it('битый JSON или не документ графа — ошибка', () => {
    expect(() => readInitialGraph('initial', fakeDocument('{oops'))).toThrow(/некорректный JSON/);
    expect(() => readInitialGraph('initial', fakeDocument('[1,2]'))).toThrow(/не документ графа/);
    expect(() =>
      readInitialGraph('initial', fakeDocument(JSON.stringify({ name: 'без узлов' }))),
    ).toThrow(/не документ графа/);
  });
});
