# agent_builder — конструктор ИИ-агентов

Django-приложение в составе `sod-project`: визуальный конструктор графов
ИИ-агентов (холст на React Flow), их валидация, исполнение и наблюдаемость.
Спецификация изменения — `openspec/changes/visual-agent-builder/`
(`proposal.md`, `design.md`, `tasks.md`, `specs/*/spec.md`).

## Границы приложения

Входит:

- модели графов и версий, запусков, событий, трасс и аудита (волна 2);
- доменная модель графа, валидатор, интерпретатор, ограждения — `domain/`
  (чистый домен: без импортов Django на верхнем уровне);
- порты и адаптеры внешнего мира (LLM, инструменты, сеть) — `ports/`, `adapters/`;
- внутренний JSON API под `/agent-builder/api/` — `api/` (тонкие вьюхи,
  бизнес-логика — в `domain/`);
- типы Django-контракта между островом и шаблонами — `templatetags/`;
- шаблоны страниц СОД — `templates/agent_builder/` (наследуют `storage/base.html`).

Не входит:

- перевод остального интерфейса СОД на SPA: Bootstrap 5 + HTMX/ванильный JS
  остаётся нормой, React разрешён только в острове `frontend/agent-builder/`
  (см. ADR `docs/adr/0001-react-island-agent-builder.md`);
- управление графами через `external_api` (токены ГИП-Ассистента);
- Node в продакшен-рантайме: он нужен только на этапе сборки острова/CI;
- новые Python-зависимости (в том числе LangGraph) — без согласования.

## Зависимости

Зависимости направлены вниз: `agent_builder` → `ai_checks`, `storage`;
обратной зависимости нет (design.md, решение 1).

- `ai_checks`: порт `LLMProvider`, фабрика `get_llm_provider(company=...)`,
  `LLMResponse`, `LLMCallLog`, `CompanyAISettings`, `adapters.net_guard`
  (сетевая защита внешних HTTP-инструментов). В `ai_checks` добавляется
  только новое значение `purpose='agent_builder'` в `LLMCallLog` (волна 2).
- `storage`: `Company`, `UserProfile` (роль, компания), `Project`, шаблон
  `storage/base.html`.
- `sod_core`: настройки, URL (`/agent-builder/`), Celery/Redis ИИ-контура.

## Тесты и проверки

Команды выполняются из корня `sod-project` интерпретатором `.venv`
(`ModuleNotFoundError` на пакете из `requirements.txt` — признак неверного
интерпретатора). Тесты используют только `test_*`-базы; dev-база `sod`
не затрагивается.

```powershell
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.venv\Scripts\python.exe manage.py test agent_builder --parallel 4 --verbosity=1
```

Полный и серийные прогоны тестов запрещены (AGENTS.md, п. 4) — локально
запускаются только затронутые приложения.

Точечные проверки затронутого `storage` (навигация/sw-bypass):

```powershell
.venv\Scripts\python.exe manage.py test storage.tests.test_td3_js_critical storage.tests.test_views storage.tests.test_feedback_ui --parallel 4 --verbosity=1
```

Фронтенд острова (из `frontend/agent-builder/`, Node >= 24):

```powershell
npm ci
npm run lint        # ESLint (flat config)
npm run typecheck   # tsc --noEmit
npm test            # Vitest + React Testing Library (jsdom)
npm run build       # Vite → static/agent_builder/
npm run size        # бюджет бандла gzip: JS <= 250 KiB, CSS <= 50 KiB
npm run test:e2e    # Playwright (chromium, Vite-стенд + замоканный API)
```

Статику после сборки проверяет `manage.py collectstatic --dry-run --noinput`
(должны быть видны `static/agent_builder/manifest.json` и `assets/index-*.js|css`).
CI: `.github/workflows/agent-builder-frontend.yml` (Node 24: `npm ci`, lint,
typecheck, test, build, size, проверка манифеста, Playwright); `tests.yml` не
меняется, Django-шагов и полного Django-suite в этом workflow нет. На GitHub
Actions workflow ещё не запускался (пуша нет) — локальное воспроизведение зелёное.

## Сборка фронтенда

React-остров (`frontend/agent-builder/`) собирается Node.js/npm **только на
этапе сборки или в CI**; в продакшен-рантайме (gunicorn/Django) Node не нужен.
Требования: Node.js >= 24 (`frontend/agent-builder/.nvmrc`), npm из поставки
Node, версии зависимостей — из `package-lock.json`.

```powershell
cd frontend\agent-builder
npm ci
npm run build
```

Сборка (`vite build`, `base: '/static/agent_builder/'`) кладёт хешированные
JS/CSS и `manifest.json` в `static/agent_builder/`. Это сгенерированные
артефакты: они в `.gitignore` (`static/agent_builder/`,
`frontend/agent-builder/node_modules/`) и в git не коммитятся. Затем из корня
проекта:

```powershell
.venv\Scripts\python.exe manage.py collectstatic --noinput
```

`collectstatic` копирует `static/agent_builder/` (включая `manifest.json`) в
`STATIC_ROOT` (`staticfiles/`), откуда статику раздаёт nginx. Шаблонный тег
`{% vite_asset %}` (`agent_builder/templatetags/agent_builder_tags.py`) читает
манифест и подключает entry JS (`index.html`) как
`<script type="module" src="/static/agent_builder/...">` и перечисленные в
`css` файлы как `<link rel="stylesheet">`. Если сборки нет или манифест
повреждён, тег выбрасывает `ViteAssetError` с подсказкой «Сборка фронтенда не
найдена: выполните `npm ci && npm run build` в frontend/agent-builder».

- Путь к манифесту по умолчанию — `<BASE_DIR>/static/agent_builder/manifest.json`;
  подменяется настройкой Django `AGENT_BUILDER_VITE_MANIFEST` (используется в
  тестах). Префикс URL берётся из `STATIC_URL`.
- Проверка, что прод-процессу Node не нужен: `deploy/gunicorn.service`
  запускает только `.venv/bin/gunicorn` с `sod_core.wsgi:application` (в unit
  нет `node`/`npm`); `collectstatic`, `manage.py` и тесты тега работают в
  Python-окружении, тесты используют фикстуру манифеста
  `agent_builder/tests/fixtures/manifest.json` и от собранных ассетов не
  зависят. После `collectstatic` проверьте, что
  `staticfiles/agent_builder/manifest.json` на месте, — статику раздаёт nginx
  без участия Node.
- Процесс деплоя (Ubuntu VPS) — `deploy/DEPLOY.md`, раздел «7а. Сборка
  фронтенда конструктора ИИ-агентов (`agent_builder`)».

## Доменная модель графа (волна 3)

Чистый домен (только stdlib; без импортов Django, БД и сети — страж
`agent_builder/tests/test_domain_boundary.py`):

- `agent_builder/domain/graph_schema.py` — каноническая схема `schema_version: 1`
  (`id`, `name`, `mode`, `nodes`, `edges`, `settings`; типы узлов `start`, `llm`,
  `tool`, `router`, `memory`, `guardrail`, `human-in-the-loop`, `end`; режимы
  `workflow`, `agent`, `multi-agent`), лимиты и значения по умолчанию
  (`max_steps=20`, `max_tokens=100000`, `timeout_ms=60000`, `retries=1`,
  `max_handoffs=5`, `max_cost=null`, `stop_rule=null`), `parse_graph()` (разбор
  формы без дефолтов), `normalize_graph()` (дефолты, приведение типов; узел
  наследует эффективное значение графа, явное значение узла — переопределяет),
  `resolve_limits(graph, node_id)`, `GraphSchemaError` (`code`, `message`,
  `path`, `node_id`, `edge_id`). Полный контракт `data` узлов каждого типа и
  `settings` — в docstring модуля `graph_schema.py`.
- `agent_builder/domain/validation/` — `validate_graph(graph_json, *,
  token_budget=DEFAULT_TOKEN_BUDGET)` (100 000 токенов по умолчанию — предел
  запуска; передаётся параметром, без Django settings). Возвращает
  `ValidationResult`: `is_valid` (нет ошибок), `errors`, `warnings`, `issues`,
  `to_dict()` → `{"is_valid": bool, "issues": [...]}`. Замечание
  `ValidationIssue` — `{severity: "error"|"warning", code, message, node_id,
  path}`; опционально `edge_id` (для `duplicate_edge`/`edge_unknown_node`) и
  `nodes` (список узлов цикла для `unbounded_cycle`).
- `agent_builder/domain/services/__init__.py` — публичный API домена
  (реэкспорт; он же в `agent_builder/domain/__init__.py`).

Валидатор проверяет ИСХОДНЫЙ граф (до `normalize_graph()`): отсутствие лимита —
предупреждение `missing_limit`, а не ошибка; нормализация затем подставляет
безопасные значения по умолчанию.

Коды замечаний (`ISSUE_CODES`):

- ошибки (блокируют запуск): `invalid_json`, `invalid_graph`,
  `unsupported_schema_version`, `unknown_node_type`, `unknown_mode`,
  `duplicate_node_id`, `invalid_edge`, `missing_start`, `multiple_start`,
  `missing_end`, `unreachable_node`, `edge_unknown_node`, `duplicate_edge`,
  `unbounded_cycle`, `missing_required_field`, `invalid_field`, `invalid_limit`,
  `secret_in_graph`, `missing_guardrail`, `invalid_handoff`;
- предупреждения (не блокируют): `missing_limit`, `token_budget_exceeded`
  (сумма `max_tokens` llm-узлов превышает `token_budget`).

Правила кратко: ровно один `start`; достижимый `end` (`missing_end` — нет узла
или ни один не достижим); рёбра только на существующие узлы; дубль ребра —
совпадение `(source, target, condition)`; недостижимые узлы —
`unreachable_node`; цикл допустим только при `max_steps > 0` или непустом
`stop_rule` в `data` одного из узлов цикла, иначе `unbounded_cycle` (в `nodes`
— узлы цикла); обязательные поля: `llm` — `model`, `prompt` (в режиме `agent`
ещё `tools`-список, в `multi-agent` — `handoffs`-список портов), `tool` —
`tool_name`, `input_schema`, флаги `dangerous`/`requires_approval`/`idempotent`
(boolean), `router` — условие на исходящем ребре или `data.conditions`,
`guardrail` — `data.rule` или `data.rules`, `memory` — `key`,
`human-in-the-loop` — `message`; лимиты `max_tokens`/`timeout_ms`/`max_steps`/
`retries`/`max_handoffs`/`max_cost` — положительные числа; секреты — поля
`api_key`/`token`/`password`/`secret`/… со значением и значения-токены
(`Bearer …`, `gAAAA…`, `sk-…`, JWT) запрещены (`secret_in_graph`; допустимы
пустые значения и ссылки `$VAR`/`${VAR}`/`env:VAR`); `dangerous`/
`requires_approval` tool обязан быть отрезан от `start` узлом `guardrail` или
`human-in-the-loop` (`missing_guardrail`).

## Ветка и процесс

- Рабочая ветка волны — `feat/agent-builder` от `fdc0c3e`
  (`feat/mpi-p3-integrated`); коммиты — по шагам `tasks.md`, только явные
  пути, чужие untracked-файлы не добавляются.
- Пуш, merge, rebase и amend опубликованного — только по явному
  подтверждению владельца (HARNESS_RULES.md, п. 4–5).
- Шаг без синхронных документов (`docs/PROGRESS.md`,
  `docs/MASTER_SPEC_4.0.md`, `docs/ARCHITECTURE.md` при изменении моделей)
  не считается завершённым.

## Инструменты (волна 4A)

Порт — `agent_builder/ports/tool.py` (чистый, только stdlib): `Tool`
(`name`, `description`, `input_schema`, `idempotent`, `dangerous`,
`requires_approval`, `timeout_ms`; `call(arguments, *, timeout_ms=None) ->
ToolResult`), `ToolResult` (`ok`, `output`, `error_code`, `error_message`,
`duration_ms`, `attempts`; `success()`/`failure()`/`to_dict()`),
`validate_arguments(schema, arguments)` и `ToolArgumentError` (`path`,
`message`). Политика валидации: поддерживается подмножество JSON Schema
(`type` object/string/number/integer/boolean/array/null, `properties`,
`required`, `enum`, `minimum`/`maximum`, `minLength`/`maxLength`, `items`,
`minItems`/`maxItems`); **неизвестные поля запрещены по умолчанию**
(`additionalProperties` не указан = `false`; `true` — разрешены;
схема-словарь — значение проверяется по этой схеме). Адаптеры возвращают
ошибки как `ToolResult(ok=False)`, исключения наружу не поднимаются;
ретраи — забота рантайма (волна 5), адаптер отдаёт `attempts=1`.

Реестр — `agent_builder/adapters/tools/registry.py`:
`BUILTIN_TOOL_NAMES = ('calculator', 'search_project_documents',
'http_request')`, `ToolRegistry` (`register`/`get`/`require`/`names`/
`specs`), `build_default_tools(project_id=..., company_id=..., user=...,
extra_tools=())`, `get_tool(name, ...)`. Контекст company/project/user
передаётся только в `search_project_documents`.

Встроенные инструменты (`agent_builder/adapters/tools/`):

- `http_request` (`http_request.py`) — `httpx.Client` с
  `follow_redirects=False`; перед КАЖДЫМ вызовом: allowlist доменов
  `settings.AGENT_BUILDER_HTTP_ALLOWED_DOMAINS` (список строк; элемент
  `example.com` — точное совпадение, `*.example.com` — любой поддомен;
  **пустой список = отказ всем**, по умолчанию пусто) и
  `ai_checks.adapters.net_guard.ensure_url_allowed(url)` (только https,
  публичные адреса, без userinfo/query/fragment; URL с query/fragment
  поэтому отклоняется, как и у LLM-провайдеров). Аргументы: `url`,
  `method` (GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS), `headers`, `body`
  (строка) или `json` (взаимоисключающие), `timeout_ms`. Таймаут:
  `timeout_ms` узла/вызова > `arguments.timeout_ms` >
  `settings.AGENT_BUILDER_HTTP_TIMEOUT_MS` (по умолчанию 15000 мс).
  Ответ длиннее `settings.AGENT_BUILDER_HTTP_MAX_RESPONSE_BYTES`
  (262144) обрезается (`truncated=true`). `output = {status_code,
  headers, body, truncated, url, method}`; статус >= 400 — `http_error`.
  Флаги: `dangerous=True`, `idempotent=False`. Переменные окружения:
  `AGENT_BUILDER_HTTP_ALLOWED_DOMAINS` (через запятую),
  `AGENT_BUILDER_HTTP_TIMEOUT_MS`, `AGENT_BUILDER_HTTP_MAX_RESPONSE_BYTES`.
- `calculator` (`calculator.py`) — безопасный вычислитель на `ast` (без
  eval/exec): числа, `+ - * / // % **`, унарный минус, скобки, `pi`/`e`/
  `tau`, функции `math` из белого списка (`sqrt, sin, cos, tan, asin,
  acos, atan, atan2, exp, log, log10, log2, floor, ceil, fabs, hypot,
  radians, degrees`). Аргумент `{"expression": str}` (<= 500 симв.);
  `output = {expression, value}`. Ограничения: |показатель| <= 1000,
  прогноз переполнения, float |x| <= 1e300, int <= 1024 бит.
  `idempotent=True`, `dangerous=False`.
- `search_project_documents` (`search_project_documents.py`) — вызывает
  существующий `ai_checks.domain.services.rag_answer(question=...,
  project_id=..., company_id=..., user=..., top_k=...)` (эмбеддинг →
  векторный поиск по ProjectDocumentChunk/InternalChunk → ответ LLM с
  цитатами). Аргументы: `query` (1..1000), `limit` (1..20, по умолчанию
  4 → `top_k`); компания/проект — только из контекста конструктора.
  `output = {answer, sources}` (формат sources — как у rag_answer).
  Недоступность (`ImportError`, `NotImplementedError`,
  `AIProviderConfigError`, `AISecretKeyError`) → `tool_unavailable`;
  прочие сбои → `tool_error`. `idempotent=True`, `dangerous=False`.

Коды ошибок (`agent_builder/ports/tool.py`): `invalid_arguments`,
`url_not_allowed`, `timeout`, `network_error`, `http_error`,
`tool_unavailable`, `tool_error`, `invalid_expression`,
`division_by_zero`, `value_too_large`, `calculation_error`. Код ошибки
инструмента рантайм (волна 5) отдаёт в граф как `tool_error`.

Тесты волны 4A: `agent_builder/tests/test_tool_port.py` (28),
`test_tool_http_request.py` (20, `httpx.MockTransport` + подмена DNS, без
сети), `test_tool_calculator.py` (11), `test_tool_search_documents.py`
(12, реальный rag_answer с мок-эмбеддингами/векторами/LLM),
`test_tool_registry.py` (7).

## LLM-адаптер, ограждения и маскирование (волна 4B)

