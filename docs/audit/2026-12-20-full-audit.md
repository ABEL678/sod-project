# Полный аудит origin/main `4a7cc9b` — 2026-12-20

**Аудитор:** внешний аудитор (chat.z.ai). **Формат:** сводный патч
`sod-audit-2026-12-20.patch` (`git apply` на `origin/main` `4a7cc9b`),
закрывающий 1 BLOCKER + 5 MAJOR. MINOR/INFO — в бэклог, в патч не входят
(решение владельца). Патч включает запись 1.89 в `ARCHITECTURE.md`.

## Метод

Ручной разбор критичных поверхностей (settings/env/секреты, доступ и права,
API-шлюз, загрузка/выдача файлов, публичные ссылки, почтовый контур,
ИИ-контур, контур циклов, вьюхи ядра) + grep-патрули по классовым находкам
(csrf_exempt, raw SQL, mark_safe/|safe, verify_ssl=False, pk без int-гарда,
N+1 в реестрах). Проверено: `manage.py check` — 0 issues;
`makemigrations --check --dry-run` — No changes detected; smoke-тесты
исправлений (медиа-маршрут, обрезка заголовков «отравленного» письма,
сигнатуры dod-сервисов, ограничения DoDTemplate). Тесты на БД — прогон
владельцем в CI (PostgreSQL в среде аудита недоступен).

## BLOCKER

### B-1. Все файлы хранилища доступны анониму по /media/

`sod_core/urls.py` подключал `static(settings.MEDIA_URL, …)` —
`django.views.static.serve` **без аутентификации** (хелпер добавляет
маршрут независимо от DEBUG). При nginx, который проксирует `/media/`
на Django (единственный вариант, при котором работают картинки UI —
`X-Accel-Redirect` в коде не используется, а `deploy/nginx.conf` с
`location /media/ internal` ломал логотип/маркапы), любой аноним
скачивал версии документов, маркапы замечаний, скриншоты обратной связи,
вложения заданий, **подлинники РВИ**, вложения и оригиналы писем К10 по
предсказуемому пути: `upload_to` содержит только дату и имя исходного
файла (`documents/%Y/%m/<имя>`).

**Фикс (в патче):** новый `sod_core/media_serve.py` — `protected_media`
(login + GET): префикс хранилища → модель → та же проверка прав, что у
HTML-страниц и download-вьюх. `documents/` → `check_read_permission`
документа; `issues/crops/` → то же; `feedback/screenshots/` → автор или
админ компании; `design_tasks/attachments/` → участник проекта;
`change_permission_originals/` → Руководитель/админ организации, ГИП
проекта; `mail/raw/`, `mail/attachments/` → `visible_emails` (правила
P-6a/P-7а); `company_logos/` → аутентифицированный. Неизвестный префикс
и запись без объекта — 404 (fail-closed, несуществующее неотличимо от
«нет доступа»). Пути с `..`/null-байтом отсекаются. `sod_core/urls.py` —
маршрут заменён; `deploy/nginx.conf` — `/media/` проксируется на Django.

## MAJOR

### M-1. DoDTemplate — один на весь SaaS (кросс-тенантная запись)

`DoDTemplate` не имел компании: `get_active_template()` фильтровал только
`is_active=True`, страница шаблонов отдавала все записи
(`get_object_or_404(DoDTemplate, pk=pk)` без скоупа). ГИП/админ компании A
правил и включал чек-лист гейта комплектов компании B; мог сломать сборку
комплектов всем (`require_active_template` → «Активный шаблон не задан»).

**Фикс (в патче):** миграция `waves.0013` — `DoDTemplate.company`
(NULL — системный: сид 0003 остаётся системным резервом), прежний
глобальный уникальный индекс заменён на `uniq_active_dod_template_company`
(один активный на компанию) + `uniq_active_dod_template_global`.
Сервисы `waves/domain/dod.py`: `get_active_template(company)` — свой
активный, иначе системный (без компании — только системный);
`create_dod_template` — компания профиля (superuser без компании —
системный); `_ensure_template_editable` — свой шаблон правит его
компания, системный — только superuser; `list_dod_templates(company)` —
свой + системные. Вьюхи шаблонов — `_load_template` (чужое → 404);
админка — company readonly; `create_increment`/`add_item`/`remove_item`
передают компанию проекта. §3.2 `ARCHITECTURE.md` обновлён. Тесты
обновлены + новый класс `DoDTemplateCompanyScopeTests` (6 тестов).

