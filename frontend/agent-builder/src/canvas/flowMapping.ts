/**
 * Отображение графа-хранилища на React Flow (вынесено из GraphEditor, шаг 7.9;
 * handoff-ручки multi-agent — шаг 7.10). Чистые функции без React:
 * - `toFlowEdges` — рёбра холста; в режиме `multi-agent` связь агент → агент
 *   выходит из ручки объявленного порта (`handoff:<target>:<port>`);
 * - `omitPosition`, `sameIds` — вспомогательные для оверлея перетаскивания;
 * - `savedText`, `formatIssue` — тексты для сообщений и списка замечаний.
 */

import type { AgentFlowEdge } from './AgentNode';
import { formatEdgeLabel, INPUT_PORT, OUTPUT_PORT } from '../graph/edges';
import { findHandoffDeclaration, handoffHandleId } from '../graph/handoffs';
import type { EditorGraphNode, GraphEdge, GraphMode, Position } from '../graph/types';
import type { ApiIssue, VersionSummary } from '../island/api';
import { formatSavedAt } from './EditorNotices';

export function omitPosition(map: Record<string, Position>, id: string): Record<string, Position> {
  if (!(id in map)) return map;
  const next = { ...map };
  delete next[id];
  return next;
}

export function sameIds(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  if (a.size !== b.size) return false;
  for (const id of a) {
    if (!b.has(id)) return false;
  }
  return true;
}

/** Ребро холста: sourceHandle — `out` либо объявленный handoff-порт агента. */
export function edgeSourceHandle(
  nodes: readonly EditorGraphNode[],
  edge: Pick<GraphEdge, 'source' | 'target'>,
  mode: GraphMode | undefined,
): string {
  if (mode !== 'multi-agent') return OUTPUT_PORT;
  const source = nodes.find((node) => node.id === edge.source);
  const target = nodes.find((node) => node.id === edge.target);
  if (!source || !target || source.type !== 'llm' || target.type !== 'llm') return OUTPUT_PORT;
  const declaration = findHandoffDeclaration(
    source.data as Record<string, unknown>,
    target.id,
  );
  return declaration ? handoffHandleId(declaration) : OUTPUT_PORT;
}

export function toFlowEdges(
  nodes: readonly EditorGraphNode[],
  edges: readonly GraphEdge[],
  selected: ReadonlySet<string>,
  mode?: GraphMode,
): AgentFlowEdge[] {
  return edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    sourceHandle: edgeSourceHandle(nodes, edge, mode),
    targetHandle: INPUT_PORT,
    label: formatEdgeLabel(edge),
    selected: selected.has(edge.id),
  }));
}

export function savedText(prefix: string, version: VersionSummary): string {
  const when = version.created_at ? `, ${formatSavedAt(version.created_at)}` : '';
  const who = version.created_by ? ` (${version.created_by})` : '';
  return `${prefix}: версия ${version.version}${when}${who}`;
}

export function formatIssue(issue: ApiIssue): string {
  return issue.node_id ? `Узел ${issue.node_id}: ${issue.message}` : issue.message;
}
