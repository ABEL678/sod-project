# Аудит Ф0.3, шаг 1 — модель протокола предъявлений (`feat/f03-presentation-protocol`)

**Дата:** 2026-12-15 (дата в имени файла — по требованию задания; коммиты пакета по часам хоста 13.12.2026).
**Ветка:** `feat/f03-presentation-protocol`; база `main` = `8cd7c4e6b87d7b4dc83a38f55577fd760d704924` (сверено `git rev-parse main`).
**Диапазон:** `8cd7c4e..766712f` — 4 коммита: `6705935` (модели/писатель/реестр/миграции `waves.0007`/`0008`, `issues.0011`), `05a5c25` (32+ теста, страж К5), `6b9d4ad` (`apply_outcomes`), `766712f` (доки). 13 файлов, +1948/−42.
**Роль:** аудит только чтением; код, контракт, миграции и `main` не изменялись, на dev-базу миграции не накатывались, push не выполнялся. Чужие незакоммиченные файлы (`_analysis/*.md`) не тронуты.

---

## 1. Выполненные проверки (с результатами)

| # | Проверка | Команда | Результат |
|---|---|---|---|
| 1 | Прогон задания | `PYTHONPATH=%TEMP%\sod_accept manage.py test waves external_api storage --parallel 4 --verbosity=1 --noinput --settings=accept_settings` | **`Ran 2097 tests` / `OK`**, `System check identified no issues` (порог ≥ 2097 выполнен), exit 0 |
| 2 | Дрейф миграций | `manage.py makemigrations --check --dry-run --settings=accept_settings` | `No changes detected`, exit 0 |
| 3 | Листья графа миграций | `django.db.migrations.loader.MigrationLoader` | по одному листу на приложение: `waves.0008_presentation_protocol_guards`, `issues.0011_issue_presentation`; конфликтов номеров нет, слияний-«голов» нет |
| 4 | Обратимость | `manage.py sqlmigrate waves 0008 --backwards` | обратный SQL есть: `DROP TRIGGER` ×3 + `DROP FUNCTION` ×2; `waves.0007` и `issues.0011` — штатно обратимы (AutoField/AddField) |
| 5 | Единственность писателя (обходы) | изолированные пробы в `%TEMP%\sod_accept\sod_f03_probe.py` (вне репозитория, на тестовой БД, 9 проб) | см. §2 — **два обхода воспроизведены**, один канал ошибки признан ложным (`bulk_update`), один «дырявый» рефреш разрешения после сбоя **не подтверждён** |
| 6 | Маршрут К5 обязан отдавать 501 | чтение `external_api/views.py:754-771`, `external_api/urls.py:102-113`, `external_api/tests/test_k5_presentations_blocked.py:153-219`, `test_k0_sections_api.py:920` | подтверждено: `K5RouteTests` (4 теста) и `test_presentations_returns_501` не изменены переименованием стража; снятие `501` без правки тестов невозможно |
| 7 | Перечень исходов из спеки | `docs/MASTER_SPEC_4.0.md:234` (строка `PresentationOutcome`), `:244` (`apply_outcomes`), `:186` (статусная машина §2.2) | **не выдуман**: ровно `accepted` / `accepted_with_remarks` / `rejected`; `presented` — статус, не исход. Тест фиксирует «ровно три» |
| 8 | Этап только через `record.wave` | `waves/domain/presentations.py:152-166` → `waves/domain/k3_sets.py:101-107`; `storage/domain/spine_models.py:591`; `waves/domain/release_stage_grouping.py:263,407` | согласовано: К5 фильтруется тем же `stage_wave_ids`, что К3; поле `Wave.release_stage_external_id` заполняет пакет С5 (в коде есть) — «второй правды» об отнесении нет |
| 9 | `external_id` + реестр в одной транзакции | `waves/domain/presentation_registry.py:151-180`, `presentation_models.py:184-196`, `storage/domain/services/spine_external_ids.py:253-323` | подтверждено: номер под `select_for_update` проекта, `claim` после `INSERT` в том же `atomic()`, отказ реестра откатывает протокол (есть тест); перевешивание строки на другой объект отбивает `ExternalIdObjectMismatch`, занятость номера держит история реестра |
| 10 | Удаление протокола (проба G) | `record.delete()` | активная строка реестра закрыта (`is_active` = 0), исходы удалены каскадом, `Issue.presentation` → `NULL`; номер остаётся занятым историей — как заявлено |

