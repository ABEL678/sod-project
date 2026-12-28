# SPINE_CONTRACTS_K7_AGENT_BUILDER — контракт К7 «Конструктор агентов», редакция 1.4

**Статус:** действует (спецификация-источник для волны 2.1B change `gip-agent-builder-integration`).
**Дата:** 25.12.2026. **Автор:** backend-инженер (волна 2.1A, ветка `feat/agent-builder-k7`).
**Основание:** `gip-agent-builder-integration` — `design.md` §1 («Контракт К7 в `external_api` СОД»),
§2 («Контекст внешнего запуска»), §7 («Безопасность»), §8 («Тестирование и выкатка»);
`specs/agent-builder-external-api/spec.md`; `tasks.md` 1.2–1.5, 2.1–2.6.
**Связь с основным документом:** контракты К0–К6 — `docs/SPINE_CONTRACTS_K1_K5.md` (ред. 2.7).
К7 **не меняет** К0–К6: он наследует общий транспорт §2, конверт ошибок §2.2, коды §2.3,
scopes §2.1 и идемпотентность §7 основного документа и добавляет собственный раздел.

**Границы волны 2.1A (что уже есть в коде):**
- scope `agent:read`, `agent:write`, `agent:run`, `agent:resume` в `ApiToken.Scope`
  (`external_api/models.py`; миграция `external_api.0002_scope_agent_builder` — только
  choices, `operations = []`, схема БД не меняется: `ApiToken.scopes` — `JSONField`);
- поля контекста запуска `AgentRun.source` (`sod`|`gip`, default `sod`),
  `project_external_id`, `actor_external_id`, `on_behalf_of` (`agent_builder/models.py`,
  миграция `agent_builder.0005_agentrun_actor_external_id_agentrun_on_behalf_of_and_more`);
- доменный `ExecutionContext` (`agent_builder/domain/runtime/context.py`) с проверкой
  `source` по перечню и фильтрацией инструментов по `source` в реестре
  (`adapters/tools/registry.py`, `Tool.sources`) и в исполнении (`services/execution.py`).

**Что реализовала волна 2.1B (ред. 1.1, 25.12.2026):** сериализаторы и вьюхи
`external_api/k7_*.py`, `external_api/views_k7.py`, URL `/api/v1/agent-builder/*`
(`external_api/urls.py`), идемпотентность `POST runs/` (модель `AgentRunIdempotency`,
миграция `external_api.0003`), запись реестра `object_type="project"` (выбор в
`SpineExternalId.ObjectType`, миграция `storage.0076`), проверка `project_external_id`
по реестру, аудит внешних действий, контрактные тесты
`external_api/tests/test_k7_agent_builder_api.py` (51 тест). Уточнения реализации
(ред. 1.1) отмечены ниже в §3.1, §3.4, §5, §6, §7; маршруты и коды — как в ред. 1.

**Редакция 1.2 (25.12.2026, волна 2.6):** маршруты, поля и коды К7 не менялись.
Добавлены общие JSON-фикстуры запросов/ответов К7 (`agent_builder/contracts/k7/`,
19 файлов + `manifest.json` с SHA-256; байт-в-байт копия в GIP
`backend/tests/fixtures/k7/`), контрактные тесты формы реальных ответов
(`external_api/tests/test_k7_contract_fixtures.py`), раздел §12 «Выкатка, откат и
smoke»; на стороне GIP — сквозной сценарий BFF → мок СОД, страж токена/URL СОД в
бандле и ответах BFF (см. `docs/AGENT_BUILDER_INTEGRATION.md` GIP-репозитория, §8).

**Редакция 1.3 (26.12.2026, необязательные находки аудита этапа 2 — F-2/F-3):** маршруты,
поля и коды К7 не менялись. §3.1: `templates/` отдаёт только глобальные встроенные шаблоны —
шаблоны своей компании вне объёма v1 (отдельное изменение). §5.1: зафиксирован фактический
порядок проверок `POST runs/` — разбор тела и валидация схемы (`parse_run_create`) выполняются
до быстрого пути идемпотентности (повтор с невалидным телом → `422`, а не `409`/`200`).

**Редакция 1.4 (28.12.2026, синхронизация с кодом — без изменения маршрутов и кодов):**
§2: `X-Request-Id` в К7 не реализован (не читается и не возвращается) — убран из обещаний
заголовков; §3.1: `templates/` отдаёт 27 глобальных системных шаблонов (3 файловых
`builtin:<slug>` + 24 должностей `institute:<code>`), у обоих видов `builtin: true` —
признак системного (не компанийного) шаблона, а `institute:*` дополнительно различается
по `id`/`metadata`/`origin`; §3.1–§3.2: зафиксированы фактические границы целочисленных
селекторов и `base_version` в СОД и отличие от BFF ГИП (`ge=1` только в BFF); §5.1:
имя вьюхи `K7RunListView` (было ошибочно `K7RunListCreateView`).

---

## 1. Назначение и границы

К7 «Конструктор агентов» — внешняя REST-поверхность конструктора ИИ-агентов СОД
(приложение `agent_builder`) для ГИП-Ассистента и других продуктов экосистемы. Живёт
в `external_api` рядом с К0–К6 и использует ту же аутентификацию (`ApiToken`),
конверт ошибок и правила идемпотентности.

- Компания (tenant) — **только** `ApiToken.company`; `company_id`/`company` в теле,
  query или заголовках не читаются и игнорируются.
