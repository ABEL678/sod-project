# Аудит пакета P1 (T1–T6) фичи «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»

**Пакет:** P1 = T1–T6 плана v2 (`company_ai_settings_PLAN_rev2.md`): секреты → модель настроек → пространство эмбеддингов → резолвер → адаптеры/SSRF → сервисы.
**Диапазон аудита:** `45ebc80..85b5000` (6 коммитов: `c86a395` T1, `23cef0c` T2, `c08720b` T3, `8c3e922` T4, `de2afc6` T5, `85b5000` T6), ветка `feat/company-ai-settings`, HEAD `85b5000`.
**Дата:** 15.12.2026.
**Аудитор:** 代码审查员 (независимый приёмочный аудит; только чтение кода, код не менялся; в репозиторий добавлен только этот файл отчёта).
**Вердикт:** **CHANGES REQUIRED** (1 MAJOR, 3 MINOR, 4 INFO).

---

## 0. Метод и что прочитано (проверено командами/чтением)

| Проверка | Способ | Результат |
|---|---|---|
| состояние дерева | `git rev-parse --abbrev-ref HEAD`, `git rev-parse HEAD`, `git status --porcelain` | ветка `feat/company-ai-settings`, HEAD `85b5000`; в дереве только посторонние untracked (`_analysis/*.md`, `.dsh/`) — не тронуты |
| состав пакета | `git log --oneline 45ebc80..85b5000`, `git show --name-only` каждого коммита | 6 коммитов, 29 файлов, +5511/−159; чужих/тестовых артефактов в коммитах нет, все пути явные |
| план и критерии | `recon/company_ai_settings_PLAN_rev2.md` (§1–§12 целиком), `HARNESS_RULES.md` (целиком), `AGENTS.md` (в контексте) | прочитано |
| код пакета | `git diff 45ebc80..85b5000` + файлы целиком: `sod_core/secret_box.py`, `ai_checks/domain/crypto.py`, `mail/domain/crypto.py`, `ai_checks/domain/ai_settings.py`, `ai_checks/domain/models.py`, `ai_checks/domain/services.py` (дифф+фрагменты), `ai_checks/adapters/{net_guard,llm_openai,embedding_openai,llm_http,embedding_factory,embedding_gigachat,embedding_onnx(дифф),vector_pg(дифф)}.py`, `ai_checks/admin.py` (дифф), `ai_checks/models.py`, `ai_checks/ports/embedding.py`, миграции `0015`/`0016`, `sod_core/settings.py` (дифф), `docs/PROGRESS.md`/`docs/ARCHITECTURE.md` (дифф) | прочитано |
| тесты | новые модули + регресс: `manage.py test ai_checks.tests.{test_ai_crypto,test_company_ai_settings_model,test_embedding_space,test_ai_settings_resolver,test_openai_compatible,test_company_ai_adapters,test_company_ai_services} mail.tests.test_crypto --settings=accept_settings --parallel 4` | **244 теста, OK** |
| регресс | `test_rag, test_reports, test_project_indexing, test_knowledge, test_gigachat, test_gigachat_embedding, test_embedding_cloudru, test_embedding_onnx_2d, test_indexing, test_model_selection, test_views_stage20, test_rag_history` | **109 тестов, OK** |
| миграции/чек | `makemigrations --check --dry-run --settings=accept_settings`; `manage.py check --settings=accept_settings` | `No changes detected`; `0 issues` |
| лимит 800 / гигиена | подсчёт строк, `git diff` grep `print(`/`TODO`/`FIXME` в добавленных строках | новых файлов >800 нет; `print`/`TODO` нет; новых зависимостей нет |
| PostgreSQL | `docker ps` | `sod-db-dev` healthy, порт 5433 (обычное окружение); dev-база `sod` не использовалась |

---

## 1. Находки (обязательный формат: `файл:строка / проблема / серьёзность / как исправить`)

### MAJOR

