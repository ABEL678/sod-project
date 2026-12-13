# Аудит ветки `feat/planned-volume` — плановый объём работ в чел-часах по разделам

**Дата:** 2026-12-15 (проектная дата задачи; коммит — по часам хоста).
**База:** `main` = `11f41f4` (`docs(spine): дополнение к 2.7 по аудиту K4/K5 …`), проверено `git rev-parse main`.
**Ветка:** `feat/planned-volume`, три коммита: `817b0fd` → `a80c39f` → `ff4e918` (`git log --oneline main..feat/planned-volume`).
**Решение владельца (дословно):** «объем работ в чел-часах вводят Руководители разделов по результату своей оценки».
**Роль аудитора:** только чтение и отчёт. Код, контракт и миграции не менялись; на dev миграция не накатывалась; пуш не выполнялся; `main` не тронут.

## 0. Вердикт

**CHANGES REQUIRED (частично согласен): 2 обязательных правки, 4 тестовых/доковых пробела, блокеров нет.**

* **Права** — правило «только руководитель своего раздела или админ компании» в целом выполнено, обходов через форму, API и массовые пути **не найдено**, но `managed_section_ids()` не проверяет роль профиля: назначение `SectionAssignment` само по себе даёт право ввода любому пользователю компании (проверено пробой: `developer` с назначением сохранил план). Это расходится и с докстрокой модуля, и с принятым правилом `permissions.check_write_permission`, и с докстрокой `assign_section_leader`. — **важное, обязательно к правке.**
* **История и автор** — паритет с принятым пакетом `TaskEstimate/TaskEstimateChange` (модель + QuerySet + триггеры БД, миграция `0074`); обхода через `save()`, `delete()`, `QuerySet.update()/delete()` нет; остаточная граница `_base_manager`/raw SQL — та же, что у принятого образца, но в `ARCHITECTURE.md` не названа.
* **Агрегация и отклонение** — двойного счёта факта нет (`TaskEstimate` уникален по `(project, task)`; факт берётся по `target_section` один раз), `no_plan` — честный маркер, а не ноль (есть непустой тест). Но **план по циклам/этапам не аддитивен** и в UI не помечен: раздел учитывается целиком в каждом цикле, где он есть.
* **Миграция `0074`** — одна голова (`storage` leaf = `0074`), `makemigrations --check` — `No changes detected`, обратимость есть, данные не теряются (только создание таблиц).
* **Прогон** — `2464 tests, OK` на ветке (см. §1).

## 1. Выполненные проверки (факты, а не пересказ)

| Проверка | Команда | Результат |
|---|---|---|
| Состояние дерева и ветки | `git status --porcelain`, `git log --oneline -6`, `git branch --list` | В основном клоне работают другие сессии: ветка `feat/remark-categories`, 17 untracked файлов в `_analysis/`. Отслеживаемых изменений нет. Ничего не тронуто (`checkout --`/`restore`/`clean` не выполнялись). |
| Диапазон | `git diff --stat main..feat/planned-volume` | 16 файлов, +2349/−16; новые: `plan_volume_models.py`, `services/plan_volume.py`, `views/section_plan_volumes.py`, шаблон, миграция `0074`, `tests/test_section_plan_volume.py`, записка. |
| Прогон (ветка) | во временном worktree `%TEMP%\pv_wt` на `feat/planned-volume`: `PYTHONPATH=%TEMP%\sod_accept`, `manage.py test issues waves external_api storage --parallel 4 --settings=accept_settings --verbosity=1` | **`Ran 2464 tests`, `OK`** (база 2435 + 29 новых = 2464). |
| Первый прогон | тот же, но с TEMP этой сессии | `Ran 2222`, `errors=61` — **не дефект ветки**: `FileNotFoundError: No usable temporary directory` (openpyxl/`tempfile` в этой сессии не находит годный TEMP). После подмены `TEMP/TMP/TMPDIR` — 2464 OK. Наблюдение по окружению, а не по коду. |
| Дрейф моделей/миграций | `manage.py makemigrations --check --dry-run --settings=accept_settings` | `No changes detected`. |
| Головы миграций | `MigrationLoader(...).graph.leaf_nodes()` | по одному leaf на приложение; `storage` → `('0074_section_plan_volume')`. |
| Проба прав (ад-хок, не в репозитории) | `manage.py test probe_pv` на ветке | `managed(dev)=frozenset({1})`, `developer_with_assignment_saved=10.00 author=2`, `gip_denied=YES`. См. находку I-1. |

## 2. Обязательные находки (важное)

### I-1. Права: роль профиля не проверяется — назначение даёт право ввода любому пользователю

