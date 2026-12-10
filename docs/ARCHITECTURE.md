# ARCHITECTURE.md — СОД для проектной компании

**Версия:** 1.21
**Дата:** 2026-12-10
**Статус:** Принято, обязательно к соблюдению при генерации кода. 1.7 — решение владельца от 27.11.2026: размещение (папка) и этап жизненного цикла — независимые атрибуты документа; перетаскивание меняет только размещение. 1.8 — решение владельца от 27.11.2026 (вариант 1): повторная загрузка версии не меняет этап жизненного цикла; этап меняется только через `transition_document_zone()`. 1.9 — решение владельца от 27.11.2026: копирование документов СОД→СОД отсутствует (документ един и живёт один жизненный цикл; download — выгрузка, не копия); термин «зона» в пользовательских строках UI заменён на «этап». 1.10 — W4-3: формат обозначения РВИ «N-YY», печатные формы 9/9а и 10, аннулирование РВИ. 1.11 — волна P, этап P-1 (Спека 3.0): почтовый контур К10 — приложение `mail/`, модели EmailAccount / IncomingEmail / EmailAttachment / OutgoingEmail / EmailTaskLink / EmailDocumentLink / EmailNumberRegistry, порт MailTransport + NullTransport, реестр «Почта» с фильтрами и карточка письма (раздел 10). 1.12 — правка по аудиту 08.12.2026: численность организации — 300 штатных специалистов (решение №1 ред. 4 ТЗ 3.0); норматив сведён к единому изданию ГОСТ Р 21.101; режим Harness (AGENTS.md 1.2) в §1. 1.13 — указание владельца 08.12.2026: единое издание норматива — ГОСТ Р 21.101-2026 (актуальное издание). 1.14 — шаг В0.3 (решения владельца А2/А3, 06.12.2026): единый разбор env (`sod_core/env.py`, числовые переменные с логом и фолбэком), fail-closed на заглушку `DJANGO_SECRET_KEY`, профили окружения `.env.example` (локальный HTTP) / `.env.production.example` (боевой), зависимость тестового раннера от приватного `django.test.runner._init_worker` и триггеры CI `main`/`p2` — новый раздел 11; нормативное издание норматива (1.13) не менялось. 1.15 — шаг ТД-1 (08.12.2026): бизнес-логика ядра вынесена из файла `storage/domain/services.py` (8213 строк) в пакет `storage/domain/services/` из 21 тематического модуля с реэкспортом публичного API в `__init__.py`; поведение не менялось (AST-сверка тел функций), §2.1–2.2 и §3.2 приведены к факту; предел размера файла — 800 строк (AGENTS.md 1.4). 1.16 — слияние ветки `refactor/tech-debt-wave` в main 08.12.2026: правило «один файл ≤ 800 строк» и пакет `storage/domain/services/` (шаг ТД-1) объединены с разделами волны 0 — §10.4 (порт MailTransport, P-1) и §11 (окружение, настройки и тестовый контур, В0.3); текст объединён без потери разделов. 1.17 — слияние ветки `fix/wave0-minor` (`4f3d652`) в main 08.12.2026 (шаг В0.3-fix): в §10.4 принесена legacy-семантика сборщика P-2 — полная сверка `UID 1:*` после смены UIDVALIDITY, сброс watermark в `'0'` при пустой выдаче, `IMAP SEARCH SINCE` только у поллера P-7в; fail-closed `DJANGO_SECRET_KEY` дополнен отказом на ключ с префиксом `django-insecure-` и на длину короче 32 символов; пустая переменная у `env_bool` = значение по умолчанию (§11). Записи 1.15 (ТД-1) и 1.16 (слияние `refactor/tech-debt-wave`) сохранены, §10.4 и §11 объединены без задвоений. 1.18 — синхронизация §10 с фактическим контуром К10 после мержа линии `p2`: 10 моделей `mail` (включая Mailbox, MailTask, EmailCategory), роль `pdo` («Инженер ПДО», UserProfile.role), P-2 и P-3 описаны как реализованные (ImapSmtpAdapter, watermark, `smtp_host`/`smtp_port`, MAIL_PDO_ROLES, register_email_document, create_task_from_email, reply_to_task, EmailNumberRegistry), §10.7 переписан под фактический объём и отложенные работы; §6.2 — полный перечень 7 эндпоинтов шлюза (добавлены `tasks/` и `rfis/`); §3.2 — роль `pdo` в UserProfile.role. 1.19 — синхронизация документации после шага ТД-1б (`ac9d8df`): §2.1 — одиночный `storage/adapters/views.py` заменён описанием пакета `storage/adapters/views/` (16 тематических модулей + `__init__.py`, 17 файлов, ни один файл не превышает 800 строк; реэкспорт 136 имён, вызывающие файлы и `urls.py` не менялись); поведение и маршруты не менялись. 1.20 — шаг ТД-2 (09.12.2026): контрактные тесты JSON-ответов `storage`/`issues` — 31 тест в `storage/tests/test_json_contracts.py` закрепляет 17 эндпоинтов, которые читает фронт (`static/js/`): точный состав ключей верхнего уровня и типы значений; формат ошибки (ключ/структура + код) — только там, где есть негативный тест (14 из 17; без него — № 3 и № 19, у № 13 JSON-ветки ошибки нет; на момент ТД-2 негативных тестов было 13 — для № 10 он добавлен шагом `refactor/json-errors`, тестов стало 33); новый документ `docs/JSON_CONTRACTS.md` — инвентаризация 20 JSON-эндпоинтов (75 `JsonResponse`), потребители в JS и найденные расхождения; поведение, маршруты и сериализация ответов не менялись.

**1.21 (10.12.2026, пакет Ф0.1 «Каркас цикла», ветка `f01-cycle-frame`):** контур циклов — новое приложение `waves/` (модель `Wave` с обязательной целью, датами и статусной машиной `planned → in_progress → review → closed`; журнал `WaveStatusLog`; сервисы в `waves/domain/services.py` — единственная точка переходов и прав); связь задания с циклом `DesignTask.wave` (FK `waves.Wave`, `SET_NULL`); роль «Руководитель группы» `group_leader` в `UserProfile.role` (канон спеки 4.0 — **10** штатных ролей, `group_leader` — десятая в нём; фактически в коде **11** значений, потому что остаётся `pdo` («инженер ПДО»), подлежащий удалению по решению владельца — пояснение в §3.2, `UserProfile.role`); модель `SectionAssignment` (проект × раздел, один руководитель на раздел, `is_gap` — «ГАП» только для АР); вкладка проекта «Циклы» (`?tab=cycles`) и поле «Цикл» в карточке задания. Миграции: `waves.0001_initial`, `storage.0054_designtask_wave_sectionassignment`. Модели `Document` и `Issue` не менялись.

