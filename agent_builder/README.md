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
.venv\Scripts\python.exe manage.py test agent_builder --parallel 4 --verbosity=1
```

Полный и серийные прогоны тестов запрещены (AGENTS.md, п. 4) — локально
запускаются только затронутые приложения.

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

## Документы

- ADR о React-острове: `docs/adr/0001-react-island-agent-builder.md`
- Change: `openspec/changes/visual-agent-builder/`
- Записи журнала: `docs/PROGRESS.md`, раздел «Конструктор ИИ-агентов
  (agent_builder)»
