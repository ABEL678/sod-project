/**
 * Проекция состояния редактора на представление холста React Flow (вынесено
 * из GraphEditor правкой F-1 аудита этапа 2 — лимит 800 строк). Чистые
 * функции без React; маппинг 1:1 прежнему содержимому useMemo GraphEditor,
 * поведение не меняется:
 * - `buildFlowNodes` — узлы холста: позиция с оверлеем перетаскивания,
 *   уровень замечаний валидации, признак multi-agent, подсветка запуска;
 * - `buildFlowEdges` — рёбра холста (toFlowEdges) с подсветкой рёбер replay;
 * - `issueLevelForNode` — итоговый уровень замечаний узла (error важнее warning).
 */

import type { AgentFlowEdge, AgentFlowNode } from './AgentNode';
import { toFlowEdges } from './flowMapping';
import type { ApiIssue } from '../api/types';
import type { RunHighlight } from '../execution/types';
import type {
  EditorGraphJson,
  EditorGraphNode,
  GraphEdge,
  GraphMode,
  Position,
} from '../graph/types';
import { issueNodeId } from '../graph/localValidation';

export interface FlowNodesParams {
  nodes: readonly EditorGraphNode[];
  mode: GraphMode | undefined;
  dragPositions: Record<string, Position>;
  selectedNodeIds: ReadonlySet<string>;
  canWrite: boolean;
  nodeIssueLevel: (nodeId: string) => 'error' | 'warning' | undefined;
  runHighlight: RunHighlight | null;
}

export function buildFlowNodes({
  nodes,
  mode,
  dragPositions,
  selectedNodeIds,
  canWrite,
  nodeIssueLevel,
  runHighlight,
}: FlowNodesParams): AgentFlowNode[] {
  return nodes.map((node) => ({
    id: node.id,
    type: node.type,
    position: dragPositions[node.id] ?? node.position,
    data: {
      ...(node.data as Record<string, unknown>),
      issueLevel: nodeIssueLevel(node.id),
      isMultiAgent: mode === 'multi-agent',
      runState:
        runHighlight && runHighlight.nodeId === node.id
          ? runHighlight.tone === 'replay'
            ? 'replay'
            : 'running'
          : undefined,
    } as AgentFlowNode['data'],
    selected: selectedNodeIds.has(node.id),
    draggable: canWrite,
    connectable: canWrite,
  }));
}

export function buildFlowEdges(
  nodes: readonly EditorGraphNode[],
  edges: readonly GraphEdge[],
  selectedEdgeIds: ReadonlySet<string>,
  mode: GraphMode | undefined,
  runHighlight: RunHighlight | null,
): AgentFlowEdge[] {
  const base = toFlowEdges(nodes, edges, selectedEdgeIds, mode);
  const edgeIds = runHighlight?.edgeIds;
  if (!edgeIds || edgeIds.length === 0) return base;
  const highlighted = new Set(edgeIds);
  return base.map((edge) =>
    highlighted.has(edge.id) ? { ...edge, className: 'is-replay-edge', animated: true } : edge,
  );
}

export function issueLevelForNode(
  allIssues: readonly ApiIssue[],
  graph: EditorGraphJson,
  nodeId: string,
): 'error' | 'warning' | undefined {
  let level: 'error' | 'warning' | undefined;
  for (const item of allIssues) {
    if (issueNodeId(item, graph) !== nodeId) continue;
    if (item.severity === 'error') return 'error';
    if (item.severity === 'warning') level = 'warning';
  }
  return level;
}