**LLM-адаптер** — `agent_builder/adapters/llm.py` (адаптер: `agent_builder` →
`ai_checks`; домен `ai_checks` не импортирует): `call_llm(messages, *,
company=None, model=None, json_mode=False, user=None, correlation_id='',
provider=None, provider_factory=None) -> LLMCallResult`. Пустая/пробельная
`model` нормализуется в `None` → фабрика `get_llm_provider(model=<...>,
company=<...>)` берёт модель компании/системы; далее
`provider.complete(messages, model=<...>, json_mode=...)`. `LLMCallResult`:
`text`, `model`, `prompt_tokens`, `completion_tokens`, `latency_ms`,
`cost_estimate`, `cost_status`. `provider` — DI для fake/тестов;
`provider_factory` — подмена фабрики. Журнал: `LLMCallLog` пишется через
существующую единую точку `ai_checks.domain.llm_journal.record_call(
purpose=LLMCallLog.Purpose.AGENT_BUILDER, ...)` — только метаданные (провайдер,
модель, токены, latency_ms, статус, `cost_est`/`cost_status` по
`AI_LLM_PRICE_TABLE`, `company_id`, `correlation_id`); тексты сообщений и
ответа не сохраняются нигде. Ошибки: `AIConfigError` (`code='ai_config_error'`)
для `AIProviderConfigError`/`AISecretKeyError`/`UnsafeURL`;
`LLMProviderError` (`code='llm_error'`) для прочих сбоев провайдера/фабрики;
оба — исключения `LLMAdapterError` с атрибутами `code`, `provider`, `model`;
в журнал пишется `status='error'`, `error_message` усечён до 300 символов и
маскирован `mask_secrets`. Рантайм волны 5 переводит запуск в `failed` с
этим кодом. `StubLLMProvider` работает через ту же фабрику (в тестах —
подменой `agent_builder.adapters.llm.get_llm_provider`).

**Ограждения** — `agent_builder/domain/guardrails.py` (чистый домен, stdlib):
`GuardrailRule(kind, max_length, patterns, tools)`,
`GuardrailResult(allowed, rule, reason, code)` (`code='guardrail_blocked'` при
отказе; в результат не попадают исходный текст и совпавший фрагмент),
`rules_from_node(data)`, `check_input(text, rules=None)`,
`check_output(text, rules=None)`, `check_tool_call(tool_name, tool_flags=None,
rules=None, *, allowed_tools=None)`. `rules` — `data` узла `guardrail`
(`dict`), список `GuardrailRule`, строка или список строк. Правила узла:
`rule`/`rules` (имена или regex) + параметры `data`: `max_length`,
`forbidden_patterns` (regex, регистронезависимо), `allowed_tools` (allowlist),
`injection_defense` (bool). Имена правил: `injection_defense` (эвристики
инъекций RU/EN: отмена инструкций, раскрытие системного промпта, `act as`,
смена роли, `you are now`, jailbreak/DAN, служебные токены `<|im_start|>`),
`max_length` (или `max_length:<N>`, по умолчанию 4000), `forbidden_patterns`,
`allowed_tools`; `regex:<шаблон>`/`forbidden:<шаблон>`/`pattern:<шаблон>` и
любая иная непустая строка — regex. `check_tool_call`: для безопасного
инструмента allowlist не применяется; для `dangerous`/`requires_approval`
нужен allowlist (`allowed_tools` и/или правило; несколько — объединение),
иначе `guardrail_blocked` (fail-closed). Некорректная конфигурация (битый
regex, не тот тип, нет параметра) — отказ с `rule='invalid_rule'` и тем же
кодом. Проверки ничего не вызывают (downstream — только при `allowed=True`).
`action='mask'` и `stage` `input`/`output`/`tool` маршрутизирует рантайм
волны 5.

**Маскирование** — `agent_builder/domain/masking.py` (чистый домен, stdlib):
`mask_secrets(value, *, max_length=1000)` рекурсивно по `dict`/`list`/`tuple`/
`str` (типы контейнеров и несекретные значения сохраняются; исходный объект
не меняется): значения полей с чувствительными именами (`authorization`,
`api_key`/`apikey`/`X-Api-Key`, `token`, `access_token`/`refresh_token`,
`password`/`passwd`, `secret`/`client_secret`, `cookie`/`set-cookie`,
`private_key`, `credentials` и т.п. — словарная проверка, счётчики
`tokens_in`/`max_tokens`/`token_count` не маскируются) → `***`; в строках
маскируются `Bearer <...>`, `Basic <base64>`, `gAAAA…`, `sk-…`, JWT `eyJ…`,
фрагменты `api_key=...`/`"password": "..."`/`Authorization: ...`; строки
длиннее `max_length` усекаются с маркером `…[truncated N chars]`
(`max_length=None` — без лимита). `mask_headers(headers)` — то же для
HTTP-заголовков. `truncate_text`, `is_sensitive_key`, `MASK='***'`,
`DEFAULT_MAX_LENGTH=1000`. Рантайм волны 5 пишет `AgentTraceSpan.meta`,
`AgentRunEvent.payload`, `AgentAuditLog.details` только через
`mask_secrets`/`mask_headers`; API-уровень проверяется в волне 6.

Тесты волны 4B: `test_llm_adapter.py` (11, fake + `StubLLMProvider`,
`ai_config_error`/`llm_error`, отсутствие текстов в полях `LLMCallLog`),
`test_guardrails.py` (29, `guardrail_blocked`/допустимые случаи/отсутствие
downstream-вызова), `test_masking.py` (20, включая запись `AgentTraceSpan`
в тестовую БД и перечитывание `meta`). Публичный API — реэкспорт в
`agent_builder/domain/services/__init__.py` (`MASKING_MAX_LENGTH` — лимит
маскирования, `DEFAULT_GUARD_LENGTH` — лимит правила `max_length`).

## Доменный рантайм (волна 5A)

Пакет `agent_builder/domain/runtime/` — чистый пошаговый детерминированный
интерпретатор графа (только stdlib; без Django/ORM/Celery/сети — страж
`test_domain_boundary.py`). Персистентность, Celery, события `AgentRunEvent`
и `AgentTraceSpan` пишет драйвер волны 5B; движок возвращает состояние и
список событий шага. Публичный API реэкспортирован в
`agent_builder/domain/services/__init__.py` и `agent_builder/domain/__init__.py`.

Модули (все ≤800 строк, страж — `RuntimeExportsAndSizeTests`):
`statuses.py` (машина статусов), `conditions.py` (условия), `state.py`
(чекпоинт), `outcome.py` (`StepOutcome`/kind), `common.py` (константы),
`agent.py` + `tooling.py` + `engine.py` (движок и его миксины).

### API

```python
from agent_builder.domain.runtime import RuntimeEngine, apply_human_decision

engine = RuntimeEngine(
    graph_json,                     # нормализуется normalize_graph(); ошибка → GraphRuntimeError(code, message)
    llm_call=callable,              # llm_call(messages, *, model, json_mode) -> LLMCallResult-подобный
    tool_call=callable,             # tool_call(name, arguments, timeout_ms) -> ToolResult-подобный
    clock=callable,                 # () -> float (секунды), по умолчанию time.monotonic
    sleep=callable,                 # (seconds), по умолчанию time.sleep
    tool_specs=None,                # {имя: объект/dict с idempotent/dangerous/requires_approval}
    retry_backoff_ms=100,           # база экспоненциальной задержки повтора
    event_text_limit=1000,          # лимит длины строк в событиях (mask_secrets)
)
state = engine.start({"query": "..."})      # queued → running, current_node = start
outcome = engine.step(state)                # одно действие; входное state не изменяется
while outcome.kind == "continue":
    driver.persist(outcome.state, outcome.events)   # 5B: чекпоинт + события
    outcome = engine.step(outcome.state)
```

* `StepOutcome(kind, state, events, code, message, details)`; `kind` ∈
  `continue | finished | paused_human | failed | guardrail_blocked |
  budget_exceeded`. `state.status` после шага: `running`, `succeeded`,
  `paused_human`, `failed`, `guardrail_blocked`, `budget_exceeded`.
  `details` — безопасные детали (`limit`, `rule`, `stage`, `node_id`,
  `guardrail_node_id`, `edge_id`). `engine.final_output(state)` — итог.
* `step()` на состоянии не в `running` (в т.ч. `paused_human`, `cancelled`)
  поднимает `InvalidTransition`; `step()` чист: возвращает новое состояние,
  входное не мутирует.
* Ошибки компиляции (`GraphRuntimeError.code`): `missing_start`,
  `multiple_start`, коды `GraphSchemaError`, `unknown_node`.
* Внедряемые callables: `llm_call` может бросить исключение с `.code`
  (`ai_config_error`, `llm_error`) → `failed` с этим кодом; `tool_call` может
  бросить `TimeoutError` (транзиентный сбой → `error_code='timeout'`) или иное
  исключение → `tool_error`. Без `llm_call`/`tool_call` — `failed` с
  `llm_not_configured`/`tool_unavailable` (`tool_call` → наблюдение-ошибка).

### Машина статусов (5.2)

Статусы: `queued, running, paused_human, succeeded, failed, cancelled,
budget_exceeded, guardrail_blocked` (`RUN_STATUSES`, `TERMINAL_STATUSES`,
`ACTIVE_STATUSES`, `ALLOWED_TRANSITIONS`). Разрешены: `queued → running |
cancelled | failed`; `running → paused_human | succeeded | failed | cancelled |
budget_exceeded | guardrail_blocked`; `paused_human → running | failed |
cancelled`; из терминальных — ничего. `can_transition(current, target)` →
`bool`; `transition(current, target)` → `target` или `InvalidTransition`
(`.current`, `.target`; resume отменённого запрещён).

### Состояние-чекпоинт (5.2)

`state` — JSON-сериализуемый dict (`state_to_json` → строка,
`state_from_json` / `restore_state` → dict, `StateError` на битый чекпоинт;
`REQUIRED_STATE_KEYS`, `STATE_SCHEMA_VERSION = 1`). Поля: `schema_version`,
`status`, `mode`, `graph_id`, `input`, `output`, `vars` (вход + переменные
узлов + `last_output`/`answer`), `messages` (`{role, content}`), `current_node`,
`steps` (int), `handoffs` (`{from, to, port, payload(mask), step}`),
`budgets` (`tokens_in`, `tokens_out`, `tokens`, `cost` — десятичная строка или
`null`, `elapsed_ms`, `llm_calls`, `tool_calls`, `node_tokens`),
`tool_results` (`{node_id, tool_name, ok, output(mask), error_code,
error_message(mask), duration_ms, attempts}`), `pending_human`, `human_decisions`,
`memory`, `agent` (`{node_id, iterations}`), `started`, `error_code`,
`error_message`. Подробная схема — docstring `state.py`.

* `steps`: в `workflow` — число исполненных узлов `llm/tool/router/memory/
  guardrail` (start/end не считаются); в `agent`/`multi-agent` — число
  итераций LLM (решение «думай» считается шагом; start/end не считаются).
* `output`: `end`/finish агента → `{"answer": ...}` (finish-ответ агента) или
  `{"result": ...}` (последний `last_output` workflow); при `budget_exceeded`
  → `{"partial": true, "answer": ..., "last_output": ..., "tool_results_count": n}`.
  При `guardrail_blocked`/`failed` — то, что успело сохраниться (обычно `{}`).
* Восстановление: `state = state_from_json(checkpoint)` → новый
  `RuntimeEngine(тот же graph_json, ...)` → `engine.step(state)` продолжает с
  сохранённого места (тест: агент после tool-итерации).

### Условия router (5.3)

`evaluate_condition(expression, variables)` — безопасный AST-вычислитель без
`eval`/`exec`: литералы (числа, строки, `true/false/null`, `True/False/None`),
имена = `state.vars` (`score`), `vars`/`state.vars` целиком, `a.b`/`a['b']`,
сравнения `== != < <= > >= in not in is is not`, `and/or/not` (короткое
замыкание), арифметика `+ - * / // % **` (`|показатель| <= 1000`), белый
список функций `len, abs, min, max, int, float, str, bool` и методов строк
`lower, upper, strip, startswith, endswith`. Отсутствующее имя → `None`;
запрещённая конструкция/ошибка → `ConditionError` → запуск `failed` с
`invalid_condition` (в `details.edge_id` — ребро). Ребро `default`
(регистр не важен) и пустое условие — «всегда истинно», проверяются в порядке
объявления; первое подходящее ребро выбирается; нет подходящего →
`failed`/`no_matching_edge`. У не-router узлов берётся первое исходящее ребро
по порядку объявления; нет исходящего ребра → `failed`/`no_matching_edge`
(исключение: `finish` агента без исходящих рёбер → `finished`).
Шаблоны промпта: `{{ имя }}` подставляется из `vars` (dotted-путь
допустим), неизвестный плейсхолдер остаётся как есть.

### Режим workflow

Узел `llm` (вне agent-режима): сообщения = `system_prompt` (если задан) +
`prompt` (с подстановкой) + блок «Вход:» с JSON входа; `json_mode=False`;
`model` — `data.model` (может быть пустым — модель компании, решает драйвер).
Текст ответа не попадает в события; в состоянии — `vars.last_output`,
`vars.answer` (workflow-ответ — в `last_output`, не в `answer`), `messages`.
Узел `tool`: аргументы — `data.arguments` (dict), иначе `vars.last_output`
(dict), иначе `{}`; результат/ошибка — в `vars.last_output` (ошибка:
`{error_code, error_message}`), `messages` (наблюдение), `tool_results`.
Узел `end` → `succeeded` + `output`. Узел `memory`: `operation` `read`
(по умолчанию: `vars[key] = memory.get(key)`, `last_output` = значение) |
`write` (`memory[key] = data.value` или `last_output`) | `append` (список
`memory[key]`).

### Режим agent: протокол JSON (5.4)

LLM-узел в режиме `agent`/`multi-agent` вызывается с `json_mode=True`; ответ —
JSON-объект действия (`action`):

```json
{"action": "tool", "tool": "search", "arguments": {"query": "..."}}
{"action": "finish", "answer": "любой JSON-ответ"}
{"action": "handoff", "target": "<id узла-получателя>", "port": "<порт>", "payload": {...}}
```

* `tool` — инструмент только из `data.tools` узла; иначе наблюдение-ошибка
  `tool_not_allowed` без вызова (события `tool.called` нет). Аргументы —
  dict. Результат/ошибка возвращаются наблюдением в `messages` (роль `user`,
  «Наблюдение инструмента <имя>: <JSON>», маскировано, ≤4000 симв.) и в
  `vars.last_output` (успех — `output`, ошибка — `{error_code, error_message}`);
  ошибка инструмента не завершает запуск (возврат `tool_error` в граф).
  После `tools`-итерации цикл продолжает тот же узел (одна итерация = один
  `step()`, один вызов LLM; `node.started` — один раз при входе в узел).
* `finish` — `vars.answer` = `answer` (если нет — `text`), узел завершается и
  переходит по первому исходящему ребру к `end`; `output = {"answer": ...}`.
* `handoff` (только `multi-agent`): получатель и порт обязаны быть объявлены в
  `data.handoffs` текущего узла (строка — target; dict `{target|to, port,
  label, condition}`; если порт указан и в объявлении, и в действии — должны
  совпасть; порт в действии можно опустить). Не объявлено/нет узла/не
  multi-agent → `failed`/`invalid_handoff` без вызова получателя. Запись в
  `state.handoffs` (payload маскирован) + событие `handoff` с `{from, to,
  port, payload, step}`; получатель при входе получает в первом user-сообщении
  «Передано от <from> по порту <port>: <payload>». `len(handoffs) >=
  max_handoffs` → `budget_exceeded` (`details.limit='max_handoffs'`).
  `max_steps` в agent-режиме ограничивает число итераций LLM (включая
  завершающую); исчерпание → `budget_exceeded`, `output.partial=true`,
  `tool_results`/`messages`/`last_output` сохраняются.
* Невалидный JSON/неизвестный `action` → `failed`/`invalid_agent_output`.
* Ошибка LLM-вызова: исключение с `.code` (`ai_config_error`, `llm_error`)
  → `failed` с этим кодом; прочее → `llm_error`.

### Лимиты, инструменты, повторы (5.6)

* `max_steps` — см. выше (`workflow`: исполненные узлы действий; `agent`:
  итерации LLM). `max_tokens` — токены графа (сумма `prompt+completion` всех
  LLM-вызовов) и лимит узла (`data.max_tokens`, переопределяет граф; счётчик
  `budgets.node_tokens[node_id]`); превышение (строго `>`) →
  `budget_exceeded`, `details.limit='max_tokens'`, `node_id` при узле.
  `max_cost` (если задан) — сумма `LLMCallResult.cost_estimate` в Decimal
  (хранится строкой); `cost_estimate=None` не учитывается; превышение →
  `budget_exceeded`/`max_cost`. `timeout_ms` — накопленное `budgets.elapsed_ms`
  (по внедряемым часам) против `settings.timeout_ms`; проверяется перед шагом,
  после LLM-вызова и после вызова инструмента (в т.ч. после повторов);
  превышение → `budget_exceeded`/`timeout_ms`, частичный результат сохранён.
  `max_handoffs` — см. handoff. Превышение любого лимита → статус
  `budget_exceeded`, события: `token.usage` уже состоявшихся вызовов +
  `node.finished(budget_exceeded)` + `run.finished` с `limit`.
* Узел `tool`: `tool_call(name, arguments, timeout_ms)`; `timeout_ms` =
  `data.timeout_ms` (иначе `settings.timeout_ms`) передаётся в callable
  (реальный таймаут обеспечивает драйвер/адаптер; `TimeoutError` от callable
  трактуется как транзиентный сбой `timeout`). `tool_specs` объединяет флаги
  `dangerous`/`requires_approval`/`idempotent` с флагами узла по ИЛИ.
