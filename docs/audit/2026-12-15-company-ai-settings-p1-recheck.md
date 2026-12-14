# Повторная проверка (re-check) пакета P1 (T1–T6) фичи «Клиент подключает свой ИИ (LLM + эмбеддинги) через вьюшку в СОД»

**Пакет:** P1 = T1–T6 плана v2 (`company_ai_settings_PLAN_rev2.md`).
**Диапазон пакета:** `45ebc80..85b5000` (T1–T6); правки по вердикту — `4eb2972` поверх аудит-коммита `66ad700`.
**Ветка / HEAD:** `feat/company-ai-settings`, HEAD `4eb2972`.
**Дата:** 15.12.2026 (проектная дата; коммит по часам хоста — 2026-12-14).
**Аудитор:** 代码审查员 (независимая повторная проверка; код не менялся; в репозиторий добавлен только этот файл отчёта).
**Вердикт:** **APPROVE** (0 BLOCKER, 0 MAJOR; остаточные замечания — ниже, не блокируют).

---

## 0. Метод, что прочитано и что прогнано

| Проверка | Способ | Результат |
|---|---|---|
| состояние дерева | `git rev-parse --abbrev-ref HEAD`, `git rev-parse --short HEAD`, `git status --porcelain` | ветка `feat/company-ai-settings`, HEAD `4eb2972`; в дереве только чужие untracked (`.dsh/`, `_analysis/*.md`, `ai_checks_media_cey9kvoi/`) — не тронуты |
| состав fix-коммита | `git show --stat --oneline 4eb2972`, `git show --name-only --format="" 4eb2972` | 14 файлов, все ожидаемые; `ai_checks_media_*`, `_analysis/*`, `.dsh/` нет; `docs/PROGRESS.md` и `docs/ARCHITECTURE.md` в том же коммите |
| первичный аудит | `docs/audit/2026-12-15-company-ai-settings-p1.md` (целиком) | прочитано; вердикт CHANGES REQUIRED (M-1, m-1…m-3, i-1…i-4) |
| отчёт исполнителя | `C:\Users\abelo\Stream Harness\recon\company_ai_settings_P1_FIX_REPORT.md` | прочитано; проверялось по коду/diff, не на слово |
| план и регламент | `company_ai_settings_PLAN_rev2.md` §2.3, §2.6, §2.7, §2.10, §4 R3, §10; `HARNESS_RULES.md` §6–9; `AGENTS.md` (в контексте) | прочитано |
| diff правок | `git diff 66ad700..4eb2972` (код, доки, новый тест) | прочитано; ключевые файлы дополнительно прочитаны целиком/фрагментами |
| код | `ai_checks/domain/url_rules.py`, `ai_checks/adapters/net_guard.py`, `ai_checks/adapters/llm_http.py`, `ai_checks/adapters/embedding_gigachat.py`, `ai_checks/adapters/embedding_onnx.py`, `ai_checks/adapters/embedding_factory.py`, `ai_checks/domain/ai_settings.py`, `ai_checks/admin.py`, `ai_checks/migrations/0017_*.py`, `ai_checks/tests/test_company_ai_url_guard.py` | прочитано |
| точечные тесты | `manage.py test ai_checks.tests.test_company_ai_url_guard ai_checks.tests.test_openai_compatible ai_checks.tests.test_company_ai_adapters ai_checks.tests.test_ai_settings_resolver ai_checks.tests.test_embedding_space ai_checks.tests.test_company_ai_services ai_checks.tests.test_gigachat ai_checks.tests.test_gigachat_embedding ai_checks.tests.test_embedding_cloudru ai_checks.tests.test_company_ai_settings_model --settings=accept_settings --parallel 4 --verbosity=1` | **253 теста, OK** (5.948 с) |
| Django check / миграционный дрейф | `manage.py check --settings=accept_settings`; `manage.py makemigrations --check --dry-run --settings=accept_settings` | `System check identified no issues (0 silenced)`; `No changes detected` |
| миграция `0017` | проба `C:\Users\abelo\AppData\Local\Temp\sod_accept\ai_0017_migration_probe.py` на отдельной `test_sod_ai_0017_probe` | накат 0017 → 160 у обеих таблиц; откат до 0016 → 120; повторный накат → 160; `test_*`-БД удалена; **RESULT: PASS**. Dev-база `sod` не использовалась |
| гигиена / лимит 800 / зависимости | подсчёт строк, grep добавленных строк, AST-проверка, `git diff --check 66ad700..4eb2972` | новых файлов >800 нет; `print(`/`TODO`/`FIXME` в добавленных строках нет; новых зависимостей нет (`requirements.txt` не менялся); diff-check чист |
| PostgreSQL | `docker ps --filter name=sod-db-dev` | контейнер `sod-db-dev` healthy, порт 5433; dev-база не трогалась |

