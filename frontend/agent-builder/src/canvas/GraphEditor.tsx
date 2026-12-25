/**
 * Холст редактора графа (волна 7, шаги 7.3–7.5): React Flow поверх
 * reducer-хранилища useGraphStore.
 *
 * Поток данных:
 * - store.graph → flowNodes/flowEdges (позиции, выделение, подписи);
 * - onNodesChange: position — локальный оверлей во время перетаскивания,
 *   фиксация в store в onNodeDragStop (updateNodePosition, dirty/history);
 *   remove — dispatch removeNode (уносит инцидентные рёбра);
 * - onEdgesChange: remove — dispatch removeEdge; select идёт в onSelectionChange;
 * - onConnect/onReconnect — чистые правила graph/edges.ts; отказ показывается
 *   пользователю в role="alert" (петля, дубль, несовместимые порты);
 * - onSelectionChange — локальное выделение (в граф не пишется), выбранное
 *   ребро открывает мини-форму метки/условия (EdgeEditor).
 */

import { useCallback, useMemo, useRef, useState } from 'react';
import type { DragEvent } from 'react';
import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from '@xyflow/react';
import type { Connection, EdgeChange, NodeChange, NodeTypes, OnNodeDrag } from '@xyflow/react';
import { AgentNode } from './AgentNode';
import type { AgentFlowEdge, AgentFlowNode } from './AgentNode';
import { EdgeEditor } from './EdgeEditor';
import { NodePalette } from './NodePalette';
import {
  createEdgeFromConnection,
  formatEdgeLabel,
  reconnectEdgeLogic,
  updateEdgeFields,
} from '../graph/edges';
import { createNode, NODE_DRAG_MIME, NODE_DROP_OFFSET } from '../graph/nodes';
import { createEmptyGraph } from '../graph/defaults';
import { useGraphStore } from '../graph/useGraphStore';
import type { GraphEdge, GraphJson, Position } from '../graph/types';
import type { IslandConfig } from '../island/config';
import { GRAPH_MODE_LABELS, isNodeType } from '../schema/constants';
import type { NodeType } from '../schema/constants';

const NODE_TYPES_MAP: NodeTypes = {
  start: AgentNode,
  llm: AgentNode,
  tool: AgentNode,
  router: AgentNode,
  memory: AgentNode,
  guardrail: AgentNode,
  'human-in-the-loop': AgentNode,
  end: AgentNode,
};

export interface GraphEditorProps {
  config: IslandConfig;
  initialGraph: GraphJson | null;
  canWrite: boolean;
}

function omitPosition(map: Record<string, Position>, id: string): Record<string, Position> {
  if (!(id in map)) return map;
  const next = { ...map };
  delete next[id];
  return next;
}

function sameIds(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  if (a.size !== b.size) return false;
  for (const id of a) {
    if (!b.has(id)) return false;
  }
  return true;
}

function toFlowEdges(edges: readonly GraphEdge[], selected: ReadonlySet<string>): AgentFlowEdge[] {
  return edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    sourceHandle: 'out',
    targetHandle: 'in',
    label: formatEdgeLabel(edge),
    selected: selected.has(edge.id),
  }));
}

