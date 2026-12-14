# Проверка CI-фикса после вливания фичи «Клиент подключает свой ИИ» (ветка `fix/company-ai-settings-ci`)

**Ветка / HEAD:** `fix/company-ai-settings-ci`, HEAD `c584a4c` (родитель — `main` `6f7db1b`).
**Диапазон проверки:** `6f7db1b..c584a4c` (один коммит).
**Дата:** 15.12.2026 (проектная дата).
**Аудитор:** 代码审查员 (независимая проверка; код не менялся; в репозиторий добавлен только этот файл отчёта).
**Вердикт:** **APPROVE** — 0 BLOCKER, 0 MAJOR, 0 MINOR; 4 INFO (ниже), ни одно не требует правок для слияния.

---

## 0. Метод и что прогнано

| Проверка | Способ | Результат |
|---|---|---|
| состояние дерева | `git branch --show-current`, `git log --oneline -4`, `git status --short` | ветка `fix/company-ai-settings-ci`, HEAD `c584a4c`, родитель `6f7db1b`; `main` = `6f7db1b`; отслеживаемых изменений нет; в дереве только чужие untracked (`.dsh/`, `_analysis/*.md`, `ai_checks_media_as6ur5li/`, `ai_checks_media_cey9kvoi/`, `ai_checks_media_ga2up67g/`) — не тронуты |
| состав коммита | `git show --name-only --format="" c584a4c`, `git diff --stat 6f7db1b..c584a4c`, `git rev-list --count main..HEAD` | ровно 3 файла: `ai_checks/tests/test_company_ai_url_guard.py` (+47/−6), `static/js/sw-bypass-list.js` (+1), `docs/PROGRESS.md` (+9); 1 коммит; чужих файлов нет |
| diff | `git diff 6f7db1b..c584a4c` | прочитан целиком; `git diff --check` чист |
| основание CI | `gh run view 49395741248 --repo ABEL678/sod-project --json …` + `--log-failed` | прогон `failure` на `main` `6f7db1b`; в логе `ERROR: test_admin_base_url_fields_are_readonly`, `FAIL: test_bypass_list_covers_urlconf_without_gaps`, `Items in the second set but not the first: '/settings/'`, `Ran 3524 tests` — совпадает с заданием |
| отчёт исполнителя | `C:\Users\abelo\Stream Harness\recon\company_ai_settings_CI_FIX_REPORT.md` | прочитан; проверялся по коду и прогонам, не на слово |
| код | `ai_checks/admin.py` (140 строк), `ai_checks/urls.py` (99), `storage/tests/test_td3_js_critical.py:100-160`, `storage/tests/js_source_helpers.py:160-192`, `scripts/build_design_tokens.py` (`render_sw_bypass`, `walk`), `.github/workflows/tests.yml` (`AI_CHECKS_ENABLED: 'False'`), `sod_core/urls.py` | прочитано; поведение сверено |
| тесты (CI-режим) | `$env:AI_CHECKS_ENABLED='False'`; `manage.py test ai_checks.tests.test_company_ai_url_guard storage.tests.test_td3_js_critical --settings=accept_settings --parallel 4 --verbosity=1 --noinput` | **Ran 56 tests — OK** |
| тесты (флаг True) | без `AI_CHECKS_ENABLED` (из `.env`: `settings.AI_CHECKS_ENABLED=True`); тот же прогон | **Ran 56 tests — OK** |
| порядок тестов | `ai_checks.tests.test_company_ai_url_guard ai_checks.tests.test_ai_settings_view storage.tests.test_td3_js_critical --reverse --parallel 1 --noinput` при `False` и при `True` | **Ran 89 tests — OK** в обоих режимах |
| побочные эффекты reload | временный in-process пробник (вне репозитория): запуск `test_admin_base_url_fields_are_readonly` через `unittest` и сравнение `admin.site._registry` до/после, при `False` и при `True` | тест OK; `REGISTRY_DIFF_ADDED []`, `REGISTRY_DIFF_REMOVED []` в обоих режимах; при `True` регистрация `InternalDocument`/`InternalChunk`/`CompanyAISettings` восстановлена (`True`→`True`) |
| генерация артефакта | `.venv\Scripts\python.exe scripts\build_design_tokens.py --check` | `OK: tokens.css, design-tokens.js, design_colors.py, sw-bypass-list.js синхронны с источниками.` (exit 0) |
| миграции / check | `manage.py makemigrations --check --dry-run --settings=accept_settings`; `manage.py check --settings=accept_settings` | `No changes detected` (exit 0); `System check identified no issues (0 silenced).` (exit 0) |
| гигиена | счёт строк, grep `+`-строк на `print(`/`TODO`/`FIXME`/requirements, diff `requirements.txt` | изменённые файлы: тест 645, PROGRESS 2190 (журнал, см. INFO‑3), sw-bypass 50; запрещённых конструкций нет; `requirements.txt` не менялся |
| БД | `docker exec sod-db-dev psql -U sod -d postgres -t -c "SELECT datname…"` до и после | до: `postgres, sod, sod_shots, template0, template1, test_td1_td1`; после — тот же список (раннер сам создал/удалил `test_sod`); dev-база `sod` не затрагивалась |

