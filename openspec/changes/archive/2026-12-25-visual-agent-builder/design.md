# Design: визуальный конструктор ИИ-агентов в sod-project

## Context

Целевой репозиторий: `https://github.com/ABEL678/sod-project/` — внутренняя СОД проектной организации. Стек: Python 3.14, Django 6.1, PostgreSQL (единственное хранилище), Bootstrap 5 + ванильный JS + HTMX, DRF, Celery/Redis (в ИИ-контуре). Архитектура — модульный монолит с «гексагон лайт»: чистая доменная логика в `domain/`, порты и адаптеры, тонкие views/API, файл ≤ 800 строк, тесты `python manage.py test <приложение> --parallel 4`.

Что уже есть и переиспользуется:
- `ai_checks` — ИИ-контур: порт `LLMProvider` (`complete(messages, *, model=None, json_mode=False) -> LLMResponse` с `text`, `model`, `prompt_tokens`, `completion_tokens`, `latency_ms`), фабрика `get_llm_provider(model=None, company=None)`, настройки компании `CompanyAISettings` (`gigachat` / `openai_compatible`), `StubLLMProvider` без ключа, `LLMCallLog`, `net_guard` (https, allowlist, DNS, запрет непубличных адресов), шифрование секретов (`ai_checks/domain/crypto.py`).
- `storage` — `Company`, `UserProfile` (роль, компания), `Project`, шаблон `storage/base.html`, дашборд.
- `sod_core` — настройки, URL, Celery (`sod_core/celery.py`).
- Существующие ограничения: новые Python-зависимости — только по согласованию; интерфейс СОД — Bootstrap 5 + ванильный JS + HTMX, без SPA; Celery/Redis разрешены в ИИ-контуре; тексты промптов и ответов LLM в БД не хранятся.
- Принято осознанное исключение из правила «без React/Vue»: React используется только для изолированного острова редактора графов `frontend/agent-builder/`. Исключение фиксируется в `AGENTS.md`/README и ADR; остальной интерфейс СОД остаётся серверным.

Требования к поведению — в `specs/*/spec.md`, мотивация — в `proposal.md`.

## Goals / Non-Goals

**Goals:**
- Встроить конструктор в существующий Django-проект: один бэкенд, одна PostgreSQL, без отдельного SPA-деплоя и без Node в продакшен-рантайме.
- Дать полноценный node-editor на React Flow как изолированный остров в Django-шаблоне, сохранив серверную авторизацию, роли и CSRF.
- Сохранить единый контракт графа (JSONB) между редактором, валидатором, интерпретатором и трассой.
- Использовать существующие права, компании, LLM-порт, шифрование и сетевую защиту СОД.
- Получить надёжный минимальный рантайм: лимиты, таймауты, ретраи, отмену, паузу к человеку, ограждения и аудит.

**Non-Goals:**
- Новые Python-пакеты (включая LangGraph).
- Отдельный микросервис, отдельный SPA-деплой, SQLite, Node в продакшен-рантайме.
- Переход остального интерфейса СОД на React.
- Внешние API-токены `external_api` для управления графами.
- Совместное редактирование, маркетплейс узлов, исполнение пользовательского кода.
- Хранение текстов промптов и ответов LLM в трассах.

## Decisions

### 1. Новое Django-приложение `agent_builder`
Приложение регистрируется в `INSTALLED_APPS` и `sod_core/urls.py`; UI — `/agent-builder/…`, внутренний JSON API — `/agent-builder/api/…`. Зависимости направлены вниз: `agent_builder` импортирует `ai_checks` (порт LLM, `net_guard`) и `storage` (Company, Project), но не наоборот; в `ai_checks` добавляется только новый пункт `purpose` в `LLMCallLog` (миграция).
- Альтернатива: расширять `ai_checks` — смешает RAG/проверки и конструктор, `views.py` уже у предела 800 строк.
- Альтернатива: отдельный сервис FastAPI — отвергнута: вторая БД, второй фронтенд и обход правил проекта.