`storage/domain/services/plan_volume.py:133-146` / `managed_section_ids()` проверяет компанию, суперпользователя и `role == 'admin'`, а далее **без проверки роли** возвращает все разделы, на которые у пользователя есть `SectionAssignment`. Итог: `developer`, `checker`, `viewer`, а также **ГИП** с назначением на раздел получают право вводить план. / **важное** / Исправление: перед выборкой назначений добавить
```python
if role != _ROLE_GROUP_LEADER:
    return frozenset()
```
и тест «developer с назначением — отказ». Основание: докстрока самого модуля (`plan_volume.py:8-11`: «`profile.role == 'group_leader'` плюс назначение»), `docs/ARCHITECTURE.md` 1.74 п. (2), `docs/PROGRESS.md` записка п. 3 («ГИП плана не вводит»), и правило принятых сервисов — `storage/domain/services/permissions.py:75-76` (только `role == 'group_leader'` + назначение) и докстрока `waves/domain/services.py:547+` (`assign_section_leader`): «Назначение на раздел само по себе прав не даёт». Проба: `developer` с назначением сохранил план `10.00`; ГИП без назначения получает отказ (как и задумано). Тот же путь для ГИПа **с** назначением — право есть, и это прямо противоречит решению «ГИП плана не вводит».

*Что обходов нет:* форма (`SectionPlanVolumeSetView`), JSON-API (`SectionPlanVolumesApiView.post`) и сервис идут одной точкой `set_section_plan_volume` → `_ensure_can_manage`; чужой раздел — 403 (есть непустые тесты: строки БД после отказа нет), чужой проект — 400/404 (`_project_or_404` через `get_accessible_projects`, плюс проверка `section.project_id != project.pk` в сервисе); модели `SectionPlanVolume` нет в `admin.py` (проверено `git grep SectionPlanVolume` — вне новых модулей только urls/views/templates/`models.py`-импорт); массовых путей записи нет. Единственный дефект прав — I-1.

### I-2. План по циклам/этапам не аддитивен и ничем не помечен

`storage/domain/services/plan_volume.py:519-529` (`_cycle_rows`) и `:593-600` (`_stage_rows`) / план раздела добавляется **целиком** в каждый цикл, где есть хотя бы одно задание раздела. При двух циклах с разделом АР и планом 80 ч колонка «План» показывает 80 в каждом цикле, при плане проекта 80 — сумма столбца 160 при итоге 80. В шаблоне (`storage/adapters/views/../templates/storage/section_plan_volumes.html:175-176`) колонка называется просто «План», признак `comparable=False` относится только к отклонению и в UI не выводится. / **важное (риск чтения неверного числа)** / Исправление: минимум — добавить в строку цикла/этапа явный маркер (`'plan_additivity': 'not_additive'`) и подпись в шапке колонки («план разделов цикла, не суммируется»); или называть величину `sections_plan_hours_sum`, а не `plan_hours`, если она не аддитивна.

## 3. Тестовые и доковые пробелы (важное → предложение)

* `storage/tests/test_section_plan_volume.py:64,231-237` / «админ компании» проверяется суперпользователем (`create_superuser`), поэтому ветка `role == 'admin'` (`plan_volume.py:134-137`) и отказ админу **чужой** компании не покрыты ни одним тестом. / **важное для доверия к правам** / Исправление: отдельный админ с `UserProfile.role='admin'` (не суперюзер) — успех; админ чужой компании — `PlanVolumeAccessDenied`.
* `storage/tests/test_section_plan_volume.py` (весь файл) / нет теста «не-group_leader с назначением на раздел — отказ» — именно он и поймал бы I-1. / **важное** / Добавить кейс.
* `storage/adapters/templates/storage/section_plan_volumes.html:132-136` и `docs/ARCHITECTURE.md` (1.74, п. «UI и API») / документация обещает «история правок по ним» на странице, а шаблон выводит только число записей («история: N записей»); сами правки отдаёт лишь API. / **предложение** / Либо вывести записи истории на странице, либо поправить формулировку в `ARCHITECTURE.md` §3.2.4.5.
* `storage/tests/test_section_plan_volume.py:328-346` (проверено) / «нет плана — не ноль» и «чужая роль — отказ» **не вакуумные**: `assertIsNone(plan_hours)`, `assertIsNone(deviation_hours)`, `state='no_plan'`, для отказа — `403` **и** `assertFalse(SectionPlanVolume...exists())`. Замечаний нет, отмечено как выполненное требование.

## 4. Стиль, производительность, устойчивость (предложение)

