# Отчёт М-4-UI-2а-fix-2 + P-7в-fix + М-4-UI-3

**Ветка:** `p2`.
**База задания:** `HEAD origin/p2` на момент старта — `dc53015`.
**Коммит:** `b56e02e` — `mail: М-4-UI-2а-fix-2 + P-7в-fix + М-4-UI-3 — фикс растянутого фильтр-бара; сбор без старины и только INBOX, устойчивая классификация; массовые операции реестра и очереди`.
**Push:** `origin/p2` — `dc53015..b56e02e`.
**Дата:** 06.12.2026.
**Статус:** выполнено; `manage.py check` — 0 issues; `makemigrations --check` — no changes. Тесты написаны, но **не запускались** (прямой запрет задания).

## Порядок работ

Коммит содержит три блока в порядке задания: сначала М-4-UI-2а-fix-2 (диагностика + только шаблоны/CSS), затем P-7в-fix (адаптеры/сервисы/задачи/команда), затем М-4-UI-3 (вьюхи/шаблоны/URL/тесты). Модели и миграции не менялись.

---

# Блок 1. М-4-UI-2а-fix-2 — растянутый фильтр-бар реестра

## 1.1. Диагностика (по пунктам задания)

### 1. Совпадение классов шаблона и селекторов redesign.css

Сверены имена классов в `mail/templates/mail/inbox.html` с селекторами
`static/css/redesign.css`:

| Класс в шаблоне | Селектор в redesign.css | Совпадение |
|---|---|---|
| `mail-filters__row` | `.mail-filters__row` | да |
| `mail-field mail-field--q` | `.mail-field--q` | да |
| `mail-field mail-field--sender` | `.mail-field--sender` | да |
| `mail-field mail-field--category` | `.mail-field--category` | да |
| `mail-field mail-field--status` | `.mail-field--status` | да |
| `mail-field mail-field--sort` | `.mail-field--sort` | да |

Опечаток в именах классов нет. Сами поля-обёртки в шаблоне размечены
корректно. Дополнительно проверено, что в `static/css/app.css` и
`tokens.css` нет конкурирующих `.mail-field*` правил.

### 2. Специфичность Bootstrap

Bootstrap задаёт `.form-control { width: 100% }` для самого input/select,
а не для обёртки. В redesign.css правило `.mail-field .form-control`
(специфичность 0,2,1) сильнее `.form-control` (0,1,0), и redesign.css
подключён после bootstrap.min.css. Сетка `.row`/`.col-*` на поля не
влияет: в основном ряду их нет (см. п. 3). То есть Bootstrap-специфичность
причиной растягивания не является.

### 3. Наличие `row` / `col-lg-*` в основном ряду

В разметке основного ряда:

```html
<div class="mail-filters__row mail-filters__primary">
  ...
</div>
```

классов `row`, `col-lg-*`, `col-md-*` нет. Bootstrap-сетка в основном
ряду отсутствует. (Отдельно: фильтры очереди `/mail/queue/` используют
`row g-2` — это другой экран и в блок 1 не входит.)

### 4. `justify-content: space-between` и `flex-grow > 0`

В исходном CSS было `justify-content` не задан (по умолчанию
`flex-start`), `flex-grow` у полей — 0. Но поля были заданы как
`flex: 0 1 <ширина>px`: `flex-shrink: 1`, а не `0`. При нехватке места
поля сжимались, а на мобильном брейкпоинте `flex: 1 1 100%` растягивал
их на всю строку. `space-between` в правилах фильтр-бара нет.

### 5. Найденная фактическая причина, почему правка «не доходила»

Правила в исходном `redesign.css` **были корректны для десктопа**:
проверка headless Chrome на 1280px давала ширины полей 220/260/240/200/200
и общую ширину ряда ~1172px. Но на стенде/проде браузер получал
**собранную статику, отставшую от шаблона**:

- `staticfiles/css/redesign.css` (collectstatic-копия) — от 06.11.2026,
  без селекторов `.mail-filters__row`/`.mail-field--*`;
- прод-статика `https://stream-cad.ru/static/css/redesign.css` (проверено
  HTTP 200) — 28 836 байт, вхождения `mail-field--q` и
  `mail-filters__row` отсутствуют;
- страница входа отдельно пиновала старую версию
  `redesign.css?v=20261107-s6-search`.

