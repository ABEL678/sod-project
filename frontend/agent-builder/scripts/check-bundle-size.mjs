#!/usr/bin/env node
/**
 * Бюджет размера бандла React-острова (волна 7, шаг 7.16).
 *
 * Читает манифест Vite `static/agent_builder/manifest.json` (результат
 * `npm run build`), собирает уникальные файлы entry/imports/css/assets,
 * считает сырой размер и gzip (zlib, уровень 9 — как у Vite/сжатия статики)
 * и сверяет суммы по типам с лимитами. При превышении, отсутствии манифеста
 * или файла из манифеста — exit 1 с понятным сообщением.
 *
 * Запуск: `npm run size` (после `npm run build`). Без внешних зависимостей.
 */
import { existsSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const projectDir = path.resolve(scriptDir, '..');
const staticDir = path.resolve(projectDir, '..', '..', 'static', 'agent_builder');
const manifestPath = path.join(staticDir, 'manifest.json');

/** Лимиты gzip (байты). Запас к фактическим цифрам — см. README. */
export const BUDGETS = {
  js: { limit: 250 * 1024, label: 'JS gzip', ext: ['.js', '.mjs'] },
  css: { limit: 50 * 1024, label: 'CSS gzip', ext: ['.css'] },
};

function fail(message) {
  console.error(`[bundle-size] FAIL: ${message}`);
  process.exit(1);
}

if (!existsSync(manifestPath)) {
  fail(`не найден манифест Vite ${manifestPath} — сначала выполните «npm run build».`);
}

let manifest;
try {
  manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
} catch (error) {
  fail(`не удалось разобрать манифест ${manifestPath}: ${error instanceof Error ? error.message : error}`);
}

if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
  fail(`манифест ${manifestPath} должен быть объектом вида { "index.html": { ... } }.`);
}

const entries = Object.entries(manifest);
if (entries.length === 0) {
  fail(`манифест ${manifestPath} пуст — сборка не дала ассетов.`);
}

const files = new Set();
const addFile = (rel) => {
  if (typeof rel === 'string' && rel.length > 0) files.add(rel);
};
for (const [, chunk] of entries) {
  if (!chunk || typeof chunk !== 'object') continue;
  addFile(chunk.file);
  for (const key of ['css', 'assets']) {
    const list = chunk[key];
    if (Array.isArray(list)) list.forEach(addFile);
  }
}

if (files.size === 0) {
  fail(`в манифесте ${manifestPath} нет ни одного файла ассетов.`);
}

const rows = [];
const totals = { js: { raw: 0, gzip: 0 }, css: { raw: 0, gzip: 0 }, other: { raw: 0, gzip: 0 } };

for (const rel of [...files].sort()) {
  const abs = path.resolve(staticDir, rel);
  if (!abs.startsWith(staticDir + path.sep)) {
    fail(`путь «${rel}» из манифеста выходит за каталог ${staticDir}.`);
  }
  if (!existsSync(abs) || !statSync(abs).isFile()) {
    fail(`файл «${rel}» из манифеста не найден в ${staticDir} — пересоберите «npm run build».`);
  }
  const raw = readFileSync(abs);
  const gz = gzipSync(raw, { level: 9 }).length;
  const ext = path.extname(rel).toLowerCase();
  let kind = 'other';
  if (BUDGETS.js.ext.includes(ext)) kind = 'js';
  else if (BUDGETS.css.ext.includes(ext)) kind = 'css';
  totals[kind].raw += raw.length;
  totals[kind].gzip += gz;
  rows.push({ rel, kind, raw: raw.length, gz });
}

const kb = (bytes) => `${(bytes / 1024).toFixed(1)} KiB (${bytes} Б)`;

console.log('[bundle-size] Ассеты из static/agent_builder/manifest.json:');
for (const row of rows) {
  console.log(`  ${row.kind.padEnd(5)} ${row.rel} — ${kb(row.raw)} raw, ${kb(row.gz)} gzip`);
}

let exceeded = false;
console.log('[bundle-size] Итоги против бюджета:');
for (const kind of ['js', 'css']) {
  const { limit, label } = BUDGETS[kind];
  const got = totals[kind].gzip;
  const ok = got <= limit;
  if (!ok) exceeded = true;
  console.log(`  ${ok ? 'OK  ' : 'FAIL'} ${label}: ${kb(got)} ≤ ${kb(limit)}`);
}
console.log(`  info other (не в бюджете): ${kb(totals.other.raw)} raw, ${kb(totals.other.gzip)} gzip`);

if (exceeded) {
  fail('превышен бюджет размера бандла (gzip) — уменьшите зависимости/код или согласуйте новый лимит в README и scripts/check-bundle-size.mjs.');
}
console.log('[bundle-size] PASS: бюджет соблюдён.');
