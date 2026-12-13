# Ф2.1, шаг 2 — скорость цикла (К4) + ручное управление расхождением с ГИП

Ветка `feat/f21-speed` от `main` `92e2141` (HEAD сверен перед началом; дерево на
старте — чистое, кроме untracked `_analysis/`). Три коммита: сервис скорости,
ручное разрешение расхождения (миграция `0069`), API/UI и синхронные доки.
Пуш не выполнялся, `main` не тронут, контракт спайна
(`docs/SPINE_CONTRACTS_K1_K5.md`) **только читался**.

## Что сверено по коду до правок

| Вопрос | Факт в коде |
|---|---|
| Статусы «принято» у комплектов | `waves.domain.models.Increment.Status`: `accepted` / `accepted_with_remarks`; набор-эталон — `waves.domain.k3_sets.ACCEPTED_STATUSES` |
| Как читается статус комплекта | §5.8.1 п. 9 (`К3-1`): последняя запись `IncrementStatusLog`, без журнала — поле `Increment.status` (`k3_sets._current_statuses`) |
| Что связывает задание и комплект | ничего: `DesignTask.wave` → `Wave`; связи `DesignTask` ↔ `Increment` нет |
| Скорость до шага | не считалась; был `norm_hours_totals_by_cycle_accepted` (фильтр по `Wave.Status.CLOSED`) — заготовка шага 1 |
| К4 в контракте | `/projects/{code}/speed/`, read-only, по П3 до Ф2.1/Ф2.2 — `501` |
| Снимок ГИП vs локальное | `sync_gip_snapshots` меняет только `gip_norm_hours`/`source`; локальное не перетирается (I-4 шага 1) |

## Коммит 1 — сервис скорости цикла

`storage/domain/services/cycle_speed.py` (185 строк), экспорт в
`storage/domain/services/__init__.py`.

* `cycle_speed(project)` → `{'cycles': [...], 'summary': {...}}`.
  Строка цикла: `norm_hours` (сумма оценок заданий цикла), `tasks_count`,
  `increments_count`, `accepted_increments_count`, `is_accepted`,
  `accepted_norm_hours` (вклад в скорость; ноль без принятых комплектов).
  Сводка: `cycles_total`, `cycles_accepted`, `accepted_increments_count`,
  `accepted_norm_hours`, `norm_hours_per_accepted_cycle` (`None`, если принятых
  циклов нет — ноль означал бы «работали мгновенно»).
* `speed_payload(data)` — числа строками для JSON-API.
* `ACCEPTED_INCREMENT_STATUSES` — локальная константа (импорт `k3_sets` тянул бы
  сборку снимка К3 в домен оценок); равенство с `k3_sets.ACCEPTED_STATUSES`
  закреплено тестом `test_accepted_statuses_match_spine_snapshot`, чтобы два
  определения одного понятия не разъехались молча.
* Запросы: два агрегатных запроса (комплекты + оценки) и один список циклов —
  N+1 нет, чтение проекта не зависит от числа заданий.

**Граница выразимости (важно для аудита).** Связи «задание ↔ комплект» нет,
поэтому в скорость цикла идут оценки **всех** заданий цикла при наличии хотя бы
одного принятого комплекта. Это приближение названо в докстринге модуля, в
ARCHITECTURE и в MASTER_SPEC; уточнение, когда связь появится, — в одной точке
(`cycle_speed`), а не у потребителей.

## Коммит 2 — ручное управление расхождением (решение владельца)

Модель `storage/domain/estimate_models.py`, миграция
`storage/0069_task_estimate_gip_decision.py` (обратимая, только `AddField` × 5 и
`AlterField kind`).

* Новые поля строки оценки: `gip_decision` (`accepted_gip` / `kept_local` /
  пусто), `gip_decision_gip_value` (снимок, к которому принято решение),
  `gip_decision_by` (FK → User, `SET_NULL`), `gip_decision_at`,
  `gip_decision_comment` (255).