Замечание по прогону: `manage.py makemigrations` без `PYTHONPATH=%TEMP%\sod_accept` падает `ModuleNotFoundError: accept_settings` — это свойство окружения задания, не дефект пакета.

---

## 2. Обходы писателя (отдельный раздел, воспроизведено пробами)

Пробы лежат **вне репозитория** (`%TEMP%\sod_accept\sod_f03_probe.py`), запускались на тестовой БД через `--settings=accept_settings`; ни одна не является замером времени и не меняет dev-базу.

| Проба | Что сделано | Факт |
|---|---|---|
| A | `PresentationOutcome._base_manager.all().delete()` | **исход удалён молча**: `(1, {'waves.PresentationOutcome': 1})`, строк после = 0. Ни модель, ни QuerySet, ни БД `DELETE` не отбили |
| B | `PresentationOutcome._base_manager.all().update(outcome='rejected')` | отбито триггером БД: `IntegrityError: …UPDATE запрещён` — UPDATE действительно закрыт на уровне БД, а не только ORM |
| C | `PresentationRecord.objects.bulk_create([...])` | **протокол создан**: `external_id = None`, строка реестра не появилась (`registry 1 → 1`) |
| D | сырой `INSERT INTO waves_presentationrecord …` | **прошёл**: триггера на `INSERT` в этой таблице нет |
| E | два одинаковых `INSERT` исхода внутри `_outcome_writer()` | второй отбит ограничением, но `finally` контекст-менеджера выполнил `set_config` на уже сбойной транзакции → исходная ошибка **подменена**: `InternalError: current transaction is aborted` |
| F | `PresentationOutcome.objects.bulk_update([...], ['outcome'])` | отбито доменной ошибкой `PresentationOutcomeWriteError` — `bulk_update` в Django 6.1 идёт через перекрытый путь, отдельного обхода нет |
| G | `record.delete()` после привязки замечания | замечание потеряло протокол (`presentation_id = None`), исходы удалены каскадом, активных строк реестра 0 |
| H | гонка двух `record_outcome` по одному комплекту (проверка `exists` отключена) | вместо заявленного `ValueError('исход уже записан')` вызывающий получил `TransactionManagementError` — ветка `except IntegrityError` (`presentations.py:341-346`) **недостижима** |
| I | после сбоя из E: чтение `current_setting` + сырой `INSERT` без сервиса | разрешение **не утекло**: настройка пустая, `INSERT` отбит. Риск «разрешение осталось включённым после сбоя» не подтверждён |

Вывод по обходам: три уровня защиты держатся для **UPDATE** исхода (модель + QuerySet + триггер) и для **INSERT** исхода (модель + QuerySet + триггер). Не держатся два пути, и оба обещаны в доках как закрытые:

* **`DELETE` исхода** — на уровне БД не закрыт вообще, а `_base_manager` (штатный «плоский» `Manager`, который Django создаёт, когда `Meta.base_manager_name` не задан) обходит перекрытый `PresentationOutcomeQuerySet`;
* **`INSERT` протокола** — не закрыт ни на одном уровне: `bulk_create`/сырой SQL даёт протокол без `external_id` и без строки реестра.

Остающаяся граница «`psql`-`INSERT` с вручную выставленной настройкой» зафиксирована честно и подтверждается: это не новый дефект (та же граница у `storage_task_estimate_change`, `storage.0068`).

---

## 3. Находки

Формат: `<файл>:<строка> / <проблема> / <серьёзность> / <как исправить>`.

### 3.1 MAJOR

**M-1.** `waves/domain/presentation_models.py:241` (модель `PresentationOutcome`, `Meta` без `base_manager_name`) + `waves/migrations/0008_presentation_protocol_guards.py:75-99` (нет триггера на `DELETE`) / заявленное «исход неизменяем» и «обход закрыт на трёх уровнях» не держится на `DELETE`: `PresentationOutcome._base_manager.all().delete()` удаляет исход молча (проба A), стирая факт решения аттестации без следа / **MAJOR (воспроизведено)** / добавить в `waves.0008` третий триггер — `BEFORE DELETE ON waves_presentationoutcome`, разрешающий удаление только каскаду от протокола (`WHEN pg_trigger_depth() > 1`), с `ERRCODE='check_violation'` и симметричным `DROP TRIGGER` в `reverse_sql`; тест в `waves/tests/test_presentation_protocol.py` рядом с `test_raw_insert_without_service_is_refused_by_database`. Альтернатива (`Meta.base_manager_name = 'objects'`) **не годится**: сломает каскадное удаление протокола (проба G).