**1.21.1. Руководитель группы (ТЗ 4.0, R22; решение владельца).** Роль назначается со стороны каждой дисциплины проектирования и участвует в: (1) **выдаче замечаний**; (2) **подготовке человеко-часов по своей группе/дисциплине**; (3) **согласовании заданий смежникам**. В Ф0.1 поставлены модель роли и проектное назначение на раздел: `SectionAssignment` (пара проект × раздел) и хелпер `is_section_leader`; права записи `group_leader` действуют только в назначенных разделах (WIP), чтение — в проектах, где пользователь участник. Интерфейсы обязанностей — **позже**: выдача замечаний и приёмка работ по разделу, задания своего раздела — Ф0.2 (R22-часть 2); согласование заданий смежникам и человеко-часы — после Ф0 (Ф2.1, оценки в нормо-часах). Пустых заглушек в коде нет: обязанности появятся вместе с пакетами, где они реализуются.

## 1. Контекст

Проектная организация (300 штатных специалистов — решение №1 ред. 4 ТЗ 3.0; отдельные оценки, например стратегическая сверка с «Фарватером», считались для 25 человек). Своя СОД на Python/Django. Разработка — 1 человек + ИИ-агенты в режиме Harness (координатор — DeepSeek Harness for IDE, аудитор — chat.z.ai; AGENTS.md 1.4). Бюджет ограничен. Цель — порядок в файлах, версионность, права, а в будущем — почта, замечания, ИИ-поиск. Система развернута в production: https://stream-cad.ru/ (SaaS).

## 2. Архитектурное решение

Модульный монолит на Django с «гексагон лайт» внутри каждого приложения: бизнес-логика изолирована в `domain/services/` (пакет доменных модулей, шаг ТД-1), адаптеры (views, почтовые задачи) вызывают её, внешние зависимости скрыты за портами.

### 2.1. Структура проекта

sod_project/
├── docs/
│   └── ARCHITECTURE.md    # этот файл
├── sod_core/              # настройки Django, URLs, общие утилиты
├── storage/               # ЯДРО
│   ├── domain/
│   │   ├── models.py      # Company, Project, Section, Folder, Document, DocumentVersion, UserProfile, ProjectMembership, ChangePermission, DocumentView
│   │   └── services/      # пакет доменных сервисов (шаг ТД-1, план волн §11.1)
│   │       ├── __init__.py                # реэкспорт полного публичного API пакета
│   │       ├── common.py                  # константы, этапы/зоны, строка документа
│   │       ├── access.py                  # доступ, компании, участники проектов
│   │       ├── permissions.py             # права записи и чтения
│   │       ├── project_views.py           # сохранённые виды и реестр проекта
│   │       ├── folders.py                 # папки, дерево, шифры
│   │       ├── project_structure.py       # шаблонная структура проекта
│   │       ├── projects.py                # проекты, разделы, заказчики
│   │       ├── document_move.py           # перемещение, ChangeSet
│   │       ├── trash.py                   # корзина, ссылки
│   │       ├── workflow.py                # этапы ISO 19650, FSM статусов
│   │       ├── documents.py               # upload_document(), версии, поиск, ведомость
│   │       ├── issues.py                  # замечания
│   │       ├── project_templates.py       # шаблоны и пресеты структуры
│   │       ├── company.py                 # организация и сотрудники
│   │       ├── feedback.py                # обратная связь
│   │       ├── api_gateway.py             # токены API, ВОР, синхронизация замечаний
│   │       ├── design_tasks.py            # задания (DesignTask)
│   │       ├── design_task_reminders.py   # напоминания о сроках (beat)
│   │       ├── rfi.py                     # запросы информации (RFI)
│   │       ├── change_permissions.py      # РВИ: черновик, утверждение, подлинники, печать
│   │       └── change_permission_rules.py # требования РВИ, видимость, аннулирование
│   ├── ports/
│   │   ├── file_storage.py # интерфейс FileStorage: save(), get(), delete()
│   │   └── integration.py  # интерфейс для внешних систем (API Gateway)
│   ├── adapters/
│   │   ├── local_storage.py # реализация порта для локального диска
│   │   ├── tables.py       # django-tables2
│   │   ├── filters.py      # django-filter
│   │   ├── views/          # пакет представлений (шаг ТД-1б): 16 тематических модулей + __init__.py, 17 файлов
│   │   │   ├── __init__.py            # реэкспорт 136 имён прежнего views.py (вызывающие файлы не менялись)
│   │   │   ├── common.py              # константы представлений (колонки, фильтры, бейджи, матрица), хлебные крошки
│   │   │   ├── projects.py            # реестр проектов, ProjectDetailView
│   │   │   ├── project_context.py     # контекст вкладок проекта (_ProjectContextMixin)
│   │   │   ├── projects_admin.py      # заказчики, разделы, папки, архив/удаление/восстановление проекта
│   │   │   ├── tasks.py               # задания: создание, выдача, карточка, бейджи внимания
│   │   │   ├── task_actions.py        # POST-действия карточки задания: статус, вложения, чек-лист
│   │   │   ├── task_dashboard.py      # дашборд ГИПа, экспорт и API сводки
│   │   │   ├── tasks_matrix.py        # матрица заданий, выгрузка XLSX/PDF
│   │   │   ├── rfi.py                 # запросы информации (RFI)
│   │   │   ├── documents.py           # ссылки, перемещение, workflow, удаление, корзина, роли участников
│   │   │   ├── documents_detail.py    # карточка документа, замечания-копии, шифр
│   │   │   ├── uploads.py             # AJAX-загрузка, скачивание, PDF с замечаниями, ведомость
│   │   │   ├── change_permissions.py  # РВИ: реестр, карточка, утверждение, печать, таблица изменений
│   │   │   ├── navigation.py          # палитра, поиск, офлайн, service worker
│   │   │   ├── mail.py                # заглушка импорта почты (SimulateMailImportView)
│   │   │   └── dashboard.py           # дашборд, участники, обратная связь
│   │   └── templates/
│   └── tests/
├── issues/                # замечания и исходные данные
├── waves/                 # КОНТУР ЦИКЛОВ (веха Ф0, ТЗ 4.0 R1/R22)
│   ├── domain/
│   │   ├── models.py      # Wave, WaveStatusLog
│   │   └── services.py    # create_wave, start_cycle, move_cycle_to_review, close_cycle,
│   │                      # remove_planned_cycle, assign_task, assign_section_leader,
│   │                      # remove_section_leader, is_section_leader
│   ├── adapters/          # вьюхи формы/карточки цикла, urls, контекст вкладки «Циклы»
│   ├── templates/waves/   # вкладка «Циклы», HTMX-форма, карточка цикла
│   ├── migrations/        # 0001_initial (Wave, WaveStatusLog)
│   └── tests/             # сервисы и UI контура циклов
├── ai_checks/             # ИИ-контур (Этап 19, версия 1.6): правила, внутренние знания, прогоны проверок
├── external_api/          # REST API для экосистемы (ГИП-Ассистент, ВОР-билдер и др.)
├── help/                  # вкладка «Помощь»: статьи из docs/help/*.md (без моделей, раздел 9)
└── media/                 # runtime-каталог файлового хранилища (создаётся при работе, не элемент репо)

### 2.2. Ключевые правила