### 2. Модели PostgreSQL
- `AgentGraph`: `company` FK (обязателен, tenant), `project` FK (nullable), `name`, `description`, `mode`, `created_by`, `updated_at`.
- `AgentGraphVersion`: `graph` FK, `version` (int), `graph_json` JSONField, `created_by`, `created_at`; уникальность `(graph, version)`.
- `AgentRun`: `graph_version` FK, `company` FK, `project` FK (nullable), `status`, `input` JSONField, `output` JSONField, `state` JSONField (чекпоинт), `error_code`, `error_message`, `cancel_requested`, `tokens_in`, `tokens_out`, `cost_estimate`, `started_at`, `finished_at`, `created_by`, `heartbeat_at`.
- `AgentRunEvent`: `run` FK, `seq` int, `type`, `payload` JSONField, `created_at`; уникальность `(run, seq)`.
- `AgentTraceSpan`: `run` FK, `parent` self-FK, `node_id`, `kind` (`node|llm|tool|guardrail|human`), `name`, `status`, `started_at`, `ended_at`, `duration_ms`, `model`, `tokens_in`, `tokens_out`, `meta` JSONField (только безопасные метаданные).
- `AgentAuditLog`: `company` FK, `run` FK (nullable), `actor` FK (nullable), `action`, `details` JSONField, `created_at`.
- `AgentGraphVersion.graph_json` — канонический граф `schema_version: 1`. Индексы: `(company, updated_at)`, `(run, seq)`, `(run, started_at)`.
- Секреты в графе и трассах запрещены: ключи — только в `CompanyAISettings` (Fernet).

### 3. Доменная модель и валидация
`agent_builder/domain/` без импортов Django на верхнем уровне (как `ai_checks/domain/ai_settings.py`): `graph_schema.py` (dataclass-описание узлов/рёбер, нормализация, лимиты по умолчанию), `validation.py` (правила и коды замечаний), `runtime.py` (интерпретатор), `guardrails.py`, `tools.py` (порт инструмента). Публичный API — реэкспорт в `agent_builder/domain/services/__init__.py`. Правила валидации одинаковы для фронта и сервера: сервер — источник истины, клиент получает те же коды через `POST /agent-builder/api/validate/`.
- Альтернатива: JSON Schema-библиотека — новая зависимость; вместо неё строгие dataclass-проверки и явные коды.

### 4. Редактор: React Flow-остров внутри Django
Фронтенд-подпроект `frontend/agent-builder/`: React + TypeScript + Vite, холст на `@xyflow/react`, состояние графа — reducer-хранилище с историей снимков (до 50 шагов), без глобального Redux. Сборка Vite (`base: '/static/agent_builder/'`, `manifest.json`) кладёт хешированные JS/CSS в `static/agent_builder/`; Django-тег `vite_asset` читает манифест и подключает entry. Страница `agent_builder/templates/agent_builder/editor.html` наследует `storage/base.html` и содержит только контейнер монтирования (`#agent-builder-root`), данные графа/URL API/CSRF-токен передаются через `data-*` или JSON-скрипт. React-остров рендерит холст, палитру, инспектор и панель трассы в пределах основной области; стили — Bootstrap 5 + дизайн-токены СОД.
- Кастомные узлы: `StartNode`, `LLMNode`, `ToolNode`, `RouterNode`, `MemoryNode`, `GuardrailNode`, `HumanNode`, `EndNode`; порты входа/выхода, условные рёбра с метками. Для `multi-agent` узлы-агенты и handoff-порты показываются группами (`parentId`/subflow-контейнеры) на том же холсте.
- Авторизация: fetch к `/agent-builder/api/` с той же сессией Django и заголовком `X-CSRFToken`; DRF SessionAuthentication. Токены не хранятся в `localStorage`. В dev-режиме Vite проксирует `/agent-builder/` и `/static/` на Django, чтобы cookies оставались same-origin.
- Другие страницы (список графов, список запусков) — обычные Django-шаблоны + HTMX; редактор и детальный просмотр трассы/воспроизведение — React-остров. Никакого глобального SPA-роутера.
- Граница контракта: TypeScript-типы `GraphJson` в `frontend/agent-builder/src/types/` синхронизируются с доменной схемой через общие JSON-примеры и контрактные тесты; серверная валидация — источник истины, клиент подсвечивает ошибки по тем же кодам.
- Альтернатива: Drawflow/чистый JS — проще в старте, но слабее в группах, переподключении связей, кастомных портах и больших графах; отвергнуто, так как конструктор — центральный инструмент мультиагентного института.
- Альтернатива: отдельное React-SPA — отвергнуто: отдельный деплой, CORS/авторизация, дублирование навигации и лишняя инфраструктура.
- Правило проекта «без React/Vue» меняется только для `frontend/agent-builder/` (ADR + правка `AGENTS.md`/README); в CI для сборки и тестов фронтенда создаётся отдельный workflow `.github/workflows/agent-builder-frontend.yml` (решение владельца, шаг 1.9), существующий `tests.yml` не изменяется.
- Новый UI-префикс `/agent-builder/` добавляется в `static/js/sw-bypass-list.js` перегенерацией `scripts/build_design_tokens.py` (если маршрут попадает под SW-кэш).

