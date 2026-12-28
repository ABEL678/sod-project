# agent-config-document Specification

## Purpose

Задаёт декларативный документ конфигурации агента должности в контексте компании: формат `apiVersion/kind/spec/observed`, каноническую сериализацию, ревизию и частичное обновление company-специфичных лимитов с защитой от параллельных правок.

## Requirements

### Requirement: Формат документа конфигурации агента
Система SHALL возвращать конфигурацию агента должности (в контексте компании) как JSON-документ с полями `apiVersion`, `kind`, `spec` и необязательным `observed`. `apiVersion` MUST быть `"sod/v1"`, `kind` MUST быть `"AgentProfile"`. Документ MUST проходить разбор; навыки и узлы графа в него MUST NOT входить.

#### Scenario: Валидный документ
- **WHEN** запрошен профиль должности компании
- **THEN** документ содержит `apiVersion: "sod/v1"`, `kind: "AgentProfile"`, `spec` и `configurationRevision`

#### Scenario: Неподдерживаемая версия
- **WHEN** на разбор передан документ с `apiVersion: "sod/v2"`
- **THEN** отказ с кодом `unsupported_version` и перечнем поддерживаемых версий

#### Scenario: Неизвестный kind
- **WHEN** `kind` равен `"Agent"`
- **THEN** отказ с кодом `invalid_kind` и перечнем допустимых значений

#### Scenario: Расширения limits в документе
- **WHEN** `spec.limits` содержит сохранённый ключ-расширение графа (например, `custom_flag`)
- **THEN** документ проходит разбор, а неизвестные ключи `limits` отклоняются только во входящем PATCH (`unknown_field`)

### Requirement: Состав spec и company-специфичной части
`spec` MUST включать глобальные поля должности (`position`, `title`, `department`, `model`, `tools`, `memory`, `task_limits`) только для чтения и company-специфичную часть `limits` — `settings` последней версии привязанного графа компании (включая сохранённые ключи-расширения) или `null`, если граф не привязан или у графа ещё нет версий.

#### Scenario: Документ с привязанным графом
- **WHEN** у должности в компании есть привязанный граф
- **THEN** `spec.limits` равен `settings` последней версии его графа (`max_steps`, `max_tokens`, `timeout_ms`, `retries`, `max_handoffs`, `max_cost`, `stop_rule`)

#### Scenario: Документ без графа
- **WHEN** у должности в компании нет привязанного графа
- **THEN** `spec.limits` равен `null`

#### Scenario: Несколько графов у должности
- **WHEN** к должности в компании привязано несколько графов
- **THEN** выбирается последний изменённый (`updated_at`, затем `pk`), как при запуске

#### Scenario: Граф без версий
- **WHEN** привязанный граф существует, но у него нет ни одной версии
- **THEN** `spec.limits` равен `null`, а `observed.graph` равен `{"id": <id графа>, "version": null}`

### Requirement: Разделение spec и observed
`observed` MAY содержать `graph{id, version}` (последняя версия привязанного графа; `version` равен `null`, если у графа ещё нет версий) и `last_run{id, status}` (последний запуск компании по графу). `observed` MUST NOT влиять на `configurationRevision` и MUST NOT изменяться через PATCH; попытка MUST отклоняться с `observed_read_only`.

#### Scenario: Наблюдения не меняют ревизию
- **WHEN** меняется только `observed` (например, появился новый запуск)
- **THEN** `configurationRevision` остаётся прежней

#### Scenario: Патч не правит observed
- **WHEN** в теле PATCH передано поле `observed`
- **THEN** отказ 422 `observed_read_only`

### Requirement: Каноническая сериализация и ревизия
Система SHALL канонизировать `spec`: сортировать ключи объектов, сохранять порядок списков, сериализовать JSON без незначащих пробелов; целочисленные float приводить к int, `Decimal` — к строке с двумя знаками после запятой. `configurationRevision` MUST быть sha256 канонического `spec` (64 hex), MUST включать все смысловые поля `spec` и MUST NOT включать `observed`; это content digest для сверки, а не средство защиты от подделки.