* Ретраи: `attempts_max = 1 + retries` (`retries` — число повторов;
  `data.retries` переопределяет `settings.retries`, по умолчанию 1 → до 2
  попыток). Повтор только если инструмент идемпотентен (`idempotent=true` у
  узла или в `tool_specs`) И ошибка транзиентна: `error_code` ∈
  `{'timeout', 'network_error', 'rate_limited'}` либо у результата поднят
  флаг `transient`/`retryable` (duck-typing; `ToolResult` порта их не имеет —
  коды используются). Задержка перед повтором `retry_backoff_ms *
  2**(attempt-1)` мс через внедряемый `sleep` (по умолчанию 100 мс, 200 мс…),
  без реальных пауз в тестах. Неидемпотентный инструмент не повторяется;
  нетранзиентная ошибка не повторяется. Каждая попытка — событие
  `tool.called` (`attempt`) и `tool.result` (`attempts` = номер попытки);
  итог — в `step.state.tool_results[].attempts` и `budgets.tool_calls`.
  Исчерпание попыток → `tool_error`-наблюдение, запуск продолжается.

### Ограждения в рантайме

* Узел `guardrail`, `stage='input'` (по умолчанию): `check_input(текст входа,
  data)`; текст = `input.query|text|message|prompt` (строка) или JSON входа.
  Блок → `guardrail_blocked` (LLM/downstream не вызываются), событие
  `guardrail.triggered` `{rule, reason, stage, code, guardrail_node_id?}`,
  `details` `{rule, stage, guardrail_node_id}`; сырой текст в события/ошибку
  не попадает.
* `stage='output'`: `check_output` применяется к `vars.last_output` при
  выполнении узла-ограждения, а также автоматически в точке вызова: к тексту
  ответа LLM и к `output` результата инструмента, если узел `guardrail` со
  `stage='output'` является предком (достигает текущего узла по графу, в т.ч.
  в обратном направлении). Блок LLM-вывода → `guardrail_blocked` без
  downstream. Блок вывода инструмента → результат заменяется безопасной
  ошибкой `_ToolOutcome(ok=False, error_code='guardrail_blocked',
  error_message='Результат инструмента заблокирован ограждением.')`
  (`tool.result` с ней, запись в `tool_results`, `vars.last_output`), далее
  `guardrail_blocked`, downstream не вызывается.
* `stage='tool'`: узел сам ничего не проверяет (проходит дальше); его правила
  применяются в точках вызова инструмента — `check_tool_call(tool_name,
  {dangerous, requires_approval}, data)` для всех предков-ограждений
  `stage='tool'`. Если таких предков нет — `check_tool_call(..., None)`:
  опасный/требующий одобрения инструмент без allowlist блокируется
  (fail-closed), безопасный проходит. Отказ → `guardrail_blocked` без вызова
  инструмента. `action='mask'` рантаймом 5A не исполняется (проверка идёт как
  block) — задел волны 5B.
* `allowed_tools` узла-агента — отдельный allowlist доступных инструментов
  (не путать с guardrail-allowlist опасных).

### HITL-примитивы (5.8, доменная часть)

Узел `human-in-the-loop`: `step()` → `kind='paused_human'`, `status=
'paused_human'`, `current_node` = узел, событие `human.requested` `{message,
options}` (без `run.finished`: запуск не терминален), `pending_human =
{node_id, message, options, data, next_node, requested_at_step,
approval_timeout_ms}` (`data` = `last_output`, иначе `input`).
`apply_human_decision(state, decision)` — чистая функция (возвращает новое
состояние): `approve | reject | edit` строкой или `{"decision": ...,
"data": ..., "actor": ..., "comment": ...}`.
`approve` → `paused_human → running`, `current_node = pending.next_node`,
данные в `vars.human_result_<node>` и `vars.last_output`; `edit` → то же с
заменой данных на `decision.data` (`edited`); при наличии `vars.answer` он
тоже заменяется; `reject` → `paused_human → failed`, `error_code=
'human_rejected'`, `output={'decision': 'reject', 'data': ...}`; решение
всегда пишется в `human_decisions` (`{node_id, decision, data, actor,
comment}`). Неизвестное решение → `ValueError`; состояние не в
`paused_human` → `InvalidTransition`. Таймаут ожидания (`human_timeout`),
новая постановка задачи и запись событий решения — волна 5B.

### События шага

`StepOutcome.events` — список `{"type", "node_id", "payload"}` (JSON-safe,
без `seq`/времени — их добавит драйвер 5B). Типы: `run.started` (`mode`,
`graph_id`), `node.started` (`node_type`), `node.finished` (`node_type`,
`status`, `duration_ms`, опц. `action`), `tool.called` (`tool_name`,
`arguments` маскированные, `attempt`), `tool.result` (`tool_name`, `ok`,
`status`, `duration_ms`, `attempts`, `error_code`, `error_message`, `output`
маскированные/усечённые), `token.usage` (`model`, `prompt_tokens`,
`completion_tokens`, `total_tokens`, `cost_estimate` строка|null,
`duration_ms`), `human.requested` (`message`, `options`), `guardrail.triggered`
(`rule`, `reason`, `stage`, `code`, опц. `guardrail_node_id`), `handoff`
(`from`, `to`, `port`, `payload` маскированный, `step`), `run.finished`
(`status`, `duration_ms`, `tokens_in`, `tokens_out`, `total_tokens`,
`cost_estimate`, `error_code`, `steps`, опц. `limit`/`rule`/`stage`).
Тексты промптов и ответов LLM в события не попадают; аргументы/результаты
инструментов и тексты ошибок — только через `mask_secrets` с лимитом длины
(`event_text_limit`, по умолчанию `MASKING_MAX_LENGTH=1000`). Сумма токенов
`run.finished.total_tokens` = сумме `total_tokens` всех `token.usage` = сумме
`prompt_tokens+completion_tokens` всех LLM-вызовов (`budgets.tokens`).

### Отклонения/трактовки волны 5A

1. `steps` в `workflow` не считает `start`/`end`; в `agent` считает итерации
   LLM, а не отдельные вызовы инструментов (инструмент — часть итерации).
2. `agent`-узел: при ошибке инструмента (кроме guardrail) запуск не падает —
   наблюдение `tool_error` уходит в `messages`; невалидный JSON агента —
   `failed`/`invalid_agent_output`.
3. Ограждение `stage='output'` действует и как отдельный узел (проверяет
   `vars.last_output`), и как фильтр вывода LLM/инструмента для узлов, для
   которых узел-ограждение является предком. Блок вывода инструмента даёт
   `guardrail_blocked` с безопасной ошибкой (а не продолжение выполнения).
4. `action='mask'` у ограждений не исполняется (проверка = block).
5. `timeout_ms` узла в рантайме 5A — это только `timeout_ms` графа для
   бюджета времени; `data.timeout_ms` используется как таймаут вызова
   инструмента (передаётся в `tool_call`). Реальные таймауты LLM/инструмента
   обеспечивает драйвер (5B).
6. `retries` — число повторов (всего попыток `1 + retries`), только для
   идемпотентных и транзиентных ошибок; признак транзиентности — код
   `timeout`/`network_error`/`rate_limited` или флаг `transient`/`retryable`.
7. `max_cost` сравнивается с суммой `cost_estimate` (Decimal, строка);
   `None` не считается. `max_tokens` проверяется строго `>`.
8. `apply_human_decision` меняет `vars.answer` при `edit`, если он был задан
   (чтобы отредактированные данные попали в `output`).
9. `memory` — минимальная трактовка (см. выше), спецификацией не задана.
10. `guardrail.triggered`/`handoff` — дополнительные типы событий сверх
    минимального списка `run-observability`; `tool.result.status` —
    `ok|error` (блок ограждением — `error` с `error_code='guardrail_blocked'`).

Тесты волны 5A (72, pure `SimpleTestCase`, без БД/сети):
`test_runtime_statuses.py` (17: статусы, чекпоинт, условия),
`test_runtime_engine.py` (34: workflow/router, agent, handoff, лимиты,
ретраи, события), `test_runtime_guardrails_hitl.py` (21: ограждения, HITL,
memory, восстановление из JSON-чекпоинта, реэкспорт, страж размера).
Fake-зависимости — `agent_builder/tests/runtime_helpers.py`.

## Сервисы запуска, задачи и сторож (волна 5B)

`agent_builder/services/` — слой приложения поверх доменного рантайма
(`domain/runtime/`): персистентность запуска, события, Celery, отмена, HITL,
таймауты. Задачи Celery (`agent_builder/tasks.py`) тонкие — только вызов сервисов.

### Публичный API (`agent_builder.services`)

```python
from agent_builder.services import (
    create_run, cancel_run, resume_run, execute_run, sweep_runs,
)
create_run(graph_version, input=None, *, user=None, company=None, project=None, created_by=None)
cancel_run(run_id, actor=None)
resume_run(run_id, decision, actor=None)
execute_run(run_id)
sweep_runs(now=None)
```

* `create_run` — повторная `validate_graph(graph_version.graph_json)`: ошибки →
  `InvalidGraphError` (`.issues`, `code='invalid_graph'`, 422), запись не
  создаётся. Компания — `company` или профиль `user` (иначе компания графа;
  чужая → `RunServiceError` `graph_forbidden` 403). `project` — аргумент или
  проект графа (чужой → `project_forbidden` 403). Создаёт `AgentRun(status='queued',
  input=..., state={})` и ставит `agent_builder.tasks.execute_run.delay(run.pk)`
  через `transaction.on_commit`: при откате транзакции задача не ставится, при
  коммите — ровно один раз. Patchable: `patch('agent_builder.tasks.execute_run.delay')`.
* `cancel_run` — активный (`queued`/`running`/`paused_human`) → `cancelled`
  (терминальный), `cancel_requested=True`, `finished_at`, событие `run.finished`
  (`reason='cancelled'`, `actor`) + чекпоинт `state.status='cancelled'`;
  терминальный → `InvalidRunStateError` (`code='run_terminal'`, 409) без
  изменений. Воркер проверяет статус/`cancel_requested` ПЕРЕД каждым шагом;
  шаг, успевший начаться до отмены, отбрасывается (`_checkpoint` видит отмену
  и не пишет событие/чекпоинт), новые вызовы LLM/инструментов не идут.
* `resume_run(run_id, decision, actor)` — только `paused_human` (иначе
  `InvalidRunStateError` `run_not_paused` 409); `decision` — `'approve'` |
  `'reject'` | `'edit'` или dict `{"decision": ..., "data": ..., "comment": ...}`
  (неверное → `invalid_human_decision` 422 без изменений). Актор и решение
  сохраняются в `state.human_decisions`, событие `human.decision`.
  approve/edit: `running`, чекпоинт с `current_node=next_node`, новая
  `execute_run` через `on_commit`. reject: `failed`/`human_rejected`,
  `output={"decision": "reject", "data": ...}`, `run.finished`, задача не
  ставится. Истёкший `approval_timeout_ms` → `failed`/`human_timeout`
  (`HumanTimeoutError` 409), `run.finished`.
* `execute_run(run_id)` — исполняет запуск: `_claim` (queued → running,
  `started_at`/`heartbeat_at`, под `select_for_update(of=('self',))`), движок
  `RuntimeEngine` с внедрёнными callable: LLM — `adapters.llm.call_llm(company=run.company,
  model=(model or '').strip() or None, json_mode=..., user=run.created_by,
  correlation_id=f'agent-run-{run.pk}')` (пустая модель узла → `None` → модель
  компании; `AIConfigError` → `failed`/`ai_config_error` без частичного
  ответа); инструменты — `build_default_tools(project_id=run.project_id,
  company_id=run.company_id, user=run.created_by)`, неизвестный инструмент →
  `tool_unavailable`, исключение адаптера → `tool_error` (кроме
  `TimeoutError` — транзиентный); `tool_specs` из `registry.specs()`.
  Состояние: `run.state` пуст → `engine.start(run.input)`; иначе
  `state_from_json(json.dumps(run.state))` и проверка `state.status == 'running'`
  (битый чекпоинт → `failed`/`invalid_state`); отсутствующая версия →
  `failed`/`graph_version_missing`; ошибка компиляции →
  `failed` с кодом `GraphRuntimeError.code`; терминальный/`paused_human` запуск
  не переисполняется. После каждого `step(state)` в одной `transaction.atomic()`
  под блокировкой строки запуска: события шага `AgentRunEvent` с
  `seq = MAX(seq)+1` (без пропусков/дублей, `node_id` — в `payload`), базовые
  `AgentTraceSpan` (см. ниже) и чекпоинт: `state` (JSON-roundtrip),
  `status` (доменный `transition`), `error_code`/`error_message`, `output`,
  `tokens_in/out`, `cost_estimate`, `started_at`/`finished_at`/`heartbeat_at`.
  Шаг с терминальным kind сохраняется как есть; kind `continue` → `running`.
* `sweep_runs(now=None)` — сторож: `paused_human` с истёкшим
  `approval_timeout_ms` → `failed`/`human_timeout`; `running` с
  `heartbeat_at` (fallback `started_at`/`created_at`) старше
  `AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS` → `failed`/`worker_lost`;
  `paused_human` сторож `worker_lost` не трогает; свежий `running` не
  трогается; каждое завершение пишет `run.finished` и чекпоинт. Возвращает
  `{'human_timeout': n, 'worker_lost': m}`; повторный вызов идемпотентен.

### Ошибки

`RunServiceError` (`.code`, `.http_status`, `.details`; подсказка для API
волны 6): `RunNotFoundError` (`run_not_found`/`graph_version_not_found`, 404),
`InvalidGraphError` (`invalid_graph`, 422, `.issues`), `InvalidRunStateError`
(`run_terminal`/`run_not_paused`/`invalid_human_decision`/`invalid_state`,
409/422), `HumanTimeoutError` (`human_timeout`, 409).

### События, чекпоинт и спаны

* `services/events.py` — `append_events(run_id, events)`: `seq = MAX(seq)+1`
  под блокировкой строки запуска; payload JSON-нормализуется; `node_id` события
  переносится в `payload['node_id']`. Все писатели событий (`_checkpoint`,
  `cancel_run`, `resume_run`, `sweep_runs`, `_claim`, `_fail_run`) работают
  под `select_for_update(of=('self',))` в `transaction.atomic()`.
* `services/finalize.py` — `finalize_run(run, *, target, error_code, ...)`:
  доменный переход, обновление `state.status/error_code/error_message`, полей
  запуска и событие `run.finished` (форма как у рантайма: `status`,
  `duration_ms`, токены, `cost_estimate`, `error_code`, `steps` + `reason`/`actor`
  у сервисных завершений); повторный вызов для терминального — no-op.
* `services/spans.py` — `record_step_spans(run, events, now)` (базовый уровень,
  углубит волна 8): `node` — из `node.finished` (`started_at=now-duration_ms`,
  `ended_at=now`, `status`, `meta={'node_type','node_status'}`); `llm` — из
  `token.usage` (`model`, `tokens_in/out`, `duration_ms`, `parent` — спан узла
  этого или предыдущего шага; при ошибке LLM без `token.usage` — спан
  `status='error'`); `tool` — из `tool.result` (`meta`: имя, попытки,
  код/текст ошибки, маскированные `arguments`/`output`); `guardrail` — из
  `guardrail.triggered`; `human` — из `human.requested`. Тексты промптов/ответов
  LLM не пишутся; `meta` проходит `mask_secrets(max_length=1000)`.
* Дополнительные типы событий сервисов: `human.decision`
  (`node_id`, `decision`, `actor`, `comment`); `run.finished` у сервисных
  завершений несёт `reason` (`cancelled`/`human_timeout`/`worker_lost`/
  `human_rejected`) и `actor`, где применимо.

### Задачи и настройки

* `agent_builder/tasks.py`: `agent_builder.execute_run(run_id)` (вызывает
  `services.execute_run`, возвращает `run.pk|None`), `agent_builder.sweep_runs()`
  (вызывает `services.sweep_runs`, возвращает счётчики). Обе
  `@shared_task(ignore_result=True)`; `CELERY_TASK_ALWAYS_EAGER=True` по
  умолчанию — брокер в тестах не нужен.
* `CELERY_BEAT_SCHEDULE['agent-builder-sweep-runs']` — задача
  `agent_builder.sweep_runs`, `crontab(minute='*/1')` (раз в минуту; существующие
  записи расписания не изменены).
* Настройки (`sod_core/settings.py`): `AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS`
  (env, по умолчанию 300) — порог `worker_lost`; `AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS`
  (env, по умолчанию 3600) — `approval_timeout_ms` по умолчанию, если он не
  задан у узла (`data.approval_timeout_ms`) или у графа
  (`settings.approval_timeout_ms`). Момент паузы — `created_at` последнего
  события `human.requested`.

### Тесты волны 5B

`test_run_create.py` (9: on_commit/откат/невалидный граф/чужие компания и
проект), `test_run_cancel.py` (7: отмена queued и во время шага, терминальный
отказ, paused_human), `test_run_hitl.py` (7: пауза, approve, reject, edit,
продолжение с чекпоинта, отказы), `test_run_sweep.py` (10: human_timeout
(узел/граф/настройка), resume после таймаута, worker_lost, paused_human не
worker_lost, свежий running, beat), `test_run_company.py` (5: компании A/B,
пустая модель → None, ai_config_error, фабрика `get_llm_provider(company=...)`),
`test_run_execution.py` (14: seq/события, токены, статусы/ошибки, спаны,
восстановление после сбоя не с начала, коды компиляции/версии/чекпоинта).
Fake-LLM/инструменты — `tests/service_helpers.py` (`fake_llm`, `FakeTool`,
`registry_with`); сеть не используется.

