# ADR 0001 — React-остров визуального конструктора ИИ-агентов (`agent_builder`)

- **Статус:** принято
- **Дата:** 25.12.2026
- **Область:** интерфейс СОД (`sod-project`), приложение `agent_builder`
- **Основание:** `openspec/changes/visual-agent-builder/` — `proposal.md`
  (What Changes, Impact), `design.md` (решение 4 «Редактор: React Flow-остров
  внутри Django», риски), `tasks.md` (шаг 1.5)

## Контекст

СОД — Django-монолит с серверным интерфейсом: Bootstrap 5 + HTMX/ванильный JS,
правило проекта — «без React/Vue» и без SPA (AGENTS.md, README).

Визуальному конструктору ИИ-агентов нужен полноценный node-editor: кастомные
узлы с портами входа/выхода, переподключение и валидация связей, группы узлов
для режима `multi-agent`, мини-карта, зум/панорамирование, работа с большими
графами. Написать это на ванильном JS в разумные сроки и без долга нельзя.

## Решение

React/TypeScript/Vite разрешены **только** в изолированном фронтенд-подпроекте
`frontend/agent-builder/` — «острове», который монтируется в обычный
Django-шаблон страницы редактора (`agent_builder/templates/agent_builder/editor.html`,
контейнер `#agent-builder-root`, данные — через `data-*`/JSON, CSRF-токен из
шаблона). Весь остальной интерфейс СОД остаётся Bootstrap 5 + HTMX/ванильный JS.

**Волна 2.4A (25.12.2026, задачи 5.1–5.3):** ядро редактора вынесено из острова
в переиспользуемый пакет `frontend/agent-builder-editor/` (`@sod/agent-builder-editor`,
ESM, 0.1.0, peerDependencies: `react`, `react-dom`, `@xyflow/react`), чтобы его
мог использовать ГИП-Ассистент (волна 2.4B) без копирования кода. Разрешённая
зона React расширяется до двух каталогов: `frontend/agent-builder/` (тонкая
хост-обёртка СОД: контракт `data-*`, SOD-адаптер `EditorApi`, e2e) и
`frontend/agent-builder-editor/` (ядро). Остальной интерфейс СОД по-прежнему
Bootstrap 5 + HTMX/ванильный JS, без SPA.

## Границы

- **Остров:** `frontend/agent-builder/` — исходники React + TypeScript + Vite,
  хост-обёртка React-острова СОД (чтение `data-*` из `#agent-builder-root`,
  SOD-адаптер `EditorApi` — fetch к `/agent-builder/api/...`, CSRF из
  `data-csrf-token`, разбор конверта ошибок; `App.tsx` — тонкая обёртка над
  `AgentBuilderEditor`), e2e Playwright и вендоренный tarball пакета
  (`frontend/agent-builder/vendor/sod-agent-builder-editor-0.1.0.tgz`).
- **Пакет ядра редактора (волна 2.4A):** `frontend/agent-builder-editor/` —
  `@sod/agent-builder-editor` (ESM, version 0.1.0; peerDependencies `react`,
  `react-dom`, `@xyflow/react`; собственные `package.json`/`tsconfig`/`vite.config`
  library mode с external React/React DOM/@xyflow/react/jsx-runtime + `.d.ts`).
  Ядро: типы `GraphJson`/`EditorGraphNode`, reducer/undo/redo, defaults,
  nodes/edges/валидация связей, локальная и серверная валидация, холст на
  `@xyflow/react` (React Flow), палитра, инспектор, шаблоны, multi-agent
  группы, панель выполнения/HITL/replay, черновик (`DraftStore`). Не импортирует
  Bootstrap/Django-шаблоны/shadcn, не знает конкретных URL/токенов/CSRF и не
  вызывает `fetch`: внешние эффекты — через интерфейс `EditorApi`
  (`validateGraph`, `saveGraphVersion`, `getGraphDetail`, `getGraphVersion`,
  `importGraph`, `createRun`, `listRuns`, `getRunEvents`, `cancelRun`,
  `resumeRun`, `getRunTrace`, `editorUrlForGraph`, `navigate`), ошибки —
  `EditorApiError` (`status`, `code`, `message`, `issues`) и обработчик
  `onApiError` хоста. Стили — CSS-переменные `--ab-*` и `data-ab-theme`.
  Сборка: `npm run build` → `dist/index.js` + `dist/editor.css` + `dist/*.d.ts`;
  упаковка — `npm run pack:tarball` → tarball в `frontend/agent-builder/vendor/`
  (коммитится; `node_modules/`/`dist/` пакета — в `.gitignore`).
