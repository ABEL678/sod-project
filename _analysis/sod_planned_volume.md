# Плановый объём работ в чел-часах по разделам — записка

**Ветка:** `feat/planned-volume` (от `main` `11f41f4`; `main` проверен read-only: `git log --oneline -1 main` → `11f41f4 docs(spine): дополнение к 2.7 по аудиту K4/K5 …`).
**Дата:** 23.12.2026 (проектная), коммит — по часам хоста.
**Решение владельца (дословно):** «объем работ в чел-часах вводят Руководители разделов по результату своей оценки».

Состояние рабочего дерева на старте (read-only, `git status --short`): 17 untracked файлов в `_analysis/` от других сессий; отслеживаемых изменений нет. Ни один из них не тронут и не добавлен в коммиты (кроме **нового** файла этой записки). Деструктивных операций (`git checkout --`, `git restore`, clean) не выполнялось.

---

## 1. Разведка (только чтение) — что есть по факту

| Вопрос | Факт в коде |
|---|---|
| Какая роль отвечает за раздел | `UserProfile.role = 'group_leader'` **вместе с назначением** `SectionAssignment` (пара «проект × раздел», `UniqueConstraint(project, section)` → `uniq_section_leader_per_section`), `storage/domain/models.py:1717`. В докстроке модели обязанности руководителя группы уже включают «подготовку человеко-часов по своей группе/дисциплине». |
| Где проверка прав | `storage/domain/services/permissions.py::check_write_permission` — `group_leader` пишет только в разделы своего назначения (`_assigned_section_ids`); `admin` — в своей компании; ГИП — в свои проекты. |
| Как сейчас задаются оценки | `TaskEstimate` / `TaskEstimateChange` (Ф2.1, `storage/domain/estimate_models.py`, таблицы `storage_task_estimate` / `storage_task_estimate_change`, миграция `0067`/`0068`/`0069`). Сервис — `storage/domain/services/task_estimates.py::set_estimate`; менять может ГИП проекта или админ компании (`can_manage_estimates` → `can_manage_project_participants`). История append-only с автором. |
| Где хранится раздел у задачи | Отдельного «раздел задания» нет: `DesignTask.source_section` (источник) и `DesignTask.target_section` (цель), оба `PROTECT`, `storage/domain/models.py:2109-2120`. |
| Где было `not_available` по объёму | `waves/domain/cycle_panel.py`, константа `NOT_AVAILABLE` → строка `planned_norm_hours_volume` («планового объёма в СОД не хранится ни по циклу, ни по этапу»), плюс `burn_up` идёт в принятых комплектах, потому что «раздел ↔ нормо-часы» невыразимы. |
| Цикл и этап | Цикл — `waves.Wave`, у задания `DesignTask.wave`; этап — `storage.SpineReleaseStage`, привязка циклов через `Wave.release_stage_external_id`, область этапа — `section_scope` (**список кодов**, `null` = весь проект), нормализация кодов — `waves/domain/release_stage_grouping.py::section_code_key`. |

## 2. Что сделано (по шагам = коммитам)

### Шаг 1 — `817b0fd` `feat(storage): плановый объём работ по разделам (модель, история, агрегат)`

* `storage/domain/plan_volume_models.py` (новый) — `SectionPlanVolume` (проект × раздел, `plan_hours`, `author`, `comment`, `created_at`/`updated_at`; `uniq_section_plan_volume`, `CheckConstraint section_plan_volume_range`) и `SectionPlanVolumeChange` (append-only: `plan_hours_old`/`_new`, `author` PROTECT, `comment`, `created_at`; `volume` PROTECT).
* `storage/migrations/0074_section_plan_volume.py` — только файлом; **на dev не накатывалась**. Append-only дополнительно триггерами БД (`section_plan_volume_change_no_update` / `_no_delete`), приём тот же, что в `0068`.
* `storage/domain/services/plan_volume.py` (новый) — права, `parse_plan_hours`, `set_section_plan_volume`, `plan_volume_report`, `plan_volume_not_available_reason`.
* `storage/domain/models.py`, `storage/domain/services/__init__.py` — импорт моделей (иначе `makemigrations` их не увидит) и реэкспорт публичного API.

### Шаг 2 — `a80c39f` `feat(storage,waves): страница и API планового объёма, отклонение по объёму в панели цикла`

* `storage/adapters/views/section_plan_volumes.py` (новый) — страница, форма, JSON-API; ошибки: 400 на значение/раздел, 403 на чужой раздел.
* `storage/adapters/templates/storage/section_plan_volumes.html` (новый) — таблица «раздел: план / факт / отклонение / состояние / кто и когда ввёл / ввод», сводка по проекту, блоки «По циклам» и «По этапам», история правок по своим разделам.
* `storage/adapters/urls.py`, `storage/adapters/views/__init__.py` — маршруты `section_plan_volumes`, `section_plan_volume_set`, `section_plan_volumes_api`.
* `storage/adapters/templates/storage/project_detail.html` — кнопка «План, ч-ч» на вкладке «Задания» (единственная правка шаблона, 5 строк).
* `waves/domain/cycle_panel.py` — `plan_deviation['volume']`, условное снятие строки `planned_norm_hours_volume` из `not_available`, обновлённая докстрока модуля. Датовая база (`PLAN_BASIS='wave_end_date'`) не менялась.

