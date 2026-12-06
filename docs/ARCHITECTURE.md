# ARCHITECTURE.md — СОД для проектной компании

**Версия:** 1.21
**Дата:** 2026-12-06
**Статус:** Принято, обязательно к соблюдению при генерации кода. 1.7 — решение владельца от 27.11.2026: размещение (папка) и этап жизненного цикла — независимые атрибуты документа; перетаскивание меняет только размещение. 1.8 — решение владельца от 27.11.2026 (вариант 1): повторная загрузка версии не меняет этап жизненного цикла; этап меняется только через `transition_document_zone()`. 1.9 — решение владельца от 27.11.2026: копирование документов СОД→СОД отсутствует (документ един и живёт один жизненный цикл; download — выгрузка, не копия); термин «зона» в пользовательских строках UI заменён на «этап». 1.10 — W4-3: формат обозначения РВИ «N-YY», печатные формы 9/9а и 10, аннулирование РВИ. 1.11 — волна P, этап P-1 (Спека 3.0): почтовый контур К10 — приложение `mail/`, модели EmailAccount / IncomingEmail / EmailAttachment / OutgoingEmail / EmailTaskLink / EmailDocumentLink / EmailNumberRegistry, порт MailTransport + NullTransport, реестр «Почта» с фильтрами и карточка письма (раздел 10). 1.12 — решение владельца от 02.12.2026 (P-1.2): в UserProfile.ROLE_CHOICES введена роль pdo («Инженер ПДО», миграция storage 0053); скоуп прав почты «смена категории» и «спам»/восстановление — (pdo, gip, manager, admin); временная связка ролей («ГИП, РО, админ») удалена (раздел 10.5). 1.13 — пакет решений по аудиту К10 от 04.12.2026 (Спека ред. 3): справочник категорий EmailCategory, журнал LLM без raw, право pdo на чтение документов из писем, копия вложений по флагу, суточный лимит (разделы 10.2–10.7). 1.14 — стратегическая сверка с ТДМС «Фарватер» (14 вопросов, решения владельца от 04.12.2026): численность 300 (§1), фактическое состояние §5.2 (порта ExternalIntegrationPort в репозитории нет), §6.4 приведён к решению №12 (лента активности — W4, WebDAV/File Drop — бэклог). 1.15 — решение владельца от 05.12.2026 (P-7, боевая очередь почты): концепция почтового потока — контроль рабочей переписки (ГИП/сотрудники ↔ заказчик, субподрядчики, внутренние потоки); подключение корпоративных ящиков сотрудников; гибридная привязка письма к объекту (эвристика → далее ЛЛМ, подтверждение владельцем ящика, правило В12 сохраняется); конвертация TASK_REQUEST в задания с ответственным и сроком; досье объекта. Этапы: P-7а (каркас, ручной завоз .eml, без креденшелов) → P-7б (IMAP-поллер, дедуп, шифрование) → P-7в (SMTP-отправка от имени сотрудника) → P-7г (внутренний обмен). Отменяет осознанный отказ ТЗ 3.0 §1.4 по внутренней почте и личным ящикам (ТЗ ревизия 3.1, решение владельца от 05.12.2026). 1.16 — P-7а (в задании исполнителя — P-6а) реализован: Mailbox/MailTask, stdlib-парсер .eml, ручной завоз с классификацией и дедупом по Message-ID, очередь подтверждения владельца, гибридная привязка к объекту (эвристика), задания с ответственным и сроком, досье объекта, «мои задания» (раздел 10.9; миграция mail/0007). 1.17 — P-7а-fix по аудиту P-7а: закрыт IDOR fallback (чужие неподтверждённые письма недоступны pdo/gip/manager/admin), семантика писем без ящика (legacy P-2 vs осиротевший ручной завоз — только администратор), частичный уникальный индекс (company, message_id) WHERE mailbox IS NOT NULL, фильтр вложений по visible_emails, срок в письме — только при ключевом слове (раздел 10.9; миграция mail/0008). 1.18 — P-7б: IMAP-поллер рабочих ящиков Mailbox (Celery Beat, watermark last_seen_uid/uidvalidity, дедуп по (company, message_id) WHERE mailbox IS NOT NULL, отказоустойчивость с отключением ящика после N ошибок и таймаутами), шифрование секрета ящика по образцу P-2 (Fernet, MAIL_SECRET_KEY, fail-closed), суточный лимит LLM-классификаций поллера (сверх лимита письмо собирается без подсказки), карточка Mailbox с проверкой подключения (раздел 10.9; миграция mail/0009). 1.19 — P-7б-fix по аудиту P-7б: watermark при сбросе UIDVALIDITY (адаптер явно отдаёт 0, сервис принимает 0), отложенная классификация поллера через очередь P-5 (process_classification_queue уважает MAIL_CLASSIFY_DAILY_LIMIT), ротация секрета Mailbox (reencrypt_mail_secrets + MAIL_SECRET_KEY_OLD), проверка В11 в поллере без сдвига watermark, 404 чужого ящика, структурная проверка Fernet-токена; без миграций. 1.20 — P-2-fix/P-2-fix-2 (05.12.2026): watermark при сбросе UIDVALIDITY в legacy-сборщике P-2 (адаптер отдаёт `'0'`, сервис принимает 0 как валидный watermark), пред-проверка В11 в поллере Mailbox до сетевой выборки (состояние инцидента сохраняется: `failure_count`/`last_error` не затираются), ограничение цикла поллера бюджетом времени `MAILBOX_CYCLE_TIME_BUDGET`, TTL лока по строгой оценке `max(4×MAIL_IMAP_TIMEOUT, B + 2×MAIL_IMAP_TIMEOUT) + 600` с, `BODY.PEEK[]` в поллере (письма в ящиках сотрудников не помечаются прочитанными), `folder_filters` у EmailAccount — не более одной папки (legacy P-2: один watermark на ящик); без миграций. 1.21 — М-4-UI-2а-fix-2/P-7в-fix/М-4-UI-3 (06.12.2026): фильтр-бар реестра — строгий `flex: 0 0 <ширина>px`, `justify-content:flex-start`, критический слой правил в шаблоне `mail/inbox.html` (собранная статика отставала от шаблона), кнопки действий по левому краю; первый сбор поллера — `IMAP SEARCH SINCE <порог>` при пустом watermark (порог `Mailbox.created_at`, переопределение `MAIL_FIRST_POLL_DAYS`), собирается только INBOX; классификация после сбора — Celery-задача `mail.tasks.classify_queued_email` в Redis + отметка `classification_queued_at` в БД (переживает недоступный worker/брокер), ретраи с логом, команда `requeue_mail_classification`; массовые операции реестра/очереди (спам, архив, подтверждение привязки) — POST+CSRF, построчно `visible_emails`, лимит 200 id, одна транзакция, идемпотентные счётчики, `_safe_next`; без моделей и миграций.

## 1. Контекст

Проектная компания полного цикла — **300 штатных специалистов** (ТЗ 3.0, раздел 2.1; цифра едина для ТЗ, Спеки и этого документа). Своя СОД на Python/Django. Разработка — 1 человек + ИИ-агент Kilo в PyCharm. Бюджет ограничен. Цель — порядок в файлах, версионность, права, а в будущем — почта, замечания, ИИ-поиск. Система развернута в production: https://stream-cad.ru/ (SaaS).

> **Примечание (1.14).** Оценки ценности стратегической сверки с «Фарватером» (04.12.2026) даны для организации из 25 человек; пересчёт на 300 не выполнялся. Ядро исторически проектировалось под 25 человек — ограничения масштабирования и целевой профиль 300 штатных + до 100 внешних учёток зафиксированы в ТЗ 3.0, раздел 4.

## 2. Архитектурное решение

Модульный монолит на Django с «гексагон лайт» внутри каждого приложения: бизнес-логика изолирована в domain/services.py, адаптеры (views, почтовые задачи) вызывают её, внешние зависимости скрыты за портами.

### 2.1. Структура проекта

sod_project/
├── docs/
│   └── ARCHITECTURE.md    # этот файл
├── sod_core/              # настройки Django, URLs, общие утилиты
├── storage/               # ЯДРО
│   ├── domain/
│   │   ├── models.py      # Company, Project, Section, Folder, Document, DocumentVersion, UserProfile, ProjectMembership, ChangePermission, DocumentView
│   │   └── services.py    # upload_document(), create_project(), create_folder(), generate_share_link() и др.
│   ├── ports/
│   │   ├── file_storage.py # интерфейс FileStorage: save(), get(), delete()
│   │   └── s3_gateway.py   # S3-шлюз (реализация файлового слоя)
│   ├── adapters/
│   │   ├── local_storage.py # реализация порта для локального диска
│   │   ├── tables.py       # django-tables2
│   │   ├── filters.py      # django-filter
│   │   ├── views.py
│   │   └── templates/
│   └── tests/
├── issues/                # замечания и исходные данные
├── ai_checks/             # ИИ-контур (Этап 19, версия 1.6): правила, внутренние знания, прогоны проверок
├── external_api/          # REST API для экосистемы (ГИП-Ассистент, ВОР-билдер и др.)
├── help/                  # вкладка «Помощь»: статьи из docs/help/*.md (без моделей, раздел 9)
└── media/                 # runtime-каталог файлового хранилища (создаётся при работе, не элемент репо)

### 2.2. Ключевые правила

1. Бизнес-логика — только в domain/services.py. Views, почтовые задачи и ИИ-агент вызывают одни и те же функции.
2. Внешние зависимости — за портами. Хранилище файлов определяется интерфейсом FileStorage. Смена хранилища не требует правок в домене.
3. Модули общаются через сервисы, а не через модели напрямую. mail_integration не вызывает Document.objects.create() — он вызывает storage.domain.services.upload_document().
4. Никаких микросервисов на старте. Все модули в одном процессе Django. Выделение в отдельный сервис — только при реальной нагрузке.
5. ИИ-агент получает доступ к данным через MCP-сервер. Модуль ai_assistant предоставляет инструменты (search_documents, get_document_text, list_issues), а не прямой доступ к БД.

### 2.3. Что НЕ делаем на старте

- Не проектируем все порты заранее. Порт создается, когда появляется вторая реализация.
- Не вводим Celery, Redis, pgvector, пока нет реальной нагрузки (исключение с 1.6: ИИ-контур, Этап 19 — раздел 8; вне ИИ-контура правило сохраняется).
- Не пишем MCP-сервер, пока ядро не стабильно.
- Не усложняем права до уровня отдельных документов — только разделы, папки и проекты.

## 3. Схема данных ядра storage

### 3.1. Принципы

1. Документ — логическая сущность, версия — физический файл.
2. Текущая версия — флаг, а не отдельная таблица.
3. Права — на уровне раздела (и папки), а не документа.
4. Исходные данные — тип документа, а не отдельная модель.
5. **Мультитенантность:** Каждый Project принадлежит Company, каждый пользователь привязан к Company через UserProfile.company. Все запросы фильтруются по company пользователя. Company — это компания-владелец СОД (проектная организация). Заказчик указывается в поле Project.customer и не является тенантом.
6. **Приватность:** В модели Company есть флаг `is_private`. Если он включен, суперюзер (владелец платформы) не видит проекты и файлы компании (даже для поддержки). Полная изоляция данных от владельца платформы достигается только в On-premise версии (развертывание на сервере клиента).

### 3.2. Модели

#### Company
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| name | CharField(255) | Название компании |
| logo | ImageField(upload_to='company_logos/', null=True, blank=True) | Логотип компании (24px в топбаре) |
| is_private | BooleanField | Флаг приватности (скрывает данные от суперюзера) |
| created_at | DateTimeField | |

#### Project
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| company | FK → Company, on_delete=CASCADE | Принадлежность к компании |
| code | CharField(50), unique | Шифр проекта, «ЖК-2026-01» |
| name | CharField(255) | «ЖК Солнечный» |
| customer | CharField(255), blank | Заказчик |
| gip | FK → User, null=True | ГИП проекта |
| status | CharField(20), choices | active, archived |
| template_key | CharField(20), blank | Ключ шаблона структуры (PD_87 / RD_GOST / FULL) |
| is_deleted | BooleanField | Мягкое удаление проекта (доступно админу/суперюзеру) |
| deleted_at | DateTimeField, null=True | Дата мягкого удаления |
| created_at | DateTimeField | |
| created_by | FK → User | |
| base_code | CharField(50), blank | Базовое обозначение проекта по ГОСТ 21.101 (например, «2345-12») |

#### Section
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name=sections | |
| code | CharField(20) | «АР», «КР», «ОВ», «ВК», «ИД» |
| name | CharField(255) | «Архитектурные решения» |
| order | IntegerField | Порядок сортировки |
| folder_template | CharField(100), blank | Имя шаблона папок |
| full_code | CharField(100), blank | Полный шифр раздела (генерируется автоматически): `[base_code]-[code]` (например, «2345-12-АР») |

