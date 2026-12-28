# Design: Контракт настроек агента — документ конфигурации и строгая схема настроек

> Пересмотр по вердикту аудита `docs/audit/2026-12-28-agent-config-contract-r2.md`:
> закрыты 1 BLOCKER, 8 MAJOR и замечания MINOR/INFO.

## Context

Мотивация — `proposal.md` (Why). Требования — дельта-спеки
`agent-config-document`, `settings-schema`, `graph-validation`. Факты кода,
определяющие решения:

- `agent_builder/domain/graph_schema.py`: `SETTINGS_KEYS`, `LIMIT_DEFAULTS`,
  `NODE_LIMIT_KEYS`, `coerce_limit`, `GraphSchemaError`. `parse_graph` набирает
  `settings` только из `SETTINGS_KEYS` (неизвестные ключи отбрасываются);
  `normalize_graph` собирает `settings` заново и материализует
  `NODE_LIMIT_KEYS` в `data` каждого узла (включая `start`/`end`). Рантайм
  читает лимит узла раньше лимита графа (`runtime/agent.py`,
  `runtime/tooling.py`).
- `agent_builder/domain/validation/`: `validate_graph` проверяет исходный граф
  (`raw = parse_graph(data)`); `ValidationIssue` (`severity`, `code`, `message`,
  `node_id`, `path`, `edge_id`, `nodes`) и helpers `error()`/`warning()` с
  фиксированными позиционными аргументами. `fields.py::check_limits`:
  `REQUIRED_SETTINGS_LIMITS = ('max_steps', 'max_tokens', 'timeout_ms',
  'retries')` → предупреждение `missing_limit`, если ключа нет в исходных
  `settings`; `NODE_LIMIT_CHECK_KEYS = ('max_steps', 'max_tokens', 'timeout_ms',
  'retries', 'approval_timeout_ms')` → построчная проверка положительности;
  `max_handoffs`/`max_cost` — положительные; `stop_rule` — непустая строка или
  непустой объект/список (`invalid_field`); `token_budget_exceeded`; в режиме
  `agent` у llm-узла без `max_steps` — `missing_limit`. `check_secrets`
  сканирует только `data` узлов. `ISSUE_CODES`.
- `agent_builder/services/graphs.py`: `save_version(company, graph_id,
  graph_json, base_version, user)` — `transaction.atomic()` + `select_for_update`
  строки `AgentGraph`; `_append_version` сверяет `base_version` и бросает
  `GraphVersionConflictError` (409); сохранение = `validate_graph` →
  `normalize_graph` → неизменяемая `AgentGraphVersion` (`InvalidGraphError` →
  422).
- `agent_builder/services/templates.py::institute_position_code_for_document`
  сравнивает `normalize_graph` документа с шаблонами (полное сравнение).
- `agent_builder/models.py`: `AgentGraph(company, project, position)` —
  уникальности `(company, position)` нет; `AgentRun.graph_version` (FK
  `AgentGraphVersion`, `related_name='runs'`), `company`, `status`,
  `created_at`; поля модели у `AgentRun` нет. `AgentAuditLog(company, run,
  actor, action, details JSON, created_at)` — существующая модель, миграций не
  требует.
- `agent_builder/api/base.py`: `READ_ROLES = {'admin', 'gip', 'developer',
  'viewer', 'manager', 'normocontrol', 'checker'}`, `WRITE_ROLES = {'admin',
  'gip'}`; `resolve_access(request, write=False)` бросает
  `APIRequestError(code='permission_denied', status=403)` для пользователя без
  профиля/компании (включая superuser) и для роли вне роли; `APIRequestError`
  обрабатывается только DRF-обработчиком `agent_builder/api/errors.py` —
  плоская Django-вью его не перехватывает. Поэтому в плоской вью института
  `resolve_access` не используется (см. D3).
- `institute/views.py`: `_gated` — сначала гейт `AI_CHECKS_ENABLED` (404), затем
  `login_required` (аноним → 302); `institute/views_agents.py` использует
  `@_gated` + `@require_GET`/`@require_http_methods`.
- `institute/domain/access.py`: `can_view_panel` (superuser — True; иначе
  профиль с компанией и проверка доступа к компании), `ensure_panel_access`
  (403), `can_manage_skill_registry` (staff + право аттестации, глобальный),
  `accessible_institute_positions(user)` (superuser — все; иначе должности
  компании по `PositionEmployment`; fail-closed).
