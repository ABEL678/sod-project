# S-14 — диспетчер ReviewTask (СОД, волна 2 MPI)

**Ветка:** `feat/mpi-wave2-dispatch` от `feat/mpi-wave1-integrated` HEAD `fc26475`.
**Worktree:** `C:\Users\abelo\Stream Harness\_mpi_worktrees\sod-w2-dispatch`.
**Коммиты (код/админка/тесты):** `8a594cc`, `c8adfc3`, `d35d779`; отчёт — отдельным коммитом.
Пуш/мерж не выполнялись; `main` и другие worktree не тронуты.

## 1. Что реализовано

- Модель переходов `ReviewTask` и сервисы диспетчера: постановка по паре «документ + его открытое
  замечание», захват с арендой (`claim`), успех/ошибка/повтор, отмена, восстановление зависших
  `running`-задач, повторная отправка `queued` в Celery.
- Celery-задачи `institute.run_review_task` и `institute.recover_stale_review_tasks` (тонкие
  адаптеры); beat-запись `institute-recover-stale-review-tasks` раз в 300 с.
- Порт исполнителя шага: `placeholder_executor` (заглушка S-14, шаг скилла НЕ исполняет) /
  настройка `INSTITUTE_REVIEW_EXECUTOR` (dotted path) / аргумент `executor`.
- Хуки S-13 до постановки и до старта; при нарушении задача не идёт, переходит в `failed` с
  `manual_review_required=True`, `failure_reason` и текстом в `last_error`; `attempts` не растёт.
- Read-only список `ReviewTask` в админке дополнен полями и двумя действиями (отмена выбранных,
  восстановление зависших); служебная команда `institute_dispatch` (`--recover`,
  `--dispatch-queued`, `--run-task ID`). Человеческая панель находок (S-17) НЕ делалась.

## 2. Модель переходов

Статусы прежние (5, без изменений): `queued`, `running`, `done`, `failed`, `canceled`.
`ALLOWED_TRANSITIONS` в `dispatcher.py`:

| Из | В | Как |
|---|---|---|
| queued | running | `claim_review_task` (атомарно, `SELECT ... FOR UPDATE` строки задачи; attempts += 1, lease, worker_id) |
| queued | canceled | `cancel_review_task` |
| queued | failed | стоп валидатора/комплектности при старте (`claim_review_task`), ручная проверка |
| running | done | `finish_success` (условно: статус running + worker_id + attempts совпали) |
| running | queued | `finish_failure` (повторяемая ошибка, attempts < max_attempts) или `recover_stale_tasks` (аренда истекла, попытки остались) |
| running | failed | `finish_failure` (лимит попыток или неповторяемая ошибка), `recover_stale_tasks` (аренда истекла и лимит исчерпан) |
| running | canceled | `cancel_review_task` (поздний результат воркера отбрасывается) |
| done/failed/canceled | — | терминальные; отмена → `TaskStateError`; `claim`/`finish_*` — no-op/`None` |

Новые поля `ReviewTask` (аддитивно, без изменения существующих): `manual_review_required` (bool),
`failure_reason` (код из `ReviewTaskFailureReason`), `last_error` (текст), `worker_id`,
`lease_expires_at`, `started_at`, `finished_at`. Миграция `institute.0005_reviewtask_dispatch`
(только `AddField`, обратима штатным reverse; один head).

## 3. Повторы, лимит, ручная обработка

- `attempts` инкрементируется в `claim` до вызова исполнителя и сохраняется в БД; `max_attempts`
  берётся из задачи (модель, default 3), при постановке — параметр `max_attempts` или настройка
  `INSTITUTE_REVIEW_MAX_ATTEMPTS` (default 3).
- Ошибка исполнителя (`ReviewExecutionError`, любое иное исключение) → `finish_failure`:
  - `attempts < max_attempts` → `queued`, `failure_reason='execution_error'`, `last_error` с
    текстом; повторная отправка в Celery через `transaction.on_commit`;
  - `attempts >= max_attempts` → `failed`, `manual_review_required=True`,
    `failure_reason='attempts_exhausted'`, `last_error` = последняя ошибка; дальнейшие `claim`
    возвращают `None` — бесконечной генерации нет;
  - `NonRetryableReviewError` → `failed` + ручная проверка сразу (без повтора).
- `cancel_review_task` (queued/running) → `canceled`, `failure_reason='canceled'`, причина/автор в
  `last_error`. Отмена running не прерывает уже запущенный вызов, но его `finish_success`/
  `finish_failure` отбрасываются (условная проверка владения попыткой).
- `extend_lease` — heartbeat для долгих шагов S-31a (продление аренды только владельцем попытки).

## 4. Восстановление после падения воркера

- Аренда попытки: `lease_expires_at = now + INSTITUTE_REVIEW_LEASE_SECONDS` (default 900 с); при
  захвате `worker_id` = `host:pid:uuid[:8]` или явный. Аренда = единственный признак «воркер жив».