**Уникальность:** (project, code).

#### Folder (T8-CORE)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, on_delete=CASCADE | Проект |
| section | FK → Section, null=True | Раздел (если папка на уровне раздела) |
| parent | FK → Folder, null=True | Родительская папка (для вложенности) |
| name | CharField(255) | Название папки |
| order | IntegerField | Порядок сортировки |
| zone | CharField(20), choices | WIP, SHARED, PUBLISHED, ARCHIVE (этап жизненного цикла системной папки) |
| is_system_zone | BooleanField | True только у 4 системных папок этапов жизненного цикла; этап папки определяется полем, а не именем |
| is_deleted | BooleanField | Мягкое удаление (корзина) |
| deleted_at | DateTimeField, null=True | Дата помещения в корзину |
| deleted_with_project | BooleanField | Удалена вместе с проектом (для restore_project) |
| created_at | DateTimeField | |
| created_by | FK → User | |
| full_code | CharField(100), blank | Полный шифр комплекта (генерируется автоматически): `[base_code]-[section.code]-[parent.code]-[code]` (например, «2345-12-АР-01») |

**Правило:** При создании проекта автоматически создаются 4 корневые системные папки этапов жизненного цикла: «01. В работе», «02. На согласовании», «03. Опубликовано», «04. Архив».

**Размещение и этап жизненного цикла — независимые атрибуты документа (решение владельца 27.11.2026):**
- `Document.folder` определяет размещение документа, `Document.state` — этап жизненного цикла (проекции: `status`, `suitability_code`, `internal_status`, `zone`).
- Перемещение между папками и разделами (`move_document` / `move_document_to_section`, DnD) меняет только размещение и не меняет этап или статус.
- Переход между этапами (WIP, SHARED, PUBLISHED, ARCHIVE) выполняется только явным workflow-действием (`transition_document_zone`: «Подать на согласование», «Вернуть в работу», «Утвердить», «В архив»). Workflow-действие может перенести документ в системную папку целевого этапа.
- **Повторная загрузка версии не меняет этап жизненного цикла.** `upload_document` для существующего документа сохраняет `Document.state` (и производные `status`/`suitability_code`/`internal_status`/`zone`). Это не исключение из правила: этап меняется только `transition_document_zone()`. Повторная загрузка разрешена по действующим правам на целевую папку; размещение и этап независимы. Повторная загрузка версии не меняет размещение документа: документ остаётся в текущей папке, целевая папка влияет только на право загрузки; размещение меняется только перетаскиванием (`move_document`).
- DnD в системную папку этапа запрещён: этап меняется только workflow-действием.
- Права на перемещение (размещение) проверяются по текущему этапу документа; само перемещение этап не меняет.
- **Копирование документов СОД→СОД отсутствует** (решение владельца 27.11.2026): документ един и живёт один жизненный цикл проекта; дубли в системе недопустимы. Выгрузка файла на локальный компьютер — отдельная функция download, а не копия сущности.

**Права по этапам жизненного цикла (check_zone_permission):**
- WIP: developer, contractor (только allowed_sections), gip, admin.
- SHARED: gip, admin.
- PUBLISHED: admin.
- ARCHIVE: только чтение. Переходы этапа выполняются workflow-действиями; DnD этап не меняет. Загружать новые версии в документ из ARCHIVE запрещено всем, включая админа.

**Правило:** папка может быть на уровне проекта (section=None) или внутри раздела (section=Section). Вложенность через parent. Шифр вложенной папки включает коды всех родителей: `[base_code]-[section.code]-[parent.code]-[code]`.

**Уникальность:** корневые папки — (project, section, code), вложенные — (project, parent, code). Это позволяет использовать код `01` у папок с разными родителями.

**Хранение этапа жизненного цикла:** принадлежность системной папки к этапу хранится в `Folder.zone`; `Folder.is_system_zone=True` только у системных папок этапов (WIP/SHARED/PUBLISHED/ARCHIVE). Имя папки не используется для определения этапа, поэтому переименование корневой папки не ломает этап.

**Структура проекта:**
При создании проекта создаются:
- 3 структурные корневые папки: «Исходные данные (ИРД)», «ПД (Проектная документация)», «РД (Рабочая документация)»;
- 4 системные папки этапов жизненного цикла: `01. В работе` (WIP), `02. На согласовании` (SHARED), `03. Опубликовано` (PUBLISHED), `04. Архив` (ARCHIVE), помеченные `is_system_zone=True`.

**Плоская структура ПД/РД:** все папки внутри суперпапок ИРД/ПД/РД создаются в едином скрытом разделе `Section(code='COMMON')`. Раздел `COMMON` не отображается в дереве и фильтрах (`get_sections_with_counts()` его исключает); он нужен только как технический контейнер, чтобы структура папок оставалась плоской, а марка определялась по папке, а не по `Section`.

Системные папки этапов жизненного цикла скрыты из дерева и используются только workflow-логикой. Этап хранится в `Document.state`; принадлежность системной папки к этапу — в `Folder.zone`; переименование папки этап не меняет.

**Этапы жизненного цикла и share-ссылки:** принадлежность папки к этапу определяется полем `Folder.is_system_zone` (True только у 4 системных папок этапов), а не именем. Публичная ссылка на документ хранится в `Document.public_link_token`, а срок её действия — в `Document.public_link_expires_at` (по умолчанию 365 дней); ссылка не отдаёт замечания.

#### Document
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name=documents | |
| section | FK → Section, related_name=documents | |
| folder | FK → Folder, null=True, related_name=documents | Папка внутри раздела |
| code | CharField(100) | Шифр документа, «АР-01-2026» |
| name | CharField(255) | «План 1 этажа» |
| doc_type | CharField(20), choices | drawing, source_data, report, other |
| current_version | FK → DocumentVersion, null=True | Текущая актуальная версия |
| status | CharField(20), choices | WIP, SHARED, PUBLISHED, ARCHIVED (жизненный цикл) |
| public_link_token | UUIDField, null=True, unique=True | Токен публичной ссылки |
| public_link_expires_at | DateTimeField, null=True | Срок действия публичной ссылки (365 дней) |
| is_deleted | BooleanField | Мягкое удаление (корзина) |
| deleted_at | DateTimeField, null=True | Дата помещения в корзину |
| deleted_with_project | BooleanField | Удалён вместе с проектом (для restore_project) |
| annulled_at | DateTimeField, null=True | Дата аннулирования по РВИ (W4-2); отличается от корзины |
| annulled_by | FK → User, null=True, SET_NULL | Кто аннулировал |
| annulment_permission | FK → ChangePermission, null=True, SET_NULL | РВИ — основание аннулирования |
| created_at | DateTimeField | |
| created_by | FK → User | |
| updated_at | DateTimeField | |

**Уникальность:** (project, section, code).

#### DocumentVersion
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| document | FK → Document, related_name=versions | |
| version_number | IntegerField | 1, 2, 3… |
| file | FileField или CharField (путь через порт) | Физический файл |
| file_size | BigIntegerField | Размер в байтах |
| file_hash | CharField(64), blank | SHA-256 |
| comment | TextField, blank | Что изменилось |
| reason_type / reason_text / affected_sheets | CharField/TextField | Причина версии (SPEC 2.0 w0). W7: «Исходная версия» (`initial`) — причина первой версии документа без единой версии (валидация и UI-словарь `VERSION_REASON_CHOICES_UI`, choices поля не менялись — без миграции); не требует источника, текста, листов/состава и РВИ |
| change_permission | FK → ChangePermission, null=True, SET_NULL | РВИ — основание изменения версии (W4-2) |
| change_number | PositiveIntegerField, null=True | Номер изменения (графа 4), автоназначение по документу |
| uploaded_at | DateTimeField | |
| uploaded_by | FK → User | |

**Уникальность:** (document, version_number).

#### UserProfile
| Поле | Тип | Описание |
|---|---|---|
| user | OneToOne → User | |
| company | FK → Company, null=True, on_delete=SET_NULL | Компания пользователя |
| role | CharField(20), choices | admin, manager, gip, developer, checker, normocontrol, pdo, customer, contractor, viewer |
| allowed_sections | ManyToMany → Section, blank | Разделы, куда можно писать |

**Правила ролей (ГОСТ, T11-ROLES):**
- admin (Администратор) — всё (в рамках своей компании).
- manager (Руководитель) — системная роль организации (назначается владельцем/администратором компании): утверждение РВИ, чтение документов организации, создание замечаний.
- gip (ГИП) — всё в своих проектах.
- developer (Разработчик) — пишет только в allowed_sections (WIP), читает всё в своих проектах.
- checker (Проверяющий) — только чтение, создаёт и закрывает замечания.
- normocontrol (Нормоконтроль) — только чтение, создаёт и закрывает замечания.
- pdo (Инженер ПДО) — штатная роль почтового контура К10 (решение владельца от 02.12.2026, P-1.2): смена категории и «спам» писем; особых прав в ядре документов не имеет.
- customer (Заказчик) — только чтение файлов, создаёт и закрывает замечания.
- contractor (Смежник) — пишет и читает только разделы из allowed_sections, создаёт замечания.
- viewer (Наблюдатель) — только чтение, замечания не создаёт и не меняет.

**Миграция ролей:** data-миграция `storage.0013` переводит `engineer` → `developer` в `UserProfile` и `ProjectMembership`.

#### ProjectMembership
| Поле | Тип | Описание |
|---|---|---|
| project | FK → Project | |
| user | FK → User | |
| role_in_project | CharField(20) | gip, developer, checker, normocontrol, customer, contractor, viewer |

**Уникальность:** (project, user).

#### ChangePermission (РВИ, Волна 4)

Разрешение на внесение изменений — отдельная сущность по формам 9 и 9а приложения К ГОСТ Р 21.101-2026. Бизнес-логика — `storage/domain/services.py` (черновик, утверждение, реестр, расходование).

| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| code | CharField(50), null=True, blank=True | Обозначение РВИ (графа 1) в формате «N-YY»: сквозной номер журнала регистрации, дефис, две последние цифры года; уникально в рамках организации; выдаёт реестр при первом утверждении, в черновике пусто |
| project | FK → Project, related_name=change_permissions | Проект (организация — `project.company`) |
| status | CharField(20), choices | draft, approved, annulled |
| content | TextField | Содержание изменения (графа 6) |
| reason_code | CharField(1), choices 1..5, blank | Код причины по таблице К.1 (графа 7): 1 «Усовершенствования», 2 «Изменение стандартов и норм», 3 «Дополнительные требования заказчика», 4 «Устранение ошибок», 5 «Другие причины»; пусто = прочерк |
| note | TextField, blank | Примечание (графа 8) |
| author | FK → User, PROTECT | Составил (ГИП) |
| approved_by | FK → User, null=True, SET_NULL | Утвердил |
| approved_at | DateTimeField, null=True | Дата утверждения |
| created_at / updated_at | DateTimeField | |

**Правила:** черновик редактирует ГИП; утверждённое РВИ неизменяемо (опечатка — выпуск нового разрешения). Утверждает Руководитель организации; если все документы вне архива — также ГИП проекта. Утверждающий вычисляется в момент действия и не хранится. Аннулирование (W4-3): черновик — ГИП-автор или Руководитель; утверждённое — Руководитель, либо ГИП, если все документы вне архива. Обозначение при аннулировании остаётся занятым в журнале и не переиспользуется; статус меняется только сервисом `annul_change_permission` (модель разрешает единственный переход approved → annulled).

#### ChangePermissionDocument (РВИ, Волна 4)

| Поле | Тип | Описание |
|---|---|---|
| permission | FK → ChangePermission, related_name=document_links | РВИ |
| document | FK → Document, related_name=change_permission_links | Документ |
| change_number | PositiveIntegerField | Номер изменения для документа (графа 4), автоназначение: max по связям этого документа (черновики + утверждённые + аннулированные) + 1; номер занимается при добавлении в черновик, удаление черновика может оставить «дыру» — ожидаемое поведение |
| sheets | CharField(255), blank | Список листов или «Все» (графа 5) |
| applied_at | DateTimeField, null=True | Изменение израсходовано (W4-2) |
| applied_action | CharField(10), choices, blank | Чем израсходовано: version / unarchive / annulment |

**Семантика расхода (W4-2):** одно изменение расходуется одним действием. Вывод из архива расходует изменение сразу; последующая загрузка версии по тому же РВИ допускается без повторного расхода. Аннулирование документа расходует изменение отдельным действием. При расходовании загрузкой версии `applied_at` — момент создания версии, `applied_action='version'` («Загрузка версии»).

**Уникальность:** (permission, document). После утверждения РВИ допускается только заполнение `applied_at` и `applied_action`.

