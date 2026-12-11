# PROGRESS.md — Статус проекта

**Дата обновления:** 10.12.2026

> **История аудита (26.11.2026):** каталог `docs/audit/` удалён из репозитория; его содержимое
> вынесено в `audit-history-2026-11.zip` (хранится вне репо). Будущие аудиты складываются
> в `docs/audit/` заново.

## Текущий этап
**Волны 4–6 закрыты по коду; подготовка к аудиту волн 5+6.** Волна 4 (РВИ: модель, точки срабатывания, печатная форма 9/9а, аннулирование, подлинники) влита в main. Волна 5 (W5-1 подлинники РВИ — архив организации; W5-2 выдача электронных копий архивного документа по РВИ, печатный слой 9/9а по ГОСТ, регресс W5-2-b закрыт патчем 0001) влита в main, CI зелёный. Волна 6 (W6-1 топбар мобильный — merge b784973; W6-3 портретная форма 9 по прил. К — 34eb2ba + патчи 0001–0003, CI #35 → #36) влита в main. Этап 7 модуля «Задания» — **частично**: копирование чек-листа и выборка шаблона в форме работают, CRUD-маршруты не сделаны.
Подготовка к бете: Шаги 1–2 закрыты (404/500 + демо-данные, кнопка «Сообщить об ошибке»).
Система развернута в production: **https://stream-cad.ru/**

**Корректировка плана RAG + LLM (06.11.2026):** решение владельца продукта — RAG по нормам для SaaS отложен (это не тупик, а смена фокуса): легального API с актуальными ГОСТ/СП нет (ЦБС — платно и без публичной документации; Техэксперт — юридический риск; данные Минстроя — реестр требований; Цифровой Стандарт — платно). RAG по нормам — on-premise опция (ручная загрузка 5–10 ГОСТ/СП), не SaaS. В MVP RAG работает по внутренним документам (требования заказчика, прошлые замечания, внутренние стандарты) с мультитенантностью tenant_scope = global | company | project. Docker в локальной среде подтвержден → отказ от стабов NullVectorBackend и sqlite-vec; dev = prod через docker-compose.dev.yml (pgvector/pgvector:pg16 + redis:7-alpine). Ф3 (VLM-проверка) — в бэклоге до накопления эталона 30–50 размеченных листов. Документация синхронизирована: ARCHITECTURE.md 1.5 → 1.6 (раздел 8 «ИИ-контур (ai_checks)»), MASTER_SPEC.md 1.5 → 1.6 (Этап 19, фазы Ф0–Ф4 + пост-MVP).

**Следующий шаг по ИИ-контуру: Ф0.1** — инфраструктура и абстракции: docker-compose.dev.yml, приложение ai_checks, порты LLMProvider / EmbeddingService / VectorBackend (PgVectorBackend — единственная реализация), фича-флаг AI_CHECKS_ENABLED, модель LLMCallLog. Зависимости в requirements.txt и детальное ТЗ Кодеру — отдельным документом на Ф0.1. Параллельная задача владельца — замер на PostgreSQL и деплой (P0 Аудита 5.0 #2).

**Волна P (Спека 3.0) начата:** этап P-1 «Модели данных и реестр писем» (контур К10 «Внешняя почта») принят Координатором и влит в main (`bd0960d`, доработка P-1.1 — фильтр `assigned_to`); CI по тестам зелёный (1336), дизайн-токены перегенерированы (`d904ab8`). Следующий этап — P-2 (ImapSmtpAdapter, Celery/Beat, шифрование секрета). Боевые почтовые ящики в P-1 не подключались.

## Аудит 4.0 (Спринты 5–6 и Бэклог)

### Спринт 5 — Безопасность и логика
- Fail-closed настройки: отсутствие обязательных env-переменных останавливает приложение, а не открывает доступ.
- Валидация загружаемых файлов (тип, размер, содержимое) до создания версии.
- Матрица прав на ответ замечания: отвечать может только пользователь с соответствующими правами.
- Share-токены: публичная ссылка не отдаёт замечания и не раскрывает внутренние данные.
- `transaction.on_commit` при очистке корзины — побочные эффекты только после успешного коммита.
- Синхронизация триплета копии (документ → папка → раздел/проект) при копировании.
- Устранён N+1 при подсчёте документов: аннотация `Count` вместо запросов в цикле.

### Спринт 6 — UX
- Токены: кислотный синий заменён на утверждённый акцент палитры.
- Контраст: приглушённые (`muted`) тексты и рамки приведены к читаемым значениям.
- Кнопка «Загрузить» получила `aria-live` для озвучивания состояния загрузки.
- Кебаб-меню папок вместо перегруженного набора действий.
- Единые шрифты и исправленная вёрстка модалки перемещения.

### Первый эшелон бэклога
- N+1 в списках документов устранён.
- Share-токены: срок действия 1 год, отзыв ссылки, создание через POST.
- FSM для документов: переходы статусов контролируются явной машиной состояний.
- Идентификация системных папок этапов жизненного цикла по полю `Folder.is_system_zone`, а не по имени папки.
- Модельный guard в `Document.save()`, запрещающий недопустимые изменения статуса в обход сервисов.

### Второй и третий эшелон
- `restore_project` с отдельным флагом `deleted_with_project` для корректного восстановления.
- Мобильная раскладка (<820px): offcanvas-сайдбар и адаптивная таблица.
- Миграция CSS на дизайн-токены: 178 замен, линтер `check_raw_hex.py` против сырых hex-значений.

## Что сделано
- [x] **Развертывание:** Django-проект, настройки, локальный Bootstrap.
- [x] **Продакшн:** Система развернута на сервере, доступна по адресу https://stream-cad.ru/ (Nginx, Gunicorn, HTTPS).
- [x] **Модели ядра:** Company, Project, Section, Document, DocumentVersion, UserProfile, ProjectMembership, DocumentView.
- [x] **Мультитенантность:** Project.company и UserProfile.company, фильтрация проектов/документов по компании.
- [x] **Production-настройки:** SECRET_KEY/DEBUG/ALLOWED_HOSTS/CSRF_TRUSTED_ORIGINS из окружения.
- [x] **Сервисы (Бизнес-логика):** upload_document, create_project, check_write_permission, generate_vedomost, save_document_view.
- [x] **Интерфейс (UI):** Explorer с деревом разделов, Drag-and-Drop, таблица документов, вкладка «Участники».
- [x] **История версий:** Страница документа со списком версий.
- [x] **Поиск по ревизиям:** Поиск по шифру/названию/комментарию, фильтры, быстрый переход к версии.
- [x] **Экспорт в Excel:** Генерация .xlsx с гиперссылками на текущие версии.
- [x] **Замечания (Issues):** Создание замечаний, смена статуса.
- [x] **Почта (Симуляция):** Модель MailRule, импорт из почты.
- [x] **Аутентификация:** Вход/выход.
- [x] **GUI (Этап 7):** Сохраняемые виды таблицы (DocumentView), счётчики документов, вкладка «Участники».
- [x] **GUI (T7-ui-final):** Внедрён django-scotty (таблицы, фильтры, пагинация, экспорт). Кастомный шаблон documents_table.html. Новый топбар с компанией.
- [x] **Документация:** ARCHITECTURE.md, MASTER_SPEC.md, CONTEXT.md, PROGRESS.md обновлены.

## Журнал (Changelog)

### 11.12.2026 — Пакет Ф0.2, первая половина: модели, сервисы и тесты комплекта (R2, R3, R8-1, R22-2)

**Ветка `f02-cycle-readiness` (от `main` = `880dff9`), ветка не менялась. Коммит — владелец; `git add/commit/push/checkout` не выполнялись.** Модели `Document` и `Issue` не тронуты, спека `docs/MASTER_SPEC_4.0.md` (формулировки §2.2) не правилась — обновлён только статус пакета. Миграции только новые; `makemigrations --check --dry-run` — «No changes detected»; `manage.py check` — 0 issues.

1. **Модели** (`waves/domain/models.py`): `Increment` (статусы draft/ready/presented/accepted/accepted_with_remarks/rejected, номер = max+1, `UniqueConstraint(project, number)`, запрет прямой смены статуса через `save(allow_status_change=False)`), `IncrementItem` (ссылка на `DocumentVersion`, PROTECT; `UniqueConstraint(increment, document_version)`), `IncrementStatusLog`, `DoDTemplate` + `DoDTemplateItem` (kind: normocontrol/internal_check/completeness/gip_sign/xml_check/section_readiness/custom; активный шаблон один — частичный уникальный индекс `uniq_active_dod_template`), `DoDItem` (снимок гейта: label/kind/section/order/is_required/is_done/done_by/done_at/comment; `UniqueConstraint(increment, order, label)`). Поле `presentation_record` из §2.2 **не заведено**: модель `PresentationRecord` появляется пакетом Ф0.3 — поле добавит её миграция.
2. **Миграции:** `waves/0002_increment_dod_and_templates` (шесть моделей + четыре constraint), `waves/0003_seed_dod_template` (сид активного шаблона «Стандартный контроль готовности ПД»: Нормоконтроль, Внутренняя проверка, Комплектность, Подпись ГИПа, XML-проверка `is_required=False`; идемпотентно через `get_or_create`, откат удаляет только этот шаблон). Проверка на живой базе `sod` (порт 5433): `migrate waves` → сид на месте → `migrate waves 0002` (откат данных, шаблонов 0) → `migrate waves` → `migrate waves 0001` (полный откат схемы) → `migrate waves` (шаблон снова активен и единственный).
3. **Сервисы** — три тематических модуля домена контура циклов (предел 800 строк на файл, AGENTS.md 1.4: `services.py` цикла Ф0.1 остаётся модулем, новый код вынесен и не меняет существующие импорты). `waves/domain/increments.py`: `create_increment`, `add_item`, `remove_item`, `set_dod_item`, `require_dod_complete`, `mark_ready`, `delete_draft_increment`, `increment_issues`, плюс чтение (`list_wave_increments` с аннотациями без N+1, `increment_items`, `increment_dod_items`, `increment_progress`) и предикаты (`can_view_increments`, `can_manage_increments`, `can_close_dod_item`, `close_dod_item_permission_error`). `waves/domain/dod.py`: шаблоны — `create_dod_template`, `update_dod_template`, `activate_dod_template`, `deactivate_dod_template`, `get_active_template`, `require_active_template`, `list_dod_templates`, `template_items`, `template_section_items`, `section_label`. `waves/domain/section_work.py`: `accept_section_work`, `create_section_task`, `section_tasks`, `my_sections`, `has_section_assignments`, `can_accept_section_work`.
4. **Инварианты на уровне сервиса:** состав и пункты гейта правятся только в «Черновике»; «Готов» — только `mark_ready` при закрытых обязательных пунктах (`ValueError('Контроль готовности не закрыт: N пунктов')`), в обход него статус меняет только модель — отклоняет; снимок гейта строится из активного шаблона, а пункты «Готовность раздела» разворачиваются по разделам фактического состава и пересобираются при правке состава; состав — ссылки на версии, загрузка новой версии документа его не меняет; замечания комплекта = открытые замечания документов состава (`increment_issues`, модель `Issue` не меняется).
5. **Роли.** Сборка/«Готов» — ГИП проекта или админ (`can_manage_cycles`); пункты гейта — матрица по виду: нормоконтроль → роль normocontrol, внутренняя проверка → checker, подпись ГИПа → ГИП проекта (личная подпись, admin её не подменяет), готовность раздела → руководитель группы этого раздела либо ГИП/админ, комплектность/XML/особый → проверяющий, нормоконтроль, ГИП или админ; отказ — `ValueError('Пункт закрывается ролью: …')`. Заказчик отсечён в `can_view_increments` (как и вкладка «Циклы» Ф0.1) и в матрице гейта; чужая компания отсекается `get_accessible_projects`.
6. **Тесты (новые 73 в трёх модулях, существующие не менялись):** `waves/tests/test_increment_services.py` (20) — сборка, снимок гейта, нумерация, права, правка состава и пересборка готовности, гейт «Готов» и обход, счётчики; `waves/tests/test_increment_gate_rights.py` (22) — матрица прав по kind (каждый вид × разрешённая/запрещённая роль), «Замечания комплекта», модельные ограничения снимка; `waves/tests/test_dod_template_services.py` (12) — сид, активация (сервис и частичный индекс БД), правка шаблона не меняет собранный комплект, валидации, права; `waves/tests/test_section_work_services.py` (19) — «мои разделы», задания раздела, приёмка (свой/чужой раздел, роли, журнал), сквозной сценарий; фикстуры комплекта — `waves/tests/increment_base.py` (не собирается как тест). Прогон: `manage.py test waves --keepdb` — **156 OK** (было 83); `manage.py test waves storage --keepdb` — **1292 теста, 0 FAIL, 373 ERROR**, все ошибки — `PermissionError` записи в `media/` (песочница DSH: запрет записи в `C:\Users\abelo\sod-project\media`, пре-существующее ограничение окружения; в записи от 10.12.2026 на наборе `mail storage waves` было 616 таких же). Ни один тест не удалён, `skip`/`xfail` нет.
7. **Живая проверка в dev-базе не выполнялась** (сценарий требует UI-экранов, которых в этой половине пакета нет) — вынесена во вторую половину пакета вместе с блоком «Комплекты», карточкой комплекта, страницей шаблонов и блоком «Руководители разделов».

### 10.12.2026 — `refactor/remove-pdo`: роль «инженер ПДО» удалена (канон 10 ролей)

**Ветка `refactor/remove-pdo` (HEAD — `6dcc03a`), ветка не менялась. Коммит — владелец; `git add/commit/push/checkout` не выполнялись.** Модели `Document`/`Issue` не тронуты, контур циклов (`waves/`) не тронут, спека не правилась.

1. **ШАГ 0 — гейт по данным.** В базе `sod` пользователей с `role='pdo'` — **0** (всего профилей 4: admin, gip, checker, developer), конвертация значений не нужна.
2. **Роль.** `storage/domain/models.py:1477` — из `ROLE_CHOICES` убран `('pdo', 'Инженер ПДО')` (стало 10 значений); миграция `storage/0055_alter_userprofile_role` (AlterField, label-only, схема БД не меняется). `makemigrations --check` — «No changes detected».
3. **Права почты.** `MAIL_PDO_ROLES` переименована в `MAIL_OPERATOR_ROLES = ('gip', 'manager', 'admin')` — 10 использований (≤15, поэтому переименование, а не комментарий: имя стало бы ложным); `'pdo'` убран из `STAFF_ROLES`. Узкий предикат чтения В6 («pdo читает только документы из писем своей компании») удалён из `check_read_permission`/`get_readable_documents` (`storage/domain/services/permissions.py`) — заодно `storage` больше не импортирует `mail`. `can_view_pdo_dashboard` → `can_view_mail_dashboard` (7 использований).
4. **Тексты и UI.** 8 текстов отказов «право инженера ПДО, ГИПа, РО и админа» → «право оператора почты: ГИП, руководитель, администратор» (services + views); 1 подпись UI «Дашборд ПДО» → «Дашборд почты» (+ заголовок, ссылка, docstring), 2 сообщения «…дашборда ПДО» → «дашборда почты», описания категории SPAM («только человеком (ПДО)» → «(оператором почты)») с data-миграцией `mail/0010_emailcategory_spam_description`; правки комментариев/докстрингов в 12 модулях.
5. **Тесты.** Фикстура `self.pdo` → `self.mail_operator` (роль manager, 20 модулей); «ПДО может X» → «оператор почты может X»; где роль pdo была носителем исключения — проверка переформулирована без ослабления (привязка/отправка — `can_assign_email` ГИП/РО: developer отказано; узкий предикат В6 заменён проверкой «оператор читает документ и вне почтового контура»); новый тест `test_pdo_is_not_a_valid_role` — `pdo` отвергается `full_clean()` (choices) и `ROLE_CHOICES` = 10. Ни один тест не удалён, `skip`/`xfail` нет.
6. **Проверки.** `manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected». `manage.py test mail storage waves --keepdb --noinput` — **1723 теста**. В песочнице DSH без обхода: 616 `ERROR` (все `PermissionError` — запись в `media/` и вложенные каталоги `tempfile.mkdtemp`) + 15 `FAIL` из тех же мест (сбор почты пишет вложения). Чистый прогон с временными настройками вне репозитория (`_analysis/shim`, `sod_harness_settings.py` — `MEDIA_ROOT` в workspace): **1722 OK, 1 FAIL** — и он оказался реальным следствием правки: «оператор почты видит черновик **без** кнопки отправки» перестало быть верным (manager теперь имеет право отправки ГИП/РО); тест переформулирован (оператор видит кнопку, developer — нет) и точечный прогон 4 затронутых модулей — **51 тест OK**. Ошибки `PermissionError` — пре-существующие (см. запись о повторном аудите Ф0.1 выше, там же способ чистого прогона).

### 10.12.2026 — Пакет Ф0.1: правки по повторному аудиту (CHANGES REQUIRED) — MAJOR «каскад» + 3 MINOR

**Ветка `f01-cycle-frame` (HEAD до шага — `b9de93a`), ветка не менялась. Коммит — в отчёте Координатору; `git add/commit/push/checkout/restore` не выполнялись** (пушит и коммитит владелец). Модели `Document` и `Issue` не тронуты, спека `docs/MASTER_SPEC_4.0.md` **не правилась**, новых зависимостей и миграций нет (`makemigrations --check` — «No changes detected»; пользовательский менеджер `WaveQuerySet` в миграции не попадал, его удаление схему не меняет). Отчёт повторного аудита — `_analysis/audit_sod_f01_round2.md` (вне репозитория).

1. **MAJOR — каскад от `Project`/`Company` больше не даёт необработанный `ValidationError`.** Поправка к анализу аудита: штучное удаление проекта с циклом в админке давало не 500, а страницу «Не удастся удалить … нет прав на удаление: Цикл работ» — её порождает `perms_needed`, потому что `WaveAdmin.has_delete_permission → False`; ложная причина и запрет даже законного каскада с плановыми циклами. Сделано в `storage/admin.py`, `WaveCascadeGuardMixin` у `ProjectAdmin` и `CompanyAdmin`: (1) `get_deleted_objects` при цикле вне `planned` отдаёт непустой `protected` — штатная страница отказа с перечнем циклов, POST-удаление не выполняется (и штучно, и массово); (2) `delete_model`/`delete_queryset` ловят доменное `ValidationError` в собственном `atomic()` (savepoint — иначе отказ сигнала помечает транзакцию на откат) и показывают `messages.ERROR`; (3) `response_delete` после отказа уводит на список без ложного «удалено успешно»; (4) `perms_needed` очищается от `Wave`/`WaveStatusLog` — иначе Django запрещал бы и законный каскад с плановыми циклами. Команда: `create_demo_project._replan_waves_for_removal` перед физическим удалением возвращает живые циклы демо-проекта в `planned` с записью в `WaveStatusLog` (прежний статус, автор, причина) — `--reset` снова работает и остаётся идемпотентным. Выбор «переводить, а не пропускать» обоснован: `--reset` — регламентный способ пересборки dev-базы (`AGENTS.md`), демо-данные одноразовые, а журнал сохраняет след.
2. **MINOR — `WaveQuerySet.delete()` и `Wave.delete()` удалены.** Их отключение не ломало ни одного теста (сверка по коду: `test_bulk_delete_rejected_for_non_planned` проверял текст, который даёт и сигнал), наблюдаемого эффекта они не добавляли. Единственный сторож — сигнал `pre_delete` (все ORM-пути: экземпляр, `QuerySet.delete()`, `project.waves.delete()`, каскад, `Collector.delete()`); второй слой политики — админка `Wave`/`WaveStatusLog`.
3. **MINOR — TOCTOU в `pre_delete`.** Статус перечитывается из БД под блокировкой строки: `Wave.objects.select_for_update().filter(pk=instance.pk).values_list('status', flat=True).first()`; расхождение с памятью или отсутствующая строка → отказ. Тест `test_stale_status_refreshed_from_db`: инстанс в памяти `planned`, `update()` в БД → `in_progress`, `delete()` → `ValidationError`, цикл цел.
4. **Тесты (новые 11):** `test_stale_status_refreshed_from_db`, `test_bulk_delete_mixed_status_deletes_nothing`, `test_cascade_project_delete_allowed_for_planned` (`waves/tests/test_wave_services.py`); `ProjectCascadeAdminTests` — 6 тестов (`waves/tests/test_wave_views.py`); `test_reset_removes_project_with_live_wave`, `test_replan_waves_logs_status_change_before_removal` (`storage/tests/test_demo_command.py`). Существующие `test_bulk_delete_rejected_for_non_planned` и `test_remove_only_planned` обёрнуты в `transaction.atomic()` (отказ приходит из транзакции удаления — savepoint держит тестовую транзакцию рабочей), `test_delete_selected_action_does_not_delete_wave` усилен (`delete_selected` отсутствует в `get_actions`, POST с `post=yes` не даёт 500); ни один тест не удалён и не ослаблен.
5. **Убран избыточный слой админки.** Явный `actions.pop('delete_selected')` в `WaveAdmin.get_actions` удалён: при `has_delete_permission → False` Django сам скрывает действие, а pop не ловил ни один тест (мутация «вернуть `has_delete_permission → True`» после удаления pop падает на 3 тестах, с pop — только на 2). Сигнатура `get_actions` из `waves/admin.py` больше не нужна.
6. **Проверки.** `manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected». `manage.py test waves storage --keepdb --noinput` — **1219 тестов, OK** (1208 + 11). **Окружение (не регресс шага):** в песочнице DSH `tempfile.mkdtemp()` создаёт каталог, внутри которого запрещено создавать подкаталоги (`PermissionError [WinError 5]` при `os.makedirs(<tmp>/documents)`), а дочернему процессу запрещена запись в `media/` репозитория — отсюда 248 пре-существующих `ERROR` в 25 модулях `storage`, пишущих файлы (`test_zones` 35, `test_w4_rvi_triggers` 20, `test_w0_p6` 19, `test_rfi_services` 18, `test_w4_rvi_print` 17, `test_w4_change_permissions` 14, …); ни один из них не относится к циклам, все ошибки одного типа — `PermissionError`. Чистый прогон получен без изменения файлов репозитория: временный `sitecustomize`-шим и модуль настроек вне репозитория (`C:\Users\abelo\Stream Harness\_analysis\shim`, `...\sod_harness_settings.py` — `MEDIA_ROOT` в workspace). Доказательство пре-существования: `storage.tests.test_zones` с этими временными настройками — 55 тестов OK (те же 35 «ошибок» исчезают).
7. **Мутационная проверка слоёв (что падает при отключении).** (а) сигнал `pre_delete` (убрать `raise`) → **7**: `test_remove_only_planned`, `test_bulk_delete_rejected_for_non_planned`, `test_bulk_delete_mixed_status_deletes_nothing`, `test_stale_status_refreshed_from_db`, `test_cascade_project_delete_rejected_for_non_planned`, `test_delete_model_reports_error_instead_of_raising`, `test_delete_queryset_reports_error_instead_of_raising`; (б) `WaveAdmin.has_delete_permission` → **3** (`test_wave_delete_view_forbidden`, `test_wave_delete_forbidden_even_for_planned`, `test_delete_selected_action_does_not_delete_wave`); (в) `WaveCascadeGuardMixin.get_deleted_objects` → **4** (`test_project_delete_page_explains_blocking_cycles`, `test_project_delete_post_blocked_without_500`, `test_company_delete_post_blocked_without_500`, `test_project_delete_allowed_for_planned_wave`); (г) `delete_model` → **1**, `delete_queryset` → **1**; (д) `response_delete`-ветка отказа → **1** (`test_delete_model_reports_error_instead_of_raising`, проверяет отсутствие «удалено успешно»); (е) `create_demo_project._replan_waves_for_removal` → **2** (`test_reset_removes_project_with_live_wave` — падение трейсбеком, `test_replan_waves_logs_status_change_before_removal`).
8. **Документы того же шага.** `docs/ARCHITECTURE.md` — запись 1.21.3 и переписанный раздел `Wave` («Запрет удаления не из `planned`»: финальный набор слоёв, TOCTOU, поведение каскада, `perms_needed`, `--reset`, граница защиты от сырого SQL/`flush`/`TRUNCATE`); `docs/audit/2026-12-10-f01-cycle-frame.md` — §7 «Правки по повторному аудиту» и уточнение §6; эта запись.

### 10.12.2026 — Актуализация статуса в `docs/MASTER_SPEC_4.0.md` §2.1 (миграции Ф0.1)

**Решение владельца по вопросу из записи ниже (п.7):** противоречие `:121` против `:103` закрыто правкой только статуса в `:121` — миграции `waves.0001_initial` и `storage.0054_designtask_wave_sectionassignment` **реализованы пакетом Ф0.1**, ветка `f01-cycle-frame`; исторический факт сохранён («на 06.12.2026 в коде отсутствовали, созданы пакетом Ф0.1»). Требования §2.1, критерии приёмки и архитектурные решения не менялись; код не тронут; `git add/commit/push/checkout` не выполнялись (коммит — владелец).

### 10.12.2026 — Пакет Ф0.1: правки по вердикту приёмочного аудита (CHANGES REQUIRED) — MAJOR M1 + 6 MINOR

**Ветка `f01-cycle-frame` (HEAD до шага — `95d75f6`), ветка не менялась. Коммит — в отчёте Координатору; `git add/commit/push/checkout` не выполнялись** (пушит и коммитит владелец). Модели `Document` и `Issue` не тронуты, спека `docs/MASTER_SPEC_4.0.md` **не правилась**, новых зависимостей и миграций нет (`makemigrations --check` — «No changes detected»; менеджер `WaveQuerySet` в миграции не попадает). Отчёт аудита перенесён в репозиторий: **`docs/audit/2026-12-10-f01-cycle-frame.md`** (вердикт и находки — без изменения фактов, добавлен §6 «Правки по вердикту»).

1. **MAJOR M1 — обход инварианта «удаление только из `planned`» закрыт на всех путях.** Причина: guard жил только в `Wave.delete()`, а `QuerySet.delete()` (массовое действие админки `delete_selected`, `.filter().delete()`) и каскад от `Project.delete()` метод модели не вызывают. Сделано три слоя: (а) `Wave.delete()` — отказ на прямом вызове экземпляра; (б) `WaveQuerySet.delete()` (менеджер `Wave.objects`) — проверка статуса **до** коллектора, отказ не отравляет текущую транзакцию; (в) сигнал `pre_delete` на `Wave` — закрывает каскад от `Project` и любые пути через коллектор Django (транзакция откатывается целиком). В `WaveAdmin` удаление выключено полностью: `has_delete_permission → False` (Django скрывает массовое действие без права `delete`) и явный `actions.pop('delete_selected')` в `get_actions` (сигнатура с `action_location` — Django 6.1 не выдаёт deprecation-предупреждение). Регресс-тесты: `AdminDeleteProtectionTests` (5 тестов: карточка удаления → 403 для `in_progress` и для `planned`, массовое действие не удаляет, журнал статусов не удаляется штучно и массово) + `test_bulk_delete_rejected_for_non_planned`, `test_bulk_delete_allowed_for_planned`, `test_cascade_project_delete_rejected_for_non_planned` (каскад от проекта). `docs/ARCHITECTURE.md:694` переписан: механизм описан как фактический (три слоя + запрет в админке), утверждение «модель отклоняет удаление не из planned» раскрыто по путям вызова.
2. **MINOR — `is_section_leader` и `check_write_permission` приведены к согласию.** Флаг теперь требует **и** роль профиля `group_leader`, **и** назначение `SectionAssignment` на пару (проект × раздел) — как в матрице прав. Назначение, сделанное в админке участнику без роли, прав не даёт (докстринг `assign_section_leader` это фиксирует). Тест: `test_assignment_without_group_leader_role_grants_nothing` (назначение есть, `is_section_leader` → `False`, `check_write_permission` → `False`).
3. **MINOR — нумерация циклов под блокировкой.** Номер выдаёт `_allocate_wave_number()`: `Project.objects.select_for_update()` по строке проекта внутри `transaction.atomic()` → `max(number)+1`; гонка номеров даёт `ValueError('Номер цикла уже занят другим циклом проекта — повторите создание')` вместо `IntegrityError`/500 (вложенный `atomic` = savepoint, транзакция остаётся рабочей). Тесты детерминированные, без реального параллелизма: `test_numbering_locks_project_row` (в SQL прогона присутствует `FOR UPDATE` по `storage_project`) и `test_number_conflict_reports_clear_error` (номер подменён моком `_allocate_wave_number`).
4. **MINOR — журнал `WaveStatusLog` не удаляется:** `WaveStatusLogAdmin.has_delete_permission → False` (штучное и массовое удаление). Тесты: `test_status_log_cannot_be_deleted`, `test_status_log_bulk_delete_leaves_logs`.
5. **MINOR — `DesignTask.wave` в админке только для чтения:** `readonly_fields = ('wave',)` в `DesignTaskAdmin` — поле видно для диагностики, но привязка цикла возможна только сервисом `assign_task` (инварианты: права правки задания, тот же проект, статус planned/in_progress). Выбор `readonly` вместо `exclude` — администратор видит текущую привязку, но не может её обойти.
6. **MINOR — докстринги приведены к факту.** Пересечение дат: интервалы **включительно** (общий день на границе — пересечение; смежные циклы 08–14 и 15–20 не пересекаются) — поведение не менялось, исправлен текст; тесты `test_overlap_shared_boundary_day_flagged`, `test_overlap_adjacent_days_not_flagged`. Миграция `storage/0054_designtask_wave_sectionassignment.py:8-9`: абзац о ролях переписан — в коде 11 значений, потому что сверх канона спеки (10 ролей) остаётся `pdo`, подлежащий удалению (решение владельца, MASTER_SPEC §2.1); текст миграции, операции и модель не менялись.
7. **Не правилось — вопрос владельцу (противоречие внутри спеки).** `docs/MASTER_SPEC_4.0.md:121` («миграция 0001 — запланирована в Ф0.1, **в коде отсутствует**») против `:103` («реализовано в ветке `f01-cycle-frame` … миграции `waves.0001_initial` и `storage.0054…`»). Спека — источник истины, поэтому ни спеке, ни коду под неясное место ничего не подгонялось; вопрос вынесен владельцу. (Из аудита также остаются открытыми вопросы, требующие решения владельца, а не правки кода: `can_view_cycles` шире «участников проекта» (`services.py:74-93`) и права `create_wave` «gip (участник проекта)» против «ГИП этого проекта» — в объём закрытых MINOR не входили.)
8. **Проверки.** `manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected». **Полный сьют:** `manage.py test waves storage --keepdb --noinput` — **1208 тестов, OK** (было 1195; +13 новых тестов этой правки; ни один тест не удалён и не ослаблен). **Окружение (не регресс шага):** прямой прогон этой команды в песочнице DSH даёт 371 `ERROR` — **все** они `PermissionError [Errno 13]/[WinError 5]` на запись в `media\documents\...`, `.cache\` и каталоги `tempfile.mkdtemp()` (песочница разрешает запись только в workspace и `%TEMP%`; ранее этот класс падений уже был зафиксирован 09.12 и 10.12.2026 — `test_audit6`, `test_demo_command`, `test_services` и модули с `mkdtemp`, полный `storage` в песочнице не прогонялся, поэтому список шире). Чистый прогон получен без изменения файлов репозитория: временный settings-модуль в `%TEMP%` (`MEDIA_ROOT` и `CACHES` в `%TEMP%`) + `sitecustomize`-шим, создающий каталоги `mkdtemp` через `os.makedirs` (тот же приём, что локальный шим 09.12.2026). В репозиторий шим не попадал.
9. **Документы того же шага.** `docs/ARCHITECTURE.md` — запись 1.21.2 (механизм запрета удаления, роль `group_leader` при назначении, нумерация под блокировкой, append-only журнал), правки разделов `Wave`/`WaveStatusLog`/`UserProfile.role`; `docs/audit/2026-12-10-f01-cycle-frame.md` — отчёт аудита; эта запись.

### 10.12.2026 — Шаг `chore/test-hashers`: быстрый хешер паролей в тестовой сессии (ускорение сьюта)

**Ветка `f01-cycle-frame` (HEAD `27cd1b2`), ветка не менялась. Коммит — в отчёте Координатору; git-команд, изменяющих состояние, не выполнялось** (пушит и коммитит владелец). Модели, миграции, шаблоны, бизнес-логика и `sod_core/settings.py` **не менялись**; новых зависимостей нет.

1. **Причина.** `PASSWORD_HASHERS` в проекте не переопределялся нигде — Django 6.1.2 хеширует PBKDF2 (1 500 000 итераций): **1,237 с на один пароль**, за прогон создаётся ≈ 8 260 паролей → ≈ 170 мин только на хеширование.
2. **Решение.** Пин в тестовом раннере: `sod_core/test_runner.py` — `TEST_PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']`, `pin_password_hashers()` (устанавливает `settings.PASSWORD_HASHERS` в памяти процесса и сбрасывает кеши `get_hashers`/`get_hashers_by_algorithm`), вызов из `pin_test_settings()` в `SodDiscoverRunner.setup_test_environment()` и в `init_worker` воркеров `--parallel`. Выбор места: раннер уже подключён как `TEST_RUNNER` (settings.py:518), поэтому ускорение получают и локальные прогоны, и CI (`tests.yml` → `manage.py test --parallel 4`); `settings.py` остаётся без переопределения, прод-поведение меняется только внутри `manage.py test`. Отдельный модуль настроек не понадобился — новых точек входа не возникло.
3. **Замеры (сняты по прямому указанию владельца; правило «замеры не снимать» относится к фоновым бенчмаркам, здесь — целевой замер задачи).** Один и тот же набор модулей, `--keepdb`, последовательно, время самого прогона Django (Ran N tests in …): `mail.tests.test_transport` 4 теста **23,6 → 0,3 с**; `storage.tests.test_company_management` 15 тестов **43,0 → 0,6 с**; `waves.tests.test_wave_services` 38 тестов **193,9 → 3,5 с**; сумма **260,5 → 4,4 с** (все OK, счёт тестов тот же — ни один тест не снят и не ослаблен). Дополнительно: `storage.tests.test_audit6` 12,9 → 0,3 с, `storage.tests.test_demo_command` 18,2 → 2,9 с.
4. **Оценка полного прогона:** ≈ 170 мин чистого PBKDF2 убираются; остаётся логика тестов и создание тестовой БД — ориентир **≈ 8–15 мин** вместо ≈ 3 ч (укладывается в `timeout-minutes: 30` CI).
5. **Аутентификация.** Модули про логин/пароли/права зелёные: `sod_core.tests.test_env_settings` (28 OK), `storage.tests.test_user_profile` (16 OK), `mail.tests.test_admin_menu` (9 OK), `help.tests.test_views` (7 OK). В `sod_core.tests.test_env_settings` добавлен `PasswordHashersPinTests`: пин активен в тестовой сессии, `make_password`/`check_password` работают (`md5$…`), и модуль `settings.py` по-прежнему **не** определяет `PASSWORD_HASHERS` (прод остаётся на PBKDF2).
6. **Проверки.** `manage.py check` — 0 issues; `makemigrations --check --dry-run` — «No changes detected». `--parallel 4` в песочнице не запускается (named pipes, `WinError 5`) — ветка `init_worker` вычитана кодом, не исполнена.
7. **Известное ограничение окружения (не регресс шага).** 7 тестов, пишущих файлы, в песочнице падают по `PermissionError` на `media\documents\...` и `%TEMP%`: `storage.tests.test_audit6` (2), `storage.tests.test_demo_command` (5), `storage.tests.test_services` (4). Набор ошибок при отключённом пине **тот же** (сверено прогоном до/после) — это запрет записи в песочнице, а не хешеры; вне песочницы и в CI проходят.

### 10.12.2026 — Пакет Ф0.1 «Каркас цикла» (веха Ф0): приложение `waves`, связь заданий с циклом, роль «Руководитель группы»

**Ветка `f01-cycle-frame` (от `main` = `afff093`). Пуш не выполнялся** (пушит владелец). Коммит — в отчёте Координатору. Модели `Document` и `Issue` **не менялись**. Новых зависимостей нет.

1. **Приложение `waves/`.** Модель `Wave` (`project`, `number` + `UniqueConstraint(project, number)`, `goal` CharField(500) — обязательная цель одной фразой, `start_date`/`end_date`, статус `planned/in_progress/review/closed`, `created_by`, timestamps; индексы `(project, status)`, `(project, start_date)`), журнал `WaveStatusLog` по образцу `DesignTaskStatusLog`. Статус меняется **только сервисами**: модель отклоняет прямую смену (`save(allow_status_change=…)`) и удаление не из `planned`. Миграция `waves.0001_initial`.
2. **Изменения storage (миграция `storage.0054_designtask_wave_sectionassignment`).** `DesignTask.wave` (FK `waves.Wave`, `SET_NULL`, null, `db_index`, related_name `design_tasks`); `UserProfile.role` — выбор `group_leader` «Руководитель группы» (AlterField label-only); модель `SectionAssignment` (`project × section × user`, `is_gap` — «ГАП» только АР, `UniqueConstraint(project, section)`). Зависимость storage 0054 от waves 0001 — из-за FK на `waves.Wave`.
3. **Гейт по ролям (до правки модели).** Факт кода: на входе пакета в `UserProfile.ROLE_CHOICES` было **10** ролей (admin, manager, gip, developer, checker, normocontrol, pdo, customer, contractor, viewer; `storage/domain/models.py` до правки). Факт спеки: «добавление `group_leader` — итог: 10 штатных ролей». После добавления получилось **11**. Код под цифру **не подгонялся**: список ролей верный (добавлена ровно одна роль), а число в спеке тогда сочли ошибочным — как представлялось, оно выведено из состояния до появления `pdo` (роль ПДО добавлена 02.12.2026, миграция 0053). **Отмена этой правки (10.12.2026, решение владельца).** Число в спеке было **верным**: канон — 10 штатных ролей, а лишним в `UserProfile.role` оказался не текст, а сама роль `pdo` («инженер ПДО»): она **подлежит удалению** — почтовый контур ведётся каждым сотрудником самостоятельно (почта у каждого своя), выделенный оператор почты не нужен. Добавление «инженер ПДО» в перечень ТЗ 4.0 §3.2 и «11» в MASTER_SPEC 4.0 (§2.1, сводка §7, регресс §8, объём Ф0.4) и ARCHITECTURE отменены: везде снова 10; постоянное пояснение «10 в спеке против 11 в коде» — MASTER_SPEC 4.0 §2.1 и ARCHITECTURE §3.2 (`UserProfile.role`). Удаление `pdo` из кода (включая `MAIL_PDO_ROLES` и 25+ мест в `mail/`) — отдельная задача, в объём Ф0.1 не входит. Матрица: `group_leader` читает в проектах, где участник, и пишет в WIP **только назначенных разделов** (`SectionAssignment`), остальные разделы/проекты — нет; создание цикла и переходы — только ГИП/админ.
4. **Сервисы `waves/domain/services.py`.** `create_wave` (пустая цель → `ValueError('Цель цикла обязательна: одно предложение о том, что предъявляем')`; `end_date >= start_date`; номер = max+1; предупреждение о пересечении дат — атрибут `date_overlap_notice`, не блокирует), `start_cycle`, `move_cycle_to_review`, `close_cycle` (возвращает незакрытые задания), `remove_planned_cycle` (возвращает данные для этой записи), `assign_task` (права правки задания; цикл того же проекта и в planned/in_progress; `None` — открепить), `assign_section_leader` (`is_gap` только АР → `ValueError('Подпись ГАП допустима только для раздела АР')`, заменяет назначение), `remove_section_leader`, `is_section_leader`. Каждый переход пишет `WaveStatusLog`.
5. **UI.** Вкладка проекта «Циклы» (`?tab=cycles`): список с цель-строкой, статус-чипами, датами и счётчиком заданий (одним аннотированным запросом — без N+1), пустое состояние «Циклов ещё нет — создайте первый цикл и сформулируйте его цель одной фразой», кнопка «Новый цикл» (ГИП/админ) с HTMX-модалом (цель `maxlength=500` + счётчик, подсказка «Цель — одно предложение…», даты календарём); карточка цикла с блоком «Комплект работ», заглушками «Комплекты» (Ф0.2) и «Протоколы» (Ф0.3), кнопками переходов и историей статусов; поле «Цикл» в карточке задания (привязка/открепление). **Заказчик вкладку и карточки не видит**: пункт не рендерится, прямые URL → 403. Якоря тестов — `data-role`.
6. **Роль «Руководитель группы» (решение владельца).** Три обязанности отражены в `docs/ARCHITECTURE.md` (1.21 и 1.21.1): выдача замечаний, человеко-часы по группе/дисциплине, согласование заданий смежникам. В Ф0.1 поставлены модель роли и назначение `SectionAssignment` + `is_section_leader`; интерфейсы обязанностей — Ф0.2 (приёмка работ/задания раздела) и позже (человеко-часы, Ф2.1); пустых заглушек в коде нет.
7. **Тесты.** `waves` — **61 OK** (`manage.py test waves`; `--parallel 4` в песочнице падает до запуска — `WinError 5`, прогон последовательный). Покрыто: пустая цель/даты/нумерация после удаления/пересечение дат, переходы и журнал, защита от смены статуса в обход сервисов, `assign_task` (права, границы проекта, статусы), `assign_section_leader` (ГАП только АР, уникальность/замена, участник проекта), негативы прав (developer/customer/чужая компания), вкладка 200/403 и скрытие от заказчика, HTMX-форма (успех/400/HX-Redirect), поле «Цикл» в задании, назначение через админку Django, отсутствие N+1 (`CaptureQueriesContext`). **`storage`:** полный suite в лимит сессии не уложился; затронутые модули (`test_design_tasks`, `test_design_tasks_views`, `test_user_profile`, `test_w2_orm_queries`, `test_sprint8`, `test_views`) запущены, результат до сдачи отчёта не получен — команда для владельца в п. 9.
8. **Живая проверка (dev-БД, DEMO-2026):** вкладка «Циклы» → создание цикла через HTMX-форму → привязка задания → `planned → in_progress → review → closed` с тремя записями журнала. Факт: цикл №2 закрыт, история `[('planned','in_progress'), ('in_progress','review'), ('review','closed')]`; назначение руководителя группы на АР — `DEMO-2026/АР: demo_developer`. HTTP-путь админки в живой проверке не воспроизведён: `demo_admin` в демо-данных не `is_staff`; он покрыт автотестом `test_admin_section_assignment_form_accepts_group_leader`.
9. **Проверки.** `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected»; миграции применены на dev-БД (`waves.0001_initial`, `storage.0054…` — OK). `--parallel 4` в песочнице падает до запуска тестов (`PermissionError: [WinError 5]` — именованные каналы multiprocessing, известное ограничение окружения, см. записи 09.12.2026). **Не проверено до сдачи отчёта (команды для владельца):** полный `storage` — `.venv\Scripts\python.exe manage.py test storage --noinput`; повторный `waves` после финальных правок — `.venv\Scripts\python.exe manage.py test waves --noinput`. **Git-команд, изменяющих состояние, не выполнялось; коммита и пуша не было.**

### 09.12.2026 — Шаг `refactor/json-errors`: правки документации по вердикту приёмочного аудита (MINOR M1–M5, документационная часть)

**Ветка `refactor/json-errors` (HEAD до шага — `4ca1a54`), коммит шага — в отчёте Координатору. Пуш не выполнялся** (пушит только владелец). Правки только в `docs/`: код, шаблоны, тесты и CSS не тронуты, новых зависимостей нет. (а) `docs/JSON_CONTRACTS.md` §2 — номера строк `app.js` пересчитаны по HEAD (шаг `6f6a191` сдвинул их на +9 из-за вставки в `handleFiles`): № 3 → `1322-1408`, № 4 → `1422-1443`, № 6/7 → `2101-2123`, № 8 → `1474-1480`, № 9 → `2437-2452`, № 10 → `2597-2606`; № 5 (`940-950,1205-1206`) и № 11 (`510-519`) уже были в нумерации HEAD и не менялись. Там же: §2.1 — `app.js:2149-2158` (было `2140-2148`); № 6/7 — обработчик в карточке `document_detail.html:770-809` (было `804-819`); §4.2/§5.1 — `document_detail.html:792-798` (было `792-796`; чтение `data.error` — на `:798`). (б) §4.5/§5.2 — зафиксирована известная граница пилота № 5–10: на путях `get_object_or_404` вьюхи отдают HTML 404, при анонимном/просроченном POST `LoginRequiredMixin` — 302 на вход, фронт показывает `Unexpected token '<'…` (`app.js:960-962`), «Сеть недоступна» (`app.js:2125-2127`) или общий текст (`app.js:2456-2457`) — это не регресс шага, перевод на `_json_error` — следующий шаг. (в) §4.1 и п. 1 записи о шаге — уточнено условие видимости ошибки: через `setUploadStatus` она видна только при одиночной загрузке, при мультивыборе с хотя бы одним `X-Document-Id` страница сразу уходит на карточку (`app.js:529-535` после `app.js:526-528`). (г) `docs/PROGRESS.md:77` — «616 → 710 строк» → «616 → 712» (факт HEAD; на `aa92225` ровно 616). (д) `docs/ARCHITECTURE.md` (запись 1.20) — «13 из 17; без него — № 3, 10, 19» → «14 из 17; без него — № 3 и № 19»: ветка добавила негативный тест `FolderReorderContractTests.test_error_for_viewer` (403 для viewer), тестов в файле 33 (31 на `aa92225`). **Пуш не выполнялся.**

**Отчёт приёмочного аудита:** `docs/audit/2026-12-10-refactor-json-errors.md` (вердикт APPROVE).

### 09.12.2026 — Шаг `refactor/json-errors`: баг upload-ajax и пилот единого конверта ошибок (6 эндпоинтов)

**Ветка `refactor/json-errors` от `main` = `aa92225`, коммит шага — `6f6a191` (хеш журнального коммита — в отчёте Координатору). Пуш не выполнялся** (пушит только владелец), `main` не менялся. Модели `Document`/`Issue`, доменные сервисы, маршруты и шаблоны не менялись; новых зависимостей нет.

1. **Баг upload-ajax (закрыт). `static/js/app.js:510`** читал `response.headers.get('X-Document-Id') || data.document_id`, но в теле успешного ответа `POST /projects/<id>/upload-ajax/` ключа `document_id` нет (только `status`, `version`; id — заголовком). Контракт ответа **не менялся**. В `handleFiles(files, extra)` id теперь читается **только** из заголовка; при его отсутствии файл попадает в `errors` с текстом «Сервер не вернул идентификатор документа: <имя>», перехода на карточку нет; ошибка видна через `setUploadStatus` при одиночной загрузке (при мультивыборе, если хотя бы один файл получил `X-Document-Id`, страница сразу уходит на карточку — `app.js:529-535` после `setUploadStatus` в `app.js:526-528` — и сообщение может остаться незамеченным). Мёртвый fallback удалён. Закреплено двумя source-invariant тестами `UploadAjaxHeaderContractTests` в `storage/tests/test_td3_js_critical.py` (чтение id из заголовка и отсутствие `data.document_id` в теле функции; ветка ошибки при пустом заголовке), константа `APP_JS` добавлена в `storage/tests/js_source_helpers.py`.
2. **Пилот единого конверта ошибок — решение Координатора (минимальный вариант).** Шесть эндпоинтов с форматом `{status, error}` переведены на `{"status": "error", "error": "<текст>", "code": "<машинный код>"}`, HTTP-коды не менялись: `POST /documents/<id>/move/` (`DocumentMoveView`), `POST /documents/<id>/workflow/` (`DocumentWorkflowView`), `POST /documents/<id>/internal-status/` (`DocumentInternalStatusView`), `POST /documents/<id>/delete/` (`DocumentDeleteView`), `POST /folders/<id>/move/` (`FolderMoveView`), `POST /projects/<id>/folders/reorder/` (`FolderReorderView`) — все в `storage/adapters/views/documents.py`. Коды: `permission_denied` (403, `PermissionDenied`), `validation_error` (400, django `ValidationError`), `invalid_request` (400, `ValueError` и входные проверки, включая ветку «Неверное основание (РВИ)»). Реализация — один приватный хелпер `_json_error(message, code, status)` и константы кодов; бизнес-логика не тронута. **Обоснование минимального варианта:** фронт читает `data.error` как строку (`app.js:949,1480,2116,2449`, `document_detail.html:792-798`) — вложенный `{error: {code, message}}` сломал бы 5+ потребителей вне объёма пилота и потребовал бы правки шаблона; добавленный `code` даёт машинную дискриминацию без правок потребителей, `status` сохранён как в успешном конверте. Форматы `{error}` и `{ok, errors}` в этом шаге **не тронуты** — в бэклоге (зафиксировано в `docs/JSON_CONTRACTS.md` §5.2).
3. **Документация.** `docs/JSON_CONTRACTS.md` — версия 1.1 (шаг `refactor/json-errors`): новый раздел §5 «Форматы ошибок» (таблица «эндпоинт → текущая форма → целевая» по всем 20 строкам §2 группами; пилотная группа и перечень кодов; бэклог `{error}`/`{ok, errors}`/HTML; пример тела), обновлены §3 (33 теста, формат ошибки закреплён для всей пилотной группы) и §4 (§4.1 закрыт правкой JS, §4.2 — решение и обоснование).
4. **Тесты.** `storage/tests/test_json_contracts.py` (616 → 712 строк, 31 → 33 теста): ожидания ошибок пилотной группы переведены на точный набор `{'status', 'error', 'code'}` с проверкой значения `code` (`DocumentMoveContractTests.test_error_for_unknown_folder`, `FolderMoveContractTests`, `DocumentDeleteContractTests.test_error_shape`, `WorkflowContractTests.test_zone_workflow_error_shape`, `test_internal_status_error_shape`), добавлен негативный тест `FolderReorderContractTests.test_error_for_viewer` (403 для viewer — раньше его не было) и групповой `ErrorEnvelopePilotTests.test_group_shares_same_error_envelope`: дёргает все шесть эндпоинтов в ошибочном сценарии и сверяет одинаковый набор ключей, `status == 'error'`, `code` из фиксированного множества и непустой `error`. Ни один существующий тест не удалён и не ослаблен. В затронутых модулях (`test_w2_dnd`, `test_t9_dnd`, `test_t9_dnd_copy`, `test_t9_delegation`, `test_sprint7`, `test_t8_core`) полных сверок JSON-словаря ошибки нет — правок не потребовалось.
5. **Косметика.** `storage/tests/js_source_helpers.py:113`: устаревшая ссылка `static/js/sync.js:182` заменена на фактическую `static/js/sync.js:219` (`#statusTabs`).
6. **Проверки.** `manage.py check` — 0 issues. `test_json_contracts` + `test_td3_js_critical` + `test_td3_publication_banner` — 73 OK (33 + 34 + 6); затронутые `test_w2_dnd` + `test_t9_dnd` + `test_t9_dnd_copy` + `test_t9_delegation` + `test_sprint7` + `test_t8_core` — 96 OK. **Отклонения окружения (не код шага):** `--parallel 4` в песочнице падает на `PermissionError: [WinError 5]` (именованные каналы multiprocessing), прогон последовательный — как и в предыдущих записях журнала; модули с `tempfile.mkdtemp()` в `MEDIA_ROOT` (`test_t8_core` и др.) под песочницей получают `[WinError 5]` при записи в созданный каталог (ACL каталога `0o700` недоступен процессу) — прогон выполнен через локальный шим, создающий временный каталог с `os.mkdir(..., 0o777)`; файлов репозитория шим не касается.
7. **Правки по замечаниям самопроверки второй сессией (отдельный коммит после `92d7c06`; хеш — в отчёте Координатору).** (а) MAJOR — bump cache-buster `static/js/app.js`: единственное подключение `storage/adapters/templates/storage/project_detail.html:886` переведено с `?v=20261127-w2mob` на `?v=20261209-err1`; других подключений `app.js` в шаблонах и зашитых старых версий в тестах/доках нет (проверено `grep`). (б) MINOR — `storage/tests/test_td3_js_critical.py`: срез `body[body.index('if (documentId)'):]` заменён на извлечение **тела else-ветви** (`else_branch_body` + `matching_brace` по подсчёту скобок); проверяется `errors.push(` с текстом о ненайденном идентификаторе именно в ветви, отсутствие `lastDocumentId`-присваивания и `window.location`; в первом тесте — отсутствие любых чтений `document_id`/`documentId` из `data` (6 форм записи). Мутационно проверено: возврат `|| data.document_id` валит первый тест, замена `errors.push(...)` на `void (...)` при сохранённом тексте валит второй (доказывает, что `catch` больше не маскирует); `app.js` восстановлен, `git diff` по нему чист. (в) MINOR — `docs/JSON_CONTRACTS.md` §3: «15 эндпоинтов» → 14 (фактический пересчёт; 33 теста и «17 из 20» подтверждены по файлу), §2 № 5/№ 11 — актуальные диапазоны `app.js:940-950,1205-1206` и `app.js:510-519`. (г) MINOR — `storage/tests/test_json_contracts.py`: докстринг модуля переформулирован (код на ТД-2 не менялся; на `refactor/json-errors` выровнен формат ошибок пилота, контракты успеха не менялись), ссылки на строки обновлены. (д) Стиль: E302 между `DocumentWorkflowView`/`DocumentDeleteView` (`storage/adapters/views/documents.py:294-295`) и отступ в `from ... import (` (`test_td3_js_critical.py:64`). Проверки: `manage.py check` — 0 issues; `test_json_contracts` + `test_td3_js_critical` + `test_td3_publication_banner` — 73 OK (33 + 34 + 6), последовательно (`--parallel 4` — `WinError 5` в песочнице). **Пуш не выполнялся.**

### 09.12.2026 — Шаг `refactor/json-errors`: многострочные `{# #}` в карточке документа и тест-страж

**Ветка `refactor/json-errors` (HEAD до шага — `60cee28`), коммит шага — в отчёте Координатору. Пуш не выполнялся** (пушит только владелец). Менялись только шаблон, тест и журнал; логика, JS, сервисы, маршруты и модели не тронуты, новых зависимостей нет.

1. **Дефект.** Django `{# ... #}` вырезается только в одну строку: если `#}` нет на той же строке, текст комментария рендерится на странице. В `storage/adapters/templates/storage/document_detail.html` таких мест было два — плашка публикации (было `:271-277`) и workflow-кнопки вьюера (было `:413-414`); на карточке просачивались «Гибридная плашка блокировки…» и «Этап 19: …». Оба заменены на `{% comment %} … {% endcomment %}` с сохранением текста и отступов; однострочные `{# … #}` не тронуты.
2. **Скан класса дефекта.** По всем каталогам из `storage/tests/js_source_helpers.py` (`TEMPLATE_DIRS`: `ai_checks/templates`, `external_api/templates`, `help/templates`, `issues/templates`, `mail/templates`, `storage/adapters/templates`) паттерном `\{#[^#]*$` найдено ровно 2 строки — обе в `document_detail.html` (исправлены). `.dsh-wt-p5`, `docs/patches/*.patch`, `static/js/*` и миграции не трогались.
3. **Тест-страж.** `storage/tests/test_td3_publication_banner.py` (6 → 8 тестов, 302 → 375 строк на этом коммите; после правок по замечаниям второй сессии — 383 строки): `MultilineTemplateCommentTests.test_document_detail_renders_without_raw_comment_markers` (рендер карточки под ГИПом: 200 и в HTML нет `{#`/`#}`; до фикса краснел на тексте «Гибридная плашка блокировки» / «Этап 19») и `TemplateSourceCommentScanTests.test_no_multiline_hash_comment_in_templates` (статический скан всех `*.html` `TEMPLATE_DIRS` на признак «есть `{#`, после него на той же строке нет `#}`», в сообщении — файл:строка). Существующие тесты не удалялись и не ослаблялись.
4. **Проверки.** `manage.py check` — 0 issues. `test_td3_publication_banner` + `test_td3_js_critical` + `test_json_contracts` — 75 OK (6 → 8 + 34 + 33); затронутые рендером `test_views` + `test_sprint8` + `test_t9_delegation` — 62 OK. **Отклонения окружения:** `--parallel 4` в песочнице падает на `PermissionError: [WinError 5]` (именованные каналы multiprocessing), прогон последовательный; модули с `tempfile.mkdtemp()` в `MEDIA_ROOT` под песочницей дают `[WinError 5]` на ACL каталога `0o700` — прогон выполнен локальным шимом (`os.mkdir(..., 0o777)`), файлов репозитория шим не касается.
5. **Мутационная проверка.** После `git checkout -- storage/adapters/templates/storage/document_detail.html` новый тест (а) краснел (в HTML — «Гибридная плашка блокировки» / «Этап 19»), после возврата фикса — зелёный; `git status` по шаблону чист, мутация в коммит не попала.

### 09.12.2026 — Шаг `refactor/json-errors`: правки по замечаниям второй сессии к коммиту `a3ed2ea`

**Ветка `refactor/json-errors` (HEAD до шага — `a3ed2ea`), коммит шага — в отчёте Координатору. Пуш не выполнялся** (пушит только владелец). Правки только в тесте и журнале: шаблон, `static/js/*`, доменная логика, маршруты и модели не тронуты, новых зависимостей нет; ранее сделанное не откатывалось.

1. **MINOR — неиспользуемый импорт.** `storage/tests/test_td3_publication_banner.py:18`: из `from django.test import SimpleTestCase, TestCase` удалён `TestCase` (`SimpleTestCase` оставлен; классы файла наследуют `SimpleTestCase` и `JsonContractTestBase`, который сам наследует `django.test.TestCase`).
2. **MINOR — число строк в записи о шаге `a3ed2ea`.** «302 → 373 строки» заменено на фактическое «302 → 375 строк» (`wc -l` по файлу на `a3ed2ea`); число тестов «6 → 8» подтверждено по файлу (8 `def test_`). Соседние числа не изменились: 75 OK = 8 + 34 + 33, затронутые рендером — 62 OK.
3. **INFO — усиление сторожа.** `TemplateSourceCommentScanTests.test_no_multiline_hash_comment_in_templates`: при обходе собирается список `scanned`, добавлен `assertIn(DOCUMENT_DETAIL_HTML, scanned, msg=...)` — пустой или неполный обход из-за сломанного `TEMPLATE_DIRS` теперь краснеет с объяснением, что это неработающий сторож, а не отсутствие дефектов. Логика поиска нарушений (`offenders`) не менялась. Мутационно проверено: при временно пустом `TEMPLATE_DIRS` (`storage/tests/js_source_helpers.py`) тест падает на новом `assertIn`; файл восстановлен через `git checkout -- storage/tests/js_source_helpers.py`, `git status` по нему чист.
4. **Проверки.** `manage.py check` — 0 issues. `test_td3_publication_banner` — 8 OK; `--parallel 4` в песочнице падает на `PermissionError: [WinError 5]` (именованные каналы multiprocessing), прогон последовательный, отклонение окружения, не код шага. Полные прогоны не запускались. **Пуш не выполнялся.**

### 09.12.2026 — Шаг `refactor/json-errors`: правки по замечаниям второй сессии к коммиту `bd8a068`

**Ветка `refactor/json-errors` (HEAD до шага — `bd8a068`), коммит шага — в отчёте Координатору. Пуш не выполнялся** (пушит только владелец). Правки только в тексте комментария CSS и журнале: CSS-правила, шаблоны, JS, логика, маршруты и модели не тронуты, новых зависимостей нет.

1. **MINOR — устаревшее обоснование в комментарии.** `static/css/app.css:984-991`: комментарий над `.doc-table` переписан под фактическую причину — (а) пустое состояние рендерит `div.empty-state` внутри `.doc-table-wrap.is-empty` (шаблон `storage/adapters/templates/storage/_documents_panel.html`), а не строку `td[colspan]`; таблица при этом рендерит только шапку, и `width: 100%` растягивает её по контейнеру (ожидаемо); (б) «расползание» пустых колонок, ради которого раньше стоял `width: auto`, больше не актуально: длинный текст переносится, а не обрезается; (в) `min-width: 0` — чтобы таблица не выталкивала контейнер. Правило `td[colspan]` (:1221-1226) и `.table-empty*` оставлены как легаси-страховка, поведение CSS не менялось. В записи о шаге `bd8a068` (ниже) ссылка на `td[colspan]` заменена той же формулировкой.
2. **MINOR — неверные номера строк в записи о шаге `bd8a068`.** Комментарий остался 8 строк, поэтому нумерация не сдвинулась. Фактические диапазоны: `.doc-table` :983-999 (было указано :983-998), `.doc-table tbody td` :1017-1028 (:1015-1027), `.doc-name-cell > a` :1077-1085 (:1075-1085), `td[colspan]` :1221-1226 (:1211-1214), поздний блок `.doc-table tbody td { vertical-align: middle }` :2022-2024 (:2025, устаревшая ссылка), media `.doc-table` :1729-1732 (:1719-1722). Остальные числа записи сверены: баланс `{}` в `app.css` — 395/395 до, 394/394 после; 50 OK по четырём модулям; cache-buster `?v=20261209-docfit` в `storage/adapters/templates/storage/base.html:32` и `document_detail.html:18`.
3. **Проверки.** `manage.py check` — 0 issues. Баланс `{}` в `app.css` — 394/394, как до правки; число строк файла (2653) не изменилось. `storage.tests.test_w2_mobile_kebab` — 6 OK; четыре модуля из записи `bd8a068` (`test_w2_mobile_kebab`, `test_t9_dnd`, `test_w2_dnd`, `test_td3_publication_banner`) — 50 OK. `--parallel 4` и `tempfile.mkdtemp()` в песочнице дают `PermissionError: [WinError 5]` (ACL каталога `0o700` в Python 3.14 на Windows) — прогон последовательный, с локальным шимом `tempfile.mkdtemp` на `os.mkdir(..., 0o777)`; файлов репозитория шим не касается. Полные прогоны не запускались. **Пуш не выполнялся.**

### 09.12.2026 — Шаг `refactor/json-errors`: таблица документов по ширине окна (перенос без обрезки «…»)

**Ветка `refactor/json-errors` (HEAD до шага — `37504d8`), коммит шага — в отчёте Координатору. Пуш не выполнялся** (пушит только владелец), `main` не менялся. Правки только в CSS и двух подключениях (cache-buster) плюс журнал; JS, шаблонная разметка таблицы, логика, маршруты и модели не тронуты, новых зависимостей нет.

1. **Причина.** `static/css/app.css`: `.doc-table` был `width: auto; min-width: 100%; table-layout: fixed` (комментарий Спринта 8), `.doc-table tbody td` — `white-space: nowrap; overflow: hidden; text-overflow: ellipsis`, `.doc-name-cell > a` — то же с обрезкой. Длинные имена и шифры обрезались «…», при `table-layout: fixed` сумма ширин колонок тянула таблицу шире контейнера → горизонтальная прокрутка в `.doc-table-wrap`.
2. **Правки CSS (номера строк — до/после):** `.doc-table` (:983-994 → :983-999): `width: 100%`, `min-width: 0`, `table-layout: auto` вместо `width: auto; min-width: 100%; table-layout: fixed`; комментарий переписан (пустое состояние — это `div.empty-state` внутри `.doc-table-wrap.is-empty`, таблица при нём рендерит только шапку, и `width: 100%` растягивает её по контейнеру — это ожидаемо; «расползание» пустых колонок, ради которого раньше стоял `width: auto`, больше не актуально: длинный текст переносится, а не обрезается «…»; `min-width: 0` — чтобы таблица не выталкивала контейнер). Удалён поздний дубль `.doc-table { table-layout: auto }` (:1992-1994 → удалён; `auto` перенесён в базовое правило). `.doc-table tbody td` (:1012-1021 → :1017-1028): `white-space: normal; overflow-wrap: anywhere`, убраны `overflow: hidden` и `text-overflow: ellipsis`; `height: 48px` оставлен (строки растут по контенту), `vertical-align: middle` не дублирован (поздний блок `.doc-table tbody td { vertical-align: middle }` :2022-2024). `.doc-name-cell > a` (:1070-1075 → :1077-1085): `white-space: normal; overflow-wrap: anywhere`, `min-width: 0` оставлен (flex-элемент). `thead th { white-space: nowrap }` и `.doc-table-wrap { overflow: auto }` оставлены без изменений.
3. **Cache-buster.** Поднят в обоих подключениях `css/app.css`: `storage/adapters/templates/storage/base.html:32` (`?v=20261127-w2mob` → `?v=20261209-docfit`) и `storage/adapters/templates/storage/document_detail.html:18` (`?v=20261118-c2` → `?v=20261209-docfit`). Grep по репозиторию: третье подключение — `storage/adapters/templates/500.html:14` без параметра версии (не менялось, разметка/атрибуты не трогались).
4. **Обрезку не возвращают:** `static/css/redesign.css` (грузится до `app.css`) правил для `.doc-table`/`.doc-name-cell`/`.doc-folder` не содержит (есть только `.doc-actions-col { white-space: normal }`, `.wf-btn-text { white-space: nowrap }` — это кнопки), её правила перекрываются порядком подключения. Классов `text-truncate` в разметке таблицы нет: проверены `storage/adapters/tables.py` (все `render_*`, включая `render_name`) и `storage/adapters/templates/storage/_documents_panel.html` — `text-truncate` встречается только в дереве папок (`_folder_tree.html:46`) и в проектной карточке, вне `.doc-table`, поэтому перекрывающее правило не добавлялось.
5. **Осталось (отдельным шагом, решение владельца):** `@media (max-width: 820px)` :1729-1732 задаёт `.doc-table { min-width: 720px }` — на экранах ≤820px это по-прежнему причина горизонтальной прокрутки; в этом шаге правило не трогалось.
6. **Проверки.** `manage.py check` — 0 issues. Баланс скобок `{}` в `app.css`: 395/395 до, 394/394 после (ровно на один блок меньше — удалённый дубль). Тесты `storage.tests.test_w2_mobile_kebab`, `test_t9_dnd`, `test_w2_dnd`, `test_td3_publication_banner` — 50 OK последовательно (тест `test_w2_mobile_kebab:48` читает `app.css` и ищет `.doc-table .doc-kebab` — правило не задето). `--parallel 4` в песочнице падает на `PermissionError: [WinError 5]` (именованные каналы multiprocessing) — отклонение окружения, не код шага; модули с `tempfile.mkdtemp()` в `MEDIA_ROOT` под песочницей дают `[WinError 5]` на ACL каталога `0o700` — прогон выполнен локальным шимом (временный каталог через `os.mkdir(..., 0o777)`), файлов репозитория шим не касается. Полные прогоны не запускались. Визуальная проверка — за владельцем: 1280/1440 без горизонтального скролла, длинное имя переносится без «…», sticky-колонка не едет, пустое состояние центрировано.

### 09.12.2026 — Шаг fix/js-hygiene: закрытие MINOR-3, INFO и MINOR-1/MINOR-2 финального вердикта

**Ветка `fix/js-hygiene`, база — `6422088`, один коммит на все правки (хеш — в отчёте Координатору). Пуш не выполнялся** (пушит только владелец), `main` не менялся. Правки только в тестах и журнале: `static/js/*`, шаблоны, маршруты и модели не менялись, новых зависимостей нет.

1. **Порядок ветвей склонения (MINOR-3).** В `test_publication_banner_wordforms_match_server` (`storage/tests/test_td3_publication_banner.py`) пороги по-прежнему извлекаются из `sync.js`, а порядок ветвей закреплён по позициям найденных фрагментов: `mod100 >= 11 && mod100 <= 14` раньше `mod10 === 1`, `mod10 === 1` раньше `mod10 >= 2 && mod10 <= 4`. Проверка опирается на `re.search(...).start()`, а не на номера строк, поэтому устойчива к переформатированию; Python-исполнение правила идёт в том же порядке, что и исходник. Мутационная самопроверка: временная перестановка ветви `mod10 === 1` выше 11–14 в `sync.js` валит тест (`AssertionError` в `assertLess`), файл восстановлен через `git checkout -- static/js/sync.js` и в коммит не попал.
2. **Фильтр счётчика по открытому статусу (INFO).** `test_publication_banner_counts_only_open_blocking_rows` дополнительно проверяет регэкспом, что в одном условии `if` есть и `openStatuses.indexOf(row.dataset.status) !== -1`, и `row.dataset.blocking === '1'`. Удаление любой из двух проверок валит тест; обе мутации проверены временной правкой `sync.js`, файл восстановлен.
3. **Журнал и ссылки (MINOR-1/MINOR-2, 3.1–3.3).** В записи ТД-3 (ниже) два взаимоисключающих «Уточнено (Д3)» заменены одной явной пометкой «Замещено шагом fix/js-hygiene» с итоговой формулировкой: алиасы `mail` не дают риска устаревших данных, перегенерация выполнена в шаге (`--check` — OK). У исторической цифры «тестов в файле 34» (`3a63a85`) добавлено уточнение, что позже стало 38 (32 + 6), сама цифра не переписана. В `test_td3_publication_banner.py` устаревшая ссылка `static/js/sync.js:182` исправлена на фактическую `static/js/sync.js:219` (`#statusTabs`); других ссылок на строки `sync.js` в файле нет.
4. **Проверки.** `storage.tests.test_td3_js_critical` + `storage.tests.test_td3_publication_banner` + `storage.tests.test_w0_p6` — 57 OK (32 + 6 + 19), `manage.py check` — 0 issues, `python scripts/build_design_tokens.py --check` — OK; `--parallel 4` в песочнице даёт `WinError 5`, прогон последовательный. **Пуш не выполнялся** (пушит только владелец).

### 09.12.2026 — Шаг fix/js-hygiene: закрытие расхождений ТД-3 (JS, плашка публикации)

**Ветка `fix/js-hygiene`, коммит шага — `3a63a85`, журнальный коммит — `a9c6429`. Пуш не выполнялся** (пушит только владелец). База ветки — tip `test/js-critical` (`14f23e5`): локальный `main` (`e478b42`) не содержит коммитов ТД-3, поэтому «ТД-3 влит в main» на момент шага не подтверждено; взято фактическое содержимое ТД-3, `main` не менялся. Решение владельца (Р3): база от `test/js-critical` принята; порядок вливания — сначала ТД-3 в `main`, затем `fix/js-hygiene`; ребейз/squash ТД-3 запрещён. Поведение серверной логики A/B/C не менялось.

1. **Bypass-список service worker.** `static/js/sw-bypass-list.js` перегенерирован (`python scripts/build_design_tokens.py`): добавлены 9 префиксов из `mail/adapters/urls.py` — `/bulk/`, `/fetch/`, `/import/`, `/mailboxes/`, `/my-tasks/`, `/objects/`, `/outgoing/`, `/queue/`, `/tasks/`. `--check` — OK; файл руками не правился. Честная формулировка (правка по вердикту): эти префиксы — алиасы под-путей приложения, подключённого через `include('/mail/')`; в корневом URLConf их нет, запросы перекрываются `/mail/`, поэтому функционально они безвредны. Тест ТД-3 собирает ожидание из фактических маршрутов (`sod_core/urls.py` + URLConf приложений), а не из вывода генератора: дрейф списка валит это сравнение, ошибка генератора — отдельную проверку его исполнения.
2. **`sync.js`.** В клиентский набор `openStatuses` добавлен `DISCUSSION` — теперь он равен серверному `ACTIVE_ISSUE_STATUSES` (`issues/services.py` = `storage/domain/outcomes.py`). Логика `sw.js` и `pdf_viewer.js` не менялась.
3. **Плашка `#publicationBlockedBanner` — гибрид.** Начальное состояние рендерит сервер: `approval_outcome` C → плашка видима, A/B → `d-none`; число — открытые замечания с `is_blocking`, считает сервисная функция `open_blocking_issues_count()` рядом с `approval_outcome` (`storage/domain/outcomes.py`, реэкспорт в `issues/services.py` и `storage/domain/services/__init__.py`), вьюха только вызывает её. Текст — «Публикация заблокирована: N блокирующих замечаний»; словоформа — серверный `ru_plural` (фильтр `plural_ru`, 1/2/5), JS обновляет и число, и словоформу тем же правилом. В `.issue-row` добавлен `data-blocking`; `refreshPublicationBanner` в `sync.js` считает строки с открытым статусом и `data-blocking="1"`, обновляет `[data-open-issues-count]`, `[data-open-issues-phrase]` и `d-none`. **Семантика переопределения (Р1):** счётчик открытых блокирующих считается всегда, но при активном переопределении ГИПа (итог B) плашка не раскрывается ни при каком числе; признак — `data-outcome-override` в разметке, его читает `sync.js`. Анониму по share-ссылке плашка и счётчик не отдаются (Р2). Ограничение уточнено: строки списка не исчезают из DOM — фильтры панели только скрывают их (`display:none`), пагинации и свёрнутых зон у списка нет, поэтому живое число не занижается и совпадает с серверным начальным.
4. **Тесты.** `storage/tests/test_td3_js_critical.py` — 38 тестов (после финальной доработки: 32 в `test_td3_js_critical.py` + 6 в `test_td3_publication_banner.py`, общие хелперы — `storage/tests/js_source_helpers.py`; ни один тест не удалён): `KNOWN_OPEN_STATUS_DIVERGENCES` и `KNOWN_MISSING_DOM_IDS` оставлены пустыми (механизм без записей; любое новое расхождение валит тест), добавлены проверки плашки (учёт override в видимости, совпадение `data-outcome-override` с шаблоном, согласованность словоформ и правила `ruPlural`), bypass-список сверяется с фактическими маршрутами URLConf. В `storage/tests/test_w0_p6.py` — 7 серверных тестов плашки: A/B скрыты, переопределение ГИПа (B) скрыто с признаком override и счётчиком, C видима с числом открытых блокирующих, словоформы 1/2/5, плашка не рендерится в `public_view`, `data-blocking` соответствует флагу (якорь — data-атрибуты, без class-атрибута). Прогоны: `test_td3_js_critical` + `test_td3_publication_banner` — 38 OK; с `test_w0_p6` — 57 OK; затронутые документные/задачные модули (`test_w1_open_set`, `test_w7_suitability`, `test_w7_correction_upload`, `test_design_tasks_views`, `test_sprint5`) — 143 OK; `manage.py check` — 0 issues; `scripts/build_design_tokens.py --check` — OK. `--parallel 4` дал `WinError 5` — прогоны выполнены последовательно.

**Правки по вердикту аудитора — отдельный коммит от `a9c6429` (09.12.2026, хеш — `ec49f80`).** Закрыты: Р1 — учёт активного переопределения при вычислении видимости плашки (`data-outcome-override` в шаблоне + условие `overrideActive || openCount === 0` в `sync.js`; сервер и JS согласованы: плашка видима только при итоге C); Р2 — `public_view` не получает плашку и счётчик (политика share-ссылки, закреплено тестом); Р3 — база ветки от `test/js-critical` и порядок вливания ТД-3 → `fix/js-hygiene` без ребейза/squash ТД-3 (записано выше). Словоформы счётчика «1 блокирующее замечание / 2 блокирующих замечания / 5 блокирующих замечаний» на сервере (`plural_ru`/`ru_plural`) и в JS (`ruPlural` в `sync.js`, живое обновление); `?v=` у `sync.js` поднят до `20261209-jsh1` (единственное подключение — `document_detail.html`). `sw-bypass-list.js` версии `?v=` не требует: его байты входят в `CACHE_NAME` через `_cache_version` (`storage/adapters/views/navigation.py:129-157`), подтверждено без правок. Удалена мёртвая inline-ветка в `runWorkflowAction` (`btn.dataset.blocked` не выставлялся ни в одном шаблоне) вместе с осиротевшими `showBlockedToast`/`openIssuesPhrase`; устаревший комментарий «плашка встроена в кнопку» переписан по факту. Тест-якорь строки замечания в `test_w0_p6.py` переведён на `id`/`data-issue-id`/`data-blocking` без привязки к class-атрибуту и порядку атрибутов; поведение (несоответствие `data-blocking` валит тест) сохранено. Мутационная самопроверка: удаление учёта override и дрейф bypass-списка валят соответствующие тесты. **Пуш не выполнялся** (пушит только владелец).

**Финальная доработка по второму вердикту аудитора — отдельный коммит `b19156b` от `ec49f80` (09.12.2026).** Решения владельца: Д1 — тест-файл разбит по лимиту 800 строк (AGENTS.md 1.4): `test_td3_js_critical.py` 978 → 663 (32 теста), новый `test_td3_publication_banner.py` — 272 (6 тестов: плашка, override, словоформы, live-порядок обновления, селекторы `sync.js`), общие хелперы — новый не тестовый `storage/tests/js_source_helpers.py` 187; суммарно 38 тестов, ни один не удалён и не ослаблен, `test_w0_p6.py` (553) не менялся. Д3 — контракт bypass строгий: артефакт обязан содержать все первые сегменты URLConf приложений, 9 алиасов `mail` обязательны; их семантическая чистка — осознанное решение владельца с правкой теста `test_bypass_list_covers_urlconf_without_gaps`, а не случайное падение (зафиксировано в докстринге теста). Д4 — склонение остаётся с двумя источниками правды (серверный `ru_plural`/фильтр `plural_ru` и JS-`ruPlural`), согласованность закреплена матрицей 1/2/5/11/12/14/21 в `test_publication_banner_wordforms_match_server`: правило JS извлекается из исходника по порогам 11–14 / 1 / 2–4 и исполняется в Python, сервер проверяется через `ru_plural` и `plural_ru`; расхождений не найдено. Прогоны: `test_td3_js_critical` + `test_td3_publication_banner` + `test_w0_p6` — 57 OK (38 + 19), `manage.py check` — 0 issues, `build_design_tokens.py --check` — OK; `--parallel 4` — `WinError 5`, прогон последовательный. **Пуш не выполнялся** (пушит только владелец).

### 09.12.2026 — Шаг ТД-3: контрактные тесты критичного JS (`pdf_viewer.js`, `sync.js`, `sw.js`), 33 теста

**Поведение не менялось: добавлены только тесты и документация.** Новый файл `storage/tests/test_td3_js_critical.py` (33 теста) читает `static/js/*` как текст: механизма исполнения JS в проекте нет (stdlib + Django, без Node/сборщиков), поэтому закреплены извлекаемые из исходника инварианты, а не дословные строки. Файлы `static/js/*` не правились, существующие тесты не менялись и не ослаблялись. **Отклонение от плана:** §11.1 предписывает ветку `refactor/tech-debt-wave`; по прямому указанию владельца работа выполнена в ветке `test/js-critical` от `main` = `e478b42`; коммит шага — `a026805`. **Пуш не выполнялся** (пушит только владелец).

1. **Service worker (`sw.js`, `sw-bypass-list.js`, 10 тестов).** Bypass-список проверяется как данные: непустой, без дублей, отсортирован, каждый элемент — строка вида `/prefix/`, покрывает критичные префиксы, не содержит мёртвых префиксов относительно корневого URLConf (источник — `scripts/build_design_tokens.py::render_sw_bypass`). `sw.js` обязан подключать общий список через `importScripts` и брать `BYPASS_PREFIXES` из `self.SOD_SW_BYPASS`, фолбэк-массив — подмножество сгенерированного списка (кроме намеренно исключённой админки `/admin/`); список входит в `PRECACHE_URLS`; динамика включает query-строки. Плюс серверный тест `GET /sw.js`: 200, `application/javascript`, `Service-Worker-Allowed: /`, маркер `__CACHE_VERSION__` заменён 10-символьным хешем. Без браузера закреплены проверяемые ветки lifecycle: не-GET запрос (`sw.js:100`) и запрос чужого origin (`sw.js:104`) выходят из обработчика до кэш-веток, а на `activate` (`sw.js:80-96`) удаляются все кэши, кроме текущего `CACHE_NAME` (защита от регресса утечки кэшей, волна 3). Условия берутся как смысловые ветвления: удаление/инверсия валит тест, но запись чувствительна к формату — guard'ы `fetch` ожидают `{` в той же строке, а фильтр кэшей и `.map(function (key) {` проверяются литерально, поэтому при рефакторинге формата тест обновляется вместе с кодом.

2. **`pdf_viewer.js` (12 тестов).** Лестница `ZOOM_OPTIONS` (строго возрастающая) сверена с `#zoomSelect` шаблона (`значение/100`), границы clamp в `setZoom` равны первому/последнему элементу лестницы, допуск шага зума (`0.001`) меньше половины минимального шага — одно нажатие двигает ровно на одно значение; вписывание (`fitWidth`/`fitPage`) — отношение размеров вьюпорта с защитой `!pdfDocument || comparison.active` и алиасом `fitToPage`; clamp номера страницы в `renderPage`/`updatePageControls` совпадает с `min="1"` поля ввода и ограничен `numPages`; границы `prevPage`/`nextPage` (включая ветку сравнения); `goToPage` возвращает thenable (это использует `sync.js`); геттеры текущей страницы читают живое состояние; поворот нормирован `% 360` по белому списку `[0, 90, 180, 270]`. Guard `if (!pdfDocument)` в `renderPage` (`pdf_viewer.js:1000`) и фолбэк общего числа страниц `pdfDocument ? pdfDocument.numPages : 1` в `updatePageControls` (`:984`) закреплены отдельным тестом: без документа функция выходит, не читая `numPages` и не меняя `currentPage`, а общее число страниц равно `1` — исключения и невалидного номера (0/NaN) нет.

3. **`sync.js` (11 тестов).** Смена статуса: URL `/issues/<id>/status/`, тело `{status}`, JSON/CSRF-заголовки, успех определяется только `response.ok` (тело не читается — переименование ключей успеха клиент не ломает), ошибка читается из `data.error`. Комментарий: селектор формы и парсер `issues/(\d+)/comment/` принимают реальный URL `issues:add_comment`, заголовки XHR/CSRF, тело не парсится. Навигация `selectIssue` сверена с контрактом вьювера (`goToPage`/`getCurrentPage`/`focusIssue`, обработка промиса). Событие `issue:status-changed` — набор ключей `detail` (`id`, `status`) совпадает с читателем в `pdf_viewer.js`; порядок обработки статуса: строка → счётчики → событие → баннер. Опциональные хуки `updateIssueCounters`/`statusGroup`/`openIssueCard`/`showIssueList` существуют в `document_detail.html`; CSS-переменные `--status-<ключ>`, `-bg`, `-on` есть в `tokens.css` для всех `Issue.STATUS_CHOICES` (включая `CANCELLED` → `--status-cancelled`). Список открытых статусов сверен строго: клиентский `openStatuses` (`sync.js:133`) равен серверному `ACTIVE_ISSUE_STATUSES` (`issues/services.py:38` = `storage/domain/outcomes.py:12`) на момент шага — за вычетом единственного явно названного известного расхождения `DISCUSSION` (закрыто шагом fix/js-hygiene: сейчас наборы равны) — удаление или добавление статуса с любой стороны валит тест. ID, которые `sync.js` ищет в DOM, сверены с разметкой всех шаблонов; на момент шага единственное известное отсутствие — `#publicationBlockedBanner` (`sync.js:129`; закрыто шагом fix/js-hygiene, `refreshPublicationBanner` активна). Стыковка с бэкендом — 1 тест: комментарий отвечает редиректом, а не JSON; приём JSON-тела смены статуса уже закреплён `test_json_contracts.IssueStatusContractTests` и здесь не дублируется (дубль удалён по вердикту аудитора).

4. **Найденные расхождения (решение за Координатором, код не менялся).** (а) `static/js/sw-bypass-list.js` отстаёт от URLConf: `python scripts/build_design_tokens.py --check` на базе `e478b42` падает; в артефакте нет 9 динамических префиксов — `/bulk/`, `/fetch/`, `/import/`, `/mailboxes/`, `/my-tasks/`, `/objects/`, `/outgoing/`, `/queue/`, `/tasks/` (мёртвых префиксов нет). **Замещено шагом `fix/js-hygiene` (Д3), итоговая формулировка:** исходная фраза «мёртвых префиксов нет» неточна — это не мёртвые маршруты, а алиасы под-путей приложения `mail`; в корневом URLConf их нет, запросы перекрываются `/mail/`. Реального риска устаревших данных нет: алиасы перекрываются префиксом `/mail/`, запросы идут сетевым путём, а не из кэша сервис-воркера. В артефакте они остаются по строгому контракту bypass; их семантическая чистка — только осознанным решением владельца. Перегенерация выполнена в шаге `fix/js-hygiene` (`python scripts/build_design_tokens.py`): 9 префиксов добавлены, `--check` — OK. (б) `refreshPublicationBanner` в `sync.js` ищет `#publicationBlockedBanner`, которого нет ни в одном шаблоне — ветка неактивна; её список открытых статусов (`NEW`/`IN_PROGRESS`/`REJECTED`) не включает `DISCUSSION`, который сервер (`ACTIVE_ISSUE_STATUSES`) считает открытым. Оба расхождения закреплены тестами с явными множествами известных расхождений (`KNOWN_MISSING_DOM_IDS`, `KNOWN_OPEN_STATUS_DIVERGENCES`): исправление требует удалить запись из множества, иначе тест продолжит закреплять дефект; новое расхождение валит тест. Оба закрыты шагом fix/js-hygiene (см. запись выше).

5. **Остаток, не проверяемый без браузера (причина — нужен DOM/JS-рантайм).** DOM/canvas-рендеринг листа, `IntersectionObserver`, мини-карта, сравнение версий (наложение/слайдер), drag слайдера, `devicePixelRatio`-масштабирование, фактическое исполнение lifecycle service worker (установка/активация/перехват запросов, офлайн-кэш — статические ветки `fetch`/`activate` закреплены, исполнение нет), реальные `fetch`/`localStorage`, поведение горячих клавиш. Новый тестовый раннер и зависимости не добавлялись.

6. **Прогоны.** Точечно `storage.tests.test_td3_js_critical` — 33 теста, OK; затронутые модули `test_json_contracts` + `test_sprint8` — 43 теста, OK. Флаг `--parallel 4` в песочнице падает на `PermissionError: [WinError 5]` (известное ограничение окружения), прогоны последовательные.

**Правки по вердикту аудитора — отдельный коммит `2c1459a` от `a026805` (09.12.2026).** Хеши записи: `a026805` — коммит шага, `2c1459a` — правки по вердикту аудитора. Тестов 29 → 33: удалён дубль приёма JSON-тела смены статуса (его держит `test_json_contracts.IssueStatusContractTests.test_success_shape`), ужесточена сверка открытых статусов (`sync.js:133` против `issues/services.py:38`/`storage/domain/outcomes.py:12` с единственным известным расхождением `DISCUSSION`), добавлена сверка ID из `sync.js` с шаблонами (известное отсутствие `#publicationBlockedBanner`, `sync.js:129`), закреплены ветки `sw.js` (не-GET `:100`, чужой origin `:104`, очистка кэшей на `activate` `:80-96`) и guard/фолбэк страниц `pdf_viewer.js` (`:1000`, `:984`). Мутационная самопроверка: удаление/инверсия каждого из условий валит соответствующий тест (10/10). **Пуш не выполнялся** (пушит только владелец).

**Финальные уточнения докстрингов по вердикту аудитора (MINOR-1, MINOR-2) — отдельный последний коммит ветки `test/js-critical`.** Докстринги прямо оговаривают границы сверки ID (только статические одинарные `getElementById`; классовые селекторы, `querySelector('#...')` и двойные кавычки/шаблонные строки/конкатенация вне сверки — новый отсутствующий ID в этих формах тест не поймает, нужна ручная сверка с шаблонами) и чувствительность к формату (guard `if (!pdfDocument) {\s*return;\s*}`, фолбэк `const total = pdfDocument ? pdfDocument.numPages : 1;` и `.map(function (key) {` проверяются литерально: при рефакторинге формата тест обновляется вместе с кодом, смысл проверки не ослабляется). Ассерты, регэкспы и набор тестов не менялись. **Пуш не выполнялся** (пушит только владелец).

**Догоняющий шаг fix/js-hygiene (09.12.2026, `3a63a85`)** закрыл оба расхождения: bypass-список перегенерирован (9 префиксов `mail`), `#publicationBlockedBanner` отрендерена сервером и обновляется `sync.js`, `DISCUSSION` добавлен в клиентский набор открытых; `KNOWN_*` множества пусты, тестов в файле 34 (позже, после разбиения и финальной доработки, стало 38: 32 + 6; см. запись выше). Подробности — в записи выше.

### 09.12.2026 — Шаг ТД-2: контрактные тесты JSON-ответов `storage`/`issues` (17 эндпоинтов, 31 тест)

**Поведение не менялось: добавлены только контрактные тесты и документация.** Контракт закреплён для 17 эндпоинтов из 20 JSON-способных (все, что читает `static/js/`), найденных в `storage`/`issues`: точный набор ключей верхнего уровня, типы значений, формат ошибки и код. Код эндпоинтов, маршруты, сериализация и модели не правились, существующие тесты не удалялись и не менялись. **Отклонение от плана:** §11.1 (строка 663 и далее) предписывает ветку `refactor/tech-debt-wave`; по прямому указанию владельца работа выполнена в ветке `test/json-contracts` от `main` = `ab53098`.

1. **Инвентаризация.** `grep JsonResponse` по `storage/adapters/views/*.py` и `issues/views.py` — 75 точек возврата `JsonResponse(` (в плане §11.1 указано 77 — цифра устарела, зафиксировано в `docs/JSON_CONTRACTS.md`), 20 представлений с JSON-ответом. Потребители — `static/js/app.js`, `feedback.js`, `notifications.js`, `palette.js`, `pdf_viewer.js`, `sync.js` и inline-JS `document_detail.html`; сводная таблица «эндпоинт → ключи → потребитель» — `docs/JSON_CONTRACTS.md` (раздел 2, включая вложенные `actions[]`, `issue`, `palette`-элементы).

2. **Тесты.** Новый файл `storage/tests/test_json_contracts.py` (31 тест): `assert_json` сверяет код, `application/json` и ТОЧНОЕ множество ключей верхнего уровня; отдельные тесты — форматы ошибок и коды. Не зависят от порядка ключей и данных. Покрыты: upload-ajax, move документа/папки, reorder папок, share link/revoke, delete документа, workflow зон и internal-status, palette, feedback submit/status, issue create/status/answer/delete, notification mark-read. Не закреплены (нет потребителя в JS): `folders/suggest`, `tasks/dashboard/api` (внешний ГИП-Ассистент), `issues/blocking`.

3. **Найденные расхождения (решение за Координатором, код не менялся).** (а) `POST /projects/<id>/upload-ajax/`: `app.js:510` читает запасной ключ `data.document_id`, которого в JSON нет — работает только заголовок `X-Document-Id`; сторона — JS ожидает ключ, отсутствующий в ответе. (б) Единого конверта ошибок нет: три формы — `{status,error}` (share revoke, move документа/папки, workflow/internal-status, delete документа, reorder папок, issue create), `{error}` (share-link, upload, issue status/answer/delete/blocking), `{ok,errors}` (feedback) — кандидат в ТД-5. (в) `issue_answer`/`issue_delete`: потребители `pdf_viewer.js:1291,2327` привязаны к `#issueDetails`, которого нет в `document_detail.html` (известный дефект из `docs/ISSUE_PIN_HIGHLIGHT_PLAN.md`) — контракт ответов верный, но ветка UI неактивна. (г) `palette` и `notifications/read` не имеют JSON-ветки ошибки (redirect/HTML 404) — для авторизованного UI регрессии нет. (д) Три эндпоинта без потребителя в `static/js/` — см. п. 2.

4. **Docs-sync.** Новый `docs/JSON_CONTRACTS.md` (инвентаризация, закреплённые эндпоинты, раздел «Найденные расхождения»). `docs/ARCHITECTURE.md` 1.19 → 1.20: запись 1.20 в реестре версий; ярлык разбиения `storage/adapters/views.py` исправлен с «шаг ТД-2» на «шаг ТД-1б» — в строке 5 (запись 1.19) и в дереве §2.1 (строка 54); других смысловых правок нет.

5. **Проверки.** `manage.py test storage.tests.test_json_contracts --verbosity=2` — 31/31 OK; `manage.py check` — 0 issues. Прогон затронутых приложений `manage.py test storage issues --parallel 4 --verbosity=1` в песочнице падает до старта тестов: `PermissionError: [WinError 5]` на каналах `multiprocessing`. Последовательный прогон без `--parallel` выполнялся ~55 минут и остановлен по лимиту сессии без итоговой строки: в выводе — известное ограничение песочницы (тот же класс, что в записи ТД-1б) — `PermissionError: [WinError 5]` на `os.makedirs` во временном `MEDIA_ROOT` у тестов, пишущих файлы; падений, связанных с контрактными тестами, не было. Полный suite локально не запускался — эталон зелёности: CI после пуша владельцем.

6. **Ветка/коммит.** `test/json-contracts` от `main` = `ab53098`; хеш коммита шага — `9bea13c`. **Пуш не выполнялся** (пушит только владелец).

**Правки по вердикту аудитора — отдельный коммит `b73e5e2` (09.12.2026).** Хеши записи: `9bea13c` — коммит шага, `b73e5e2` — правки по вердикту аудитора, суть: разбивка 54/21 (`JsonResponse` в `storage`/`issues`), конверт `issue_status`, покрытие негативных тестов, хеш и дата в журнале. Финальные правки по вердикту — см. следующий коммит ветки (его хеш — в отчёте Координатору). **Пуш не выполнялся** (пушит только владелец).

### 09.12.2026 — Синхронизация документации после разбиения `storage/adapters/views.py` на пакет (ARCHITECTURE 1.18 → 1.19)

**Документация догнала пакет `storage/adapters/views/`: §2.1 ARCHITECTURE больше не показывает одиночный `views.py`, реестр версий пополнен записью 1.19.** Шаг разбиения — `ac9d8df` (в журнале записан выше как ТД-2; в задании владельца тот же коммит назван ТД-1б). Правка только документационная: код, маршруты и шаблоны не трогались, вызывающие файлы не менялись — публичный API пакета сохранён реэкспортом 136 имён в `__init__.py`.

1. **ARCHITECTURE 1.19.** §2.1 — строка `│   │   ├── views.py` заменена поддеревом пакета `views/` в оформлении пакета `storage/domain/services/` (соседние `local_storage.py`, `tables.py`, `filters.py`, `templates/` сохранены): `__init__.py` (реэкспорт 136 имён, «вызывающие файлы не менялись») и 16 тематических модулей по темам — `common`, `projects`/`project_context`/`projects_admin`, `tasks`/`task_actions`/`task_dashboard`/`tasks_matrix`, `rfi`, `documents`/`documents_detail`/`uploads`, `change_permissions`, `navigation`, `mail`, `dashboard`. В реестре версий — запись 1.19; дата документа — 09.12.2026.
2. **Формулировка объёма пакета.** Единая: «пакет из 16 тематических модулей + `__init__.py` (17 файлов)» — фактический состав каталога `storage/adapters/views/`; число «17 модулей» из задания владельца не тиражируется (тематических модулей 16, семнадцатый файл — реэкспорт). Предел 800 строк соблюдён: максимум — `project_context.py`, 703 строки.
3. **Проверка.** `grep -n "views.py" docs/ARCHITECTURE.md` — одиночного `adapters/views.py` в §2.1 нет; остатки — исторические упоминания в реестре версий/reestr-абзацах и дерево приложения `mail/` (`views.py / urls.py / filters.py`). `git status` чист.
4. **Пуш не выполнялся** — коммит в ветке `refactor/split-views`; хеш коммита шага — в отчёте (фиксируется пушем/аудитом).

### 09.12.2026 — Волна техдолга, ТД-2: `storage/adapters/views.py` (6405 строк) разбит на пакет `storage/adapters/views/` из 16 модулей

**Второй god-файл разобран на тематические модули; поведение, маршруты и публичный API прежнего модуля не менялись, ни один вызывающий файл не правился.** Разбиение механическое: тела функций и классов перенесены как есть, шапки импортов пересобраны по фактическим ссылкам, добавлен пакетный `__init__.py` с реэкспортом 136 имён прежнего модуля. Ветка `refactor/split-views` от `main` = `dcfb8a3`; хеш коммита шага — в отчёте.

1. **Состав пакета (строк, назначение).** `common.py` 378 — константы представлений (колонки, фильтры, бейджи, матрица), хлебные крошки, недавние документы; `projects.py` 371 — реестр проектов и `ProjectDetailView`; `project_context.py` 703 — миксин `_ProjectContextMixin` с методами вкладок карточки проекта («Матрица», «Задания», «Замечания»); `tasks.py` 577 — создание/выдача заданий, карточка, `_DesignTaskCardMixin`, бейджи внимания; `task_dashboard.py` 364 — дашборд ГИПа, экспорт и API сводки; `tasks_matrix.py` 456 — матрица заданий и выгрузка XLSX/PDF; `rfi.py` 242 — запросы информации; `task_actions.py` 241 — POST-действия карточки задания (статус, вложения, чек-лист); `projects_admin.py` 566 — заказчики, разделы, папки, архив/удаление/восстановление проекта; `documents.py` 599 — ссылки, перемещение, workflow, удаление, корзина, массовые действия, роли участников; `navigation.py` 234 — палитра, поиск, офлайн, service worker; `documents_detail.py` 624 — карточка документа, замечания-копии, шифр; `change_permissions.py` 444 — РВИ (реестр, карточка, утверждение, печать, таблица изменений); `uploads.py` 345 — AJAX-загрузка, скачивание, PDF с замечаниями, ведомость; `mail.py` 53 — заглушка импорта почты; `dashboard.py` 602 — дашборд, участники, обратная связь. Ни один файл пакета не превышает 800 строк (максимум — `project_context.py`, 703).

2. **Совместимость импортов.** `storage.adapters.views` остался валидным путём импорта: `__init__.py` реэкспортирует все 136 имён-определений прежнего модуля (включая приватные `_issue_payload`, `_zip_documents`, `_matrix_export_pdf`, `_folder_suggestion` и константы `FEEDBACK_STATUS_BADGE`, `_RFI_OPEN_STATUSES`); `hasattr`-сверка по списку из `git show dcfb8a3:storage/adapters/views.py` — 0 пропущенных. Все 79 ссылок `views.X` в `storage/adapters/urls.py` резолвятся (79 маршрутов), `issues/views.py::_issue_payload` импортируется без правок; правок вызывающих файлов не потребовалось, `urls.py` не менялся.

3. **`ProjectDetailView` (903 строки) и предел 800.** Методы вкладок (`get_context_data`, `_get_matrix_context`, `_get_tasks_context`, `_get_issues_context`) вынесены в миксин `_ProjectContextMixin` (`project_context.py`), класс наследуется от него первым после `LoginRequiredMixin`. Это единственная структурная правка: AST-сверка 18 методов — все тела идентичны исходнику, отличаются только `bases` класса.

4. **Два определения `DocumentCopyIssueCreateView`** (исходник :4937 и :5012). Оба перенесены в один модуль `documents_detail.py` (строки 454 и 529), порядок сохранён, поэтому итоговое связывание имени — второе определение, как и в прежнем модуле; реэкспорт берёт имя из этого же модуля, приоритет воспроизведён без перестановок.

5. **`MAX_UPLOAD_SIZE` и мок-патч.** Имя реэкспортировано из пакета (`views.MAX_UPLOAD_SIZE`), а проверка размера во вьюхе карточки задания читает лимит в момент проверки через `_max_upload_size()` (`task_actions.py`) из пакета `storage.adapters.views` — по образцу ТД-1. Поэтому мок-патч `storage.adapters.views.MAX_UPLOAD_SIZE` в `storage/tests/test_design_tasks_views.py` продолжает действовать; единственное отличие AST у `TaskAttachmentActionView` — `_validate_upload_file` (чтение лимита через helper).

6. **Проверки и прогоны.** `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes; AST-сверка 136 определений: отличий два, оба намеренные (bases `ProjectDetailView` и helper лимита). Прогоны последовательные (`--parallel 4` в песочнице падает `PermissionError: [WinError 5]` на каналах `multiprocessing`): `storage.tests.test_design_tasks_views` — 87/87 OK (525 с, включая тест мок-патча `MAX_UPLOAD_SIZE`); `storage.tests.test_gui` — 43/43 OK; `storage.tests.test_sections_sync` — 13/13 OK; `storage.tests.test_views` — 46 тестов, 25 ошибок; `storage.tests.test_t9_ui` — 6 тестов, 3 ошибки; `issues.tests.test_issues` — 38 тестов, 38 ошибок. Все ошибки — `PermissionError: [WinError 5]` на `os.makedirs` в каталоге `tempfile.mkdtemp()` (тесты переопределяют `MEDIA_ROOT` на временный каталог), то есть ограничение песочницы, а не разбиения: тот же сырой `os.makedirs` в свежем `mkdtemp()` падает без участия кода проекта; класс ошибки совпадает с записью ТД-1. Локальный результат не выдаётся за полный suite.

7. **Остаток.** `--parallel 4` в песочнице недоступен (WinError 5); полный suite — в CI после пуша владельца. Документация помимо этой записи не правилась (в объёме шага по заданию владельца — только пакет, `PROGRESS.md`); дерево `docs/ARCHITECTURE.md` §2.1 по-прежнему показывает `adapters/views.py` одной строкой — синхронизация остаётся за следующим шагом. Пуш не выполнялся.

**Дополнение (09.12.2026):** синхронизация выполнена — структура пакета зафиксирована в ARCHITECTURE 1.19, см. запись ниже.

### 08.12.2026 — Самопроверка диапазона `f5afbd6..af61088`: §10 ARCHITECTURE синхронизирован с фактическим контуром К10; тесты конвертаций P-3

**Закрыты MAJOR (ARCHITECTURE §10 застрял на этапе P-1) и группа MINOR: §10 приведён к факту кода почтового контура, §6.2 дополнен до полного перечня маршрутов шлюза, роль `pdo` внесена в §3.2, источниковый ассерт теста окружения заменён поведенческой проверкой, добавлены тесты неизменности файлов письма при регистрации документа и инварианта «один факт — один уведомитель» при конвертации.**

1. **ARCHITECTURE 1.17 → 1.18.** §3.2 — роль `pdo` («Инженер ПДО», миграция `storage.0053_alter_userprofile_role`) в `UserProfile.role` и её права (категория/«спам», конвертации, ручной сбор, чтение документов из писем своей компании). §6.2 — 7 маршрутов шлюза: добавлены `GET /api/v1/projects/{code}/tasks/` и `GET /api/v1/projects/{code}/rfis/` (scope `tasks:read`, состав ответов и фильтры — по `external_api/urls.py`, `views.py`, `serializers.py`). §10 переписан по факту `mail/domain/models.py` (10 моделей, включая Mailbox, MailTask, EmailCategory), `mail/domain/services.py` (MAIL_PDO_ROLES, конвертации P-3), `mail/adapters/imap_smtp.py`/`imap_mailbox.py` (P-2/P-7б): P-2 и P-3 описаны как реализованные, формулировки «заглушки 501» и «сознательно отложено» для них убраны; §10.7 переписан под фактический объём и только действительно отложенные работы (P-4, P-6, per-folder watermark). В реестре версий — запись 1.18.
2. **Журнал: конкретные хеши и цепочка версий.** В записях ТД-1 и В0.3-fix отсылки «хеш — в отчёте» заменены конкретными хешами: журнальная фиксация мержей — `3aaac24`, ссылки AGENTS.md 1.4 в документах — `af61088` (плюс коммиты шагов: ТД-1 — `5e86959`/`8c7146e`/`b46c298`/`01cfa60`, В0.3-fix — `4f3d652`, мерж `521da58`). Цепочка версий ARCHITECTURE приведена к факту: 1.14 → 1.15 (ТД-1) → 1.16 (мерж ТД-1) → 1.17 (мерж В0.3-fix) → 1.18 (эта синхронизация); противоречие «1.14 → 1.15» в записи В0.3-fix устранено.
3. **Тесты.** `sod_core/tests/test_env_settings.py` — источниковый ассерт (чтение текста `settings.py`) заменён поведенческой проверкой: модуль настроек загружается отдельным экземпляром под управляемым окружением и вычисляет `SECURE_SSL_REDIRECT`/`SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` из env (нейтрализация — только у раннера). Новые тесты `mail/tests/`: `test_conversion_invariants.py` — регистрация документа из письма не изменяет байты, SHA-256, имена и число файлов исходных вложений; `test_conversion_notifications.py` — конвертация письма сама уведомлений не создаёт, «выдано задание» уведомляется один раз сервисом задания, повторная выдача отклоняется.
4. **INFO-остаток (осознанно отложено).** 800 строк вне пакета (`storage/adapters/views.py` и др.), CI Python 3.12 vs заявленный 3.14.7 — осознанно отложено.
5. **Статус пуша.** Пуш — не выполнялся: два коммита шага — `d423737` (документация: §10/§6.2 ARCHITECTURE 1.18) и `96fb54d` (тесты: поведенческая проверка secure-флагов + инварианты конвертаций P-3) — только в локальный main, origin не затрагивался.


### 08.12.2026 — Мерж ТД-1 в main: пакет `storage/domain/services/` (21 модуль, ≤800 строк) вместе с пакетом документации ред. 4

**Мерж-коммит `6da12d8` (родители `f5afbd6` + `01cfa60`), диапазон `f5afbd6..6da12d8`: в локальный main влита ветка `refactor/tech-debt-wave` — шаг ТД-1 и пакет документации ред. 4.** Масштаб мержа — 217 файлов, +52496/−8641 (включая миграцию `0053_alter_userprofile_role.py`).

1. **Состав.** Разбиение `storage/domain/services.py` (8213 строк) на пакет `storage/domain/services/` — 21 тематический модуль, ни один файл пакета не превышает 800 строк, публичный API прежнего модуля сохранён реэкспортом в `__init__.py` (запись «Волна техдолга, ТД-1» ниже по журналу). Плюс пакет документации ред. 4 (ТЗ 4.0, MASTER_SPEC 4.0, заглушка `docs/MASTER_SPEC_4.0_GIP.md`, `docs/SPINE_CONTRACTS_K1_K5.md`, Отчёт 4.0) и линия `p2` до `eaea17a` (журнальная запись пакета документации ред. 4).
2. **В main пришла линия `p2` по `eaea17a`, а не только ТД-1; main опережает приёмочный аудит К10** — аудит почтового контура по линии `p2` на момент мержа не завершён. Мерж выполнен агентом; конфликты `docs/ARCHITECTURE.md` и `docs/PROGRESS.md` разрешены агентом.
3. **Статус пуша.** Пуш — не выполнялся: коммит и мерж только в локальном main, origin не затрагивался.

### 08.12.2026 — Мерж В0.3-fix в main: fail-closed `DJANGO_SECRET_KEY`, `env_bool('')` → default, legacy-семантика сборщика P-2 в ARCHITECTURE §10.4

**Мерж-коммит `521da58` (родители `6da12d8` + `4f3d652`): в локальный main влита ветка `fix/wave0-minor` — закрытие четырёх MINOR приёмочного аудита волны 0.** Состав — 4 файла, +135/−21.

1. **Состав.** `docs/ARCHITECTURE.md` 1.16 → 1.17: в §10.4 принесена legacy-семантика сборщика P-2 (полная сверка `UID 1:*` после смены UIDVALIDITY, сброс watermark в `'0'` при пустой выдаче, `IMAP SEARCH SINCE` только у поллера P-7в); в §11 — отказ на ключ с префиксом `django-insecure-*` и на длину короче 32 символов, пустая переменная у `env_bool` = значение по умолчанию. `sod_core/env.py` — те же отказы и семантика `env_bool`. `sod_core/tests/test_env_settings.py` — тесты `SecretKeyResolutionTests` и разбора `env_bool`. `docs/PROGRESS.md` — запись шага В0.3-fix с хешами и статусом пуша.
2. **Прогон и проверка.** `manage.py test sod_core.tests.test_env_settings` — 25/25 OK; прогон последовательный: `--parallel` в песочнице недоступен (`PermissionError [WinError 5]` на каналах multiprocessing). `manage.py check` — 0 issues.
3. **Статус пуша.** Пуш — не выполнялся: коммит и мерж только в локальном main, origin не затрагивался.

### 08.12.2026 — Волна техдолга, ТД-1: `storage/domain/services.py` (8213 строк) разбит на пакет `storage/domain/services/` из 21 модуля

**«Божественный файл» ядра разобран на тематические модули; поведение продукта не менялось, публичный API прежнего модуля сохранён реэкспортом в `__init__.py`, ни один вызывающий файл не правился.** Разбиение механическое: тела функций перенесены без изменения логики, кроме двух намеренных правок (`logger` и `_max_upload_size()`, см. п. 2 и абзац ниже), шапки импортов пересобраны по фактическим ссылкам, добавлен пакетный `__init__.py` (461 строка; после правок по вердикту проверки — 433) с реэкспортом 291 имени прежнего модуля.

**Единственное функциональное отклонение от механического переноса.** Приватная `_max_upload_size()` в `storage/domain/services/documents.py` читает лимит из пакета `storage.domain.services` в момент проверки, а не из константы подмодуля. Причина — сохранить действующий мок-патч `storage.domain.services.MAX_UPLOAD_SIZE` в `storage/tests/test_sprint5.py`: без этой правки перенос проверки в подмодуль отвязал бы патч от неё. Поведение продукта не изменилось.

1. **Состав пакета (строк, назначение).** `common.py` 210 (после правок по вердикту — 203) — константы, этапы/зоны, строка документа; `access.py` 410 — доступ, компании, участники проектов; `permissions.py` 243 — права записи и чтения; `project_views.py` 415 — сохранённые виды и реестр проекта; `folders.py` 470 — папки, дерево, шифры; `project_structure.py` 413 — шаблонная структура проекта; `projects.py` 436 — проекты, разделы, заказчики; `document_move.py` 233 — перемещение и ChangeSet; `trash.py` 287 — корзина и публичные ссылки; `workflow.py` 782 — переходы этапов ISO 19650 и FSM статусов; `documents.py` 658 — `upload_document()`, версии, поиск, ведомость; `issues.py` 534 — замечания; `project_templates.py` 381 — шаблоны и пресеты; `company.py` 159 — организация и сотрудники; `feedback.py` 393 — обратная связь; `api_gateway.py` 304 — токены API, ВОР, синхронизация; `design_tasks.py` 677 — задания; `design_task_reminders.py` 203 — напоминания о сроках; `rfi.py` 464 — запросы информации; `change_permissions.py` 795 — РВИ (черновик, утверждение, подлинники, печать, аннулирование); `change_permission_rules.py` 256 — требования РВИ, видимость, аннулирование документа. Все файлы пакета — в пределах нового предела 800 строк.

2. **Совместимость импортов.** `storage.domain.services` остался валидным путём импорта: `__init__.py` реэкспортирует все 291 имя (включая приватные `_UNSET`, `_rfi_can_create`, `_states_matching`, `_check_company_access`, `_clear_profile_cache`, `_generate_document_code`, `_apply_state`, `_ensure_project_zones`); из шапки прежнего модуля удалены только мёртвые stdlib/Django-импорты (см. ниже), поэтому правок импортов в 40+ вызывающих файлах не потребовалось — ни одного файла тестов и ни одного продакшн-модуля не тронуто. Класс `FeedbackRateLimited`, константы (`MAX_UPLOAD_SIZE`, `ISSUE_*`, `STATUS_TRANSITIONS`, `ZONE_WORKFLOW_ACTIONS` и др.) и `logger` доступны как `services.X`. Сознательные изменения в перенесённом коде: (1) `logger` создаётся как `logging.getLogger('storage.domain.services')` (имя прежнее, чтобы записи журнала не меняли источник; отличающееся от `__name__` в подмодуле) — это правка, а не перенос; (2) единственное функциональное отклонение — `MAX_UPLOAD_SIZE` в `documents.py` читается из пакета в момент проверки (функция `_max_upload_size()`, см. отдельный абзац выше), из-за чего мок-патч `storage.domain.services.MAX_UPLOAD_SIZE` в `storage/tests/test_sprint5.py` продолжает действовать.

Правки по вердикту проверки (этот коммит): из шапки `__init__.py` удалено 31 мёртвое имя stdlib/Django (`base64`, `hashlib`, `io`, `uuid`, `re`, `settings`, `ContentType`, `validate_email`, `PIL.Image`, `Decimal`, `datetime`, `defaultdict`, ORM-хелперы `Q`/`Count` и т.п.), публичный API пакета (291 имя из подмодулей) не затронут; в `common.py` снят дубль константы `ZONE_STATUS_MAP`.

3. **Циклические импорты.** Модули импортируют только нижележащие: `common` → `access` → `permissions` / `project_views` / `folders` → `project_structure` → `projects` → `document_move` / `trash` → `change_permission_rules` → `change_permissions` → `workflow` → `documents` → `issues` → `project_templates` / `company` / `feedback` / `api_gateway` → `design_tasks` → `design_task_reminders` → `rfi`. Граф проверен по AST (обратных зависимостей нет), `manage.py check` — 0 issues, все 21 подмодуля импортируются.

4. **Ограничения соблюдены.** Логика не менялась, кроме двух намеренных правок (AST-сверка 291 определения: тела идентичны, кроме имени логгера и чтения лимита через `_max_upload_size()`; см. п. 2 и абзац о единственном функциональном отклонении); `upload_document()` — по-прежнему единственная точка создания версий, прямой `DocumentVersion.objects.create` не появился; модели `Document` и `Issue` не менялись, миграций нет (`makemigrations --check --dry-run` — no changes); тесты не правились; зависимости не добавлялись. `storage/adapters/views.py` (6405 строк) и `storage/adapters/rvi_print.py` (834 строки) в этом шаге не тронуты — осознанно принятый остаток техдолга для следующих шагов ТД (файлы предсуществующие, вне объёма шага; INFO вердикта проверки).

5. **Документация.** AGENTS.md 1.3 → 1.4: новое правило «Один файл не должен превышать 800 строк. При превышении — выносить логику в подмодули» (раздел «Ограничения → Общее»), уточнены два упоминания расположения бизнес-логики (`domain/services/` вместо `domain/services.py`). ARCHITECTURE.md 1.14 → 1.15: §2.1 — дерево пакета с перечнем модулей, §2.2 п.1 — правило бизнес-логики и совместимость импортов, §3.2 (РВИ) — пути модулей РВИ, §7 п.2 — предел 800 строк; модели данных не переписывались.

6. **Прогоны и окружение.** `--parallel 4` в среде Harness недоступен: `multiprocessing.Pool` не открывает именованный канал (`PermissionError: [WinError 5]` при `connection.Pipe`), поэтому прогон шёл с `--parallel 1` — отклонение от п. 4 AGENTS.md по причине среды, а не выбором исполнителя. `manage.py test storage --parallel 1 --noinput`: найдено 1052 теста, 1052 выполнено, **137 ошибок**, 3407 с. Все ошибки — `PermissionError: [WinError 5]` на `os.makedirs` в `%TEMP%\dsh-<...>\change_permission_originals` (запись подлинников РВИ). Причина — окружение, не разбиение, доказано двумя независимыми фактами: (1) сырой `os.makedirs` в свежем `tempfile.mkdtemp()` того же каталога падает с той же ошибкой без участия кода проекта; (2) код на этом пути (`_write_change_permission_original` → `approve_change_permission`) AST-идентичен коду `eaea17a`, то есть вёл бы себя так же до разбиения. Изолированный повтор `storage.tests.test_w5_originals` — 11 тестов, 10 ошибок того же класса. Прогоны `issues`, `ai_checks`, `external_api`, `mail` в этом шаге не выполнялись; зелёность набора подтверждается только в CI после пуша владельца — локальный результат не выдаётся за полный suite.

Валидация: `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes; импорт `storage.domain.services` в чистом процессе (с настроенным `DJANGO_SETTINGS_MODULE`) — без циклов и побочных эффектов; `manage.py test storage.tests.test_sprint5 --verbosity=1 --noinput` — 22/22 OK (в т.ч. мок-патч `storage.domain.services.MAX_UPLOAD_SIZE`); `manage.py test storage.tests.test_gui --verbosity=1 --noinput` — 43/43 OK (логгер `storage.domain.services`); `--parallel 4` в песочнице Harness недоступен (WinError 5 на каналах multiprocessing), поэтому прогоны последовательные. Расширенный локальный прогон (`issues`, `external_api` и 29 модулей `storage`) — 1052 теста, 137 ошибок окружения: `PermissionError: [WinError 5]` на `os.makedirs` в `%TEMP%\dsh-<...>\change_permission_originals`, причина и доказательства — п. 6; локальный результат не выдаётся за полный suite, полный параллельный suite — в CI после пуша владельца. Ветка `refactor/tech-debt-wave` (от `p2` = `eaea17a`); коммиты: `5e86959` (разбиение), `8c7146e` (журнальная запись), `b46c298` (прогоны и число строк), правки по вердикту проверки — коммит `01cfa60` поверх `b46c298`; журнальная фиксация мержей — `3aaac24`, ссылки AGENTS.md 1.4 — `af61088`; **не пушено, ждёт разрешения владельца**.

### 08.12.2026 — Шаг В0.3-fix: закрытие четырёх MINOR приёмочного аудита волны 0

**Закрыты четыре MINOR вердикта по волне 0: legacy-семантика сборщика P-2 закреплена в ARCHITECTURE §10.4, fail-closed `DJANGO_SECRET_KEY` усилен, `env_bool('')` унифицирован, хеши и статус пуша проставлены в журнале.**

1. **ARCHITECTURE §10.4 и ссылки на «запись 1.21».** ARCHITECTURE.md 1.16 → 1.17 (после мержа; фактическая цепочка 1.15 → 1.16 → 1.17 → 1.18): в §10.4 добавлен абзац с legacy-семантикой сборщика P-2 дословно по коду — после смены UIDVALIDITY полная сверка поиском `UID 1:*` (`mail/adapters/imap_smtp.py::_fetch_folder`, критерий `UID {floor+1}:*`), пустая выдача сбрасывает watermark в `'0'` (а не в `''`), порог `IMAP SEARCH SINCE` («первый сбор без старины») есть только у поллера рабочих ящиков P-7в (`mail/adapters/imap_mailbox.py`), у P-2 его нет; ссылка на решение владельца А1 (коммит `7899894`) и на запись В0.1. Ссылки на несуществующую «запись 1.21» в журнале (записи В0.1 и М-4-UI-2а-fix-2/P-7в-fix/М-4-UI-3) заменены на «docs/ARCHITECTURE.md §10.4 (legacy-семантика сборщика P-2)»; смысл и исторические формулировки записей не менялись. Раздел 11 приведён к новой семантике (§11.1 — пустая переменная у `env_bool`, §11.2 — новые отказы ключа).
2. **Fail-closed `DJANGO_SECRET_KEY` (`sod_core/env.py`).** При `DEBUG=False` отклоняются (`ImproperlyConfigured`): ключ с префиксом `django-insecure-` (включая `DEV_SECRET_KEY` того же модуля) и ключ короче `MIN_SECRET_KEY_LENGTH = 32` символов; сообщения содержат причину и адрес боевого набора (`.env.production.example`). Dev-режим (`DEBUG=True`) не изменился: заглушка → dev-ключ, пустой → dev-ключ с предупреждением, короткий/`django-insecure-*` ключ проходит как есть. Легитимный ключ (56 символов, без префикса) проходит при любом `DEBUG`. Тесты: `sod_core/tests/test_env_settings.py::SecretKeyResolutionTests` — отказ на `DEV_SECRET_KEY`, на произвольный `django-insecure-…` и на 20-символьный ключ, прохождение границы 32 и 56 символов, неизменность dev-поведения.
3. **`env_bool('')` → `default`.** Пустая строка и строка из пробелов = «переменная не задана» → `default` (как у `env_int`/`env_float`/`env_list` и как написано в докстринге модуля); непустые значения разбираются как прежде (`1/true/yes/on` → True, прочее → False). Проверены все вызовы `env_bool` в `sod_core/settings.py`: `DJANGO_SECURE_COOKIES=` в боевом окружении теперь даёт `not DEBUG` (secure-cookies включены), `DJANGO_SECURE_SSL_REDIRECT=` — `False` по умолчанию, `AI_*_VERIFY_SSL=` — `True` (проверка TLS включена), `S3_SYNC_ENABLED=`/`AI_CHECKS_ENABLED=`/`DJANGO_DEBUG=` — по умолчанию `False`; единственное изменение в «небезопасную» сторону — `CELERY_TASK_ALWAYS_EAGER=` (пустая переменная теперь даёт `True`, а не `False`), в примерах окружения она не задаётся, в проде требуется явный `false`. Тесты: пустая и пробельная строка → `default` (прежний тест `'' → False` заменён).
4. **Журнал: хеши и статус пуша.** В записи «06.12.2026 — Волна 0, В0.3» — «коммит шага `ebd865f` (ветка `p2`); пуш — владелец 08.12.2026»; в записи «08.12.2026 — Пакет документации ред. 4» — «коммит журнальной записи `eaea17a` (ветка `p2`); пуш — владелец 08.12.2026».

Валидация: `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes; `manage.py test sod_core.tests` — 25/25 OK (включая `test_env_settings` — 25/25); `manage.py test mail.tests.test_imap_smtp` — 20 из 21 OK, единственная ошибка `test_empty_after_uidvalidity_change_resets_watermark` — `PermissionError [WinError 5]` песочницы при записи в `MEDIA_ROOT` (окружение, не код шага); прогон `--parallel 4` в песочнице недоступен (`PermissionError [WinError 5]` на named pipes `multiprocessing`), остальные приложения — за владельцем/CI. Ручная проверка: заглушка, `django-insecure-…` и 20-символьный ключ при `DJANGO_DEBUG=False` падают с ожидаемым текстом, 56-символьный ключ проходит (`DEBUG=False`), `DJANGO_SECURE_COOKIES=` (пусто) при `DEBUG=False` даёт `SESSION_COOKIE_SECURE=True`/`CSRF_COOKIE_SECURE=True`. Ветка `fix/wave0-minor` (база `p2` @ `eaea17a`); коммит шага `4f3d652`, мерж в main — `521da58`, журнальная фиксация — `3aaac24`, ссылки AGENTS.md 1.4 — `af61088`; пуш — за владельцем.

### 08.12.2026 — Пакет документации ред. 4: границы продуктов и репозиториев, контракты спайна К1–К5

**Решение владельца №11 «Границы продуктов и репозиториев» и сквозной аудит документации (M1–M5, MINOR 2–12) закрыты пакетом ред. 4: пять документов 4.0 приведены к одному продукту.** ТЗ 4.0 ред. 4 — новый §1.5 «Границы репозиториев и продуктов» (в `sod-project` исполняются СОД «Стрим-кад» и серверная сторона спайна; сторона ГИП-Ассистента — ТЗ 8.0/Спека 8.0 в репозитории `gip-assistant`, правки чужого кода запрещены), колонка «Репозиторий» в реестре требований (R9, R10, R12, R13, R15-2 — `gip-assistant`, пакетов в этом репозитории не получают), Ф3 переименован в «Шлюз спайна К1–К5 (СОД-сторона)» с сохранением дат Ф3.1–Ф3.3 и контрольного прогона 03–09.06.2027; в раздел 10 внесены решения №11 и №18 (единое издание норматива СПДС — ГОСТ Р 21.101-2026, издание 2020 не используется; №18 — решение ТЗ 8.0). MASTER_SPEC 4.0 ред. 4 — спека одного продукта, правила 9–10 (границы комплекса, запрет правок ГИП-Ассистента в этом репозитории, каналы 2–3 и К6 вне объёмов Ф0–Ф3). Новые документы: заглушка `docs/MASTER_SPEC_4.0_GIP.md` (пакеты ГИП-Ассистента здесь не ведутся) и `docs/SPINE_CONTRACTS_K1_K5.md` — единственный источник по К1–К5 (направления движения данных и источники истины, аутентификация и scopes, идемпотентность `external_id`, `SCHEMA_VERSION`, роль S3 Data Lake, К6 отложен). Отчёт 4.0 ред. 3.1 — раздел 3.5 «Границы репозиториев», пометка о продвижении main до `f5afbd6`. ARCHITECTURE 1.13 → 1.14: 1.12–1.13 по аудиту 08.12.2026 (300 штатных специалистов, единое издание ГОСТ Р 21.101-2026), 1.14 — §6.2 «три консьюмера шлюза» (ГИП-Ассистент, ВОР-билдер, Витро-трекер) и новый §11 «Окружение, настройки и тестовый контур». AGENTS 1.2 → 1.3: раздел «Границы репозитория», режим Harness, Django 6.1, «Деструктивные операции с БД и файлами».

**Границы приёмки пакета.** Правки `README.md`, `docs/CONTEXT.md`, `docs/HANDOFF.md` остаются на стороне владельца и в коммит не входят; удаление `docs/ТЗ_Стрим-кад_3.1.docx` — предсуществующее, файл не восстанавливался. Пять документов 4.0 (ТЗ, MASTER_SPEC, MASTER_SPEC_4.0_GIP, SPINE_CONTRACTS_K1_K5, Отчёт) вошли в коммит В0.3 `ebd865f` — иначе ссылки из ARCHITECTURE/MASTER_SPEC вели бы на несуществующие файлы; решение владельца — «допустимо, ссылки должны работать».

Валидация: целевые файлы и разделы пакета существуют и связаны перекрёстно (ТЗ §1.5 и раздел 10 ↔ MASTER_SPEC 0.2 и заглушка GIP ↔ SPINE_CONTRACTS_K1_K5 ↔ Отчёт §3.5 ↔ ARCHITECTURE §6.2/§11 ↔ AGENTS 1.3); `manage.py check` — 0 issues. Ветка `p2`; коммит журнальной записи `eaea17a` (ветка `p2`); пуш — владелец 08.12.2026.

### 06.12.2026 — Волна 0, В0.3: CI на ветке p2, профили окружения, fail-closed SECRET_KEY, единый разбор env, пины зависимостей

**Решения владельца А2/А3 исполнены: разработка почты в `p2` вернулась в тестовый контур, примеры окружения согласованы со значениями, прод больше не стартует с публично известным ключом.** Аудит p2 (06.12.2026) фиксировал пять расхождений: CI срабатывал только на push в `main` (вся работа по почте шла вне тестового контура); комментарий `.env.example` «локально для HTTP оставьте False» противоречил значениям того же файла (`True`/`True`), из-за чего локальный прогон «по инструкции» давал 675 красных исходов; заглушка `DJANGO_SECRET_KEY=replace-with-a-long-random-string` проходила fail-closed-валидацию при `DEBUG=False`; числовые `MAIL_IMAP_TIMEOUT`, `MAILBOX_CYCLE_TIME_BUDGET`, `MAIL_CLASSIFY_DAILY_LIMIT`, `MAIL_FIRST_POLL_DAYS` и соседние парсились `int(...)` без обработки и роняли старт при опечатке, тогда как `SHARE_LINK_TTL_DAYS` уже имела try/except с логом и фолбэком; докстринги `ai_checks` отсылали к выведенной из эксплуатации SQLite, а пять зависимостей были закреплены диапазонами (`transformers` резолвился через границу мажора — 5.26.0).

1. **CI (решение А2, `.github/workflows/tests.yml`).** Триггеры: `push` в `main` и `p2`, добавлен `pull_request` в `main`/`p2`. Команды, `env` и сервисы job не менялись (8 шагов, `--parallel 4`). Concurrency переведена с общей группы `ci-main` на `ci-${{ github.ref }}`: повторный push в ту же ветку отменяет её устаревший прогон, но прогоны `main` и `p2` друг друга больше не гасят (иначе push в `p2` отменял бы прогон `main`). YAML проверен парсером (`yaml.safe_load`): триггеры `push: [main, p2]`, `pull_request: [main, p2]`, job и набор шагов прежние.
2. **Профили окружения.** `.env.example` — локальный профиль HTTP: `DJANGO_SECURE_COOKIES=False`, `DJANGO_SECURE_SSL_REDIRECT=False`, `DJANGO_DEBUG=True` с поясняющими комментариями (почему False и где боевой набор). Боевой набор (`True`/`True`, `DEBUG=False`, боевой ключ вместо заглушки) подтверждён и уточнён в `.env.production.example` — там же генератор ключа и предупреждение, что заглушка при `DEBUG=False` отклоняется. Комментарии и значения обоих файлов согласованы.
3. **Fail-closed `DJANGO_SECRET_KEY`.** Проверка вынесена в `sod_core/env.py::resolve_secret_key` (вызывается из `settings.py` при старте): боевой ключ проходит без изменений при любом `DEBUG`; заглушка `replace-with-a-long-random-string` при `DEBUG=False` даёт `ImproperlyConfigured` — «DJANGO_SECRET_KEY — заглушка из примера; задайте боевой ключ»; пустой ключ при явном `DJANGO_DEBUG=False` — отказ (прежнее поведение); dev-режим (`DEBUG=True` или `DJANGO_DEBUG` не задан) — публичный dev-ключ с `RuntimeWarning`, заглушка в dev заменяется им же. Проверено вживую: `manage.py check` с заглушкой и `DJANGO_DEBUG=False` падает с этим сообщением; с легитимным 56-символьным ключом — 0 issues.
4. **Единый разбор окружения (`sod_core/env.py`).** Один helper на все настройки: `env_bool`, `env_list`, `env_int`, `env_float`; числовые переменные читаются с логом WARNING (`sod_core.env`) и мягким фолбэком на значение по умолчанию — образец прежнего поведения `SHARE_LINK_TTL_DAYS`, которая переведена на тот же helper (проверка положительности сохранена: ≤ 0 → warning и 30). Переведены `MAIL_IMAP_TIMEOUT`, `MAILBOX_CYCLE_TIME_BUDGET`, `MAIL_CLASSIFY_DAILY_LIMIT`, `MAIL_FIRST_POLL_DAYS`, `MAIL_DAILY_INCOMING_LIMIT`, `MAIL_MAILBOX_FAILURE_THRESHOLD`, `MAIL_CLASSIFY_LLM_TIMEOUT`, `MAIL_CLASSIFY_LLM_TEMPERATURE` (вещественная), `MAIL_CLASSIFY_TASK_MAX_RETRIES`, `MAIL_CLASSIFY_TASK_RETRY_DELAY`, `AI_LLM_TIMEOUT`, `AI_GIGACHAT_TIMEOUT`, `AI_EMBEDDING_TIMEOUT/DIM/BATCH_SIZE`, `EMAIL_PORT`, `SHARE_LINK_TTL_DAYS`. Пустая строка = «переменная не задана» → значение по умолчанию (унификация: ранее `''` у `MAIL_DAILY_INCOMING_LIMIT`/`MAIL_CLASSIFY_DAILY_LIMIT` давала `0`); поведение задокументировано в ARCHITECTURE.md 1.14, раздел 11.
5. **Тексты `ai_checks`.** `ai_checks/tests/test_vector_pg.py` и `ai_checks/ports/vector.py` очищены от отсылок к SQLite: семантика — «тест для не-PostgreSQL окружений», PostgreSQL — единственное хранилище; код и скип-логика не менялись (переименованы только класс/метод теста, поведение и `skipUnless` те же).
6. **Пины (решение А3, `requirements.txt`).** Пять диапазонов заменены точными пинами по факту проверенного резолва аудита с комментарием «пин по резолву прогона 06.12.2026»: `djangorestframework==3.18.3`, `transformers==5.26.0`, `boto3==1.44.19`, `moto[s3]==5.2.6`, `tblib==3.2.2`. Новых зависимостей нет. В локальном `.venv` на момент шага стоят `transformers 5.22.2`, `moto 5.2.5`, `boto3 1.44.4`, `tblib` отсутствует — установка пакетов в объём шага не входит (запрещено), выравнивание до пинов выполнит CI/владелец.
7. **Документация и тесты шага.** ARCHITECTURE.md 1.13 → 1.14: новый раздел 11 «Окружение, настройки и тестовый контур» (разбор env, fail-closed ключа, профили, опора раннера на приватный `django.test.runner._init_worker` и порядок `initargs` в Django 6.1.2, триггеры CI). Новые тесты `sod_core/tests/test_env_settings.py` (18 тестов): разбор флагов `True`/`False`/`1`/`0`/пустой строки, целых и вещественных с логом и фолбэком, отказ на заглушке ключа при `DEBUG=False`, прохождение легитимного ключа, подключение раннера только как `TEST_RUNNER`. `mail/tests/test_m4ui3_fix3.py::test_registry_and_queue_markup_has_filter_bar` переведён с хрупкого якоря дословных классов на `data-role="mail-filter-bar"` (образец `_primary_row`), проверка классов ряда сохранена. `storage/domain/services.py` — комментарии «по ГОСТ Р 21.101-2020» → «21.101-2026» (единое издание норматива, ARCHITECTURE 1.13), логика не тронута. AGENTS.md: новый раздел «Деструктивные операции с БД и файлами», триггеры CI в п. 3/6, единая формулировка момента коммита. ТЗ 4.0: вход Ф0 — «ТЗ и Спека 4.0 ред. 4», решение №10 — план волн «ред. 3 — 08.12.2026».

Валидация: `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes; `manage.py test mail ai_checks sod_core.tests --parallel 4` — см. итог прогона ниже и отчёт шага; `pip check` — без конфликтов. Ветка `p2`, входной HEAD `d8e38c4`; коммит шага `ebd865f` (ветка `p2`); пуш — владелец 08.12.2026.

### 06.12.2026 — Инцидент шага В0.2: удалена dev-база вместо тестовой

> Инцидент шага В0.2: при уборке за тестами удалена dev-база `sod` вместо тестовой `test_*` (правило «dev-базу не трогать» нарушено). База восстановлена миграциями и `create_demo_project`; не-демо данные утрачены. Причина — зачистка без сверки имени через `SELECT datname FROM pg_database`. Профилактика: тестовые БД удаляются только раннером (`test_*`), dev-база наполняется только `create_demo_project`, любые ручные операции с PostgreSQL — по точному имени базы. Решение владельца о восстановлении/принятии потерь — записью ниже (запись В0.2).

### 06.12.2026 — Волна 0, В0.2: якоря регрессионных тестов на data-role/токены, сьют нейтрализован к DJANGO_SECURE_*

**p2-fix: якоря регрессионных тестов на data-role/токены; сьют нейтрализован к флагам DJANGO_SECURE_*.** Три наблюдения тестового аудита p2 (06.12.2026) закрыты без правок продукта (разметка, CSS, `settings.py`-прод-ветки не менялись):

1. `mail/tests/test_m4ui2afix2.py::_primary_row` больше не ищет дословную строку `<div class="mail-filters__row mail-filters__primary">` (её сломал коммит `30c4add`, добавивший `mail-filter-bar` и `data-role="mail-filter-bar"`): якорь — атрибут `data-role="mail-filter-bar"`, проверка «в основном ряду фильтров нет Bootstrap-сетки» не ослаблена.
2. `mail/tests/test_p5c_sticky.py::StickyRegistryHeaderCssTests.test_mail_sticky_head_css` приведён к двухчастной токенной схеме: правило `.mail-sticky-head` содержит `z-index: var(--z-mail-sticky-head)`, значение `--z-mail-sticky-head: 1040` проверяется в `:root`. Литеральный `z-index: 1035` в `mail/tests/test_m4ui3_bulk.py` (инлайн-копия панели массовых действий) заменён на значение, вычисленное из токена `--z-mail-bulk-panel`; проверка инлайн-дубля сохранена.
3. Нейтральность к `.env`: новый тестовый раннер `sod_core/test_runner.py` (подключён `TEST_RUNNER` в `sod_core/settings.py`; прод-ветки настроек и `env_bool` не тронуты) на время сессии фиксирует `DJANGO_SECURE_SSL_REDIRECT=False` и `DJANGO_SECURE_COOKIES=False`: в родительском процессе — правкой `settings` в `setup_test_environment`, в spawn-воркерах `--parallel` — в `init_worker` (воркер импортирует настройки заново) и через унаследованные env-переменные. При эмуляции `.env.example` (оба флага `True` через переменные окружения) сьют зелёный.

Валидация: `manage.py check` — 0 issues; четыре прогнанных файла тестов (изменены три: `test_m4ui2afix2`, `test_p5c_sticky`, `test_m4ui3_bulk`; `test_m4ui3_fix3` прогнан) — 71/71 OK при эмуляции `.env.example`; полный прогон модуля `mail` — в отчёте В0.2. Ветка `p2`, коммит `d8e38c4`; пуш — владелец 06.12.2026.

### 06.12.2026 — Волна 0, В0.1: тесты legacy-сборщика P-2 приведены к коду и ARCHITECTURE.md (решение владельца А1)

**Решение владельца А1: P-2 остаётся на legacy-семантике `UID 1:*`; тесты ImapFetchTests приведены в соответствие с кодом и ARCHITECTURE.md.** Коммит `b56e02e` перевёл два теста `mail.tests.test_imap_smtp` (`ImapFetchTests.test_uidvalidity_change_forces_full_resync` и `ImapFetchTests.test_empty_after_uidvalidity_change_resets_watermark`) на контракт P-7в («первый сбор без старины», `IMAP SEARCH SINCE`), но адаптер legacy-сборщика `mail/adapters/imap_smtp.py::_fetch_folder` в том же коммите не менялся: после смены UIDVALIDITY он по-прежнему делает полную сверку `UID 1:*` (docs/ARCHITECTURE.md §10.4, legacy-семантика сборщика P-2), поэтому оба теста падали детерминированно. Правка только в тестах: якорь IMAP-поиска возвращён к `UID 1:*` (`assertEqual` вместо `assertTrue(...startswith('SINCE '))`); ассерты сервисного уровня не ослаблены — сброс watermark `500 → '0'`, смена `uidvalidity 42 → 99`, сбор письма с UID 1 после сброса. Контракт `SINCE` остаётся только у поллера P-7в: его тесты (`mail.tests.test_p7v_fix`) и разбор SINCE-критерия в общей подделке `FakeImap` не тронуты (подделка используется и SINCE-тестами поллера, поэтому удалять разбор нельзя). Модели, миграции, зависимости и продуктовая логика не менялись; пуш — за владельцем. Тесты: `mail.tests.test_imap_smtp` — 21/21 OK; `makemigrations --check` — no changes. Ветка `p2-fix-v01` (worktree `.dsh-wt-p2`, база `origin/p2` = `30c4add`); хеш коммита шага — в отчёте В0.1.

**Дополнение (В0.2, решение владельца):** шаг исполнен в основной рабочей копии — ветка `p2`, коммит `7899894`, пуш — владелец 06.12.2026.

### 06.12.2026 — М-4-UI-3-fix-3: sticky фильтр-бар и пагинация писем по 100

**Блок 1 (CSS/шаблоны/JS, без моделей).** Фильтр-бар (первичный ряд `.mail-filters__row` реестра и GET-форма фильтров очереди) закреплён `position: sticky; top: var(--topbar-h); z-index: 1038` с непрозрачным фоном. Введена `--mail-filter-bar-h` (фолбэк 64px десктоп / 140px мобильный, `mail_bulk.js` перемеряет фактическую высоту через `ResizeObserver`/resize/htmx-swap). Sticky-thead очереди встаёт ниже бара: `top: calc(var(--topbar-h) + var(--mail-filter-bar-h))`; на мобильном (< 1260px) thead сознательно не липкий (горизонтальная прокрутка важнее, бар в две колонки). Критические правила продублированы инлайном в `inbox.html`/`queue.html`, версии `?v=20261206-m4ui3-fix3`. Z-шкала: topbar 1045 > sticky-head 1040 > фильтр-бар 1038 > панель 1035 > thead 1030.

**Блок 2 (вьюхи/шаблоны/тесты).** Пагинация по 100 писем (Django `Paginator`, `?page=N`) на реестре и в очереди; ссылки страниц строятся `{% querystring %}` и сохраняют все GET-фильтры/сортировку; общий шаблон `mail/_pagination.html` — «Страница X из Y» + Пред/След + номера при ≤ 7 страницах, на узком экране номера скрыты. «Выделить всё» и счётчик — в пределах текущей страницы (100 < лимита 200), при смене страницы выделение сбрасывается. Нормализация страницы: запрос за пределами выборки (в т.ч. опустевшая после массового действия) → 302 на последнюю доступную с сохранением фильтров (`_clamped_page_redirect`), редирект массового действия через `_safe_next` сохраняет фильтры и номер страницы; после HTMX-свопа фильтров скрытое поле `next` обновляется OOB-вставкой (иначе редирект уносил старые фильтры).

Валидация: `manage.py check` — 0 issues, `makemigrations --check --dry-run` — no changes. Тесты дописаны (`mail.tests.test_m4ui3_fix3`; обновлены `test_m4ui` и `test_m4ui3_bulk`), не запускались (прямой запрет задания). Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_М4UI3_fix3.md`.

### 06.12.2026 — М-4-UI-3-fix-2 + М-4-ХОЗ-1: работающий sticky-bottom панели; зачистка старых писем

**М-4-UI-3-fix-2 (CSS/шаблоны/тесты, без моделей).** Диагностика: цепочка предков панели `mail-bulk-panel` — `form[data-role="mail-bulk-form"]` → `div.container-fluid` → `body` → `html`; `display: contents` и `transform/filter/perspective` у предков отсутствуют, `.table-responsive` предком панели не является (панель — сосед обёртки таблицы), но `body { overflow-x: hidden }` делал body scroll-контейнером (вторая ось вычисляется `auto`), и `position: sticky` прилипал к неподвижному scrollport body, а не к вьюпорту. Панель находится внутри формы, охватывающей всю таблицу (containing block не обрывается раньше конца таблицы); правило `.mail-bulk-panel` совпадало в `static/css/redesign.css` и собранной `staticfiles/css/redesign.css` (SHA-256 равны, оба 43 462 байта). **Фикс:** `body` — `overflow-x: hidden; overflow-x: clip` (clip не создаёт scroll-контейнер) + критический контракт sticky-панели продублирован инлайном в `inbox.html`/`queue.html` (не зависит от collectstatic/кэша); явный `overflow: visible` у формы; `-webkit-sticky`; порог sticky-thead очереди 1280→1260px (окно 1280px даёт ~1265px CSS-ширины из-за скроллбара — прежний порог не срабатывал); версии CSS/JS `?v=20261206-m4ui3-fix2`. Z-шкала сохранена: 1045 > 1040 > 1035 > 1030. Тесты: `mail.tests.test_m4ui3_bulk::BulkPanelStickyScopeTests` (разбор предков панели HTML-парсером, containing block, отсутствие overflow/transform, body-clip, inline-контракт, версии), `test_m4ui2afix2` обновлён.

**М-4-ХОЗ-1 (management-команда, без моделей/миграций).** `manage.py mail_cleanup_old --before YYYY-MM-DD [--mailbox ID] [--dry-run] [--yes]`: письма старше даты получения со статусами new/classified, без проекта/объекта и подсказки объекта, без подтверждённой привязки, принадлежащие владельцу ящика; скоуп — как в массовых операциях, через `visible_emails(owner)` + `can_mark_spam(owner)`. По умолчанию dry-run (счётчики «будет помечено спамом: N, пропущено: M (причины)»), реальное выполнение только с `--yes`; один UPDATE в одной транзакции; лимит 200 не действует; перебор батчами по 500 id по pk; идемпотентна; в выводе только счётчики. Тесты: `mail.tests.test_mail_cleanup_old`.

Валидация: `manage.py check` — 0 issues, `makemigrations --check --dry-run` — no changes. Тесты дописаны, не запускались (прямой запрет задания). Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_М4UI3fix2_М4ХОЗ1.md`.

### 06.12.2026 — М-4-UI-3-fix: показ панели массовых операций и sticky-слой шапки/таблицы
**Диагностика.** На `p2`/HEAD тег `mail_bulk.js` в шаблонах присутствовал (оба экрана, `extra_js` базового шаблона рендерился), а в Network запроса не было из-за устаревшей сборки стенда/прода: `https://stream-cad.ru/static/js/mail_bulk.js` отдаёт 404, прод-`redesign.css` — 28 836 байт без правил `.mail-bulk-panel`/`.mail-sticky-head`, логин пиновал `?v=20261107-s6-search`. На локальном стенде (DEBUG=True) скрипт и панель работают; в очереди из 896 строк панель в потоке оказывалась в десятках тысяч пикселей ниже клика — визуально «не появлялась». **Фикс:** тег скрипта перенесён из `extra_js` в `content` обоих шаблонов (подключение не зависит от рендера блока), версия `?v=20261206-m4ui3-fix`; `mail_bulk.js` ищет форму/панель/счётчик/«выделить всё» по `data-role` внутри `mail-bulk-form` (id `mailBulkForm`/`mailQueueBulkForm` не хардкодятся), выставляет `window.__mailBulkReady`; панель — `position: sticky; bottom: 12px` (видна сразу при выделении, z-index 1035). **Sticky-слои:** токены `--z-topbar: 1045`, `--z-mail-sticky-head: 1040`, `--z-mail-bulk-panel: 1035`, `--z-mail-thead: 1030`; thead очереди на десктопе ≥1280px липнет под шапкой (`top: var(--topbar-h)`), `overflow` с `.table-responsive` снят; на мобильном горизонтальная прокрутка сохранена. Проверено headless Chrome: 1280/390px, реестр/очередь — шапка/зона фильтров/панель не перекрывают друг друга, панель появляется при выделении и скрывается при снятии. Тесты дописаны в `mail.tests.test_m4ui3_bulk` (не запускались — запрет задания); `manage.py check` — 0 issues, `makemigrations --check` — no changes. Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_М4UI3_fix.md`.

### 06.12.2026 — М-4-UI-2а-fix-2 + P-7в-fix + М-4-UI-3: фильтр-бар реестра, сбор без старины и только INBOX, массовые операции
**М-4-UI-2а-fix-2 (только шаблоны/CSS).** Диагностика: классы `mail-filters__row`/`mail-field--*` в `inbox.html` совпадают с `redesign.css`; Bootstrap-сетки (`row`/`col-*`) в основном ряду нет; специфичность Bootstrap не перебивает правила (`.mail-field .form-control` сильнее `.form-control`, redesign подключён после bootstrap); `justify-content: space-between`/`flex-grow` у полей нет. Причина, по которой правка не доходила до браузера: собранная статика отставала от шаблона (в `staticfiles/css/redesign.css` и на проде правила `.mail-field--*` отсутствовали), поэтому оставался Bootstrap `width:100%`. Исправление: строгий ряд `display:flex; flex-wrap:wrap; justify-content:flex-start; align-items:flex-end; gap:8px 10px`; поля `flex:0 0 <ширина>px` (220/260/240/200/200/140), input/select — 100% обёртки; ряд кнопок по левому краю (`ms-auto` убран); критический слой правил добавлен инлайн в `inbox.html` (не зависит от collectstatic/кэша); версия `redesign.css` поднята в `base.html` и `login.html`. Мобильные брейкпоинты прежние (2 колонки ≤767.98px, 1 ≤575.98px). Тесты: `mail.tests.test_m4ui2afix2`.

**P-7в-fix (адаптеры/сервисы, без моделей).** При пустом watermark (первый цикл или сброс UIDVALIDITY) поллер делает `IMAP SEARCH SINCE <порог>` вместо перебора ящика; порог — `Mailbox.created_at`, при `MAIL_FIRST_POLL_DAYS` — «сегодня минус N дней»; последующие циклы — по UID-watermark. Собирается только INBOX (Junk/Spam/All mail не выбираются). Классификация после сбора: `schedule_email_classify` ставит отметку `classification_queued_at` и отправляет Celery-задачу `mail.tasks.classify_queued_email` (сообщение ждёт в Redis при недоступном worker; при недоступном брокере отметка остаётся в БД и письмо разбирает Beat). Ошибка LLM/нет ключа — письмо без подсказки, возврат в очередь, ретраи задачи с логом (`MAIL_CLASSIFY_TASK_MAX_RETRIES`/`..._RETRY_DELAY`). Команда `requeue_mail_classification` идемпотентно ставит в очередь письма без подсказки (`--limit`, `--dry-run`, `--no-dispatch`, `--company`). Тесты: `mail.tests.test_p7v_fix`, `mail.tests.test_p7v_classify`.

**М-4-UI-3 (вьюхи/шаблоны/URL/тесты, без моделей).** Чекбоксы и «выделить всё» в реестре и очереди (только текущая страница); панель массовых действий с счётчиком «Выбрано: N» и стилями redesign.css; действия «Разметить спамом» и «В архив» (реестр/очередь), «Подтвердить привязку» (только очередь; письма без категории/объекта пропускаются, без объекта — счётчик «без объекта»). Только POST+CSRF, лимит 200 id, построчная проверка `visible_emails` (чужие/несуществующие id неотличимы, «не в вашей области»), одна транзакция на действие, идемпотентность, флеш «Обработано: N, пропущено: M (причина)», редирект через `_safe_next` с сохранением фильтров/страницы. Единичное подтверждение не менялось. Тесты: `mail.tests.test_m4ui3_bulk`.

Валидация: `manage.py check` — 0 issues, `makemigrations --check` — no changes. Тесты не запускались (запрет задания). ARCHITECTURE — docs/ARCHITECTURE.md §10.4 (legacy-семантика сборщика P-2). Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_М4UI2а_fix2_П7в_М4UI3.md`.

### 05.12.2026 — М-4-UI-2: поиск по теме/тексту, выгрузка оригинала .eml, пагинация реестра, фильтры очереди, проверка подключения из списка ящиков

Закрыты открытые вопросы инвентаризации М-4-UI (пп. 1–5). **Поиск:** фильтр `q` в `IncomingEmailFilter` — `icontains` по `subject` и `body_text` (без учёта регистра), первое поле бара, чип активного фильтра, HTMX с задержкой 500 мс. **Оригинал:** маршрут `mail:email_original` (`/mail/<id>/original/`) — выдача `raw_file` через `FileResponse` (`message/rfc822`), права как у карточки (`visible_emails`: своя компания/правила P-6a/P-7a), чужое письмо — 404; имя файла — нормализованный Reg. № (`П-YY-N.eml`, недопустимые символы → `-`, фолбэк Message-ID); кнопка в карточке. **Пагинация:** 50 писем/страница (`Paginator`), ссылки «Назад/Вперёд» через `{% querystring %}` — фильтры и сортировка сохраняются; счётчик показывает общее число и страницу. **Очередь:** `OwnerQueueFilter` (статус/категория/отправитель; категория — подтверждённая или подсказка LLM), GET-форма с «Сбросить», бейджи «без подсказки»/«без объекта» вместо текста. **Ящики:** кнопка «Проверить подключение» в списке — тот же `MailboxCheckView` (синхронный IMAP-логин), `next` возвращает в список, без реквизитов — disabled. Миграций нет, модели/домен не менялись. Тесты: `mail.tests.test_m4ui` **45/45 OK** (+30 новых), `check` — 0 issues, `makemigrations --check` не запускался (модели не менялись). Ветка `p2`, коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_М4UI2.md`.

### 05.12.2026 — М-4-UI: реестр писем — фильтры (категория, «от кого», период получения), сортировка, русские названия категорий

**2а (баг фильтра категорий).** Причина: серверный фильтр уже работал по подтверждённой категории (`IncomingEmail.category`), но реестр в колонке «Категория» показывал **подсказку LLM** (`suggested_category`) для неподтверждённых писем — выбранная видимая «категория» не давала строк; второй фактор — HTMX-фильтры не обновляли URL (`hx-push-url` отсутствовал), состояние терялось при обновлении/назад. Зафиксирована семантика: фильтр — по подтверждённой категории, письма без подтверждения видны только при пустом фильтре; в UI добавлена подсказка, форма фильтров пишет URL (`hx-push-url`), подсказка LLM остаётся с пометкой «подсказка», код — мелкой подписью. **2б:** фильтр «От кого» — datalist фактических отправителей компании + свободный ввод подстроки адреса/имени (группировка по контактам — бэклог). **2в:** период получения «с — по» (обе границы включительно, пустые поля — без ограничения). **2г:** сортировка по дате получения, по убыванию — дефолт, переключение на возрастание. **2д:** русские названия категорий из справочника в карточке письма, подтверждении привязки, вариантах выбора и сообщении о завозе .eml; код (DOC_DELIVERY) — вторичная мелкая подпись. **2е:** инвентаризация экранов — в отчёте; отсутствующие возможности (поиск, пагинация, «Скачать оригинал .eml», фильтры/подсветка очереди, человеческие формулировки проверки подключения) перечислены как открытые вопросы/бэклог, в этом этапе не делались. Домен, модели, промпты, fake_classify, порог 0.6, В12, дедуп и очередь P-5 не менялись. Миграций нет. Тесты: mail **373/373 OK**, `check` — 0 issues, `makemigrations --check` — no changes. Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_М4UI.md`.

### 05.12.2026 — P-2-fix-2: закрытие замечаний аудита dd92ffc (keep_state В11, TTL, одна папка, тесты)

Закрыты F-3/F-4/F-6/F-7/F-8 аудита dd92ffc и исправлена нумерация документа (ARCHITECTURE 1.20). **F-4:** пред-проверка В11 в `poll_mailbox` больше не затирает состояние инцидента — `_register_poll_success(keep_state=True)` сохраняет `failure_count` и `last_error` (сетевой попытки не было); успешный цикл после восстановления лимита сбрасывает их как прежде. **F-3:** TTL лока поллера — `max(4×MAIL_IMAP_TIMEOUT, бюджет + 2×MAIL_IMAP_TIMEOUT) + 600` с (при дефолтах 960 с вместо 900); формулировка в доках — «при штатных значениях». **F-8:** `cycle_budget`/`imap_timeout` вынесены в общий `mail/adapters/imap_limits.py` — одна реализация для адаптера и лока. **F-7:** `folder_filters` EmailAccount — не более одной папки (валидация формы админки; legacy P-2 хранит один watermark на ящик), ограничение задокументировано в ARCHITECTURE §10.4 и `docs/patches/P-2_стенд.md`; per-folder watermark — бэклог. **F-6:** тесты — P-2 RFC822/\Seen (фиксация различия с PEEK-поллером), интеграция «бюджет → watermark → остаток следующим циклом», `mail_daily_classification_count(Company)`, инвариант «uidvalidity только вместе с watermark» для P-2 и Mailbox. **F-1/F-2/F-5:** ARCHITECTURE 1.20 (1.21 не существует), ссылка в MASTER_SPEC_3_0 на 1.20, в отчёте P-2-fix исправлены «6/6» → «7/7» и «ручка настройки» → «константа 600». Запреты соблюдены: промпты v1–v4, fake_classify, порог 0.6, В12, дедуп, очередь P-5, модели домена не менялись. Миграций нет. Тесты: mail **358/358 OK**, `check` — 0 issues, `makemigrations --check` — no changes. Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_P2fix2.md`.

### 05.12.2026 — P-2-fix: watermark UIDVALIDITY в legacy-сборщике, пред-проверка В11, TTL лока и BODY.PEEK в поллере

Закрыты находки ре-аудита P-7б-fix (N1/N2/N3) и косметика N5/N6. **Критично (N3):** legacy-сборщик P-2 при смене UIDVALIDITY и пустой первой выдаче терял письма: `ImapSmtpAdapter` отдавал пустой `last_seen_uid`, сервис сохранял новый `uidvalidity` без сброса `last_uid` → следующий цикл искал `UID 501:*`. Адаптер теперь всегда отдаёт `str(max_uid)` (включая `'0'`), `_register_fetch_success` принимает 0 как валидный watermark; интеграционный тест «адаптер → сервис → БД»: 500/42 → 99/0 → следующий цикл собирает UID 1. **N2:** `poll_mailbox` проверяет `mail_daily_incoming_count` ДО `fetch_new`; при исчерпании — `limit_reached` без сетевой активности, watermark/`last_fetch_at` не двигаются, ящик активен; тест «fetch_new не вызван; после восстановления лимита сбор работает». **N1:** цикл поллера ограничен бюджетом `MAILBOX_CYCLE_TIME_BUDGET` (240 с по умолчанию; остаток — следующим циклом, watermark по последнему выбранному письму), TTL лока `mail:poll:<id>` = бюджет + `MAIL_IMAP_TIMEOUT` + запас 600 с (900 с по умолчанию) — выше worst-case, перекрытие циклов исключено. **BODY.PEEK:** `MailboxImapAdapter` забирает тело `BODY.PEEK[]` — письма в ящиках сотрудников не помечаются прочитанными (тест на неизменный `\Seen` в заглушке). **Косметика:** `classification_remaining` использует `mail_daily_classification_count` (общий запрос `_daily_classification_count`, мёртвый дубль убран); `FakeMailboxTransport` эмулирует `'0'`; docstring `test_p7b_poller` актуализирован под отложенную классификацию. Запреты соблюдены: промпты v1–v4, `fake_classify`, порог 0.6, В12, дедуп и очередь P-5 не менялись; поведение поллера изменено только по пунктам N1/N2/BODY.PEEK. Миграций нет. Тесты: mail **351/351 OK**, `check` — 0 issues, `makemigrations --check` — no changes. ARCHITECTURE 1.20. Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_P2fix.md`.

### 05.12.2026 — P-7б-fix: закрытие находок аудита P-7б (watermark UIDVALIDITY, отложенная классификация, ротация, В11)

Исправлены находки аудита P-7б (коммиты `a4af829`/`e93f3d9`). **Критично:** при смене UIDVALIDITY и пустой первой выдаче адаптер теперь явно отдаёт `last_seen_uid='0'`, а сервис принимает 0 как валидный watermark — новые письма с UID ниже старого watermark больше не пропускаются (интеграционный тест «адаптер → сервис → БД»: watermark 500/UIDVALIDITY 42 → 99/0 → следующий цикл собирает UID 1). **Отложенная классификация:** поллер больше не классифицирует синхронно — после создания письма ставит его в очередь P-5 (`schedule_email_classify`), разбор — `process_classification_queue`, который уважает `MAIL_CLASSIFY_DAILY_LIMIT`: компании с исчерпанным лимитом исключаются из тика (не блокируют других), письма остаются в очереди (`deferred`) и автоматически классифицируются после восстановления лимита; `no_provider`/ошибка модели также оставляют письмо в очереди; ручной `import_eml` сохранён синхронным; SPAM-фильтр очереди подтверждения срабатывает по факту подсказки. **Ротация:** `reencrypt_mail_secrets` расширена на `Mailbox`, добавлена `MAIL_SECRET_KEY_OLD` (новый ключ — запись, старый — чтение), двухфазная проверка всех токенов до записи и понятные ошибки без секрета; тест «два ящика под старым ключом → смена ключа → команда → оба собираются». **В11:** перед созданием письма поллер проверяет `mail_daily_incoming_count` против `MAIL_DAILY_INCOMING_LIMIT`; при исчерпании цикл останавливается без сдвига watermark и `last_fetch_at`, ящик не отключается, INFO в журнал. **Мелочи:** любые неожиданные исключения `poll_mailbox` инкрементируют `failure_count` (в `last_error` только класс); чужой ящик по id — 404; «уже Fernet» проверяется структурно (base64/версия/длина), а не по префиксу `gAAAAA`; `MASTER_SPEC_3_0.md` ссылается на ARCHITECTURE v1.19; `.env.example` дополнен `MAIL_CLASSIFY_DAILY_LIMIT`, `MAIL_MAILBOX_FAILURE_THRESHOLD`, `MAIL_IMAP_TIMEOUT`, `MAIL_SECRET_KEY_OLD`. Бэклог зафиксирован в ARCHITECTURE §10.4: письмо с ошибкой разбора не повторяется автоматически; счётчик суточного лимита классификаций приблизительный. Миграций нет. Тесты: mail **344/344 OK** (+7 в `mail/tests/test_p7b_*.py`), `check` — 0 issues, `makemigrations --check` — no changes. ARCHITECTURE 1.19. Коммит и пуш — в отчёте `docs/patches/mail-p6/отчёт_P7b-fix.md`.

### 05.12.2026 — Волна P, этап P-7б: IMAP-поллер по ящикам Mailbox (шифрование секрета, дедуп, лимиты, отказоустойчивость)

Реализован P-7б (продолжение P-7; ARCHITECTURE 1.18). Модель `Mailbox` (миграция `mail/0009`): реквизиты IMAP-подключения (`host`, `port`, `encryption` ssl|starttls, `login`, `secret`, `poll_interval`), watermark поллера (`last_seen_uid`/`uidvalidity`), статус последнего сбора (`last_fetch_at`, `last_fetch_created`, `last_error`, `failure_count`). Секрет — ТОЛЬКО Fernet-токен тем же механизмом, что у `EmailAccount` P-2 (`mail/domain/crypto.py`, ключ `MAIL_SECRET_KEY`, fail-closed): без ключа запись открытого секрета останавливается, в БД/UI/формах/админке открытое значение не выводится (в админке — write-only `secret_raw`, поле `secret` исключено). Поллер: порт `MailboxTransport` + адаптер `MailboxImapAdapter` (IMAP4_SSL или STARTTLS, незашифрованного режима нет; таймаут `MAIL_IMAP_TIMEOUT` 60 с; поиск `UID last+1:*` по `last_seen_uid`, смена UIDVALIDITY — полная сверка; лимит 100 писем за цикл), Celery-задача `mail.tasks.poll_mailboxes` + Beat (тик 1 мин; интервал ящика `poll_interval`, по умолчанию 300 с), лок `mail:poll:<id>` (пространство ключей отдельно от P-2). Письмо разбирается существующим парсером `mail/domain/eml.py::parse_eml` и создаётся общим сервисом `_create_mailbox_email` (на него переведён и ручной `import_eml`): `mailbox` = ящик, `email_account` = NULL — одна семантика «рабочая переписка». Дедуп: предварительный поиск по Message-ID в компании + частичный уникальный индекс `(company, message_id) WHERE mailbox IS NOT NULL`; `IntegrityError` гонки — дубль, не падение. Классификация — как в ручном завозе (`classify_email`/`get_mail_classify_provider`, только `suggested_category`, порог 0.6, В12, запись в `LLMCallLog` в т.ч. при ошибке); суточный лимит `MAIL_CLASSIFY_DAILY_LIMIT` (проект-level, по умолчанию 1000; 0 — без лимита): сверх лимита письмо СОБИРАЕТСЯ, но без LLM-подсказки и ждёт владельца в очереди подтверждения. Отказоустойчивость: ошибка подключения/аутентификации/ключа не роняет задачу; `failure_count`, после `MAIL_MAILBOX_FAILURE_THRESHOLD` (3) подряд неудач ящик → `disabled` + `last_error` + ERROR в журнал; успешный цикл сбрасывает счётчик; таймауты сети; тела писем/вложения не логируются. UI: `/mail/mailboxes/` и карточка `/mail/mailboxes/<id>/` — реквизиты подключения, статус последнего сбора (когда/сколько новых/ошибка), кнопка «Проверить подключение» (синхронный IMAP-логин без сбора); ссылки «Мои ящики» в реестре, очереди и импорте. Микро-фикс М-3-UI (ре-аудит P-7а): блок `{% if messages %}` в `import_eml.html` + тест нейтрального сообщения о чужом дубле. Запреты соблюдены: SMTP (P-7в) и обмен (P-7г) не реализованы; промпты v1–v4, `fake_classify`, порог 0.6, В12 и сборщик P-2 (`EmailAccount`) не менялись. Тесты: mail **337/337 OK** (+28 в `mail/tests/test_p7b_poller.py`, `test_p7b_secret.py`, `test_p7b_ui.py`, `test_p7b_adapter.py`), `check` — 0 issues, `makemigrations --check` — no changes. ARCHITECTURE 1.18 (разделы 10.2/10.4/10.6/10.9). Коммиты: `a4af829` (код, тесты, ARCHITECTURE 1.18) + docs-коммит (этот журнал); пуш `origin/p2` — после docs-коммита (см. отчёт `docs/patches/mail-p6/отчёт_P7b.md`).

### 05.12.2026 — P-7а-fix: закрытие находок аудита P-7а (IDOR, семантика писем без ящика, дедуп)

Исправлены находки аудита P-7а (К-1 критично, В-1/В-2 важно, М-1..М-4 мелочь). `_get_visible_email` больше не имеет fallback «по компании»: карточка и все POST-действия (category/spam/classify/assign, create-task/register-document/forward) доступны только через `visible_emails`, поэтому pdo/gip/manager/admin не видят чужие неподтверждённые письма. Письма без ящика разделены: legacy P-2 (`email_account` заполнен) — прежние правила; осиротевший ручной завоз (`mailbox` NULL после удаления ящика, `email_account` NULL) — только администратор/суперюзер, владелец не подтверждает; задания от таких писем обычным ролям не показываются. Миграция `mail/0008` — частичный уникальный индекс `(company, message_id) WHERE mailbox IS NOT NULL`; `import_eml` обрабатывает `IntegrityError` гонки как дубль; чужой дубль не раскрывает `registered_no`. Вложения фильтруются по `visible_emails`; `parse_due_date` принимает дату только при ключевом слове срока. ARCHITECTURE 1.17, тесты mail **309/309 OK** (+10 в `mail/tests/test_p7a_fix.py`), `check` — 0 issues, `makemigrations --check` — no changes.

### 05.12.2026 — Волна P, этап P-6а (в документации — P-7а): каркас почтового потока рабочей переписки

Реализован по заданию «P-6а»; после перенумерации P-DOC-2 (`48620c4`, Спека ред. 5) тот же этап в документации — P-7а. Состав: модели `Mailbox` (рабочий ящик сотрудника — владелец переписки, **без креденшелов**: пароль/IMAP/SMTP — P-7б) и `MailTask` (задание из письма: объект, ответственный, срок, статусы новое/в работе/готово, вычисляемая просрочка), поля `IncomingEmail` (`mailbox`, `to_addresses`, `suggested_object`, `binding_confirmed_by/at`; `email_account` допускает NULL для ручного завоза); stdlib-парсер `.eml` (`mail/domain/eml.py`: Message-ID, тема RFC 2047, from/to, дата, plain/multipart, html→text, понятная ошибка на битом файле); сервисы — завоз с дедупом по Message-ID в компании и синхронной классификацией существующим провайдером (порог 0.6, В12: только подсказка, журнал `LLMCallLog`, связь письма с журналом и при ошибке — P-5h), очередь подтверждения владельца (SPAM-подсказка в очередь не попадает), подтверждение привязки одним действием (объект = существующая карточка `storage.Project`, категория, ответственный; для TASK_REQUEST — задание, срок эвристикой «срок до ДД.ММ.ГГГГ» и близкими формами), досье объекта и «мои задания»; UI — `/mail/import/`, `/mail/queue/`, `/mail/<id>/confirm-binding/`, `/mail/objects/<id>/dossier/`, `/mail/my-tasks/` в существующих стилях; команда `manage.py import_eml`; миграция `mail/0007`. Права: неподтверждённые письма видит только владелец ящика; досье — владелец ящика (письма объекта из его ящика), ответственный задания по объекту, pdo/admin; посторонний — 403. Объект: отдельная сущность «объект» не вводилась — используется карточка `storage.Project`; в dev-БД объекта «Северный» не было — создана карточка `СЕВ-01` «ЖК «Северный»» (компания «Тестовая компания»). IMAP-поллер и SMTP-отправка НЕ реализованы (P-7б/в), креденшелы не создавались; промпты v1–v4, порог 0.6, В12 и `fake_classify` не менялись. Тесты: mail **299/299 OK** (+37 новых в `mail/tests/test_p6a.py`), `check` — 0 issues, `makemigrations --check` — No changes. Отчёт — `docs/patches/mail-p6/отчёт_P6a.md`. Коммиты: `d46ca18` (код и тесты), отдельный docs-коммит (этот отчёт, ARCHITECTURE 1.16, PROGRESS).

### 04.12.2026. Документный патч стратегической сверки принят. Консолидированный патч (К10 + сверка с «Фарватером») закоммичен: 8d0c28d — Спека ред. 4 (решения №1–14: численность 300, контрагенты в T, лист ознакомления и замещение, отказы №6а/№8–№11, фиксация меню «Почта», п. 6.4 снят), ARCHITECTURE 1.14, единый файл формулировок docs/patches/strategic/TZ_правки_формулировки.md. Внесение в docx ТЗ 3.0 выполнено агентом правки: 14 из 16 блоков, 5 замен + 13 вставок, все якоря найдены дословно, 15/15 проверок зелёные, 38221db. Отклонения: №5 адресован в 3.1/3.6 (не 3.10), №1 — сверка без правки, №12 — только ARCHITECTURE. П. 16 (формулировка ОРД) — отложенное решение владельца. Далее: приёмка P-5, затем P-6.

### 04.12.2026 — Повторная приёмка P-2/P-3 на локальной среде (Windows, PG 16 + pgvector): test mail 144/144 OK; регресс 116/116 OK; ядерные пути P-3 76/76 OK; manage.py check 0 issues; makemigrations --check — No changes detected. Фиксы D1–D4 сверены в коде, корпус P-2 (1000 писем) и свёрка дублей без замечаний. PR #11 влит в p2. D5 — принят как переходный допуск, закрытие после smoke-прогона reencrypt_mail_secrets. Вердикт: ПРИНЯТЬ.

### 03.12.2026 — Волна P, этап P-3: конвертации «письмо → задание/документ» (патч у владельца)

P-3 выполнен Аудитором на ветке `p2` (поверх P-2, отдельный патч от дерева P-2), без коммитов. Состав: сняты заглушки 501 — «Создать задание» (форма с предзаполнением тема→название, текст→описание 2000 знаков, срок письма→срок; POST → задание DRAFT ядра DesignTask, EmailTaskLink, письмо → in_task), «Зарегистрировать документ» (вложения письма → версии одного документа через `upload_document`, EmailDocumentLink, письмо → registered), «Перенаправить» (черновик «Fwd: …» с цитатой, related_object — письмо), карточка исходящего `/mail/outgoing/<id>/` с явной отправкой (ГИП/РО, «ИСХ-YY-N») и «Ответить письмом» из карточки задания (блок «Источники», черновик «Re: …», related_object — задание). Право конвертаций — `can_convert_email` = MAIL_PDO_ROLES (pdo готовит черновики, отправляет ГИП/РО). Решения/отклонения (§10.8 ARCHITECTURE.md, отчёт `docs/patches/P-3_отчёт.md`): задание создаётся напрямую в сервисе mail (storage.create_task требует write-доступ к разделу, которого у ПДО нет); `upload_document` вызывается с skip-флагами (прецедент RFI) — точечный синх ядра: зонная проверка существующего документа приведена в соответствие со `skip_zone_check`; открытый вопрос владельцу — `check_read_permission` не включает pdo (ПДО регистрирует документ, карточку документа ядра открыть не может). Тесты: mail 142/142 (+30 конвертации: pdo+, регресс gip/manager/admin, отказ developer/customer, мультитенантность, UI-путь «письмо → два задания → ответ исх. письмом»), целевой регресс 116/116, RFI/оборот 76/76 (вызывающие upload_document). MailRule не тронута (заморожена до P-5).

### 03.12.2026 — Волна P, этап P-2: сбор почты и транспорт (патч у владельца)

P-2 выполнен Аудитором на ветке `p2` от `p2-standby` (`a1d7563`), без коммитов — патч `git diff --binary` от `origin/p2-standby`, пуш за владельцем. Состав: `ImapSmtpAdapter` (IMAP4_SSL 993; SMTP 465 SSL / 587 STARTTLS; поиск «UID last+1:*» по watermark, смена UIDVALIDITY — полная сверка; лимиты 100 писем/цикл и 25 МБ вложение — сверх заглушка с путём к исходному письму); Celery `mail.tasks.fetch_mail_all` + Beat (тик 1 мин, интервал ящика — `poll_interval`); лок цикла — порт `FetchLock`, боевой `RedisFetchLock` на redis-py (ключ `mail:fetch:<id>`, TTL = poll_interval × 2; Redis недоступен → пропуск, fail-safe), тестовый `LocalFetchLock` (правило 7); шифрование секрета — Fernet (`mail/domain/crypto.py`), ключ `MAIL_SECRET_KEY` из окружения, fail-closed: без ключа сбор/отправка не стартуют, открытый секрет в БД не пишется; алерты останова — после 3 подряд неудач email через `storage.tasks.send_notification_email` на `MAIL_ALERT_EMAIL` + ERROR в лог, один на инцидент, вебхук отложен; кнопка ручного сбора (POST `/mail/fetch/`, MAIL_PDO_ROLES) и бейдж «сбор остановлен N минут»; команда `reencrypt_mail_secrets` (дошифровка legacy / ротация). Миграции `mail/0002` (watermark + счётчики останова) и `mail/0003` (smtp_host/smtp_port — SMTP-сервер может отличаться от IMAP, вскрыто смоук-тестом). Живой смоук-тест тестового ящика владельца (IMAP 993 + SMTP 587 STARTTLS, письмо доставлено и собрано назад, секрет в БД — только Fernet-токен) — в отчёте `docs/patches/P-2_отчёт.md`; креды в код/патч не зашиты. Тесты: mail 112/112 (42 старых + 70 новых), целевой регресс 116/116; ARCHITECTURE.md §10 синхронизирована. MailRule не тронута (заморожена до P-5).

### 03.12.2026 — Волна P, стенд P-2 закрыт; AGENTS.md v1.2

Стенд P-2 закрыт: коммит `4d540e0` — env-заготовка `MAIL_SECRET_KEY` и чек-лист приёмки (`docs/patches/P-2_стенд.md`); коммит `2cbddd4` — одобренный пин `cryptography==50.0.2`, слот `MAIL_ALERT_EMAIL` и канал алертов. Контракт: `MAIL_SECRET_KEY` fail-closed (без ключа сбор/отправка не стартуют, открытый секрет в БД не пишется); алерты — email через существующий SMTP-контур уведомлений + запись `ERROR` в лог, вебхук отложен. AGENTS.md обновлён до v1.2 (роли агентов конвейера волны P) — коммит `0c51217`, ветка `p2-standby`, пуш за владельцем. Следующий шаг: пакет P-2+P-3 у Аудитора.

### 02.12.2026 — Волна P, этап P-1: почтовый контур К10 принят и влит

Первый этап волны P (Спека 3.0, контур К10 «Внешняя почта»): приложение `mail/` — 7 моделей (`EmailAccount`, `IncomingEmail`, `EmailAttachment`, `OutgoingEmail`, `EmailTaskLink`, `EmailDocumentLink`, `EmailNumberRegistry`), доменные сервисы (сбор из `RawEmail` с идемпотентностью по `(email_account, message_id)`, вложения → FileStorage + SHA-256, номера «П-YY-N»/«ИСХ-YY-N» на компанию, матрица статусов, права, восстановимый «спам»), порт `MailTransport` (`Protocol`) + `NullTransport` (ImapSmtpAdapter — P-2), HTMX-реестр «Почта» с фильтрами, карточка письма, заглушки 501 для конвертаций P-3. Регистрация в `settings`/`urls`, `django.contrib.postgres` (GIN), ARCHITECTURE.md 1.11, райдер-фикс шаблона `ai_checks`.

1. **Приёмка Координатора:** путь «сбор → карточка → фильтры», мультитенантность и идемпотентность проверены end-to-end; найден дефект MAJOR — фильтр «Исполнитель» отдавал 500 (`ValueError: Must be "User" instance`, `UserProfile`-queryset в фильтре по FK на `User`). Отчёт — `docs/patches/P-1_приёмка.md`, скрины — `docs/patches/p1-acceptance/`.
2. **P-1.1 (доработка):** фильтр `assigned_to` переведён на `User`-queryset в скоупе компании, подписи опций — ФИО, +3 HTTP-теста (`docs/patches/P-1.1_сводка.md`); патч переиздан от `eafa188`.
3. **Коммит `bd0960d`:** 35 файлов — `mail/` + миграция `0001_initial` (7 моделей, uniq `(email_account, message_id)`, индекс `(company, status, received_at)`, GIN по телу письма), `docs/patches/*`, `sod_core/settings.py`, `sod_core/urls.py`, `docs/ARCHITECTURE.md`, шаблон ai_checks. Пуш в main выполнен.
4. **Проверки:** `manage.py check` — 0 замечаний; `mail` — 38/38 OK (14+6+4+14); целевой регресс — 116/116; CI `tests` (run `46955084376`) — 1336 тестов, OK (`skipped=1`).
5. **Регенерация дизайн-токенов (`d904ab8`):** маршрут `/mail/` смещает bypass-список Service Worker; `python scripts/build_design_tokens.py` добавил `/mail/`, `/attachments/`, `/rvi/`; CI `design-tokens` зелёный.
6. **Известные шумы CI:** аннотация Node 20 deprecation, «нет сети» в `ai_checks/tests/test_reports.py:129` (внедряется самим тестом), сообщения сервисного контейнера PostgreSQL.
7. **Отложено по плану:** P-2 — ImapSmtpAdapter, Celery/Beat, шифрование секрета (в P-1 секрет хранится открытым текстом, боевые ящики не подключались); P-3 — конвертации «Создать задание / Зарегистрировать документ / Перенаправить»; P-4 — MCP-сервер; P-5 — LLM-сортировка; P-6 — заполнение `search_vector`, OCR вложений.
8. **Вопросы владельцу (из отчёта P-1):** роль ПДО в `UserProfile` (в коде отсутствует, права ПДО временно у связки ГИП/РО/админ); `LLMCallLog.Purpose` для классификации почты; момент присвоения «П-YY-N»; набор `ocr_status`; судьба `storage.MailRule`.

### 02.12.2026 — Волна 7 закрыта

Волна 7 закрыта по коду, дефектам ручной приёмки и прогонам. Миграций нет; полный набор — один прогон в CI (п. 4); пуш — за владельцем.

1. **Кодовая часть — 9 коммитов `07945a4…ee8c5b1`:** сентинел автопрогонов; устранение N+1 в очереди согласования (`6122aa7`: 31 запрос при пороге 33, `CaptureQueriesContext`); единообразный перехват блокирующего итога C при `submit_review` (`ee8c5b1`: `ValueError(APPROVAL_BLOCKED_MESSAGE)`, `test_zones` обновлён).
2. **Дефекты ручного тестирования — 3 коммита `a701066`/`2df40f0`/`418e362`:**
   - DnD-загрузка передаёт файл в модал (`DataTransfer` + fallback `pendingUploadFiles`);
   - причина версии «Исходная версия»: `initial` вне `choices` поля модели, доступна только документу без версий, без РВИ и без текста;
   - правило РВИ — только для согласованных документов на «На согласовании» и дальше; первая версия изменением не является (граница — `current_version_id`);
   - адаптированы 4 теста со старым правилом — без ослабления проверок.
3. **Хвост CI №43 — фикс timezone-флейка `test_w5_originals` (`007e3c6`):** сравнение приведено к локальной бизнес-дате (`timezone.localtime(...).date()` против `timezone.localdate()`); правило для новых тестов — даты только timezone-устойчивые, без сравнения UTC-метки с `localdate()`.
4. **Финальная база:** 1298 тестов, 0 сбоев, 0 ошибок, `skipped=1`; CI №44 (run `46750431670`) — зелёный.
5. **Известные шумы CI (документированы как не-падения):** аннотация Node 20 deprecation (`.github`) — предупреждение раннера; «нет сети» в `ai_checks/tests/test_reports.py:129` — `BrokenProvider` внедряется самим тестом, тест зелёный; сообщения контейнера сервиса PostgreSQL (duplicate key, check constraints) в логах — ожидаемый вывод тестов.

### 01.12.2026 — Волна 7, дефекты ручной приёмки: загрузка документа

- **Задание 1 (DnD → модал).** Диагноз: связка сломана не волной 7 — файлы в
  модалку с 079c435 (волна 0, п. 5) кладутся только в `pendingUploadFiles`,
  поле `#uploadModalFile` остаётся пустым, а его `required` (с 4ac35f1)
  блокирует submit на нативной валидации браузера — обработчик submit не
  срабатывает и fallback не достигается. Правка `static/js/app.js`: при
  drop-событии файлы переносятся в само поле через конструируемый
  `DataTransfer` (модал открывается с предзаполненным «Файл»), при
  недоступном DataTransfer `required` снимается (запасной путь submit
  сохранён), выбор синхронизируется с подсказкой «несколько», закрытие
  модалки очищает поле. Регрессия — контракты в `test_w2_dnd.py`
  (класс `DndUploadModalFilePassingTests`, без браузера, стиль W2-4).
- **Задание 2 (причина «Исходная версия»).** Симптом: для первой версии в
  словаре причин нет значения — подставлялось «Другое» с обязательным
  текстом. `VERSION_REASON_CHOICES` остаётся choices поля модели (изменение
  choices генерирует миграцию — регламент волны её запрещает); причина
  добавлена в словарь валидации/UI `VERSION_REASON_CHOICES_UI`
  (`storage/domain/models.py`), отображение — явный
  `DocumentVersion.get_reason_type_display()`. `upload_document` принимает
  `initial` только для документа без единой версии; источник — отказ;
  текст/листы/состав не требуются. Модал и `syncReasonFields` (app.js)
  скрывают блок «Источник причины» для `initial`. В админке `reason_type`
  переведён в readonly (форма админки не знает значение вне choices).
  Регрессии — `test_w7_correction_upload.py` (сервис + AJAX-view).
- **Задание 3 (правило РВИ).** Решение владельца 01.12.2026: РВИ — основание
  изменения; пока документ не согласован, РВИ не требуется ни для какой
  загрузки; этап «В разработке» — никогда, включая статусы А/В (допуск к
  подаче, не основание); исходная (первая) версия — всегда без РВИ.
  Граница «согласован» сверена со Спекой 3.7/кейсом 13 (условие «итог A/B
  в охвате SHARED+» — без изменений); дефект «вьюха требует РВИ для
  исходной загрузки» воспроизведён: карточка без единой версии в охвате
  (совпавший шифр/скрытая корзина) отклоняла первую загрузку сообщением
  об основании. `upload_document`: блок РВИ выполняется только при наличии
  предыдущей версии (`current_version_id` с short-circuit, лишнего
  запроса в общем случае нет); `change_permission_required` не менялась.
  Подпись селекта РВИ в `_upload_modal.html` приведена к правилу.
  **Конфликт со старыми тестами (зафиксирован, не молча):** две фикстуры
  подавали РВИ на первую загрузку в карточку без версий —
  `test_w4_rvi_print.DocumentChangeTableTests` (consumption, форма 10) и
  `test_w5_circulation.AutoCloseCopyIssuesTests` ×2 — адаптированы
  сейдом исходной версии (сценарный смысл сохранён: расход со второй
  версии).   Прогоны целевых наборов (--parallel 1): w7_correction_upload +
  w4_rvi_triggers + zones 89/89; w2_dnd + w2_orm_queries 39/39 (страж
  зелёный); w4_change_permissions + w0_p5–p8 + w0_audit3 — зелёные,
  w4_rvi_print после адаптации фикстур 21/21; w5_circulation +
  w5_originals + services + w7_suitability 68/68;
  audit6 + sprint5 + sprint8 + t8_core + t8_ultimate + views +
  w1_open_set + w2_notifications — OK. `manage.py check` — 0 issues;
  `makemigrations --check --dry-run` — no changes; `py_compile` — OK.
  Пуш — за владельцем.

### 02.12.2026 — Волна 7, хвост CI №43: timezone-флейк в `test_w5_originals`

- Сбой CI №43: `ApproveCreatesOriginalTests.test_approve_creates_original_with_sha256_and_inventory` — `AssertionError: date(2026,12,1) != date(2026,12,2)`. Тест сравнивал `original.recorded_at.date()` (метка хранится в UTC, `USE_TZ=True`) с `timezone.localdate()` (МСК): прогон, стартовавший после 21:00 UTC, попадает на следующую локальную дату. Дефект теста, не production-кода; тот же сбой уже отмечался 30.11.2026 (см. ниже запись о вёрстке печати РВИ).
- Фикс — форма «дата записи по локальному времени»: `timezone.localtime(original.recorded_at).date() == timezone.localdate()` (+ комментарий). Обоснование: в проекте бизнес-дата (`TIME_ZONE=Europe/Moscow`) уже задаёт год инвентарного номера в этой же проверке (`_next_change_permission_original_number` → `timezone.localdate().year`), а форма «обе стороны в UTC» дала бы ложное расхождение с номером в ту же пограничную ночь. Правка одна; других сравнений `recorded_at.date()` с `localdate()` в файле и репозитории нет (grep), остальные тесты файла не менялись.
- Проверки: `test_w5_originals` серийно (`--parallel 1`) — 11/11 OK; прогон шёл в 00:2x МСК = 21:2x UTC 1 дек, т.е. ровно в граничном окне, где старый assert падал. `py_compile` — OK. Полный прогон не запускался.
- Ветка `main`, один коммит «test: устойчивое к часовому поясу сравнение даты записи оригинала» (см. `git log`); пуш — за владельцем.

### 01.12.2026 — Волна 7, патч «зелёный CI»: регрессии прогона №40

- Первый серийный прогон (`--parallel 1`): 4 сбоя, 26 ошибок. 23 ошибки — один регресс волны 7: `c99cd99` (ликвидация as_built) заменил `suitability == 'S0'` на `''` в `Document.state_from_projection`, но вызовы в `update_internal_status` и `Document._set_projection` продолжали передавать `'S0'`; переходы WIP падали с `ValueError: Неизвестное состояние`. Исправлено `'S0' → ''`; дополнительно `_apply_state` передаёт пустую пригодность как `None`, а блокирующий итог C при submit_review проверяется до `validate_transition` (точное сообщение). Коммит `188cd87`.
- N+1 стража w2: 41 против 33. Источник — `outcomes._was_considered` (2 EXISTS на документ) в расчёте `suitability_code` каждой строки реестра. Добавлены аннотации `has_approval_entry`/`has_active_issue` (`Exists`) в `get_project_documents_queryset`; `_was_considered` читает аннотации. Замер: 33/41 → 31/31 (`CaptureQueriesContext`), страж зелёный. Коммит `6122aa7`.
- 3 ошибки локальной среды (в CI Linux не воспроизводятся): `create_demo_project` писал emoji в cp1251 stdout; `test_sprint8` читал `tokens.json` без encoding. Тесты сделаны герметичными (`StringIO`, `encoding='utf-8')`: коммит `2f1e342`. Сбой `test_gui` 13≠12 — устаревшее ожидание после удаления колонки `review_result` (коммит `2f1e342`).
- РВИ: графа 17 «Лист» — «1» на одностраничном, прочерк на первом листе многостраничного, номер на 9а (`first_sheet_label`, PDF + HTML); `ARCHITECTURE.md` — «A4 альбомная» → «A4 книжная». Коммит `ba67b45`.
- Нумерация изменений учитывает черновики (max по draft/approved/annulled + 1); «дыра» после удаления черновика зафиксирована как ожидаемая. Коммит `a4164b2`.
- Вернут герметичный `test_llm_error_summary_text` (BrokenProvider внедряется тестом, env-конфиг не участвует). Коммит `6f5f59f`.
- Целевые серийные наборы (13 модулей: все падавшие + `test_w2_orm_queries`, `test_w4_rvi_print`, `test_w5_originals`): 206/206 OK; `makemigrations --check --dry-run` — no changes; `py_compile` — OK. Полный прогон локально не повторялся (финальная верификация — CI после пуша). Ветка `main`, push не выполнен (владелец).
- Хвост CI №41: `test_zones.VirtualZoneTest.test_submit_review_blocked_by_open_issues` ожидал `ValidationError`, тогда как единый путь блокирующего C (`test_w0_p6`, `update_internal_status`, загрузка в PUBLISHED) даёт `ValueError(APPROVAL_BLOCKED_MESSAGE)`; view `DocumentWorkflowActionView` перехватывает и `ValidationError`, и `ValueError` в 400, 500 нет. Ожидание теста приведено к `ValueError(APPROVAL_BLOCKED_MESSAGE)`; production-код не менялся. Коммит: один фикс-коммит после `c41bcc3` (см. `git log`). Целевой прогон `test_zones` + `test_w0_p6` + `test_w1_open_set` + `test_t8_core` — 110/110 OK.

### 30.11.2026 — Волна 7, вторая приёмка владельцем: печать РВИ и шапка карточки

- **Задание 1 (печать РВИ).** Диагноз: разбивка двухступенчатая — `build_change_permission_pages` (`rvi_print.py`) группирует строки по оценке высоты, шаблон рендерит каждую группу отдельным `.rvi-page` 210×297 мм с `page-break-after: always`. Коммит `1688c89` поднял штамп формы 9 на 15 мм (`margin-bottom:15mm`) и на те же 15 мм уменьшил `RVI_FIRST_PAGE_CAPACITY_MM` (216 → 201 мм): суммарная высота листа не изменилась, но документы с оценкой 201…216 мм стали получать лист 9а. На листах 9а шаблон безусловно рисовал шапку и форму 3 (блок с графами «Обозначение 1-26 / Наименование»); форма 3 (y 5…20) накладывалась на полосу «Лист» (y 5…15), а `.rvi-page` не был защищён от разрыва, поэтому блок уезжал к границе листа. В PDF формы 3 нет — дефекта не было.
- Решение (только HTML-шаблон): шапка получила роли `data-role="rvi-header-9"` / `rvi-header-9a` (9а — только листы 2+); зона данных зафиксирована по высоте (`.rvi-data`: 222 мм первый лист до y 40, 247 мм листы 9а до y 15), поэтому строки не сдвигают штамп; форма 3 оставлена только на первом листе (y 5…20) и больше не накладывается на полосу 9а; печатный лист неделим (`break-inside: avoid`, `break-before/after: page`).
- Верификация (test client + Chromium print): синтетический документ на 40 строк — 4 листа; лист 1 — шапка формы 9, штамп y 20…40, форма 3 y 5…20, полосы 9а нет; листы 2–4 — каждый со своей шапкой 9а, полоса «Лист» y 5…15, формы 3 нет; печать в PDF — 4 страницы без переезда блоков. Разметка по страницам проверена по `data-role` и координатам.
- **Задание 2 (дубль статуса).** В шапке карточки убран чип «Статус документа» (он повторял полосу «Итог согласования», т.к. после задания Б показывал suitability). Проверено: в `search.html` чипа нет; в реестре «Статус документа» — только подпись фильтра/колонки/тумблера, полосы «Итог согласования» нет, дубля не создаёт. Логика не менялась.
- **Задание 3 (строки версии и журнал).** Из полосы версии убраны «Версия vN:» и бейдж типа причины (дубль чипа «Тип» и селектора версии); полоса рендерится только при содержательной причине/составе изменений — у документа «Том ЭОМ Баня-02.11.2026» v1 (legacy-причина скрыта) её нет. «Запись изменений» уже свёрнута (`<details>` без `open`) — подтверждено, изменений не потребовалось.
- Проверки: `manage.py check` — 0 issues; `test_w7_suitability` — 14/14; `test_zones` — 55/55; `test_w4_rvi_print` + `test_w5_originals` — 28/28; `makemigrations --check --dry-run` — no changes. Первый прогон RVI/originals в 00:09 MSK упал только на календарной границе в `test_w5_originals` (`recorded_at.date()` UTC = 29.11, `timezone.localdate()` MSK = 30.11); повтор с `TIME_ZONE=UTC` (временный settings вне репозитория) — 28/28 OK, код не менялся. Python-файлы не менялись — `py_compile` неприменим.

### 29.11.2026 — Волна 7, задание Д: вёрстка печати РВИ (регресс ЧАСТИ 0)

- Диагноз: регресс коммита `131e72d` (ЧАСТЬ 0). Блок формы 3 добавлен в `.rvi-frame` с `bottom:5mm` — по листу y 10…25 мм, поверх нижнего штампа формы 9 (y 5…25 мм); две строки по 5 мм не заполняли 15-мм полосу основной надписи. Воспроизведение: `/rvi/<id>/print/` через test client — 200, блоки `rvi-form3` и `rvi-bottom` в разметке до/после.
- Решение (только HTML-печать; PDF-генератор не менялся): основная надпись формы 3 — y 5…20 мм (`bottom:0`, высота 15 мм, строки 7,5 мм), нижний штамп формы 9 поднят на y 20…40 мм (`margin-bottom:15mm`), вертикали зоны данных — до y 40 мм; оценка вместимости первой страницы уменьшена на 15 мм (`RVI_FORM3_HEIGHT_MM`) для корректной разбивки.
- Проверки: `test_w4_rvi_print` + `test_w5_originals` — 28/28 OK; `manage.py check` — 0 issues. PDF-выгрузка формы 3 не содержит — это отдельный дефект (не регресс ЧАСТИ 0), кандидат в мини-волну.

### 29.11.2026 — Волна 7, задания В+Г: legacy-причина версии и компактная шапка карточки

- В: `DocumentVersion.reason_text_display` возвращает пустую строку для пустого значения и для legacy-текста миграции 0041 («Причина не фиксировалась до волны 0»); содержательная причина показывается как прежде. Карточка (строка «Версия v…» и журнал изменений) и поиск используют это свойство. Миграция 0041 не менялась, значение в БД сохраняется — `test_w0_p5` не затронут.
- Г: шапка `.doc-info-bar` — `flex-nowrap`, `gap-2`, `py-1`, чипы `text-nowrap`; длинное пояснение статуса убрано из строки (осталось в `title`). Чипы и бейдж итога стоят в одну строку, высота шапки сокращена; бизнес-логика не менялась.

### 29.11.2026 — Волна 7, задание Б: единый словарь вердикта (без слова «утверждено»)

- Диагноз: чип «Статус документа» (`document_detail.html:121`) вызывает `get_suitability_code_display()` → `outcomes.suitability_display()`. `_stage()` относил все состояния, кроме SHARED, к `published`; поэтому B у документа «В разработке» подписывался «Утверждено с замечаниями». Источник пересортицы — подписи, а не данные вердикта.
- Решение (решение Координатора, приёмка 29.11.2026): `suitability_display` не зависит от этапа — A «Согласовано», B «Согласовано с замечаниями», C «Есть критические замечания», И «Прилагаемый», `''` — прочерк. Метки `Document.SUITABILITY_CHOICES` и пояснения `SUITABILITY_DESCRIPTIONS` приведены к тому же словарю (фильтр, колонка реестра, тултип). «Утверждено» остаётся только за результатом действия «Утвердить» (workflow `publish`, `STATE_APPROVED`) и за утверждением РВИ.
- `test_case_06` ожидает «Согласовано с замечаниями»; Спека волны 7 (2.6, 5.0.1–5.0.2, 5.2, тесты 6/14) обновлена с пометкой «правка по решению Координатора»; `docs/help/documents.md` синхронизирован.
- Grep «Утверждено/Утверждён»: подписи вердикта не содержат; остальные вхождения — статус РВИ, `STATE_APPROVED`, миграции (не правятся), статусы жизненного цикла в help.

### 29.11.2026 — Волна 7, приёмка владельцем: задание А — утечка служебного текста в шапке карточки

- Причина: в `storage/adapters/templates/storage/document_detail.html:133–134` был многострочный `{# … #}`; Django-лексер (`tag_re` без `re.DOTALL`) не считает такой блок комментарием, поэтому текст «# Факт переопределения сохраняется… (аудит C4-2). #» рендерился в строке «Итог согласования». Комментарий убран, условие бейджа «переопределено ГИПом» сохранено, мёртвая ветка состояния `as_built` удалена.
- Grep по шаблонам: других многострочных `{# … #}` нет; `UI-аудит` в `_upload_modal.html:2` находится внутри `{% comment %}` и не рендерится. Пользовательский бейдж «переопределено ГИПом» оставлен (он показывает факт переопределения, пояснение — в `title`).
- Проверки: рендер карточки через test client — служебного текста нет; `manage.py check` — 0 issues.

### 29.11.2026 — Волна 7: закрытие ожиданий S-кодов в тестах

- `storage/tests/test_zones.py`: ожидания `S3`/`S0` заменены на фактическую семантику W7 — `''` (документ не рассматривался: нет замечаний и нет записи журнала) в сценариях submit_review/return_wip; `'A'` для approved/archived уже соответствовал. В тесте DnD из PUBLISHED фикстура дополнена записью одобрения (`ChangeSetEntry`), иначе прямой `state=approved` без журнала даёт `''`.
- Там же тип ожидаемого исключения при блокирующем замечании: `ValueError` → `ValidationError` (фактически `validate_transition`).
- Остальные вхождения S-кодов вне зоны: `test_sprint5.py:278` — шифр документа `S0-1` (не вердикт); `test_s3_sync.py:1` — «S3 Data Lake» (не suitability); `test_w7_suitability.py:156,158` — негативные проверки сеттера (`S1`/`CR` отклоняются) — без изменений.
- Прогоны: `storage.tests.test_zones` — 55/55 OK; `storage.tests.test_w7_suitability` — 14/14 OK. Пуш не выполнялся.

### 29.11.2026 — Волна 7, горячий фикс: пропущенные читатели `review_result`

- Причина: после миграции 0052 страница `/projects/1/` падала `AttributeError: 'Document' object has no attribute 'review_result'` в `services.review_result_code` (через `ProjectDetailView`).
- Полная повторная инвентаризация (код, шаблоны, админка, таблицы, фильтры, тесты; производные имена) выявила и закрыла: функции `review_result_code`/`review_result_display`, ключи `_document_row`, ветку фильтра по `MANUAL_REVIEW_CODES` (сервис и `DocumentFilter`), колонку `DocumentTable` и `render_review_result`, контекст `DocumentDetailView`, блок «Результат проверки» в `document_detail.html`, строку `review_result` в записи одобрения, константы `REVIEW_RESULT_CHOICES`/`MANUAL_REVIEW_CODES`, устаревшие тесты W0.
- Сохранённые виды с колонкой `review_result` открываются: `LEGACY_VIEW_COLUMN_ALIASES` переводит ключ в живую колонку `suitability`.
- Проверки: `manage.py check` — 0 issues; `storage.tests.test_w7_suitability --parallel 4` — 14/14 OK. Полный suite — CI после пуша; пуш не выполнялся.

### 29.11.2026 — Волна 7, ЧАСТЬ 2б: чистка наследства, фикстура, `_was_considered` (3.2), кейс 11, ворота WIP→SHARED

- Снесено наследство отстранённого агента: удалены untracked-миграции `issues/0011–0015` (вне Спеки; модель `Issue` не менялась), файлы `issues/services.py`, `issues/models.py`, `issues/admin.py`, `storage/domain/services.py`, `storage/adapters/tables.py`, `storage/domain/outcomes.py`, `storage/tests/test_w7_suitability.py` возвращены к HEAD. Резервная копия миграций — `%TEMP%\kilo\archive\w7_rogue_issue_migrations\`.
- Факт HEAD: `Issue.document` — FK(Document, CASCADE, related_name='issues'), `Issue.version` — nullable FK; чтения замечаний идут через `document.issues`.
- `_was_considered` (Спека 3.2): (а) `ChangeSetEntry` с `entry_type` ∈ {'approval', 'result_override'} по `version__document` (запись загрузки `version_release` не считается) ИЛИ (б) `Issue` по документу со статусом ≠ `CANCELLED`. Метод модели делегирует единой реализации в `outcomes.py`.
- Кейс 11 переписан по Спеки 3.2(б): пустой черновик → '', с открытым некритическим замечанием → B, с критическим → C. В кейсах 3/4 фикстура дополнена открытым некритическим / закрытым замечанием (ожидания не менялись).
- Ворота WIP→SHARED: причина падения кейса 02 — `_apply_state(None, …)` (пользователь не передан → `can_transition` = False), а не итог B; в фикстуре — ГИП с членством проекта. Обнаружено, что для пары draft→in_review проверка итога C не срабатывала (в проекции `STATE_SHARED` целевой suitability пуст, а ветка `role == 'gip'` выходит до защитной проверки кодов). В `can_transition` добавлен явный гейт: WIP→SHARED блокируется только при `approval_outcome(document) == 'C'`; для «И» пропускается.
- Локальный прогон: `manage.py check` — 0 issues; `storage.tests.test_w7_suitability --parallel 4` — 14/14 OK. Полный suite — CI после пуша.
- Ветка `main` (продолжение цепочки `131e72d` → `c99cd99` → `7066516`); пуш не выполнялся; хеш коммита — в отчёте Координатора.
- **Требует решения Координатора:** миграции `issues/0011–0015` были применены в локальной БД `sod` (127.0.0.1:5433, 11 строк `issues_issue`). Откат `migrate issues 0010` невозможен без потери связи `document` (миграция 0011 удалила FK без переноса), поэтому не выполнялся; записи в `django_migrations` остались. Тестовая БД создаётся с нуля и не затронута.

### 28.11.2026 — Волна 4, шаг W4-4: аудит волны 4 (два независимых аудита)

- Два независимых аудита волны 4: расхождение по компоновке формы 9/9а устранено в W4-3c (миграция `0048`); остальные находки — MINOR/INFO, закрыты без изменения поведения печати.
- Ветка `w4-4-audit` от `origin/main`; пуш не выполнялся.

### 29.11.2026 — Волна 5, шаг W5-2: выдача электронных копий архивного документа по РВИ; печатный слой 9/9а по ГОСТ (регресс W5-2-b закрыт патчем 0001)

- Постановка пересмотрена владельцем: электронная копия архивного документа выдаётся только по утверждённому нерасходованному РВИ, связанному с документом (сервисный слой + HTMX UI, `storage/domain/services.py`, `storage/adapters/views.py`).
- Печатный слой форм 9/9а приведён к ГОСТ Р 21.101-2026 прил. К (решение владельца, вариант «а»): книжная A4 210×297, поля слева 20 (подшивка) и справа 5 мм; графы 1–3 — шапка НАД таблицей в 2 строки; таблица данных — 5 колонок (графы 4–8) «Изм.» 15, «Лист» 15, «Содержание изменения» 100, «Код» 15, «Примечание» 40 мм; блок согласований/нормоконтроля (графы 13–16) — вертикальный «Согласовано/Н.контр.» слева прочерками; графы 17/18 «Лист»/«Листов» из `build_change_permission_pages` (17 — со второго листа, на первом прочерк; 18 — общее число листов всегда); нижняя строка «Изм. внес» — автор и дата `created_at`, «Составил» — автор и дата `created_at`, «ГИП» и «Утв.» — ФИО и дата `approved_at` (dd.mm.yy), при отсутствии данных — прочерк; форма 9а — та же компоновка. PDF (reportlab) — та же геометрия.
- **Регресс W5-2-b:** дубль навигации РВИ — кнопка из верхнего хедера убрана (коммит `14e6091`); печатный слой реально закоммичен (`f264d08`), закрыт патчем 0001.
- Ветка `w5-2-copy-issue` от `origin/main` (d03c6f1). Push не выполнялся; проверки — `manage.py check`, `makemigrations --check --dry-run`, `compileall` по изменённым файлам. Прогоны тестов не выполнялись (правило владельца).
- CI: зелёный.

### 29.11.2026 — Волна 6, шаг W6-1: топбар мобильный

- Мобильная навигация топбара: `fix(ui): topbar navigation on mobile layout` (`b03b761`), merge `b784973` (ветка `fix/w6-1-topbar-mobile`).
- Ветка `fix/w6-1-topbar-mobile` отпочкована от `b784973`. Коммиты владельца уже запушены (origin/main = `8cafc03` до коммита доков); проверки — `manage.py check`, `compileall`.
- CI: зелёный.

### 29.11.2026 — Волна 6, шаг W6-3: портретная форма 9 по прил. К (CI #35 → #36)

- Форма 9 переведена на портретную ориентацию A4 210×297 по ГОСТ Р 21.101-2026 прил. К (`34eb2ba`); видимые наименования граф (`dbcbf4b`), структура PDF-шапки (`2548600`), листовая компоновка (`8cafc03`).
- Патчи 0001–0003 по прил. К применены; CI #35 → #36 зелёный.
- Ветка `fix/form9-portrait`, отпочкована от `b784973`; коммиты владельца запушены (origin/main = `8cafc03` до коммита доков); проверки — `manage.py check`, `compileall`.
- Коммиты: `34eb2ba` (W6-3), `dbcbf4b`, `2548600`, `8cafc03`.

### 29.11.2026 — Волна 6, шаг W6-3-g: правки печатных форм 9/9а по замечаниям к рендеру (задвоение, надписи полосы, штамп 9а)

- Серия правок на ветке `fix/form9-gost-markup` (поверх `fix/form9-portrait`, 34eb2ba; без пуша): листовая рамка и форма 9а (`6d4cba7`), нижний штамп (`8fa2e02`), штампы и боковая полоса (`770526e`), прилегание рамки и одинарные стыки (`27a023e`), устранение задвоения границ и штамп 9а (`d42822f`).
- Текущая правка (задвоение/надписи/штамп 9а): вертикали зоны данных центрированы на номинале (.rvi-vline margin-left −0.25pt — устранено задвоение с collapsed-границами ячеек при печати/увеличении); «Согласовано»/«Н. контр.» перенесены в свои ячейки (содержимое колонок 1–2 строки 30 мм полосы, прижаты к её нижней грани, HTML и PDF); возвращён штамп второго листа — полоса «Лист»/номер формы 9а (поле 165 + «Лист» 10 + номер 10 мм, y 5…15), вертикали граф доходят до её верхней линии.
- Проверки: `manage.py check`; тесты `storage.tests.test_w5_circulation` + `storage.tests.test_w4_rvi_print` (36 OK); пиксельная сверка рендеров HTML/PDF 300 dpi (одинарные вертикали на номинале 35/50/150/165 мм, надписи внутри ячеек 10…40 мм, полоса 9а с вертикалями 185/195 мм и непрерывными вертикалями граф).
- Ветка `fix/form9-gost-markup`; пуш не выполнялся.

- Модель `ChangePermissionOriginal` (`storage/domain/models.py`, миграция `0049_changepermissionoriginalregistry_and_more`): insert-only, FK на `ChangePermission`, файл PDF в существующем хранилище проекта (`change_permission_originals/<pk>/<type>.pdf`), `sha256`, сквозной инвентарный номер `ChangePermissionOriginalRegistry` (`select_for_update` на нумерации), `recorded_at`, `record_type` (утверждение/аннулирование); constraint — не более одной записи каждого типа на РВИ; `save`/`delete` запрещены после записи.
- Сервисы (`storage/domain/services.py`): `_next_change_permission_original_number`, `_write_change_permission_original` (генерация PDF формы 9/9а через существующий `build_change_permission_pdf`, SHA-256, инвентарный номер, дублирование хэша и номера в `ChangePermissionStatusLog` той же транзакцией); вызовы — в `approve_change_permission` (после утверждения) и `annul_change_permission` (после аннулирования, пометка «АННУЛИРОВАНО» в графе «Примечание» печатной формы — отдельная графа ГОСТ не предусмотрена, допускается запись в «Содержание изменения»/пометка вне формы; выбран вариант «Примечание» как наименее инвазивный для формы 9/9а).
- Повторное утверждение невозможно по модели W4-1; защита — явное `ValidationError` при попытке второй записи того же типа.
- Контроль целостности: `ChangePermissionOriginal.verify_sha256(data)` — сверка хэша текущего файла с записью (минимум для будущего просмотра архива, без UI).
- Инвентарная книга: админ-панель `ChangePermissionOriginalAdmin` (только чтение: permission, record_type, inventory_number, sha256, recorded_at), реестр `ChangePermissionOriginalRegistryAdmin`; в карточке РВИ список подлинников виден через `related_name='originals'` (без загрузок/удалений).
- Тесты: новый `storage/tests/test_w5_originals.py` (создание при утверждении/аннулировании, sha256, сквозной номер, невозможность повторной записи, запрет update/delete, сверка хэша ок/неок после подмены, статус-лог содержит хэш и номер, структура печатных строк 9/9а не сломана).
- Документация: `ARCHITECTURE.md` — раздел «Подлинники РВИ (W5-1)» (insert-only, точки записи, хэш, реестр инвентарных номеров); `MASTER_SPEC_2.0.md` — раздел 14 «Подлинники РВИ (архив организации)».
- Ветка `w5-1-originals` от `origin/main` (d03c6f1). Push не выполнялся; проверки — `manage.py check`, `makemigrations`, `makemigrations --check --dry-run` («No changes detected»), `compileall` по изменённым файлам. Прогоны тестов не выполнялись (правило владельца).

- Задача 1 — форма 9/9а по ГОСТ (`storage/adapters/rvi_print.py`, `storage/adapters/templates/storage/change_permission_print.html`): ориентация книжная — A4 210×297, поля слева 20 (подшивка) и справа 5 мм; графы 1–3 — шапка НАД таблицей в 2 строки («Разрешение»/(1), «Обозначение»/(2), «Наименование объекта строительства»/(3)), не колонки; таблица данных — 5 колонок (графы 4–8) «Изм.» 15, «Лист» 15, «Содержание изменения» 100, «Код» 15, «Примечание» 40 мм, наименования дословно; блок согласований/нормоконтроля (графы 13–16) — вертикальный «Согласовано/Н.контр.» слева прочерками, не горизонтальной таблицей снизу; графы 17/18 «Лист»/«Листов» заполняются из `build_change_permission_pages` (17 — со второго листа, на первом прочерк; 18 — общее число листов всегда); нижняя строка «Изм. внес» — автор и дата `created_at`, «Составил» — автор и дата `created_at`, «ГИП» и «Утв.» — ФИО и дата `approved_at` (dd.mm.yy), при отсутствии данных — прочерк; форма 9а — та же компоновка, примечания по ГОСТ; PDF (reportlab) — та же геометрия. Тесты обновлены: контракт наименований, ширины колонок, 17/18, наименование причины.
- Задача 2 — `storage/domain/models.py:870`: наименование причины 1 «Усовершенствования» → «Введение усовершенствований» (дословно К.1). Docstring/доки синхронизированы. Миграция не требуется.
- Задача 3 — `storage/domain/services.py` (`upload_document`, ~3892): при `change_permission is not None` и документе вне охвата РВИ (`change_permission_required == False`) — явное `ValueError("РВИ не требуется для документа в текущем состоянии")` вместо молчаливого игнорирования. Поведение подтверждено двумя независимыми аудитами.
- Задача 4 — документация: `docs/PROGRESS.md:84` ссылка на раздел документации 1.9 → 3.2; записи W4-2/W4-3 о миграциях сверены с каталогом `storage/migrations`: в W4-3 (f1a7e1c) миграция не входила, фактический номер W4-2 — 0047, в PROGRESS указано «0046» — исправлено на 0047; `docs/ARCHITECTURE.md` ~280 дополнено «вызывается только внутри `transaction.atomic`» про `_next_change_permission_code`; `MASTER_SPEC_2.0.md:173` формулировка «размеры — по оригиналу стандарта» оставлена истинной после правки шаблона, в разделе 13 зафиксированы принятые решения (аннулирование РВИ после расхода выводом из архива без последующей версии — допустимое поведение, документ остаётся в WIP, повторная публикация требует нового РВИ; подлинник РВИ — БД-сущность с печатной формой (ДЭ); проверка текста «аннулировать» в содержании — смысловая, без жёсткой валидации).
- Ветка `w4-3c-gost-print` от `origin/main` (f7f36e5). Push не выполнялся; проверки — `manage.py check`, `makemigrations --check --dry-run`, `compileall` по изменённым файлам.

- Задача 0: исправлено допущение W4-1 — обозначение РВИ формируется как «N-YY» (сквозной номер журнала + две последние цифры года). Миграция не требуется; тесты W4-1/W4-2 переведены на новый формат. При расходовании изменения загрузкой версии `applied_at` — момент создания версии, `applied_action='version'` («Загрузка версии»).
- Печатная форма 9/9а (`change_permission_print.html`, PDF через reportlab): A4 альбомная, дословные наименования граф, графы 1–8 28/45/52/11/14/88/10/29 мм (по пропорциям приложения К), графы 13–16 — прочерки, даты подписей — две последние цифры года. Графа 2 сокращает базовую часть со второго документа («2345-12-АР; КЖ; ОВ»); содержание повторяется по каждому документу с подчёркнутым обозначением и разделительной линией, продолжение — на листах 9а.
- Аннулирование РВИ: сервисы `can_annul_change_permission` / `annul_change_permission`, POST-действие карточки. Черновик — ГИП-автор или Руководитель; утверждённое — Руководитель либо ГИП, если все документы вне архива. Обозначение остаётся занятым в журнале, статус пишется в историю, аннулированное РВИ только просматривается и не возвращается запросом нерасходованного изменения. Модель допускает единственный переход approved → annulled через `save(allow_annulment=True)`.
- Форма 10 (прил. М): таблица регистрации изменений документа из версий, выпущенных по РВИ (`change_number`, обозначение РВИ, дата); листовые графы и «Всего листов в док.» — прочерк, пока в модели версии нет отдельных данных. Кнопка «Таблица регистрации изменений» на карточке документа, HTML и PDF.
- Тесты: новый `storage/tests/test_w4_rvi_print.py` (формат «N-YY», контракт наименований граф, сокращение базы, матрица аннулирования, история статусов, форма 10, `applied_action='version'`); обновлён `test_w4_change_permissions.py`.
- Документация: `ARCHITECTURE.md` 3.2 (формат обозначения, семантика расхода, печать и аннулирование), `MASTER_SPEC_2_0.md` раздел 13 — W4-3.
- Ветка `w4-3-rvi-print-annul`. Локальные прогоны не выполнялись; проверки — `manage.py check`, `makemigrations --check --dry-run`.

### 27.11.2026 — Волна 4, шаг W4-2: UI РВИ, точки срабатывания, готовность к аннулированию

- Модель (`storage/domain/models.py`, миграция `0047_changepermissiondocument_applied_action_and_more`): `ChangePermissionDocument.applied_action` (`version` / `unarchive` / `annulment`); аннулирование документа — `Document.annulled_at`, `annulled_by`, `annulment_permission` (отличается от корзины); основание версии — `DocumentVersion.change_permission` и `change_number`; протокол статусов — `ChangePermissionStatusLog`; коды причин таблицы К.1 получили наименования по ГОСТ вместо нейтральных «Код 1»…«Код 5».
- Сервисы (`storage/domain/services.py`): автоназначение номера изменения по истории документа (номер per документ, не per РВИ); точки срабатывания РВИ — повторная загрузка версии в документ SHARED (итог A/B), PUBLISHED или ARCHIVE, вывод из архива и аннулирование. Расход изменения фиксируется `applied_action` и блокируется `select_for_update` в одной транзакции с действием; вывод из архива расходует изменение сразу, последующая загрузка версии по тому же РВИ не требует повторного расхода (иначе ГИП не смог бы вернуть документ и внести изменение одним разрешением).
- UI: отдельный раздел `/rvi/` — список с фильтрами по проекту и статусу, карточка форм 9/9а, создание, правка черновика, добавление/удаление документов, утверждение по матрице W4-1; ссылка в топбаре, выбор РВИ в модалке загрузки, действия карточки документа. Печатная форма и аннулирование РВИ — W4-3.
- Тесты: новый `storage/tests/test_w4_rvi_triggers.py` (точки срабатывания, расход, нумерация, UI и видимость ролей); адаптированы под РВИ `test_zones.py`, `test_w0_audit3.py`, `test_w0_p6.py`.
- Документация: `ARCHITECTURE.md` 3.2 (модели, семантика расхода, UI, сигнатура `upload_document` с `change_permission`), `MASTER_SPEC_2_0.md` — раздел 13 дополнен фактической реализацией W4-2.
- **Диагноз CI #20:** P1 — сигнал `storage.create_user_profile` уже создаёт профиль новому пользователю, поэтому пять `UserProfile.objects.create(...)` в setUp `test_w4_change_permissions.py` падали на дублях; заменены на `update_or_create` (коммит `2eda577`). P2/P3 — тесты волны 0 (`test_w0_audit3`, `test_w0_p6`) писали повторную версию в PUBLISHED без РВИ; это не регресс, а новая точка срабатывания W4-2, тесты адаптированы: утверждённое РВИ подаётся в `_upload(change_permission=...)`.
- Правило владельца о прогонах не менялось: локальные прогоны запрещены всегда, страховка — CI после пуша. Прогоны, выполненные при диагностике CI #20 и финализации W4-2, владельцем не санкционированы; впредь исключений нет.
- Ветка `w4-2-rvi-ui-triggers`.

### 27.11.2026 — Волна 4, шаг W4-1: постановка и модель РВИ

- Начало волны 4: в `docs/MASTER_SPEC_2_0.md` добавлен раздел 13 «Этап РВИ (Волна 4)» — постановка владельца дословно (формы 9/9а приложения К ГОСТ Р 21.101-2026, статусы, утверждение, точки срабатывания, печатная форма).
- Модель РВИ (`storage/domain/models.py`, миграция `0046`):
  - `ChangePermission` — обозначение (пустое в черновике, уникально в рамках организации), проект и организация, статус `draft/approved/annulled`, содержание, код причины 1..5, примечание, автор, утвердивший и дата утверждения;
  - `ChangePermissionDocument` — связь многие-ко-многим с документом, номер изменения, листы, `applied_at` (факт расходования);
  - `ChangePermissionRegistry` — сквозной счётчик организации для обозначений РВИ.
- Роль «Руководитель» (`manager`) добавлена в `UserProfile.ROLE_CHOICES`; назначение — администратором/владельцем организации. Права роли: утверждение РВИ, чтение документов организации, создание замечаний.
- Сервисы (`storage/domain/services.py`): создание и правка черновика ГИПом, добавление/удаление документов, вычисляемый утверждающий (Руководитель при документе в архиве, иначе ГИП или Руководитель), атомарная выдача номера при первом утверждении, неизменяемость утверждённого РВИ, запрос утверждённого нерасходованного изменения и фиксация расходования.
- **Допущение W4-1:** формат обозначения РВИ — «номер-год» (например, `1-2026`); точный формат уточняется по ГОСТ Р 21.1003 при реализации печатной формы. Наименования кодов причин таблицы К.1 временно нейтральны («Код 1»…«Код 5») до W4-2.
- UI и точки срабатывания (повторная загрузка с охватом, вывод из архива, аннулирование) не трогались — W4-2.
- Тесты: `storage/tests/test_w4_change_permissions.py` (черновик и реестр, матрица утверждения, неизменяемость, связи M2M, поиск нерасходованного изменения). Локальные прогоны не выполнялись по правилу владельца.
- Ветка `w4-1-rvi-model-registry` от `origin/main` (`d3bbfc6`).

### 27.11.2026 — Волна 3, шаг W3-6: закрытие находок аудита волны 3

- Основание — вердикт внешнего аудита волны 3: MAJOR-1, MINOR-1…MINOR-6.
- **MAJOR-1 (красный CI на `e50c74f`):** из `test_app_js_uses_panel_url_templates` удалён устаревший ассерт `': root.dataset.moveUrlTemplate'` — после удаления копирования в W3-5 в `app.js` остались `apiUrl(root.dataset.moveUrlTemplate, …)` (строки 1151 и 1828), а тернарного `? … :` больше нет. Остальные ассерты теста не менялись.
- **MINOR-1:** `docs/help/documents.md` — абзац о копировании переписан: копирования СОД→СОД нет (удалено в W3-5 решением владельца); доступны перемещение (DnD) и скачивание файла на компьютер; упоминание причины «Копия документа» убрано.
- **MINOR-2:** пользовательские `ValueError` про «виртуальные зоны» переформулированы на «системную папку этапа» (`storage/domain/services.py:1855`, `2282`); имена и мета-уровень не менялись.
- **MINOR-3/MINOR-4/MINOR-5:** в `PROGRESS.md` закрыты чекбоксы MINOR-2, MINOR-3/5, MINOR-4, MINOR-6, MINOR-7 (факт — `b210014`), добавлена запись W3-4, обновлены якоря INFO-2, MINOR-4, MINOR-6, INFO-5; `MASTER_SPEC.md` 1.8 → 1.9 (синхронно с `ARCHITECTURE.md`).
- **MINOR-6:** удалён посторонний файл `$null` из корня репозитория (попал в `b210014`).
- **Диагностика ai_checks (CI-аннотация `ai_checks/tests/test_reports.py:124`):** сетевой зависимости нет — тест намеренно поднимает `RuntimeError('нет сети')` в локальной заглушке `BrokenProvider` и проверяет офлайн-обработку сбоя LLM; пакет `ai_checks/` коммитом `e50c74f` не менялся. Правка не потребовалась; фактическая причина падения CI — MAJOR-1.
- Ветка `w3-6-audit-fixes` от `origin/main` (`e50c74f`).

### 27.11.2026 — Волна 3, шаг W3-5: копирование удалено, терминология UI, кэш allowed_sections

- **MINOR-1 (решение владельца 27.11.2026):** копирование документов СОД→СОД удалено полностью — сервис `copy_document`, `DocumentCopyView`, маршрут `documents/<id>/copy/`, ветка Ctrl-drop в `static/js/app.js`, хелпер `_unique_copy_code`. Документ — единственная сущность с версионностью, живёт один жизненный цикл проекта; дубли недопустимы. Выгрузка файла на локальный компьютер (download) — отдельная функция, не копия сущности.
- **MINOR-8:** пользовательские строки «зона» → «этап»: title сброса фильтров панели документов, подписи иконок дерева папок, toast DnD; `verbose_name` Folder (`zone`, `is_system_zone`) — миграция `0045_alter_folder_is_system_zone_alter_folder_zone`.
- **INFO-5:** набор `allowed_sections` (developer/contractor) кэшируется на инстансе пользователя на время запроса; кэш сбрасывается `_clear_profile_cache` при смене роли/компании; семантика проверок не изменена.
- Тесты: удалены тесты, кодифицировавшие копирование (`test_t9_dnd_copy.py`, `test_w2_dnd.py`, `test_zones.py`, `test_sprint5.py`, `test_w0_p5.py`, `test_w0_p8.py`, `test_w0_audit3.py`); тестов прав, где копирование было лишь способом разложить данные, не обнаружено.
- Ветка `w3-5-term-remove-copy` от `origin/main` (`b210014`).

### 27.11.2026 — Волна 3, шаг W3-4: пробелы DnD, негативные права, JS-контракты

- **MINOR-2:** закрыты пробелы покрытия инварианта «этап неизменен»: перенос документа на этапе SHARED, сброс в корень (`folder=None`), ассерт этапа в `test_developer_can_drop_within_allowed_section` (`storage/tests/test_w2_dnd.py`).
- **MINOR-3/MINOR-5:** возвращены негативные тесты прав перемещения по текущему этапу: `test_gip_cannot_move_published_document_to_another_section` (`storage/tests/test_sprint5.py:137`), `test_published_document_rejected_even_with_flag` (`storage/tests/test_sprint7.py:79`), плюс отказы для developer/gip на этапах SHARED/PUBLISHED/ARCHIVE (`storage/tests/test_zones.py`).
- **MINOR-4:** тест `test_archive_document_cannot_be_moved_even_by_admin` переименован в `test_archive_document_move_into_canonical_wip_folder_is_rejected` с исправленным докстрингом: запрет даёт каноническая цель WIP, а не этап архива (`storage/tests/test_zones.py:764`).
- **MINOR-6:** усилены JS-контракты (`storage/tests/test_w2_dnd.py:530-590`): блок drop-обработчика выделяется маркерами, проверяются `data-drop-folder="{{ folder.pk }}"`, фактический вызов `window.confirm(` в цепочке drop, `method: 'POST'` внутри `postMoveRequest`, `initHtmx()` внутри `init`.
- **MINOR-7:** пути к статикам CWD-независимы: `PROJECT_ROOT = Path(__file__).resolve().parents[2]` (`storage/tests/test_w2_dnd.py:40`), `_read` читает от него.
- Ветка `w3-4-test-coverage` от `origin/main`; коммит `b210014`, слит в `main` fast-forward.

### 27.11.2026 — Волна 3, шаг W3-2: повторная загрузка версии не меняет этап (MAJOR-1)

- Инкрементальный аудит диапазона `e90102b..67db735`: BLOCKER — 0, MAJOR — 1, MINOR — 8, INFO — 6.
- Решение владельца от 27.11.2026 по MAJOR-1 — **вариант 1**: выровнять код под правило 1.7, правило не уточнять. Этап жизненного цикла меняется только `transition_document_zone()`; повторная загрузка версии не является исключением.
- `upload_document` для существующего документа больше не вызывает `_apply_state`: `state` и производные `status`/`suitability_code`/`internal_status`/`zone` сохраняются при любой загрузке. DnD-запреты, workflow-стражи `submit_review` и папочные права не менялись.
- Проверка итога C при загрузке в PUBLISHED оставлена как самостоятельная валидация публикуемого содержимого (не переход этапа); `_approval_target_changes` удалён как мёртвый на этом пути.
- Hotfix M1: `_workflow_role_allowed` для checker/normocontrol читает префетчнутый `project.memberships` без `.filter().exists()`, лишний ORM-запрос на строку реестра устранён.
- Тесты: обновлены/добавлены в `storage/tests/test_zones.py` (повторная загрузка в чужой этап и на этапах SHARED/PUBLISHED/ARCHIVE, переход после загрузки — только workflow) и `storage/tests/test_w2_orm_queries.py` (M1).
- Документация: ARCHITECTURE.md и MASTER_SPEC.md 1.7 → 1.8 — правило «повторная загрузка версии не меняет этап жизненного цикла» зафиксировано явно.
- Ветка `w3-2-upload-stage-m1` от `origin/main`; коммит `064a1d5`, слит в `main` fast-forward.

### 27.11.2026 — Решение владельца: размещение и этап жизненного цикла независимы (Волна 3)

- `move_document` / `move_document_to_section` больше не меняют `Document.state`: DnD меняет только папку/раздел, этап жизненного цикла остаётся прежним. Переходы этапов — только `transition_document_zone`.
- DnD в системную папку этапа запрещён: этап меняется только явным workflow-действием.
- `storage/tests/test_w2_dnd.py`: ассерты перевёрнуты — после перетаскивания этап остаётся прежним; добавлены проверка переноса в другой раздел и запрет DnD в системную папку этапа.
- Термин «зона» заменён на «этап жизненного цикла» в документации проекта.
- Коммит: `67db735` (W3-1, влит в `origin/main`).

### 27.11.2026 — Волна 2 закрыта: шаги W2-1…W2-7, внешний аудит пройден

Диапазон внешнего аудита: `9ff9902..e90102b`. Вердикт: BLOCKER — 0, MAJOR — 0, MINOR — 5 (M1–M5); находки и наблюдения перенесены в бэклог волны 3.

Ветка `w2-7-e2e-dnd` (`1d109ee`) влита в `origin/main`; коммит входит в историю до `67db735`.

| Шаг | Коммит | Содержание |
|---|---|---|
| W2-1 | `9ff9902` | Уведомления об открытии обсуждения и смене флага блокировки |
| W2-2 | `2769062` | CI: GitHub Actions (Django-тесты, PostgreSQL 16 + pgvector) |
| W2-2a | `43556ed` | Тесты эмбеддингов CloudRu не зависят от окружения |
| W2-3 | `65b015e` | Ограничение частоты обращений и письмо автору при смене статуса |
| W2-4 | `5ccb9e0` | Кебаб-меню строки документа для мобильных |
| W2-5 | `dcbb711` | Очистка комментария администратора в обратной связи |
| W2-6 | `e90102b` | Сокращение остаточных ORM-запросов реестра (prefetch, кэш) |
| W2-7 | `1d109ee` | E2E DnD в объёме 1–3: тесты эндпоинтов + контракт клиентского JS |

- **E2E DnD** — закрыт в объёме 1–3: серверные тесты эндпоинтов move/copy/folder-move (`storage/tests/test_w2_dnd.py`), контрактные проверки клиентского JS (`static/js/app.js`) и шаблонов, ручной чек-лист владельцу. Браузерный E2E (Playwright) — кандидат в волну 3; вопрос о разрешении зависимостей вынесен владельцу.

### 2026-11-20 — Вкладка «Помощь»: этап H1 (каркас) — реализовано, тесты зелёные
План: docs/HELP_TAB_PLAN.md, §10 этап H1.
- Приложение `help/`: `apps.py`, `urls.py` (`help:home`, `help:article`), `views.py` (HelpHomeView, HelpArticleView), `content.py` (загрузчик статей: PyYAML + markdown-it-py + mdit-py-plugins, кэш по mtime, пропуск битых файлов).
- Шаблоны: `help/article.html` (каркас TOC + статья, мобильный TOC в `<details>`), `help/_toc.html`; стили `static/css/help.css` (только токены).
- Топбар: кнопка «Помощь» (статичная ссылка на `start`) и пункт в мобильном меню.
- Контент-каркасы `docs/help/`: start, documents, issues (order 30), tasks, feedback-howto.
- `sw-bypass-list.js` перегенерирован скриптом `build_design_tokens.py`.
- Тесты: `help/tests/` — 17 тестов, OK. `check`, `makemigrations --check` — чисто. `check_raw_hex.py` — чисто.
- Зависимости: markdown-it-py==4.2.0, mdit-py-plugins==0.7.0.
- Вне скоупа H1: поиск (H2), контекстность (H3), QUESTION и CTA (H4), ИИ (H5).

### 2026-11-18 — Пин-подсветка замечаний: закрыто

План «persistent pin highlight» выполнен полностью (шаги 1-7).
- focusIssue: персистентная красная подсветка пина через selectedIssueId
  + ре-apply в drawMarksInto (выживает зум/поворот листа);
- фоллбек на кластерный бейдж через data-issue-ids (drawClusterBadge);
- scroll только внутри контейнера вьювера (scrollWithinViewport) —
  окно и шапка больше не скроллятся;
- sync.js: selectIssue/selectIssueFromPdf делегируют в focusIssue
  (fallback: centerMarkup);
- deep-link ?page=N#issue-K: нативный якорный прыжок отключён
  (якорь без id), убран слепой setTimeout 500 мс и дубль подсветки
  в _goToPageThenHighlight;
- _issues_panel.html: ?page= и якорь только при issue.page_number
  (замечания без пина дают чистый URL);
- CSS: красный пульс (issue-pin-pulse), is-active согласован между
  app.css и viewer.css, prefers-reduced-motion уважается;
- bump'ы кэша: pdf_viewer p3, sync s2, viewer c1, app c2.
Коммит: ddd9711.
База: 6bc817b.

### 18.11.2026 — Вкладки: единая анатомия прокрутки (L1) + уведомления (N1) — реализовано, приёмка пройдена

- Шаг 0: вкладки ИИ-контура (ai-search/ai-report/ai-kb) возвращены в менеджерскую ветку `allowed_tabs` (спека 4.1); не-менеджер по `?tab=ai-kb` получает дефолтную вкладку «Документы».
- L1: единая анатомия всех восьми вкладок — `#mainTabContent` рендерится всегда (включая «Документы»), тулбары закреплены, скролл только в `.ai-tabpane__scroll`; удалены хвосты d176eab (`.app-tabs-wrap--no-grow`, `.ai-tabpane:empty`); дубль панели документов при HTMX-переходах устранён как класс.
- Sticky-шапки таблиц обобщены: `.ai-tabpane__scroll thead th` (top: 0, z-index: 3) + нейтрализация `.table-responsive` внутри скролла (горизонтальный скролл берёт на себя сам `.ai-tabpane__scroll`).
- «Поиск»: заголовок «История запросов» + фильтровая форма + панель «Удалить выбранные» — один sticky-контейнер `.history-head` над шапкой таблицы (top шапки 52/79 px). «Отчёты»: полоса «История отчётов» — `.history-band` над шапкой (17 px).
- N1: список уведомлений лениво через HTMX (hx-get при открытии дропдуна, HTMX 2.0.4 поддерживает `from:closest`), `data-mark-url` рендерится в шаблоне, `notifications.js` — оптимистичный UI, `fetch keepalive: true`, CSRF из cookie, счётчик колокольчика из `unread_count`; контекст-процессор снова «2 COUNT», inline-скрипт топбара удалён, пустой `n.url` ведёт на «Мои замечания».
- Осознанные отклонения от буквы плана (одно строкой каждое):
  - `#issuesPanel` flex-плейсхолдер — без него скролл панели замечаний физически не работает (L1.3 «дополнить анатомией»);
  - участники: L1-обёртка `.ai-tabpane__scroll` снята — `.participants-wrap` сам корректный скролл-узел (`flex: 1 1 auto; min-height: 0; overflow: auto`), цель L1.1 сохранена, родной sticky шапки восстановлен;
  - sticky для таблицы замечаний (`#issuesPanel thead th` + нейтрализация `.table-responsive`) — фикс дефекта A вне §4 плана, затем обобщён на все вкладки;
  - версия `app.css` бампается при каждой правке CSS (`?v=20261117-l1 … -l4`) — иначе Service Worker отдаёт старый файл.
- Известные ограничения: (а) шапка истории «Поиска» отстаёт при viewport <768px (перенос строк формы; нужен media query — вне этапа); (б) счётчик колокольчика не появляется без перезагрузки, если на момент рендера unread=0 (прежнее поведение); (в) дефект «B» (скролл таблицы документов) не воспроизводится — замеры DevTools: цепочка высот корректна (870→836→836→611, scrollHeight = clientHeight = 596).
- Тесты не запускались (решение владельца); приёмка — по чек-листам §9 плана, проверка по коду + браузер владельца.
- План: `docs/LAYOUT_NOTIFICATIONS_FIX_PLAN.md`.
- Коммит: 0e3e43c.

### 15.11.2026 — Этап 3 модуля «Задания» (UI: вкладка + форма) — APPROVE

- Вкладка «Задания» на странице проекта — `?tab=tasks`.
- Сегмент-контрол: Все / Входящие / Исходящие. «Все» — только ГИП/админ (`can_view_all_tasks`); подделанный `?role_filter=all` откатывается к `incoming`.
- Фильтры: статус, срок (overdue/week), приоритет — GET-форма.
- Таблица: Заголовок · Источник → Цель · Автор · Исполнитель · Срок · Статус · Действия. Бейджи `TASK_STATUS_BADGES` (Bootstrap). Просроченный срок — красный + иконка.
- Форма создания: `/projects/<id>/tasks/new/`, `TaskCreateView`. Кнопки «Сохранить черновик» / «Выдать». Автозаполнение по шаблону — ванильный JS + серверный fallback.
- Выдача черновика: `POST /projects/<id>/tasks/<task_id>/issue/`.
- Вкладка открыта всем участникам проекта (исполнителю нужны входящие).
- Тесты: 30 OK; регресс storage — 420 OK, issues — 50 OK.
- Коммит: 2e503d4.

### 06.11.2026 — Корректировка плана RAG + LLM: Этап 19 «ИИ-контур» (документация)

- Зафиксировано решение по нормативной базе (смена фокуса, не тупик): RAG по нормам для SaaS отложен, on-premise опция — ручная загрузка 5–10 ГОСТ/СП; RAG MVP — по внутренним документам с tenant_scope = global | company | project (модели InternalDocument / InternalChunk).
- Инфраструктура: Docker подтвержден; отказ от стабов NullVectorBackend и sqlite-vec; docker-compose.dev.yml (pgvector/pgvector:pg16 + redis:7-alpine); прод — существующий PostgreSQL + CREATE EXTENSION vector; один кодовый путь dev = prod; PgVectorBackend — единственная реализация VectorBackend.
- Ф3 (VLM-проверка) перенесена в бэклог до накопления эталона 30–50 размеченных листов; до этого — RuleEngine (Ф1) + RAG по внутренним документам (Ф2, урезанная).
- Спроектированы новые модели (только в ai_checks, существующие не меняются): InternalDocument, InternalChunk, RuleDefinition, CheckRun, PendingCheckResult, LLMCallLog; порты LLMProvider, EmbeddingService, VectorBackend.
- ARCHITECTURE.md 1.5 → 1.6 (раздел 8 «ИИ-контур», модели 3.2, порты 5.3–5.5), MASTER_SPEC.md 1.5 → 1.6 (Этап 19 с фазами Ф0–Ф4 и пост-MVP; уточнены ограничения раздела 5; блок T67 перенумерован в 18.10).
- Следующий шаг: Ф0.1 (инфраструктура + абстракции + LLMCallLog). Зависимости в requirements.txt — в ТЗ Кодеру на Ф0.1.

### 06.11.2026 — Аудит 6.0 (v2) + задачи 8–11b (UI/UX, безопасность)

**Аудит 6.0 (v2):** пересобран на main fff5b45. Включает:

- backfill_profiles (management-команда для старых пользователей без профиля).
- _clear_profile_cache (фикс кэша прав: роль/компания не «залипают»).
- Хардендинг add_company_member (админ только своей компании).
- Share-ссылки: скачивание только текущей версии (раньше утекали WIP-версии).
- XSS-фикс в pdf_viewer.js (URL через DOM API, а не innerHTML).
- check_raw_hex.py теперь проверяет redesign.css.
- Водяной знак: убран дубль.
- Пустое состояние реестра с CTA («Документов не найдено»).
- a11y: aria-labels, feedback-кнопка во вьювере, обновление версий статики.
- Гигиена: убран дубль SHARE_LINK_TTL_DAYS, перевод строки в urls.py.

**Задача 8:** поиск не наезжает на водяной знак, синхронизация наложения PDF (масштаб/смещение).

**Задача 9:** одно пустое состояние (без дубля).

**Задача 10:** крошки (название компании/проекта) не наезжают на водяной знак (обрезаются многоточием).

**Задача 11/11b:** тултипы для обрезанных крошек (title с полным названием) на странице проекта и документа.

### 05.11.2026 — API Gateway (4A–4D) + фиксы вьювера и UI

**4A (APPROVE):** ApiToken, Bearer-аутентификация, HasScope, POST /api/v1/projects/, UI токенов.

**4B (APPROVE):** Hardening API — raw-токен в FileBasedCache (TTL 60 сек), no-store, валидация SHARE_LINK_TTL_DAYS, троттлинг (60/мин user, 20/мин anon).

**4B-фикс (APPROVE):** FileBasedCache для multi-worker Gunicorn (raw-токен не теряется, throttle общий), тесты fallback и 429.

**4C (APPROVE):** 4 эндпоинта — specifications, vor, issues/sync, issues/pending (для ВОР-билдера и Витро-трекера). Заглушки для Specification/VorItem (моделей не было).

**4C-доделать (APPROVE):** Issue.external_id (миграция 0007), идемпотентный sync_issues (приоритет по external_id, fallback на текст).

**4D (APPROVE):** Модели Specification и VorItem (миграции 0028, 0029), API для ВОР-билдера (specifications возвращает данные, vor создаёт записи).

**5C-фикс (APPROVE):** Наложение версий — синий верхний слой (как в Витро), дефолт Умножение + 100%. Подсказка на disabled-кнопку «Сравнить» (одна версия). Popper fixed (меню не обрезается тулбаром). Тёмный хедер (#1E293B) + белый лого-блок, поиск не перекрывает водяной знак, превью PDF с пропорциями и сплиттером. Пустое состояние таблицы (кнопка по центру).

### 04.11.2026 — 4A: API Gateway, часть 1 (API-ключи + POST /api/v1/projects/)

- Модель `ApiToken` (company, name, token_prefix, token_hash, scopes, is_active, expires_at, created_by, last_used_at), миграция `external_api.0001`.
- Сервисы `create_api_token` / `revoke_api_token` / `list_api_tokens` (admin/superuser, валидация scopes).
- `ApiTokenAuthentication` (Bearer, SHA-256, `last_used_at`, `request.user` = создатель, `request.auth` = токен).
- `HasScope` permission, `api_exception_handler` (конверт `{"errors": {...}}`).
- `POST /api/v1/projects/` (scope `projects:create`, компания из токена, `create_project_from_template`, 201/400/401/403).
- UI токенов: `/api-tokens/` (список, создание с показом raw-токена один раз, отзыв), CSRF.
- `djangorestframework>=3.15,<4` в `requirements.txt`.
- 17 тестов, `manage.py check` OK, `check_raw_hex.py` OK.
- `ARCHITECTURE.md` (ApiToken, контракты, 6.2), `MASTER_SPEC.md` (Этап 14 «в работе»).

### 04.11.2026 — Подготовка к бете: Шаги 1–2 (1A, 1B, 2A, 2B)

**1A (APPROVE): Брендированные 404/500.**
- `404.html` (наследует `base.html`, шапка, водяной знак, «На главную»/«Назад»).
- `500.html` (автономный, без контекст-процессоров — защита от повторного падения при недоступной БД).
- `handler404`/`handler500` в `sod_core/urls.py`.
- CSS-блок `.cde-error-*` только на токенах. 2 теста.

**1B (APPROVE): Management command `create_demo_project`.**
- Создаёт проект `DEMO-2026` с разделами АР/КР/ОВ/ВК, 4 документами (5 версий, один с 2 версиями), 6 замечаниями (NEW, IN_PROGRESS, DONE, CLOSED, DISCUSSION), пином (`page 1, 0.3/0.4`), дедлайнами (+3/−2/+7 дней), share-ссылкой, этапами жизненного цикла WIP/SHARED/PUBLISHED/ARCHIVE.
- `--reset` (soft → `empty_trash` → `delete_project` → hard delete), `--company-id`, `--user-username`.
- Идемпотентность, `transaction.atomic()`, откат при исключении. PDF через PyMuPDF (824–862 Б, 1 стр. A4).
- 4 теста.

**2A (APPROVE): Модель `Feedback` + бэкенд.**
- Модель `Feedback` (company, author SET_NULL, category, message, page_url, contact_email, screenshot, status, admin_comment, created_at, updated_at), индекс `(company, status, -created_at)`. Миграция `0027`.
- Сервисы `submit_feedback` / `list_feedback`. `ARCHITECTURE.md` — раздел 3.2.
- `POST /feedback/submit/` (JSON), `GET /feedback/` (заглушка). 12 тестов.

**2B (APPROVE): UI обратной связи.**
- Кнопка `bi-bug` в шапке (только auth), модалка Bootstrap 5 (категория, сообщение с maxlength=5000 и счётчиком, readonly URL с автозаполнением, email с предзаполнением, файл с `accept`).
- fetch + CSRF, успех → toast + очистка, 400 → ошибки под полями, 403/500 → toast, блокировка кнопки.
- Экран `/feedback/` для админа: фильтры (статус, категория, компания для superuser — вариант A), пагинация 50 с `{% querystring %}`, бейджи `cde-badge--*`, detail-модалка, AJAX-смена статуса через `update_feedback_status`, пустое состояние.
- Валидация скриншота: ≤ 10 МБ, JPEG/PNG/WebP, путь `<uuid>.<ext>` ≤ 100 (65 фактически).
- Защита от `javascript:`-XSS: `page_url` выводится текстом. 10 UI-тестов.

### 02.11.2026 — T72 (Чистка UI)
- Удалён дублирующий локальный поиск в тулбаре — остался глобальный поиск в шапке.
- Убрано дублирование названия проекта под вкладками и блок «Последние документы».
- Убрана дублирующая кнопка «Замечания» в тулбаре; колонка замечаний в таблице сохранена.
- Тулбар получил `flex-wrap`, кнопки больше не перекрываются.
- Поиск в шапке зафиксирован на 280px и не наезжает на водяной знак Stream-CAD.

### 02.11.2026 — T70 (Связка статусов документов и замечаний)
- Итог согласования A/B/C (актуализировано шагом fix/js-hygiene 09.12.2026): A — открытых замечаний нет; B — открыты только неблокирующие замечания (или блокирующие при активном переопределении ГИПа); C — есть открытое блокирующее без переопределения. Блокирующее замечание в DISCUSSION даёт C наравне с NEW/IN_PROGRESS/REJECTED; неблокирующие (включая DISCUSSION) переход не блокируют.
- Документ с итогом C нельзя перевести в статус «На утверждении» (S4) или «Утверждено» (A).
- Блокировка работает через workflow-кнопки и загрузку версии (`upload_document`); перемещение (`move_document`) этап не меняет и утверждение не выполняет.
- В таблице документов бейдж замечаний: красный (есть открытые), зеленый (все закрыты), серый (смешанные). Ссылка на реестр с фильтром.
- В карточке документа — плашка «Публикация заблокирована: N блокирующих замечаний» (словоформы: 1 блокирующее замечание / 2 блокирующих замечания / 5 блокирующих замечаний): начальное состояние (видимость, число и словоформа) рендерит сервер из `approval_outcome` (C — видима, A/B — скрыта), живое обновление — `sync.js` по строкам с `data-blocking`; N — открытые замечания с блокирующим флагом, считается всегда. При активном переопределении ГИПа (итог B) плашка не раскрывается ни при каком N. Анониму по share-ссылке плашка и счётчик не отдаются.

### 02.11.2026 — T68 (Суперпапки и шаблоны) и T69 (CRUD проектов)
- T68: Создание проектов с 4 суперпапками (ИРД, РИИ, ПД, РД). Шаблоны ПД (ПП №87) и РД (ГОСТ). Технические Section скрыты из дерева.
- T69: CRUD для проектов (редактирование, архивирование, удаление). Разграничение прав (админ/ГИП). Подсказки в UI.
- Безопасность: транзакция при создании, проверка прав в сервисах, фильтр кандидатов ГИПа.

### 02.11.2026 — T68 (Реестр замечаний и вложенные папки)
- **T68:** Реестр замечаний проекта (статистика + фильтры).
- **T68-folder:** Вложенные папки внутри разделов с ГОСТ-шифрами (`база-раздел-родитель-папка`), DnD документов в папки без смены этапа жизненного цикла, колонка «Папка» в таблице.

### 02.11.2026 — T67 (Структура, ГОСТ, Workflow)
- Дерево: действия перенесены в ПКМ, добавлен аккордеон (сворачивание).
- ГОСТ: «Код» заменен на «Марка» (раздел) и «Шифр папки» (папка). Полный шифр readonly.
- Статусы: двухуровневая система (Внутренний workflow и Внешний статус для передачи).
- Workflow: кнопки «Отправить на проверку», «Согласовать», «Подать на согласование». Права проверяются.
- DnD: смена этапа запрещена; перемещение меняет только размещение, этап остаётся прежним.
- UI: фильтры встроены в заголовки таблицы, старые плашки убраны.

### 01.11.2026 — Аудит 2.0 (Волна 2, Волна 3) и T64 (Версии)
- **T64 (Версии):** Реализован просмотр старых версий документа через `?version=`. Добавлен side-by-side (два canvas) для сравнения. `current_version` не мутирует. IDOR закрыт.
- **Спринт 1 (Аудит 2.0):** Внедрены быстрые победы: контраст бейджей (WCAG AA), смена статуса и комментарии без перезагрузки (HTMX/Fetch), живые дедлайн-бейджи, кнопки «По ширине/странице», кликабельные строки.
- **Спринт 2 (Аудит 2.0):** Создан `base.html`. Внедрен генератор токенов (`build_design_tokens.py`) с проверкой дрейфа. Создан сквозной реестр замечаний по проекту с Excel-экспортом и фильтрами. Добавлена рабочая мини-карта в PDF-вьювер.
- **Волна 3 (Аудит 2.0):** Внедрены этапы жизненного цикла ISO 19650 (сегмент-контрол и workflow-кнопки «Подать на согласование», «Опубликовать»). Добавлены уведомления (колокольчик), экран «Мои замечания», кластеризация маркеров на PDF, палитра поиска (Ctrl+K) и PWA (manifest + service worker с безопасным кэшированием).
- **Безопасность:** Закрыты Formula Injection в Excel-экспорте, IDOR в реестре замечаний и палитре поиска, утечка PDF через Service Worker.
- **Архитектура:** Палитра, реестр и «Мои замечания» переведены на единый `get_readable_documents()`, проверяющий `check_read_permission`. 

### 01.11.2026 — Аудит 2.0 + Спринт 1 (быстрые победы)
- Получен повторный аудит интерфейса (ревизия d31a453, аудитор Z.ai): 
  волна 1 закрыта ~65%, волна 2 ~40%, волна 3 ~5%.
- Применён патч sod_sprint1.patch (9 файлов, +256/-22, без моделей/миграций):
  viewport+иконки на вьювере, контраст бейджей `-on` (WCAG AA), смена статуса
  и комментарий без перезагрузки, кнопки «По ширине»/«По странице»,
  живой дедлайн-бейдж, кликабельные строки проектов, мягкие cde-badge.
- Обновлен ARCHITECTURE.md: добавлены поля Issue (due_date, crop_image и др.), которые были в коде, но не в доке.
- В backlog спринта 2 перенесены: base.html, генератор палитры из tokens.json,
  реестр замечаний по проекту, мини-карты, прелюад, фильтры apply-on-change.

### 01.11.2026 — UI-редизайн (Волна 1: шапка, вьювер, дашборд)
- Шапка: единая (52px), водяной знак Stream-CAD с лозунгом «Управляйте потоком чертежей», логотип компании, кликабельное название, кнопка «Выйти», «Управление» только для admin/gip/superuser на списке проектов.
- Вьювер: постраничный рендер (без зависаний), поле ввода номера страницы, выпадающий зум (50–400%), Ctrl+колесо, панорама по обеим осям, центрирование маркапа при клике, автопереход на страницу замечания, кнопка «Детали».
- Панель замечаний: компактная (420px), табы-счётчики по статусам, ФИО вместо логинов, мини-карты удалены.
- Дашборд: чекбоксы прав, редактирование участника (роль, компания, проект, разделы, email, телефон), поля ФИО/Email/Пароль в добавлении, привязка к проектам (ProjectMembership), телефон в модели UserProfile.
- Дизайн-токены: tokens.json приведён к утверждённой палитре (#0d6efd, #0dcaf0, #ffc107, #dc3545, #198754, #6c757d, #212529); tokens.css и tailwind.config.js синхронизированы; бейджи статусов переведены на cde-badge--*.
- Артефакты аудита: docs/audit/ (PDF; история — в `audit-history-2026-11.zip` вне репо), static/design-tokens/ (токены).

### 31.10.2026 — T15 (Мультитенантность и управление компаниями)
- Бэкенд: сервисы get_company_members(), add_company_member(), remove_company_member(), update_company_info().
- UI: панель управления (dashboard.html) с карточкой компании, таблицей участников и модалкой добавления.
- Безопасность: закрыты IDOR (перетаскивание чужих пользователей), XSS (подстановка имени в confirm), эскалация привилегий (ГИП не может назначать/понижать/удалять админов).
- Тесты: 15 тестов в test_company_management.py.
- Модель Company: добавлено поле is_private (миграция storage/0016).

### 31.10.2026 — T12-UI-FINAL
- Завершён T12-UI-FINAL: логотип компании, компактная двухстрочная шапка.
- PDF-вьювер: зум, поворот, панорама, выделение текста, экспорт PDF с маркапами.
- Карточка замечания: вкладки «Элемент»/«Файлы», переписка, вложения-маркапы.
- Закрыты IDOR-дыры в комментариях и удалении маркапов.
- Добавлены тесты безопасности (`issues/tests/test_security.py`).

### 30.10.2026 — T11-ROLES
- ГОСТ-роли в `UserProfile.role`: admin, gip, developer, checker, normocontrol, customer, contractor, viewer.
- Data-миграция `engineer` → `developer` (`UserProfile` и `ProjectMembership`).
- Права на файлы: developer и contractor пишут в allowed_sections (WIP); checker, normocontrol, customer, viewer — только чтение.
- Статусы `Issue`: NEW, IN_PROGRESS, REJECTED, DISCUSSION, DONE, CLOSED, CANCELLED; поля `closed_at`, `closed_by`.
- Матрица переходов в `update_issue_status()`, `check_issue_permission()`.
- UI карточки замечания: цветной бейдж и кнопки статусов только по матрице; ГОСТ-названия ролей.
- Data-миграция статусов Issue: open/in_progress/closed → NEW/IN_PROGRESS/CLOSED.
- Добавлены тесты матрицы статусов и ролей; все тесты зелёные.

### 30.10.2026 — T10-LIFECYCLE
- Добавлена модель `Folder.zone` (WIP, SHARED, PUBLISHED, ARCHIVE).
- Автосоздание 4 системных папок этапов жизненного цикла при старте проекта.
- Независимость статуса документа и этапа жизненного цикла: `move_document` меняет только размещение.
- Права по этапам жизненного цикла (check_zone_permission).
- Иконки этапов жизненного цикла в дереве (карандаш, люди, щит, замок).
- 233 теста зелёные.

### 29.10.2026 — T7-ui-final (django-scotty)
- Установлен django-scotty и зависимости (django-cotton, django-tables2, django-filters, htmx).
- Созданы `storage/adapters/tables.py` (DocumentTable) и `filters.py` (DocumentFilter).
- `ProjectDetailView` переведён на `CottonTableView` с пагинацией (50 строк).
- Ручная HTML-таблица заменена на `{% render_table table %}`.
- Создан кастомный шаблон `documents_table.html` (sticky, resizable).
- Экспорт переведён на scotty (`{% export_url 'xlsx' %}`).
- 127 тестов зелёные (добавлены тесты на фильтры, пагинацию, экспорт).

### 29.10.2026 — T7-polish / T8-prep blockers
- Создан общий топбар (`_topbar.html`) для всех страниц.
- Исправлен fallback компании (через `project.company.name`).
- Добавлена валидация `x_ratio`/`y_ratio` без `page_number`.
- Viewer/contractor больше не могут создавать замечания (check_write_permission).
- 124 теста зелёные.

### 29.10.2026 — Документация и планирование
- Обновлён ARCHITECTURE.md: добавлены разделы «Порты (ExternalIntegrationPort)» и «Экосистема (API Gateway)».
- Обновлён MASTER_SPEC.md: добавлены Этапы 8-11 (PDF, Карточка замечания, Экспорт PDF, API Gateway).
- Обновлён PROGRESS.md: синхронизирован с MASTER_SPEC.md.

### 28.10.2026 — T6 (Этап 7)
- Добавлена модель DocumentView (личные и общие виды) и миграция 0006.
- В services.py добавлены save_document_view() / list_document_views(), get_sections_with_counts(), смена ролей.
- Страница проекта: настройка столбцов/фильтров/сортировки, счётчики, вкладка «Участники».
- Вкладка «Участники» и общие виды доступны только ГИПу/Админу.

### 28.10.2026 — T6-fix (по итогам аудита)
- Добавлен CheckConstraint documentview_shared_owner_consistency (миграция 0007).
- Запрещено снятие роли последнего ГИПа.
- Contractor не может управлять участниками и создавать общие виды.
- Запросы участников вынесены в сервисы.
- Добавлены тесты (35 тестов T6, всего 110).

### 28.10.2026 — T4 (Этап 6)
- Реализован search_documents() с фильтрами и правами.
- Добавлен get_accessible_sections() для contractor.
- Страница поиска с фильтрами, «Последние документы».

### 28.10.2026 — T3
- get_accessible_documents() ограничивает contractor разделами из allowed_sections.
- Ведомость и Excel-экспорт используют эту выборку.

### 28.10.2026 — T1/T2
- Добавлена модель Company; Project.company и UserProfile.company.
- Миграция 0005 создает компанию и привязывает существующие проекты.
- settings.py читает переменные из env; PostgreSQL выбирается при заданном POSTGRES_DB.

### 28.10.2026
- Созданы все основные модели и миграции.
- Написан services.py, реализован Drag-and-Drop, история версий, экспорт в Excel, замечания.
- Настроена авторизация.

## Блокеры
Нет.

## Бэклог (Что делать дальше)

### Волна 3 — находки внешнего аудита

#### Аудит волны 2 (диапазон `9ff9902..e90102b`)

Дополнено решением владельца 27.11.2026:

- [x] **W3-DND-STAGE.** `move_document`/`move_document_to_section` меняют только размещение; этап жизненного цикла сохраняется (DnD в системную папку этапа запрещён).
- [x] **W3-DND-ASSERTS.** Перевёрнуты ассерты `storage/tests/test_w2_dnd.py`: после перетаскивания этап прежний.
- [x] **W3-TERM.** Термин «зона» заменён на «этап жизненного цикла» в документации проекта.

BLOCKER и MAJOR не обнаружены; 5 MINOR:

- [x] **M1.** Prefetch из W2-6 не работает для checker/normocontrol: `.filter().exists()` по префетчнутой связи. Исправлено в W3-2; актуальный якорь после `67db735` — `storage/domain/services.py:3208-3214` (`_workflow_role_allowed`), прежний `3245` устарел.
- [ ] **M2.** Дедупликация глушит уведомление о снятии блокировки (`notify.py:48`).
- [ ] **M3.** `_discussion_initiator` принимает выход из спора за открытие (`notify.py:183`).
- [ ] **M4.** Кебаб без `aria-haspopup`/`aria-expanded` и без связи с меню.
- [ ] **M5.** CI молчит на PR и фичевых ветках — решение владельца.

Наблюдения:

- [ ] Ключ кэша доступа не учитывает `is_deleted` проекта.
- [x] `allowed_sections` кэшируется на время запроса (INFO-5).
- [ ] Тач-таргет кебаба 36px против 44px.
- [ ] Рассинхрон Python 3.14/3.12 между workflows.
- [ ] Устаревание `row.dataset.adminComment` при конкурентном редактировании.
- [ ] Браузерный E2E DnD (Playwright) — кандидат в волну 3; вопрос о разрешении зависимостей вынесен владельцу.

#### Инкрементальный аудит W3-1 (диапазон `e90102b..67db735`)

Вердикт: BLOCKER — 0, MAJOR — 1, MINOR — 8, INFO — 6.

- [x] **W3-UPLOAD-STAGE (MAJOR-1).** Повторная загрузка версии не меняет этап жизненного цикла. Решение владельца от 27.11.2026 — вариант 1: выровнять код под правило 1.7, правило не уточнять. `upload_document` сохраняет `Document.state`; этап меняется только `transition_document_zone()`. Проверка итога C при загрузке в PUBLISHED оставлена как самостоятельная валидация; `_approval_target_changes` удалён. Тесты — `storage/tests/test_zones.py`; документация — ARCHITECTURE.md/MASTER_SPEC.md 1.8.
- [x] **INFO-4.** Закрыто: устаревшие исторические пометки в PROGRESS.md исправлены (коммит W3-1 `67db735`; ветка `w2-7-e2e-dnd` влита в main).
- [x] **MINOR-1.** Закрыто решением владельца от 27.11.2026: копирование документов СОД→СОД отсутствует — `copy_document`, эндпоинт `POST /documents/<id>/copy/` и Ctrl-drop удалены. Документ един и живёт один жизненный цикл проекта; дубли недопустимы. Выгрузка файла на компьютер — отдельная функция download, не копия сущности.
- [x] **MINOR-2.** Закрыто в W3-4 (`b210014`): добавлены перенос документа на этапе SHARED, сброс в корень (`folder=None`) и ассерт этапа в `test_developer_can_drop_within_allowed_section` (`storage/tests/test_w2_dnd.py`).
- [x] **MINOR-3/MINOR-5.** Закрыто в W3-4 (`b210014`): возвращены негативные тесты прав перемещения по текущему этапу — ГИП/разработчик → отказ (`storage/tests/test_sprint5.py:137`, `storage/tests/test_sprint7.py:79`, `storage/tests/test_zones.py`).
- [x] **MINOR-4.** Закрыто в W3-4 (`b210014`): тест переименован в `test_archive_document_move_into_canonical_wip_folder_is_rejected` с исправленным докстрингом (`storage/tests/test_zones.py:764`).
- [x] **MINOR-6.** Закрыто в W3-4 (`b210014`): JS-проверки усилены — `data-drop-folder` с pk, фактический вызов подтверждений в цепочке drop, проверки внутри выделенных блоков (`storage/tests/test_w2_dnd.py:530-590`).
- [x] **MINOR-7.** Закрыто в W3-4 (`b210014`): CWD-независимые пути к статикам через `PROJECT_ROOT = Path(__file__).resolve().parents[2]` (`storage/tests/test_w2_dnd.py:40`).
- [x] **MINOR-8.** Термин «зона» в пользовательских строках UI заменён на «этап»: `_documents_panel.html`, подписи иконок `_folder_tree.html`, `static/js/app.js`; `verbose_name` моделей (`storage/domain/models.py`) — миграция `0045`.
- [ ] **INFO-2.** Терминальность этапа «Архив»: нет штатного workflow-действия возврата (`ZONE_WORKFLOW_ACTIONS`, `storage/domain/services.py:2829-2858`); кандидат на продуктовое решение владельца.
  - **Решение владельца по INFO-2 (27.11.2026):** вывод документа из этапа «Архив» — только на основании РВИ (Разрешение на внесение изменений, ГОСТ 21.101-2026, с внесением в реестр/журнал). Реализация двухэтапная: (1) тип документа РВИ по ГОСТ + реестр/журнал; (2) workflow-действие «вывод из архива» ARCHIVE → WIP (выполняет ГИП), требующее связанного зарегистрированного РВИ. До выполнения п.1 этап «Архив» фактически терминален. Размещение при выводе не меняется.
- [x] **INFO-5.** Кэш `allowed_sections` на время запроса: developer/contractor проверяются по закэшированному набору ID (`_allowed_section_ids`, `storage/domain/services.py:310-328`); кэш сбрасывается `_clear_profile_cache` (`storage/domain/services.py:282-307`). Семантика проверок не изменена.

### ИИ-контур (Этап 19)

- [ ] **Ф0.1 (следующий):** инфраструктура и абстракции — docker-compose.dev.yml, приложение ai_checks, порты LLMProvider/EmbeddingService/VectorBackend (PgVectorBackend — единственная реализация), фича-флаг AI_CHECKS_ENABLED, модель LLMCallLog.
- [ ] **Ф3 (бэклог до эталона):** VLM-проверка — после накопления 30–50 размеченных листов, бенчмарк GLM-5.3-Flash vs Qwen3-VL-Plus vs DeepSeek Vision.
- [ ] **RAG по нормам (пост-MVP):** on-premise опция — ручная загрузка 5–10 ГОСТ/СП, не SaaS.

### Модуль «Задания» (Этапы 1–6 закрыты)

- [x] **Этап 4:** UI — карточка задания (`/projects/<id>/tasks/<task_id>/`).
- [x] **Этап 5:** уведомления и напоминания (Celery-beat).

#### Матрица заданий (M3.2, ревизия по замечаниям заказчика и СТОП-3)

Решения ревизии M3.2 (Координатор, 20.11.2026; аудит — `docs/STOP3_M32_REVISION_REVIEW.md`):

- **ЗM3-1 (блокирующий, закрыт):** тонировка ячеек — скоуп-родителем `.task-matrix-tab` (`.task-matrix-tab .task-matrix__cell--<status>`, 0,2,0), а не `.task-matrix`: чипы легенды стоят вне таблицы и должны сохранить тонировку. Все новые правила на `td` — с этим префиксом (Bootstrap `.table > :not(caption) > * > *` — 0,1,1). Проверка пикселями и AA-контраста — Аудитором после пуша.
- **ЗM3-2 (решение):** диагональ (source == target) — «—» с title «Та же дисциплина», неактивна (без ссылки, серый штрих-фон). Сервис `tasks_matrix_for_project` по-прежнему отдаёт диагональные ячейки; при смене решения правится только шаблон. Итоги строк/столбцов и плашки диагональ не учитывают (итог = сумма видимых ячеек).
- **ЗM3-3 (решение):** чипы легенды упрощены до «иконка + слово»; краткое правило статуса — в `title`/`aria-label` (тексты из плана §4.4 дословно).
- **ЗM3-4 (закрыт в M4):** ячейка остаётся `<a>` (фокус, клавиатура, скринридер). Фильтр по паре реализован в M4 (коммит `8a11b1a`, мерж 20.11.2026); title/aria-label ячеек обещают открытие заданий пары.
- **Этап M4 (drill-down по паре source/target в списке заданий):** дата 20.11.2026, коммит `8a11b1a` (`feat(m4)`), мерж в main. Критерии СТОП-4 закрыты. Вердикт аудита: «ДА». Замечание ЗM4-1 (наименование и докстринг теста диагональной пары) закрыто в этом же проходе; тест переименован в `test_diagonal_pair_no_special_case_returns_200`.
- **Этап M6 (сводка матрицы, экспорт XLSX/PDF, ИИ-контекст):** дата 20.11.2026. Ветка `feat/m6-matrix-export`: коммиты `c019c3d` (`feat(m6)`: сводка, агрегатор, XLSX/PDF-выгрузка с гейтом ГИПа) и `6e4b15d` (`feat(m6)`: UI-вход экспорта по правилу 5). Мерж: fast-forward от `5d003d2` к `6e4b15d`. Аудит: СТОП-6, вердикт APPROVE; критерии приёмки а–е закрыты. МАЖОР аудита («нет UI-входа», правило 5) закрыт микро-патчем `6e4b15d` до мержа. Оговорка «счёт 81» закрыта арифметикой: 31+27+12+11=81 (`test_tasks_matrix_view` + `test_tasks_matrix_service` + `test_project_indexing` + `test_rag`). Архитектурное решение Координатора (20.11.2026): сводка матрицы встраивается в сборку контекста `rag_answer` (`ai_checks/domain/services.py:510+`), а НЕ в чанк-пайплайн; вне векторного поиска сознательно, «на лету» без триггера.
- **Матричная линия M1–M6 закрыта.**
- **Порядок якорей:** «Матрица» — сразу после «Задания», до «Запросы» (§4.2 п.5 плана исправлен). Guard-ветка во вьюхе не менялась.
- **Сводка:** плашки «Просрочено / На доработке и в паузе / Завершено» и итоги строк/столбцов — Python-агрегаты в `_get_matrix_context`, ноль новых SQL, сервис заморожен.
- **Дисциплины (данные):** ЭО → ЭОМ; добавлены СПА и АК. Миграций нет. Правка в `project_templates.RD_SECTIONS` (шаблоны), `create_demo_project.SECTION_SPECS` (демо), в тестах ожидания разделов 9/19 → 11/21. Демо-БД (тогда SQLite, `DEMO-2026`, id=15) — разделы ЭОМ/СПА/АК добавлены вставкой (порядок 5–7, `full_code` по шаблону `2345-12-<код>`); бэкап до правки — `%TEMP%\kilo\db_before_m32.sqlite3`. С 20.11.2026 sqlite выведен из эксплуатации: демо — только PostgreSQL (`DEMO-2026` пересоздан `create_demo_project --sections=canon --reset`, id=5, COMMON + АР…АК).
- **Риск данных:** прод-разделы приходят из S3-синхронизации (`sync_project_sections.py`); переименование ЭО→ЭОМ в БД прод-проектов может быть перезатёрто следующей синхронизацией. Правка источника (S3/заказчика) — вне скоупа песочницы, решает Координатор.
- **Лог-запись:** `scripts/m3_matrix_scenario.py` (сценарий скриншотов) в репозитории отсутствует — пересъёмка сценария выполняется отдельно.
- [x] **Этап 6:** Сводка ГИПа (спека 4.4) — `task_summary_for_gip` + `tasks_requiring_attention` + экспорт xlsx + доступ gip/admin; применён `cfe5b1b` (15.11.2026), отполирован `f0514da` («Сводка», стили Excel, API для ГИП-Ассистента).
- [ ] **Этап 7 (частично):** шаблоны и чек-листы — копирование чек-листа и выборка шаблона в форме есть, CRUD-маршруты не сделаны.
- [ ] **Этап 8:** интеграция с документами и RAG.

### Технические долги

- [x] **`tblib` в dev-зависимостях** — `tblib` уже объявлен в `requirements.txt` диапазоном (`tblib>=3.0,<4`; читаемые трейсбеки при падениях в `--parallel`, без него Django отдаёт `RemoteTraceback` без исходного стека), в `.venv` не установлен; пин `tblib==3.2.2` — В0.3 (резолв прогона 06.12.2026).

- [ ] **S3-sync (Шаг 4 плана, этап 4, `storage/domain/sync/inbox.py`):** реализовать «3 неудачные попытки» перед переносом в `failed/` (`docs/S3_SYNC_PLAN.md` §3.5.3). Сейчас `inbox.py` переносит в `failed/` при первой ошибке.
- [ ] **Фикс `{# … #}` в `_rag_history_detail.html`** (строки 13–16). На чистом 2e503d4 многострочный комментарий рендерится на странице как текст: `tag_re` без `re.DOTALL`. Дефект предсуществующий, виден на странице «История ИИ-отчётов». Сделать отдельным маленьким патчем.
- [ ] **Миграция 0032** — `label-only AlterField` для `Document.suitability_code` и `Folder.zone`, чтобы `makemigrations --check` был зелёным. Предсуществующий дрейф (не Этап 3), рекомендация из отчёта Этапа 1 в силе.

### Аудит 6.0 (v2) — бэклог

- [ ] **Убрать _clear_profile_cache** в пользу refresh_from_db (если возможно).
- [ ] **Проверить остаточные 28 запросов реестра** (если ещё есть).
- [x] **E2E-тесты DnD** — закрыты в объёме 1–3 (W2-7, `1d109ee`): серверные тесты эндпоинтов move/copy/folder-move (`storage/tests/test_w2_dnd.py`) + контрактные проверки клиентского JS (`static/js/app.js`) и шаблонов + ручной чек-лист владельцу. Браузерный E2E (Playwright) — кандидат в волну 3; вопрос о разрешении зависимостей вынесен владельцу.
- [ ] **Dark-тема вьювера** (опционально).

### API Gateway и PostgreSQL (актуально, по Аудиту 5.0)

- [ ] **Замер на PostgreSQL (P0 Аудита 5.0 #2):** после деплоя на прод.
- [ ] **UniqueConstraint для Issue.external_id:** если Витро не гарантирует уникальность.
- [ ] **vor:create как отдельный scope:** сейчас vor-эндпоинт использует projects:create.
- [ ] **Миграционная инструкция для Issue без external_id.**
- [ ] **LocMemCache → Redis/DatabaseCache:** если проект станет multi-host.
- [ ] **check_raw_hex.py на redesign.css** (технический долг).

### Подготовка к бете

- [ ] **Шаг 3 (следующий, высокий):** Проверка вживую (руками) — чек-лист сценариев для владельца (десктоп + мобильный 375×667, роли admin/gip/developer/viewer). Визуальная приёмка 404/500, демо-проекта, фичи «Сообщить об ошибке».
- [ ] **Шаг 4 (после Шага 3, высокий):** Проверка nginx — не отдаётся ли `/media/` напрямую в обход share-токена.
- [ ] **Бэклог 1B (высокий):** `add_project_member()` в `services.py` + замена прямого вызова в `create_demo_project.py:563`. Guard на production для `create_demo_project` (не печатать пароли при `DEBUG=False`).
- [ ] **Бэклог 2B (средний):** magic-byte проверка изображения (Pillow); фильтрация `FeedbackStatusUpdateView` по компании (403 → 404).
- [ ] **Бэклог 2B (низкий):** клиентская проверка размера; кликабельный `page_url` только для `http(s)://` и относительных URL; отдельные category-токены.
- [ ] **Бэклог (общий, средний):** `purge_project()` или `empty_trash` для soft-deleted; унификация хранения файлов (`upload_document` vs порт); тесты на cleanup/лимиты.
- [ ] **Бэклог (общий, низкий):** дополнительные тесты на длинное имя файла.

### Исторический бэклог (T1–T15, сохранён для контекста)
- [x] **Задача T1:** Подготовка production-настроек.
- [x] **Задача T2:** Добавление модели Company.
- [x] **Этап 6:** Поиск и навигация по ревизиям.
- [x] **Этап 7:** GUI-улучшения (виды таблицы, участники).
- [x] **T7-ui-final:** Внедрение django-scotty.
- [x] **Деплой:** Настройка сервера (Nginx, Gunicorn, домен, HTTPS) — https://stream-cad.ru/.
- [ ] **T8-CORE:** Фундамент СОД (папки, проекты, ссылки, корзина) — В РАБОТЕ.
- [ ] **T9: UI Consistency:** Приведение всех страниц к единому стилю (топбар, таблицы scotty).
- [ ] **T10:** PDF-вьювер и визуальные замечания (пины).
- [ ] **T11:** Карточка замечания 2.0 (обсуждение, сроки, реестр, Excel).
- [ ] **T12:** Экспорт PDF с наложенными замечаниями (PyMuPDF).
- [ ] **T13-SHIFR:** ГОСТ-шифры (разделы, комплекты) и шаблоны структуры (включая папку «00. Исходные данные»).
- [ ] **T14:** Интеграция с экосистемой (API Gateway).
- [x] **T15:** Мультитенантность и управление компаниями — завершён.

## Правила (08.11.2026)

1. Никаких заглушек вместо реальной реализации. Если модель/API недоступны — задача не выполнена.
2. Проверять результат по смыслу, а не только по зелёным тестам. Для RAG — на реальном вопросе (находит ли нужный чанк).
3. Критичные компоненты (эмбеддинги, парсинг, LLM) делать сразу, не откладывать «на потом».
4. Если Координатор предлагает заглушку — Владелец говорит «нет», и задача переделывается.