1. Бизнес-логика — только в `domain/services/` (пакет доменных модулей; шаг ТД-1). Views, почтовые задачи и ИИ-агент вызывают одни и те же функции. Публичный API пакета — `storage/domain/services/__init__.py`: прежние импорты `from storage.domain.services import X` и обращения `services.X` работают без правок вызывающего кода. Модули пакета импортируют только нижележащие модули (от `common.py` к предметным), циклических импортов нет; предел размера файла — 800 строк (AGENTS.md 1.4).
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
| role | CharField(20), choices | admin, manager, gip, group_leader, developer, checker, normocontrol, pdo, customer, contractor, viewer (**11 значений в коде**; `group_leader` — миграция `storage.0054_designtask_wave_sectionassignment`, Ф0.1; `pdo` — миграция `storage.0053_alter_userprofile_role`, подлежит удалению — см. пояснение ниже) |
| allowed_sections | ManyToMany → Section, blank | Разделы, куда можно писать |

**Число ролей: 10 в спеке 4.0, 11 в коде — пояснение.** Канонический перечень штатных ролей — **10**: admin, manager, gip, group_leader, developer, checker, normocontrol, customer, contractor, viewer (ТЗ 4.0 §3.2, MASTER_SPEC 4.0 §2.1). В `UserProfile.role` сейчас **11** значений: сверх канона в choices остался `pdo` («инженер ПДО»), и этот выбор **подлежит удалению** — решение владельца: почтовый контур ведётся каждым сотрудником самостоятельно (почта у каждого своя), выделенный оператор почты не нужен. После удаления `pdo` набор станет ровно **10**, как и записано в спеке. Удаление `pdo` из кода (включая `MAIL_PDO_ROLES` и 25+ мест почтового контура, §10.5) — отдельная задача, в текущий объём не входит.

**Правила ролей (ГОСТ, T11-ROLES):**
- admin (Администратор) — всё (в рамках своей компании).
- manager (Руководитель) — системная роль организации (назначается владельцем/администратором компании): утверждение РВИ, чтение документов организации, создание замечаний.
- gip (ГИП) — всё в своих проектах.
- group_leader (Руководитель группы) — штатная роль со стороны дисциплины проектирования (решение владельца, ТЗ 4.0 R22; миграция `storage.0054`): действует **только в рамках назначенных ему разделов** — назначение `SectionAssignment` (проект × раздел), хелпер `is_section_leader`; пишет в WIP назначенных разделов, читает документы проектов, где он участник; создание и смена статусов цикла — нет. Обязанности (выдача замечаний, человеко-часы по группе, согласование заданий смежникам) подключаются в Ф0.2 и позже — см. 1.21.1.
- developer (Разработчик) — пишет только в allowed_sections (WIP), читает всё в своих проектах.
- checker (Проверяющий) — только чтение, создаёт и закрывает замечания.
- normocontrol (Нормоконтроль) — только чтение, создаёт и закрывает замечания.
- pdo (Инженер ПДО) — штатная роль почтового контура К10 (решение владельца от 02.12.2026, миграция `storage.0053`): смена категории и «Спам»/восстановление писем, конвертации «письмо → задание/документ», «Перенаправить» и ответ из задания, ручной сбор почты (скоуп `MAIL_PDO_ROLES` в `mail/domain/services.py`); читает карточки документов, созданных из писем его компании (`EmailDocumentLink → IncomingEmail → company`), права записи в документы ядра не получает.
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

Разрешение на внесение изменений — отдельная сущность по формам 9 и 9а приложения К ГОСТ Р 21.101-2026. Бизнес-логика — `storage/domain/services/change_permissions.py` (черновик, утверждение, реестр, расходование) и `change_permission_rules.py` (точки срабатывания, видимость, аннулирование документа).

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
| wave | FK → `waves.Wave`, null=True, db_index, on_delete=SET_NULL, related_name='design_tasks' | Цикл работ (Ф0.1); привязка — сервис `assign_task`; снятие цикла с планирования открепляет задание, не удаляя его |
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

#### Wave (цикл работ, приложение `waves`, веха Ф0 / R1)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name='waves', CASCADE | Проект |
| number | PositiveIntegerField | Номер цикла; `UniqueConstraint(project, number)`, выдаёт сервис (= max+1) |
| goal | CharField(500) | **Обязательная** цель одной фразой: какой комплект и зачем предъявляем; цикл без цели не стартует |
| start_date / end_date | DateField | Даты цикла; `end_date >= start_date` (инвариант сервиса) |
| status | CharField(20), choices, default=planned, db_index | planned «Планируется», in_progress «В работе», review «На ревью», closed «Завершён» |
| created_by | FK → User, PROTECT, related_name='created_waves' | Кто создал |
| created_at / updated_at | DateTimeField | |

**Индексы:** `(project, status)` — `wave_proj_status_idx`, `(project, start_date)` — `wave_proj_start_idx`.

**Статусная машина:** `planned → in_progress` (запуск; повторная проверка непустой цели и дат), `in_progress → review` (ГИП объявляет комплекты на предъявлении), `review → closed` (незакрытые задания фиксируются фактом в комментарии, не блокируют); снятие с планирования (физическое удаление) — только в `planned`. Все переходы — только сервисы `waves.domain.services`; модель отклоняет прямую смену статуса (`save(allow_status_change=False)` по умолчанию) и удаление не из `planned`.

#### WaveStatusLog (цикл работ, приложение `waves`)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| wave | FK → Wave, related_name='status_logs', CASCADE | Цикл |
| old_status / new_status | CharField(20) | Значения Wave.Status |
| changed_by | FK → User, PROTECT | Кто изменил |
| comment | TextField, blank | Комментарий (при завершении цикла — факт по незакрытым заданиям) |
| created_at | DateTimeField, auto_now_add | |

По образцу `DesignTaskStatusLog`: записи только добавляются, пишет сервис при каждом переходе.

#### SectionAssignment (руководитель группы на разделе, проектное назначение)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name='section_assignments', CASCADE | Проект |
| section | FK → Section, related_name='section_assignments', PROTECT | Раздел проекта |
| user | FK → User, related_name='section_assignments', PROTECT | Руководитель группы (участник проекта) |
| is_gap | BooleanField, default=False | Вариант подписи «ГАП»; **допустим только для раздела АР** (сервис `assign_section_leader` + модельный guard и `clean()`) |
| created_by | FK → User, PROTECT, related_name='created_section_assignments' | Кто назначил |
| created_at | DateTimeField, auto_now_add | |

**Уникальность:** `(project, section)` — один руководитель на раздел проекта (`uniq_section_leader_per_section`); повторное назначение заменяет прежнего руководителя. Назначение даёт права только в паре проект × раздел: другие разделы и проекты недоступны (`is_section_leader`, `check_write_permission`).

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
Project 1─N Wave (waves, «Циклы»); Wave 1─N WaveStatusLog
Wave 1─N DesignTask (DesignTask.wave, SET_NULL — цикл открепляет задания)
Project 1─N SectionAssignment; Section 1─1 SectionAssignment (проект × раздел)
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