Команды — через `.venv\Scripts\python.exe`, `PYTHONPATH=C:\Users\abelo\AppData\Local\Temp\sod_accept`, settings `accept_settings`, `--noinput` (неинтерактивно). Полные/серийные прогоны не запускались, замеры времени не снимались, пуш/мерж/переключение ветки не выполнялись.

---

## 1. Проверка падения 1 — `test_admin_base_url_fields_are_readonly`

**Причина подтверждена:** CI задаёт `AI_CHECKS_ENABLED: 'False'` (`.github/workflows/tests.yml`), а `ai_checks/admin.py:18` регистрирует `InternalDocument`, `InternalChunk`, `CompanyAISettings` только внутри `if settings.AI_CHECKS_ENABLED:`. В CI `admin.site._registry[CompanyAISettings]` даёт `KeyError`, что и видно в логе прогона 49395741248 (строка 497 старой версии файла).

**Что сделано в `c584a4c` (`ai_checks/tests/test_company_ai_url_guard.py:495-536`):**
- добавлены `_AI_CHECKS_ADMIN_MODELS = (InternalDocument, InternalChunk, CompanyAISettings)`, помощник `_reset_ai_checks_admin_registry()` (`is_registered` → `unregister`) и `import importlib`;
- тест в `try`: снимает регистрацию, под `override_settings(AI_CHECKS_ENABLED=True)` делает `importlib.reload(ai_checks.admin)`, берёт живой `admin.site._registry[CompanyAISettings]`, проверяет `get_readonly_fields(request=None, obj=None)` на `llm_base_url`/`embedding_base_url` и `'llm_api_key_encrypted' in model_admin.exclude`;
- в `finally`: снова снимает регистрацию и перезагружает `ai_checks.admin` уже под фактическим значением флага окружения.

**Оценка:**
- Проверка readonly/exclude **не ослаблена**: проверяются те же три поля на реально зарегистрированном `ModelAdmin` из `ai_checks/admin.py` (гейт админки, `ai_checks/admin.py`, не трогался).
- Условия CI (`False`) и локального `.env` (`True`) оба зелёные (см. §0). В `True`-режиме тест снимает и заново регистрирует три модели; в in-process пробнике реестр после теста побайтно совпал с исходным (состав и факт регистрации) в обоих режимах — побочных эффектов нет.
- Порядок: тест изолирован `SimpleTestCase` (БД не нужен), в обратном порядке вместе с `ai_checks.tests.test_ai_settings_view` (которая тоже дергает `override_settings(AI_CHECKS_ENABLED=...)`) — 89 тестов OK при обоих флагах.
- Поиск по репозиторию других обращений к `admin.site._registry`/`is_registered`: `mail/tests/test_admin_menu.py:53`, `mail/tests/test_categories.py:136`, `waves/tests/test_wave_views.py:465,539` — модели `mail`/`waves`, регистрируются безусловно от `AI_CHECKS_ENABLED`, reload их не касается; других тестов, зависящих от регистрации `ai_checks`-моделей, нет.
- `admin.site.is_registered()` существует в Django 6.1 и используется корректно; `unregister` вызывается только при наличии регистрации — `AlreadyRegistered`/`NotRegistered` при повторном запуске в одном процессе не возникает.