function GraphEditorInner({ config, initialGraph, canWrite }: GraphEditorProps) {
  const store = useGraphStore(initialGraph ?? createEmptyGraph(config.graphName));
  const { state, dispatch } = store;
  const graph = state.graph;
  const flow = useReactFlow<AgentFlowNode, AgentFlowEdge>();
  const wrapperRef = useRef<HTMLDivElement>(null);

  const [selectedNodeIds, setSelectedNodeIds] = useState<ReadonlySet<string>>(() => new Set());
  const [selectedEdgeIds, setSelectedEdgeIds] = useState<ReadonlySet<string>>(() => new Set());
  const [dragPositions, setDragPositions] = useState<Record<string, Position>>({});
  const [notice, setNotice] = useState<string | null>(null);

  const flowNodes = useMemo<AgentFlowNode[]>(
    () =>
      graph.nodes.map((node) => ({
        id: node.id,
        type: node.type,
        position: dragPositions[node.id] ?? node.position,
        data: node.data as AgentFlowNode['data'],
        selected: selectedNodeIds.has(node.id),
        draggable: canWrite,
        connectable: canWrite,
      })),
    [graph.nodes, dragPositions, selectedNodeIds, canWrite],
  );

  const flowEdges = useMemo<AgentFlowEdge[]>(
    () => toFlowEdges(graph.edges, selectedEdgeIds),
    [graph.edges, selectedEdgeIds],
  );

  const handleNodesChange = useCallback(
    (changes: NodeChange<AgentFlowNode>[]) => {
      if (!canWrite) return;
      for (const change of changes) {
        if (change.type === 'position' && change.position) {
          const position = { x: change.position.x, y: change.position.y };
          if (change.dragging) {
            setDragPositions((prev) => ({ ...prev, [change.id]: position }));
          } else {
            setDragPositions((prev) => omitPosition(prev, change.id));
          }
        } else if (change.type === 'remove') {
          dispatch({ type: 'removeNode', id: change.id });
        } else if (change.type === 'select') {
          // Выделение — UI-состояние (в граф не пишется), но контролируемые
          // узлы React Flow обязаны получить selected в props, поэтому ведём его сами.
          setSelectedNodeIds((prev) => {
            const next = new Set(prev);
            if (change.selected) next.add(change.id);
            else next.delete(change.id);
            return next;
          });
        }
      }
    },
    [canWrite, dispatch],
  );

  const handleEdgesChange = useCallback(
    (changes: EdgeChange<AgentFlowEdge>[]) => {
      if (!canWrite) return;
      for (const change of changes) {
        if (change.type === 'remove') {
          dispatch({ type: 'removeEdge', id: change.id });
        } else if (change.type === 'select') {
          setSelectedEdgeIds((prev) => {
            const next = new Set(prev);
            if (change.selected) next.add(change.id);
            else next.delete(change.id);
            return next;
          });
        }
      }
    },
    [canWrite, dispatch],
  );

  const handleNodeDragStop = useCallback<OnNodeDrag<AgentFlowNode>>(
    (_event, node) => {
      setDragPositions((prev) => omitPosition(prev, node.id));
      dispatch({
        type: 'updateNodePosition',
        id: node.id,
        position: { x: node.position.x, y: node.position.y },
      });
    },
    [dispatch],
  );

  const handleSelectionChange = useCallback(
    ({ nodes, edges }: { nodes: AgentFlowNode[]; edges: AgentFlowEdge[] }) => {
      const nextNodes = new Set(nodes.map((node) => node.id));
      const nextEdges = new Set(edges.map((edge) => edge.id));
      setSelectedNodeIds((prev) => (sameIds(prev, nextNodes) ? prev : nextNodes));
      setSelectedEdgeIds((prev) => (sameIds(prev, nextEdges) ? prev : nextEdges));
    },
    [],
  );

  const addNodeAt = useCallback(
    (type: NodeType, position: Position) => {
      if (!canWrite) return;
      const node = createNode(type, position, graph.nodes);
      dispatch({ type: 'addNode', node });
      setNotice(null);
      setSelectedNodeIds(new Set([node.id]));
      setSelectedEdgeIds(new Set());
    },
    [canWrite, dispatch, graph.nodes],
  );

  const addNodeAtCenter = useCallback(
    (type: NodeType) => {
      const rect = wrapperRef.current?.getBoundingClientRect();
      const center =
        rect && rect.width > 0 && rect.height > 0
          ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
          : { x: 0, y: 0 };
      addNodeAt(type, flow.screenToFlowPosition(center));
    },
    [addNodeAt, flow],
  );

  const handleDragOver = useCallback(
    (event: DragEvent<HTMLDivElement>) => {
      if (!canWrite) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'copy';
    },
    [canWrite],
  );

  const handleDrop = useCallback(
    (event: DragEvent<HTMLDivElement>) => {
      if (!canWrite) return;
      event.preventDefault();
      const raw = event.dataTransfer.getData(NODE_DRAG_MIME);
      if (!isNodeType(raw)) return;
      const point = flow.screenToFlowPosition({ x: event.clientX, y: event.clientY });
      addNodeAt(raw, {
        x: point.x - NODE_DROP_OFFSET.x,
        y: point.y - NODE_DROP_OFFSET.y,
      });
    },
    [addNodeAt, canWrite, flow],
  );

  const handleConnect = useCallback(
    (connection: Connection) => {
      if (!canWrite) return;
      const result = createEdgeFromConnection(graph.nodes, graph.edges, connection);
      if (!result.ok) {
        setNotice(result.message);
        return;
      }
      setNotice(null);
      dispatch({ type: 'addEdge', edge: result.edge });
    },
    [canWrite, dispatch, graph.edges, graph.nodes],
  );

  const handleReconnect = useCallback(
    (oldEdge: AgentFlowEdge, connection: Connection) => {
      if (!canWrite) return;
      const result = reconnectEdgeLogic(graph.nodes, graph.edges, oldEdge.id, connection);
      if (!result.ok) {
        setNotice(result.message);
        return;
      }
      setNotice(null);
      dispatch({
        type: 'updateEdge',
        id: oldEdge.id,
        patch: { source: result.edge.source, target: result.edge.target },
      });
    },
    [canWrite, dispatch, graph.edges, graph.nodes],
  );

  const handleDeleteSelected = useCallback(() => {
    if (!canWrite) return;
    for (const id of selectedNodeIds) dispatch({ type: 'removeNode', id });
    for (const id of selectedEdgeIds) dispatch({ type: 'removeEdge', id });
    setSelectedNodeIds(new Set());
    setSelectedEdgeIds(new Set());
    setDragPositions({});
  }, [canWrite, dispatch, selectedEdgeIds, selectedNodeIds]);

  const selectedEdge = graph.edges.find((edge) => selectedEdgeIds.has(edge.id)) ?? null;

  const handleEdgeUpdate = useCallback(
    (patch: { label?: string | null; condition?: string | null }) => {
      if (!selectedEdge) return { ok: false, error: 'Связь не выбрана.' };
      const result = updateEdgeFields(graph.nodes, graph.edges, selectedEdge.id, patch);
      if (!result.ok) return { ok: false, error: result.message };
      if (result.edge.label !== selectedEdge.label || result.edge.condition !== selectedEdge.condition) {
        dispatch({
          type: 'updateEdge',
          id: selectedEdge.id,
          patch: { label: result.edge.label, condition: result.edge.condition },
        });
      }
      return { ok: true };
    },
    [dispatch, graph.edges, graph.nodes, selectedEdge],
  );

  const handleEdgeDelete = useCallback(() => {
    if (!selectedEdge) return;
    dispatch({ type: 'removeEdge', id: selectedEdge.id });
    setSelectedEdgeIds(new Set());
  }, [dispatch, selectedEdge]);

  const versionLabel = config.graphVersion === null ? 'версий ещё нет' : `версия ${config.graphVersion}`;
  const selectedCount = selectedNodeIds.size + selectedEdgeIds.size;

  return (
    <section
      className="agent-builder card"
      aria-labelledby="agent-builder-title"
      data-testid="agent-builder"
    >
      <div className="card-body agent-builder__body">
        <header className="agent-builder__header">
          <div>
            <h2 id="agent-builder-title" className="h5 mb-1">
              Редактор графа «{config.graphName}»
            </h2>
            <p className="agent-builder__meta small mb-0">
              № {config.graphId} · {GRAPH_MODE_LABELS[config.graphMode]} · {versionLabel} ·{' '}
              {config.userRole} · {canWrite ? 'редактирование' : 'только просмотр'}
            </p>
          </div>
          <div className="agent-builder__toolbar" role="toolbar" aria-label="Действия с холстом">
            <span className="agent-builder__status small" role="status" data-testid="dirty-status">
              {state.dirty ? 'Есть несохранённые изменения' : 'Изменений нет'}
            </span>
            {canWrite ? (
              <button
                type="button"
                className="btn btn-sm btn-outline-danger"
                onClick={handleDeleteSelected}
                disabled={selectedCount === 0}
              >
                Удалить выделенное
              </button>
            ) : null}
          </div>
        </header>

        {notice ? (
          <div
            className="agent-builder__notice alert alert-warning py-2 px-3 mb-0"
            role="alert"
            data-testid="connection-notice"
          >
            <span>{notice}</span>
            <button
              type="button"
              className="btn btn-sm btn-link"
              onClick={() => setNotice(null)}
            >
              Скрыть
            </button>
          </div>
        ) : null}

        <div className="agent-builder__workspace">
          {canWrite ? <NodePalette onAdd={addNodeAtCenter} /> : null}
          <div
            className="agent-builder__canvas"
            ref={wrapperRef}
            data-testid="agent-canvas"
            onDragOver={handleDragOver}
            onDrop={handleDrop}
          >
            <ReactFlow<AgentFlowNode, AgentFlowEdge>
              nodes={flowNodes}
              edges={flowEdges}
              nodeTypes={NODE_TYPES_MAP}
              onNodesChange={handleNodesChange}
              onEdgesChange={handleEdgesChange}
              onNodeDragStop={handleNodeDragStop}
              onSelectionChange={handleSelectionChange}
              onConnect={handleConnect}
              onReconnect={handleReconnect}
              nodesDraggable={canWrite}
              nodesConnectable={canWrite}
              edgesReconnectable={canWrite}
              selectNodesOnDrag={false}
              deleteKeyCode={canWrite ? ['Delete', 'Backspace'] : null}
              fitView
              fitViewOptions={{ padding: 0.2 }}
              minZoom={0.2}
              maxZoom={2}
            >
              <Background variant={BackgroundVariant.Dots} gap={16} size={1} />
              <MiniMap pannable zoomable />
              <Controls />
            </ReactFlow>
          </div>
          {canWrite && selectedEdge ? (
            <EdgeEditor
              key={selectedEdge.id}
              edge={selectedEdge}
              onUpdate={handleEdgeUpdate}
              onDelete={handleEdgeDelete}
            />
          ) : null}
        </div>
      </div>
    </section>
  );
}

export function GraphEditor(props: GraphEditorProps) {
  return (
    <ReactFlowProvider>
      <GraphEditorInner {...props} />
    </ReactFlowProvider>
  );
}
