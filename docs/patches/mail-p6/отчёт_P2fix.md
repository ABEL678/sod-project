# Отчёт P-2-fix — legacy-watermark P-2, пред-проверка В11, TTL лока, BODY.PEEK

**Этап:** P-2-fix (закрытие находок ре-аудита P-7б-fix: N1, N2, N3; косметика N5/N6).
**Ветка:** `p2` (основное дерево).
**База:** `88819e4` (P-7б-fix).
**Дата:** 05.12.2026.
**Статус:** реализовано, тесты зелёные, коммит и пуш — в конце отчёта.

Запреты соблюдены: промпты v1–v4, `fake_classify`, порог 0.6, В12, дедуп и
очередь P-5 не изменялись; поведение Mailbox-поллера изменено только по
пунктам N1/N2/BODY.PEEK. Миграций нет: схема БД не менялась.

## 1. (Критично N3) Legacy-контур P-2: watermark при сбросе UIDVALIDITY

**Дефект воспроизведён до фикса** (живой прогон на `ImapSmtpAdapter` +
`FakeImap` + `fetch_mail_account`): ящик `last_uid='500'`, `uidvalidity='42'`;
сервер отдаёт `UIDVALIDITY=99` и пустой INBOX. Адаптер отдавал
`last_seen_uid=''`, сервис сохранял новый `uidvalidity=99`, но не трогал
`last_uid='500'`; следующий цикл искал `UID 501:*`, и письмо с UID 1
терялось (`created=0`).

**Фикс (по аналогии с 88819e4):**
- [mail/adapters/imap_smtp.py](mail/adapters/imap_smtp.py) — `fetch_new`
  всегда отдаёт `self.last_seen_uid = str(max_uid)`, включая `'0'` при
  пустой выдаче после смены UIDVALIDITY (раньше — `''`);
- [mail/domain/services.py](mail/domain/services.py) — `_register_fetch_success`
  принимает `0` как валидный watermark:
  `if last_seen_uid and str(last_seen_uid).isdigit(): account.last_uid = str(...)`;
  пустая строка остаётся единственным признаком «адаптер watermark не сообщил».

**Интеграционный тест «адаптер → сервис → БД»:**
`mail/tests/test_imap_smtp.py::ImapFetchTests.test_empty_after_uidvalidity_change_resets_watermark`:
`500/42` → сервер `99` + пустой INBOX → в БД `uidvalidity='99'`,
`last_uid='0'`; затем в пересозданном ящике появляется UID 1 → следующий
цикл `fetch_mail_account` создаёт письмо (`created=1`), `last_uid='1'`,
поиск идёт `UID 1:*`. Тест пройден.

## 2. (N2) Пред-проверка В11 в Mailbox-поллере

В [mail/domain/services.py](mail/domain/services.py) `poll_mailbox` теперь
считает `mail_daily_incoming_count` и проверяет лимит **до** `fetch_new`.
При исчерпании:

- возвращается отчёт с `limit_reached=True`, `fetched=created=0`;
- `fetch_new` не вызывается (нет сетевой активности);
- watermark и `last_fetch_at` не двигаются (`advance_watermark=False`,
  `touch_fetch_at=False`), ящик остаётся `active`, `failure_count=0`;
- проверка по ходу цикла сохранена для случая, когда лимит исчерпывается
  уже созданными в этом цикле письмами.

**Тесты:**
- `test_limit_precheck_skips_network_and_resumes` — лимит исчерпан:
  `transport.fetch_calls == 0`, watermark `0`, `last_fetch_at is None`,
  `status=active`; после поднятия лимита сбор работает (`created=1`,
  `fetch_calls=1`, watermark `1`);
- `test_limit_mid_cycle_stops_after_created` — лимит 1, два письма:
  создано 1, цикл остановлен без сдвига watermark; следующий цикл после
  восстановления лимита добирает второе (первое — дубль), watermark `2`.
  Тесты пройдены.

## 3. (N1) TTL лока поллера — выбранный вариант и обоснование