### 5. API: Django + DRF, сессионная авторизация
Внутренний API (`agent_builder/api/`) — `APIView`/сериализаторы DRF с `SessionAuthentication` и CSRF; все вьюхи `@login_required`; аноним → 401/302, чужая компания → 404. Эндпоинты: графы (CRUD, список), версии, `validate`, `import`/`export`, `runs` (создать, список, детали, `cancel`, `resume`), `runs/<id>/events/?after_seq=N`, `runs/<id>/trace`, `replay`. Бизнес-логика — в сервисах, API только валидирует вход и вызывает сервис.
- `external_api` (токены для ГИП-Ассистента) не затрагивается: управление графами — только из UI СОД.
- Ошибки — JSON `{code, message, issues[]}`; коды замечаний валидации совпадают с доменными.

### 6. Права и изоляция компаний
Компания берётся только из `request.user.userprofile.company`; `company_id` из запроса игнорируется. Создание/редактирование/удаление/запуск/остановка/решение HITL — роли `admin` и `gip` своей компании; `developer`, `viewer`, `manager`, `normocontrol`, `checker` — только чтение графов и трасс своей компании; `contractor` — нет доступа; суперпользователь без профиля компании — нет доступа к графам (как в `ai_settings`). Все выборки фильтруются по `company`; чужой `id` → 404. Если граф привязан к проекту, доступ к проекту проверяется существующими правилами `storage`.
- Альтернатива: новая система permissions — избыточно, в проекте уже есть ролевая модель профиля.