## Внутренний API, права и изоляция (волна 6)

`agent_builder/api/` — внутренний JSON API конструктора, префикс `/agent-builder/api/`.
Тонкие вьюхи (DRF `APIView`, `SessionAuthentication` + CSRF, `@login_required`) поверх
сервисов `agent_builder/services/` (`graphs.py`, `runs.py`, `queries.py`). Ни один
эндпоинт не вызывает LLM/инструменты синхронно и не содержит бизнес-логики: запуск
ставится в Celery только сервисом `create_run`/`resume_run` через `transaction.on_commit`.
Слои: `api/base.py` (права/сессия/конверт), `api/errors.py` (формат ошибок),
`api/serializers.py` (вход DRF-сериализаторами, выход — сборщики dict), `api/graphs.py`
и `api/runs.py` (вьюхи), маршруты — `agent_builder/urls.py`.

### Аутентификация, сессия и CSRF

- все эндпоинты — `@login_required`: аноним → 302 на `/login/?next=...`, данные не отдаются;
- `SessionAuthentication`: `POST` требует CSRF (cookie `csrftoken` + заголовок
  `X-CSRFToken`); без токена → 403 в общем конверте ошибок;
- API только для UI СОД (сессия); токены `external_api` не используются; throttle отключён.

### Роли и изоляция компаний

Компания берётся **ТОЛЬКО** из `request.user.userprofile.company`; `company_id`/`company`
в теле или query игнорируются. Все выборки фильтруются по компании: чужой id графа,
версии, запуска, события → **404** без раскрытия существования.

| Роль | Чтение графов/версий/validate/экспорта/запусков/событий/трассы | Создание графа/версии, импорт, запуск, cancel, resume |
|---|---|---|
| `admin`, `gip` | да | да |
| `developer`, `viewer`, `manager`, `normocontrol`, `checker` | да | 403 `permission_denied` |
| `contractor`, `customer`, `group_leader` и прочие роли | 403 | 403 |
| нет профиля или компании (включая суперпользователя) | 403 | 403 |

- проект привязки графа (создание/импорт) — только своей компании: чужой → 403
  `project_forbidden`, несуществующий → 404 `project_not_found`; граф/версия не меняются;
- `POST /validate/` доступен ролям чтения (в БД не пишет);
- суперпользователь без компании из профиля доступа не имеет (как `ai_settings`).

### Формат ошибок

Все ошибки — JSON `{"code": str, "message": str, "issues": [...]}` (`issues` всегда
список). У ошибок валидации графа `issues` — доменные замечания
`{"severity", "code", "message", "node_id", "path"}` (+ необязательные `edge_id`, `nodes`);
у 400 `invalid_request` — замечания с `path` = поле запроса и `code: "invalid_field"`.

```json
{"code": "invalid_graph", "message": "Граф не прошёл валидацию: Граф не содержит узла start.",
 "issues": [{"severity": "error", "code": "missing_start", "message": "Граф не содержит узла start.",
             "node_id": null, "path": "nodes"}]}
```

| `code` | HTTP | Когда |
|---|---|---|
| `invalid_request` | 400 | тело не JSON-объект / неверные поля запроса (`issues` с `path`) |
| `invalid_json` | 400 | синтаксическая ошибка JSON тела |
| `invalid_filter` | 400 | неверный `?status=` / `?graph=` |
| `permission_denied` | 403 | нет профиля/компании, роль без прав, CSRF |
| `project_forbidden` / `project_not_found` | 403 / 404 | проект другой компании / не найден |
| `graph_not_found` | 404 | граф не найден или чужой |
| `graph_version_not_found` | 404 | версия не найдена или чужая |
| `run_not_found` | 404 | запуск не найден или чужой |
| `version_conflict` | 409 | `base_version` ≠ текущей версии графа (версия не создаётся) |
| `run_terminal` | 409 | отмена терминального запуска (без изменений) |
| `run_not_paused` | 409 | `resume` не для `paused_human` |
| `human_timeout` | 409 | истёк `approval_timeout_ms` — запуск переведён в `failed`/`human_timeout` |
| `invalid_human_decision` | 422 | некорректное решение (например `edit` без `data`) |
| `invalid_graph` | 422 | граф не прошёл `validate_graph` (создание/версия/импорт/запуск; `issues`) |
| `not_found` / `method_not_allowed` / `not_authenticated` | 404 / 405 / 401 | DRF-уровень |
| `human_timeout` / `run_error` и др. из `RunServiceError` | по `http_status` | ошибки сервисов транслируются как есть |

### Эндпоинты

| Метод и путь | Роль | Тело / параметры | Успех |
|---|---|---|---|
| `GET /agent-builder/api/graphs/` | чтение | `?company_id=` игнорируется | 200 `{graphs: [...], count}` |
| `POST /agent-builder/api/graphs/` | admin/gip | `{name, description?, mode?, project?, graph}` | 201 `{graph, version}` (версия 1) |
| `GET /agent-builder/api/graphs/<id>/` | чтение | — | 200 `{graph, current_version, versions: [...]}` |
| `GET /agent-builder/api/graphs/<id>/versions/` | чтение | — | 200 `{graph_id, versions: [...], count}` |
| `POST /agent-builder/api/graphs/<id>/versions/` | admin/gip | `{graph_json, base_version}` | 201 `{graph, version}`; 409 `version_conflict` |
| `GET /agent-builder/api/graphs/<id>/versions/<n>/` | чтение | — | 200 `{version: {version, graph_id, graph_json, created_at, created_by}}` |
| `POST /agent-builder/api/validate/` | чтение | `{graph_json}` | 200 `{is_valid, issues: [...]}` |
| `GET /agent-builder/api/graphs/<id>/export/` | чтение | `?version=N` (по умолчанию последняя) | 200 документ графа + `name`, `version`, `graph_id`, `exported_at` |
| `POST /agent-builder/api/import/` | admin/gip | `{graph, target_graph_id?, base_version?, project?, name?}` | 201 `{graph, version, created}` |
| `GET /agent-builder/api/runs/` | чтение | `?status=` , `?graph=<id>` (оба опциональны) | 200 `{runs: [...], count}` |
| `POST /agent-builder/api/runs/` | admin/gip | `{graph_version}` или `{graph, version}`, `input` (объект) | 201 `{run}`; невалидный граф → 422, чужой → 404 |
| `GET /agent-builder/api/runs/<id>/` | чтение | — | 200 `{run}` |
| `POST /agent-builder/api/runs/<id>/cancel/` | admin/gip | `{}` | 200 `{run}` (активный → `cancelled`); терминальный → 409 `run_terminal` |
| `POST /agent-builder/api/runs/<id>/resume/` | admin/gip | `{decision: approve/reject/edit, data?, comment?}` | 200 `{run}`; не `paused_human` → 409 `run_not_paused`; `edit` без `data` → 422 |
| `GET /agent-builder/api/runs/<id>/events/` | чтение | `?after_seq=N` (по умолчанию 0), `?limit=K` (1..500, по умолчанию 100) | 200 `{run_id, status, is_terminal, events: [...], next_after_seq, has_more}` |
| `GET /agent-builder/api/runs/<id>/trace/` | чтение | — | 200 `{run, spans: [...], events: [...], summary}` |

### Графы, версии, validate, импорт/экспорт

- `graph` / `graph_json` — документ `schema_version: 1` (канонические поля `id`, `name`,
  `mode`, `nodes`, `edges`, `settings`; см. раздел «Доменная модель графа»). При
  создании/сохранении/импорте документ проверяется `validate_graph`: любая ошибка →
  422 `invalid_graph` с `issues`, запись не создаётся; предупреждения не блокируют.
  Хранится результат `normalize_graph` (безопасные значения лимитов подставлены).
  Секрет в узле → `secret_in_graph` (422), граф не сохраняется.
- `POST .../graphs/`: `name` — имя графа (до 255), `mode` — `workflow`/`agent`/`multi-agent`
  (по умолчанию `workflow`), `project` — id проекта своей компании; создаётся граф и
  **первая версия (1)** в одной транзакции.
- `POST .../graphs/<id>/versions/`: `base_version` — номер текущей версии, которую видел
  клиент (для графа без версий — 0). Несовпадение → 409 `version_conflict`, версия не
  создаётся. Успех → версия `current+1` (монотонно, `uniq (graph, version)`), старые
  версии неизменны; `name`/`mode` графа обновляются из документа.
- `export`: документ = сохранённый `graph_json` + `name` графа, `version` (номер
  экспортируемой версии), `graph_id`, `exported_at`; импортируется обратно без потерь.
- `import`: `graph` — документ (как у export; `version`/`graph_id`/`exported_at`
  игнорируются). Без `target_graph_id` → новый граф компании с версией 1 (`created: true`,
  имя — `name` параметра или из документа). С `target_graph_id` → новая версия этого
  графа (`created: false`): `base_version`, если задан, сверяется (несовпадение → 409);
  если не задан — версия добавляется к текущей. Импорт **атомарный**: любая ошибка
  структуры/версии/валидации/проекта откатывает транзакцию — графы и версии не меняются.

### Запуски

- `POST .../runs/`: версия — `graph_version` (pk) либо `graph` + `version` (номер).
  Чужая/несуществующая версия → 404 `graph_version_not_found`; невалидный граф → 422
  `invalid_graph` (повторная `validate_graph` в `create_run`), запуск не создаётся;
  `input` — JSON-объект (по умолчанию `{}`). Создаётся `AgentRun(status='queued')`
  компанией пользователя; `created_by` — пользователь. Постановка
  `agent_builder.tasks.execute_run.delay(run.pk)` — только сервисом через
  `transaction.on_commit`, в HTTP-запросе задача не исполняется (eager-тесты мокают
  `delay`). Проект запуска — проект графа (API-параметра проекта нет).
- `GET .../runs/`: только своя компания, новые сверху; `?status=` — значение из
  `AgentRun.Status` (иначе 400 `invalid_filter`); `?graph=<id>` — граф своей компании
  (чужой/неизвестный → 404 `graph_not_found`).
- `cancel`: активный (`queued`/`running`/`paused_human`) → `cancelled`,
  `cancel_requested=true`, `finished_at`, событие `run.finished`; терминальный → 409
  `run_terminal` без изменений.
- `resume`: только `paused_human` (иначе 409 `run_not_paused`); `approve`/`edit` →
  `running` и новая задача через `on_commit`; `reject` → `failed`/`human_rejected`;
  истёкший таймаут → 409 `human_timeout` (запуск `failed/human_timeout`); `decision` —
  `approve`/`reject`/`edit` (иное → 400 `invalid_request`), `edit` без `data` → 422
  `invalid_human_decision` без изменений.

### События по курсору и трасса

- `GET .../runs/<id>/events/?after_seq=N&limit=K`: события запуска с `seq > N` по
  возрастанию `seq` (без пропусков и дублей), не более `K` (1..500, по умолчанию 100).
  Ответ: `{run_id, status, is_terminal, events: [{seq, type, payload, created_at}],
  next_after_seq, has_more}`; `next_after_seq` — `seq` последнего события порции или
  сам курсор, если порция пуста; `has_more` — есть ли ещё события. Повтор с тем же
  курсором идемпотентен; `status`/`is_terminal` — текущий статус запуска. `payload`
  маскируется на чтении (`mask_secrets`, строки ≤1000). `after_seq < 0`, `limit` вне
  1..500, нечисловые значения → 400 `invalid_request`.
- `GET .../runs/<id>/trace/`: `{run, spans, events, summary}`. `run` — метаданные
  запуска (`id, status, is_terminal, graph_id, graph_version, project, created_by,
  error_code, error_message, tokens_in, tokens_out, cost_estimate, cancel_requested,
  created_at, started_at, finished_at`); **`input`/`output` и тексты LLM в трассу не
  входят** (они — в `GET .../runs/<id>/`). `spans` — `{id, parent_id, node_id, kind,
  name, status, started_at, ended_at, duration_ms, model, tokens_in, tokens_out, meta}`
  (по `started_at`, `id`); `meta` и `payload` событий маскируются на чтении
  (`mask_secrets`, ≤1000). `summary` — `{tokens_in, tokens_out, duration_ms,
  cost_estimate, spans_count, events_count}`. Тексты промптов/ответов LLM не хранятся
  (только модель/токены/длительность), сырые секреты в ответ не попадают.

### Примеры curl

```bash
BASE=http://127.0.0.1:8000/agent-builder/api
# 1. Вход и CSRF-токен (сессионная cookie СОД; вход — обычная форма /login/)
curl -c cookies.txt -b cookies.txt http://127.0.0.1:8000/login/ -o login.html
CSRF=$(grep csrftoken cookies.txt | awk '{print $7}')
curl -c cookies.txt -b cookies.txt -X POST http://127.0.0.1:8000/login/ \
  -d "username=admin&password=secret&csrfmiddlewaretoken=$CSRF"
CSRF=$(grep csrftoken cookies.txt | awk '{print $7}')
api_get()  { curl -s -b cookies.txt "$BASE$1"; }
api_post() { curl -s -b cookies.txt -H "X-CSRFToken: $CSRF" \
  -H "Content-Type: application/json" -X POST -d "$2" "$BASE$1"; }
```

```bash
# 2. Список графов своей компании
api_get /graphs/
# → 200 {"graphs": [], "count": 0}

# 3. Создать граф с первой версией (admin/gip)
api_post /graphs/ '{"name":"Чат-бот поддержки","mode":"workflow","graph":{
  "schema_version":1,"id":"g1","name":"Чат-бот поддержки","mode":"workflow",
  "nodes":[{"id":"start_1","type":"start","data":{}},
           {"id":"llm_1","type":"llm","data":{"model":"GigaChat-2","prompt":"Ответь на вопрос пользователя"}},
           {"id":"end_1","type":"end","data":{}}],
  "edges":[{"id":"e1","source":"start_1","target":"llm_1"},
           {"id":"e2","source":"llm_1","target":"end_1"}],
  "settings":{"max_steps":20,"max_tokens":100000,"timeout_ms":60000,"retries":1}}}'
# → 201 {"graph": {"id": 1, "name": "Чат-бот поддержки", "mode": "workflow", "project": null,
#                  "current_version": 1, "versions_count": 1, ...},
#        "version": {"version": 1, "created_at": "...", "created_by": "admin"}}

# 4. Детали графа: текущая версия и список версий
api_get /graphs/1/

# 5. Валидация без сохранения (любая роль чтения)
api_post /validate/ '{"graph_json":{"schema_version":1,"id":"g1","name":"x","mode":"workflow",
  "nodes":[{"id":"llm_1","type":"llm","data":{"model":"m","prompt":"p"}},{"id":"end_1","type":"end","data":{}}],
  "edges":[{"id":"e1","source":"llm_1","target":"end_1"}],"settings":{}}}'
# → 200 {"is_valid": false, "issues": [{"severity": "error", "code": "missing_start",
#        "message": "Граф не содержит узла start.", "node_id": null, "path": "nodes"}]}

# 6. Новая версия с base_version (несовпадение → 409, версия не создаётся)
api_post /graphs/1/versions/ '{"base_version": 1, "graph_json": { ...документ с изменённым prompt... }}'
# → 201 {"graph": {..., "current_version": 2, "versions_count": 2}, "version": {"version": 2, ...}}
api_post /graphs/1/versions/ '{"base_version": 1, "graph_json": { ... }}'
# → 409 {"code": "version_conflict",
#        "message": "Конфликт версий: base_version=1, текущая версия графа — 2.", "issues": []}

# 7. Экспорт и импорт (экспорт — документ с name/version; импорт атомарный)
api_get /graphs/1/export/
# → 200 {"schema_version": 1, "id": "g1", "name": "Чат-бот поддержки", "mode": "workflow",
#        "nodes": [...], "edges": [...], "settings": {...}, "version": 2, "graph_id": 1,
#        "exported_at": "2026-12-25T10:00:00+00:00"}
api_post /import/ '{"graph": { ...документ экспорта... }, "target_graph_id": 1, "base_version": 2}'
# → 201 {"graph": {..., "current_version": 3, "versions_count": 3}, "version": {"version": 3, ...}, "created": false}
api_post /import/ '{"graph": { ...документ... }, "project": 999}'
# → 404 {"code": "project_not_found", ...} (графы/версии не изменились)
```

