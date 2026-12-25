/**
 * Граница ядра пакета (задачи 5.1–5.2): production-исходники ядра не знают
 * конкретных URL/токенов/CSRF СОД, не вызывают fetch напрямую, не трогают
 * window.location и не импортируют Bootstrap/shadcn/Django-шаблоны.
 *
 * Исключения — только тестовые/тестовые-транспортные файлы (`.test.*`,
 * `src/testing/**`, `flowTestSetup.ts`, `testBackend.ts`, `testSetup.ts`):
 * они не входят в публичный экспорт и в сборку пакета.
 */

import { readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const here = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.resolve(here, '..');
const PACKAGE_DIR = path.resolve(here, '..', '..');

const EXCLUDED = [
  /\.test\.tsx?$/,
  /[\\/]testing[\\/]/,
  /[\\/]flowTestSetup\.ts$/,
  /[\\/]testBackend\.ts$/,
  /[\\/]testSetup\.ts$/,
];

function sourceFiles(dir: string): string[] {
  const result: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) result.push(...sourceFiles(full));
    else if (/\.(ts|tsx)$/.test(name)) result.push(full);
  }
  return result;
}

function stripComments(text: string): string {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:'"`])\/\/.*$/gm, '$1');
}

const coreFiles = sourceFiles(SRC)
  .filter((file) => !EXCLUDED.some((pattern) => pattern.test(file)))
  .map((file) => ({
    file,
    rel: path.relative(SRC, file).replace(/\\/g, '/'),
    text: readFileSync(file, 'utf8'),
  }))
  .map((item) => ({ ...item, code: stripComments(item.text) }));

describe('граница ядра @sod/agent-builder-editor', () => {
  it('в ядре есть production-исходники (проверка не вакуумна)', () => {
    expect(coreFiles.length).toBeGreaterThan(25);
    expect(coreFiles.some((item) => item.rel === 'canvas/GraphEditor.tsx')).toBe(true);
    expect(coreFiles.some((item) => item.rel === 'api/EditorApi.ts')).toBe(true);
  });

  it('нет конкретных URL/токенов/CSRF СОД', () => {
    const forbidden = [
      '/agent-builder/',
      'agent-builder/api',
      'X-CSRFToken',
      'csrfToken',
      'data-csrf',
      'agent-builder-root',
      'agent-builder-initial-graph',
    ];
    const hits: string[] = [];
    for (const item of coreFiles) {
      for (const token of forbidden) {
        if (item.code.includes(token)) hits.push(`${item.rel}: ${token}`);
      }
    }
    expect(hits, hits.join('\n')).toEqual([]);
  });

  it('ядро не вызывает fetch и не навигирует через window.location', () => {
    const hits: string[] = [];
    for (const item of coreFiles) {
      const code = item.code;
      if (/\bfetch\s*\(/.test(code)) hits.push(`${item.rel}: fetch(`);
      if (/window\.location/.test(code)) hits.push(`${item.rel}: window.location`);
      if (/location\.(assign|reload|href\s*=)/.test(code)) hits.push(`${item.rel}: location`);
    }
    expect(hits, hits.join('\n')).toEqual([]);
  });

  it('localStorage упоминается только в хранилище черновиков (DraftStore)', () => {
    const hits = coreFiles
      .filter((item) => /\blocalStorage\b|\bsessionStorage\b/.test(item.code))
      .map((item) => item.rel);
    expect(hits).toEqual(['graph/draft.ts']);
  });

  it('ядро не импортирует Bootstrap/shadcn/Django-шаблоны', () => {
    const hits: string[] = [];
    for (const item of coreFiles) {
      const imports = item.code.match(/^\s*import\s[^;]*?from\s+['"][^'"]+['"]/gm) ?? [];
      for (const statement of imports) {
        if (/bootstrap|shadcn|tailwind|\.html?['"]|django|ui\/|@radix-ui/i.test(statement)) {
          hits.push(`${item.rel}: ${statement.trim()}`);
        }
      }
    }
    expect(hits, hits.join('\n')).toEqual([]);
  });

  it('package.json: React/@xyflow/react — только peerDependencies, без Bootstrap/сети', () => {
    const pkg = JSON.parse(readFileSync(path.join(PACKAGE_DIR, 'package.json'), 'utf8')) as {
      name: string;
      version: string;
      type: string;
      dependencies?: Record<string, string>;
      peerDependencies?: Record<string, string>;
      exports?: Record<string, unknown>;
    };
    expect(pkg.name).toBe('@sod/agent-builder-editor');
    expect(pkg.version).toBe('0.1.0');
    expect(pkg.type).toBe('module');
    expect(pkg.dependencies ?? {}).toEqual({});
    expect(Object.keys(pkg.peerDependencies ?? {}).sort()).toEqual([
      '@xyflow/react',
      'react',
      'react-dom',
    ]);
    expect(Object.keys(pkg.exports ?? {})).toEqual(expect.arrayContaining(['.', './style.css']));
  });

  it('EditorApi покрывает загрузку/сохранение/валидацию/импорт/запуски/HITL/trace', () => {
    const api = coreFiles.find((item) => item.rel === 'api/EditorApi.ts');
    expect(api).toBeDefined();
    const text = api?.text ?? '';
    for (const method of [
      'validateGraph',
      'saveGraphVersion',
      'getGraphDetail',
      'getGraphVersion',
      'importGraph',
      'createRun',
      'listRuns',
      'getRunEvents',
      'cancelRun',
      'resumeRun',
      'getRunTrace',
      'editorUrlForGraph',
      'navigate',
    ]) {
      expect(text, method).toContain(`${method}(`);
    }
  });
});