Поэтому при `DEBUG=False`/раздаче статики из `staticfiles` в браузер
уходил старый CSS без правил фильтр-бара — оставался только Bootstrap
(`width: 100%`), и поля растягивались на всю ширину. Жёсткое обновление
страницы не помогало: сервер отдавал старый файл.

## 1.2. Что изменено

`static/css/redesign.css`:

```css
.mail-filters__row {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-start;
    align-items: flex-end;
    gap: 8px 10px;
}
.mail-field {
    min-width: 0;
    flex-grow: 0;
    flex-shrink: 0;
}
.mail-field .form-control,
.mail-field .form-select { width: 100%; }
.mail-field--q { flex: 0 0 220px; }
.mail-field--sender { flex: 0 0 260px; }
.mail-field--category { flex: 0 0 240px; }
.mail-field--status { flex: 0 0 200px; }
.mail-field--sort { flex: 0 0 200px; }
.mail-field--project { flex: 0 0 220px; }
.mail-field--assignee { flex: 0 0 220px; }
.mail-field--due { flex: 0 0 200px; }
.mail-field--pending { flex: 0 0 200px; }
.mail-field--date { flex: 0 0 140px; }
```

Мобильные брейкпоинты прежние: ≤767.98px — 2 колонки
(`flex: 1 1 calc(50% - 4px)`), поиск/«от кого»/даты — на всю строку;
≤575.98px — 1 колонка.

`mail/templates/mail/inbox.html`:

- в `{% block extra_css %}` добавлен **критический инлайн-слой** тех же
  правил. Он применяется независимо от collectstatic/кэша и гарантирует
  фикс даже при отставшей собранной статике. Источник истины —
  `redesign.css`, инлайн-слой — страховка (это отражено комментарием
  в шаблоне);
- у ряда кнопок действий убран `ms-auto` — кнопки выровнены по левому
  краю, а не прижаты вправо.

Версия статики поднята в `storage/adapters/templates/storage/base.html`
и `storage/adapters/templates/registration/login.html`:
`redesign.css?v=20261206-m4ui3`.

## 1.3. Критерий приёмки (расчёт)

Ширины: 220 + 10 + 260 + 10 + 240 + 10 + 200 + 10 + 200 = **1160px**,
плюс левый отступ контейнера 12px → **1172px < 1200px**. Пустое место
справа не заполняется: `flex-grow: 0` и `justify-content: flex-start`.

## 1.4. Тесты блока 1

`mail/tests/test_m4ui2afix2.py`:

- `test_no_bootstrap_grid_in_primary_row` — в основном ряду нет `row`/`col-*`;
- `test_primary_row_is_left_aligned_flex` — `justify-content:flex-start`, `flex-wrap`, `align-items:flex-end`;
- `test_fields_have_fixed_width_without_growth` — `flex: 0 0 220/260/240/200/200px`, нет `flex: 0 1 220px`;
- `test_inputs_fill_their_wrapper` — input/select 100% обёртки;
- `test_actions_row_starts_from_left` — `ms-auto` у ряда кнопок отсутствует;
- `test_mobile_breakpoints_preserved` — ≤767.98px (2 колонки) и ≤575.98px (1 колонка);
- `test_css_version_bumped` — версия `20261206-m4ui3` в странице;
- `FilterBarCssSourceTests.test_redesign_css_has_strict_flex_rules` — те же правила в исходном `redesign.css`.

---

# Блок 2. P-7в-fix — сбор без старины и только INBOX, устойчивая классификация

## 2.1. Первый сбор без старины

`mail/adapters/imap_mailbox.py`:

- при `stored_uid == 0` (первый цикл или сброс UIDVALIDITY) выполняется
  `UID SEARCH SINCE <порог>`, а не `UID 1:*`/полный перебор;
- порог — `mailbox_first_poll_since(mailbox)`:
  - по умолчанию — дата подключения ящика `Mailbox.created_at`
    (в локальной зоне проекта);
  - если задана `MAIL_FIRST_POLL_DAYS` > 0 — `timezone.localdate() - N дней`;
- формат даты — фиксированный английский `dd-Mon-yyyy` (без локали):
  `_imap_search_date`, таблица `_IMAP_MONTHS`;
- последующие циклы — прежний `UID <last_seen_uid+1>:*`;
- при смене UIDVALIDITY watermark сбрасывается и применяется тот же
  SINCE-порог (вместо перебора всего ящика);
