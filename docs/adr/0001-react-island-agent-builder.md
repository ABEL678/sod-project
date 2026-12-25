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

## Границы

- **Остров:** `frontend/agent-builder/` — исходники React + TypeScript + Vite,
  холст на `@xyflow/react` (React Flow), состояние графа — reducer-хранилище с
  историей снимков (без глобального Redux).
- **Собранные ассеты:** `static/agent_builder/` — хешированные JS/CSS и
  `manifest.json` Vite (`base: '/static/agent_builder/'`); читаются Django-тегом
  `vite_asset`.
- **Остальной UI СОД:** Bootstrap 5 + HTMX/ванильный JS без SPA; глобального
  SPA-роутера нет. Списки графов и запусков, детали — обычные Django-шаблоны +
  HTMX; редактор и воспроизведение трассы — React-остров.
- **Запрет импорта React вне острова:** `react`, `react-dom`, `@xyflow/react`,
  JSX/TSX-файлы и любые React-зависимости не допускаются вне
  `frontend/agent-builder/` (ни в `static/js/`, ни в шаблонах, ни в других
  фронтенд-каталогах). Контроль — тест-страж (волна 7, шаг 7.17).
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

## Ссылки

- `openspec/changes/visual-agent-builder/design.md` (решение 4, риски)
- `openspec/changes/visual-agent-builder/proposal.md`
- `agent_builder/README.md`