```bash
# 8. Создать запуск версии (admin/gip): graph_version (pk) или graph+version
api_post /runs/ '{"graph_version": 3, "input": {"query": "Как оформить заявку?"}}'
# → 201 {"run": {"id": 10, "status": "queued", "graph_id": 1, "graph_version": 3,
#                "input": {"query": "Как оформить заявку?"}, "output": {}, "error_code": "",
#                "tokens_in": 0, "tokens_out": 0, "cost_estimate": null, ...}}
# Невалидный граф: → 422 {"code": "invalid_graph", "issues": [ ... ]}; запуск не создаётся.
# Чужая версия: → 404 {"code": "graph_version_not_found", "message": "Версия графа не найдена.", "issues": []}

# 9. Список запусков с фильтрами и детали
api_get "/runs/?status=queued&graph=1"
api_get /runs/10/

# 10. События по курсору: порциями, после последнего seq — пусто
api_get "/runs/10/events/?after_seq=0&limit=50"
# → 200 {"run_id": 10, "status": "running", "is_terminal": false,
#        "events": [{"seq": 1, "type": "run.started", "payload": {}, "created_at": "..."}],
#        "next_after_seq": 1, "has_more": false}
api_get "/runs/10/events/?after_seq=1&limit=50"
# → 200 {"run_id": 10, "status": "running", "is_terminal": false, "events": [],
#        "next_after_seq": 1, "has_more": false}

# 11. Трасса: спаны, события, итог; метаданные и payload маскированы
api_get /runs/10/trace/
# → 200 {"run": {"id": 10, "status": "running", "is_terminal": false, "tokens_in": 0, ...},
#        "spans": [{"id": 1, "parent_id": null, "node_id": "start_1", "kind": "node",
#                   "name": "start", "status": "ok", "duration_ms": 1,
#                   "meta": {"node_type": "start", "node_status": "ok"}, ...}],
#        "events": [{"seq": 1, "type": "run.started", "payload": {}, ...}],
#        "summary": {"tokens_in": 0, "tokens_out": 0, "duration_ms": 5, "cost_estimate": null,
#                    "spans_count": 1, "events_count": 1}}

# 12. Отмена и HITL-решение
api_post /runs/10/cancel/ '{}'
# → 200 {"run": {"id": 10, "status": "cancelled", "cancel_requested": true, ...}}
api_post /runs/10/cancel/ '{}'
# → 409 {"code": "run_terminal", "message": "Нельзя отменить запуск в терминальном статусе 'cancelled'.",
#        "issues": []}
api_post /runs/10/resume/ '{"decision": "approve", "comment": "ок"}'
# → 409 {"code": "run_not_paused", "message": "Возобновить можно только запуск в paused_human ...", "issues": []}
# Для paused_human: approve/edit → 200 {"run": {"status": "running", ...}};
# reject → 200 {"run": {"status": "failed", "error_code": "human_rejected", ...}};
# edit без data → 422 {"code": "invalid_human_decision", ...}.
```

**Проверка примеров.** Сценарий выше (список → создание → детали → validate → версия →
409 → export/import → запуск с замоканной Celery-задачей → список/детали → события →
трасса → cancel → 409 → resume 409) воспроизведён через Django test client на тестовой
БД в `agent_builder/tests/test_api_docs_examples.py`; там же — проверка, что README
содержит все маршруты. Локальный `runserver` не поднимался, dev-база `sod` не
затрагивалась (тесты Django создают и удаляют `test_*`-БД).

### Тесты волны 6

`test_api_graphs.py` (6.1: список/создание/детали/версии/validate/экспорт/импорт,
409, атомарность импорта, 422/400 с issues), `test_api_permissions.py` (6.2: матрица
всех ролей, подмена `company_id`, чужие id → 404, аноним → 302 без данных,
суперпользователь без компании → 403, CSRF), `test_api_runs.py` (6.3: создание по
версии и по графу+версии, фильтры, cancel/resume, 403/404/409/422 без записи/изменений),
`test_api_events.py` (6.4: порции без пропусков/дублей, идемпотентность курсора,
`next_after_seq`/`has_more`, терминальный статус, маскирование payload/meta, отсутствие
текстов LLM), `test_api_thin.py` (6.5: HTTP-запрос не вызывает LLM-фабрику/инструменты,
`delay` — только через `on_commit`), `test_api_structure.py` (5.12: ≤800 строк и тонкие
`tasks.py`/`api/*.py` по AST), `test_api_docs_examples.py` (6.6: сценарий README).
Помощники — `tests/api_helpers.py` (`APITestBase`: компании A/B, мок `execute_run.delay`).

## Страница редактора и React-остров (волна 7, шаги 7.1–7.2)

**Маршрут страницы.** `GET /agent-builder/graphs/<graph_id>/edit/` — имя `agent_builder:editor`
(`agent_builder/urls.py`), вьюха `agent_builder/views.py::editor_view` (тонкая, только GET;
`@login_required` → аноним 302 на `/login/?next=...`). Права чтения — `resolve_access` из
`agent_builder/api/base.py` (компания — только `request.user.userprofile.company`, роли
`READ_ROLES`); нет профиля/компании или роль вне `READ_ROLES` → 403; чужой или несуществующий
граф → 404 (через `graph_service.get_graph`, имя графа не раскрывается). Страница доступна на
чтение всем ролям `READ_ROLES`; признак `canWrite` (`admin`/`gip`) уходит острову.

**Шаблон** `agent_builder/templates/agent_builder/editor.html` наследует `storage/base.html`
(блоки `title`, `content`, `extra_js`): Bootstrap-оболочка `container-fluid` + заголовок, контейнер
`<main id="agent-builder-root">` и `{{ graph_json|json_script:"agent-builder-initial-graph" }}`
(канонический `graph_json` текущей версии; `{}` — если версий ещё нет). `{% vite_asset %}` —
в `extra_js` (entry `index.html` из `manifest.json`).

**Контракт `data-*` контейнера `#agent-builder-root`** (dataset-ключи — camelCase;
читает `frontend/agent-builder/src/island/config.ts::readIslandConfig/parseIslandConfig`,
ошибка контракта → понятное сообщение в `role="alert"`):

| data-* | значение |
|---|---|
| `data-graph-id`, `data-graph-name` | PK и имя графа (`AgentGraph.pk`, `name`) |
| `data-graph-mode` | `workflow` \| `agent` \| `multi-agent` |
| `data-graph-version` | номер текущей версии или пусто (версий нет) |
| `data-graph-url`, `data-versions-url`, `data-validate-url`, `data-export-url`, `data-import-url`, `data-runs-url` | URL API (`/agent-builder/api/...`, `reverse`) |
| `data-csrf-token` | CSRF-токен сессии (только заголовок `X-CSRFToken`, не в localStorage) |
| `data-user-id`, `data-user-role` | PK пользователя и роль профиля |
| `data-can-write` | `true` — роль `admin`/`gip` (`WRITE_ROLES`), иначе `false` |
| `data-initial-graph-el` | id элемента `json_script` с исходным графом (`agent-builder-initial-graph`) |

**TypeScript (шаг 7.2).** `frontend/agent-builder/src/graph/types.ts` — `GraphJson`
(`schema_version: 1`, `id`, `name`, `mode`, `nodes`, `edges`, `settings`), `GraphJsonInput`
(необязательные поля входа API), `GraphNode`/`EditorGraphNode` (дискриминированное объединение
по 8 типам; у редакторного `position` обязательна, у канонического — нет: `normalize_graph`
сохраняет её, только если передали), `GraphEdge` (`condition`/`label`: строка или `null`),
`GraphSettings` (7 ключей `SETTINGS_KEYS`), `NodeDataMap` (data по типам: `llm` — `model`,
`prompt`, `system_prompt`, `output_schema`, `tools`, `temperature`, `handoffs`; `tool` —
`tool_name`, `input_schema`, `dangerous`, `requires_approval`, `idempotent`, `config`; `router` —
`conditions`, `default_edge`; `memory` — `key`, `operation`; `guardrail` — `rule`/`rules`,
`stage`, `action`; `human-in-the-loop` — `message`, `approval_timeout_ms`, `options`; общие лимиты
`max_steps`/`max_tokens`/`timeout_ms`/`retries`). `src/graph/defaults.ts` — `LIMIT_DEFAULTS`,
`DEFAULT_GRAPH_SETTINGS`, `NODE_TYPE_DEFAULTS` (зеркало `graph_schema.py`), `createEmptyGraph()`,
`toEditorGraph()` (глубокая копия; узлам без `position` — детерминированная сетка `autoPosition`).
`src/schema/constants.ts` — `GRAPH_MODES`, `GraphMode`, `isGraphMode`, `NODE_TYPE_LABELS`,
`GRAPH_MODE_LABELS`.

**Reducer (шаг 7.2).** `src/graph/reducer.ts` — чистый `graphReducer(state, action)` и
`createGraphState(graph?)`: `GraphState = {graph, savedGraph, dirty, past, future}`,
`HISTORY_LIMIT = 100` (≥50). Действия: `addNode`, `updateNodeData` (поверхностный merge в `data`),
`updateNodePosition`, `removeNode`, `addEdge`, `updateEdge`, `removeEdge`, `replaceGraph`
(сброс истории, `dirty=false`), `markSaved` (история сохраняется), `undo`, `redo`.
`dirty = !deepEqual(graph, savedGraph)` — пересчитывается на каждом шаге, поэтому undo/redo к
сохранённому содержимому снимают флаг, а откат за сохранение снова его ставит. `removeNode`
удаляет узел и все инцидентные рёбра (`source`/`target`), `undo` возвращает узел вместе с ними
(снимок состояния). No-op действия (дубль id, неизвестный узел/ребро, неизменившееся значение)
не пишут шаг в историю и возвращают тот же state. Петля `source === target` reducer-ом не
запрещается (запрет — UI шага 7.5 и валидатор). Хук `src/graph/useGraphStore.ts::useGraphStore`
— `useReducer(graphReducer)` без внешних стейт-библиотек. `App.tsx` — заглушка острова: читает
`data-*` и встроенный граф, показывает граф/режим/версию/роль/доступ и число узлов и связей;
холст, палитра, инспектор, сохранение — шаги 7.3+.

**Тесты.** `agent_builder/tests/test_editor_page.py` (17: маршрут, наследование base, `data-*`,
CSRF, Vite-скрипт и стиль из фикстуры манифеста, `json_script` и экранирование `</script>`,
граф без версий, чужой/несуществующий → 404, аноним → 302, роли и `can_write`, 403 без
компании/суперпользователь без компании, POST → 405); `test_app.py` обновлён (маршрутов 14).
Vitest: `src/graph/reducer.test.ts` (29), `src/graph/defaults.test.ts` (9),
`src/island/config.test.ts` (13), `src/schema/constants.test.ts` (8).

## Холст, кастомные узлы, палитра и связи (волна 7, шаги 7.3–7.5)

**Структура фронтенда (новое в 7.3–7.5).** `src/canvas/GraphEditor.tsx` — `GraphEditor` (`ReactFlowProvider`) и `GraphEditorInner`: холст `@xyflow/react` v12 + `Background` (сетка), `MiniMap`, `Controls`, поверх `useGraphStore`; `src/canvas/AgentNode.tsx` — кастомный узел для всех 8 типов; `src/canvas/NodePalette.tsx` — палитра; `src/canvas/EdgeEditor.tsx` — мини-форма выбранной связи; `src/graph/edges.ts` — чистые правила связей; `src/graph/nodes.ts` — фабрика узлов (id, дефолты); `src/canvas/flowTestSetup.ts` — заглушки jsdom для React Flow. `App.tsx` читает контракт `data-*`/`graph_json` (без изменений) и рендерит `GraphEditor`; `main.tsx` подключает `@xyflow/react/dist/style.css` и `index.css` (стили замкнуты в `.agent-builder`/`.agent-node`/`.agent-palette`/`.agent-edge-editor`, Bootstrap вне острова не затронут). При `data-can-write=false` (viewer) холст только для просмотра: без палитры, перетаскивания, соединения, переподключения и удаления.

**Поток данных store ↔ React Flow.** `store.graph.nodes/edges` → `flowNodes/flowEdges` (`selected` — из локального UI-выделения, в граф не пишется); `onNodesChange`: `position` во время перетаскивания — локальный оверлей `dragPositions`, фиксация в store в `onNodeDragStop` (`updateNodePosition` → dirty/история), `remove` → `removeNode` (уносит инцидентные рёбра), `select` → локальное множество выделенных; `onEdgesChange`: `remove` → `removeEdge`, `select` → выделение; `onSelectionChange` синхронизирует выделение. Кнопка «Удалить выделенное» и клавиши `Delete`/`Backspace` (штатный `deleteKeyCode` React Flow) удаляют выделенные узлы/связи. Undo/redo — в reducer-хуке, кнопок в 7.3–7.5 нет.

**Узлы (7.4).** `AgentNode` рендерит `data-node-type`, `data-node-id`, `data-selected`, заголовок `NODE_TYPE_LABELS[type]` и id. Порты: `Handle` `id="in"` (`target`, слева) у всех, кроме `start`; `id="out"` (`source`, справа) у всех, кроме `end`. Палитра — 8 кнопок (`draggable`): drag-and-drop несёт MIME `application/x-agent-builder-node`, сброс на холст ставит узел в точку курсора (со смещением к центру `NODE_DROP_OFFSET`), клик — в центр видимой области (`useReactFlow().screenToFlowPosition`). `createNode(type, position, existing)` → `nextNodeId`: `<prefix>_N` (префиксы: start/llm/tool/router/memory/guardrail/hitl/end), первый свободный N; `data` — копия `NODE_TYPE_DEFAULTS[type]` (tool/memory/guardrail) или `{}`. Новый узел выделяется.

**Связи (7.5) — правила `src/graph/edges.ts`.** Создание — протягиванием от `out` к `in` (`onConnect` → `createEdgeFromConnection`), переподключение — `onReconnect` → `reconnectEdgeLogic` (меняет концы, сохраняет id/метку/условие). Запреты (возвращают `{ok:false, code, message}`, холст показывает `message` в `role="alert"` и не меняет граф):

| правило | код | сообщение (кратко) |
|---|---|---|
| источник/приёмник не найден | `missing_node` | один из узлов не найден |
| `source === target` | `self_loop` | петля не допускается |
| источник `end` | `source_is_end` | у «Завершения» нет выхода |
| приёмник `start` | `target_is_start` | у «Старта» нет входа |
| `sourceHandle !== 'out'` (выход→выход, вход→вход и т.п.) | `invalid_source_port` | связь начинается с выходного порта |
| `targetHandle !== 'in'` | `invalid_target_port` | связь заканчивается на входном порте |
| дубль: те же `source`, `target` и нормализованные `condition` и `label` (trim + схлопывание пробелов, null ≡ пустая строка) | `duplicate_edge` | такая связь уже есть |
| изменяемое ребро не найдено (reconnect/редактирование) | `missing_edge` | связь не найдена |

Разные условия/метки при тех же концах допустимы (ветвление router); при переподключении и редактировании сама связь исключается из проверки дублей. id ребра — первый свободный `edge_N`. Выбранное ребро (клик по нему) открывает `EdgeEditor`: поля «Метка» и «Условие» (`updateEdgeFields`: trim, пустое → null, проверка дублей с показом причины в форме) и кнопка «Удалить связь»; подпись ребра на холсте — `label` и/или `condition` (`formatEdgeLabel`). Валидация UI не заменяет серверную (`validate_graph`).

**Тесты 7.3–7.5.** Vitest: `src/graph/edges.test.ts` (38), `src/graph/nodes.test.ts` (7), `src/canvas/GraphEditor.test.tsx` (18, jsdom: холст/фон/миникарта/контролы, 8 типов узлов и порты, палитра клик/drag&drop/уникальные id, выделение и удаление, viewer, рёбра с подписью/форма метки+условия/отказ дубля/удаление, протягивание связи с созданием ребра и отказом петли с подсказкой), `src/App.test.tsx` (3: контракт `data-*` + `graph_json`, viewer, ошибка без контейнера). Итого 8 файлов, 125 тестов (прежние 59 сохранены). DevDependencies: `jsdom`, `@testing-library/react`, `@testing-library/user-event` (lock обновлён). Автотестами не покрыты жесты перетаскивания узла мышью (фиксация позиции в `onNodeDragStop`) и переподключения ребра мышью (правила покрыты `reconnectEdgeLogic`); в реальном браузере сценарий не проверялся.

## Инспектор, сохранение/черновик, импорт/экспорт (волна 7, шаги 7.6–7.8)

**Инспектор узла (7.6).** `frontend/agent-builder/src/inspector/NodeInspector.tsx` — панель свойств выбранного узла (форма «Свойства узла `<id>`»): `llm` — `model`, `prompt`, `system_prompt`, `temperature`, `tools` (по строке); `tool` — `tool_name`, `input_schema` (JSON-объект, невалидный JSON не уходит в граф), `dangerous`, `requires_approval`, `idempotent`; `router` — `conditions` (по строке), `default_edge` и список условий исходящих связей (сами условия задаются в форме ребра); `memory` — `key`, `operation`; `guardrail` — `rule`, `rules`, `stage`, `action`; `human-in-the-loop` — `message`, `approval_timeout_ms`, `options`; общие лимиты `max_steps`, `max_tokens`, `timeout_ms`, `retries` (у `start`/`end` дополнительных полей нет). Изменение поля → `onChange(patch)` → `updateNodeData` (dirty, undo/redo). Для viewer (`canWrite=false`) поля только для чтения.

**Валидация (7.6).** Локально мгновенно — `src/graph/localValidation.ts::localValidateGraph(graph)`: зеркало ключевых правил `domain/validation/fields.py` (`missing_required_field` для `model`/`prompt` у `llm`, `tool_name`/`input_schema` у `tool`, `key` у `memory`, условия у `router`, правила у `guardrail`, `message` у `human-in-the-loop`; `invalid_field` для типов; `invalid_limit` для неположительных лимитов узла и `settings`). Сервер — `src/graph/useServerValidation.ts`: через 400 мс (`VALIDATE_DEBOUNCE_MS`) после изменения графа `POST config.api.validate` с телом `{graph_json}` (плюс `X-CSRFToken`), предыдущий запрос отменяется `AbortController`, первый рендер не проверяется; сетевой сбой показывается сообщением и не блокирует редактор. Замечания (`{severity, code, message, node_id, path}`) объединяются (`mergeIssues`, при совпадении кода/поля приоритет у серверных): `node_id` (или индекс из `path = nodes[i]…`) → подсветка узла (`data-issue-level="error|warning"`, класс `has-error`/`has-warning`, маркер `!`/`?` — не только цветом); `path = data.<field>` → `aria-invalid` и сообщение у поля (`data-testid="field-error-<node>-<field>"`); сводка — `validation-status` / `validation-issues`. Кнопка «Сохранить» недоступна при наличии ошибок (`severity: error`; предупреждения не блокируют). Выбранный узел также получает кнопки «Отменить»/«Повторить» (undo/redo reducer-а).

