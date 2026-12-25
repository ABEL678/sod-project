/**
 * Кастомный узел React Flow для всех 8 типов графа (волна 7, шаг 7.4).
 * Порт входа — Handle type="target" id="in" слева (кроме start),
 * порт выхода — Handle type="source" id="out" справа (кроме end).
 */

import { Handle, Position } from '@xyflow/react';
import type { Edge, Node, NodeProps } from '@xyflow/react';
import { hasInputPort, hasOutputPort } from '../graph/edges';
import type { BaseNodeData } from '../graph/types';
import { NODE_TYPE_LABELS, type NodeType } from '../schema/constants';

export type AgentFlowNode = Node<BaseNodeData, NodeType>;
export type AgentFlowEdge = Edge;

export function AgentNode({ id, type, selected }: NodeProps) {
  const nodeType = type as NodeType;
  const label = NODE_TYPE_LABELS[nodeType] ?? type;
  const className = ['agent-node', `agent-node--${nodeType}`, selected ? 'is-selected' : '']
    .filter(Boolean)
    .join(' ');

  return (
    <div
      className={className}
      data-testid={`agent-node-${id}`}
      data-node-id={id}
      data-node-type={nodeType}
      data-selected={selected ? 'true' : 'false'}
      aria-label={`Узел «${label}» (${id})`}
    >
      {hasInputPort(nodeType) ? (
        <Handle
          type="target"
          position={Position.Left}
          id="in"
          className="agent-node__handle agent-node__handle--in"
          aria-label={`Вход узла ${id}`}
        />
      ) : null}
      <span className="agent-node__type">{label}</span>
      <span className="agent-node__id">{id}</span>
      {hasOutputPort(nodeType) ? (
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          className="agent-node__handle agent-node__handle--out"
          aria-label={`Выход узла ${id}`}
        />
      ) : null}
    </div>
  );
}