- `recover_stale_tasks(now, limit, enqueue)` (идемпотентно, под блокировкой строки): running с
  `lease_expires_at < now` или `NULL` → если `attempts < max_attempts`: `queued` +
  `failure_reason='lease_expired'` (+ повторная отправка в Celery при `enqueue=True`); иначе
  `failed` + `manual_review_required=True` + `failure_reason='attempts_exhausted'`.
- `ReviewTask`, `Issue`, `Document`, `DocumentVersion` не удаляются и не пересоздаются; статусы
  `Issue`/`Document` диспетчер не меняет (только чтение).
- Автовызов — Celery beat каждые 300 с; вручную — `manage.py institute_dispatch --recover
  [--no-enqueue] [--limit N]`, действие админки «Восстановить running-задачи с истёкшей арендой».
- Потеря сообщения брокера: `_schedule_run` ловит ошибку `.delay`, пишет `failure_reason=
  'enqueue_failed'` + `last_error` в still-queued задачу; повторная отправка —
  `dispatch_queued_tasks` / `institute_dispatch --dispatch-queued`.

## 5. Комплектность и отказы при постановке

`collect_completeness_violations` (перечитывает объекты из БД по pk — проверяется факт, не кэш
переданных объектов; только чтение):

- документ не указан/не сохранён → `document_missing`; `is_deleted` → `document_deleted`;
  проект удалён → `project_deleted`;
- версия не указана → `version_missing`; чужая документу → `version_document_mismatch`;
  пустой файл версии → `version_empty`;
- замечание не указано → `issue_missing`; чужой документ → `issue_document_mismatch`;
  статус не из открытых (`OPEN_ISSUE_STATUSES = NEW, IN_PROGRESS, REJECTED, DISCUSSION`,
  каноническое множество СОД) → `issue_not_open`; версия замечания чужого документа →
  `issue_version_document_mismatch`; чужой проект/Company → `issue_project_mismatch` /
  `issue_company_mismatch`;
- замечание корректируемой версии может быть со старой версии того же документа (сценарий
  «исправленная версия»); статус замечания при этом не меняется;
- активный дубль (та же связка должность/скилл/документ/версия/замечание в queued/running) →
  `duplicate_active_task` (проверка под `SELECT ... FOR UPDATE` должности; после отмены/завершения
  новая задача допустима);
- `dispatch_document_review(document, version, position, skill, issues=None)`: `issues=None` —
  все открытые замечания документа (через связь `document.issues`, без импорта `issues.*`);
  нет открытых → `DispatchRejected('no_open_issues')` (не молчаливый пропуск); по одной задаче на
  замечание; весь пакет атомарен.

Все отказы — `DispatchRejected(ValidationError)` с `reason_code` и `violations` (код/инвариант/
сообщение/поле). `Issue.status`, `Document.state` не изменяются (в т.ч. для документа в состоянии
«на согласовании» — тест подтверждает, что задача создаётся, состояние остаётся `shared`).
Правила доступа/RBAC и РВИ не переписывались; права пользователя — зона S-19, диспетчер —
сервисный слой.

## 6. Интеграция валидатора S-13

- Постановка (`enqueue_review_task`): `invariants.validate_agent_action('create_review_task')` →
  комплектность → `create_review_task` (S-12), который внутри блокирует должность, считает
  queued/running и вызывает `invariants.validate_task_submission` (И1, И4, И6–И8: выдача точной
  версии скилла/активная, модель должности, инструменты шагов выданы и заявлены, лимиты
  стоимости/времени/параллелизма). Нарушение → `InvariantViolation`, задача не создаётся.
- Старт (`claim_review_task`): повторная проверка комплектности (утрата → `failed` +
  `completeness_lost`) и `validate_review_task` — актуальный снимок из БД (должность, версия
  скилла, действующая выдача, инструменты шагов, лимиты, `running_tasks` без самой задачи) +
  `validate_agent_action('create_review_task')`; нарушение → `failed` +
  `manual_review_required=True` + `failure_reason='invariant_violation'`, исполнитель не
  запускается, `attempts` не растёт.
- `validate_finding` диспетчер не вызывает: он не создаёт `Finding`; хук S-12 `save_finding`
  (`validate_agent_action` + `validate_finding` + `reconcile_candidate`) не изменялся. Сборка
  находок — S-16/S-31a.
- Кастомные QuerySet-барьеры не обходятся: `SkillGrant`/`Skill`/`Finding` не мутируются, чтение
  через `_base_manager`/связи; `Issue`/`Document` только чтение. `test_architecture.py` (AST-барьер
  И1, запрет импорта `issues.*`/`storage.*` в `institute`) зелёный.

## 7. Файлы и миграции