**M-2.** `waves/domain/presentation_models.py:116-123, 159-196` (поле `external_id` nullable, `INSERT` протокола не защищён) + `waves/migrations/0008_presentation_protocol_guards.py:36-52` (для `waves_presentationrecord` есть только `no_update`) / `PresentationRecord.objects.bulk_create(...)` и сырой `INSERT` создают протокол с `external_id = NULL` и **без строки реестра** (пробы C, D): единственный писатель протокола не единственный, а К5 обязан отдать `presentation.external_id` непустым (контракт §1.1/:160, §7.2) — такой протокол попадёт в `stage_presentation_records` и сломает снимок / **MAJOR (воспроизведено)** / (а) сделать `external_id` `null=False` (миграция `waves.0009`), (б) добавить `BEFORE INSERT` триггер на `waves_presentationrecord`, требующий транзакционную настройку, которую выставляет только `PresentationRecord.save()` (симметрично `sod.presentation_outcome_writer`, например `sod.presentation_record_writer`), (в) тест «`bulk_create` протокола отбит БД», (г) до реализации — сузить формулировки в `docs/ARCHITECTURE.md` (1.60, п. 4) и `docs/MASTER_SPEC_4.0.md:213`.

**M-3.** `waves/domain/presentations.py:85-105` (`_outcome_writer`, `finally`) / при отказе `INSERT` исхода `finally` выполняет `set_config` на уже прерванной транзакции, поэтому исходная ошибка подменяется: проба E даёт `InternalError`, проба H (гонка двух `record_outcome`) — `TransactionManagementError` вместо заявленного `ValueError('Исход по комплекту … уже записан')`. Ветка `except IntegrityError` (`presentations.py:341-346`) — **мёртвый код**, а наружу вместо чистого отказа уходит 500 / **MAJOR** / снимать разрешение только на живой транзакции и не подменять ошибку: `finally:` → `if connection.needs_rollback: return` либо обернуть сброс в `try/except DatabaseError` с `logger.warning`; переносить `except IntegrityError` внутрь блока, где транзакция ещё пригодна, либо ловить `DatabaseError` по `sqlstate`. Тест: гонка через мок `exists` (как проба H) должен давать `ValueError`, не `TransactionManagementError`.

### 3.2 MINOR

**m-1.** `docs/ARCHITECTURE.md` (редакция 1.60, п. 4), `docs/PROGRESS.md` (запись 13.12.2026, п. 5), `docs/MASTER_SPEC_4.0.md:213` / «обход закрыт на трёх уровнях», «`bulk_create()`/сырой SQL закрыт» — сильнее факта (см. M-1, M-2); это тот же класс дефекта, на котором уже спотыкался аудит К5-A1 («страж доказывает только `save()`») / **MINOR (но обязателен к правке вместе с M-1/M-2)** / после правки кода — уточнить формулировки; если код не правится, добавить в доки оговорку «`DELETE` исхода и `INSERT` протокола держатся на соглашении» и вынести как открытый вопрос владельцу.

**m-2.** `docs/PROGRESS.md` (запись 13.12.2026, п. 7) / указано «32 теста» и «`Ran 2095 tests`», фактически в `waves/tests/test_presentation_protocol.py` **34** теста, прогон — **2097** (сверено подсчётом `def test_` и прогоном задания) / **MINOR** / привести числа к факту (34 / 2097); та же правка в сообщении коммита `05a5c25` не требуется (история не переписывается).

**m-3.** `waves/domain/presentations.py:369-434` (`apply_outcomes`) / спека §7 (`docs/MASTER_SPEC_4.0.md:244`) объявляет `apply_outcomes(...) -> None`, реализация возвращает список записанных исходов / **MINOR** / либо привести аннотацию к спеке (`-> None` и не возвращать), либо зафиксировать расширение в `MASTER_SPEC` §7 — расхождение сигнатуры публичного API с нормативом.

**m-4.** `waves/migrations/0008_presentation_protocol_guards.py:26-29` и `presentation_models.py:38-41` / оговорка про `psql`-`INSERT` с ручной настройкой честна, но не назван второй, более дешёвый путь: `_base_manager` (M-1) и `bulk_create` протокола (M-2) — читатель доков решит, что они закрыты / **MINOR** / перечислить в оговорке все три пути или закрыть их (M-1/M-2).

### 3.3 INFO