#### ChangePermissionOriginal (подлинник РВИ, W5-1)

Подлинник РВИ — электронный документ архива организации (ГОСТ Р 21.101-2026 п. 7.2.3/7.2.5, ГОСТ Р 21.1003). Фиксируется в момент утверждения и в момент аннулирования. Неизменяем после записи: insert-only, никаких update/delete через сервисный слой; попытка изменения файла или хэша — явное исключение.

| Поле | Тип | Описание |
|---|---|---|
| permission | FK → ChangePermission, related_name=originals | РВИ |
| file | FileField, upload_to='change_permission_originals/%Y/%m/' | PDF формы 9/9а, существующее хранилище проекта |
| sha256 | CharField(64) | SHA-256 файла на момент записи |
| inventory_number | CharField(50) | Сквозной инвентарный номер по организации (реестр) |
| recorded_at | DateTimeField | Время записи |
| record_type | CharField(10), choices | approval / annulment |

**Constraint:** не более одной записи каждого типа на РВИ (`uniq_change_permission_original_per_type`). `save`/`delete` после записи запрещены (модель + сервис).

**Точки записи (только две):**
1. `approve_change_permission` — после утверждения: генерация PDF формы 9/9а, запись подлинника, хэш и инвентарный номер дублируются в `ChangePermissionStatusLog` той же транзакции.
2. `annul_change_permission` — после аннулирования: PDF с пометкой «АННУЛИРОВАНО» в графе «Примечание» (отдельная графа ГОСТ не предусмотрена; выбран вариант «Примечание» как наименее инвазивный для формы), запись подлинника.

**Реестр инвентарных номеров:** `ChangePermissionOriginalRegistry` (OneToOne → Company, `last_number`), выдача атомарна через `select_for_update` (`_next_change_permission_original_number`), формат «N-YY» по аналогии с реестром РВИ.

**Контроль целостности:** `ChangePermissionOriginal.verify_sha256(data)` — сверка SHA-256 текущего файла с записью (минимум для будущего просмотра архива, без UI в этой волне).

**Инвентарная книга:** админ-панель `ChangePermissionOriginalAdmin` (только чтение: permission, record_type, inventory_number, sha256, recorded_at), реестр `ChangePermissionOriginalRegistryAdmin`; в карточке РВИ список подлинников виден через `related_name='originals'` (без загрузок/удалений). Полный UI архива организации — следующая волна.

#### ChangePermissionStatusLog (РВИ, Волна 4)

История статусов карточки РВИ (черновик → утверждено → аннулировано): `permission` (FK, related_name=status_logs), `old_status`/`new_status`, `changed_by`, `comment`, `created_at`. Записи только добавляются.

#### ChangePermissionRegistry (РВИ, Волна 4)

| Поле | Тип | Описание |
|---|---|---|
| organization | OneToOne → Company, related_name=change_permission_registry | Организация реестра |
| last_number | PositiveIntegerField | Последний сквозной номер |

Счётчик блокируется строкой реестра (`select_for_update`) при утверждении РВИ; формат обозначения — «N-YY»: порядковый номер журнала регистрации, дефис и две последние цифры года (прил. К, графа 1; примеры ГОСТ: 15-12, 15/12). `_next_change_permission_code` выдаёт номер атомарно и вызывается только внутри `transaction.atomic`.

**Точки срабатывания РВИ (W4-2):** повторная загрузка версии в документ SHARED (итог A/B), PUBLISHED или ARCHIVE требует утверждённое РВИ с нерасходованным изменением; WIP правится свободно. Вывод из архива (ARCHIVE → WIP, ГИП/админ) и аннулирование документа выполняются только по такому РВИ и расходуют изменение. Расход блокируется `select_for_update` в одной транзакции с действием. **W7 (решение владельца 01.12.2026):** РВИ — основание изменения: ИСХОДНАЯ (первая) версия документа без единой версии не требует РВИ даже для карточки в охвате; этапы «В разработке» статусы/итоги А/В — допуск к подаче на согласование, а не основание изменения (РВИ там не требуется никогда).

**UI раздела «РВИ» (W4-2):** `/rvi/` — список с фильтрами по проекту и статусу и сортировкой по обозначению; `/rvi/<id>/` — карточка форм 9/9а; создание — ГИП, утверждение — по матрице W4-1. Руководитель видит РВИ организации, ГИП — своих проектов, viewer и не-участники доступа не имеют.

**Печать и аннулирование (W4-3):** `/rvi/<id>/print/` — печатная форма 9 (первый лист) и 9а (последующие), A4 книжная; `/rvi/<id>/print/pdf/` — экспорт PDF (reportlab). Наименования граф дословно, графы 1–8: 28/45/52/11/14/88/10/29 мм, графы 13–16 — прочерки. Графа 2 сокращает базовую часть обозначений со второго документа (пример ГОСТ: «2345-12-АР; КЖ; ОВ»); содержание повторяется по каждому документу с подчёркнутым обозначением и разделительной линией, продолжение — на листах 9а. Даты подписей — две последние цифры года. Аннулирование РВИ — POST-действие карточки; аннулированное РВИ только просматривается. Форма 10 (таблица регистрации изменений, прил. М) — `/documents/<id>/changes-table/` и `.pdf`, строки по версиям с `change_number` и обозначением РВИ; листовые графы печатаются прочерком, пока в модели версии нет отдельных данных.

#### DocumentView
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project | |
| user | FK → User, null=True | NULL = общий вид |
| name | CharField(100) | «Мой вид» |
| config | JSONField | {"columns": [...], "filters": {...}, "sort": [...], "widths": {...}} |
| is_shared | BooleanField | Общий или личный |
| created_at | DateTimeField | |

#### Issue (T11-ROLES)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| document | FK → Document, related_name=issues | Документ |
| version | FK → DocumentVersion, null=True | Версия, к которой относится замечание |
| author | FK → User, PROTECT | Создатель замечания |
| assignee | FK → User, null=True | Ответственный-разработчик |
| description | TextField | Текст замечания |
| status | CharField(20), choices | NEW, IN_PROGRESS, REJECTED, DISCUSSION, DONE, CLOSED, CANCELLED |
| external_id | CharField(100), null=True, db_index=True | ID замечания во внешней системе (Витро-трекер) для идемпотентной синхронизации |
| closed_at | DateTimeField, null=True | Дата закрытия/аннулирования |
| closed_by | FK → User, null=True | Кто закрыл/аннулировал |
| page_number | PositiveIntegerField, null=True | Страница PDF |
| x_ratio / y_ratio | FloatField, null=True | Координаты пина (0.0–1.0) |
| created_at / updated_at | DateTimeField | |
| x1_ratio / y1_ratio | FloatField, null=True | Координаты левого верхнего угла рамки маркапа |
| x2_ratio / y2_ratio | FloatField, null=True | Координаты правого нижнего угла рамки маркапа |
| crop_image | ImageField, null=True | Вырезанное изображение маркапа |
| department | CharField(255), blank | Подразделение автора |
| project_organization | CharField(255), blank | Проектная организация |
| due_date | DateField, null=True | Срок ответа на замечание |
| actual_fix_date | DateField, null=True | Фактическая дата исправления |
| revision | CharField(100), blank | Ревизия документа |
| answer_text | TextField, blank | Ответ разработчика (если без комментария) |

**Constraint:** `issue_pin_coords_consistency` — координаты задаются только вместе с `page_number`.

**Матрица статусов (T11-ROLES):**

| Статус | Кто может установить |
|---|---|
| NEW | Создаётся автоматически при создании (checker, customer, normocontrol и др.) |
| IN_PROGRESS | developer |
| DISCUSSION | developer |
| DONE | developer |
| REJECTED | checker, customer, normocontrol |
| CLOSED | checker, customer, normocontrol |
| CANCELLED | checker, customer, normocontrol |

- gip и admin — арбитры: могут установить любой статус.
- contractor и viewer — не могут менять статус.
- При переходе в CLOSED/CANCELLED заполняются `closed_at` и `closed_by`; при возврате в другой статус — очищаются.
- Из CLOSED/CANCELLED может вывести только gip/admin (переоткрытие); developer не может.
- Из DONE developer может перевести только в DISCUSSION или IN_PROGRESS.
- При переходе в IN_PROGRESS, если `assignee` пуст, назначается текущий пользователь.

#### Specification (ВОР-билдер, 4D)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name='specifications', CASCADE | Проект |
| section_code | CharField(20), blank | Код раздела |
| code | CharField(100) | Код строки |
| name | CharField(255) | Наименование |
| unit | CharField(20), blank | Единица измерения |
| quantity | DecimalField(10, 2) | Количество |
| note | TextField, blank | Примечание |
| created_at | DateTimeField, auto_now_add | |

**Уникальность:** `(project, section_code, code)`.

#### VorItem (ВОР-билдер, 4D)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name='vor_items', CASCADE | Проект |
| section_code | CharField(20), blank | Код раздела |
| code | CharField(100) | Код строки |
| name | CharField(255) | Наименование |
| unit | CharField(20), blank | Единица измерения |
| quantity | DecimalField(10, 2) | Количество |
| created_at | DateTimeField, auto_now_add | |

**Уникальность:** `(project, section_code, code)`.

#### IssueComment
| Поле | Тип | Описание |
|---|---|---|
| issue | FK → Issue, related_name='comments' | Замечание |
| author | FK → User | Автор комментария |
| text | TextField | Текст комментария |
| created_at | DateTimeField, auto_now_add | Дата создания |

`IssueAttachment` не создавался: маркап хранится в `Issue.crop_image`.

#### Notification (Волна 3)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| recipient | FK → User, related_name='notifications' | Получатель уведомления |
| actor | FK → User, null=True | Инициатор действия |
| message | CharField(255) | Текст уведомления |
| url | CharField(255) | Ссылка для перехода |
| is_read | BooleanField | Флаг прочтения |
| created_at | DateTimeField | |

#### Feedback (подготовка к бете)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| company | FK → Company, related_name='feedback_items' | Компания (мультитенантность) |
| author | FK → User, null=True, on_delete=SET_NULL | Автор обращения; при удалении пользователя запись сохраняется |
| category | CharField(20), choices | BUG, UX, IDEA, OTHER |
| message | TextField | Что случилось |
| page_url | CharField(500), blank | URL страницы, где возникла проблема |
| contact_email | EmailField, blank | Контакт для связи; при пустом значении подставляется email пользователя |
| screenshot | ImageField, null=True, blank | Скриншот, `upload_to='feedback/screenshots/%Y/%m/'` |
| status | CharField(20), choices | NEW, IN_PROGRESS, RESOLVED, REJECTED |
| admin_comment | TextField, blank | Комментарий администратора |
| created_at | DateTimeField, auto_now_add | Дата создания |
| updated_at | DateTimeField, auto_now | Дата обновления |

**Индекс:** `(company, status, -created_at)` — для выборки в экране администратора.
**Сортировка:** `-created_at`.

#### ApiToken (API Gateway, 4A)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| company | FK → Company, on_delete=CASCADE, related_name='api_tokens' | Компания-владелец токена |
| name | CharField(100) | Название (для кого выдан) |
| token_prefix | CharField(8) | Первые 8 символов токена — только для поиска/отображения |
| token_hash | CharField(64), unique | SHA-256 хэш токена; сырое значение в БД не хранится |
| scopes | JSONField, default=list | `projects:create`, `projects:read`, `issues:sync`, `issues:read` |
| is_active | BooleanField | Отзыв токена |
| expires_at | DateTimeField, null=True | Срок действия; пусто — бессрочный |
| created_at | DateTimeField, auto_now_add | |
| created_by | FK → User, on_delete=SET_NULL, null=True | Создатель; при аутентификации становится `request.user` |
| last_used_at | DateTimeField, null=True | Обновляется при каждом успешном запросе |

**Индекс:** `(company, is_active)`.
**Сортировка:** `-created_at`.
**Правило:** сырой токен (`secrets.token_urlsafe(48)`) показывается один раз при создании; в БД хранятся только `token_prefix` и `token_hash`.

Модели ИИ-контура (Этап 19, версия 1.6) добавляются только приложением `ai_checks` и только добавлением — существующие модели выше не изменяются:

#### InternalDocument (ИИ-контур)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| tenant_scope | CharField(10), choices | global, company, project (по умолчанию company) |
| company | FK → Company, null=True, on_delete=CASCADE | Обязательна для scope=company |
| project | FK → Project, null=True, on_delete=CASCADE | Обязателен для scope=project; company наследуется от проекта |
| source_document | FK → Document, on_delete=CASCADE, related_name='internal_docs' | Исходный PDF из документооборота |
| doc_type | CharField(30), choices | customer_req, past_issues, internal_standard, other |
| title | CharField(255) | Название |
| is_active | BooleanField | Исключить из индекса без удаления |
| embedding_model | CharField(100), blank | Версия модели эмбеддингов на момент индексации |
| indexed_at | DateTimeField, null=True | Время последней успешной индексации |
| created_by / created_at / updated_at | — | Аудит |

