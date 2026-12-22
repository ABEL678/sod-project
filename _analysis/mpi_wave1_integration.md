# Отчёт: интеграция волны 1 MPI (S-11…S-13 core + S-18a parsers)

- **Worktree:** `C:\Users\abelo\Stream Harness\_mpi_worktrees\sod-w1-integrated`
- **Ветка:** `feat/mpi-wave1-integrated` (новая, создана от `feat/mpi-wave1-core` HEAD `259e6398e9ac12e33e030d4a1578bbb616bd8231`)
- **Merge-коммит:** `7bb1aafbbb8e6dc0d58d7d2f4a9c0aba0a65f436` (`--no-ff`, parents `259e6398e9ac12e33e030d4a1578bbb616bd8231` и `ab7e84df7995fe32313580012100a5cf43e27d21`)
- **Отчёт:** закоммичен отдельным docs-коммитом поверх merge-коммита (HEAD ветки = этот docs-коммит)
- **Статус:** интеграция выполнена, конфликтов нет; `git status` чистый; push / merge в main / rebase исходных веток не выполнялись; dev-БД `sod` не затрагивалась.
- **Исполнитель:** backend-engineer

## 1. Слияние и совместимость

Команда: `git worktree add -b feat/mpi-wave1-integrated <path> feat/mpi-wave1-core`, затем
`git merge --no-ff feat/mpi-wave1-parsers` (стратегия `ort`, конфликтов нет, ручное разрешение не потребовалось).

| Родитель | HEAD | Состав относительно точки ветвления `0df2e56` |
|---|---|---|
| core | `259e6398e9ac12e33e030d4a1578bbb616bd8231` | 39 файлов, +7938 строк: `institute/**` (36 файлов), `sod_core/settings.py` (+4 строки: `'institute'` в `INSTALLED_APPS`), 2 отчёта `_analysis/mpi_wave1_core_*.md` |
| parsers | `ab7e84df7995fe32313580012100a5cf43e27d21` | 7 файлов, +2044 строки: `ai_checks/document_parsers/**` (5 модулей) и `ai_checks/tests/test_document_parsers*.py` (2 модуля) |

Пересечений по файлам нет: core меняет только `institute/**`, `sod_core/settings.py` и свои отчёты;
parsers — только `ai_checks/document_parsers/**` и `ai_checks/tests/test_document_parsers*.py`.
Импорты/настройки не конфликтуют: `institute` не импортирует `document_parsers`, парсеры не зависят от `institute`
и не трогают `settings.py`. `sod_core/settings.py` в итоге содержит ровно правку core (+4 строки).

Проверка тождественности объединения:
- `git diff --stat 259e639 7bb1aaf` → те же 7 файлов +2044 (ровно вклад parsers);
- `git diff --stat ab7e84d 7bb1aaf` → те же 39 файлов +7938 (ровно вклад core).

История авторов сохранена: merge-коммит имеет двух родителей, все коммиты обеих веток достижимы без переписывания.
Исходные ветки не изменялись: `feat/mpi-wave1-core` = `259e6398…`, `feat/mpi-wave1-parsers` = `ab7e84df…`,
`main` = `7638d16` (не трогалась); существующие worktree (`sod-w1-core`, `sod-w1-parsers` и др.) не изменялись.

### Tracking-отчёт парсеров

`_analysis/mpi_wave1_parsers_report.md` в итоговом дереве **отсутствует**: `git ls-files` его не содержит,
файла на диске нет. В истории parsers он был добавлен коммитом `8408a21` и удалён коммитом `ab7e84d`
(«keep S-18a report out of code branch»), поэтому в merge-результат не попал.

## 2. Итоговый состав дерева (относительно `0df2e56`)

**Новые/изменённые файлы core (39):**

