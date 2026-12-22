# Исправления по ревью: волна 1 MPI, ядро института (S-11 / S-12 / S-13)

**Исполнитель:** backend-engineer (senior backend)
**Worktree:** `C:\Users\abelo\Stream Harness\_mpi_worktrees\sod-w1-core`
**Ветка:** `feat/mpi-wave1-core`, base `0df2e56`, старт `69db622`, HEAD после правок — см. `git log --oneline -4`
**Дата:** 2026-12-22
**Основание:** `_analysis/mpi_wave1_core_review.md` (0 BLOCKER / 3 MAJOR / 6 MINOR / 4 INFO; INFO не входили в задачу)

## 1. Итог

Закрыты все 3 MAJOR (M1–M3) и все 6 MINOR (m1–m6). INFO i1–i4 не трогались (вне задачи).
Поведение существующих публичных API сохранено; добавлены новые коды нарушений и один
nullable FK `ReviewTask.skill` (миграция `0003`, обратима). Полный suite не запускался.

## 2. Коммиты

| Коммит | Содержание |
|---|---|
| `cd23b2c` | M1/M3 + m1,m3,m4,m5,m6: идентичность верификатора, модельные/QuerySet-барьеры Finding и реестров, соответствие находки задаче, блокировка параллельной постановки, нечисловая длительность, `outbound_kind_invalid` → I5, read-only `SkillGrantAdmin` |
| `02b1b0d` | M2: alias-aware AST-барьер И1 (`institute/tests/test_architecture.py`) |
| docs-коммит (этот файл, HEAD ветки) | m2 (seed: дата аттестации не подставляется), `base_manager_name='objects'` для Finding/Skill/SkillStep/SkillGrant + миграция `0004`, отчёт |

Push / merge / rebase не выполнялись. Работа только в указанном worktree.

## 3. MAJOR

### M1. Верификатор обязателен для вывода
- `institute/domain/findings.py::reconcile_candidate`: вывод (`confirmed`/`not_confirmed`)
  требует заполненных `verifier_position` и `verifier_model`; пара «должность+модель»
  не должна совпадать со сборщиком. Иначе — `insufficient_data` (abstention), т.е.
  reconcile больше не превращает проблемный черновик в `confirmed`.
- `institute/domain/invariants.py::validate_finding`:
  - новые нарушения: `verifier_position_missing` (I4, поле `verifier_position`),
    `verifier_model_missing` (I4, поле `verifier_model`), `verifier_not_independent`
    (I2, поле `verifier` — совпадают должность И модель со сборщиком);
  - применяются к conclusive-кандидату, а также к черновику с обоими сырыми сигналами
    `confirmed` (явный отказ, а не тихая запись), даже если reconcile дал `insufficient_data`;
  - abstention-исходы (верификатор отсутствует/разошёлся; `not_confirmed` без идентичности
    верификатора) не ломаются — сохраняются как `insufficient_data`;
  - существующие проверки отдельного `verifier_instruction_ref`/шага/скилла и чистого
    контекста (`verifier_missing`, `verifier_refs_incomplete`,
    `verifier_instruction_not_separate`, `verifier_context_dirty`) сохранены.
- `save_finding`: пустой/совпадающий со сборщиком верификатор → `InvariantViolation`,
  `Finding.objects.exists()` False.
- Тесты: `test_invariants.InvariantI4Tests` (новые коды, reconcile==insufficient_data,
  abstention-кейсы), `test_domain_citation_findings.ReconcileCandidateTests`,
  `test_finding_service.SaveFindingServiceTests` (`test_empty_or_self_verifier_identity_is_rejected_not_saved`,
  `test_not_confirmed_without_verifier_identity_abstains`).

### M2. Архитектурный барьер И1 против алиасов
- `institute/tests/test_architecture.py::scan_source` переписан: таблица связывания имён
  по областям видимости (`import ... as`, `from ... import ... as`, локальные
  алиасы-присваивания), разворачивание цепочек атрибутов/вызовов.
- Запрещено как класс: импорт `issues.*` / `storage.*` в коде `institute/` (кроме тестов
  и миграций), вызовы `update_issue_status`/`update_issue_answer`/`update_document_status`/
  `set_verdict` через любой алиас, `*.objects` у `Issue`/`Document`/`DocumentVersion`/
  `IssueClosureLog`, мутации/присваивания через `task.issue`/`task.document` и т.п.,
  `getattr`/`setattr`/`delattr` по проектным данным и ORM-объектам, `apps.get_model`,
  `importlib.import_module`, `eval/exec/compile/__import__`, алиасные `os.system`/
  `os.popen`, `subprocess`.