### M-2. sync_issues — частичная запись при отказе

`storage/domain/services/api_gateway.py::sync_issues` писал элементы
пакета по одному без транзакции: `ValidationError`/`PermissionDenied` в
середине пакета оставляли уже записанные замечания, клиент получал
400/403 без признака частичного применения — принцип «ноль записи на
отказ» остальных маршрутов спайна (`apply_backlog`, `apply_assignment`,
`apply_release_stage`) здесь нарушался. Повтор клиента по fallback
«document+description» частично спасал, но с `external_id` состояния
расходились.

**Фикс (в патче):** тело цикла — в `transaction.atomic()`: отказ по
любому элементу откатывает пакет целиком. Per-element отказы канала
(запрещённое закрытие/переоткрытие) — «пропустить и продолжить», записи
не создают.

### M-3. Открытый редирект в почте (next)

`mail/adapters/views.py::MailTaskReplyActionView` в ветке ошибки
возвращал raw `next` из POST: `redirect(fallback)` пропускает абсолютные
URL — `next=https://evil.com` уводил пользователя на внешний домен.
Кроме того `_safe_next` пропускала `/\evil.com` (браузеры нормализуют
обратный слэш в protocol-relative URL).

**Фикс (в патче):** ответ через `_safe_next`, проверка — штатный
`url_has_allowed_host_and_scheme` (текущий хост, схема запроса).

### M-4. «Отравленное письмо» останавливало ящик навсегда

`mail/adapters/imap_smtp.py::_parse_message`: заголовки не обрезались до
лимитов моделей (Message-ID > 255, тема > 500, имя вложения > 500 →
`DataError`), декодировалась любая заявленная кодировка
(`LookupError: unknown encoding`), `int(token)` в разборе SEARCH ронял
цикл (`ValueError`). Исключение вылетало из `fetch_new` не как
`MailConnectionError`, счётчик останова не рос, **алерт не уходил**,
watermark замирал — на каждом тике выбиралось то же письмо, сбор ящика
останавливался навсегда без диагностики (пойманы только
`MailSecretKeyError`/`MailConnectionError` в `fetch_mail_account`).

**Фикс (в патче):** пределы заголовков — max_length моделей; фолбэк
utf-8/replace для неизвестной кодировки (как `mail.domain.eml`); None
payload; мусорный UID-токен пропускается; в
`fetch_new_emails` запись каждого письма — в try/except с WARNING (без
тела письма — UID и ящик) и счётчиком `parse_errors` в отчёте цикла:
одно письмо пропускается, остальные сохраняются, watermark двигается.

### M-5. Горячий путь реестра замечаний материализовал queryset

`issues/views.py` (`issue_delete_crop`, `add_comment`):
`issue.document not in get_accessible_documents(request.user)` выгружало
**весь** список доступных документов компании в память на каждый запрос
(при «нет доступа» — всегда целиком). Путь горячий: комментарий
добавляется с карточки замечания.

**Фикс (в патче):** `get_accessible_documents(user).filter(pk=…).exists()`
в обоих местах (правила те же, SQL — EXISTS).

## Бэклог (MINOR/INFO, в патч не входят)

- **ai_checks:** 500 при сломанной конфигурации ИИ компании на
  `/report/generate/` (`AIProviderConfigError` не ловится; ловить как
  `rag_search`); 500 при мусоре в `rag_query_ids`; reportlab `Paragraph`
  без `_esc()` в `gip_report_pdf` (замечание с `<` ломает выгрузку PDF);
  500 при недоступном брокере Celery (`.delay`); INFO: санитизация
  ошибок в `LLMCallLog.error_message`/`index_error`, явный
  `follow_redirects=False` в GigaChat/Cloud.ru-клиентах, троттлинг
  платных LLM-вызовов, потокобезопасность ctypes-буфера `pdfium_tools`.
- **mail:** гонка Beat/Celery — двойная классификация письма (атомарный
  claim по `classification_queued_at`); гонка `ensure_mailbox`
  (`get_or_create` + проверка владельца); ручной сбор — суперюзер без
  профиля собирает ящики всех компаний (`company is None` →
  `PermissionDenied`) и синхронный HTTP-цикл без бюджета; обрезка
  Message-ID до дедупа — коллизия 255+ символов молча теряет письмо
  (дайджест или отказ); `_validate_addresses` — отклонять `\r\n<>` и
  непечатные; INFO: дедлайн для legacy-открытых секретов
  (`decrypt_secret`).