---

## 2. Проверка падения 2 — `test_bypass_list_covers_urlconf_without_gaps`

**Причина подтверждена:** `ai_checks/urls.py:12` объявляет `path('settings/', …)`; генератор `scripts/build_design_tokens.py` (`walk`) рекурсивно обходит URLConf включённых приложений (в т.ч. `path('ai/', include('ai_checks.urls'))` в `sod_core/urls.py:39`) и берёт первый сегмент каждого маршрута, поэтому набор URLConf приобрёл `/settings/`. `storage/tests/test_td3_js_critical.py:159` сравнивает `set(self.prefixes)` с `real_route_heads()` (объединяет корневой URLConf и `APP_URLCONFS`, `storage/tests/js_source_helpers.py:181-192`). Артефакт не был перегенерирован → `AssertionError: Items in the second set but not the first: '/settings/'` в CI.

**Состояние в `c584a4c`:**
- `static/js/sw-bypass-list.js` содержит шапку «АВТОГЕНЕРАТ … НЕ РЕДАКТИРОВАТЬ ВРУЧНУЮ» (`lines 1-3`); diff относительно `6f7db1b` — ровно одна строка `+ '/settings/'` между `/sections/` и `/tasks/` (сортированный порядок сохранён);
- `build_design_tokens.py --check` — exit 0 (все четыре артефакта синхронны);
- `test_bypass_list_covers_urlconf_without_gaps` проходит в обоих режимах флага (URLConf от флага не зависит — вьюхи отдают 404, но маршрут объявлен всегда; `sod_core/urls.py:39` включает `ai_checks.urls` безусловно);
- `test_bypass_list_is_well_formed_data` (дубли/сортировка/формат) в том же прогоне — OK.

Перегенерация скриптом, а не руками: подтверждается тем, что `--check` сверяет файл с выводом `render_sw_bypass()` и чист, а diff — единственная строка в алфавитном месте.

---

## 3. Прочие CI-риски того же рода

- `AdminBaseUrlReadOnlyTests` живёт в `test_company_ai_url_guard.py` — модуле, чей докстринг (строки 1-20) прямо заявляет покрытие «админка не редактирует base_url»; выделение в отдельный модуль не требуется. Стиль — `SimpleTestCase` (БД не нужна), соответствует.
- Другие тесты с `AI_CHECKS_ENABLED`: `test_ai_settings_view.py`, `test_ai_settings_probe.py`, `test_rag_history.py`, `test_knowledge.py`, `test_model_selection.py`, `test_views_stage20.py`, `test_project_indexing.py`, `storage/tests/test_w0_*`, `test_outcome_override_explicit.py` — не менялись; их `override_settings`/`@override_settings` не затронуты. Повторные прогоны 56 и 89 тестов при `False`/`True` и обратном порядке — зелёные.
- `importlib.reload(ai_checks.admin)` не пересоздаёт `admin.site` и не трогает другие приложения; модуль при импорте только объявляет `ModelAdmin` под флагом (сигналов/побочных подключений нет — `ai_checks/admin.py` прочитан целиком).
- В CI упали ровно 2 теста из 3524; иных падений того же класса «тест зависит от локального `.env`» лог не показывает.

---

## 4. Состав коммита, доки, гигиена