- пустая выдача по-прежнему явно отдаёт `last_seen_uid='0'` (контракт
  P-7б-fix №1 не изменён).

Настройки: `MAIL_FIRST_POLL_DAYS` (settings + `.env.example`, по умолчанию 0 —
порог по `created_at`).

## 2.2. Только INBOX

- введена константа `MAILBOX_FOLDER = 'INBOX'`; `connection.select(MAILBOX_FOLDER)`
  выбирает явно INBOX;
- «All mail»/«Все письма», Junk/Spam и прочие папки не выбираются ни в
  каком режиме; `folder_filters`/мультипапочность для поллера не
  вводились.

## 2.3. Устойчивая классификация

### Celery-задача и Redis

- `schedule_email_classify` по-прежнему ставит идемпотентную отметку
  `classification_queued_at` в БД и дополнительно отправляет задачу
  `mail.tasks.classify_queued_email` в Celery/Redis;
- если worker недоступен, сообщение остаётся в очереди Redis и
  отрабатывает позже; если недоступен брокер — исключение
  перехватывается с WARNING, отметка в БД остаётся, письмо разберёт
  Beat (`process_classification_queue`);
- повторная постановка уже стоящего в очереди письма задачу не
  дублирует;
- в eager-режиме (`CELERY_TASK_ALWAYS_EAGER=True`, dev/тесты) задача
  намеренно не отправляется, чтобы не вызывать модель синхронно внутри
  сбора (запрет Спеки P5); очередь БД разбирает Beat.

### Ошибка LLM / нет ключа

- `classify_queued_email_now` при `no_provider`/`error` возвращает письмо
  в конец очереди (`requeue_classification`), письмо остаётся без
  подсказки, `suggested_category` не заполняется;
- задача `classify_queued_email` делает ретраи с паузой
  `MAIL_CLASSIFY_TASK_RETRY_DELAY` до
  `MAIL_CLASSIFY_TASK_MAX_RETRIES` (settings + `.env.example`), каждая
  попытка логируется без тела письма;
- `process_classification_queue` при ошибке/отсутствии провайдера также
  возвращает письмо в очередь и пишет WARNING (повторная очередь не
  застревает в голове FIFO);
- успешная попытка (в т.ч. низкая уверенность/неизвестный код) снимает
  отметку очереди, как раньше.

### Команда manage.py

`mail/management/commands/requeue_mail_classification.py`:

```
python manage.py requeue_mail_classification
python manage.py requeue_mail_classification --limit 100 --dry-run
python manage.py requeue_mail_classification --no-dispatch
python manage.py requeue_mail_classification --company 1
```

- выбирает письма без `suggested_category` (NULL/пусто), без отметки
  очереди, не контрольный набор, не `spam`/`archived`;
- ставит в очередь и (по умолчанию) отправляет Celery-задачу;
  `--no-dispatch` — только БД-очередь; `--dry-run` — только счётчики;
- идемпотентна: повторный запуск не дублирует очередь, уже стоящие
  письма пропускаются; в выводе — «Поставлено в очередь: N из M
  (всего кандидатов, уже в очереди, отправка Celery)».

## 2.4. Тесты блока 2

`mail/tests/test_p7v_fix.py`:

- `test_first_poll_uses_since_and_skips_old_mail` — fake-адаптер со старым
  письмом до порога: в реестр попадает только свежее; поиск — `SINCE`
  от `created_at`;
- `test_days_setting_overrides_created_at` — `MAIL_FIRST_POLL_DAYS`
  перекрывает дату подключения;
- `test_next_cycle_continues_by_uid_watermark` — второй цикл идёт по
  `UID 2:*`;
- `test_only_inbox_is_selected_and_junk_not_collected` — письмо из Junk
  не попадает в реестр, выбран INBOX;
- `test_adapter_selects_inbox_explicitly` — явный `select('INBOX')`.

`mail/tests/test_p7v_classify.py`:

- `test_schedule_sends_task_to_broker` — задача ушла в Celery;
- `test_broker_unavailable_keeps_db_queue_and_logs` — брокер недоступен,
  отметка в БД сохранена, WARNING в лог;
- `test_eager_mode_does_not_call_model_synchronously` — в eager модель
  синхронно не вызывается;
- `test_schedule_is_idempotent_and_does_not_duplicate_task` — повторная
  постановка не дублирует задачу;