- **waves:** гонка `assign_section_leader` (IntegrityError → 500) и
  активации шаблона (обе строки активны → 500) — `select_for_update` по
  образцу `mark_ready`; переходы статуса цикла не перепроверяются под
  блокировкой; `Increment.external_id` редактируем в админке (ломает
  неизменяемость §1.2 — readonly + страж в `save()`); `record_id` из
  POST без int-гарда → 500; N+1 в журнале возврата замечаний (батч);
  `cycle_speed` считается дважды на вкладке «Циклы»; 403-vs-404 на
  карточке цикла (утечка существования pk); INFO: протоколы Ф0.3 без
  UI/API — К5 пуст на данных (staged rollout, задокументировано).
- **external_api/спайн:** гонка дублей `Issue.external_id` (get_or_create
  или частичный unique с денормализацией project_id); `last_used_at` —
  UPDATE на каждый запрос (гвард через кэш); `UserRateThrottle` делит
  лимит между всеми токенами одного создателя (ключ по `request.auth`);
  оракул занятости `Project.code` между компаниями (перебор шифров);
  неоднозначный `document_code` в `sync_issues` (`.first()` без порядка
  при дубли в разных разделах); `issue_text` без max_length;
  `HasScope` default-allow (сделать default-deny); оракул 404/403 в
  `views_tokens`.
- **ядро:** pk из POST/GET без int-гарда → 500 (documents.py:431,
  projects_admin.py:137/254/411, documents_detail.py:498/579,
  issues/views.py:115/143, dashboard.py:79/404); `IssueBlockingUpdateView`
  без проверки чтения документа; N+1 `allowed_issue_statuses` в карточке
  документа (кэш на запрос); поиск без пагинации (`navigation.py:205`);
  реестр РВИ без пагинации; дубль класса
  `DocumentCopyIssueCreateView` (documents_detail.py:474/549); миграция
  0032 label-only drift (`makemigrations --check`); throttle для
  `search_documents`.
- **инфра:** `AI_GIGACHAT_VERIFY_SSL=false` распространяется и на ключи
  компаний (fail-fast в проде); троттлинг ключуется по пользователю, а
  не по токену.

## Что должен сделать владелец

1. Применить патч: `git apply sod-audit-2026-12-20.patch` на `origin/main`
   `4a7cc9b` (проверено `git apply --check` на чистом клоне).
2. `manage.py migrate` (новая миграция `waves.0013`) → рестарт.
3. Прогнать в CI: `waves.tests.test_dod_template_services`
   (+`DoDTemplateCompanyScopeTests`), `test_dod_template_views`,
   `test_increment_services`, `external_api.tests.test_4c`,
   `test_issue_sync_closure_block`, `mail.tests.test_imap_smtp`,
   `test_fetch_orchestration`, `issues.tests` — и полный suite.
4. Обновить nginx-конфиг на сервере из `deploy/nginx.conf` (`/media/` —
   proxy на Django, не `internal`) при следующем релизе — иначе картинки
   UI (логотип, маркапы) отдаёт nginx 404, а `/media/` остаётся анонимным.
5. Решить по бэклогу MINOR/INFO (выше) — что принимать в следующую волну.

## Примечание по миграции

`waves.0013` данные не переносит: существующие шаблоны остаются
системными (`company IS NULL`) и продолжают работать как резервный
активный для всех компаний; каждая компания заводит свой шаблон на
странице «Шаблоны контроля готовности», когда ей нужна собственная
настройка гейта. Обратный ход миграции возвращает прежний глобальный
индекс — выполнять до того, как компании завели свои активные шаблоны.

## Верификация и дополнение (ветка `fix/audit-2026-12-20`, 20.12.2026)

Патч применён на ветке `fix/audit-2026-12-20` от локального `main`
`4a7cc9b` командой `git apply` (19 файлов). Ниже — фактическая проверка
после применения и правка R-1; пуш не выполнялся, `main` не менялся.

### R-1 — вложения заданий: граница компании

Найдено при ревью патча: `sod_core/media_serve.py::_task_attachment`
проверял роль (`manager`/`gip`/`admin`) без компании проекта, поэтому
staff компании A мог скачать вложение задания проекта компании B по
прямому `/media/...`, хотя HTML-карточка (`_get_task`) ограничивает
проект через `get_accessible_projects(user)`.

