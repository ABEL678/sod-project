/**
 * Playwright-конфигурация острова конструктора (волна 7, шаг 7.11).
 *
 * Сценарий e2e/human-approval.spec.ts идёт против реального React-острова
 * (Vite dev server, стенд e2e/harness.html с контрактом data-* Django-шаблона),
 * а API замокан через page.route — без сети, LLM и dev-базы `sod`.
 * Отчёт и результаты — в playwright-report/ и test-results/ (в .gitignore).
 */

import { defineConfig } from '@playwright/test';

const PORT = 5179;
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: './e2e',
  testMatch: '**/*.spec.ts',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  retries: 0,
  workers: 1,
  reporter: [['list']],
  outputDir: './test-results',
  use: {
    baseURL: BASE_URL,
    headless: true,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
  },
  webServer: {
    command: `npm run dev -- --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: `${BASE_URL}/static/agent_builder/e2e/harness.html`,
    reuseExistingServer: !process.env.CI,
    timeout: 90_000,
  },
});
