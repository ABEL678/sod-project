# Proposal: Контракт настроек агента — документ конфигурации и строгая схема настроек

## Why

Настройки агента должности в СОД распределены между глобальной `Position`
(модели, инструменты, лимиты задачи, память), привязанным к должности графом
компании (`AgentGraphVersion` — `settings` и узлы) и настройками LLM компании.
Для пары «компания + должность» нет самосогласованного документа конфигурации
с каноническим хешем и защитой от параллельных правок company-специфичной части
(лимитов привязанного графа): нельзя сравнить «настроено» и «применено» и
безопасно сохранить изменение из двух сессий. JSON-настройки графа валидируются
строго, но об опечатках в ключах не сообщают, неизвестные ключи `settings`
отбрасываются при разборе, а секреты в `settings` не сканируются.

## What Changes

- Вводится **документ конфигурации агента должности в контексте компании**
  `AgentProfile` (`apiVersion: "sod/v1"`, `kind: "AgentProfile"`, `spec`,
  необязательный `observed`): `spec` = глобальные поля `Position` (только
  чтение: `position`, `title`, `department`, `model`, `tools`, `memory`,
  `task_limits`) + company-специфичная часть `limits` (нормализованные
  `settings` последней версии привязанного графа компании с сохранёнными
  расширениями, единственная патчабельная часть). Канонизация: сортировка
  ключей, `float` с целой частью → `int`, `Decimal` → строка с двумя знаками;
  `configurationRevision` — sha256 канонического `spec` (64 hex, все смысловые
  поля, `observed` не входит). `observed` — `graph{id, version}` и
  `last_run{id, status}`.
- Вводится **частичное обновление `limits`** с `expectedConfigurationRevision`:
  `apply_agent_config_patch` проверяет конверт, структуру, секреты,
  read-only/immutable, `limits: null` и ревизию и возвращает валидированный
  патч; `patch_settings` — единственный владелец merge и валидации значений
  `limits`; `null` только для nullable (`limits.max_cost`, `limits.stop_rule`),
  merge вложенных объектов, замену списка/скаляра, `unknown_field` для
  неизвестных ключей. Патч без фактических изменений (no-op) не создаёт версию
  графа и не пишет аудит; граф без версий даёт `limits: null`, а PATCH `limits` → 409 `graph_version_missing`. Успешный PATCH создаёт новую версию графа,
  пересчитывает унаследованные лимиты узлов (явный override сохраняется) и
  пишет событие аудита (`AgentAuditLog`) в той же транзакции. Глобальные поля
  `Position` через профиль не правятся (`read_only_field`/`immutable_field`).
- Вводится **переиспользуемая схема JSON-настроек**: `limits_schema()` —
  единственный владелец правил лимитов (положительность, nullable только
  `max_cost`/`stop_rule`, `stop_rule` — непустая строка/словарь/список или
  `null`), `validate_settings` (без `unknown_key`, режим без подстановки
  дефолтов), `patch_settings`, `unknown_key_warnings` (порог по
  `max(len(ключ), len(кандидат)) >= 8`; `suggestion` и текст в `message`),
  формат ошибок `path: message`; `check_limits` переводится на схему с
  сохранением `missing_limit` и узловых проверок.
- **Валидация графа**: `parse_graph`/`normalize_graph` сохраняют неизвестные
  ключи `settings`; `unknown_key` — единственный эмиттер `check_unknown_keys`
  (по `settings` и `data`, общие ключи у всех типов узлов, включая
  `start`/`end`); `suggestion` в замечании и подсказка в `message`;
  `check_secrets` сканирует и `settings`; распознавание шаблонов должности
  сравнивает проекцию известных ключей.
- Добавляется **эндпоинт** `GET`/`PATCH /institute/agents/<code>/profile/`:
  гейты `_gated` (`AI_CHECKS_ENABLED=False` → 404; аноним → 302) и CSRF;
  институтский helper доступа (компания из профиля; GET — как карточка
  должности; PATCH — роли записи графов `admin`/`gip`; нет компании — 403
  `company_required`, неподходящая роль — 403 `permission_denied`; superuser с
  компанией — полные права, без компании — `company_required`); блокировка
  кандидатов `AgentGraph` в порядке `pk` и `Position` в одной транзакции,
  `save_version(base_version=...)`.
- **Не меняются**: модели БД и миграции, правка глобальных полей `Position`
  через профиль (только через реестр/`update_position`), рантайм запусков,
  выдачи/навыки (`SkillGrant`), `CompanyAISettings`, фронтенд (подсказка идёт в
  `message` и отображается существующим UI), зависимости; полное слияние
  настроек не вводится.

## Capabilities

### New Capabilities

- `agent-config-document`: документ конфигурации агента должности в компании —
  формат `apiVersion/kind/spec/observed`, разделение глобальных полей
  `Position` и company-специфичных `limits`, каноническая сериализация (включая
  `Decimal` и числа), ревизия, частичное обновление `limits`, no-op, аудит,
  запрет секретов, доступ и роли, блокировки и выбор графа, влияние лимитов на
  узлы.
- `settings-schema`: строгая схема JSON-настроек — дефолты и приведение
  (единственный источник правил лимитов), ограничения полей и `stop_rule`,
  кросс-полевые проверки, предупреждения `unknown_key` с подсказкой,
  частичное слияние, единый формат ошибок `path: message`.

### Modified Capabilities

- `graph-validation`: необязательное поле `suggestion` у замечания; поддержка
  `unknown_key` в `message`; предупреждение `unknown_key` по `settings`/`data`
  (единственный эмиттер, общие ключи у всех типов узлов) без блокировки; скан
  секретов в `settings`; сохранение `missing_limit`, узловых проверок и
  `token_budget_exceeded`.

## Impact

- Новые чистые доменные модули: `institute/domain/agent_profile.py`,
  `agent_builder/domain/validation/settings_schema.py`,
  `agent_builder/domain/validation/unknown.py`.
- `agent_builder/domain/graph_schema.py` (`parse_graph`/`normalize_graph`,
  `NODE_DATA_KEYS`, `project_known_graph`), `agent_builder/domain/validation/`
  (`issues.py`, `fields.py`, `__init__.py`), `agent_builder/services/templates.py`
  (сравнение по проекции известных ключей).
- `institute/domain/services/agent_profile.py` (сервис и helper доступа:
  `company`, блокировки, пересчёт узлов, `save_version`, аудит через
  существующий `AgentAuditLog`), `institute/views_agents.py`,
  `institute/urls.py`.
- Тесты: доменные (stdlib), валидации графа, шаблонов, сервиса (включая
  конкурентную запись и выбор графа, изоляцию компаний, no-op, аудит), вьюхи
  (гейты, роли, CSRF).
- Документация: `docs/help/ai-agents.md`, `docs/PROGRESS.md`.
- Новых зависимостей, миграций и изменений фронтенда нет.
