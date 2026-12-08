# Отчёт P-7б-fix — находки аудита P-7б

**Этап:** P-7б-fix (продолжение P-7б; ARCHITECTURE 1.19).
**Ветка:** `p2` (основное дерево).
**База:** `e93f3d9` (P-7б: `a4af829` + `e93f3d9`).
**Дата:** 05.12.2026.
**Статус:** реализовано, тесты зелёные, коммит и пуш — в конце отчёта.

Запреты P-7б соблюдены: SMTP (P-7в) и внутренний обмен (P-7г) не
реализовывались; сборщик P-2 (`EmailAccount`, `fetch_mail_all`,
`ImapSmtpAdapter`), промпты v1–v4, `fake_classify`, порог 0.6 и В12 не
изменялись.

## 1. Сброс UIDVALIDITY (критично)

**Что сделано.** [mail/adapters/imap_mailbox.py](mail/adapters/imap_mailbox.py)
теперь всегда отдаёт `last_seen_uid = str(max_uid)`, включая `'0'` при
пустой выдаче после смены UIDVALIDITY (раньше отдавалась пустая строка).
[mail/domain/services.py](mail/domain/services.py) в
`_register_poll_success` принимает `0` как валидный watermark
(пустая строка остаётся единственным признаком «адаптер watermark не
сообщил» — для тестовых транспортов без watermark).

**Тесты.**
- `test_empty_after_uidvalidity_change_reports_zero` — адаптер отдаёт
  `'0'` при пустом INBOX и UIDVALIDITY 99.
- `test_service_persists_zero_and_next_cycle_collects_old_uids` —
  интеграция «адаптер → сервис → БД»: ящик с watermark 500 и
  UIDVALIDITY 42, сервер отдаёт UIDVALIDITY=99 и пустой INBOX → в БД
  `uidvalidity=99`, `last_seen_uid=0`; следующий цикл собирает письмо с
  UID 1 (< 500).

## 2. Отложенная классификация поллера (важно) — выбран основной вариант

**Выбран вариант «отложенная очередь», а не синхронная классификация с
батчем 25.** Причины:

1. Синхронная классификация 100 писем (или даже 25) при таймауте модели
   до 120 с делает цикл поллера минуты/часы — это и было причиной
   находки о TTL лока (2 × poll_interval), а также блокировало Beat-воркер.
2. У P-5 уже есть очередь, retry-семантика при недоступной модели и
   журнал LLMCallLog — дублировать её в поллере не нужно.
3. Ручной `import_eml` остаётся синхронным (пользователь у экрана) — как
   требовалось.

**Что сделано.**
- `poll_mailbox` больше не вызывает `classify_email`; после создания
  письма вызывает `schedule_email_classify` (механика
  `classification_queued_at`). Отчёт цикла содержит `queued`.
- `process_classification_queue` уважает `MAIL_CLASSIFY_DAILY_LIMIT`:
  компании с исчерпанным лимитом исключаются из выборки тика (их письма
  не блокируют другие компании), а письма, упёршиеся в лимит по ходу
  тика, остаются в очереди (`deferred`). Счётчик остатка —
  `classification_remaining(company_id)` по журналу LLMCallLog за сутки.
- Следствия проверены тестами:
  - `test_limit_defers_then_next_pass_classifies`: лимит 1 → из двух
    писем одно классифицировано, второе осталось в очереди без подсказки;
    после восстановления лимита (2) второе классифицируется на следующем
    проходе автоматически;
  - `test_poller_enqueues_without_llm` — LLM в цикле поллера не
    вызывается, письмо в очереди;
  - `test_queue_classifies_poller_email` — очередь даёт подсказку,
    журнал и снятие отметки;
  - `test_model_error_keeps_email_in_queue` — ошибка модели оставляет
    письмо в очереди (retry-семантика P-5), журнал LLMCallLog пишется;
  - `test_spam_hint_not_in_confirmation_queue` — до классификации письмо
    может быть в очереди подтверждения (пустая категория), после
    появления SPAM-подсказки убирается (фильтр по факту).
- `no_provider`/ошибка модели не снимают письмо с очереди; при ошибке
  расходуется суточный лимит (запись в журнал есть).

## 3. Ротация ключа (важно)

**Что сделано.** `manage.py reencrypt_mail_secrets` расширена на
`Mailbox` (счётчики по каждой модели). Добавлена переменная
`MAIL_SECRET_KEY_OLD` ([sod_core/settings.py](sod_core/settings.py)):
новый ключ — в `MAIL_SECRET_KEY`, старый — в `MAIL_SECRET_KEY_OLD`;
команда читает старым и пишет новым. Алгоритм двухфазный: сначала
проверяются все токены (нерасшифровываемый — `CommandError` с моделью,
pk и безопасной причиной, БЕЗ секрета, до записи), затем запись.
Legacy-открытые секреты дошифровываются текущим ключом. Счётчики и
формат вывода сохранены (`legacy-открытых`).

**Почему не аргумент командной строки:** ключ в argv виден в списке
процессов и истории; переменная окружения — штатный механизм P-2.

**Тест.** `test_rotation_reencrypts_mailbox_and_both_boxes_collect`:
два `Mailbox` с секретами под старым ключом (и `EmailAccount` фикстуры),
смена ключа + `MAIL_SECRET_KEY_OLD`, команда → оба секрета читаются новым
ключом, оба ящика собирают письма через реальный `MailboxImapAdapter`
(он расшифровывает секрет до IMAP-логина).

## 4. В11 в поллере (важно)

**Что сделано.** В `poll_mailbox` перед созданием каждого письма
проверяется `mail_daily_incoming_count(company)` против
`MAIL_DAILY_INCOMING_LIMIT`. При исчерпании:

- цикл останавливается, `limit_reached=True`;
- watermark (`last_seen_uid`/`uidvalidity`) и `last_fetch_at` НЕ
  двигаются (`advance_watermark=False`, `touch_fetch_at=False`) —
  письма будут получены следующим циклом;
- ящик остаётся `active`, `failure_count` не растёт, `last_error` не
  пишется; INFO в журнал;
- отчёт содержит `limit`/`accepted_today`.

**Тест.** `test_daily_incoming_limit_stops_without_watermark`: при лимите
1 и уже принятом письме цикл не создаёт писем, `last_seen_uid=0`,
`uidvalidity=''`, `last_fetch_at=None`, ящик активен; после поднятия
лимита оба письма собираются, watermark = 2.

## 5. Мелочи

- **№7 (неожиданные исключения).** `poll_mailbox` ловит любые
  `Exception` (кроме известных сетевых/ключевых): инкремент
  `failure_count`, отключение по порогу, в `last_error` — только класс
  («непредвиденный сбой: TypeError»), без текста исключения. В
  `poll_all_mailboxes` тот же путь для сбоев вне `poll_mailbox`.
  Тест `test_unexpected_exception_counts_failure`.
- **№8 (404).** `manageable_mailbox` на чужой id поднимает
  `LookupError`, вьюха отдаёт 404 — как для писем; тест обновлён на 404.
- **№10 (Fernet-эвристика).** `is_fernet_token` проверяет структуру:
  base64-urlsafe, версия `0x80`, минимальная длина 73 байта и
  выравнивание шифротекста по 16. Пароль, начинающийся с `gAAAAA`, но не
  являющийся токеном, шифруется; настоящие токены (в т.ч. P-2)
  распознаются. Легаси-данные P-2 безопасны: реальные токены проходят
  структурную проверку, а открытые legacy-секреты (не Fernet) по-прежнему
  читаются `decrypt_secret` до перешифрования и шифруются при сохранении.
  Тест `test_password_with_fernet_prefix_is_not_mistaken_for_token`.
- **№11 (доки/конфиг).** `MASTER_SPEC_3_0.md` — ссылка на актуальную
  ARCHITECTURE v1.19 (в задании ожидалась v1.18, но по п.8 версия
  поднята до 1.19); `.env.example` дополнен `MAIL_CLASSIFY_DAILY_LIMIT`,
  `MAIL_MAILBOX_FAILURE_THRESHOLD`, `MAIL_IMAP_TIMEOUT`,
  `MAIL_SECRET_KEY_OLD`.

## 6. Бэклог в документации (без кода)

В ARCHITECTURE §10.4 добавлена запись:

- письмо с ошибкой разбора `parse_eml` пропускается и автоматически не
  повторяется — остаётся в ящике до следующей смены UIDVALIDITY или
  ручного завоза;
- счётчик суточного лимита классификаций приблизительный (текущий
  `llm_run`; повторная классификация отвязывает прежний лог, retry-логи
  не связаны с письмом, параллельные тики могут кратковременно
  превысить лимит).

## 7. Миграции

Миграций нет: схема БД не менялась (изменения — логика, настройки,
команда, документы).

## 8. Тесты и прогоны

- `manage.py check` — 0 issues;
- `manage.py makemigrations --check --dry-run` — No changes;
- `manage.py test mail --parallel 4` — **344/344 OK**
  (`7` новых/переработанных тестов P-7б-fix).

Ключевые новые тесты: watermark-интеграция, отложенная классификация,
В11 без сдвига watermark, ротация Mailbox, 404 чужого ящика,
неожиданное исключение, структурная проверка Fernet.

## 9. Файлы и коммит

Изменено:

- `mail/adapters/imap_mailbox.py` — watermark `'0'`;
- `mail/domain/services.py` — отложенная очередь, В11, неожиданные
  исключения, `classification_remaining`, 404;
- `mail/domain/classify.py` — лимит в `process_classification_queue`,
  `deferred`, исключение компаний с исчерпанным лимитом;
- `mail/domain/crypto.py` — структурная проверка токена,
  `decrypt_secret_with_key`, `ensure_secret_key`;
- `mail/management/commands/reencrypt_mail_secrets.py` — Mailbox,
  двухфазная ротация, `MAIL_SECRET_KEY_OLD`;
- `mail/tasks.py`, `sod_core/settings.py`, `.env.example`;
- тесты `mail/tests/test_p7b_poller.py`, `test_p7b_adapter.py`,
  `test_p7b_secret.py`, `test_p7b_ui.py`;
- `docs/ARCHITECTURE.md` (1.19), `docs/PROGRESS.md`,
  `docs/MASTER_SPEC_3_0.md` (ссылка на v1.19).

Коммит: `88819e4` (ветка `p2`, один коммит).
Пуш: `origin/p2` обновлён `e93f3d9..88819e4` (05.12.2026).

## 10. Замечания

- Отложенная классификация означает задержку подсказки до ближайшего тика
  `classify_queued_emails` (раз в минуту) и, при исчерпанном суточном
  лимите, до следующих суток — это принятая плата за отсутствие
  длинных синхронных циклов; очередь подтверждения владельца при этом
  доступна сразу.
- TTL лока поллера остаётся `poll_interval × 2`: цикл поллера теперь
  короткий (без LLM), поэтому риск перекрытия, из-за которого была
  находка №3, снят; IMAP-часть ограничена 100 письмами и таймаутом
  `MAIL_IMAP_TIMEOUT`.
- Ротация требует дисциплины: `MAIL_SECRET_KEY_OLD` — только на время
  команды, затем удалить и перезапустить worker/beat (описано в
  ARCHITECTURE и `.env.example`).
