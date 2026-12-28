# Финальное подтверждение плана OpenSpec change `agent-config-contract` (раунд 4)

- **Дата:** 2026-12-28
- **Репозиторий:** `C:\Users\abelo\sod-project`, ветка `main`; change и отчёты не закоммичены.
- **Предмет:** обновлённые артефакты change после замечаний r3.
- **Проверка OpenSpec:** `openspec validate agent-config-contract --strict` → `Change 'agent-config-contract' is valid`.
- **Вердикт:** **APPROVE** — замечаний нет.

## Подтверждено

1. `resolve_profile_access` использует `access.can_view_panel(user)` и поднимает `AgentConfigError('permission_denied')`; `ensure_panel_access` и Django `PermissionDenied` не используются. В спеке и task 4.3 есть сценарий/тест для профиля с компанией без доступа.
2. `parse_agent_config` явно принимает сохранённые ключи-расширения внутри `limits`; неизвестные ключи `limits` отклоняет только входящий PATCH. Добавлены сценарий, тесты 3.1/4.1 и требование в design.
3. Пустой `stop_rule` (`{}`, `[]`, `""`) в патче даёт `invalid_field` до merge; это не no-op. Отражено в design, обеих delta-спеках и задачах 1.4/3.3.
4. Граф без версий описан: `limits: null`, `observed.graph = {"id": ..., "version": null}`, PATCH `limits` → 409 `graph_version_missing`. Есть сценарии, HTTP-маппинг и тесты 4.1/4.2.

Дополнительно проверено: обновлённые delta-спеки не противоречат design и tasks; трассировка MUST-сценариев в task 5.2 включает новые случаи; внешние ссылки и упоминания источников в артефактах отсутствуют; `AgentAuditLog` существует в коде с необходимыми полями, миграции не требуются.

План готов к реализации отдельным change-apply. Замечаний, препятствующих переходу к коду, нет.
