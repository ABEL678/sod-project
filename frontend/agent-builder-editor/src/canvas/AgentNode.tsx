/**
 * Кастомный узел React Flow для всех 8 типов графа (волна 7, шаг 7.4;
 * подсветка ошибок валидации — шаг 7.6; группы агентов multi-agent — шаг 7.10).
 * Порт входа — Handle type="target" id="in" слева (кроме start),
 * порт выхода — Handle type="source" id="out" справа (кроме end).
 * В режиме `multi-agent` узел `llm` — группа (контейнер) агента: заголовок
 * «Агент», id, модель, список объявленных handoff-портов из `data.handoffs`;
 * каждый объявленный порт — своя source-ручка `handoff:<target>:<port>`
 * (в граф пишется только `data.handoffs`, id ручек — представление холста).
 * `data.issueLevel`/`data.isMultiAgent` — только представление для холста
 * (в store не пишутся): узел с ошибкой/предупреждением получает класс и метку,
 * не только цвет.
 */

import { Handle, Position } from '@xyflow/react';
import type { Edge, Node, NodeProps } from '@xyflow/react';
import { hasInputPort, hasOutputPort } from '../graph/edges';
import { declaredHandoffs, handoffHandleId } from '../graph/handoffs';
import type { BaseNodeData } from '../graph/types';
import { NODE_TYPE_LABELS, type NodeType } from '../schema/constants';

export type AgentNodeData = BaseNodeData & {
  issueLevel?: 'error' | 'warning';
  /** Только представление: граф в режиме multi-agent (шаг 7.10). */
  isMultiAgent?: boolean;
  /** Только представление: активный узел запуска или шаг воспроизведения (7.11, 7.13). */
  runState?: 'running' | 'replay';
};
export type AgentFlowNode = Node<AgentNodeData, NodeType>;
export type AgentFlowEdge = Edge;

function issueBadge(issueLevel: 'error' | 'warning' | undefined) {
  if (!issueLevel) return null;
  return (
    <span
      className="agent-node__issue"
      role="img"
      aria-label={
        issueLevel === 'error' ? 'Узел с ошибкой валидации' : 'Узел с предупреждением валидации'
      }
    >
      {issueLevel === 'error' ? '!' : '?'}
    </span>
  );
}

function runBadge(runState: 'running' | 'replay' | undefined) {
  if (!runState) return null;
  return (
    <span
      className="agent-node__run-badge"
      role="img"
      aria-label={runState === 'running' ? 'Узел выполняется' : 'Шаг воспроизведения'}
    >
      {runState === 'running' ? '▶' : '↻'}
    </span>
  );
}

export function AgentNode({ id, type, selected, data }: NodeProps) {
  const nodeType = type as NodeType;
  const label = NODE_TYPE_LABELS[nodeType] ?? type;
  const nodeData = data as AgentNodeData | undefined;
  const issueLevel = nodeData?.issueLevel;
  const runState = nodeData?.runState;
  const isAgentGroup = nodeType === 'llm' && nodeData?.isMultiAgent === true;
  const className = [
    'agent-node',
    `agent-node--${nodeType}`,
    isAgentGroup ? 'agent-node--group' : '',
    selected ? 'is-selected' : '',
    issueLevel ? `has-${issueLevel}` : '',
    runState === 'running' ? 'is-run-active' : '',
    runState === 'replay' ? 'is-replay' : '',
  ]
    .filter(Boolean)
    .join(' ');

  if (isAgentGroup) {
    const declarations = declaredHandoffs(nodeData as Record<string, unknown>);
    const model = typeof nodeData?.model === 'string' ? nodeData.model : '';
    return (
      <div
        className={className}
        data-testid={`agent-node-${id}`}
        data-node-id={id}
        data-node-type={nodeType}
        data-group="true"
        data-selected={selected ? 'true' : 'false'}
        data-issue-level={issueLevel ?? undefined}
        data-run-state={runState ?? undefined}
        aria-label={`Группа агента «${id}»`}
      >
        <Handle
          type="target"
          position={Position.Left}
          id="in"
          className="agent-node__handle agent-node__handle--in"
          aria-label={`Вход узла ${id}`}
        />
        <div className="agent-node__group-header">
          <span className="agent-node__type">Агент · {label}</span>
          <span className="agent-node__id">{id}</span>
          {model ? <span className="agent-node__model small">{model}</span> : null}
          {issueBadge(issueLevel)}
          {runBadge(runState)}
        </div>
        <ul
          className="agent-node__ports list-unstyled mb-0"
          aria-label={`Объявленные handoff-порты узла ${id}`}
        >
          {declarations.length === 0 ? (
            <li className="agent-node__port agent-node__port--empty small">
              Handoff-порты не объявлены
            </li>
          ) : (
            declarations.map((declaration) => {
              const handleId = handoffHandleId(declaration);
              return (
                <li
                  key={handleId}
                  className="agent-node__port"
                  data-testid={`handoff-port-${id}-${declaration.target}${declaration.port ? `-${declaration.port}` : ''}`}
                  data-handoff-target={declaration.target}
                  data-handoff-port={declaration.port ?? ''}
                >
                  <span className="agent-node__port-label">
                    → {declaration.target}
                    {declaration.port ? ` · порт ${declaration.port}` : ' · любой порт'}
                    {declaration.label ? ` — ${declaration.label}` : ''}
                  </span>
                  <Handle
                    type="source"
                    position={Position.Right}
                    id={handleId}
                    className="agent-node__handle agent-node__handle--out agent-node__handle--handoff"
                    aria-label={`Handoff-порт к ${declaration.target}${declaration.port ? ` (${declaration.port})` : ''} узла ${id}`}
                  />
                </li>
              );
            })
          )}
        </ul>
        <Handle
          type="source"
          position={Position.Right}
          id="out"
          className="agent-node__handle agent-node__handle--out"
          aria-label={`Выход узла ${id}`}
        />
      </div>
    );
  }

  return (
    <div
      className={className}
      data-testid={`agent-node-${id}`}
      data-node-id={id}
      data-node-type={nodeType}
      data-selected={selected ? 'true' : 'false'}
      data-issue-level={issueLevel ?? undefined}
      data-run-state={runState ?? undefined}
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
      {issueBadge(issueLevel)}
      {runBadge(runState)}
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
