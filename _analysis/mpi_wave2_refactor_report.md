# Отчёт S-21 — разгрузка `ai_checks/domain/services.py` (волна 2 MPI)

- Ветка: `feat/mpi-wave2-refactor` (worktree `C:\Users\abelo\Stream Harness\_mpi_worktrees\sod-w2-refactor`)
- База: `fc26475` (HEAD `feat/mpi-wave1-integrated`), ветка была чистой на старте
- Коммиты: `071a12a` — `refactor(ai_checks): split domain services into package (S-21)` (код); `92d7159` — `docs(mpi): add wave2 S-21 refactor report` (этот отчёт, только `_analysis/`)
- Итог: `ai_checks/domain/services.py` (2105 строк) удалён; создан пакет `ai_checks/domain/services/` из 12 модулей, максимальный — 481 строка
- Push / merge / rebase не выполнялись; `git status --short --branch` → `## feat/mpi-wave2-refactor` (чисто)
- Отчёт лежит в `_analysis/` и закоммичен отдельным коммитом (`92d7159`), как и прежние отчёты `_analysis/*` в ветке; в кодовый коммит `071a12a` входят только 13 файлов пакета

## 1. Карта переноса (строки старого файла на базе fc26475 → новый модуль)

| Новый модуль | Строк | Старые строки | Что перенесено |
|---|---:|---|---|
| `_documents.py` | 88 | 53–128 | `CHUNK_SIZE`, `CHUNK_OVERLAP`, `KB_CODE_PREFIX`, `TextChunk`, `extract_pages()`, `split_into_chunks()` |
| `_indexing.py` | 253 | 131–360 | `index_document()`, `index_project_document()`, `reindex_document()`, `reindex_project()` |
| `_rag.py` | 436 | 362–768 | `RAG_MATRIX_TASK_LINE_LIMIT`, `_matrix_task_lines_text()`, `rag_answer()` |
| `_rag_sections.py` | 62 | 772–825 | `RAG_PROMPT_VERSION`, `RAG_NO_INFO_ANSWER`, `RAG_REPORT_SECTIONS`, `_RAG_SECTION_HEADER_MAP`, `parse_rag_sections()` |
| `_reports.py` | 371 | 771 + 827–1178 | `GIP_REPORT_PROMPT_VERSION`, `ISSUE_STATUS_GROUPS`, `ISSUE_GROUP_ORDER`, `ISSUE_GROUP_LABELS`, `ISSUE_STATUS_LABELS`, `LLM_ERROR_SUMMARY`, `_issue_group()`, `_user_label()`, `_report_issues()`, `_gip_report_context()`, `GipReportResult`, `generate_gip_report()`, `_report_period()`, `_report_rows()`, `_report_document_breakdown()`, `_report_title()`, `_report_conclusions()` |
| `_export_fonts.py` | 86 | 1181–1257 | `_register_cyrillic_font()` |
| `_export_pdf.py` | 481 | 1260–1485 + 1882–2105 | `gip_report_pdf()`, `rag_report_pdf()` |
| `_export_docx.py` | 155 | 1488–1619 | `gip_report_docx()` |
| `_bbox.py` | 144 | 1622–1754 | `bbox_ratios_for_rotation()`, `crop_finding_image()` (плюс `import base64` наверх модуля) |
| `_knowledge.py` | 134 | 1757–1879 | `KNOWLEDGE_DOC_TYPES`, `upload_knowledge_document()`, `index_internal_document()`, `remove_knowledge_document()`, `knowledge_documents()` |
| `_common.py` | 8 | — (новое) | `logger = logging.getLogger('ai_checks.domain.services')` |
| `__init__.py` | 101 | — (новое) | реэкспорт всего публичного API + `__all__` (32 публичных имени) |
| **Итого** | **2319** | 2105 удалено | +214 строк: докстринги модулей, импортные шапки, `__all__` |

Дублирующих реализаций нет: AST-сверка (см. §2) подтверждает, что каждый top-level узел старого модуля встречается ровно в одном новом модуле.

## 2. Публичный API и совместимость

**AST-сверка «до/после»** (скрипт на `ast.dump`: функции, классы, присваивания верхнего уровня, без импортов и докстринга модуля):
- в исходном `services.py` — 47 top-level узлов (35 def/class + 12 констант/присваиваний), в пакете — те же 47; `missing: []`, `extra: []`, дублей нет;
- изменились ровно 2 узла, оба намеренно:
  1. `logger`: было `logging.getLogger(__name__)`, стало `logging.getLogger('ai_checks.domain.services')` — имя логгера в рантайме прежнее (видно в выводе тестов: `WARNING ... ai_checks.domain.services ...`);
  2. `_register_cyrillic_font`: `Path(__file__).resolve().parents[2]` → `parents[3]` — файл стал на один уровень глубже (`ai_checks/domain/services/_export_fonts.py`); корень репозитория для поиска `static/fonts` остался тем же, комментарий обновлён.