**i-1.** `waves/domain/presentation_registry.py:106-128` / при совпадении с **живым** протоколом `prepare_presentation_identity` делает `return` до заполнения `external_id`; `INSERT` всё равно упадёт на `uniq_presentation_number_per_project`, то есть поведение верное, но `external_id` остаётся пустым — путь «протокол без идентификатора» всё же конструируется в памяти / INFO / переставить заполнение `external_id` выше раннего `return` или явно поднять `ValidationError` по занятому номеру.

**i-2.** `waves/domain/presentations.py:437-465` (`assign_issue_to_presentation`) / привязка замечания к протоколу не неизменяема: повторное отнесение к другому протоколу переписывает `Issue.presentation` без записи истории; при удалении протокола замечание молча теряет этап (проба G) / INFO / решить владельцу: запретить переотнесение либо писать его в историю; для К5 зафиксировать поведение «замечание без протокола в снимок не входит».

**i-3.** `waves/tests/test_presentation_protocol.py:548-556` (`test_increment_status_change_guard_still_blocks_direct_save`) и `external_api/tests/test_k5_presentations_blocked.py:320-331` / смена `Increment.status` по-прежнему обходится `QuerySet.update()` (тест это фиксирует, Ф0.2): писатель исходов закрыт, а статусная машина §2.2 — нет. Вне объёма пакета, но К5 читает статусы, поэтому «предъявлен/принят» может появиться без протокола / INFO (вне объёма) / вынести в остаток пакета Ф0.3 или отдельным шагом: триггер/перекрытый QuerySet на `Increment` по образцу `PresentationOutcome`.

---

## 4. Вывод по готовности К5

**Готовность источника — да; готовность снимка — нет (и не должна была наступить в этом шаге).**

1. **Модели и связи есть:** `PresentationRecord`, `PresentationOutcome`, `Increment.presentation_record`, `Issue.presentation` — страж К5 (`K5SourceFactsTests`) переведён с «отсутствия» на «готовность», и это не ослабление: `K5RouteTests` (4 теста, `501`/конверт/без параметра/чужой проект/`403`) и `test_presentations_returns_501` не тронуты, поэтому **снятие `501` без правки тестов невозможно** (фокус 6 выполнен). Ревизия 2.7 по-прежнему обязательна.
2. **Фильтр этапа согласован:** `stage_presentation_records` использует `stage_wave_ids` — то же правило, что К3/К4; поле `Wave.release_stage_external_id` заполняется пакетом С5 (`release_stage_grouping.py`), второго поля этапа нет. Снимок К5 после ревизии 2.7 собирается из трёх уже существующих чтений (`stage_presentation_records` → `presentation_outcomes` → `presentation_issues`) — MAJOR-находки по «связи и смыслу» **нет**.
3. **Наполнение данными:** протоколы создаёт только сервис предъявления, UI предъявления — остаток пакета Ф0.3, поэтому фактов предъявлений в dev-базе 0 и «данных нет» не должно превращаться в пустой `200` (§2.3/С10): маршрут обязан остаться `501` — это подтверждено кодом и тестами.
4. **Что мешает объявить источник «защищённым»:** M-1 и M-2 (горячие адреса защиты, воспроизведены), M-3 (мёртвая ветка отказа). Пока они открыты, фраза «единственный писатель» в доках — обещание сильнее факта, то есть ровно та причина, по которой аудит К5-A1 не принял прошлый страж.

---

## 5. Вердикт

**CHANGES REQUIRED** (не APPROVE).

* Правильное: перечень исходов из спеки, `pres:{project}:{n}` с регистрацией в реестре в одной транзакции и запретом переиспользования номера, отказ реестра откатывает протокол, этап — только через `record.wave` и тем же запросом, что К3, миграции с одним листом на приложение и обратимым `--backwards`, `makemigrations --check` чист, прогон `2097/OK`, маршрут К5 по-прежнему `501` и это закреплено тестами.
* Блокирующее для приёмки **как заявлено**: M-1 (`DELETE` исхода через `_base_manager` стирает исход), M-2 (`bulk_create`/сырой `INSERT` создают протокол без `external_id` и без реестра), M-3 (`except IntegrityError` недостижим — отказ подменяется `InternalError`/`TransactionManagementError`). Каждый имеет воспроизведение и конкретное исправление в §3.
* m-1 (формулировки доков) правится в том же шаге, что M-1/M-2: либо закрыть пути, либо явно назвать их границей.
* Повторная приёмка: после правок прогнать `waves external_api storage --parallel 4` (≥ 2097) плюс новые тесты на `DELETE` исхода, `bulk_create` протокола и гонку `record_outcome`.

---
*Аудитор: code-reviewer*