- Внутренний API `/agent-builder/api/` (сессия+CSRF, роли `admin`/`gip`, конверт
  `{code, message, issues}`) **не публикуется** и К7 не является: у него другая
  аутентификация и другой конверт ошибок.
- Все ответы К7 несут `schema_version: "agent-builder-v1"`. Ломающее изменение
  обязательных полей или кодов — только через `agent-builder-v2`.
- Направление потока: ГИП-Ассистент → СОД (управление графами, запусками, HITL);
  СОД → ГИП-Ассистент — только ответы на запросы, без webhooks (наблюдение — опросом).
- К0–К6 не меняются: их маршруты, схемы, коды и потребители остаются как в
  `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.7.

## 2. Транспорт, аутентификация, scopes

| Элемент | Значение |
|---|---|
| База | `{SPINE_BASE_URL}/api/v1/agent-builder/…` (`SPINE_BASE_URL` включает `/api/v1`) |
| Аутентификация | `Authorization: Bearer <token>`; `ApiToken` (SHA-256, `scopes`, `is_active`, `expires_at`); компания = `ApiToken.company` |
| Нет/невалиден/отозван/истёк токен | `401` `unauthorized` |
| Нет требуемого scope | `403` `forbidden`, операция не выполняется |
| Заголовки | `Idempotency-Key` (обязателен только для `POST runs/`, ≤100), `Content-Type: application/json`. `X-Request-Id` в К7 **не реализован** (не читается и не возвращается ответом; в общем §2 основного документа он остаётся рекомендацией для К0–К6) |
| Версия схемы | `schema_version: "agent-builder-v1"` в каждом успешном ответе |
| Время | ISO-8601 UTC с `Z` |

### 2.1. Scopes `agent:*` → маршруты

| Scope | Маршруты |
|---|---|
| `agent:read` | `GET graphs/`, `GET graphs/{id}/`, `GET templates/`, `GET runs/`, `GET runs/{id}/`, `GET runs/{id}/events/`, `GET runs/{id}/trace/` |
| `agent:write` | `POST graphs/`, `PUT graphs/{id}/`, `POST validate/` |
| `agent:run` | `POST runs/`, `POST runs/{id}/cancel/` |
| `agent:resume` | `POST runs/{id}/resume/` |

Правила: у токена может быть несколько `agent:*` scope; принцип минимальных прав — у
сервисного токена ГИП-Ассистента только `agent:*` (и, при необходимости, `tasks:read` для
К3–К5, но не наоборот). Новые scope не дают прав на К0–К6 и наоборот. Отзыв токена
(`is_active=false`) или `expires_at` в прошлом отключает интеграцию целиком (`401`).

### 2.2. Объект чужой компании / несуществующий

Любой граф, версия, запуск, событие, трасса или шаблон, не принадлежащий компании
токена (или несуществующий), — `404` с кодом конкретного объекта (`graph_not_found`,
`graph_version_not_found`, `run_not_found`, `project_not_found`) и **без раскрытия**
данных и признака существования. `403 forbidden` — только отсутствие scope.

## 3. Реестр маршрутов

Все пути — относительно `/api/v1/agent-builder/`. Ответы `2xx` — JSON-объекты с
`schema_version: "agent-builder-v1"`.

| Метод | Путь | Scope | Назначение | Успех |
|---|---|---|---|---|
| GET | `graphs/` | `agent:read` | Список графов компании (краткие карточки) | `200 {schema_version, graphs: [...], count}` |
| GET | `graphs/{id}/` | `agent:read` | Граф с текущей версией и `graph_json` | `200 {schema_version, graph: {...}}` |
| GET | `templates/` | `agent:read` | Только глобальные встроенные шаблоны (шаблоны своей компании — вне объёма v1) | `200 {schema_version, templates: [...], count}` |
| POST | `graphs/` | `agent:write` | Создать граф и версию 1 | `201 {schema_version, graph: {...}}` |
| PUT | `graphs/{id}/` | `agent:write` | Сохранить новую версию графа (`base_version`) | `200 {schema_version, graph: {...}, version: N}` |
| POST | `validate/` | `agent:write` | Валидация документа графа без сохранения | `200 {schema_version, valid, errors: [...], warnings: [...]}` |
| POST | `runs/` | `agent:run` | Создать запуск; **обязательный `Idempotency-Key`** | `201 {schema_version, run: {...}}`; повтор → `200` с тем же запуском |
| GET | `runs/` | `agent:read` | Список запусков компании (фильтры `status`, `graph`) | `200 {schema_version, runs: [...], count}` |
| GET | `runs/{id}/` | `agent:read` | Детали запуска (статус, итог, контекст) | `200 {schema_version, run: {...}}` |
| GET | `runs/{id}/events/?after_seq=N` | `agent:read` | События запуска порциями по возрастанию `seq` | `200 {schema_version, run_id, status, is_terminal, events: [...], next_after_seq, has_more}` |
| GET | `runs/{id}/trace/` | `agent:read` | Трасса запуска: спаны, события, итог (маскировано) | `200 {schema_version, run_id, ...trace}` |
| POST | `runs/{id}/cancel/` | `agent:run` | Отменить активный запуск | `200 {schema_version, run: {...}}` |
| POST | `runs/{id}/resume/` | `agent:resume` | Решение HITL для `paused_human`: `approve`/`reject`/`edit` | `200 {schema_version, run: {...}}` |

### 3.1. Графы и шаблоны

- Граф компании: `{id, name, description, mode, project, current_version, versions_count,
  created_at, updated_at}`; `GET graphs/{id}/` дополнительно отдаёт `graph_json`
  текущей (или запрошенной `?version=N`) версии и `version`.
- `POST graphs/`: `{name (≤255, обязательно), description?, mode? (workflow|agent|multi-agent,
  default workflow), project? (id проекта СОД своей компании; в К7 чужой/несуществующий →
  `404 project_not_found` без раскрытия), graph (документ `schema_version: 1` агентного
  графа)}`; создаётся граф + версия 1; документ проходит доменную `validate_graph` → ошибки
  `422 invalid_graph` со списком `errors[]` (формат замечаний конструктора: `severity`,
  `code`, `message`, `node_id`, `path`), граф не создаётся. Ответ `201`: `graph` —
  карточка + `version: 1` + `graph_json`, и `version: 1` верхним уровнем. `created_by`
  графа/версии при внешнем создании = `NULL` (инициатор — токен в аудите).
- `PUT graphs/{id}/`: `{graph_json, base_version}`; `base_version` ≠ текущей → `409
  state_conflict` (`details.reason="version_conflict"`, `details.current_version`), версия
  не создаётся. Ответ `200`: `{graph (карточка + version + graph_json), version: N}`.
- `POST validate/`: `{graph_json}` → `{valid, errors[], warnings[]}` (+ `count`), ничего не
  сохраняет; результат идентичен доменной валидации (`invalid_graph` не отдаётся — валидность
  выражается полем `valid`).
- `templates/`: только глобальные системные шаблоны — 27 штук: 3 файловых
  `builtin:<slug>` (источник — библиотека `frontend/agent-builder-editor/src/templates/data/*.json`,
  читается сервером на чтении) + 24 шаблона должностей `institute:<code>` (только должности
  матрицы v2 с навыками; см. `agent_builder/services/templates.py`). **`builtin: true` —
  признак системного (не компанийного) шаблона и стоит у обоих видов**; `institute:*`
  отличается по префиксу `id` и полю `metadata` (`position_code`, `title`, `origin`
  — `new`/`renamed`/`merged`, `functions`, `disciplines`, `stages`, `catalog_url`).
  Шаблоны своей компании — **вне объёма v1** (отдельное изменение): компанийских
  шаблонов в модели данных СОД нет и чужие данные не отдаются. Карточка шаблона:
  `{id, name, description, mode, builtin, graph_json}`; у `institute:*` дополнительно
  присутствует `metadata` (аддитивное поле, старые потребители могут его игнорировать).
- Время в ответах К7 — ISO-8601 UTC с `Z`.
- `mode`, `project` и `graph_json` — те же значения, что у внутреннего конструктора
  (`AgentGraph.Mode`, `agent_builder/domain/graph_schema.py`); К7 их не переопределяет.

### 3.2. Запуск: `POST runs/`

Тело:

```json
{
  "graph_version": 12,
  "input": {"query": "..."},
  "context": {
    "source": "gip",
    "project_external_id": "gip-project-uuid",
    "actor_external_id": "user-uuid",
    "on_behalf_of": "ivan@example.com"
  }
}
```

- Указание графа: `graph_version` **или** пара `graph` + `version` (как во внутреннем API);
  иначе `422 validation_error` (`details.field="graph_version"`). Чужая/несуществующая
  версия → `404 graph_version_not_found`.
- **Границы целых (фактическое поведение СОД и отличие от BFF ГИП):** в СОД К7
  `graph_version`, `graph`, `version` проверяются только на целочисленность (без `ge=1`);
  `0`/отрицательное значение не отклоняется схемой, а не находится в queryset компании →
  `404 graph_version_not_found`. В `PUT graphs/{id}/` СОД принимает `base_version` как
  целое `≥ 0` (отрицательное → `422 validation_error`; `0` проходит схему и при текущей
  версии ≠ 0 даёт `409 state_conflict`/`version_conflict`). BFF ГИП дополнительно
  валидирует `ge=1` для селекторов запуска и `base_version` (через BFF `0` → `422`);
  прямой вызов СОД эти `ge=1`-ограничения не накладывает.
- `input` — JSON-объект (по умолчанию `{}`); не объект → `422 validation_error`.
- Граф повторно валидируется доменной `validate_graph`; невалиден → `422 invalid_graph`
  с `errors[]`, запуск не создаётся.
- `Idempotency-Key` — обязателен (см. §6). Запуск создаётся `queued`; исполнение — воркером
  (`execute_run`), не в HTTP-запросе (исключение — dev-eager Celery, см. `deploy/DEPLOY.md`).
- Успех: `201`, `{schema_version, run: {...}}`; `run` — не меньше полей внутреннего
  `run_summary` (`id`, `status`, `graph_id`, `graph_version`, `project`, `input` (маскирован),
  `output` (маскирован), `error_code`, `error_message`, `tokens_in`, `tokens_out`,
  `cost_estimate`, `trace_purged_at`, `cancel_requested`, `created_by`, `created_at`,
  `started_at`, `finished_at`) плюс `context: {source, project_external_id,
  actor_external_id, on_behalf_of}`. Новые необязательные поля обратно совместимы.
- `project` запуска: проект СОД, найденный по `project_external_id` в реестре (§4);
  если `context` отсутствует — проект графа (как во внутреннем запуске).

### 3.3. Наблюдение: `runs/`, `runs/{id}/`, `events/`, `trace/`

- `runs/`: фильтры `status` (значения `AgentRun.Status`) и `graph` (id графа своей
  компании); неизвестный статус/нечисловой фильтр → `422 validation_error` (не 500).
  Строки — тот же `run` формат, что в §3.2.
- `runs/{id}/`: `run` с актуальным `status`, `output`, `error_code`, `error_message`,
  счётчиками, `context`.
- `events/?after_seq=N` (`N ≥ 0`, по умолчанию `0`; `limit` 1…MAX, по умолчанию
  как у внутреннего API — `DEFAULT_EVENT_LIMIT`): события с `seq > after_seq` в порядке
  возрастания `seq`; страница не дублирует ранее выданные события при повторном запросе
  с тем же курсором; ответ несёт `next_after_seq` (курсор следующей страницы, максимум
  `seq` выданных или `after_seq`) и `has_more`; `is_terminal` = статус не из активных.
  События маскированы (`mask_secrets`, лимит 1000); тексты промптов/ответов LLM не отдаются.
- `trace/`: спаны (`kind` node|llm|tool|guardrail|human, `status`, длительности, токены,
  `meta` маскирован), события и итог; сырые `input`/`output` и тексты LLM не отдаются
  (та же приватность, что у `trace_payload` внутреннего API).
- Порции и отсутствие дублей при повторном курсоре — обязательны (spec:
  «Наблюдение за запуском по курсору»).

### 3.4. Управление: `cancel/`, `resume/`

- Тело `cancel/` и `resume/` (оба необязательны) может нести внешнего инициатора:
  `actor_external_id` (≤100) и `on_behalf_of` (≤255) — строки/null; невалидны → `422
  validation_error` (`details.reason="invalid_initiator"`). Значения пишутся в аудит, а
  для `resume/` — в `actor` события `human.decision` (приоритет: тело → поля запуска).
- `POST runs/{id}/cancel/` (`agent:run`): активный запуск (`queued`|`running`|`paused_human`)
  → `cancelled` + `cancel_requested=true`; воркер не инициирует новые шаги. Терминальный
  запуск → `409 state_conflict` (`details.reason="run_terminal"`), состояние не меняется.
  Ответ — `run` в новом статусе.
- `POST runs/{id}/resume/` (`agent:resume`): тело `{decision: "approve"|"reject"|"edit",
  data?: object, comment?: string (≤500)}`; допустимо только для `paused_human`:
  - не `paused_human` → `409 state_conflict` (`details.reason="run_not_paused"`);
  - истёк `approval_timeout_ms` → `409 human_timeout` (`details.reason="human_timeout"`),
    запуск переведён в `failed`/`human_timeout`;
  - `edit` без `data` / неизвестное решение → `422 validation_error`
    (`details.reason="invalid_human_decision"`);
  - `approve`/`edit` → `running`, новая задача воркеру через `on_commit`;
    `reject` → `failed`/`human_rejected`.
  `on_behalf_of`/`actor_external_id` решения фиксируются в событии `human.decision`
  (поле `actor`) и в аудите (`AgentAuditLog`).

## 4. Поля `context` (контекст внешнего запуска)

| Поле | Тип | Обязательность | Правила |
|---|---|---|---|
| `source` | string enum | необязательно (default `"sod"`) | только `sod` \| `gip`; иное значение (включая `null`, число, строку с пробелом) → `422 validation_error`, `details.reason="invalid_source"`, `details.field="context.source"`, `errors.context.source[]`; запуск не создаётся |
| `project_external_id` | string ≤100 \| null | обязательно при `source="gip"` | проверяется по реестру `external_id` компании токена (см. ниже); при `source="sod"` не требуется и не должно быть непустым (`422 validation_error`, `details.reason="project_external_id_not_allowed"`) |
| `actor_external_id` | string ≤100 \| null | необязательно | внешний инициатор (UUID пользователя ГИП); пишется в `AgentRun` и аудит |
| `on_behalf_of` | string ≤255 \| null | необязательно | человекочитаемый инициатор (email/ФИО) для аудита; секреты/токены запрещены |

Дополнительно: `context` не объект → `422 validation_error`; неизвестное поле контекста →
`422 validation_error`, `details.reason="unknown_context_field"` (`errors.context.<field>`);
слишком длинная строка/не строка → `422 validation_error`, `details.reason="invalid_context"`.
Правила реализованы доменным `ExecutionContext.from_data` (`ExecutionContextError`),
сервис `create_run(context=...)` маппит её в `InvalidContextError` (422 `validation_error`,
`path="context.source"`/поле).

### 4.1. Проверка `project_external_id` по реестру `external_id`

`project_external_id` — идентификатор проекта **ГИП-Ассистента** (не PK СОД). СОД ищет
активную запись реестра `spine_external_id` (таблица `external_id`, §7.2 основного
документа) со условиями:

- `project__company = ApiToken.company` (чужая компания не проходит),
- `external_id = project_external_id`,
- `object_type = "project"` (запись типа «проект»; иной тип → не найдено),
- `is_active = true`.

Найдено → проект запуска = `row.project`. Не найдено (нет записи, чужая компания, запись
неактивна, другой `object_type`) → `404 project_not_found` (допустимо `422 validation_error`
с `details.reason="project_not_found"` — по spec «404 или 422»; нормативный ответ — **404**),
запуск не создаётся. Формат `external_id`: непустая строка ≤100; пустая/не строка →
`422 validation_error`. `source="gip"` без `project_external_id` → `422 validation_error`
(`details.reason="project_external_id_required"`). Реестр — единственный источник
соответствия; денормализованные поля моделей не используются.

### 4.2. Хранение и использование

- Контекст сохраняется в `AgentRun`: `source`, `project_external_id`, `actor_external_id`,
  `on_behalf_of` (nullable; `source` default `sod`). Запуски без контекста (внутренний
  API/UI этапа 1) получают `source="sod"` и `NULL` в остальных полях — обратная
  совместимость. Существующие запуски при миграции `agent_builder.0005` получают `sod`.
- `ExecutionContext` (`agent_builder/domain/runtime/context.py`, чистый домен): frozen
  dataclass (`source`, `project_external_id`, `actor_external_id`, `on_behalf_of`),
  `from_data()`/`to_dict()`/`is_external`/`allows_tool(tool)`, `ExecutionContextError(ValueError)`.
  В `AgentRun.state` контекст **не** пишется (state-контракт 5A/5B не меняется); читается
  `AgentRun.execution_context()`.
- Исполнение (`services/execution.py`): `_build_engine` берёт `run.execution_context()`,
  передаёт `source` в `build_default_tools(..., source=...)` и `context` в
  `RuntimeEngine(..., context=...)`. Неизвестный `source` в БД (дрейф данных) → запуск
  `failed` с `error_code="invalid_context"` (без шагов).
- Инструменты: `Tool.sources` (`None` — нейтрален, доступен всем; `('gip',)` — только
  GIP). `ToolRegistry.for_source(source)` / `build_default_tools(source=...)` /
  `get_tool(source=...)` фильтруют: при `source="sod"` GIP-инструменты отсутствуют и в
  `specs()` (LLM их не видит), и в `get()/require()` (`tool_call` → `tool_unavailable`);
  при `source="gip"` — доступны. Production-инструменты GIP (`gip_tools.py`, адаптер к
  `agent-gateway`) — волна 4.3; в 2.1A точку фильтрации закрывает фиктивный инструмент
  с `sources=('gip',)` в тестах.

## 5. Конверт ошибок и коды

Конверт — общий конверт спайна (§2.2 основного документа):

```json
{"status": "error", "code": "validation_error", "error": "человеческий текст",
 "details": {"reason": "invalid_source", "field": "context.source"},
 "errors": {"context.source": ["Неизвестный source контекста исполнения: ..."]}}
```

`details` необязателен; `errors` — карта поле→сообщения (для 422) или `{"non_field_errors": [...]}`.
Исключение — `422 invalid_graph`: `errors` (и дубль `details.issues`) — **список** замечаний
конструктора `[{severity, code, message, node_id, path, ...}]` (§3.1, §5.1); это
уточнено реализацией 2.1B (ред. 1.1).
Токен, заголовок `Authorization`, тексты промптов/ответов LLM и сырые секреты в конверт,
ответы и аудит **не попадают**; значения маскируются `mask_secrets`.

### 5.1. Коды К7 (расширение перечня §2.3, К0–К6 не затрагивает)

| HTTP | `code` | Когда |
|---|---|---|
| 400 | `validation_error` | нечитаемое тело/неверный Content-Type; общий сбой схемы запроса |
| 401 | `unauthorized` | нет/невалиден/отозван/истёк токен |
| 403 | `forbidden` | нет требуемого scope (`agent:read`/`agent:write`/`agent:run`/`agent:resume`) |
| 404 | `graph_not_found` | граф не найден или чужой компании |
| 404 | `graph_version_not_found` | версия графа не найдена (или чужая) |
| 404 | `run_not_found` | запуск не найден или чужой компании |
| 404 | `project_not_found` | `project_external_id` отсутствует в реестре компании / не тип «проект» / неактивен |
| 409 | `idempotency_conflict` | тот же `Idempotency-Key`, другое тело (`payload_hash` разошёлся) |
| 409 | `state_conflict` | доменное противоречие: отмена терминального (`details.reason="run_terminal"`), resume не в `paused_human` (`"run_not_paused"`), `base_version` ≠ текущей (`"version_conflict"`), несовместимое состояние чужого процесса |
| 409 | `human_timeout` | истёк `approval_timeout_ms` при `resume/`; запуск → `failed`/`human_timeout` |
| 422 | `validation_error` | неизвестный/некорректный `source`, неверный `context`, отсутствует `Idempotency-Key` (`details.reason="idempotency_key_required"`), `edit` без `data` (`"invalid_human_decision"`), неизвестный статус-фильтр, неверный курсор `after_seq` |
| 422 | `invalid_graph` | документ графа/версии не прошёл доменную валидацию; `errors[]` — замечания конструктора; запуск/версия не создаются |
| 422 | `payload_rejected` | `Idempotency-Key` длиннее 100 (как §2/§7.3 основного документа) |
| 429/500/503 | `rate_limited`/`internal_error`/`unavailable` | как в §2.3 основного документа |

Примечания: для 404 в К7 отдаётся конкретный доменный код (не общий `not_found`);
`details.reason` дублирует причину для 409/422. Перечень кодов §2.3 расширяется только
этими значениями — потребители К0–К6 их не видят на своих маршрутах.

**Порядок проверок на маршрутах К7:** аутентификация (`401`) → scope (`403`) → схема
запроса/`context` (`422`) → объект компании (`404`) → доменные правила состояния
(`409`/`422`). На `POST runs/` (фактический порядок, сверено с `external_api/views_k7.py`
`K7RunListView.post`, ред. 1.4; ранее ошибочно `K7RunListCreateView`): токен (`401`) → `agent:run` (`403`) → `Idempotency-Key`
(нет/пуст → `422 idempotency_key_required`, длиннее 100 → `422 payload_rejected`) → разбор тела
`parse_run_create` и валидация схемы (`graph_version` либо `graph`+`version`, `input`/`context` —
объекты; `422`) → хеш `payload_hash` и поиск ключа (тот же хеш → `200` повтор, другой →
`409 idempotency_conflict`) → `parse_context` (`422`) → `project_external_id` по реестру
(`404 project_not_found`) → версия графа (`404`) → валидация графа и создание запуска
(`422 invalid_graph` / `201`).

## 6. Идемпотентность `POST runs/`

По образцу К1/К2 (§7 основного документа), но заголовок **обязателен**:

| Ситуация | Ответ | Побочный эффект |
|---|---|---|
| нет `Idempotency-Key` или пустой | `422 validation_error`, `details.reason="idempotency_key_required"` | нет; запуск не создаётся |
| `Idempotency-Key` длиннее 100 | `422 payload_rejected` | нет |
| ключ новый | `201`, создаётся запуск | ровно один запуск, одна постановка `execute_run` |
| тот же ключ, тот же хеш тела | `200` с тем же `run` (тот же `id`), повтор не исполняется | нет второго запуска |
| тот же ключ, другой хеш тела | `409 idempotency_conflict` | существующий запуск не меняется, новый не создаётся |

- `payload_hash = sha256(canonical_json({graph_version | graph+version, input, context}))`
  (canonical JSON: ключи сортированы, без пробелов, `ensure_ascii=false`, как §2 основного
  документа); в хеш входят все поля, влияющие на запуск, включая `context`.
- Область ключа — компания токена и маршрут `POST runs/`; TTL — 24 часа (§7.3).
- Хранение (реализовано, 2.1B): модель `AgentRunIdempotency` (`external_api/models.py`,
  миграция `external_api.0003`): `company` FK, `token` FK (SET_NULL, для трассировки),
  `run` OneToOne `AgentRun` (CASCADE), `call_key` (≤100), `payload_hash` (64 hex),
  `created_at`; уникальность `(company, call_key)` — `uniq_ext_agent_run_idem_key`.
  Окно 24 ч считается по `created_at`: по истечении тот же ключ снова создаёт новый запуск
  (запись ключа заменяется в транзакции). Сырой ключ в аудит не пишется — только его
  SHA-256 (`details.idempotency_key_hash`).
- `GET`-маршруты, `cancel/`, `resume/`, `validate/`, `PUT graphs/{id}/` идемпотентны
  по природе/доменным правилам (повтор cancel терминального → `409 state_conflict`;
  повтор resume после перехода из `paused_human` → `409 state_conflict`); `POST graphs/`
  не идемпотентен (ключ не обязателен; повтор создаёт новый граф — клиент использует
  `Idempotency-Key` на свой выбор, но семантика для `POST graphs/` в v1 не гарантируется).

## 7. Аудит внешних действий

Каждое внешнее действие пишется в `AgentAuditLog` (таблица `agent_builder_agentauditlog`):
`company` (из токена), `actor` = `NULL` (внешний инициатор не является пользователем Django),
`run` (для действий над запуском), `action`, `details` (только безопасные метаданные),
`created_at`.

| `action` | Объект (`details.object`) | Инициатор (`details`) |
|---|---|---|
| `agent.graph.create` | `{"type": "graph", "id": ..., "version": 1}` | `token_id`, `token_prefix`, `source`, `actor_external_id`, `on_behalf_of` |
| `agent.graph.update` | `{"type": "graph", "id": ..., "version": N}` | то же |
| `agent.validate` | `{"type": "graph", "id": null}` | то же |
| `agent.run.create` | `{"type": "run", "id": ...}` | то же + `project_external_id`, `idempotency_key_hash` (хеш, не сырой ключ) |
| `agent.run.cancel` | `{"type": "run", "id": ...}` | `token_id`, `token_prefix`, `source`, `actor_external_id`, `on_behalf_of` |
| `agent.run.resume` | `{"type": "run", "id": ..., "decision": "..."}` | то же + `decision` |

Уточнение 2.1B: `details.source` — `context.source` для `agent.run.create`, `run.source`
для cancel/resume и `"external_api"` для графовых действий/`validate` (у токена нет
собственного поля source); `details.company_id` дублирует колонку `company`. В
`details.token_id`/`token_prefix` добавляются после `mask_secrets` (имена ключей содержат
слово `token` и иначе были бы замаскированы); сам токен и `token_hash` не пишутся.

Требования: `details` содержит идентификатор токена (числовой `token_id` и `token_prefix`,
**не** сам токен и не `token_hash`), компанию (колонка `company`), действие, объект,
внешнего инициатора (`actor_external_id`, если передан) и `on_behalf_of`; для решений HITL
инициатор дублируется в событии `human.decision` (`actor`) и времени решения
(`finished_at`/`created_at` события). В аудит и ответы **не** пишутся секреты, токены,
заголовки `Authorization`, тексты промптов и ответов LLM; `input`/`output`/аргументы
инструментов — только маскированные (`mask_secrets`).

## 8. Запрет секретов и текстов; приватность

- Ответы К7, события, спаны, трасса и аудит не содержат секретов и текстов промптов/ответов
  LLM (правило run-observability конструктора); `input`/`output` маскируются на чтении.
- Токен — только в заголовке `Authorization`; в логи, аудит, события, ошибки не попадает.
- Ошибки не раскрывают стек, SQL, имена внутренних таблиц и существование чужих объектов.
- `on_behalf_of` — человекочитаемая строка; если в ней окажется секрет — маскируется
  `mask_secrets` перед записью в аудит.

## 9. Обратная совместимость и версионирование

- `schema_version: "agent-builder-v1"` — обязателен во всех `2xx` ответах К7.
- Новые необязательные поля запросов/ответов добавляются без смены версии; неизвестные
  необязательные поля запроса игнорируются (кроме `context`: неизвестное поле контекста →
  422, см. §4).
- Изменение обязательных полей, кодов ошибок или семантики — только `agent-builder-v2`
  (параллельный маршрут/заголовок `Accept-Schema-Version`).
- К0–К6 (ред. 2.7) не меняются; общий конверт ошибок §2.2 и коды §2.3 не переписываются —
  только расширяются кодами К7 (§5.1).
- Существующие запуски и внутренний API этапа 1: `AgentRun.source` default `sod`; внутренний
  `run_summary` не меняет состав полей; внутренний `POST /agent-builder/api/runs/`
  принимает необязательный `context` (валидируется тем же `ExecutionContext`; ошибка →
  `422 validation_error` в конверте внутреннего API `{code, message, issues}`).

## 10. Трассируемость к spec (agent-builder-external-api)

| Требование spec | Раздел К7 |
|---|---|
| Сервисный доступ по токену и scope (403/404, `company_id` игнорируется) | §2, §2.1, §2.2 |
| Привязка проекта GIP к проекту СОД (`project_external_id`, 404/422) | §4, §4.1 |
| Контекст запуска (`source`, `actor_external_id`, `on_behalf_of`; неизвестный source → 422) | §4, §4.2 |
| Идемпотентность создания запуска (ключ, повтор → тот же запуск, 409) | §6 |
| Чтение графов и шаблонов (agent:read/agent:write, чужие → 404) | §3, §3.1 |
| Наблюдение по курсору `after_seq` (порядок, без дублей, чужие → 404) | §3.3 |
| Отмена и HITL (`agent:run`/`agent:resume`, 409 `state_conflict`, `human_timeout`) | §3.4, §5.1 |
| Аудит внешних действий (токен, компания, действие, объект, инициатор; без секретов) | §7, §8 |
| Версионирование и конверт ошибок (`schema_version`, `{status, code, error, details?, errors}`, неизвестное необязательное поле) | §5, §9 |

## 12. Выкатка, откат и smoke (волна 2.6, задачи 7.4, 7.7)

Прод-действия выполняет владелец (или агент — только с его явным подтверждением);
в волне 2.6 они не выполнялись. Порядок:

1. **СОД API (+миграции).** Выкатить ветку `feat/agent-builder-k7`; `manage.py migrate`
   (К7 добавляет: `external_api.0002` — только choices scope, `external_api.0003` —
   таблица `AgentRunIdempotency`, `storage.0076` — только choices `object_type=project`,
   `agent_builder.0005` — поля контекста запуска `source`/`project_external_id`/
   `actor_external_id`/`on_behalf_of`). Проверка готовности:
   `GET {SPINE_BASE_URL}/agent-builder/graphs/` с действующим токеном →
   `200` и `schema_version: "agent-builder-v1"`.
2. **Сервисный токен со scopes.** Выпустить `ApiToken` компании-владельца с
   `agent:read`, `agent:write`, `agent:run`, `agent:resume`; значение — только в
   окружение GIP (`SOD_AGENT_BUILDER_TOKEN`), не в репозиторий и не в браузер.
   Для инструментов GIP (обратное направление) — отдельный сервисный токен GIP со
   scope `agent-tools:*` и `SOD_AGENT_BUILDER_PROJECT_MAP` (привязка проекта GIP к
   `project_external_id` реестра СОД).
3. **GIP backend (+alembic).** Выкатить ветку `feat/agent-builder-integration`;
   из `backend/` — `alembic upgrade head` (голова `b1c2d3e4f5a6`, таблица
   `agent_tool_audit`); задать `SOD_BASE_URL`, `SOD_AGENT_BUILDER_TOKEN`,
   `SOD_AGENT_BUILDER_SCOPES`, `SOD_AGENT_BUILDER_PROJECT_MAP`; флаг
   `SOD_AGENT_BUILDER_ENABLED` на первом шаге — `false`.
4. **GIP frontend.** `cd frontend; npm ci; npm run build` → выкатить `dist/`.
   Страж `backend/tests/test_agent_builder_secret_guard.py` (порядок build→test)
   подтверждает, что в бандле нет токена и URL СОД.
5. **Включение флага.** `SOD_AGENT_BUILDER_ENABLED=true` (GIP) → перезапуск GIP
   backend; при использовании инструментов GIP — `AGENT_BUILDER_GIP_ENABLED=true`
   и `AGENT_BUILDER_GIP_*` в СОД.

**Откат.**

- Быстрый: `SOD_AGENT_BUILDER_ENABLED=false` → вкладка «Агенты» недоступна,
  BFF-маршруты отвечают `503` (`agent_builder_disabled`), запросов в СОД нет.
- Полный: деактивировать/отозвать сервисный токен СОД (`ApiToken.is_active=false`)
  → СОД отвечает `401`, BFF — `403`/`503`; при необходимости снять привязку
  `SOD_AGENT_BUILDER_PROJECT_MAP` и выкатить предыдущие версии GIP/СОД.
- **Данные в СОД остаются** (графы, версии, запуски, события, аудит, записи
  идемпотентности); откат миграций не требуется, удаление данных не выполняется.

**Smoke после включения флага** (в тестах покрыто; живой прогон — на приёмке):
вкладка «Агенты» → список графов → запуск (с `context`: `source='gip'`,
`project_external_id`, `actor_external_id`, `on_behalf_of`) → опрос событий
`after_seq` → HITL `resume approve` → `succeeded`. При выключенном флаге вкладка и
действия недоступны (GIP-тесты 6.5), при включённом сценарий проходит в
`frontend/e2e/agent-workspace.spec.ts` (Playwright, замоканный BFF) и
`backend/tests/test_agent_builder_contract_flow.py` (BFF → мок СОД).

**Контрактные фикстуры и страж (7.1, 7.3).** Общие фикстуры —
`agent_builder/contracts/k7/` (19 JSON: `graph_list`, `graph_detail`, `validate`,
`run_create.request/response`, `run_detail`, `run_list`, `events`, `resume.request/
response`, 8 ошибок `401/403/404/409×2/422×3` + `manifest.json` с SHA-256).
`external_api/tests/test_k7_contract_fixtures.py` (16 тестов) сверяет форму
реальных ответов К7 — набор полей и типы значений на всех уровнях, стабильные
`schema_version`/`code`/`status`/`reason` — и ловит переименование поля в
самопроверке. GIP `backend/tests/test_agent_builder_k7_contract.py` разбирает те же
файлы DTO/адаптером/клиентом (16 тестов) и падает при мутации поля фикстуры в
памяти. `backend/tests/test_agent_builder_secret_guard.py` сканирует
`frontend/dist/assets/*.js|css` и ответы BFF на значение токена/URL СОД из env
(синтетическая канарейка — в самопроверке).

## 11. Журнал

| Дата | Волна | Что |
|---|---|---|
| 25.12.2026 | 2.1A | Контракт К7 описан (этот файл) — спецификация-источник для 2.1B; указатель в `docs/SPINE_CONTRACTS_K1_K5.md`. Код: scopes `agent:*` (`external_api/models.py`, миграция `external_api.0002` — только choices), контекст `AgentRun` (`agent_builder/models.py`, миграция `agent_builder.0005`), доменный `ExecutionContext` и фильтрация инструментов по `source`. Маршруты К7 — 2.1B. |
| 25.12.2026 | 2.1B (план) | `external_api` сериализаторы/вьюхи/URL `/api/v1/agent-builder/*`, идемпотентность, реестр `project_external_id`, аудит, контрактные тесты `external_api/tests/test_k7_agent_builder_api.py`; `docs/ARCHITECTURE.md` — маршруты К7. |
| 25.12.2026 | 2.1B (факт, ред. 1.1) | Маршруты К7 реализованы (`external_api/views_k7.py`, `k7_*.py`, `external_api/urls.py`); идемпотентность — модель `AgentRunIdempotency` (`external_api.0003`, окно 24 ч, `(company, call_key)`); реестр проектов — выбор `SpineExternalId.ObjectType.PROJECT` (`storage.0076`, только choices); аудит — `external_api/k7_audit.py` (`agent.graph.create/update`, `agent.validate`, `agent.run.create/cancel/resume`, `actor=None`); тесты — `external_api/tests/test_k7_agent_builder_api.py` (51, OK). Уточнения: `invalid_graph.errors` — список замечаний; `templates/` — встроенные шаблоны библиотеки; `cancel/resume` принимают `actor_external_id`/`on_behalf_of` в теле. |
| 25.12.2026 | 2.6 (факт, ред. 1.2) | Контракт не менялся. Общие фикстуры К7 `agent_builder/contracts/k7/` (19 файлов + `manifest.json`, копия в GIP `backend/tests/fixtures/k7/`), `external_api/tests/test_k7_contract_fixtures.py` (16 OK; реальные ответы К7 соответствуют фикстурам), §12 «Выкатка, откат и smoke». Проверки СОД: `manage.py check` — 0 issues; `makemigrations --check --dry-run` — `No changes detected`; `manage.py test external_api.tests.test_k7_agent_builder_api agent_builder --parallel 4 --verbosity=1` — Ran 915 tests, `OK (skipped=1)`. GIP-сторона — `docs/AGENT_BUILDER_INTEGRATION.md` §8. |
| 26.12.2026 | 2.7 (факт, ред. 1.3; F-2/F-3) | Необязательные находки аудита этапа 2. F-2: `templates/` — только глобальные встроенные шаблоны; шаблоны своей компании **вне объёма v1** (отдельное изменение) — §3, §3.1 (код не менялся, спека ГИП синхронизирована). F-3: §5.1 — зафиксирован фактический порядок `POST runs/`: `Idempotency-Key` (наличие/длина) → `parse_run_create` (схема тела, `422`) → хеш/идемпотентность (повтор `200` / `409`) → `parse_context` → реестр проекта → версия графа → валидация/создание; повтор с невалидным телом → `422`. Код, маршруты и коды не менялись. |
| 28.12.2026 | 1.4 (синхронизация с кодом) | Код не менялся: исправлено имя вьюхи в §5.1 (`K7RunListView`), §2 — `X-Request-Id` помечен как не реализованный в К7, §3.1 — 27 шаблонов (3 `builtin:*` + 24 `institute:*`), `builtin: true` = системный шаблон, различие по `metadata`/`origin`, §3.1–§3.2 — фактические границы целых в СОД (`base_version ≥ 0`, селекторы без `ge=1`) и отличие от BFF ГИП. |