- остальные 45 узлов (тела функций, сигнатуры, константы, докстринги) совпадают с исходником буквально (AST-равенство).

**Smoke импорта** (Django `django.setup()`, `import ai_checks.domain.services`):
- `svc.__file__` → `...\ai_checks\domain\services\__init__.py` (пакет, не старый модуль);
- все 47 имён верхнего уровня исходного модуля доступны как атрибуты пакета (`missing: []`), ядро публичного API — 23 имени, реально импортируемых проектом/тестами, — на месте.

**Grep импортов** (AST-обход всех `.py` репозитория, без `.venv`/`_analysis`):
- `ai_checks.domain.services` импортируют 17 файлов: `ai_checks/admin.py`, `ai_checks/tasks.py`, `ai_checks/views.py` и 14 тестовых модулей (`test_bbox_rotation`, `test_company_ai_services`, `test_document_parsers`, `test_indexing`, `test_knowledge`, `test_llm_accounting`, `test_llm_invalid_limits`, `test_llm_privacy`, `test_model_selection`, `test_pdfium_open`, `test_project_indexing`, `test_rag`, `test_rag_history`, `test_reports`);
- вне `ai_checks` импортов нет; подмодули (`ai_checks.domain.services._xxx`) никто не импортирует; `from ai_checks.domain.services import *` нет;
- импортируемые имена (23): `CHUNK_OVERLAP, CHUNK_SIZE, KB_CODE_PREFIX, LLM_ERROR_SUMMARY, RAG_NO_INFO_ANSWER, bbox_ratios_for_rotation, crop_finding_image, extract_pages, generate_gip_report, gip_report_docx, gip_report_pdf, index_document, index_internal_document, index_project_document, knowledge_documents, parse_rag_sections, rag_answer, rag_report_pdf, reindex_document, reindex_project, remove_knowledge_document, split_into_chunks, upload_knowledge_document` — все реэкспортированы в `__init__.py`; вызовы не правились.

**Monkeypatch-совместимость:**
- grep по всему репозиторию (`mock.patch` / `patch(` / `patch.object` / `monkeypatch` / `setattr` + имена сервисов, а также строки, где одновременно есть `patch` и `services`): патчей атрибутов `ai_checks.domain.services.*` **не найдено**;
- реальные цели патчей в затронутых тестах: `ai_checks.adapters.embedding_factory.get_embedding_service`, `ai_checks.adapters.llm_http.get_llm_provider`, `ai_checks.tasks.index_project_document_task` (test_project_indexing, test_views_stage20), `OpenAICompatibleProvider.complete` — все адресаты сохранены, ленивые импорты внутри функций (`ai_checks.tasks`, `ai_checks.adapters.*`, `ai_checks.domain.llm_journal`, `storage.domain.services`, `issues.models`, `django.db.models`, reportlab/python-docx) перенесены без изменений, поэтому патч адаптера/задачи по-прежнему перехватывает вызов;
- нюанс на будущее: если кто-то станет патчить именно атрибут пакета `ai_checks.domain.services.<внутренняя функция>` (например `parse_rag_sections`), вызов из `_rag.py` пойдёт по прямой ссылке на функцию из `_rag_sections.py` и патч пакета не перехватит. Сейчас таких патчей нет (grep выше); при необходимости точечной подмены внутренних вызовов нужно патчить модуль-владелец (`ai_checks.domain.services._rag_sections.parse_rag_sections` и т.п.). Это единственное осознанное отличие от монолита.
- добавлен `__all__` (32 публичных имени, без `_`-хелперов): `from ... import *` отдаёт публичный API, как и раньше; `_`-имена (`_register_cyrillic_font`, `_report_*`, `_RAG_SECTION_HEADER_MAP` и др.) остались доступны как атрибуты пакета для обратной совместимости, но в `__all__` не входят. Star-импортов в репозитории нет.

## 3. Проверки (фактические прогоны)

Окружение: интерпретатор `C:\Users\abelo\sod-project\.venv\Scripts\python.exe`, запуск из корня worktree; переменные окружения взяты из `C:\Users\abelo\sod-project\.env` (рабочий `.env` в worktree отсутствует), принудительно `POSTGRES_HOST=127.0.0.1`, `POSTGRES_PORT=5433` (контейнер `sod-db-dev`, порт 5433). Django создал/клонировал и удалил только тестовую БД `test_sod`; dev-база `sod` не затрагивалась, миграции на неё не накатывались.

