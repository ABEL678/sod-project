#!/usr/bin/env node
/**
 * Пересборка и упаковка пакета @sod/agent-builder-editor в vendored tarball
 * для хоста СОД (frontend/agent-builder): `npm run pack:tarball`.
 *
 * Шаги: `npm run build` (dist: ESM + d.ts + editor.css) → `npm pack
 * --pack-destination ../agent-builder/vendor`. Результат:
 *   frontend/agent-builder/vendor/sod-agent-builder-editor-<version>.tgz
 * Хост зависит от него строкой
 *   "@sod/agent-builder-editor": "file:vendor/sod-agent-builder-editor-0.1.0.tgz"
 * и после обновления tarball выполняет `npm install` (обновляет package-lock).
 *
 * Tarball коммитится в git (в отличие от dist/ и node_modules/ пакета).
 */
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const packageDir = path.resolve(scriptDir, '..');
const hostDir = path.resolve(packageDir, '..', 'agent-builder');
const vendorDir = path.join(hostDir, 'vendor');

// При запуске через `npm run` доступен путь к npm-cli.js (npm_execpath) —
// запускаем его текущим Node без shell (на Windows не нужен npm.cmd).
const npmCli = process.env.npm_execpath;

function run(args, cwd) {
  const useCli = typeof npmCli === 'string' && npmCli.endsWith('.js');
  const command = useCli ? process.execPath : process.platform === 'win32' ? 'npm.cmd' : 'npm';
  const fullArgs = useCli ? [npmCli, ...args] : args;
  const result = spawnSync(command, fullArgs, {
    cwd,
    stdio: 'inherit',
    shell: !useCli && process.platform === 'win32',
  });
  if (result.status !== 0) {
    console.error(`[pack] команда «npm ${args.join(' ')}» завершилась с кодом ${result.status}`);
    process.exit(result.status ?? 1);
  }
}

if (!existsSync(hostDir)) {
  console.error(`[pack] не найден каталог хоста ${hostDir}`);
  process.exit(1);
}
mkdirSync(vendorDir, { recursive: true });

run(['run', 'build'], packageDir);
run(['pack', '--pack-destination', vendorDir], packageDir);

const { name, version } = JSON.parse(readFileSync(path.join(packageDir, 'package.json'), 'utf8'));
const tarball = path.join(vendorDir, `${name.replace(/^@/, '').replace(/\//g, '-')}-${version}.tgz`);
if (!existsSync(tarball)) {
  console.error(`[pack] tarball не найден: ${tarball}`);
  process.exit(1);
}
console.log(`[pack] OK: ${tarball}`);
console.log('[pack] далее в хосте: npm install (обновит package-lock), затем npm run build/test/size/e2e');
