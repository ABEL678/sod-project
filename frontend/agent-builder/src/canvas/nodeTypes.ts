/** Карта типов узлов React Flow (вынесена из GraphEditor, шаг 7.11: лимит 800 строк). */

import type { NodeTypes } from '@xyflow/react';
import { AgentNode } from './AgentNode';

export const NODE_TYPES_MAP: NodeTypes = {
  start: AgentNode,
  llm: AgentNode,
  tool: AgentNode,
  router: AgentNode,
  memory: AgentNode,
  guardrail: AgentNode,
  'human-in-the-loop': AgentNode,
  end: AgentNode,
};
