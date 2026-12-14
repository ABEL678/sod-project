# ARCHITECTURE.md — СОД для проектной компании

**Версия:** 1.88
**Дата:** 2026-12-12 (дата коммита по часам хоста; проектные даты редакций и пакетов указаны в записях отдельно)
**Статус:** Принято, обязательно к соблюдению при генерации кода. 1.7 — решение владельца от 27.11.2026: размещение (папка) и этап жизненного цикла — независимые атрибуты документа; перетаскивание меняет только размещение. 1.8 — решение владельца от 27.11.2026 (вариант 1): повторная загрузка версии не меняет этап жизненного цикла; этап меняется только через `transition_document_zone()`. 1.9 — решение владельца от 27.11.2026: копирование документов СОД→СОД отсутствует (документ един и живёт один жизненный цикл; download — выгрузка, не копия); термин «зона» в пользовательских строках UI заменён на «этап». 1.10 — W4-3: формат обозначения РВИ «N-YY», печатные формы 9/9а и 10, аннулирование РВИ. 1.11 — волна P, этап P-1 (Спека 3.0): почтовый контур К10 — приложение `mail/`, модели EmailAccount / IncomingEmail / EmailAttachment / OutgoingEmail / EmailTaskLink / EmailDocumentLink / EmailNumberRegistry, порт MailTransport + NullTransport, реестр «Почта» с фильтрами и карточка письма (раздел 10). 1.12 — правка по аудиту 08.12.2026: численность организации — 300 штатных специалистов (решение №1 ред. 4 ТЗ 3.0); норматив сведён к единому изданию ГОСТ Р 21.101; режим Harness (AGENTS.md 1.2) в §1. 1.13 — указание владельца 08.12.2026: единое издание норматива — ГОСТ Р 21.101-2026 (актуальное издание). 1.14 — шаг В0.3 (решения владельца А2/А3, 06.12.2026): единый разбор env (`sod_core/env.py`, числовые переменные с логом и фолбэком), fail-closed на заглушку `DJANGO_SECRET_KEY`, профили окружения `.env.example` (локальный HTTP) / `.env.production.example` (боевой), зависимость тестового раннера от приватного `django.test.runner._init_worker` и триггеры CI `main`/`p2` — новый раздел 11; нормативное издание норматива (1.13) не менялось. 1.15 — шаг ТД-1 (08.12.2026): бизнес-логика ядра вынесена из файла `storage/domain/services.py` (8213 строк) в пакет `storage/domain/services/` из 21 тематического модуля с реэкспортом публичного API в `__init__.py`; поведение не менялось (AST-сверка тел функций), §2.1–2.2 и §3.2 приведены к факту; предел размера файла — 800 строк (AGENTS.md 1.4). 1.16 — слияние ветки `refactor/tech-debt-wave` в main 08.12.2026: правило «один файл ≤ 800 строк» и пакет `storage/domain/services/` (шаг ТД-1) объединены с разделами волны 0 — §10.4 (порт MailTransport, P-1) и §11 (окружение, настройки и тестовый контур, В0.3); текст объединён без потери разделов. 1.17 — слияние ветки `fix/wave0-minor` (`4f3d652`) в main 08.12.2026 (шаг В0.3-fix): в §10.4 принесена legacy-семантика сборщика P-2 — полная сверка `UID 1:*` после смены UIDVALIDITY, сброс watermark в `'0'` при пустой выдаче, `IMAP SEARCH SINCE` только у поллера P-7в; fail-closed `DJANGO_SECRET_KEY` дополнен отказом на ключ с префиксом `django-insecure-` и на длину короче 32 символов; пустая переменная у `env_bool` = значение по умолчанию (§11). Записи 1.15 (ТД-1) и 1.16 (слияние `refactor/tech-debt-wave`) сохранены, §10.4 и §11 объединены без задвоений. 1.18 — синхронизация §10 с фактическим контуром К10 после мержа линии `p2`: 10 моделей `mail` (включая Mailbox, MailTask, EmailCategory), роль `pdo` («Инженер ПДО», UserProfile.role), P-2 и P-3 описаны как реализованные (ImapSmtpAdapter, watermark, `smtp_host`/`smtp_port`, MAIL_PDO_ROLES, register_email_document, create_task_from_email, reply_to_task, EmailNumberRegistry), §10.7 переписан под фактический объём и отложенные работы; §6.2 — полный перечень 7 эндпоинтов шлюза (добавлены `tasks/` и `rfis/`); §3.2 — роль `pdo` в UserProfile.role. 1.19 — синхронизация документации после шага ТД-1б (`ac9d8df`): §2.1 — одиночный `storage/adapters/views.py` заменён описанием пакета `storage/adapters/views/` (16 тематических модулей + `__init__.py`, 17 файлов, ни один файл не превышает 800 строк; реэкспорт 136 имён, вызывающие файлы и `urls.py` не менялись); поведение и маршруты не менялись. 1.20 — шаг ТД-2 (09.12.2026): контрактные тесты JSON-ответов `storage`/`issues` — 31 тест в `storage/tests/test_json_contracts.py` закрепляет 17 эндпоинтов, которые читает фронт (`static/js/`): точный состав ключей верхнего уровня и типы значений; формат ошибки (ключ/структура + код) — только там, где есть негативный тест (14 из 17; без него — № 3 и № 19, у № 13 JSON-ветки ошибки нет; на момент ТД-2 негативных тестов было 13 — для № 10 он добавлен шагом `refactor/json-errors`, тестов стало 33); новый документ `docs/JSON_CONTRACTS.md` — инвентаризация 20 JSON-эндпоинтов (75 `JsonResponse`), потребители в JS и найденные расхождения; поведение, маршруты и сериализация ответов не менялись.
**1.87 (15.12.2026 — T9 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: финальная сверка синхронных доков пакета и свод ограничений v1; ветка `feat/company-ai-settings` поверх T8 `bb7d235`, коммит только документационный — код, тесты и миграции не менялись).** (1) **Сверено с кодом, а не с прежними записями:** модель `CompanyAISettings` (поля, choices `gigachat`/`openai_compatible` для LLM и `cloudru`/`gigachat`/`openai_compatible` для эмбеддингов, `*_use_system` default `True`, `llm_key_set`/`embedding_key_set`, ключи — только Fernet-токенами, `save()` отвергает открытый ключ, админка без полей ключей и с `readonly_fields` для `base_url`); `embedding_space` на `InternalChunk`/`ProjectDocumentChunk` (`CharField(160)`, миграции `ai_checks.0015`/`0016`/`0017`), канонические пространства `bge-m3:1024` / `gigachat-embeddings:<модель>:1024` / `openai-embeddings:<модель>:1024`, бэкфилл `0016`, фильтр поиска по пространству; резолвер (`LLMConfig`/`EmbeddingConfig`, `base_url_from_company`, fail-closed без отката на системный ключ, ключ gigachat-эмбеддингов от LLM компании); адаптеры (GigaChat `api_base_url`, `OpenAICompatibleProvider`/`OpenAICompatibleEmbedding`, `CloudRuEmbedding`, `onnx` — только системный путь); `url_rules`/`net_guard` (SSRF-политика для всех company-`base_url`, включая GigaChat LLM/эмбеддинги и Cloud.ru); вьюха `/ai/settings/` (только `admin` своей компании, компания — из профиля, `company_id` из POST игнорируется, `AI_CHECKS_ENABLED=False` → 404), форма и проба (сохранённая конфигурация, таймауты LLM ≤ 12 с / эмбеддинги ≤ 10 с на попытку, `retries=1` у LLM-пробы, санитизация `***`, `LLMCallLog` не пишется, настройки не меняются). (2) **R-1 (re-check) закрыт ранее:** `verify_ssl` эмбеддингов GigaChat берётся из `AI_GIGACHAT_VERIFY_SSL` — в коде `_embedding_verify_ssl()`, в доках исправлено ещё в T7 (запись 1.85, §5.4); в T9 подтверждено чтением кода, правок не потребовалось. (3) **Дополнено:** новый §8.11 — единый перечень границ v1 и эксплуатационных оговорок (переменные окружения пакета и отсутствие ротации `AI_SECRET_KEY`, `dim=1024`, HNSW-фильтр/global/переиндексация, остаточный DNS rebinding, таймауты пробы, три миграции и обратимость `0017`); §3.2 — перекрёстные ссылки вместо «T7/T8 плана v2». (4) **Расхождений код↔доки не найдено**; исторические записи 1.79–1.86 не переписывались (они фиксируют шаги), актуальные формулировки собраны в §3.2, §5.3–5.5, §8.9–8.11. (5) **Финальные проверки:** `ai_checks` (затронутое приложение целиком) — 441 тест, OK (skipped=1); `mail.tests.test_crypto` — 14, OK; `makemigrations --check --dry-run --settings=accept_settings` — `No changes detected`; `manage.py check` — 0 issues; прогоны на отдельной тестовой БД (`test_*`, создана и удалена раннером), dev-база `sod` не использовалась. (6) **Границы:** только доки; пуш не выполнялся — ветка ждёт приёмочного аудита P2.

**1.88 (15.12.2026 — правки по замечаниям приёмочного аудита P2 `docs/audit/2026-12-15-company-ai-settings-p2.md` (APPROVE; F-1, F-2); ветка `feat/company-ai-settings` поверх `c8a7281`).** (1) **F-1 — выключенная секция формы не валидируется.** `ai_checks/forms.py`: `clean()` читает `*_use_system` до проверок; `base_url` проверяется (синтаксис + allowlist + DNS/публичность) только у активных секций, у выключенной значение лишь обрезается; allowlist модели GigaChat (`AI_AVAILABLE_MODELS`) — только при `llm_use_system=False`; обязательность полей/ключа активных секций не менялась. `save_data()` у выключенной секции не передаёт `base_url` в `save_company_ai_settings` (поле не проверяется и не меняется — иначе сервис отклонил бы устаревший адрес); сохранённый URL при возврате на системные настройки не теряется. (2) **F-2 — текст о таймауте пробы: «на попытку».** Подсказка `ai_settings.html`, докстринг `views_ai_settings.py`, комментарий к `PROBE_*_TIMEOUT` и текст статуса таймаута говорят «на попытку» и не обещают общий бюджет ≤ 10 с (внутренние ретраи адаптеров эмбеддингов — до 3 попыток с паузами, у GigaChat каждая попытка включает получение токена); поведение пробы, `retries=1` и константы таймаутов не менялись (план R9), параметр `attempts` в адаптеры не добавлялся. (3) **Ссылки на отчёт P2** добавлены в `docs/MASTER_SPEC_4.0.md` §12.1 и `docs/PROGRESS.md` (запись T9 + запись о правках). (4) Модели, миграции, адаптеры, сервисы, права пробы не менялись; тесты — +4 в `ai_checks/tests/test_ai_settings_view.py`, +1 в `ai_checks/tests/test_ai_settings_probe.py`; пуш не выполнялся.

**1.86 (15.12.2026 — T8 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: действие «Проверить подключение» на странице «ИИ компании» — проба сохранённой конфигурации; ветка `feat/company-ai-settings` поверх T7 `752544f`).** (1) **Действие.** `POST` на тот же `GET/POST /ai/settings/` (имя `ai_checks:ai_settings`) с `action=test` и CSRF: в шаблоне `ai_checks/templates/ai_checks/ai_settings.html` отдельная форма-кнопка «Проверить подключение» + блок результата (`data-role="ai-probe-results"`, строки статусов — `data-probe="llm|embeddings"`, `data-level="ok|error|info"`). Проверяется **сохранённая** конфигурация компании: черновик формы, `company_id` и поля формы из того же POST не читаются, настройки не меняются, `LLMCallLog` не пополняется; ответ — 200 со статусами в HTML (без редиректа). Права и гейт — как у страницы: `@login_required` (аноним — 302), `role == 'admin'` со своей компанией из `request.user.userprofile.company` (иначе 403), `AI_CHECKS_ENABLED=False` → 404. (2) **Что проверяется (резолвер T4, не форма).** LLM: `resolve_llm_config(company)`, адаптер создаётся из разрешённой конфигурации с `timeout=min(cfg.timeout, 12)` и `retries=1` (один пробный `complete([{'role': 'user', 'content': 'ping'}])`); URL компании (`openai_compatible` всегда, `gigachat` при `base_url_from_company`) проверяет адаптер `net_guard` (`ensure_url_allowed` — до HTTP-вызова). Успех — «LLM: подключение OK (провайдер, модель)». Системный GigaChat без ключа — заглушка: статус «подключение не проверялось», сетевого вызова нет. Эмбеддинги: `resolve_embedding_config(company)`, адаптер с `timeout=min(cfg.timeout, 10)` (ретраи адаптеров не увеличиваются — параметра нет, ограничен таймаут каждой попытки), один `embed_texts(['проверка подключения'])`, затем `len(vectors[0]) == cfg.dim` (1024): успех — «Эмбеддинги: подключение OK, пространство <space>, размерность 1024»; иная размерность — явный отказ «получена размерность N вместо 1024 — модель несовместима с индексом» (старые чанки не портятся). Демо/без своей секции — проба по системной конфигурации; своя сломанная конфигурация — ошибка видна на странице. (3) **Безопасность.** Исключения пробы (`AIProviderConfigError`, `AISecretKeyError`, `UnsafeURL`, `RuntimeError`, `httpx.HTTPError`, `ValueError` и прочие) перехватываются во вьюхе — страница не падает; `httpx.TimeoutException` → статус «таймаут: … (LLM ≤ 12 с, эмбеддинги ≤ 10 с)»; прочие — текст исключения, санитизированный: известные открытые ключи (расшифровка токенов строки best-effort) и Fernet-токены внутри текста заменяются на `***` (регулярка `gAAAAA…`), длина обрезана до 300 символов. В лог (WARNING) — только факт и санитизированный статус, без ключа и без тела ответа; в HTML ключа и Fernet-токена нет (проверено тестами по `response.content` и `assertLogs`). (4) **Где код.** `ai_checks/views_ai_settings.py` — приватные функции пробы и сборки адаптеров + `run_connection_probe(company, row=None)` (файл 450 строк, лимит 800); отдельный `ai_checks/domain/ai_probe.py` не заводился: сетевые вызовы адаптеров в `domain/` нарушили бы §2.1, а объём логики ниже порога вынесения (~100 строк). Адаптеры, модели и миграции не менялись; в `ai_checks/adapters/net_guard.py` исправлен устаревший докстринг: форма T7 проверяет `base_url` с `resolve=True`, а не `resolve=False` (`resolve=False` — только конструктор адаптера). (5) **Тесты** — `ai_checks/tests/test_ai_settings_probe.py` (16): два статуса OK с `space` и размерностью и ровно `ping`/один текст; таймауты 12/10 и `retries=1`; системная конфигурация и заглушка без ключа; маска `***` в HTML и в логах; dim 768 → явный отказ; `AI_SECRET_KEY=''` → fail-closed (обе секции); `httpx.ReadTimeout` → «таймаут»; непубличный адрес → отказ без создания `httpx.Client`; запись настроек и `LLMCallLog` не меняются, черновик POST и `company_id` игнорируются; сломанная своя конфигурация видна; не-admin → 403, аноним → 302, выключенный контур → 404; кнопка и блок результата в разметке. Прогоны: `test_ai_settings_probe` — 16 OK; `test_ai_settings_view` + `test_company_ai_url_guard` + `test_openai_compatible` — 97 OK; `makemigrations --check --dry-run` — «No changes detected»; `manage.py check` — 0 issues.

**1.85 (15.12.2026 — T7 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: вьюха/форма/права/шаблон «ИИ компании» и ссылка из «Панели управления»; ветка `feat/company-ai-settings` поверх re-check `293b132`).** (1) **Маршрут и вьюха.** `GET/POST /ai/settings/` — имя `ai_checks:ai_settings`, модуль `ai_checks/views_ai_settings.py` (`ai_checks/views.py` не тронут — 754 строки), шаблон `ai_checks/templates/ai_checks/ai_settings.html` (наследует `storage/base.html`, в стиле остальных страниц), декораторы `@login_required` + `@require_http_methods(['GET', 'POST'])` + `@never_cache`; `AI_CHECKS_ENABLED=False` → 404 (как у остальных ИИ-вьюх). (2) **Права (сервер, GET и POST).** Профиль есть, `role == 'admin'` и компания из `request.user.userprofile.company` → иначе `PermissionDenied` (403); суперпользователь — на тех же условиях (в пределах своей компании из профиля; без компании — отказ); роли `gip`/`manager`/`developer`/`viewer`/`normocontrol`/`checker` и др. — 403; `company_id`/`company` из POST не читаются вовсе — компания берётся только из профиля. (3) **Форма** `CompanyAISettingsForm(forms.Form)` (`ai_checks/forms.py`, не ModelForm): поля `llm_*` и `embedding_*` (`use_system`, провайдер, модель, ключ, `base_url`) + флажки «Очистить ключ»; ключи — `PasswordInput(render_value=False)` с `autocomplete=off`, без `value`; пустое поле = «не менять», флаг очистки старше введённого ключа. Валидация: при `*_use_system=False` ключ обязателен (или уже сохранён; у `gigachat`-эмбеддингов засчитывается ключ LLM компании); `openai_compatible` требует `base_url`, модель и ключ; модель GigaChat — только из `AI_AVAILABLE_MODELS`; непустой `base_url` — `net_guard.validate_base_url(..., resolve=True)` (https, без userinfo/query/fragment и пути эндпоинта, allowlist `AI_COMPANY_AI_ALLOWED_HOSTS`, DNS-резолв и запрет непубличных адресов; DNS в тестах подменяется); ввод ключа без `AI_SECRET_KEY` → `AIProviderConfigError` сервиса → ошибка формы, запись не меняется. (4) **Сохранение и PRG.** `save_company_ai_settings` (T4): шифрование, «пусто = не менять», очистка, `updated_by`; успех → `messages.success` + редирект на ту же страницу; при смене пространства эмбеддингов (R1) — `messages.warning` с текстом о полной переиндексации (и постоянная подсказка в шаблоне). (5) **Шаблон:** только маска «ключ задан / ключ не задан» (булевы флаги из вьюхи), значения ключей и Fernet-токены не рендерятся ни в `value`, ни в `data-*`, ни в комментариях. (6) **Ссылка.** Карточка «ИИ компании» в `storage/adapters/templates/storage/dashboard.html` — только при `ai_checks_enabled` и `user.userprofile.role == 'admin'` (навигационная подсказка, доступ проверяет вьюха). (7) **Тесты** — `ai_checks/tests/test_ai_settings_view.py` (29): аноним → 302; роли не admin → 403 (GET и POST); admin и суперпользователь без компании → 403; `AI_CHECKS_ENABLED=False` → 404; CSRF (без токена 403, с токеном 302); GET 200 без ключа/токена в HTML, «ключ задан/не задан», `type=password` без `value`; POST с чужим `company_id`/`company` меняет только свою компанию; новый ключ → Fernet-токен в БД и `updated_by`, после PRG поле пустое; пустое поле не затирает ключ; «Очистить ключ» (в т. ч. без `AI_SECRET_KEY`) и её запрет при активных своих настройках без нового ключа; невалидные URL (http/userinfo/query/fragment/путь эндпоинта/непубличный адрес) → ошибка формы, запись не изменена; `openai_compatible` без `base_url`/модели/ключа → ошибки формы; модель GigaChat не из списка → ошибка; ввод ключа без `AI_SECRET_KEY` → ошибка, запись не создана; ключ LLM как fallback для GigaChat-эмбеддингов; предупреждение о смене пространства и подсказка о переиндексации; ссылка в дашборде (admin + enabled — есть, gip/disabled — нет). (8) **Прогоны:** `ai_checks.tests.test_ai_settings_view` — 29 OK; `test_views_stage20` + `test_company_ai_url_guard` — 32 OK; `storage.tests.test_company_management` + `test_user_profile` — 31 OK; `makemigrations --check --dry-run --settings=accept_settings` — `No changes detected`; `manage.py check` — 0 issues. (9) **Попутно (R-1 re-check):** в §5.4 исправлена неточность — `verify_ssl` эмбеддингов GigaChat берётся из `AI_GIGACHAT_VERIFY_SSL`, а не `AI_EMBEDDING_VERIFY_SSL`. Детали — §3.2, §8.9.

**1.84 (15.12.2026 — правки по вердикту аудита P1 `docs/audit/2026-12-15-company-ai-settings-p1.md`: SSRF-guard company base_url для всех провайдеров (M-1), m-1/m-2/m-3, i-2, i-4; ветка `feat/company-ai-settings` поверх аудита `66ad700`).** (1) **M-1 — единый guard URL компании.** Синтаксис/allowlist вынесены в чистый доменный модуль `ai_checks/domain/url_rules.py` (`validate_base_url_syntax`, `validate_company_base_url`, `UnsafeURL`; без сети, allowlist `AI_COMPANY_AI_ALLOWED_HOSTS` читается лениво); `net_guard` добавляет DNS/публичность. `LLMConfig`/`EmbeddingConfig` получили `base_url_from_company` (флаг из резолвера: URL из строки компании, а не из системных `settings`); `GigaChatProvider`, `GigaChatEmbedding` (через `GigaChatProvider.ensure_base_url_allowed()` — одна реализация) и `CloudRuEmbedding` валидируют синтаксис/allowlist при создании и вызывают `ensure_url_allowed` перед каждым HTTP-вызовом, когда флаг истинен; системные URL из `settings` не валидируются (обратная совместимость/dev); `openai_compatible`-адаптеры валидируют как раньше. `save_company_ai_settings` проверяет непустые `llm_base_url`/`embedding_base_url` через `validate_company_base_url` до записи (`AIProviderConfigError`); в `CompanyAISettingsAdmin` поля `llm_base_url`/`embedding_base_url` — `readonly_fields` (ввод через форму T7); DNS/публичность — в адаптере. (2) **m-1:** `embedding_space` на `InternalChunk`/`ProjectDocumentChunk` увеличен `CharField(120)` → `CharField(160)`, миграция `ai_checks.0017_alter_internalchunk_embedding_space_and_more` (только `AlterField`×2; накат/откат проверен на test_*-БД); модель 100 символов даёт пространство 123–125 символов. (3) **m-2:** `net_guard` ловит `OSError` (включая `socket.herror`/`socket.timeout`) при DNS-резолве → `UnsafeURL` с безопасным текстом. (4) **m-3:** таймаут/`verify_ssl` компании-LLM (в т.ч. `openai_compatible`) — общие `AI_GIGACHAT_TIMEOUT`/`AI_GIGACHAT_VERIFY_SSL`, эмбеддингов — `AI_EMBEDDING_*`; отдельных настроек в v1 нет, политика зафиксирована в докстрингах, здесь и тестом. (5) **i-2:** `dim` всегда `settings.AI_EMBEDDING_DIM`; v1 предполагает 1024 (колонки `vector(1024)`), иная размерность не поддерживается и документирована (резолвер не отклоняет — тесты проверяют проброс). (6) **i-4:** новые тесты — отдельный модуль `ai_checks/tests/test_company_ai_url_guard.py` (22 теста), `test_ai_settings_resolver.py` (793 строки) не растёт. (7) `docs/PROGRESS.md` — запись; `_analysis/*`, `.dsh/` и остаток аудит-прогона не тронуты.

**1.78 (14.12.2026 — автозаведение демо-доступа; ветка `feat/demo-access` от `main` `a7213d7`).** (1) **Модель:** `UserProfile.demo_expires_at` (`DateTimeField(null=True, blank=True, db_index=True)`, «Демо-доступ до»), миграция `storage.0075_userprofile_demo_expires_at` — только это поле, на dev не накатывалась; `NULL` — пользователь не демо. (2) **Маршрут:** `POST /api/v1/demo-access/` (`external_api/views_demo_access.py`, `external_api/urls.py`) — внутренний эндпоинт, в контракт спайна не входит. Аутентификация — заголовок `X-Demo-Token` против env `DEMO_ACCESS_TOKEN` (`hmac.compare_digest`; не задан/пуст/не совпал → `403 {"detail": "forbidden"}`); DRF-аутентификация и общий троттлинг для вьюхи отключены (контракт знает только 403/400/409/201). Тело JSON: `name` (опц., ≤100), `email` (обяз., валидный; ≤150 — предел `User.username`), `company` (обяз., 1–255, пробелы обрезаются), `comment` (опц., ≤2000). Ответы: `400` — тело не проходит схему; `409 {"code": "email_exists"}` — занятый email/username без учёта регистра; `201 {"login", "password", "expires_at", "company"}` (`expires_at` — ISO 8601). (3) **Что делает** — доменный сервис `storage/domain/services/demo_access.py::create_demo_access`, одной транзакцией: `Company` с названием гостя; `User` (`username = email`, `email`, `first_name = name`, случайный пароль, `is_active = True`); профиль (создан сигналом `create_user_profile`) дополняется `company`, `role = 'admin'`, `demo_expires_at = now + 30 дней`. Почту СОД не отправляет (письмо шлёт stream-forms), пароль в лог не пишется; гонка двух заявок с тем же email откатывает транзакцию (`IntegrityError`) → `409`. (4) **Деактивация по сроку:** management-команда `storage/management/commands/deactivate_expired_demos.py` снимает `is_active` у пользователей с `userprofile__demo_expires_at <= now` (`demo_expires_at IS NULL`, будущий срок и уже неактивные не затрагиваются), печатает число деактивированных, идемпотентна. (5) **Тесты:** `external_api/tests/test_demo_access.py` (26) — токен, создание компании/пользователя/профиля, пароль, `409`, `400`, чужой/неактивный пользователь, команда, отсутствие пароля в логе. (6) Модели кроме поля, существующие эндпоинты и контракт спайна не менялись.

**1.83 (15.12.2026 — T6 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: компания и пространство эмбеддингов в сервисах `ai_checks/domain/services.py`; ветка `feat/company-ai-settings` поверх T5 `de2afc6`).** (1) **`index_document`:** компания документа `internal_doc.company or (internal_doc.project.company if internal_doc.project_id else None)` → `get_embedding_service(company=company)`; чанки `InternalChunk.embedding_space = getattr(embedding_service, 'space', '')`. (2) **`index_project_document(version_id)`:** `select_related` дополнен `document__project__company`; компания — `version.document.project.company` → `get_embedding_service(company=...)`; чанки `ProjectDocumentChunk.embedding_space`. (3) **`rag_answer`:** определение `company_id` (явный аргумент или компания проекта по `Document.project__company_id`) **переставлено до** создания embedding-сервиса; `get_embedding_service(company=company_id)`; `space = getattr(embedding_service, 'space', '')`; в `ProjectChunkVectorBackend.search` и `PgVectorBackend.search` фильтр `embedding_space` добавляется только при непустом `space` (DI-моки без `space` — прежние фильтры, tenant- и section-фильтры не менялись); LLM — `get_llm_provider(model=model, company=company_id)`. (4) **`generate_gip_report`:** `get_llm_provider(model=model, company=project.company)`. (5) `company=None` (global-источники, фон без компании) — системный путь 1:1 как раньше; сигнатуры задач Celery не менялись; иных вызовов `get_embedding_service(`/`get_llm_provider(`/`GigaChatProvider(` в `ai_checks` вне адаптеров и тестов нет (grep). (6) Устаревшие докстринги про удалённую фабрику `embedding_gigachat.get_embedding_service` приведены к факту: `ai_checks/ports/embedding.py` (единственная фабрика — `embedding_factory`, плюс `space`) и `ai_checks/domain/services.py` (шапка модуля). (7) **Тесты:** новый `ai_checks/tests/test_company_ai_services.py` (18): компания в фабрике для company/project/global в `index_document`, `space` в чанках, компания проекта в `index_project_document` (цепочка в `select_related` проверена отсутствием отдельного SELECT `FROM "storage_company"`), порядок «`company_id` → фабрика» в `rag_answer`, `company=None` при `project_id=None`/`company_id=None`, `embedding_space` в обоих поисках и его отсутствие при пустом `space`, компания в LLM-фабрике `rag_answer`/`generate_gip_report`, UI-модель не ломает OpenAI-совместимого провайдера компании (через настоящую фабрику). Моки регресс-тестов не менялись (совместимы: `company` — keyword, `space` — через `getattr`).

**1.82 (15.12.2026 — T5 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: OpenAI-совместимые адаптеры LLM/эмбеддингов, `net_guard`, фабрики с компанией; ветка `feat/company-ai-settings` поверх T4 `8c3e922`).** (1) **`OpenAICompatibleProvider`** (`ai_checks/adapters/llm_openai.py`, порт `LLMProvider`): `name='openai-compatible'`; `api_key`, `model`, `base_url`, `timeout`, `verify_ssl`, `retries=2`; `POST {base}/chat/completions`, `Authorization: Bearer <ключ>`, тело `{model, messages}` + `response_format={'type':'json_object'}` **только** при `json_mode=True`; разбор `choices[0].message.content`/`usage`; 401/402/403 — без ретраев; пустой ключ/модель — `RuntimeError` при создании; ошибки — `RuntimeError` без ключа и без тела ответа; `follow_redirects=False`. Аргумент `model` метода `complete()` **игнорируется** (R10: модель — только из конфигурации компании; UI-allowlist моделей GigaChat к чужому endpoint неприменим). (2) **`OpenAICompatibleEmbedding`** (`ai_checks/adapters/embedding_openai.py`, порт `EmbeddingService`): `api_key`, `base_url`, `model`, `dim`, `timeout`, `batch_size`, `verify_ssl`; `POST {base}/embeddings`, маппинг по `index` (порядок сохраняется), батчи по `batch_size`; проверка `len(vector) == dim` на каждом батче — иначе `RuntimeError` с подсказкой «нужна модель, отдающая dim измерений, и переиндексация» (план §9/C1: произвольные размерности вне v1); `model_version='openai:{model}:v1'`; без ключа — `RuntimeError` при создании (fail-closed). Нормализация не применяется — векторы как их отдал провайдер (косинус pgvector инвариантен к масштабу). (3) **`net_guard`** (`ai_checks/adapters/net_guard.py`; политика безопасности URL, план §2.7/§4 R3): `validate_base_url(url, *, resolve=True) → нормализованный base URL` и `ensure_url_allowed(url)`; только `https`; хост обязателен; без userinfo/query/fragment; путь не должен заканчиваться на `/chat/completions` или `/embeddings` (подсказка «укажите base URL, напр. https://host/v1»); опциональный allowlist `AI_COMPANY_AI_ALLOWED_HOSTS` (через запятую, точное совпадение хоста; пусто = без allowlist); `resolve=True` — DNS-резолв и запрет непубличных адресов (`ipaddress.is_global` **и** явный запрет multicast/loopback/link-local/RFC1918/reserved/unspecified; IPv4-mapped IPv6 проверяется по вложенному IPv4; любой непубличный адрес в ответе DNS отклоняет хост). Ошибки — `UnsafeURL(ValueError)` с безопасным текстом. Адаптеры проверяют синтаксис/allowlist при создании, а **перед каждым HTTP-вызовом** повторяют полную проверку с DNS-резолвом: запрос на непубличный адрес не выполняется; `follow_redirects=False` не даёт увести его редиректом. Остаточный риск — DNS rebinding (TOCTOU), зафиксирован (R3); компании с http-only/LAN-endpoint в v1 не поддерживаются. (4) **GigaChat:** `GigaChatProvider.__init__(..., api_base_url=None)` (приоритет: аргумент → `AI_GIGACHAT_API_BASE_URL` → константа `https://api.giga.chat/v1`; `OAUTH_URL` — по-прежнему константа класса); `GigaChatEmbedding.__init__(..., api_base_url=None)` передаёт его внутрь `GigaChatProvider` (свой контур компании для эмбеддингов). (5) **Политика пространств:** свойство `space` есть у **всех** адаптеров эмбеддингов и равно результату `embedding_space()` (R1): `bge-m3:{dim}` у `CloudRuEmbedding` и `BgeM3OnnxEmbedding` (один индекс), `gigachat-embeddings:{model}:{dim}` у `GigaChatEmbedding`, `openai-embeddings:{model}:{dim}` у `OpenAICompatibleEmbedding`. (6) **Фабрики** (§2.7): `get_llm_provider(model=None, company=None)` — конфигурация из `resolve_llm_config(company)`; `openai_compatible` → `OpenAICompatibleProvider` (аргумент `model` игнорируется); `gigachat` → `GigaChatProvider(..., model=model or cfg.model, api_base_url=cfg.base_url, timeout=min(cfg.timeout,12), retries=2)` (приоритет модели «UI → компания → система»); системный путь без ключа — `StubLLMProvider` как раньше; `company=None` — 1:1 прежнее поведение. `get_embedding_service(company=None)` — `cloudru` → `CloudRuEmbedding`, `gigachat` → `GigaChatEmbedding(..., api_base_url=cfg.base_url)`, `openai_compatible` → `OpenAICompatibleEmbedding`, `onnx` — **только системный путь** (для компании — `AIProviderConfigError` из резолвера); все параметры (ключ/URL/модель/`dim`/таймаут/`batch_size`/`verify_ssl`) — из конфигурации, компанией не редактируются (кроме ключа/URL/модели/провайдера). (7) **Мёртвая фабрика** `embedding_gigachat.get_embedding_service()` **удалена** (R11; внешних импортов не было — проверено grep): единственная точка входа — `ai_checks.adapters.embedding_factory.get_embedding_service()`. (8) **Настройки:** добавлена `AI_COMPANY_AI_ALLOWED_HOSTS` (пусто по умолчанию). **Границы шага:** `services.py` (`company`/`space` в 4 точках — T6), форма/вьюха/права (T7), проба (T8) не менялись; моделей и миграций нет — `makemigrations --check` чист; новых зависимостей нет.

**1.81 (15.12.2026 — T4 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: резолвер конфигурации и сохранение настроек компании; ветка `feat/company-ai-settings` поверх T3 `c08720b`).** (1) **Резолвер** — `ai_checks/domain/ai_settings.py`: `LLMConfig`/`EmbeddingConfig` (frozen dataclasses), `AIProviderConfigError(RuntimeError)`, `resolve_llm_config(company=None)`, `resolve_embedding_config(company=None)`, `get_company_ai_settings(company)`, `save_company_ai_settings(company, *, data, actor)`. Модуль по-прежнему без импортов Django на верхнем уровне (settings/ORM/криптообёртка импортируются лениво внутри функций), `embedding_space()` остаётся чистой; проверка чистоты в `test_embedding_space.py` переведена с подстроки на AST-проверку импортов верхнего уровня. Резолвер не делает сетевых вызовов, не создаёт адаптеров и не логирует секреты. (2) **Правила (§2.6, матрица §2.10):** `company=None`/нет записи → значения `settings` (`source='system'`), 0 запросов к БД; системный LLM читается из `AI_GIGACHAT_*` (провайдер `gigachat`) — как нынешняя фабрика (`AI_LLM_PROVIDER/MODEL/TIMEOUT` не читаются); пустой системный ключ LLM — не ошибка (заглушка адаптера), пустой ключ эмбеддингов — fail-fast адаптера; `*_use_system=True` → системная конфигурация, поля компании игнорируются; `*_use_system=False` → значения компании, пустые `model`/`base_url` → системные дефолты провайдера (`gigachat`: `AI_GIGACHAT_MODEL`/`AI_GIGACHAT_API_BASE_URL`; `cloudru`: `AI_EMBEDDING_MODEL` или `BAAI/bge-m3`, `AI_EMBEDDING_API_BASE_URL`), у `openai_compatible` пустые `base_url`/`model` — ошибка. (3) **Fail-closed компании:** нет/неверный `AI_SECRET_KEY`, не-Fernet/битый токен, пустой ключ, неизвестный провайдер, `onnx` в секции компании → `AIProviderConfigError` **без отката на системный ключ**; текст называет правило/провайдера и не содержит ключей и токенов. `dim` — всегда `settings.AI_EMBEDDING_DIM`; `space` — через `embedding_space()` и для системного пути; `gigachat`-эмбеддинги компании: пустой ключ эмбеддингов → ключ LLM компании, оба пусты → ошибка. `verify_ssl` компанией не управляется (`gigachat` — `AI_GIGACHAT_VERIFY_SSL`, остальные — `AI_EMBEDDING_VERIFY_SSL`), таймауты — системные. (4) **Сохранение** `save_company_ai_settings`: `data` — нормализованный словарь (ключи `llm_*`/`embedding_*`, открытые ключи — `llm_api_key`/`embedding_api_key`, флаги очистки — `llm_clear_key`/`embedding_clear_key`), отсутствие ключа = «поле не менять», непустой ввод ключа шифруется `encrypt_ai_secret`, пустой — «не менять», флаг очистки обнуляет поле и старше введённого ключа; `updated_by` = `actor`; все проверки/шифрование до записи (ошибка без `AI_SECRET_KEY` — запись не меняется), запись одной транзакцией (`update_or_create`). Полноту `openai_compatible` проверяет форма (T7), резолвер при неполной строке закрыт ошибкой. (5) **Тесты** — `ai_checks/tests/test_ai_settings_resolver.py` (54): ветки матрицы §2.10, `company=None` = `settings` 1:1 без БД, `use_system=True` игнорирует поля компании, пустые поля/ключи `openai_compatible`, `space` cloudru/onnx/gigachat/openai_compatible, `dim` из settings, сохранение (шифрование, «не менять», очистка, `updated_by`, отсутствие `AI_SECRET_KEY`), тексты ошибок без секретов, отсутствие сетевых импортов и логов. (6) **Границы:** форма/вьюха/права/шаблон — T7, проба — T8, адаптеры и фабрики (`company`/`space`, OpenAI-совместимые, `net_guard`) — T5, протаскивание `company` в `services.py` — T6; модели и миграции не менялись (`makemigrations --check` — «No changes detected»).

**1.80 (15.12.2026 — T3 плана v2, R1: `embedding_space` на чанках, миграция `ai_checks.0016` с бэкфиллом, фильтр поиска по пространству; ветка `feat/company-ai-settings` от `main` `45ebc80`).** (1) **Каноническая функция** `ai_checks.domain.ai_settings.embedding_space(provider, model, dim)` — модуль чистый, без Django-импортов: `cloudru`/`onnx` с bge-m3 (`bge-m3`, `BAAI/bge-m3`) → `bge-m3:<dim>` (то есть `bge-m3:1024`), `gigachat` → `gigachat-embeddings:<model>:<dim>`, `openai_compatible` → `openai-embeddings:<model>:<dim>` (даже bge-m3 у клиента — отдельное пространство), иначе `<provider>:<model>:<dim>`; T4 добавит в этот модуль датаклассы и резолверы. (2) **Поля:** `InternalChunk.embedding_space` и `ProjectDocumentChunk.embedding_space` — `CharField(max_length=120, blank=True, default='', db_index=True)`; векторы сравнимы только внутри одного пространства. (3) **Миграция** `ai_checks/migrations/0016_chunk_embedding_space.py`: `AddField` × 2 + `RunPython`-бэкфилл с **замороженной в миграции** логикой (импорт прикладного кода запрещён): `InternalChunk` — по `document.embedding_model` (`bge-m3-onnx-v1` / `bge-m3-cloudru:...bge-m3...` → `bge-m3:1024`; `gigachat:<model>:v1` → `gigachat-embeddings:<model>:1024`; пусто/неизвестно → системное пространство на момент миграции из `settings`, по умолчанию `bge-m3:1024`); `ProjectDocumentChunk` — тега модели не было → системное пространство на момент миграции; reverse — `noop`, схема откатывается удалением полей. (4) **Поиск:** `PgVectorBackend.search` и `ProjectChunkVectorBackend.search` при заданном `filters['embedding_space']` добавляют `embedding_space=...`; `visibility_filter` (tenant 8.2) и проектный фильтр не менялись; без фильтра поведение прежнее. (5) **Ограничения:** фильтр применяется после HNSW-сканирования (при многих пространствах выдача может быть неполной); global-источники в системном пространстве не видны компании с другим пространством; при смене пространства нужна переиндексация; на сервере с историческими gigachat-эмбеддингами проектные чанки при бэкфилле получают системный тег — до выкатки сверить `AI_EMBEDDING_PROVIDER`/`AI_EMBEDDING_MODEL`. (6) **Тесты** — `ai_checks/tests/test_embedding_space.py` (30): функция, замороженный маппинг миграции, фильтр обоих бэкендов на PostgreSQL (два пространства и без фильтра), `visibility_filter` без изменений. Проба на отдельной `test_*`-базе: накат → откат до 0015 (колонки удалены, строки чанков целы) → повторный накат с бэкфиллом; dev-база `sod` не использовалась. Детали — §3.2 «InternalChunk», §5.5.

**1.79 (15.12.2026 — T2 плана v2 «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»: модель `CompanyAISettings`, миграция `ai_checks.0015`, админка; ветка `feat/company-ai-settings` от `main` `45ebc80`).** (1) **Модель** `ai_checks.domain.models.CompanyAISettings` (реэкспорт в `ai_checks/models.py`, `__all__`): **одна запись на компанию** — `OneToOneField` на `storage.Company` (`on_delete=CASCADE`, `related_name='ai_settings'`); нет записи — компания работает на системных настройках `AI_*` (решение владельца Q3). (2) **Поля:** `llm_use_system`/`embedding_use_system` (Boolean, default `True` — осознанный возврат к системной конфигурации, сохранённые значения компании при этом остаются в строке); `llm_provider` (CharField(24), choices `gigachat` / `openai_compatible`, default `gigachat`); `embedding_provider` (CharField(24), choices `cloudru` / `gigachat` / `openai_compatible`, default `cloudru`; `onnx` компании не предлагается — системный путь); `llm_model`/`embedding_model` (CharField(100), blank), `llm_base_url`/`embedding_base_url` (CharField(255), blank), `llm_api_key_encrypted`/`embedding_api_key_encrypted` (TextField, blank); `updated_by` (FK User, null, `SET_NULL`, `related_name='company_ai_settings_updates'`), `created_at`/`updated_at`. Обязательность `base_url`/`model`/ключа для `openai_compatible` и правило «пустой ключ эмбеддингов GigaChat → ключ LLM компании» — в валидации формы (T7) и резолвере (T4), не в схеме БД. (3) **Ключи только токенами:** `save()` отклоняет непустое значение поля ключа, не являющееся Fernet-токеном, — `ValidationError` (страховка инварианта «нет открытого ключа» под сервисом сохранения; значение в текст ошибки не попадает); шифрование/расшифровка — `ai_checks/domain/crypto.py` (строгая обёртка над общим `sod_core/secret_box.py`, ключ `settings.AI_SECRET_KEY`, T1). Свойства `llm_key_set`/`embedding_key_set` — «ключ задан/не задан» для UI и админки. (4) **Размерность эмбеддингов в модели не хранится:** всегда `settings.AI_EMBEDDING_DIM` (1024), колонки pgvector зафиксированы; произвольные размерности — вне v1. (5) **Миграция** `ai_checks/0015_companyaisettings` — только `CreateModel`, данные не переносятся; зависимости `('ai_checks','0014_alter_llmcalllog_purpose')`, `('storage','0075_userprofile_demo_expires_at')`, `swappable_dependency(AUTH_USER_MODEL)`. Прогон накат → откат → повторный накат — на отдельной `test_*`-базе; на dev-базу не накатывалась. (6) **Админка** (`ai_checks/admin.py`, внутри гейта `AI_CHECKS_ENABLED`): модель зарегистрирована, поля ключей **исключены из формы** (`exclude`) и не выводятся (образец — write-only секрет ящика в `mail/admin.py`); в списке/форме видны только `llm_key_set`/`embedding_key_set`. Ввод ключей — через страницу «ИИ компании» (T7), где значение шифруется сервисом. (7) **Тесты** — `ai_checks/tests/test_company_ai_settings_model.py` (16): дефолты, перечни провайдеров, уникальность OneToOne, `save()` с открытым ключом → `ValidationError` (и на создании, и на обновлении), с Fernet — ок, `*_key_set`, каскад компании, `SET_NULL` у `updated_by`, реэкспорт. `makemigrations --check --dry-run` — `No changes detected`; `manage.py check` — 0 issues. (8) **Границы шага:** только модель, миграция и админка; резолвер конфигурации, форма/вьюха/шаблон, адаптеры OpenAI-совместимых провайдеров, `embedding_space` на чанках и «Проверить подключение» — шаги T3–T8 плана v2. Детали — §3.2 «Модели ИИ-контура».

**1.76 (13.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: категории замечаний; ветка `feat/remark-categories`, после rebase база — `main` `2af992c`; номер версии поднят с 1.74 при rebase, т.к. 1.74 и 1.75 заняты плановым объёмом).** Дословно: «Категории замечаний: корректное (требует внесения изменений в проектные решения); формальное (требует поправить оформление или дополнить информацию); доп. требование (отсутствует в ТЗ, необходимо выделение часов и согласования объема)». (1) **Модель:** `issues.models.RemarkCategory` (дословные имена владельца) и поле `Issue.category` (`CharField(20)`, `blank=True`, `default=''` — «категория не указана»); миграция `issues.0016_issue_category`, **только файлом**, на dev не накатывалась. Существующие замечания остаются без категории: разложение догадкой исказило бы историю и итоги А/В/С. (2) **Соглашение о блокировании — ПРЕДВАРИТЕЛЬНОЕ, ЖДЁТ ПОДТВЕРЖДЕНИЯ ВЛАДЕЛЬЦА:** формальное — не блокирует; корректное — блокирует; доп. требование — блокирует до согласования объёма работ. Владелец подтвердил состав и смысл категорий; связь «категория → блокирующий признак» выведена исполнителем. Единственная точка истины — одна именованная функция `issues/remark_categories.py::is_blocking_by_category()` над таблицей `CATEGORY_BLOCKING`; таблиц в других модулях нет. (3) **Семантика:** категория **дополняет** флаг `Issue.is_blocking`; `None` от функции (категория не указана/неизвестна) означает «соглашение молчит» — флаг не трогаем. Правило А/В/С, агрегация, формы 9/10, переопределение итога и закрытие замечаний не менялись; контракт спайна не правился. (4) **Сервисы:** `create_issue(..., category='')` (`storage/domain/services/issues.py`) валидирует код и приводит флаг к соглашению (категория сильнее переданного `is_blocking`); `issues/services.py::set_issue_category()` меняет категорию и пересчитывает флаг через `set_issue_blocking()` (журнал `IssueFlagLog`, сброс/сверка переопределения итога); право — `can_change_issue_category()` (автор или ГИП, как у флага). Фильтр реестра `category` (+`none`). (5) **Интерфейс:** бейдж категории и форма смены в карточке замечания (`_card.html`), колонка и фильтр в реестре (`registry.html`), бейдж в «Моих замечаниях», поле в форме создания замечания (`storage/adapters/templates/storage/document_detail.html`); JSON-контракт замечаний расширен полями `category`/`category_label`. Подсказки категорий — дословно (`CATEGORY_HINTS`). (6) **Тесты:** `issues/tests/test_remark_categories.py` (18) — сохранение и видимость трёх категорий, по тесту на каждую категорию (блокирование и итог документа), смена категории меняет блокирующий признак. Прогон `issues waves external_api storage` — 2489 тестов, OK (на момент записи 1.76; после правок по аудиту I-1…I-3 — 2499 тестов, OK); `makemigrations --check` — `No changes detected`. Записка — `_analysis/sod_remark_categories.md`.

**1.77 (14.12.2026 — волна Д-2, документная правка Д-2.8; ветка `docs/recon`; код, миграции и контракт спайна не менялись).** Добавлен §8.8 «Пять тактических навыков — место в архитектуре»: пять навыков тактического ИИ-слоя (`task_completeness_check`, `checklist_draft`, `remark_quality_check`, `rubric_audit`, `lifecycle_gate_recommendation`, состав — MASTER_SPEC_4.0 §7а.7) живут в приложении `ai_checks` и встроены в действующий конвейер проверок 8.4; обращаются к модели только через порт `LLMProvider` (5.3); каждый вызов логируется в `LLMCallLog` (3.2); в SaaS-контуре `checklist_draft` остаётся в `pilot`, т.к. RAG по нормативке (8.6) — on-prem-опция. Тем же движением из ASCII-дерева §2 (комментарий к `workflow.py`) убран недействующий норматив: комментарий теперь «этапы ЖЦ документа» (следствие решения Q1: стадия ЖЦ и внутренний статус разведены). [ред. 1.77 · волна Д-2 · правка Д-2.8]

**1.69 (21.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: переопределение итога — отдельный явный случай; ветка `feat/outcome-override` от `main` `7df6ea6`).** (1) **Правило А/В/С и агрегация не менялись** — решение «оставить переопределение, но оформить» касается только `Document.outcome_override`. (2) **Обязательное обоснование:** пустое/пробельное обоснование отклоняется единым текстом `storage.domain.outcomes.OVERRIDE_JUSTIFICATION_REQUIRED` в сервисе (`apply_outcome_override`), в API (`DocumentWorkflowView`/`DocumentInternalStatusView`, ответ 400) и в форме карточки (JS-обработчик `data-outcome-override-form` не отправляет пустое поле и показывает отказ текстом). (3) **Инвариант БД:** `CheckConstraint document_outcome_override_requires_reason` (миграция `storage.0073`, только файлом) — `outcome_override=True` требует непустого обоснования, автора и времени; плюс `Document.clean()`. (4) **Пометка в карточке:** баннер «Итог переопределён ГИПом: C → B» с кто/когда/обоснованием (`data-role="outcome-override-banner"`); **в реестре** — бейдж `C → B · переопределён` в колонке статуса (`data-role="outcome-override-mark"`), те же данные в тултипе. Данные пометки — `storage.domain.outcomes.outcome_override_info(document)`. (5) **История** остаётся в существующем механизме `ChangeSetEntry('result_override')` (автор, время); повторное переопределение прежнюю историю не теряет, новое блокирующее замечание сбрасывает переопределение (`_clear_outcome_override`). (6) **Тесты:** `storage/tests/test_outcome_override_explicit.py`. Дословная формулировка владельца — §3.2 «Статусы предъявления А/В/С», подраздел «Переопределение итога согласования».
**1.72 (13.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: закрытие замечания через внешний канал запрещено; закрытие обходов аудита `docs/audit/2026-12-15-remarks-stay-with-document.md` M-1…M-5; ветка `feat/remarks-closure-hardening` от `main` `cbd4f8f`).** Дословно второе решение владельца: «Внешний канал (интеграционный шлюз) может сам прислать замечанию статус "закрыто" или "аннулировано". закрытие через него запрещаем.» (1) **Канал.** `storage/domain/services/api_gateway.py::sync_issues` закрывающие статусы `CLOSED`/`CANCELLED` не применяет: элемент отклоняется целиком до любой записи, причина — в `rejected[]` ответа `200` (`reason="closing_forbidden_by_external_channel"`), остальные элементы принимаются (`status="partial"`); вьюха `external_api/views.py::IssueSyncView` только раскладывает конверт, правило — доменное `external_channel_status_rejection()` в `storage/domain/services/issues.py`, вызов сервиса без сборщика отказов падает `ValueError`. Внутри системы закрытие человеком не менялось (`update_issue_status()` + журнал). (2) **M-1/M-2 (админка):** `Issue.status` — `readonly_fields`; у `IssueClosureLogAdmin` `has_add_permission`/`has_change_permission`/`has_delete_permission` = False (штатное «удалить выбранные» шло `QuerySet.delete()` и стирало журнал мимо заглушки экземпляра). (3) **M-3:** `IssueClosureLogQuerySet` отклоняет `update`/`delete`/`bulk_create`/`bulk_update` — образец `waves/domain/presentation_return_models.py`. (4) **M-4:** `delete_issue()` запрещает удалять замечание со строками журнала (`PermissionDenied`, кроме суперпользователя) — вместо удаления аннулирование; каскад при уничтожении замечания/документа целиком (очистка корзины, `QuerySet.delete()`) сохранён и зафиксирован тестом как осознанная граница. (5) **M-5:** новое поле `IssueClosureLog.closed_by_name` (снимок имени, миграция `issues.0014`, только файлом; FK `closed_by` остаётся `SET_NULL`) — `issue_lifecycle_state()` читает подпись из снимка после удаления пользователя, как `Document.outcome_override_by_name` (B-1). (6) **Тесты:** `issues/tests/test_issue_closure_hardening.py` (12), `external_api/tests/test_issue_sync_closure_block.py` (6); на базе `cbd4f8f` новые модули падают (`FAILED (failures=9, errors=5)`), зелёными остаются только контрольные (неизменённые) поведения. Правило А/В/С, агрегация, формы 9/10 и переопределение итога не менялись; контракт спайна не правился.
**1.75 (13.12.2026 — правки по вердикту аудита `docs/audit/2026-12-15-planned-volume.md` (I-1, I-2, тестовые пробелы §3); ветка `feat/planned-volume`, база `76242d6`).** (1) **Права: проверяется роль профиля** (I-1). `managed_section_ids()` возвращает назначения `SectionAssignment` **только** при `profile.role == 'group_leader'`; разработчик, проверяющий, наблюдатель и **ГИП** с назначением на раздел права ввода больше не получают (`frozenset()` до выборки назначений) — как в `permissions.check_write_permission` и в докстроке `waves.domain.services.assign_section_leader` («назначение само по себе прав не даёт»). Прежнее поведение расходилось с докстрокой модуля и с записью «ГИП плана не вводит». (2) **Неаддитивность плана по циклам/этапам названа явно** (I-2): строки циклов и этапов несут `plan_additivity='not_additive'`, разделы и проект — `'additive'`, сводка `plan_volume_report['plan_additivity']` отдаёт это в JSON-API; причина в `reason` каждой строки говорит, что раздел учтён целиком в каждом цикле/этапе, где он есть, и сумма столбца **больше** плана проекта. В шаблоне шапка столбца — «План, ч-ч / по разделам цикла, не суммируется» плюс подпись под таблицей (`data-role="plan-volume-cycles-additivity"` / `-stages-additivity"`). Числа не менялись: делить план разделов по циклам нечем (решения о таком делении нет) — это приближение, а не разбивка, и теперь оно помечено и в API, и в UI. (3) **Остаточная граница append-only названа** (§3.2.4.5, п. «История»): `_base_manager`, сырой SQL (`cursor().execute`, `_raw_delete()`), `flush`/`TRUNCATE … CASCADE` и каскад Django-collector при удалении сущности-владельца триггеры не проходят — та же граница, что у принятого `TaskEstimateChange`. (4) **Тесты:** 29 → 36 (`developer`/ГИП с назначением — отказ; админ с `role='admin'` без суперпользователя — успех; админ чужой компании — отказ; пометка неаддитивности в отчёте, `reason` и на странице). (5) Модели, миграции и контракт спайна не менялись; `main` не тронут; правило А/В/С, формы 9/10, переопределение итога и замечания не тронуты.
**1.74 (13.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: плановый объём в чел-часах вводят руководители разделов; ветка `feat/planned-volume` от `main` `11f41f4`).** Дословно: «объем работ в чел-часах вводят Руководители разделов по результату своей оценки». (1) **Модели** `SectionPlanVolume` / `SectionPlanVolumeChange` (`storage/domain/plan_volume_models.py`, таблицы `storage_section_plan_volume` / `storage_section_plan_volume_change`, миграция `storage.0074_section_plan_volume` — только файлом, на dev не накатывалась): план на пару «проект × раздел», автор и время изменения, прежнее значение и полная append-only история (запреты в модели/QuerySet + триггеры БД). (2) **Права:** план ставит руководитель **своего** раздела (`SectionAssignment`, роль `group_leader`) или админ компании; чужой раздел, чужой проект, разработчик и ГИП получают отказ (`PlanVolumeAccessDenied`) — есть тест на отказ. (3) **Агрегация и отклонение** (`storage/domain/services/plan_volume.py`): суммы плана по проекту/циклу/этапу, факт из `TaskEstimate` по разделу-цели задания, `deviation_hours` считается по разделу и проекту; по циклу/этапу — суммы без отклонения (`comparable=False`, причина названа). (4) **Честные маркеры:** нет плана — `state='no_plan'`, отклонение `None` (не ноль); нет оценок — `no_fact`; оценены не все задания — `partial_fact`/`approximation`; частичный план по проекту — `partial` + `sections_without_plan`. (5) **Панель цикла Ф2.2:** строка `planned_norm_hours_volume` снимается из `not_available`, как только план введён (`plan_deviation['volume']`), пока плана нет — остаётся с причиной. (6) **UI/API:** `/projects/<id>/plan-volumes/` (страница + форма), `/plan-volumes/set/`, `/plan-volumes/api/`; вход — кнопка «План, ч-ч» на вкладке «Задания». (7) **Тесты:** `storage/tests/test_section_plan_volume.py` (29). Детали — §3.2.4.5. Правило А/В/С, формы 9/10, переопределение итога, замечания и контракт спайна не менялись.
 **1.73 (13.12.2026 — правки по аудиту `docs/audit/2026-12-15-remarks-closure-hardening.md` (§3.1, §3.2, §3.3, §4.1); ветка `feat/remarks-closure-fixes` от `main` `9af108b`).** (1) **Админка замечаний больше не удаляет** (§3.1): `IssueAdmin.has_delete_permission → False` (`issues/admin.py`, образец — `IssueClosureLogAdmin`/`WaveAdmin`); «удалить выбранные» шло через `QuerySet.delete()` и уносило журнал `IssueClosureLog` каскадом мимо `IssueClosureLogQuerySet` (M-3) и `delete_issue()` (M-4). (2) **Канал не переоткрывает и не меняет терминальное состояние** (§3.2): новая доменная функция `external_channel_terminal_rejection(current_status, new_status)` (`storage/domain/services/issues.py`) вызывается в `sync_issues()` **до любой записи**; замечание в `CLOSED`/`CANCELLED` не переводится внешними данными ни в открытые статусы, ни в другой закрывающий — элемент отклоняется целиком с причиной `reopening_forbidden_by_external_channel` в `rejected[]` (без сборщика отказов — `ValueError`); прежний элемент без `status` трактовался как `NEW` и обнулял `closed_at`/`closed_by`, отменяя решение человека. Человек по-прежнему переоткрывает из карточки (`update_issue_status()` не менялся, строка журнала сохраняется). (3) **Снимок автора ретроактивен** (§2.3/§3.3): миграция `issues/0015_issueclosurelog_backfill_closed_by_name` — `RunPython` заполняет пустые `closed_by_name` у строк, где автор ещё существует, непустые не перезаписывает; у строк с удалённым пользователем снимок остаётся пустым (граница данных, зафиксирована в `docs/ISSUE_LIFECYCLE.md` §2.4). Миграция — только файлом, на dev не накатывалась. (4) **Остаточная граница append-only описана честно** (§2.4): `_base_manager`, сырой SQL (`cursor().execute`, `_raw_delete()`), `flush`/`TRUNCATE … CASCADE` защиты M-2/M-3 не проходят; триггера БД у журнала нет (в отличие от `TaskEstimateChange`, `storage.0068`) — `docs/ISSUE_LIFECYCLE.md` §2.4. (5) **`external_api/views.py` разгружен** (§4.1, долг №7): страницы управления API-токенами вынесены в `external_api/views_tokens.py` (799 → 596 строк), в `views.py` — реэкспорт, маршруты `ui_urls` не менялись. (6) **Тесты:** `issues/tests/test_issue_closure_hardening.py` (+3, `IssueAdminDeleteForbiddenTests`), `external_api/tests/test_issue_sync_closure_block.py` (+9, `IssueSyncTerminalStateBlockTests`); падение без правки проверено откатом файлов (§1 — `failures=2`, §2 — `failures=5`). Прогон `issues waves external_api storage` — 2418 тестов, OK; `makemigrations --check` — `No changes detected`. Правило А/В/С, агрегация, формы 9/10, переопределение итога, контракт спайна не менялись.
**1.71 (22.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: замечания остаются за документом до снятия/аннулирования человеком; ветка `feat/remarks-stay-with-document` от `main` `44d6106`).** Дословно: «Замечания сохраняются за документом вплоть до их полного снятия/аннулирования человеком, в не зависимости от того, в каком цикле находится документ» (`docs/ISSUE_LIFECYCLE.md`). (1) **Разведка:** владелец замечания — документ (`Issue.document`), а не цикл; закрывающие статусы `CLOSED` («снято») и `CANCELLED` («аннулировано»), `DONE` закрытием не является; автоматического закрытия при смене цикла/возврате/переприёме в коде не было — правило выполнялось де-факто, но не было ни закреплено, ни покрыто тестами. (2) **Журнал закрытия** `issues.IssueClosureLog` (миграция `issues.0013_issueclosurelog`, только файлом): append-only, кто/когда/чем снято и из какого статуса; строка неизменяема; пишется в транзакции смены статуса в `update_issue_status()`. Повторное открытие обнуляет `closed_at`/`closed_by` (прежняя семантика), история остаётся в журнале. (3) **Инвариант в домене** (`storage/domain/services/issues.py`): единственная точка закрытия — `update_issue_status()` (её же использует внешний API `api_gateway.sync_issues`); `document_remarks()` отдаёт все замечания документа независимо от версии и цикла; `issue_lifecycle_state()`/`decorate_issue_lifecycle()`/`current_cycle_label()` дают подписи для карточки. (4) **Видимость:** карточка документа (`DocumentDetailView` + `storage/adapters/templates/storage/document_detail.html`) показывает цикл замечания и состояние закрытия с автором; JSON-контракт замечаний не менялся, новых зависимостей нет. (5) **Тесты:** `issues/tests/test_issue_lifecycle.py` (10), `waves/tests/test_remarks_stay_with_document.py` (6). Правило А/В/С, агрегация, формы 9/10 и переопределение итога не менялись; контракт спайна не правился.
**1.70 (15.12.2026 — правки по вердикту аудита `docs/audit/2026-12-15-outcome-override.md`, B-1…B-6; ветка `feat/outcome-override`).** (1) **B-1:** новое поле `Document.outcome_override_by_name` (снимок имени на момент переопределения), FK `outcome_override_by` остаётся `SET_NULL`; инвариант БД принимает либо живой FK, либо снимок — удаление пользователя больше не ломается и не теряет автора пометки. (2) **B-2:** `Document.clean()` требует обоснование, автора и время — админка и формы дают валидационную ошибку, а не 500. (3) **B-3:** миграция `storage.0073` дополнена `RunPython`-нормализацией существующих строк до `AddConstraint` (полные переопределения получают снимок имени, неполные снимаются; на dev затронуто 0 строк). (4) **B-4:** `DocumentInternalStatusView` проверяет обоснование только для действий, которые действительно применяют переопределение (`approve_internal`, `submit_review`). (5) **B-5:** восстановлен заголовок «Статус» (запись 1.69 была вставлена внутрь строки 1.7). (6) **B-6:** пометка актуализируется — `outcome_override_info()` возвращает `None`, когда открытых блокирующих нет, а `sync_outcome_override()` снимает флаг при снятии последнего блокирующего замечания (`update_issue_status`, `set_issue_blocking`); история остаётся в `ChangeSetEntry('result_override')`. Правило А/В/С и агрегация не менялись.
**1.68 (16.12.2026 — правки по вердикту аудита `docs/audit/2026-12-15-forms-9-10-block.md`; ветка `feat/presentation-statuses-abc` от `main` `4ae7d2c`).** (1) **B-1 — правило распространено на архивный подлинник РВИ.** `_write_change_permission_original()` (`storage/domain/services/change_permissions.py`, вызывается из `approve_change_permission` и `annul_change_permission`) печатал бланк формы 9 в обход гейта: РВИ с документом «В разработке» утверждается штатно (`add_change_permission_document()` состояние документа не проверяет), поэтому в архив организации уходил именно тот документ, который по решению владельца не выпускается. Теперь PDF подлинника строит `_change_permission_original_pdf()`: при непустой причине `change_permission_print_blocked_reason()` в архив записывается тот же лист «Форма 9 (приложение К) не формируется» с причиной (`build_form_not_applicable_pdf`), что отдаёт интерактивный PDF; запись `ChangePermissionStatusLog` дополняется пометкой, что форма не формировалась. Инварианты подлинника не менялись: insert-only, инвентарный номер, sha256, путь файла. Утверждение РВИ с рабочим документом остаётся допустимым осознанно: РВИ — разрешение на будущее изменение, а запрет владельца касается выпуска формы, не существования разрешения; отбивать утверждение значило бы менять домен шире требования (сценарии W4/W5 утверждают такие РВИ в десятках тестов). (2) **B-2 — докстринг приведён к факту:** смешанный комплект больше не назван открытым вопросом — блокируется всё РВИ, как и записано в п. 1.66(1) и 1.66(5). (3) **B-3 — текст причины точен:** `FORM_9_NOT_PRINTED_REASON` больше не утверждает «разрешение на изменение для них не выпускается» (разрешение как раз выпускается) — осталось «форма 9/9а не формируется» с указанием состояния документа. (4) **B-4 — разметка:** лист-отказ печатается с `data-form="none"`, а не `data-form="9"`; потребитель, считающий листы по `data-form`, не примет отказ за настоящую форму. (5) **Тесты** — `storage/tests/test_w4_rvi_print.py`, класс `DevelopmentStatePrintBlockTests` (+6): подлинник утверждения и подлинник аннулирования для «В разработке» не содержат бланка формы 9 (лист с причиной), положительный контроль — для утверждённого документа подлинник остаётся формой 9, разметка листа-отказа, точность текста причины, докстринг смешанного комплекта. Без правки падают ровно 5 из них (проверено прогоном нового файла тестов на коде `HEAD` во временном worktree, `FAILED (failures=5)`). (6) **Прогон:** `manage.py test waves external_api storage --parallel 4 --verbosity=1 --settings=accept_settings` — 2301 тест, OK; `makemigrations --check --dry-run` — `No changes detected`.

**1.67 (16.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: «статусы предъявления А/В/С»; ветка `feat/presentation-statuses-abc` от `main` `4ae7d2c`, коммит кода `1096597`).** (1) **Три финальных статуса документа** — «А — согласовано без замечаний (все замечания к документу сняты или аннулированы); В — согласовано с замечаниями (неблокирующие замечания, не отмеченные флагом "блокирующее"); С — не согласовано/на доработку (имеются блокирующие замечания)». Правило — одна чистая функция `storage.domain.outcomes.document_status(open_issues_count, blocking_issues_count)`; флаг блокирующего замечания — `Issue.is_blocking`, «снято/аннулировано» — отсутствие в `ACTIVE_ISSUE_STATUSES` (`DONE`/`CLOSED` — снятие, `CANCELLED` — аннулирование). `approval_outcome()` остаётся обёрткой, читающей счётчики из аннотаций `annotate_suitability`. (2) **Совместимость с существующими данными — без перезаписи.** Исходы `PresentationOutcome.Outcome` (`accepted`/`accepted_with_remarks`/`rejected`) **не мигрируются**: это ровно те же три финальных исхода, к А/В/С их приводит отображение `waves.domain.presentation_statuses.OUTCOME_TO_STATUS` (свойство `PresentationOutcome.status_abc`). Единственная миграция шага — `waves.0012_increment_annulled_status` (значение `annulled` в `Increment.status`), только файлом, на dev не накатывалась. (3) **Агрегация** до комплекта/раздела/тома — наихудший статус документа внутри: одна чистая функция `storage.domain.outcomes.aggregate_status(statuses)` (`С > В > А`, ранг в `STATUS_RANK`), потребители `documents_status()`, `section_status()`, `increments_status()`. Граница: **пустой набор → `''`** (статуса нет; выбрано минимально — пустой комплект не получает ни А, ни С). (4) **Промежуточные состояния** комплектов/томов — `in_review` «На согласовании» (существующий `Increment.status='presented'`) и `annulled` «Аннулирован»; аннулированные объекты в агрегат не входят и не ухудшают комплект. **Для листов вторых статусов не заведено** — переиспользованы существующие (`sheet_registry_policy`, `Document.state`), как и сказано в решении владельца. (5) **Открытые вопросы** (не ломаются молча): явное переопределение ГИПа `Document.outcome_override` превращает C в B вопреки правилу — это осознанное исключение SPEC 2.0 ред. 3, вопрос владельцу вынесен в `_analysis/sod_presentation_abc.md` §6. (6) **Тесты:** `storage/tests/test_presentation_abc.py` (правило документа, переходы при снятии/аннулировании замечания, агрегация трёх случаев и границ, промежуточные состояния) и `waves/tests/test_presentation_statuses.py` (исход → А/В/С, статус комплекта, агрегация по разделу). Дословная формулировка владельца — §3.2 «Статусы предъявления А/В/С».
**1.64 (16.12.2026 — R20-v2: правила реестра листов уточнены РЕШЕНИЕМ ВЛАДЕЛЬЦА; ветка `feat/r20-sheets-v2` от `main` `a3fb8f0`).** Дословная формулировка владельца — в `storage/domain/services/sheet_registry_policy.py` и в записке `_analysis/sod_r20_sheets_v2.md`: «реестр должен быть свой у каждой версии ранее утверждённого документа, в который вносятся изменения и общий на документ, пока он находится в статусе согласование. Для этапа "В работе" (in progress) ничего вести и заводить форму 10 не надо (также как и форму 9), т.к. это рабочие версии. Второй: обязан ли человек заполнять реестр при загрузке новой версии. Да, с учетом ответа на первый вопрос.» (1) **Три режима реестра** вместо прежнего «общий всегда»: «В работе» (`wip_*`) — реестр не ведётся (`REGISTRY_NONE`); «На согласовании» (`shared`) — общий на документ (`REGISTRY_DOCUMENT`); `approved`/`archived` (ранее утверждён + изменения) — свой у каждой версии (`REGISTRY_VERSION`). Единственный источник — `registry_mode()`; режим считается по состоянию документа. (2) **Модель** `DocumentSheet` (миграция `storage.0072_sheet_registry_modes`): поле `version` (nullable FK, CASCADE) — область строки; общий ключ `(document, number)` заменён двумя частичными (`uniq_document_sheet_number` где `version IS NULL`, `uniq_version_sheet_number` где задан). Миграция данные **не теряет**: строки без версии остаются общим реестром (история согласования), история изменений листов утверждённых документов переносится в реестр версии, `VersionSheetChange` перенаправляется на копии. (3) **Сервисы** `document_sheets`: `require_registry()`, `registry_scope()`, вся работа в области; `create_sheet(..., version=)`, `set_version_sheet_changes()` / `import_affected_sheets()` берут реестр области версии, `_write_total_snapshot()` считает «Всего листов» в области; новые `copy_document_registry_to_version()` (идемпотентно, явное действие человека) и `register_version_sheets()`. (4) **Формы: «В работе» не печатаются.** Форма 10 — `change_table_unavailable_reason()`, страница `documents/<id>/changes-table/` показывает причину вместо пустой таблицы, PDF печатает лист с причиной (`build_form_not_applicable_pdf`); **форма 9 по РВИ печатается как прежде** — гейт «не печатать, если все документы РВИ в «В работе»» был реализован и снят (коммит `dc43e5a`: он ломал принятый контракт печатной формы 9/9а), тестов формы 9 в пакете нет; построчное исключение WIP-документов из печати — открытый вопрос владельцу (записка §5 п.3). (5) **Обязательность заполнения** (`upload_document(..., version_sheets='', require_sheet_registry=False)`, единственный писатель не раздвоен): гейт включён на человеческом пути (`DocumentUploadAjaxView`), правил четыре — «В работе» и первая версия реестра не требуют; «На согласовании» требует непустой общий реестр; ранее утверждённый документ требует состав листов версии. Названные листы попадают в реестр области, **вид изменения не догадывается** (аудит R20 M-3). Системные и почтовые пути флаг не передают — поведение прежнее. (6) UI страницы листов: режим, причина «не ведётся», работа в области версии (`?version=<id>`), кнопка «взять состав из реестра документа». Модели данных — §3.2.4.4. Тесты — `storage/tests/test_r20_sheets_v2.py` (16). Открытые вопросы к владельцу (границы версий) — записка §5.

**1.65 (16.12.2026 — R20-v2: правки по вердикту аудита `docs/audit/2026-12-15-r20-sheets-v2.md`).** (1) **B-1:** состав листов новой версии передаётся из интерфейса — в модалке загрузки появилось поле «Листы этой версии» (`_upload_modal.html`, поле `version_sheets`), `static/js/app.js` отправляет его на `storage:document_upload_ajax`; без него загрузка версии ранее утверждённого документа отклоняется доменом с причиной. (2) **M-1:** миграция `0072` копирует реестр в область версии **только там, где реестр ведётся** — документы `approved`/`archived` и версии-изменения (`version_number > 1`). (3) **M-2:** миграция **обратима** — обратный ход перенаправляет `VersionSheetChange` на строки общего реестра, удаляет копии (или снимает версию у строки без двойника) **до** возврата безусловного ключа `(document, number)`; порядок наката на живой базе всё равно обязателен: сначала `migrate`, потом код, перед накатом — резервная копия. (4) **M-3:** свой реестр выдаётся **только версии-изменению** (`version_registry_applies()`), первая (утверждённая) версия живёт в общем реестре документа; история согласования остаётся видимой — блоком «только чтение» на странице листов и числом «Всего листов» в форме 10, когда реестр версии пуст. (5) **M-5/M-6:** «Всего листов» версии считается в своей области, а правка/удаление строки прямым POST проверяет режим и область реестра. (6) Доки приведены к факту по форме 9 (п. 1.64(4)). Тесты — `storage/tests/test_r20_sheets_v2_verdict.py`.

**1.66 (16.12.2026 — РЕШЕНИЕ ВЛАДЕЛЬЦА: формы 9 и 10 не выпускаются для изменений версий «В разработке»; ветка `feat/presentation-statuses-abc`, от `main` `4ae7d2c`).** Дословно: «документы (формы 9 и 10) не выпускаются для изменений версий "В разработке"». Это **отменяет** прежнее поведение формы 9 (п. 1.64(4) и 1.65(6): гейт формы 9 был снят коммитом `dc43e5a` как ломавший принятый контракт). (1) **Правило и его единственный источник** — `storage/domain/services/sheet_registry_policy.py`: `FORM_9_NOT_PRINTED_REASON` и `change_permission_print_blocked_reason(permission)`, которая возвращает причину, если **хотя бы один** документ РВИ находится в состоянии «В работе» (`registry_mode() == REGISTRY_NONE`, то есть `wip_*`). Построчная фильтрация рабочей версии внутри формы 9 не делается: форма 9 — единый лист на всё РВИ (9а — его продолжение), и строка по рабочей версии попала бы в бланк, для которого разрешение на изменение не выдаётся. (2) **Печать.** HTML `/rvi/<id>/print/` (`ChangePermissionPrintView`): вместо бланка — лист с заголовком «Форма 9 (приложение К) не формируется», обозначением РВИ и причиной; `pages = []`, панель не обещает «Форма 9 (первый лист) / 9а». PDF `/rvi/<id>/print/pdf/` (`ChangePermissionPrintPdfView`): `build_form_not_applicable_pdf(permission, …, title='Форма 9 (приложение К)')` — тот же лист с причиной, что у формы 10. Архивный подлинник РВИ (`ChangePermissionOriginal`) подчиняется тому же правилу — см. п. 1.68(1): до правки по аудиту 2026-12-15 гейт обходился третьим каналом выпуска. Форма 10 не менялась (`change_table_unavailable_reason`): блокировка для «В работе» была введена в R20-v2 и подтверждена тем же решением владельца. (3) **Остальные состояния печатаются как раньше:** «Согласование» (`shared`), ранее утверждённый (`approved`) и `archived` — бланк формы 9/9а и таблица формы 10 без изменений. (4) **Тесты** `storage/tests/test_w4_rvi_print.py`: печатные проверки контракта переведены на ранее утверждённый документ (`_changing_document`), класс `DevelopmentStatePrintBlockTests` (16 тестов) проверяет обе стороны правила в HTML и PDF — отказ для всех четырёх `wip_*` и для смешанного РВИ, печать для `shared`/`approved`/`archived`; тесты не удалялись и не помечены skip/xfail. (5) **Границы шага:** статусы А/В/С предъявления и агрегация по комплектам не затрагивались — это следующий шаг. Смешанный комплект (часть документов утверждена, часть — в работе) — не открытый вопрос, а заданное поведение: блокируется всё РВИ, обоснование в (1); докстринг правила приведён к этому факту правкой по аудиту 2026-12-15 (B-2, п. 1.68(2)).

**1.63 (13.12.2026 — пакет Ф2.1, шаг 4 «R20: листы как сущность»; ветка `feat/r20-sheets` от `main` `125c107`).** (1) **Новые модели** `storage.domain.sheet_models` (миграция `storage.0070_document_sheets`): `DocumentSheet` — реестр листов документа (`document`, `number` 1…9999, `title`, `uniq_document_sheet_number`, `CHECK document_sheet_number_bounds`, индекс `document_sheet_doc_number_idx`) и `VersionSheetChange` — что произошло с листом в версии (`version`, `sheet` PROTECT, `kind` ∈ `changed` / `replaced` / `new` / `annulled`, `uniq_version_sheet_change`). Модели зарегистрированы импортом в конце `storage/domain/models.py` (правило «файл ≤ 800 строк»). (2) **Лист принадлежит документу**, а не проекту/разделу/комплекту: `Document` уже связан с проектом и разделом, комплект (`waves.Increment`) ссылается на версии, а не на листы (риск R-Н2). (3) **Форма 10 берёт графы листов из сущности**: `get_document_change_registration_rows` читает `VersionSheetChange` (номера сжимаются в диапазоны «4–5») и «Всего листов в док.» — из реестра; прочерк по умолчанию убран. Два знака пустоты: «нет данных» — сведения не введены (оговорка при показе, ссылка на реестр), прочерк — данные введены, листов этого вида нет. (4) **Сервис** `storage/domain/services/document_sheets.py`: `create_sheet` / `update_sheet` / `delete_sheet` (запрет удаления листа из истории формы 10), `set_version_sheet_changes` (единственный писатель раскладки: атомарно, лист только из реестра своего документа, один вид на лист), `import_affected_sheets` (явный перенос свободного текста `ChangeSetEntry.affected_sheets` в сущность), `parse_sheet_numbers` / `format_sheet_numbers`. **`upload_document()` не меняется** — автоматики при загрузке версии нет. (5) **UI**: страница `documents/<id>/sheets/` (реестр + раскладка по версиям, `document_sheets`, `document_sheet_action`, `document_version_sheets`), ссылки с карточки формы 10; админка — только чтение. Модели данных — §3.2.4.4. Тесты — `storage/tests/test_r20_document_sheets.py` (29).

**1.62 (13.12.2026 — пакет Ф2.1, шаг 3 «возврат замечаний предъявления в состав работ следующего цикла»; ветка `feat/r8-remarks-return` от `main` `471800e`).** (1) **Новая модель** `waves.domain.presentation_return_models.PresentationRemarkReturn` (миграция `waves.0010`, таблица `waves_presentation_remark_return`): `record` (CASCADE), `issue` (PROTECT), `target_wave` (PROTECT), `basis` (`rejected` / `accepted_with_remarks`), `comment`, `returned_by` (PROTECT), `created_at`; `UniqueConstraint(record, issue, target_wave)` — «повтор не дублирует» на уровне БД. Модель зарегистрирована импортом в конце `waves/domain/models.py` (у приложения нет своего `models.py`). (2) **Основание возврата** — исходы `rejected` и `accepted_with_remarks`; `accepted` возврата не даёт; при смешанном протоколе действует `rejected` (`BASIS_STRENGTH`). В спеке правила нет — решение исполнителя названо в докстринге и в записке `_analysis/sod_r8_remarks.md` §1.1. (3) **«Следующий цикл»** — нового понятия не заведено: единственный существующий порядок это `Wave.number` в проекте (`create_wave`: `max + 1`), `next_cycle(wave)` предлагает ближайший больший номер, человек может указать другой; отказы `SELF_CYCLE_ERROR`/`BACKWARD_CYCLE_ERROR`/`FOREIGN_CYCLE_ERROR`/`NO_NEXT_CYCLE_ERROR`. (4) **Модель `Issue` не меняется** (ТЗ R8): пометка «возвращено» — производное чтение журнала; элемент состава работ на стороне СОД не создаётся (состав работ — приёмная сторона К1, владелец `external_id` — ГИП, §7.2). (5) **Обход записи закрыт на трёх уровнях** (как у исхода): `save()` требует `allow_service_write`, `QuerySet` отклоняет `update`/`delete`/`bulk_create`/`bulk_update`, триггер БД `waves.0010` требует `sod.presentation_remark_return_writer` на `INSERT`, отбивает `UPDATE` и `DELETE` вне удаления протокола. (6) **Сервис** `waves/domain/presentation_returns.py` (единственный писатель `return_remarks`), **вьюхи** `waves/adapters/presentation_return_views.py` (страница журнала, JSON-API журнала, JSON-возврат). Модели данных — §3.2.4.3. Тесты — `waves/tests/test_presentation_remark_return.py` (47).

**1.62 (23.12.2026 — контракт спайна ред. 2.7: К4 и К5 включены одновременно, решение владельца «включить оба сразу»; ветка `feat/spine-enable-k4-k5` от `main` `6c0d67b`).** (1) **Оба pull-маршрута отдают частичный `200`.** `GET /api/v1/projects/{code}/speed/` (`external_api/views_k4.py`) — схема `k4-speed-v1`: конверт §4, `summary` (счётчики, `norm_hours_cycles_with_acceptance`, `norm_hours_per_accepted_cycle`, **новое** `unassigned_cycles` — циклы проекта вне этапа), `cycles[]` только своего этапа, обязательный `not_implemented[]`. `GET /api/v1/projects/{code}/presentations/` (`external_api/views_k5.py`, новый файл; класс вынесен из `views.py`, который уже был у предела 800 строк) — схема `k5-presentations-v1`: строка `presentations[]` — **протокол** (`PresentationRecord`), внутри `increments[]` (исходы по комплектам) и `remarks[]` (`Issue.presentation`), сводка `presentations_total` / `_with_outcome` / `_without_outcome` и счётчики исходов, `unassigned_presentations`, обязательный `not_implemented[]` (`backlog_item_external_ids`, `remark_severity_grading`). Расчёт — доменные снимки `waves/domain/k4_speed.py` и `waves/domain/k5_presentations.py`; вьюхи тонкие. (2) **Порядок проверок на обоих маршрутах** (§4.3 п. 7): проект из токена (чужой → `404`) → обязательный `release_stage_external_id` (`400`) → этап проекта (`404`, §5.1) → снимок. Правила параметра и `404` — один модуль `external_api/stage_param.py`. (3) **Честность ответа:** отсутствующие величины (burn-up, прогноз, отклонение от плана, принятость по заданию) не отдаются ни нулём, ни `null` — только строками `not_implemented[]`; производная без приёмки — `null`; протокол без записанного исхода в `presentations[]` **не** попадает (он виден счётчиком `presentations_without_outcome`) — придумывать исход запрещено. (4) **Статусы А/В/С на проводе** (§4.4, решение владельца от 16.12.2026): `A` | `B` | `C` | `under_review` (`in_review` в СОД) | `annulled`, агрегат — наихудший статус; неизвестное значение — `ValueError`, а не «молча А». (5) **Контракт** — `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.7 (§4.1–§4.6); требование С10 («`501` на весь роут») для К4/К5 снято. Модели и миграции не менялись; правила А/В/С, формы 9/10, переопределение и закрытие замечаний не тронуты.

**1.61 (13.12.2026 — пакет Ф0.3, шаг 1: правки по вердикту аудита; ветка `feat/f03-presentation-protocol`).** Закрыты три MAJOR-находки `docs/audit/2026-12-15-f03-presentation-protocol.md` — обещание «единственный писатель» приведено к факту на уровне БД (миграция `waves.0009`). (1) **`DELETE` исхода больше не проходит молча** (M-1): `BEFORE DELETE` триггер на `waves_presentationoutcome` отбивает удаление с `ERRCODE='check_violation'`; каскад от протокола разрешён узко — `pre_delete` протокола выставляет транзакционную настройку `sod.presentation_record_delete`, `post_delete` снимает её (каскад Django удаляет исходы отдельным `DELETE` и от ручной уборки в БД неотличим), удаление протокола сырым SQL проходит по `pg_trigger_depth() > 1`. `Meta.base_manager_name` намеренно **не** задан: он сломал бы каскад. (2) **Протокол без `external_id` и без строки реестра невозможен** (M-2): `external_id` — `null=False` (`AlterField` в `waves.0009`), `BEFORE INSERT` триггер требует `sod.presentation_record_writer` (его ставит только `PresentationRecord.save()`, то есть только путь с номером, идентификатором и регистрацией в реестре), а `PresentationRecordQuerySet` отклоняет `bulk_create`/`bulk_update`/`update`. (3) **Обработка конфликта исхода реально работает** (M-3): вставка идёт под savepoint, поэтому снятие разрешения выполняется на живой транзакции и `IntegrityError` доходит до `except` неискажённым; снятие вынесено в `presentation_models.reset_permission` — на транзакции, помеченной на откат, пропускается с `logger.warning`, а сбой снятия исходную ошибку не подменяет. Гонка двух `record_outcome` по одному комплекту даёт `ValueError`, а не `TransactionManagementError`. Граница, остающаяся прежней: `psql`-`INSERT`/`DELETE` с вручную выставленной настройкой БД от сервисного неотличим (как у `storage_task_estimate_change`, `0068`).

**1.60 (13.12.2026 — пакет Ф0.3, шаг 1 «протокол предъявления»: модели, писатель исходов, реестр, миграции; ветка `feat/f03-presentation-protocol` от `main` `8cd7c4e`).** (1) **Новые модели** `waves.domain.presentation_models`: `PresentationRecord` (`project` FK CASCADE; `wave` FK PROTECT, `related_name='records'`; `number` + `UniqueConstraint(project, number)`; `external_id` — `pres:{project_code}:{number}`, формат-рекомендация §1.2 контракта спайна; `date`; `participants`; `created_by` PROTECT; `created_at`) и `PresentationOutcome` (`record` FK CASCADE, `related_name='outcomes'`; `increment` FK PROTECT; `outcome` — `accepted`/`accepted_with_remarks`/`rejected` по спеке §7; `comment`; `created_by`/`created_at`; `UniqueConstraint(record, increment)` — один исход на комплект в протоколе). **Модели зарегистрированы импортом в конце `waves/domain/models.py`** — у приложения `waves` нет своего `models.py`, это единственный путь регистрации. (2) **Связи:** `Increment.presentation_record` (SET_NULL — поле обещано спекой §2.2 и докстрингом `Increment`) и `Issue.presentation` (`issues.models`, SET_NULL, `related_name='issues'`): замечание предъявления относится к протоколу, а через `record.wave.release_stage_external_id` — к циклу и этапу выпуска. Своего поля этапа у протокола **нет** намеренно: отнесение живёт на цикле (§5.3, К3), второе поле завело бы вторую правду. (3) **Единственный писатель исходов** — `waves.domain.presentations.record_outcome` (и `apply_outcomes` из спеки §7 как пачка через того же писателя); `present_increments(user, wave, increment_ids, date, participants)` — единственный путь `ready → presented` (протокол + статусы + `Increment.presentation_record` + `IncrementStatusLog` одной транзакцией). (4) **Обход закрыт на трёх уровнях** (дефект аудита К5-A1: страж закрывал только `save()`; `DELETE` исхода и `INSERT` протокола закрыты миграцией `waves.0009` — см. 1.61): `PresentationOutcome.save()` требует `allow_service_write`, `PresentationOutcomeQuerySet` отклоняет `update`/`delete`/`bulk_create`, а триггер БД (миграция `waves.0008`) требует транзакционную настройку `sod.presentation_outcome_writer` — её ставит и снимает только сервис. Протокол неизменяем: `save()` на существующей строке → `ValidationError`, `UPDATE` отбивает триггер. Остающаяся граница зафиксирована: прямой `psql`-`INSERT` с вручную выставленной настройкой БД от сервисного не отличим (та же граница, что у `storage_task_estimate_change`, миграция `0068`). (5) **Идентификатор и реестр:** `external_id` присваивает СОД при создании по формату §1.2, строка `spine_external_id` (`object_type='presentation'`) пишется в той же транзакции (`waves/domain/presentation_registry.py`); номер берётся под блокировкой проекта и **не переиспользуется** — занятость держит история реестра (закрытая строка удалённого протокола остаётся), а `pre_delete` закрывает активную строку на любом пути удаления. (6) **Миграции** `waves.0007` (модели, FK, индексы, ограничения), `waves.0008` (триггеры, обратимы), `issues.0011` (`Issue.presentation`); на dev-базу не накатывались. (7) **К5 остаётся `501`:** маршрут не менялся, меняется **предусловие** — источник (протокол и исходы) в СОД появился, но полевой схемы К5 в контракте нет (ревизия 2.7) и снимок не реализован.
**1.59 (13.12.2026 — К5 «исходы предъявлений»: разведка и вердикт; ветка `feat/k5-presentations` от `main` `0c352cb`).** (1) **Маршрут `GET /api/v1/projects/{code}/presentations/` остаётся `501 not_implemented`** — снятие `501` невозможно не по недоделке, а по отсутствию источника: контракт §1.1 называет источником К5 модели `PresentationRecord` и `Issue`, и **ни одного факта из них получить нельзя**. `PresentationRecord`/`PresentationOutcome` в СОД нет (`MASTER_SPEC_4.0.md` §7 — пакет Ф0.3; блок «Протоколы» карточки цикла — заглушка `waves/adapters/views.py:163`); `Issue` привязано к `Document`/`DocumentVersion` и не имеет FK/M2M на `Wave`/`Increment`/`SpineReleaseStage` (цикл достижим только через M2M `blocked_design_tasks → DesignTask.wave`, то есть через отношение «блокирует», а не принадлежности); статусы `Increment.Status.PRESENTED`/`ACCEPTED`/`ACCEPTED_WITH_REMARKS`/`REJECTED` заведены перечнем Ф0.2, но писателя у них нет (сервисы доводят только `draft → ready`, прямая смена статуса запрещена `Increment.save()`; защита закрывает только `save()` — `QuerySet.update()` и `IncrementStatusLog.objects.create()` её обходят, поэтому блокер держится на отсутствии пакета Ф0.3, а не на модели; правка по аудиту К5-A1), поэтому `IncrementStatusLog` не содержит ни одного исхода и не имеет собственного `external_id` для `presentation.external_id` (§1.2). Dev-база `sod` (чтение): 2 комплекта (`draft`, `ready`), 1 запись журнала (`→ ready`), 6 замечаний вне привязки к этапу — фактов предъявлений 0. (2) **По §2.3/П3/С10 это «источника нет», а не «данных нет»** — значит `501`, а пустой `200` с `presentations: []` (равно как `200` + `meta.not_implemented`) запрещён и отвергнут; тот же довод закрыл К4 в 1.57. Порядок проверок сохранён: проект из токена (чужой → `404`), затем явный `501`; обязательный `release_stage_external_id` на заглушке не читается (§798 против §5.1 — расхождение вынесено в открытые вопросы ревизии 2.7). (3) **Вместо заготовки — сторож:** новый `external_api/tests/test_k5_presentations_blocked.py` (9 содержательных тестов; три вакуумные заготовки §7.1 сняты правкой по аудиту К5-A2) — контракт маршрута (`501`/конверт, без параметра, на неизвестный этап, чужой проект `404`, без scope `403`), С10 в сильной форме (при наличии данных этапа ответ обязан остаться `501`) и три сторожа блокеров, которые покраснеют с указанием шага, когда Ф0.3 приземлит модели/связь; правило §7.1 (версия на факт) закреплено отдельно. Заготовка доменного снимка, как в К4, **сознательно не создавалась**: наполнять её нечем, она была бы мёртвым кодом. (4) Модели и миграции не менялись, контракт спайна не правился, код ГИП-Ассистента не затрагивался (читался только разбор приёмника `parse_k5_snapshot`). Пути закрытия (А — Ф0.3; Б — производный снимок решением владельца) — отчёт аудита `docs/audit/2026-12-15-k5-presentations.md` (§1, §5).
**1.58 (23.12.2026, пакет Ф2.2 R5-часть 2 — аналитическая панель цикла: burn-up по разделам, отклонение от плана, прогноз даты приёмки; ветка `feat/f22-cycle-panel`).** (1) Новый доменный модуль `waves/domain/cycle_panel.py` — §3.2.4.2: `cycle_panel(project, wave_ids=None)` отдаёт `burn_up` (накопительный ряд приёмок по датам в разрезе разделов ПП № 87), `forecast` (экстраполяция темпа с порогом достаточности ≥ 3 принятий и окна ≥ 7 дней), `plan_deviation` (база `Wave.end_date`; состояния `fact` / `forecast` / `insufficient_data` / `no_increments` / `no_plan`) и `not_available` (явные отказы с причиной). (2) **Единица burn-up — принятые комплекты, не нормо-часы:** нормо-часы по разделам невыразимы (оценка привязана к заданию цикла, связей «задание ↔ комплект» и «раздел ↔ нормо-часы» нет) — строка `norm_hours_by_section` в `not_available`. (3) **Отклонения по объёму нет:** планового объёма (нормо-часов) в СОД не хранится ни по циклу, ни по этапу — строка `planned_norm_hours_volume`; план этапа (`SpineReleaseStage.planned_end_date`) базой не выбран (панель проектная) — строка `stage_plan_deviation`. (4) **Правило «журнал → резерв на поле» не скопировано:** `current_increment_statuses` в `storage/domain/services/cycle_speed.py` стала публичной и используется панелью. (5) `cycle_speed_api` дополнен ключами `burn_up` / `forecast` / `plan_deviation` / `not_available` (аддитивно), `not_implemented` сокращён до `['task_level_acceptance']`; вкладка «Циклы» показывает панель (`waves/templates/waves/_cycle_panel.html`, вьюха-адаптер `waves/adapters/tab.py`) и чип отклонения в строке цикла. (6) Модели и миграции не менялись; контракт спайна не правился (К4 остаётся `501`); календарь событий цикла (R7) — отдельный следующий шаг.
**1.57 (23.12.2026, правка по вердикту аудита К4 — `501` на `/speed/` возвращён; ветка `feat/k4-speed`, отчёт `docs/audit/2026-12-15-k4-speed.md`).** (1) `GET /api/v1/projects/{code}/speed/` **снова отдаёт `501 not_implemented`** после проверки проекта (чужой → `404`), как и К5. Это единственное поведение, не ломающее приёмник: `parse_k4` в ГИП разбирает `k4-speed-v1` своим набором полей и частичный конверт принимает как `status=ok` (`burnup=[]`, `norm_hours_*=None`), а `not_implemented[]` в `gip-assistant/backend/src` не читает ни одна строка — панель этапа молча пустая (`:287/:656/:871/:887` контракта, П3). (2) **Честный расчёт не выброшен, а отключён от маршрута:** `waves/domain/k4_speed.py` (`build_speed_snapshot`, `not_implemented_rows`, `SCHEMA_SPEED`) и `cycle_speed(project, wave_ids=...)` остаются внутренним сервисом с прямыми тестами; докстринг модуля фиксирует «готово к включению после ревизии 2.7» и порядок включения (ревизия 2.7 → шаг приёмника → снятие `501`). (3) Тесты: восстановлен контрактный тест С10 `test_speed_returns_501` (`external_api/tests/test_k0_sections_api.py`); в `external_api/tests/test_k4_speed_api.py` — `K4Route*` (`501` на весь роут: без параметра, на неизвестный этап, при наличии данных) и `K4Snapshot*` (сервис напрямую: изоляция этапа, маркеры приближения, `null` вместо нуля, версия на факт). (4) Модели и миграции не менялись; контракт спайна не правился (ревизия 2.7 — решение владельца); полевая схема К4 и правило перехода `501` ↔ частичный `200` — предложение в `_analysis/sod_k4_speed.md`.
**1.56 (23.12.2026, ветка `feat/k4-speed` от `main` `8cf68eb` — маршрут К4 «скорость» поднят на СОД-стороне).** (1) `GET /api/v1/projects/{code}/speed/` отдаёт `200` схемы `k4-speed-v1` вместо `501`: конверт §4, `summary`, `cycles[]` только своего этапа и обязательный `not_implemented[]`. Вьюха `external_api/views_k4.py`, доменный снимок `waves/domain/k4_speed.py`, общие с К3 правила обязательного `release_stage_external_id` и `404` на неизвестный этап — `external_api/stage_param.py`. (2) **Переиспользование, не копия:** фильтр по группировке циклов — `waves.domain.k3_sets.stage_wave_ids`; расчёт — `cycle_speed(project, wave_ids=...)` (необязательный параметр, без него поведение прежнее — §3.2.4.1). (3) **Честность состава:** в ответе нет полей под отсутствующие величины (burn-up, прогноз, отклонение от плана — Ф2.2), они перечислены в `not_implemented[]` с причиной; `norm_hours_per_accepted_cycle` при отсутствии приёмки — `null`, а не `0`. `501` снят, потому что §2.3 определяет его как «источника в СОД нет», а после Ф2.1 шаг 2 это не так. (4) Модели и миграции не менялись; контракт спайна не правился; предложение схемы К4 для ревизии 2.7 — `_analysis/sod_k4_speed.md`. (5) **Остаток К4 (прогноз, burn-up, отклонение от плана) зависит от Ф2.2** — источников нет (ряд burn-up, плановый объём, связь задание↔комплект); R8-часть 2 и R20 остаются открытыми.
**1.55 (23.12.2026, пакет Ф2.1 шаг 2 — скорость цикла из оценок ПРИНЯТЫХ комплектов (К4) и ручное разрешение расхождения оценки со снимком ГИП, ветка `feat/f21-speed`).** (1) Новый доменный модуль `storage/domain/services/cycle_speed.py` — §3.2.4.1: `cycle_speed(project)` (сумма нормо-часов по циклам с принятыми комплектами, число принятых комплектов и заданий, производная «н/ч на принятый цикл»), `speed_payload` для JSON. «Принятость» — статус **комплекта** `accepted` / `accepted_with_remarks` по правилу §5.8.1 п. 9 (`IncrementStatusLog` → резерв на поле `Increment.status`); набор статусов совпадает с `k3_sets.ACCEPTED_STATUSES` (закреплено тестом). Черновик/готовый/предъявленный/отклонённый комплект в скорость не входят. (2) **Ручное управление расхождением (решение владельца):** снимок ГИП локальную оценку не перетирает никогда; `accept_gip_estimate` (принять ГИП) и `keep_local_estimate` (оставить своё) — явные действия человека с записью в append-only историю (`kind='gip_accepted'` / `gip_rejected'`: кто, когда, что было/стало, почему). Автоматики нет. (3) Миграция `storage.0069_task_estimate_gip_decision` — поля решения на `storage_task_estimate` (`gip_decision`, `gip_decision_gip_value`, `gip_decision_by`, `gip_decision_at`, `gip_decision_comment`); пометка снимается новым снимком К1 или новой локальной правкой значения. Неразрешённое расхождение — производный факт `has_open_discrepancy` + счётчики `discrepancy_counts` / `discrepancy_counts_by_cycle`. (4) API/UI: `GET projects/<id>/speed/api/` (`cycle_speed_api`), `POST projects/<id>/tasks/<task_id>/estimate/gip/` (`task_estimate_gip_decision`), блок `discrepancy_counts` в `estimates/api`, сводка скорости и пометки на вкладках «Циклы» и «Задания». (5) **Остаток К4 (прогноз, отклонение от плана) не реализован** — R8-часть 2 и R20 открыты, эндпоинт К4 контракта остаётся `501` (П3); контракт спайна не правился.

 — B-1, I-1…I-7, S-1, S-5, ветка `feat/f21-estimates`, код — `d1cce10`).** Отчёт аудита — `docs/audit/2026-12-15-f21-estimates.md` (CHANGES REQUIRED). (1) **Миграция `storage.0068_task_estimate_append_only_bounds`** (обратимая) — верхняя граница оценки в БД: снят `task_estimate_norm_hours_positive`, поставлены `task_estimate_norm_hours_range` (`norm_hours` в `0.01…99999.99`), `task_estimate_previous_range` и `task_estimate_gip_range` (то же для `previous_norm_hours` / `gip_norm_hours`, `NULL` разрешён, у снимка ГИП нижняя граница `0`); границы берутся из констант модели `NORM_HOURS_MIN` / `NORM_HOURS_MAX` — один источник для сервиса, модели и миграции. (2) **Append-only истории стало свойством БД:** триггеры `task_estimate_change_no_update` / `task_estimate_change_no_delete` (функция `storage_task_estimate_change_append_only`) плюс запреты в `save()`/`delete()` модели и в `QuerySet`; `TaskEstimateChange.estimate` — `PROTECT` вместо `CASCADE`. Строка истории различает `kind` (`value` / `binding` / `gip_snapshot`) и `actor_kind` (`user` / `system_k1`), хранит «было/стало» по привязке и снимку ГИП. (3) **B-1:** `set_estimate` различает «ключ не передан» (`UNSET_BINDING` — привязка и снимок ГИП сохраняются), «передан пустой» (явное открепление, отдельная запись `kind='binding'`) и «передан непустой»; правка значения больше не может молча уничтожить привязку к К1. (4) **Новые имена агрегатов:** `norm_hours_totals_by_cycle` → `norm_hours_totals_by_cycle_all` (сырая сумма по циклу) и `norm_hours_totals_by_cycle_accepted` (циклы в `Wave.Status.CLOSED` — вход в скорость цикла К4); в API — `total_norm_hours_project` / `total_norm_hours_filtered` и `totals_by_cycle_all` / `totals_by_cycle_accepted`. (5) **Хук `sync_gip_snapshots`** в пути переприёма К1 (`spine_backlog.apply_backlog`): обновляет снимок оценки ГИП у привязанных оценок и пишет историю `kind='gip_snapshot'`, локальное значение не затирает. (6) **API истории оценок:** `GET /projects/<id>/tasks/<task_id>/estimate/history/`. (7) Привязку к элементу состава работ можно задать в форме вкладки «Задания» (`backlog_choices`). Детали — §3.2.4. Тесты — 1972, OK (+25). Контракт спайна и модель приёма К1 не менялись; расчёт скорости цикла (К4) по-прежнему следующий шаг.

**1.53 (23.12.2026, пакет Ф2.1 шаг 1 — R4: оценки заданий в нормо-часах и фильтр «по циклам», ветка `feat/f21-estimates`).** В СОД появилась **сущность оценки задания в нормо-часах** — до шага оценки жили только в принятом конверте К1 (`SpineBacklogItem.estimate_norm_hours`, миррор присланного ГИП), а у задания СОД своей оценки не было. (1) Новые модели `TaskEstimate` и `TaskEstimateChange` (`storage/domain/estimate_models.py`, таблицы `storage_task_estimate` / `storage_task_estimate_change`, миграция `storage.0067_task_estimate`) — §3.2.4: текущая оценка на задание, автор правки, **прежнее значение** (`previous_norm_hours`) и снимок оценки ГИП (`gip_norm_hours`) на строке, полная история изменений — отдельной append-only таблицей. (2) Привязка к ГИП — **через `external_id` элемента состава работ** (`backlog_external_id`), без FK на `spine_backlog_item`: состав работ К1 — миррор присланного, контракт спайна не менялся (модель приёма К1 не тронута ни на строку). (3) Правила и права — в `storage/domain/services/task_estimates.py` (`parse_norm_hours`, `set_estimate`, `estimates_for_project`, `norm_hours_totals_by_cycle`), отбор по циклам — в `storage/domain/services/task_cycle_filter.py`; вьюхи `storage/adapters/views/task_estimates.py` только переводят исключения в ответы. Меняет оценки **ГИП проекта или администратор компании** (`can_manage_project_participants`); остальные участники видят значение и автора, но не правят. (4) API: `GET|POST /projects/<id>/estimates/api/`, `GET /projects/<id>/tasks/api/?cycle=`, форма `POST /projects/<id>/tasks/<task_id>/estimate/`; интерфейс — фильтр «Цикл» и колонка «Нормо-часы» на вкладке «Задания». **Расчёт скорости цикла (К4) в этом шаге не делается** — только данные для него (`norm_hours_totals_by_cycle`). Модели `Document`, `Issue`, `SpineBacklogItem` не менялись; контракт спайна не правился.

**1.52 (23.12.2026, правки по вердикту аудита пакета Э5 — B2, I4, I5, ветка `feat/k1-backlog-sync`).** (1) **B2 — предел `formulation` приведён к отправителю: 500 → 1000.** Правда о составе работ — ГИП (§1.1), его API и модель дают `max_length=1000` (`application/dto/spine.py::BacklogItemCreate`, `adapters/db/models/backlog_item.py`), поэтому формулировка 501–1000 символов — **легальные** данные источника истины; приёмник с пределом 500 отклонял бы их всегда (`payload_rejected` по элементу), а отправитель отклонённые элементы не переотправляет. Изменены константа `FORMULATION_MAX_LENGTH` (`storage/domain/services/spine_backlog.py`), поле модели `SpineBacklogItem.formulation` (`storage/domain/spine_models.py`) и миграция `storage.0066_spine_backlog_formulation_1000` (`AlterField`, только расширение — данные не переписываются). Закрепление числа в контракте — ревизия 2.7. (2) **I4 — у критерия DoD свой предел.** `DOD_CRITERION_MAX_LENGTH = 1000` вместо переиспользования `FORMULATION_MAX_LENGTH`: правка одного предела больше не меняет молча смысл другого; причина отказа называет позицию — `dod_criteria[<n>]`. У отправителя длина критерия не ограничена (`JSONB list[str]`), поэтому предел критерия вместе с формой `rejected[]` выносятся на ревизию 2.7. (3) **I5 — дубль `external_id` внутри пакета отклоняется.** Правило приёмника: побеждает **первое** вхождение по порядку `items[]`, каждое следующее уходит в `rejected[]` с `reason="idempotency_conflict"` и `index` первого вхождения; проверка идёт после формы элемента и **до** сверки разделов (личность элемента от состава проекта не зависит), поэтому результат не зависит от порядка записи и не ломает идемпотентность: повтор пакета даёт тот же `rejected[]`, одна строка и одна активная версия в реестре. Тесты — `external_api/tests/test_k1_backlog_sync_api.py` (28 вместо 22: пределы 1000/1001 для `formulation` и критерия DoD, дубль в пакете и стабильность повтора). Прогон `waves external_api storage --parallel 4` — 1919 тестов, OK; `makemigrations --check` — «No changes detected». Контракт **не правился**; вопросы ревизии 2.7 — записка `_analysis/sod_k1_backlog.md`.

**1.51 (23.12.2026, пакет Э5 «К1 вниз» — §1.1, §3.5, §7.2, §13 контракта спайна ред. 2.6, ветка `feat/k1-backlog-sync`).** В СОД появился **приём состава работ и оценок нормо-часов** от ГИП. До пакета моделей состава работ в СОД не было вовсе (ни `BacklogItem`, ни `WorkItem`, ни `Estimate`), поэтому это новый приём с новым хранилищем, а не маршрут поверх существующей модели. (1) Новая модель `SpineBacklogItem` (`storage/domain/spine_models.py`; таблица `spine_backlog_item`, миграция `storage.0065_spine_backlog_item`) — приёмник конверта: связь с проектом, `external_id` ГИП (уникальность `(project, external_id)`), `section_code` К0-a (§3.5), `formulation`, `estimate_norm_hours` (`Decimal(10,2)` — нормо-часы не float), `priority` (1–5), `order_index`, `state`, необязательный `implementation_plan` (JSON) и реквизит размещения `release_stage_external_id`. FK на `Section` и на `spine_release_stage` **не заводятся**: архивный раздел (§3.5) обязан принимать факт, а этап приходит отдельным потоком К2 и порядок «К2 раньше К1» контрактом не гарантирован. (2) Маршрут `POST /api/v1/projects/{code}/backlog/sync/` — схема `k1-backlog-v1`, отдельный write-scope `backlog:sync` (утверждён В12), вьюха `external_api/views_backlog.py` (отдельный модуль: `views.py` уже за пределом 800 строк), сервис `storage/domain/services/spine_backlog.py`. (3) Приём **поэлементный** (§3.5, §13): неизвестный `section_code` отклоняет **один элемент** (`rejected[]`, `reason="unknown_section_code"`), а не конверт; то же для формы элемента и конфликтов реестра (выбор приёмника — вопрос в записке `_analysis/sod_k1_backlog.md`). Архивный код принимается с замечанием `archived_section_code`. (4) Идемпотентность по `external_id` ГИП: тот же факт → `duplicates++` без записи; новый факт → новая версия в реестре `spine_external_id` (`object_type="backlog_item"`, `source="assistant"`), прежняя строка закрывается; откат к виденному факту — `rejected[]` с `version_rollback`. Строка хранилища и регистрация версии пишутся **в одной транзакции** (§7.2), запись каждого элемента — свой savepoint, поэтому отказ одного элемента не отменяет остальные. (5) П3 соблюдён: `items: []` → `422 payload_rejected` с `details.reason="empty_items"`, пустой успешный ответ не отдаётся. Тесты — `external_api/tests/test_k1_backlog_sync_api.py` (22). Контракт **не правился**; открытые вопросы — записка `_analysis/sod_k1_backlog.md` (untracked).

**1.21 (10.12.2026, пакет Ф0.1 «Каркас цикла», ветка `f01-cycle-frame`):** контур циклов — новое приложение `waves/` (модель `Wave` с обязательной целью, датами и статусной машиной `planned → in_progress → review → closed`; журнал `WaveStatusLog`; сервисы в `waves/domain/services.py` — единственная точка переходов и прав); связь задания с циклом `DesignTask.wave` (FK `waves.Wave`, `SET_NULL`); роль «Руководитель группы» `group_leader` в `UserProfile.role` (канон спеки 4.0 — **10** штатных ролей, `group_leader` — десятая в нём; на момент 1.21 в коде было 11 значений из-за остававшегося `pdo` — роль удалена в 1.22, §3.2 `UserProfile.role`); модель `SectionAssignment` (проект × раздел, один руководитель на раздел, `is_gap` — «ГАП» только для АР); вкладка проекта «Циклы» (`?tab=cycles`) и поле «Цикл» в карточке задания. Миграции: `waves.0001_initial`, `storage.0054_designtask_wave_sectionassignment`. Модели `Document` и `Issue` не менялись.

**1.21.1. Руководитель группы (ТЗ 4.0, R22; решение владельца).** Роль назначается со стороны каждой дисциплины проектирования и участвует в: (1) **выдаче замечаний**; (2) **подготовке человеко-часов по своей группе/дисциплине**; (3) **согласовании заданий смежникам**. В Ф0.1 поставлены модель роли и проектное назначение на раздел: `SectionAssignment` (пара проект × раздел) и хелпер `is_section_leader`; права записи `group_leader` действуют только в назначенных разделах (WIP), чтение — в проектах, где пользователь участник. Интерфейсы обязанностей — **позже**: выдача замечаний и приёмка работ по разделу, задания своего раздела — Ф0.2 (R22-часть 2); согласование заданий смежникам и человеко-часы — после Ф0 (Ф2.1, оценки в нормо-часах). Пустых заглушек в коде нет: обязанности появятся вместе с пакетами, где они реализуются.

**1.21.2 (10.12.2026, правки по вердикту приёмочного аудита Ф0.1 — CHANGES REQUIRED).** Удаление цикла не из `planned` закрыто на всех путях: `Wave.delete()`, `WaveQuerySet.delete()` (массовое действие админки `delete_selected`) и сигнал `pre_delete` (каскад от `Project.delete()`); в админке удаление цикла, как и журнала `WaveStatusLog`, выключено (`has_delete_permission → False`, `delete_selected` убран из действий). `is_section_leader` учитывает роль профиля `group_leader` **вместе** с назначением на раздел — хелпер и `check_write_permission` больше не расходятся. Нумерация циклов выдаётся под `select_for_update` строки проекта, конфликт номера даёт `ValueError` с понятным текстом вместо `IntegrityError`. Поле `DesignTask.wave` в админке только для чтения — привязка цикла только сервисом `assign_task`. Уточнены докстринги: пересечение дат считается по замкнутым интервалам (общий день — пересечение); миграция `storage.0054` — 11 значений ролей в коде при каноне спеки 10 (`pdo` подлежит удалению). Отчёт аудита — `docs/audit/2026-12-10-f01-cycle-frame.md`.

**1.22 (10.12.2026, ветка `refactor/remove-pdo`): роль `pdo` удалена.** `UserProfile.ROLE_CHOICES` — ровно **10** значений (миграция `storage.0055_alter_userprofile_role`, AlterField label-only; пользователей с `role='pdo'` в базе не было — проверено перед правкой). Права почтового контура сведены к `MAIL_OPERATOR_ROLES` = gip/manager/admin (константа переименована из `MAIL_PDO_ROLES`, 10 использований); узкий предикат чтения документов «только письма своей компании» (В6) удалён из `check_read_permission`/`get_readable_documents`. UI: «Дашборд ПДО» → «Дашборд почты», тексты отказов — «право оператора почты: ГИП, руководитель, администратор». Пояснение «10 в спеке против 11 в коде» в §3.2 снято: спека и код совпадают.

**1.48 (21.12.2026, пакет К3-6 «`external_id` комплекта» — §1.2, §4, §7.1, §7.2 контракта спайна ред. 2.6, ветка `feat/contract-2.6-increment-ids`).** Пакет снимает живой блокер К3: поле `Increment.external_id` (`waves/domain/models.py`) никем не заполнялось — `create_increment` его не передавал, админка комплектов только читает, — поэтому в снимке К3 у каждого комплекта было `external_id: null`, а приёмник отклоняет **весь** снимок этапа, если строка пустая (§4). Что сделано: (1) идентификатор присваивает СОД — сторона-источник (§1.2), формат-рекомендация §1.2 дословно: `inc:{project_code}:{number}` (функция `increment_external_id()` в `waves/domain/models.py`); (2) инвариант модели: `Increment.save()` при вставке заполняет пустое значение, то есть комплект без идентификатора невозможен и на путях мимо сервиса; (3) `create_increment` пишет строку реестра `spine_external_id` (`object_type="increment"`, `source="sod"`, `object_id` = PK комплекта) **в той же транзакции** — отказ реестра откатывает и комплект (модуль `waves/domain/increment_registry.py`: `external_id_taken`, `increment_fact`, `register_increment`; факт — личность комплекта, версия по §7.1); (4) миграция данных `waves.0005_increment_external_id_backfill` дозаполняет существующие комплекты и вносит их в реестр (схема БД не меняется — `makemigrations --check` чист); (5) следствие по нумерации: `_allocate_increment_number` **пропускает номера, уже занятые строкой реестра**, потому что удалённый черновик иначе отдал бы тот же `external_id` другому объекту, а §1.2 запрещает переиспользование и §7.2 — перевешивание строки. Модель `Increment` по составу полей не менялась: `external_id` (`CharField(100)`, nullable) был заведён миграцией `waves.0002`. Поведение снимка К3 не изменилось (реестр → денормализация, `waves/domain/k3_sets.py`), изменилось **содержимое**: строки больше не пустые. Формат, §7.2-ограничения и тесты — в записи `docs/PROGRESS.md` 21.12.2026.

**1.50 (12.12.2026, пакет К3-4 «третье значение `section_state`» — §5.8.1 контракта спайна, дополнение 2.6 № 2, ветка `feat/k3-4-missing-state`).** Снимок К3 перестаёт подставлять `archived` разделу, которого в проекте уже нет: `section_state` в `section_coverage[]` стал **трёхзначным** — `active` | `archived` | `missing` (`missing` — код объявлен в `section_scope`, но раздела с таким кодом нет в актуальном составе проекта). Правка в `waves/domain/k3_sets.py` (`section_coverage()`): вместо `sections.get(key, {}).get('state', Section.STATE_ARCHIVED)` — `section['state'] if section else SECTION_STATE_MISSING`, константа `SECTION_STATE_MISSING = 'missing'` живёт в доменном модуле, потому что это **наблюдение снимка**, а не состояние в БД (`Section.state` знает только `active`/`archived`; миграций нет — покрытие не хранится, §5.8.1 п. 5). Дрейф «область vs состав» перестаёт быть бесшумным: при непустом перечне отсутствующих кодов пишется **один** WARNING на снимок с кодом раздела и проектом. Арифметика (`has_gap` ⇔ `increments_count == 0`, `waves_count`, `increments_count`, `accepted_count`, `uncovered_sections` ≡ множество `has_gap`) и порядок строк (`_ORDER_MISSING` — исчезнувший раздел в конец) не менялись. Тесты — `external_api/tests/test_k3_coverage_api.py`, класс `CoverageMissingStateTests` (4: `missing` + WARNING с кодом и проектом, строка в конце и прежний `has_gap`, различимость архива и отсутствия, одна запись лога на снимок при двух исчезнувших разделах); без правки кода 3 из 4 падают. ГИП-сторона симметрична (литерал `missing` распознан как первоклассное состояние), её код в этом репозитории не правился. Запись — `docs/PROGRESS.md` 12.12.2026.

**1.49 (21.12.2026, правка по вердикту аудита R1+R6 — MAJOR K-1 «инвариант `external_id` комплекта держался только на пути через сервис»).** Закрыты оба дефекта одного класса: (а) комплект, заведённый в обход `create_increment` (скрипт, фикстура, импорт), получал идентификатор в `Increment.save()`, но строку реестра `spine_external_id` не писал — реестр §7.2 расходился с фактом; (б) после физического удаления комплекта его номер и `external_id` доставались новому объекту, хотя §1.2 запрещает переиспользование. Механизм — **на уровне модели и данных, а не сервиса**: (1) новая таблица `waves.IncrementNumberSequence` (поле `last_number`, одна строка на проект) — монотонный счётчик выданных номеров; `Increment.save()` поднимает его на **любой** вставке, удаление комплекта счётчик не откатывает, поэтому номер не освобождается ни при каком пути удаления; (2) `Increment.save()` при вставке вызывает `claim_increment_identity()` (`waves/domain/increment_registry.py`): сначала занимает номер в счётчике, затем пишет строку реестра `spine_external_id`; отказ реестра (§7.2 — перевешивание, конфликт версии) при вставке в обход сервиса не роняющий, а диагностируется WARNING-ом, потому что данные уже существуют; (3) `delete_draft_increment` **закрывает** активную строку реестра (`is_active=False`, `superseded_at`), а не оставляет её активной (K-3): история версий факта §7.2 не показывает удалённый объект живым, а занятость номера сохраняется. Выдача номера сервисом (`_allocate_increment_number`) считается как `max(счётчик, max(number)) + 1` с прежним пропуском номеров, занятых реестром; пропуски номеров штатны. Миграция данных `waves.0006_increment_number_sequence` (схема + данные) поднимает счётчики по истории — по живым комплектам и по строкам реестра (единственный след физически удалённых), с отчётом чисел «до/после» в логе и обратимым обратным ходом. Миграция `waves.0005` уточнена по обратимости (удаляются только активные строки своей версии факта) и отчитывается числами. Тесты: `waves/tests/test_increment_external_id.py` — создание в обход сервиса оставляет строку реестра; после удаления такого комплекта номер и идентификатор не повторяются; удаление закрывает строку реестра.

**1.47 (21.12.2026, пакет С13 «Отчёт о покрытии разделов» — §5.8 и §5.8.1 контракта спайна, ветка `feat/k3-coverage`).** Второй шаг пакета К3: в конверт снимка К3 добавлены пять обязательных полей — `coverage_applied` (bool), `section_scope` (эхо нормализованной области либо `null`), `section_coverage[]` (`code`, `section_state`, `waves_count`, `increments_count`, `accepted_count`, `has_gap`; `null` при `coverage_applied=false`), `uncovered_sections[]` (ровно коды с `has_gap=true`) и `out_of_scope_waves` (int). Считается запросом из `Wave` + `Section` + `Increment`/`IncrementStatusLog` — таблицы и миграции не заводились (§5.8.1 п. 5); покрытие входит в канонический JSON факта, поэтому смена области меняет `payload_version` снимка (§5.8.1 п. 3). Правило OR §5.3.1 учтено на двух уровнях: цикл и комплект засчитываются в каждый свой раздел, сумма строк может превышать итог этапа (§5.8.1 п. 2). Нормализация кодов — общая `section_code_key` из `release_stage_grouping.py`, второй копии нет (требование i-1 аудита С5). Спеку не правил; открытые вопросы к контракту — worklog `_analysis/sod_k3_coverage.md`.

**1.46 (21.12.2026, пакет К3-1 «Комплекты этапа» — §4, §5.1, §5.6 контракта спайна, ветка `feat/k3-coverage`).** Первый шаг пакета К3: pull-маршрут `GET /api/v1/projects/{code}/increments/` (схема `k3-sets-v1`, обязательный query-параметр `release_stage_external_id`, scope `tasks:read`), доменный снимок `waves/domain/k3_sets.py` и 24 контрактных теста. Способ аутентификации, изоляции компании и коды ответов — те же, что у остальных pull-маршрутов (`401/403`, чужой проект и чужой этап неотличимы от несуществующего — `404`, пустая выборка — `200` с `increments: []`, §2.3). `external_id` комплекта читается из реестра `spine_external_id` (§7.2), поле `Increment.external_id` остаётся денормализацией и работает только при пустом реестре. Блок покрытия разделов (§5.8, пакет С13) в этом шаге **не считается**: `coverage_applied`/`section_coverage`/`uncovered_sections`/`out_of_scope_waves` — следующий коммит пакета. Спеку в этом шаге не правил.

**1.45 (20.12.2026, правки по вердикту приёмочного аудита пакета С5 — CHANGES REQUIRED, ветка `feat/c5-wave-grouping`).** Отчёт аудита — `docs/audit/2026-12-15-c5-wave-grouping.md`: BLOCKER нет, 2 MAJOR (M-1, M-2), 8 MINOR, 4 INFO. Контракт `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5 **не правился**: правки закрывают расхождение кода с §5.4 и тестовые пробелы, а не меняют требования. Модели не менялись: признака `auto`/`manual` нет (решение владельца В2).

1. **M-1 — диагностика «рамка изменена после группировки» (§5.4, строка «Смена границ (даты)»).** Приём снимает прежние `planned_start_date`/`planned_end_date` записи этапа **до** её перезаписи (`storage/domain/services/spine_release_stage_record.apply_record` — модуль выделен из `spine_release_stages.py` по правилу «файл ≤ 800 строк», возвращает `(start, end)` до записи) и передаёт их в `group_waves(previous_frame=…)`. Если даты изменились и к этапу уже отнесены циклы (`release_stage_external_id=external_id`), `WaveGroupingResult.warnings` получает `release_stage_frame_changed` → `details.warnings[]` ответа приёма и WARNING в лог. Переотнесения при этом нет — §5.4 его запрещает; видно **расхождение** «границы новые, циклы по старым». Ветка `cancelled` замечания не даёт: циклы отвязываются, сгруппированного не остаётся. Тесты: маршрут К2 `test_changed_frame_after_grouping_warns`; домен `GroupingFrameChangeTest` (5 тестов: изменение при привязанных циклах, та же рамка, первый приём, изменение без привязанных циклов, `closed`).
2. **M-2 — атомарность шагов 5 и 6 покрыта закоммиченным тестом.** `external_api/tests/test_k2_release_stage_grouping_api.py`, класс `ReleaseStageGroupingAtomicityTests`: подмена `storage.domain.services.spine_release_stages.register_external_id` → `ExternalIdConflict` (`409 idempotency_conflict`) и `ExternalIdVersionRollback` (`422 version_rollback`); в обоих случаях цикл в рамке остаётся `release_stage_external_id is None`, `assertNoWrite()` проходит. Инвариант «отказ реестра откатывает привязки вместе с этапом» защищён прогоном, а не только чтением кода.
3. **i-3 — обратимость `waves.0004` доказана только тем, что доказано (формулировка уточнена пакетом «известные дыры», пункт С5-3).** Миграция локальна и **обратима по операциям**: прямой ход — `AddField` (`release_stage_external_id`) + `AddIndex` (`wave_release_stage_idx`), обратный — `RemoveIndex` + `RemoveField`; применяется на чистой тестовой БД, `makemigrations --check` — «No changes detected». Прогон цикла `upgrade → --check → downgrade → upgrade` на dev-базе `sod` **не выполнялся**: правило «деструктивные операции с БД» (`AGENTS.md`) dev-базу не трогает, а обратный ход `migrate waves 0003` удаляет столбец вместе с данными привязок, то есть для dev-данных деструктивен. Прежнее утверждение «проверена циклом на dev-базе» снято как недоказанное, а не подтверждено.
4. **m-3, m-4, m-5 — диагностика не шире и не уже обещанного.** `skipped_assigned` считает **оба** вида пропуска (циклы рамки с непустой привязкой плюс ручные `attach`, не заполнившиеся из-за занятой привязки, без двойного счёта) — докстринг приведён к реализации. Уточнение (MINOR-пакет, п. 5): счётчик считает только то, что этапом действительно рассматривалось, — циклы рамки сужаются областью, а ручные `attach` областью **не** сужаются (§5.3.1 — решение лида приоритетнее области, поведение не менялось), но их циклы, все разделы которых вне области, в пропуски не входят и учитываются отдельным счётчиком `manual_out_of_scope` (учёт «вне области», §5.8.1 п. 8; цикл без разделов «вне области» не считается). `_bind_waves` сверяет `rowcount` `update()`: расхождение с числом запрошенных PK уходит в журнал, а возвращаются PK, к которым привязка **применена** (докстринг исправлен). При `cancelled` непустое `LeadDecision` по-прежнему не применяется (§5.4), но больше не теряется молча: замечание `release_stage_decision_ignored` в результате и WARNING в логе.
5. **m-9 — зависимости миграции `waves.0004`.** Оставлена только `('waves', '0003_seed_dod_template')`: `('storage', '0064_spine_release_stage_call')` и `swappable_dependency(AUTH_USER_MODEL)` для локального DDL (поле + частичный индекс, FK на пользователя не вводится) не нужны, а жёсткая связь тянула контур циклов за каждой миграцией спайна. Причина записана в докстроку миграции.
6. **Тесты и прогон.** `waves/tests/test_release_stage_grouping.py` — **29** на момент пакета (+8: `GroupingFrameChangeTest`, m-5, m-8 (а) «цикл без комплектов при области», (б) «при `cancelled` свободный цикл рамки остаётся `None`»); после правки С5-1 — **30** (текущее число), `external_api/tests/test_k2_release_stage_grouping_api.py` — **16** (+4: M-1, M-2 ×2, m-10 `empty_section_scope` → ноль привязок). Прогон `waves` + `external_api` на момент пакета — `--parallel 4 --settings=accept_settings` (`PYTHONPATH` → `%TEMP%\sod_accept`, `MEDIA_ROOT` вне репозиториев): **472 tests, OK** (число — на момент пакета, не текущее); `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected». `spine_release_stages.py` — **781** строка (было 799).

**1.44 (20.12.2026, пакет С5 «Группировка циклов» — §5.3 шаг 5 и §5.3.1 контракта спайна, ветка `feat/c5-wave-grouping`).** Спека `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5 **не правилась**: шаг 5 и правило OR заданы §5.3/§5.3.1, жизненный цикл — §5.4. Пакет закрывает отложенное в 1.41–1.43: «этап принят» больше не отделено от «циклы сгруппированы».

1. **Модель `Wave.release_stage_external_id`** (`waves/domain/models.py`; миграция `waves.0004_wave_release_stage_external_id`) — `CharField(100)`, `null=True`, `blank=True`: **строка `external_id` ГИП**, а не FK на `SpineReleaseStage`. FK протянул бы зависимость контура циклов на спайн и запретил бы отвязку без удаления строки этапа, а §5.4 требует отвязки в `null`. Индекс **частичный** — `wave_release_stage_idx` по `condition=Q(release_stage_external_id__isnull=False)`: поле пусто у большинства циклов, обычный индекс состоял бы из NULL и выборке К3 не помогал. Обратимость миграции по операциям (`AddField` + `AddIndex` / `RemoveIndex` + `RemoveField`) и чистота схемы (`makemigrations --check`) — 1.45, п. 3; прогон на dev-базе не выполнялся, недоказанное утверждение снято пакетом «известные дыры» (С5-3).
2. **Сервис отнесения — `waves/domain/release_stage_grouping.py`** (433 строки, домен без вьюх и почты; вынесен отдельным модулем по правилу «файл ≤ 800 строк» — `waves/domain/services.py` уже 628). Вход `group_waves(project, external_id, status, planned_start_date, planned_end_date, section_scope, decision)` — явные параметры «этап, рамка, область, решение лида»; транзакция приёма в сервис не зашита, поэтому интерфейс ручного отнесения (`LeadDecision(attach=…, detach=…)`) встаёт сверху без переделки. Правила: `cancelled` — отвязка в `null` только циклов **этого** этапа (чужие решения не затираются, переотнесения нет); `accepted`/`closed` — новые циклы не привязываются; рамки нет — не относим ничего и отдаём замечание; иначе — пересечение дат включительно и правило OR по области. Уже отнесённый цикл автоматика не трогает (В2), признака `auto`/`manual` в модели нет.
3. **Определение «раздел цикла» (В3).** Раздел цикла — разделы документов **в комплектах этого цикла**, независимо от статуса комплекта, включая `draft` (`IncrementItem.document_version → document.section`). Коды сравниваются после нормализации по правилам `spine_stage_scope` (обрезка пробелов) и без учёта регистра: «АР» и « ар » — один код. Следствие, зафиксированное осознанно (В4): группировка выполняется **только при приёме этапа**, отдельного пересчёта нет, поэтому цикл, созданный после приёма, сам к этапу не привяжется — его относит лид вручную.
4. **Шаг 5 встроен в приём (§5.3).** `apply_release_stage()` вызывает `group_waves()` после вех (шаг 3) и до регистрации версии (шаг 6), внутри транзакции приёма: отказ реестра (`version_rollback`, `idempotency_conflict`) откатывает привязки вместе с этапом, а `duplicate` и любой `4xx` шаг 5 не выполняют вообще (ноль записи). `partial` по вехам шаг 5 выполняет — запись этапа состоялась. Этап без плановых дат даёт `details.warnings=["release_stage_frame_missing"]` (В1: диагностика видима в ответе приёма и в логе, даты обязательными не делаются).
5. **Порядок захвата блокировок — сверен и покрыт тестом.** Существующие пути записи волн держат порядок «строка проекта → строки циклов»: `create_wave` берёт `select_for_update` по проекту в `_allocate_wave_number` до вставки; переходы статуса блокируют только строку цикла; приём этапа блокирует строку проекта первой. Группировка встаёт в тот же порядок (проект первым, циклы — пачкой `UPDATE` без явной блокировки строк, `FOR UPDATE` по циклу после блокировки проекта не производится) — дедлок невозможен. Явная проверка по порядку SQL — `GroupingLockOrderTest` (3 теста).
6. **Тесты.** `waves/tests/test_release_stage_grouping.py` — **21** (границы рамки: касание/частичное/непересечение; три строки правила OR §5.3.1; `draft`-комплекты; нормализация кодов; уже отнесённый не переотносится; рамка не задана → замечание; `cancelled` → `null`; `accepted`/`closed`; ручное решение лида; порядок блокировок), `external_api/tests/test_k2_release_stage_grouping_api.py` — **12** сквозь маршрут К2 (в т.ч. `duplicate` не группирует, `partial` группирует, `409` по области — ноль привязок). Прогон: `waves` + `external_api` — **см. `docs/PROGRESS.md`**; `makemigrations --check` — «No changes detected».
7. **Не менялось:** форма ответа §5.3 шага 6, коды §2.3, правила С12, реестр `release_stage`, доки `external_api/views.py` (правило «файл ≤ 800», долг №7 — не тронут). **К3/покрытие (С6/С13) не реализовывались** — `section_coverage`, `uncovered_sections`, `out_of_scope_waves` остаются следующему пакету.

**1.43 (19.12.2026, пакеты С4 + С12 и С4-Б — правки по вердикту приёмочного аудита `CHANGES REQUIRED`, третий коммит `64ab4ad`, ветка `feat/release-stage-sync`).** Отчёт аудита — `docs/audit/2026-12-15-c4-release-stage.md` (BLOCKER нет, три MAJOR и MINOR-4). Маршрут, схема `k2-stage-v1`, scope `release-stage:sync`, форма ответа §5.3 шага 6 и правила С12 **не менялись**; правки закрывают хранение диагностики идемпотентности, краевой случай отмены вехи и лимит размера файлов сервиса.

1. **M-1 — отказ по вехе больше не гасит уже принятую.** `merge_milestones()` собирает `protected` — `external_id` из `rejected[]` — и цикл отмены пропускает эти ключи (`storage/domain/services/spine_release_stage_milestones.py`). Веха, физически присутствующая в полном наборе, но не разобранная (испорченная дата, пустая `formulation`, длина > 500), остаётся `active` — из-за неё состояние вехи не меняется и версия этапа от неё не растёт; ответ — `partial` с её `external_id` в `rejected[]`. Отмена по-прежнему наступает только для **отсутствующих** в наборе (§5.3 шаг 3).
2. **M-3 — повтор по `Idempotency-Key` воспроизводит сохранённый ответ (§7.3, окно 24 ч).** Новая модель `SpineReleaseStageCall` — тело ответа `200` целиком под ключом `(project, external_id, call_key)`; миграция `storage.0064_spine_release_stage_call`, описание — §3.2.2. Сервис: `replay_release_stage_call()` (только чтение) и `_remember_release_stage_call()` (`update_or_create` в той же транзакции, что запись этапа). Проверка воспроизведения стоит **первой** среди повторов — до ветки `duplicate`, иначе повтор `partial`-приёма отдавал `duplicate` с пустым `rejected[]`, то есть терял перечень вех, по которому ГИП чинит заявку. Тот же ключ с другим `payload_hash`, ключ старше окна `CALL_REPLAY_WINDOW` (24 ч) или пустой заголовок — воспроизведения нет, приём идёт обычным порядком §5.3. Строку в реестре `spine_external_id` журнал не заводит: §7.2 такого типа объекта не знает, `call_key` там остаётся диагностикой.
3. **M-2 — сервис вернулся под правило «файл ≤ 800 строк».** `spine_release_stages.py` — **771** строка; из него вынесены `spine_release_stage_milestones.py` (395 строк: `MilestoneMerge`, `merge_milestones`, `_clean_milestone`, даты, `milestone_fact()`/`milestone_facts()`, `milestone_payload_hash`, `_sync_milestone_rows`, `_date_value`) и `spine_release_stage_fields.py` (54 строки: строковые проверки §5.2 — они нужны и приёму этапа, и приёму вех, а импорт между двумя тематическими модулями дал бы цикл). Публичный API — реэкспорт в `storage/domain/services/__init__.py`; вызывающие (`external_api/serializers.py`, `external_api/views_release_stage.py`) не менялись.
4. **MINOR-4 — человеческий текст вложенной ошибки схемы.** `flatten_serializer_errors()` живёт в `external_api/exceptions.py` рядом с `_error_message` и разворачивает вложенный объект рекурсией с префиксом поля (`goal_candidate.formulation: Это поле не может быть пустым.`); `external_api/views.py` избавлен от локальной копии и остаётся под лимитом строк.
5. **MINOR-3 — счётчик повтора считается по активным вехам.** `duplicates` в ветке `duplicate`/`partial` — `MilestoneMerge.active_count`: отменённая веха это состояние строки, а не принятый элемент конверта. Счётчики успешного приёма по-прежнему из `merge_milestones()`.
6. **Тесты.** `external_api/tests/`: `test_k2_release_stage_sync_api.py` — 40, `test_k2_release_stage_schema_api.py` — 14, `test_k2_release_stage_milestones_api.py` — 10, `test_k2_release_stage_idempotency_api.py` — **10** (новый модуль: повтор `partial` отдаёт `rejected[]`, replay ничего не пишет, другой факт под тем же ключом обрабатывается заново, окно 24 ч истекло — replay нет, сохранённое тело несёт полный ответ, чужой проект не утекает, отказ схемы не пишет журнал). Итого по пакету — **74** теста. Счётчики в записях 1.41 (53) и 1.42 (8) — состояние до третьего коммита, они не переписываются.
7. **Не менялось:** форма ответа §5.3 шага 6, коды §2.3, правила С12 (§5.2.1), регистрация факта в реестре как `release_stage`, обратимость миграций `0062`–`0063`. **Отложенная группировка циклов (§5.3 шаг 5, пакет С5)** на момент этой версии оставалась отложенной — **закрыта версией 1.44** (пакет С5, см. §3.2.1 «Группировка циклов»).

**1.42 (18.12.2026, пакет С4-Б «Вехи этапа — отдельной таблицей», ветка `feat/release-stage-sync`).** Решение владельца от 15.12.2026: «отдельная таблица вех» — поштучный приём, состояние и отмены (§5.3 шаг 3 контракта `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5). Спека **не правилась**: контракт разрешает и требует поэлементного приёма, а форма хранения — дело СОД.

1. **Модель вехи.** `SpineReleaseStageMilestone` (`storage/domain/spine_models.py`; таблица `spine_release_stage_milestone`, миграция `storage.0063_spine_release_stage_milestone`). Признаки — дословно из §5.2 (`external_id`, `formulation`, `milestone_type`, `planned_date`), плюс `state` (`active`/`cancelled`), `payload_hash` (факт вехи) и `payload_version` (версия этапа, при которой строка менялась), `created_at`/`updated_at`. Связь `stage` FK → `SpineReleaseStage` (`related_name='milestones'`, `CASCADE`), уникальность `(stage, external_id)`, индекс `(stage, state)`. Придуманных полей нет — §5.2 перечисляет ровно эти четыре признака, и ничего больше веха не несёт.
2. **Снимка больше нет — один источник правды.** Колонка `spine_release_stage.milestones` удалена. Миграция `0063` делает три шага: `CreateModel` таблицы вех → data-перенос снимка в строки (сохраняет `state`, поэтому отменённая веха остаётся отменённой) → `RemoveField milestones`. Обратимость: `downgrade` добавляет колонку, наполняет её снимком в прежнем формате (отсортировано по `external_id`) и удаляет таблицу. Данные читаются/пишутся прямым SQL: в состоянии «между `CreateModel` и `RemoveField`» у исторической модели имя `milestones` разрешается в обратную связь FK, а не в JSON-поле. Цикл `upgrade → migrate --check → downgrade → upgrade` пройден на одноразовой `test_`-базе (с переносом двух вех, одна из них отменённая) и на dev-базе `sod` (`SELECT datname` сверен); транскрипт — в worklog пакета.
3. **Приём поштучно (§5.3 шаг 3).** `merge_milestones(existing, incoming)` остаётся чистой функцией: на вход идут факты уже лежащих строк, на выходе — полный набор после приёма и счётчики. Запись — `_sync_milestone_rows()`: создать новую, обновить изменённую, перевести пропавшую в `cancelled`; **удаления нет** (`§5.4`), неизменённые строки не перезаписываются (`updated_at` — момент последнего реального изменения). Возврат отменённой вехи в полный набор снова даёт `active` — отмена состояние, а не приговор.
4. **Счётчики ответа.** `accepted` — веха, записанная приёмом (новая/изменённая/вернувшаяся); `duplicates` — веха, уже лежащая такой же и активной, плюс повтор `external_id` внутри одного набора; `rejected[]` — непринятая веха с `index` и причиной → `status="partial"` при записи этапа. Отмена в счётчики не входит. Форма ответа §5.3 шага 6 (`{status, accepted, duplicates, rejected[], payload_version}`) не менялась.
5. **Атомарность сохраняется.** Проверка повтора (§7.3) стоит до записи — повтор того же факта не двигает `updated_at` ни у этапа, ни у вех. Отказ по области (§5.2.1) — по-прежнему ноль записи, включая строки вех; отказ реестра откатывает и запись этапа, и вехи (одна транзакция). Версия факта по-прежнему считается по каноническому JSON, включающему вехи с их состояниями, поэтому смена состояния вехи меняет версию этапа (§7.1 — версия на факт).
6. **Тесты.** Новый модуль `external_api/tests/test_k2_release_stage_milestones_api.py` — **8 тестов**: вехи в своей таблице и снимка нет, хеш/версия строки, повтор с теми же `external_id` → `duplicates` без записи, повтор `external_id` внутри одного набора, отмена строкой и реактивация, отклонённая веха не создаёт строки, отказ по области не оставляет строк, вехи двух этапов не смешиваются. Матрица прежних тестов (`test_k2_release_stage_sync_api.py`, `test_k2_release_stage_schema_api.py`) не ослаблена: те же проверки читают вехи из таблицы; `assertNoWrite` дополнен нулём строк вех.
7. **Отложено — группировка циклов (§5.3 шаг 5, пакет С5), закрыто версией 1.44.** Маршрут принимает и валидирует этап и ведёт вехи; на момент 1.42 циклы к этапу не относились (`Wave.release_stage_external_id`, правило OR по области, приоритет ручного решения лида — следующий пакет). Прогон: `external_api` + `storage` — **1498 тестов, OK**; `migrate --check` — exit 0; `makemigrations --check` — «No changes detected». Worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_c4_milestones_table.md`.

**1.41 (17.12.2026, пакеты С4 + С12 «Приём этапа выпуска» и «Валидация области разделов», ветка `feat/release-stage-sync`).** Спека — `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5, §5.1–5.8, §9 (строки С4/С12), §2.2/§2.3, §7.1–7.3, §3.2/§3.3. Спека в этом шаге **не правилась**: маршрут `POST /api/v1/projects/{code}/release-stage/sync/`, схема `k2-stage-v1` и scope `release-stage:sync` зафиксированы контрактом. К3/отчёт о покрытии (С6/С13) и группировка циклов (С5) в пакет не входят.

1. **Модель `SpineReleaseStage`** (`storage/domain/spine_models.py`; таблица `spine_release_stage`, миграция `storage.0062_spine_release_stage`). Тонкая запись принятого этапа (§9: «идентификатор + снимок реквизитов», не проектная модель): `external_id` ГИПа, `name`, `stage` (`PP`/`PD`/`RD`), `status`, четыре даты, `created_by_label`, `approved_at`, `notified_by_owner`, `goal_candidate`, **`section_scope`** (nullable JSON-список кодов, **не FK** на `Section`) и **`milestones`** (снимок полного набора вех с `state` у каждой). Уникальность `(project, external_id)`; индекс `(project, status)`. Миграция обратима и без data-шага (маршрута до пакета не было, таблица создаётся пустой): цикл `upgrade → --check → downgrade → upgrade` пройден.
2. **Вехи — снимок, а не дочерняя таблица.** §5.3 шаг 3 («новые создаются, изменённые обновляются, отсутствующий `external_id` → `cancelled`, не удаляется») реализован над снимком: у вехи есть `state` `active`/`cancelled`, пропавшая из полного набора не удаляется. Основания: §9 говорит «снимок реквизитов» и «новых моделей не добавляет», а внешнего потребителя вех нет (К3–К5 их не отдают). **Развилка вынесена в worklog** (`_analysis/sod_c4_release_stage.md`): при требовании строк-вех меняются только модель/миграция и `merge_milestones`, контракт маршрута и тесты — нет.
3. **Сервис `storage/domain/services/spine_release_stages.py`** — `clean_stage_input` (таблица §5.2: `payload_version` = имя схемы, `stage` только канонический код, `P` на записи не принимается, `EP` → `unknown_stage`), `normalize_section_scope`, `validate_section_scope` (**С12**), `merge_milestones`, `build_stage_fact` (версия на факт §7.1 — `section_scope` и снимок вех входят в канонический JSON) и `apply_release_stage` (шаги §5.3).
4. **С12 — валидация `section_scope` по §5.2.1.** `null`/отсутствие поля — этап по всем разделам; `[]` → `422 payload_rejected`, `details.reason="empty_section_scope"`; не строка/код >20/список >200 → `422` (схема); кода нет в актуальном составе К0-a → **`409 state_conflict`** с `details.unknown_section_codes` **полным списком** и `accepted=0`; архивный раздел → `200` + `details.warnings=["archived_section_in_scope"]`; дубли дедуплицируются молча и сортируются. Сверка идёт по строкам `Section` проекта **включая архивные** (архив код сохраняет, §3.5), а не по справочнику пресетов.
5. **Атомарность.** Валидация области стоит **до** записи, а запись этапа и регистрация версии в реестре `release_stage` идут в одной транзакции под блокировкой строки проекта: любой `4xx` — ноль записи, отказ реестра откатывает и запись этапа. `partial` — единственный неполный успех и только по отклонённым вехам (§5.3).
6. **Маршрут и конверт.** `ProjectReleaseStageSyncView` без бизнес-логики: сериализатор `ReleaseStageSyncSerializer` (схема §5.2, `approved_at` требует часовой пояс — §2), доменные исключения → единый конверт §2.2 кодами §2.3: `422 payload_rejected` (`details.reason` `unknown_stage`/`empty_section_scope`), `409 state_conflict` (`unknown_section_codes`), `409 idempotency_conflict`, `422 version_rollback`, `404 not_found`. Новый scope `release-stage:sync` в `ApiToken.Scope` (входящий write-scope, §2.1; `scopes` — `JSONField`, миграция перечня не нужна). `DELETE`/`GET` маршрута нет — только приём (§5.4).
7. **Тесты.** `external_api/tests/test_k2_release_stage_sync_api.py` — **53** теста: авторизация/scope, чужой и несуществующий проект, 12 негативов схемы, `EP`/legacy `P` → `unknown_stage`, три стадии принимаются, `[]` → `empty_section_scope`, неизвестные коды → `409` с полным списком и `accepted=0`, архивный раздел → warning, дубли → дедупликация, `null`/отсутствие → все разделы, запись тонкой записи и строки реестра `release_stage`, приём вех (новая/изменённая/пропавшая → `cancelled`/отклонённая → `partial`), `duplicate`, новая версия (переименование, смена области), откат области и возврат к прежнему факту → `version_rollback`, `idempotency_conflict`, `call_key` из `Idempotency-Key` (100/101), `closed`/`cancelled` не исчезают, ноль записи на любом отказе. Прогоны, цикл `0062` и состояние `sw-bypass-list.js` — в `docs/PROGRESS.md`; worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_c4_release_stage.md`.

**1.40 (17.12.2026, пакет С14 — правки по вердикту аудита, второй коммит, ветка `feat/assignment-sync`).** Отчёт — `docs/audit/2026-12-14-c14-assignment-sync.md` (`CHANGES REQUIRED`: 4 MAJOR / 8 MINOR / 6 INFO / 3 вопроса). Модели, миграции и поведение §3.7 (шесть шагов, ноль записи при отказе, scope, реестр) **не менялись**; правки касаются пометки «задано ГИП», конверта ошибок на клиентском вводе и источника истины. Спека `docs/SPINE_CONTRACTS_K1_K5.md` приведена к факту точечной правкой 17.12.2026 (§2.1, §3.7 «Транспорт», §4, §9 С14, §11, §15): имена — как реализованы, статус С14 — «выполнено», формулировки требований не менялись.

1. **Пометка «задано ГИП» снимается только реальной правкой значения.** `rename_section()` (`storage/domain/services/folders.py`) сравнивает присланные `name`/`code` со значениями **до** присваивания: форма раздела всегда отправляет оба поля, поэтому безусловное снятие стирало пометку при «открыть раздел и нажать Сохранить». Теперь `assigned → manual` и очистка `assigned_by_label`/`assigned_at` — только при фактическом изменении; no-op сохранение пометку сохраняет (то же правило, что у `update_project`).
2. **Восстановление проекта из корзины не оставляет ложный источник.** В ветке восстановления `create_project()` (`storage/domain/services/projects.py`) смена `object_type` выставляет `object_type_source="sod"` и добавляет поле в `update_fields` — раньше удалённый проект с `source="gip"` возвращался с признаком задания для значения, которое задал человек (§3.1/§3.7).
3. **Конверт ошибок не зависит от клиентского ввода.** `Idempotency-Key` длиннее 100 символов (§2) отвергается на входе маршрута — `422 payload_rejected` в конверте §2.2 (`external_api/views.py::_idempotency_key_error`); раньше ключ доходил до реестра, падал `ExternalIdFactInvalid` вне цепочки `except` и давал `500`. Дополнительно `ExternalIdRegistryError` перехвачен рядом с `ExternalIdConflict` (`422 payload_rejected`): иначе любая будущая смена порядка шагов сервиса снова дала бы `500` вместо конверта.
4. **Корень `post_migrate` устранён.** `storage/apps.py::_handle_post_migrate` перед запросами сверяет таблицы и колонки (`connection.introspection`); при расхождении схемы с моделью выходит без записи и пишет `INFO` в лог. Раньше помогал только `.only('pk', 'created_by_id')`: понижение миграции, удаляющей колонку `Folder`/`auth_user`, уронило бы обработчик на `Folder.objects.create`.
5. **Зафиксированы решения по спорным местам (MINOR/INFO аудита).** Архивный раздел с тем же кодом — `409 value_already_set` (§3.7 шаг 2 «кода нет в проекте»; §3.5 архив код сохраняет), закреплено комментарием и тестом; `payload_version` при `duplicate` — версия **предъявленного** факта, у повтора по §7.3 — версия активной строки реестра (докстринг `AssignmentOutcome`); подразделы заданием не создаются — код вида `ИОС7` станет строкой верхнего уровня (докстринг `_apply_section`). Формат `external_id` (`gip-assign-<hex16>`) и смысл `details.current_value` у `kind="section"` **не менялись**: это соглашения стороны ГИП и вопрос к владельцу, а не правка пакета.
6. **Тесты.** `external_api/tests/test_k6_assignment_sync_api.py` — **41** тест (32 + 9: длинный `Idempotency-Key` на границах 100/101/121, откат значения при отказе реестра, `GET` → `405`, длины `reason`/`name`/`initiator_label`, архивный код раздела); `storage/tests/test_assignment_marks.py` — **13** тестов (9 + 4: no-op сохранение раздела, смена кода → `manual` в К0-a, восстановление из корзины со сменой типа объекта и без неё); `storage/tests/test_zones.py::PostMigrateSchemaGuardTests` — **5** тестов (реальная схема, отсутствующая колонка, отсутствующая таблица, «при расхождении ничего не пишется», «при совпадении зоны создаются»). Прогоны: `external_api.tests.test_k6_assignment_sync_api` — 41 тест, OK; `storage.tests.test_assignment_marks` + `storage.tests.test_zones` — 13 + 60 тестов, OK (одним прогоном 114 тестов, `--parallel 4`); `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected». Worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_c14_audit_fixes.md`.

**1.39 (17.12.2026, пакет С14 «Задание сверху» — входящий маршрут ГИП → СОД, ветка `feat/assignment-sync`).** Спека — `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5, §1.4, §2.2/§2.3, §3.1/§3.2, §3.7, §7.1–7.3, §9 (строка С14). Спека в этом шаге не правилась: маршрут, имя схемы и scope зафиксированы вместе с пакетом (`POST /api/v1/projects/{code}/assignments/sync/`, `k6-assignment-v1`, `project:assign`); **в спеку они внесены записью 1.40** (точечная правка §2.1/§3.7/§9 — имена и статус С14). Модель `Section` (`origin`/`assigned_*`) и реестр `spine_external_id` (`object_type="assignment"`) не менялись — они заведены в 1.33 и 1.35 под этот шаг; добавлено одно nullable-поле проекта.

1. **`Project.object_type_source`** (`storage/domain/models.py`; миграция `storage.0061_project_object_type_source`): `sod` — тип объекта задан человеком в СОД (норма, значение по умолчанию), `gip` — разовым заданием ГИП, `null` — значения нет (`object_type` пуст). Обратимый data-шаг снимает признак у проектов без значения. Признак виден в снимке К0-a (§3.1), снимок читает его из модели; ручная правка значения возвращает `sod` (`update_project`), пустое значение — `null`.
2. **Пометка «задано ГИП» и её снятие.** Ставится только маршрутом задания: `object_type_source="gip"` у проекта, `origin="assigned"` + `assigned_by_label`/`assigned_at` у раздела. Снимается ручной правкой значения в СОД: `update_project(object_type=...)` → `sod`/`null` (пересохранение того же значения пометку не снимает), `rename_section(...)` → `origin="manual"` с очисткой пары `assigned_*` — **только при реальном изменении `name`/`code`**, у остальных происхождений (`preset`) `origin` не меняется (запись 1.40). Поле «Тип объекта» добавлено в карточку проекта (`ProjectEditView`): без него человек не мог исправить значение, пришедшее заданием.
3. **Домен — `storage/domain/services/spine_assignments.py`.** `clean_assignment_input()` — единственная точка правил таблицы атрибутов §3.7 (её же зовёт сериализатор), `build_assignment_fact()` — канонический JSON факта и его версия по §7.1, `apply_assignment()` — шаги 2–6 в одной транзакции под блокировкой строки проекта: повтор по `external_id` (§7.3) → применимость (§3.7 шаг 2) → `409 value_already_set` (§3.7 шаг 3) → `duplicate` (§3.7 шаг 4) → применение (§3.7 шаг 5) → запись в реестр `assignment` с `object_id` = PK проекта (§3.7 шаг 6). Отдельной таблицы журнала нет: история читается `list_external_ids(object_type="assignment")` (§7.2).
4. **Маршрут и конверт.** `ProjectAssignmentSyncView` (`external_api/views.py`, `external_api/urls.py`) — без бизнес-логики: сериализатор `AssignmentSyncSerializer` (схема §3.7, `assigned_at` требует часовой пояс — §2), доменные исключения → единый конверт §2.2 кодами только из перечня §2.3: `422 payload_rejected` (схема и `details.reason="reason_required"`), `409 state_conflict` (`details.reason="value_already_set"`), `409 idempotency_conflict`, `404 not_found`. Ноль записи на любом отказе.
5. **Scope `project:assign`** (`ApiToken.Scope`) — отдельный входящий write-scope задания (§2.1); `scopes` — `JSONField`, поэтому миграция перечня не требуется (`makemigrations --check` — «No changes detected»).
6. **Попутная правка (необходима для цикла миграции).** `storage/apps.py::_handle_post_migrate` грузил полную строку `Project` (`Project.objects.all()`); после `post_migrate` схема уже изменена, поэтому **любое** понижение миграции, удаляющей колонку, падало `ProgrammingError` (проверено на 0061). Обработчику нужны только `pk` и `created_by_id` — запрос сужен до `.only('pk', 'created_by_id')`.
7. **Тесты.** `external_api/tests/test_k6_assignment_sync_api.py` — 41 тест (32 в коммите `5770ceb` + 9 в правках по вердикту аудита, запись 1.40; авторизация/scope, чужой и несуществующий проект, 13 негативов схемы, `reason_required`, применение типа объекта и раздела, пометка в К0-a, `call_key` из `Idempotency-Key`, `duplicate` по тому же факту и по тому же значению с новым `external_id`, `idempotency_conflict`, `value_already_set` для проекта и раздела, изоляция проектов); `storage/tests/test_assignment_marks.py` — 13 тестов (9 в коммите `5770ceb` + 4 в правках по аудиту: снятие пометки правкой, сохранение при пересохранении, `null` при очистке значения, отказ на неизвестном типе, снимок). Прогоны: `storage` (затронутые модули) + `external_api` — **351 тест, OK**; `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected»; цикл `0061` на dev-базе `sod`: upgrade → `--check` → downgrade (колонки нет) → upgrade (колонка есть), `SELECT datname` сверен. Worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_c14_assignment.md`.

**1.38 (16.12.2026, правки по вердикту аудита подразделов ИОС — второй коммит, ветка `feat/spine-external-id-registry`).** Отчёт — `docs/audit/2026-12-14-ios-subsections.md` (1 BLOCKER / 3 MAJOR / 6 MINOR / 3 INFO). Спека `docs/SPINE_CONTRACTS_K1_K5.md` не правилась; состав пресетов и словаря, «архив вместо удаления» и запрет `PP`+`full` не менялись. Модели и миграционная схема не менялись — только data-шаг `0060` и сервисы.

1. **`order` подразделов — сплошной порядок в плоском составе проекта.** Правило заменяет прежнее «порядок внутри раздела (1…6)» (запись 1.37, п. 1–2): `order` строки = её позиция в плоском составе, подразделы стоят сразу за своим разделом (`ИОС` = 5 → `ИОС1…ИОС6` = 6…11), строки верхнего уровня после `ИОС` продолжают нумерацию с 12 — ровно как в образце пресета К0-b (§3.3). Правило одно на трёх путях: `_ensure_subsection_sections` (`order` родителя + номер подраздела), `_populate_presets` и `_ensure_project_sections` (общий счётчик на проект, а не на стадию), миграция `0060` (выравнивает `order` существующих подразделов и перенумеровывает строки верхнего уровня после `ИОС` от их относительного порядка, поэтому шаг идемпотентен и поверх данных другой версии). Следствие: плоский снимок К0-a (`order asc, code asc`) больше не перемежает подразделы с чужими разделами — утверждение записи 1.37 п. 2 о «группировке» теперь соответствует коду.
2. **`state` подраздела наследуется от раздела-владельца** при создании (и развёртывание, и backfill `0060`): под архивным `ИОС` не появляется активных дочерних строк.
3. **Подразделы разделяют судьбу раздела-владельца** (`storage/domain/services/section_lifecycle.py`): архивация раздела переводит в архив и его подразделы, возврат в работу возвращает их; раздел с подразделами физически не удаляется — операция становится архивом, поэтому висячих `parent_code` не возникает (§3.2 такого состояния не описывает). Каскад — один уровень: у подраздела `parent_code` уже не пуст.
4. **Обратный шаг `0060` учитывает всех потребителей `Section`** (`Document`, `Folder`, `SectionAssignment`, `DesignTask.source_section`/`target_section`, `MailRule`): строка с фактом не удаляется, отказ называется в логе (`WARNING` с кодом и перечнем фактов). Тихого удаления правил почты (`CASCADE`) и падения на задании (`PROTECT`) больше нет; число удалённых строк однозначно.
5. **Тесты.** `storage/tests/test_ios_subsection_rows.py` — 26 тестов (+11): кейсы BLOCKER на `DesignTask` и `MailRule` (данные целы, отказ в логе), папка на подразделе, перенумерация после `ИОС` и её откат, наследование `state`, совпадение последовательности строк проекта с пресетом, жизненный цикл (архив/возврат/удаление раздела с подразделами). `external_api/tests/test_k0_ios_subsections_gap.py` — сравнение К0-a/К0-b снова включает `order` (MAJOR-3) + проверка «подраздел сразу за `ИОС`» для К0-a. Прогоны: `storage` — 1300 тестов, OK; `external_api` — 78 тестов, OK. Детали и транскрипт миграционного цикла — `docs/PROGRESS.md` (запись 16.12.2026) и worklog `C:\Users\abelo\Stream Harness\_analysis\sod_ios_audit_fixes.md`.

 **1.37 (16.12.2026, закрытие расхождения «образец пресета содержит подразделы ИОС, а в проекте их нет» — вариант (а) решения владельца от 14.12.2026, ветка `feat/spine-external-id-registry`).** Расхождение было зафиксировано тест-документацией в 1.34 (MAJOR-3 аудита С3): К0-b отдавал строки `ИОС1…ИОС6` с `parent_code='ИОС'`, а развёртывание создавало под них только папки — строк `Section` не было, и приёмник по §3.4 обязан был счесть шесть кодов архивными. **Решение владельца (14.12.2026, не пересматривается):** подразделы становятся настоящими записями раздела проекта с указанием, что они вложены в «ИОС». Наименования — строго из справочника СОД, полные по ПП № 87; сокращения вида «ИОС2 — водоснабжение» недопустимы. Состав пресетов и словаря (13/13/13/10, ПП 5), подразделы как были, запрет `PP`+`full`, архив и `canonical_mark` **не менялись**.
1. **Записи подразделов создаёт развёртывание.** Новый хелпер `_ensure_subsection_sections(project, parent_section, subsections, reactivate_section_pks)` (`storage/domain/services/project_structure.py`) создаёт строки `Section`: `code` — из `subsection_code(parent_code, subsection)` (единственный источник схемы, тот же, что у К0-b и у шифров папок), `name` — полное из справочника подразделов (`PD_SECTIONS`, элемент `ИОС`), `parent_code='ИОС'`, `order` — порядок **внутри раздела** (1…6) **[неверно с 1.38: `order` — сплошной, 6…11]**, `origin='preset'`, `canonical_mark` — по `canonical_mark(code)` (у подразделов ИОС `null`), `full_code` — общим правилом `generate_gost_code` (`{base}-ИОС{N}`). Хелпер вызывают **оба** пути: пресетный (`_populate_presets`, `storage/domain/services/project_templates.py`) и шаблонный (`_ensure_project_sections`) — иначе «пересоздать структуру» (`reset_project_structure` → шаблон `FULL`) снова оставил бы проект без подразделов. Идемпотентность — `get_or_create` по `(project, code)`: повторное развёртывание не дублирует строки и не возвращает архив, поставленный человеком (§3.5). **Папки и тома не менялись:** подраздел по-прежнему разворачивается папкой `{base}-ИОС{N}` и томом `{base}-ИОС{N}.K` — это структура хранения, запись раздела её дополняет, а не заменяет (проверяется тестом `test_pd_preset_keeps_subsection_folders`).
2. **Снимок К0-a.** Кода снимка шаг не менял: `build_section_row` читает поля модели, поэтому подразделы появляются в `sections[]` теми же строками, что в К0-b (коды, полные наименования, `parent_code`), — «никаких подстановок» (С3). Порядок плоского снимка (`order asc, code asc`) группирует подразделы по их позиции внутри раздела **[исправлено в 1.38: `order` подраздела — 6…11, сплошной; при «1…6» снимок перемежал строки]**; принадлежность разделу несёт `parent_code`, поэтому вложенность однозначна. `order` подраздела — его позиция **внутри раздела** **[исправлено в 1.38]**, а не место в плоском списке: у проекта уже есть две области нумерации (ПД- и РД-ветки начинаются с 1), третья область подразделов ничего не ломает и не требует перенумерации существующих разделов.
3. **Миграция `storage.0060_ios_subsection_sections`** — один обратимый `RunPython`, зависимость от `0059_spine_external_id_registry`. Forward (`backfill_ios_subsections`): для каждого проекта, где есть раздел `ИОС`, добавляются отсутствующие строки шести подразделов (замороженный в миграции справочник `FROZEN_IOS_SUBSECTIONS`, равенство текущему `PD_SECTIONS` проверяет тест). Идемпотентно: создаётся только то, чего у проекта нет, существующие строки (в том числе переименованные человеком) не перезаписываются. Reverse (`remove_ios_subsections`) удаляет только строки подразделов (`parent_code='ИОС'` + код из замороженного перечня) и только те, за которыми нет фактов: строки с документами (включая корзину) и с назначениями руководителей остаются — иначе CASCADE унёс бы историю документов, а PROTECT уронил бы откат. Разделы верхнего уровня не затрагивает ни одна сторона.
4. **Числа на dev-базе `sod`** (`SELECT datname` сверен перед операциями; 2 проекта, раздел `ИОС` — только у `DEMO-2026`): до шага — **26** строк, `parent_code` — **0**; после `migrate` — **32** строки, **6** с `parent_code='ИОС'` (backfill +6, ровно шесть на проект с `ИОС`); повторный прямой прогон `backfill_ios_subsections` — **+0**; `migrate --check` — тишина; downgrade до `0059` — **26** строк, `parent_code` — **0**, из кодов `ИОС*` остаётся только сам раздел `ИОС`; повторный upgrade — **32** / **6**; `django_migrations` — 114 → 115 записей.
5. **Тесты.** Новый `storage/tests/test_ios_subsection_rows.py` — 15 тестов: развёртывание ПД-пресета, ПП-пресета и шаблона `FULL` создаёт шесть строк (код, полное наименование, `order`, `origin`, `state`, `full_code`, `canonical_mark=null`), папки и тома подразделов сохраняются, повторное развёртывание — no-op, `reset_project_structure` подразделы не теряет, РД-пресет их не создаёт; backfill создаёт шесть строк, пропускает проекты без `ИОС`, идемпотентен («+0», переименование не откатывается), reverse убирает только подразделы и сохраняет строку с документом; замороженный справочник миграции сверен с кодом, миграция — лист `storage` и имеет `reverse_code`. `external_api/tests/test_k0_ios_subsections_gap.py` **переписан под факт отсутствия расхождения** (5 тестов вместо 4): К0-a содержит `ИОС1…ИОС6` с `parent_code='ИОС'` и полными наименованиями, строки К0-a и К0-b совпадают по (код, наименование, родитель), «набор «есть в К0-b, нет в К0-a»» пуст — архивировать приёмнику нечего, папки при этом на месте; в `external_api/tests/test_k0_sections_api.py` добавлен endpoint-тест `test_deployed_project_snapshot_has_ios_subsection_rows`. В тестах, считавших разделы проекта по коду (шаблон/пресет/`get_sections_with_counts`/`reset`), число строк верхнего уровня теперь отделено от строк подразделов (`parent_code__isnull=True`) — ассерты стали честнее, а не слабее. Прогоны: `storage` — **1289 тестов, OK**; `external_api` — **76 тестов, OK**; `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected». Worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_ios_subsection_rows.md`.

**1.36 (15.12.2026, пакет С7 — правки по вердикту приёмочного аудита `CHANGES REQUIRED`, второй коммит, ветка `feat/spine-external-id-registry`).** Отчёт — `docs/audit/2026-12-14-s7-external-id-registry.md` (0 BLOCKER / 1 MAJOR / 10 MINOR / 7 INFO). Спека `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5 **не правилась**; ограничения §7.2 (partial unique, unique 4-tuple, индекс тройки) **не менялись**, `UNIQUE` на денормализованные поля по-прежнему не введён (В11).

1. **MAJOR-1 — `external_id` нельзя перевесить на другой объект.** `register_external_id` сверяет `object_type`/`object_id` с активной строкой и при расхождении поднимает `ExternalIdObjectMismatch` (`409`; отдельный код `object_mismatch` — вместе с конвертом С8) с текстом «уже связан с `<object_type>#<object_id>`». Проверка стоит до ветки `duplicate`, поэтому «тот же факт под другим объектом» тоже отвергается, а не возвращает строку чужого объекта. `get_external_id` после отказа отдаёт прежний объект; изоляция проектов не ослаблена (все проверки — в границах проекта).
2. **Валидация входа (MINOR-1…3).** `source` проверяется по закрытому перечню §7.1 (`sod`/`assistant`/`vitro`, константа `SOURCES`) — опечатка больше не создаёт параллельное пространство идентификаторов; значения из одних пробелов отвергаются (`payload_version`, `object_id`, `external_id` и др.); согласованность `payload_version` ↔ `payload_hash` объявлена обязанностью вызывающего (её держат пакеты К1/К2/С4, где живёт канонический JSON) — откат и так распознаётся по хешу, а не по строке версии.
3. **MINOR-5 (частично).** Отсутствующий проект даёт доменный `ExternalIdFactInvalid`, а не `Project.DoesNotExist`; цена блокировки строки проекта зафиксирована комментарием (сериализация приёма К1 осознанная).
4. **INFO-3.** Внутренние PK строк реестра убраны из текстов исключений (уйдут контрагенту вместе с конвертом `409`/`422`); PK остаётся только в `logging`.
5. **MINOR-6, MINOR-7 — документация приведена к фактическому DDL.** `id` — `bigint` identity-колонка (`GENERATED BY DEFAULT AS IDENTITY`), а не `serial`/`bigserial` (см. таблицу §3.2); `payload_hash` — `varchar(64)`, отклонение от `char 64` §7.2 объявлено и обосновано в таблице и докстринге модели.
6. **MINOR-8, MINOR-9.** Тест «`UNIQUE` на денормализованные поля не введено» проверяет фактический DDL (`introspection.get_constraints`): ловит и однопольную, и многопольную уникальность (`UNIQUE (project, external_id)` — ровно шаг В11). Отчёт о дублях печатает предупреждение: у `Issue` граница проекта идёт через `document.project`, для `UNIQUE` потребуется денормализованное `project_id`.
7. **MINOR-10.** Строка С7 закрыта **частично** (таблица + сервис + отчёт): «чтение `Idempotency-Key`» закрывается вместе с С4 — отмечено в `docs/MASTER_SPEC_4.0.md` (Ф3.0.2).
8. **Тесты.** `storage/tests/test_spine_external_id_registry.py` — 26 тестов (было 18), в том числе отказ на перевешивание по `object_id` и по `object_type`, отказ не маскируется `duplicate`, `get_external_id` не отдаёт чужой объект, законная смена версии того же объекта проходит; `storage/tests/test_external_id_duplicates_report.py` — 10 тестов (усилен тест отсутствия `UNIQUE`). Прогоны и сводка — worklog `C:\Users\abelo\Stream Harness\_analysis\sod_s7_audit_fixes.md`.

**1.35 (15.12.2026, пакет С7 контракта спайна — реестр `external_id` и отчёт о дублях по В11, ветка `feat/spine-external-id-registry`).** Спека `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5 **не правилась**: §7.1–7.3, §9 (строка С7), §12/В11 — источник истины.

1. **Модель `SpineExternalId`** (`storage/domain/spine_models.py`, новый модуль; импортируется в конце `storage/domain/models.py`, чтобы Django её видел). Таблица зафиксирована §7.2 дословно — `db_table='spine_external_id'`. Поля: `project` (FK `storage.Project`, изоляция проекта), `source` (≤20), `external_id` (≤100), `object_type` (≤30, перечень `ObjectType` из §7.2, включая `release_stage` и `assignment`), `object_id` (≤64, PK объекта строкой), `payload_version` (≤80), `payload_hash` (64), `call_key` (≤120, `Idempotency-Key`, пусто — допустимо), `is_active`, `created_at`, `superseded_at`. `id` — `BigAutoField`, на PostgreSQL это `bigint` identity-колонка (`GENERATED BY DEFAULT AS IDENTITY`) — современный эквивалент `bigserial` из §7.2; тип задан явно, чтобы смена `DEFAULT_AUTO_FIELD` не сделала ключ 32-битным. Append-only: смена версии закрывает строку, не удаляет её.
2. **Ограничения — в `Meta`, не в ручном SQL** (иначе `makemigrations --check` расходится): partial unique `uniq_spine_external_id_active` `(project, source, external_id) WHERE is_active`; unique `uniq_spine_external_id_version` `(project, source, external_id, payload_version)`; index `spine_ext_otype_idx` `(project, object_type, external_id)`. Миграция — `storage.0059_spine_external_id_registry` (`CreateModel`, обратима: reverse удаляет таблицу).
3. **Сервис** `storage/domain/services/spine_external_ids.py` — `register_external_id` (§7.1/§7.3: `duplicate` на тот же хеш, `ExternalIdConflict` → 409 на ту же версию, `ExternalIdVersionRollback` → 422 на откат, закрытие прежней версии при новой), `get_external_id` (тройка) и `list_external_ids` (журнал по `object_type`, в том числе будущие задания `assignment`). Все операции — в границах проекта; регистрации сериализуются блокировкой строки проекта, окончательный страж — partial unique.
4. **Отчёт о дублях (В11)** — `storage/domain/services/external_id_duplicates.py` + `manage.py report_external_id_duplicates`: считает и печатает дубли по `Issue`/`DesignTask`/`RfiTask`/`Increment` (заполненные строки, повторяющиеся значения, затронутые проекты). `NULL` и `''` дублями не считаются, сравнение — в пределах проекта. **`UNIQUE` на денормализованные поля не добавлен** — по В11 это следующий, отдельный шаг.
5. **Тесты:** `storage/tests/test_spine_external_id_registry.py` (18 тестов: partial unique не мешает истории версий, повтор с тем же хешем не создаёт строку, новая версия закрывает прежнюю, откат отклоняется, изоляция двух проектов, ограничения проверены и прямой записью в обход сервиса, имя таблицы и составной индекс) и `storage/tests/test_external_id_duplicates_report.py` (10 тестов: есть дубли, дублей нет, `NULL`/пустые не считаются, границы проекта, отсутствие `UNIQUE`, вывод команды). Прогоны: `storage` + `external_api` — **1340 тестов, OK** (было 1312 до пакета, +28 новых); `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected». Цикл на dev-базе `sod` (`SELECT datname` сверен): upgrade → `migrate --check` → downgrade до `0058` → upgrade; после цикла 0 строк в реестре (таблица новая), 114 записей в `django_migrations`.
6. **Границы пакета.** Реестр не подключён к К1/К2/К4/К5-потокам и не меняет поведение существующих роутов — это отдельные пакеты (С4/С14). Worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_s7_external_id_registry.md`.

**1.34 (15.12.2026, пакет С3 — правки по вердикту приёмочного аудита `CHANGES REQUIRED`, второй коммит, ветка `feat/section-state-origin`).** Отчёт — `docs/audit/2026-12-14-s3-sections.md` (1 BLOCKER / 4 MAJOR / 8 MINOR / 4 INFO). Спека не правилась, новых полей сверх §3.2 нет.

1. **BLOCKER-1 — `canonical_mark` заполняется на всех путях создания раздела.** Единственный хелпер марки — `canonical_mark(code)` в `storage/domain/project_templates.py` (рядом с `CANONICAL_MARKS`; из `spine_sections` дубль удалён, модуль импортирует его — INFO-2). Его вызывают `create_section()` (`storage/domain/services/projects.py`), оба `get_or_create` шаблонного пути (`project_structure._ensure_project_sections`), `_get_or_create_common_section` (`COMMON` → `null`) и `_populate_presets` (`project_templates.py`); для уже существующих строк с пустым полем марка дозаполняется при повторном развёртывании (`_fill_missing_mark`). Тест «`canonical_mark` приходит из модели» (`external_api/tests/test_k0_sections_api.py`) переписан честно: проект создаётся штатным `create_project_from_template`, марка руками не подставляется, а чтение поля доказывается прямым обнулением в БД.
2. **MAJOR-1 — архив долговечен.** `mark_section_active()` больше не вызывается для любой найденной строки: `_restore_redeployed()` возвращает раздел в работу только если его pk входит в `reactivate_section_pks` — набор, который передаёт `reset_project_structure` для разделов, заархивированных **этой же** операцией. Повторный `deploy_preset_to_project`/пересборка шаблона архив не снимает (§3.5: архив — состояние факта, решение человека не отменяется развёртыванием). Статистика `reset_project_structure`: `archived_sections` — сколько разделов **осталось** в архиве после пересоздания (MINOR-2), `created_sections` считается от числа строк до развёртывания.
3. **MAJOR-2 — архив виден, но не выбирается для записи.** Чтение (`get_accessible_sections`, списки, фильтры, снимок К0-a) архивные разделы по-прежнему отдаёт — «факты на архивный код остаются валидными» (§3.5). Новый `get_selectable_sections(user, project)` (`storage/domain/services/access.py`) — только `state='active'`; на нём построены выбор разделов в форме задания (`storage/adapters/views/tasks.py`) и запрет загрузки **нового** документа в архивный раздел (`storage/adapters/views/uploads.py`; новая версия существующего документа архивного раздела разрешена — факт уже заведён). Права и изоляция по компании общие с чтением.
4. **MAJOR-3 — расхождение К0-a/К0-b по подразделам ИОС зафиксировано, структура развёртывания не менялась.** Новый модуль `external_api/tests/test_k0_ios_subsections_gap.py` держит расхождение видимым: К0-b отдаёт строки `ИОС1…ИОС6` с `parent_code='ИОС'`, развёртывание создаёт под них **папки** (`{base}-ИОС{N}.K`), К0-a этих кодов не содержит — приёмник по §3.4 обязан счесть их архивными. Вопрос владельцу с двумя вариантами (создавать строки подразделов при развёртывании либо исключить подразделы из К0-b) — в worklog пакета. **Закрыто в 1.37:** владелец выбрал вариант (а) — подразделы стали настоящими записями раздела, расхождение снято.
5. **MAJOR-4 — data-шаг `0058` идемпотентен.** `backfill_sections` заполняет `state`/`origin` только пустые значения, `canonical_mark` — только пустую марку, `assigned_by_label`/`assigned_at` не трогает вовсе, `parent_code` не перезаписывает; повторный прогон архив и провенанс не обнуляет. Оговорка в шапке миграции: цикл `0058 → 0057 → 0058` теряет архив по определению откатa (обратный `RunPython` идёт перед `RemoveField`, то есть перед удалением столбцов) — на боевой базе цикл не выполняется.
6. **MINOR.** MINOR-1: легаси-путь шаблона (`template_key == 'residential'`) передаёт `origin='preset'`. MINOR-3: `parent_code` подраздела ссылается только на раздел **верхнего уровня** своего проекта (`_is_subsection_code`; `ИОС123` → `ИОС`, а не `ИОС12`). MINOR-4: `SectionAdmin.response_delete` не печатает «удалено успешно», если строка ушла в архив (своё сообщение об архивации уже выдано). MINOR-8: тест идемпотентности backfill. MINOR-5/6/7 не закрыты (MINOR-6 требует миграции `AlterField` для умолчания `origin`, MINOR-5 зависит от него; MINOR-7 — разбиение файлов — отдельная задача), обоснование в worklog.
7. **Тесты:** `storage/tests/test_section_state.py` — 42 теста (добавлены марки на всех путях создания, долговечность архива, выбор раздела, отказ загрузки в архив, идемпотентность/сохранение backfill, родитель верхнего уровня); `external_api/tests/test_k0_sections_api.py` — честная проверка марки; новый `external_api/tests/test_k0_ios_subsections_gap.py` — 4 теста-документации расхождения ИОС. Прогоны: `storage` — **1238 тестов, OK**; `external_api` — **74 теста, OK**; `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected». Цикл на dev-базе `sod` (`SELECT datname` сверен): upgrade → `--check` → downgrade до `0057` → upgrade; после цикла 26 строк, 9 марок, 0 `parent_code`, `active`/`preset` 26 из 26. Worklog — `C:\Users\abelo\Stream Harness\_analysis\sod_s3_audit_fixes.md`.

**1.33 (15.12.2026, пакет С3 контракта спайна — модель `Section`: состояние, происхождение и «архив вместо удаления», ветка `feat/section-state-origin`).** Спека — `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.5, §3.2, §3.5, §7.1, §9 (строка С3). До этого шага снимок К0-a **подставлял** значения вместо чтения из модели: `state` всегда `active`, `origin` выводился из совпадения кода с пресетом, `parent_code` всегда `null`, `updated_at` был моментом запроса. **Правка по вердикту аудита (второй коммит, §1.34)** уточнила пп. 2, 4 и 5: data-шаг идемпотентен и сохраняет архив, архив при повторном развёртывании не снимается, `canonical_mark` заполняется на всех путях создания раздела.
1. **Модель `Section`** (`storage/domain/models.py`): добавлены поля факта — `state` (`active`/`archived`, default `active`), `origin` (`preset`/`manual`/`assigned`, default `preset`), `parent_code` (nullable, ≤20 — код раздела-владельца подраздела), `canonical_mark` (nullable, ≤10 — марка по `CANONICAL_MARKS`), `assigned_by_label` (nullable, ≤255) и `assigned_at` (nullable) — пара признаков задания ГИП для `origin='assigned'` (с 2.3), `updated_at` (`auto_now`). Новых индексов нет намеренно: выборки разделов всегда идут с префиксом проекта (его обслуживает `unique_together (project, code)`), разделов в проекте ≤ ~60, а `parent_code` — факт строки, а не условие поиска (обоснование — докстрока модели).
2. **Миграция `storage.0058_section_state_origin_parent_mark`** — `AddField` ×7 + обратимый `RunPython`. Forward: `state='active'` и `origin='preset'` всем существующим строкам; `canonical_mark` из замороженного в миграции перечня марок (`FROZEN_CANONICAL_MARKS`, равенство текущему `CANONICAL_MARKS` проверяет тест); `parent_code` — правило «подраздел = `<код родителя><цифры>`, родитель — верхний уровень **того же проекта**», суффикс только из цифр (`ИОС1.1` — шифр тома, а не подраздел; самый длинный подходящий родитель). Reverse (`restore_sections`) обнуляет все шесть полей. На живой dev-базе (`sod`, 26 строк): марок проставлено **9**, `parent_code` — **0** (в базе нет строк-подразделов: подразделы ИОС живут папками с `code=''`, а шифр `{base}-ИОС{N}.1` несёт том).
3. **Снимок К0-a** (`storage/domain/services/spine_sections.py`): `build_section_row` читает `state`, `origin`, `parent_code`, `canonical_mark`, `updated_at` из модели; добавлены `assigned_by_label`/`assigned_at` (заполнены только при `origin='assigned'`, у остальных `null`). Версия — по §7.1 без изменений формулы: `<schema>.<sha256(canonical_json факта)[:12]>`, поля наблюдения (`updated_at` строки, `generated_at`, сами `payload_version`) в хеш не входят.
4. **«Архив вместо удаления»** — новый доменный модуль `storage/domain/services/section_lifecycle.py`: `archive_section` (идемпотентно), `restore_section`, `remove_section` (правило §3.5 без прав) и `delete_section` (с проверкой прав). Правило: раздел с документами (включая корзину) или с назначениями уходит в `state='archived'`; раздел без фактов удаляется физически — законное удаление сохранено. Правило применено на всех путях удаления `Section`: `reset_project_structure` (`storage/domain/services/project_structure.py` — поштучно вместо `QuerySet.delete()`, в статистике новый ключ `archived_sections`) и админка (`SectionAdmin.delete_model`/`delete_queryset` + действие «Архивировать выбранные разделы»). Развёртывание шаблона/пресета теперь явно ставит `origin='preset'` и возвращает ранее архивный раздел в работу; `create_section()` ставит `origin='manual'` (и отвергает `assigned` — этот признак ставит только маршрут задания, пакет С14).
5. **Тесты:** `storage/tests/test_section_state.py` (28 тестов: обратимость миграции и backfill на реальных шаблонах кодов — подраздел в своём проекте, чужой проект, шифр тома с точкой, самый длинный родитель; архив/восстановление; удаление с документом → архив, с документом из корзины → архив, с назначением → архив, пустой → физическое удаление; отказы по правам; админка; `reset_project_structure`) и обновлённые контрактные тесты `external_api/tests/test_k0_sections_api.py` (значения приходят из БД: `origin` не выводится из пресета, `state`/`parent_code`/`canonical_mark`/`updated_at` читаются из модели, признаки задания только у `assigned`). Прогоны: `storage` — **1227 тестов, OK**; `external_api` — **70 тестов, OK**; `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected». Цикл на dev-базе `sod`: upgrade → `migrate --check` (без изменений) → downgrade до `0057` (26 строк целы, 7 новых колонок нет) → upgrade (26 строк, `active`/`preset`, 9 марок, 0 `parent_code`).

**1.32 (15.12.2026, два дефекта состава ПД-пресетов, найденные владельцем: Д6 «пересортица по типам объекта» и Д7 «подразделы ИОС в пресете», ветка `feat/stage-pp`).** Код и тесты правились, миграций нет (пресеты — константы кода, не данные БД).
1. **Д6 — линейные разделы больше не выдаются нелинейным типам.** `storage/domain/project_templates.py`: `PD_LINEAR_ONLY_CODES = ('ПО', 'ТКР', 'ЗС')` — единственная точка перечня; `_PD_NONPROD_SECTIONS` и `_PD_INDUSTRIAL_SECTIONS` строятся как `_sections_without_codes(PD_SECTIONS, PD_LINEAR_ONLY_CODES)`, а `LINEAR_PD_SECTION_CODES` собирается из того же кортежа (`'ПЗ', *PD_LINEAR_ONLY_CODES, 'ПОС', 'ООС', 'ПБ', 'ТБЭ', 'СМ', 'ИД'`), поэтому «код в линейном пресете, но не в линейном типе» кодом невыразимо. Целевые размеры достигнуты: **ПД 13 / 13 / 13 / 10** (было 16/16/16/10 — линейные разделы п. 3(2) ПП № 87 попадали в пресеты жилого, общественного и производственного типов, потому что дописаны в конец `PD_SECTIONS`), **ПП 5 / 5 / 5 / 5**, **РД 10 / 11 / 11 / 2** — без изменений. Справочник `PD_SECTION_CODES` остаётся **16**: коды не удаляются, они просто не выдаются пресетом чужого типа, и проект может завести их разделом вручную.
2. **Д7 — подразделы ИОС входят в снимок пресета.** `storage/domain/services/spine_sections.py`: `build_preset_snapshot` отдаёт подразделы строками `sections[]` — коды `ИОС1…ИОС6`, `parent_code='ИОС'`, `order` сплошной (подразделы сразу за разделом ИОС), `name` — из справочника подразделов (`Подраздел 5.N. …`), `canonical_mark = null` (марки ГОСТ у подразделов нет), `note = ''`; правила полей — те же, что у остальных строк (`build_preset_row` получил `parent_code`, раскрытие — `_preset_rows`). Подразделы появляются и у ПД, и у ПП (в ПП-пресет входит `ИОС`), у РД ИОС-ветки нет. **Пресет и развёртывание совпадают по построению:** схема кода вынесена в `subsection_code(section_mark, subsection)` (`storage/domain/project_templates.py`), её используют и `_populate_presets` (`{base}-ИОС{N}`, том `{base}-ИОС{N}.K`), и снимок. Дефект был тот же по классу, что чинился: К0-b отдавал `ИОС` одной строкой при том, что развёртывание создаёт шесть подразделов.
3. **§1.2 контракта — точки в коде раздела нет.** Код подраздела в пресете — `ИОС{N}` без точки; точка живёт только в шифре тома (`Folder.code` = `{base}-ИОС{N}.1`), а не в `section.code`. Новых нарушений формат `section.code` не получает. Замечание к отдельной правке контракта: буквальная формулировка §3.3.1 («любой `code` в `sections[]` пресета присутствует в справочнике стадии») после Д7 требует оговорки про строки с `parent_code` — их код выводится из справочника подразделов раздела, а не является кодом справочника. Контракт в этом шаге не правился.
4. **Тесты.** `storage/tests/test_project_templates.py`: `PRESET_EXPECTED_MARKS` (13/13/13/10, ПП 5, РД без изменений), `DEPLOY_SCOPE_EXPECTED_MARKS` (13/13/13/10, ПД+РД 21/21/21/12), `test_non_linear_pd_presets_have_no_linear_sections` (Д6), `test_preset_snapshot_stays_within_its_own_stage` (§3.3.1 для К0-b с подразделами, все 12 пар, включая ПП), новый класс `PresetSubsectionsTests` (Д7: строки ПД и ПП, наименования/порядок, совпадение кодов с фактом развёртывания у ПД и ПП, отсутствие подразделов у РД); `external_api/tests/test_k0_sections_api.py`: `test_all_pairs_match_presets_matrix` (сравнение с учётом подразделов), `test_pp_preset_pair_returns_five_codes` (пять кодов — строки верхнего уровня), `test_ios_subsections_are_child_rows_of_ios`, `test_rd_preset_has_no_ios_subsections`; `storage/tests/test_project_sections_selection.py` — размеры набора 13/13/13/10 и 21/21/21/12. Целевой набор: 109 → **117 тестов, все зелёные**; `storage` + `external_api` — **1262 теста, OK**; `manage.py check` — 0 issues; `makemigrations --check` — «No changes detected».

**1.31 (14.12.2026, выпуск контракта спайна ред. 2.4 — закрытие M1 вердикта аудита пакета С15, ветка `feat/stage-pp`).** `docs/SPINE_CONTRACTS_K1_K5.md` **синхронизирован редакцией 2.4** (14.12.2026): **требования не менялись**, изменено **описание фактического формата** — `PD` вместо `P` в контрактных значениях стадии и в `preset_key` (`P` — legacy-алиас только на чтении), ПП-пресет описан как реализованный вместо «планируемого», матрица пресетов — 12 комбинаций вместо 8, §9 строка С15 — «выполнено», **К2 — N/A** (маршрута `release-stage` в СОД нет). Требования, направления потоков, номера К0–К5 и решения владельца П1–П7 не менялись; новых требований редакция не вводит. Отчёт аудита, из которого выросла правка, — `docs/audit/2026-12-14-stage-pp.md` (замечание M1). Код, тесты и миграции не тронуты: правка документации.

**1.30 (14.12.2026, правки по вердикту приёмочного аудита пакета С15 — `CHANGES REQUIRED`, ветка `feat/stage-pp`, второй коммит).** Отчёт аудита — `docs/audit/2026-12-14-stage-pp.md`. BLOCKER нет; закрыты MAJOR M2/M3/M4 и MINOR m1–m7 (M1 — правка контракта — отдельным коммитом; закрыт выпуском ред. 2.4, см. запись 1.31).
1. **Валидация стадии на записи централизована (M2).** `storage/domain/stages.py`: `ensure_known_stage()` — **единственный валидатор стадии на записи**: нормализует legacy-алиас (`P` → `PD`) и проверяет перечень `STAGE_CODES`. Вызывается в `create_project()` (включая ветку восстановления проекта из корзины) и в `update_project()` **до** любых записей, поэтому проект с неканонической стадией не создаётся, а отклонённое обновление не меняет карточку. Неизвестное значение (`EP`/`ЭП`/`p`/`XX`) → `ValueError` с фактическим значением в тексте; `stage='P'` на записи сохраняется как `PD`. `create_project_from_template()` нормализует стадию перед вызовом сервиса — проверка остаётся одна.
2. **Форма редактирования не теряет значение вне перечня (M3).** `ProjectListView` прокидывает `stage_codes` (канонические коды) в контекст, `project_list.html` рисует для такой строки отдельный вариант «`<значение>` (legacy, вне перечня)» выбранным по умолчанию. Без этой ветки строка с legacy-кодом (например, `P` до применения `0057`) не совпадала ни с одним вариантом, браузер показывал «Не указана», а сохранение карточки (`ProjectEditView` передаёт `stage` всегда) обнуляло стадию. Порядок развёртывания зафиксирован: **`manage.py migrate` → рестарт приложения** (не наоборот): тогда код и данные одновременно уже на канонических кодах, и окно «старый код пишет `P` / читает `PP`» не открывается.
3. **`PP` + `deploy_scope='full'` запрещено (M4, решение владельца).** `storage/domain/services/section_selection.py`: `PRESET_SCOPES_BY_STAGE` (у ПП области `full` нет), `allowed_deploy_scopes(stage)` и `ensure_scope_allowed(deploy_scope, stage)` — **единственная** проверка пары «область × стадия». Её вызывают обе точки записи: `create_project_from_template()` (до создания проекта) и `deploy_preset_to_project()` (до разворачивания), поэтому отказ одинаков и ничего не пишет; текст ошибки называет область, стадию и допустимые области. Области `pd` и `rd` для ПП остаются доступными по отдельности. HTMX-фрагмент разделов (`ProjectSectionsFormView`) принимает необязательный `stage` и проверяет пару тем же правилом — недопустимый набор не предлагается. Форма создания проекта стадию не собирает (её задаёт область разворачивания: `pd` → ПД, иначе РД), поэтому `PP` через неё недостижим по построению.
4. **Смена стадии после развёртывания разрешена, состав не пересобирается (решение владельца, зафиксировано тестом).** `update_project()` меняет только `stage`: разделы, папки и `template_key` не пересоздаются, `0057` значения не трогает; `preset_key`/`origin` в К0-a считаются от **текущей** стадии проекта, поэтому у проекта, переведённого из ПД в ПП, ПД-разделы попадают в `origin="manual"`. Хранение фактически развёрнутой стадии пресета на проекте — **вне этого пакета** (вопрос из M4, отдельным шагом вместе с `preset_key`, если владелец его поднимет).
5. **Мелочи по тому же вердикту.** m1: `STAGE_CODES` в `section_selection.py` больше не мёртвый импорт — на нём построен `PRESET_SCOPES_BY_STAGE`. m2: удалён второй вход к нормализации `Project.normalize_stage` (единственная точка — `stages.normalize_stage()`/`ensure_known_stage()`). m3: терминология «П-пресет» → «ПД-пресет» в `project_templates.py`. m4: докстрока `normalize_stage` перечисляет фактических валидаторов записи и чтения (`choices` модели ничего не валидирует). m5: reverse `0057` при наличии строк `stage='PP'` пишет `warning` в лог миграции (данные не переносятся, откат не падает). m6: пять тестов на пробелы покрытия (ПП+`full` — создание и развёртывание, `stage='P'` → `PD` на записи, отказ `EP`/`ЭП`/`p`, К0-b `PP`+неизвестный тип → `404`, `project_stage=""` без стадии и типа объекта). m7: исправлено утверждение в `docs/PROGRESS.md`. Вне пакета: i2 (`project_stage=""` vs `null`) и i3 (лимит 800 строк `models.py`).

**1.29 (14.12.2026, стадия ПП и переименование ПД `P → PD`: пакет С15 контракта спайна, ветка `feat/stage-pp`).** Спека — `docs/SPINE_CONTRACTS_K1_K5.md`; на момент шага действовала ред. 2.3, затем **контракт синхронизирован редакцией 2.4** (§1.3, §1.3.1, §3.3.1, §9; см. запись 1.31): требования не менялись, изменено описание фактического формата.
1. **Модель `Project.stage` — единый перечень ПП / ПД / РД.** Значения и `STAGE_CHOICES` (`('PP','ПП')`, `('PD','ПД')`, `('RD','РД')`) живут в новом доменном модуле `storage/domain/stages.py`; `Project` берёт их оттуда (`STAGE_PP`/`STAGE_PD`/`STAGE_RD`/`STAGE_CHOICES`), константы `STAGE_P` больше нет. Поле остаётся `CharField(max_length=2, null=True, blank=True)` — схема БД не меняется, `varchar(2)` вмещает `PP`/`PD`.
2. **Legacy-алиас `P`.** `P` — единственный допустимый алиас ПД и принимается только **на чтении**; `normalize_stage()` в `stages.py` — **единственная точка нормализации**, через неё проходят матрица `PRESETS`, `TEMPLATE_BY_STAGE`, области разворачивания, `project_stage`/`preset_key` в К0-a и стадия в пути К0-b. Наружу отдаётся только `PD` (`P:…` не отдаётся никогда); на записи значение нормализуется до сохранения.
3. **ПП-пресет** — 4 пары `('PP', <object_type>)` по 5 кодов `ПЗ, ПЗУ, АР, КР, ИОС` (ПП № 87 в облегчённом объёме). Структура ПП — ПД-ветка шаблона `PD_87`: `is_pd_branch(stage)` — единственная точка решения, поэтому корень «ПД», подразделы ИОС и том «Часть 1» для ПП такие же, как у ПД. Стадию ПД-части разворачивания задаёт проект (`preset_stages`), область `deploy_scope` остаётся осью частей шаблона (`'pd'` = ПД-часть).
4. **Переименование значений** — data-миграция `storage.0057_rename_project_stage_p_to_pd`: `AlterField` (только `choices`) + `RunPython` forward `'P'→'PD'`, reverse `'PD'→'P'`; `PP`/`RD`/`NULL` не трогаются (`PP` до-миграционного эквивалента не имеет — зафиксировано в докстроке reverse). Цикл upgrade → `--check` → downgrade до `0056` → upgrade пройден на dev-базе.

**1.28 (14.12.2026, выбор разделов при старте проекта + подписи типа объекта, ветка `feat/project-start-sections`).** Требование владельца: «при старте проекта … внутри наборов выбрать или отключить отдельные разделы/марки комплектов с помощью чек-боксов».

1. **Набор разделов — пара «стадия (состав) × тип объекта».** Единственная точка знания о наборе и о допустимости выбора — доменный модуль `storage/domain/services/section_selection.py`: `scope_section_choices(object_type, deploy_scope)` (кортеж `code`/`name`/`stage`/`stage_label` в порядке пресета для чекбоксов формы), `scope_section_codes`, `normalize_selected_section_codes` (выбор по справочнику пары), `normalize_template_selected_codes` (выбор по набору шаблона `pd`/`rd`/`sections`), `ALL_SECTIONS` — явный маркер «весь набор».
2. **Сервис создания принимает выбор.** `create_project_from_template(..., section_codes=ALL_SECTIONS)` валидирует набор **до** создания проекта: пустой выбор → `ValueError` «Выберите хотя бы один раздел…», код вне набора пары/шаблона → `ValueError` «Разделы вне набора…». Выбор применяется на обоих путях: пресетном (`_populate_presets` — фильтр пунктов пресета по стадии) и шаблонном (`_ensure_project_sections`/`_populate_project_template` — фильтр марок ПД/РД и их папок). Обратная совместимость объявлена сигнатурой: `ALL_SECTIONS` (и `None` как её синоним) = весь набор шаблона/пресета — поведение команд, API и тестов, которые выбор не передают, не изменилось; пустая последовательность — это уже пользовательский выбор и отказ, а не «по умолчанию весь набор».
3. **Форма создания проекта.** После выбора типа объекта и состава (П / РД / П+РД) в модалке «Новый проект» показывается прокручиваемый список разделов набора с чекбоксами, все отмечены по умолчанию. Перерисовка при смене типа объекта или состава — HTMX-фрагмент `GET /projects/create/sections/` (вьюха `ProjectSectionsFormView`, шаблон `_project_sections.html`), как у существующих форм (`folder_create_form`/`folder_suggest`): страница не перезагружается, введённые шифр/название/заказчик не теряются. Пока тип объекта — «Не указан», список пуст и маркер `sections_submitted` не отправляется: проект создаётся без разделов (прежний путь). Кнопка «Снять все / Отметить все» — делегированный обработчик в `project_list.html`.
4. **Подписи типа объекта** (`Project.OBJECT_TYPE_CHOICES`) согласованы со словом «объект»: «Жилой», «Общественный», «Производственный», «Линейный» (коды прежние — `residential`/`public`/`industrial`/`linear`, они входят в контракт спайна). Миграция `storage.0056_alter_project_object_type` — AlterField label-only, схема БД не меняется. Шаблон формы берёт подписи из `OBJECT_TYPE_CHOICES` (`object_type_choices` в контексте реестра), а не хардкодит их.
5. **Границы.** Модель `Section` и структура данных не менялись (раздел по-прежнему принадлежит проекту). Контур циклов `waves/` и модели `Document`/`Issue` не тронуты. Новый маршрут добавлен в `storage/adapters/urls.py`; `static/js/sw-bypass-list.js` не изменился — префикс `/projects/` уже в списке network-only (проверено `python scripts/build_design_tokens.py --check`).
6. **Тесты.** `storage/tests/test_project_sections_selection.py` (23 теста): набор и размеры по всем 12 комбинациям «состав × тип» совпадают с `PRESETS`; снятая галочка → раздел и его папки не созданы; порядок отмеченных разделов — порядок пресета; `ALL_SECTIONS`/`None` → весь набор; пустой выбор, посторонний код и код чужой стадии → отказ без создания проекта; выбор без типа объекта → отказ; фильтрация шаблонного пути; HTMX-фрагмент (состав, смена типа, пустое состояние, ошибка типа); форма (частичный выбор, пустой выбор, чужой код, отсутствие маркера, повторная отправка без дублей).

**1.27 (12.12.2026, спайн К0 — правки по живому прогону с ГИП-Ассистентом, ветка `feat/spine-k0`).** Два расхождения, найденные не тестами, а обменом с приёмником:
1. **BLOCKER: пустой `object_type`.** При `Project.object_type = None` снимок К0-a отдавал `object_type: ""` (`storage/domain/services/spine_sections.py`), приёмник отклонял **весь** пакет («пустое значение»), проект не синхронизировался; первый живой pull был отвергнут именно так. Теперь `object_type` и `preset_key` — `null` (ключи остаются в конверте): `null` — факт «у проекта тип не заполнен», `""` — не факт и не член перечня `OBJECT_TYPE_CHOICES` (контракт §3.1, §2.3/П3 «честное отсутствие»). К0-b для такой пары по-прежнему `404`. Страж — `SectionsSnapshotApiTests.test_project_without_object_type_returns_valid_snapshot`.
2. **Пресеты писались не на языке разделов проекта.** `PRESETS` использовали обозначения другой системы (РД-пресет `residential` — 24 марки: `ГП`, `ХС`, `ТМ`, `ЭС`, `ЭМ`, `ЭО`, `ПС`, `ОС`, `РТ`, `ОГЗ`, `ГСН`, `ГСВ`, `НВК`, `ТС`, `ЭН`…), которых в проекте не бывает: `Section.code` — это 13 разделов ПП № 87 плюс 11 марок ГОСТ Р 21.101-2026 (22 кода с `COMMON`), пересечение с пресетом было всего 9 кодов. Предустановка при создании проекта поэтому не могла его наполнить. Введён справочник `PROJECT_SECTION_CODES` (`PD_SECTION_CODES` + `RD_SECTION_CODES`) и правило: **пресет — подмножество справочника своей стадии**. Итог: П 13/13/13/7 (линейный — только существующие коды `ПЗ`, `ПОС`, `ООС`, `ПБ`, `ТБЭ`, `СМ`, `ИД`), РД 10 (жилое, без `ТХ`) / 11 / 11 / 2 (`СС`, `АК`). Инвариант «каждый код пресета существует как раздел модели» закрыт `PresetCodeDictionaryTests`.
3. **Не выдумано, а вынесено владельцу:** коды ПП № 87 п. 3(2) `ПО`, `ТКР`, `ЗС` и линейные марки РД `АД`, `ПЖ`, `ЭВ`, `ЭК`, `НВ`, `НК`, `ГСН`, `ГСВ`, `ТС`, `ЭН` в справочнике проекта отсутствуют — пресеты их не содержат; вопрос «расширять ли справочник разделов» открыт (см. `docs/PROGRESS.md`, запись 12.12.2026).
4. Миграций нет: `PRESETS` — константы кода, не данные БД; в живом справочнике `Section.code` старых обозначений нет (проверено запросом к dev-БД: 22 кода, ни одного из старого набора). `manage.py check` — 0 issues, `makemigrations --check --dry-run` — «No changes detected». Маршруты не добавлялись, `static/js/sw-bypass-list.js` не менялся.

**1.26 (12.12.2026, СОД-сторона спайна, этап Э2 «Основание»: К0 + единый конверт, ветка `feat/spine-k0`).** Реализовано по контракту `docs/SPINE_CONTRACTS_K1_K5.md` ред. 2.1:
1. **К0-a** — `GET /api/v1/projects/{code}/sections/`, схема `k0-sections-v1`, scope `projects:read`, изоляция по `ApiToken.company` (чужой проект → `404`). Полная выдача без пагинации, предел снимка 200 строк → `500 internal_error`.
2. **К0-b** — `GET /api/v1/section-presets/{stage}/{object_type}/`, схема `k0-preset-v1`, scope `projects:read`; пресет адресуется **парой** «стадия + тип объекта» (`PRESETS`, 12 комбинаций: `PP`/`PD`/`RD` × 4 типа объекта), неизвестная пара → `404`.
3. **Домен.** Вся сборка снимков — `storage/domain/services/spine_sections.py` (реэкспорт в `__init__.py`): канонический JSON, версия факта `schema.<sha256[:12]>`, сортировка `order asc, code asc`, `canonical_mark` из `CANONICAL_MARKS`. Вьюхи тонкие.
4. **Единый конверт ошибок (П4)** — `external_api/exceptions.py`: `{status, code, error, details?, errors}` на весь `/api/v1/`; код из §2.3 (`unauthorized`, `forbidden`, `not_found`, `validation_error`, `internal_error`, …), ключ `errors` — переходное дублирование для потребителей 4A–4D на одну редакцию.
5. **`501 not_implemented` (П3)** — объявленные, но не обеспеченные источником контракты К4 (`/projects/{code}/speed/`) и К5 (`/projects/{code}/presentations/`) отвечают `501`; пустой успешный ответ не отдаётся. Полные К4/К5 — этап Э7, К2/К3 — следующие этапы.
6. **Пробелы, известные на этом шаге (нужны шагом С3, миграция).** У `Section` нет полей `state`, `parent_code`, `canonical_mark`, `origin` и времени изменения: снимок отдаёт `state="active"` (механизма архивации ещё нет), `origin` — производная «код есть в пресете пары → `preset`, иначе `manual`», `parent_code=null`, `updated_at` = момент наблюдения факта. Реестр `spine_external_id` (Ф2.3) и миграция `ApiToken.Scope` (С9) на этом шаге не вводились.
7. **Тесты.** `external_api/tests/test_k0_sections_api.py` — 24 контрактных теста: форма и обязательные поля обеих схем, сортировка, `payload_version` (стабильность и рост при изменении), `origin`/`canonical_mark`, негативы (чужой/неизвестный проект, отсутствующий токен, неверный scope, предел снимка), конверт ошибок, `501` для К4/К5. Миграций нет (`makemigrations --check --dry-run` — «No changes detected»), `manage.py check` — 0 issues. Следствие: новый маршрут попал в `static/js/sw-bypass-list.js` (перегенерация `scripts/build_design_tokens.py`, тест-страж `test_td3_js_critical`).

**1.25 (11.12.2026, пакет Ф0.2, правки по приёмочному аудиту — CHANGES REQUIRED, ветка `f02-cycle-readiness`).** Закрыты найдённые дефекты доставленного контура:
1. **Назначение руководителя раздела через UI (BLOCKER).** Шаблон вкладки «Участники проекта» перебирал несуществующую переменную `leader_sections` вместо контекстной `leader_free_sections` (`waves/adapters/section_views.py`), из-за чего `<select>` разделов был пуст. Имена приведены к согласию, добавлено пустое состояние «Все разделы уже закреплены». Страж — тест на **отрендеренную форму** (`<option value="<pk>">`), а не на POST: POST в обход формы этот класс дефектов не ловит.
2. **Границы чтения руководителя группы.** `my_sections` / `section_tasks` (`waves/domain/section_work.py`) проверяли только `SectionAssignment`; добавлена проверка роли профиля `group_leader`. Право по-прежнему даёт только **пара** «роль + назначение» — та же доктрина, что в `is_section_leader` и `check_write_permission`; фильтр `?mine=1` на вкладке «Задания» больше не расширяет чтение в обход ACL `list_tasks`.
3. **Граница компании на странице шаблонов.** Разделы для формы ограничены `get_accessible_projects(user)` (`waves/adapters/dod_views.py`); раздел из POST, недоступный пользователю, игнорируется — шифры проектов чужих компаний в интерфейс не попадают.
4. **`PROTECT` в контуре комплекта.** `remove_planned_cycle` (`waves/domain/services.py`) отказывает с текстом «в нём есть предъявляемые комплекты (N) — удалите черновики» вместо необработанного `ProtectedError` → 500; тот же риск в `create_demo_project --reset` снят удалением комплектов демо-проекта до `project.delete()` (`_drop_increments_for_removal`).
5. **Права пунктов гейта без N+1.** Введён `close_dod_item_rights(user, project)` — предрасчёт доступа к проекту, роли, членства ГИПа и назначений на разделы один раз на запрос; `can_close_dod_item(user, dod_item, rights=None)` принимает его (без аргумента считает сам, как раньше). Карточка комплекта берёт прогресс и число открытых пунктов из уже загруженного списка, `_ready_refusal` не пересчитывает агрегаты. Тело матрицы прав не менялось.
6. **Тесты.** Файл `waves/tests/test_increment_views.py` (981 строка > предела 800, `AGENTS.md`) разбит на `test_increment_views.py`, `test_section_leaders_views.py`, `test_dod_template_views.py`, `test_increment_admin.py` + общая база `increment_ui_base.py`; тесты бюджета запросов сравнивают два замера между собой (было «меньше 60»), добавлены тесты `PROTECT` (`DocumentVersion` в составе, цикл с комплектом) и поле комментария пункта гейта в форме. Модели `Document`/`Issue` не менялись, миграций нет.

**1.24 (11.12.2026, пакет Ф0.2 «Комплект и контроль готовности», ветка `f02-cycle-readiness`):** вторая половина пакета — интерфейс и админка контура. UI: блок «Комплекты» в карточке цикла (статус-чип, имя, прогресс гейта «3/7», HTMX-модал сборки с поиском версий), карточка комплекта (`waves/increment_detail.html`: состав документа/версия/дата, чек-лист контроля готовности с кнопками **по правам** через `can_close_dod_item`, блок «Замечания комплекта» из открытых замечаний документов состава, кнопка «Готов» с текстом отказа `require_dod_complete`), страница «Шаблоны контроля готовности» (список, создание, правка пунктов, включение/выключение активного, подсказка «правка шаблона не меняет уже собранные комплекты»), блок «Руководители разделов» на вкладке «Участники проекта» (назначение/снятие сервисами Ф0.1, флажок ГАП только для АР), кнопки «Принять работу»/«Назначить исполнителя» и фильтр «задания моего раздела» на вкладке «Задания». Маршруты (`waves/adapters/urls.py`): `increments/new|detail|items/add|items/<id>/remove|dod/<id>|ready|delete`, `dod-templates/…`, `section-leaders/…`, `tasks/<id>/accept|assignee`. Вьюхи разложены по файлам (`common.py`, `increment_views.py`, `dod_views.py`, `section_views.py`) из-за предела 800 строк. Добавлен сервис `assign_task_assignee`/`can_assign_task_assignee`/`task_assignee_choices` (`section_work.py`) — в таблице §2.2 п. 4 его нет, но кнопка «Назначить исполнителя» без него недостижима (восполнение пробела спеки). Админка новых моделей (`waves/admin.py`): осмысленные `list_display`, статус комплекта, пункты гейта, шаблоны и их пункты, позиции состава и журнал статусов — только чтение; добавление и удаление закрыты (номера, снимок гейта и пересборка пунктов готовности — только сервисы). Заказчик отсечён `can_view_increments`: прямые URL → 403, чужая компания → 404. Тесты: `waves/tests/test_increment_views.py` (66 тестов). Модели `Document`/`Issue` не менялись.

**1.23 (10.12.2026, ветка `refactor/remove-pdo`, правка по аудиту — находка F1):** `can_view_object_dossier` (`mail/domain/services.py`) возвращён к исходной узости: безусловный гейт роли — только `admin`. В 1.22 он был заменён набором `gip`/`manager`/`admin`, и это молча расширяло доступ — любой ГИП/РО компании открывал досье **любого** объекта, тогда как до правки он попадал в досье только как владелец ящика или ответственный задания (эти основания сохранены). Удаление роли `pdo` круг лиц, видящих досье объекта, не меняло: было `pdo` + `admin`, стало `admin`. Тесты: `test_p6a.py::DossierAndTasksTests::test_dossier_closed_for_gip_without_mailbox_or_task` (ГИП и руководитель отдела вне ящика и вне заданий → 403, ГИП-владелец ящика → 200) и `test_dossier_open_for_owner_assignee_and_admin`.

**1.21.3 (10.12.2026, правки по повторному аудиту Ф0.1 — MAJOR «каскад проекта/компании даёт необработанный `ValidationError`»).** Единый сторож удаления цикла — сигнал `pre_delete`, статус перечитывается из БД под `select_for_update` (TOCTOU: устаревший инстанс в памяти `planned`, в БД `in_progress` — отказ); избыточные дубли сигнала (`WaveQuerySet.delete()`, `Wave.delete()`) удалены — их отключение не ломало ни одного теста, наблюдаемого эффекта они не добавляли. Каскад в админке (`storage.admin.WaveCascadeGuardMixin`) больше не даёт 500 и не блокирует законные сценарии: страница отказа с перечнем циклов вне `planned` (`get_deleted_objects`), перехват доменного `ValidationError` в `delete_model`/`delete_queryset`, снятие ложного `perms_needed` по `Wave`/`WaveStatusLog` (из-за него ранее запрещался и каскад с плановыми циклами). Команда `create_demo_project --reset` перед удалением возвращает живые циклы демо-проекта в `planned` с записью в `WaveStatusLog` (`_replan_waves_for_removal`). Новые тесты: TOCTOU, смешанные статусы в массовом удалении, положительный каскад с плановым циклом, отказ админки для проекта и компании без 500 (штучно и массово), `--reset` с запущенным циклом.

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
│   │       ├── workflow.py                # этапы ЖЦ документа, FSM статусов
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
├── waves/                 # КОНТУР ЦИКЛОВ (веха Ф0, ТЗ 4.0 R1/R2/R3/R8-1/R22)
│   ├── domain/
│   │   ├── models.py      # Wave, WaveStatusLog (Ф0.1); Increment, IncrementItem,
│   │   │                  # IncrementStatusLog, DoDTemplate, DoDTemplateItem, DoDItem (Ф0.2)
│   │   ├── services.py    # Ф0.1: create_wave, start_cycle, move_cycle_to_review,
│   │   │                  # close_cycle, remove_planned_cycle, assign_task,
│   │   │                  # assign_section_leader, remove_section_leader, is_section_leader
│   │   ├── increments.py  # Ф0.2: create_increment, add_item, remove_item, set_dod_item,
│   │   │                  # require_dod_complete, mark_ready, delete_draft_increment,
│   │   │                  # increment_issues, can_close_dod_item (rights=…),
│   │   │                  # close_dod_item_rights, list_wave_increments
│   │   ├── dod.py         # Ф0.2: шаблоны контроля готовности (create/update/activate)
│   │   └── section_work.py# Ф0.2: accept_section_work, create_section_task, section_tasks
│   │                      # (роль group_leader + назначение на раздел)
│   ├── adapters/          # Ф0.1: views.py (цикл), tab.py, urls, common.py;
│   │                      # Ф0.2: increment_views.py (комплект и гейт), dod_views.py
│   │                      # (страница шаблонов), section_views.py (руководители разделов,
│   │                      # приёмка работы, назначение исполнителя)
│   ├── templates/waves/   # вкладка «Циклы», HTMX-форма, карточка цикла; Ф0.2:
│   │                      # _increment_form.html, increment_detail.html,
│   │                      # dod_templates.html, _dod_template_form.html
│   ├── migrations/        # 0001_initial (Wave), 0002_increment_dod_and_templates,
│   │                      # 0003_seed_dod_template (сид активного шаблона)
│   └── tests/             # сервисы и UI контура циклов (UI — тематические модули:
│                          # increment_views, dod_template_views, section_leaders_views,
│                          # increment_admin + общая база increment_ui_base)
│                          # Бизнес-логика Ф0.2 разложена по тематическим модулям
│                          # (increments / dod / section_work) из-за предела 800 строк на
│                          # файл (AGENTS.md 1.4); ``services.py`` остался модулем цикла Ф0.1.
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
| stage | CharField(2), null/blank, choices `PP`/`PD`/`RD` | Стадия проекта (контракт спайна §1.3); legacy-код `P` нормализуется до `PD` при записи (`storage.domain.stages`) |
| object_type | CharField(20), null/blank, choices `residential`/`public`/`industrial`/`linear` | Тип объекта проекта (§3.1). `null` — тип не задан: `""` не отдаётся никогда (2.2). Правда СОД: значение задаёт человек, ГИП получает его pull'ом (К0-a) |
| object_type_source | CharField(10), null/blank, choices `sod`/`gip`, default `sod` | Кем задано значение типа объекта (§3.1/§3.7, 2.3): `sod` — человеком в СОД (норма), `gip` — разовым заданием ГИП; `null` — значения нет. Ручная правка значения возвращает `sod` |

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
| parent_code | CharField(20), null/blank | Код раздела-владельца: для подраздела — раздел, внутри которого он лежит (`ИОС3` → `ИОС`); `null` — верхний уровень (§3.2 контракта спайна) |
| canonical_mark | CharField(10), null/blank | Марка по `CANONICAL_MARKS` (ГОСТ Р 21.101-2026); `null` — соответствия нет, у подразделов всегда `null` |
| state | CharField(10), choices `active`/`archived`, default `active` | Состояние раздела. Архив вместо удаления (§3.5): факты на архивный код остаются валидными, снимок К0-a отдаёт строку с `state="archived"` |
| origin | CharField(10), choices `preset`/`manual`/`assigned`, default `preset` | Происхождение: из предустановки / добавлен в СОД вручную / заведён заданием ГИП (маршрут задания — `POST /projects/{code}/assignments/sync/`, пакет С14). Ручная правка раздела (`rename_section`) переводит `assigned` в `manual` и очищает пару `assigned_*` (§3.7) |
| assigned_by_label | CharField(255), null/blank | Кем задано (отображаемое имя, не UUID) — только для `origin="assigned"` (с контракта 2.3) |
| assigned_at | DateTimeField, null/blank | Момент задания — только для `origin="assigned"` |
| updated_at | DateTimeField, auto_now | Момент изменения факта строки; снимок К0-a отдаёт его как `updated_at` строки |

**Уникальность:** (project, code). **Индексов по `state` / `parent_code` нет намеренно:** выборки разделов всегда идут с префиксом проекта (его обслуживает уникальный индекс `(project, code)`), разделов в проекте ≤ ~60, а `parent_code` — читаемый факт строки, не условие поиска.

**Жизненный цикл раздела** — `storage/domain/services/section_lifecycle.py`: `archive_section()` / `restore_section()` / `delete_section()`. `delete_section()` вызывает `remove_section()`, который по §3.5 переводит раздел в архив, если у него есть документы (в том числе в корзине) или назначения, и удаляет физически только пустой раздел. Правило применяется на всех путях удаления (сервис пересоздания структуры, админка).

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
| role | CharField(20), choices | admin, manager, gip, group_leader, developer, checker, normocontrol, customer, contractor, viewer (**10 значений в коде**; `group_leader` — миграция `storage.0054_designtask_wave_sectionassignment`, Ф0.1; удаление `pdo` — миграция `storage.0055_alter_userprofile_role`, 10.12.2026) |
| allowed_sections | ManyToMany → Section, blank | Разделы, куда можно писать |
| demo_expires_at | DateTimeField, null=True, blank=True, db_index=True | Срок демо-доступа «Демо-доступ до» (миграция `storage.0075_userprofile_demo_expires_at`, 1.78); ставит `POST /api/v1/demo-access/` (now + 30 дней), `NULL` — не демо; по сроку деактивирует команда `deactivate_expired_demos` (§6.2) |

**Число ролей: 10 в спеке 4.0 = 10 в коде.** Канонический перечень штатных ролей — **10**: admin, manager, gip, group_leader, developer, checker, normocontrol, customer, contractor, viewer (ТЗ 4.0 §3.2, MASTER_SPEC 4.0 §2.1). Роль `pdo` («инженер ПДО») **удалена** 10.12.2026 по решению владельца: почтовый контур ведётся каждым сотрудником самостоятельно (почта у каждого своя), выделенный оператор почты не нужен. Удаление: `UserProfile.ROLE_CHOICES` без `('pdo', 'Инженер ПДО')`, миграция `storage.0055_alter_userprofile_role` (AlterField, label-only); права почтового контура сведены к `MAIL_OPERATOR_ROLES` = gip/manager/admin (§10.5). Пользователей с `role='pdo'` в базе не было (проверено перед правкой), конвертация значений не потребовалась.

**Правила ролей (ГОСТ, T11-ROLES):**
- admin (Администратор) — всё (в рамках своей компании); оператор почтового контура.
- manager (Руководитель) — системная роль организации (назначается владельцем/администратором компании): утверждение РВИ, чтение документов организации, создание замечаний; оператор почтового контура (смена категории, «Спам», конвертации, ручной сбор, дашборд почты).
- gip (ГИП) — всё в своих проектах; оператор почтового контура (смена категории, «Спам», конвертации, ручной сбор, дашборд почты).
- group_leader (Руководитель группы) — штатная роль со стороны дисциплины проектирования (решение владельца, ТЗ 4.0 R22; миграция `storage.0054`): действует **только в рамках назначенных ему разделов** — назначение `SectionAssignment` (проект × раздел), хелпер `is_section_leader`; пишет в WIP назначенных разделов, читает документы проектов, где он участник; создание и смена статусов цикла — нет. **Права даёт только пара «роль профиля + назначение»:** `is_section_leader` требует роль `group_leader` **и** назначение на раздел (так же, как `check_write_permission`), поэтому назначение, созданное в админке участнику без роли, прав не даёт — флаг и матрица прав не расходятся (правка по аудиту 10.12.2026). Обязанности (выдача замечаний, человеко-часы по группе, согласование заданий смежникам) подключаются в Ф0.2 и позже — см. 1.21.1.
- developer (Разработчик) — пишет только в allowed_sections (WIP), читает всё в своих проектах.
- checker (Проверяющий) — только чтение, создаёт и закрывает замечания.
- normocontrol (Нормоконтроль) — только чтение, создаёт и закрывает замечания.
- pdo (Инженер ПДО) — **роль удалена 10.12.2026** (решение владельца; миграция `storage.0055`). Права почтового контура К10 — смена категории и «Спам»/восстановление писем, конвертации «письмо → задание/документ», «Перенаправить» и ответ из задания, ручной сбор почты, дашборд почты — перешли к оператору почты: ГИП, руководитель, администратор (`MAIL_OPERATOR_ROLES` в `mail/domain/services.py`, §10.5). Отдельного правила чтения «документы из писем своей компании» больше нет: оператор почты читает документы по общей матрице прав ядра.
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

**Печать и аннулирование (W4-3):** `/rvi/<id>/print/` — печатная форма 9 (первый лист) и 9а (последующие), A4 книжная; `/rvi/<id>/print/pdf/` — экспорт PDF (reportlab). Наименования граф дословно, графы 1–8: 28/45/52/11/14/88/10/29 мм, графы 13–16 — прочерки. Графа 2 сокращает базовую часть обозначений со второго документа (пример ГОСТ: «2345-12-АР; КЖ; ОВ»); содержание повторяется по каждому документу с подчёркнутым обозначением и разделительной линией, продолжение — на листах 9а. Даты подписей — две последние цифры года. Аннулирование РВИ — POST-действие карточки; аннулированное РВИ только просматривается. Форма 10 (таблица регистрации изменений, прил. М) — `/documents/<id>/changes-table/` и `.pdf`, строки по версиям с `change_number` и обозначением РВИ; графы листов берутся из сущности листа (Ф2.1, R20 — §3.2.4.4, `VersionSheetChange` + реестр `DocumentSheet`): где данных нет, печатается «нет данных» с оговоркой при показе, прочерк остаётся только там, где данные введены и листов этого вида в изменении нет.

**Формы 9 и 10 не выпускаются для изменений версий «В разработке»** — решение владельца 16.12.2026 (п. 1.66). Для документа в состоянии `wip_*` форма 10 печатает лист с причиной вместо таблицы, а форма 9/9а по РВИ не печатается, если **хотя бы один** документ этого РВИ «В разработке»: HTML показывает лист «Форма 9 (приложение К) не формируется» с причиной, PDF — такой же лист через `build_form_not_applicable_pdf`. Единственный источник правила — `change_permission_print_blocked_reason()` (форма 9) и `change_table_unavailable_reason()` (форма 10) в `storage/domain/services/sheet_registry_policy.py`; пустой бланк с прочерками сознательно не печатается — он читался бы как ошибка данных. Для «Согласование», ранее утверждённого и `archived` документа печать прежняя.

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

**Принадлежность документу и закрытие человеком (1.71, решение владельца 22.12.2026).** Замечание принадлежит **документу** (`Issue.document`, CASCADE), а не циклу: `version` и `presentation` — необязательные уточнения (`SET_NULL`), цикл читается через `presentation.wave`. Замечание остаётся за документом до полного снятия (`CLOSED`) или аннулирования (`CANCELLED`) человеком — независимо от цикла. Смена цикла (`assign_issue_to_presentation`, предъявление в следующем цикле), возврат замечаний в следующий цикл (`waves.domain.presentation_returns.return_remarks`, R8-2) и переприём статус **не меняют** и записей о закрытии не создают. `DONE` («Выполнено») закрытием не является. Единственная точка закрытия — `update_issue_status()`; она пишет `closed_at`/`closed_by` и **неизменяемую** строку журнала `IssueClosureLog` (модель в `issues/models.py`, миграция `issues.0013`): `issue`, `status` (`CLOSED`/`CANCELLED`), `previous_status`, `closed_by` (`SET_NULL`), `closed_at`; повторное открытие обнуляет `closed_*`, но строку журнала не стирает. Чтение для карточки — `document_remarks()` / `decorate_issue_lifecycle()` / `issue_lifecycle_state()` (`storage/domain/services/issues.py`): карточка документа показывает `cycle_label` («Цикл N» / «Вне цикла») и `closure_label` («Снято (закрыто) — кто, когда»). Дословная формулировка владельца — `docs/ISSUE_LIFECYCLE.md`.

**Запрет закрытия через внешний канал и неизменяемость журнала (1.72, решение владельца 22.12.2026).** Дословно: «Внешний канал (интеграционный шлюз) может сам прислать замечанию статус "закрыто" или "аннулировано". закрытие через него запрещаем.» Канал синхронизации замечаний (`external_api` `POST /api/v1/projects/<code>/issues/sync/` → `storage.domain.services.api_gateway.sync_issues`) статусы `CLOSED`/`CANCELLED` не применяет: элемент уходит в `rejected[]` ответа `200` с кодом `closing_forbidden_by_external_channel` (замечание не создаётся и не меняется), остальные элементы принимаются; правило — `external_channel_status_rejection()` в домене. Журнал `IssueClosureLog` неизменяем на трёх уровнях: `save()`/`delete()` экземпляра, `IssueClosureLogQuerySet` (`update`/`delete`/`bulk_create`/`bulk_update` → `ValueError`), админка (`has_add/change/delete_permission=False`); `Issue.status` в админке — только чтение. Удаление замечания со следом закрытия запрещено (`delete_issue`, кроме суперпользователя) — вместо него аннулирование; каскад при уничтожении замечания/документа целиком остаётся (осознанная граница: следа без объекта нет). Автор закрытия фиксируется дважды: FK `closed_by` (`SET_NULL`) и снимок `closed_by_name` (миграция `issues.0014`).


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
| embedding_space | CharField(160), blank, default='', db_index=True | Пространство эмбеддингов (R1, план v2 §2.3): канонический идентификатор `модель:размерность` (см. ниже); поиск фильтруется по нему; бэкфилл — миграция `ai_checks.0016`; длина 160 — миграция `ai_checks.0017` (m-1: модель 100 символов → 123–125 символов) |

**Пространство эмбеддингов (R1, T3 плана v2).** Поле `embedding_space` (`CharField(160)`, `blank`, `default=''`, `db_index=True`; до правок аудита P1 было 120 — увеличено миграцией `ai_checks.0017`, m-1) есть у `InternalChunk` **и** `ProjectDocumentChunk`: векторы разных моделей эмбеддингов несравнимы даже при одинаковой размерности, поэтому чанк помечается канонической строкой `embedding_space(provider, model, dim)` (`ai_checks/domain/ai_settings.py`), а поиск фильтруется по ней. Запись пространства на чанки (`index_document`/`index_project_document`) и передача фильтра из `rag_answer` — T6 плана v2: значение берётся из `service.space` через `getattr(..., 'space', '')` (у DI-моков без `space` поле остаётся пустым, фильтр не добавляется); бэкфилл существующих чанков — миграция `ai_checks.0016` (правила §2.3.8 плана: `InternalChunk` — по тегу `document.embedding_model`, `ProjectDocumentChunk` — системное пространство на момент миграции). Ограничения: фильтр работает после HNSW-сканирования; global-источники живут в системном пространстве и не видны компании с другим пространством; смена пространства требует переиндексации.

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

#### CompanyAISettings (ИИ-контур, T2 плана v2 — «ИИ компании»)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| company | OneToOne → Company, on_delete=CASCADE, related_name='ai_settings' | Одна запись на компанию; нет записи — системные настройки `AI_*` |
| llm_use_system | BooleanField, default=True | «Использовать системные настройки LLM» (возврат к системной конфигурации; значения компании остаются в строке) |
| llm_provider | CharField(24), choices | `gigachat` (GigaChat), `openai_compatible` (OpenAI-совместимый); по умолчанию `gigachat` |
| llm_model | CharField(100), blank | Пусто = системная модель (`gigachat`); для `openai_compatible` обязательна (валидация формы T7 / резолвер T4) |
| llm_api_key_encrypted | TextField, blank | Только Fernet-токен (`AI_SECRET_KEY`); открытый ключ запрещён и `save()` его отклоняет |
| llm_base_url | CharField(255), blank | `gigachat`: пусто = `AI_GIGACHAT_API_BASE_URL`; `openai_compatible`: обязателен (https, включает версию, напр. `https://api.example.com/v1`) |
| embedding_use_system | BooleanField, default=True | «Использовать системные настройки эмбеддингов» |
| embedding_provider | CharField(24), choices | `cloudru`, `gigachat`, `openai_compatible`; по умолчанию `cloudru` (ONNX компании не предлагается — системный путь) |
| embedding_model | CharField(100), blank | Пусто = системная; для `openai_compatible` обязательна |
| embedding_api_key_encrypted | TextField, blank | Только Fernet-токен; для `gigachat` пусто → ключ LLM компании |
| embedding_base_url | CharField(255), blank | `cloudru`/`gigachat`: пусто = системный; `openai_compatible`: обязателен |
| updated_by | FK → User, null=True, on_delete=SET_NULL | Кто менял настройки |
| created_at / updated_at | DateTimeField | Аудит |

**Правила:** (1) ключи провайдеров хранятся только Fernet-токенами — шифрование/расшифровка в `ai_checks/domain/crypto.py` (общий механизм — `sod_core/secret_box.py`, ключ — `settings.AI_SECRET_KEY`; без ключа fail-closed), `CompanyAISettings.save()` отклоняет не-Fernet значение поля ключа (`ValidationError`), в админке поля ключей исключены из формы, в UI — только маска «ключ задан/не задан» (`llm_key_set`/`embedding_key_set`); базовые URL компании (`llm_base_url`/`embedding_base_url`) в админке — `readonly_fields` (ввод — через форму T7), `save_company_ai_settings` проверяет их синтаксис/allowlist до записи (`validate_company_base_url`, M-1); (2) размерность эмбеддингов в модели не хранится — всегда `settings.AI_EMBEDDING_DIM` (1024, колонки pgvector зафиксированы), произвольные размерности вне v1 (i-2: значение не проверяется резолвером, но v1 рассчитан только на 1024); (3) смена модели/провайдера эмбеддингов меняет пространство поиска — старые чанки не находятся, требуется переиндексация (T3/T6); (4) одноимённая миграция — `ai_checks/0015_companyaisettings` (CreateModel, данные не переносятся); резолвер конфигурации — T4 (см. ниже), форма/вьюха и проба — T7/T8 (см. §8.9, §8.10); поля `embedding_space` на чанках — T3, миграции пакета — `0015`/`0016`/`0017`, границы v1 — §8.11.

**Резолвер конфигурации (T4).** `resolve_llm_config(company=None)` / `resolve_embedding_config(company=None)` (`ai_checks/domain/ai_settings.py`) — единственный источник конфигурации для фабрик (T5) и пробы (T8). `company=None`/нет записи → системные значения (`source='system'`), без обращений к БД; `*_use_system=True` → тоже системные (поля компании игнорируются, сохранённые значения остаются в строке); `*_use_system=False` → значения компании с fail-closed (нет/неверный `AI_SECRET_KEY`, не-Fernet/битый токен, пустой ключ, неизвестный провайдер, `onnx` в секции компании, пустые `base_url`/`model` у `openai_compatible` → `AIProviderConfigError`, системный ключ не подставляется). `get_company_ai_settings(company)` — запись или `None`; `save_company_ai_settings(company, *, data, actor)` — нормализованное сохранение (шифрование новых ключей, «пусто = не менять», флаг очистки, `updated_by`, одна транзакция; ошибка без `AI_SECRET_KEY` — до записи). `dim` всегда `settings.AI_EMBEDDING_DIM`, `space` — `embedding_space()`; тексты ошибок не содержат ключей и токенов. `LLMConfig`/`EmbeddingConfig.base_url_from_company` (M-1) помечает URL, пришедший из строки компании (для `openai_compatible` — всегда; для `gigachat`/`cloudru` — только при непустом поле компании); резолвер сеть не трогает, проверяет адаптер.

**Форма и вьюха «ИИ компании» (T7).** Страница `GET/POST /ai/settings/` (маршрут `ai_checks:ai_settings`, модуль `ai_checks/views_ai_settings.py`, шаблон `ai_checks/templates/ai_checks/ai_settings.html`) доступна только администратору своей компании (`role == 'admin'` и компания из `request.user.userprofile.company`; иначе 403; суперпользователь — на тех же условиях), при `AI_CHECKS_ENABLED=False` — 404. `company_id`/`company` из POST не читаются: компания — только из профиля. `CompanyAISettingsForm(forms.Form)` (`ai_checks/forms.py`) принимает открытые ключи (`PasswordInput(render_value=False)`, без `value`), пустое поле = «ключ не менять», флажок «Очистить ключ» старше введённого; при `*_use_system=False` ключ обязателен (или уже сохранён; у `gigachat`-эмбеддингов засчитывается ключ LLM компании), `openai_compatible` требует `base_url`+модель+ключ, модель GigaChat — из `AI_AVAILABLE_MODELS`, `base_url` проверяется `net_guard.validate_base_url(..., resolve=True)` (синтаксис, allowlist, DNS и публичность адреса). Сохранение — `save_company_ai_settings`, успех → `messages.success` + PRG; смена пространства эмбеддингов → предупреждение о полной переиндексации; в шаблоне — только маска «ключ задан / не задан». Карточка «ИИ компании» в «Панели управления» (`storage/.../dashboard.html`) — навигационная подсказка для `admin` при включённом ИИ-контуре, не защита.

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
| number | PositiveIntegerField | Номер цикла; `UniqueConstraint(project, number)`, выдаёт сервис (= max+1 под блокировкой строки проекта `select_for_update`; конфликт номера → `ValueError`, не `IntegrityError`) |
| goal | CharField(500) | **Обязательная** цель одной фразой: какой комплект и зачем предъявляем; цикл без цели не стартует |
| start_date / end_date | DateField | Даты цикла; `end_date >= start_date` (инвариант сервиса) |
| status | CharField(20), choices, default=planned, db_index | planned «Планируется», in_progress «В работе», review «На ревью», closed «Завершён» |
| release_stage_external_id | CharField(100), null=True, blank=True | **Этап выпуска (С5, §5.3 шаг 5)**: `external_id` ГИП, к которому отнесён цикл; `null` — цикл вне этапов. Хранится строкой, не FK (§5.4 требует отвязки в `null`, а не удаления строки этапа). Непустое значение автоматика не переотносит никогда (В2) — ни при приёме этапа, ни при отмене чужого этапа |
| created_by | FK → User, PROTECT, related_name='created_waves' | Кто создал |
| created_at / updated_at | DateTimeField | |

**Индексы:** `(project, status)` — `wave_proj_status_idx`, `(project, start_date)` — `wave_proj_start_idx`, частичный `release_stage_external_id WHERE IS NOT NULL` — `wave_release_stage_idx` (поле пусто у большинства циклов: обычный индекс почти целиком из NULL, а выборку К3 обслуживает частичный).

**Отнесение к этапу (С5).** Пишется **только** сервисом `waves.domain.release_stage_grouping.group_waves()` — при приёме этапа (§5.3 шаг 5) либо ручным решением лида (`LeadDecision`). Транзакция сервиса берёт блокировку строки проекта первой, затем обновляет строки циклов пачкой — тот же порядок, что у `create_wave` и приёма этапа (дедлок по волнам исключён, `GroupingLockOrderTest`).

**Статусная машина:** `planned → in_progress` (запуск; повторная проверка непустой цели и дат), `in_progress → review` (ГИП объявляет комплекты на предъявлении), `review → closed` (незакрытые задания фиксируются фактом в комментарии, не блокируют); снятие с планирования (физическое удаление) — только в `planned`. Все переходы — только сервисы `waves.domain.services`; модель отклоняет прямую смену статуса (`save(allow_status_change=False)` по умолчанию).

**Запрет удаления не из `planned` (финальный набор слоёв, правки по аудиту и повторному аудиту 10.12.2026).** Инвариант держит **один сторожащий слой на ORM + политика админки**:

1. **Сигнал `pre_delete` на `Wave`** (`waves/domain/models.py`, `_block_non_planned_wave_delete`) — единственная точка проверки для всех ORM-путей удаления: прямой вызов экземпляра, `QuerySet.delete()` (массовое действие `delete_selected`, `.filter(...).delete()`), связанный менеджер `project.waves`, каскад от `Project.delete()`/`Company.delete()` и прямой `Collector.delete()`. Коллектор Django отправляет сигнал для каждого объекта **до** SQL-DELETE и внутри транзакции удаления.
2. **Статус читается из БД, а не из памяти объекта** — `select_for_update()` по строке цикла (TOCTOU): устаревший инстанс (в памяти `planned`, в БД `in_progress`) не проходит проверку, отсутствующая строка считается расхождением. Отказ — `ValidationError('Снять с планирования можно только цикл в статусе «Планируется»')`.
3. **Админка `Wave` и журнала `WaveStatusLog`** (`waves/admin.py`): удаление выключено (`has_delete_permission → False` — Django сам скрывает и карточку удаления, и массовое действие `delete_selected`; отдельный `get_actions`-pop убран как дубль, который не ловил ни один тест), журнал append-only. Физическое снятие с планирования — единственный путь `remove_planned_cycle` (проверка статуса + данные для записи в PROGRESS.md).

Отдельного `WaveQuerySet.delete()` и отдельного `Wave.delete()` **нет**: они дублировали сигнал, и их отключение не ломало ни одного теста (находка повторного аудита) — непроверяемые слои убраны. Отказ приходит изнутри транзакции удаления: вызывающий код, который перехватывает `ValidationError` внутри своего `atomic()`, должен обернуть удаление в собственный `atomic()` (savepoint) — так делают админка `Project`/`Company` (`storage/admin.py`) и команда `create_demo_project`.

**Каскад от `Project`/`Company` в админке** (`storage/admin.py`, `WaveCascadeGuardMixin`): проект/компания удаляются каскадом только если все их циклы в `planned`. Если есть цикл вне `planned`, администратор видит **страницу отказа с перечнем таких циклов** («Циклы вне статуса «Планируется»: … — сначала завершите их или снимите с планирования») — штатная точка Django `get_deleted_objects` (непустой `protected`), удаление не выполняется ни штучно, ни массово. Плюс страховка от гонки статусов: `delete_model`/`delete_queryset` ловят доменное `ValidationError` и показывают сообщение (`messages.ERROR`) вместо HTTP 500; после отказа `response_delete` уводит на список без ложного «удалено успешно». `perms_needed` при этом очищается от ярлыков `Wave`/`WaveStatusLog` (в админке цикла удаление закрыто политикой, и Django иначе запрещал бы и законный каскад с плановыми циклами). Команда `create_demo_project --reset` перед физическим удалением демо-проекта возвращает его живые циклы в `planned` с записью в `WaveStatusLog` (`_replan_waves_for_removal`), поэтому регламентная пересоздание dev-базы работает и остаётся идемпотентным.

**Граница защиты:** инвариант действует на ORM-путях. Сырой SQL (`QuerySet._raw_delete()`, `cursor().execute('DELETE …')`), `manage.py flush` и уборка тестовой БД (на PostgreSQL `TRUNCATE … CASCADE`) сигналы не проходят — это инфраструктурные операции вне прикладного кода, в репозитории не используются.

#### WaveStatusLog (цикл работ, приложение `waves`)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| wave | FK → Wave, related_name='status_logs', CASCADE | Цикл |
| old_status / new_status | CharField(20) | Значения Wave.Status |
| changed_by | FK → User, PROTECT | Кто изменил |
| comment | TextField, blank | Комментарий (при завершении цикла — факт по незакрытым заданиям) |
| created_at | DateTimeField, auto_now_add | |

По образцу `DesignTaskStatusLog`: записи только добавляются, пишет сервис при каждом переходе. В админке журнал доступен только на чтение: `has_add_permission`, `has_change_permission` и `has_delete_permission` → `False` (удаление аудита цикла, в том числе массовым действием, запрещено).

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

#### Increment (предъявляемый комплект, приложение `waves`, Ф0.2 / R2)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | FK → Project, related_name='increments', CASCADE | Проект |
| wave | FK → `waves.Wave`, related_name='increments', PROTECT | Цикл; комплект живёт в цикле, цикл с комплектами не удаляется каскадом |
| number | PositiveIntegerField | Номер комплекта; `UniqueConstraint(project, number)` — `uniq_increment_number_per_project`; выдаёт сервис как `max(счётчик проекта, max(number)) + 1` под блокировкой строки проекта, **номер не переиспользуется** после удаления (счётчик `IncrementNumberSequence`) |
| name | CharField(255) | Название («ПД АР — предъявление №1») |
| status | CharField(30), choices, default=draft, db_index | draft «Черновик», ready «Готов», presented «Предъявлен», accepted «Принят», accepted_with_remarks «Принят с замечаниями», rejected «Отклонён», annulled «Аннулирован» (п. 1.67; промежуточное состояние по решению владельца 16.12.2026) |
| external_id | CharField(100), null, blank, db_index | Идентификатор комплекта: формат-**рекомендация** §1.2 контракта спайна `inc:{project_code}:{number}` (жёстким решением владельца не утверждён). Присваивается при вставке в `Increment.save()` на **любом** пути создания, там же регистрируется в `spine_external_id` (`object_type="increment"`, §7.2); неизменяем и не переиспользуется (§1.2) |
| note | TextField, blank | Примечание |
| created_by | FK → User, PROTECT, related_name='created_increments' | Кто собрал |
| created_at / updated_at | DateTimeField | |

**Статусная машина:** `draft → ready` — только сервис `mark_ready` при закрытых обязательных пунктах гейта (Ф0.2); `ready → presented` — сервис предъявления атомарно с протоколом (`present_increments`, Ф0.3); исходы протокола `accepted` / `accepted_with_remarks` / `rejected` — сервис `record_outcome` (Ф0.3). Прямая смена статуса отклоняется `save(allow_status_change=False)` по умолчанию (как у `Wave`). Возврат в `draft` (`return_kit_to_draft`) — не реализован, остаётся в Ф0.3.

**Поле `presentation_record`** (FK → `PresentationRecord`, SET_NULL) заведено миграцией `waves.0007`; заполняет его единственный сервис `present_increments` в той же транзакции, что протокол и статусы.

#### Статусы предъявления А/В/С (решение владельца 16.12.2026)

**Дословная формулировка владельца (основание, не пересказ):**

> «статусы присваивают отдельным документам по результату их рассмотрения. А — согласовано без замечаний (все замечания к документу сняты или аннулированы); В — согласовано с замечаниями (речь о неблокирующих замечаниях, которые не отмечены флагом "блокирующее"); С — не согласовано/на доработку (имеются блокирующие замечания). Комплекты или разделы/тома получают статус по признаку наличия наихудшего статуса документа в этом комплекте/томе (если есть хотя бы один С — значит весь комплект С; если есть хотя бы один В, но нет С — весь комплект В; если все А — то А). Промежуточные состояния комплектов/томов: на согласовании, аннулирован. Для отдельных листов есть свои промежуточные статусы, но они уже реализованы в коде.»

**Статус документа** (§3.2, `Issue`; флаг блокирующего замечания — `Issue.is_blocking`):

| Статус | Условие | Точка правила |
|---|---|---|
| **А** | нет открытых замечаний: все сняты (`DONE`/`CLOSED`) или аннулированы (`CANCELLED`) | `storage.domain.outcomes.document_status(0, *)` |
| **В** | открыты только неблокирующие (`is_blocking=False`) | `document_status(n>0, 0)` |
| **С** | есть хотя бы одно открытое с `is_blocking=True` | `document_status(*, >0)` |

«Открытое» — статус замечания в `ACTIVE_ISSUE_STATUSES` (`NEW`, `IN_PROGRESS`, `REJECTED`, `DISCUSSION`). Функция чистая (числа на входе), ORM-обёртка — `approval_outcome()`; она же вердикт карточки документа и вход `suitability_code()`.

**Категории замечаний (1.76, решение владельца).** Дословно:

> «Категории замечаний: корректное (требует внесения изменений в проектные решения); формальное (требует поправить оформление или дополнить информацию); доп. требование (отсутствует в ТЗ, необходимо выделение часов и согласования объема)».

Поле `Issue.category` (`CharField(20)`, `blank=True`, `default=''`, `RemarkCategory` в `issues/models.py`; миграция `issues.0016`, только файлом). Категория **дополняет** флаг `Issue.is_blocking`, а не заменяет его: правило А/В/С и агрегация не менялись.

**Соглашение «категория → блокирует» — ПРЕДВАРИТЕЛЬНОЕ, ЖДЁТ ПОДТВЕРЖДЕНИЯ ВЛАДЕЛЬЦА** (владельцем подтверждён состав категорий, связь выведена исполнителем): формальное — не блокирует; корректное — блокирует; доп. требование — блокирует до согласования объёма работ. Единственная точка истины — одна именованная функция `issues.remark_categories.is_blocking_by_category()` над таблицей `CATEGORY_BLOCKING`; `None` (категория не указана/неизвестна) означает «соглашение молчит» — флаг не трогаем, поэтому существующие замечания сохраняют свой блокирующий признак. Сервисы `create_issue(..., category=...)` и `issues.services.set_issue_category()` спрашивают только эту функцию; смена категории пишет `IssueFlagLog`.

**Соглашение — инвариант, обойти его нельзя** (правки по аудиту 2026-12-15, I-1…I-3). (1) Админка: поле `category` в `IssueAdmin` — только чтение (вместе со `status` и `is_blocking`); пересчёт в `save`/сигнале отвергнут — там нет ни обоснования, ни автора для `IssueFlagLog`, штатный путь смены категории один (`set_issue_category`). (2) Ручной флаг: `set_issue_blocking()` отклоняет установку флага у неблокирующей категории и снятие у блокирующей (`ValueError` с текстом `blocking_conflict_message()`); при пустой категории соглашение молчит и флаг по-прежнему свободен. (3) Проза о правиле для человека — тоже одна: `blocking_agreement_text()` собирает подпись из `CATEGORY_BLOCKING` (+ `CATEGORY_BLOCKING_NOTE`), шаблоны карточки замечания и формы создания выводят её тегом `{% blocking_agreement_text %}`, своей копии правила не держат.

**Агрегация до комплекта / раздела / тома.** Одна чистая функция `storage.domain.outcomes.aggregate_status(statuses)` — наихудший статус по рангу `STATUS_RANK` (`С 3 > В 2 > А 1`). Уровни не размножают правило: комплект — `waves.domain.presentation_statuses.increments_status()`, раздел (он же том: отдельной модели тома нет) — `outcomes.section_status()`, произвольный набор документов — `outcomes.documents_status()`.

**Границы агрегата (решение минимальное, зафиксировано тестами):**

- пустой набор документов → `''` («статуса нет»): пустой комплект не выдаёт себя ни за А, ни за С;
- `''` (черновик/готов) в наборе игнорируется — не портит агрегат;
- аннулированные объекты (`annulled`) в агрегат **не входят** — аннулирование снимает объект из рассмотрения;
- если финальных статусов нет, но есть «на согласовании» → `in_review`; если только аннулированные → `annulled`;
- неизвестное значение статуса → `ValueError` (fail-closed, а не «молча А»).

**Промежуточные состояния комплектов/томов** (второй статусной машины не заводим):

| Значение А/В/С | Источник в коде | Подпись |
|---|---|---|
| `in_review` | `Increment.status='presented'` (существующее) | «На согласовании» |
| `annulled` | `Increment.status='annulled'` (миграция `waves.0012`) | «Аннулирован» |

Черновик и готовый комплект статуса А/В/С не имеют (`''`). **Статусы листов не дублируются** — по решению владельца переиспользуются уже реализованные (`storage.domain.services.sheet_registry_policy`, `Document.state`, реестр листов §3.2.4.4).

**Совместимость с существующими данными.** Записанные исходы предъявления (`accepted` / `accepted_with_remarks` / `rejected`) не переписываются: `waves.domain.presentation_statuses.OUTCOME_TO_STATUS` приводит их к А/В/С при чтении (свойства `PresentationOutcome.status_abc` / `Increment.status_abc`). Миграция шага одна — `waves.0012_increment_annulled_status` (только файлом).

##### Переопределение итога согласования (решение владельца 21.12.2026)

**Дословно:** «переопределение оставить, но считать его отдельным явным случаем
с обязательным обоснованием и пометкой в карточке».

Правило А/В/С и агрегация не пересматриваются: переопределение остаётся
**единственным исключением** из правила «С ставится при наличии блокирующих
замечаний» и существует только как оформленный человеком случай — ГИП проекта,
итог C, непустое обоснование. Агрегат комплекта/раздела/тома видит уже В.

| Признак | Как оформлен | Где в коде |
|---|---|---|
| Обоснование обязательно | пустое/пробельное — отказ, единый текст | `storage.domain.outcomes.OVERRIDE_JUSTIFICATION_REQUIRED`, `apply_outcome_override`, API 400, форма карточки |
| Автор и время | поля `outcome_override_by` / `outcome_override_at` | `Document` |
| Инвариант хранения | `CheckConstraint document_outcome_override_requires_reason` (миграция `storage.0073`) + `Document.clean()` | модель `Document` |
| Пометка в карточке | баннер «Итог переопределён ГИПом: C → B», кто/когда/обоснование | `document_detail.html`, `outcome_override_info()` |
| Пометка в реестре | бейдж `C → B · переопределён` в колонке статуса | `storage/adapters/tables.py` |
| История | запись `ChangeSetEntry('result_override')` в журнале версии | `apply_outcome_override` |
| Сброс | новое блокирующее замечание снимает переопределение | `_clear_outcome_override` (`storage/domain/services/issues.py`) |

**Исключение из правила — переопределение ГИПа.** `Document.outcome_override` (SPEC 2.0 ред. 3, п. 6) превращает С в В осознанно; в агрегат попадает уже В. Это единственное расхождение с формулировкой владельца, оформленное отдельным явным случаем 21.12.2026 (см. выше) — записка `_analysis/sod_presentation_abc.md` §6, `_analysis/sod_outcome_override.md`.

#### IncrementNumberSequence (счётчик номеров комплектов, приложение `waves`, правка K-1)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| project | OneToOneField → Project, related_name='increment_number_sequence', CASCADE | Проект: нумерация считается в его пределах |
| last_number | PositiveIntegerField, default=0 | Наибольший **выданный** номер; только растёт |
| updated_at | DateTimeField, auto_now | |

**Правила:** счётчик — источник монотонности номера комплекта. Растёт в `Increment.save()` на любой вставке (в том числе когда комплект заведён в обход сервиса) и в выдаче номера сервисом; **удаление комплекта его не откатывает**, поэтому номер и производный от него `external_id` не переиспользуются (§1.2). Строка создаётся лениво — у проекта без комплектов счётчика нет. Наполнение истории — миграция `waves.0006_increment_number_sequence` (числа «до/после» в логе, обратный ход снимает строки счётчиков).

#### IncrementItem (позиция состава комплекта)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| increment | FK → Increment, related_name='items', CASCADE | Комплект |
| document_version | FK → DocumentVersion, related_name='increment_items', PROTECT | **Ссылка** на версию документа, копий файлов нет |
| comment | CharField(255), blank | Комментарий к позиции |

**Уникальность:** `(increment, document_version)` — `uniq_increment_item_version` (одна версия один раз). Загрузка новой версии документа состав не меняет (правило 0.3.2); правка состава — только в «Черновике», после «Готов» состав зафиксирован (инвариант сервиса).

#### IncrementStatusLog (журнал статусов комплекта)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| increment | FK → Increment, related_name='status_logs', CASCADE | Комплект |
| old_status / new_status | CharField(30) | Значения Increment.Status |
| changed_by | FK → User, PROTECT, related_name='increment_status_logs' | Кто изменил |
| comment | TextField, blank | Комментарий |
| created_at | DateTimeField, auto_now_add | |

По образцу `DesignTaskStatusLog`/`WaveStatusLog`: записи только добавляются, пишет сервис при каждом переходе.

#### DoDTemplate (шаблон контроля готовности, R3)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| name | CharField(100) | Название шаблона |
| scope | CharField(20), choices, default=pd | pd / rd / custom |
| is_active | BooleanField, default=False | Активный шаблон; **один на организацию** — сервис `activate_dod_template` снимает признак с прежнего, частичный уникальный индекс `uniq_active_dod_template` (`fields=('is_active',)`, `condition=Q(is_active=True)`) не даёт обойти это правило в обход сервиса |
| created_by | FK → User, PROTECT, null, blank, related_name='created_dod_templates' | Автор (NULL у сида из миграции) |
| created_at / updated_at | DateTimeField | |

Комплект получает **снимок** пунктов шаблона при создании: правка шаблона уже собранные комплекты не меняет.

#### DoDTemplateItem (пункт шаблона)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| template | FK → DoDTemplate, related_name='items', CASCADE | Шаблон |
| label | CharField(255) | Подпись пункта |
| kind | CharField(20), choices | normocontrol / internal_check / completeness / gip_sign / xml_check / section_readiness / custom |
| section | FK → Section, null, blank, SET_NULL | Только для `kind='section_readiness'` (раздел-источник готовности); в остальных видах сервис отклоняет значение |
| order | PositiveIntegerField, default=1 | Порядок снимка |
| is_required | BooleanField, default=True | Обязательность для перехода «Готов» |

**Сид (миграция `waves.0003_seed_dod_template`):** активный шаблон «Стандартный контроль готовности ПД» с пятью пунктами — Нормоконтроль, Внутренняя проверка, Комплектность, Подпись ГИПа, XML-проверка (**необязательная**: комплекты без XML её не закрывают). Пункты «Готовность раздела» в шаблон не входят — они разворачиваются по разделам фактического состава.

#### DoDItem (пункт гейта комплекта)
| Поле | Тип | Описание |
|---|---|---|
| id | PK | |
| increment | FK → Increment, related_name='dod_items', CASCADE | Комплект |
| label | CharField(255) | **Снимок** подписи пункта шаблона |
| kind | CharField(20), choices | Как у DoDTemplateItem |
| section | FK → Section, null, blank, SET_NULL | Раздел для `kind='section_readiness'` |
| order | PositiveIntegerField, default=1 | Порядок |
| is_required | BooleanField, default=True | Обязательность |
| is_done | BooleanField, default=False | Пункт закрыт |
| done_by | FK → User, null, blank, SET_NULL, related_name='closed_dod_items' | Кто закрыл |
| done_at | DateTimeField, null, blank | Когда закрыт |
| comment | TextField, blank | Комментарий закрытия |

**Уникальность:** `(increment, order, label)` — `uniq_dod_item_order_label`.

**Матрица закрытия пункта по виду** (`waves.domain.increments.can_close_dod_item`): `normocontrol` — роль «нормоконтроль»; `internal_check` — «проверяющий»; `gip_sign` — ГИП проекта (личная подпись: admin/superuser её не подменяют); `section_readiness` — руководитель группы этого раздела, либо ГИП/админ; `completeness`, `xml_check`, `custom` — проверяющий, нормоконтроль, ГИП или админ. Отказ без права — `ValueError('Пункт закрывается ролью: …')` (текст спеки §4). Пункты гейта меняются только в «Черновике»: после «Готов» гейт зафиксирован.

**Планируется (S3-sync, `docs/S3_SYNC_PLAN.md` §3.3.3; NOT IMPLEMENTED):** в `RfiTask` — поля `cause_design_task` (FK → DesignTask, null=True) и `linked_tasks` (связь «RFI блокирует задания» с DesignTask). Требуется миграция; до неё контракт `rfis.json` выдаёт `null` / `[]`.

#### SpineExternalId (реестр `external_id` спайна, пакет С7)

Модель — `storage/domain/spine_models.py` (вынесена из `storage/domain/models.py` правилом «файл ≤ 800 строк», импортируется в конце `models.py`, чтобы Django её видел). Таблица — `spine_external_id` (имя зафиксировано §7.2 контракта спайна дословно через `db_table`).

| Поле | Тип | Описание |
|---|---|---|
| id | BigAutoField — на PostgreSQL `bigint` identity-колонка (`GENERATED BY DEFAULT AS IDENTITY`) | PK. Это современный эквивалент `bigserial` из §7.2: Django 6.1 для автоинкремента использует `IDENTITY`, а не `serial`; тип задан явно, чтобы смена `DEFAULT_AUTO_FIELD` не сделала ключ 32-битным |
| project | FK → Project, related_name='spine_external_ids', CASCADE | Изоляция проекта (§7.2): все чтения и записи идут в границах проекта |
| source | CharField(20) | Сторона, присвоившая `external_id` (§7.1): `sod`, `assistant`, `vitro` |
| external_id | CharField(100) | Внешний идентификатор; один `external_id` = один объект, сколько бы ни менялась его версия |
| object_type | CharField(30), choices `ObjectType` | Тип объекта **реестра** (§7.2): `backlog_item`, `increment`, `presentation`, `issue`, `task`, `rfi`, `release_stage`, `assignment`. Не путать с `object_type` К0-a — типом объекта проекта (`residential`/`public`/…) |
| object_id | CharField(64) | PK объекта СОД строкой (для `assignment` — PK проекта, задание применяется к проекту) |
| payload_version | CharField(80) | Версия факта: `<schema>.<sha256(canonical_json факта)[:12]>` (§7.1) |
| payload_hash | CharField(64) — то есть `varchar(64)` | `sha256(canonical_json факта)`, полный hex (§7.1). Отклонение от §7.2 (`char 64`) объявлено осознанно: PostgreSQL `char` дополняет значение пробелами до длины, для hex-строки это лишнее; длина и формат при этом зафиксированы (64 символа, hex — проверяет сервис) |
| call_key | CharField(120), blank, default='' | Значение заголовка `Idempotency-Key` — диагностика повторов (§7.3); отсутствие заголовка допустимо |
| is_active | BooleanField, default=True | Активная версия факта |
| created_at / superseded_at | DateTimeField / DateTimeField, null | Append-only история: смена версии не удаляет строку, а закрывает её (`is_active=False` + `superseded_at`) |

**Ограничения (§7.2, в `Meta` модели — не в ручном SQL, иначе `makemigrations` их не видит):**
- partial unique `uniq_spine_external_id_active` — `(project, source, external_id)` с `condition=Q(is_active=True)`: один активный факт на тройку, закрытые версии ему не мешают;
- unique `uniq_spine_external_id_version` — `(project, source, external_id, payload_version)`: одна и та же версия не пишется дважды, история версий при этом живёт;
- index `spine_ext_otype_idx` — `(project, object_type, external_id)`: чтение журнала по типу объекта (история заданий — `object_type='assignment'`).

**Сервис** — `storage/domain/services/spine_external_ids.py` (`register_external_id`, `get_external_id`, `list_external_ids`): семантика §7.1/§7.3 — тот же `payload_hash` у активной версии → `duplicate` без новой строки; та же версия с другим хешем → `409` (`ExternalIdConflict`); новая версия → прежняя закрывается, новая пишется активной; повтор уже закрытого факта → `422 version_rollback` (`ExternalIdVersionRollback`). Регистрации в пределах проекта сериализованы блокировкой строки проекта, окончательный страж — partial unique.

**Личность объекта неизменна (§7.1).** При регистрации новой версии `object_type` и `object_id` сверяются с активной строкой: попытка перевесить тот же `external_id` на другой объект — доменный отказ `ExternalIdObjectMismatch` (`409`; отдельный код `object_mismatch` появится вместе с конвертом С8), а не молчаливая перезапись. Проверка стоит **до** ветки `duplicate`: иначе повтор того же факта вернул бы строку чужого объекта, и `get_external_id` начал бы отдавать не тот объект без исключения и без следа в логе. На уровне схемы ограничение невыразимо (запрет касается смены значения при той же тройке) — его держит сервис, единственный публичный вход реестра.

**Денормализация остаётся.** Четыре существующих поля `external_id` (`Issue`, `DesignTask`, `RfiTask`, `Increment`) не удаляются и не получают `UNIQUE`: по решению В11 сначала отчёт о дублях (`manage.py report_external_id_duplicates`, логика — `storage/domain/services/external_id_duplicates.py`), ограничение — отдельным решением. Реестр — источник истины о соответствии.

#### SpineReleaseStage (принятый этап выпуска К2, пакеты С4/С12)

Модель — `storage/domain/spine_models.py` (там же, что реестр; импортируется в конце `storage/domain/models.py`). Таблица — `spine_release_stage`. Это **тонкая запись принятого этапа** (§5, §9 контракта спайна): этап — управленческое решение ГИП, а не проектная сущность, поэтому модель `ReleaseStage` как проектная сущность в СОД **не заводится** (П2). Разделы, состав работ и комплекты к записи не прикрепляются; циклы привязываются к этапу отдельным путём (`Wave.release_stage_external_id`, пакет С5).

| Поле | Тип | Описание |
|---|---|---|
| id | BigAutoField | PK |
| project | FK → Project, related_name='release_stages', CASCADE | Изоляция проекта; `external_id` уникален **в проекте** (§5.1) |
| external_id | CharField(100) | Идентификатор ГИПа `gip-stage-<hex16>`, ключ upsert. Уникальность `(project, external_id)` — `uniq_spine_release_stage_external_id` (после `cancelled` не переиспользуется) |
| name | CharField(255) | Название этапа; переименование — штатная новая версия (§5.4) |
| stage | CharField(2), choices `STAGE_CHOICES` | Стадия проекта: `PP`/`PD`/`RD` (§1.3). `EP` не принимается (`422`, `unknown_stage`) |
| status | CharField(20), choices | Состояние в ГИП: `plan`, `in_progress`, `accepted`, `closed`, `cancelled` (§5.2) |
| planned_start_date / planned_end_date | DateField, null | Плановая рамка — **границы** этапа |
| actual_start_date / actual_end_date | DateField, null | Фактическая рамка |
| created_by_label | CharField(255), blank | Отображаемое имя создателя (не UUID и не ссылка на учётку — внутренние UUID ГИП наружу не выходят) |
| approved_at | DateTimeField, null | Момент утверждения решения в ГИП |
| section_scope | JSONField, null, default=None | **Область этапа**: `null` — все разделы проекта (поведение ред. 2); список — нормализованные (дедуплицированные и отсортированные) коды К0-a. **Не FK** на `Section`: разделы — правда СОД, этап лишь ссылается (§5.7, §9) |
| goal_candidate | JSONField, null | `{formulation, approved_at}` — **кандидат** цели цикла; цель фиксирует СОД (§5.7) |
| notified_by_owner | BooleanField | Признак уведомления владельца (§5.2) |
| payload_version / payload_hash | CharField(80) / CharField(64) | Версия **активного** факта по §7.1 (`k2-stage-v1.<sha256(canonical_json)[:12]>`); история версий — в реестре `spine_external_id` (`object_type='release_stage'`) |
| created_at / updated_at | DateTimeField | Поля наблюдения: в канонический JSON факта не входят |

**Вех в записи этапа нет** (с версии 1.42 и миграции `0063`): снимок `milestones` удалён, вехи живут отдельной таблицей `spine_release_stage_milestone` — см. §3.2.1 ниже. Один источник правды: пока строки и снимок сосуществовали, снимок устаревал бы молча.

**Ограничения:** unique `uniq_spine_release_stage_external_id` — `(project, external_id)`; index `spine_release_stage_status_idx` — `(project, status)`. Индекса по `section_scope` нет намеренно: это JSON-снимок, по нему не ищут — сверка идёт в Python по списку ≤200 кодов. Миграции — `storage.0062_spine_release_stage` (`CreateModel`; data-шага нет — маршрута до пакета не существовало) и `storage.0063_spine_release_stage_milestone` (`CreateModel` таблицы вех → data-перенос снимка в строки → `RemoveField milestones`; обратима, обратный ход собирает снимок обратно). Журнал ответов по `Idempotency-Key` — отдельная таблица `spine_release_stage_call`, миграция `storage.0064_spine_release_stage_call` (§3.2.2).

**Сервис** (три модуля — правило «файл ≤ 800 строк»): `storage/domain/services/spine_release_stages.py` (771 строка) — `clean_stage_input()` (правила таблицы §5.2, единственная точка — её зовёт и сериализатор), `normalize_section_scope()` (§5.2.1: `null` — все разделы, `[]` → `422 empty_section_scope`, дубли дедуплицируются молча, сортировка), `validate_section_scope()` (**С12**: сверка с актуальным составом К0-a — неизвестные коды → `409 state_conflict` со списком, архивный код → warning `archived_section_in_scope`, а не отказ), `build_stage_fact()` (канонический JSON и версия факта по §7.1 — вехи входят в факт через `state`), `replay_release_stage_call()` / `_remember_release_stage_call()` (§7.3, окно `CALL_REPLAY_WINDOW` = 24 ч) и `apply_release_stage()` (шаги §5.3: проверка воспроизведения по ключу → повтор по факту, приём строк вех и регистрация версии в реестре `release_stage` в одной транзакции); `storage/domain/services/spine_release_stage_milestones.py` (395 строк) — `MilestoneMerge`, `merge_milestones()` (поэлементный приём вех **над строками**: новая/изменённая → `accepted`, совпавшая → `duplicates`, пропавшая → `state="cancelled"` без удаления, отклонённая → `partial` + `rejected[]` и **не отменяет** уже принятую веху с тем же `external_id`), `milestone_fact()`/`milestone_facts()`/`milestone_payload_hash()`, `_sync_milestone_rows()`; `storage/domain/services/spine_release_stage_fields.py` (54 строки) — строковые проверки §5.2, общие для этапа и вех (импорт между двумя тематическими модулями дал бы цикл).

**Маршрут** — `POST /api/v1/projects/{code}/release-stage/sync/` (`ProjectReleaseStageSyncView`, `external_api/urls.py`), scope `release-stage:sync` (`ApiToken.Scope.RELEASE_STAGE_SYNC`, входящий write-scope, §2.1). Схема `k2-stage-v1`, ответ `{status, accepted, duplicates, rejected[], payload_version}` + `details` (замечания и эхо применённой области). Повтор того же `Idempotency-Key` с тем же `payload_hash` воспроизводит сохранённый ответ дословно (включая `rejected[]` `partial`-приёма, §3.2.2); ноль записи на любом отказе; `partial` — только по отклонённым вехам. `DELETE` не заводится: удаление этапа не поддержано (§5.4).

**Маршрут К3** — `GET /api/v1/projects/{code}/increments/` (`ProjectIncrementsView`, `external_api/views_k3.py`, имя `api_project_increments` в `external_api/urls.py`), scope `tasks:read` (§2.1: отдельного read-scope на этап не заводится). Вьюха тонкая: проверяет обязательный `release_stage_external_id` (±100 символов, §7.1), находит запись этапа проекта и отдаёт снимок доменного модуля `waves/domain/k3_sets.py` — бизнес-логики во вьюхе нет. Фильтр «комплекты этапа» — это фильтр **по группировке** пакета С5 (`Wave.release_stage_external_id`), а не по проектной сущности: собственной привязки у `Increment` нет и не заводится (§4, после П2). Состав ответа: `schema_version` (`k3-sets-v1`), `release_stage_external_id`, `project_code`, `increments[]` (`external_id`, `number`, `name`, `status` — текущее состояние, не история, §5.6), `unassigned_increments` (по проекту: комплекты циклов, не отнесённых ни к одному этапу, §5.6), `payload_version` (на факт, §7.1), `generated_at` (поле наблюдения — в хеш не входит). Признака `coverage_*` в первом шаге пакета нет — блок покрытия §5.8 добавляется отдельным коммитом (см. ниже).

**Блок покрытия §5.8 (пакет С13, версия 1.47).** Пять обязательных полей конверта: `coverage_applied` (bool), `section_scope` (эхо **применённой** области: нормализованный дедуплицированный список кодов через `section_code_key`; `null` — этап по всем разделам), `section_coverage[]` (строки `code`, `section_state` `active`/`archived`/`missing`, `waves_count`, `increments_count`, `accepted_count`, `has_gap`; `null` при `coverage_applied=false`), `uncovered_sections[]` (ровно коды с `has_gap=true`) и `out_of_scope_waves` (int). Считается **запросом** из `Wave.release_stage_external_id` + `Section` + `Increment`/`IncrementStatusLog` — ни таблицы, ни миграции (§5.8.1 п. 5). Порядок строк — `order` из К0-a; раздел цикла — разделы документов его комплектов (В3), поэтому мультираздельный цикл засчитывается в **каждый** свой раздел (правило OR §5.3.1) и сумма `increments_count` может превышать число комплектов этапа (§5.8.1 п. 2). `accepted_count` берётся по последней записи `IncrementStatusLog`, а при её отсутствии — по полю `Increment.status` (комплект, созданный сразу в статусе, журнала не имеет). `out_of_scope_waves` — циклы этапа, у которых разделы есть и ни один не входит в область (§5.3.1: ручное отнесение не отвязывается, а диагностируется); цикл без разделов не обвиняется. Покрытие входит в канонический JSON факта → в `payload_version` (§5.8.1 п. 3).

**Третье состояние `section_state` (версия 1.50, пакет К3-4, дополнение 2.6 № 2).** `section_state` строки покрытия трёхзначен: `active`/`archived` — состояние раздела **из БД** на момент снимка; `missing` — кода нет в актуальном составе проекта (наблюдение снимка; вероятная причина — удаление по §3.5, но сверка области с составом проекта при приёме К2 не выполняется, поэтому удаление, переименование кода и никогда не заведённый раздел неразличимы — §5.8.1 п. 12). Раздела, которого нет, `section_coverage()` не подставляет архивом: `missing` — наблюдение «строки раздела в проекте нет», и оно читается вместе с `has_gap` (покрытие считается по комплектам и из `missing` не выводится). Порядок строки — в конец (`_ORDER_MISSING`, `order` из К0-a у такого кода нет), арифметика и инвариант `uncovered_sections` ≡ множество `has_gap` не изменились. Дрейф «область vs состав» диагностируется WARNING-ом в лог — один на снимок, с кодом раздела и проектом.

#### 3.2.1. SpineReleaseStageMilestone (веха этапа, пакет С4-Б)

Решение владельца от 15.12.2026: «отдельная таблица вех» — поштучный приём, состояние и отмены (§5.3 шаг 3). Модель — `storage/domain/spine_models.py`, таблица — `spine_release_stage_milestone`, миграция `storage.0063_spine_release_stage_milestone`.

| Поле | Тип | Описание |
|---|---|---|
| id | BigAutoField | PK |
| stage | FK → SpineReleaseStage, related_name='milestones', CASCADE | Связь с записью этапа; веха живёт и умирает вместе с этапом |
| external_id | CharField(100) | Внешний идентификатор вехи (ГИП); адресация строки внутри этапа — уникальность `(stage, external_id)` — `uniq_spine_release_stage_ms_external_id` |
| formulation | CharField(500) | Формулировка вехи (§5.2) |
| milestone_type | CharField(40), null | Тип вехи из ГИП; необязателен (§5.2) |
| planned_date | DateField, null | Плановая дата вехи (§5.2) |
| state | CharField(20), choices `active`/`cancelled` | Состояние: отказа нет, есть **отмена**; `cancelled` — не удаление (§5.3 шаг 3, §5.4). Возврат вехи в полный набор снова даёт `active` |
| payload_version | CharField(80), blank | Версия факта этапа, при которой содержимое строки последний раз менялось (диагностика «когда веха отменилась»). Отдельного `object_type` в реестре веха не имеет — §7.2 перечисляет типы объектов, вех среди них нет |
| payload_hash | CharField(64), blank | `sha256(canonical_json факта вехи)` — четыре признака §5.2 + `state`; строка проверяема на месте |
| created_at / updated_at | DateTimeField | Время приёма строки и последнего изменения (`updated_at` даёт момент отмены; отдельного `cancelled_at` нет — состояние остаётся единственным источником) |

**Ограничения:** unique `uniq_spine_release_stage_ms_external_id` — `(stage, external_id)`; index `spine_stage_ms_state_idx` — `(stage, state)`.

**Счётчики ответа §5.3 шага 6 — по вехам.** `accepted` — веха, записанная этим приёмом (новая, изменённая, повторно присланная отменённая); `duplicates` — веха, которая уже лежит такой же и активной, плюс повтор `external_id` внутри одного набора (записи нет, `updated_at` не двигается); `rejected[]` — веха, которую нельзя принять (нет `external_id`/`formulation`, испорченная дата), со `index` в присланном списке и причиной → `status="partial"`. **Отмена в счётчики не входит:** пропавшая из полного набора веха переходит в `cancelled` и остаётся строкой, но не является принятым элементом конверта. У повтора (с версии 1.43) `duplicates` считается по **активным** вехам (`MilestoneMerge.active_count`).

**Отклонённая веха не отменяет принятую.** Отмена наступает только для `external_id`, **отсутствующего** в присланном полном наборе. Веха, которая в наборе есть, но не разобрана (испорченная дата, пустая `formulation`, длина > 500), попадает в `rejected[]`, остаётся `active` — от неё версия этапа не меняется, ответ — `partial`. Причина — §5.3 шаг 3: основание для отмены «пропала из набора» здесь не наступило, а переписывать уже принятый факт из невалидного элемента нельзя.

#### 3.2.2. SpineReleaseStageCall (журнал ответов по `Idempotency-Key`, пакет С4+С12)

§7.3 обязывает СОД «читать заголовок, сохранять его и при повторе того же ключа с тем же `payload_hash` отвечать тем же результатом в течение 24 ч». Поля `spine_external_id.call_key` для этого мало: там ключ — диагностика (§7.2), а не тело ответа. Модель — `storage/domain/spine_models.py`, таблица — `spine_release_stage_call`, миграция — `storage.0064_spine_release_stage_call` (`CreateModel`; data-шага нет — журнал заводится с нуля; `downgrade` удаляет таблицу, факты живут в `spine_release_stage`, `spine_release_stage_milestone` и `spine_external_id`).

| Поле | Тип | Описание |
|---|---|---|
| id | BigAutoField | PK |
| project | FK → Project, related_name='release_stage_calls', CASCADE | Изоляция проекта: ключ чужого проекта недоступен |
| external_id | CharField(100) | Идентификатор этапа ГИПа; вместе с `call_key` адресует «одну отправку» |
| call_key | CharField(120) | Значение заголовка `Idempotency-Key`; **пустой ключ не сохраняется** (§7.3 не требует запоминать отсутствие заголовка) |
| payload_hash | CharField(64) | Хеш факта сохранённого ответа: решает, воспроизводить результат или обрабатывать запрос заново |
| response | JSONField | Тело ответа `200` целиком: `status`, `accepted`, `duplicates`, `rejected[]`, `payload_version`, `details` |
| created_at / updated_at | DateTimeField | `updated_at` — момент сохранения ответа; по нему считается окно 24 ч |

**Ограничения:** unique `uniq_spine_release_stage_call_key` — `(project, external_id, call_key)`; index `spine_stage_call_key_idx` — `(project, call_key)`.

**Как работает.** `replay_release_stage_call()` — только чтение: строки нет, ключ пуст, `payload_hash` другой или `updated_at` старше `CALL_REPLAY_WINDOW` (24 ч) → `None`, приём идёт обычным порядком §5.3. `_remember_release_stage_call()` — `update_or_create` по тому же ключу в **той же транзакции**, что запись этапа и реестра: строки не плодятся, а отказ реестра не оставляет ни ответа, ни этапа. TTL-уборки нет: строка переиспользуется по ключу, а «мёртвые» ключи остаются журналом диагностики — планировщика в пакете нет, отдельная задача уборки завела бы зависимость, которой здесь нечего делать.

#### 3.2.3. SpineBacklogItem (состав работ К1 вниз, пакет Э5)

**Состава работ в СОД до этого пакета не было** (ни `BacklogItem`, ни `WorkItem`, ни `Estimate`). Источник состава работ и оценок нормо-часов — **ГИП** (`BacklogItem`, §1.1 контракта), приёмник — СОД: таблица `spine_backlog_item` хранит **принятый** конверт, а не проектную модель, поэтому связи «элемент ↔ документы/задания» здесь нет и в этом пакете не заводится. Модель — `storage/domain/spine_models.py`, миграция — `storage.0065_spine_backlog_item` (`CreateModel`; `downgrade` удаляет таблицу — строки восстанавливаются повторной отправкой К1, потому что правда о составе работ живёт в ГИП).

| Поле | Тип | Описание |
|---|---|---|
| project | FK → Project, related_name='spine_backlog_items', CASCADE | Изоляция проекта (§7.2) |
| external_id | CharField(100) | Идентификатор элемента, **присвоенный ГИП** (`gip-backlog-<hex16>`); ключ идемпотентности (§1.1) |
| release_stage_external_id | CharField(100), по умолчанию `''` | Реквизит размещения из конверта: к какому этапу относится состав. FK не заводится — этап принимается потоком К2 |
| section_code | CharField(20) | Код раздела К0-a; валидируется при приёме по актуальному составу проекта (§3.5), **включая архивные** |
| formulation | CharField(500) | Формулировка работы |
| estimate_norm_hours | Decimal(10,2) | Оценка в нормо-часах. `Decimal`, не float: двоичная погрешность в нормо-часах недопустима |
| priority | PositiveSmallIntegerField | Приоритет 1–5 (перечень ГИП) |
| order_index | IntegerField, по умолчанию 0 | Порядок в составе |
| state | CharField(20), choices | Состояние элемента в ГИП: `draft` / `ready` / `in_progress` / `done` / `cancelled` |
| implementation_plan | JSONField, null | Необязательный блок конверта: `plan_start_date`, `plan_end_date`, `man_hours`, `dod_criteria`. Хранится как пришёл — это реквизит ГИП |
| payload_version / payload_hash | CharField(80) / CharField(64) | Версия **активного** факта по §7.1 (`k1-backlog-v1.<sha256[:12]>`); история версий — в реестре |
| created_at / updated_at | DateTimeField | Поля наблюдения, в хеш факта не входят |

**Ограничения:** unique `uniq_spine_backlog_item_external_id` — `(project, external_id)` (глобальной уникальности нет: один и тот же `external_id` в двух компаниях не конфликтует, §7.2); index `spine_backlog_section_idx` — `(project, section_code)` (чтение состава по разделу для отчётов Ф2.1).

**Сервис** — `storage/domain/services/spine_backlog.py`: `clean_backlog_envelope` (схема и непустой `items`, П3), `clean_item_input` (поля элемента), `section_state_map` (один запрос состава К0-a на пакет), `build_item_fact` / `build_envelope_version` (§7.1), `apply_backlog` (приём целиком), `list_backlog_items` (чтение для внутренних потребителей). Маршрут — `external_api/views_backlog.py`, сериализатор — `external_api/serializers.BacklogSyncSerializer`.

**Как принимается (§3.5, §13).** Поэлементно: конверт проверяется целиком (схема, `project_code` = путь, непустой `items`), дальше каждый элемент независимо — форма → `section_code` по актуальному составу К0-a → идемпотентность. Плохой элемент уходит в `rejected[]` (`index`, `external_id`, `reason`, `detail`), остальные принимаются; `status="partial"`. Неизвестный `section_code` — **отклонение элемента**, а не `409` на пакет (в отличие от `section_scope` К2, §5.2.1): конверт К1 несёт набор независимых элементов, а не одно неделимое решение. Архивный код принимается с замечанием `archived_section_code` в `details.warnings[]` (§3.5: факты на архивный код валидны). Пустой `items` — `422 payload_rejected` с `details.reason="empty_items"` (П3: пустой успешный ответ запрещён).

**Идемпотентность и реестр (§7.1–7.3).** Ключ обмена — `external_id` ГИП. Тот же факт (совпал `payload_hash` активной строки реестра) → `duplicates++`, записи нет; новый факт → строка хранилища перезаписывается, в реестре `spine_external_id` (`object_type="backlog_item"`, `source="assistant"`, `object_id` = PK строки) пишется новая версия, прежняя закрывается (`is_active=False`, `superseded_at`). Повтор уже виденного, но закрытого факта — `rejected[]` с `version_rollback`; перевешивание `external_id` на другой объект — `object_mismatch`. Значение `Idempotency-Key` пишется в `call_key` реестра (диагностика, §7.2). Отдельного журнала ответов, как у К2 (`spine_release_stage_call`), нет и он не нужен: ответ К1 выводится из тела запроса и реестра, поэтому повтор того же тела даёт тот же `rejected[]`.

**Атомарность.** Принятые элементы, их строки и регистрация версий — в одной транзакции (строка проекта блокируется `select_for_update` первой, как в приёме этапа); запись каждого элемента — свой savepoint, поэтому отказ реестра по одному элементу откатывает только его строку (§3.5 «один плохой элемент не отбрасывает пакет»). Отказ конверта случается до транзакции — «ноль записи» на нём выполняется тем, что запись не начиналась.

#### 3.2.4. TaskEstimate / TaskEstimateChange (оценки заданий в нормо-часах, Ф2.1 шаг 1, R4)

**До шага своей оценки задания в СОД не было.** Оценки нормо-часов приходили только в принятом конверте К1 (`SpineBacklogItem.estimate_norm_hours` — миррор того, что прислал ГИП), а «оценка задания СОД» для скорости цикла (К4) и формы 10 не хранилась нигде. R4 вводит её как **локальную корректировку с автором**: значение можно поправить, и видно, кто и когда поправил и какое значение было до этого. Модели — `storage/domain/estimate_models.py`, миграции — `storage.0067_task_estimate` (`CreateModel` × 2 + индексы + ограничения) и `storage.0068_task_estimate_append_only_bounds` (границы значений + триггеры append-only, см. ниже).

**`storage_task_estimate` (одна строка на задание)** — `uniq_task_estimate_task` `(project, task)`: скорость цикла и форма 10 читают оценку задания, а не набор частичных оценок.

| Поле | Тип | Описание |
|---|---|---|
| project | FK → Project, related_name='task_estimates', CASCADE | Изоляция проекта |
| task | FK → DesignTask, related_name='estimates', CASCADE | Задание СОД, к которому относится оценка |
| backlog_external_id | CharField(100), по умолчанию `''` | **Ключ обмена К1**: `external_id` элемента состава работ ГИП. Пусто — задание без элемента состава работ |
| norm_hours | Decimal(10,2) | Текущая оценка в нормо-часах (не float) |
| previous_norm_hours | Decimal(10,2), null | Значение **до последней правки** — требование R4 без чтения истории |
| gip_norm_hours | Decimal(10,2), null | Оценка ГИП на момент правки — расхождение «ГИП прислал X, СОД поставил Y» видно на строке. Обновляется переприёмом К1 (`sync_gip_snapshots`), локальное значение при этом не перетирается |
| source | CharField(10) | `gip` (значение равно присланному ГИП) / `local` (локальная корректировка) |
| author | FK → User, `SET_NULL`, null | Кто поставил текущее значение |
| created_at / updated_at | DateTimeField | Наблюдение |

**`storage_task_estimate_change` (история, append-only)** — `estimate` (FK, **PROTECT**, related_name='changes' — история не уезжает каскадом от удаления задания/проекта), `kind` (`value` — изменилось значение, `binding` — изменилась привязка к элементу состава работ, в том числе явное открепление, `gip_snapshot` — обновился снимок оценки ГИП переприёмом К1), `actor_kind` (`user` / `system_k1`), `norm_hours_old` (null — первая запись), `norm_hours_new`, `backlog_external_id_old` / `backlog_external_id_new`, `gip_norm_hours_old` / `gip_norm_hours_new`, `author` (FK → User, **PROTECT**, `null` — изменение инициировано приёмом К1: автора-человека нет), `comment` (255), `created_at`. Индекс `task_estimate_change_idx` `(estimate, created_at)`.

**Append-only держится тремя уровнями (миграция `0068`).** Модель и менеджер: `TaskEstimateChange.save()` на существующей строке и `delete()` поднимают `EstimateHistoryImmutable`; `TaskEstimateChangeQuerySet.update()/delete()` — тоже. БД: триггеры `task_estimate_change_no_update` / `task_estimate_change_no_delete` (функция `storage_task_estimate_change_append_only`, `RAISE EXCEPTION`) — правка/удаление не проходят и мимо ORM (`psql`, скрипт). Откат миграции снимает триггеры и функцию.

**Ограничения и правила.** В БД — `CheckConstraint task_estimate_norm_hours_range` (`norm_hours >= 0.01 and <= 99999.99`), `task_estimate_previous_range` и `task_estimate_gip_range` (те же границы для `previous_norm_hours` и `gip_norm_hours`, `NULL` разрешён; у снимка ГИП нижняя граница `0` — ГИП вправе прислать ноль). Границы — константы модели `NORM_HOURS_MIN = 0.01` / `NORM_HOURS_MAX = 99999.99` / `NORM_HOURS_QUANTUM = 0.01` — **один источник** для сервиса (алиасы `MIN_NORM_HOURS`/`MAX_NORM_HOURS` в `task_estimates.py`), модели и миграции. В сервисе — отказ на пустое, нечисло, `NaN`/`inf`, ноль, отрицательное, меньше шага и больше предела; запятая как десятичный разделитель допускается. Верхняя граница проверяется **до** `quantize`, а `InvalidOperation` на квантовании перехвачен — поэтому `1e100`/`NaN`/`inf` дают `400`, а не `500`. Непустой `backlog_external_id` обязан существовать в составе работ проекта (иначе отказ): ссылка на элемент чужого состава в оценку не попадает.

**Три состояния привязки (B-1).** `backlog_external_id` в `set_estimate`: **не передан** (`UNSET_BINDING`) — берётся текущая привязка строки, `gip_norm_hours` не меняется (правка числа не может молча отвязать оценку от К1); **передан пустой** `''` — осознанное открепление, пишется отдельная строка истории `kind='binding'`; **передан непустой** — привязка к элементу состава работ проекта. Смена только привязки не плодит запись «8 → 8» и не трогает `previous_norm_hours`. Повтор того же значения и той же привязки **идемпотентен** — ни правки, ни строки истории. Смена значения и строка истории пишутся в одной транзакции, строка оценки блокируется `select_for_update`; одновременное создание двумя пользователями даёт `EstimateConflict`, а не дубль.

**Права.** Менять оценки — ГИП проекта или администратор компании (`can_manage_estimates` → `can_manage_project_participants`): оценки попадают в скорость цикла и форму 10, поэтому их правит тот, кто ведёт цикл. Руководитель группы и исполнитель видят значение, автора и прежнее значение, но формы правки не получают (API — `403`, форма — `403`).

**Чтение и API.** `storage/domain/services/task_estimates.py`: `estimate_for_task`, `estimates_by_task` (один запрос на список заданий), `estimates_for_project(project, cycle)`, `history_for_estimate`, `backlog_choices` (элементы состава работ для выбора привязки в форме — один запрос на страницу), **суммы по циклам двумя разными именами**: `norm_hours_totals_by_cycle_all` — сырая сумма всех оценок цикла, `norm_hours_totals_by_cycle_accepted` — исторический агрегат по циклам в статусе `Wave.Status.CLOSED` (**не** вход в скорость К4 с шага 2: там принятость определяется статусом комплекта, см. §3.2.4.1; закрытый цикл ≠ принятый комплект — два понятия названы разными именами). Сам расчёт скорости цикла в шаг 1 не входит. Хук переприёма К1 — `sync_gip_snapshots(project, external_ids, *, actor=None)`, вызывается из `spine_backlog.apply_backlog`: обновляет `gip_norm_hours` у оценок с совпадающим `backlog_external_id`, пересчитывает `source` по тому же правилу, что и `set_estimate`, пишет историю `kind='gip_snapshot'` с `actor_kind='system_k1'`; локальное значение, автор и `previous_norm_hours` не трогаются. Отбор по циклам — `storage/domain/services/task_cycle_filter.py` (`parse_cycle_filter`: пусто/все, `none` — задания без цикла, число — цикл проекта; мусор мягко откатывается к «все»). Маршруты (`storage/adapters/urls.py`): `GET|POST projects/<id>/estimates/api/` (`task_estimates_api`), `GET projects/<id>/tasks/api/?cycle=` (`task_list_api`, сумма — `total_norm_hours_filtered`), `POST projects/<id>/tasks/<task_id>/estimate/` (`task_estimate_set`), `GET projects/<id>/tasks/<task_id>/estimate/history/` (`task_estimate_history_api` — читаемый путь к полной истории); вьюхи — `storage/adapters/views/task_estimates.py`. В JSON-API суммы названы по разным понятиям: `total_norm_hours_project` (сумма оценок проекта с фильтром по циклу) и `total_norm_hours_filtered` (сумма по списку заданий после `role_filter`), `totals_by_cycle_all` / `totals_by_cycle_accepted`. Интерфейс: фильтр «Цикл», колонка «Нормо-часы» и выбор элемента состава работ в форме правки на вкладке «Задания» (`project_detail.html`, контекст — `_get_tasks_context`).

#### 3.2.4.1. Скорость цикла (К4, Ф2.1 шаг 2) и ручное разрешение расхождения с ГИП

**Скорость считается только по оценкам ПРИНЯТЫХ комплектов.** `storage/domain/services/cycle_speed.py` (домен, вьюхи только переводят исключения в ответы): `cycle_speed(project)` → строки циклов (`norm_hours` — сумма оценок заданий цикла, `tasks_count`, `increments_count`, `accepted_increments_count`, `is_accepted`, `norm_hours_cycles_with_acceptance` — вклад цикла: его н/ч, если в нём есть приёмка, иначе 0) и сводка (`approximation: True`, `basis: 'cycles_with_acceptance'`, `cycles_total`, `cycles_accepted`, `increments_count`, `accepted_increments_count`, `norm_hours_cycles_with_acceptance`, `norm_hours_per_accepted_cycle` — `None`, если принятых циклов нет: ноль означал бы «работали мгновенно», а не «данных нет»). Имя `norm_hours_cycles_with_acceptance` выбрано по факту: связи «задание ↔ комплект» нет, поэтому в сумму входят н/ч **всех** заданий цикла, где есть приёмка, — это **приближение** (ошибка только вверх, до `(K−1)/K` при K комплектах в цикле), объём, а не темп; рядом стоят счётчики циклов и комплектов, а JSON-API перечисляет `task_level_acceptance` в `not_implemented`. `speed_payload(data)` — представление чисел строками для JSON-API.

**«Принятость» — статус комплекта, а не цикла.** Набор — `accepted` / `accepted_with_remarks` (`ACCEPTED_INCREMENT_STATUSES`), тот же, что `waves.domain.k3_sets.ACCEPTED_STATUSES` (равенство закреплено тестом: одно понятие — одно правило). Статус берётся по правилу §5.8.1 п. 9 (`К3-1`) — последняя запись `IncrementStatusLog`, а без журнала — поле `Increment.status` («журнал → резерв на поле»). Черновик, готовый, предъявленный и отклонённый комплект в скорость не входят.

**Граница выразимости.** Связи «задание ↔ комплект» (`DesignTask` ↔ `Increment`) в СОД нет: задание привязано к циклу (`DesignTask.wave`). Поэтому в скорость цикла идут оценки всех его заданий при наличии хотя бы одного принятого комплекта — ближайшее выразимое приближение, названное явно. Число принятых комплектов и число заданий отдаются рядом с суммой, чтобы значение было проверяемо. Burn-up, отклонение от плана и прогноз даты приёмки реализованы шагом Ф2.2 (R5-часть 2) — см. §3.2.4.2.

**Маршрут К4 спайна (с 1.56; с 1.62 — частичный `200` по контракту ред. 2.7).** `GET /api/v1/projects/{code}/speed/` **отдаёт частичный `200`** схемы `k4-speed-v1`: проект из токена (чужой → `404`) → обязательный `release_stage_external_id` (`400`) → этап проекта (`404`) → снимок. Прежнее требование С10 («`501` на весь роут») снято решением владельца «включить оба сразу» (контракт ред. 2.7, §4.1/§4.3). Снимок (`waves/domain/k4_speed.py`): фильтр по группировке циклов (`waves.domain.k3_sets.stage_wave_ids`, тот же, что у К3), расчёт — `cycle_speed(project, wave_ids=...)` (параметр необязательный, без него поведение интерфейса СОД прежнее — весь проект; `wave_ids=[]` — «у этапа циклов нет», и это **не** то же, что `None`); в ответе `summary` (счётчики, `unassigned_cycles` — циклы проекта вне этапа, `approximation: true` и `basis='cycles_with_acceptance'` рядом с числом), `cycles[]` только своего этапа и обязательный `not_implemented[]`; полей под отсутствующие величины (burn-up, прогноз, отклонение от плана, принятость по заданию) нет ни с `null`, ни с нулём. Остаток К4 — не «недоделка шага», а отсутствие источников (Ф2.2): ряд burn-up, плановый объём в нормо-часах и связь задание↔комплект. Предложение схемы и открытые вопросы — `_analysis/sod_k4_speed.md`, свод по включению — `_analysis/sod_spine_enable.md`.

**Маршрут К5 спайна (с 1.62 — частичный `200` по контракту ред. 2.7).** `GET /api/v1/projects/{code}/presentations/` (`external_api/views_k5.py`, схема `k5-presentations-v1`) отдаёт протоколы этапа: отнесение к этапу — `PresentationRecord.wave → Wave.release_stage_external_id` (тот же `stage_wave_ids`), строка `presentations[]` — **протокол** с `external_id` (`pres:{code}:{number}` из реестра §7.2), `number`, `presented_at`, `outcome` (наихудший записанный исход), `set_status` (А/В/С и промежуточные состояния §4.4; `in_review` на проводе — `under_review`), `increment_external_id` (только при ровно одном комплекте), `increments[]` (исход и статус каждого комплекта) и `remarks[]` (`Issue.presentation`: формулировка, `severity` = `blocking` | `minor` по флагу `is_blocking`, код раздела, срок, `is_open`). Сводка — `presentations_total` / `presentations_with_outcome` / `presentations_without_outcome` и счётчики исходов; протокол без записанных исходов в `presentations[]` **не** попадает (промежуточное состояние «на согласовании» видно счётчиком, исход не выдумывается). `not_implemented[]`: `backlog_item_external_ids` (связи «работа ↔ протокол» нет) и `remark_severity_grading` (градации «существенное» в данных нет). Границы — `_analysis/sod_spine_enable.md`.

**Ручное управление расхождением (решение владельца 23.12.2026).** Снимок ГИП локальную оценку **не перетирает никогда** (`sync_gip_snapshots` меняет только `gip_norm_hours` и `source`). Принять значение ГИП или оставить своё — два **явных** действия человека в `task_estimates.py`: `accept_gip_estimate` (замена локального значения, `previous_norm_hours`, `source='gip'`, запись истории `kind='gip_accepted'`) и `keep_local_estimate` (значения не меняются, запись `kind='gip_rejected'`). В истории — кто, когда, что было/стало, какой снимок ГИП принят или отклонён и почему (`comment`); новые виды строк истории заведены в `TaskEstimateChange.Kind`. Права — те же, что на правку оценки (`can_manage_estimates`), повтор идемпотентен.

**Пометка решения (миграция `storage.0069_task_estimate_gip_decision`).** На `storage_task_estimate` — `gip_decision` (`''` / `accepted_gip` / `kept_local`), `gip_decision_gip_value` (снимок, к которому решение принято), `gip_decision_by` (FK → User, `SET_NULL`), `gip_decision_at`, `gip_decision_comment` (255). Пометка действует, пока действует снимок: новый снимок К1 (`sync_gip_snapshots`) или новая локальная правка значения (`set_estimate`) её снимают — иначе «согласовано» висело бы на другом числе. Неразрешённое расхождение — **производный** факт `TaskEstimate.has_open_discrepancy` (снимок ≠ локальное и решения `kept_local` нет), а не отдельный статус, который можно забыть обновить; счётчики — `discrepancy_counts(project)` и `discrepancy_counts_by_cycle(project)`.

**Маршруты и интерфейс.** `GET projects/<id>/speed/api/` (`cycle_speed_api`) — скорость по циклам, сводка, `discrepancy_counts`, блоки панели Ф2.2 (`burn_up`, `forecast`, `plan_deviation`, `not_available`) и `not_implemented: ['task_level_acceptance']` (с шага Ф2.2 прогноз и отклонение от плана там больше не значатся). `POST projects/<id>/tasks/<task_id>/estimate/gip/` (`task_estimate_gip_decision`, `decision=accept_gip|keep_local`) — обе точки входа; неизвестное действие — `400`, нет прав — `403`. Вкладка «Циклы»: сводка скорости (`cycle-speed-summary`), вклад каждого цикла (`wave-speed`) и счётчик неразрешённых расхождений; вкладка «Задания»: пометка «расхождение с ГИП» (`estimate-discrepancy`) и кнопки «Принять ГИП» / «Оставить своё» (`estimate-accept-gip` / `estimate-keep-local`) — только тем, кто вправе править оценки. `estimates/api` дополнен блоком `discrepancy_counts` и полями решения в строке (шаг 1 не менялся).

#### 3.2.4.2. Аналитическая панель цикла (Ф2.2, R5-часть 2): burn-up, отклонение от плана, прогноз даты приёмки

**Модуль домена — `waves/domain/cycle_panel.py`** (только модели и один вход `cycle_panel(project, wave_ids=None)`; `panel_payload(data)` — JSON-представление датами-строками). Второго расчёта скорости в нём нет: он берёт `cycle_speed` как есть и добавляет три величины. Календарь событий цикла (R7) в модуль **не входит** — отдельный следующий шаг.

**Burn-up по разделам ПП № 87 — в принятых комплектах, не в нормо-часах.** Ряд строится по журналу `IncrementStatusLog`: дата — **первый** переход комплекта в `accepted` / `accepted_with_remarks` (приняли → вернули → приняли снова датируется первым принятием), раздел берётся по документам состава (`increment_item → document_version → document.section`), коды нормализуются `section_code_key` — второго правила нормализации не заведено. Принятость — тот же набор статусов, что у скорости, и то же правило «журнал → резерв на поле»: функция `current_increment_statuses` в `cycle_speed` стала публичной (шаг Ф2.2), копии правила нет. Ряд накопительный (`series: [{date, accepted}]`), у каждого раздела — `accepted_count` / `increments_count` и `last_accepted_date`; итог проекта считает каждый комплект один раз, а строка раздела — в каждом разделе, который комплект затронул, поэтому рядом стоит признак `sections_sum_exceeds_total` (правило счёта названо, а не выясняется по расхождению сумм). Принятый комплект без записи журнала даты не получает: он учтён в `undated_accepted` и в счётчиках, но **не в ряду** — придуманная дата хуже отсутствия. Единица названа явно (`unit: 'increments'`): «нормо-часы по разделам» невыразимы, потому что `TaskEstimate` привязана к заданию цикла, а связей «задание ↔ комплект» и «раздел ↔ нормо-часы» нет.

**Отклонение от плана — только при честной базе.** База — `PLAN_BASIS = 'wave_end_date'`: плановая дата окончания цикла (`Wave.end_date`), которую ведёт лид; это единственный план, который в СОД **хранится**. Состояния строки различимы: `fact` (цикл принят полностью, дата приёмки известна — отклонение фактическое), `forecast` (цикл не принят, отклонение от **прогнозной** даты, признак `approximation: true`), `insufficient_data` (данных на прогноз не хватает — цифры нет, причина в `reason`), `no_increments` (комплектов нет), `no_plan` (дата не заполнена). Планового **объёма** (нормо-часов) в СОД нет ни по циклу, ни по этапу — поэтому отклонения по объёму нет вовсе, а не «примерно»: это сказано строкой `planned_norm_hours_volume` в `not_available` с причиной. План этапа (`SpineReleaseStage.planned_end_date`) базой не выбран: панель проектная и этап не выбирает, сравнение с планом этапа — предмет снимка К4 (строка `stage_plan_deviation`). Плановую дату лид может перенести — отклонение считается от **текущего** плана, а не от замороженного базового.

**Прогноз даты приёмки — экстраполяция темпа, с порогом достаточности.** Метод `pace_extrapolation`: темп = (принятий с датой − 1) / дни между первым и последним принятием; дата = последнее принятие + остаток / темп, округление **вверх** с запасом на float (`math.ceil(x − 1e-9)`). Данных «мало» — проверяемое условие, а не вежливость: нужно ≥ `MIN_FORECAST_POINTS = 3` принятий и окно ≥ `MIN_FORECAST_WINDOW_DAYS = 7` дней, иначе `status='insufficient_data'` с причиной и **без даты**. Статусы: `ok` (есть `approximation: true` и `note` «при сохранении темпа; время с последнего принятия в темп не входит»), `complete` (приёмка завершена — отдаётся дата факта, а не прогноз), `insufficient_data`, `no_increments`. «Сегодня» в расчёт не входит: иначе в ряд попадала бы точка, которой в данных нет.

**Интерфейс.** Вкладка «Циклы» (`waves/adapters/tab.py` → `waves/templates/waves/_cycle_panel.html`, включён из `_cycles_tab.html`): блок `cycle-panel` с burn-up по разделам (`cycle-burnup`, строки `cycle-burnup-row` с полосой «принято из» и рядом дат, `cycle-burnup-unit`, `cycle-burnup-undated`, `cycle-burnup-note`), прогноз (`cycle-forecast-date` + `cycle-forecast-approximation` либо `cycle-forecast-insufficient` с причиной, `cycle-forecast-complete`, `cycle-forecast-empty`), база отклонения и явные отказы (`cycle-plan-basis`, `cycle-not-available`). В строке цикла — чип отклонения (`wave-plan-deviation` — «факт» или «прогноз», с подписью базы и даты; `wave-plan-deviation-unknown` — «нет данных»). Приближённое помечено как приближённое, отсутствующее — как отсутствующее: точной цифры у приближённой величины нет ни в шаблоне, ни в подписи.

#### 3.2.4.3. Журнал возврата замечаний предъявления (Ф2.1 шаг 3, R8-часть 2)

**Модель `waves.domain.presentation_return_models.PresentationRemarkReturn`** (миграция `waves.0010`, таблица `waves_presentation_remark_return`) — append-only факт «замечание протокола возвращено в состав работ следующего цикла». Поля: `record` (FK CASCADE — из какого протокола), `issue` (FK PROTECT — какое замечание), `target_wave` (FK PROTECT — в какой цикл), `basis` (основание: `rejected` / `accepted_with_remarks`), `comment` (≤255), `returned_by` (FK PROTECT), `created_at`. Уникальность `uniq_remark_return_once (record, issue, target_wave)` держит «повтор не дублирует» ограничением БД.

**Что считается возвратом.** Возврат дают исходы `rejected` (комплект не принят) и `accepted_with_remarks` (принят с замечаниями); `accepted` возврата не даёт. При смешанном протоколе основание — `rejected` (`BASIS_STRENGTH`: если хотя бы один комплект отклонён, протокол в целом не принят). Правило в спеке не описано, названо в докстринге и в записке `_analysis/sod_r8_remarks.md` §1.1.

**«Следующий цикл».** Отдельного понятия в СОД не было; единственный существующий порядок — `Wave.number` внутри проекта (`create_wave`: `max + 1`, `Meta.ordering = ['number']`). `next_cycle(wave)` возвращает ближайший цикл проекта с номером больше, сервис **предлагает** его по умолчанию, человек может указать другой. Отказы: тот же цикл (`SELF_CYCLE_ERROR`), номер не больше (`BACKWARD_CYCLE_ERROR`), другой проект (`FOREIGN_CYCLE_ERROR`), следующего нет (`NO_NEXT_CYCLE_ERROR`). Номер цикла протокола перечитывается из БД — сравнение решается номером, а не кэшем FK.

**Замечание остаётся замечанием.** Модель `Issue` не меняется (ТЗ R8), нового поля-признака нет: «возвращено» — производное чтение журнала (`returned_issue_ids`). Элемент состава работ следующего цикла на стороне СОД **не создаётся**: состав работ — приёмная сторона К1 (`SpineBacklogItem`), элементы создаёт ГИП, владелец `external_id` — ГИП (контракт §7.2). Журнал фиксирует решение, цикл и основание; строку состава работ заводит ГИП.

**Обход записи закрыт на трёх уровнях — там же, где у исхода** (аудит дважды ловил «защита только на `save()`»): `save()` требует `allow_service_write=True` и отклоняет правку существующей строки, `PresentationRemarkReturnQuerySet` отклоняет `update`/`delete`/`bulk_create`/`bulk_update`, а триггер БД (миграция `waves.0010`) требует транзакционную настройку `sod.presentation_remark_return_writer` (её выставляет только `write_remark_return` из сервиса), `UPDATE` отбивает всегда, `DELETE` — кроме удаления в составе удаления протокола (разрешение `sod.presentation_record_delete`, которое ставит `pre_delete` протокола, — иначе каскад от проекта/протокола перестал бы работать). Остающаяся граница та же, что у `storage_task_estimate_change` (`0068`): `psql`-`INSERT` с вручную выставленной настройкой от сервисного вызова неотличим.

**Сервис и API.** `waves/domain/presentation_returns.py`: `next_cycle`, `return_grounds`, `return_basis`, `returnable_issues`, `return_remarks` (единственный писатель: права ГИП/админ, наличие основания, отбор замечаний, проверка цикла, запись в одной транзакции, идемпотентность по тройке), чтение `remark_returns` / `returns_for_record` / `returned_issue_ids`. Возврат — **отдельное явное действие**, а не автоматика в `record_outcome`: какие замечания возвращать и в какой цикл — решение человека. Вьюхи — `waves/adapters/presentation_return_views.py`: `GET projects/<id>/remarks-returns/` (страница журнала и форма возврата), `GET projects/<id>/remarks-returns/api/`, `POST projects/<id>/presentations/<record_id>/returns/`. Записи читают все, у кого есть доступ к проекту; оформляет возврат только ГИП или администратор.

#### 3.2.4.4. Листы документа как сущность (Ф2.1 шаг 4, R20; решение владельца №5)

**Зачем.** Форма 10 (таблица регистрации изменений, прил. М ГОСТ Р 21.101-2026) пять граф печатала прочерком: состава листов в модели не было, состав изменений хранился свободным текстом `ChangeSetEntry.affected_sheets` («листы 3, 7–9»), а докстринг модели прямо оставлял долг — «строгая валидация номеров появится, когда листы станут сущностью». R20 этот долг закрывает.

**Модели (`storage/domain/sheet_models.py`, миграция `storage.0070_document_sheets`).**

| Модель | Поля | Ограничения |
|---|---|---|
| `DocumentSheet` — реестр листов документа | `document` (FK CASCADE, `related_name='sheets'`), `number` (`PositiveIntegerField`), `title` (≤255, необязательно), `created_at`, `updated_at` | `uniq_document_sheet_number (document, number)`; `CHECK document_sheet_number_bounds` (1…9999 — константы `SHEET_NUMBER_MIN` / `SHEET_NUMBER_MAX` модели); индекс `document_sheet_doc_number_idx`; `ordering = (document_id, number)` |
| `VersionSheetChange` — изменение листа в версии | `version` (FK CASCADE, `related_name='sheet_changes'`), `sheet` (FK **RESTRICT** — лист из истории формы 10 в одиночку не удаляется, но каскад «документ + версии + листы» проходит; миграция `storage.0071`), `kind` ∈ `changed` / `replaced` / `new` / `annulled`, `created_at` | `uniq_version_sheet_change (version, sheet)` — один лист не может быть одновременно «изменённым» и «заменённым» |

**Чему принадлежит лист.** Документу. `Document` уже связан с проектом и разделом, а комплект (`waves.Increment`) ссылается на **версии** документов, не на листы (реестр рисков R-Н2 ТЗ 4.0) — привязка листа к комплекту или к тому была бы выдуманной иерархией. «Всего листов в док.» в форме 10 — число строк реестра документа **на момент записи раскладки версии** (снимок `DocumentVersion.sheets_total_snapshot`, миграция `storage.0071`): форма 10 — регистрационная таблица изменений, и перепечатка подписанной строки не меняет число после пополнения реестра. Снимка нет только у версии без раскладки — там читается текущий состав реестра.

**Как форма 10 читает сущность.** `get_document_change_registration_rows` (сервис `change_permissions`) идёт по версиям, выпущенным по РВИ, и берёт номера из `VersionSheetChange` (сжатие в диапазоны — `format_sheet_numbers`: «1–3, 5»), «Всего листов» — из снимка версии. Два знака пустоты: **«нет данных»** — у версии нет ни одной записи изменения листа (или пуст реестр): это пробел в данных, страница объясняет его оговоркой `data-role="change-table-sheets-note"` и даёт ссылку на реестр; **прочерк** — данные введены, листов этого вида в изменении нет: это факт. Различимость обеспечена в обеих формах: HTML печатает легенду двух знаков всегда (`data-role="change-table-sheets-legend"`), PDF печатает ту же легенду (`change_table_marks_legend`) и в пустой таблице (документ без версий по РВИ) ставит «нет данных» во все клетки плюс оговорку — безмолвного ряда прочерков больше нет.

**Писатель.** Единственный путь записи — сервис `storage/domain/services/document_sheets.py`: `create_sheet` / `update_sheet` (гонка дубля номера: `IntegrityError` переводится в `ValidationError` с текстом «Лист №N уже есть в реестре документа», а не в 500) / `delete_sheet` (удаление запрещено, если лист участвует в изменениях версий — `ValidationError`), `set_version_sheet_changes` (атомарная замена раскладки версии + снимок «Всего листов»; лист обязан быть в реестре **своего** документа, иначе отказ с подсказкой; один номер в двух графах — отказ), `import_affected_sheets` (явный перенос свободного текста `ChangeSetEntry.affected_sheets` в сущность: недостающие номера заводятся в реестре, **вид изменения выбирает человек** — четыре значения формы 10, принятые `normalize_sheet_kind`; сервис больше не пишет «изменённые» по умолчанию за него; никакой автоматики в `upload_document()` — какие листы затронуты, решает выпускающий). Разбор текста — `parse_sheet_numbers` (запятые, `;`, диапазоны `-`/`–`/`—`, префикс «листы»); ошибки ввода — `ValidationError`, как в остальных доменных сервисах `storage`. Печать формы 10 в PDF вынесена в `storage/adapters/change_table_print.py` (`rvi_print` реэкспортирует `build_document_change_table_pdf` — имя прежнее).

**UI и права.** Страница `documents/<id>/sheets/` (`storage/adapters/views/document_sheets.py`, шаблон `document_sheets.html`): реестр (добавить/править/удалить) и раскладка изменений по версиям (четыре поля + выбор вида при переносе из журнала). Чтение — `check_read_permission` документа, запись — `check_write_permission` его раздела; заказчик и проверяющие реестр видят, но не правят (403). Админка — только чтение и **без удаления** (`DocumentSheetAdmin`, `VersionSheetChangeAdmin`: `has_add_permission` / `has_change_permission` / `has_delete_permission` → `False`): удаление в админке обходило бы единственного писателя и стирало историю формы 10.

**Что осталось (не входит в шаг, вопросы владельцу — записка `_analysis/sod_r20_sheets.md` §5):** автоматический разбор листов из PDF; версионность самого реестра (сейчас реестр — текущий состав документа, история живёт в `VersionSheetChange`); связь листа с комплектом/томом; обязательность заполнения реестра при загрузке версии.

#### Группировка циклов (§5.3 шаг 5 и §5.3.1, пакет С5)


Шаг 5 §5.3 выполняется внутри приёма этапа (`storage/domain/services/spine_release_stages.apply_release_stage` → `waves/domain/release_stage_grouping.group_waves`). Относятся циклы проекта, попадающие в рамку `planned_start_date..planned_end_date` **по пересечению дат включительно** (касание границ — пересечение), а если область задана — только те, у которых хотя бы один раздел входит в `section_scope` (**правило OR**, §5.3.1: мультираздельный цикл считается в каждый свой раздел). Уже отнесённый цикл автоматика не переотносит (В2); ручное решение лида (`LeadDecision`) приоритетнее автоматики, и в одном вызове приёма снятый цикл (`detach`) автоматикой не переотносится — но **устойчивость** ручного снятия ограничена (см. абзац «Ручное снятие» ниже).

**Раздел цикла (В3)** — разделы документов в комплектах этого цикла, **независимо от статуса комплекта**, включая `draft`: комплект в черновике уже описывает, что цикл собирается предъявить. Коды сравниваются после нормализации по правилам `spine_stage_scope` (обрезка пробелов) и без учёта регистра — «АР» и « ар » один код.

**Жизненный цикл этапа (§5.4).** `accepted`/`closed` — новые циклы не привязываются, привязанные остаются; `cancelled` — циклы отвязываются в `null` (не удаляются), решения других этапов не затираются, и в этом же вызове цикл ни к какому этапу не переотносится.

**Рамка не задана (В1).** Этап без плановых дат не относит ничего; диагностика `release_stage_frame_missing` идёт в `details.warnings[]` ответа приёма и в лог. Обязательными даты не делаются.

**Смена границ после группировки (§5.4, строка «Смена границ (даты)»).** Приём с изменёнными плановыми датами привязки **не** переотносит, но если к этапу уже отнесены циклы, в `details.warnings[]` и в лог добавляется `release_stage_frame_changed`: «рамка изменена после группировки» — расхождение «границы новые, циклы по старым» не скрывается. Прежние даты снимаются **до** перезаписи записи этапа (`spine_release_stage_record.apply_record` возвращает `(start, end)`), иначе сравнивать не с чем. При `cancelled` замечание не выдаётся: циклы отвязываются, сгруппированного не остаётся.

**Ручное снятие действует на момент вызова — ограничение, а не дефект (m-6 аудита С5).** `LeadDecision.detach` отвязывает цикл, и в том же вызове автоматика его не переотносит; но устойчивого признака «снято лидом» в модели нет и не будет — признак происхождения `auto`/`manual` запрещён решением владельца В2, а без него отличить «лид снял» от «цикл свободен» нельзя. Следствие, принятое осознанно: **следующий приём того же этапа снова привяжет цикл**, если он попадает в рамку и область. Группировка идёт только при приёме (§5.3 шаг 5, В4), поэтому «снято и снова привязано» будет видно в отчёте покрытия К3 (С6/С13), а не молча: скрытого состояния в модели для этого не заводится. Если владелец решит иначе, это потребует пересмотра В2, а не локальной правки сервиса.

**Следствие, зафиксированное осознанно (В4).** Группировка выполняется **только при приёме этапа**; внеконтрактного пересчёта нет. Цикл, созданный после приёма, сам к этапу не привяжется — его относит лид вручную (`LeadDecision(attach=…)`).

**Ещё не сделано (К3, пакеты С6/С13):** `section_coverage[]`, `uncovered_sections[]` и `out_of_scope_waves` в ответе К3 не реализованы — это следующий пакет, и §5.8.1 правило 5 прямо говорит, что отдельной таблицы покрытия не нужно (считается из `Wave.release_stage_external_id` + `Section` + `Increment`/`IncrementStatusLog`).

#### 3.2.4.5. SectionPlanVolume / SectionPlanVolumeChange (плановый объём в чел-часах по разделам)

**Решение владельца (дословно):** «объем работ в чел-часах вводят Руководители разделов по результату своей оценки».

**Зачем.** До этого шага «отклонение от плана» по объёму было честно помечено `not_available`: планового объёма в СОД не хранилось ни по циклу, ни по этапу, сравнивать факт было не с чем (§3.2.4.2). Решение владельца закрывает пробел: план вводит **руководитель раздела** — тот, кто оценивал работу, — а не ГИП и не администратор.

**Модель** — `storage/domain/plan_volume_models.py` (вынесена правилом «файл ≤ 800 строк», импортируется в конце `storage/domain/models.py`, иначе `makemigrations` её не увидит). Таблица `storage_section_plan_volume` (миграция `storage.0074_section_plan_volume`, только файлом, на dev не накатывалась): `project` FK, `section` FK, `plan_hours` (`DecimalField(10,2)`), `author` FK → User (`SET_NULL`), `comment`, `created_at`/`updated_at`; уникальность `uniq_section_plan_volume` (`project`, `section`) — один план на раздел проекта; `CheckConstraint section_plan_volume_range` (`0.01…99999.99`) — границы те же, что у оценки задания (`NORM_HOURS_MIN/MAX`, один источник на сервис, модель и миграцию). Строка без `plan_hours` невозможна: «план не введён» выражается **отсутствием строки**, а не нулём — ноль часов и «никто не оценил» разные факты, и агрегаты обязаны их различать.

**История** — `storage_section_plan_volume_change` (`SectionPlanVolumeChange`, append-only): `plan_hours_old` (`NULL` — первая запись), `plan_hours_new`, `author` (`PROTECT`), `comment`, `created_at`; `volume` — `PROTECT`. Append-only держится тремя уровнями, как у оценок заданий: `save()`/`delete()` модели и `QuerySet.update()/delete()` поднимают `PlanVolumeHistoryImmutable`, плюс триггеры БД `section_plan_volume_change_no_update` / `_no_delete` (функция `storage_section_plan_volume_change_append_only`) в миграции `0074`. **Остаточная граница названа честно (правка 1.75 по аудиту §5.2):** защиты выше действуют только на путях ORM. Мимо них проходят **`_base_manager`/`_default_manager`** (Django обходит переопределённый менеджер), **сырой SQL** (`cursor().execute(...)`, `QuerySet._raw_delete()`, `flush`/`TRUNCATE … CASCADE`), а также **Django-collector при каскадном удалении сущности-владельца**: `PROTECT` на `volume` защищает от удаления плана, но удаление `Project`/`Section` доходит до строк истории через коллектор, который не вызывает `Model.delete()`/`QuerySet.delete()` и потому `PlanVolumeHistoryImmutable` не поднимает. Триггеры БД этот последний путь тоже не снимают: `TRUNCATE`/каскад уровня PG-ограничений зависит от `ON DELETE`; осознанное решение — та же граница, что у принятого `TaskEstimateChange` (`storage.0068`), и так же зафиксирована, как в `docs/ISSUE_LIFECYCLE.md` §2.4. Жёсткое удаление проектов с введённым планом в системе не предусмотрено (проверка этого пути — вопрос §5.1 отчёта аудита, отдельным тестом не закрывался).

**Права (решение владельца).** `storage/domain/services/plan_volume.py`: `managed_section_ids` / `can_manage_section_plan` — руководитель раздела (`profile.role = 'group_leader'`) **только по своему назначению** `SectionAssignment` (пара «проект × раздел»; в её докстроке это и записано как обязанность «подготовка человеко-часов по своей группе/дисциплине»), админ компании — все разделы своего проекта. **Роль проверяется отдельно от назначения** (правка 1.75 по аудиту I-1): назначение `SectionAssignment` само по себе права ввода не даёт — без `role='group_leader'` набор управляемых разделов пуст. Поэтому разработчик, проверяющий, ГИП и админ **чужой** компании получают `PlanVolumeAccessDenied`, даже если назначение на раздел есть (для ГИПа это осознанно: план — оценка исполнителя, подменять её нельзя). Значения и комментарий разбирают `parse_plan_hours` / `_normalize_comment`; `set_section_plan_volume` — одна транзакция с `select_for_update`, запись истории только при фактическом изменении (повтор того же числа идемпотентен, автор и `updated_at` не меняются).

**Агрегация и отклонение** — `plan_volume_report(project, wave_ids=None)`, базы названы константами: `PLAN_BASIS = 'section_plan_volume'` (план — по разделу проекта), `FACT_BASIS = 'task_target_section'` (факт — оценки заданий `TaskEstimate` по **разделу-цели** `DesignTask.target_section`: работу выполняет принимающий раздел, трудозатрат источника в данных нет). Что считается:

* **раздел** — план, факт, `deviation_hours = факт − план`, `deviation_ratio`; состояния `ok` / `partial_fact` (оценены не все задания раздела — `approximation=True`), `no_plan` (плана нет — отклонение `None`, **не ноль**), `no_fact` (план есть, оценок нет — «факт неизвестен»);
* **проект** — `plan_hours`/`fact_hours` только по разделам с планом (иначе частичный план сравнивался бы с полным фактом), `fact_hours_all_sections` для прозрачности, `complete`, `sections_without_plan`, состояние `ok`/`partial`/`no_plan`/`no_fact`;
* **цикл и этап** — суммы плана (по разделам цикла / по области `section_scope` этапа, коды сравниваются `section_code_key`) и факта, но `deviation_hours=None` и `comparable=False` (`state='plan_not_comparable'`): план раздела — объём по проекту целиком, факт цикла/этапа — его часть, вычитание выдало бы несравнимое число за отклонение.

**Аддитивность плана помечена явно (правка 1.75 по аудиту I-2).** План по разделам и по проекту складывается честно (`plan_additivity='additive'`), а по циклам и этапам — **нет**: раздел учитывается **целиком** в каждом цикле/этапе, где он есть (делить план разделов по циклам нечем — решения о таком делении нет). При двух циклах с разделом АР и планом 80 ч план проекта 80, а сумма столбца плана по циклам 160. Поэтому: каждая строка цикла/этапа несёт `plan_additivity='not_additive'`, `reason` говорит это словами, сводка `plan_volume_report['plan_additivity']` (`sections`/`project` — `additive`, `cycles`/`stages` — `not_additive`) отдаётся в JSON-API, а в шаблоне шапка столбца подписана «по разделам цикла, не суммируется» и под таблицей стоит оговорка (`data-role="plan-volume-cycles-additivity"` / `-stages-additivity"`). Это **приближение с названной причиной**, а не выданная за разбивку величина: правило I-7 «одно имя = одно число/смысл» соблюдено — 80 в строке цикла не равно «плану цикла».

**Панель цикла (Ф2.2)** берёт готовый агрегат (`plan_deviation['volume']`) и снимает строку `planned_norm_hours_volume` из `not_available`, как только план введён хотя бы по одному разделу (`plan_volume_not_available_reason`); пока плана нет — строка остаётся с причиной «плановый объём не введён ни одним руководителем раздела».

**UI и API** — `storage/adapters/views/section_plan_volumes.py`, шаблон `section_plan_volumes.html`: `GET|POST /projects/<id>/plan-volumes/` (страница: план, факт, отклонение, маркер достоверности, форма ввода для своих разделов и число записей истории по ним — сами записи истории отдаёт JSON-API, страница их не выводит), `POST /projects/<id>/plan-volumes/set/` (форма, чужой раздел — 403), `GET|POST /projects/<id>/plan-volumes/api/` (JSON: `sections`/`project`/`cycles`/`stages`, `can_manage` по строкам, ошибки 400/403). Вход — кнопка «План, ч-ч» на вкладке «Задания».

**Тесты** — `storage/tests/test_section_plan_volume.py` (36): ввод только своим разделом (есть тест на отказ чужому разделу, ГИПу, разработчику **и разработчику/ГИПу с назначением на раздел**), админ компании с `role='admin'` (не суперпользователь) и отказ админу чужой компании, автор и прежнее значение в истории, идемпотентность, значения и границы, агрегация по разделу/проекту/циклу/этапу, **пометка неаддитивности плана по циклам/этапам в отчёте и на странице**, «нет плана» — честный маркер, снятие строки `not_available` в панели, страница/форма/API.

**Чего нет и почему:** плана по циклу/этапу (деление плана разделов по циклам было бы выдумкой — решений о таком делении нет), базового («замороженного») плана (решение о заморозке не принималось), единиц кроме нормо-часов (ставок и календарей в СОД нет), удаления плана с историей (история `PROTECT`).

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
Project 1─N SpineBacklogItem (spine_backlog_item, К1 вниз); SpineExternalId — реестр соответствий `external_id` всех контрактов
Project 1─N Increment (increments); Wave 1─N Increment (PROTECT — цикл с комплектами не удаляется каскадом); Increment 1─N IncrementItem / DoDItem / IncrementStatusLog
IncrementItem N─1 DocumentVersion (PROTECT, ссылка на версию, не копия)
DoDTemplate 1─N DoDTemplateItem; DoDTemplateItem 0..1─1 Section (только для section_readiness); DoDItem 0..1─1 Section
Increment N─1 PresentationRecord (SET_NULL, поле заведено пакетом Ф0.3); PresentationRecord 1─N PresentationOutcome (CASCADE), PresentationRecord 1─N Issue.presentation (SET_NULL — замечания предъявления)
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
def create_project_from_template(..., object_type=None, deploy_scope="rd", section_codes=ALL_SECTIONS) -> Project: ... (создание проекта с выбором разделов; `section_codes` — отмеченные пользователем коды, `ALL_SECTIONS`/`None` — весь набор пресета/шаблона; пустой выбор и код вне набора пары «стадия × тип»/шаблона → `ValueError` до создания проекта)
def scope_section_choices(object_type, deploy_scope) -> tuple[dict, ...]: ... (набор «стадия × тип» для чекбоксов формы: `code`/`name`/`stage`/`stage_label` в порядке пресета; пустой `object_type` → пустой кортеж, неизвестные значения → `ValueError`)
def normalize_selected_section_codes(selected, object_type, deploy_scope) -> tuple[str, ...]: ... (валидация выбора по справочнику пары; порядок результата — порядок пресета)
def normalize_template_selected_codes(selected, template) -> tuple[str, ...]: ... (то же по набору шаблона структуры `pd`/`rd`/`sections`)

def can_view_all_tasks(user: User, project: Project) -> bool: ... — предикат «видит все задания проекта» (только ГИП/админ); тонкая обёртка над `_is_gip_or_admin`, используется сегмент-контролом вкладки «Задания» (Этап 3), чтобы UI и права не расходились.

**Контур циклов (приложение `waves`, веха Ф0 / R1, R22).** Публичный API — `waves/domain/services.py`; вьюхи и шаблоны вызывают только эти функции (переходы статусов и назначения в обход сервисов запрещены моделью):

def create_wave(user, project, goal, start_date, end_date) -> Wave: ... (ГИП/админ; пустая цель/даты → ValueError; номер = max+1; предупреждение о пересечении дат — атрибут `date_overlap_notice`, не блокирует)
def start_cycle(user, wave) -> Wave: ... (planned → in_progress; повторная проверка цели)
def move_cycle_to_review(user, wave) -> Wave: ... (in_progress → review)
def close_cycle(user, wave, comment='') -> list[DesignTask]: ... (review → closed; возвращает незакрытые задания, не блокирует)
def remove_planned_cycle(user, wave) -> dict: ... (только planned; физическое удаление; данные для PROGRESS.md; цикл с комплектами не удаляется — `ValueError` с текстом «в нём есть предъявляемые комплекты», `ProtectedError` дополнительно перехватывается)
def assign_task(user, design_task, wave) -> DesignTask: ... (права правки задания; wave в том же проекте и в planned/in_progress; wave=None — открепить)
def assign_section_leader(user, project, section, target, is_gap=False) -> SectionAssignment: ... (ГИП/админ; target — участник; is_gap только АР; заменяет прежнее назначение)
def remove_section_leader(user, project, section) -> bool: ...
def is_section_leader(user, project, section) -> bool: ... (хелпер прав роли; назначение только в паре проект × раздел)

**Комплект и контроль готовности (пакет Ф0.2 / R2, R3, R8-1, R22-2).** Публичный API — `waves/domain/increments.py`, `waves/domain/dod.py`, `waves/domain/section_work.py` (тематические модули домена контура циклов; `services.py` — сервисы цикла Ф0.1). Вьюхи вызывают только эти функции:

def create_increment(user, project, wave, name, version_ids) -> Increment: ... (ГИП/админ; версии того же проекта и не из корзины; wave в planned/in_progress; номер = max+1; снимок гейта из активного шаблона + пункт «Готовность раздела» на каждый раздел состава; нет активного шаблона → ValueError)
def add_item(user, increment, document_version, comment='') / remove_item(user, increment, document_version) -> IncrementItem | bool: ... (только «Черновик»; версия того же проекта; remove пересобирает пункты готовности разделов)
def set_dod_item(user, dod_item, comment='') -> DoDItem: ... (матрица прав по kind; отказ ValueError('Пункт закрывается ролью: …'); переключает пункт, пишет done_by/done_at/comment; только в «Черновике»)
def require_dod_complete(increment) -> None: ... (незакрытые обязательные пункты → ValueError('Контроль готовности не закрыт: N пунктов'))
def mark_ready(user, increment) -> Increment: ... (ГИП/админ; draft → ready только при закрытом гейте и непустом составе; пишет IncrementStatusLog)
def delete_draft_increment(user, increment) -> None: ... (ГИП/админ; только draft)
def increment_issues(increment) -> QuerySet[Issue]: ... (открытые замечания документов состава; только чтение, Issue не меняется)
def list_wave_increments(wave) -> QuerySet[Increment]: ... (аннотированные items_count/dod_done/dod_total — без N+1)
def increment_items(increment) / increment_dod_items(increment) / increment_progress(increment) -> tuple[int, int]: ... (состав, гейт и прогресс «закрыто/всего» для UI)
def can_close_dod_item(user, dod_item, rights=None) / close_dod_item_rights(user, project) / close_dod_item_permission_error(dod_item) -> bool | dict | str: ... (матрица прав по виду пункта и текст отказа для UI; `rights` — предрасчёт доступа/роли один раз на запрос, без него предикат считает сам)
def can_view_increments(user, project) / can_manage_increments(user, project) -> bool: ... (участники проекта, кроме заказчика / ГИП проекта или админ)

def create_dod_template(user, name, scope='pd', items=None) -> DoDTemplate: ... (ГИП/админ; пункты — список словарей label/kind/section/is_required/order; раздел только для section_readiness; шаблон создаётся неактивным)
def update_dod_template(user, template, name=None, scope=None, items=None) -> DoDTemplate: ... (правка не меняет уже собранные комплекты — снимок гейта)
def activate_dod_template(user, template) / deactivate_dod_template(user, template) -> DoDTemplate: ... (активный шаблон один; включение снимает признак с прежнего)
def get_active_template() / require_active_template() -> DoDTemplate | None: ... (активный шаблон; отсутствие → ValueError с текстом для UI)
def list_dod_templates() / template_items(template) / template_section_items(template) / section_label(section): ... (страница шаблонов и подписи «Готовность раздела АР»)

def accept_section_work(user, design_task) -> DesignTask: ... (руководитель группы раздела-цели, либо ГИП/админ; «Выполнено»/«На проверке» → «Принято»; журнал DesignTaskStatusLog, accepted_at/closed_by, уведомление исполнителю)
def create_section_task(user, source_section, target_section, title, description, due_date=None, assignee=None) -> DesignTask: ... (руководитель группы своего раздела; валидации — те же, что у create_task)
def section_tasks(user, project) / my_sections(user, project) / can_accept_section_work(user, design_task): ... (фильтр «задания моего раздела», блок «Мои разделы», предикат приёмки; первые две требуют роль `group_leader` **и** назначение на раздел — иначе пустой набор)

**Management-команда:** `python manage.py backfill_profiles [--company ID] [--dry-run]` — создаёт `UserProfile` существующим пользователям без профиля (сигнал `create_user_profile` покрывает только новых), опционально привязывает к компании; роли не перезаписывает, идемпотентна. `python manage.py deactivate_expired_demos` — деактивирует активных пользователей с истёкшим `UserProfile.demo_expires_at` (демо-доступ, §6.2), идемпотентна.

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
   С T5 плана v2 базовый URL принимается аргументом `api_base_url`
   (приоритет: аргумент → `AI_GIGACHAT_API_BASE_URL` → константа);
   `OAUTH_URL` — константа класса.
2. **OpenAICompatibleProvider** (`openai-compatible`, T5 плана v2) —
   любой OpenAI-совместимый endpoint компании: `POST {base}/chat/completions`,
   `Authorization: Bearer <ключ>`, `response_format` только при
   `json_mode=True`, 401/402/403 без ретраев, `follow_redirects=False`,
   проверка адреса `net_guard` перед каждым вызовом; аргумент `model`
   метода `complete()` игнорируется (модель — компании, R10).
3. **StubLLMProvider** — заглушка без API-ключа (контур не падает,
   ответ синтезируется из найденных фрагментов).

Фабрика (T5 плана v2): ai_checks.adapters.llm_http.get_llm_provider(model=None,
company=None); конфигурация — из резолвера `resolve_llm_config(company)`.
`company=None` — системный путь 1:1 как раньше: GigaChat (`AI_GIGACHAT_AUTH_KEY`)
→ Stub. Компания: `openai_compatible` → `OpenAICompatibleProvider` (аргумент
`model` игнорируется), `gigachat` → `GigaChatProvider` (приоритет модели
«UI → компания → система»), таймаут `min(cfg.timeout, 12)`, ретраев 2;
сломанная конфигурация компании — `AIProviderConfigError`, без отката на
системный ключ.

### 5.4. EmbeddingService (ai_checks/ports/embedding.py, Этап 19)
class EmbeddingService(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...
    @property
    def dim(self) -> int: ...            # 1024 (bge-m3 dense)
    @property
    def model_version(self) -> str: ...

С T5 плана v2 у **всех** реализаций есть свойство `space` — канонический
идентификатор векторного пространства из `embedding_space()` (R1):
`bge-m3:{dim}` (Cloud.ru и ONNX — один индекс), `gigachat-embeddings:{model}:{dim}`,
`openai-embeddings:{model}:{dim}`.

Реализации (зачистка 2026-11-10 + T5 плана v2): четыре провайдера, выбор через
единственную фабрику ai_checks.adapters.embedding_factory.get_embedding_service(company=None)
(мёртвая копия фабрики в `embedding_gigachat.py` удалена в T5):

1. **GigaChatEmbedding** (gigachat) — облако Сбера, OpenAI-совместимый
   /v1/embeddings через OAuth-токен GigaChatProvider (api.giga.chat/v1);
   `api_base_url` передаётся внутрь `GigaChatProvider` (свой контур компании).
2. **CloudRuEmbedding** (cloudru) — Cloud.ru Foundation Models, BAAI/bge-m3,
   dense 1024, L2-нормализация (foundation-models.api.cloud.ru/v1).
3. **BgeM3OnnxEmbedding** (onnx) — локальный ONNX-инференс (CPU),
   bge-m3 dense 1024, CLS-pooling + L2 (AI_EMBEDDING_MODEL_DIR); **только
   системный путь** — компанией ONNX не настраивается (`AIProviderConfigError`).
4. **OpenAICompatibleEmbedding** (`openai_compatible`, T5 плана v2) — любой
   OpenAI-совместимый `/embeddings` компании: Bearer-ключ, маппинг по `index`,
   проверка `len(vector) == dim` (иначе `RuntimeError` с подсказкой о
   переиндексации), `model_version='openai:{model}:v1'`, `net_guard` перед
   каждым вызовом, без ключа — ошибка при создании.

**Политика безопасности URL внешнего ИИ-провайдера (T5 плана v2, §2.7, R3;
расширена правкой аудита P1 M-1).** Синтаксис и allowlist — чистый доменный
модуль `ai_checks/domain/url_rules.py` (`validate_base_url_syntax`,
`validate_company_base_url`, `UnsafeURL`; без сети, allowlist
`AI_COMPANY_AI_ALLOWED_HOSTS` читается лениво): только `https`; хост
обязателен; без userinfo/query/fragment; путь не должен заканчиваться на
`/chat/completions` или `/embeddings`; allowlist (пусто — без ограничения).
Сетевые правила — `ai_checks/adapters/net_guard.py`: DNS-резолв и запрет
непубличных адресов (`ipaddress.is_global` + явный запрет multicast/loopback/
link-local/RFC1918/reserved/unspecified, включая IPv6 и IPv4-mapped); любая
ошибка резолва (`socket.gaierror`/`herror`/`timeout`, прочие `OSError` — m-2)
переводится в `UnsafeURL(ValueError)` с безопасным текстом. **Guard применён
ко всем company-`base_url`**: `openai_compatible` (всегда), `gigachat` LLM и
эмбеддинги, `cloudru` — по флагу `base_url_from_company` из резолвера
(`LLMConfig`/`EmbeddingConfig`); синтаксис/allowlist проверяются при создании
адаптера, `ensure_url_allowed` — перед каждым HTTP-вызовом (`GigaChatEmbedding`
использует тот же метод `GigaChatProvider.ensure_base_url_allowed()`). Системные
URL из `settings` не валидируются (обратная совместимость/dev). Дополнительно
`save_company_ai_settings` проверяет непустые `llm_base_url`/`embedding_base_url`
до записи, а в админке эти поля — `readonly_fields`. Остаточный риск — DNS
rebinding (TOCTOU); компании с http-only/LAN-endpoint в v1 не поддерживаются.
Таймауты/`verify_ssl` компанией не задаются (m-3): LLM (включая
`openai_compatible`) — общие `AI_GIGACHAT_TIMEOUT`/`AI_GIGACHAT_VERIFY_SSL`,
эмбеддинги — `AI_EMBEDDING_TIMEOUT`; `verify_ssl` эмбеддингов — `AI_EMBEDDING_VERIFY_SSL`,
а для провайдера `gigachat` — `AI_GIGACHAT_VERIFY_SSL` (R-1 re-check: у
GigaChat-эмбеддингов свой флаг, как в резолвере `_embedding_verify_ssl`). `dim` — всегда
`settings.AI_EMBEDDING_DIM`; v1 предполагает 1024 (i-2).
Форма «ИИ компании» (T7) проверяет `base_url` с DNS-резолвом
(`net_guard.validate_base_url(..., resolve=True)`), а не только синтаксис/allowlist.

### 5.5. VectorBackend (ai_checks/ports/vector.py, Этап 19)
class VectorBackend(Protocol):
    def upsert(self, chunks) -> None: ...
    def search(self, vector, filters, top_k: int) -> list: ...

**Единственная реализация:** PgVectorBackend (PostgreSQL + pgvector, HNSW/cosine). Стабы NullVectorBackend и sqlite-vec не реализуются (решение 06.11.2026: Docker в локальной среде подтвержден).

**Фильтр пространства эмбеддингов (R1, T3 плана v2).** `PgVectorBackend.search` и `ProjectChunkVectorBackend.search` при заданном `filters['embedding_space']` добавляют `embedding_space=...` поверх своих обычных фильтров; `visibility_filter` (tenant 8.2) и проектный/раздельный фильтры не изменены, без фильтра поведение прежнее. Причина — векторы разных моделей несравнимы; пространство хранится на каждом чанке (`InternalChunk.embedding_space`, `ProjectDocumentChunk.embedding_space`, §3.2). Фильтр передаёт `rag_answer` (T6 плана v2) — в оба поиска, только при непустом `space` сервиса эмбеддингов.

**Протаскивание компании в сервисы (T6 плана v2, §2.8).** Четыре точки создания сервисов в `ai_checks/domain/services.py`: (1) `index_document` — `get_embedding_service(company=internal_doc.company or project.company)` (global → `None`), чанки получают `embedding_space` сервиса; (2) `index_project_document` — компания владельца проекта версии (`select_related` включает `document__project__company`), чанки получают `embedding_space`; (3) `rag_answer` — `company_id` (явный аргумент или компания проекта) определяется до фабрики эмбеддингов, в фабрику и в LLM-фабрику уходит компания, поиск получает `embedding_space`; (4) `generate_gip_report` — LLM-фабрика получает `company=project.company`. `company=None` — системная конфигурация 1:1 как раньше; сигнатуры задач Celery не менялись.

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

**Потребители шлюза и границы (решение №11 от 08.12.2026):** ГИП-Ассистент (репозиторий `gip-assistant` — стратегический контур комплекса Stream Harness), ВОР-билдер, Витро-трекер. Правки кода ГИП-Ассистента в этом репозитории запрещены; интеграция — только через контракты `docs/SPINE_CONTRACTS_K1_K5.md` **редакции 2.5 (действует с 14.12.2026)** — направления, источники истины, идемпотентность, SCHEMA_VERSION; открытых вопросов контракт не содержит (§14.1 — все решения В6–В13 приняты). Планируемое расширение шлюза до полного спайна К0–К5 — веха Ф3 (`docs/MASTER_SPEC_4.0.md`, раздел 5); сторона ГИП-Ассистента исполняется в `gip-assistant` (ТЗ 8.0/Спека 8.0).

- `POST /api/v1/projects/` (ГИП-Ассистент) — реализовано в 4A
- `GET /api/v1/projects/{code}/specifications/` (ВОР-билдер)
- `POST /api/v1/projects/{code}/vor/` (ВОР-билдер)
- `POST /api/v1/projects/{code}/issues/sync/` (Витро-трекер)
- `GET /api/v1/projects/{code}/issues/pending/` (Витро-трекер)
- `GET /api/v1/projects/{code}/tasks/` (ГИП-Ассистент)
- `GET /api/v1/projects/{code}/rfis/` (ГИП-Ассистент)
- `GET /api/v1/projects/{code}/sections/` (ГИП-Ассистент, К0-a) — реализовано в Э2
- `GET /api/v1/section-presets/{stage}/{object_type}/` (ГИП-Ассистент, К0-b) — реализовано в Э2
- `GET /api/v1/projects/{code}/speed/` (К4) — объявлен, с 1.57 `501 not_implemented` (П3; область К4 — §3.2.4.1)
- `GET /api/v1/projects/{code}/presentations/` (К5) — объявлен, источника нет: `501 not_implemented` (П3). **Блокеры проверены (1.59, разведка 13.12.2026):** модели `PresentationRecord`/`PresentationOutcome` в СОД нет (пакет Ф0.3, `MASTER_SPEC_4.0.md` §7), у `Issue` нет FK/M2M на `Wave`/`Increment`/`SpineReleaseStage`, писателя исходов протокола нет (`Increment.save()` запрещает смену статуса при сохранении объекта, сервисы Ф0.2 доводят только `draft → ready`; `QuerySet.update()` и `IncrementStatusLog.objects.create()` этой проверки не проходят — блокер держится на отсутствии Ф0.3, правка по аудиту К5-A1); в dev-базе `sod` — 0 фактов предъявлений и 0 замечаний, относимых к этапу. Сторож — `external_api/tests/test_k5_presentations_blocked.py`, пути закрытия и 11 открытых вопросов к ревизии 2.7 — отчёт аудита `docs/audit/2026-12-15-k5-presentations.md` (§1, §5)

**4C/4D и чтение заданий/RFI — реализованные контракты:**
- `GET /api/v1/projects/{code}/specifications/` — scope `projects:read`; возвращает строки `Specification` проекта (id, code, name, section_code, unit, quantity, note).
- `POST /api/v1/projects/{code}/vor/` — scope `projects:create`; создаёт строки `VorItem`; возвращает `{"created": N, "items": [...]}`. Требует admin/gip компании/проекта.
- `POST /api/v1/projects/{code}/issues/sync/` — scope `issues:sync`; принимает `external_id` (опционально), `document_code`, `issue_text`, `status`, `page_number`, `x_ratio`, `y_ratio`. При наличии `external_id` замечание ищется по нему в рамках проекта и обновляется, включая текст; без `external_id` — fallback по `document + description`.
- `GET /api/v1/projects/{code}/issues/pending/` — scope `issues:read`; возвращает замечания в статусах `NEW`, `IN_PROGRESS`, `REJECTED`, включая `external_id` и `assignee_username`.
- `GET /api/v1/projects/{code}/tasks/` — scope `tasks:read`; полный список заданий проекта (`ApiTaskReadSerializer`: id, external_id, title, description, status/status_label/ga_status, priority, source_section/target_section, author/assignee, due_date, is_overdue, overdue_days, days_until_deadline, created_at/updated_at, url) и сводка `summary` (total, overdue, on_hold, awaiting_review, by_status). Требует прав `list_tasks(project, user, 'all')` — ГИП/админ проекта.
- `GET /api/v1/projects/{code}/rfis/` — scope `tasks:read`; список RFI (`ApiRfiReadSerializer`: id, number, number_display `RFI-NN`, external_id, title, description, status/status_label/ga_rfi_state, author/assignee, rfi_due_date, is_overdue, overdue_days, sent_at/answered_at/registered_at/escalated_at/closed_at, request_document/response_document, url) и сводка `rfi_summary_for_gip`; фильтры `status` (список через запятую) и `attention=1` (sent/escalated).

**К0 спайна (Э2; формат — по контракту ред. 2.5) — разделы проекта и пресеты:**
- `GET /api/v1/projects/{code}/sections/` — scope `projects:read`, схема `k0-sections-v1`. Отдаёт **актуальный состав разделов проекта** (истина — СОД): `schema_version`, `project_code`, `project_stage` (`PP`/`PD`/`RD`; стадия нормализуется доменным модулем `storage/domain/stages.py`, поэтому проект с legacy-кодом ПД `P` в базе отдаёт `PD`), `object_type`, `preset_key` (`PD:residential`), `payload_version` (`k0-sections-v1.<sha256(canonical_json)[:12]>`), `generated_at` (ISO-8601 UTC c `Z`), `sections[]` (`code` ≤20, `name` ≤255, `order`, `full_code`, `parent_code`, `canonical_mark`, `state`, `origin`, `payload_version`, `updated_at`). Сортировка `order asc, code asc`; выдача полная (предел 200 строк → `500`); персональные данные и ID БД не передаются. **Подразделы ИОС — такие же строки снимка**, как у образца пресета: `ИОС1…ИОС6`, `parent_code="ИОС"`, полные наименования по ПП № 87, `origin="preset"`; с 1.37 (решение владельца 14.12.2026) они существуют записями раздела в проекте — развёртывание и миграция `0060` их создают, а снимок читает из модели, поэтому расхождения К0-a с К0-b нет. **Честное отсутствие типа объекта:** если `Project.object_type` не заполнен, `object_type` и `preset_key` приходят как `null` (ключи в конверте остаются), а не `""` — пустая строка не входит в `OBJECT_TYPE_CHOICES`, приёмник отклонял из-за неё **весь** снимок, и проект не синхронизировался (правка по живому прогону 12.12.2026). К0-b для проекта без `object_type` недоступен (нет пары «стадия + тип») — это штатно.
- `GET /api/v1/section-presets/{stage}/{object_type}/` — scope `projects:read`, схема `k0-preset-v1`. Пресет-образец по паре «стадия + тип объекта» (`PP`|`PD`|`RD` × `residential`|`public`|`industrial`|`linear`, 12 комбинаций `PRESETS`): `preset_key`, `stage`, `object_type`, `template` (`PD_87` для ПП и ПД, `RD_GOST` для РД), `payload_version`, `generated_at`, `sections[]` (`code`, `name`, `order`, `parent_code`, `canonical_mark`, `note`). Пресет — образец, а не правда проекта; неизвестная пара → `404 not_found`; стадия в пути нормализуется (legacy `P` → `PD`), в конверте всегда канонический код. **Пресеты написаны на словаре разделов проекта** (`PROJECT_SECTION_CODES` = `PD_SECTION_CODES` ∪ `RD_SECTION_CODES`): ПП-пресет — 5 кодов `ПЗ, ПЗУ, АР, КР, ИОС` (облегчённый объём ПП № 87, §1.3.1 контракта), ПД-пресет — **13 / 13 / 13** у жилого, общественного и производственного типов (13 разделов п. 3(1) ПП № 87) и **10** у линейного (`ПЗ` + нормативный состав п. 3(2)); `ПО`/`ТКР`/`ЗС` — разделы линейного объекта и в пресетах нелинейных типов их нет (`PD_LINEAR_ONLY_CODES`), при этом в справочнике `PD_SECTION_CODES` они остаются (16 кодов: пресет типа объекта — состав этого объекта, а не объединение всех ПД-кодов), РД-пресет — подмножество 11 марок `RD_SECTIONS` (жилое 10, без `ТХ`; общественное и производственное 11; линейный 2 — `СС`, `АК`). **Подразделы ИОС входят в пресет отдельными строками** (`sections[]`): коды `ИОС1…ИОС6`, `parent_code="ИОС"`, порядок — сразу за разделом ИОС; коды, имена и порядок те же, что создаёт развёртывание (`{base}-ИОС{N}`, том `{base}-ИОС{N}.K`), потому что и развёртывание (`_populate_presets`), и снимок берут схему из `subsection_code` (`storage/domain/project_templates.py`); подразделы есть у ПД и у ПП (в ПП-пресет входит `ИОС`), у РД их нет. Пять кодов ПП и 13 кодов ПД подразделы не увеличивают — они не коды справочника. Каждый код пресета существует как `Section` — иначе предустановка не может наполнить проект; инвариант «пресет ⊆ справочник своей стадии» закрыт тестами `PresetCodeDictionaryTests` (`storage/tests/test_project_templates.py`), включая проверку строк подразделов по `parent_code` и справочнику подразделов.
- Известные пробелы **на момент Э2** (датированная запись; `state`/`origin`/`parent_code`/`canonical_mark` закрыты в 1.33–1.34, строки подразделов в проекте — в 1.37): у `Section` нет полей `state`/`parent_code`/`canonical_mark`/`origin` и времени изменения. Снимок К0-a отдаёт `state="active"`, `origin` как производную («код в пресете пары → `preset`, иначе `manual`»), `parent_code=null` (иерархии разделов в модели нет — подразделы живут папками), `updated_at` = момент наблюдения факта. `parent_code` заполняется только в К0-b (`"ИОС"` у строк подразделов). Каноническая марка `canonical_mark` выводится из `CANONICAL_MARKS` по совпадению кода (у подразделов ИОС марки ГОСТ нет → `null`).

**Аутентификация API (4A):**
- Заголовок `Authorization: Bearer <token>`. Токен ищется по SHA-256 хэшу, проверяются `is_active`, `expires_at` и активность пользователя-создателя.
- `request.user` = создатель токена (проверка обычных прав), `request.auth` = `ApiToken` (проверка scopes).
- Обязательный scope для создания проекта — `projects:create`.
- Компания проекта берётся из `ApiToken.company`; параметр `company` в теле запроса игнорируется (изоляция компаний).
- Ошибки возвращаются в едином конверте спайна (П4, `external_api/exceptions.py`): `{"status": "error", "code": "...", "error": "...", "details"?: {...}}` плюс переходный ключ `errors` со старым содержимым на одну редакцию контракта. Коды — по §2.3 `SPINE_CONTRACTS_K1_K5`: 401 `unauthorized` (нет/невалидный/истёкший токен), 403 `forbidden` (нет scope), 404 `not_found` (нет проекта либо он чужой компании), 400 `validation_error` (тело не проходит схему), 500 `internal_error`, 501 `not_implemented`.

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

**Демо-доступ (внутренний маршрут, не контракт спайна; 1.78) — `POST /api/v1/demo-access/`:**
- Аутентификация — заголовок `X-Demo-Token` со значением env `DEMO_ACCESS_TOKEN` (`hmac.compare_digest`); секрет не задан/пуст или заголовок не совпал → `403 {"detail": "forbidden"}`. Bearer-аутентификация DRF и общий троттлинг для маршрута отключены (`authentication_classes = []`, `permission_classes = []`, `throttle_classes = []`).
- Тело JSON: `name` (опц., ≤100), `email` (обяз., валидный), `company` (обяз., 1–255), `comment` (опц., ≤2000). `400` — тело не проходит схему; `409 {"code": "email_exists"}` — пользователь с таким email/username (без учёта регистра) уже есть; `201 {"login": email, "password": ..., "expires_at": ISO 8601, "company": ...}`.
- Создаёт одной транзакцией компанию (название гостя) и администратора: `username = email`, случайный пароль, профиль `role='admin'`, `company`, `demo_expires_at = now + 30 дней` (`UserProfile.demo_expires_at`, §3.2). Письмо шлёт stream-forms — СОД почту не отправляет, пароль в лог не пишется. Бизнес-логика — `storage/domain/services/demo_access.py`.
- Деактивация по сроку — management-команда `manage.py deactivate_expired_demos`: активным пользователям с `demo_expires_at <= now` ставит `is_active=False`, печатает число деактивированных, идемпотентна; `demo_expires_at IS NULL`, будущий срок и уже неактивные не затрагиваются.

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

### 8.8. Пять тактических навыков — место в архитектуре [ред. 1.77 · волна Д-2 · правка Д-2.8]

Навыки тактического ИИ-слоя живут в приложении `ai_checks` (состав и контракты — MASTER_SPEC_4.0 §7а.7): `task_completeness_check`, `checklist_draft`, `remark_quality_check`, `rubric_audit`, `lifecycle_gate_recommendation`. Нового контура они не создают — точки включения в существующую архитектуру такие:

- **Где исполняются.** Внутри действующего конвейера проверок (8.4): Celery-задачи `ai_checks`, сервисный слой, `CheckRun` / `PendingCheckResult`. Отдельного шлюза, MCP и draft-Tools в СОД нет.
- **Как обращаются к модели.** Только через порт `LLMProvider` (5.3) — прямых вызовов SDK провайдера в логике навыка нет; заглушка `StubLLMProvider` подключается без правки навыка.
- **Как логируются.** Каждый внешний вызов модели пишется в `LLMCallLog` (3.2, 8.4 п. 5): провайдер, модель, назначение (`purpose`), расход токенов, задержка, связь с прогоном (`check_run`); тело документа в журнал не попадает.
- **Граница полномочий.** Навык отдаёт черновик-предложение и подпись на форме: статусы документа, `Issue`, пункты чек-листа и состав работ меняет человек (8.5, HANDOFF №8). Rule-части (`task_completeness_check` пп. 1–4, гейт 7а.6, критичность 7а.3) работают без ИИ-фундамента; LLM-части — по порогам эталонов Э-9…Э-13.
- **SaaS-граница.** `checklist_draft` в SaaS-контуре остаётся в статусе `pilot`: его вход — RAG по нормативке, а она on-prem-опция (8.6) и в SaaS не поставляется. `rubric_audit` требует периодического запуска (Celery Beat).

### 8.9. Настройки ИИ компании: вьюха, форма, права (T7 плана v2)

- **Маршрут:** `GET/POST /ai/settings/` — имя `ai_checks:ai_settings`; вьюха `ai_checks/views_ai_settings.py` (отдельный модуль: `ai_checks/views.py` — 754 строки, лимит 800), шаблон `ai_checks/templates/ai_checks/ai_settings.html` (наследует `storage/base.html`).
- **Гейт:** `AI_CHECKS_ENABLED=False` → 404 (как у остальных ИИ-вьюх); аноним → 302 на вход (`@login_required`); страница без кэша (`@never_cache`), только GET/POST.
- **Права:** только `admin` своей компании — профиль есть, `role == 'admin'`, компания из `request.user.userprofile.company`; иначе `PermissionDenied` (403). Суперпользователь — на тех же условиях и в пределах своей компании из профиля (без компании — отказ, выбор произвольной компании не предусмотрен). Роли `gip`/`manager`/`developer`/`viewer`/`normocontrol`/`checker` и прочие — 403 (GET и POST одинаково). `company_id`/`company` из POST игнорируются: чужую компанию нельзя ни прочитать, ни изменить.
- **Форма** `CompanyAISettingsForm(forms.Form)` (`ai_checks/forms.py`, не ModelForm): LLM — «использовать системные настройки», провайдер (`gigachat`/`openai_compatible`), модель, API-ключ (`PasswordInput(render_value=False)`, `autocomplete=off`, без `value`, пусто = не менять), `base_url`; эмбеддинги — то же (провайдеры `cloudru`/`gigachat`/`openai_compatible`) + подсказка о полной переиндексации при смене пространства; флажки «Очистить ключ» (LLM и эмбеддинги) — старше введённого ключа.
- **Валидация:** проверяются только **активные** секции (`*_use_system=False`) — поля выключенной секции резолвером игнорируются, поэтому её `base_url`, модель и обязательность ошибок формы не дают, а `base_url` выключенной секции не передаётся в `save_company_ai_settings` и не меняется в строке (F-1 аудита P2: иначе устаревший URL или модель не из allowlist не дали бы вернуть секцию на системные настройки). При `*_use_system=False` ключ обязателен (введённый или уже сохранённый; у `gigachat`-эмбеддингов засчитывается ключ LLM компании — правило §2.6); `openai_compatible` требует `base_url`, модель и API-ключ; модель LLM у `gigachat` — только из `settings.AI_AVAILABLE_MODELS` (для `openai_compatible` модель свободная); провайдер — только из choices модели; непустой `base_url` проверяется `net_guard.validate_base_url(..., resolve=True)`: только https, без userinfo/query/fragment и пути эндпоинта, allowlist `AI_COMPANY_AI_ALLOWED_HOSTS`, DNS-резолв и запрет непубличных адресов (ошибка — у поля, текст безопасен); ввод ключа без `AI_SECRET_KEY` — ошибка формы (сервис `save_company_ai_settings` до записи), запись не меняется.
- **Сохранение и PRG:** `save_company_ai_settings` (шифрование Fernet, «пусто = не менять», очистка, `updated_by`); успех → `messages.success` + редирект на ту же страницу (PRG); при смене пространства эмбеддингов (`embedding_space()` до/после) — `messages.warning` с текстом о полной переиндексации; ошибки — в форме (ответ 200), открытый ключ обратно в HTML не возвращается.
- **Шаблон:** только маска «ключ задан / ключ не задан» (булевы флаги `llm_key_set`/`embedding_key_set` из вьюхи); значения ключей и Fernet-токены не рендерятся ни в `value`, ни в `data-*`, ни в комментариях; постоянная подсказка о переиндексации при смене модели/провайдера и о невидимости global-источников в чужом пространстве.
- **Ссылка:** карточка «ИИ компании» в `storage/adapters/templates/storage/dashboard.html` — только при `ai_checks_enabled` и `user.userprofile.role == 'admin'`; навигационная подсказка, не защита (доступ проверяет вьюха). Тесты — `ai_checks/tests/test_ai_settings_view.py`.

### 8.10. Проверка подключения ИИ компании — проба (T8 плана v2)

- **Действие и права:** `POST /ai/settings/` (`ai_checks:ai_settings`) с `action=test` (CSRF, скрытое поле формы-кнопки «Проверить подключение»); отдельный URL не заводился. Гейт и права те же, что у страницы: `@login_required` (аноним — 302), `role == 'admin'` со своей компанией из профиля (иначе 403), `AI_CHECKS_ENABLED=False` → 404. `company_id` из POST игнорируется. Проверяется **сохранённая** конфигурация компании — черновик формы из того же запроса не читается; ответ 200 со статусами в HTML (без PRG).
- **LLM:** провайдер создаётся из `resolve_llm_config(company)` с `timeout=min(cfg.timeout, 12)` и `retries=1`; один запрос `complete([{'role': 'user', 'content': 'ping'}])`. Статус успеха — «LLM: подключение OK (провайдер, модель)». Для `openai_compatible` (и company-URL `gigachat`) проверку URL выполняет адаптер: `net_guard.ensure_url_allowed` до HTTP-вызова. Системный GigaChat без ключа — заглушка: статус «API-ключ не задан, используется заглушка; подключение не проверялось», сетевого вызова нет.
- **Эмбеддинги:** сервис из `resolve_embedding_config(company)` с `timeout=min(cfg.timeout, 10)` (таймаут — на попытку; ретраи адаптеров не увеличиваются); один `embed_texts(['проверка подключения'])`; обязательная проверка `len(vector) == cfg.dim` (1024). Успех — «Эмбеддинги: подключение OK, пространство <space>, размерность 1024»; иная размерность — явный отказ «получена размерность N вместо 1024 — модель несовместима с индексом» (векторы не подменяются, старые чанки не портятся, переиндексация — по R1).
- **Санитизация и логи:** любое исключение пробы (`AIProviderConfigError`, `AISecretKeyError`, `UnsafeURL`, `RuntimeError`, `httpx.HTTPError`, `ValueError` и прочие) перехватывается во вьюхе и превращается в безопасный статус; `httpx.TimeoutException` — статус «таймаут»; из текста ошибки известные открытые ключи (расшифровка токенов строки best-effort) и Fernet-токены (`gAAAAA…`) заменяются на `***`, длина обрезана до 300 символов. В лог пишутся только факт и санитизированный статус (без ключа и тела ответа); в HTML ключа и Fernet-токена нет.
- **Побочных эффектов нет:** настройки компании не меняются, `LLMCallLog` не пополняется, `updated_by` не трогается. Без своей секции (демо/`use_system=True`) проба идёт по системной конфигурации; своя сломанная конфигурация — ошибка видна в блоке результата.
- **Границы v1:** таймауты пробы — константы (`PROBE_LLM_TIMEOUT=12`, `PROBE_EMBEDDING_TIMEOUT=10`), компанией не редактируются; у адаптеров эмбеддингов ретраи заданы константой модуля (в пробе не увеличиваются, таймаут ограничен на каждую попытку), поэтому суммарное время эмбеддинг-пробы при недоступном провайдере может превысить 10 с (подсказка страницы, докстринг и текст статуса таймаута сформулированы «на попытку» — F-2 аудита P2); произвольные размерности (≠1024) — вне v1. Реализация — `ai_checks/views_ai_settings.py` (`run_connection_probe`), отдельный доменный модуль не заводился (§2.1: сеть — в адаптерах). Тесты — `ai_checks/tests/test_ai_settings_probe.py`.

### 8.11. Границы v1 и эксплуатационные оговорки «ИИ компании» (T9 плана v2)

Финальная сверка синхронных доков с кодом (T9; код не менялся) собрала ограничения пакета в одном месте; устройство — §3.2 (`CompanyAISettings`), §5.3–5.5 (порты, адаптеры, политика URL), §8.9–8.10 (вьюха, форма, права, проба).

- **Переменные окружения пакета.** `AI_SECRET_KEY` — ключ Fernet для ключей компаний (`sod_core/settings.py`, по умолчанию пусто); без него ввод и использование ключей компании — fail-closed (`AISecretKeyError` → `AIProviderConfigError`), системный путь от него не зависит. `AI_COMPANY_AI_ALLOWED_HOSTS` — необязательный allowlist хостов company-`base_url` (пусто — без allowlist). Таймауты/`verify_ssl`/`dim` компанией не редактируются: LLM (включая `openai_compatible`) — `AI_GIGACHAT_TIMEOUT`/`AI_GIGACHAT_VERIFY_SSL`, эмбеддинги — `AI_EMBEDDING_TIMEOUT`/`AI_EMBEDDING_VERIFY_SSL`, у `gigachat`-эмбеддингов — `AI_GIGACHAT_VERIFY_SSL` (R-1 re-check, исправлено в T7 — запись 1.85), `dim` — `AI_EMBEDDING_DIM`.
- **Ротации `AI_SECRET_KEY` в v1 нет** (D3 плана v2): смена или удаление ключа даёт fail-closed с понятной ошибкой, ключи компаний не перешифровываются; ротация и команда перешифровки — отдельный пакет.
- **Размерность — только 1024.** Колонки pgvector — `vector(1024)`; OpenAI-совместимые эмбеддинги принимаются, только если модель отдаёт ровно 1024 измерения (проверка в адаптере и в пробе), иная размерность — явная ошибка; произвольные размерности — отдельный пакет со сменой колонок/индексов и переиндексацией (C1 плана v2).
- **Пространства (R1).** Фильтр по `embedding_space` применяется после HNSW-сканирования — при многих пространствах выдача может быть неполной (R15); global-источники индексируются системной конфигурацией и не видны компании с другим пространством; смена модели/провайдера эмбеддингов требует переиндексации (форма предупреждает).
- **Сеть (R3).** Остаточный риск — DNS rebinding (TOCTOU): проверка перед каждым вызовом плюс allowlist; компании с http-only/LAN-endpoint в v1 не поддерживаются; системные URL из `settings` не валидируются (dev и обратная совместимость).
- **Проба.** Таймауты — константы и ограничены **на попытку**: LLM ≤ 12 с (`retries=1`; у GigaChat один проход — это OAuth + chat), эмбеддинги ≤ 10 с; внутренние ретраи адаптеров эмбеддингов (константа модуля — до 3 попыток с паузами; у GigaChat каждая попытка включает получение токена) не отключаются, поэтому суммарное время при недоступном провайдере может превысить 10 с (UI и докстринги — «на попытку», F-2 аудита P2); проба не пишет `LLMCallLog` и не меняет настройки.
- **Миграции пакета:** `ai_checks.0015_companyaisettings` (модель), `ai_checks.0016_chunk_embedding_space` (поля `embedding_space` + бэкфилл), `ai_checks.0017_alter_internalchunk_embedding_space_and_more` (`CharField(160)` — правка m-1 аудита P1). План v2 называл две миграции; третья добавлена по вердикту аудита. Откат `0017` после появления значений длиннее 120 символов требует предварительного сокращения значений (R-3 re-check).
- **Вне v1:** квоты и rate limit, пользовательский уровень настроек, ротация ключей, перевод почтовой LLM-классификации на настройки компании, изменение поведения существующих ИИ-вьюх и tenant-фильтров RAG.

## 9. Приложение help (вкладка «Помощь», этап H1)

- Модели и миграции отсутствуют: статьи — файлы docs/help/*.md (YAML-шапка: slug, title, section, order, keywords, updated).
- help/content.py — загрузчик: PyYAML для шапки, markdown-it-py (html=False) для тела, якоря заголовков через mdit-py-plugins. Кэш в процессе, сигнатура по mtime; битый файл пропускается с warning, страница не падает.
- Маршруты: /help/ (редирект на start) и /help/<slug>/ (неизвестный slug → 404). Все вьюхи под LoginRequiredMixin.
- Каталог статей задаётся settings.HELP_CONTENT_DIR (BASE_DIR / 'docs' / 'help') и попадает на прод вместе с git-чекаутом.
- Ссылка «Помощь» в топбаре статична (start); контекстность по вкладке — этап H3 (help/context_map.py).
- static/js/sw-bypass-list.js перегенерирован скриптом; /help/ исключён из кэша сервис-воркера.

## 10. Почтовый контур (mail/) — контур К10 (волна P; P-1–P-7б реализованы)

Контур К10 (ТЗ 2.4, Спека 3.0 волна P): обработка внешней электронной почты — сбор, реестр, конвертация «письмо → задание/документ» (P-3), LLM-сортировка (P-5), RAG-индексация (P-6). Реализованы: P-1 (модели, реестр, порт транспорта), P-2 (боевой IMAP/SMTP-транспорт, Celery/Beat, watermark, шифрование секрета, лок, алерты), P-3 (конвертации и отправка), P-5 (локальная LLM-сортировка, справочник категорий, дашборд почты), P-6a (рабочие ящики сотрудников, ручной завоз `.eml`, задания по письму), P-7б (IMAP-поллер ящиков сотрудников), М-4-UI (поиск, оригинал `.eml`, пагинация, массовые действия) и В11 (суточный лимит писем). Не мессенджер и не корпоративный чат (осознанный отказ ТЗ 1.4). Отложенные работы — §10.7.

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
| EmailDocumentLink | Письмо ↔ Document ядра, note | уникальность (incoming_email, document); PROTECT по документу; связи «документ зарегистрирован из письма» (правило чтения pdo/В6 удалено 10.12.2026 вместе с ролью) |
| EmailNumberRegistry | Счётчик номеров НА КОМПАНИЮ: last_incoming, last_outgoing | OneToOne company; паттерн ChangePermissionRegistry ядра: select_for_update, сквозные номера без дыр; нумерация «П-YY-N»/«ИСХ-YY-N» |
| EmailCategory | Справочник категорий сортировки P-5: code(slug, unique), title, description, notify_route(none/task/document/notify), sort_order, is_active, updated_at | конфигурируемые данные (ТЗ 5.2/8.3), правка администратором без релиза; стартовый набор 7 кодов сеется миграцией mail/0005; письмо хранит код, неизвестный/отключённый — отказ; маршруты зафиксированы на будущее, до сервиса уведомлений не выполняются |

### 10.3. Схема статусов письма (правило 2 Спеки)

```
new ──→ classified ──→ in_task ──→ registered ──→ archived
  │          │              │             │
  └──────────┴──────────────┴─────────────┴──→ archived

любой статус (кроме archived) ──→ spam (восстановимо; право оператора почты: ГИП/РО/админ)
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

### 10.5. Права почтового контура (оператор почты)

Оператор почты — не отдельная роль, а скоуп ролей `MAIL_OPERATOR_ROLES` = gip, manager, admin (`mail/domain/services.py`). Роль `pdo` («инженер ПДО») удалена 10.12.2026: почтовый контур ведёт каждый сотрудник самостоятельно, выделенный оператор почты не нужен.

| Действие | Роли (Спека P1) | Реализация (код) |
|---|---|---|
| Просмотр реестра | все штатные | admin, manager, gip, group_leader, developer, checker, normocontrol, viewer (`STAFF_ROLES`); customer/contractor — внешние, не допускаются |
| Привязка проекта/исполнителя | ГИП, РО | gip, manager (`MAIL_ASSIGN_ROLES`) |
| Смена категории | ГИП, РО, админ | gip, manager, admin (`MAIL_OPERATOR_ROLES`) |
| «Спам» / восстановление | ГИП, РО, админ | gip, manager, admin (`MAIL_OPERATOR_ROLES`) |
| Ручной (аварийный) сбор | ГИП, РО, админ | gip, manager, admin (`can_fetch_mail`) |
| Конвертации «задание/документ», «Перенаправить», ответ из задания | оператор почты (Спека P3) | gip, manager, admin (`can_convert_email`); отправка исходящего — по-прежнему ГИП/РО (`can_assign_email`): оператор почты готовит черновик |
| Чтение карточки документа, созданного из письма | общая матрица прав ядра | отдельного правила нет (узкий предикат В6 «только свои письма» удалён вместе с ролью `pdo`): gip/manager/admin читают документы компании по `check_read_permission`; редактирование — по `check_write_permission` |
| Досье объекта `/mail/objects/<project_id>/dossier/` | владелец ящика, ответственный задания, админ | `can_view_object_dossier`: безусловно — только `admin`; остальные — владелец ящика, из которого пришло подтверждённое письмо объекта, или ответственный задания по нему |

Удаление роли `pdo` (10.12.2026) **не меняет круг лиц, видящих досье объекта**: гейт `can_view_object_dossier` (`mail/domain/services.py`) был `('pdo', 'admin')`, стал `('admin',)`; ГИП и руководитель отдела попадают в досье только по прежним основаниям — владелец ящика или ответственный задания.

Суперюзер проходит проверки по конвенции ядра (is_superuser). Мультитенантность: письма фильтруются по компании профиля; письма компании A не видны B (включая действия); письма ручного завоза до подтверждения привязки видны только владельцу ящика.

### 10.6. UI (правило 3 Спеки)

- Страница «Почта» (`/mail/`): реестр с фильтрами (статус, категория, проект, исполнитель, срок, поиск по теме/тексту, период, от кого, сортировка), HTMX-перегрузка списка (`hx-get` формы → `#mail-list`, фрагмент `_inbox_table.html`), пагинация 50 писем, кнопка «Собрать почту» (POST `/mail/fetch/`) и бейдж «сбор остановлен N минут»; массовые actions «Спам», «В архив», «Подтвердить привязку» (POST, лимит 200 id).
- Карточка письма (`/mail/<id>/`): вложения с SHA-256 и скачиванием (`mail:attachment_download`), оригинал `.eml` (`mail:email_original`), панель действий, блок связей; подсказка LLM (категория, уверенность, «Принять/Изменить»), действия конвертаций.
- Действия: привязка (проект/исполнитель), категория, «Спам»/«Не спам», конвертации P-3 — рабочие, без заглушек 501:
  - «Создать задание» (`GET/POST /mail/<id>/create-task/`) — форма предзаполнена темой/текстом/сроком; проект и разделы (без COMMON), исполнитель, приоритет; POST → `DesignTask` в DRAFT, `EmailTaskLink` (всегда), письмо → `in_task`, редирект в карточку задания. Чекбокс «Копировать вложения в задание» (по умолчанию выключен, В8): при включении файлы письма копируются как `DesignTaskAttachment` kind=input, исходные не изменяются; автор задания — инициатор конвертации (В9).
  - «Зарегистрировать документ» (`GET/POST /mail/<id>/register-document/`) — вложения → версии одного документа ядра через `upload_document` (пустой шифр → ГОСТ-генерация, шифр первого файла переиспользуется), `EmailDocumentLink`, письмо → `registered`, редирект в карточку письма (прослеживаемость — блок «Связи»).
  - «Перенаправить» (`GET/POST /mail/<id>/forward/`) — черновик «Fwd: …» с цитатой, related_object — письмо; отправка — явное действие.
  - Карточка исходящего (`/mail/outgoing/<id>/`) — черновик «Re: …»/«Fwd: …», отправка (`send_outgoing_email`, ГИП/РО) через SMTP-транспорт P-2, рег. № «ИСХ-YY-N»; карточка задания ядра — блок «Источники» и форма «Ответить письмом» (`mail:task_reply`).
- P-5: дашборд почты (`/mail/dashboard/`) — объём, доля писем без ручной правки, просроченные; очередь подтверждения (письма с подсказкой без подтверждения); справочник категорий в админке.
- P-6a: ручной завоз `.eml` (`/mail/import/`), очередь владельца (`/mail/queue/`), «Мои задания» (`/mail/my-tasks/`), досье объекта (`/mail/objects/<project_id>/dossier/`), карточки ящиков (`/mail/mailboxes/`, синхронная проверка подключения).
- Скрыто от заказчика: реестр, карточки и действия почтового контура (только штатные роли своей компании).

### 10.7. Фактический объём и отложенные работы

- **Реализовано:** P-1 — модели, реестр `/mail/`, порт `MailTransport` + `NullTransport`; P-2 — `ImapSmtpAdapter`, Celery/Beat, redis-лок, Fernet-шифрование секрета, алерты останова, лимиты 100/25 МБ, `smtp_host`/`smtp_port`, ротация ключа; P-3 — `create_task_from_email`, `register_email_document`, `forward_email`, `reply_to_task`, `send_outgoing_email`, рег. номера `EmailNumberRegistry`, `MAIL_OPERATOR_ROLES`; P-5 — локальная LLM-сортировка (подсказка без автоприменения, SPAM только человеком), справочник `EmailCategory`, `LLMCallLog` (purpose `mail_classify`), дашборд почты, контрольный набор 200 писем; P-6a — `Mailbox`, `MailTask`, ручной завоз `.eml`, гибридная привязка к объекту, досье; P-7б — IMAP-поллер ящиков сотрудников (только INBOX, `BODY.PEEK`, бюджет цикла); М-4-UI — поиск, оригинал `.eml`, пагинация, массовые действия, sticky-слой; В11 — суточный лимит входящих.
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