### Шаг 3 — тесты и доки

* `storage/tests/test_section_plan_volume.py` (новый, 29 тестов).
* `docs/ARCHITECTURE.md` (1.73 → 1.74, новый §3.2.4.5), `docs/PROGRESS.md` (запись журнала), эта записка.

## 3. Правила, принятые осознанно (и почему)

1. **План — по разделу проекта, а не по циклу/этапу.** Деление плана разделов по циклам никто не вводит; придуманное деление дало бы «отклонение» из воздуха. Поэтому суммы по циклу/этапу — агрегация плана разделов, а `deviation_hours` там `None` с `comparable=False` и названной причиной.
2. **Факт — по разделу-цели задания** (`DesignTask.target_section`): работу по заданию выполняет принимающий раздел; трудозатрат источника в данных нет. Второй опоры (доля документов/комплектов) не заводилось — это была бы выдумка (тот же принцип, что в `burn_up`).
3. **ГИП плана не вводит.** Дословное решение — «руководители разделов»; админ компании — единственное исключение (техническая необходимость). Если владелец захочет иначе, это правка `managed_section_ids`, а не модели.
4. **Пустой план — не ноль.** «План не введён» = отсутствие строки + `state='no_plan'` + `deviation_hours=None`. Ноль часов и «никто не оценил» — разные факты.
5. **Частичный план по проекту** сравнивается только по разделам с планом (`fact_hours` — по ним же), неполнота названа: `complete=false`, `sections_without_plan`, `approximation=true`. Полный факт виден отдельно (`fact_hours_all_sections`).
6. **Идемпотентность:** повторная запись того же числа не пишет историю и не меняет автора/`updated_at` — журнал должен отражать факты (тот же приём, что у `set_estimate`).

## 4. Проверено (факты)

* `manage.py test storage.tests.test_section_plan_volume` — **29 тестов, OK**.
* `manage.py check` — `System check identified no issues (0 silenced)`.
* `manage.py makemigrations --check --dry-run` — `No changes detected`.
* Регресс `manage.py test issues waves external_api storage --parallel 4` (настройки `accept_settings`, база 2435) — см. итог ниже (прогон запускался после шагов 1–2).
* Файлы ≤ 800 строк: `plan_volume.py` (~700), `section_plan_volume_models.py` (350), тесты (~560), шаблон (~250).

## 5. Границы и что осталось

* Миграции на dev **не накатывались** (по требованию задачи); ветка не пушилась, `main` не тронут.
* Контракт спайна, правило А/В/С, формы 9/10, переопределение итога, замечания — не менялись.
* Не делалось (и это осознанно, требует решений владельца): плановый объём по циклу/этапу; «базовый» (замороженный) план и история базовых версий; единицы, отличные от нормо-часов (ставок и календарей в СОД нет); распределение плана раздела по заданиям; удаление плана с историей (история `PROTECT`); экспорт «плана/факта» в PDF/Excel и включение отклонения по объёму в снимок К4 (пакет К4 — отдельная работа).
* `burn_up` по-прежнему в принятых комплектах (`unit='increments'`): связь «задание ↔ комплект» в СОД не заведена, и подменять её долей документов нельзя.

## 6. Закрытие по вердикту аудита `docs/audit/2026-12-15-planned-volume.md` (CHANGES REQUIRED)

**База правок:** ветка `feat/planned-volume`, `HEAD` на момент правок — `76242d6` (коммит с отчётом аудита). Отчёт аудита **не изменялся**, `_analysis/` изменён только этой запиской, `main` (`11f41f4`) не тронут, пуш не выполнялся, миграции на dev не накатывались.

### 6.1. I-1 — права: роль профиля проверяется (главное)

`storage/domain/services/plan_volume.py::managed_section_ids()` теперь **до** выборки назначений отсекает всех, у кого `profile.role != 'group_leader'` (после веток «суперпользователь» и «админ компании»). Прежнее поведение подтверждено пробой аудитора: пользователь с ролью `developer`, имея `SectionAssignment` на раздел, сохранял план; так же проходил ГИП **с** назначением. Основание правила — докстрока самого модуля, `permissions.check_write_permission` (только `role == 'group_leader'` + назначение) и докстрока `waves.domain.services.assign_section_leader` («назначение на раздел само по себе прав не даёт»).

Тесты (падают без правки — проверено прогоном на `76242d6` с новым файлом тестов):
* `PlanVolumeServiceTests.test_developer_with_assignment_is_denied` — `managed_section_ids` пуст, сервис бросает `PlanVolumeAccessDenied`, строки `SectionPlanVolume` нет;
* `PlanVolumeServiceTests.test_gip_with_assignment_is_denied` — то же для ГИПа, при этом настоящий руководитель своего раздела план ставит;
* `PlanVolumeViewTests.test_form_post_by_developer_with_assignment_is_forbidden` — форма (HTTP 403) и отсутствие строки плана.