- `institute/domain/models.py`: `Position` глобальна (`code`, `title`,
  `department`, `status`, `primary_model`, `fallback_model`,
  `change_status='none'`, `propose_artifacts`, `tools`, `task_cost_limit`
  DecimalField, `task_time_limit_seconds`, `parallel_tasks`, `memory_personal`,
  `memory_department`, `notes`); `PositionEmployment` — OneToOne к компании.
  `institute/domain/invariant_config.py` И8: `task_cost_limit`,
  `task_time_limit_seconds`, `parallel_tasks` обязательны и положительны;
  `services/registry.py::update_position` валидирует инварианты.
- `institute/domain/services/agent_position_runs.py::bound_graph(position,
  company)` — последний изменённый граф компании для должности
  (`order_by('-updated_at', '-pk').first()`); запуск берёт последнюю версию
  `graph.versions.order_by('-version')`.
- Границы: чистый домен — stdlib; `institute.domain` не импортирует
  `agent_builder` (импорты только в `institute.domain.services`); без новых
  зависимостей; фронтенд в этот change не входит.

## Goals / Non-Goals

**Goals:**

1. `institute/domain/agent_profile.py` — чистый формат документа
   `AgentProfile` (компания + должность), канонизация (включая `Decimal` и
   числа), `configurationRevision`, проверки патча (конверт, структура, секреты,
   read-only/immutable, ревизия) без merge, проверка секретов.
2. `agent_builder/domain/validation/settings_schema.py` — переиспользуемая
   схема настроек: `FieldSpec` с ограничениями, `limits_schema()` — единственный
   владелец правил лимитов, `validate_settings`, `patch_settings` — единственный
   владелец частичного слияния и валидации `limits`, `unknown_key_warnings`,
   формат `path: message`.
3. Валидация графа: `unknown_key`-предупреждения (единственный эмиттер —
   `check_unknown_keys`) с сохранением неизвестных `settings`, скан секретов и
   в `settings`, `suggestion` в замечании и подсказка в `message`, проекция
   известных ключей для распознавания шаблонов; `check_limits` переводится на
   `limits_schema()` с сохранением `missing_limit` и узловых проверок.
4. Эндпоинт `GET`/`PATCH /institute/agents/<code>/profile/`: институтский
   доступ без DRF-хелперов в плоской вью, гейты `_gated` + CSRF, блокировка
   кандидатов `AgentGraph` и `Position`, no-op не создаёт версию, запись
   аудита в транзакции.

**Non-Goals:**

- UI, правка глобальных полей `Position` через профиль, изменение инварианта
  И8, миграции БД, новые зависимости, YAML.
- Полное слияние настроек (вариант «новый документ заменяет блок») не
  вводится: потребителя в этом change нет, профиль использует только
  частичный патч.
- Навыки (`SkillGrant`), узлы/промпты графа, настройки LLM компании — в
  документ не входят.
- Права/trust-политики и interaction-permissions, версионируемая политика
  навыков, жизненный цикл агента как конечный автомат, риск-классы и
  карантин инструментов, content-hash инструкций — отдельные будущие change,
  в этот change не входят.

## Decisions

### D1. Модули и границы

- `institute/domain/agent_profile.py` (stdlib): `API_VERSION = 'sod/v1'`,
  `KIND = 'AgentProfile'`, `AgentConfigError(code, message, path='')`,
  `parse_agent_config(raw)`, `canonical_agent_config(value)`,
  `agent_config_revision(spec)`,
  `apply_agent_config_patch(document, patch, *, expected_revision)`,
  `check_profile_secrets(spec)`, `PATCHABLE_SPEC_KEYS = ('limits',)`,
  `READ_ONLY_SPEC_KEYS`. Не импортирует `agent_builder`: `limits` по схеме
  валидирует сервисный слой (`institute/domain/services/agent_profile.py`),
  где импорт `agent_builder` уже принят (`agent_position_runs.py`).
- `agent_builder/domain/validation/settings_schema.py` (stdlib): `FieldSpec`,
  `SettingsSchema`, `limits_schema()`, `validate_settings`,
  `patch_settings`, `unknown_key_warnings`, `nearest_key`, `format_issue`.