**Контур циклов (приложение `waves`, веха Ф0 / R1, R22).** Публичный API — `waves/domain/services.py`; вьюхи и шаблоны вызывают только эти функции (переходы статусов и назначения в обход сервисов запрещены моделью):

def create_wave(user, project, goal, start_date, end_date) -> Wave: ... (ГИП/админ; пустая цель/даты → ValueError; номер = max+1; предупреждение о пересечении дат — атрибут `date_overlap_notice`, не блокирует)
def start_cycle(user, wave) -> Wave: ... (planned → in_progress; повторная проверка цели)
def move_cycle_to_review(user, wave) -> Wave: ... (in_progress → review)
def close_cycle(user, wave, comment='') -> list[DesignTask]: ... (review → closed; возвращает незакрытые задания, не блокирует)
def remove_planned_cycle(user, wave) -> dict: ... (только planned; физическое удаление; данные для PROGRESS.md)
def assign_task(user, design_task, wave) -> DesignTask: ... (права правки задания; wave в том же проекте и в planned/in_progress; wave=None — открепить)
def assign_section_leader(user, project, section, target, is_gap=False) -> SectionAssignment: ... (ГИП/админ; target — участник; is_gap только АР; заменяет прежнее назначение)
def remove_section_leader(user, project, section) -> bool: ...
def is_section_leader(user, project, section) -> bool: ... (хелпер прав роли; назначение только в паре проект × раздел)

**Management-команда:** `python manage.py backfill_profiles [--company ID] [--dry-run]` — создаёт `UserProfile` существующим пользователям без профиля (сигнал `create_user_profile` покрывает только новых), опционально привязывает к компании; роли не перезаписывает, идемпотентна.

**Правило:** upload_document() — единственная точка создания версий. move_document()/move_document_to_section() меняют только размещение; этап жизненного цикла меняется только через transition_document_zone(). Копирование документа СОД→СОД не поддерживается; download — выгрузка файла, не копия сущности.

## 5. Порты

### 5.1. FileStorage
class FileStorage(Protocol):
    def save(self, path: str, file) -> str: ...
    def get(self, path: str): ...
    def delete(self, path: str) -> None: ...

### 5.2. ExternalIntegrationPort
Интерфейс для общения с внешними системами (ГИП-Ассистент, ВОР-билдер, Витро-трекер).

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

**Потребители шлюза и границы (решение №11 от 08.12.2026):** ГИП-Ассистент (репозиторий `gip-assistant` — стратегический контур комплекса Stream Harness), ВОР-билдер, Витро-трекер. Правки кода ГИП-Ассистента в этом репозитории запрещены; интеграция — только через контракты `docs/SPINE_CONTRACTS_K1_K5.md` (направления, источники истины, идемпотентность, SCHEMA_VERSION). Планируемое расширение шлюза до полного спайна К1–К5 — веха Ф3 (`docs/MASTER_SPEC_4.0.md`, раздел 5); сторона ГИП-Ассистента исполняется в `gip-assistant` (ТЗ 8.0/Спека 8.0).

- `POST /api/v1/projects/` (ГИП-Ассистент) — реализовано в 4A
- `GET /api/v1/projects/{code}/specifications/` (ВОР-билдер)
- `POST /api/v1/projects/{code}/vor/` (ВОР-билдер)
- `POST /api/v1/projects/{code}/issues/sync/` (Витро-трекер)
- `GET /api/v1/projects/{code}/issues/pending/` (Витро-трекер)
- `GET /api/v1/projects/{code}/tasks/` (ГИП-Ассистент)
- `GET /api/v1/projects/{code}/rfis/` (ГИП-Ассистент)

**4C/4D и чтение заданий/RFI — реализованные контракты:**
- `GET /api/v1/projects/{code}/specifications/` — scope `projects:read`; возвращает строки `Specification` проекта (id, code, name, section_code, unit, quantity, note).
- `POST /api/v1/projects/{code}/vor/` — scope `projects:create`; создаёт строки `VorItem`; возвращает `{"created": N, "items": [...]}`. Требует admin/gip компании/проекта.
- `POST /api/v1/projects/{code}/issues/sync/` — scope `issues:sync`; принимает `external_id` (опционально), `document_code`, `issue_text`, `status`, `page_number`, `x_ratio`, `y_ratio`. При наличии `external_id` замечание ищется по нему в рамках проекта и обновляется, включая текст; без `external_id` — fallback по `document + description`.
- `GET /api/v1/projects/{code}/issues/pending/` — scope `issues:read`; возвращает замечания в статусах `NEW`, `IN_PROGRESS`, `REJECTED`, включая `external_id` и `assignee_username`.
- `GET /api/v1/projects/{code}/tasks/` — scope `tasks:read`; полный список заданий проекта (`ApiTaskReadSerializer`: id, external_id, title, description, status/status_label/ga_status, priority, source_section/target_section, author/assignee, due_date, is_overdue, overdue_days, days_until_deadline, created_at/updated_at, url) и сводка `summary` (total, overdue, on_hold, awaiting_review, by_status). Требует прав `list_tasks(project, user, 'all')` — ГИП/админ проекта.
- `GET /api/v1/projects/{code}/rfis/` — scope `tasks:read`; список RFI (`ApiRfiReadSerializer`: id, number, number_display `RFI-NN`, external_id, title, description, status/status_label/ga_rfi_state, author/assignee, rfi_due_date, is_overdue, overdue_days, sent_at/answered_at/registered_at/escalated_at/closed_at, request_document/response_document, url) и сводка `rfi_summary_for_gip`; фильтры `status` (список через запятую) и `attention=1` (sent/escalated).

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

### 6.4. Вдохновение от Nextcloud (Будущие улучшения)
Хотя Nextcloud является универсальной платформой, а Stream-CAD — специализированной СОД, мы можем позаимствовать некоторые архитектурные и UX-решения:

1. **WebDAV как порт для файлового доступа:**
   - В будущем можно реализовать `WebDAVAdapter` (порт `FileStorage`), который позволит подключаться к папкам проекта как к сетевому диску. Это не заменит текущий `LocalStorage`, а дополнит его.
2. **File Drop (анонимная загрузка):**
   - Расширение порта `ExternalIntegrationPort`: метод `upload_anonymous_file(token, file)` для загрузки файлов по публичной ссылке без аутентификации.
3. **Лента активности (Event Sourcing Light):**
   - Можно добавить модель `DocumentEvent` (или `AuditLog`) для логирования действий с документом (загрузка, смена статуса, комментарий). Это не полноценный Event Sourcing, а «лайт»-версия для отображения истории.

**Ограничение:** Мы не копируем функционал Nextcloud (чаты, календари). Только те функции, которые усиливают нашу специализацию (файлы, версии, замечания).

## 7. Правила для ИИ-агента (режим Harness — координатор/аудитор по AGENTS.md 1.4; Kilo Code — историческая сессия)

1. Следовать структуре из раздела 2.1.
2. Бизнес-логику писать только в domain/services/ (пакет доменных модулей; один файл — не более 800 строк, AGENTS.md 1.4).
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

