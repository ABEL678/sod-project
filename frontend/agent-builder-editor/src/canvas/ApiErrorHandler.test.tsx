// @vitest-environment jsdom
// Задача 5.2: ошибки API из ядра доходят до обработчика, переданного хостом
// (`onApiError`), с операцией, статусом, кодом и замечаниями; сообщение при
// этом по-прежнему показывается пользователю, а исключение в обработчике не
// ломает редактор.
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphEditor } from './GraphEditor';
import { installFlowMocks } from './flowTestSetup';
import { DEFAULT_GRAPH_SETTINGS } from '../graph/defaults';
import type { GraphJson } from '../graph/types';
import type { EditorConfig } from '../editor/types';
import type { ApiErrorReport } from '../api/types';
import { createTestApi } from '../testing/fetchEditorApi';
import type { TestConfig } from '../testing/fetchEditorApi';

beforeAll(() => installFlowMocks());
beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const testConfig: TestConfig = {
  graphId: 7,
  graphName: 'Поддержка',
  graphMode: 'workflow',
  graphVersion: 1,
  csrfToken: 'csrf-token-secret',
  userId: 3,
  userRole: 'gip',
  canWrite: true,
  api: { graph: '/g', versions: '/v', validate: '/val', export: '/e', import: '/i', runs: '/r' },
};
const config: EditorConfig = testConfig;
const api = createTestApi(testConfig);

function makeGraph(): GraphJson {
  return {
    schema_version: 1,
    id: '7',
    name: 'Поддержка',
    mode: 'workflow',
    nodes: [
      { id: 'start', type: 'start', data: {}, position: { x: 0, y: 0 } },
      { id: 'llm_1', type: 'llm', data: { model: 'm', prompt: 'p' }, position: { x: 300, y: 0 } },
      { id: 'end', type: 'end', data: {}, position: { x: 600, y: 0 } },
    ],
    edges: [],
    settings: { ...DEFAULT_GRAPH_SETTINGS },
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function editPrompt(value: string): Promise<void> {
  fireEvent.click(screen.getByTestId('agent-node-llm_1'));
  const form = screen.getByRole('form', { name: 'Свойства узла llm_1' });
  fireEvent.change(within(form).getByLabelText('Промпт'), { target: { value } });
}

describe('onApiError: ошибки API доходят до обработчика хоста', () => {
  it('ошибка сохранения (500 с конвертом) → отчёт save/status/code/issues и текст в UI', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string, init?: RequestInit) => {
        if (input === '/val') return jsonResponse({ is_valid: true, issues: [] });
        if (input === '/v' && init?.method === 'POST') {
          return jsonResponse(
            {
              code: 'server_error',
              message: 'Сервер не смог сохранить граф.',
              issues: [{ severity: 'error', code: 'storage', message: 'Хранилище недоступно.' }],
            },
            500,
          );
        }
        return jsonResponse({}, 404);
      }),
    );
    const reports: ApiErrorReport[] = [];
    render(
      <GraphEditor
        api={api}
        config={config}
        initialGraph={makeGraph()}
        canWrite
        onApiError={(report) => reports.push(report)}
      />,
    );
    await editPrompt('Новый промпт');
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    await waitFor(() => expect(reports).toHaveLength(1));
    expect(reports[0]).toMatchObject({
      operation: 'save',
      status: 500,
      code: 'server_error',
      message: 'Сервер не смог сохранить граф.',
    });
    expect(reports[0].issues).toHaveLength(1);
    expect(reports[0].error).toBeInstanceOf(Error);
    // Сообщение по-прежнему показано пользователю, dirty не сброшен.
    expect(await screen.findByTestId('save-error')).toBeTruthy();
    expect(screen.getByTestId('dirty-status').textContent).toContain('несохранённые');
  });

  it('ошибка серверной валидации → отчёт validate; исключение в обработчике не ломает редактор', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string) => {
        if (input === '/val') {
          return jsonResponse(
            { code: 'validation_failed', message: 'Сервис валидации недоступен.', issues: [] },
            503,
          );
        }
        return jsonResponse({}, 404);
      }),
    );
    const reports: ApiErrorReport[] = [];
    render(
      <GraphEditor
        api={api}
        config={config}
        initialGraph={makeGraph()}
        canWrite
        onApiError={(report) => {
          reports.push(report);
          throw new Error('обработчик хоста упал');
        }}
      />,
    );
    await editPrompt('Другой промпт');
    await waitFor(() => expect(reports.length).toBeGreaterThan(0), { timeout: 3000 });
    expect(reports[0].operation).toBe('validate');
    expect(reports[0].status).toBe(503);
    expect(reports[0].code).toBe('validation_failed');
    // редактор жив: узел и кнопка сохранения на месте
    expect(screen.getByTestId('agent-node-llm_1')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeTruthy();
  });
});