**Команды запускались через `.venv\Scripts\python.exe`, `PYTHONPATH=C:\Users\abelo\AppData\Local\Temp\sod_accept`.**

### Состав fix-коммита `4eb2972`

```
ai_checks/adapters/embedding_factory.py
ai_checks/adapters/embedding_gigachat.py
ai_checks/adapters/embedding_onnx.py
ai_checks/adapters/llm_http.py
ai_checks/adapters/net_guard.py
ai_checks/admin.py
ai_checks/domain/ai_settings.py
ai_checks/domain/models.py
ai_checks/domain/url_rules.py
ai_checks/migrations/0017_alter_internalchunk_embedding_space_and_more.py
ai_checks/tests/test_company_ai_url_guard.py
docs/ARCHITECTURE.md
docs/PROGRESS.md
sod_core/settings.py
```

Чужих файлов и тестовых артефактов (`ai_checks_media_*`, `_analysis/*`, `.dsh/`) в коммите нет. Синхронные доки (`PROGRESS`, `ARCHITECTURE` 1.83 → 1.84) включены в тот же коммит.

---

## 1. Статус находок первичного аудита

| Находка | Серьёзность | Статус | Основание (файл:строка) |
|---|---|---|---|
| **M-1** | MAJOR | **Закрыта** | guard распространён на все company-`base_url`: `url_rules.py:56-90,110-122`; `net_guard.py:104-132,135-156`; флаг в резолвере `ai_settings.py:339-342,371-380` и `:396-399,430-442`; адаптеры `llm_http.py:226-246,296-302`, `embedding_gigachat.py:115-121,169-174`, `embedding_onnx.py:281-287,328-332,374-377`; фабрики `embedding_factory.py:53-78`; админка `admin.py:102-105`; запись `ai_settings.py:514-529,566-570,594-600`; тесты `test_company_ai_url_guard.py:220-423,428-501` |
| **m-1** | MINOR | **Закрыта** | `models.py:179-187,253-261` (`max_length=160`); миграция `0017_alter_internalchunk_embedding_space_and_more.py:14-22` (`AlterField`×2); тесты `test_company_ai_url_guard.py:507-572`; `makemigrations --check` — чисто; проба накат/откат — PASS |
| **m-2** | MINOR | **Закрыта** | `net_guard.py:104-113` (`except (OSError, UnicodeError, ValueError)` → `UnsafeURL` с безопасным текстом); тесты `test_company_ai_url_guard.py:188-214` (herror/timeout/OSError, текст без деталей) |
| **m-3** | MINOR | **Закрыта** (политика зафиксирована; остаточная неточность формулировки — R-1) | `ai_settings.py:43-49`; `llm_http.py:149-153`; `docs/ARCHITECTURE.md:1689-1692`; `sod_core/settings.py:221-227`; тест `test_company_ai_url_guard.py:578-610` |
| **i-1** | INFO | **Не закрыта** (вне задания правок; на вердикт не влияет) | `ai_checks/domain/services.py` — 2115 строк, в fix-коммит не входит; долг прежний |
| **i-2** | INFO | **Закрыта** (документированием) | `ai_settings.py:50-55,151-157,474-483`; `docs/ARCHITECTURE.md:1691-1692`; тесты с override `dim` не сломаны (253 OK) |
| **i-3** | INFO | **Закрыта** (вместе с M-1) | `save_company_ai_settings` валидирует непустые URL до записи: `ai_settings.py:514-529,566-570,594-600`; админка — `admin.py:102-105` |
| **i-4** | INFO | **Закрыта** | новый модуль `test_company_ai_url_guard.py` — 610 строк, 22 теста; `test_ai_settings_resolver.py` — 793 строки, не изменялся |

---

## 2. Проверка M-1 (детально)