- **Собранные ассеты:** `static/agent_builder/` — хешированные JS/CSS и
  `manifest.json` Vite (`base: '/static/agent_builder/'`); читаются Django-тегом
  `vite_asset`.
- **Остальной UI СОД:** Bootstrap 5 + HTMX/ванильный JS без SPA; глобального
  SPA-роутера нет. Списки графов и запусков, детали — обычные Django-шаблоны +
  HTMX; редактор и воспроизведение трассы — React-остров.
- **Запрет импорта React вне острова:** `react`, `react-dom`, `@xyflow/react`,
  JSX/TSX-файлы и любые React-зависимости не допускаются вне
  `frontend/agent-builder/` и `frontend/agent-builder-editor/` (ни в `static/js/`,
  ни в шаблонах, ни в других фронтенд-каталогах). Контроль — тест-страж
  (волна 7, шаг 7.17; волна 2.4A расширила разрешённую зону на каталог пакета,
  tarball в `vendor/` нарушением не считается).
- **Авторизация и API:** остров работает через `/agent-builder/api/` с
  Django-сессией и `X-CSRFToken` (DRF `SessionAuthentication`), cookies
  same-origin; токены не хранятся в `localStorage`. Права и изоляция компаний —
  на сервере (design.md, решение 6).
- **Секреты:** в графе и трассах запрещены; ключи — только в
  `CompanyAISettings` (Fernet).

## Почему React Flow (`@xyflow/react`)

- Кастомные узлы и произвольные порты, контролируемые связи, переподключение,
  валидация соединений — из коробки, а не самописный canvas-движок.
- Группы/контейнеры (`parentId`, subflow) для `multi-agent` и handoff-портов.
- Мини-карта, зум/панорамирование, `onlyRenderVisibleElements` для больших
  графов; зрелая экосистема и TypeScript-типы.
- Альтернативы отклонены: Drawflow / чистый JS — слабее в группах,
  переподключении связей и больших графах (конструктор — центральный инструмент
  мультиагентного института); отдельное React-SPA — отдельный деплой,
  CORS/авторизация, дублирование навигации; LangGraph и иные движки — новые
  Python-зависимости (запрещены без согласования).

## Порядок сборки

Node нужен **только на этапе сборки/CI**, не в продакшен-рантайме:

1. В `frontend/agent-builder/`: `npm ci && npm run build` (Vite, `base:
   '/static/agent_builder/'`, `manifest.json`).
2. Результат сборки попадает в `static/agent_builder/` (хешированные ассеты +
   манифест); собранные ассеты вручную в git не коммитятся (контроль — шаг 7.17).
3. `manage.py collectstatic` собирает статику для деплоя.
4. Продовый рантайм — Django + nginx/Python; Node/npm не требуются.

В CI (шаг 1.9) создан отдельный workflow `.github/workflows/agent-builder-frontend.yml`
только с Node-шагами для фронтенда острова (кэш npm, `npm ci`, `npm run typecheck`,
`npm test`, `npm run build`); шаг 7.16 расширил его: `npm run lint` (ESLint flat config),
`npm run size` (бюджет бандла по gzip), `npx playwright install --with-deps chromium`
и `npm run test:e2e`; существующий `tests.yml` и его Django-job не изменяются
и полный Django-suite не запускают.

## Последствия

- Правило «без React/Vue» в `AGENTS.md` и корневом `README.md` получает явное
  точечное исключение только для `frontend/agent-builder/`; остальные правила
  не меняются.