**Сохранение (7.7).** Кнопка «Сохранить» → `POST config.api.versions` (`.../graphs/<id>/versions/`) с телом `{graph_json: <редакторный граф>, base_version: <текущая версия или 0>}` и заголовком `X-CSRFToken` (`src/island/api.ts`, cookies `same-origin`). Успех 201 `{graph, version}` → `markSaved` (dirty=false), номер версии и время (`created_at`/`created_by`) показываются в шапке и в `save-result`; версия в состоянии редактора обновляется. Ответ 409 `version_conflict` → панель выбора (`role="alertdialog"`, `version-conflict`): «Загрузить актуальную версию» — `GET config.api.graph` → `current_version` → `GET config.api.versions + <n>/`, `replaceGraph` (история и dirty сброшены, черновик старой версии удалён, выделение снято); «Сохранить как новую» — `GET config.api.graph` за актуальным `current_version`, затем повторный `POST versions` с ним как `base_version` и теми же локальными правками (успех → «Конфликт обработан…», dirty=false). Прочие ошибки (сеть, 422 `invalid_graph` с `issues`, 403/404) показываются в `save-error`; `issues` из 422 размечают поля/узлы текущего графа. Черновик: `src/graph/draft.ts`, ключ `localStorage` — `agent-builder:draft:<graphId>:v<version|0>` (версия без сохранённых версий → `v0`), запись `{format: 1, graphId, version, savedAt, graph}` — только граф (узлы с позициями, рёбра, настройки) и метаданные; **никаких токенов, CSRF, cookie и секретов**. Пишется при `dirty=true` на каждое изменение графа, удаляется при сохранении/отказе от черновика/разрешении 409. При загрузке, если черновик отличается от сохранённого графа, показывается предложение (`draft-offer`): «Восстановить черновик» → `restoreDraft` (savedGraph сохраняется, dirty=true, история очищается) или «Отбросить» → запись удаляется; черновик, совпадающий с сохранённым, удаляется без предложения. Недоступный `localStorage` не ломает редактор.

**Импорт/экспорт JSON (7.8).** `src/island/transfer.ts`. Экспорт («Экспорт JSON», доступен и viewer): сериализуется **текущий** граф редактора (включая несохранённые правки и позиции) в документ вида `GET .../export/`: документ графа + `name`, `version`, `graph_id`, `exported_at`; скачивание — `Blob` + `URL.createObjectURL` + скрытая ссылка `download`, URL освобождается; имя файла `<имя графа>-v<версия>.json` (пробелы и `\/:*?"<>|` → `-`; без версии — `v0`; пустое имя — `graph`). Импорт («Импорт JSON» → скрытый `input type=file`, только `canWrite`): файл читается `File.text()` (запасной `FileReader`), `parseImportDocument` проверяет JSON, корень-объект, `schema_version: 1`, `mode`, `nodes`/`edges`, `id`/`type`/`data`/`position` узлов, `id`/`source`/`target`/`condition`/`label` рёбер, дубли id, ссылки на несуществующие узлы и петли; затем `documentToEditorGraph` + `localValidateGraph` (ошибки — списком). При любой ошибке показывается `import-errors` (список сообщений), открытый граф, версия и dirty не меняются, `/import/` не вызывается. Валидный файл → `POST config.api.import` с телом `{graph: <документ файла>, target_graph_id: <открытый граф>, base_version: <текущая версия или 0>}`: сервер атомарно создаёт новую версию открытого графа (`created: false`), при 409 `version_conflict` или 422 `invalid_graph` (issues → список) ничего не меняется; при 201 `{graph, version, created}` редактор заменяет граф нормализованным `version.graph_json` (`replaceGraph`), версия/время показываются, dirty=false, черновик старой версии удалён, сообщение `transfer-result`. Импорт в другой граф/создание нового графа из файла в острове не выполняются (только новая версия открытого графа). Ошибки сети — в `import-errors`.

**Тесты 7.6–7.8 (Vitest, fetch замокан).** `src/inspector/NodeInspector.test.tsx` (16: поля всех 8 типов, patch-и `prompt`/`model`/флагов/лимитов, подсветка `data.model` и серверного `data.prompt`, невалидный JSON `input_schema`, viewer), `src/canvas/InspectorValidation.test.tsx` (5: выбор узла → инспектор, `prompt` → dirty, очистка `model` → локальная ошибка + блокировка сохранения, отрицательный лимит, debounce `POST /validate/` с телом и CSRF + разметка поля/узла, сетевая ошибка), `src/canvas/GraphPersistence.test.tsx` (8: успешное сохранение и сброс dirty, состав запроса, черновик без CSRF, сетевая ошибка и 422, 409 — обе ветки, восстановление/отказ от черновика), `src/canvas/GraphTransfer.test.tsx` (6: экспорт файла с именем/версией и содержимым, битый JSON / неизвестный тип / локальная ошибка / серверный 422 — граф не изменён, успешный импорт — новая версия и dirty=false), `src/island/transfer.test.ts` (11), `src/graph/draft.test.ts` (7, включая `restoreDraft`). Итого 14 файлов, 178 тестов (125 прежних сохранены). Не покрыто автотестами: ручной сценарий в реальном браузере (скачивание через нативный диалог, выбор файла), точные тайминги debounce; Django-тесты не добавлялись.

## Библиотека шаблонов и группы multi-agent (волна 7, шаги 7.9–7.10)

**Шаблоны (7.9).** Данные — `frontend/agent-builder/src/templates/data/*.json`
(канонические документы `schema_version: 1`, позиции узлов заданы; единственный
источник для UI и Django-теста): «Чат-бот поддержки» (`support-bot.json`, режим
`agent`, llm с `tools: []`, start → llm → end), «RAG-агент» (`rag-agent.json`,
режим `agent`, start → guardrail `injection_defense`/`input` → llm с
`tools: ["search_project_documents"]` → end), «Подтверждение человеком»
(`human-approval.json`, режим `workflow`, start → llm → human-in-the-loop →
tool `http_request` с `dangerous: true`, `requires_approval: true` → end; HITL
стоит до опасного инструмента). Модуль `src/templates/library.ts`:
`GRAPH_TEMPLATES` (`id`, `title`, `description`, `graph`), `findTemplate`,
`buildTemplateImportPayload(template)` → `{graph, name}` — **без**
`target_graph_id`/`base_version`. Компонент `src/templates/TemplateLibrary.tsx`
— кнопка «Шаблоны» в тулбаре (только `canWrite`; `aria-expanded`,
`aria-controls`) и панель `role="region"` со списком шаблонов (название, режим,
описание, кнопка «Применить шаблон «…»»), `data-testid`: `template-library-toggle`,
`template-library`, `template-<id>`, `template-apply-<id>`, `template-error`,
`template-dirty-dialog`. Поток: без несохранённых изменений — сразу
`POST config.api.import` с `{graph: <документ шаблона>, name: <название>}`;
сервер создаёт **новый граф** компании с версией 1 (`created: true`,
`graph.id` ответа), затем редактор переходит на `graphEditUrl(config.api.graph,
newId)` = `/agent-builder/graphs/<newId>/edit/` (`island/api.ts`; для тестов
`GraphEditor` принимает `onNavigate`, по умолчанию `window.location.assign`).
Открытый граф и его версии не затрагиваются: `POST versions` не вызывается,
`replaceGraph` не делается, dirty-флаг и правки остаются как были. При
`state.dirty` выбор шаблона открывает `role="alertdialog"`
(`template-dirty-dialog`): «Сохранить и применить» — `POST versions` открытого
графа с `base_version = version ?? 0` (успех → `markSaved`/`savedInfo` как при
обычном сохранении), затем импорт шаблона; ошибка сохранения → сообщение в
`template-error` (с `issues` для 422), импорт не вызывается; «Отменить» —
диалог закрывается, ничего не меняется; «Продолжить без сохранения» — импорт
шаблона без сохранения. Ошибка импорта (422 `invalid_graph`, 409, сеть) →
`template-error`, граф редактора не меняется, перехода нет. CSRF — только
заголовком `X-CSRFToken`. `ImportPayload` в `island/api.ts`:
`target_graph_id?`/`base_version?`/`name?` необязательны (без `target_graph_id`
— новый граф; с ним — новая версия, поведение шага 7.8 сохранено).

**Multi-agent группы и handoff-порты (7.10).** Контракт: у llm-узла в режиме
`multi-agent` обязателен `data.handoffs` — список `"<id получателя>"` или
`{target|to, port?, label?, condition?}` (`graph_schema.py`,
`domain/validation/fields.py`; рантайм принимает `to`, валидатор — `target`).
`src/graph/handoffs.ts` (чистые функции): `parseHandoffDeclaration`,
`declaredHandoffs` (битые элементы пропускаются, дубли target+port убираются),
`findHandoffDeclaration`, `handoffHandleId({target, port})` →
`handoff:<encodeURIComponent(target)>:<encodeURIComponent(port ?? '')>`,
`parseHandoffHandleId`, `formatHandoffsText`/`parseHandoffsText` — текст
инспектора `получатель | порт | подпись | условие` (по строке на порт).
Визуально: `src/canvas/AgentNode.tsx` для `llm` в `multi-agent` (флаг
`data.isMultiAgent` добавляется только в `flowNodes` представления, в store и
JSON не пишется) рисует группу-контейнер `agent-node--group`: заголовок
«Агент · LLM», id, модель, список `li.agent-node__port`
(`data-testid="handoff-port-<agent>-<target>[-<port>]"`, `data-handoff-target`,
`data-handoff-port`), пустое состояние «Handoff-порты не объявлены». Ручки
React Flow: вход `in`, выход `out` (finish/обычные связи) и по source-ручке
`handoff:<target>:<port>` на каждый объявленный порт; id ручек — только
представление холста. `src/canvas/flowMapping.ts::toFlowEdges` (вынесено из
`GraphEditor` вместе с `exportGraphFile`/`importGraphFromFile` в
`src/canvas/transferActions.ts`, чтобы `GraphEditor.tsx` оставался ≤ 800 строк)
для связи агент → агент в `multi-agent` ставит `sourceHandle` объявленного
порта. Инспектор (`NodeInspector.tsx`): у llm в `multi-agent` поле
«Handoff-порты (получатель | порт | подпись | условие)» (textarea,
`data.handoffs`), ошибки — по `path = data.handoffs…`; узел-группа показывает
порты и для viewer. Валидация связей (`graph/edges.ts::validateConnection` и
`createEdgeFromConnection`/`reconnectEdgeLogic`/`updateEdgeFields` с
`options.mode`): в `multi-agent` связь llm → llm — handoff и допустима только
к получателю из `data.handoffs` источника; коды отказа с причиной:
`handoff_not_declared` (получатель/порт не объявлен; сообщение называет узлы и
`data.handoffs`), `handoff_port_mismatch` (ручка объявлена для другого
агента/порта), `handoff_to_non_agent` (порт handoff к узлу не llm). Связи
start → агент, агент → end и агент → не-агент по `out` проверяются как
раньше; вне `multi-agent` правила handoff не применяются. Локальная валидация
`graph/localValidation.ts` (зеркало сервера): llm в `multi-agent` без списка
`handoffs` → `missing_required_field` `data.handoffs`; битый элемент →
`invalid_handoff` `data.handoffs[i]`; несуществующий target →
`invalid_handoff` `data.handoffs[i].target`; ребро llm → llm без объявления →
`handoff_not_declared` (`node_id` источника, `path = data.handoffs`) — ошибка
блокирует сохранение. Сериализация: `handoffs` живут только в `data` узла;
`issueLevel`, `isMultiAgent`, `selected`, id ручек в `graph_json` не попадают
(round-trip graph → JSON → graph проверен). Серверная валидация multi-agent
графов не менялась (правок бэкенда, кроме теста, нет).

**Тесты 7.9–7.10.** Vitest: `src/templates/library.test.ts` (8: состав,
режимы, валидность локальным валидатором, структура RAG/HITL/чат-бота,
round-trip JSON, payload без `target_graph_id`), `src/canvas/TemplateLibrary.test.tsx`
(10, jsdom, fetch замокан: диалог при dirty, «Отменить», «Продолжить без
сохранения» — один POST `/import/` с документом шаблона и без
`target_graph_id`, открытый граф/dirty не меняются, переход на URL нового
графа; «Сохранить и применить» — порядок versions → import; ошибки
сохранения и импорта 422; без правок — сразу импорт; viewer без кнопки;
клавиатурный Enter), `src/graph/handoffs.test.ts` (20: разбор объявлений,
id ручек, round-trip текста инспектора, все коды отказов handoff-связей,
reconnect/updateEdgeFields, локальная валидация, сериализация reducer-ом и
round-trip JSON без служебных полей), `src/canvas/MultiAgentGroups.test.tsx`
(7, jsdom: группы и ручки, пустые порты, не-группы в workflow/agent,
инспектор правит `handoffs` и группа обновляется, ошибки локальной валидации
блокируют сохранение, экспорт → JSON → повторное открытие). Django:
`agent_builder/tests/test_template_library.py` (5: обязательные шаблоны,
валидность `validate_graph` без ошибок и предупреждений + `normalize_graph`,
режимы, RAG-инструмент и ограждение, HITL перед опасным инструментом).
Итого Vitest 18 файлов, 223 теста (178 прежних сохранены); Django 629 тестов
OK. Не покрыто автотестами: реальный браузер (перетаскивание провода от
конкретной handoff-ручки — правила и ручки проверены в jsdom/чистыми
функциями), реальный серверный импорт шаблона в браузере, визуальный вид
панели на разных ширинах.

## Панель выполнения и воспроизведение трассы (волна 7, шаги 7.11, 7.13)

**Панель выполнения (7.11).** Модуль `frontend/agent-builder/src/execution/`: `types.ts` (статусы `queued/running/paused_human/succeeded/failed/cancelled/budget_exceeded/guardrail_blocked`, `RunEvent`, `EventsResponse`, `TraceResponse`, `RunSummary`, `HumanResumePayload`, `RunHighlight`), `api.ts` (`createRun` → `POST runs/ {graph, version, input}`, `fetchRunEvents` → `GET runs/<id>/events/?after_seq=N`, `cancelRun` → `POST runs/<id>/cancel/ {}`, `resumeRun` → `POST runs/<id>/resume/ {decision, data?, comment?}`, `fetchRunTrace`, `listGraphRuns` → `GET runs/?graph=<id>`; CSRF только заголовком `X-CSRFToken`), `runEvents.ts` (подписи типов, `describeRunEvent` — узел/статус/длительность/токены/модель/ошибка, `activeNodeIdFromEvents` — последний `node.started` без парного `node.finished`, `run.started`/`run.finished` снимают подсветку, `humanRequestFromEvents`, `mergeRunEvents` без дублей по seq), `useRunExecution.ts` (хук: создание запуска; опрос с `after_seq = next_after_seq`, интервал 1500 мс `RUN_POLL_INTERVAL_MS`; `has_more=true` → следующая порция сразу; `is_terminal`/терминальный статус останавливают опрос; сетевая ошибка останавливает цепочку и показывает сообщение с кнопкой «Повторить опрос»; `stop()` → cancel и остановка опроса; `resume()` → POST resume и продолжение опроса; AbortController и таймеры чистятся при размонтировании), `ExecutionPanel.tsx` (кнопка «Запустить» `run-start` недоступна при ошибках валидации, отсутствии сохранённой версии, отсутствии прав или активном запуске; форма входа `run-input` — JSON-объект, ошибки `run-input-error`; при `dirty` — `run-dirty-dialog`: «Сохранить и запустить» (`run-save-and-start`: POST versions → `onSaveForRun` возвращает номер версии → POST runs с ним), «Запустить сохранённую версию vN» (`run-start-saved`), «Отмена»; «Остановить» `run-stop` → cancel; статус `run-status[data-status][data-terminal]`; сводка токенов `run-tokens`; ошибки `run-error`/`run-poll-error`), `HitlForm.tsx` (при `paused_human`: `hitl-form`, сообщение `hitl-message`, данные `hitl-data`, решения из `options` события `human.requested` — по умолчанию approve/reject/edit; для edit поле `hitl-data-input` с JSON: невалидный JSON или `null` не отправляются; комментарий `hitl-comment` → POST resume `{decision, data?, comment?}`), `TraceList.tsx` (`run-trace`, `trace-event-<seq>` с `data-type`/`data-node-id`/`data-status`: тип, узел, статус, длительность, токены, инструмент, ошибка). Подсветка: `GraphEditor` держит `RunHighlight {nodeId, tone: 'run'|'replay', edgeIds?}` → `AgentNode` получает `data.runState` (класс `is-run-active`/`is-replay`, `data-run-state`, маркер ▶/↻ — не только цвет); при завершении или снятии активного узла подсветка снимается; связи — класс `is-replay-edge` + `animated`. Карта типов узлов вынесена в `canvas/nodeTypes.ts` (`GraphEditor.tsx` — 742 строки ≤ 800).