- `agent_builder/domain/validation/unknown.py`: `check_unknown_keys(raw)` —
  единственный эмиттер `unknown_key`.
- Плоская Django-вью института не использует DRF-хелперы (`resolve_access`,
  `APIRequestError`): доступ проверяет институтский helper сервисного слоя
  (D3).

### D2. Документ, канонизация, ревизия

- Документ привязан к паре (компания, должность): `apiVersion`, `kind`, `spec`,
  необязательный `observed`. Состав `spec`:
  - глобальные поля `Position` (read-only): `position` (код), `title`,
    `department`, `model` (`primary`, `fallback`), `tools[]`, `memory`
    (`personal`, `department`), `task_limits` (`cost`, `time_seconds`,
    `parallel`);
  - company-специфичная часть (патчабельная): `limits` — `settings` последней
    версии привязанного графа компании (`max_steps`, `max_tokens`,
    `timeout_ms`, `retries`, `max_handoffs`, `max_cost`, `stop_rule`) вместе с
    сохранёнными ключами-расширениями графа, или `null`, если граф не привязан.
- `observed`: `{"graph": {"id", "version"} | null, "last_run": {"id", "status"}
  | null}`. `graph.version` — номер последней версии привязанного графа (не
  версия последнего запуска) или `null`, если у графа ещё нет версий.
  `last_run` — последний `AgentRun` компании по графу (`graph_version__graph=graph`,
  `company=company`, `order_by('-created_at', '-pk')`); поля модели у `AgentRun`
  нет — не выводится. `observed` строго read-only и в ревизию не входит никогда.
- `parse_agent_config` проверяет конверт и форму известных полей и MUST NOT
  отклонять сохранённые ключи-расширения внутри `limits` (они входят в документ
  и ревизию); неизвестные ключи в `limits` отклоняет только входящий PATCH
  (`unknown_field`).
- **Контракт ревизии.** `configurationRevision` — переносимый content digest
  канонического `spec` (sha256, 64 hex в нижнем регистре), а не средство
  защиты от подделки: сервер не хранит ревизию, а пересчитывает её из
  текущего состояния и сравнивает с `expectedConfigurationRevision` как токен
  оптимистичной блокировки. В ревизию входят все смысловые поля `spec`
  (глобальные поля `Position` + `limits` с расширениями); `observed` не входит.
  Версия формата задаётся `apiVersion` и в digest `spec` не включается: при
  изменении правил канонизации меняется `apiVersion`.
- Канонизация `spec`: рекурсивная сортировка ключей `dict`; списки — без
  перестановки; `json.dumps(ensure_ascii=False, separators=(',', ':'))`.
  - числа: `int` — как есть; `float` с целой частью → `int` (как
    `coerce_limit`), поэтому `1` и `1.0` дают одну ревизию; дробный `float` —
    как есть;
  - `Decimal` (`Position.task_cost_limit`) → строка с двумя знаками после
    запятой (`quantize(Decimal('0.01'), ROUND_HALF_UP)`, `str()`), например
    `"12500.00"`; `None` → `null`; `bool` не число;
  - `None`/`bool`/числа/строки различаются как в JSON.
- Ревизия не хранится в БД: считается из `Position` и последней версии
  привязанного графа. Компактного вывода с опусканием дефолтов нет: документ
  всегда нормализован и стабилен (не зависит от порядка ключей).
- Ревизия не меняется без изменения `spec`: новый `AgentRun` меняет только
  `observed` и ревизию не трогает.

### D3. Доступ, роли и эндпоинт

- Компания — единственный источник: `request.user.userprofile.company`
  (параметры запроса не рассматриваются). `company` — обязательный аргумент
  сервисов: `build_profile(position_code, *, company, user)`,
  `patch_profile(position_code, body, *, company, user)`.
- Институтский helper сервисного слоя
  `institute/domain/services/agent_profile.py::resolve_profile_access(user,
  *, write=False) -> (company, role)` (не DRF):
  - `company = getattr(getattr(user, 'userprofile', None), 'company', None)`;
    `company is None` → `AgentConfigError('company_required', ...)` → 403;
  - `user.is_superuser` с компанией → эффективная роль `admin` (полные права
    в этой компании); superuser без компании → `company_required` (403);
  - иначе роль из профиля; для чтения (`write=False`) helper сам вызывает
    `access.can_view_panel(user)` (тот же предикат, что у карточки должности)
    и при `False` поднимает `AgentConfigError('permission_denied')` → 403 —
    Django `PermissionDenied` из `ensure_panel_access` в доменный JSON-конверт
    не транслируется и helper'ом не используется;
  - для записи (`write=True`) роль должна входить в `WRITE_ROLES`-аналог
    института: `{'admin', 'gip'}` (роли записи графов компании; иначе
    `permission_denied` → 403). `can_manage_skill_registry` не используется:
    он глобальный (staff + аттестация) и относится к реестру/глобальным полям
    `Position`, а PATCH профиля меняет только граф своей компании.