- `test_poll_keeps_email_queued_when_worker_unavailable` — сбор при
  недоступном worker: письмо создано и осталось в очереди;
- `test_llm_error_keeps_email_without_hint_and_requeues` — ошибка LLM:
  письма без подсказки, возврат в очередь, повтор даёт подсказку;
- `test_no_provider_keeps_email_queued_without_hint` — нет ключа/провайдера;
- `test_process_queue_retries_after_error_then_hints` — Beat-очередь:
  ошибка → повтор → подсказка;
- `test_retry_policy_reads_settings` — настройки ретраев;
- `test_command_queues_only_emails_without_hint_and_is_idempotent`,
  `test_command_dry_run_changes_nothing`, `test_command_limit` — команда.

Обновлены существующие тесты под новый первый сбор:
`mail/tests/test_imap_smtp.py` (FakeImap поддерживает `SINCE` и даты
писем; ожидания после сброса watermark — SINCE), `mail/tests/test_p7b_adapter.py`
(те же ожидания). Полный прогон не выполнялся.

---

# Блок 3. М-4-UI-3 — массовые операции

## 3.1. UI

- в таблицу реестра (`_inbox_table.html`) и очередь (`queue.html`)
  добавлена колонка чекбоксов `name="ids"` и чекбокс «выделить всё» в
  шапке (`data-role="mail-select-all"`, действует на текущую страницу);
- форма массовых действий (`id="mailBulkForm"` / `mailQueueBulkForm`)
  охватывает таблицу, содержит `{% csrf_token %}` и `next` =
  `request.get_full_path`; кнопки используют `formaction` на три URL;
- панель `.mail-bulk-panel` показывается JS при наличии выделения, без
  перезагрузки; счётчик «Выбрано: N»; стили — в `redesign.css` в духе
  редизайна; скрипт — `static/js/mail_bulk.js`;
- «Подтвердить привязку» есть только в очереди; в реестре её нет.

Сознательное упрощение: выделение действует в пределах текущей
страницы и между страницами не переносится (после HTMX-свопа таблицы
панель скрывается и счётчик обнуляется). Это отражено в шаблоне.

## 3.2. Действия и URL

| Действие | URL (name) | Где |
|---|---|---|
| Разметить спамом | `POST /mail/bulk/spam/` (`bulk_spam`) | реестр и очередь |
| В архив | `POST /mail/bulk/archive/` (`bulk_archive`) | реестр и очередь |
| Подтвердить привязку | `POST /mail/bulk/confirm-binding/` (`bulk_confirm_binding`) | очередь |

Только POST (GET → 405), CSRF обязателен (Django-мидлварь). Сервисы —
в `mail/domain/services.py`: `bulk_mark_spam`, `bulk_archive`,
`bulk_confirm_binding`.

- «Спам»: право `can_mark_spam`; уже скрытые — пропуск «уже в спаме».
- «В архив»: право `can_assign_email` (ГИП/РО, суперюзер); уже архивные —
  «уже в архиве», спам — «письмо в спаме». В отличие от одинарного
  `change_status` массовое действие переводит в архив письмо из любого
  рабочего статуса (new/classified/in_task/registered): цель — убрать
  выборку из работы одним движением. Это зафиксировано в docstring и
  отчёте.
- «Подтвердить привязку»: только письма с категорией (подтверждённой
  или подсказкой) и объектом (`project` или `suggested_object`). Без
  объекта — пропуск «без объекта», без категории — «без категории»,
  уже подтверждённые — «уже подтверждено», закрытые — «закрыто».
  Для разрешённых вызывается тот же `confirm_email_binding`, что и в
  единичном сценарии (категория человека, задание для TASK_REQUEST,
  В12 не ослаблен); единичная форма не менялась.

## 3.3. Права, лимит, атомарность, идемпотентность

- выборка — построчно через `visible_emails(user)`; чужие и
  несуществующие id неотличимы, попадают в «не в вашей области: N»,
  содержимое не раскрывается;
- лимит POST — 200 уникальных id (`MAIL_BULK_MAX_IDS`): превышение
  отклоняется целиком, сообщение без выполнения (проверка и во вьюхе,
  и в сервисе);
- «Спам»/«Архив» — один UPDATE в одной транзакции; подтверждение —
  одна внешняя транзакция на всю пачку (ошибка на любом разрешённом
  письме откатывает уже подтверждённые в этом действии);