**Воспроизведение (7.13).** `src/execution/replay.ts` — чистая `buildReplaySteps(events, spans, edges)`: один шаг на событие по возрастанию seq; данные шага — из сохранённого payload и парного спана (длительность/токены/модель; вход — `arguments` у `tool.called` и `data` у `human.requested`, выход — `output` у `tool.result`; payload уже маскирован сервером), `edgeIds` — рёбра графа из предыдущего узла шага в текущий (подсветка связи), `run.finished` даёт итоговый статус. `ReplayPanel.tsx`: «Завершённые запуски» (`replay-runs-toggle`) → `GET runs/?graph=<id>`, на клиенте только терминальные статусы (`replay-run-<id>`), либо «Воспроизвести запуск #N» (`replay-run`) для только что завершённого запуска → `GET runs/<id>/trace/` → `replay-panel`: «Шаг назад»/«Шаг вперёд» (`replay-prev`/`replay-next`), `replay-progress`, `replay-step[data-seq][data-type][data-node-id][data-status]`, таблица данных шага, `replay-step-input`/`replay-step-output` (JSON из сохранённой трассы), `replay-summary`, `replay-close`, ошибки `replay-error`/`replay-runs-error`, пустое состояние `replay-runs-empty`; при шаге подсвечиваются узел (`data-run-state="replay"`, класс `is-replay`) и связь (`react-flow__edge is-replay-edge`), на `run.finished` подсветка снимается. Во время воспроизведения выполняются только GET-запросы сохранённой трассы: ни инструменты, ни LLM, ни POST запуска/отмены/resume не вызываются (проверено тестом по журналу fetch).

