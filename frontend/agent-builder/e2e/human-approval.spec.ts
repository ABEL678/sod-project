/**
 * E2E (Playwright, шаг 7.11): шаблон «Подтверждение человеком» до `succeeded`.
 *
 * Реальный React-остров (Vite dev server + стенд e2e/harness.html с тем же
 * контрактом data-*, что у Django-шаблона), API замокан через page.route:
 * POST /import/ (новый граф #2) → переход в его редактор → «Запустить» →
 * опрос событий с after_seq → paused_human (подсветка approve_reply, форма
 * HITL) → «Одобрить» → POST resume → succeeded (подсветка снята).
 * Сеть, LLM и dev-база `sod` не используются.
 */

import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const approvalGraph = JSON.parse(
  // Шаблоны переехали в пакет @sod/agent-builder-editor (волна 2.4A, 5.1).
  readFileSync(
    path.join(here, '..', '..', 'agent-builder-editor', 'src', 'templates', 'data', 'human-approval.json'),
    'utf8',
  ),
) as Record<string, unknown>;

const RUN_ID = 101;
const API = '/agent-builder/api';

type EventItem = { seq: number; type: string; payload: Record<string, unknown> };

const PRE_EVENTS: EventItem[] = [
  { seq: 1, type: 'run.started', payload: { mode: 'workflow', graph_id: '2' } },
  { seq: 2, type: 'node.started', payload: { node_id: 'start_1', node_type: 'start' } },
  { seq: 3, type: 'node.finished', payload: { node_id: 'start_1', node_type: 'start', status: 'ok', duration_ms: 2 } },
  { seq: 4, type: 'node.started', payload: { node_id: 'draft_reply', node_type: 'llm' } },
  {
    seq: 5,
    type: 'token.usage',
    payload: {
      node_id: 'draft_reply',
      model: 'gpt-4o-mini',
      prompt_tokens: 12,
      completion_tokens: 18,
      total_tokens: 30,
      duration_ms: 120,
    },
  },
  { seq: 6, type: 'node.finished', payload: { node_id: 'draft_reply', node_type: 'llm', status: 'ok', duration_ms: 125 } },
  { seq: 7, type: 'node.started', payload: { node_id: 'approve_reply', node_type: 'human-in-the-loop' } },
  {
    seq: 8,
    type: 'human.requested',
    payload: {
      node_id: 'approve_reply',
      message: 'Проверьте черновик ответа клиенту.',
      options: ['approve', 'reject'],
      data: { draft: 'Здравствуйте! Ваша заявка принята.' },
    },
  },
];

const POST_EVENTS: EventItem[] = [
  { seq: 9, type: 'human.decision', payload: { node_id: 'approve_reply', decision: 'approve', comment: '' } },
  { seq: 10, type: 'node.finished', payload: { node_id: 'approve_reply', node_type: 'human-in-the-loop', status: 'ok', duration_ms: 1000 } },
  { seq: 11, type: 'node.started', payload: { node_id: 'send_reply', node_type: 'tool' } },
  {
    seq: 12,
    type: 'tool.called',
    payload: {
      node_id: 'send_reply',
      tool_name: 'http_request',
      arguments: { url: 'https://example.com/api/support/reply', method: 'POST' },
      attempt: 1,
    },
  },
  {
    seq: 13,
    type: 'tool.result',
    payload: {
      node_id: 'send_reply',
      tool_name: 'http_request',
      ok: true,
      status: 'ok',
      duration_ms: 30,
      output: { http_status: 200 },
    },
  },
  { seq: 14, type: 'node.finished', payload: { node_id: 'send_reply', node_type: 'tool', status: 'ok', duration_ms: 40 } },
  { seq: 15, type: 'node.started', payload: { node_id: 'end_1', node_type: 'end' } },
  { seq: 16, type: 'node.finished', payload: { node_id: 'end_1', node_type: 'end', status: 'ok', duration_ms: 1 } },
  {
    seq: 17,
    type: 'run.finished',
    payload: { status: 'succeeded', duration_ms: 1500, tokens_in: 12, tokens_out: 18, total_tokens: 30, error_code: '', steps: 4 },
  },
];

/** Подставляет в HTML стенда другой граф/идентификатор (сохраняя preamble Vite). */
function harnessFor(servedHtml: string, graphId: number, graph: Record<string, unknown>): string {
  const json = JSON.stringify({ ...graph, id: String(graphId) }).replace(/</g, '\\u003c');
  return servedHtml
    .replace('data-graph-id="1"', `data-graph-id="${graphId}"`)
    .replace('data-graph-url="/agent-builder/api/graphs/1/"', `data-graph-url="/agent-builder/api/graphs/${graphId}/"`)
    .replace('data-graph-name="E2E-граф"', 'data-graph-name="Подтверждение человеком"')
    .replace(
      /<script id="agent-builder-initial-graph" type="application\/json">[\s\S]*?<\/script>/,
      `<script id="agent-builder-initial-graph" type="application/json">${json}</script>`,
    );
}