* Новые виды строк истории: `TaskEstimateChange.Kind.GIP_ACCEPTED` и
  `GIP_REJECTED` — история остаётся **append-only** (триггеры `0068` в силе).
* Сервисы (`storage/domain/services/task_estimates.py`):
  * `accept_gip_estimate(*, actor, project, task, comment='')` — замена
    локального значения снимком ГИП: `previous_norm_hours`, `source='gip'`,
    строка истории `gip_accepted` с «было/стало» и комментарием; идемпотентно.
  * `keep_local_estimate(...)` — значения не меняются, фиксируется решение;
    строка `gip_rejected`; идемпотентно; отказ, если расхождения нет.
  * `discrepancy_counts(project)` / `discrepancy_counts_by_cycle(project)` —
    «всего / неразрешённых» для видимой пометки.
* **Автоматики нет:** снимок ГИП по-прежнему не перетирает локальное; решение
  принимает человек. Пометка решения снимается новым снимком К1
  (`sync_gip_snapshots`) или новой локальной правкой значения (`set_estimate`) —
  иначе «согласовано» висело бы на другом числе.
* Неразрешённое расхождение — **производный** факт
  `TaskEstimate.has_open_discrepancy`, а не отдельное поле-статус: его нельзя
  забыть обновить.
* Права — `can_manage_estimates` (ГИП проекта / администратор компании), тот же
  круг, что на правку оценки.

## Коммит 3 — API, UI и доки

* `GET projects/<id>/speed/api/` (`cycle_speed_api`): скорость по циклам, сводка,
  `discrepancy_counts`, `can_manage` и `not_implemented: ['forecast',
  'plan_deviation']` — остаток К4 назван явно («не реализовано» ≠ «всё хорошо»).
* `POST projects/<id>/tasks/<task_id>/estimate/gip/`
  (`task_estimate_gip_decision`, `decision=accept_gip|keep_local`): неизвестное
  действие — `400`, нет прав — `403`, доменный отказ — сообщение и возврат.
* `estimates/api`: добавлен блок `discrepancy_counts` и поля решения в строке
  оценки (`as_dict`); суммы шага 1 не менялись (обратная совместимость).
* Вкладка «Циклы» (`waves/adapters/tab.py` + `waves/templates/waves/_cycles_tab.html`):
  сводка скорости, вклад каждого цикла, счётчик неразрешённых расхождений.
* Вкладка «Задания» (`project_context.py` + `project_detail.html`): видимая
  пометка «расхождение с ГИП» и две кнопки решения — только тем, кто вправе
  править оценки; исполнитель пометку видит, кнопок не получает.

## Проверки (факты прогонов)

| Команда | Результат |
|---|---|
| `manage.py test waves external_api storage --parallel 4 --verbosity=1 --settings=accept_settings` (PYTHONPATH → `%TEMP%\sod_accept`) | **Ran 2002 tests / OK** (до шага 1972; +30) |
| `manage.py makemigrations --check --dry-run --settings=accept_settings` | `No changes detected` |
| размеры файлов | `cycle_speed.py` 185, `task_estimates.py` (сервис) 766, `estimate_models.py` 538, `views/task_estimates.py` 379 — все ≤ 800 |

## Границы и остаток

* Контракт спайна не правился: К4 (`/projects/{code}/speed/`) остаётся
  объявленным и неподнятым (`501`, П3). Источник данных для него теперь есть;
  снятие `501` — отдельный шаг (нужен ещё прогноз/отклонение от плана).
* **Остаток К4:** прогноз (burn-up), отклонение от плана, прогноз даты приёмки —
  это Ф2.2 (R5-часть 2). **R8-часть 2** и **R20** (листы, форма 10) — открыты,
  как и было.
* Не тронуты: `_analysis/` (кроме этого файла), `docs/audit/`, модель приёма К1
  (`SpineBacklogItem`), `main`, remote.
* Операционный факт: миграции `0065`…`0069` на dev-базе `sod` не применены —
  накат решением владельца, в этот шаг не выполнялся.