- Гейты вьюхи: `@_gated` (`AI_CHECKS_ENABLED=False` → 404; аноним → 302 на
  вход), `@require_http_methods(['GET', 'PATCH'])`; CSRF — стандартное
  middleware Django для небезопасных методов (PATCH без токена → 403).
- Доступ к должности: `position in accessible_institute_positions(user)`
  (`PositionEmployment`; superuser — все). Нет доступа или нет в реестре → 404
  `position_not_found` (fail-closed).
- Привязанный граф: все кандидаты `AgentGraph.objects.filter(position=position,
  company_id=company.pk)` блокируются `select_for_update()` в порядке `pk`,
  затем после блокировки выбор пересчитывается по `(-updated_at, -pk)` — то же
  правило, что в `bound_graph(position, company)`; конкурентное изменение
  другого графа той же должности не приведёт к записи не в тот граф.
  Множественность графов не запрещается; нет графа → `limits: null`, PATCH
  `limits` → 409 `graph_not_bound`. Если граф есть, но у него нет ни одной
  версии (`versions` пуст): `limits: null`,
  `observed.graph = {"id", "version": null}`, PATCH `limits` → 409
  `graph_version_missing` (настройки несуществующей версии не правятся;
  согласовано с кодом запуска `graph_version_missing`).

### D4. Partial-патч: единый поток и семантика записи

- Поток: `patch_profile` один раз вызывает `apply_agent_config_patch` (конверт,
  структура, секреты, read-only/immutable/nullability блока, ревизия; возвращает
  валидированный патч `limits` или `{}`) и один раз `patch_settings` — он и
  только он выполняет merge и валидацию значений `limits`. Merge в
  `apply_agent_config_patch` отсутствует, двойного применения нет.
- Тело PATCH: `{"spec": {...partial...}, "expectedConfigurationRevision":
  "<64 hex>"}`; допустимы только эти ключи, иначе 422 `invalid_patch`; `spec`
  — объект.
- **Порядок проверок** (зафиксирован): (1) структура тела и конверта
  (`invalid_patch`, `invalid_revision` при отсутствии/неверном формате 64 hex)
  → (2) секреты по всем именам ключей `spec` (приоритет: `api_key` и `api_key_ref`
  с сырым значением дают `secret_in_config`) → (3) допустимость полей:
  `observed` → `observed_read_only`; `apiVersion`/`kind` → `read_only_field`;
  `position` → `immutable_field`; прочие известные глобальные поля →
  `read_only_field`; неизвестный ключ `spec` → `unknown_field`; `spec.limits`
  при `null` → `null_not_allowed` (раньше проверки наличия графа), при не-объекте
  → `invalid_field` → (4) сверка ревизии с текущей → `revision_conflict` (409)
  → (5) в сервисе: `patch_settings` для значений `limits` → `invalid_limit`,
  `invalid_field`, `unknown_field`, `null_not_allowed` (422), затем наличие
  графа → `graph_not_bound` (409).
- **Таблица семантики записи для `limits`:**
  - ключ отсутствует → сохранить прежнее значение;
  - `null` → очистить только nullable (`limits.max_cost`, `limits.stop_rule`),
    иначе `null_not_allowed`;
  - `[]`/`{}`/`""` в патче `stop_rule` → `invalid_field`: пустота проверяется
    до merge (пустой `{}` не является no-op); непустой `dict` — рекурсивный
    merge по полю;
  - скаляр → заменить; список (`stop_rule`) → заменить целиком;
  - вложенный `dict` (`stop_rule`) → рекурсивный merge по полю;
  - неизвестный ключ в `limits` → `unknown_field`; ключи-расширения, уже
    сохранённые в `limits` из графа, пассивно сохраняются.
  Закрытые части (`spec`: известные поля, `limits`: известные ключи) строги к
  неизвестным ключам; открытых extension-map в профиле нет.