**M-1. `ai_checks/domain/ai_settings.py:302-312` / `ai_checks/domain/ai_settings.py:367-369` / SSRF-защита `net_guard` применена только к `openai_compatible`, но не к company-`base_url` провайдеров `gigachat` и `cloudru` — остаётся путь SSRF в обход проверки / MAJOR / Применять `net_guard.validate_base_url` (синтаксис/allowlist/https) ко ВСЕМ company-`base_url` в резолвере (или в `save_company_ai_settings` и форме T7) и `ensure_url_allowed` перед каждым HTTP-вызовом в `GigaChatProvider.complete` (`ai_checks/adapters/llm_http.py:272`) и `CloudRuEmbedding` (`ai_checks/adapters/embedding_onnx.py:268-281`), когда URL пришёл от компании, а не из системных settings; добавить тесты на отказ.**

Детали (факты):
- `net_guard` вызывается только в `OpenAICompatibleProvider` (`llm_openai.py:83,108`) и `OpenAICompatibleEmbedding` (`embedding_openai.py:90,144`). `GigaChatProvider`/`GigaChatEmbedding`/`CloudRuEmbedding` его не импортируют (проверено grep по `ai_checks/sod_core/mail/storage`).
- При этом компания может задать `llm_provider='gigachat'` + `llm_base_url=<произвольный>` (резолвер подставляет его как есть, `ai_settings.py:302-307`) либо `embedding_provider='cloudru'` + `embedding_base_url=<произвольный>` (`:354-369`). Адаптеры отправляют POST на этот адрес с секретом: `Authorization: Bearer <OAuth-токен GigaChat>` (`llm_http.py:271-278`), `Bearer <OAuth-токен>` (`embedding_gigachat.py:164-169`), `Bearer <API-ключ Cloud.ru>` (`embedding_openai`-аналог в `embedding_onnx.py:268-281`). Это SSRF на внутренний контур/метаданные облака и утечка токена на произвольный хост.
- В P1 единственная точка записи без формы — `CompanyAISettingsAdmin`: `fieldsets` включают `llm_base_url`/`embedding_base_url` (`ai_checks/admin.py:111,120`), ключи исключены только из ввода, а `validate` URL у админки/`save_company_ai_settings` нет. Планируемая валидация URL — в форме T7 (`§2.5`), но она появится только в P2 и не защитит админку/сервисный вызов.
- План §4 R3 формулирует риск как «SSRF на произвольный base_url компании», а не только `openai_compatible`; §2.7 требует проверку «перед каждым HTTP-вызовом». Для `openai_compatible` она есть, для остальных company-URL — нет.
- Severity не BLOCKER: эксплуатация требует прав редактирования настроек ИИ компании / админки, а в P1 UI-вьюхи нет; но до P2 (выдача формы) дыру нужно закрыть.

### MINOR

**m-1. `ai_checks/domain/ai_settings.py:396` / каноническая строка `space` (`openai-embeddings:<model>:1024`, до 123–126 символов при `model` длиной 100) может превысить `embedding_space` `CharField(120)` (`ai_checks/domain/models.py:181-187, 255-261`, миграция `0016`) → `DataError`/отказ вставки чанков при длинном имени модели / MINOR / Увеличить `max_length` поля до ≥160 новой миграцией и/или ограничить длину `*_model` в форме/`save_company_ai_settings` (для `gigachat` ≤94, для `openai_compatible` ≤97) + тест на максимальную длину.**

**m-2. `ai_checks/adapters/net_guard.py:120` / ловятся только `socket.gaierror, UnicodeError, ValueError`; `socket.timeout`/прочие `OSError`/`socket.herror` при DNS-резолве не переводятся в `UnsafeURL` (запрос всё равно не выполняется — fail-closed, но наружу летит необработанная ошибка ОС, текст не наш) / MINOR / Расширить `except` до `OSError` (включая `socket.herror`/`socket.timeout`) и всегда поднимать `UnsafeURL` с безопасным текстом; добавить тест.**

