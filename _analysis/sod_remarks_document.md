# Замечания остаются за документом (решение владельца 22.12.2026)

## 0. Решение владельца (дословно)

> «Замечания сохраняются за документом вплоть до их полного снятия/аннулирования человеком,
> в не зависимости от того, в каком цикле находится документ.»

## 1. Разведка (только чтение, main = 44d6106)

Ветка: `feat/remarks-stay-with-document` от `main` (HEAD на момент создания — `44d6106`).

### 1.1 Как замечание связано с документом

`issues/models.py` — `Issue`:

| Поле | Смысл | Поведение |
|---|---|---|
| `document` | FK → `storage.Document`, `related_name='issues'` | `on_delete=CASCADE` — замечание живёт **при документе** |
| `version` | FK → `DocumentVersion`, nullable | `SET_NULL`; замечание не привязано жёстко к версии/циклу |
| `presentation` | FK → `waves.PresentationRecord`, nullable | `SET_NULL`; через `record.wave` замечание получает **цикл** и этап выпуска (отдельного поля этапа нет — вторая правда разошлась бы с первой) |

Владелец замечания в модели — документ, а не цикл: `Issue.document` обязателен,
`Issue.presentation`/`Issue.version` — необязательные уточнения.

### 1.2 Статусы замечания (точные имена)

`Issue.STATUS_CHOICES`: `NEW` (Новое), `IN_PROGRESS` (Принято в работу),
`REJECTED` (Не принято), `DISCUSSION` (К обсуждению), `DONE` (Выполнено),
`CLOSED` (**Закрыто** — «снятие»), `CANCELLED` (**Аннулировано**).

Закрывающие множества (`storage/domain/services/issues.py`):
`ISSUE_CLOSED_STATUSES = ('CLOSED', 'CANCELLED')`;
`ISSUE_REVIEWER_STATUSES = ('REJECTED', 'CLOSED', 'CANCELLED')` — право проверяющих.
«Открытые»: `ACTIVE_ISSUE_STATUSES = ('NEW', 'IN_PROGRESS', 'REJECTED', 'DISCUSSION')`
(`issues/services.py`), `DONE` — не открыто и не закрыто (выполнено, ждёт снятия человеком).

Фиксация закрытия: `Issue.closed_at`, `Issue.closed_by` (FK User, `SET_NULL`),
`Issue.actual_fix_date` — пишутся в `update_issue_status()` только при переходе в
`CLOSED`/`CANCELLED`, и **обнуляются** при возврате в открытый статус.

### 1.3 Что происходит при смене цикла, возврате и переприёме

| Событие | Код | Влияние на `Issue` |
|---|---|---|
| Отнесение замечания к протоколу другого цикла | `waves/domain/presentations.py::assign_issue_to_presentation` | пишет только `presentation` (+`updated_at`); статус не меняется |
| Предъявление / запись исхода | `presentations.present_increments`, `presentations.record_outcome` | создают протокол/исходы; `Issue` не трогают |
| Возврат замечаний в следующий цикл (R8-2) | `waves/domain/presentation_returns.py::return_remarks` | создаёт строки `PresentationRemarkReturn` (append-only); статус замечания не меняется |
| Смена цикла/этапа выпуска, отвязка цикла | `waves/domain/release_stage_grouping.py`, `increments.py` | работают с `Wave`/`SpineReleaseStage`/`Increment`; `Issue` не трогают |
| Смена статуса | `storage/domain/services/issues.py::update_issue_status` (единственная точка записи; внешний API `api_gateway.sync_issues` делегирует в неё) | пишет статус, `closed_at/closed_by`, шлёт уведомления |
| Удаление документа в корзину | `storage/domain/services/trash.py` | чистит crop-файлы замечаний (не статусы) |

**Вывод разведки:** автоматического закрытия замечания при смене цикла, возврате или
переприёме в коде **нет** — правило уже выполняется де-факто, но нигде не закреплено
и не покрыто тестами; история закрытия при повторном открытии затирается.

### 1.4 Найденные пробелы (и что сделано)

1. **История закрытия не сохраняется.** `update_issue_status` при возврате в открытый
   статус обнуляет `closed_at`/`closed_by` — «кто и когда снял» исчезает бесследно.
   → добавлен append-only журнал `issues.IssueClosureLog` (кто/когда/какой статус/из какого).
2. **Правило не закреплено и не проверяется.** → инвариант сформулирован в домене
   (`storage/domain/services/issues.py`), покрыт тестами (см. §3).
3. **Видимость в карточке.** Список замечаний карточки уже документный
   (`get_issues_for_version(document)` без фильтра версии — все замечания документа),
   но не показывал ни цикла, ни того, кто/когда снял.
   → в payload/шаблон карточки добавлены «цикл предъявления» и строка закрытия.

### 1.5 Что потребовало бы решения владельца (не решал)

- Должен ли **переприём** (повторное принятие документа в новом цикле) автоматически
  снимать замечания предыдущего цикла. Действующее правило владельца прямо запрещает
  такое автозакрытие; вопрос остаётся только как продуктовый сценарий «массового снятия»
  (отдельная форма/кнопка) — не реализовывалось, решение за владельцем.
- Нужен ли отдельный статус «снято» помимо `CLOSED`/`CANCELLED`. Не вводился: названия
  уже покрывают «снятие» (Закрыто) и «аннулирование» (Аннулировано).
- Считать ли `DONE` «снятым». Нет: `DONE` = «Выполнено» исполнителем, снятие — только
  человеком со стороны проверки (`CLOSED`/`CANCELLED`), поэтому `DONE` продолжает
  числиться за документом как незакрытое.

## 2. Инвариант (закреплён кодом)

> Замечание принадлежит документу (`Issue.document`) и остаётся за ним до полного
> снятия (`CLOSED`) или аннулирования (`CANCELLED`) человеком — независимо от цикла
> документа. Смена цикла, возврат замечаний в следующий цикл и переприём **не меняют**
> статус замечания и не заполняют `closed_at`/`closed_by`. Закрытие — только явное
> действие человека через `update_issue_status()` с записью в `IssueClosureLog`.

## 3. Файлы изменения

- `issues/models.py` — модель `IssueClosureLog` (append-only журнал закрытий).
- `issues/migrations/0013_issueclosurelog.py` — миграция (на dev не накатывалась).
- `issues/admin.py` — журнал в админке (только чтение).
- `storage/domain/services/issues.py` — инвариант, запись журнала при закрытии,
  `issue_lifecycle_state()`, `document_remarks()`, `decorate_issue_lifecycle()`,
  `current_cycle_label()`, `ISSUE_CLOSING_LABELS`.
- `storage/domain/services/__init__.py` — реэкспорт публичного API.
- `storage/adapters/views/documents_detail.py`,
  `storage/adapters/templates/storage/document_detail.html` — цикл и состояние закрытия
  в карточке документа.
- Тесты: `issues/tests/test_issue_lifecycle.py` (10), 
  `waves/tests/test_remarks_stay_with_document.py` (6).
- Доки: `docs/PROGRESS.md`, `docs/ARCHITECTURE.md` (1.71), `docs/ISSUE_LIFECYCLE.md`
  (доменная дока с дословной цитатой решения).

## 4. Прогон

`manage.py test issues waves external_api storage --parallel 4 --verbosity=1
--settings=accept_settings` (`PYTHONPATH` → `%TEMP%\sod_accept`) — **2383 теста, OK**;
`makemigrations --check --dry-run --settings=accept_settings` — `No changes detected`.