## 10. Почтовый контур (mail/) — контур К10 (волна P; P-1–P-7б реализованы)

Контур К10 (ТЗ 2.4, Спека 3.0 волна P): обработка внешней электронной почты — сбор, реестр, конвертация «письмо → задание/документ» (P-3), LLM-сортировка (P-5), RAG-индексация (P-6). Реализованы: P-1 (модели, реестр, порт транспорта), P-2 (боевой IMAP/SMTP-транспорт, Celery/Beat, watermark, шифрование секрета, лок, алерты), P-3 (конвертации и отправка), P-5 (локальная LLM-сортировка, справочник категорий, дашборд ПДО), P-6a (рабочие ящики сотрудников, ручной завоз `.eml`, задания по письму), P-7б (IMAP-поллер ящиков сотрудников), М-4-UI (поиск, оригинал `.eml`, пагинация, массовые действия) и В11 (суточный лимит писем). Не мессенджер и не корпоративный чат (осознанный отказ ТЗ 1.4). Отложенные работы — §10.7.

### 10.1. Структура приложения

```
mail/
├── domain/
│   ├── models.py      # 10 моделей: EmailAccount, Mailbox, IncomingEmail,
│   │                  # EmailAttachment, OutgoingEmail, EmailTaskLink, MailTask,
│   │                  # EmailDocumentLink, EmailNumberRegistry, EmailCategory
│   ├── services.py    # сбор, watermark/счётчики, конвертации, статусы,
│   │                  # категории/права, «спам», номера «П-YY-N»/«ИСХ-YY-N»,
│   │                  # ручной завоз .eml, задания по письму, досье объекта
│   ├── classify.py    # P-5: промпт/очередь, LLMCallLog только метаданными
│   ├── control_set.py # P-5: контрольный набор 200 писем (accuracy)
│   ├── crypto.py      # Fernet-секреты, MAIL_SECRET_KEY, fail-closed
│   └── eml.py         # разбор .eml (P-7а, общий с IMAP-поллером)
├── ports/
│   ├── mail_transport.py  # MailTransport (Protocol) + RawEmail/RawAttachment,
│   │                      # MailConnectionError
│   ├── mail_lock.py       # FetchLock: ключ mail:fetch:<id>, TTL poll_interval×2
│   └── mailbox_mail.py    # контракт IMAP-поллера Mailbox (P-7б)
├── adapters/
│   ├── null_transport.py  # NullTransport — тестовый адаптер (правило 7 Спеки)
│   ├── imap_smtp.py       # P-2: боевой транспорт EmailAccount (IMAP/SMTP, TLS)
│   ├── imap_mailbox.py    # P-7б: IMAP-поллер Mailbox (только INBOX)
│   ├── redis_lock.py / local_lock.py / mailbox_lock.py / imap_limits.py
│   ├── classify_llm.py / fake_classify.py  # P-5: локальная модель / оффлайн
│   ├── views.py / urls.py / filters.py
│   └── templates/mail/    # inbox.html, _inbox_table.html, email_card.html,
│                          # email_create_task_form.html, email_register_document_form.html,
│                          # email_forward_form.html, email_outgoing_card.html, dashboard.html
├── management/commands/   # import_eml, reencrypt_mail_secrets,
│                          # requeue_mail_classification, generate_mail_control_set,
│                          # run_mail_control_set, mail_cleanup_old
├── tasks.py               # Celery: fetch_mail_all, poll_mailboxes,
│                          # classify_queued_emails, classify_queued_email
└── tests/
```

Конвенции ядра сохранены: «гексагон лайт» (бизнес-логика в `domain/services.py`, домен не импортирует `imaplib`/`smtplib`), файлы через порт FileStorage (FileField поверх default_storage — тот же механизм, что у DocumentVersion), мультитенантность по `UserProfile.company`. Celery-расписание — `CELERY_BEAT_SCHEDULE` (`mail-fetch-all`, `mail-classify-queue`, `mail-poll-mailboxes` — тик раз в минуту; фактический интервал ящика — `poll_interval`, по умолчанию 300 с).

### 10.2. Модели (mail/domain/models.py)

| Модель | Суть | Ключевые правила |
|---|---|---|
| EmailAccount | Ящик организации: name, protocol(imap), host, port(993), smtp_host, smtp_port, login, secret, folder_filters(JSON), active, poll_interval; watermark сборщика last_uid/uidvalidity/last_fetch_at; счётчики останова last_error/failure_count/alert_sent_at | company FK (мультитенантность); уникальность (company, host, login); secret — только Fernet-токен (шифруется в `save()`, ключ MAIL_SECRET_KEY, fail-closed); `smtp_host` пуст → ящик только для сбора (SMTP-сервер может отличаться от IMAP, например imap.timeweb.ru:993 / smtp.timeweb.ru:587) |
| Mailbox | Рабочий ящик сотрудника (P-7а/б): user FK, email, display_name, status(active/disabled), host/port/encryption(ssl/starttls)/login/secret, poll_interval; watermark поллера last_seen_uid/uidvalidity, last_fetch_at/last_fetch_created, last_error/failure_count | company FK; уникальность (company, email), адрес нормализуется (trim+lower) в `save()`; secret — только Fernet-токен (тот же механизм); собирается только INBOX, папки All mail/Junk не выбираются; по порогу подряд неудач ящик отключается (status=disabled) |
| IncomingEmail | Письмо реестра: message_id, subject, sender_name/sender_email, to_addresses(JSON), received_at, registered_no «П-YY-N», status, category (код справочника EmailCategory), category_confidence, category_confirmed_by/at, suggested_category/confidence/at (P-5), llm_run FK, mailbox FK (P-7а), assigned_to FK, project FK, suggested_object FK, binding_confirmed_by/at, classification_queued_at, is_control_set/control_gold_category, raw_file, body_text, body_html, search_vector, urgency(low/normal/high), due_date | уникальность (email_account, message_id) — идемпотентность сборщика; частичная уникальность (company, message_id) WHERE mailbox IS NOT NULL — дедуп ручного завоза (P-7а-fix); индексы (company, status, received_at), (company, created_at) — суточный счётчик В11, GIN по search_vector (заполнение — P-6); llm_run → ai_checks.LLMCallLog (purpose `mail_classify`, только метаданные); `category` валидируется активным справочником (`clean()`/`set_email_category`); PROTECT по EmailAccount, SET_NULL по Mailbox |
| EmailAttachment | Вложение: filename, size, sha256, file (FileStorage), ocr_status(pending/done/failed/skipped) | sha256 — контроль целостности; серверное время и размер фиксируются при сборе; вложение сверх 25 МБ заменяется текстовой заглушкой с путём к исходному письму (P-2); OCR вложений — P-6 (отложено) |
| OutgoingEmail | Исходящее: subject, to_addresses/cc_addresses(JSON), registered_no «ИСХ-YY-N», body_text, sent_at, status draft\|queued\|sent\|failed, related_object (GenericForeignKey contenttypes), created_by | номер присваивается при отправке (P-3, `send_outgoing_email`); черновик живёт без номера; task/transmittal/invoice — related_object (трансмитталы/счета — волна T); индекс (content_type, object_id) |
| EmailTaskLink | Письмо ↔ DesignTask, created_by, created_at | many-to-many (письмо → несколько заданий, P-3); уникальность (incoming_email, task); прослеживаемость задания к письму-источнику |
| MailTask | Задание из письма (P-6a): company FK, object FK→Project (PROTECT), email FK→IncomingEmail (PROTECT), title, description, assignee, due_date, status(new/in_progress/done), created_by, completed_at | лёгкая рабочая единица по объекту, отдельная от DesignTask (интеграция с DesignTask — отдельный шаг); `is_overdue` вычисляется (срок в прошлом и не done); индексы (object, status, due_date), (assignee, status) |
| EmailDocumentLink | Письмо ↔ Document ядра, note | уникальность (incoming_email, document); PROTECT по документу; источник правила чтения pdo (В6) |
| EmailNumberRegistry | Счётчик номеров НА КОМПАНИЮ: last_incoming, last_outgoing | OneToOne company; паттерн ChangePermissionRegistry ядра: select_for_update, сквозные номера без дыр; нумерация «П-YY-N»/«ИСХ-YY-N» |
| EmailCategory | Справочник категорий сортировки P-5: code(slug, unique), title, description, notify_route(none/task/document/notify), sort_order, is_active, updated_at | конфигурируемые данные (ТЗ 5.2/8.3), правка администратором без релиза; стартовый набор 7 кодов сеется миграцией mail/0005; письмо хранит код, неизвестный/отключённый — отказ; маршруты зафиксированы на будущее, до сервиса уведомлений не выполняются |