**m-3. `ai_checks/domain/ai_settings.py:335-336` / для `openai_compatible`-LLM компании таймаут и `verify_ssl` берутся из GigaChat-настроек `AI_GIGACHAT_TIMEOUT`/`AI_GIGACHAT_VERIFY_SSL` — неявная связь провайдер-агностичной конфигурации с GigaChat / MINOR / Ввести отдельные настройки (напр. `AI_LLM_COMPAT_TIMEOUT`/`VERIFY_SSL`) или явно зафиксировать в ARCHITECTURE/докстринге, что таймауты общие; тест на значение по умолчанию.**

### INFO

**i-1. `ai_checks/domain/services.py:147-150, 235-236, 445-462, 639, 974` / долг `services.py` вырос: 2082 → 2115 строк (+52/−19, net +33) при лимите 800 / INFO / Рост оправдан требованиями §2.8 (4 точки протаскивания `company` + запись/фильтр `space` + комментарии) и не мог быть выполнен в новых модулях без изменения публичных сигнатур; зафиксировать прирост в журнале долга и не наращивать дальше.**

**i-2. `ai_checks/domain/ai_settings.py:255, 385` / `dim` = `int(settings.AI_EMBEDDING_DIM)` без проверки `== 1024`; при изменении env вектор-колонки `vector(1024)` разойдутся с `space`-строкой (системный/DB-инвариант предполагает 1024) / INFO / Добавить диагностическую проверку/assert `dim == 1024` в резолвере (или явно задокументировать, что смена `AI_EMBEDDING_DIM` вне v1 не поддерживается) — не блокирует P1.**

**i-3. `ai_checks/domain/ai_settings.py:465-543` / `save_company_ai_settings` не валидирует URL и полноту полей `openai_compatible` (полагается на форму T7 и резолвер; задокументировано в PROGRESS T4) / INFO / Оставить как есть по плану либо добавить `net_guard.validate_base_url` в сервис до записи (закрывает и админку/скрипты) — пересекается с M-1.**

**i-4. `ai_checks/tests/test_ai_settings_resolver.py:1` / файл 793 строки при лимите 800 — запас 7 строк / INFO / Следующие добавления выносить в отдельный тест-модуль (напр. `test_ai_settings_save.py`), чтобы не перешагнуть предел.**

---

## 2. Проверка по фокус-направлениям

### 2.1 Права/изоляция компаний
- UI в P1 нет (T7 — P2), поэтому проверялись модель/резолвер/сервисы. `get_company_ai_settings(None)` → `None` без запроса (`ai_settings.py:409-413`), `resolve_*_config(company=None)` → системная конфигурация **без обращений к БД** (тест `test_company_none_maps_settings_one_to_one_without_db_queries`). Чужая конфигурация через `company=None` недоступна.
- Резолверы не делают сетевых вызовов и не импортируют адаптеры (тесты `test_module_source_has_no_network_clients`, `test_resolve_does_not_log_secrets`); на верхнем уровне модуль без Django (AST-тест).
- Протаскивание `company`: `index_document` — `internal_doc.company or project.company` (`services.py:147`); `index_project_document` — `version.document.project.company` через `select_related('document__project__company')` (`:235-236`, тест `test_company_comes_from_select_related_chain`, без отдельного SELECT компании); `rag_answer` — `company_id` определяется **до** фабрики (`:445-458`, тест `test_company_determined_before_embedding_factory`); `generate_gip_report` — `company=project.company` (`:974`). `Document.project` — non-null FK (`storage/domain/models.py:302`), `None`-разыменования нет.
- Примечание: `rag_answer` с явным `company_id` доверяет аргументу (как и раньше для tenant-фильтра); контроль доступа к проекту — задача вьюх (T7), а не сервисов. В P1 не регрессирует.

