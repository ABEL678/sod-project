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

## Документы

- ADR о React-острове: `docs/adr/0001-react-island-agent-builder.md`
- Change: `openspec/changes/visual-agent-builder/`
- Записи журнала: `docs/PROGRESS.md`, раздел «Конструктор ИИ-агентов
  (agent_builder)»