### 10.3. Схема статусов письма (правило 2 Спеки)

```
new ──→ classified ──→ in_task ──→ registered ──→ archived
  │          │              │             │
  └──────────┴──────────────┴─────────────┴──→ archived

любой статус (кроме archived) ──→ spam (восстановимо; право pdo/ГИП/РО/админ)
spam ──→ classified (если категория известна) / new
```

- `new → classified`: LLM-сортировка (P-5, подсказка без автоприменения) или ручная смена категории (`set_email_category`).
- `classified → in_task`: конвертация «Создать задание» (`create_task_from_email`); `→ registered`: «Зарегистрировать документ» (`register_email_document`). Конвертации допустимы из `new`, `classified`, `in_task`, `registered` (`CONVERSION_SOURCE_STATUSES`); из `archived`/`spam` — нет (терминальные). Письмо → несколько заданий разрешено (EmailTaskLink).
- `→ archived`: ручное архивирование (право ГИП/РО, сервис `change_status`); матрица переходов — `mail/domain/services.py::STATUS_TRANSITIONS`.
- `spam`: скрывает письмо из общих списков (видно только держателям права «спам» при явном фильтре); восстановление возвращает `classified`/`new`.

### 10.4. Порт MailTransport и боевой транспорт P-2

```python
@runtime_checkable
class MailTransport(Protocol):
    def fetch_new(self, account) -> list[RawEmail]: ...
    def send(self, msg) -> bool: ...
```

- `RawEmail` — контракт сборщика: message_id, received_at, uid, subject, sender_name/sender_email, body_text, body_html, raw_bytes (RFC822-архив), attachments (RawAttachment: filename, content, content_type); `MailConnectionError` — безопасный для логов сбой соединения (без секрета).
- `NullTransport` (`mail/adapters/null_transport.py`) — обязательный тестовый адаптер: отдаёт очередь RawEmail из конструктора, `send` — no-op с настраиваемым результатом.
- `ImapSmtpAdapter` (`mail/adapters/imap_smtp.py`, P-2) — боевой транспорт: IMAP4_SSL (993) + TLS; поиск `UID last+1:*` по watermark `EmailAccount.last_uid`, смена UIDVALIDITY — полная сверка (квирк RFC 3501 — сам `floor` фильтруется); отправка SMTP: порт 465 — SMTP_SSL, прочие — SMTP + обязательный STARTTLS (отката на открытый SMTP нет), некорректный адрес отсекается до SMTP; реквизиты — `smtp_host`/`smtp_port` ящика. Лимиты цикла: 100 писем (остаток — следующим циклом по watermark), вложение 25 МБ (сверх — заглушка с путём к исходному письму). Соединения — через фабрики (`imap_factory`/`smtp_factory`), тесты подставляют подделки (правило 7).
- `fetch_new_emails(account_id, transport=None)` — синхронный цикл «транспорт → create_incoming_email» (идемпотентность по (email_account, message_id)); `fetch_mail_account` — цикл с watermark и счётчиками останова; `fetch_mail_all` — цикл по активным ящикам с локом и `poll_interval`.
- Celery `mail.tasks.fetch_mail_all` по Beat (тик 1 мин; фактический интервал — `poll_interval` ящика, неактивные не опрашиваются). Лок цикла — порт `FetchLock`: ключ `mail:fetch:<account_id>`, TTL = `poll_interval × 2`; боевой `RedisFetchLock` (redis-py, `CELERY_BROKER_URL`; Redis недоступен → цикл пропускается, fail-safe, ERROR в лог), тестовый `LocalFetchLock`; `release()` — атомарное compare-and-delete по токену владельца (Lua).
- Секрет ящика: в БД только Fernet-токен (`mail/domain/crypto.py`); `EmailAccount.save()`/`Mailbox.save()` шифруют изменённый открытый секрет; без/с неверным MAIL_SECRET_KEY — `MailSecretKeyError` (сбор/отправка не стартуют, открытый секрет не пишется). Ротация — `manage.py reencrypt_mail_secrets` (MAIL_SECRET_KEY_OLD).
- Алерты останова: после `MAIL_FETCH_FAILURE_THRESHOLD` (3) подряд неудачных циклов — email через существующий SMTP-контур уведомлений (`storage.tasks.send_notification_email`) на `MAIL_ALERT_EMAIL` + ERROR в лог; один алерт на инцидент (`alert_sent_at`), восстановление закрывает инцидент; вебхук отложен (решение владельца 02.12.2026).
- Суточный лимит организации (В11): `MAIL_DAILY_INCOMING_LIMIT` (10 000, 0 — без лимита) — число принятых писем компании за календарные сутки (агрегат по `created_at`); при исчерпании сбор останавливается (сообщение в `last_error` и алерт-канал), письма до превышения сохранены.
- P-7б `MailboxImapAdapter` (`mail/adapters/imap_mailbox.py`): IMAP-поллер рабочих ящиков сотрудников; режим `ssl`/`starttls` (незашифрованного нет), только INBOX; watermark `Mailbox.last_seen_uid`, при пустом watermark — `UID SEARCH SINCE <порог>` (дата подключения или `MAIL_FIRST_POLL_DAYS`), смена UIDVALIDITY — сверка с нуля; тело забирается `BODY.PEEK[]` (флаг `\Seen` не ставится); лимит 100 писем и бюджет `MAILBOX_CYCLE_TIME_BUDGET` (остаток — следующим циклом, watermark по последнему выбранному); MIME-разбор — общий `mail.domain.eml.parse_eml`; лок поллера — Redis, ключ `mail:poll:<id>`.
- Админка: модели `mail` зарегистрированы, watermark-поля readonly, secret — write-only; справочник категорий редактируется без релиза, занятую категорию удалить нельзя.

