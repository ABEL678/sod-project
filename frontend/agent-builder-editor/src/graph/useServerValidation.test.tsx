// @vitest-environment jsdom
// Волна 9B (шаги 9.5–9.8): регресс-тест StrictMode-повторного запуска эффекта.
// В dev-режиме React дважды запускает эффект на монтировании; граф, только что
// полученный с сервера, не должен уходить в POST /validate/.
import { StrictMode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { DEFAULT_GRAPH_SETTINGS } from './defaults';
import type { EditorGraphJson } from './types';
import { useServerValidation } from './useServerValidation';
import { createTestApi } from '../testing/fetchEditorApi';

const api = createTestApi({
  graphId: 7,
  graphName: 'Граф',
  graphMode: 'workflow',
  graphVersion: 1,
  userRole: 'gip',
  canWrite: true,
  csrfToken: 'csrf',
  api: { graph: '/g', versions: '/v', validate: '/val', import: '/i', runs: '/r' },
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function makeGraph(): EditorGraphJson {
  return {
    schema_version: 1,
    id: '7',
    name: 'Граф',
    mode: 'workflow',
    nodes: [
      { id: 'start_1', type: 'start', data: {}, position: { x: 0, y: 0 } },
      { id: 'end_1', type: 'end', data: {}, position: { x: 200, y: 0 } },
    ],
    edges: [],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function okResponse(): Response {
  return {
    ok: true,
    status: 200,
    json: async () => ({ is_valid: true, issues: [] }),
  } as unknown as Response;
}

describe('useServerValidation: первый рендер и StrictMode', () => {
  it('под StrictMode стартовый граф не проверяется, а его изменение — проверяется', async () => {
    const fetchMock = vi.fn(async () => okResponse());
    vi.stubGlobal('fetch', fetchMock);
    const initial = makeGraph();

    const { rerender } = renderHook(
      ({ graph }: { graph: EditorGraphJson }) => useServerValidation(api, graph, true),
      { initialProps: { graph: initial }, wrapper: StrictMode },
    );

    // Дольше debounce 400 мс: повторный запуск эффекта в StrictMode не должен
    // порождать запрос на стартовом графе.
    await new Promise((resolve) => setTimeout(resolve, 550));
    expect(fetchMock).not.toHaveBeenCalled();

    rerender({ graph: makeGraph() });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1), { timeout: 2000 });
    const init = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init[0]).toBe('/val');
    expect(init[1].method).toBe('POST');
  });
});