1. **Синтаксис и allowlist.** Вынесены в чистый доменный `ai_checks/domain/url_rules.py`: только `https`, обязательный хост, запрет userinfo/query/fragment, запрет пути эндпоинта (`/chat/completions`, `/embeddings`), allowlist `AI_COMPANY_AI_ALLOWED_HOSTS` читается лениво (`url_rules.py:56-90,98-122`). `net_guard` делегирует синтаксис/allowlist и добавляет DNS/публичность (`net_guard.py:135-156`).
2. **DNS/публичные IP перед каждым вызовом.** `_assert_public_host` резолвит хост, проверяет **все** адреса (`is_global` + явные запреты, IPv4-mapped), любые ошибки резолва (`OSError`, включая `herror`/`timeout`) переводят в `UnsafeURL` (`net_guard.py:104-132`). `ensure_url_allowed` вызывается **вне `try`** перед каждой попыткой: `GigaChatProvider.complete` (`llm_http.py:296-302`), `GigaChatEmbedding._embed_batch` (`embedding_gigachat.py:169-174`), `CloudRuEmbedding._embed_batch` (`embedding_onnx.py:328-332`); `GigaChatEmbedding` использует `GigaChatProvider.ensure_base_url_allowed()` — одна реализация, без дублирования (`embedding_gigachat.py:115-121`, `llm_http.py:238-246`).
3. **Признак `base_url_from_company`.** Резолвер ставит `bool(base_url)` до подстановки системного URL: для `gigachat`/`cloudru` при пустом поле компании → системный URL и флаг `False`; для `openai_compatible` URL обязателен → флаг `True` (`ai_settings.py:339-368,396-413,430-442`). Системные конфигурации флаг не задают (default `False`). Фабрики передают флаг в `CloudRuEmbedding`/`GigaChatEmbedding` (`embedding_factory.py:53-78`); `openai_compatible`-адаптеры валидируют URL всегда (как раньше, они бывают только company-провайдерами).
4. **Системные URL не ломаются.** Тест `test_system_urls_are_not_validated` подтверждает: `http://localhost` из `settings` проходит для `GigaChatProvider` и `CloudRuEmbedding` (`test_company_ai_url_guard.py:276-289`); прямой адаптер без флага компании также не guarded (`:413-423`).
5. **Админка и запись.** `llm_base_url`/`embedding_base_url` в `readonly_fields` (`admin.py:102-105`), в полях формы они только отображаются; `save_company_ai_settings` проверяет непустые URL через `validate_company_base_url` до записи в БД, нарушение → `AIProviderConfigError`, запись не создаётся (`ai_settings.py:514-529,566-570,594-600`; тесты `test_company_ai_url_guard.py:457-490`).
6. **Тесты.** Новый модуль покрывает: отказы синтаксиса для company GigaChat LLM, GigaChat-эмбеддингов и Cloud.ru; успешный вызов https+публичный (мок DNS/httpx); блокировку до любого HTTP при приватном IP (в т.ч. для GigaChat-эмбеддингов); перепроверку DNS на ретраях `GigaChatProvider` и `CloudRuEmbedding`; отказ `save_company_ai_settings` (включая allowlist); readonly админки; m-1/m-2/m-3 (`test_company_ai_url_guard.py:188-610`). Существующие тесты адаптеров/резолвера не менялись (fix-коммит не содержит старых тест-файлов), прогон 253 тестов зелёный.

**Границы/остаточный риск.** DNS rebinding (TOCTOU) остаётся принятым планом (`§4 R3`): проверка перед каждым вызовом + allowlist; это не новая находка. Валидация URL на уровне модели/прямого ORM не добавлялась (как и зафиксировано исполнителем), но админка закрыта readonly, сервис валидирует до записи, адаптер проверяет при создании и перед вызовом — обходного пути через штатные точки нет.

---

## 3. Проверка m-1, m-2, m-3, i-2, i-4

- **m-1.** `InternalChunk.embedding_space` и `ProjectDocumentChunk.embedding_space` — `CharField(160)` (`models.py:179-187,253-261`), миграция `0017` содержит только два `AlterField` (`0017_...py:14-22`), зависит от `0016_chunk_embedding_space`. Максимальная строка `space` при модели 100 символов — 125 (`gigachat-embeddings:...`), что ≤160; тест проверяет `max_length == 160`, длины 125/123 и реальную вставку в БД (`test_company_ai_url_guard.py:507-572`). Накат/откат/повторный накат на `test_*`-БД — PASS; `makemigrations --check` — `No changes detected`.
- **m-2.** Расширенный `except` в `_assert_public_host` ловит `socket.herror`, `socket.timeout`/`TimeoutError`, прочие `OSError`; наружу — `UnsafeURL` с текстом «хост … не разрешается в DNS — соединение запрещено», исходные детали ошибки в сообщение не попадают (`net_guard.py:104-113`; тест `:188-214`).
- **m-3.** Отдельные `AI_LLM_COMPAT_*` не вводились; политика «таймаут/`verify_ssl` компании-LLM (включая `openai_compatible`) — общие `AI_GIGACHAT_TIMEOUT`/`AI_GIGACHAT_VERIFY_SSL`» зафиксирована в докстрингах, `ARCHITECTURE` 1.84/§5.4, комментариях `sod_core/settings.py` и тесте `SharedLlmTimeoutPolicyTests` (`ai_settings.py:43-49`; `llm_http.py:149-153`; `ARCHITECTURE.md:1689-1692`; `settings.py:221-227`; `test_company_ai_url_guard.py:578-610`). Поведение при дефолтах не изменилось (60 → клампится до 12 в синхронном пути; `verify_ssl=True`). См. остаточную неточность R-1 по эмбеддингам.
- **i-2.** `dim` по-прежнему пробрасывается из `settings.AI_EMBEDDING_DIM` без отклонения; в докстрингах и `ARCHITECTURE` явно сказано, что v1 рассчитан на 1024 (колонки `vector(1024)`), иное значение не поддерживается (`ai_settings.py:50-55,151-157,474-483`; `ARCHITECTURE.md:1691-1692`). Существующие тесты с override `dim` не изменялись и проходят (253 OK).
- **i-4.** Новые тесты вынесены в отдельный `test_company_ai_url_guard.py` (610 строк, 22 теста); `test_ai_settings_resolver.py` не вырос (793 строки). Новых файлов >800 строк нет; `print`/`TODO`/`FIXME` в добавленных строках нет; новых зависимостей нет.