- Секреты: `check_profile_secrets(spec)` — для ключей с именем-секретом
  (ключ/токен/пароль/secret/credential/authorization и пары вида `api*key`)
  допустимы только ссылки: пустое значение, `${VAR}`, `$VAR`, `env:VAR`,
  `secret:<id>`; для `*_ref`-полей значение тоже проверяется по формату ссылки —
  сырой секрет под `api_key_ref` → `secret_in_config` с `path`. Документ никогда
  не раскрывает значения секретов; ссылки не резолвятся.
- Пустой патч или патч без фактических изменений — успех (200) с текущим
  документом; ревизия и `observed.graph.version` не меняются (D7).

### D5. Схема настроек (`settings_schema`)

- `SettingsSchema(fields, checks)`; `FieldSpec(type, default=NO_DEFAULT,
  nullable=False, nested=None, choices=None, positive=False, non_empty=False,
  allow_types=None)` — ограничения выражают лимиты без второго набора правил:
  - `max_steps`, `max_tokens`, `timeout_ms`, `retries`, `max_handoffs` — int,
    `positive=True`, дефолт из `LIMIT_DEFAULTS`;
  - `max_cost` — number, `positive=True`, `nullable=True`, дефолт `None`;
  - `stop_rule` — `allow_types=('str', 'dict', 'list')`, `non_empty=True`,
    `nullable=True`, дефолт `None`; пустая строка/пустой dict/пустой список →
    `invalid_field`; число/`bool` → `invalid_field`.
- `limits_schema()` — единственный владелец правил лимитов: строится из
  `graph_schema.SETTINGS_KEYS`, `LIMIT_DEFAULTS`, `coerce_limit`; нового
  дублирующего набора констант нет.
- `validate_settings(schema, value, *, apply_defaults=True) -> (normalized,
  issues)`: дефолты только для известных ключей с `default` при
  `apply_defaults=True`; необязательный ключ без дефолта не добавляется;
  коды `invalid_limit` (нечисло/не положительное для числовых лимитов),
  `invalid_field`, `missing_required_field`. `unknown_key` функция НЕ выдаёт —
  единственный эмиттер `unknown_key` — `check_unknown_keys` (D6).
- `unknown_key_warnings(value, schema)` — проверка неизвестных ключей: ключ
  сохраняется; подсказка — ближайший известный ключ без учёта регистра по
  расстоянию Левенштейна; порог 2, если `max(len(ключ), len(кандидат)) >= 8`,
  иначе 1; при равенстве — лексикографически первый; `suggestion` дублируется в
  тексте `message` («возможно, вы имели в виду `<key>`»), поэтому существующий
  UI показывает подсказку без изменений фронтенда.
- `patch_settings(source, patch, schema)` — единственный владелец частичного
  слияния и валидации `limits`: семантика таблицы D4; неизвестный ключ патча →
  `unknown_field`; затем `validate_settings` результата (дефолты не требуются —
  `source` уже нормализован); неизвестные ключи-расширения `source`
  сохраняются. Вызывается с именованными аргументами
  `patch_settings(source=..., patch=..., schema=...)`.
- Полное слияние настроек не вводится (потребителя нет).
- Ошибки — `path: message`, `path` с индексами массивов
  (`nodes[2].data.max_steps`); сообщения не включают значения секретных полей.
- `check_limits` переводится на `limits_schema()`, при этом сохраняются:
  - `missing_limit` — по исходным ключам `raw['settings']` до нормализации и
    подстановки дефолтов (`REQUIRED_SETTINGS_LIMITS`, как сейчас);
  - `check_limits` вызывает `validate_settings(limits_schema(),
    raw['settings'], apply_defaults=False)` и фильтрует только ошибки
    `invalid_limit`/`invalid_field` по `settings.*` (`unknown_key` не выдаётся);
  - узловые проверки (`NODE_LIMIT_CHECK_KEYS`, `approval_timeout_ms`),
    `token_budget_exceeded`, `missing_limit` для llm-узла в режиме `agent`
    остаются в `check_limits` без изменений.

### D6. Валидация графа

