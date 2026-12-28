# Tasks

> План (реализация — после согласования владельца). Формат: результат →
> проверка. Отмечать `[x]` только по факту выполнения с тестом/проверкой.

## 1. Доменная модель правил (чистый домен)

- [ ] 1.1 Согласовать с владельцем открытые вопросы из `design.md` (круг утверждающих, обязательные области, waiver, проектные правила) и зафиксировать ответы в `design.md`; проверить, что change не расширяет область сверх согласованной.
- [ ] 1.2 Создать `institute/domain/position_rules.py` (чистый домен, без Django/ORM): константы шести разделов (`role`, `units`, `norms`, `output_format`, `prohibitions`, `error_criteria`), `validate_content(content)` (обязательные ключи, неизвестные ключи, типы, длины, непустые обязательные разделы, запрет секретов), канонизация и `content_digest(content)` (SHA-256 канонического JSON, 64 hex), `build_rules_block(entries)` (подписанные блоки «Правила должности и компании», без выдуманного текста, с напоминанием И1). Проверить тестами `institute/tests/test_position_rules.py`: валидный/невалидный контент, неизменность дайджеста при изменении смысла, чувствительность к секретам, стабильность блока при фиксированном входе, отсутствие импорта Django/ORM (архитектурный скан `test_architecture.py` расширить при необходимости).
- [ ] 1.3 Обеспечить, что `build_rules_block` явно перечисляет приоритет (правила должности/компании задают формат/единицы/запреты, навык — метод) и не содержит разрешающих инструкций для инструментов/статусов; проверить тестом на наличие запрета менять статусы/подписывать и на отсутствие изменения allowlist.

## 2. Модели и миграция

- [ ] 2.1 Добавить модели `RuleSet` и `RuleSetVersion` в `institute` (отдельный модуль или `institute/domain/models.py` по решению реализации): `RuleSet(company, position nullable, scope, title)`, `RuleSetVersion(rule_set, version, status draft/approved/retired, content JSON, content_digest, changelog, created_by, approved_by, approved_by_label, approved_at, approval_ref, retired_by_label, retired_at, retire_reason, created_at)`; ограничения: согласованность `scope↔position`, уникальность набора и версии, `approved` требует подписи/даты/`approval_ref`, `version >= 1`.
- [ ] 2.2 Реализовать неизменяемость `approved`/`retired`: `RuleSetVersion.save()` запрещает менять `content`/`content_digest`/`changelog`/`version`/`rule_set` после утверждения (кроме `approved → retired`), `pre_delete` запрещает удаление утверждённых/выведенных; дайджест пересчитывается/сверяется при сохранении; проверить тестами негативные сценарии (правка утверждённой, перевод `approved → draft`, удаление).
- [ ] 2.3 Создать миграцию `institute` (только новые таблицы/индексы; существующие модели/данные не меняются); проверить `manage.py makemigrations --check --dry-run` (после применения миграций — «No changes detected») и `manage.py check` — 0 issues.

## 3. Сервисы, права и аудит

- [ ] 3.1 Реализовать `institute/domain/services/position_rules.py`: `create_draft(...)`, `update_draft(...)`, `approve_version(...)`, `retire_version(...)`, `effective_rules(company, position=None)`. Только человек-пользователь и только в компании своей принадлежности; для `position`-правил проверять `PositionEmployment` (`position_company_mismatch`); черновик правит только автор/уполномоченный; утверждение/вывод требуют `approval_ref`/`reason` и подпись.
- [ ] 3.2 Подключить проверки прав: просмотр — своя компания (`access.can_view_panel`), запись/утверждение — по решению владельца из задачи 1.1 (роль `admin`/`gip` и/или `access.can_manage_skill_registry`); агент/аноним не имеют пути к мутациям; проверить тестами отказы 403/404 для чужой компании, отсутствие утечки контента и запрет вызова от агента.
- [ ] 3.3 Писать append-only события `AttestationEvent` (`rules_draft_created`, `rules_approved`, `rules_retired`) в одной транзакции с изменением версии; проверить тестами (события есть, `actor`/`company`/`position`/`payload` корректны, журнал нельзя изменить/удалить, при ошибке транзакции событие не создаётся).
- [ ] 3.4 Реализовать `effective_rules(company, position)`: возвращает последние утверждённые версии областей `company` и `position` (статус `approved`, максимальная `version`), фильтрует по компании и `PositionEmployment`; пустой результат — `None`/пустой список без выдумывания; проверить тестами с несколькими версиями, отозванной версией, чужой компанией.