#### Scenario: Порядок ключей не влияет
- **WHEN** два документа отличаются только порядком ключей в `spec`
- **THEN** их `configurationRevision` совпадает

#### Scenario: 1 и 1.0 дают одну ревизию
- **WHEN** значение лимита записано как `1` или `1.0`
- **THEN** `configurationRevision` совпадает

#### Scenario: Decimal представляется строкой
- **WHEN** `task_limits.cost` равен `Decimal("12500")`
- **THEN** в документе это строка `"12500.00"`

#### Scenario: Изменение поля меняет ревизию
- **WHEN** меняется значение любого поля `spec`
- **THEN** `configurationRevision` отличается от прежней

#### Scenario: Формат ревизии
- **WHEN** ревизия вычислена
- **THEN** это строка из 64 символов `0-9a-f`

### Requirement: Частичное обновление limits
PATCH SHALL принимать `{"spec": {...}, "expectedConfigurationRevision": "<64 hex>"}`; в `spec` допустим только `limits`. Отсутствующий ключ MUST NOT меняться; `null` MUST очищать только nullable-поле (`limits.max_cost`, `limits.stop_rule`); `dict` MUST сливаться по полю; список и скаляр MUST заменяться; патч без фактических изменений MUST NOT создавать версию графа.

#### Scenario: Частичный патч меняет только переданное
- **WHEN** патч `{"limits": {"max_steps": 10}}` применяется при `max_tokens: 100000`
- **THEN** `max_steps` равен 10, а `max_tokens` сохраняется

#### Scenario: Явный null очищает nullable-поле
- **WHEN** патч `{"limits": {"max_cost": null}}` применяется при `max_cost: 500`
- **THEN** `max_cost` становится `null`

#### Scenario: null для не-nullable отклоняется
- **WHEN** патч содержит `{"limits": {"max_steps": null}}`
- **THEN** отказ 422 `null_not_allowed`

#### Scenario: limits null при отсутствии графа
- **WHEN** патч содержит `{"limits": null}` при отсутствии привязанного графа
- **THEN** отказ 422 `null_not_allowed` (раньше проверки наличия графа)

#### Scenario: Массив заменяется целиком
- **WHEN** патч `{"limits": {"stop_rule": ["steps_done"]}}` применяется при `["max_steps"]`
- **THEN** `stop_rule` становится `["steps_done"]`

#### Scenario: Вложенный объект сливается
- **WHEN** патч `{"limits": {"stop_rule": {"a": 1}}}` применяется при `stop_rule: {"a": 1, "b": 2}`
- **THEN** `stop_rule` становится `{"a": 1, "b": 2}`

#### Scenario: Неизвестный лимит
- **WHEN** патч содержит `{"limits": {"max_stepz": 10}}`
- **THEN** отказ 422 `unknown_field`

#### Scenario: Пустой stop_rule в патче
- **WHEN** патч содержит `{"limits": {"stop_rule": {}}}` (или `[]`, `""`)
- **THEN** отказ 422 `invalid_field` (пустота проверяется до слияния, не no-op)

#### Scenario: Пустой патч
- **WHEN** передан пустой патч
- **THEN** возвращается текущий документ с прежней ревизией

#### Scenario: Повтор значения не создаёт версию
- **WHEN** патч прислал `limits`, совпадающие с текущими значениями
- **THEN** новая версия графа не создаётся, `observed.graph.version` и ревизия прежние

#### Scenario: Граф не привязан
- **WHEN** непустой патч `limits` передан при отсутствии привязанного графа
- **THEN** отказ 409 `graph_not_bound`

#### Scenario: Граф без версий при патче
- **WHEN** непустой патч `limits` передан при графе без версий
- **THEN** отказ 409 `graph_version_missing`