**Legacy-семантика сборщика P-2 (решение владельца А1, коммит `7899894`; журнал — `docs/PROGRESS.md`, запись «06.12.2026 — Волна 0, В0.1»).** После смены UIDVALIDITY сборщик выполняет полную сверку папки: `mail/adapters/imap_smtp.py::_fetch_folder` сбрасывает локальный watermark и ищет `UID {floor+1}:*`, то есть при `floor = 0` — `UID 1:*` (квирк RFC 3501: ответ может содержать сам `floor`, он фильтруется; дубли отсекаются уникальностью `(email_account, message_id)`). При пустой выдаче watermark сбрасывается в `'0'`, а не в `''`: пустая строка — единственный признак «адаптер watermark не сообщил», иначе сервис сохранил бы новый `uidvalidity` со старым `last_uid`, и письма с UID ниже прежнего watermark больше не собрались бы. Порог `IMAP SEARCH SINCE` («первый сбор без старины», `MAIL_FIRST_POLL_DAYS`) — контракт поллера рабочих ящиков P-7б (`mail/adapters/imap_mailbox.py`); у сборщика P-2 такого порога нет. Следствие той же схемы — один watermark `last_uid`/`uidvalidity` на ящик: `folder_filters` ограничен одной папкой (P-2-fix-2, F-7), per-folder watermark — бэклог.

### 10.5. Права и роль ПДО

| Действие | Роли (Спека P1) | Реализация (код) |
|---|---|---|
| Просмотр реестра | все штатные | admin, manager, gip, developer, checker, normocontrol, pdo, viewer (`STAFF_ROLES`); customer/contractor — внешние, не допускаются |
| Привязка проекта/исполнителя | ГИП, РО | gip, manager (`MAIL_ASSIGN_ROLES`) |
| Смена категории | ГИП, РО, инженер ПДО | pdo, gip, manager, admin (`MAIL_PDO_ROLES`); прежний скоуп P-1 сохранён, роль pdo добавлена (решение владельца P-1.2) |
| «Спам» / восстановление | ПДО | pdo, gip, manager, admin (`MAIL_PDO_ROLES`); отклонение от Спеки «только ПДО» — решение владельца P-1.2 (прежние роли прав не теряют) |
| Ручной (аварийный) сбор | ПДО | pdo, gip, manager, admin (`can_fetch_mail`) |
| Конвертации «задание/документ», «Перенаправить», ответ из задания | действия инженера ПДО (Спека P3) | pdo, gip, manager, admin (`can_convert_email`); отправка исходящего — по-прежнему ГИП/РО (`can_assign_email`): ПДО готовит черновик |
| Чтение карточки документа, созданного из письма | — (открытый вопрос P-3, В6) | pdo читает документы, созданные из писем ЕГО компании: `check_read_permission` → `EmailDocumentLink` → `IncomingEmail` → company; `get_readable_documents` синхронизирован тем же SQL-предикатом; редактирование pdo запрещено (`check_write_permission` роль pdo не разрешает) |

Суперюзер проходит проверки по конвенции ядра (is_superuser). Мультитенантность: письма фильтруются по компании профиля; письма компании A не видны B (включая действия); письма ручного завоза до подтверждения привязки видны только владельцу ящика.

### 10.6. UI (правило 3 Спеки)

- Страница «Почта» (`/mail/`): реестр с фильтрами (статус, категория, проект, исполнитель, срок, поиск по теме/тексту, период, от кого, сортировка), HTMX-перегрузка списка (`hx-get` формы → `#mail-list`, фрагмент `_inbox_table.html`), пагинация 50 писем, кнопка «Собрать почту» (POST `/mail/fetch/`) и бейдж «сбор остановлен N минут»; массовые actions «Спам», «В архив», «Подтвердить привязку» (POST, лимит 200 id).
- Карточка письма (`/mail/<id>/`): вложения с SHA-256 и скачиванием (`mail:attachment_download`), оригинал `.eml` (`mail:email_original`), панель действий, блок связей; подсказка LLM (категория, уверенность, «Принять/Изменить»), действия конвертаций.
- Действия: привязка (проект/исполнитель), категория, «Спам»/«Не спам», конвертации P-3 — рабочие, без заглушек 501:
  - «Создать задание» (`GET/POST /mail/<id>/create-task/`) — форма предзаполнена темой/текстом/сроком; проект и разделы (без COMMON), исполнитель, приоритет; POST → `DesignTask` в DRAFT, `EmailTaskLink` (всегда), письмо → `in_task`, редирект в карточку задания. Чекбокс «Копировать вложения в задание» (по умолчанию выключен, В8): при включении файлы письма копируются как `DesignTaskAttachment` kind=input, исходные не изменяются; автор задания — инициатор конвертации (В9).
  - «Зарегистрировать документ» (`GET/POST /mail/<id>/register-document/`) — вложения → версии одного документа ядра через `upload_document` (пустой шифр → ГОСТ-генерация, шифр первого файла переиспользуется), `EmailDocumentLink`, письмо → `registered`, редирект в карточку письма (прослеживаемость — блок «Связи»).
  - «Перенаправить» (`GET/POST /mail/<id>/forward/`) — черновик «Fwd: …» с цитатой, related_object — письмо; отправка — явное действие.
  - Карточка исходящего (`/mail/outgoing/<id>/`) — черновик «Re: …»/«Fwd: …», отправка (`send_outgoing_email`, ГИП/РО) через SMTP-транспорт P-2, рег. № «ИСХ-YY-N»; карточка задания ядра — блок «Источники» и форма «Ответить письмом» (`mail:task_reply`).
- P-5: дашборд ПДО (`/mail/dashboard/`) — объём, доля писем без ручной правки, просроченные; очередь подтверждения (письма с подсказкой без подтверждения); справочник категорий в админке.
- P-6a: ручной завоз `.eml` (`/mail/import/`), очередь владельца (`/mail/queue/`), «Мои задания» (`/mail/my-tasks/`), досье объекта (`/mail/objects/<project_id>/dossier/`), карточки ящиков (`/mail/mailboxes/`, синхронная проверка подключения).
- Скрыто от заказчика: реестр, карточки и действия почтового контура (только штатные роли своей компании).

### 10.7. Фактический объём и отложенные работы