#### InternalChunk (ИИ-контур)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| document | FK → InternalDocument, on_delete=CASCADE, related_name='chunks' | Родитель; tenant наследуется |
| seq | PositiveIntegerField | Порядок фрагмента; UniqueConstraint (document, seq) |
| text | TextField | Текст фрагмента |
| page_from / page_to | PositiveIntegerField, null=True | Привязка к страницам PDF (PyMuPDF) |
| embedding | VectorField(1024) | bge-m3 dense; индекс HNSW (cosine_ops) |

#### RuleDefinition (ИИ-контур)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| code | CharField(100), unique | Машиночитаемый код, «SPDS.STAMP.HEIGHT» |
| title | CharField(255) | Краткое название |
| body | TextField | Формулировка правила |
| rule_kind | CharField(10), choices | regex, keyword, manual |
| pattern | JSONField, null=True | Regex или ключевые слова |
| category | CharField(50), blank | Группа (рамка, штамп, шрифты, …) |
| severity | CharField(10), choices | blocker, major, minor, info |
| is_active / version | BooleanField / PositiveIntegerField | Актуальность и версия формулировки |
| tenant_scope / company / project | как у InternalDocument, по умолчанию global | В MVP правила глобальные; поля заложены сразу |
| created_by / created_at / updated_at | — | Аудит |

#### CheckRun (ИИ-контур)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| document_version | FK → DocumentVersion, on_delete=PROTECT, related_name='check_runs' | Объект проверки |
| initiated_by | FK → User, on_delete=PROTECT | Инициатор |
| status | CharField(10), choices | queued, running, done, failed, canceled |
| engine_version | CharField(50) | Версия набора правил и промптов («rules@2026.11.1») |
| rules_total / findings_total | PositiveIntegerField, default 0 | Статистика прогона |
| meta | JSONField, default=dict | Параметры прогона (включенные правила и пр.) |
| started_at / finished_at / created_at | DateTimeField | Тайминги |

**Мультитенантность прогона:** company/project наследуются от document_version → document → project; собственных tenant-полей у CheckRun нет.

#### PendingCheckResult (ИИ-контур)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| check_run | FK → CheckRun, on_delete=CASCADE, related_name='results' | Прогон |
| rule | FK → RuleDefinition, on_delete=PROTECT, null=True | Правило-источник; NULL — для находок LLM (Ф3+) |
| status | CharField(10), choices | pending, confirmed, rejected, edited |
| severity | CharField(10), choices | Снимок критичности на момент прогона |
| confidence | DecimalField(3,2), null=True | Уверенность (LLM-этапы; для Ф1 — NULL) |
| page | PositiveIntegerField, null=True | Страница листа |
| bbox | JSONField, null=True | Координаты [x0, y0, x1, y1] (PyMuPDF) |
| message | TextField | Что найдено |
| evidence | TextField, blank | Цитата-основание |
| model_name / prompt_version | CharField(100), blank | Модель и версия промпта, породившие находку |
| llm_call | FK → LLMCallLog, null=True, on_delete=SET_NULL | Связь с журналом вызова |
| reviewed_by | FK → User, null=True, on_delete=SET_NULL | Кто провалидировал |
| reviewed_at | DateTimeField, null=True | Когда провалидировал |

#### LLMCallLog (ИИ-контур)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| provider | CharField(50) | Провайдер («openrouter») |
| model | CharField(100) | Модель («glm-5.3-flash») |
| purpose | CharField(30) | check_explain, rag_answer, gip_report |
| prompt_tokens / completion_tokens | PositiveIntegerField, default 0 | Расход токенов |
| cost_est | DecimalField(10,4), null=True | Оценка стоимости, USD |
| latency_ms | PositiveIntegerField, null=True | Задержка |
| status | CharField(10), choices | ok, error |
| error_message | TextField, blank | Текст ошибки |
| prompt_version | CharField(50), blank | Версия промпта |
| check_run | FK → CheckRun, null=True, on_delete=SET_NULL | Привязка к прогону |
| user | FK → User, null=True, on_delete=SET_NULL | Инициатор |
| created_at | DateTimeField | |

**Правило:** тексты промптов и ответов в БД не хранятся (приватность компаний) — только метаданные; детальные логи — в лог-файле приложения.

#### TaskTemplate (модуль «Задания», Этап 1 — DESIGN_TASKS_SPEC.md 2.4)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| company | FK → Company, related_name='task_templates', CASCADE | Шаблон компании |
| source_section | FK → Section, null=True, on_delete=SET_NULL | Типовой раздел-источник |
| target_section | FK → Section, null=True, on_delete=SET_NULL | Типовой раздел-цель |
| title | CharField(255) | Название шаблона |
| description | TextField | Типовой текст задания |
| default_duration_days | PositiveIntegerField, default=5 | Типовой срок (дней) |
| checklist | JSONField, default=list | JSON-массив строк чек-листа |
| is_active | BooleanField, default=True | |

**Уникальность:** `(company, title)`.

#### DesignTask (модуль «Задания», Этап 1 — DESIGN_TASKS_SPEC.md 2.1)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name='design_tasks', CASCADE | Проект |
| source_section | FK → Section, related_name='design_tasks_source', PROTECT | Раздел-источник (АР) |
| target_section | FK → Section, related_name='design_tasks_target', PROTECT | Раздел-цель (КР) |
| author | FK → User, related_name='issued_design_tasks', PROTECT | Инициатор из отдела-источника (не обязательно ГИП) |
| assignee | FK → User, null=True, on_delete=SET_NULL | Исполнитель |
| template | FK → TaskTemplate, null=True, on_delete=SET_NULL | Шаблон, по которому создано |
| title | CharField(255) | Краткое название |
| description | TextField | Суть задания |
| due_date | DateField, null=True | Срок |
| status | CharField(20), choices, default=DRAFT | DRAFT, ISSUED, IN_PROGRESS, ON_HOLD, COMPLETED, REVIEW, ACCEPTED, RETURNED, CANCELLED |
| priority | CharField(10), choices, default=normal | low, normal, high, critical |
| issued_at / accepted_at | DateTimeField, null=True | Когда выдано / принято |
| closed_by | FK → User, null=True, on_delete=SET_NULL | Кто закрыл |
| external_id | CharField(100), null=True, db_index | Синхронизация с ГИП-Ассистентом (спека 7) |
| created_at / updated_at | DateTimeField | |

**Индекс:** `(project, source_section, target_section, title, created_at)` — вкладка «Задания» проекта. Матрица переходов статусов — в сервисе `update_task_status` (Этап 2).

#### DesignTaskStatusLog (модуль «Задания», Этап 1 — DESIGN_TASKS_SPEC.md 2.2)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| task | FK → DesignTask, related_name='status_logs', CASCADE | Задание |
| old_status / new_status | CharField(20) | Значения DesignTask.Status |
| changed_by | FK → User, PROTECT | Кто изменил |
| comment | TextField, blank | Причина (при возврате/уточнении) |
| created_at | DateTimeField, auto_now_add | |

#### DesignTaskAttachment (модуль «Задания», Этап 1 — DESIGN_TASKS_SPEC.md 2.3)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| task | FK → DesignTask, related_name='attachments', CASCADE | Задание |
| document | FK → Document, null=True, on_delete=SET_NULL | Привязка к документу проекта; связь теряется, вложение остаётся |
| file | FileField, null=True, `upload_to='design_tasks/attachments/%Y/%m/'` | Свободный файл |
| kind | CharField(20), choices | input, output, comment |
| uploaded_by | FK → User, PROTECT | Кто загрузил |
| created_at | DateTimeField, auto_now_add | |

#### DesignTaskChecklistItem (модуль «Задания», Этап 1 — DESIGN_TASKS_SPEC.md 2.5)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| task | FK → DesignTask, related_name='checklist_items', CASCADE | Задание |
| text | CharField(500) | Пункт |
| is_done | BooleanField, default=False | |
| done_by | FK → User, null=True, on_delete=SET_NULL | Кто выполнил |
| done_at | DateTimeField, null=True | Когда выполнил |

**Без уникальности:** одно задание может содержать несколько одинаковых пунктов.

**Планируется (S3-sync, `docs/S3_SYNC_PLAN.md` §3.3.3; NOT IMPLEMENTED):** в `RfiTask` — поля `cause_design_task` (FK → DesignTask, null=True) и `linked_tasks` (связь «RFI блокирует задания» с DesignTask). Требуется миграция; до неё контракт `rfis.json` выдаёт `null` / `[]`.

### 3.3. Связи

User 1─1 UserProfile
Company 1─N UserProfile
Company 1─N Project
Project 1─N Section
Section 1─N Folder
Folder 1─N Folder (parent)
Folder 1─N Document
Document 1─N DocumentVersion
Document 1─N DesignTaskAttachment (design_task_attachments, «Задания»)
Company 1─N TaskTemplate (task_templates, «Задания»)
Project 1─N DesignTask (design_tasks, «Задания»)
DesignTask 1─N DesignTaskStatusLog / DesignTaskAttachment / DesignTaskChecklistItem
Document 1─N InternalDocument (source_document, ИИ-контур)
InternalDocument 1─N InternalChunk
DocumentVersion 1─N CheckRun
CheckRun 1─N PendingCheckResult
и т.д.

## 4. Контракты сервисов ядра

*(Все сигнатуры фиксированы. Примеры функций:)*

def create_project(company, code, name, customer, gip, created_by) -> Project: ...
def create_folder(user, project, name, section=None, parent=None) -> Folder: ...
def upload_document(user, project, section, code, name, doc_type, file, comment, folder=None, ..., change_permission=None) -> DocumentVersion: ...
def move_document(user, document, folder) -> Document: ...
def generate_share_link(user, document) -> str: ...
def delete_document(user, document) -> Document: ... (мягкое удаление)
def restore_document(user, document) -> Document: ...
def empty_trash(user, project, file_storage) -> dict: ... (безвозвратно: FileStorage.delete() + БД)
def can_purge_trash(user, project) -> bool: ... (только admin компании / superuser)
def update_document_status(user, document, new_status) -> Document: ...
def create_issue(user, document, version, description, page_number, x_ratio, y_ratio) -> Issue: ...
def check_issue_permission(user, document) -> bool: ... (все ГОСТ-роли, кроме viewer)
def allowed_issue_statuses(user, issue) -> list[str]: ... (статусы по матрице ролей)
def update_issue_status(user, issue, new_status) -> Issue: ... (матрица переходов, closed_at/closed_by)
def export_pdf_with_issues(user, document) -> bytes: ... (PDF с маркапами через PyMuPDF)
def add_issue_comment(user, issue, text) -> IssueComment | None: ... (проверка чтения и роли)
def delete_issue_crop(user, issue) -> Issue: ... (удаление маркапа с проверкой прав)
def get_all_companies(platform_owner) -> QuerySet[Company]: ... (только для суперюзера)
def submit_feedback(user, company, message, category="BUG", page_url="", contact_email="", screenshot=None, file_storage=None) -> Feedback: ... (валидация message/category/email; скриншот через FileStorage)
def list_feedback(user, company, status=None, category=None) -> QuerySet[Feedback]: ... (admin компании / superuser; фильтры status/category)
def update_feedback_status(user, feedback, new_status, admin_comment=None) -> Feedback: ... (admin компании feedback / superuser; new_status in Status.values; admin_comment ≤ 2000; None — не менять, "" — очистить)
def create_api_token(user, company, name, scopes, expires_at=None) -> tuple[ApiToken, str]: ... (admin компании / superuser; валидные scopes; возвращает сырой токен один раз)
def revoke_api_token(user, token) -> None: ... (admin компании токена / superuser; is_active=False)
def list_api_tokens(user, company) -> QuerySet[ApiToken]: ... (admin компании / superuser; только токены своей компании)
def _clear_profile_cache(user) -> None: ... (внутренний хелпер: сбрасывает кэш обратной связи user.userprofile после смены роли/компании, чтобы проверки прав не «залипали»)

def can_view_all_tasks(user: User, project: Project) -> bool: ... — предикат «видит все задания проекта» (только ГИП/админ); тонкая обёртка над `_is_gip_or_admin`, используется сегмент-контролом вкладки «Задания» (Этап 3), чтобы UI и права не расходились.

**Management-команда:** `python manage.py backfill_profiles [--company ID] [--dry-run]` — создаёт `UserProfile` существующим пользователям без профиля (сигнал `create_user_profile` покрывает только новых), опционально привязывает к компании; роли не перезаписывает, идемпотентна.