### 6.2. I-2 — неаддитивность плана по циклам/этапам помечена

Числа **не менялись**: делить план раздела по циклам нечем (решения владельца о таком делении нет), поэтому это приближение, и оно названо приближением с причиной, а не выдано за разбивку (правило I-7):

* строка цикла и строка этапа несут `plan_additivity='not_additive'`; строка раздела и блок проекта — `'additive'`;
* `reason` каждой строки цикла/этапа говорит прямо: план раздела учтён **целиком** в каждом цикле/этапе, где он есть, поэтому план по циклам **не суммируется** в план проекта;
* `plan_volume_report['plan_additivity']` = `{sections: additive, project: additive, cycles: not_additive, stages: not_additive}` — это уходит в JSON-API (`/projects/<id>/plan-volumes/api/`) как есть;
* шаблон `storage/adapters/templates/storage/section_plan_volumes.html`: шапка столбца «План, ч-ч / по разделам цикла, не суммируется» (+ `title`-тултип) и подпись под каждой таблицей (`data-role="plan-volume-cycles-additivity"` / `-stages-additivity"`).

Тесты (падают без правки): `PlanVolumeAggregationTests.test_cycles_plan_is_not_additive_and_marked` (два цикла с разделом АР и планом 80 + раздел КР 50: план проекта `130.00`, сумма по циклам `210.00` — то есть сумма столбца больше плана проекта, и это помечено), дополненные проверки в `test_cycles_and_stages_sums`, `PlanVolumeViewTests.test_page_marks_cycle_plan_as_not_additive`.

### 6.3. Граница `_base_manager` названа в ARCHITECTURE

`docs/ARCHITECTURE.md` 1.75, §3.2.4.5 (п. «История») — честная формулировка остаточной границы append-only: `_base_manager`/`_default_manager`, сырой SQL (`cursor().execute`, `_raw_delete()`, `flush`/`TRUNCATE … CASCADE`) и каскад Django-collector при удалении сущности-владельца защиты модели/QuerySet и триггеры `0074` не проходят; граница та же, что у принятого `TaskEstimateChange` (`storage.0068`), и зафиксирована так же, как в `docs/ISSUE_LIFECYCLE.md` §2.4. Заодно приведена в соответствие одна неточность, найденная аудитом (§3, «предложение»): страница показывает **число** записей истории, полные записи отдаёт JSON-API — в ARCHITECTURE так и записано.

### 6.4. Тестовые пробелы §3 отчёта

| Пробел аудита | Тест |
|---|---|
| ветка `role='admin'` без суперпользователя | `PlanVolumeServiceTests.test_admin_role_without_superuser_sets_plan_for_any_section` |
| отказ админу **чужой** компании | `PlanVolumeServiceTests.test_admin_of_other_company_is_denied` |
| «не-group_leader с назначением» (I-1) | `test_developer_with_assignment_is_denied`, `test_gip_with_assignment_is_denied`, `test_form_post_by_developer_with_assignment_is_forbidden` |

Итого тестов файла: **29 → 36**.

### 6.5. Проверено (факты этой правки)

* «Красный» прогон: worktree на `76242d6` с новым файлом тестов — `Ran 8, FAILED (failures=4, errors=2)`; падают ровно тесты по I-1 и I-2 (две проверки админа проходят и до правки — это покрытие существующей ветки, а не регресс; сказано честно).
* «Зелёный» прогон файла: `manage.py test storage.tests.test_section_plan_volume` — **36 тестов, OK**.
* Полный прогон: `manage.py test issues waves external_api storage --parallel 4 --verbosity=1` (`PYTHONPATH=%TEMP%\sod_accept`, `--settings=accept_settings`, база 2464) — **2471 найден, OK** (2464 + 7 новых).
* `makemigrations --check --dry-run` — `No changes detected`; моделей и миграций правка не касалась.
* Файлы ≤ 800 строк: `plan_volume.py` 736, тесты 753, шаблон ~260.
* Права ввода: `developer`/ГИП с назначением — отказ (тест), настоящий руководитель — можно (тест); контракт спайна, правило А/В/С, формы 9/10, переопределение итога и замечания не тронуты.

### 6.6. Что осталось открытым (не в этой правке)

* Замечания §4 отчёта аудита (N+1 истории и разделов проекта, гонка `select_for_update()` на несуществующей строке → `IntegrityError`/500, разные имена состояний `partial`/`partial_fact`, `ordering` с JOIN, `sections_without_plan` = коды vs идентификаторы) — **предложения**, в эту правку не входили.
* Вопрос §5.1 (жёсткое удаление проекта/раздела с введённым планом и `PROTECT`) — открыт: прогон зелёный, отдельного теста «удаление проекта с планом» нет.
* Вопрос §5.3 (обратимость миграции `0074`) — подтверждения владельца нет; обратный ход уничтожит планы и историю.

Подпись: backend-engineer