- Позитивный контроль: чтение через разрешённые связи (`task.issue.status`) и ORM
  института (`ReviewTask.objects`, `SkillGrant.objects`) не блокируется.
- `test_no_direct_issue_module_orm_in_institute` переведён на AST-проверку импортов.
- Само-тесты: `test_scanner_detects_*` (алиасы импорта/модуля/цепочки, локальный алиас,
  getattr/set_model/importlib, алиасный os.system) и `test_scanner_allows_read_only_queries_and_institute_orm`.

### M3. Модельный слой Finding не обходит И2–И4
- Новый модуль `institute/domain/model_guards.py`:
  - `FindingQuerySet`: `update` / `bulk_create` / `bulk_update` → `ValidationError`
    (явный отказ; единственный путь — `save()`/`save_finding()`);
  - `ImmutableRegistryQuerySet`: те же операции для `Skill`, `SkillStep`, `SkillGrant`
    → `ImmutableSkillError` (подкласс `ValidationError`);
  - `FindingValidationMixin`: `clean()` собирает `FindingDraft` из полей и вызывает
    `validate_finding` (внутри — `reconcile_candidate`); дополнительно проверяет, что
    скиллы утверждены (`skill_not_approved`, I4) и шаг принадлежит своему скиллу
    (`step_skill_mismatch`, I4); `save()` вызывает `full_clean()` до записи.
- `institute/domain/models.py`: `Finding(FindingValidationMixin, models.Model)`,
  `objects = FindingQuerySet.as_manager()`; у `Skill`/`SkillStep`/`SkillGrant` —
  `ImmutableRegistryQuerySet`; `Meta.base_manager_name = 'objects'` (закрыт обход через
  `_base_manager`); миграция `0004_base_manager_barriers` (только `AlterModelOptions`,
  обратима).
- DB-CHECK-тесты переведены на `save_base(force_insert=True)` (проверяют именно БД-уровень
  в обход модельной валидации); ORM-обход теперь даёт `ValidationError`.
- Тесты: `FindingModelBarrierTests` (create/save/update/bulk/bulk_update/bulk_create,
  валидный путь через сервис), `test_registry_models` (Skill, SkillStep, SkillGrant:
  `.update()`, `bulk_update`, `bulk_create`, `_base_manager`).

## 4. MINOR

- **m1.** `SkillGrantAdmin`: `has_add_permission=False`, `has_change_permission=False`,
  `has_delete_permission=False`, `readonly_fields` — все поля; выдача/аттестация/отзыв —
  только сервисами (`issue_grant`/`attest_grant`/`revoke_grant`/`archive_grant`).
  Тест `test_grant_admin_is_read_only`.
- **m2.** `seed._import_grant`: активная выдача без `attested_at` → `SeedError`
  (дата не подставляется `now()`), импорт откатывается целиком атомарно. Авто-подстановка
  `eval_ref` из версии скилла сохранена как документированное поведение (совпадает с
  дефолтом `attest_grant`; И6 требует равенства `eval_ref` версии). Тесты:
  `test_active_grant_without_attestation_date_is_rejected`,
  `test_pending_grant_needs_no_attestation_date`.
- **m3.** `create_review_task`: внутри `transaction.atomic` строка должности блокируется
  `Position.objects.select_for_update().get(pk=...)` до подсчёта `queued/running`; конфиг,
  выдача и создание задачи используют заблокированную строку. Тесты:
  `test_parallel_count_is_serialized_by_position_row_lock` (CaptureQueriesContext: в SQL
  есть `SELECT ... FOR UPDATE` по `institute_position`) и
  `ReviewTaskParallelRaceTests` (4 потока, `parallel_tasks=2` → 2 созданы, 2 отклонены
  `parallel_limit_exceeded`).
- **m4.** `validate_task_submission`: `time_estimate_invalid` (I8) для нечислового
  значения (`str`, `None`, `bool`, отрицательное, `NaN`, бесконечность); валидное
  числовое на пределе проходит, превышение даёт `time_limit_exceeded`. Тесты в
  `InvariantI8Tests` и `ReviewTaskServiceTests`.