- `sod_core/settings.py` (единственный изменённый существующий файл: +4 строки, `'institute'` в `INSTALLED_APPS`)
- `institute/`: `__init__.py`, `admin.py`, `apps.py`, `models.py`
- `institute/domain/`: `__init__.py`, `citation.py`, `findings.py`, `invariants.py`, `invariant_config.py`, `violations.py`, `model_guards.py`, `models.py`
- `institute/domain/services/`: `__init__.py`, `registry.py`, `review.py`, `seed.py`, `snapshots.py`
- `institute/management/`: `__init__.py`, `commands/__init__.py`, `commands/institute_seed.py`
- `institute/migrations/`: `__init__.py`, `0001_registries.py`, `0002_findings.py`, `0003_reviewtask_skill.py`, `0004_base_manager_barriers.py`
- `institute/tests/`: `__init__.py`, `builders.py`, `db_helpers.py`, `fixtures/seed_test.yaml`, `test_architecture.py`, `test_domain_citation_findings.py`, `test_finding_service.py`, `test_invariants.py`, `test_registry_models.py`, `test_registry_services.py`, `test_seed.py`
- `_analysis/mpi_wave1_core_report.md`, `_analysis/mpi_wave1_core_fixes.md`

**Новые файлы parsers (7):**

- `ai_checks/document_parsers/`: `__init__.py`, `_types.py`, `_pdf.py`, `_docx.py`, `_xlsx.py`
- `ai_checks/tests/test_document_parsers.py` (28 тестов; в конце модуля импортирует `test_document_parsers_hardening`, поэтому его 14 тестов собираются вместе с этим label)
- `ai_checks/tests/test_document_parsers_hardening.py` (14 тестов)

**Плюс этот отчёт:** `_analysis/mpi_wave1_integration.md`.

Итого от точки ветвления: 39 + 7 + 1 = 47 файлов, из них изменён ровно один существующий (`sod_core/settings.py`), остальные — новые.
Конфликт-маркеров (`<<<<<<< ` / `>>>>>>> `) в дереве нет (`git grep` пусто).
Лимит ≤800 строк: максимум среди изменённых `.py` — `institute/domain/models.py` = 731 строка; `ai_checks/document_parsers/__init__.py` = 387, `_docx.py` = 311, `test_document_parsers_hardening.py` = 432.

## 3. Миграции

| Миграция | Содержание |
|---|---|
| `0001_registries` | CreateModel `Position`, `Skill`, `SkillGrant`, `SkillStep` + CHECK/UNIQUE-констрейнты |
| `0002_findings` | CreateModel `ReviewTask`, `Finding` (FK на `storage`/`issues`/`institute`), CHECK-констрейнты, индексы |
| `0003_reviewtask_skill` | AddField `ReviewTask.skill` (FK на `institute.skill`, PROTECT) |
| `0004_base_manager_barriers` | AlterModelOptions для `Finding`, `Skill`, `SkillGrant`, `SkillStep` (barriers базового менеджера) |

Один head: `MigrationLoader.graph.leaf_nodes('institute')` = `[('institute', '0004_base_manager_barriers')]`.
Граф миграций согласован, `makemigrations --check --dry-run` → `No changes detected`.

### Проверка на тестовой БД

- Перед операциями: `SELECT datname FROM pg_database` → `postgres, sod, sod_shots, template0, template1, test_td1_td1`;
  `test_sod` отсутствовала. Создана отдельная БД **`test_sod`** на `127.0.0.1:5433` (пользователь `sod`, контейнер `sod-db-dev`).
- `POSTGRES_DB=test_sod`, проверено через `settings.DATABASES['default']`: `DB: test_sod 5433 127.0.0.1`.
  Dev-БД `sod` не использовалась ни одной командой `migrate`.
- `manage.py migrate --no-input` (чистая `test_sod`, все приложения) → exit 0, все миграции применены;
  `showmigrations institute` → `[X] 0001_registries`, `[X] 0002_findings`, `[X] 0003_reviewtask_skill`, `[X] 0004_base_manager_barriers`.
- `manage.py migrate institute zero --no-input` → exit 0: Unapplying `0004` → `0003` → `0002` → `0001` все OK;
  `showmigrations institute` → все 4 `[ ]`; в `pg_tables` таблиц `institute_*` нет.
- `manage.py migrate institute --no-input` → exit 0: Applying `0001` → `0002` → `0003` → `0004` все OK;
  `showmigrations institute` → все 4 `[X]`; таблицы: `institute_finding`, `institute_position`, `institute_reviewtask`, `institute_skill`, `institute_skillgrant`, `institute_skillstep`.
