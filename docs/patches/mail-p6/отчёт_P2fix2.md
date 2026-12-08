# Отчёт P-2-fix-2 — закрытие замечаний аудита `dd92ffc`

**Этап:** P-2-fix-2 (F-1…F-8 аудита коммита `dd92ffc`).
**Ветка:** `p2` (основное дерево).
**База:** `dd92ffc`.
**Дата:** 05.12.2026.
**Статус:** реализовано; прогоны ниже; коммит/пуш — в конце отчёта.

Запреты соблюдены: промпты v1–v4, `fake_classify`, порог 0.6, В12,
дедуп, очередь P-5 и модели домена (`mail/domain/models.py`) не
менялись. Миграций нет.

## 1. F-4 — пред-проверка В11 не затирает состояние инцидента

`_register_poll_success` получил параметр `keep_state` (по аналогии с
`keep_error` P-2, `services.py` §620): при `keep_state=True` не
сбрасываются `failure_count` и `last_error`; `last_fetch_created`
обновляется, watermark/`last_fetch_at` по-прежнему не двигаются
(`advance_watermark=False`, `touch_fetch_at=False`). Пред-проверка В11
вызывает его с `keep_state=True`.

Тест `test_limit_precheck_preserves_incident_state`: `failure_count=2`,
`last_error='MailConnectionError: down'` → после пред-проверки оба
сохранены, `fetch_new` не вызван; после восстановления лимита сбор
создаёт письмо, успешный цикл сбрасывает инцидент.

## 2. F-3 — TTL лока: строгая оценка

`mailbox_lock_ttl = max(2×poll_interval, max(4×T, B + 2×T) + 600, 60)`,
где `T = MAIL_IMAP_TIMEOUT`, `B = MAILBOX_CYCLE_TIME_BUDGET`, 600 —
`MAILBOX_CYCLE_PROCESSING_MARGIN` (константа, не настройка). При
дефолтах (`B=240`, `T=60`) TTL = 960 с (было 900). Формулировка в
ARCHITECTURE/`.env.example` — «при штатных значениях выше worst-case»,
а не безусловное «перекрытие исключено».

Тесты: `test_ttl_covers_cycle_budget` (960), `test_ttl_uses_settings`
(780), `test_ttl_covers_large_imap_timeout` (`T=300` → 1800 ≥ 5×T).

## 3. F-8 — общие хелперы

Новый `mail/adapters/imap_limits.py`: `imap_timeout()`, `cycle_budget()`,
`cycle_timeout_bound()`, `mailbox_lock_ttl()` — одна реализация для
`imap_mailbox.py` и `mailbox_lock.py` (прежние копии `_imap_timeout`/
`_cycle_budget` удалены).

## 4. F-6 — тесты покрытия

1. `test_p2_adapter_uses_rfc822_and_marks_seen` — P-2-адаптер шлёт
   `(RFC822)` и ставит `\Seen`; осознанное различие с `BODY.PEEK[]`
   поллера зафиксировано.
2. `test_cycle_budget_service_persists_and_next_cycle_catches_up` —
   интеграция «бюджет остановил выборку → сервис сохранил watermark
   последнего выбранного → следующий цикл добрал остаток без потерь»
   (3 письма, первый цикл 1, второй 2).
3. `DailyClassificationCountTests.test_count_accepts_company_object_and_pk`
   — `mail_daily_classification_count(Company)` и `(pk)` (N5).
4. Инвариант «uidvalidity только вместе с watermark»:
   `test_uidvalidity_ignored_without_watermark` (P-2) и
   `test_uidvalidity_saved_only_with_watermark` (Mailbox).

## 5. F-7 — одна папка `folder_filters`

Legacy P-2 хранит один watermark `last_uid`/`uidvalidity` на ящик, а
UIDVALIDITY у IMAP — на папку: при двух папках пара не сходится и часть
писем не собирается. Добавлена валидация формы админки
(`EmailAccountAdminForm.clean_folder_filters`): не более одной папки,
понятное сообщение; пустой список = INBOX. Ограничение
задокументировано в ARCHITECTURE §10.4 и `docs/patches/P-2_стенд.md`.
Per-folder watermark не реализуется (решение этапа).

## 6. F-1/F-2/F-5 — документация

- `docs/ARCHITECTURE.md`: версия **1.20** (нумерация 1.21 откачена —
  записи 1.20 не существовало), запись истории объединяет P-2-fix и
  P-2-fix-2.
- `docs/MASTER_SPEC_3_0.md`: ссылка на ARCHITECTURE **v1.20**.
- `docs/PROGRESS.md`: у записи P-2-fix исправлено «1.21» → «1.20»,
  добавлена запись P-2-fix-2.
- `docs/patches/mail-p6/отчёт_P2fix.md`: «6/6» → «7/7», «ручка
  настройки» → «константа 600», версия 1.20.
- `.env.example`: формула TTL обновлена.

## 7. Файлы

Код: `mail/adapters/imap_limits.py` (новый), `mail/adapters/imap_mailbox.py`,
`mail/adapters/mailbox_lock.py`, `mail/domain/services.py`, `mail/admin.py`.
Тесты: `mail/tests/test_fetch_lock.py`, `test_imap_smtp.py`,
`test_p7b_adapter.py`, `test_p7b_poller.py`, `test_fetch_orchestration.py`,
`test_classification.py`.
Доки: `.env.example`, `docs/ARCHITECTURE.md`, `docs/MASTER_SPEC_3_0.md`,
`docs/PROGRESS.md`, `docs/patches/P-2_стенд.md`,
`docs/patches/mail-p6/отчёт_P2fix.md` (исторический, untracked).

## 8. Прогоны

- `manage.py check` — **0 issues**.
- `manage.py makemigrations --check --dry-run` — **No changes detected**.
- `manage.py test mail --parallel 4 --verbosity=1` — **Found 358,
  Ran 358, OK** (761.9 с).
- Точечно новые/изменённые тесты (9) — **OK**.

## 9. Коммит и пуш

Коммит: `3903011` (ветка `p2`).
Пуш: `origin/p2` обновлён `dd92ffc..3903011` (05.12.2026).

## 10. Замечания / бэклог

- Per-folder watermark для legacy P-2 не реализуется (одна папка —
  валидация админки); при необходимости — отдельная задача.
- Человеческие формулировки ответа сервера при проверке подключения
  («AUTHENTICATIONFAILED» → «Неверный логин или пароль», таймаут →
  «Сервер недоступен») — отдельный пункт бэклога М-4-UI, в P-2-fix-2
  не делались.
