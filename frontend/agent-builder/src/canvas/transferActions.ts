/**
 * Действия экспорта/импорта JSON, вынесенные из GraphEditor (шаг 7.9, чтобы
 * файл холста оставался ≤ 800 строк; поведение шага 7.8 не менялось).
 *
 * Экспорт — текущий граф редактора в файл `<имя>-v<версия>.json`.
 * Импорт — файл → структурная и локальная проверка → атомарный
 * `POST /import/` с `target_graph_id`/`base_version` (новая версия открытого
 * графа); ошибки показываются списком, граф не меняется.
 */

import {
  ApiError,
  describeError,
  importGraphDocument,
} from '../island/api';
import type { ImportResponse } from '../island/api';
import {
  buildExportDocument,
  buildExportFileName,
  documentToEditorGraph,
  downloadJsonFile,
  parseImportDocument,
  readFileText,
} from '../island/transfer';
import { localValidateGraph } from '../graph/localValidation';
import type { EditorGraphJson } from '../graph/types';
import type { IslandConfig } from '../island/config';
import { formatIssue } from './flowMapping';

export interface ExportGraphDeps {
  config: IslandConfig;
  graph: EditorGraphJson;
  version: number | null;
  setTransferMessage: (message: string | null) => void;
}

/** Экспорт текущего графа в JSON-файл. */
export function exportGraphFile({ config, graph, version, setTransferMessage }: ExportGraphDeps): void {
  const name = (graph.name || config.graphName || '').trim() || 'graph';
  const fileName = buildExportFileName(name, version);
  const document = buildExportDocument(graph, {
    name,
    graphId: config.graphId,
    version,
  });
  downloadJsonFile(fileName, document);
  setTransferMessage(`Экспортирован файл ${fileName}`);
}

export interface ImportFileDeps {
  config: IslandConfig;
  version: number | null;
  canWrite: boolean;
  setImportErrors: (errors: string[]) => void;
  setTransferMessage: (message: string | null) => void;
  setSaveError: (message: string | null) => void;
  setBusy: (busy: boolean) => void;
  onImported: (response: ImportResponse) => void;
}

/** Импорт выбранного файла в новую версию открытого графа. */
export async function importGraphFromFile(
  file: File | null,
  deps: ImportFileDeps,
): Promise<void> {
  const { config, version, canWrite } = deps;
  if (!file || !canWrite) return;
  deps.setImportErrors([]);
  deps.setTransferMessage(null);
  deps.setSaveError(null);
  let text: string;
  try {
    text = await readFileText(file);
  } catch (error) {
    deps.setImportErrors([`Не удалось прочитать файл: ${describeError(error)}`]);
    return;
  }
  const parsed = parseImportDocument(text);
  if (!parsed.ok) {
    deps.setImportErrors(parsed.errors);
    return;
  }
  const candidate = documentToEditorGraph(parsed.document);
  const localErrors = localValidateGraph(candidate).filter((item) => item.severity === 'error');
  if (localErrors.length > 0) {
    deps.setImportErrors(localErrors.map(formatIssue));
    return;
  }
  deps.setBusy(true);
  try {
    const response = await importGraphDocument(config.api.import, config.csrfToken, {
      graph: parsed.document,
      target_graph_id: config.graphId,
      base_version: version ?? 0,
    });
    deps.onImported(response);
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.code === 'version_conflict') {
        deps.setImportErrors([
          `${error.message} Загрузите актуальную версию или повторите импорт.`,
        ]);
      } else if (error.issues.length > 0) {
        deps.setImportErrors(error.issues.map(formatIssue));
      } else {
        deps.setImportErrors([error.message]);
      }
    } else {
      deps.setImportErrors([`Не удалось импортировать граф: ${describeError(error)}`]);
    }
  } finally {
    deps.setBusy(false);
  }
}