**Исправление:** после ветки superuser добавлена проверка
`get_accessible_projects(user).filter(pk=project.pk).exists()`, иначе
`Http404`; member/gip/staff-логика и остальные префиксы не менялись.
Регрессия — `sod_core/tests/test_media_serve_task_attachment.py`
(4 теста): manager/gip/admin чужой компании → 404; участник, ГИП
проекта и админ своей компании → 200 с точным содержимым файла;
разработчик своей компании вне проекта → 404; аноним → 302 на вход.

**Тесты, приведённые к семантике M-1 (код не менялся):** первый прогон
волновых модулей дал 3 FAIL + 1 ERROR. В
`test_dod_template_services.py` тест системного шаблона создавал его от
superuser, привязанного сигналом к компании (исправлено: профиль
освобождён от компании, superuser перечитан), а тест выключения своего
шаблона теперь проверяет системный резерв и гасит его superuser'ом. В
`test_increment_services.py` системный активный шаблон гасится
superuser'ом (`self.admin`), а не ГИПом. В `test_dod_template_views.py`
после выключения своего шаблона проверяется системный fallback.

### Команды и результаты

| Команда | Результат |
|---|---|
| `.venv\Scripts\python.exe manage.py check` | `System check identified no issues (0 silenced)`, exit 0 |
| `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | `No changes detected`, exit 0; миграция `waves.0013` применяется на тестовой БД |
| `manage.py test sod_core.tests.test_media_serve_task_attachment --verbosity=2` | `Ran 4 tests`, `OK`, exit 0 |
| `manage.py test sod_core.tests.test_media_serve_task_attachment waves.tests.test_dod_template_services waves.tests.test_dod_template_views waves.tests.test_increment_services external_api.tests.test_4c external_api.tests.test_issue_sync_closure_block --parallel 4 --verbosity=1` | `Ran 100 tests`, `OK`, exit 0 (первый прогон до правки тестов: `FAILED (failures=3, errors=1)`) |
| `manage.py test mail.tests.test_imap_smtp mail.tests.test_fetch_orchestration mail.tests.test_views_registry mail.tests.test_views_fetch issues.tests.test_issues issues.tests.test_security issues.tests.test_issue_lifecycle --parallel 4 --verbosity=1` | `Ran 121 tests`, `OK`, exit 0 |

Итого затронутые модули: **221 тест, OK** (100 + 121). PostgreSQL —
локальный контейнер `sod-db-dev`, раннер создал и удалил тестовую БД
`test_sod`; dev-база `sod` не затрагивалась. Внешняя сеть тестам не
требовалась (IMAP/SMTP и медиа изолированы/замоканы).

**Не запускалось и почему:** полный suite и приложения вне затронутых
модулей — запрет полных/серийных прогонов (AGENTS.md); реальный обмен
IMAP/SMTP и поведение nginx в рантайме — вне unit-тестов и стенда;
применение `waves.0013` к dev-базе `sod` и деплой не выполнялись
(прерогатива владельца).

### Фактический diffstat `main...fix/audit-2026-12-20`

```text
 deploy/nginx.conf                                  |  14 +-
 docs/ARCHITECTURE.md                               |  21 +-
 docs/MASTER_SPEC_4.0.md                            |   1 +
 docs/PROGRESS.md                                   |  11 +
 docs/audit/2026-12-20-full-audit.md                | 281 +++++++++++++++++++++
 issues/views.py                                    |  13 +-
 mail/adapters/imap_smtp.py                         |  53 +++-
 mail/adapters/views.py                             |  21 +-
 mail/domain/services.py                            |  30 ++-
 sod_core/media_serve.py                            | 248 ++++++++++++++++++++
 sod_core/tests/test_media_serve_task_attachment.py | 126 ++++++++++
 sod_core/urls.py                                   |  14 +-
 storage/domain/services/api_gateway.py             | 218 ++++++++---------
 waves/adapters/dod_views.py                        |  38 ++-
 waves/admin.py                                     |  10 +-
 waves/domain/dod.py                                | 118 +++++++--
 waves/domain/increments.py                         |  20 +-
 waves/domain/models.py                             |  44 +++-
 waves/migrations/0013_dodtemplate_company.py       |  53 +++++
 waves/tests/test_dod_template_services.py          | 103 +++++++-
 waves/tests/test_dod_template_views.py             |   5 +-
 waves/tests/test_increment_services.py             |   7 +-
 22 files changed, 1255 insertions(+), 194 deletions(-)
```