- Коммит `c584a4c` содержит ровно `ai_checks/tests/test_company_ai_url_guard.py`, `static/js/sw-bypass-list.js`, `docs/PROGRESS.md`; `ai_checks_media_*`, `_analysis`, `.dsh` в коммит не попали и остались untracked (не тронуты).
- `docs/PROGRESS.md` (новая запись `### 15.12.2026 — фикс CI…`): указаны ветка/родитель, один коммит, «не пушилось, main не тронут», обе причины, суть правок, фактические проверки (56 тестов OK при False/True, регресс 92, `--check`, `makemigrations`, `check`), ссылка на CI-прогон и отчёты P1/P2. Запись соответствует diff и фактам (проверено выборочно: 56/56, `--check`, `makemigrations`, `check`, 3 файла); утверждение о 92 тестах регресса не перепроверялось отдельно — вне обязательного объёма, не противоречит коду.
- Лимит 800 строк: изменённый тестовый файл — 645 строк (было 604, +41), `sw-bypass-list.js` — 50; новые файлы не добавлялись. `docs/PROGRESS.md` — журнал, 2190 строк (см. INFO‑3).
- `print(`/`TODO`/`FIXME` в добавленных строках отсутствуют; `git diff --check` чист; `requirements.txt` не менялся — новых зависимостей нет (в добавленном коде только `importlib` из stdlib).
- Док `docs/ARCHITECTURE.md` не менялся — обоснованно: модели, миграции и архитектура не затронуты (`makemigrations --check` чист).

---

## 5. Находки

Формат: `файл:строка / проблема / серьёзность / как исправить`.

1. `ai_checks/tests/test_company_ai_url_guard.py:497` / список моделей для очистки реестра (`_AI_CHECKS_ADMIN_MODELS`) захардкожен тремя именами; при добавлении в `ai_checks/admin.py` нового `@admin.register` тест начнёт падать на `AlreadyRegistered` при reload (в `finally` та же ошибка от reload может перекрыть исходную, хотя причина в трейсбеке остаётся видна) / **INFO** / при расширении админки обновлять кортеж; при желании — обернуть reload в `finally` в `try` с явным сообщением, чтобы не маскировать первичное исключение. Не блокирует: сейчас набор полный (три модели = все регистрации `admin.py`).
2. `ai_checks/tests/test_company_ai_url_guard.py:34` / комментарий `# noqa: F401 — регистрация ModelAdmin для теста админки` у `import ai_checks.admin` стал неточен: модуль теперь используется через `importlib.reload(ai_checks.admin)` (noqa избыточен) / **INFO** / заменить комментарий на «модуль админки; перезагружается в тесте под `AI_CHECKS_ENABLED=True`» и снять `noqa`.
3. `docs/PROGRESS.md` / файл журнала — 2190 строк, т.е. уже превышает лимит 800 строк из `AGENTS.md` (превышение существовало до коммита, коммит добавляет +9 строк; журнал — не код) / **INFO** / не относится к данному фиксу; если владелец хочет соблюсти лимит формально — отдельная задача по разбиению журнала, не в этом коммите.
4. `ai_checks/tests/test_company_ai_url_guard.py:532-536` / `finally` всегда делает `importlib.reload(ai_checks.admin)`, пересоздавая классы `ModelAdmin` в общепроцессном реестре; в `True`-режиме это меняет идентичность объектов в `admin.site._registry` для модели (проверено — состав и факт регистрации совпадают до/после; другие тесты реестр по идентичности не сравнивают) / **INFO** / можно оставить как есть; если захочется строгой идемпотентности — перезагружать модуль только когда до теста модели не были зарегистрированы, либо вынести `reload`-хелпер с явным сохранением/восстановлением исходного флага. На надёжность и порядок не влияет (порядок-независимость проверена).

Замечаний BLOCKER/MAJOR/MINOR нет.

---

## 6. Итоговый вердикт

**APPROVE.**

Обоснование: оба CI-падения устранены по существу и подтверждены независимыми прогонами в обоих режимах флага (`False` — как в CI, `True` — локальный `.env`) и при обратном порядке тестов; тест админки стал герметичным, проверка readonly/exclude не ослаблена, побочных эффектов reload на `admin.site._registry` не обнаружено (in-process проба: реестр до/после совпадает); артефакт `sw-bypass-list.js` перегенерирован скриптом с diff ровно в одну строку `/settings/`, `--check` чист; коммит содержит только ожидаемые три файла, без чужих/untracked-артефактов, `print`/`TODO`/новых зависимостей; `makemigrations --check` и `manage.py check` чистые. Остаточные замечания — INFO, блокирующих нет.