## 4. Подстановка в запуск агента должности

- [ ] 4.1 В `institute/domain/services/agent_position_runs.py` добавить резолв эффективных правил в `resolve_position_run_context`: при отсутствии обязательной области — `PositionRunError('rules_not_approved', ...)` с диагностикой (компания, должность, какая область отсутствует); в контекст добавить `rules` (ссылки/версии/дайджесты, без сырого текста) и `rules_block` для рантайма. Проверить тестами: отказ 400 на форме/сервисе, отсутствие запуска в БД при отказе, успешный контекст при утверждённых правилах.
- [ ] 4.2 Расширить `institute/domain/agent_run_policy.py::apply_position_policy(..., rules_block=...)`: блок правил добавляется в `system_prompt` каждого `llm`-узла после блока навыков, роль-промпт и `data.tools`/лимиты не меняются; проверить тестами (блок во всех LLM-узлах, порядок «навыки → правила», allowlist не расширен, исходный `graph_json` не мутирован).
- [ ] 4.3 В `agent_builder/services/position_runtime.py::build_position_runtime` передать `rules_block` в политику; в `position_payload`/`record_position_start` добавить `rules` (scope/rule_set_id/version/digest) в событие `position.context` и запись `AgentAuditLog position.rules_applied` (без текста правил и секретов); проверить тестами запуск с должностью и без неё (регресс существующих графов).
- [ ] 4.4 Реализовать явный обход `allow_without_rules`: параметр `launch_position_run(..., allow_without_rules=False, waiver_reason='')` только для человека с правом (по решению 1.1); сохранять `rules_waiver` в `AgentRun.state` до постановки задачи; писать `AgentAuditLog position.rules_waived` и событие `position.rules_waived`; в промпте — строка «правила не заданы, не выдумывай». Проверить тестами: без флага отказ; с флагом запуск идёт, аудит есть, агент/LLM не может выставить флаг; при отозванных правилах рантайм завершает существующий запуск `failed` с `rules_not_approved`.
- [ ] 4.5 Проверить мультитенантность: правила компании A не применяются к запуску компании B; `position`-правила с чужим `PositionEmployment` отклоняются; проверить тестами.

## 5. UI утверждения и просмотра

- [ ] 5.1 Добавить нативные страницы/формы: список наборов правил своей компании, карточка версии, форма черновика, кнопки «Утвердить»/«Вывести из обращения» (POST + CSRF, PRG), просмотр дайджеста и истории версий; права по задачам 3.2; без Django-админки для утверждения. Проверить тестами UI/прав/CSRF/XSS/GET-only.
- [ ] 5.2 Добавить на форму запуска агента должности (`/institute/agents/<code>/run/`) понятную диагностику `rules_not_approved` и (при наличии права) явный флаг обхода с обязательной причиной; проверить тестами формы и аудита.

## 6. Документация и проверки

- [ ] 6.1 Синхронные документы: `docs/ARCHITECTURE.md` (новые модели/связи), `docs/PROGRESS.md` (запись о шаге), `docs/help/ai-agents.md` (правила компании/должности, отказ и waiver, права утверждения); описание — в этом change.
- [ ] 6.2 Проверки: `.venv\Scripts\python.exe manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected»; точечные тесты `institute` и `agent_builder` (`--parallel 4 --verbosity=1`) — зелёные; `openspec validate position-company-rules-layer --strict` — valid.
- [ ] 6.3 Коммит/пуш — только по явному подтверждению владельца в GUI; ветка по схеме свода; отчёт — с указанием ветки, хешей и результатов проверок. До подтверждения не коммитить и не пушить.