### 2.2 Шифрование/утечки
- `ai_checks/domain/crypto.py` строгий: пусто → `''`; не-Fernet → `AISecretKeyError` (legacy-чтения нет, `crypto.py:97-101`); `InvalidToken`/неверный ключ → `AISecretKeyError`; нет/битый `AI_SECRET_KEY` → `AISecretKeyError`; тексты без ключа/секрета. `encrypt_ai_secret` идемпотентен (не шифрует повторно, `:82-84`).
- `CompanyAISettings.save()` отклоняет не-Fernet значение полей ключей (`models.py:595-614`), `ValidationError` без значения в тексте; `KEY_FIELDS` покрывает оба поля; `update_or_create` в сервисе проходит через `save()`. Запись через `QuerySet.update/` в пакете не используется.
- Общий `sod_core/secret_box.py` не знает о приложениях; почтовый `mail/domain/crypto.py` делегирует, публичный API/legacy-чтение/тексты сохранены; `mail.tests.test_crypto` зелёный без правок (в составе прогона 244 OK).
- Ключи не попадают в ошибки/логи: `_decrypt_key` переводит `AISecretKeyError` в `AIProviderConfigError` без токена (`ai_settings.py:274-289`); адаптеры не подставляют ключ/тело ответа в `RuntimeError`; лог эмбеддингов — только модель/длительность. `save()`/сервис не логируют секреты. `LLMCallLog` пакетом не затронут; проба — T8 (P2).
- Админка: ключи исключены из формы (`admin.py:100`), в списке только `*_key_set`; ввод ключей — через будущую форму T7. Отклонение от письма-задания (write-only поле) зафиксировано в PROGRESS T2 — приемлемо на P1.

### 2.3 Fail-closed
- Матрица §2.10 прослежена по коду и тестам: `company=None`/нет записи → системные значения 1:1; `*_use_system=True` → системные, поля компании игнорируются; `*_use_system=False` с пустым/неверным `AI_SECRET_KEY`, не-Fernet/битым токеном, пустым ключом, неизвестным провайдером, `onnx` для компании, пустыми `base_url/model` у `openai_compatible` → `AIProviderConfigError` **без отката на системный ключ** (`ai_settings.py:292-397`). Для `gigachat`-эмбеддингов пустой ключ → ключ LLM компании, оба пусты → ошибка (`:370-384`).
- Пустой системный ключ LLM — не ошибка (адаптер отдаёт `StubLLMProvider`, `llm_http.py:170-171`), тесты `test_factory_without_system_key_returns_stub`, `test_company_without_row_and_without_system_key_is_stub`. Для компании `Stub` не подставляется: резолвер падает раньше.
- Исключение: M-1 — URL компании для gigachat/cloudru не проверяется до записи/вызова; причинная матрица «openai_compatible URL невалиден → отказ» для этих провайдеров не обеспечена.
- `enable` секции без ключа в форме — задача T7; в P1 сервис сохранения принимает `*_use_system=False` без ключа (резолвер затем падает). Соответствует плану (§2.5: валидация формы T7; в PROGRESS T4 зафиксировано).

