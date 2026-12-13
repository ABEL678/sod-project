# Переопределение итога согласования — отдельный явный случай

**Дата:** 21.12.2026
**Ветка:** `feat/outcome-override` от `main` `7df6ea6`
**Коммиты:** `333ee43` — обязательное обоснование (сервис, API, форма, инвариант БД);
`b0d796e` — видимая пометка в карточке и реестре; третий (этот) — тесты, доки, записка.
**Решение владельца (дословно):** «переопределение оставить, но считать его
отдельным явным случаем с обязательным обоснованием и пометкой в карточке».

---

## 1. Что было до шага (проверено по коду)

| Что | Факт до шага |
|---|---|
| Сервис | `storage/domain/services/workflow.py::apply_outcome_override` — обоснование проверялось (`strip()` + `ValueError`), обоснование обрезалось, автор/время писались |
| История | `ChangeSetEntry(version=document.current_version, entry_type='result_override', text=justification, created_by=user)` — существующий механизм, автор и `created_at` есть |
| Сброс | `_clear_outcome_override` вызывается из `storage/domain/services/issues.py` при новом блокирующем замечании (через `issues/services.py:357`) — поведение **уже было** |
| Модель | `outcome_override` (bool), `outcome_override_by`, `outcome_override_at`, `outcome_override_text` — все `blank=True`/`default=''`, **инварианта не было** |
| Карточка | мелкий бейдж «переопределено ГИПом», только `title` с обоснованием; без автора и времени |
| Реестр | признака переопределения **не было вовсе** |
| Форма | `<input name="override_justification" required>` в обычном POST-форме без JS: пробельное значение проходило клиентскую проверку, а отказ сервера браузер показывал сырым JSON |

**Вывод:** дыра была не в сервисе, а в границах — (а) признак «переопределено»
можно было поставить в обход сервиса (admin/shell/будущий код) без обоснования,
автора и времени; (б) пользователь получал отказ в виде JSON; (в) в карточке не
было видно кто/когда/с какого на какой, а в реестре признака не было совсем.

## 2. Что сделано

### 2.1 Обязательное обоснование (единый текст, три слоя)

`storage/domain/outcomes.py`:
- `OVERRIDE_JUSTIFICATION_REQUIRED` — единый текст отказа для сервиса, API и формы;
- `OVERRIDE_FROM_STATUS = 'C'`, `OVERRIDE_TO_STATUS = 'B'` — переопределение всегда C → B.

Слои:
1. **Сервис** — `apply_outcome_override`: пустое/пробельное обоснование → `ValueError(OVERRIDE_JUSTIFICATION_REQUIRED)`; запись в журнал версии не создаётся.
2. **API** — `storage/adapters/views/documents.py`: `DocumentWorkflowView` и `DocumentInternalStatusView` проверяют `override_justification` **до** вызова сервиса и возвращают `400` с тем же текстом (`ERROR_CODE_VALIDATION`). Успешный ответ теперь содержит `outcome_override` (кто/когда/C → B/обоснование).
3. **Форма** — `document_detail.html`: `data-outcome-override-form` + JS `prepareOutcomeOverrideForm()` — пустое/короткое (`< 3` символов после `trim()`) поле не отправляется, отказ показывается в форме, отказ сервера — тем же текстом, а не сырым JSON.

### 2.2 Инвариант хранения

`Document.Meta.constraints` → `CheckConstraint document_outcome_override_requires_reason`:
`outcome_override=False` **ИЛИ** (`outcome_override_text <> ''` **И** `outcome_override_by IS NOT NULL` **И** `outcome_override_at IS NOT NULL`).
Плюс `Document.clean()` с человеческим сообщением. Миграция
`storage/migrations/0073_document_outcome_override_requires_reason.py` — **только файлом, на dev не накатывалась**.

### 2.3 Пометка в карточке и реестре

`storage/domain/outcomes.py::outcome_override_info(document)` → `None` или
`{from_status, to_status, from_label, to_label, by, by_label, at, justification}`.

- **Карточка** (`document_detail.html`): баннер `data-role="outcome-override-banner"` —
  «Итог переопределён ГИПом: C → B», кто, когда (`d.m.Y H:i`), обоснование;
  рядом с итогом согласования — чип `C → B · итог переопределён`.
- **Реестр** (`storage/adapters/tables.py::render_suitability_code`): бейдж
  `C → B · переопределён` в колонке «Статус документа», `data-role="outcome-override-mark"`,
  в тултипе — кто/когда/обоснование. `outcome_override_by` добавлен в
  `select_related` реестра (`storage/domain/services/project_views.py`).

### 2.4 История и сброс

- Запись остаётся в существующем механизме `ChangeSetEntry('result_override')`
  (автор — `created_by`, время — `created_at`), повторное переопределение
  дописывает запись, прежняя история сохраняется.
- Новое блокирующее замечание снимает переопределение (`_clear_outcome_override`);
  это поведение закреплено тестом (код не менялся).

## 3. Тесты

`storage/tests/test_outcome_override_explicit.py` — 11 тестов:

1. сервис: отказ на `''`, `'   '`, `'\t\n  '`; признак не выставлен, записей нет;
2. API: `400` + `OVERRIDE_JUSTIFICATION_REQUIRED` на пробельное обоснование;
3. API: поле не передано вовсе → `400` с `APPROVAL_BLOCKED_MESSAGE`, переопределения нет (молча не применяется);
4. инвариант: `Document.clean()` → `ValidationError`; прямой `save()` → `IntegrityError` (CheckConstraint);
5. форма: карточка отдаёт `data-outcome-override-form`, `data-override-justification`, `data-justification-required`, `required`;
6. с обоснованием: применяется, API отдаёт `outcome_override` (C → B), карточка показывает баннер/автора/обоснование, реестр — бейдж и тултип;
7. `outcome_override_info` — поля C → B, автор, время, обоснование; без переопределения — `None`;
8. сброс новым блокирующим замечанием: сняты признак, автор, время, обоснование; итог снова C;
9. повторное переопределение: две записи `result_override` с прежним и новым обоснованием, обе с автором;
10. запись истории несёт `entry_type='result_override'`, автора и время;
11. правило А/В/С и агрегация не изменились.

## 4. Границы шага

- Правило А/В/С и агрегация (`document_status`, `aggregate_status`, `approval_outcome`) **не менялись**.
- Блокировка форм 9/10 не тронута.
- Контракт спайна (`docs/SPINE_CONTRACTS_K1_K5.md`, `external_api`) не правился.
- `main` не тронут, пуш не выполнялся. Миграция на dev не накатывалась.
- `_analysis/` и отчёты аудита не изменялись (создан только этот файл).

## 5. Открытые вопросы

Нет. Переопределение остаётся осознанным исключением SPEC 2.0 ред. 3 п. 6, но
теперь оформлено: без причины не применяется, причина и автор видны человеку
в карточке и реестре, история не теряется, новое блокирующее замечание снимает
переопределение.


## 6. Закрытие правок по аудиту (15.12.2026, вердикт «принять с правками»)

Отчёт аудита — `docs/audit/2026-12-15-outcome-override.md`. Правки B-1…B-6
закрыты в ветке `feat/outcome-override` (база правок — `a636be2`).

- **B-1.** Новое поле `Document.outcome_override_by_name` — снимок имени
  автора на момент переопределения (`apply_outcome_override` пишет его,
  `_clear_outcome_override` очищает). FK `outcome_override_by` остался
  `SET_NULL`; `CheckConstraint` теперь принимает автора либо по FK, либо по
  снимку, поэтому удаление пользователя проходит, а карточка продолжает
  показывать автора (`outcome_override_info()['by_retained'] = True`).
  Побочно найден и исправлен дефект того же сценария: журнал карточки падал
  при `ChangeSetEntry.created_by IS NULL` (`document_detail.html:262`).
- **B-2.** `Document.clean()` требует обоснование, автора и время с
  `ValidationError({'outcome_override_by': …})` / `{'outcome_override_at': …}` —
  админка и любые формы показывают отказ, а не 500 из БД.
- **B-3.** Миграция `storage.0073` (файл, на dev не накатывалась) дополнена
  `RunPython`-нормализацией **до** `AddConstraint`: полное переопределение
  получает снимок имени (если его не было), неполное (без обоснования,
  времени или автора — ставилось в обход сервиса) снимается целиком.
  Причина «нельзя восстановить»: обоснование/автор не выводятся из данных.
  На dev затронуто строк: 0 (замер аудита: overridden=0 из 5). Обратная
  операция — `RunPython.noop`.
- **B-4.** `DocumentInternalStatusView` проверяет пустое обоснование только
  для действий `OVERRIDE_INTERNAL_ACTIONS = ('approve_internal', 'submit_review')`;
  остальные действия (`send_to_review`, `return_to_rework`) больше не
  получают отказ про переопределение — поведение эндпоинта такое же, как до шага.
- **B-5.** `docs/ARCHITECTURE.md`: строка «Статус» восстановлена целиком
  (запись 1.69 случайно вклинилась внутрь строки 1.7), запись 1.69 вынесена
  отдельной строкой, добавлена запись 1.70 о правках B-1…B-6.
- **B-6.** Пометка актуализируется двумя слоями: `outcome_override_info()`
  возвращает `None`, если открытых блокирующих замечаний нет (пометка не
  утверждает неактуальное, история остаётся в `ChangeSetEntry('result_override')`),
  и `sync_outcome_override()` снимает флаг в БД, когда исчезло последнее
  открытое блокирующее замечание — вызывается из `update_issue_status`
  (закрытие/аннулирование замечания) и `set_issue_blocking` (снятие флага).
  Правило А/В/С и агрегация не тронуты.

Проверка: `.venv\Scripts\python.exe manage.py test waves external_api storage
--parallel 4 --verbosity=1 --settings=accept_settings` (`PYTHONPATH` →
`%TEMP%\sod_accept`) — **2317 тестов, OK**; `makemigrations --check` —
`No changes detected`. Новые тесты B-1 и B-6 на коде `a636be2` во временном
worktree падают (`AttributeError: … outcome_override_by_name`,
`AssertionError: True is not false`), после правки зелёные.
Миграция на dev не накатывалась, `main` (`7df6ea6`) не тронут, пуш не выполнялся.
