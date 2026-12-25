/**
 * Холст редактора графа (волна 7, шаги 7.3–7.8): React Flow поверх
 * reducer-хранилища useGraphStore + инспектор узла, сохранение версии,
 * черновик в localStorage, импорт/экспорт JSON.
 *
 * Поток данных:
 * - store.graph → flowNodes/flowEdges (позиции, выделение, подписи, уровень
 *   замечаний валидации для подсветки узла);
 * - onNodesChange: position — локальный оверлей во время перетаскивания,
 *   фиксация в store в onNodeDragStop (updateNodePosition, dirty/history);
 *   remove — dispatch removeNode (уносит инцидентные рёбра);
 * - onEdgesChange: remove — dispatch removeEdge; select идёт в onSelectionChange;
 * - onConnect/onReconnect — чистые правила graph/edges.ts; отказ показывается
 *   пользователю в role="alert" (петля, дубль, несовместимые порты);
 * - onSelectionChange — локальное выделение (в граф не пишется), выбранное
 *   ребро открывает мини-форму метки/условия (EdgeEditor), выбранный узел —
 *   инспектор свойств (NodeInspector);
 * - валидация: локальные правила мгновенно (localValidateGraph) + debounce
 *   POST /validate/ (useServerValidation); замечания подсвечивают узлы и поля;
 * - сохранение: POST .../versions/ с base_version; 409 → выбор «загрузить
 *   актуальную версию» / «сохранить как новую»; черновик — только граф;
 * - экспорт: текущий граф → файл `<имя>-v<версия>.json`; импорт: файл →
 *   структурная и локальная проверка → атомарный POST /import/ в новую
 *   версию открытого графа (при ошибке граф не меняется).
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ChangeEvent, DragEvent } from 'react';
import {
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from '@xyflow/react';
import type { Connection, EdgeChange, NodeChange, OnNodeDrag } from '@xyflow/react';
import type { AgentFlowEdge, AgentFlowNode } from './AgentNode';
import { EditorNotices } from './EditorNotices';
import { EdgeEditor } from './EdgeEditor';
import { NodePalette } from './NodePalette';
import { NODE_TYPES_MAP } from './nodeTypes';
import { omitPosition, sameIds, savedText, toFlowEdges } from './flowMapping';
import { exportGraphFile, importGraphFromFile } from './transferActions';
import { NodeInspector } from '../inspector/NodeInspector';
import { ExecutionPanel } from '../execution/ExecutionPanel';
import type { RunHighlight } from '../execution/types';
import {
  createEdgeFromConnection,
  reconnectEdgeLogic,
  updateEdgeFields,
} from '../graph/edges';
import { createNode, NODE_DRAG_MIME, NODE_DROP_OFFSET } from '../graph/nodes';
import { createEmptyGraph, toEditorGraph } from '../graph/defaults';
import { deepEqual } from '../graph/reducer';
import { useGraphStore } from '../graph/useGraphStore';
import { useServerValidation, VALIDATE_DEBOUNCE_MS } from '../graph/useServerValidation';
import {
  countErrors,
  issueNodeId,
  localValidateGraph,
  mergeIssues,
} from '../graph/localValidation';
import { defaultDraftStore } from '../graph/draft';
import type { DraftRecord, DraftStore } from '../graph/draft';
import { EditorApiError, describeError, reportApiError } from '../api/types';
import type { ApiErrorHandler, ImportResponse, VersionSummary } from '../api/types';
import type { EditorApi } from '../api/EditorApi';
import type { EditorConfig } from '../editor/types';
import type { GraphJson, Position } from '../graph/types';
import { TemplateLibrary } from '../templates/TemplateLibrary';
import { GRAPH_MODE_LABELS, isNodeType } from '../schema/constants';
import type { NodeType } from '../schema/constants';

export interface GraphEditorProps {
  config: EditorConfig;
  /** Адаптер приложения: единственная точка HTTP/навигации (СОД, GIP, тесты). */
  api: EditorApi;
  initialGraph: GraphJson | null;
  canWrite: boolean;
  /** Переход после создания нового графа из шаблона (по умолчанию location.assign). */
  onNavigate?: (url: string) => void;
  /** Обработчик ошибок API (хост может логировать/показывать их по-своему). */
  onApiError?: ApiErrorHandler;
  /** Хранилище черновиков; по умолчанию localStorage. */
  draftStore?: DraftStore;
  /** Интервал опроса событий запуска, мс (по умолчанию 1500). */
  pollIntervalMs?: number;
  /** Значение data-ab-theme корневого элемента (тема хоста, по умолчанию light). */
  theme?: string;
}