- **m5.** `ReviewTask.skill` (nullable FK `PROTECT`, миграция `0003_reviewtask_skill`,
  обратима), `create_review_task` сохраняет версию скилла. `save_finding` проверяет:
  `finding_task_not_open` (статус задачи только `queued`/`running`),
  `finding_task_document_mismatch` (версия/замечание принадлежат документу задачи),
  `finding_task_position_mismatch`, `collector_model_not_in_position_routes`,
  `finding_task_skill_mismatch`, `collector_skill_not_granted` (active-выдача должности
  задачи на скилл сборщика), `verifier_skill_not_granted` (active-выдача должности
  верификатора на его скилл). Проверки по ссылкам, которые в abstention-черновике пусты,
  не применяются — существующие abstention-сценарии не сломаны. Тесты в
  `SaveFindingServiceTests`.
- **m6.** `validate_outbound`: `outbound_kind_invalid` теперь invariant `I5`
  (`InvariantI5Tests.test_unknown_outbound_kind_is_rejected` проверяет срез I5).

## 5. Проверки (выполнены, факты)

- Окружение: `POSTGRES_*` из `C:\Users\abelo\sod-project\.env` (127.0.0.1:5433, `sod`);
  интерпретатор `C:\Users\abelo\sod-project\.venv\Scripts\python.exe`; Django создавал и
  удалял только `test_sod` (+ клоны `--parallel 4`); dev-база `sod` не затрагивалась.
- `manage.py test institute --parallel 4 --verbosity=1` → **Ran 244 tests … OK**
  (было 211; +33 теста; зелёный прогон повторён несколько раз, в т.ч. после миграций 0003/0004 — стабильно OK).
- `manage.py test ai_checks.tests.test_llm_architecture --parallel 4 --verbosity=1` →
  **Ran 3 tests … OK**.
- `manage.py check` → `System check identified no issues (0 silenced)`.
- `manage.py makemigrations --check --dry-run` → `No changes detected`.
- `git diff --check` → exit 0 (только информационные предупреждения autocrlf LF→CRLF).
- Лимит ≤800 строк: max `institute/domain/models.py` 731 (было 705), `test_finding_service.py` 694,
  `test_architecture.py` 460, `services/review.py` 309. Файл `model_guards.py` — 189 строк.
- Миграции: `0003_reviewtask_skill` (AddField, reverse — RemoveField),
  `0004_base_manager_barriers` (AlterModelOptions, reverse — прежние options); обе обратимы.
- Полный suite не запускался (запрещено); dev-база не трогалась.

## 6. Остаточные риски / замечания

- Сырой SQL (`cursor.execute`), `save_base()`/`_base_manager` на уровне Python-вызова
  перехватить нельзя; `_base_manager` закрыт (`base_manager_name='objects'`), но прямой SQL
  и `save_base()` в обход модели остаются возможны — это тестовый/служебный уровень,
  последний рубеж — DB-CHECK (полноту И2–И4 БД не проверяет, как и раньше).
- `ReviewTask.skill` nullable ради совместимости существующих строк: задача без `skill`
  не примет новую находку (`finding_task_skill_mismatch`); сервис всегда заполняет поле.
- `Position`/`ReviewTask` не имеют кастомных QuerySet: `.update()` по ним возможен
  (используется тестами для имитации прямого ORM-обхода и проверки `validate_institute`).
- `ImmutableRegistryQuerySet` запрещает bulk-операции для реестров целиком (включая
  черновики) — сознательно более строго, чем «только approved/attested»; легитимные
  сервисы используют `save()`/`objects.create()` и не затронуты.
- `finding_task_not_open` и `finding_task_document_mismatch` помечены `CONFIG`
  (вне восьми инвариантов); остальные новые коды — I2/I4/I6 по смыслу.
- `reconcile_candidate` учитывает идентичность верификатора (позиция+модель), но не
  отдельную инструкцию/скилл — это по-прежнему проверяет `validate_finding`
  (отказ, а не abstention), как и было.
- Предсуществующий untracked-файл `_analysis/mpi_wave1_core_review.md` (отчёт ревьюера)
  не трогался и в коммиты не включён; `git status` поэтому содержит только его как `??`.
- Синхронные доки (`docs/ARCHITECTURE.md`, `docs/PROGRESS.md`, `docs/MASTER_SPEC_4.0.md`)
  не обновлялись — как и в исходном пакете, отложено на S-22 по решению координатора.

— backend-engineer
