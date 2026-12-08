# P-7а-fix — отчёт по устранению находок аудита P-7а

**Дата:** 05.12.2026
**Ветка:** `p2`, основное дерево
**База:** `290c9ca`
**Коммит:** `0ec6fa2` — `mail: P-7а-fix — закрыт IDOR неподтверждённых писем, семантика писем без ящика, уникальный индекс дедупа, фильтр вложений, парсер срока; тесты 309/309`
**Пуш:** `290c9ca..0ec6fa2  p2 -> p2`
**Миграция:** `mail/0008_incomingemail_mail_incoming_uniq_company_manual_mid.py`

Исправлены все пункты аудита: К-1 (критично), В-1, В-2 (важно), М-1…М-4 (мелочь). Запреты P-7а соблюдены: IMAP/SMTP не реализовывались, промпты v1–v4, `fake_classify`, порог 0.6 и правило В12 не изменялись.

---

## 1. К-1 — IDOR в `_get_visible_email()` (критично)

**Что было:** для пользователя с правом «спам» (`pdo/gip/manager/admin`) fallback возвращал любое письмо компании по `pk`, минуя `visible_emails`. Через это читались и менялись чужие неподтверждённые письма; карточка и все POST-действия использовали этот helper.

**Что сделано:**
- `_get_visible_email()` больше не имеет fallback «по компании»; письмо возвращается только если оно есть в `visible_emails(user)`, иначе 404 — [mail/adapters/views.py:105](mail/adapters/views.py#L105).
- Проверены все точки использования: карточка письма, `MailEmailActionMixin` (`category/spam/classify/assign`), `_MailConversionContextMixin` (`create-task/register-document/forward`), `MailConfirmBindingView`. Все они идут через `_get_visible_email`, поэтому правило единое.
- В `visible_emails()` для `pdo/gip/manager/admin` сохранены только разрешённые письма: свои, legacy P-2, подтверждённые (и осиротевшие — только админ, см. п. 2).

**Проверка:** новые тесты `ForeignUnconfirmedAccessTests` — PDO/GIP/manager получают 404 на чужое неподтверждённое письмо, PDO не меняет категорию (остаётся `None`, статус `new`), кросс-компанийный пользователь получает 404.

---

## 2. В-1 — семантика писем без ящика (важно)

**Принятое решение (без новой модели/флага):** различать два вида по существующим полям:

- **legacy-письма сборщика P-2:** `mailbox IS NULL AND email_account IS NOT NULL` — видимы по прежним правилам P-1/P-2 (поведение не менялось);
- **осиротевший ручной завоз:** `mailbox IS NULL AND email_account IS NULL` (ящик удалён после ручного завоза) — не виден никому, кроме администратора (роль `admin`) и суперюзера.

**Почему так:** `email_account` уже является точным признаком: P-2 всегда проставляет серверный аккаунт, ручной завоз P-7а всегда создаёт письмо с `email_account = NULL`. Это не требует новой колонки/миграции данных и не трогает историю P-1/P-2. `SET_NULL` у `IncomingEmail.mailbox` оставлен для сохранения реестра.

**Где:**
- `visible_emails()` — разделение `legacy`/`orphan`, исключение осиротевших для всех, кроме `admin`/суперюзера, — [mail/domain/services.py:288](mail/domain/services.py#L288).
- `can_confirm_binding()` уже не пускает владельца удалённого ящика (`mailbox_id` пуст) — без изменений.
- `object_dossier_emails()` / `object_dossier_tasks()` — осиротевшие письма и задания от них не показываются обычным ролям в досье; админу/суперюзеру показываются (`include_orphaned`) — [mail/domain/services.py:2398](mail/domain/services.py#L2398), [mail/domain/services.py:2424](mail/domain/services.py#L2424).
- `my_mail_tasks()` / `set_mail_task_status()` — задания от осиротевших писем скрыты/недоступны обычным ролям, иначе через `title/description` утекало бы содержимое письма — [mail/domain/services.py:2308](mail/domain/services.py#L2308), [mail/domain/services.py:2333](mail/domain/services.py#L2333).

**Проверка:** тест `OrphanedMailboxTests` — после `mailbox.delete()` письмо не видно владельцу и `developer`, видно `admin_user` (и карточка 200 у админа).

---

## 3. В-2 — частичный уникальный индекс дедупа (важно)

**Что сделано:**
- В `IncomingEmail.Meta.constraints` добавлен частичный уникальный индекс `(company, message_id) WHERE mailbox IS NOT NULL` — [mail/domain/models.py:546](mail/domain/models.py#L546).
- Существующее ограничение `(email_account, message_id)` сборщика сохранено.
- Миграция: `mail/0008_incomingemail_mail_incoming_uniq_company_manual_mid.py`.
- В `import_eml()` добавлен `except IntegrityError`: при гонке ищется существующее письмо и возвращается как дубль (`created=False, duplicate=True`); если запись не найдена — `ValueError` с понятным текстом «Письмо с таким Message-ID уже зарегистрировано — повторный завоз невозможен» — [mail/domain/services.py:2054](mail/domain/services.py#L2054).

**Проверка:** тест `ImportRaceTests` имитирует промах предпроверки (патч `select_related`), запись ловится частичным индексом, `import_eml` возвращает дубль, в БД одно письмо. Плюс прежний последовательный тест дедупа остаётся зелёным.

---

## 4. М-1 — фильтр вложений

`MailAttachmentDownloadView` теперь отдаёт вложение только если его письмо входит в `visible_emails(user)`; суперюзер сохранён — [mail/adapters/views.py:769](mail/adapters/views.py#L769). Тест: вложение чужого неподтверждённого письма → 404.

---

## 5. М-2 — парсер срока

Убран fallback «первая любая дата». `parse_due_date()` возвращает дату только при ключевом слове контекста: «срок», «до», «к», «не позднее», «не позже»; текстовая форма «20 декабря 2026» также требует ключевого слова — [mail/domain/services.py:1938](mail/domain/services.py#L1938).

**Проверка:** `parse_due_date('Прошу рассмотреть вопрос.')` → `None`; `parse_due_date('Письмо от 05.12.2026.')` → `None`; `parse_due_date('Срок до 15.01.2027.')` → `2027-01-15`. Прежние формы («срок до 20.12.2026», «к 05.01.2027», «не позднее», «20 декабря 2026», `DD.MM.YY`) остаются зелёными.

---

## 6. М-3 — нейтральное сообщение при чужом дубле

В `EmlImportResult` добавлен `duplicate_foreign`; `_duplicate_import_result()` определяет, принадлежит ли существующее письмо ящику пользователя — [mail/domain/services.py:1756](mail/domain/services.py#L1756).

- Веб-форма: для чужого дубля — «Письмо с таким Message-ID уже зарегистрировано.» без `registered_no`, редирект на `/mail/import/`; для своего — прежнее сообщение с рег. № и переходом в карточку — [mail/adapters/views.py:886](mail/adapters/views.py#L886).
- Команда `import_eml` — аналогично, без рег. № для чужого дубля — [mail/management/commands/import_eml.py:123](mail/management/commands/import_eml.py#L123).

---

## 7. М-4 — тесты (+10)

Новый файл `mail/tests/test_p7a_fix.py` (10 тестов):

- `ForeignUnconfirmedAccessTests`: GET чужого неподтверждённого письма для PDO, GIP, manager — 404; POST category для PDO — 404 и категория не меняется; кросс-компанийный IDOR — 404; вложение чужого письма — 404.
- `OrphanedMailboxTests`: после удаления ящика письмо не видно владельцу/developer, видно админу; карточка у админа — 200.
- `ImportRaceTests`: промах предпроверки → `IntegrityError` → дубль, в БД один объект.
- `Rfc2047AndDueDateTests`: RFC 2047-тема декодируется, повторный импорт того же файла дедупится; `parse_due_date` без ключевого слова → `None`, «срок до 15.01.2027» → дата.

Целевой объём задания 8–12 — выполнено 10.

---

## Миграции

- `mail/0008_incomingemail_mail_incoming_uniq_company_manual_mid.py` — `AddConstraint` частичного уникального индекса `(company, message_id) WHERE mailbox IS NOT NULL`.

Других миграций нет; `makemigrations --check --dry-run` — «No changes detected».

---

## Прогоны

| Проверка | Результат |
|---|---|
| `manage.py check` | 0 issues |
| `manage.py makemigrations --check --dry-run` | No changes detected |
| `manage.py test mail --parallel 4` | **309/309 OK** (519,6 с) |
| `manage.py test mail.tests.test_p7a_fix --parallel 1` | **10/10 OK** |
| `manage.py test mail.tests.test_p6a mail.tests.test_services_incoming mail.tests.test_pdo_role --parallel 4` | **55/55 OK** |

---

## Документация

- `docs/ARCHITECTURE.md` — версия **1.17** (дата 05.12.2026), запись 1.17: закрытие IDOR fallback, семантика писем без ящика, частичный уникальный индекс, фильтр вложений, срок только при ключевом слове; обновлена строка `IncomingEmail` и §10.9 «Модель доступа».
- `docs/PROGRESS.md` — новая запись P-7а-fix; старая запись P-7а не переписывалась (ретроспектива сохранена), уточнение семантики дано в новой записи.

---

## Границы

- IMAP-поллер и SMTP-отправка не реализовывались; промпты v1–v4, `fake_classify`, порог 0.6 и В12 не менялись.
- Креденшелов в `Mailbox` нет.
- Отчёт не включён в коммит (неотслеживаемый файл).