* `storage/adapters/views/section_plan_volumes.py:107-114` / N+1: `history_for_volume()` вызывается в цикле по строкам, плюс `plan_volumes_by_section()` запрашивается повторно (эти данные уже собраны внутри `plan_volume_report`). / **предложение** / Один запрос истории по `volume_id__in=managed` и передача `volumes` из отчёта.
* `storage/domain/services/plan_volume.py:588-592` / `Section.objects.filter(project=project)` внутри цикла по этапам (N+1); `_stage_rows` второй раз выгружает все разделы проекта, уже прочитанные в `plan_volume_report:638`. Плюс `waves/domain/cycle_panel.py` теперь на каждый рендер панели платит за `plan_volume_report` (~8-10 запросов). / **предложение** / Вынести разделы проекта в один список и передавать аргументом; при необходимости — ленивый вызов отчёта в панели.
* `storage/domain/services/plan_volume.py:293-306` / гонка: `select_for_update()` на **несуществующей** строке не блокирует; два одновременных первых ввода дадут `IntegrityError` (500) вместо понятного ответа. / **предложение** / `try/except IntegrityError` → перечитать строку и вернуть её.
* `storage/domain/services/plan_volume.py:500` vs `:442` / разные словари состояний: у проекта `'partial'`, у строки `'partial_fact'`. / **предложение** / Единый набор имён состояний (правило I-7 «одно имя = одно число/смысл»).
* `storage/domain/plan_volume_models.py:105` / `ordering = ['section__order', 'section_id']` тянет JOIN в `plan_volumes_by_section`, хотя агрегат всё равно пересортировывает строки по разделам проекта. / **предложение** / Убрать join-порядок или полагаться на сортировку `Section`.
* `storage/domain/services/plan_volume.py:527-529` vs `:456-459` / одно имя `sections_without_plan` означает в блоке проекта список **кодов** разделов, а в циклах — список **идентификаторов**. / **предложение** / Переименовать в `section_ids_without_plan` (или отдавать коды).

## 5. Вопросы (не утверждения, требуют решения)

1. `storage/domain/plan_volume_models.py:184-189` / `SectionPlanVolumeChange.volume = PROTECT` означает: раздел или проект с введённым планом **нельзя** удалить (каскад упирается в `ProtectedError`) — как и раздел с оценкой задания. Есть ли в системе путь очистки корзины/жёсткого удаления проекта, который это ломает? Прогон 2464 OK, но явного теста «удаление проекта с планом» нет; проверить стоит до приёмки.
2. `storage/domain/plan_volume_models.py:151-168,238-250` / остаточная граница append-only (`_base_manager`, `_raw_delete`, `TRUNCATE` в обход ORM, Django-collector при каскадном удалении сущности-владельца) такая же, как у принятого `TaskEstimateChange`, но в `ARCHITECTURE.md` §3.2.4.5 она не названа — в отличие от `docs/ISSUE_LIFECYCLE.md` §2.4, где граница зафиксирована честно. Формулировку стоит добавить.
3. `storage/migrations/0074_section_plan_volume.py:70-98` / обратимость: `reverse_sql` снимает триггеры и функции, `CreateModel` откатывается штатно; обратный ход (`migrate storage 0073`) уничтожит введённые планы и историю (это неизбежно для новых таблиц) — подтверждаете, что такой откат на стендах не предусмотрен?

## 6. Что проверено по каждому фокусу (кратко)

1. **Права** — одна точка входа `set_section_plan_volume` с `_ensure_can_manage` **до** разбора значения; форма/API/страница не имеют собственных правил; чужой раздел → 403, чужой проект → 400/404, отсутствие профиля/аноним → отказ; админка модели отсутствует; массовых путей нет. Дефект один — I-1 (роль не проверяется).
2. **История и автор** — `save()`/`delete()` модели + `QuerySet.update()/delete()` + триггеры БД (как `TaskEstimateChange`, миграция `0068`); `author` в истории `PROTECT`, `volume` `PROTECT` — каскадом история не уезжает; идемпотентный повтор не пишет историю и не меняет автора (есть тест).
3. **Агрегация** — факт из `TaskEstimate` (уникален по `(project, task)`, двойного счёта нет) по `DesignTask.target_section`; отклонение считается только там, где сравнимо (раздел, проект); `no_plan`/`no_fact`/`partial_fact` — маркеры с текстовой причиной; частичный план по проекту сравнивается только по разделам с планом, полный факт виден отдельно. Искажение — только неаддитивность плана по циклам/этапам (I-2).
4. **Миграция `0074`** — create-only (+2 `AddConstraint`, `AddIndex`, `RunSQL` с `reverse_sql`), зависимости `storage.0073` + `swappable_dependency`, одна голова, данные не теряются, `makemigrations --check` чист.
5. **Тесты** — 29 новых, непустые (проверяются строки БД, а не только коды ответа); пробелы перечислены в §3.
6. **Прогон** — 2464 OK, `makemigrations --check` — `No changes detected`; код и контракт не менялись, миграция на dev не накатывалась, пуш не выполнялся, `main` = `11f41f4`.

---

Подпись: code-reviewer