interface SavedInfo {
  version: number;
  createdAt: string | null;
  createdBy: string | null;
}

function GraphEditorInner({
  config,
  api,
  initialGraph,
  canWrite,
  onNavigate,
  onApiError,
  draftStore = defaultDraftStore,
  pollIntervalMs,
  theme,
}: GraphEditorProps) {
  const store = useGraphStore(initialGraph ?? createEmptyGraph(config.graphName));
  const { state, dispatch } = store;
  const graph = state.graph;
  const flow = useReactFlow<AgentFlowNode, AgentFlowEdge>();
  const wrapperRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [selectedNodeIds, setSelectedNodeIds] = useState<ReadonlySet<string>>(() => new Set());
  const [selectedEdgeIds, setSelectedEdgeIds] = useState<ReadonlySet<string>>(() => new Set());
  const [dragPositions, setDragPositions] = useState<Record<string, Position>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [runHighlight, setRunHighlight] = useState<RunHighlight | null>(null);

  const [version, setVersion] = useState<number | null>(config.graphVersion);
  const [savedInfo, setSavedInfo] = useState<SavedInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [transferMessage, setTransferMessage] = useState<string | null>(null);
  const [importErrors, setImportErrors] = useState<string[]>([]);
  const [conflict, setConflict] = useState<{ message: string } | null>(null);
  const [draftOffer, setDraftOffer] = useState<DraftRecord | null>(() => {
    const draft = draftStore.read(config.graphId, config.graphVersion);
    if (!draft) return null;
    const baseline = toEditorGraph(initialGraph ?? createEmptyGraph(config.graphName));
    if (deepEqual(toEditorGraph(draft.graph), baseline)) {
      draftStore.remove(config.graphId, config.graphVersion);
      return null;
    }
    return draft;
  });

  const serverValidation = useServerValidation(
    api,
    graph,
    canWrite,
    onApiError,
  );
  const setServerIssues = serverValidation.setIssues;
  const localIssues = useMemo(() => localValidateGraph(graph), [graph]);
  const allIssues = useMemo(
    () => mergeIssues(localIssues, serverValidation.issues),
    [localIssues, serverValidation.issues],
  );
  const errorCount = useMemo(() => countErrors(allIssues), [allIssues]);
  const warningCount = allIssues.length - errorCount;

  // Черновик: первая запись эффекта пропускается (черновик только что прочитан).
  const draftEffectReady = useRef(false);
  useEffect(() => {
    if (!draftEffectReady.current) {
      draftEffectReady.current = true;
      return;
    }
    if (state.dirty) draftStore.write(config.graphId, version, state.graph);
    else draftStore.remove(config.graphId, version);
  }, [state.graph, state.dirty, config.graphId, version, draftStore]);

  const nodeIssueLevel = useCallback(
    (nodeId: string): 'error' | 'warning' | undefined => {
      let level: 'error' | 'warning' | undefined;
      for (const item of allIssues) {
        if (issueNodeId(item, graph) !== nodeId) continue;
        if (item.severity === 'error') return 'error';
        if (item.severity === 'warning') level = 'warning';
      }
      return level;
    },
    [allIssues, graph],
  );

  const flowNodes = useMemo<AgentFlowNode[]>(
    () =>
      graph.nodes.map((node) => ({
        id: node.id,
        type: node.type,
        position: dragPositions[node.id] ?? node.position,
        data: {
          ...(node.data as Record<string, unknown>),
          issueLevel: nodeIssueLevel(node.id),
          isMultiAgent: graph.mode === 'multi-agent',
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
      })),
    [graph.nodes, graph.mode, dragPositions, selectedNodeIds, canWrite, nodeIssueLevel, runHighlight],
  );

  const flowEdges = useMemo<AgentFlowEdge[]>(() => {
    const base = toFlowEdges(graph.nodes, graph.edges, selectedEdgeIds, graph.mode);
    const edgeIds = runHighlight?.edgeIds;
    if (!edgeIds || edgeIds.length === 0) return base;
    const highlighted = new Set(edgeIds);
    return base.map((edge) =>
      highlighted.has(edge.id) ? { ...edge, className: 'is-replay-edge', animated: true } : edge,
    );
  }, [graph.nodes, graph.edges, selectedEdgeIds, graph.mode, runHighlight]);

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
      const result = createEdgeFromConnection(graph.nodes, graph.edges, connection, {
        mode: graph.mode,
      });
      if (!result.ok) {
        setNotice(result.message);
        return;
      }
      setNotice(null);
      dispatch({ type: 'addEdge', edge: result.edge });
    },
    [canWrite, dispatch, graph.edges, graph.mode, graph.nodes],
  );

  const handleReconnect = useCallback(
    (oldEdge: AgentFlowEdge, connection: Connection) => {
      if (!canWrite) return;
      const result = reconnectEdgeLogic(graph.nodes, graph.edges, oldEdge.id, connection, {
        mode: graph.mode,
      });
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
    [canWrite, dispatch, graph.edges, graph.mode, graph.nodes],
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
  const selectedNode = graph.nodes.find((node) => selectedNodeIds.has(node.id)) ?? null;

  const handleEdgeUpdate = useCallback(
    (patch: { label?: string | null; condition?: string | null }) => {
      if (!selectedEdge) return { ok: false, error: 'Связь не выбрана.' };
      const result = updateEdgeFields(graph.nodes, graph.edges, selectedEdge.id, patch, {
        mode: graph.mode,
      });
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
    [dispatch, graph.edges, graph.mode, graph.nodes, selectedEdge],
  );

  const handleEdgeDelete = useCallback(() => {
    if (!selectedEdge) return;
    dispatch({ type: 'removeEdge', id: selectedEdge.id });
    setSelectedEdgeIds(new Set());
  }, [dispatch, selectedEdge]);

  function handleNodeDataChange(patch: Record<string, unknown>) {
    if (!canWrite || !selectedNode) return;
    dispatch({ type: 'updateNodeData', id: selectedNode.id, patch });
  }

  function handleRestoreDraft() {
    if (!draftOffer) return;
    dispatch({ type: 'restoreDraft', graph: draftOffer.graph });
    setSelectedNodeIds(new Set());
    setSelectedEdgeIds(new Set());
    setDraftOffer(null);
  }

  function handleDiscardDraft() {
    draftStore.remove(config.graphId, config.graphVersion);
    setDraftOffer(null);
  }

  function applySaveSuccess(savedVersion: VersionSummary, oldVersion: number | null, message: string) {
    draftStore.remove(config.graphId, oldVersion);
    dispatch({ type: 'markSaved' });
    setVersion(savedVersion.version);
    setSavedInfo({
      version: savedVersion.version,
      createdAt: savedVersion.created_at ?? null,
      createdBy: savedVersion.created_by ?? null,
    });
    setConflict(null);
    setDraftOffer(null);
    setSaveError(null);
    setSaveMessage(message);
  }

  async function handleSave(): Promise<number | null> {
    if (!canWrite || busy) return null;
    setBusy(true);
    setSaveError(null);
    setConflict(null);
    setSaveMessage(null);
    const baseVersion = version;
    try {
      const response = await api.saveGraphVersion(graph, baseVersion ?? 0);
      applySaveSuccess(response.version, baseVersion, savedText('Сохранено', response.version));
      return response.version.version;
    } catch (error) {
      reportApiError(onApiError, 'save', error);
      if (error instanceof EditorApiError && error.status === 409 && error.code === 'version_conflict') {
        setConflict({ message: error.message });
      } else if (error instanceof EditorApiError) {
        if (error.issues.length > 0) setServerIssues(error.issues);
        setSaveError(error.message);
      } else {
        setSaveError(`Не удалось сохранить граф: ${describeError(error)}`);
      }
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function handleLoadActual() {
    if (!canWrite || busy) return;
    setBusy(true);
    setSaveError(null);
    try {
      const detail = await api.getGraphDetail();
      const actual = detail.current_version;
      if (typeof actual !== 'number') {
        throw new Error('На сервере нет сохранённых версий графа.');
      }
      const response = await api.getGraphVersion(actual);
      const loaded = response.version;
      draftStore.remove(config.graphId, version);
      dispatch({ type: 'replaceGraph', graph: loaded.graph_json });
      setVersion(loaded.version);
      setSavedInfo({
        version: loaded.version,
        createdAt: loaded.created_at ?? null,
        createdBy: loaded.created_by ?? null,
      });
      setConflict(null);
      setDraftOffer(null);
      setSaveError(null);
      setSaveMessage(`Загружена актуальная версия ${loaded.version}. Несохранённые изменения отброшены.`);
      setSelectedNodeIds(new Set());
      setSelectedEdgeIds(new Set());
      setDragPositions({});
    } catch (error) {
      reportApiError(onApiError, 'load-version', error);
      setSaveError(`Не удалось загрузить актуальную версию: ${describeError(error)}`);
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveAsNew() {
    if (!canWrite || busy) return;
    setBusy(true);
    setSaveError(null);
    try {
      const detail = await api.getGraphDetail();
      const latest = typeof detail.current_version === 'number' ? detail.current_version : 0;
      const response = await api.saveGraphVersion(graph, latest);
      applySaveSuccess(
        response.version,
        version,
        savedText('Конфликт обработан: сохранено как новая версия', response.version),
      );
    } catch (error) {
      reportApiError(onApiError, 'save', error);
      if (error instanceof EditorApiError && error.status === 409 && error.code === 'version_conflict') {
        setConflict({ message: error.message });
      } else if (error instanceof EditorApiError) {
        if (error.issues.length > 0) setServerIssues(error.issues);
        setSaveError(error.message);
      } else {
        setSaveError(`Не удалось сохранить граф: ${describeError(error)}`);
      }
    } finally {
      setBusy(false);
    }
  }

  function handleExport() {
    exportGraphFile({ config, graph, version, setTransferMessage });
  }

  function applyImportedGraph(response: ImportResponse) {
    const imported = response.version;
    draftStore.remove(config.graphId, version);
    dispatch({ type: 'replaceGraph', graph: imported.graph_json });
    setVersion(imported.version);
    setSavedInfo({
      version: imported.version,
      createdAt: imported.created_at ?? null,
      createdBy: imported.created_by ?? null,
    });
    setTransferMessage(`Импорт выполнен: граф открыт как версия ${imported.version}, флаг изменений сброшен.`);
    setImportErrors([]);
    setConflict(null);
    setDraftOffer(null);
    setSaveError(null);
    setSelectedNodeIds(new Set());
    setSelectedEdgeIds(new Set());
    setDragPositions({});
  }

  async function handleImportFile(event: ChangeEvent<HTMLInputElement>) {
    const input = event.target;
    const file = input.files && input.files[0] ? input.files[0] : null;
    input.value = '';
    await importGraphFromFile(file, {
      api,
      config,
      version,
      canWrite,
      setImportErrors,
      setTransferMessage,
      setSaveError,
      setBusy,
      onImported: applyImportedGraph,
      onApiError,
    });
  }

  const versionLabel = version === null ? 'версий ещё нет' : `версия ${version}`;
  const selectedCount = selectedNodeIds.size + selectedEdgeIds.size;
  const displayMode = graph.mode ?? config.graphMode;

  const validationStatus =
    errorCount > 0
      ? `Ошибок валидации: ${errorCount}${warningCount > 0 ? `, предупреждений: ${warningCount}` : ''}`
      : serverValidation.status === 'pending'
        ? 'Проверка графа на сервере…'
        : serverValidation.status === 'error'
          ? 'Серверная проверка недоступна'
          : warningCount > 0
            ? `Предупреждений валидации: ${warningCount}`
            : 'Ошибок валидации нет';

  return (
    <section
      className="agent-builder card"
      aria-labelledby="agent-builder-title"
      data-testid="agent-builder"
      data-ab-theme={theme ?? 'light'}
    >
      <div className="card-body agent-builder__body">
        <header className="agent-builder__header">
          <div>
            <h2 id="agent-builder-title" className="h5 mb-1">
              Редактор графа «{config.graphName}»
            </h2>
            <p className="agent-builder__meta small mb-0">
              № {config.graphId} · {GRAPH_MODE_LABELS[displayMode]} · {versionLabel} ·{' '}
              {config.userRole} · {canWrite ? 'редактирование' : 'только просмотр'}
              {savedInfo ? ` · сохранено: версия ${savedInfo.version}` : ''}
            </p>
          </div>
          <div className="agent-builder__toolbar" role="toolbar" aria-label="Действия с холстом">
            <span className="agent-builder__status small" role="status" data-testid="dirty-status">
              {state.dirty ? 'Есть несохранённые изменения' : 'Изменений нет'}
            </span>
            {canWrite ? (
              <>
                <button
                  type="button"
                  className="btn btn-sm btn-outline-secondary"
                  onClick={() => dispatch({ type: 'undo' })}
                  disabled={!store.canUndo}
                >
                  Отменить
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-outline-secondary"
                  onClick={() => dispatch({ type: 'redo' })}
                  disabled={!store.canRedo}
                >
                  Повторить
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  onClick={handleSave}
                  disabled={busy || errorCount > 0 || !state.dirty}
                  title={
                    errorCount > 0
                      ? 'Исправьте ошибки валидации перед сохранением'
                      : !state.dirty
                        ? 'Нет несохранённых изменений'
                        : undefined
                  }
                >
                  Сохранить
                </button>
                <TemplateLibrary
                  api={api}
                  graph={graph}
                  dirty={state.dirty}
                  version={version}
                  busy={busy}
                  onSaved={(response, oldVersion) =>
                    applySaveSuccess(
                      response.version,
                      oldVersion,
                      savedText('Сохранено', response.version),
                    )
                  }
                  onNavigate={onNavigate}
                  onApiError={onApiError}
                />
                <button
                  type="button"
                  className="btn btn-sm btn-outline-secondary"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy}
                >
                  Импорт JSON
                </button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".json,application/json"
                  className="visually-hidden"
                  aria-label="Файл импорта JSON"
                  data-testid="import-file-input"
                  onChange={handleImportFile}
                />
                <button
                  type="button"
                  className="btn btn-sm btn-outline-danger"
                  onClick={handleDeleteSelected}
                  disabled={selectedCount === 0}
                >
                  Удалить выделенное
                </button>
              </>
            ) : null}
            <button type="button" className="btn btn-sm btn-outline-secondary" onClick={handleExport}>
              Экспорт JSON
            </button>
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

        <EditorNotices
          draftOffer={draftOffer}
          onRestoreDraft={handleRestoreDraft}
          onDiscardDraft={handleDiscardDraft}
          conflict={conflict}
          busy={busy}
          onLoadActual={handleLoadActual}
          onSaveAsNew={handleSaveAsNew}
          saveError={saveError}
          saveMessage={saveMessage}
          transferMessage={transferMessage}
          importErrors={importErrors}
          validationStatus={validationStatus}
          validationError={serverValidation.error}
          issues={allIssues}
        />
        <ExecutionPanel
          api={api}
          graphId={config.graphId}
          version={version}
          canWrite={canWrite}
          dirty={state.dirty}
          errorCount={errorCount}
          graphEdges={graph.edges}
          onSaveForRun={handleSave}
          onHighlight={setRunHighlight}
          onApiError={onApiError}
          pollIntervalMs={pollIntervalMs}
        />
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
          {selectedNode ? (
            <NodeInspector
              key={selectedNode.id}
              node={selectedNode}
              graph={graph}
              issues={allIssues}
              canWrite={canWrite}
              onChange={handleNodeDataChange}
            />
          ) : null}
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

export { VALIDATE_DEBOUNCE_MS };
