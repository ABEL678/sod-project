# Tasks

> План (реализация — после согласования владельца). Формат: результат →
> проверка. Отмечать `[x]` только по факту выполнения с тестом/проверкой.

## 1. Согласование и чистый домен проверок

- [ ] 1.1 Согласовать открытые вопросы `design.md` (обязательность проверки, обязательные `checks`, допустимость `partial`-независимости, должность-проверяющий, права просмотра результата) и зафиксировать ответы в `design.md`.
- [ ] 1.2 Создать пакет `agent_builder/domain/verification/`:
  - `schema.py`: `VerificationResult` (JSON-схема, валидация, порядковая `confidence`, запрет неизвестных полей/секретов, ограничение размеров, канонизация, `result_digest` SHA-256);
  - `checks.py`: чистые детерминированные проверки `required_fields`, `sources_present`, `numbers_recompute` (пересчёт через `Decimal`), `units_consistent` (по переданным правилам/единицам), `citations` (ссылки/цитаты, при необходимости адаптер к `institute.domain.citation`); каждая возвращает `CheckResult(status pass/fail/warn/skipped, details)`;
  - `messages.py`: `build_independent_messages(task, sources, instruction_ref)` — контекст с нуля, без черновика/истории;
  - `compare.py`: детерминированное сравнение первичного результата и вывода независимого прохода, формирование `discrepancies`/`verdict`/`requires_human_review`.
  Проверить тестами `agent_builder/tests/test_verification_domain.py`: арифметическая ошибка, ошибка единиц, отсутствие источника, невалидная цитата, согласие/расхождение, `insufficient_data`, чистота контекста (в сообщениях нет черновика/истории), стабильность дайджеста, отсутствие импорта Django в чистом модуле (если применимо).
- [ ] 1.3 Проверить, что детерминированные проверки не вызывают LLM/сеть и не пишут в БД; тест с моком, который падает при любом сетевом вызове, должен проходить.

## 2. Схема узла `verification` и валидация графа

- [ ] 2.1 Расширить `agent_builder/domain/graph_schema.py` и валидацию (`validation/fields.py`, `validation/__init__.py`, `issues.py`): новый тип узла `verification` с полями `source_node`, `checks`, `independent`, `instruction_ref`, `verifier_position_code`, `verifier_model`, `sources_from`, `on_disagree`, `rules_ref`; ошибки: отсутствие `source_node`, отсутствие `instruction_ref` при `independent=true`, недопустимый `on_disagree`, недостижимый `human-in-the-loop` при `on_disagree='human_review'`, неизвестные поля/типы.
- [ ] 2.2 Обеспечить обратную совместимость: существующие графы без `verification` проходят валидацию без новых ошибок/предупреждений; проверить тестами `agent_builder/tests/test_graph_validation.py` (регресс) и новыми тестами валидации узла.

## 3. Рантайм графа и независимый проход

- [ ] 3.1 Реализовать исполнение узла `verification` в рантайме (миксин/модуль, не ломая лимит 800 строк): извлечение проверяемого результата, детерминированные проверки, независимый LLM-вызов с чистым контекстом через существующий `llm_call` (инструменты отключены, компания/бюджеты запуска), компаратор, запись `state['vars']['verification']`/`last_output`.
- [ ] 3.2 Реализовать ветвление по результату: `on_disagree='fail'` → `failed` с кодом `verification_failed`/`verification_independence_insufficient` (частичный вывод в `output`, но не `succeeded`); `on_disagree='human_review'` → переход к `human-in-the-loop` (существующий `paused_human`); `verdict='consistent'` без `requires_human_review` → продолжение; `partial`-независимость → `requires_human_review=true` и запрет автоматического успеха. Проверить тестами узла: успешная проверка, провал арифметики, расхождение, частичная независимость, HITL-маршрут, исчерпание бюджета.
- [ ] 3.3 Интегрировать в `RuntimeEngine`/`execution.py`: узлы проходят через существующие `step`/чекпоинт/события/спаны; проверить, что второй проход не использует сообщения первичного агента, а его токены/стоимость попадают в бюджеты и `AgentRun` (регресс существующих запусков).
- [ ] 3.4 События и следы: добавить `verification.started`, `verification.deterministic`, `verification.independent`, `verification.completed`, `verification.failed`, спан `node` узла и спан `llm` независимого прохода (метаданные `phase='independent'`, `instruction_ref`, `independence`, модель/токены/длительность, без текстов промптов/ответов и секретов); проверить тестами события/спаны и приватность.

## 4. Артефакт и аудит

- [ ] 4.1 Добавить модель `AgentVerification` в `agent_builder/models.py` (company, run, node_id, source_node, verdict, independence, requires_human_review, result JSON, result_digest, created_at; append-only guard — запрет update/delete) и миграцию `agent_builder` (только новая таблица/индексы); проверить `makemigrations --check --dry-run` и `manage.py check` — 0 issues; тесты append-only/дайджеста/изоляции компании.
- [ ] 4.2 Создавать запись `AgentVerification`, сводку `AgentRun.output['verification']` и записи `AgentAuditLog` (`verification.human_review_required`, `verification.failed`) в транзакции чекпоинта; проверить тестами (запись есть при завершении узла, нет при откате/чужом воркере — fencing).
- [ ] 4.3 Адаптер к существующим механизмам: для результатов вида «находка/замечание» использовать чистые правила `institute.domain.citation`/`evidence` без изменения `Finding`/`verifier.py`; регресс-тесты И2/S-16 и тесты, что проверка не меняет статусы `Issue`/`Document` и не подписывает вывод (И1/И5).

## 5. Интеграция с правилами должности и запуском

- [ ] 5.1 При наличии change `position-company-rules-layer` передавать в проверки утверждённые единицы/нормы (через резолвер правил); без него проверка работает с явными единицами/источниками входа; тесты с правилами и без.
- [ ] 5.2 Проверить, что включение узла не расширяет `Position.tools` и не требует новых инструментов; пустой allowlist остаётся fail-closed; архитектурный тест границ (агент не пишет в проектные данные) зелёный.
- [ ] 5.3 Подготовить сводку результата для паспорта запуска (change `tool-gateway-run-passport`): вердикт, уверенность, `result_digest`, `requires_human_review`; документировать формат в `design.md`/`docs/ARCHITECTURE.md`.

## 6. UI наблюдаемости и документация

- [ ] 6.1 Показать результат проверки в деталях запуска (вердикт, уверенность, checked/unchecked, источники, расхождения, ссылка на HITL при необходимости) с учётом прав и без секретов; тесты UI/прав.
- [ ] 6.2 Синхронные документы: `docs/ARCHITECTURE.md` (модель/поток/узел), `docs/PROGRESS.md`, `docs/help/ai-agents.md` (как включить узел, что проверяется, ограничения `partial`, роль человека).
- [ ] 6.3 Проверки: точечные тесты `agent_builder` и `institute` (`--parallel 4 --verbosity=1`), `manage.py check` — 0 issues, `makemigrations --check --dry-run` — «No changes detected», `openspec validate result-verification-independent-check --strict` — valid.
- [ ] 6.4 Коммит/пуш — только по явному подтверждению владельца в GUI; ветка по схеме свода; отчёт — ветка, хеши, результаты проверок. До подтверждения не коммитить и не пушить.