**Правило:** upload_document() — единственная точка создания версий. move_document()/move_document_to_section() меняют только размещение; этап жизненного цикла меняется только через transition_document_zone(). Копирование документа СОД→СОД не поддерживается; download — выгрузка файла, не копия сущности.

## 5. Порты

### 5.1. FileStorage
class FileStorage(Protocol):
    def save(self, path: str, file) -> str: ...
    def get(self, path: str): ...
    def delete(self, path: str) -> None: ...

### 5.2. ExternalIntegrationPort — фактическое состояние

Порт `ExternalIntegrationPort` в репозитории **отсутствует**: файла `storage/ports/integration.py` нет; в каталоге `storage/ports/` — `file_storage.py` (FileStorage), `s3_gateway.py` (S3Gateway) и `__init__.py`. Метод `upload_anonymous_file` не реализован (0 вхождений).

Интеграция с внешними системами (ГИП-Ассистент, ВОР-билдер, Витро-трекер) идёт не через отдельный порт, а через приложение `external_api`: DRF-эндпойнты `/api/v1/...` с аутентификацией `ApiToken` и скоупами (раздел 6.2). Отдельный порт не создавался по правилу §2.3 «порт создаётся, когда появляется вторая реализация»; тестовый адаптер-заглушка для него не требуется.

Решение №12 (04.12.2026): File Drop (анонимная загрузка) — бэклог; при реализации получит отдельный порт и модель `UploadTicket`. Расширение несуществующего `ExternalIntegrationPort` из прежнего §6.4 снято.

### 5.3. LLMProvider (ai_checks/ports/llm.py, Этап 19)
class LLMProvider(Protocol):
    def complete(self, messages: list[dict], *, model: str | None = None,
                 json_mode: bool = False) -> LLMResponse: ...

Реализации:

1. **GigaChatProvider** (gigachat) — Сбер, OAuth + OpenAI-совместимый
   /chat/completions (api.giga.chat/v1). Основные модели:
   GigaChat-3-Pro (мощная), GigaChat-2-Max (быстрая), GigaChat-2 (базовая).
2. **StubLLMProvider** — заглушка без API-ключа (контур не падает,
   ответ синтезируется из найденных фрагментов).

Фабрика: ai_checks.adapters.llm_http.get_llm_provider(model).
Приоритет: GigaChat → Stub.

