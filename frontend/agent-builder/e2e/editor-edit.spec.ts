/**
 * E2E (Playwright, шаг 7.16): базовое редактирование графа на Vite-стенде.
 *
 * Сценарий: перетаскивание узла «Router» из палитры в свободную область
 * холста → узел `router_1` появляется и граф помечается изменённым →
 * протягивание связи от выхода `llm_1` ко входу `router_1` → в графе
 * появляется ребро `edge_3` (llm_1 → router_1), что подтверждается
 * debounce-запросом POST /validate/ с новым graph_json.
 * API замокан через page.route; сеть, LLM и dev-база `sod` не используются.
 */

import { expect, test } from '@playwright/test';

const API = '/agent-builder/api';

test('редактор: узел из палитры и связь llm_1 → router_1', async ({ page }) => {
  const validateBodies: Array<{ graph_json?: { nodes?: Array<{ id: string }>; edges?: Array<{ id: string; source: string; target: string }> } }> = [];
  const unexpected: string[] = [];

  await page.route('**/agent-builder/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname === `${API}/validate/` && request.method() === 'POST') {
      validateBodies.push(request.postDataJSON());
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ is_valid: true, issues: [] }),
      });
    }
    unexpected.push(`${request.method()} ${url.pathname}`);
    return route.fulfill({
      status: 404,
      contentType: 'application/json',
      body: JSON.stringify({ code: 'not_found', message: `E2E mock: неизвестный запрос ${request.method()} ${url.pathname}`, issues: [] }),
    });
  });

  // Vite dev поднимает остров под base=/static/agent_builder/ (см. vite.config.ts).
  await page.goto('/static/agent_builder/e2e/harness.html');
  await expect(page.getByTestId('agent-node-start_1')).toBeVisible();
  await expect(page.getByTestId('agent-node-llm_1')).toBeVisible();
  await expect(page.getByTestId('dirty-status')).toContainText('Изменений нет');

  // 1. Перетаскиваем «Router» из палитры в свободную нижнюю часть холста.
  const canvas = page.getByTestId('agent-canvas');
  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  await page.getByTestId('palette-router').dragTo(canvas, {
    targetPosition: { x: Math.round(box.width * 0.45), y: Math.round(box.height * 0.72) },
  });
  const routerNode = page.getByTestId('agent-node-router_1');
  await expect(routerNode).toBeVisible();
  await expect(page.getByTestId('dirty-status')).toContainText('Есть несохранённые изменения');
  // Узел — ровно один, остальные узлы стенда на месте.
  await expect(page.locator('[data-testid^="agent-node-"]')).toHaveCount(4);
  await expect(page.locator('.react-flow__edge')).toHaveCount(2);

  // 2. Протягиваем связь от выхода llm_1 ко входу router_1.
  const source = page.getByTestId('agent-node-llm_1').locator('.react-flow__handle.source');
  const target = routerNode.locator('.react-flow__handle.target');
  const sourceBox = await source.boundingBox();
  const targetBox = await target.boundingBox();
  expect(sourceBox).not.toBeNull();
  expect(targetBox).not.toBeNull();
  if (!sourceBox || !targetBox) return;
  await page.mouse.move(sourceBox.x + sourceBox.width / 2, sourceBox.y + sourceBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(targetBox.x + targetBox.width / 2, targetBox.y + targetBox.height / 2, { steps: 12 });
  await page.mouse.up();

  // 3. Ребро появилось на холсте и в графе (debounce POST /validate/ несёт edge_3).
  await expect(page.locator('.react-flow__edge')).toHaveCount(3);
  await expect.poll(() => validateBodies.length, { timeout: 10_000 }).toBeGreaterThan(0);
  const last = validateBodies[validateBodies.length - 1]?.graph_json;
  expect(last?.nodes?.map((node) => node.id)).toEqual(expect.arrayContaining(['start_1', 'llm_1', 'end_1', 'router_1']));
  expect(last?.edges).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ id: 'edge_1', source: 'start_1', target: 'llm_1' }),
      expect.objectContaining({ id: 'edge_2', source: 'llm_1', target: 'end_1' }),
      expect.objectContaining({ id: 'edge_3', source: 'llm_1', target: 'router_1' }),
    ]),
  );
  // Отказ соединения не показывался, неожиданных запросов нет (сохранение не нажималось).
  await expect(page.getByTestId('connection-notice')).toHaveCount(0);
  expect(unexpected).toEqual([]);
});