- `parse_graph`: `settings` = известные ключи (не-`None`) + неизвестные ключи
  `deepcopy` (включая `None`); `normalize_graph` стартует с копии
  `parsed['settings']`, подставляет/приводит известные `SETTINGS_KEYS`,
  неизвестные оставляет как есть. Обновить ожидание существующего теста
  (`unknown` теперь сохраняется) и проверить снимки/шаблоны.
- `NODE_DATA_KEYS` — исчерпывающая карта известных ключей `data` в
  `graph_schema.py`: общие `NODE_LIMIT_KEYS + ('stop_rule',)` допустимы у ВСЕХ
  типов узлов, включая `start`/`end` (нормализация материализует лимиты в
  каждом узле). Дополнительные ключи по типам: `llm` — `model`, `prompt`,
  `system_prompt`, `output_schema`, `tools`, `temperature`, `handoffs`; `tool`
  — `tool_name`, `input_schema`, `dangerous`, `requires_approval`,
  `idempotent`, `config`, `arguments`; `router` — `conditions`, `default_edge`;
  `memory` — `key`, `operation`; `guardrail` — `rule`, `rules`, `stage`,
  `action`, `max_length`, `forbidden_patterns`, `allowed_tools`,
  `injection_defense`; `human-in-the-loop` — `message`, `approval_timeout_ms`,
  `options`; `start`/`end` — дополнительных нет.
- `check_unknown_keys(raw)` (новый `validation/unknown.py`) — единственный
  эмиттер `unknown_key`: по `settings` (вне `SETTINGS_KEYS`) и `data` (вне
  `NODE_DATA_KEYS[тип]`); замечание `warning('unknown_key', message=...,
  path=..., node_id=..., suggestion=...)`; порядок детерминирован (`sorted`
  ключей, порядок узлов документа); ровно одно предупреждение на ключ; ключи
  сохраняются; запуск не блокируется.
- `issues.py`: `'unknown_key': WARNING` в `ISSUE_CODES`; поле
  `suggestion: str | None = None` в `ValidationIssue`; `to_dict()` добавляет
  `suggestion` только при наличии; helpers `error()`/`warning()` принимают
  `suggestion=None`.
- `check_secrets`: сканирует и `raw['nodes'][*]['data']`, и `raw['settings']`
  (`path='settings.<key>'`, `node_id=None`, текст без «Узел»), используя те же
  `_key_is_secret`, `_is_empty_or_env_ref`, `SECRET_VALUE_PATTERNS`.
- Шаблоны: `institute_position_code_for_document` сравнивает проекцию известных
  ключей (`project_known_graph` в `graph_schema`: убирает неизвестные ключи
  `settings` и `data`), чтобы расширения не ломали авто-привязку должности.

### D7. Сервис, блокировки, no-op и аудит

- `build_profile(position_code, *, company, user)` → `None`, если должность не
  найдена или не в `accessible_institute_positions(user)`; собирает документ из
  `Position` + выбранного графа (последняя версия); проверяет результат
  `parse_agent_config`.
- `patch_profile(position_code, body, *, company, user)`:
  1. `transaction.atomic()`; доступ и должность; заблокировать всех кандидатов
     `AgentGraph` должности в компании в порядке `pk` (`select_for_update`),
     затем пересчитать «последний изменённый» по `(-updated_at, -pk)` и работать
     с ним; затем `select_for_update` на `Position`. Порядок блокировок
     фиксирован: `AgentGraph` (по `pk`) → `Position`.
  2. Собрать текущий документ и ревизию из заблокированных данных.
  3. `apply_agent_config_patch(current_document, body,
     expected_revision=...)` → валидированный патч `limits` или `{}` (проверки
     D4; merge не выполняется).
  4. Пустой патч (`limits` отсутствует или `{}`) → no-op: вернуть текущий
     документ без `save_version` и без записи.
  5. `patch_settings(source=current_limits, patch=limits_patch,
     schema=limits_schema())` → новые `limits` или 422; нет графа при
     непустом патче → `graph_not_bound` (409), у графа нет версии →
     `graph_version_missing` (409) — после проверки nullability
     (`{"limits": null}` даёт `null_not_allowed` раньше).
  6. Если каноническое представление новых `limits` совпадает с текущими —
     no-op: вернуть текущий документ без `save_version` (ревизия и
     `observed.graph.version` прежние).
  7. Новая версия: `settings = new_limits`; для изменённых ключей из
     `NODE_LIMIT_KEYS` у каждого узла: если `node.data[k] == старое
     settings[k]` → `node.data[k] = новое значение` (унаследовано), иначе
     оставить (явный override).
  8. `save_version(company, graph.pk, new_document, base_version=version.version,
     user=user)`; `GraphVersionConflictError` → `revision_conflict` (409);
     `InvalidGraphError` → `invalid_limits` (422).
  9. Аудит в той же транзакции: `AgentAuditLog.objects.create(company=company,
     actor=user, action='agent_profile.patched', details={'position_code',
     'graph_id', 'old_revision', 'new_revision', 'changed_keys'})` — существующая
     модель, миграций не требует; при no-op запись не создаётся.
  10. Вернуть свежий документ (ревизия из нового состояния).