**Выбран вариант «wall-clock дедлайн цикла + TTL лока выше ограниченного
worst-case»** (а не только увеличение TTL под литеральный worst-case).

**Почему не только TTL.** Литеральный worst-case сети — 100 писем ×
`MAIL_IMAP_TIMEOUT` 60 с = 6000 с плюс connect/login/select/search; TTL под
него составил бы ~6300–6600 с (≈1,8 ч). После падения воркера лок блокировал
бы ящик почти два часа — это противоречит смыслу TTL = 2×poll_interval.

**Что сделано:**
- [mail/adapters/imap_mailbox.py](mail/adapters/imap_mailbox.py): бюджет
  времени цикла `MAILBOX_CYCLE_TIME_BUDGET` (по умолчанию 240 с, минимум
  30 с). `fetch_new` фиксирует дедлайн на входе (включая connect/login/
  select/search) и перед каждым FETCH проверяет время. При исчерпании
  выборка останавливается, `last_seen_uid` — по последнему **выбранному**
  письму, остаток добирается следующим циклом (потерь нет). Текущий FETCH
  успевает завершиться, т.е. перебор бюджета — не более одного
  `MAIL_IMAP_TIMEOUT`.
- [mail/adapters/mailbox_lock.py](mail/adapters/mailbox_lock.py):
  `mailbox_lock_ttl(poll_interval) = max(2×poll_interval,
  бюджет + MAIL_IMAP_TIMEOUT + 600, 60)`. При значениях по умолчанию —
  `240 + 60 + 600 = 900` с (15 мин) вместо прежних 600 с (а для
  `poll_interval=60` — вместо 120 с). Запас 600 с — на разбор/сохранение
  уже скачанных писем (сеть бюджетом ограничена, обработка идёт после
  выборки). `RedisMailboxLock`/`LocalMailboxLock` используют этот TTL;
  лок P-2 (`mail:fetch:*`) не изменён.
- Конфигурация: `MAILBOX_CYCLE_TIME_BUDGET` в [sod_core/settings.py](sod_core/settings.py)
  и [.env.example](.env.example).

**Итог:** цикл ограничен бюджетом + один сетевой таймаут + обработка;
TTL лока выше этого ограничения, поэтому перекрытие двух циклов одного
ящика исключено. Остаточный риск: обработка 100 уже скачанных крупных
писем может приблизиться к запасу 600 с — запас — константа 600
(`MAILBOX_CYCLE_PROCESSING_MARGIN`), а не переменная окружения: меняется
правкой кода.

**Тесты:**
- `mail/tests/test_fetch_lock.py::MailboxLockTtlTests.test_ttl_covers_cycle_budget`
  — `mailbox_lock_ttl(300)=900`, `(60)=900` (> прежних 120),
  `LocalMailboxLock/RedisMailboxLock` дают 900, redis-ключ `mail:poll:1`
  получает TTL 900;
- `test_ttl_uses_settings` — бюджет 120, таймаут 30 → 750;
- `mail/tests/test_p7b_adapter.py::MailboxImapAdapterTests.test_cycle_time_budget_stops_fetching`
  — при подменённом `monotonic` выбирается только первое письмо,
  watermark `1` (остаток — следующим циклом). Тесты пройдены.

## 4. (BODY.PEEK) Поллер не помечает письма прочитанными

В [mail/adapters/imap_mailbox.py](mail/adapters/imap_mailbox.py) `_fetch_raw`
переключён с `(RFC822)` на `(BODY.PEEK[])`: содержимое письма идентично,
но сервер не ставит флаг `\Seen`. P-2-адаптер (`ImapSmtpAdapter`) оставлен
на `RFC822` — по заданию менялся только Mailbox-поллер.

**Тест:** `test_fetch_uses_body_peek_and_does_not_mark_seen` — заглушка
`FakeImap` ведёт серверную модель `\Seen`/spec: после сбора
`fetch_specs == ['(BODY.PEEK[])']`, `seen == set()`, тело письма совпадает
с исходным. Тест пройден.

