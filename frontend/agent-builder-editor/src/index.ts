/**
 * `@sod/agent-builder-editor` — переиспользуемое ядро визуального редактора
 * графов ИИ-агентов (React Flow): типы графа, reducer/undo/redo, defaults,
 * узлы/рёбра/валидация связей, локальная и серверная валидация, холст,
 * палитра, инспектор, шаблоны, multi-agent группы, панель выполнения/HITL/replay.
 *
 * Ядро не импортирует Bootstrap/Django-шаблоны/shadcn, не содержит конкретных
 * URL, токенов и CSRF и не обращается к сети напрямую — только через
 * `EditorApi`, который передаёт хост. Стили — `@sod/agent-builder-editor/style.css`
 * (CSS-переменные `--ab-*` и data-атрибут `data-ab-theme`).
 */

// Стили (собираются в dist/editor.css): базовые стили React Flow + тема ядра.
// Хост подключает их отдельно: `import '@sod/agent-builder-editor/style.css'`.
import '@xyflow/react/dist/style.css';
import './styles/editor.css';

// Публичный компонент и его props/конфиг.
export { AgentBuilderEditor } from './editor/AgentBuilderEditor';
export type { AgentBuilderEditorProps } from './editor/AgentBuilderEditor';
export { GraphEditor } from './canvas/GraphEditor';
export type { GraphEditorProps } from './canvas/GraphEditor';
export type { EditorConfig } from './editor/types';

// Контракт API и ошибки.
export type { EditorApi, CreateRunPayload } from './api/EditorApi';
export { EditorApiError, describeError, reportApiError, toApiErrorReport } from './api/types';
export type {
  ApiErrorHandler,
  ApiErrorReport,
  ApiIssue,
  EditorApiOperation,
  GraphDetailResponse,
  ImportPayload,
  ImportResponse,
  SaveVersionResponse,
  ValidationResponse,
  VersionDetail,
  VersionSummary,
} from './api/types';

// Типы графа и схема.
export type {
  BaseNodeData,
  EditorGraphJson,
  EditorGraphNode,
  GraphEdge,
  GraphJson,
  GraphNode,
  GraphSettings,
  GraphMode,
  NodeType,
  Position,
} from './graph/types';
export {
  GRAPH_MODES,
  GRAPH_MODE_LABELS,
  NODE_TYPES,
  NODE_TYPE_LABELS,
  SUPPORTED_SCHEMA_VERSION,
  isGraphMode,
  isNodeType,
} from './schema/constants';

// Ядро графа: defaults, reducer/undo/redo, store, валидация, рёбра, узлы.
export {
  AUTO_LAYOUT,
  DEFAULT_GRAPH_SETTINGS,
  LIMIT_DEFAULTS,
  NODE_TYPE_DEFAULTS,
  autoPosition,
  createEmptyGraph,
  toEditorGraph,
} from './graph/defaults';
export { HISTORY_LIMIT, canRedo, canUndo, createGraphState, graphReducer } from './graph/reducer';
export type { GraphAction, GraphEdgePatch, GraphState } from './graph/reducer';
export { useGraphStore } from './graph/useGraphStore';
export type { GraphStore } from './graph/useGraphStore';
export {
  countErrors,
  fieldIssues,
  issueNodeId,
  localValidateGraph,
  mergeIssues,
} from './graph/localValidation';
export { VALIDATE_DEBOUNCE_MS, useServerValidation } from './graph/useServerValidation';
export {
  EDGE_ERROR_MESSAGES,
  INPUT_PORT,
  OUTPUT_PORT,
  cleanEdgeText,
  createEdgeFromConnection,
  formatEdgeLabel,
  hasInputPort,
  hasOutputPort,
  isDuplicateEdge,
  nextEdgeId,
  normalizeEdgeText,
  reconnectEdgeLogic,
  updateEdgeFields,
  validateConnection,
} from './graph/edges';
export { NODE_DRAG_MIME, NODE_DROP_OFFSET, NODE_ID_PREFIX, createNode, defaultNodeData, nextNodeId } from './graph/nodes';
export { GraphContractError, parseEditorGraphDocument, parseGraphDocument } from './graph/contract';

// Черновик: хранилище по умолчанию (localStorage) и внедряемый интерфейс.
export { DRAFT_FORMAT, DRAFT_KEY_PREFIX, defaultDraftStore, draftStorageKey, readDraft, removeDraft, writeDraft } from './graph/draft';
export type { DraftRecord, DraftStore } from './graph/draft';

// Шаблоны.
export { GRAPH_TEMPLATES, buildTemplateImportPayload, findTemplate } from './templates/library';
export type { GraphTemplate, TemplateImportPayload } from './templates/library';

// Запуски, HITL, trace/replay.
export {
  ACTIVE_RUN_STATUSES,
  RUN_STATUS_LABELS,
  TERMINAL_RUN_STATUSES,
  isActiveStatus,
  isTerminalStatus,
  runStatusLabel,
} from './execution/types';
export type {
  EventsResponse,
  HumanDecision,
  HumanResumePayload,
  RunEvent,
  RunHighlight,
  RunListResponse,
  RunStatus,
  RunSummary,
  TraceResponse,
  TraceRun,
  TraceSpan,
  TraceSummary,
} from './execution/types';
export { RUN_POLL_INTERVAL_MS, useRunExecution } from './execution/useRunExecution';
export type { RunExecution, UseRunExecutionOptions } from './execution/useRunExecution';
export { buildReplaySteps } from './execution/replay';
export type { ReplaySpanInfo, ReplayStep } from './execution/replay';