| Команда | Результат |
|---|---|
| `python -m compileall -q ai_checks/domain/services` | exit 0 (после удаления старого файла) |
| `manage.py check` | `System check identified no issues (0 silenced).`, exit 0 |
| `manage.py makemigrations --check --dry-run` | `No changes detected`, exit 0 |
| `manage.py test ai_checks.tests.test_bbox_rotation ai_checks.tests.test_company_ai_services ai_checks.tests.test_document_parsers ai_checks.tests.test_indexing ai_checks.tests.test_knowledge ai_checks.tests.test_llm_accounting ai_checks.tests.test_llm_invalid_limits ai_checks.tests.test_llm_privacy ai_checks.tests.test_model_selection ai_checks.tests.test_pdfium_open ai_checks.tests.test_project_indexing ai_checks.tests.test_rag_history ai_checks.tests.test_rag ai_checks.tests.test_reports ai_checks.tests.test_views_stage20 --parallel 4 --verbosity=1` | `Found 215 test(s).` / `Ran 215 tests in 11.416s` / **OK** (exit 0) |
| `manage.py test ai_checks.tests.test_llm_architecture --parallel 4 --verbosity=1` | `Ran 3 tests in 0.681s` / **OK** (exit 0) — архитектурный линтер LLM видит новые файлы, нарушений нет |
| `git diff --check` и `git diff --cached --check` | без вывода, exit 0 |
| Smoke импорта пакета (см. §2) | exit 0, 47/47 имён, 0 отсутствующих |
| AST-сверка до/после (см. §2) | 47 = 47, missing/extra пусты, changed ровно 2 ожидаемых узла |
| AST-проверка неиспользуемых импортов в новых модулях | реализационные модули — `[]`; в `__init__.py` «неиспользуемые» — только намеренные реэкспорты `_`-хелперов |

Прогон подтверждает, что через новые модули реально прошли: индексация KB и проектных версий (`index_document`, `index_project_document`, `reindex_*`), RAG (`rag_answer`, включая матрицу заданий, источники, историю `RagQuery`, лимиты/ошибки LLM), отчёты (`generate_gip_report`, агрегаты, transient-резюме), экспорт PDF/DOCX/справки RAG (включая `_register_cyrillic_font`), база знаний (`upload_knowledge_document`, `index_internal_document`, `remove_*`, `knowledge_documents`), bbox/кроп находок, патчи задач/адаптеров в тестах.

## 4. Что не проверено / риски

1. **Полный suite `ai_checks` и других приложений не запускался** — по заданию только релевантные модули. По AST-обходу `ai_checks.domain.services` импортируют только 17 файлов (3 рабочих + 14 тестовых), все они покрыты прогоном; тесты остальных модулей `ai_checks` сервис не импортируют. Косвенное влияние (через views/задачи) возможно только в уже прогнанных `test_views_stage20`, `test_indexing`, `test_project_indexing`, `test_rag*`, `test_reports`, `test_knowledge`, `test_llm_*`.
2. **`pyflakes`/`ruff` в venv не установлены** (`No module named pyflakes`) — линтер не запускался; вместо него AST-проверка неиспользуемых импортов + `compileall` + `manage.py check` + импорт-smoke. `print(`/`TODO`/`FIXME` в новых файлах — grep пуст.
3. **Строку `_register_cyrillic_font` пришлось поправить по `parents[...]`** — это единственная правка кода за пределами импортных шапок/докстрингов, кроме имени логгера. Экспортные тесты (`test_reports`, PDF/DOCX) зелёные; поиск шрифтов также идёт от `settings.BASE_DIR` (первый корень), так что путь от `__file__` — запасной.
4. **Патч атрибута пакета для внутренних хелперов** (см. §2) — в репозитории таких патчей нет; при будущем появлении патчить модуль-владелец.
5. **Доки не обновлялись** — вне объёма S-21 (синхронизация доков — отдельный S-22): упоминания `ai_checks/domain/services.py` и «2115 строк» остались в `docs/ARCHITECTURE.md` (записи 1.83 и §«Протаскивание компании…», ~стр. 20/1722), `docs/PROGRESS.md` (записи T1–T9/T6 и журнал M6), `docs/HELP_TAB_PLAN.md` (стр. ~59/347/370), `docs/SECTIONS_SYNC_PLAN.md` (~стр. 54), `docs/audit/*` (исторические записи), а также в докстринге `ai_checks/tests/test_company_ai_services.py:4` (тесты не переписывались). Запись в `docs/PROGRESS.md` о S-21 не добавлялась. Это нужно учесть при S-22 / интеграции волны 2.
6. **Число строк исходника**: план/аудит говорят «2115 строк», фактически на базе `fc26475` в файле 2105 строк (git diff показывает `2105 deletions`); в отчёте используется фактическое 2105.
7. Отчёт закоммичен отдельным коммитом `92d7159` только с путём `_analysis/mpi_wave2_refactor_report.md`; кодовый коммит `071a12a` содержит только 13 файлов пакета.

## 5. Изменённые файлы (коммит 071a12a)

- удалён: `ai_checks/domain/services.py`
- добавлены: `ai_checks/domain/services/__init__.py`, `_bbox.py`, `_common.py`, `_documents.py`, `_export_docx.py`, `_export_fonts.py`, `_export_pdf.py`, `_indexing.py`, `_knowledge.py`, `_rag.py`, `_rag_sections.py`, `_reports.py`
- модели, миграции, интерфейсы, задачи Celery, адаптеры, тесты, wave0-функции — не менялись; новых зависимостей нет.

— backend-engineer