- `institute/domain/models.py` — `ReviewTaskFailureReason`, новые поля `ReviewTask`.
- `institute/domain/services/dispatcher.py` — жизненный цикл, постановка, claim/finish/process,
  отмена, восстановление, повторная отправка (675 строк).
- `institute/domain/services/dispatch_checks.py` — комплектность, `validate_review_task`, порт
  исполнителя и настройки (285 строк) — вынесено ради лимита 800 строк на файл.
- `institute/domain/services/__init__.py` — публичный API сервисов.
- `institute/tasks.py` — Celery-задачи; `institute/admin.py` — действия read-only списка;
  `institute/management/commands/institute_dispatch.py` — служебная команда;
  `sod_core/settings.py` — beat-запись восстановления.
- `institute/migrations/0005_reviewtask_dispatch.py` — один head, только `AddField`.
- `institute/tests/test_dispatcher.py` (46 тестов), `institute/tests/test_dispatcher_tasks.py`
  (21 тест).

## 8. Тесты и проверки (факт)

Окружение: `.venv\Scripts\python.exe` основного клона (Python 3.14.7), `POSTGRES_*` из его
`.env`; контейнер `sod-db-dev` healthy (127.0.0.1:5433); тестовая БД `test_sod` создаётся и
удаляется раннером; dev-база `sod` не использовалась, `migrate` к ней не запускался.

- `manage.py test institute.tests.test_dispatcher institute.tests.test_dispatcher_tasks
  --parallel 4 --verbosity=1` → **Ran 67 tests, OK**.
- `manage.py test institute --parallel 4 --verbosity=1` → **Ran 311 tests, OK**
  (244 прежних + 67 новых; включая `test_architecture.py` и прежние S-12/S-13).
- `manage.py check` → `System check identified no issues (0 silenced)`.
- `manage.py makemigrations --check --dry-run` → `No changes detected`.
- `git diff --check` → чисто; `print`/`TODO`/`FIXME` в изменённых файлах не найдены.

Покрыто тестами: создание только при комплектности (закрытые замечания, чужой документ/проект/
Company, удалённый документ/проект, пустая/отсутствующая версия, версия замечания чужого
документа, исправленная версия со старым замечанием, документ «на согласовании»); отсутствие
изменений `Issue.status`/`Document.state`; отказ без открытых замечаний и пакет по открытым;
дубль активной задачи и повтор после отмены; допустимые/недопустимые переходы; повтор до лимита
→ `failed` + ручная проверка; неповторяемая ошибка; двойной захват (в т.ч. 4 потока —
ровно один победитель); ошибка/исключение исполнителя с attempt count; `attempts` уже на лимите;
восстановление после истёкшей аренды (возврат в очередь, исчерпание попыток → ручная проверка,
`NULL`-аренда, идемпотентность, сохранность данных); отмена queued/running и отбрасывание
позднего результата; продление аренды; вызов `validate_task_submission` (spy), стоп при
отзыве выдачи (И6), отсутствии лимита стоимости (И8), невыданном инструменте (И7), потере
комплектности; Celery eager (успех placeholder, цепочка повторов, восстановление с повторной
отправкой), моки `.delay`, ошибка брокера; разрешение исполнителя через настройку; команда
`institute_dispatch` и действия админки.

## 9. Что не проверено / ограничения / риски

- Живой брокер Redis и отдельный процесс Celery-воркера не запускались (по условию): интеграция
  проверена eager-режимом и моками; поведение реального воркера (видимость транзакций, ретраи
  брокера) не проверялось.
- «Падение воркера» смоделировано истёкшей арендой (без убийства процесса/рестарта контейнера).
  Окно аренды 900 с по умолчанию: дольше без `extend_lease` задачу можно вернуть в очередь
  повторно; S-31a обязан продлевать аренду на долгих шагах (heartbeat-метод предоставлен).
- `placeholder_executor` НЕ исполняет шаг скилла: `done` по нему означает лишь «диспетчер
  завершил попытку». Сборка контекста/LLM/FSM/фактическое потребление стоимости и времени —
  S-31a; диспетчер проверяет только наличие/величину лимитов и копирует их в задачу.
- Понижение миграции не выполнялось на БД (запрет трогать dev; тестовая БД создаётся с нуля
  раннером). Миграция состоит только из `AddField` и обратима штатным reverse.
- Права/RBAC на запуск и просмотр (FR-8) — S-19; панель находок и человеческие решения — S-17;
  гейт `AI_CHECKS_ENABLED` для маршрутов — S-20 (маршрутов в этом пакете нет).
- Синхронные доки (`docs/PROGRESS.md`, `docs/ARCHITECTURE.md`, `docs/MASTER_SPEC_4.0.md`) в этой
  ветке не обновлялись — по заданию сдача ограничена отчётом `_analysis/mpi_wave2_dispatch_report.md`;
  синхронизацию при интеграции выполняет координатор волны.
