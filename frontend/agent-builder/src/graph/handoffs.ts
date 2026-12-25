/**
 * Handoff-порты multi-agent (волна 7, шаг 7.10).
 *
 * Источник истины — `data.handoffs` llm-узла (режим `multi-agent`):
 * `list[str | {target|to, port, label, condition}]` (см. `graph_schema.py`,
 * `domain/validation/fields.py`, рантайм `_declared_handoff_ok`).
 *
 * Чистые функции без React:
 * - разбор/нормализация объявлений (`declaredHandoffs`, `parseHandoffDeclaration`);
 * - id порта-ручки React Flow (`handoffHandleId`/`parseHandoffHandleId`):
 *   `handoff:<encodeURIComponent(target)>:<encodeURIComponent(port)>` — только
 *   представление на холсте, в граф не пишется;
 * - текст инспектора: строки `получатель | порт | подпись | условие`
 *   (`formatHandoffsText`/`parseHandoffsText`).
 */

import type { HandoffPort } from './types';

export interface HandoffDeclaration {
  target: string;
  port: string | null;
  label: string | null;
}

const HANDOFF_HANDLE_PREFIX = 'handoff:';

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function nonEmpty(value: unknown): value is string {
  return typeof value === 'string' && value.trim() !== '';
}

/** Одно объявление порта → нормализованная запись или null (битый элемент). */
export function parseHandoffDeclaration(item: unknown): HandoffDeclaration | null {
  if (typeof item === 'string') {
    const target = item.trim();
    return target === '' ? null : { target, port: null, label: null };
  }
  if (!isRecord(item)) return null;
  const target = nonEmpty(item.target) ? item.target.trim() : nonEmpty(item.to) ? item.to.trim() : '';
  if (target === '') return null;
  return {
    target,
    port: nonEmpty(item.port) ? item.port.trim() : null,
    label: nonEmpty(item.label) ? item.label.trim() : null,
  };
}

/** Объявленные порты узла (битые элементы пропускаются, дубли target+port убираются). */
export function declaredHandoffs(data: Record<string, unknown> | undefined | null): HandoffDeclaration[] {
  const raw = data ? data.handoffs : undefined;
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const result: HandoffDeclaration[] = [];
  for (const item of raw) {
    const declaration = parseHandoffDeclaration(item);
    if (!declaration) continue;
    const key = `${declaration.target}\u0000${declaration.port ?? ''}`;
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(declaration);
  }
  return result;
}

/** Есть ли у узла объявленный handoff к target (любой порт). */
export function findHandoffDeclaration(
  data: Record<string, unknown> | undefined | null,
  target: string,
): HandoffDeclaration | null {
  return declaredHandoffs(data).find((declaration) => declaration.target === target) ?? null;
}

/** id source-ручки React Flow для объявленного порта. */
export function handoffHandleId(declaration: { target: string; port: string | null }): string {
  return `${HANDOFF_HANDLE_PREFIX}${encodeURIComponent(declaration.target)}:${encodeURIComponent(declaration.port ?? '')}`;
}

/** Обратный разбор id ручки; не handoff-ручка → null. */
export function parseHandoffHandleId(
  handleId: string | null | undefined,
): { target: string; port: string | null } | null {
  if (!handleId || !handleId.startsWith(HANDOFF_HANDLE_PREFIX)) return null;
  const rest = handleId.slice(HANDOFF_HANDLE_PREFIX.length);
  const separator = rest.indexOf(':');
  if (separator < 0) return null;
  try {
    const target = decodeURIComponent(rest.slice(0, separator));
    const portRaw = decodeURIComponent(rest.slice(separator + 1));
    if (target === '') return null;
    return { target, port: portRaw === '' ? null : portRaw };
  } catch {
    return null;
  }
}

/** data.handoffs → текст инспектора: `получатель | порт | подпись | условие`. */
export function formatHandoffsText(value: unknown): string {
  if (!Array.isArray(value)) return '';
  const lines: string[] = [];
  for (const item of value) {
    if (typeof item === 'string') {
      if (item.trim() !== '') lines.push(item.trim());
      continue;
    }
    if (!isRecord(item)) continue;
    const target = nonEmpty(item.target) ? item.target.trim() : nonEmpty(item.to) ? item.to.trim() : '';
    if (target === '') continue;
    const cells = [
      target,
      nonEmpty(item.port) ? item.port.trim() : '',
      nonEmpty(item.label) ? item.label.trim() : '',
      nonEmpty(item.condition) ? item.condition.trim() : '',
    ];
    while (cells.length > 1 && cells[cells.length - 1] === '') cells.pop();
    lines.push(cells.join(' | '));
  }
  return lines.join('\n');
}

/** Текст инспектора → data.handoffs (объекты `{target, port?, label?, condition?}`). */
export function parseHandoffsText(text: string): HandoffPort[] {
  const result: HandoffPort[] = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (line === '') continue;
    const parts = line.split('|').map((part) => part.trim());
    const target = parts[0] ?? '';
    if (target === '') continue;
    const port = parts[1] ?? '';
    const label = parts[2] ?? '';
    const condition = parts.slice(3).join(' | ').trim();
    const item: { target: string; port?: string; label?: string; condition?: string } = { target };
    if (port !== '') item.port = port;
    if (label !== '') item.label = label;
    if (condition !== '') item.condition = condition;
    result.push(item);
  }
  return result;
}