### 2.4 Пространства/размерность (R1)
- Поле `embedding_space` добавлено на `InternalChunk` и `ProjectDocumentChunk` (`models.py:181-187, 255-261`), `CharField(120)`, blank/default/`db_index=True`; миграция `0016` — `AddField`×2 + `RunPython`-бэкфилл, reverse `noop` (схема откатывается удалением полей, строки чанков целы). Зависимость `('ai_checks','0015_companyaisettings')`; `0015` зависит от `0014` и `storage.0075` — цепочка корректна.
- Бэкфилл: маппинг **заморожен** в миграции (не импортирует прикладной `ai_settings`; тест `test_migration_does_not_import_application_code`); `InternalChunk` — по `document.embedding_model` (`bge-m3...` → `bge-m3:1024`, `gigachat:<m>:v1` → `gigachat-embeddings:<m>:1024`, пусто/неизвестно → системное пространство из settings); `ProjectDocumentChunk` → системное пространство на момент миграции (ограничение по историческим gigachat-эмбеддингам задокументировано в PROGRESS/ARCHITECTURE — план §2.3.8). Значения совпадают с доменной `embedding_space()` (тест `test_migration_mapping_matches_domain_function`).
- Запись: чанки получают `space` сервиса через `getattr(service,'space','')` (`services.py:179-188, 265-277`); DI-мок без `space` → пустое поле (тесты `test_di_service_without_space_leaves_field_empty`).
- Поиск: оба бэкенда добавляют `embedding_space=...` только при заданном фильтре (`vector_pg.py:90-92, 152-154`), `visibility_filter`/tenant не изменены (тест `test_embedding_space_is_not_part_of_visibility_filter`, `test_space_filter_does_not_bypass_tenant_isolation`); `rag_answer` передаёт `space` в оба поиска только если непустой (`services.py:462, 487, 512`), при пустом фильтра нет. `global` + компания: global-чанки в системном пространстве не видны компании с другим пространством — соответствует §2.3.6 и задокументировано.
- Размерность: колонки `vector(1024)` не менялись; `OpenAICompatibleEmbedding.embed_texts` проверяет `len(vector) == dim` (`embedding_openai.py:111-121`), при несовпадении `RuntimeError` с подсказкой о переиндексации; dim берётся из `settings.AI_EMBEDDING_DIM` (1024). Замечания — m-1 (длина строки space) и i-2 (dim без явной проверки 1024).
- HNSW-ограничение (фильтр после сканирования) зафиксировано в ARCHITECTURE/плане.

### 2.5 SSRF / net_guard
- `net_guard.py`: только `https`; хост обязателен; userinfo (включая `@` в netloc), query/fragment отклоняются; путь, оканчивающийся на `/chat/completions` или `/embeddings` (после `rstrip('/')` и lower) — отказ; allowlist `AI_COMPANY_AI_ALLOWED_HOSTS` (через запятую, точное совпадение, пусто — без ограничения); `resolve=True` — `getaddrinfo`, **все** адреса проверяются `is_global` + явный запрет private/loopback/link-local/multicast/reserved/unspecified; IPv4-mapped IPv6 разворачивается; пустой ответ DNS/ошибка резолва/некорректный адрес — отказ. Адаптеры: синтаксис/allowlist при создании (`resolve=False`), полная проверка перед **каждым** HTTP-вызовом (`llm_openai.py:108`, `embedding_openai.py:144`), `follow_redirects=False`, `httpx.Client` per call.
- Тесты: 46 в `test_openai_compatible.py` покрывают перечисленные правила (http, нет схемы, чужие схемы, нет хоста, userinfo, query, fragment, путь эндпоинта, пробелы, allowlist, публичный/непубличные адреса, смешанный DNS, DNS-отказ, мусорный адрес, проверка на момент вызова, запрет запроса при непубличном IP). Ослабленных/пропущенных проверок в этом блоке не нашёл. Замечание m-2 — обработка не-`gaierror` исключений резолва; M-1 — guard не распространён на company-URL gigachat/cloudru.
- Остаточный риск DNS rebinding (TOCTOU) зафиксирован в докстринге и ARCHITECTURE — принят планом.

### 2.6 Приоритет модели
- `get_llm_provider(model=None, company=None)` (`llm_http.py:123-171`): `openai_compatible` → `OpenAICompatibleProvider` без аргумента `model` (модель компании); `complete()` дополнительно `del model` (`llm_openai.py:100`) — R10 закрыт на двух уровнях. `gigachat` → `GigaChatProvider(..., model=model or cfg.model, ...)` — UI > компания > система. Системный путь без ключа → `StubLLMProvider`. Тесты: `test_openai_company_ignores_ui_model_argument`, `test_gigachat_company_ui_model_has_priority`, `test_model_argument_is_ignored`, `test_selected_model_does_not_break_openai_provider` (через настоящую фабрику: вызов уходит с моделью компании, `LLMCallLog.provider='openai-compatible'`).
- Влияние на существующие вызовы: `rag_answer`/`generate_gip_report` передают `company`; для `company=None` поведение 1:1 (в `agent` тесте `test_gigachat` и др.). `_selected_model` продолжает ограничивать UI-модель allowlist'ом GigaChat, но для openai-провайдера она игнорируется — регресса нет.
- `verify_ssl`/timeout: company не управляет; синхронный путь `min(timeout,12)`, ретраев 2 (`llm_http.py:146-167`). См. m-3 (источник timeout для openai).