### 5.4. EmbeddingService (ai_checks/ports/embedding.py, Этап 19)
class EmbeddingService(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...
    @property
    def dim(self) -> int: ...            # 1024 (bge-m3 dense)
    @property
    def model_version(self) -> str: ...

Реализации (зачистка 2026-11-10): три провайдера, выбор через
фабрику ai_checks.adapters.embedding_factory.get_embedding_service():

1. **GigaChatEmbedding** (gigachat) — облако Сбера, OpenAI-совместимый
   /v1/embeddings через OAuth-токен GigaChatProvider (api.giga.chat/v1).
2. **CloudRuEmbedding** (cloudru) — Cloud.ru Foundation Models, BAAI/bge-m3,
   dense 1024, L2-нормализация (foundation-models.api.cloud.ru/v1).
3. **BgeM3OnnxEmbedding** (onnx) — локальный ONNX-инференс (CPU),
   bge-m3 dense 1024, CLS-pooling + L2 (AI_EMBEDDING_MODEL_DIR).

### 5.5. VectorBackend (ai_checks/ports/vector.py, Этап 19)
class VectorBackend(Protocol):
    def upsert(self, chunks) -> None: ...
    def search(self, vector, filters, top_k: int) -> list: ...

**Единственная реализация:** PgVectorBackend (PostgreSQL + pgvector, HNSW/cosine). Стабы NullVectorBackend и sqlite-vec не реализуются (решение 06.11.2026: Docker в локальной среде подтвержден).

## 6. Экосистема и интеграция

СОД (Stream-CAD) выступает центральным хабом (API Gateway) для:
1. **ГИП-Ассистент** (FastAPI/React).
2. **ВОР-билдер** (Python/NiceGUI).
3. **Витро-трекер** (Python/Streamlit).

### 6.1. Мультитенантность и роли (Platform Owner)
1. **Platform Owner (суперюзер Django):** Видит список компаний. Может создавать компании. Видит проекты компании, если `is_private=False`. Может использовать «Импersonation» для отладки.
2. **Company Admin (роль admin):** Видит только свою компанию. Создает проекты, разделы, добавляет участников.
3. **Режимы развертывания:** SaaS (облако Stream-CAD) и On-premise (коробка на сервере клиента).

### 6.2. Контракты API СОД (для внутренних систем)
- `POST /api/v1/projects/` (ГИП-Ассистент) — реализовано в 4A
- `GET /api/v1/projects/{code}/specifications/` (ВОР-билдер)
- `POST /api/v1/projects/{code}/vor/` (ВОР-билдер)
- `POST /api/v1/projects/{code}/issues/sync/` (Витро-трекер)
- `GET /api/v1/projects/{code}/issues/pending/` (Витро-трекер)

**4C/4D — реализованные контракты:**
- `GET /api/v1/projects/{code}/specifications/` — scope `projects:read`; возвращает строки `Specification` проекта (id, code, name, section_code, unit, quantity, note).
- `POST /api/v1/projects/{code}/vor/` — scope `projects:create`; создаёт строки `VorItem`; возвращает `{"created": N, "items": [...]}`. Требует admin/gip компании/проекта.
- `POST /api/v1/projects/{code}/issues/sync/` — scope `issues:sync`; принимает `external_id` (опционально), `document_code`, `issue_text`, `status`, `page_number`, `x_ratio`, `y_ratio`. При наличии `external_id` замечание ищется по нему в рамках проекта и обновляется, включая текст; без `external_id` — fallback по `document + description`.
- `GET /api/v1/projects/{code}/issues/pending/` — scope `issues:read`; возвращает замечания в статусах `NEW`, `IN_PROGRESS`, `REJECTED`, включая `external_id` и `assignee_username`.

**Аутентификация API (4A):**
- Заголовок `Authorization: Bearer <token>`. Токен ищется по SHA-256 хэшу, проверяются `is_active`, `expires_at` и активность пользователя-создателя.
- `request.user` = создатель токена (проверка обычных прав), `request.auth` = `ApiToken` (проверка scopes).
- Обязательный scope для создания проекта — `projects:create`.
- Компания проекта берётся из `ApiToken.company`; параметр `company` в теле запроса игнорируется (изоляция компаний).
- Ошибки возвращаются в конверте `{"errors": {...}}`: 401 — нет/невалидный/истёкший токен, 403 — нет scope, 400 — ошибка валидации.

**`POST /api/v1/projects/` — тело запроса:**
```json
{
  "code": "TEST-API-01",
  "name": "Тест API",
  "customer": "ООО Тест",
  "base_code": "2345-12",
  "template_key": "FULL"
}
```
`code` и `name` обязательны; `customer` и `base_code` — опциональны; `template_key` — `PD_87`, `RD_GOST` или `FULL` (по умолчанию `FULL`).
Успех — `201 {"id": 1, "code": "TEST-API-01", "name": "Тест API"}`. Дубликат `code` — 400.

**Управление токенами (UI, 4A):**
- `GET /api-tokens/` — список токенов компании (admin / superuser).
- `POST /api-tokens/create/` — создание; сырой токен показывается один раз.
- `POST /api-tokens/<id>/revoke/` — отзыв.

### 6.3. Интеграция с SharePoint
- **Маркапы на PDF:** Пины на чертеже (Этап 8).
- **Панель замечаний с чатом:** Слева — документ, справа — замечания (Этап 9).
- **Синхронизация с SharePoint:** Используем библиотеку `httpx` для работы с REST API SharePoint (для импорта файлов и замечаний).

### 6.4. Вдохновение от Nextcloud — бэклог (решение владельца №12 от 04.12.2026)

Пункт 6.4 снят как самостоятельная инициатива: ни одна из идей не входит в волны 3.0 и не создаёт новых моделей. Актуальные решения:

1. **WebDAV — бэклог, кандидат в волну D после R.**
   - WebDAV-сервер поверх `FileStorage` (чтение, персональный токен), затем запись версии только через `upload_document` с обязательной причиной (ChangeSet). Отдельный адаптер порта без серверной части сценарий «папка проекта как сетевой диск» не закрывает; формулировки — стратегический отчёт, ч. II, п. 3.1.
2. **File Drop — бэклог со сценарием.**
   - Одноразовая ссылка с TTL и лимитом, внешняя страница загрузки без учётной записи, уведомление ГИПу, карантинный статус и ручная регистрация файла человеком. Пересмотр — при появлении контрагентов без почты и без учётки; формулировки — ч. II, п. 3.2. До реализации `upload_anonymous_file` не существует.
3. **Лента активности — не отдельная инициатива.**
   - Реализуется волной W4: `AuditEvent` — единый append-only журнал, страница «История объекта», экспорт. Отдельная модель `DocumentEvent` не вводится; см. MASTER_SPEC_3_0.md, W4.

**Ограничение:** функционал Nextcloud (чаты, календари) не копируется; WebDAV и File Drop — только бэклог, в поставку 3.0 не входят. Волна D в Спеке 3.0 не планируется.

## 7. Правила для ИИ-агента Kilo

1. Следовать структуре из раздела 2.1.
2. Бизнес-логику писать только в domain/services.py.
3. Использовать upload_document() как единственную точку создания версий.
4. Не добавлять Celery, Redis, pgvector, MCP-сервер, пока явно не попросят (ИИ-контур — Этап 19, раздел 8 — явное разрешение на Celery, Redis и pgvector; MCP-сервер в MVP не входит).
5. Не менять модели из раздела 3.2 без обновления этого файла.
6. Не предлагать микросервисы и альтернативные фреймворки.
7. Не создавать API-эндпоинты напрямую во views — только через сервисы и порты.

### 7.1. Дизайн-система и токены (по итогам аудита)
**Принцип:** Один смысл — один цвет. Статусные цвета одинаковы во всех контекстах: в панели замечаний, в бейджах таблиц, в маркерах на листе PDF и в экспорте PyMuPDF.

**Источник правды:** `tokens.json` (формат W3C Design Tokens). Из него генерируются:
- `tokens.css` — CSS-переменные для Bootstrap 5.
- `status_map.js` — карта статусов для PDF.js (замена `STATUS_COLORS`).
- `status_palette.py` — палитра для PyMuPDF (чтобы экспорт PDF с маркапами использовал те же цвета).

**Правило:** Если нужно изменить цвет статуса — меняется только `tokens.json`, и это разъезжается по всем средам одним коммитом.

**Стек:** Bootstrap 5 + ванильный JS + HTMX. Никаких SPA.

## 8. ИИ-контур (ai_checks) — введено в 1.6

Отдельное Django-приложение `ai_checks` (см. 2.1), изолированное от ядра storage: существующие модели (Document, DocumentVersion, Issue, Notification и др.) не изменяются — контур читает их через сервисный слой и добавляет только свои модели (раздел 3.2) и порты (разделы 5.3–5.5). Включается фича-флагом.

### 8.1. Фича-флаг

| Флаг | По умолчанию | Действие |
|---|---|---|
| `AI_CHECKS_ENABLED` | `False` | Включает URL, сервисы и Celery-задачи `ai_checks`. Миграции применяются независимо от флага (пустые таблицы не влияют на основной путь работы системы). |

### 8.2. Мультитенантность знаний

Существующая мультитенантность СОД (Project.company + UserProfile.company, раздел 3.1) дополняется уровнями видимости источников знаний:

| tenant_scope | Видимость | Обязательные поля |
|---|---|---|
| global | всем компаниям (системная база знаний) | company = NULL, project = NULL |
| company | одной компании | company (FK), project = NULL |
| project | одному проекту | project (FK); company наследуется от проекта |

Правило выборки в сервисном слое: `(tenant_scope = 'global') OR (company = текущая компания) OR (project = текущий проект)`. Изоляция — фильтрами queryset (RLS на уровне PostgreSQL в MVP не применяется). У CheckRun / PendingCheckResult / LLMCallLog собственных tenant-полей нет — company/project наследуются от document_version → document → project.

### 8.3. Инфраструктура: один кодовый путь dev = prod

- Векторное хранилище — PostgreSQL + pgvector в обоих окружениях.
- Локально: `docker-compose.dev.yml` (образы `pgvector/pgvector:pg16` и `redis:7-alpine`).
- Прод: существующий PostgreSQL, расширение подключается миграцией (`CREATE EXTENSION vector`; обратная операция — `DROP EXTENSION`).
- Стабы `NullVectorBackend` и `sqlite-vec` не реализуются (решение 06.11.2026: Docker в локальной среде подтвержден); `PgVectorBackend` — единственная реализация `VectorBackend` (5.5).
- Зависимости (`pgvector`, `onnxruntime`, `httpx` и др.) добавляются в `requirements.txt` отдельным ТЗ Кодеру на шаге Ф0.1 — документация текст требований не меняет.

### 8.4. Конвейер проверок (MVP)

1. Celery-задача берет `DocumentVersion`; PyMuPDF извлекает текст и координаты (PyMuPDF уже используется в СОД — экспорт PDF с маркапами, наложение версий).
2. Ф1: RuleEngine прогоняет активные `RuleDefinition` → `PendingCheckResult(status=pending)`.
3. Ф2: по запросу пользователя — поиск по `InternalChunk` с фильтром `tenant_scope`; ответ с цитатами и ссылками на источник.
4. Автор подтверждает/отклоняет находки (`reviewed_by`, `reviewed_at`).
5. Каждый внешний вызов модели фиксируется в `LLMCallLog`.

### 8.5. User Flow (проектный; детализируется в ТЗ фаз Ф1–Ф2)

- Запуск: карточка документа/версии → кнопка «Проверить» (видна при `AI_CHECKS_ENABLED=True`) → статус прогона отображается в карточке.
- Результат: список находок (серьезность, страница, bbox, обоснование) со ссылками на место в PDF-вьювере; у каждой находки кнопки «Подтвердить»/«Отклонить».
- RAG: поле вопроса в контексте проекта → ответ с цитатами из внутренних документов (с указанием источника и tenant-уровня).
- НЕТ UI — НЕТ ФИЧИ (HANDOFF №8): каждая фаза сдается вместе с работающим интерфейсом.

### 8.6. RAG по нормам — отложен (важно)

Готового легального API с актуальными текстами ГОСТ/СП не существует: ЦБС — платно и без публичной документации; Техэксперт — юридический риск для SaaS; данные Минстроя — реестр требований, а не библиотека текстов; Цифровой Стандарт — платно. Решение владельца (06.11.2026): RAG по нормативам для SaaS отложен; это on-premise опция (ручная загрузка 5–10 ГОСТ/СП силами организации), не часть SaaS. В MVP RAG работает по внутренним документам (требования заказчика, прошлые замечания, внутренние стандарты) — см. 8.2 и модели InternalDocument / InternalChunk.

### 8.7. VLM-проверка (Ф3) — в бэклоге

VLM-проверка запускается только после накопления эталона 30–50 размеченных листов; до этого — RuleEngine (Ф1) + RAG по внутренним документам (Ф2, урезанная). Кандидаты VLM (GLM-5.3-Flash, Qwen3-VL-Plus, DeepSeek Vision) сравниваются на эталоне; итоговый выбор — по результатам бенчмарка. Генерация отчетов для ГИПа — DeepSeek (Ф4 Этапа 19 в MASTER_SPEC.md).

## 9. Приложение help (вкладка «Помощь», этап H1)

- Модели и миграции отсутствуют: статьи — файлы docs/help/*.md (YAML-шапка: slug, title, section, order, keywords, updated).
- help/content.py — загрузчик: PyYAML для шапки, markdown-it-py (html=False) для тела, якоря заголовков через mdit-py-plugins. Кэш в процессе, сигнатура по mtime; битый файл пропускается с warning, страница не падает.
- Маршруты: /help/ (редирект на start) и /help/<slug>/ (неизвестный slug → 404). Все вьюхи под LoginRequiredMixin.
- Каталог статей задаётся settings.HELP_CONTENT_DIR (BASE_DIR / 'docs' / 'help') и попадает на прод вместе с git-чекаутом.
- Ссылка «Помощь» в топбаре статична (start); контекстность по вкладке — этап H3 (help/context_map.py).
- static/js/sw-bypass-list.js перегенерирован скриптом; /help/ исключён из кэша сервис-воркера.

## 10. Почтовый контур (mail/) — волна P, этап P-1 (1.11)

Контур К10 (ТЗ 2.4, Спека 3.0 волна P): обработка внешней электронной почты — сбор, реестр, конвертация «письмо → задание/документ» (P-3), MCP (P-4), LLM-сортировка (P-5), RAG-индексация (P-6). Этап P-1: модели, реестр, порт транспорта. Не мессенджер и не корпоративный чат (осознанный отказ ТЗ 1.4).

### 10.1. Структура приложения

```
mail/
├── domain/
│   ├── models.py      # EmailAccount, IncomingEmail, EmailAttachment,
│   │                  # OutgoingEmail, EmailTaskLink, EmailDocumentLink,
│   │                  # EmailNumberRegistry, EmailCategory (справочник P5),
│   │                  # Mailbox, MailTask (P-7а / P-6а)
│   ├── eml.py         # P-7а: парсер файла .eml (stdlib email; plain,
│   │                  # multipart, html→text, Message-ID, битый файл)
│   ├── services.py    # сбор из RawEmail, оркестрация P-2 (лок, watermark,
│   │                  # счётчики останова, алерты, суточный лимит В11),
│   │                  # конвертации P-3 (задание/документ/перенаправление,
│   │                  # «Re:»), статусы/категории/привязки с правами,
│   │                  # «спам», справочник категорий, журнал LLM (метаданные),
│   │                  # номера «П-YY-N»/«ИСХ-YY-N», P-7а: ручной завоз .eml,
│   │                  # очередь владельца, привязка к объекту, задания,
│   │                  # досье объекта, «мои задания»
│   ├── crypto.py      # P-2: Fernet-шифрование секрета, MAIL_SECRET_KEY,
│   │                  # fail-closed (без ключа сбор/отправка не стартуют)
├── ports/
│   ├── mail_transport.py  # MailTransport (Protocol) + RawEmail/RawAttachment
│   │                      # + MailConnectionError
│   └── mail_lock.py       # P-2: FetchLock (Protocol), ключ mail:fetch:<id>,
│                          # TTL = poll_interval × 2
├── adapters/
│   ├── null_transport.py  # NullTransport — тестовый адаптер (правило 7 Спеки)
│   ├── imap_smtp.py       # P-2: боевой транспорт IMAP/SMTP (TLS; 465 SSL /
│   │                      # 587 STARTTLS), лимиты 100 писем / 25 МБ
│   ├── redis_lock.py      # P-2: боевой лок (redis-py, CELERY_BROKER_URL;
│   │                      # Redis недоступен → пропуск, fail-safe)
│   ├── local_lock.py      # P-2: тестовый лок (правило 7)
│   ├── views.py / urls.py / filters.py   # страница «Почта» (/mail/),
│   │                      # ручной сбор (POST /mail/fetch/, роль ПДО),
│   │                      # формы конвертаций P-3, карточка исходящего,
│   │                      # P-7а: завоз .eml, очередь владельца,
│   │                      # подтверждение привязки, досье объекта,
│   │                      # «мои задания»
│   └── templates/mail/    # inbox.html (кнопка сбора, бейдж останова),
│                          # _inbox_table.html, email_card.html,
│                          # email_create_task_form.html,
│                          # email_register_document_form.html,
│                          # email_forward_form.html,
│                          # email_outgoing_card.html,
│                          # queue.html, confirm_binding.html,
│                          # object_dossier.html, my_tasks.html,
│                          # import_eml.html (P-7а)
├── management/commands/
│   ├── reencrypt_mail_secrets.py  # P-2: дошифровка legacy / ротация ключа
│   ├── import_eml.py              # P-7а: завоз письма .eml из файла
│   └── mail_cleanup_old.py        # М-4-ХОЗ-1: разовая зачистка старых
│                                  # писем «спам» (new/classified, dry-run)
├── tasks.py           # P-2: Celery fetch_mail_all (Beat, тик 1 мин)
└── tests/
```

Celery-задача mail.tasks.fetch_mail_all — в CELERY_BEAT_SCHEDULE
(тик раз в минуту); фактический интервал каждого ящика —
EmailAccount.poll_interval (по умолчанию 300 с), воркер в dev —
eager-режим (CELERY_TASK_ALWAYS_EAGER=True, брокер не нужен).

Конвенции ядра сохранены: «гексагон лайт» (бизнес-логика только в services.py), файлы через порт FileStorage (FileField поверх default_storage — тот же механизм, что у DocumentVersion), мультитенантность по UserProfile.company.

### 10.2. Модели (Спека P1; миграции — Координатор, правило 4)

| Модель | Суть | Ключевые правила |
|---|---|---|
| EmailAccount | Ящик: name, protocol(imap), host, port, smtp_host, smtp_port, login, secret, folder_filters(JSON), active, poll_interval; watermark сборщика last_uid/uidvalidity/last_fetch_at; счётчики останова last_error/failure_count/alert_sent_at | company FK (мультитенантность 0.3 Спеки); secret — ТОЛЬКО Fernet-токен (шифруется при сохранении, ключ MAIL_SECRET_KEY из окружения, fail-closed); уникальность (company, host, login); smtp_host пуст → ящик только для сбора (P-2: SMTP-сервер может отличаться от IMAP, напр. imap.timeweb.ru:993 / smtp.timeweb.ru:587) |
| IncomingEmail | Письмо реестра: message_id, subject, sender_name/sender_email, received_at, registered_no «П-YY-N», status, category (код справочника EmailCategory), category_confidence, category_confirmed_by/at (подтверждение человеком, аудит п. 25), llm_run FK, assigned_to FK, project FK, raw_file, body_text, body_html, search_vector, urgency(low/normal/high), due_date; P-7а: mailbox FK (ящик-источник), to_addresses (JSON, адресаты To), suggested_object FK (подсказка объекта), binding_confirmed_by/at (подтверждение привязки владельцем ящика) | уникальность (email_account, message_id) — идемпотентность сборщика; email_account допускает NULL (ручной завоз .eml через Mailbox — без серверного аккаунта); частичный уникальный индекс (company, message_id) WHERE mailbox IS NOT NULL — дедуп ручного завоза (P-7а-fix); письма без ящика: legacy P-2 (email_account NOT NULL) — по правилам реестра, осиротевший ручной завоз (email_account NULL) — только администратор; индекс (company, status, received_at), (company, created_at) — суточный счётчик В11; GIN по tsvector (search_vector, заполнение — P6); llm_run → ai_checks.LLMCallLog (журнал Ф0–Ф2, правило 9 Спеки), purpose mail_classify, только метаданные (P-5); PROTECT по ящику |
| Mailbox | Рабочий ящик сотрудника — company FK, user FK (владелец), email, display_name, status (active\|disabled); P-7б: IMAP-подключение host, port, encryption (ssl\|starttls), login, secret, poll_interval; watermark поллера last_seen_uid/uidvalidity, last_fetch_at, last_fetch_created, last_error/failure_count | уникальность (company, email); secret — ТОЛЬКО Fernet-токен (шифрование при сохранении, ключ MAIL_SECRET_KEY из окружения, fail-closed — тот же механизм, что у EmailAccount P-2), открытое значение не выводится в UI/формах/админке; адрес нормализуется в save(); ящик-источник письма: ручной завоз и IMAP-поллер (email_account = NULL) |
| MailTask | P-7а: задание из подтверждённого письма — company FK, object FK (storage.Project), email FK (PROTECT), title, description, assignee FK, due_date, status (new\|in_progress\|done), created_by, completed_at | просрочка вычисляется (due_date < сегодня и не done); отдельная от DesignTask лёгкая рабочая единица почтового потока (у DesignTask обязательны разделы проекта и матрица статусов волны 2); ссылка на письмо обязательна |
| EmailAttachment | Вложение: filename, size, sha256, file (FileStorage), ocr_status | sha256 — контроль целостности; OCR — P-6 |
| OutgoingEmail | Исходящее: subject, to_addresses/cc_addresses(JSON), registered_no «ИСХ-YY-N», body_text, sent_at, status draft\|queued\|sent\|failed, related_object (полиморфная ссылка contenttypes), created_by | номер присваивается при отправке (P-3); task/transmittal/invoice — related_object в волну T |
| EmailTaskLink | Письмо ↔ DesignTask, created_by, created_at | many-to-many (письмо → несколько заданий, P-3); уникальность (incoming_email, task) |
| EmailDocumentLink | Письмо ↔ Document ядра, note | уникальность (incoming_email, document); PROTECT по документу |
| EmailNumberRegistry | Счётчик номеров НА КОМПАНИЮ: last_incoming, last_outgoing | паттерн ChangePermissionRegistry ядра: select_for_update, сквозные номера без дыр |
| EmailCategory | Справочник категорий сортировки P5: code (slug, уникальный), title, description, notify_route(none\|task\|document\|notify), sort_order, is_active, updated_at | ТЗ 5.2/8.3 — конфигурируемые данные, правка администратором без релиза (аудит п. 5); стартовый набор 7 кодов сеется data-миграцией mail/0005; письмо хранит код, неизвестный/отключённый — отказ; используемую категорию нельзя удалить (только отключить); маршруты зафиксированы на будущее (до W не выполняются — Р5) |

### 10.3. Схема статусов письма (правило 2 Спеки)

```
new ──→ classified ──→ in_task ──→ registered ──→ archived
  │          │              │             │
  └──────────┴──────────────┴─────────────┴──→ archived

любой статус (кроме archived) ──→ spam (восстановимо; право ПДО/ГИП/РО/админ)
spam ──→ classified (если категория известна) / new
```

- `new → classified`: LLM-сортировка (P-5) или ручная смена категории (P-1: сервис `set_email_category`).
- `classified → in_task`: конвертация «Создать задание» (**реализовано в P-3**: `create_task_from_email`); `→ registered`: «Зарегистрировать документ» (**P-3**: `register_email_document`). Конвертации допустимы из new/classified/in_task/registered; из archived/spam — нет (терминальные). Письмо → несколько заданий разрешено (EmailTaskLink, уникальность (email, task)).
- `→ archived`: ручное архивирование (право ГИП/РО, сервис `change_status`); матрица переходов — в `mail/domain/services.py::STATUS_TRANSITIONS`.
- `spam`: скрывает письмо из общих списков (видно только держателям права «спам» при явном фильтре); восстановление возвращает classified/new.

### 10.4. Порт MailTransport (Спека P2, P-1 = порт + NullTransport)

```python
@runtime_checkable
class MailTransport(Protocol):
    def fetch_new(self, account) -> list[RawEmail]: ...
    def send(self, msg) -> bool: ...
```

- `RawEmail` — контракт сборщика: message_id, received_at, uid, subject, sender_name/sender_email, body_text, body_html, raw_bytes (RFC822-архив), attachments (RawAttachment: filename, content, content_type).
- `NullTransport` (mail/adapters/null_transport.py) — обязательный тестовый адаптер: отдаёт очередь RawEmail, переданную в конструктор, send — no-op.
- `ImapSmtpAdapter` (mail/adapters/imap_smtp.py, P-2): imaplib/smtplib + TLS. Сбор — IMAP4_SSL (порт 993), поиск «UID last+1:*» по watermark `EmailAccount.last_uid` (квирк RFC 3501 — сам last фильтруется); смена UIDVALIDITY — полная сверка, дублей по (account, message_id) нет. Лимиты цикла: 100 писем (остаток добирается следующим циклом), вложение 25 МБ (сверх — заглушка с путём к исходному письму). Отправка — SMTP с TLS: 465 → SMTP_SSL, прочие (587) → STARTTLS обязателен, отката на открытый SMTP нет; некорректный адрес отсекается до SMTP; SMTP-реквизиты — smtp_host/smtp_port ящика. Состояние последнего цикла — атрибуты адаптера last_seen_uid/last_uidvalidity (сигнатура порта не меняется). Соединения — через фабрики (тесты подставляют подделки, правило 7). P-2-fix: при пустой выдаче после смены UIDVALIDITY адаптер отдаёт явный `last_seen_uid='0'` (раньше — пустую строку), а сервис `_register_fetch_success` принимает 0 как валидный watermark — иначе новый `uidvalidity` сохранялся без сброса `last_uid`, и письма с UID ниже старого watermark терялись. P-2-фикс-2: `folder_filters` у EmailAccount — не более одной папки: legacy-сборщик хранит один watermark `last_uid`/`uidvalidity` на ящик, а UIDVALIDITY у IMAP — на папку; при двух папках пара не сходится, и часть писем не собирается (per-folder watermark — бэклог, не реализуется). Валидация — в форме админки.
- Celery `fetch_mail_all` по Beat (тик 1 мин; фактический интервал — poll_interval ящика, неактивные не опрашиваются), redis-лок параллельных запусков, шифрование секрета, лимиты цикла — **реализовано в P-2**.
- Сбор: `fetch_new_emails(account_id, transport=None)` — синхронный цикл «транспорт → create_incoming_email» (идемпотентность по (email_account, message_id)); `fetch_mail_account` — с watermark и счётчиками останова; `fetch_mail_all(company, force, transport, lock_factory)` — цикл по ящикам с локом (порт FetchLock).
- Лок (P-2): ключ `mail:fetch:<account_id>`, TTL = poll_interval × 2. Боевой адаптер RedisFetchLock — redis-py (`redis==6.4.0`, уже в requirements; Django-кэш FileBasedCache не имеет lock(), django-redis — новая зависимость, не согласована). Redis недоступен → acquire() = False (пропуск цикла + ERROR в лог; решение «пропуск, не ретрай» зафиксировано в отчёте P-2). Тестовый адаптер — LocalFetchLock (правило 7). `release()` — атомарное compare-and-delete по уникальному токену владельца (Lua-скрипт): истёкший и перевзятый другим воркером лок не снимается (доработка приёмки D2).
- Секрет ящика (P-2, контракт P-2_стенд.md §2; P-7б-fix — Mailbox): в БД только Fernet-токен («gAAAAA…»); `EmailAccount.save()` и `Mailbox.save()` шифруют изменённый открытый секрет; без/с неверным MAIL_SECRET_KEY — MailSecretKeyError: сбор/отправка не стартуют, открытый секрет в БД не пишется. Распознавание «уже зашифровано» — структурная проверка токена (base64-urlsafe, версия 0x80, длина/выравнивание), а не только префикс: пароль, начинающийся с «gAAAAA», не принимается за шифротекст. Ротация — `manage.py reencrypt_mail_secrets` для ОБЕИХ моделей (EmailAccount и Mailbox): порядок — поставить новый ключ в `MAIL_SECRET_KEY`, старый временно в `MAIL_SECRET_KEY_OLD`, выполнить команду (читает старым, пишет новым; при нерасшифровываемом токене останавливается до записи), удалить `MAIL_SECRET_KEY_OLD`, перезапустить worker/beat.
- Алерты останова (P-2, канал утверждён владельцем 02.12.2026): после 3 подряд неудачных циклов — email через существующий SMTP-контур уведомлений (storage.tasks.send_notification_email) на MAIL_ALERT_EMAIL (пусто → DEFAULT_FROM_EMAIL) + ERROR в лог; один алерт на инцидент (alert_sent_at), восстановление закрывает инцидент; вебхук отложен. В тексте алерта — ящик, компания, время последнего успеха, класс ошибки; секрета нет.
- Суточный лимит организации (В11, ТЗ 3.10, аудит п. 1): `MAIL_DAILY_INCOMING_LIMIT` (settings, 10 000) — число принятых писем компании за календарные сутки зоны проекта (агрегат по `created_at`; дата из заголовка письма недоверенная). При исчерпании цикл останавливается: сообщение в `last_error` ящика и в алерт-канал (тот же SMTP-контур), письма до превышения сохранены (fail-safe, каждая запись в своей транзакции); `last_error` не затирается успешным циклом; на следующие сутки счётчик обнуляется. P-7б-fix: тот же лимит проверяется в поллере `Mailbox` перед созданием письма — остановка без сдвига watermark и `last_fetch_at`, без `disabled`, INFO в журнал; продолжение следующим циклом. P-2-fix: в поллере лимит проверяется ДО `fetch_new` — при исчерпании цикл возвращает `limit_reached` без сетевой активности (watermark и `last_fetch_at` не двигаются, ящик активен).
- Админка (P-2 UI): модели mail зарегистрированы в Django admin; watermark-поля ящика — readonly (часть Е.1), активный ящик без секрета — не блокирующее предупреждение (часть Е.2); справочник категорий редактируется без релиза, занятую категорию удалить нельзя.
- UI (P-2): кнопка «Собрать почту» (POST /mail/fetch/, скоуп MAIL_PDO_ROLES — фактическое поведение admin/gip/manager по конвенции ядра зафиксировано в отчёте) и бейдж «сбор остановлен N минут» на странице «Почта» (реестр при останове не падает).
- Поллер рабочих ящиков Mailbox (P-7б; P-7б-fix, **реализовано**, миграция mail/0009): отдельный порт `MailboxTransport` (`mail/ports/mailbox_mail.py`) и адаптер `MailboxImapAdapter` (`mail/adapters/imap_mailbox.py`) — IMAP4_SSL (993) или IMAP4 + STARTTLS (незашифрованного режима нет), таймаут сети `MAIL_IMAP_TIMEOUT` (60 с), продолжение с `Mailbox.last_seen_uid`/`uidvalidity`, лимит 100 писем за цикл. При смене UIDVALIDITY — полная сверка; если первая выдача после смены пустая, адаптер явно отдаёт `last_seen_uid='0'`, и сервис принимает 0 как валидный watermark (P-7б-fix №1). Celery-задача `mail.tasks.poll_mailboxes` по Beat (тик 1 мин; фактический интервал — `Mailbox.poll_interval`, по умолчанию 300 с, как у сборщика P-2), лок — ключ `mail:poll:<id>` (пространство ключей отдельно от `mail:fetch:<id>`). Скачанное письмо разбирается СУЩЕСТВУЮЩИМ парсером `mail.domain.eml.parse_eml` (MIME-логика не дублируется) и создаётся общим сервисом `_create_mailbox_email`: `mailbox` = ящик, `email_account` = NULL (ручной завоз и поллер — одна семантика «рабочая переписка»). Дедуп — частичный уникальный индекс `(company, message_id) WHERE mailbox IS NOT NULL`; параллельная гонка (`IntegrityError`) обрабатывается как дубль. **Классификация поллера отложенная (P-7б-fix №2):** поллер только ставит письмо в очередь P-5 (`schedule_email_classify`/`classification_queued_at`), разбор — `process_classification_queue`, который уважает `MAIL_CLASSIFY_DAILY_LIMIT`: письма сверх лимита остаются в очереди и автоматически классифицируются на следующих тиках после восстановления лимита (а не «навсегда мимо»); `no_provider`/ошибка модели также оставляют письмо в очереди (retry-семантика P-5). Ручной `import_eml` по-прежнему классифицирует синхронно (пользователь у экрана). SPAM-подсказка убирает письмо из очереди подтверждения по факту появления. **В11 в поллере (P-7б-fix №4):** перед созданием письма проверяется `mail_daily_incoming_count` против `MAIL_DAILY_INCOMING_LIMIT`; при исчерпании цикл останавливается БЕЗ сдвига watermark и без `disabled` (INFO в журнал, продолжение следующим циклом). Отказоустойчивость: ошибка подключения/аутентификации и ЛЮБЫЕ неожиданные исключения увеличивают `failure_count` (P-7б-fix №5.7); после `MAIL_MAILBOX_FAILURE_THRESHOLD` (3) подряд неудач ящик переводится в `disabled` с сообщением в `last_error` и ERROR в журнал; успешный цикл сбрасывает счётчик. Тела писем и вложения в лог не пишутся, секрет в сообщениях об ошибках отсутствует. Карточка ящика — `/mail/mailboxes/` и `/mail/mailboxes/<id>/` (реквизиты подключения, статус последнего сбора «когда/сколько новых/ошибка», кнопка «Проверить подключение» — синхронный IMAP-логин без сбора; секрет только на запись); чужой ящик по id — 404 (P-7б-fix №8). P-2-fix: тело письма забирается `BODY.PEEK[]` вместо `RFC822` — флаг `\Seen` в ящике сотрудника не ставится (письма не помечаются прочитанными); цикл дополнительно ограничен бюджетом времени `MAILBOX_CYCLE_TIME_BUDGET` (по умолчанию 240 с): при исчерпании выборка останавливается, watermark — по последнему выбранному письму, остаток добирается следующим циклом; TTL лока `mail:poll:<id>` = `max(4×MAIL_IMAP_TIMEOUT, бюджет + 2×MAIL_IMAP_TIMEOUT) + 600` с (600 с — константа запаса на разбор/сохранение, не настройка) — при штатных значениях выше worst-case сетевой части цикла, перекрытие двух циклов одного ящика исключено; В11 проверяется до `fetch_new` (без сети), при этом `failure_count`/`last_error` пред-проверкой не затираются (P-2-fix-2).
- Ограничения P-7б (P-7б-fix №6, бэклог без кода): письмо с ошибкой разбора `parse_eml` пропускается и автоматически не повторяется — оно остаётся в ящике до следующей смены UIDVALIDITY или ручного завоза; счётчик суточного лимита классификаций приблизительный (считаются письма, у которых текущий `llm_run` создан сегодня: повторная классификация отвязывает прежний лог, retry-логи не связаны с письмом, параллельные тики могут кратковременно превысить лимит).

### 10.5. Права (Спека P1) и роль ПДО

| Действие | Роли (Спека P1) | Реализация (P-1.2, решение владельца от 02.12.2026) |
|---|---|---|
| Просмотр реестра | все штатные | admin, manager, gip, developer, checker, normocontrol, pdo, viewer (STAFF_ROLES); customer/contractor — внешние, не допускаются |
| Привязка проекта/исполнителя | ГИП, РО | gip, manager |
| Смена категории | ГИП, РО, инженер ПДО | pdo, gip, manager, admin — роль pdo добавлена к скоупу P-1, прежние роли прав не теряют |
| «Спам» / восстановление | ПДО | pdo, gip, manager, admin — отклонение от Спеки («только ПДО») по решению владельца: прежние роли прав не теряют (зафиксировано в отчёте P-1.2) |
| Ручной (аварийный) сбор | ПДО | pdo, gip, manager, admin — решение владельца P-1.2 (аудит п. 21) |
| Чтение карточки документа, созданного из письма | — (открытый вопрос P-3) | pdo читает документы, созданные из писем ЕГО компании (В6, аудит/Р7): check_read_permission → EmailDocumentLink → IncomingEmail → company; редактирование pdo по-прежнему запрещено |

Суперюзер проходит проверки по конвенции ядра (is_superuser). Мультитенантность: письма фильтруются по компании профиля; письма компании A не видны B (включая действия).

### 10.6. UI (правило 3 Спеки)

- Страница «Почта» (`/mail/`): реестр с фильтрами (статус, категория, проект, исполнитель, срок), HTMX-перегрузка списка (`hx-get` формы → `#mail-list`, фрагмент `_inbox_table.html`); P-2: кнопка «Собрать почту» и бейдж «сбор остановлен N минут».
- Карточка письма (`/mail/<id>/`): вложения с SHA-256 и скачиванием (`mail:attachment_download`), панель действий, индикатор LLM-подсказки (данные с P-5).
- Действия P-1: привязка (проект/исполнитель), категория, «Спам»/«Не спам».
- Конвертации P-3 (**реализовано**, заглушки 501 сняты):
  - «Создать задание» (`GET/POST /mail/<id>/create-task/`): форма предзаполнена темой/текстом письма (2000 знаков)/сроком; проект и разделы (optgroup по проектам, без COMMON), исполнитель, приоритет — выбор человека; POST → задание DRAFT ядра, EmailTaskLink (всегда), письмо → in_task, редирект в карточку задания. Чекбокс «Копировать вложения в задание» (default выкл., В8): при включении файлы письма копируются как DesignTaskAttachment kind=input (исходные не трогаются); автор задания — инициатор конвертации (В9);
  - «Зарегистрировать документ» (`GET/POST /mail/<id>/register-document/`): вложения письма → версии одного документа ядра через upload_document (пустой шифр → ГОСТ-генерация; шифр первого файла переиспользуется для остальных), EmailDocumentLink, письмо → registered, редирект в карточку письма (прослеживаемость — блок «Связи»);
  - «Перенаправить» (`GET/POST /mail/<id>/forward/`): черновик «Fwd: …» с цитатой письма, related_object — письмо;
  - карточка исходящего (`/mail/outgoing/<id>/`) — черновик «Re: …»/«Fwd: …», явная отправка (ГИП/РО) через боевой SMTP-транспорт P-2, рег. № «ИСХ-YY-N»;
  - карточка задания (`storage`): блок «Источники» со ссылками на письма-источники и формой «Ответить письмом» (черновик «Re: …», related_object — задание).
- Рабочий почтовый поток P-7а / P-6а (**реализовано**, миграция mail/0007):
  - «Моя очередь подтверждения» (`/mail/queue/`): письма своего ящика без подтверждённой привязки; письмо с уверенной подсказкой SPAM в очередь не входит (остаётся во «входящих» владельца);
  - «Завезти .eml» (`GET/POST /mail/import/`): файл разбирается stdlib-парсером, дедуп по Message-ID в компании, источник — ящик владельца, подсказка категории (В12: только подсказка) и подсказка объекта; битый файл — сообщение на странице (400), не 500;
  - форма подтверждения (`GET/POST /mail/<id>/confirm-binding/`): объект (существующая карточка `storage.Project`), категория (подсказка предзаполнена), ответственный (по умолчанию — адресат письма из сотрудников), срок (эвристика «срок до ДД.ММ.ГГГГ»); для TASK_REQUEST создаётся `MailTask`; письмо открывается в досье;
  - досье объекта (`/mail/objects/<project_id>/dossier/`): подтверждённые входящие письма и задания по объекту, просрочка подсвечена; права — владелец ящика (письма объекта из его ящика), ответственный задания по объекту, pdo/admin; посторонний — 403;
  - «Мои задания» (`/mail/my-tasks/`): задания ответственного, статусы новое/в работе/готово, смена статуса (ответственный, автор, операционная роль почты);
  - карточка письма: блок привязки (ящик-источник, подсказка объекта, «Подтвердить привязку», ссылка на досье) и список заданий почтового потока;
  - P-7б: «Мои ящики» (`/mail/mailboxes/`) и карточка ящика (`/mail/mailboxes/<id>/`) — реквизиты IMAP-подключения (сервер, порт, режим шифрования, логин, секрет только на запись, интервал опроса, статус), статус последнего сбора (когда/сколько новых/ошибка/счётчик неудач), кнопка «Проверить подключение» (синхронный IMAP-логин без сбора); открытый секрет и Fernet-токен на страницы не выводятся. Кнопка «Мои ящики» — в шапке реестра, очереди и страницы импорта.

### 10.7. Границы этапа P-1 (сознательно отложено)

- ~~P-2: ImapSmtpAdapter, Celery/Beat, redis-лок, шифрование секрета, алерты останова сбора, лимиты~~ — реализовано в P-2 (см. §10.4, миграции mail/0002–0003; живой смоук-тест ящика — в отчёте P-2).
- ~~P-3: конвертации «письмо → задание/документ», «Перенаправить», отправка ответов~~ — реализовано в P-3 (см. §10.3/§10.6; конвертации — скоуп MAIL_PDO_ROLES, отправка — ГИП/РО; расхождения — в отчёте P-3).
- P-5: LLM-сортировка и запись в журнал Ф0–Ф2. Подготовлено (аудит п. 25): Purpose `mail_classify` добавлен в LLMCallLog (ai_checks/0014), `IncomingEmail.category_confirmed_by/at` и метрика «доля без ручной правки» — в схеме; сервис `record_mail_classification` пишет ТОЛЬКО метаданные (raw-текст в БД не хранится, правило приватности 357–364), `apply_mail_classification` применяет категорию модели и не применяет SPAM (В12). Категории — справочник EmailCategory в БД, старый `EMAIL_CATEGORY_CODES` оставлен как fallback-сид/тест.
- P-6: заполнение search_vector (GIN готов), OCR вложений.

### 10.8. Конвертации P-3 — решения и отклонения (зафиксировано в отчёте P-3)

- Право конвертаций — `can_convert_email` = MAIL_PDO_ROLES (Спека P3: действия инженера ПДО; ГИП/РО/админ прав не теряют — решение владельца P-1.2). Отправка письма — по-прежнему `can_assign_email` (ГИП/РО): ПДО готовит черновик, отправляет ГИП/РО.
- «Создать задание» не использует `storage.create_task`: там проверяется write-доступ инициатора к разделу-источнику (developer/gip), а ПДО секционных прав по модели ядра не имеет. Задание создаётся напрямую в сервисе mail с проверками: can_convert_email, мультитенантность письма, проект/разделы/исполнитель в компании письма, статус конвертации.
- «Зарегистрировать документ» вызывает `upload_document` с `skip_section_write_check=True`/`skip_zone_check=True` (прецедент — системный путь RFI); **точечный синх ядра:** существующая зонная проверка существующего документа приведена в соответствие со `skip_zone_check` (как и проверка целевой папки) — иначе системные пути ломались на второй версии. Валидации файлов/лимитов/основания версии — полностью ядерные.
- **В6 (решение владельца, аудит/Р7) — закрыто:** `check_read_permission` включает роль pdo для документов, созданных из писем его компании (EmailDocumentLink → IncomingEmail → company); `get_readable_documents` синхронизирован тем же SQL-предикатом. Редактирование pdo по-прежнему запрещено. Карточка документа открывается ПДО (200), редирект после регистрации остаётся в карточку письма (прослеживаемость — блок «Связи»).
- Отправка OutgoingEmail через SMTP: реквизиты — первый активный ящик компании с заполненным smtp_host (OutgoingEmail не хранит ссылку на ящик — расширения модели Спеки P1 не потребовалось).

### 10.9. Почтовый поток (P-7)

Решение владельца от 05.12.2026 (1.15) пересматривает границы контура К10: контролируется РАБОЧАЯ переписка организации — переписка ГИПов и сотрудников с заказчиком, с субподрядными проектировщиками и внутренняя рабочая переписка сотрудников между собой. Подключаются корпоративные ящики сотрудников (ящик принадлежит организации); личные некорпоративные каналы по-прежнему не подключаются. Прежний осознанный отказ ТЗ 3.0 §1.4 («внутренняя почта в К10 не переносится», «личные ящики сотрудников не подключаются») отменён — ТЗ ревизия 3.1, решение владельца от 05.12.2026.

Подробное бизнес-обоснование — docs/concepts/концепция_почтового_потока.md (утверждено владельцем 05.12.2026).

**Два потока.** Официальный документооборот ПДО (регистрация вх./исх.) — отдельный контур, подключается позже и в P-7 не входит. Рабочая переписка — целевой поток P-7: письмо попадает в реестр из ящика сотрудника (`Mailbox`; в P-7а — ручной завоз без креденшелов, с P-7б — IMAP-поллер, секрет хранится зашифрованным), классифицируется гибридно (подсказка LLM по справочнику EmailCategory, решение за человеком — правило В12 сохраняется), привязка к объекту подтверждается владельцем ящика. Чаты платформой не создаются, мессенджером платформа не является.

**Модель доступа.** Неподтверждённые письма (привязка к объекту не подтверждена) видны только владельцу ящика — `IncomingEmail.mailbox`; подтверждение привязки открывает письмо в досье объекта. Объект — существующая карточка `storage.Project`; отдельной сущности «объект» не вводится. Письма без ящика (P-7а-fix): legacy-письма сборщика P-2 (`mailbox` пуст, `email_account` заполнен) сохраняют правила видимости реестра (§10.5); осиротевший ручной завоз (`mailbox` пуст после удаления ящика, `email_account` пуст) не виден никому, кроме администратора, и владельцем не подтверждается.

**Петля.** Письмо (`IncomingEmail`) → подтверждение привязки владельцем ящика → письма с заданием (категория TASK_REQUEST) конвертируются в задания с ответственным и сроком (просрочка — срок в прошлом, задание не готово) → досье объекта собирает переписку, задания и документы.

| Этап | Содержание |
|---|---|
| P-7а | Каркас: Mailbox без креденшелов, ручной завоз `.eml`, гибридная привязка к объекту, задания со сроками, досье объекта — **реализовано** (миграции `mail/0007`, `mail/0008`; отчёт `docs/patches/mail-p6/отчёт_P6a.md`, fix — `docs/patches/mail-p6/отчёт_P7a-fix.md`) |
| P-7б | IMAP-поллер рабочих ящиков, дедуп по Message-ID, шифрование секрета, суточный лимит классификаций, отказоустойчивость — **реализовано** (миграция `mail/0009`; отчёт `docs/patches/mail-p6/отчёт_P7b.md`); fix по аудиту — watermark при сбросе UIDVALIDITY, отложенная классификация через очередь P-5, ротация секрета Mailbox, В11 в поллере (**P-7б-fix**, отчёт `docs/patches/mail-p6/отчёт_P7b-fix.md`) |
| P-7в | SMTP-отправка от имени сотрудника |
| P-7г | Внутренний обмен: пересылка письма/РЗ коллеге, заметки, передача заданий |

**Именование.** Задание исполнителю на каркас было выдано как **P-6а**; после перенумерации P-DOC-2 (коммит `48620c4`, Спека ред. 5) тот же этап называется **P-7а** (P-6 в Спеке 3.0 — RAG-индексация). Код, тесты и отчёт сохраняют метку задания P-6a; в документации этап — P-7а. В P-7б реализованы IMAP-поллер рабочих ящиков `Mailbox` и шифрование секрета (миграция `mail/0009`); P-7б-fix закрыл находки аудита (watermark при сбросе UIDVALIDITY, отложенная классификация через P-5, ротация, В11). SMTP-отправка (P-7в) и внутренний обмен (P-7г) не реализованы, сборщик P-2 (`EmailAccount`) не изменялся — параллельные контуры с legacy-семантикой сохранены.

Этап P-7 — продолжение волны P Спеки 3.0 (P1–P6 закрыты ранее; P6 = RAG-индексация и поиск).