- идемпотентность: повторный POST не ломает состояние; повторные
  письма учитываются как пропуски с причинами, счётчики честные;
- флеш: «Обработано: N, пропущено: M (причина; ...)», при пропусках —
  warning; редирект назад через `_safe_next` с сохранением фильтров и
  страницы; HTMX-обновление таблицы не требуется.

## 3.4. Тесты блока 3

`mail/tests/test_m4ui3_bulk.py`:

- `BulkMarkupTests`: чекбоксы/«выделить всё»/панель/счётчик в реестре и
  очереди; кнопка подтверждения только в очереди; GET на bulk-URL → 405.
- `BulkSpamTests`: массовая пометка, идемпотентность («уже в спаме»),
  запрет без права (developer → 403).
- `BulkArchiveTests`: массовый архив, идемпотентность («уже в архиве»),
  запрет без права (viewer → 403).
- `BulkConfirmBindingTests`: применяется только к письмам с
  категорией+объектом; счётчики «без объекта»/«без категории»;
  идемпотентность («уже подтверждено»); единичный сценарий не изменился.
- `BulkSecurityTests`: чужое и несуществующее id неотличимы
  («не в вашей области»); лимит 200; пустая выборка; CSRF без токена →
  403; атомарность (искусственная ошибка на втором письме откатывает
  первое); `_safe_next` отсекает внешний редирект.

---

# Валидация

```
python manage.py check
System check identified no issues (0 silenced).

python manage.py makemigrations --check --dry-run
No changes detected
```

Тесты **не запускались** — ни полный сьют, ни `manage.py test mail`, ни
отдельные модули (прямой запрет задания). MEDIA_ROOT-падёж sandbox в
этом шаге не возникал, потому что тестовые прогоны не выполнялись;
отмечать нечего.

# Файлы коммита

- `sod_core/settings.py`, `.env.example` — `MAIL_FIRST_POLL_DAYS`,
  `MAIL_CLASSIFY_TASK_MAX_RETRIES`, `MAIL_CLASSIFY_TASK_RETRY_DELAY`;
- `mail/adapters/imap_mailbox.py` — SINCE-порог, только INBOX;
- `mail/domain/classify.py`, `mail/tasks.py` — задача классификации,
  ретраи, повторная очередь;
- `mail/management/commands/requeue_mail_classification.py` — команда;
- `mail/domain/services.py`, `mail/adapters/views.py`, `mail/adapters/urls.py`
  — массовые действия;
- `mail/templates/mail/_inbox_table.html`, `inbox.html`, `queue.html`,
  `static/js/mail_bulk.js`, `static/css/redesign.css`,
  `storage/adapters/templates/storage/base.html`,
  `storage/adapters/templates/registration/login.html` — UI/вёрстка;
- тесты: `mail/tests/test_m4ui2afix2.py`, `test_p7v_fix.py`,
  `test_p7v_classify.py`, `test_m4ui3_bulk.py`,
  обновлены `test_imap_smtp.py`, `test_p7b_adapter.py`;
- `docs/PROGRESS.md`, `docs/ARCHITECTURE.md` (1.21).

# Замечания и риски

1. **Деплой статики.** Инлайн-слой в `inbox.html` гарантирует фикс
   фильтр-бара даже при отставшей собранной статике, но для остальных
   правил (`mail-bulk-panel` и др.) на проде нужен
   `collectstatic` — иначе сервер продолжит отдавать старый
   `redesign.css`. Версия `?v=20261206-m4ui3` поднята, чтобы сбросить
   кэш после сборки.
2. **Eager-режим.** При `CELERY_TASK_ALWAYS_EAGER=True` (dev/тесты)
   задача в Redis не отправляется намеренно: иначе модель вызывалась бы
   синхронно в цикле сбора. В проде с брокером нужно
   `CELERY_TASK_ALWAYS_EAGER=false`.
3. **Массовый архив** сознательно не повторяет матрицу переходов
   `STATUS_TRANSITIONS` (архив из любого рабочего статуса); одинарный
   `change_status` не менялся. Если аудит потребует строгую матрицу —
   это отдельное решение.
4. **Подтверждение привязки** на сервере не ограничено только очередью:
   прямой POST обрабатывает письма с категорией+объектом и правом
   владельца, закрытые (spam/archived) пропускаются. UI-кнопка есть
   только в очереди.
5. Модели и миграции не менялись; `makemigrations --check` — no changes.
