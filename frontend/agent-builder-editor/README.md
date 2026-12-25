# @sod/agent-builder-editor

Переиспользуемое ядро визуального редактора графов ИИ-агентов (React Flow):
типы графа, reducer/undo/redo, defaults, узлы/рёбра и валидация связей,
локальная и серверная валидация, холст, палитра, инспектор, шаблоны,
multi-agent группы, панель выполнения/HITL/replay, черновик.

- **Версия:** 0.1.0 · **формат:** ESM (`type: module`) · **типы:** `dist/index.d.ts`
- **peerDependencies:** `react` ^19.2.8, `react-dom` ^19.2.8, `@xyflow/react` ^12.12.0
- **runtime-зависимостей нет**; Bootstrap/Django-шаблоны/shadcn ядро не импортирует.
- **Ядро не знает** конкретных URL, токенов, CSRF и не вызывает `fetch`:
  единственная точка внешних эффектов — интерфейс `EditorApi`, который передаёт
  хост (`<AgentBuilderEditor api={...} />`). Проверка — тест
  `src/api/boundary.test.ts` (сканирует production-исходники пакета).

## Установка

Пакет вендорится в СОД tarball-ом (GitHub Packages не используется — проще и
детерминированнее для офлайн-сборки):

```
frontend/agent-builder-editor/   # исходники пакета (@sod/agent-builder-editor)
frontend/agent-builder/vendor/sod-agent-builder-editor-0.1.0.tgz  # tarball, коммитится
```

В хосте СОД (`frontend/agent-builder/package.json`):

```json
"dependencies": {
  "@sod/agent-builder-editor": "file:vendor/sod-agent-builder-editor-0.1.0.tgz"
}
```

```ts
import { AgentBuilderEditor } from '@sod/agent-builder-editor';
import type { EditorApi, EditorConfig, GraphJson, ApiErrorReport } from '@sod/agent-builder-editor';
import '@sod/agent-builder-editor/style.css'; // стили ядра + React Flow (dist/editor.css)
```

`npm ci` в хосте ставит пакет из tarball (package-lock фиксирует resolved и
integrity). `dist/` и `node_modules/` пакета в git не коммитятся (`.gitignore`).

## Использование

```tsx
<AgentBuilderEditor
  api={api}                         // реализация EditorApi (обязательно)
  config={{ graphId, graphName, graphMode, graphVersion, userRole, canWrite }}
  initialGraph={graphJson /* GraphJson | null */}
  canWrite={canWrite}
  onNavigate={(url) => navigate(url)} // необязательно; иначе api.navigate(url)
  onApiError={(report) => log(report)} // необязательно; ошибки API → хост
  draftStore={customDraftStore}        // необязательно; по умолчанию localStorage
  pollIntervalMs={1500}                // необязательно; опрос событий запуска
  theme="light"                        // необязательно; data-ab-theme
/>
```

`config` — `EditorConfig`: `graphId`, `graphName`, `graphMode` (`workflow` |
`agent` | `multi-agent`), `graphVersion` (номер текущей версии или `null`),
`userRole`, `canWrite` (+ необязательный `userId`). URL-ы, CSRF и прочий
транспорт в `config` не входят.

## EditorApi

```ts
interface EditorApi {
  validateGraph(graph: EditorGraphJson, signal?: AbortSignal): Promise<ValidationResponse>;
  saveGraphVersion(graph: EditorGraphJson, baseVersion: number, signal?: AbortSignal): Promise<SaveVersionResponse>;
  getGraphDetail(signal?: AbortSignal): Promise<GraphDetailResponse>;
  getGraphVersion(version: number, signal?: AbortSignal): Promise<{ version: VersionDetail }>;
  importGraph(payload: ImportPayload, signal?: AbortSignal): Promise<ImportResponse>;
  createRun(payload: CreateRunPayload, signal?: AbortSignal): Promise<{ run: RunSummary }>;
  listRuns(signal?: AbortSignal): Promise<RunListResponse>;
  getRunEvents(runId: number, afterSeq: number, signal?: AbortSignal): Promise<EventsResponse>;
  cancelRun(runId: number, signal?: AbortSignal): Promise<{ run: RunSummary }>;
  resumeRun(runId: number, payload: HumanResumePayload, signal?: AbortSignal): Promise<{ run: RunSummary }>;
  getRunTrace(runId: number, signal?: AbortSignal): Promise<TraceResponse>;
  editorUrlForGraph(graphId: number): string; // переход после создания графа из шаблона
  navigate(url: string): void;                // навигация приложения (не window.location из ядра)
}
```

- **Ошибки:** методы отклоняют промис с `EditorApiError` (`status`, `code`,
  `message`, `issues: ApiIssue[]`) — его же экспортирует пакет. Ядро показывает
  сообщение пользователю (save-error/validation-error/import-errors/…), а также
  вызывает `onApiError(report)` хоста: `{ operation, message, status?, code?,
  issues?, error }`, где `operation` — `validate` | `save` | `load` |
  `load-version` | `import` | `template-save` | `template-create` | `run-start` |
  `run-events` | `run-cancel` | `run-resume` | `runs-list` | `run-trace`.
  Исключение в обработчике гасится и не ломает редактор.
- **409 при сохранении:** `EditorApiError` со `status: 409` и
  `code: 'version_conflict'` → ядро показывает выбор «Загрузить актуальную
  версию» / «Сохранить как новую» (ветка проверена тестами
  `GraphPersistence.test.tsx`). `422 invalid_graph` с `issues` → замечания
  показываются в UI и подсвечивают узлы/поля.
