# Финальный аудит плана OpenSpec change `agent-config-contract` (раунд 3)

- **Дата:** 2026-12-28
- **Репозиторий:** `C:\Users\abelo\sod-project`, ветка `main`; change и отчёты не закоммичены.
- **Предмет:** `proposal.md`, `design.md`, `tasks.md`, delta-спеки `agent-config-document`, `settings-schema`, `graph-validation`.
- **Проверка OpenSpec:** `openspec validate agent-config-contract --strict` → `Change 'agent-config-contract' is valid`.
- **Проверка:** сверка с фактическим кодом и повторный разбор отчёта r2; `AgentAuditLog` проверен в `agent_builder/models.py` (поля `company`, `run`, `actor`, `action`, `details`, `created_at`).
- **Вердикт:** **APPROVE** — блокирующих и MAJOR-замечаний не осталось. Ниже только неблокирующие замечания для реализации.

## Что подтверждено

1. `resolve_profile_access` — институтский helper без DRF `resolve_access`; коды `company_required` / `permission_denied`, поведение superuser, матрица ролей, `@_gated`, `login_required`/302, методы и CSRF отражены в design, spec и task 4.3.
2. Единый поток partial-патча: `apply_agent_config_patch` валидирует конверт/секреты/read-only/ревизию и возвращает патч; `patch_settings` с именованными аргументами — единственный владелец merge и валидации `limits`; дублирования и неиспользуемого `merge_settings` нет.
3. `check_limits` переведён на `limits_schema()` с `apply_defaults=False`; `missing_limit` определяется по исходным ключам, узловые проверки, `token_budget_exceeded`, `stop_rule`, `approval_timeout_ms` сохранены; `unknown_key` — единственный эмиттер `check_unknown_keys`.
4. `FieldSpec` выражает положительность, nullable, `allow_types`, `non_empty`; `stop_rule` описан как непустая строка/словарь/список или `null`.
5. No-op не вызывает `save_version` и не пишет аудит; сценарий и тест добавлены. `{"limits": null}` без графа даёт `null_not_allowed` раньше `graph_not_bound`.
6. Аудит успешного патча пишется в существующий `AgentAuditLog` в той же транзакции; no-op аудит не пишет. Новых моделей и миграций не требуется.
7. Закрыты замечания по `*_ref`, выбору графа после блокировки, `start`/`end`, тесту «`observed` не меняет ревизию» и трассировке MUST-сценариев.

## Неблокирующие замечания

1. `design.md:183-192` / `resolve_profile_access` для чтения ссылается на `access.ensure_panel_access`, который бросает Django `PermissionDenied`, а не `AgentConfigError`. / **MINOR** / В helper либо перехватывай `PermissionDenied` и преобразуй в `AgentConfigError('permission_denied')`/JSON-конверт, либо используй `can_view_panel` и поднимай доменную ошибку сам; добавь тест на пользователя с компанией, но без доступа к ней.

2. `design.md:118-130,337-340` / `build_profile` вызывает `parse_agent_config` для документа, в `spec.limits` которого сохраняются неизвестные ключи-расширения графа; в design не сказано, что парсер документа их принимает. Если `parse_agent_config` проверяет `limits` строго, GET упадёт на графе с расширением, хотя PATCH такие ключи отклоняет только в патче. / **MINOR** / Явно зафиксируй: `parse_agent_config` принимает сохранённые extension-ключи внутри `limits`; отклоняет их только `patch_settings`/`apply_agent_config_patch` для входящего патча. Добавь тест `build_profile` с `settings`-расширением.

3. `design.md:238-241` / Для `stop_rule` таблица говорит «`{}` → непустые значения forbidden / `invalid_field`», но при вложенном merge пустой `dict` в патче может быть no-op; неясно, проверяется ли пустота до или после merge. / **MINOR** / Зафиксируй: пустой `{}` в патче `stop_rule` — `invalid_field` или no-op (сославшись на выбранное правило); добавь тест.

4. `design.md:144-145,337-340` / Не описан случай графа без версии (`AgentGraph` существует, `versions` пуст): неясно, `limits` = `null` или ошибка и что писать в `observed.graph.version`. / **MINOR** / Определи поведение (ошибка/404 или `limits: null` и `version: null`) и добавь краевой тест либо явно исключи инвариантом.

## Итог

**APPROVE.** План стал внутренне согласованным и реализуемым; перечисленные выше пункты носят уточняющий характер и не требуют нового раунда архитектурных решений. Перед реализацией достаточно закрыть их в тексте design/tasks и добавить соответствующие тесты. После реализации — обычная приёмочная проверка и архивация change.