test('шаблон «Подтверждение человеком»: запуск → paused_human → одобрение → succeeded', async ({ page }) => {
  let phase: 'idle' | 'working' | 'paused' | 'done' | 'cancelled' = 'idle';
  const events: EventItem[] = [];
  const postPaths: string[] = [];
  const unknownRequests: string[] = [];
  let imported = 0;
  let createBody: unknown = null;
  let resumeBody: unknown = null;
  // HTML стенда, отданный Vite dev (с preamble @vitejs/plugin-react) — из него
  // собирается документ редактора графа #2 после применения шаблона.
  const servedHtml = await (await page.request.get('/static/agent_builder/e2e/harness.html')).text();

  await page.route('**/agent-builder/graphs/2/edit/', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html; charset=utf-8',
      body: harnessFor(servedHtml, 2, approvalGraph),
    });
  });

  await page.route('**/agent-builder/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const pathname = url.pathname;
    const method = request.method();
    if (method === 'POST') postPaths.push(pathname);
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (pathname === `${API}/import/` && method === 'POST') {
      imported += 1;
      return json(
        {
          graph: { id: 2, name: 'Подтверждение человеком', mode: 'workflow', current_version: 1 },
          version: { version: 1, graph_id: 2, created_at: '2026-01-01T10:00:00+00:00', created_by: 'gip', graph_json: approvalGraph },
          created: true,
        },
        201,
      );
    }
    if (pathname === `${API}/validate/`) return json({ is_valid: true, issues: [] });
    if (pathname === `${API}/runs/` && method === 'POST') {
      createBody = request.postDataJSON();
      phase = 'working';
      events.length = 0;
      return json({ run: { id: RUN_ID, status: 'queued', graph_id: 2, graph_version: 1, input: {} } }, 201);
    }
    if (pathname === `${API}/runs/${RUN_ID}/events/` && method === 'GET') {
      const after = Number(url.searchParams.get('after_seq') ?? '0');
      if (phase === 'working') {
        phase = 'paused';
        events.push(...PRE_EVENTS);
      }
      const fresh = events.filter((item) => item.seq > after);
      const status = phase === 'done' ? 'succeeded' : phase === 'paused' ? 'paused_human' : 'running';
      return json({
        run_id: RUN_ID,
        status,
        is_terminal: phase === 'done',
        events: fresh,
        next_after_seq: fresh.length > 0 ? fresh[fresh.length - 1].seq : after,
        has_more: false,
      });
    }
    if (pathname === `${API}/runs/${RUN_ID}/resume/` && method === 'POST') {
      resumeBody = request.postDataJSON();
      events.push(...POST_EVENTS);
      phase = 'done';
      return json({ run: { id: RUN_ID, status: 'running' } });
    }
    if (pathname === `${API}/runs/${RUN_ID}/cancel/` && method === 'POST') {
      phase = 'cancelled';
      return json({ run: { id: RUN_ID, status: 'cancelled' } });
    }
    unknownRequests.push(`${method} ${pathname}`);
    return json({ code: 'not_found', message: `E2E mock: неизвестный запрос ${method} ${pathname}`, issues: [] }, 404);
  });

  // Vite dev поднимает остров под base=/static/agent_builder/ (см. vite.config.ts).
  await page.goto('/static/agent_builder/e2e/harness.html');
  await expect(page.getByTestId('agent-node-start_1')).toBeVisible();

  // 1. Применяем шаблон «Подтверждение человеком» → новый граф #2 → его редактор.
  await page.getByTestId('template-library-toggle').click();
  await page.getByTestId('template-apply-human-approval').click();
  await expect(page.getByTestId('agent-node-approve_reply')).toBeVisible();
  await expect(page.getByTestId('agent-node-send_reply')).toBeVisible();
  expect(imported).toBe(1);

  // 2. Вводим input и запускаем.
  await page.getByTestId('run-input').fill('{"query": "Где мой заказ?"}');
  await page.getByTestId('run-start').click();

  // 3. Опрос после seq=0 доводит до paused_human; активный узел подсвечен, трасса заполнена.
  await expect(page.getByTestId('run-status')).toHaveAttribute('data-status', 'paused_human');
  const hitl = page.getByTestId('hitl-form');
  await expect(hitl).toBeVisible();
  await expect(hitl.getByTestId('hitl-message')).toContainText('Проверьте черновик ответа клиенту');
  await expect(page.getByTestId('agent-node-approve_reply')).toHaveAttribute('data-run-state', 'running');
  await expect(page.getByTestId('agent-node-draft_reply')).not.toHaveAttribute('data-run-state', 'running');
  await expect(page.getByTestId('trace-event-8')).toHaveAttribute('data-type', 'human.requested');
  await expect(page.getByTestId('run-tokens')).toContainText('всего 30');
  expect(createBody).toEqual({ graph: 2, version: 1, input: { query: 'Где мой заказ?' } });

  // 4. Одобряем (решение approve по умолчанию) → POST resume → опрос до succeeded.
  await hitl.getByTestId('hitl-comment').fill('Согласовано');
  await hitl.getByTestId('hitl-submit').click();
  await expect(page.getByTestId('run-status')).toHaveAttribute('data-status', 'succeeded');
  await expect(page.getByTestId('run-status')).toHaveAttribute('data-terminal', 'true');
  await expect(page.getByTestId('hitl-form')).toHaveCount(0);
  await expect(page.locator('[data-run-state]')).toHaveCount(0);
  await expect(page.getByTestId('trace-event-17')).toHaveAttribute('data-type', 'run.finished');
  expect(resumeBody).toEqual({ decision: 'approve', comment: 'Согласовано' });

  // 5. Никаких неожиданных запросов; POST только import → runs → resume.
  expect(unknownRequests).toEqual([]);
  expect(postPaths).toEqual([
    `${API}/import/`,
    `${API}/runs/`,
    `${API}/runs/${RUN_ID}/resume/`,
  ]);
});