### 2.7 Регресс глобального пути и существующих тестов
- `company=None` → системная конфигурация: системный LLM читается из `AI_GIGACHAT_*` (как прежняя фабрика; `AI_LLM_*` не подключены — зафиксировано в PROGRESS T4), эмбеддинги — из `AI_EMBEDDING_*`; неизвестный `AI_EMBEDDING_PROVIDER` → `AIProviderConfigError(RuntimeError)` с именем провайдера (как раньше); пустой ключ эмбеддингов → fail-fast адаптера.
- Существующие тесты не менялись и не ослаблялись (в T1–T6 правился только `test_embedding_space.py` — перевод проверки чистоты модуля на AST после появления ленивых импортов T4; намерение сохранено, записано в PROGRESS T4). Прогон регресса 109 OK + новый 244 OK.
- Мёртвая фабрика `embedding_gigachat.get_embedding_service()` удалена; grep по репозиторию: внешних импортов нет, упоминания — только докстринги/комментарии (`test_company_ai_adapters.py::test_dead_factory_is_gone` проверяет отсутствие). Фабрики эмбеддингов/LLM имеют `company=None` keyword-совместимый вид (`test_llm_factory_signature_is_backward_compatible`).

### 2.8 Лимит 800, гигиена, зависимости, миграции, доки, состав коммитов
- Новые файлы: `ai_settings.py` 543, `net_guard.py` 197, `llm_openai.py` 152, `embedding_openai.py` 191, `secret_box.py` 90, `crypto.py` 108; новые тесты: 603/602/496/447/793/222/197 — все < 800 (запас по `test_ai_settings_resolver.py` — 7 строк, i-4). Существующий долг `services.py`: 2082 → 2115 (+33 net) — i-1; `admin.py` 68→122; `models.py` 440→614; `vector_pg.py` 159→~165 — в пределах лимита.
- `print`/`TODO`/`FIXME` в добавленных строках — нет (grep). Новых зависимостей нет (`httpx`/`cryptography` уже были; stdlib в net_guard). `settings.py` — только `AI_SECRET_KEY` и `AI_COMPANY_AI_ALLOWED_HOSTS` с комментариями.
- Миграции: `0015` — `CreateModel`, зависимости корректны, данные не переносятся; `0016` — `AddField`×2 + `RunPython` (reverse `noop`), бэкфилл в одной миграции, обратимость схемы обеспечена. `makemigrations --check` чист; код на `test_*`-БД прогонялся (в рамках тестового раннера), dev-база не тронута.
- Синхронные доки: в каждом из 6 коммитов есть `docs/PROGRESS.md`; `docs/ARCHITECTURE.md` обновлён в T2–T6 (модель/поля, R1/space, резолвер, адаптеры/`net_guard`/SSRF, сервисы) и соответствует коду (сверено по диффу). В T1 ARCHITECTURE не менялась — модель/архитектура не менялись, это оправдано.
- Состав коммитов: `git show --name-only` каждого коммита — только ожидаемые пути (6 коммитов: T1 — 6 файлов, T2 — 7, T3 — 7, T4 — 5, T5 — 12, T6 — 5); посторонних untracked (`_analysis/`, `.dsh/`) в коммитах нет; `git status --porcelain` до начала аудита — только чужие untracked, не тронуты. Пуш не выполнялся (ветка локальная).