### 7. Исполнение: собственный интерпретатор + Celery
- `POST /runs/` создаёт `AgentRun(status='queued')` и после `transaction.on_commit` ставит задачу Celery `agent_builder.tasks.execute_run(run_id)` (существующие Redis/воркер ИИ-контура; новая очередь не обязательна).
- `domain/runtime.py` — конечный автомат: загружает `graph_json`, проверяет, выполняет узлы по режиму, сохраняет `state` после каждого шага (чекпоинт в `AgentRun.state`), пишет `AgentRunEvent` и `AgentTraceSpan`. Состояние — обычный dict: `vars`, `messages`, `current_node`, `steps`, `handoffs`, `budgets`, `tool_results`.
- Режимы: `workflow` — переходы по рёбрам и условиям `router`; `agent` — цикл «думай → действуй → наблюдай» со structured output (`json_mode=True`) и лимитом `max_steps`; `multi-agent` — handoff только по объявленным портам и лимит `max_handoffs`.
- Инструменты: реестр в `agent_builder/adapters/tools/` (порт `Tool`): `http_request` (httpx, `net_guard.ensure_url_allowed` перед вызовом, allowlist доменов), `search_project_documents` (через существующий RAG/поиск СОД, если доступен), `calculator`. Таймаут — httpx timeout; ретраи — только для `idempotent: true` и транзиентных ошибок; неидемпотентные не повторяются. Результат инструмента — недоверенные данные.
- Бюджеты: `max_tokens`, `timeout_ms`, `max_cost`, `max_steps`; перед каждым шагом проверяются лимит времени и `cancel_requested` из БД (кооперативная отмена), добавляются токены из `LLMResponse`.
- LLM: фабрика `get_llm_provider(company=run.company)`; пустой `model` узла — модель компании/системы; ошибка конфигурации (`AIProviderConfigError` и аналоги) → `failed` с кодом `ai_config_error`; вызов логируется в `LLMCallLog` с новым `purpose='agent_builder'` (только метаданные, без текстов). `StubLLMProvider` используется в тестах и при отсутствии ключа — как в `ai_checks`.
- HITL: узел `human-in-the-loop` пишет `paused_human`, сохраняет состояние и завершает Celery-задачу; `POST /runs/<id>/resume/` применяет решение (approve/reject/edit), обновляет состояние и ставит новую задачу с того же шага. Ожидание ограничено `approval_timeout_ms` (проверяется периодической Celery-beat задачей и при возобновлении); после таймаута — `failed`/`human_timeout`.
- Восстановление после сбоя воркера: у `running` есть `heartbeat_at`; задача-сторож (Celery-beat, раз в минуту) помечает зависшие запуски `failed`/`worker_lost`, `paused_human` не трогает.
- Альтернатива: LangGraph — новая зависимость (запрещено без согласования) и лишний слой; интерпретатор проще встраивается в домен и тесты.
- Альтернатива: синхронное выполнение во вьюхе — блокирует gunicorn-воркер (лимит синхронного вызова < 30 с), не подходит для долгих агентов.

### 8. Ограждения
`domain/guardrails.py`: проверки входа (длина, regex-фильтры, эвристики инъекций), выхода LLM/инструмента (запрещённые паттерны, allowlist инструментов), обязательность `guardrail`/`human-in-the-loop` перед `dangerous`-инструментами (валидация). Срабатывание → `guardrail_blocked`, запись в `AgentAuditLog` и трассу; downstream не вызывается. Секреты в `meta` и событиях маскируются (`Authorization`, `api_key`, Fernet-токены `gAAAA…`).

### 9. События и наблюдаемость
- `AgentRunEvent` с `seq` (выделяется под `select_for_update` строки запуска или отдельным счётчиком; уникальность `(run, seq)`). Клиент опрашивает `GET /agent-builder/api/runs/<id>/events/?after_seq=N` каждые 1–2 с (fetch или HTMX `hx-trigger="every 1s"`), получает порцию событий и обновляет подсветку узла/панель трассы. Переподключение — просто следующий опрос с последним `seq`; SSE не требуется.
- Трасса: `AgentTraceSpan` для узлов, LLM-вызовов и инструментов; длительность, статус, модель, токены. Тексты промптов и ответов LLM НЕ сохраняются (правило приватности СОД); для инструментов — маскированные аргументы/результат с ограничением длины.
- Стоимость: считается только если в настройках/конфигурации есть цена модели; иначе показываются токены без оценки (не `0`).
- Ретеншн: Celery-beat задача раз в сутки удаляет `AgentRunEvent`/`AgentTraceSpan` старше `AGENT_BUILDER_TRACE_RETENTION_DAYS` (по умолчанию 30); `AgentRun` остаётся с пометкой.
- Воспроизведение читает сохранённые события/спаны и не обращается к LLM/инструментам.