- **Запуск/HITL/replay:** `createRun` → опрос `getRunEvents(runId, afterSeq)` до
  терминального статуса → `cancelRun`/`resumeRun` (approve/reject/edit) →
  `getRunTrace`/`listRuns` для воспроизведения (только чтение, без вызовов
  инструментов и LLM).
- **Черновик:** `DraftStore` (`read`/`write`/`remove`) — по умолчанию
  `defaultDraftStore` (localStorage, ключ `agent-builder:draft:<graphId>:v<version>`,
  только граф; токены/CSRF не пишутся). Хост может передать своё хранилище.

### Адаптеры

- **СОД:** `frontend/agent-builder/src/sodApi.ts` — `createSodEditorApi(config)`:
  `fetch` к `/agent-builder/api/...` (URL-ы из `data-*` контейнера
  `#agent-builder-root`), `X-CSRFToken` из `data-csrf-token` только для POST,
  `credentials: 'same-origin'`, конверт ошибок `{code, message, issues}` →
  `EditorApiError`, `navigate` → `window.location.assign`, `editorUrlForGraph`
  → `/agent-builder/graphs/<id>/edit/`. Хост (`src/App.tsx`) — тонкая обёртка:
  читает data-*, создаёт адаптер, рендерит `<AgentBuilderEditor .../>`, ошибки
  API дополнительно показывает баннером и пробрасывает в `onApiError`.
- **GIP (волна 2.4B, в GIP-репо):** адаптер реализует тот же `EditorApi` поверх
  BFF `/api/agent-builder/*`; транспорт в ядро не входит, поэтому GIP-адаптер
  пишется в GIP-репозитории и переиспользует пакет без изменений ядра
  (параметризуемый HTTP-транспорт в пакет сознательно не включён — CSRF/URL
  остаются заботой адаптера приложения). Для будущего адаптера доступны
  экспортируемые типы: `EditorApi`, `CreateRunPayload`, `ApiIssue`,
  `ValidationResponse`, `VersionSummary`, `VersionDetail`, `SaveVersionResponse`,
  `GraphDetailResponse`, `ImportResponse`, `ImportPayload`, типы запусков
  (`RunSummary`, `RunEvent`, `EventsResponse`, `HumanResumePayload`,
  `TraceResponse`, `RunListResponse`), `EditorApiError`, `ApiErrorReport`.

## Тема и стили

- Стили — `dist/editor.css` (подключается как `@sod/agent-builder-editor/style.css`):
  базовые стили React Flow + тема ядра. Все правила замкнуты в `.agent-builder`
  / `.agent-node` / `.agent-palette` / `.agent-edge-editor` / `.agent-inspector`.
- Тема — CSS-переменные на корне `.agent-builder` (атрибут `data-ab-theme`,
  по умолчанию `light`): `--ab-text`, `--ab-muted`, `--ab-muted-soft`,
  `--ab-border`, `--ab-border-strong`, `--ab-surface`, `--ab-panel`,
  `--ab-accent`, `--ab-accent-soft`, `--ab-danger`, `--ab-warning`,
  `--ab-success`, `--ab-font-family`, `--ab-color-scheme`. Пример переопределения:

  ```css
  .agent-builder[data-ab-theme='gip'] {
    --ab-surface: hsl(var(--muted));
    --ab-panel: hsl(var(--card));
    --ab-text: hsl(var(--foreground));
    --ab-border: hsl(var(--border));
    --ab-accent: hsl(var(--primary));
  }
  ```

- В разметке компонентов остаются семантические классы-обёртки (`btn`, `card`,
  `alert`, утилиты сетки): в СОД их стилизует Bootstrap страницы, в другом
  продукте их переопределяет тема/обёртка хоста (волна 2.4B для GIP).
- Ядро не импортирует Bootstrap/shadcn/Tailwind и Django-шаблоны.

## Сборка, тесты, упаковка

```powershell
cd frontend\agent-builder-editor
npm ci
npm run lint        # ESLint flat config (react-hooks, react-refresh)
npm run typecheck   # tsc --noEmit
npm test            # Vitest + React Testing Library (jsdom)
npm run build       # vite build (ESM: dist/index.js + dist/editor.css) + d.ts (tsc)
npm run pack:tarball  # build + npm pack → ../agent-builder/vendor/sod-agent-builder-editor-0.1.0.tgz
```

После обновления tarball в хосте: `cd ../agent-builder && npm ci` (или удалить
`node_modules/@sod/agent-builder-editor` и `npm install`) → `npm run build`,
`npm test`, `npm run size`, `npm run test:e2e`.

`npm run build` кладёт в `dist/`: `index.js` (ESM; `react`, `react-dom`,
`@xyflow/react`, `react/jsx-runtime` — external), `editor.css`, `index.d.ts` и
декларации подмодулей. `dist/` в git не коммитится; коммитится только tarball в
`frontend/agent-builder/vendor/`.

Структура `src/`: `api/` (`EditorApi`, типы, `EditorApiError`, `reportApiError`),
`editor/` (`AgentBuilderEditor`, `EditorConfig`), `graph/` (типы, reducer,
defaults, валидация, рёбра, узлы, черновик, контракт), `schema/`, `canvas/`,
`inspector/`, `templates/` (+ `data/*.json`), `execution/`, `transfer/`,
`styles/editor.css`, `testing/fetchEditorApi.ts` (тестовый транспорт, в
публичный экспорт не входит), `index.ts` (публичный баррель).