**Тесты и проверки 7.11/7.13.** Vitest — новые 29, всего 252 в 22 файлах (223 прежних сохранены): `src/execution/runEvents.test.ts` (10), `replay.test.ts` (6), `ExecutionPanel.test.tsx` (11, jsdom, fetch замокан `testBackend.ts`, fake timers: запуск → опрос after_seq с has_more → подсветка approve_reply → форма HITL → approve → succeeded и остановка опроса; disabled при ошибках валидации; viewer; dirty — обе ветки; невалидный вход; «Остановить» → cancel и остановка опроса; терминальный статус; сетевая ошибка и повтор; HITL edit с невалидным JSON; reject → failed), `Replay.test.tsx` (2: список завершённых → трасса GET → шаги/подсветка узлов и связей edge_1…edge_4/данные инструмента → только GET без POST; «Воспроизвести» после живого запуска). Playwright: `@playwright/test` 1.66.1 (devDependency, chromium установлен), `playwright.config.ts` (webServer — Vite dev на 127.0.0.1:5179, стенд `e2e/harness.html` с контрактом data-* Django-шаблона), сценарий `e2e/human-approval.spec.ts` — реальный остров, API замокан `page.route`: «Шаблоны» → шаблон «Подтверждение человеком» (POST /import/, граф #2) → редактор графа #2 → «Запустить» → paused_human (подсветка approve_reply, форма HITL) → «Одобрить» → POST resume → succeeded, подсветка снята; `npm run test:e2e` — 1 passed. Проверки: `npm run typecheck` — чисто; `npm test` — 252 OK; `npm run build` — OK (entry `index.html`); `manage.py check` — 0 issues; `manage.py test agent_builder --parallel 4 --verbosity=1` — 629 OK (Django-код не менялся). Не проверено: реальный Django-сервер с dev-базой в браузере (Playwright идёт против Vite-стенда с замоканным API), визуальный вид панели на разных ширинах/темах, ручной ввод HITL в реальном браузере вне сценария.

## Страницы запусков, навигация и sw-bypass (волна 7, шаги 7.12, 7.14, 7.15)

**Маршруты.** `GET /agent-builder/` (`agent_builder:runs-index`) — редирект на список запусков; `GET /agent-builder/runs/` (`agent_builder:runs`) — список запусков компании; `GET /agent-builder/runs/<int:run_id>/` (`agent_builder:run-detail`) — детальная трасса. Вьюхи — `agent_builder/views.py::runs_index`, `runs_view`, `run_detail_view` (`@login_required`, только GET, иначе 405); права — `resolve_access` (как у API: компания только из `request.user.userprofile.company`, роль из `READ_ROLES`; иначе 403; аноним → 302 `/login/?next=...`). Бизнес-логики нет: список — `services.queries.list_runs`, детали — `services.queries.trace_payload`.

**Список запусков (7.12).** Шаблон `agent_builder/templates/agent_builder/runs.html` наследует `storage/base.html`; таблица — фрагмент `_runs_table.html`. Колонки: статус (`get_status_display`, `data-status`), граф/версия (ссылка на редактор `agent_builder:editor`; для запуска с удалённым графом — «граф удалён»), время начала (`started_at`), длительность в мс (`finished_at - started_at`; для активного — до текущего момента; иначе «—»), токены `tokens_in / tokens_out`, ошибка (`error_code` + `error_message`), ссылка «Трасса» на деталь. Фильтры — форма `#runs-filter` (`method="get"`): `?status=<значение AgentRun.Status>` и `?graph=<id графа>` (комбинируются). Без JS — обычный GET полной страницы; с HTMX (`hx-get` на тот же URL, `hx-target="#runs-table"`, `hx-swap="innerHTML"`, `hx-push-url="true"`, `hx-trigger="change, submit"`) при заголовке `HX-Request: true` вьюха отдаёт только фрагмент `_runs_table.html`. Неизвестный `status` → 200, пустой список и предупреждение `data-role="runs-filter-error"` (без 500/утечки; так же для HTMX, чтобы ответ был swap-абельным). Чужой/несуществующий/нечисловой `graph` → 404 без раскрытия названия; в выпадающем списке — только графы своей компании.

**Детальная трасса (7.12).** Шаблон `agent_builder/templates/agent_builder/run_detail.html`: статус, ошибка (`data-role="run-error"`), сводка `data-role="run-summary"` (статус, время начала/завершения, длительность, токены вх/вых, стоимость или пометка «цена не задана» при `null`, число спанов/событий), спаны (`data-role="run-spans"`) — дерево по `parent_id` (DFS, `data-parent-id`, `data-depth`, отступ; родитель вне выборки/цикл → корень) с видом, узлом, статусом, длительностью, токенами, моделью и `meta` (JSON только маскированный), события по возрастанию `seq` (`data-role="run-events"`, `data-event-seq`), payload события — маскированный JSON. Сырые `input`/`output`/`state` не выводятся; секреты в `meta`/payload маскирует `trace_payload` (`mask_secrets`). Чужой/несуществующий запуск → 404 без раскрытия.

**Навигация (7.14).** `storage/adapters/templates/storage/_topbar.html`: ссылка «ИИ-агенты» на `/agent-builder/runs/` только в ветке `user.is_authenticated` и при роли `admin` или `gip` (`user.userprofile.role`); маркеры — `data-role="agent-builder-nav"` (десктоп) и `data-role="agent-builder-nav-mobile"` (меню). Viewer, developer/manager/normocontrol/checker и аноним (в т.ч. на странице входа) ссылку не видят. Тесты — `agent_builder/tests/test_nav_link.py`.

**sw-bypass (7.15).** `static/js/sw-bypass-list.js` перегенерирован `scripts/build_design_tokens.py` (вручную не правится): добавлены `'/agent-builder/'` (корневой include), алиасы первого уровня `'/graphs/'`, `'/runs/'` (URLConf `agent_builder.urls`) и ранее отставшие префиксы root/app-маршрутов (`/coverage/`, `/findings/`, `/institute/`, `/observability/`, `/reviews/`). `/static/agent_builder/` в bypass-список не входит: генератор берёт только префиксы URLConf (и `/media/`), статика — предмет precache, а не network-only. Тест-страж `storage/tests/test_td3_js_critical.py` (34 теста) зелёный; в `storage/tests/js_source_helpers.py::APP_URLCONFS` добавлены `institute.urls` и `agent_builder.urls`, чтобы сверка «артефакт == префиксы URLConf» учитывала актуальные include (до этого тест падал на дрейфе из-за `/institute/` и `/agent-builder/`). `scripts/build_design_tokens.py --check` — OK.

**Тесты 7.12/7.14.** `agent_builder/tests/test_runs_pages.py` (39: маршруты, оболочка, колонки, фильтры GET/HTMX, частичный шаблон, неизвестный статус, чужой/несуществующий граф → 404, изоляция компаний, экранирование, удалённый граф, роли/компания/аноним/405, детали: сводка, цена, порядок событий и дерево спанов, маскирование секретов, отсутствие сырых input/output/state), `agent_builder/tests/test_nav_link.py` (7), `agent_builder/tests/test_app.py` (маршрутов 14 → 17). Прогон `manage.py test agent_builder --parallel 4 --verbosity=1` — 676 OK (629 прежних + 47 новых).

## Проверки фронтенда: ESLint, бюджет бандла, Playwright, CI (волна 7, шаг 7.16)

Команды — из `frontend/agent-builder/` (Node 24 / npm 11; перед первым запуском — `npm ci`).

| Команда | Что проверяет |
|---|---|
| `npm run lint` | ESLint 10, flat config `eslint.config.js`: `@eslint/js` recommended + `typescript-eslint` recommended (без type-aware — типы проверяет `tsc --noEmit`), для `src/**` дополнительно `eslint-plugin-react-hooks` recommended (rules-of-hooks, exhaustive-deps и правила React Compiler) и `eslint-plugin-react-refresh` (`only-export-components`). Линтуются `src/**`, `e2e/**`, `vite.config.ts`, `playwright.config.ts`, `scripts/**` и сам конфиг; игнорируются `node_modules`, `test-results`, `playwright-report`, `../../static/agent_builder`. Единственное точечное отключение — `react-hooks/set-state-in-effect` для `setStatus('skipped')` в `src/graph/useServerValidation.ts` (констатация отсутствия `fetch`, не каскадный рендер) с обоснованием в коде. |
| `npm run typecheck` | `tsc --noEmit` (strict; `src`, `vite.config.ts`) |
| `npm test` | Vitest + React Testing Library: 22 файла, 252 теста; общая настройка `src/testSetup.ts` (`configure({ asyncUtilTimeout: 5000 })`, подключена через `test.setupFiles` в `vite.config.ts`) — запас на холодный старт после `npm ci` |
| `npm run build` | Vite → `static/agent_builder/` (`manifest.json`, хешированные JS/CSS, без sourcemap) |
| `npm run size` | бюджет размера бандла по манифесту (см. ниже; запускать после `build`) |
| `npm run test:e2e` | Playwright (chromium, headless, workers=1): `e2e/human-approval.spec.ts` (HITL до `succeeded`) и `e2e/editor-edit.spec.ts` (узел «Router» из палитры + связь `llm_1 → router_1`); webServer — Vite dev на 127.0.0.1:5179, стенд `e2e/harness.html`, API замокан `page.route` (без сети, LLM и БД). Браузер: `npx playwright install chromium` (в CI — `--with-deps chromium`). |

**Бюджет размера бандла.** `frontend/agent-builder/scripts/check-bundle-size.mjs` (только stdlib Node: `fs`, `path`, `zlib.gzipSync` уровня 9; новых зависимостей нет) читает `static/agent_builder/manifest.json`, собирает уникальные файлы (`file`/`css`/`assets`), печатает raw/gzip по каждому и сверяет суммы по типам. Лимиты (gzip): **JS ≤ 256 000 Б (250 KiB)**, **CSS ≤ 51 200 Б (50 KiB)**. Факт после сборки 25.12.2026: `assets/index-Dooz1QlJ.js` — 494 965 Б raw / **151 070 Б gzip** (147.5 KiB, запас ~41%); `assets/index-Biyalhdl.css` — 26 699 Б raw / **4 822 Б gzip** (4.7 KiB, запас ~91%). При превышении, отсутствии манифеста или файла из манифеста скрипт завершается с кодом 1 и сообщением `[bundle-size] FAIL: ...`. Лимиты заданы в `BUDGETS` скрипта и меняются осознанно вместе с этим разделом.

**Состав CI.** `.github/workflows/agent-builder-frontend.yml` (workflow «Agent Builder Frontend», job `frontend`, `ubuntu-latest`, timeout 20 мин, `working-directory: frontend/agent-builder`, только Node): `actions/checkout@v4` → `actions/setup-node@v4` (Node 24 по `.nvmrc`, кэш npm) → `npm ci` → `npm run lint` → `npm run typecheck` → `npm test` → `npm run build` → `npm run size` → `test -f ../../static/agent_builder/manifest.json` → `npx playwright install --with-deps chromium` → `npm run test:e2e`. Триггеры — push в `main`/`p2`/`feat/**`/`fix/**`/`docs/**`/`chore/**`/`refactor/**` и `pull_request` по paths `frontend/agent-builder/**` и самого workflow. Django и полный suite в этом workflow не запускаются; существующий `tests.yml` не изменялся. Реальный прогон на GitHub на момент шага 7.16 не выполнялся (пуша не было) — все шаги воспроизведены локально.

## Страж границы React-острова и генерируемых ассетов (волна 7, шаг 7.17)

`agent_builder/tests/test_react_island_boundary.py` (Django `SimpleTestCase`, без БД/сети) — тест-страж правила AGENTS.md v1.7 / ADR 0001 «React/JSX только в `frontend/agent-builder/`». Сканируются видимые git файлы (отслеживаемые + неотслеживаемые без ignored), кроме острова:

- `package.json` вне острова: в `dependencies`/`devDependencies`/`peerDependencies`/`optionalDependencies` нет `react`, `react-dom`, `@xyflow/react`, `next`, `preact`, производных `react-*`, `@xyflow/*`, `@types/react*`, `@testing-library/react*`;
- исходники `.js/.jsx/.ts/.tsx/.mjs/.cjs/.mts/.cts` вне острова: нет статических `import`/`export … from`, динамических `import()`, `require()`/`require.resolve()`, `importScripts()` React-пакетов и URL с `react`/`preact`/`xyflow`; файлы `.jsx`/`.tsx` вне острова — нарушение сами по себе; комментарии и обычные строковые литералы не флагуются;
- шаблоны `.html/.htm` вне острова: нет `<script src=…react…>`, инлайновых импортов React и `importmap` с React-пакетом; `{% vite_asset %}` в `editor.html`/`stub.html` нарушением не считается;
- `static/agent_builder/` не отслеживается git (`git ls-files` пуст), строка `static/agent_builder/` есть в `.gitignore`, `git check-ignore static/agent_builder/manifest.json` подтверждает игнорирование манифеста.

Само-проверка в том же модуле доказывает, что детектор падает на синтетическом `import React from 'react'` в `static/js/evil.jsx`: файл создаётся во временном каталоге `%TEMP%` (реальные файлы не редактируются), сканер возвращает нарушение «JSX/TSX-файл вне острова» и «импорт react». Негативы (комментарии, строки, относительные импорты `./react-utils`) — чисто. Запуск: `.venv\Scripts\python.exe manage.py test agent_builder.tests.test_react_island_boundary --parallel 4 --verbosity=1`.

## Наблюдаемость, приватность, стоимость, ретеншн и аудит (волна 8, шаги 8.1–8.6)

**8.1. События.** `services/events.py::append_events` пишет `AgentRunEvent` под блокировкой строки запуска (`seq = MAX+1`, ограничение `uniq_agent_run_event_seq`). Полный набор типов `run-observability`: `run.started`, `node.started`, `node.finished`, `tool.called`, `tool.result`, `token.usage`, `human.requested`, `guardrail.triggered`, `run.finished` (+ сервисные `human.decision`, доменный `handoff`). События узла несут `node_id` в `payload` (рантайм кладёт его вместе с `node_id` события), `duration_ms` есть у `node.finished`, `tool.result`, `run.finished`. `seq` монотонен и непрерывен через паузу/resume (`human.decision` встраивается в поток). Запуск, упавший до первого шага движка (удалённая версия графа, ошибка компиляции, битый чекпоинт), по-прежнему содержит только `run.finished` — это зафиксировано тестами 5B. Тест: `tests/test_events_full_set.py` — один запуск start → llm → tool → hitl → guardrail (блокировка по входу) даёт все 9 типов, `node_id`, длительности и непрерывный `seq`.

**8.2. Спаны.** `services/spans.py::record_step_spans` (в той же транзакции, что события и чекпоинт). Спан узла (`kind='node'`) открывается событием `node.started` (`ended_at=None`) и закрывается `node.finished` (статус, `duration_ms`, `ended_at`); узел, не завершившийся к паузе (hitl), остаётся открытым. LLM-спаны (`kind='llm'`, `model`, `tokens_in/out`, `duration_ms`, `meta={cost_estimate,total_tokens}`), инструментальные (`kind='tool'`, `name`, `duration_ms`, `status`, `meta` с маскированными `arguments`/`output`/`error_code`/`error_message`), а также `guardrail`/`human` — дети спана своего узла. В цикле agent узел живёт несколько шагов: LLM/инструментальные спаны всех итераций вкладываются в один открытый спан узла, закрываемый на `node.finished`. LLM-узел, завершившийся ошибкой/лимитом без `token.usage`, получает LLM-спан `status='error'`, `meta={'error': True}`. Инвариант: `AgentRun.tokens_in/out` = сумма по LLM-спанам = сумма `token.usage` событий. Тест: `tests/test_spans_complete.py`.

**8.3. Приватность.** Тексты промптов и ответов LLM не пишутся ни в события, ни в спаны, ни в аудит, ни в `LLMCallLog` — только метаданные (модель, токены, длительность, статус). Аргументы и результаты инструментов маскируются `domain.masking.mask_secrets` и ограничиваются по длине (1000 символов) в событиях (`tool.called`/`tool.result`) и спанах (`meta`); `human.requested.message` и комментарий `human.decision` маскируются при записи (лимит 500); на чтении `services/queries.py` маскирует `payload`/`meta` повторно. `AgentRun.state` — это чекпоинт рантайма (в нём для возобновления хранятся сообщения диалога), он не является трассой, не отдаётся API/страницами и не входит в область приватности трасс; `input`/`output` запуска в API маскируются `mask_secrets`. Тесты `tests/test_privacy_trace.py`: скан всех полей `AgentRunEvent`/`AgentTraceSpan`/`LLMCallLog` (и `AgentAuditLog` — в `test_audit_log.py`), ответов `/runs/<id>/`, `/events/`, `/trace/` и HTML детальной страницы — исходных `Authorization: Bearer …`, `api_key`, `gAAAA…` и маркеров промпта/ответа LLM нет, `***` присутствует.

**8.4. Стоимость.** `cost_estimate` считается только при наличии тарифа: `adapters/llm.py::call_llm` → `ai_checks.domain.llm_journal.record_call` → `pricing.estimate_call_cost` по `settings.AI_LLM_PRICE_TABLE` (ключ `provider/model`); при отсутствии цены `LLMCallLog.cost_est=None`, `cost_status='unknown'`, `LLMCallResult.cost_estimate=None`, рантайм не прибавляет стоимость (`budgets.cost` остаётся `None`), `AgentRun.cost_estimate=None`. Отображение: API `run_summary` и `trace_payload` отдают `cost_estimate: null` (не 0) и токены; страница детальной трассы показывает «цена не задана» (`data-role="run-cost"`). Тесты `tests/test_cost_estimate.py`: (а) цена задана → `cost_estimate` = расчёт по токенам = `LLMCallLog.cost_est` > 0, API/страница показывают стоимость; (б) цены модели нет → `None` в БД/API, на странице пометка и токены, нулевой стоимости нет.

**8.5. Ретеншн.** Настройка `AGENT_BUILDER_TRACE_RETENTION_DAYS` (`sod_core/settings.py`, env, по умолчанию 30; неположительное/нечисловое значение в сервисе трактуется как 30). Celery-задача `agent_builder.purge_traces` (`agent_builder/tasks.py`, тонкая обёртка над `services/retention.py::purge_traces`), в `CELERY_BEAT_SCHEDULE` запись `agent-builder-purge-traces` — `crontab(hour=3, minute=15)` (существующие записи не менялись). Очистка: события с `created_at < now - retention` и спаны с `started_at < now - retention` (строгая граница: запись ровно на отсечке сохраняется); чужие модели (графы, версии, аудит, `LLMCallLog`) не затрагиваются; внутри транзакции, идемпотентно. `AgentRun` сохраняется: если после очистки у запуска не осталось ни событий, ни спанов, ставится `trace_purged_at = now` (миграция `0004_agentrun_trace_purged_at`, nullable-поле `AgentRun.trace_purged_at`); при частично оставшейся трассе пометки нет; повторная очистка пометку не перезаписывает. Пометка отдаётся в `run_summary` (`trace_purged_at`) и `trace_payload['run']`, на детальной странице — блок `data-role="run-trace-purged"` («Трасса очищена по сроку хранения»). Тест: `tests/test_trace_retention.py` (состаренные `created_at`/`started_at` через `update`, граница, идемпотентность, задача, beat, API/страница); `tests/test_migrations.py` обновлён на 4 миграции `agent_builder`.

**8.6. Аудит.** `services/audit.py`: при срабатывании ограждения в шаге (`guardrail.triggered`) пишется `AgentAuditLog(action='guardrail.triggered', run, company, actor=None)` — решение системное, актор `null`; `details = {rule, stage, code, guardrail_node_id, node_id}` (маскировано, без текстов). При решении человека (`resume_run` → approve/reject/edit) — `action='human.decision'`, `actor` = пользователь (если передан объект `User`), иначе `actor=None` (сервисный/системный вызов без пользователя; имя актора остаётся в `details['actor']`, пустая строка для анонимного решения); `details = {decision, node_id, actor}`; комментарий человека в аудит не входит (он есть только в событии `human.decision` в маскированном виде). Записи идут в той же транзакции, что событие/чекпоинт; при некорректном решении аудит не пишется. Тесты: `tests/test_audit_log.py` — после блокировки ограждением и после resume (API и сервис) есть записи с rule/decision, run, actor, created_at; системные решения — `actor=None`.

## Документы

- ADR о React-острове: `docs/adr/0001-react-island-agent-builder.md`
- Архитектура: `docs/ARCHITECTURE.md` §12 (приложение целиком: модели, домен,
  рантайм, API, права, React-остров, наблюдаемость, ретеншн, аудит)
- Пакет работ: `docs/MASTER_SPEC_4.0.md` §13 (статус волн 1–9, 77/77)
- Матрица покрытия требований: `agent_builder/tests/REQUIREMENTS_COVERAGE.md`
- Change: `openspec/changes/visual-agent-builder/`
- Записи журнала: `docs/PROGRESS.md`, раздел «Конструктор ИИ-агентов
  (agent_builder)»
- Пакет на приёмочный аудит (вне git):
  `C:\Users\abelo\Stream Harness\_analysis\agent-builder-acceptance-package.md`

## Golden set, LLM-judge, контрактные фикстуры и матрица покрытия (волна 9, шаги 9.1–9.4)

**9.1. Golden set.** `tests/golden_scenarios.json` — 15 сценариев (19 исполняемых вариантов) с fake-LLM: линейный workflow; router по условию и default; agent «инструмент → finish»; исчерпание `max_steps` → `budget_exceeded`; допустимый handoff и handoff по необъявленному порту → `invalid_handoff`; промпт-инъекция → `guardrail_blocked`; запрещённый вывод инструмента → `guardrail_blocked`; HITL approve/reject/edit; ретрай идемпотентного инструмента (`attempts=2`) и отсутствие повтора неидемпотентного (`retries=3`, одна попытка); `timeout_ms`/`max_tokens`/`max_cost` → `budget_exceeded` с `limit`; `tool_error` → продолжение и finish. Ожидания — ключи `expected`: `status`, `error_code`, `error_limit`, `llm_calls`, `tool_calls` (последовательность имён, каждая попытка — вызов), `tool_attempts`, `tool_errors`, `output`, `answer`, `handoffs`, `human_decisions`, `guardrail_rules`, `visited_nodes`. Раннер `tests/golden_runner.py` исполняет сценарий доменным `RuntimeEngine` с fake-LLM, fake-инструментами и fake-часами (без сети, БД и реальных пауз; после `paused_human` — `apply_human_decision`), возвращает `passed`/`mismatches` вместо исключения на расхождении; лишний запрос реплики или результата инструмента — `AssertionError`, неизвестный ключ ожидания — `GoldenScenarioError`. `run_golden_set()` / `failures()` — прогон всего набора и текстовые расхождения. `tests/test_golden_set.py` (13 тестов): 10–15 сценариев, уникальные id, обязательные темы, валидность графов, эталон без расхождений, детерминизм; **negative self-check**: подмена ожидаемого `tool_calls` (`calculator` → `search_documents`) даёт mismatch (`expected=['search_documents']`, `actual=['calculator']`), подмена статуса, пустой или лишний ожидаемый вызов — тоже mismatch.
**9.2. LLM-judge.** `services/llm_judge.py`: ключ-разрешение — env `AGENT_BUILDER_LLM_JUDGE_KEY` (`JUDGE_KEY_ENV`, функция `judge_available`; в CI не задаётся; в провайдера ключ не передаётся — он только включает опциональный прогон). `build_judge_messages(question, expected, actual)` — system + user (вопрос, эталон, факт), ответ судьи — JSON `{"verdict": "pass"|"fail", "score": 0..1, "reason": "..."}`; `parse_verdict` принимает `verdict` или `passed` bool, снимает code fence, ошибки формата — `JudgeParseError`; `JudgeVerdict(passed, score, reason)`; `judge_answer(question, expected, actual, *, provider=None, model=None)` — по умолчанию `ai_checks.adapters.llm_http.get_llm_provider(model=model)` (существующий провайдер ai_checks), `StubLLMProvider` → `JudgeUnavailableError`. `tests/test_llm_judge.py` (10 тестов, 1 skipped): без ключа `ReferenceJudgeTest.test_reference_answers_pass_real_judge` делает `self.skipTest`; gate-тест прогоняет его через `unittest.TestResult` с пустым env и требует 1 skipped, 0 failures/errors и что фабрика не вызывалась; ветка «с ключом» — fake-провайдер через подменённую фабрику ai_checks (`model`, `json_mode=True`, pass), fake fail/pass, `StubLLMProvider` → `JudgeUnavailableError`, ошибки парсинга. Реальный вызов с ключом не проверялся (ключа нет).
**9.3. Контрактные тесты и общие фикстуры.** `agent_builder/contracts/graphs/`: `workflow_all_nodes.json` (все 8 типов узлов, router с условием и default, HITL), `agent_tool_loop.json` (agent), `multi_agent_handoff.json` (multi-agent); все — канонические (`normalize_graph == fixture`), у всех узлов есть `position`, `validate_graph` без ошибок и предупреждений. `agent_builder/contracts/graph_contract.json` — общие метаданные (`node_types`, `modes`, `node_limit_keys`, виды `settings`, `required`/`any_of`/`fields` по типам узлов). Django: `tests/test_graph_contracts.py` (8) — контракт ↔ `NODE_TYPES`/`GRAPH_MODES`/`SETTINGS_KEYS`/`NODE_LIMIT_KEYS`, валидность/каноничность/покрытие/position/виды полей; `tests/test_contract_export_import_run.py` (4) — `create_graph → export_graph → import_graph` (новый граф, `graph_json` равен фикстуре) → `create_run → execute_run` с fake-LLM и `CalculatorFakeTool` до `succeeded` для всех трёх режимов (workflow — HITL approve + `resume_run` + повторный `execute_run`; `execute_run.delay` замокан и не вызывается). Фронтенд: `src/graph/contract.ts` — `parseGraphDocument` (`GraphJson`: поля, уникальные id, ссылки рёбер `condition`/`label`, settings ровно с ключами `SETTINGS_FIELD_KINDS`, router-условия, обязательные поля и виды data), `parseEditorGraphDocument` (доп. обязательная `position`), `GraphContractError`; исчерпывающие `SETTINGS_FIELD_KINDS: Record<keyof GraphSettings, ...>` и `NODE_DATA_RULES: Record<NodeType, ...>`; `src/graph/contract.test.ts` (20) — контракт ↔ TS-типы, фикстуры как `GraphJson`/`EditorGraphJson`, покрытие 3 режимов и 8 типов, 14 негативных проб и «position обязательна только для EditorGraphJson». Дрейф: доменная схема → Django-тест → контракт/фикстуры → TS-тест/`tsc`.
**9.4. Матрица покрытия.** `tests/REQUIREMENTS_COVERAGE.md` — 44 Requirement и 89 Scenario пяти спек (`agent-graph-model` 9/17, `graph-runtime` 11/23, `graph-validation` 7/13, `run-observability` 8/17, `visual-graph-editor` 9/19): covered 86, partial 3, manual 0, gap 0. Partial: «Возобновление после перезапуска сервера» (эмуляция новым `execute_run` из чекпоинта; реальный перезапуск сервера — ручной сценарий), «Перемещение узла» и «Отмена удаления» (reducer/undo покрыт; перетаскивание мышью и кнопка «Отменить» в UI — ручной сценарий). `tests/test_requirements_coverage.py` (6): ровно одна строка матрицы на сценарий, все Requirement покрыты, статусы и обоснования валидны (covered/partial — ссылка на тест, partial/manual — «ручн…»), gap-строк нет, сводка совпадает с подсчётом. Вне матрицы: Playwright e2e (2 спеки, `npm run test:e2e`), реальный Celery beat/воркер, реальный перезапуск сервера, реальный LLM-judge с ключом, реальный прогон CI.
**Проверки (25.12.2026).** `manage.py check` — 0 issues; `makemigrations --check --dry-run` — No changes detected; `manage.py test agent_builder --parallel 4 --verbosity=1` — Ran 773 tests, OK (skipped=1) (729 + 44); фронтенд: `npm run lint` — чисто, `npm run typecheck` — чисто, `npm test` — 23 файла / 272 теста OK (252 + 20), `npm run build` — OK. Сеть/реальные LLM не использовались, dev-база не затрагивалась, зависимости/модели/миграции не менялись.

## Финальная синхронизация: сводка и проверки (волна 9, шаги 9.5–9.8)

**Состав.** Приложение `agent_builder`: модели `AgentGraph`, `AgentGraphVersion`,
`AgentRun`, `AgentRunEvent`, `AgentTraceSpan`, `AgentAuditLog`; миграции
`agent_builder.0001`–`0004` (`0004_agentrun_trace_purged_at`) и `ai_checks.0022`
(`LLMCallLog.Purpose.AGENT_BUILDER`). Домен (`domain/`): схема графа и валидация,
инструменты, LLM-адаптер, ограждения, маскирование, рантайм. Сервисы: графы и
версии, запуск/отмена/resume, исполнение, запросы, спаны, ретеншн, аудит,
LLM-judge. API: 13 маршрутов `/agent-builder/api/...` + 4 Django-страницы
(`/agent-builder/` → редирект, `/agent-builder/graphs/<id>/edit/`,
`/agent-builder/runs/`, `/agent-builder/runs/<id>/`). Права: чтение — `admin`,
`gip`, `developer`, `viewer`, `manager`, `normocontrol`, `checker` своей
компании; запись/запуск/отмена/resume — `admin`/`gip`; компания — только из
`request.user.userprofile.company`, чужой id → 404. Лента/трасса: события по
`after_seq`, маскирование при записи и чтении, тексты промптов/ответов LLM не
хранятся. Ретеншн: `AGENT_BUILDER_TRACE_RETENTION_DAYS` (по умолчанию 30),
`agent_builder.purge_traces` (beat 03:15), `AgentRun.trace_purged_at`.
Сторож: `agent_builder.sweep_runs` (beat каждую минуту,
`AGENT_BUILDER_HUMAN_TIMEOUT_SECONDS`=3600,
`AGENT_BUILDER_HEARTBEAT_TIMEOUT_SECONDS`=300). Внешние HTTP-инструменты:
allowlist `AGENT_BUILDER_HTTP_ALLOWED_DOMAINS` (пусто = отказ всем). React-остров
`frontend/agent-builder/` (React 19, TypeScript 6, Vite 8, `@xyflow/react` 12,
ESLint, Vitest + RTL, Playwright, бюджет бандла gzip) — только в этом каталоге;
`static/agent_builder/` в git не коммитится; ADR —
`docs/adr/0001-react-island-agent-builder.md`.

**Фактические проверки (25.12.2026, волна 9B).** `manage.py check` — 0 issues;
`makemigrations --check --dry-run` — No changes detected;
`manage.py test agent_builder --parallel 4 --verbosity=1` — Ran 773 tests, OK
(skipped=1, LLM-judge без ключа); точечно `storage.tests.test_td3_js_critical
storage.tests.test_views storage.tests.test_feedback_ui --parallel 4` — Ran 90
tests, OK; фронтенд: `npm ci` — OK (241 пакет), `npm run lint` — чисто,
`npm run typecheck` — чисто, `npm test` — 24 файла / 273 теста OK (272 + 1 новый
регресс-тест StrictMode), `npm run build` — OK (entry `index.html`,
`assets/index-*`), `npm run size` — PASS (JS 494 965 Б raw / 151 070 Б gzip =
147.5 KiB ≤ 250 KiB; CSS 26 699 Б raw / 4 822 Б gzip = 4.7 KiB ≤ 50 KiB),
`npm run test:e2e` — 2 passed; `collectstatic --dry-run --noinput` — видны
`static/agent_builder/manifest.json`, `index.html` и `assets/index-*.js|css`
(12 файлов к копированию, 245 без изменений, exit 0); оба workflow валидны
(PyYAML: `agent-builder-frontend.yml` 11 шагов, `tests.yml` 8 шагов); diff
`tests.yml` против `fdc0c3e` пуст; `openspec validate visual-agent-builder` —
valid; `tasks.md` — 77/77 `[x]`. CI на GitHub не запускался (пуша нет).

**Найдено и исправлено при финальном прогоне.** `npm run test:e2e` сначала дал
1 failed / 1 passed: в `human-approval.spec.ts` после загрузки редактора
уходил лишний `POST /validate/` (React `StrictMode` в dev дважды запускает
эффект на монтировании, и `firstRender`-гард в `useServerValidation` срабатывал
только один раз). Исправлено в `src/graph/useServerValidation.ts`: стартовый
граф сравнивается по ссылке (`initialGraph`/`graphChanged` — «граф ещё не
меняли»), добавлен регресс-тест `src/graph/useServerValidation.test.tsx`
(под `StrictMode`). После исправления `npm test` — 273 OK, `test:e2e` — 2 passed.
Поведение в production не менялось (StrictMode — только dev), контракт API нет.

**Не проверялось вручную / внешние остатки.** Реальный браузер против
Django-сервера и PostgreSQL (WebSocket-less опрос на живом сервере): drag узла
мышью, переподключение ребра мышью, нативный диалог выбора файла; боевой
Celery beat/реальная очередь; реальный ключ LLM-judge; реальный прогон GitHub
Actions; внешний приёмочный аудит; push/merge/деплой/миграции прода.