### 10. Тестирование и проверки
- Доменные тесты: валидация (все коды), интерпретатор режимов, лимиты, ретраи, guardrails, маскирование — без БД и сети.
- Django-тесты: модели/миграции, API (права, изоляция компаний, 409/422, события, resume/cancel), HITL после перезапуска (пересоздание задачи), шаблоны/тег `vite_asset`.
- Frontend-тесты: TypeScript `npm run typecheck`, Vitest + React Testing Library для состояния графа, undo/redo, валидации связей, инспектора и панели запуска; Playwright — 2–3 критических E2E-сценария (создание узлов и связи, запуск шаблона с подсветкой узла, HITL-одобрение) против Django test-server.
- Fake LLM: `StubLLMProvider` или подмена фабрики; сеть — через `moto`/mock httpx, DNS — как в `ai_checks`.
- Golden set: management-команда или тестовый модуль с 10–15 сценариями (вход → ожидаемые вызовы инструментов → итог), проверка траектории; опциональный LLM-judge — только при наличии ключа, в CI не обязателен.
- Локальный прогон только затронутого приложения: `.venv\Scripts\python.exe manage.py test agent_builder --parallel 4 --verbosity=1`; `manage.py check`; `makemigrations --check`; для фронтенда — `npm ci && npm run typecheck && npm test && npm run build` в `frontend/agent-builder/`.
- CI: отдельный workflow `.github/workflows/agent-builder-frontend.yml` с шагами Node (кэш npm, `npm ci`, `typecheck`, тесты, сборка фронтенда) без запуска полного Django-suite (решение владельца, шаг 1.9); `tests.yml` не изменяется; артефакт сборки используется для `collectstatic`.
- Синхронные доки: `docs/ARCHITECTURE.md` (новые модели/приложение), `docs/PROGRESS.md` (запись о шаге), `docs/MASTER_SPEC_4.0.md` (пакет работ), ADR по React-острову; отчёт аудита — по регламенту проекта.

## Risks / Trade-offs

- [Конфликт лимита 800 строк в больших модулях] → делить `domain/` и `api/` по тематическим модулям с реэкспортом, как `storage/domain/services/`, и проверять `wc -l` при ревью.
- [Импорт Django в домен] → тест-страж по AST на импорты верхнего уровня (образец — `ai_checks/tests/test_embedding_space.py`).
- [Долгий LLM/инструмент блокирует Celery-воркер] → таймауты httpx/LLM, `soft_time_limit` задачи, отдельная очередь при необходимости; отмена кооперативная между шагами.
- [Потеря/дублирование событий при параллельной записи] → `select_for_update` на строке запуска при инкременте `seq`, уникальное ограничение `(run, seq)`, запись события и спана в одной транзакции шага.
- [Утечка секретов или текстов промптов в трассы] → запрет хранения текстов LLM, маскирование до записи, тест по `reserved`-полям и `meta`.
- [Node-сборка усложняет деплой и CI] → Node зафиксирован версией (`.nvmrc`/`engines`), `package-lock.json` в репозитории, сборка только на этапе CI/деплоя, готовые ассеты в `static/agent_builder/`; продакшен Node не требует.
- [Рассогласование TS-типов графа и Django-схемы] → общие JSON-примеры, контрактные тесты «экспорт → импорт → запуск», отдельный тест соответствия полей `GraphJson` и доменной схемы.
- [Ошибки авторизации/CSRF в острове] → same-origin fetch, `X-CSRFToken` из Django-шаблона, DRF SessionAuthentication, тесты на 401/403/404; токены не в `localStorage`.
- [Правило «без React/Vue» размоется на весь проект] → ADR и явная граница: React только в `frontend/agent-builder/`; ревью и тест-страж на отсутствие React-зависимостей вне подпроекта.
- [Размер бандла и скорость загрузки холста] → code-splitting острова, ленивая загрузка панели трассы/инспектора, бюджет бандла в CI, React Flow `onlyRenderVisibleElements` для больших графов.
- [Права ролей не совпадут с ожиданиями] → роли и компания берутся из `UserProfile`; ограничения admin/gip для записи зафиксированы в спецификации и тестах.
- [Новая миграция `LLMCallLog.purpose` может задеть ИИ-контур] → добавляется только choice-значение, существующие вызовы не меняются; миграция проверяется на `test_*`-БД, dev-база `sod` не трогается.
- [Внешний `http_request` как SSRF-вектор] → `net_guard.ensure_url_allowed` перед каждым вызовом, `follow_redirects=False`, allowlist доменов, запрет непубличных адресов.

## Open Questions

- Нужно ли ограничивать набор инструментов на уровне компании (сейчас реестр общий, включается флагом узла) — можно решить после MVP.
- Нужны ли шаблоны графов, привязанные к проекту/компании, или достаточно глобальных — уточняется при внедрении.