### Requirement: Запрет правки глобальных полей
PATCH MUST NOT изменять глобальные поля `Position`: `title`, `department`, `model`, `tools`, `memory`, `task_limits` MUST отклоняться с `read_only_field`, `position` — с `immutable_field`, неизвестный ключ `spec` — с `unknown_field`. Приоритет проверок: структура, секреты, затем допустимость полей.

#### Scenario: Глобальное поле только для чтения
- **WHEN** патч содержит `{"spec": {"tools": ["calculator"]}}`
- **THEN** отказ 422 `read_only_field`, документ не изменён

#### Scenario: Код должности неизменяем
- **WHEN** патч содержит `{"spec": {"position": "GIP"}}`
- **THEN** отказ 422 `immutable_field`

#### Scenario: Неизвестное поле
- **WHEN** патч содержит неизвестный ключ `spec`
- **THEN** отказ 422 `unknown_field`

#### Scenario: Секрет приоритетнее допустимости поля
- **WHEN** патч содержит `{"spec": {"api_key": "sk-test"}}`
- **THEN** отказ 422 `secret_in_config`, а не `unknown_field`

### Requirement: Оптимистичная блокировка по ревизии
Обновление MUST требовать `expectedConfigurationRevision` (64 hex). Несовпадение с текущей ревизией MUST давать 409 `revision_conflict` без изменения графа и должности; отсутствие или неверный формат — 422 `invalid_revision`. Успешный PATCH MUST возвращать документ с текущей ревизией (при отсутствии изменений она совпадает с прежней).

#### Scenario: Обновление с актуальной ревизией
- **WHEN** `expectedConfigurationRevision` совпадает с текущей ревизией
- **THEN** патч применяется и возвращается обновлённый документ

#### Scenario: Устаревшая ревизия
- **WHEN** после изменения графа или должности передан прежний `expectedConfigurationRevision`
- **THEN** отказ 409 `revision_conflict`, новая версия графа не создана

#### Scenario: Ревизия отсутствует или некорректна
- **WHEN** `expectedConfigurationRevision` не передан или не является 64 hex-символами
- **THEN** отказ 422 `invalid_revision`

#### Scenario: Конфликт версий графа
- **WHEN** между чтением и сохранением граф изменился в редакторе
- **THEN** отказ 409 `revision_conflict`, новая версия не создана

### Requirement: Запрет секретов в документе
Документ MUST содержать только ссылки на секреты (пустое значение, `${VAR}`, `$VAR`, `env:VAR`, `secret:<id>`), но не пароли, API-ключи и токены. Ключ с именем-секретом или поле `*_ref` с сырым значением MUST отклоняться с `secret_in_config` и путём к полю; обновление MUST не применяться.

#### Scenario: Ключ в spec
- **WHEN** в `spec` передано поле `api_key` со значением
- **THEN** ошибка `secret_in_config` с путём к полю, обновление отклонено

#### Scenario: Сырой секрет под *_ref
- **WHEN** в `spec` передано `{"api_key_ref": "sk-test-secret"}`
- **THEN** ошибка `secret_in_config` с путём `api_key_ref`

#### Scenario: Ссылка на секрет допустима
- **WHEN** значение поля — `env:OPENAI_API_KEY`, `${VAR}` или `secret:openai`
- **THEN** документ принимается

### Requirement: Влияние limits на эффективные лимиты
При PATCH `limits` система SHALL создавать новую версию привязанного графа: изменённые значения `settings` MUST применяться к узлам, у которых `data` хранил прежнее значение соответствующего лимита (унаследовано); узлы с собственным отличным значением MUST сохранять его.

#### Scenario: Унаследованный лимит обновляется
- **WHEN** узел хранил `timeout_ms: 30000`, равный `settings`, а патч задал `timeout_ms: 5000`
- **THEN** новая версия графа содержит у узла `timeout_ms: 5000`