- **Реализовано:** P-1 — модели, реестр `/mail/`, порт `MailTransport` + `NullTransport`; P-2 — `ImapSmtpAdapter`, Celery/Beat, redis-лок, Fernet-шифрование секрета, алерты останова, лимиты 100/25 МБ, `smtp_host`/`smtp_port`, ротация ключа; P-3 — `create_task_from_email`, `register_email_document`, `forward_email`, `reply_to_task`, `send_outgoing_email`, рег. номера `EmailNumberRegistry`, `MAIL_PDO_ROLES`; P-5 — локальная LLM-сортировка (подсказка без автоприменения, SPAM только человеком), справочник `EmailCategory`, `LLMCallLog` (purpose `mail_classify`), дашборд ПДО, контрольный набор 200 писем; P-6a — `Mailbox`, `MailTask`, ручной завоз `.eml`, гибридная привязка к объекту, досье; P-7б — IMAP-поллер ящиков сотрудников (только INBOX, `BODY.PEEK`, бюджет цикла); М-4-UI — поиск, оригинал `.eml`, пагинация, массовые действия, sticky-слой; В11 — суточный лимит входящих.
- **Отложено:** P-4 (MCP-сервер) — вне текущего объёма; P-6 (RAG-индексация: заполнение `search_vector`, GIN готов; OCR вложений) — следующие этапы; per-folder watermark (`folder_filters` ограничен одной папкой, F-7) — бэклог; пользовательские папки почты — за границами контура (ТЗ, раздел 1.3: контур К10 работает с INBOX); вебхук алертов останова — отложен (канал — email + лог); `related_object` исходящих для трансмитталов/счетов — волна T.
- **Границы:** P-4/P-6 не входят в объём волны P-1–P-7б; «Перенаправить» и отправка ответов реализованы (не заглушки); новых моделей Document/Issue почтовый контур не меняет.

## 11. Окружение, настройки и тестовый контур

### 11.1. Разбор переменных окружения

Единая точка чтения `env` — `sod_core/env.py` (`env_bool`, `env_list`, `env_int`, `env_float`); `sod_core/settings.py` импортирует эти helper'ы и своих парсеров не держит (шаг В0.3, решение владельца А2).

- **Флаги** (`env_bool`): `1/true/yes/on` без учёта регистра и пробелов — True, остальные значения — False; переменная не задана, пустая строка или строка из пробелов — значение по умолчанию (шаг В0.3-fix: так же, как у `env_int`/`env_float`/`env_list`).
- **Числа** (`env_int` — `MAIL_IMAP_TIMEOUT`, `MAILBOX_CYCLE_TIME_BUDGET`, `MAIL_CLASSIFY_DAILY_LIMIT`, `MAIL_FIRST_POLL_DAYS`, `MAIL_DAILY_INCOMING_LIMIT`, `MAIL_MAILBOX_FAILURE_THRESHOLD`, `MAIL_CLASSIFY_LLM_TIMEOUT`, `MAIL_CLASSIFY_TASK_MAX_RETRIES`, `MAIL_CLASSIFY_TASK_RETRY_DELAY`, `AI_LLM_TIMEOUT`, `AI_GIGACHAT_TIMEOUT`, `AI_EMBEDDING_TIMEOUT`, `AI_EMBEDDING_DIM`, `AI_EMBEDDING_BATCH_SIZE`, `EMAIL_PORT`, `SHARE_LINK_TTL_DAYS`; `env_float` — `MAIL_CLASSIFY_LLM_TEMPERATURE`): опечатка не роняет старт — значение уходит в лог WARNING (логгер `sod_core.env`) и применяется значение по умолчанию; поведение унаследовано от прежнего `SHARE_LINK_TTL_DAYS`.
- **Пустая строка и пробелы** = «переменная не задана» → значение по умолчанию. Ранее `MAIL_DAILY_INCOMING_LIMIT=''` и `MAIL_CLASSIFY_DAILY_LIMIT=''` давали `0` («без лимита») — поведение унифицировано.
- `SHARE_LINK_TTL_DAYS` дополнительно проверяется на положительность: ≤ 0 → WARNING и 30.

### 11.2. Fail-closed `DJANGO_SECRET_KEY`

`sod_core/env.py::resolve_secret_key` вызывается из settings при старте:

- боевой ключ (непустой, не заглушка, без префикса `django-insecure-` и не короче `MIN_SECRET_KEY_LENGTH = 32`) проходит без изменений при любом `DEBUG`;
- заглушка из примеров `replace-with-a-long-random-string` при `DEBUG=False` — `ImproperlyConfigured` («DJANGO_SECRET_KEY — заглушка из примера; задайте боевой ключ»): прод с публично известным ключом недопустим (подделка сессий/CSRF);
- ключ с префиксом `django-insecure-` (в том числе `sod_core/env.py::DEV_SECRET_KEY`) при `DEBUG=False` — отказ старта: такой ключ публичен;
- ключ короче `MIN_SECRET_KEY_LENGTH = 32` символов при `DEBUG=False` — отказ старта (короткий ключ перебирается); оба отказа адресуют за генератором в `.env.production.example`;
- пустой ключ при явном `DJANGO_DEBUG=False` — отказ старта;
- dev-режим (`DEBUG=True` либо `DJANGO_DEBUG` не задан) — публичный dev-ключ с `RuntimeWarning`, заглушка в dev заменяется этим же ключом.

Тесты — `sod_core/tests/test_env_settings.py` (заглушка, `django-insecure-*` и короткий ключ отклоняются, легитимный ключ и граница 32 символа проходят, флаги и числа разбираются без перезапуска настроек).

### 11.3. HTTPS-флаги, тестовый контур и CI

- `SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` — из `DJANGO_SECURE_COOKIES` (по умолчанию `not DEBUG`), `SECURE_SSL_REDIRECT` — из `DJANGO_SECURE_SSL_REDIRECT` (по умолчанию `False`).
- Профили окружения: `.env.example` — локальный HTTP (`DJANGO_SECURE_SSL_REDIRECT=False`, `DJANGO_SECURE_COOKIES=False`, `DJANGO_DEBUG=True`); `.env.production.example` — боевой (`True`/`True`, `DJANGO_DEBUG=False`, боевой ключ вместо заглушки; заглушка отклоняется на старте).
- Сьют нейтрален к значениям локального `.env`: `TEST_RUNNER = 'sod_core.test_runner.SodDiscoverRunner'` на время тестовой сессии фиксирует оба флага в `False` — в родительском процессе (`setup_test_environment`) и в spawn-воркерах `--parallel` (`init_worker`). Раннер подключается только как `TEST_RUNNER`; сами настройки флаги не переопределяют (проверяется тестом).
- Раннер опирается на приватный API Django: `django.test.runner._init_worker` (вызов `_init_worker(counter, *args, **kwargs)`, порядок `initargs` задаёт `ParallelTestSuite` — первым идёт `counter`). Проверено на Django 6.1.2. **При мажорном обновлении Django раннер обязателен к пересмотру**: расхождение падает громко (`ImportError` при импорте `_init_worker`, `AttributeError`/`TypeError` при инициализации воркера), молчаливого отката «флаги не зафиксированы» нет.
- CI (`.github/workflows/tests.yml`): триггеры — push в `main` и `p2`, а также `pull_request` в `main`/`p2`; на push — один параллельный прогон всего suite (`--parallel 4`), результат приходит на почту; прогоны разных веток друг друга не отменяют (concurrency по `github.ref`). Разработка в `p2` с шага В0.3 идёт внутри тестового контура.