- HTTP-маппинг `AgentConfigError` в плоской вью: 400 — невалидный JSON;
  403 — `company_required` (нет профиля/компании, включая superuser без
  компании), `permission_denied` (роль не подходит для PATCH или нет доступа к
  своей компании по `can_view_panel`); 404 — `position_not_found`; 409 —
  `revision_conflict` (в т.ч. `GraphVersionConflictError`), `graph_not_bound`,
  `graph_version_missing`; 422 — `invalid_patch`, `observed_read_only`,
  `read_only_field`, `immutable_field`, `unknown_field`, `null_not_allowed`,
  `invalid_revision`, `secret_in_config`, `invalid_field`, `invalid_limit`,
  `invalid_limits`, `unsupported_version`, `invalid_kind`. Ответ — `JsonResponse`
  `{"code", "message", "issues": [...]}` в доменном конверте.
- Вьюха: `institute/views_agents.py::agent_profile_view` на
  `/institute/agents/<code>/profile/`, `@_gated` + `@require_http_methods`
  (D3), CSRF штатный; без `resolve_access`/DRF-исключений.

### D8. Один владелец настройки, история, границы

- Глобальные поля `Position` меняет только реестр/`update_position` (с
  инвариантами И8); лимиты графа — только сервис графа через `save_version`;
  `settings_schema` — единственный источник правил лимитов. Прямая правка
  чужих полей через профиль отклоняется кодом (`read_only_field`,
  `immutable_field`), а не игнорируется молча.
- История версий графа неизменяема; профиль не воскрешает удалённые
  настройки и не меняет прошлые версии.
- Документ хранит только ссылки на секреты и никогда не раскрывает значения.
  Будущее inline-редактирование секретов (плейсхолдеры, redaction) — вне этого
  change.
- Формат данных — только JSON + stdlib; YAML-парсер и зависимости не
  добавляются.

## Risks / Trade-offs

- **Изменение `parse_graph`/`normalize_graph`** → обновить ожидание теста
  `test_settings_explicit_values_kept_and_coerced` (`unknown` сохраняется),
  проекцию известных ключей для шаблонов; проверить снимки/шаблоны тестами.
- **Правило пересчёта узлов** («значение узла равно старому значению графа →
  обновить») не отличает унаследованный лимит от явного override с тем же
  значением — результат совпадает; описано и покрыто тестами.
- **Блокировки**: блокируются все кандидаты `AgentGraph` (по `pk`) и `Position`;
  редактор графов блокирует одну строку графа — наша транзакция ждёт её и
  сверяет `base_version`; конкурентный тест.
- **No-op** не пишет версию и аудит — поведение зафиксировано сценариями и
  тестами.
- **Глобальные поля `Position`** не правятся из профиля → нет обхода И8 и
  влияния на другие компании; их изменение из реестра меняет ревизию (409 при
  устаревшем ожидании).
- **`check_limits`** после перевода на `limits_schema()` сохраняет
  `missing_limit` (по исходным ключам) и узловые проверки; единственный
  эмиттер `unknown_key` — `check_unknown_keys`.
- **Порог подсказки** по `max(len)` — предупреждение неблокирующее, ключ
  сохраняется.

## Migration Plan

- Миграций нет, данные не переносятся (журнал аудита — существующая модель).
  Деплой — коммит; откат — revert (созданные версии графов аддитивны).
- Проверки: `.venv\Scripts\python.exe manage.py check`;
  `makemigrations --check --dry-run` → No changes; тесты
  `manage.py test agent_builder institute --parallel 4 --verbosity=1`;
  `openspec validate agent-config-contract --strict`.