#### Scenario: Собственный лимит узла сохраняется
- **WHEN** у узла `timeout_ms: 1000` при `settings.timeout_ms: 30000`, а патч задал `5000`
- **THEN** у узла остаётся `timeout_ms: 1000`

### Requirement: Доступ к эндпоинту профиля
Эндпоинт SHALL быть закрыт гейтом ИИ-контура (`AI_CHECKS_ENABLED=False` → 404) и входом (аноним → 302). GET MUST быть доступен пользователю своей компании, как карточка должности; PATCH MUST требовать роль записи графов (`admin` или `gip`). Нет профиля/компании → 403 `company_required`; неподходящая роль или нет доступа к своей компании (как у карточки должности) → 403 `permission_denied`. Superuser с компанией имеет полные права, без компании — `company_required`.

#### Scenario: Флаг ИИ-контура выключен
- **WHEN** `AI_CHECKS_ENABLED=False`
- **THEN** ответ 404

#### Scenario: Анонимный запрос
- **WHEN** анонимный пользователь запрашивает профиль
- **THEN** ответ 302 на вход

#### Scenario: Чтение доступно пользователю компании
- **WHEN** пользователь своей компании с ролью `viewer` отправляет GET
- **THEN** ответ 200

#### Scenario: Запись требует роли графов
- **WHEN** пользователь с ролью `developer` отправляет PATCH
- **THEN** ответ 403 `permission_denied`

#### Scenario: Нет компании
- **WHEN** у пользователя нет профиля или компании
- **THEN** ответ 403 `company_required`

#### Scenario: Нет доступа к своей компании
- **WHEN** у пользователя есть профиль с компанией, но доступ к компании отсутствует
- **THEN** ответ 403 `permission_denied`

#### Scenario: Superuser
- **WHEN** superuser с компанией отправляет GET или PATCH
- **THEN** ответ 200; superuser без компании получает 403 `company_required`

#### Scenario: CSRF для PATCH
- **WHEN** PATCH отправлен без CSRF-токена
- **THEN** ответ 403

### Requirement: Документ должности и доступ компании
Система SHALL отдавать документ только для должности из `accessible_institute_positions(user)` (привязка через `PositionEmployment`; superuser — все) и MUST отвечать 404 `position_not_found` для недоступной или не заведённой должности.

#### Scenario: Документ своей компании
- **WHEN** пользователь компании A запрашивает профиль должности, привязанной к A
- **THEN** ответ 200 и документ с `configurationRevision`

#### Scenario: Изоляция компаний
- **WHEN** пользователь компании A запрашивает или патчит должность компании B
- **THEN** ответ 404 `position_not_found`, данные не изменены

#### Scenario: Незаведённая должность
- **WHEN** запрошен код должности, отсутствующий в реестре
- **THEN** ответ 404 `position_not_found`

### Requirement: Блокировки и согласованный выбор графа
PATCH SHALL блокировать всех кандидатов `AgentGraph` должности в компании в детерминированном порядке и пересчитывать выбор последнего изменённого графа после блокировки; конкурентное изменение другого графа той же должности MUST NOT приводить к записи не в тот граф.

#### Scenario: Конкурентное изменение другого графа
- **WHEN** между выбором и блокировкой изменён другой граф той же должности
- **THEN** выбор пересчитан после блокировки и запись идёт в актуальный последний граф

### Requirement: Аудит изменения профиля
PATCH, изменивший `limits`, SHALL записывать событие аудита (компания, актор, должность, старая и новая ревизия, изменённые ключи лимитов) в той же транзакции, что и новую версию графа. Патч без изменений MUST NOT писать событие.

#### Scenario: Успешный патч пишет аудит
- **WHEN** `limits` изменены успешным PATCH
- **THEN** создана запись аудита с актором, должностью, старой и новой ревизией и изменёнными ключами

#### Scenario: No-op не пишет аудит
- **WHEN** значения `limits` не изменились
- **THEN** запись аудита и новая версия графа не созданы