### 2.9 Качество тестов по критериям T1–T6
- T1: `test_ai_crypto.py` (24) — round-trip, идемпотентность, пустые значения, нет/битый/чужой ключ, не-Fernet/порча токена, гигиена текстов исключений; `mail.tests.test_crypto` без правок — OK.
- T2: `test_company_ai_settings_model.py` (16) — дефолты, choices, OneToOne/каскад, `save()` отвергает открытый ключ (создание и обновление, без эха), Fernet ок, `*_key_set`, `SET_NULL`. Админка: ключи исключены из полей; отдельного теста на отсутствие ключей в админке не нашёл (INFO-уровня, не включён в находки: косвенно подтверждено `exclude`/`fieldsets`).
- T3: `test_embedding_space.py` (30) — функция (9 случаев + чистота), замороженный маппинг миграции/системное пространство, `visibility_filter` без изменений, фильтр обоих бэкендов на PostgreSQL (два пространства, без фильтра, чужое пространство, tenant-изоляция не обходится), раздел+пространство. Миграция накат/откат проверялась исполнителем на `test_*`-базе (PROGRESS T3); мной повторно не перезапускалась (отдельный probe — вне репозитория).
- T4: `test_ai_settings_resolver.py` (54) — все ветки §2.10, 0 запросов к БД для `company=None`, fail-closed, сохранение (шифрование, не менять/очистить, `updated_by`, без `AI_SECRET_KEY` запись не меняется), отсутствие секретов в ошибках, отсутствие сетевых импортов/логов. Тест на «сохранение без `AI_SECRET_KEY` не меняет запись» есть.
- T5: `test_openai_compatible.py` (46) + `test_company_ai_adapters.py` (42) — payload/URL/headers, Bearer, `json_mode`, `index`, батчи, 401/402/403 без ретраев, 500 с ретраем и безопасным текстом, ошибки без ключа/модели, размерность, `follow_redirects=False`, `net_guard` (обширно), company-фабрики и приоритет модели, `api_base_url` (приоритет), `space`/`model_version` всех адаптеров, `onnx` для компании — ошибка, удалённая фабрика.
- T6: `test_company_ai_services.py` (18) — company в фабрике для company/project/global, `space` в чанках, DI-мок без `space`, порядок `company_id` до фабрики, `company_id=None`/`project_id=None`, оба поиска с фильтром, пустой `space` без фильтра, LLM-фабрика получает `model`+`company`, `generate_gip_report` получает компанию, openai-провайдер с UI-моделью.
- Ослаблений/пропусков, меняющих вывод, не обнаружено; пробел по SSRF для gigachat/cloudru — это пробел кода (M-1), а не тестов.

---

## 3. Вердикт

**CHANGES REQUIRED.**

Основание: одна находка уровня **MAJOR** — `net_guard` (SSRF-защита) применён только к `openai_compatible`-адаптерам, тогда как company-настраиваемые `llm_base_url`/`embedding_base_url` для `gigachat` и `cloudru` не валидируются ни резолвером, ни `save_company_ai_settings`, ни админкой (`ai_checks/admin.py:111,120`), и адаптеры делают POST на этот адрес с OAuth-токеном/API-ключом (`llm_http.py:271-278`, `embedding_gigachat.py:164-169`, `embedding_onnx.py:268-281`). Это прямо противоречит цели R3/§2.7 «проверка перед каждым вызовом» для произвольного `base_url` компании. Остальные направления (крипто, fail-closed, R1/пространства, приоритет модели, регресс, миграции, лимит 800, синхронные доки, состав коммитов) — без блокирующих замечаний; тесты (244 новых + 109 регресса) зелёные; `makemigrations --check`/`check` чистые.

Требуемые правки до APPROVE: закрыть M-1 (валидация/повторная проверка URL для всех company-`base_url` + тесты); желательно попутно закрыть m-1/m-2 (короткие, дешёвые). После правок — повторная проверка (достаточно точечных тестов адаптеров/резолвера/сервисов и `makemigrations --check`).

---

*Аудитор: 代码审查员. Отчёт — только файл; код, миграции и чужие untracked не изменялись. Пуш не выполнялся.*
