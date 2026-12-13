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