- После проверки `test_sod` удалена (`dropdb`, имя сверено перед удалением); итоговый список БД — как до операции
  (`postgres, sod, sod_shots, template0, template1, test_td1_td1`).

Обратимость проверена на пустой тестовой БД (без данных в таблицах `institute`).

## 4. Результаты проверок

Окружение: `C:\Users\abelo\sod-project\.venv\Scripts\python.exe` — Python 3.14.7, Django 6.1.2.
Запуск из worktree `sod-w1-integrated`; переменные окружения взяты из `C:\Users\abelo\sod-project\.env`
(файл не копировался и не изменялся); `POSTGRES_HOST=127.0.0.1`, `POSTGRES_PORT=5433`, `POSTGRES_DB=sod`
(для `manage.py test` Django сам создаёт/удаляет `test_sod`; для ручных `migrate` переопределялось на `test_sod`).

| Проверка | Результат |
|---|---|
| `manage.py check` | `System check identified no issues (0 silenced).`, exit 0 |
| `manage.py makemigrations --check --dry-run` | `No changes detected`, exit 0 |
| `manage.py test institute ai_checks.tests.test_document_parsers ai_checks.tests.test_llm_architecture --parallel 4 --verbosity=1` | **Ran 289 tests in 5.648s — OK** (exit 0) |
| `manage.py test institute --parallel 4 --verbosity=1` | **Ran 244 tests in 5.739s — OK** (exit 0) |
| `manage.py test ai_checks.tests.test_document_parsers ai_checks.tests.test_llm_architecture ai_checks.tests.test_pdfium_open ai_checks.tests.test_reports --parallel 4 --verbosity=1` | **Ran 66 tests in 3.904s — OK** (exit 0) |
| `git diff --check` (рабочее дерево) | пусто, exit 0 |
| `git diff --check 0df2e56 7bb1aaf` (закоммиченный диапазон) | пусто, exit 0 |
| `git status --porcelain --untracked-files=all` | пусто (clean); ignored — только `__pycache__/*.pyc` и служебные артефакты запуска |
| ruff | не применимо: в `.venv` проекта `No module named ruff`, в репозитории нет конфигурации ruff (`ruff.toml`/`pyproject.toml`/`setup.cfg`/`tox.ini`) и упоминания в `requirements.txt` |

Состав числа 289: `institute` 244 + `test_document_parsers` 28 + импортированные им `test_document_parsers_hardening` 14 + `test_llm_architecture` 3 = 289.
Состав числа 66: `test_document_parsers` 28 + `hardening` 14 + `test_llm_architecture` 3 + `test_pdfium_open` 15 + `test_reports` 6 = 66.
Полный suite не запускался (запрещено правилами); запускались только затронутые приложения/модули с `--parallel 4`.

## 5. Что не проверено / риски

1. **Полный suite** не запускался (запрещено). Регрессии за пределами `institute` и перечисленных `ai_checks`-модулей
   не проверялись; правка `sod_core/settings.py` — только добавление приложения `institute` в `INSTALLED_APPS`.
2. **ruff** не запускался — инструмент не установлен в проектном `.venv` и не сконфигурирован в репозитории.
3. **Обратимость миграций** проверена только на пустой `test_sod`; откат миграций с накопленными данными
   (в т.ч. PROTECT-ссылки `institute` → `storage`/`issues`) не проверялся. На dev-БД `sod` миграции не накатывались.
4. **Повторный прогон при `AI_CHECKS_ENABLED=False`** не выполнялся в этой интеграции (в отчёте core он был выполнен на ветке core:
   211 тестов тогда OK). Тесты парсеров от флага не зависят.
5. **Ветка не пушилась** (push запрещён без подтверждения владельца), в `main`/`p2` не мержилась; исходные ветки не переписывались.
6. **Отчёт парсеров** удалён из дерева намеренно (коммит `ab7e84d` ветки parsers); в истории он доступен (`git show 8408a21:_analysis/mpi_wave1_parsers_report.md`).