- Появляется зависимость от Node/npm в CI и локальной сборке острова; версии
  фиксируются `.nvmrc`/`engines` и `package-lock.json` (волна 1, шаг 1.6).
- Граница контракта: TS-типы `GraphJson` в `frontend/agent-builder/src/types/`
  синхронизируются с доменной схемой; источник истины валидации — сервер.
- Шаблоны, роли, CSRF и изоляция компаний остаются серверными; остров — только
  слой представления редактора.

## Проверки и факты острова (актуализировано 25.12.2026, волна 9B)

- **Стек острова:** React 19.2, TypeScript 6.0, Vite 8.4, `@xyflow/react` 12.12;
  ESLint 10.17 (flat config: `@eslint/js`, `typescript-eslint` 8.77,
  `eslint-plugin-react-hooks` 7.1, `eslint-plugin-react-refresh` 0.5); Vitest 5.1 +
  React Testing Library 16.3 + jsdom 31 (компонентные и reducer-тесты);
  Playwright 1.66 (chromium). Node ≥ 24 (`engines`), версии зафиксированы
  `package-lock.json`.
- **Команды проверок** (в `frontend/agent-builder/`, локально и в CI): `npm ci`,
  `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, `npm run size`,
  `npm run test:e2e`.
- **Бюджет бандла** — `scripts/check-bundle-size.mjs` читает `manifest.json` и
  считает gzip (Node stdlib, без новых зависимостей): JS ≤ 250 KiB (256 000 Б),
  CSS ≤ 50 KiB (51 200 Б); при превышении или отсутствии манифеста — exit 1.
  Факт 25.12.2026: JS 494 965 Б raw / 151 070 Б gzip (147.5 KiB), CSS 26 699 Б raw /
  4 822 Б gzip (4.7 KiB) — PASS.
- **CI-файл:** `.github/workflows/agent-builder-frontend.yml` (Node 24, 11 шагов:
  `npm ci`, `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`,
  `npm run size`, проверка `static/agent_builder/manifest.json`,
  `npx playwright install --with-deps chromium`, `npm run test:e2e`); `tests.yml`
  не изменён, Django-шагов и полного Django-suite в этом workflow нет.
  На GitHub Actions не запускался (пуша нет) — локальное воспроизведение зелёное.
- **Факты финальных локальных проверок (25.12.2026, волна 9B):** `npm ci` — OK;
  `npm run lint` / `npm run typecheck` — чисто; `npm test` — 24 файла / 273 теста OK;
  `npm run build` — OK (entry `index.html`, `index-*.js` + `index-*.css`);
  `npm run size` — PASS; `npm run test:e2e` — 2 passed. Django:
  `manage.py test agent_builder --parallel 4 --verbosity=1` — 773 OK (skipped=1,
  LLM-judge без ключа); `collectstatic --dry-run --noinput` видит
  `static/agent_builder/manifest.json`, `index.html` и `assets/index-*.js|css`.
- **Тест-страж границы** `agent_builder/tests/test_react_island_boundary.py`
  (26 тестов) — React/JSX/импорты React только в `frontend/agent-builder/`;
  `static/agent_builder/` не отслеживается git и есть в `.gitignore`.
- **Известное ограничение проверок:** Playwright-сценарии идут на Vite-стенде
  `e2e/harness.html` с замоканным через `page.route` API, а не против реального
  Django-сервера и PostgreSQL; ручные остатки — drag узла мышью, переподключение
  ребра мышью, нативный диалог выбора файла (см. пакет приёмки).

## Волна 2.4A — пакет `@sod/agent-builder-editor` (25.12.2026, задачи 5.1–5.3)

- **Структура.** `frontend/agent-builder-editor/` — пакет ядра: `src/api/`
  (`EditorApi`, типы, `EditorApiError`, `reportApiError`), `src/editor/`
  (`AgentBuilderEditor`, `EditorConfig`), `src/graph/`, `src/schema/`,
  `src/canvas/`, `src/inspector/`, `src/templates/`, `src/execution/`,
  `src/transfer/`, `src/styles/editor.css`, `src/testing/fetchEditorApi.ts`
  (тестовый транспорт, в публичный экспорт не входит), `src/index.ts`.
  `frontend/agent-builder/` — тонкий хост: `src/island/config.ts` (data-*),
  `src/sodApi.ts` (SOD-адаптер `EditorApi`), `src/App.tsx` (обёртка + баннер
  ошибок API + `onApiError`), `src/main.tsx`, `src/island/config.test.ts`,
  `src/sodApi.test.ts`, `src/App.test.tsx`, `e2e/`.
- **Контракт с хостом.** `<AgentBuilderEditor api={...} config={...}
  initialGraph={...} canWrite onNavigate? onApiError? draftStore? pollIntervalMs?
  theme? />`. Ошибки API: `EditorApiError` (статус/код/issues) + структурированный
  отчёт `ApiErrorReport` в `onApiError`; исключение в обработчике гасится.
- **Ядро без привязки к СОД.** Тест `src/api/boundary.test.ts` сканирует
  production-исходники пакета: нет `/agent-builder/`, `agent-builder/api`,
  `X-CSRFToken`, `csrfToken`, `data-csrf`, `agent-builder-root`, вызовов `fetch(`,
  `window.location`; `localStorage` — только в `graph/draft.ts` (за интерфейсом
  `DraftStore`); нет импортов Bootstrap/shadcn/Tailwind/Django-шаблонов;
  `package.json` — без runtime-зависимостей, React/@xyflow/react в peerDependencies.
- **Вендоринг.** Tarball `frontend/agent-builder/vendor/sod-agent-builder-editor-0.1.0.tgz`
  коммитится; `frontend/agent-builder/package.json` — `"@sod/agent-builder-editor":
  "file:vendor/sod-agent-builder-editor-0.1.0.tgz"`, `package-lock.json` фиксирует
  integrity. Пересборка/упаковка — `npm run pack:tarball` в пакете (build +
  `npm pack --pack-destination ../agent-builder/vendor`), затем `npm ci` в хосте.
  GitHub Packages не используется (осознанно: офлайн-детерминированность).
- **GIP (волна 2.4B).** Адаптер `EditorApi` поверх BFF `/api/agent-builder/*`
  реализуется в GIP-репозитории; транспорт (fetch/CSRF/URL) в ядро не входит,
  переиспользуются экспортируемые типы и `EditorApiError`. Тема shadcn/ui —
  обёртка хоста через CSS-переменные `--ab-*`/`data-ab-theme` (в разметке
  сохранены семантические классы `btn`/`card`/`alert`, которые тема хоста
  переопределяет).
- **Страж.** `agent_builder/tests/test_react_island_boundary.py`: `is_island`
  разрешает оба каталога (`frontend/agent-builder/`, `frontend/agent-builder-editor/`),
  проверяет peerDependencies/ESM/version пакета и коммит tarball в vendor
  (сам `.tgz` не сканируется как исходник), по-прежнему ловит React/JSX вне
  разрешённой зоны (включая соседний `frontend/agent-builder-editor-evil/`).
- **CI.** `.github/workflows/agent-builder-frontend.yml`: path-фильтры включают
  `frontend/agent-builder-editor/**`; job `frontend` получает шаги пакета
  (`npm ci`, lint, typecheck, test, build в `frontend/agent-builder-editor/`)
  перед шагами хоста; Django-шагов нет.
- **Доки.** `AGENTS.md` 1.8, этот ADR, `docs/ARCHITECTURE.md` (1.93),
  `frontend/agent-builder-editor/README.md`, `agent_builder/README.md`,
  `docs/PROGRESS.md` (запись о волне 2.4A). `MASTER_SPEC_4.0.md` не менялся.

## Ссылки

- `openspec/changes/visual-agent-builder/design.md` (решение 4, риски)
- `openspec/changes/visual-agent-builder/proposal.md`
- `agent_builder/README.md`