## 5. (N5) Мёртвый `mail_daily_classification_count`

Выбран вариант «задействовать», без удаления публичной функции:
- общий запрос вынесен в `_daily_classification_count(company_id)`
  ([mail/domain/services.py](mail/domain/services.py));
- `mail_daily_classification_count(company | pk)` — тонкая обёртка
  (принимает и объект `Company`, и pk);
- `classification_remaining(company_id)` вызывает
  `mail_daily_classification_count(company_id)`.
Дублирования запроса и мёртвого кода нет; поведение лимита не изменилось
(тесты P-5/P-7б по очереди классификаций зелёные).

## 6. (N6) Косметика

- `FakeMailboxTransport.fetch_new` эмулирует боевой адаптер: отдаёт
  `'0'` при пустой выдаче, а не `''`
  ([mail/tests/test_p7b_poller.py](mail/tests/test_p7b_poller.py)).
- Docstring `test_p7b_poller.py` актуализирован: отложенная классификация
  через очередь P-5, пред-проверка В11 до `fetch_new`, остановка по ходу
  цикла.

## 7. Тесты и прогоны

- `manage.py check` — **0 issues**.
- `manage.py makemigrations --check --dry-run` — **No changes detected**
  (миграций нет).
- `manage.py test mail --parallel 4 --verbosity=1` — **Found 351,
  Ran 351, OK** (750.5 с). База 344 + 7 новых тестов:
  1. `test_empty_after_uidvalidity_change_resets_watermark` (P-2);
  2. `test_limit_precheck_skips_network_and_resumes`;
  3. `test_limit_mid_cycle_stops_after_created`;
  4. `test_fetch_uses_body_peek_and_does_not_mark_seen`;
  5. `test_cycle_time_budget_stops_fetching`;
  6. `test_ttl_covers_cycle_budget`;
  7. `test_ttl_uses_settings`.
- Точечный прогон новых тестов до полного — 7/7 OK.

## 8. Документация

- `docs/ARCHITECTURE.md` — **1.20** (дата 05.12.2026): в историю версий и
  §10.4 добавлены P-2-fix (watermark legacy P-2, пред-проверка В11,
  бюджет/TTL цикла, BODY.PEEK).
- `docs/PROGRESS.md` — запись P-2-fix (дата, суть, тесты 351/351,
  ARCHITECTURE 1.20).
- `.env.example` — `MAILBOX_CYCLE_TIME_BUDGET=240` с пояснением.

## 9. Файлы, коммит, пуш

Изменено 12 файлов:
- код: `mail/adapters/imap_smtp.py`, `mail/adapters/imap_mailbox.py`,
  `mail/adapters/mailbox_lock.py`, `mail/domain/services.py`,
  `sod_core/settings.py`;
- тесты: `mail/tests/test_imap_smtp.py`, `mail/tests/test_p7b_adapter.py`,
  `mail/tests/test_p7b_poller.py`, `mail/tests/test_fetch_lock.py`;
- доки/конфиг: `docs/ARCHITECTURE.md`, `docs/PROGRESS.md`, `.env.example`.

Коммит: `dd92ffc` (ветка `p2`, один коммит).
Пуш: `origin/p2` обновлён `88819e4..dd92ffc` (05.12.2026).

## 10. Замечания

- TTL лока теперь 900 с по умолчанию (вместо 600) и 900 с для малых
  `poll_interval`; после падения воркера ящик может быть пропущен до
  ~15 мин — это плата за отсутствие перекрытия циклов (fail-safe:
  письма ждут, потерь нет).
- `ImapSmtpAdapter` (P-2) по-прежнему использует `RFC822` и помечает
  письма прочитанными: это legacy-контур EmailAccount, задание меняло
  только Mailbox-поллер. При необходимости — отдельный шаг.
- Запас 600 с на обработку — константа `MAILBOX_CYCLE_PROCESSING_MARGIN`;
  если на практике появятся циклы с сотнями крупных вложений, запас
  настраивается вместе с бюджетом.