---

## 4. Новые находки / остаточные замечания

**R-1 (MINOR, документация; не блокирует APPROVE).**
`docs/ARCHITECTURE.md:6,1689-1691`; `docs/PROGRESS.md:85` / в новых записях сказано, что `verify_ssl` эмбеддингов берётся из `AI_EMBEDDING_VERIFY_SSL`, но для `gigachat`-эмбеддингов код использует `AI_GIGACHAT_VERIFY_SSL` (`ai_checks/domain/ai_settings.py:274-278`; корректная оговорка уже есть в докстринге `ai_checks/domain/ai_settings.py:45-47`) / MINOR / добавить оговорку «(для `gigachat`-эмбеддингов — `AI_GIGACHAT_VERIFY_SSL`)» в запись 1.84, §5.4 и пункт 5 `PROGRESS`; поведение кода корректно, это только формулировка документации.

**R-2 (INFO, покрытие тестами; не блокирует APPROVE).**
`ai_checks/tests/test_company_ai_url_guard.py:276-289,482-490` / нет отдельного теста на ветку «компания с пустым `base_url` → системный URL и `base_url_from_company=False`»; allowlist для `gigachat`/`cloudru` проверяется на сохранении и через общую функцию, но не отдельным тестом конструктора адаптера / INFO / при желании добавить два коротких теста; текущее покрытие критичных отказов и успеха достаточно, поведение резолвера подтверждено чтением кода (`ai_settings.py:339-368,396-413`).

**R-3 (INFO, обратимость миграции; не блокирует APPROVE).**
`ai_checks/migrations/0017_alter_internalchunk_embedding_space_and_more.py:14-22` / откат 0017→0016 обратим на уровне схемы (проверено на пустой `test_*`-БД: 160 → 120), но после появления в таблицах значений длиннее 120 символов PostgreSQL не сможет сузить колонку без предварительного уменьшения значений / INFO / стандартное ограничение сужающей миграции; при откате после эксплуатации сначала привести значения к ≤120 либо не откатывать без необходимости. Дефектом текущей миграции не является.

---

## 5. Итоговый вердикт

**APPROVE.**

Основание: все блокирующие и существенные находки первичного аудита закрыты — M-1 (guard для всех company-`base_url`, включая GigaChat LLM/эмбеддинги и Cloud.ru; синтаксис/allowlist при создании адаптера, DNS/публичность перед каждым HTTP-вызовом и при ретраях; системные URL не затронуты; запись и админка закрыты), m-1 (поле 160 + миграция `0017` + тесты + отсутствие дрейфа и успешная проба накат/откат), m-2 (любой `OSError` DNS → `UnsafeURL`), m-3 (политика общих таймаутов/`verify_ssl` зафиксирована), i-2 (ограничение `dim=1024` задокументировано, тесты с override не сломаны), i-3 (валидация URL в сервисе и readonly в админке), i-4 (новый тест-модуль). i-1 — информационный долг вне задания правок.

Точечный прогон 253 тестов — OK; `manage.py check` — 0 issues; `makemigrations --check --dry-run` — `No changes detected`; проба `ai_checks.0017` на `test_*`-БД — PASS; fix-коммит содержит только ожидаемые файлы; чужие untracked не тронуты; код не изменялся. Остаточные замечания R-1 (MINOR, только формулировка документации) и R-2/R-3 (INFO) не блокируют приёмку пакета P1.

---

*Аудитор: 代码审查员. Отчёт — только этот файл; код, миграции, доки проекта и чужие untracked не изменялись. Пуш не выполнялся.*
