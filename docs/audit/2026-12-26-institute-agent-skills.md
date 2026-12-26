# Независимая внутренняя ревизия change `institute-agent-skills` (волны 1–4 + адаптация ГИП)

> **Статус:** независимая внутренняя ревизия (внешний Аудитор chat.z.ai был недоступен). Проводилась отдельным экспертом-ревьюером, в реализации не участвовавшим, строго read-only по репозиториям; код, ветки, коммиты не изменялись. Дата: 26.12.2026.

## 0. Объекты и факты (проверено read-only `git` до начала работы)

| Репо | Ветка | HEAD | Диапазон | Факт |
|---|---|---|---|---|
| СОД (`C:\Users\abelo\sod-project`) | `main` | `128fa74` (= origin/main) | — | прод-код не тронут |
| СОД | `feat/institute-agent-skills` | `6cd79ce` | `128fa74..6cd79ce` | волны 1–2 + политика модели + переименование кодов |
| СОД | `feat/institute-agent-runs` | `a3caf3b` | `6cd79ce..a3caf3b` | волна 3 (привязка/запуск должности); main-клон сейчас на этой ветке |
| СОД | `feat/institute-agent-w4` (worktree `.dsh-wt-w4`) | `55f1ec4` (= origin/feat/institute-agent-w4, подтверждено `git ls-remote`) | `a3caf3b..55f1ec4` | волна 4 (инструменты, промпты-черновики, покрытие, наблюдаемость, справка) |
| ГИП (`C:\Users\abelo\GIP-Assistant\gip-assistant`) | `main` | `2451b80` | — | прод-релиз не тронут |
| ГИП | `feat/institute-agent-templates` | `c9a8e79` | `2451b80..c9a8e79` | адаптация к К7-шаблонам (27 = 3 builtin + 24 institute) |

Рабочие деревья: `.dsh-wt-w4` — чисто (только отслеживаемые файлы; `static/agent_builder/` gitignored присутствует); ГИП — чисто, кроме одного чужого untracked `gip-assistant_plan_waves_M1-M5.md`; main-клон СОД — на `feat/institute-agent-runs` с чужими untracked (`.dsh/`, `_analysis/`, `ai_checks_media_*`, старые отчёты), не трогал. Чужие незакоммиченные изменения не откатывались.

Волна 4, diff `a3caf3b..55f1ec4`: 28 файлов, +7776/−1421; новых миграций/моделей нет (модели не менялись). `agent_builder/services/templates.py`, `external_api/k7_templates.py` не менялись с `14b2870` (проверено `git diff --stat 14b2870..55f1ec4` — пусто) → фикстура ГИП остаётся в паритете с текущим HEAD СОД.

---

## 1. Вердикт

**CHANGES REQUIRED** — только для ветки `feat/institute-agent-w4` (`a3caf3b..55f1ec4`, СОД): 1 MAJOR (авто-привязка графа из institute-шаблона работает лишь на одном из путей создания и не покрыта тестом), BLOCKER нет.

Волны 1–3 (`128fa74..6cd79ce`, `6cd79ce..a3caf3b`) и адаптация ГИП (`2451b80..c9a8e79`) — **APPROVE** (в рамках объёма и воспроизведённых проверок; обязательных находок в них нет).

## 2. Таблица направлений

| Направление / объект | Вердикт | BLOCKER | MAJOR | MINOR | INFO |
|---|---|---|---|---|---|
| A. Матрица/резолвер (волна 1, `128fa74..6cd79ce`) | APPROVE | 0 | 0 | 0 | 0 |
| B. Реестр/политика/коды, переименование (волна 1–2) | APPROVE | 0 | 0 | 0 | 0 |
| C. UI-каталог должностей (волна 2) | APPROVE | 0 | 0 | 0 | 0 |
| D. Шаблоны/К7/ГИП (27, фикстура, группировка) | APPROVE | 0 | 0 | 0 | 0 |
| E. Волна 3: рантайм должности, allowlist, идемпотентность | APPROVE | 0 | 0 | 0 | 0 |
| F4.1. Промпты-черновики (5 функций + 37 профилей/53 пары, 258 draft) | APPROVE | 0 | 0 | 0 | 2 |
| F4.2. Инструменты: POSITION_TOOLS, fail-closed, аудит выдачи | APPROVE | 0 | 0 | 1 | 1 |
| F4.3. Покрытие навыков (панель, фильтры, права, GET-only) | APPROVE | 0 | 0 | 0 | 1 |
| F4.4. Наблюдаемость запусков должностей (список/деталь/CSV) | APPROVE | 0 | 0 | 3 | 1 |
| F4.5. Справка/доки/tasks (13 разделов, §12.14б, `[x]/[ ]`) | APPROVE | 0 | 0 | 0 | 1 |
| G. Остатки волны 3: авто-привязка графа, модель должности | CHANGES REQUIRED | 0 | 1 | 1 | 0 |
| H. Качество/регресс (check, makemigrations, 1971 тест, openspec) | APPROVE | 0 | 0 | 0 | 0 |
| **ИТОГО** | **CHANGES REQUIRED (только w4)** | **0** | **1** | **5** | **6** |

## 3. Находки

### Обязательные (BLOCKER/MAJOR)

**MAJOR-1. Авто-привязка графа из `institute:<code>` работает только на серверной странице «Графы агентов»; путь К7/ГИП (основной для institute-шаблонов) её не получает; теста нет.**
- `agent_builder/views_graphs.py:89-98` — привязка `graph.position = Position(code=metadata.position_code)` выполнена только в `_create_from_post`.
- `agent_builder/api/graphs.py` (create/import, `POST /agent-builder/api/graphs/`, `/api/import/`) и `external_api` К7 (`POST /api/v1/agent-builder/graphs/`) привязку не делают (проверено `git grep position` — пусто).
- ГИП `frontend/src/pages/AgentBuilderPage.tsx:128-134` `createFromTemplate` создаёт граф через BFF `agentBuilderApi.createGraph(projectId, { graph: template.graph_json })` → СОД K7 API, т.е. именно мимо `views_graphs`. В итоге граф из шаблона института, созданный из ГИП (и из API/импорта), остаётся `position=NULL`: запуск агента должности по нему (контекст/навыки/лимиты/allowlist) не сработает без ручной привязки в админке — «остаток волны 3» закрыт частично.
- Тест отсутствует: в `agent_builder/tests/test_graphs_pages.py` нет ни одной проверки `graph.position` после создания из шаблона; в `institute/tests/test_agent_wave4.py` — тоже (проверено grep).
- **Как исправить:** перенести привязку в общий путь — например, в `graph_service.import_graph(...)`/`create_graph(...)` (опциональный `position_code` из метаданных шаблона) либо в API/K7-создание: если `graph_json` совпал с institute-шаблоном (или передан id шаблона) и `Position` с кодом есть в реестре БД — выставить `position`; плюс тест на создание из шаблона `institute:<code>` через `views_graphs` И через API/К7 (позиция проставлена; для `builtin:*` — остаётся NULL; для неизвестного кода — NULL без 500).

### Необязательные (MINOR/INFO)

**MINOR-1. `SkillStep.tools` сужают allowlist должности объединением по всем выданным навыкам — семантика неочевидна и потенциально отбирает инструменты у всей должности; путь не покрыт тестом с реальным адаптером.**
- `institute/domain/agent_run_policy.py:50-62` (`narrow_by_skill_steps`), `:65-76` (`effective_tools`), `agent_builder/services/position_runtime.py:83-91,94`.
- Если у любого выданного навыка хоть один LLM-шаг объявляет `tools`, allowlist должности становится `POSITION_TOOLS ∩ union(step tools)`: напр. у `calculator` с выданным навыком, чей шаг объявил только `['search_project_documents']`, исчезнет `calculator` (и наоборот). Сейчас латентно: в YAML все 258 `steps[].tools == []` (проверено парсингом), в прод-БД существующие 6 approved-навыков не проверялись (read-only, прод не читался).
- `SkillStep.tools` не валидируются: `http_request`/неизвестное имя из шага попадёт в `declared_step_tools` события/аудита (не в effective allowlist — это безопасно), но может неожиданно обнулить весь allowlist должности (пересечение с пустым).
- **Как исправить:** (а) в `validate_registry_document`/пути утверждения проверять `SkillStep.tools ⊆ GRANTABLE_TOOLS ∩ POSITION_TOOLS[position]`; (б) в справке/ARCHITECTURE явно описать смысл сужения; (в) тест: должность с `calculator`, выдан навык с шагом `tools=['calculator']` → effective = `('calculator',)` и вызов `search_project_documents` даёт `tool_not_allowed` + аудит `position.tool_denied`.

**MINOR-2. CSV-выгрузка запусков должностей не ограничена и делает N+1 запрос контекста.**
- `institute/domain/services/observability/position_runs.py:298-333`: `ids = list(qs.values_list('pk', flat=True))` (все запуски компании в память), затем повторный проход по `qs`; `_context_payload` (`:89-96`) на каждый запуск делает отдельный `AgentRunEvent`-запрос. При большом числе запусков/периоде — деградация.
- **Как исправить:** `qs.iterator(chunk_size=...)`, одним запросом подтянуть `AgentRunEvent(type='position.context')` по `run_id__in` (или префетч по страницам) и/или ограничить выгрузку (лимит строк/период обязателен).

**MINOR-3. Атрибуция запусков по должности — по текущей привязке графа, а не по снимку запуска.**
- `position_runs.py:69-80` (`filter_position_runs`: `graph_version__graph__position__…) против `:136-170` (`_run_row`: должность из `position.context`). Если граф перепривязали к другой должности или сняли привязку (`Position` FK `SET_NULL`), исторические запуски в панели перекрасятся в новую должность или исчезнут из списка/экспорта (при этом в строке останется снимок из события).
- **Как исправить:** фильтровать по снимку `position_code` из события `position.context` (или хранить `position_code` в запуске), а не только по FK; минимум — зафиксировать это ограничение в доке.

**MINOR-4. Подстановка модели должности не проверяется по реестру маршрутизации/доступных моделей.**
- `institute/domain/agent_run_policy.py:142-145`: любое непустое `Position.primary_model`/`fallback_model` из БД (напр. унаследованный сентинел `policy-pending` или не внесённая в `AI_AVAILABLE_MODELS`/`AI_LLM_ROUTING_REGISTRY` строка) вписывается в `data.model` LLM-узла без явной модели. Шаблоны института модель задают явно (`templates.py:123`), поэтому для них это no-op; риск — ручные графы без `model` + нетипичная модель должности.
- **Как исправить:** при подстановке сверяться с `AI_AVAILABLE_MODELS`/`AI_LLM_ROUTING_REGISTRY` (неизвестную — не подставлять, писать в аудит/`position.context` `model_ignored`), тест на «неизвестная модель должности не ломает узел».

**INFO-1. `Position.tools` существующих должностей в прод-БД не проверялись** (репозиторий read-only, прод не читался). Если у живых должностей в `tools` были `http_request` или `mcp-*`, волна 4 их отзывает для всех привязанных запусков (так и задумано fail-closed; `mcp-*` рантайм и не умел, а `http_request` в волне 3 мог реально исполняться через allowlist должности). Владельцу/координатору — сверить `Position.tools` в прод-БД до выкладки (изменение поведения, а не только «новая выдача»).

**INFO-2. Панель покрытия — глобальный реестр института, видна любому пользователю с доступом к панелям** (`ensure_panel_access`), и показывает `attested_by`, `attestation_ref`, `eval_ref`, `owner` всех должностей (`skill_coverage.py:64-75,140-163`; `_attestation_links` ограничивает только ссылки админки). `Skill`/`SkillGrant` компаний не имеют, утечки «чужих компаний» нет, но это персональные имена/служебные ссылки — подтвердить, что это приемлемо (иначе ограничить staff/`can_manage_attestation`).

**INFO-3. Справка `docs/help/ai-agents.md`: 12 разделов уровня `##`, а не 13** (заголовок + 12 секций: «Агент = должность», «Каталог…», «Запуск…», «Полномочия и границы (И1)», «Выдачи, аттестация, покрытие», «Инструменты и allowlist», «Модели и стоимость», «Наблюдаемость…», «Отличия от общих графов…», «Шаблоны графов», «Ограничения», «Конструктор графов: кратко»). Косметическое расхождение с формулировкой «13 разделов» в PROGRESS — поправить число либо формулировку.

**INFO-4. Формулировка «37 профилей «дисциплина×стадия» (53 пары)» неточна:** в `agent_prompts_v2.py` 37 профилей дисциплин (`DISCIPLINE_PROFILES`) + 3 уточнения стадии (`STAGE_CLARIFICATIONS`); 53 пары получаются комбинацией «37 дисциплин/стадии матрицы» (`len({(spec.discipline, spec.stage) for spec in matrix.SKILLS}) == 53` — проверено). Тексты 258 навыков уникальны по дисциплине×стадии×функции.

**INFO-5. Пробелы доказательности тестов (не блокирующие):** (а) рантайм-тест отказа инструмента использует фиктивное имя `'calc'` (`agent_builder/tests/test_position_runtime.py:219-235`), а не реальный адаптер `calculator` на должности без него — последнее проверено только юнит-тестом `effective_tools`; (б) нет теста POST→405 для `position_run_detail` (статически `@require_GET` есть); (в) нет негативного теста «staff без `can_manage_attestation` не видит ссылок» для `_attestation_links`.

**INFO-6. Компенсирующий факт:** старые волновые тесты, зависевшие от прежнего поведения, не удалены, а адаптированы осознанно: `test_agent_catalog_ui.py:377-381` (mcp-sod.read теперь в «не выданы (fail-closed)»), `test_position_runtime.py:203-213` (`_tool_run(['search_project_documents'], ...)`) — это ожидаемое изменение поведения (allowlist должности ∩ минимальный набор), не ослабление проверок.

## 4. Что проверено

### Запуском (все — на test_-БД; dev-база `sod` не трогалась; БД для прогона — контейнер `sod-db-dev` 5433 из main-клона `.env`, тестовые БД созданы и уничтожены Django)
- Ветка `feat/institute-agent-w4` @ `55f1ec4`, worktree `.dsh-wt-w4`, интерпретатор `C:\Users\abelo\sod-project\.venv\Scripts\python.exe`:
  - `manage.py check` → «System check identified no issues (0 silenced)».
  - `manage.py makemigrations --check --dry-run` → «No changes detected».
  - `manage.py test institute agent_builder external_api.tests.test_k7_agent_builder_api --parallel 4 --verbosity=1` → **Found 1971 test(s); Ran 1971 tests in 466.887s; OK (skipped=1)** (лог: `_analysis\_w4_test_run.log`; время больше заявленного 217.5s из-за конкурентной нагрузки — результат совпадает по числу).
  - `manage.py institute_registry_v2 validate` → «ok; должностей: 16 (заглушек политики: 0); навыков: 258; выдач: 0; предупреждений: 0».
  - `manage.py institute_registry_v2 summary` → «Должности v2 всего: 28; в файле: 16 (новых 12, объединённых 3, переименованных 1); Дисциплины: 37; навыки: 258; по стадиям PP 54 / PD 99 / RD 105; по функциям development 53 / calculation 51 / drawing 48 / normcontrol 53 / review 53; Совпадение с генератором: да».
  - `openspec validate institute-agent-skills` → «Change 'institute-agent-skills' is valid».
  - разбор `institute/data/agent_registry_v2.yaml` (PyYAML): 16 должностей / 258 навыков; все `status=draft`, `version=1`, `owner` — «Ожидает владельца-человека…» (258), `eval_ref=''` (258), `grants` в файле отсутствует; `steps[].tools` пусты у всех 258; `tools` должностей: 14×(search_project_documents) + 2×(search_project_documents, calculator); `meta.prompts_status='draft'`, `prompts_owner='pending_human'`, `eval_ref='pending_human'`, `wave=4`.
- ГИП `feat/institute-agent-templates` @ `c9a8e79`:
  - `pytest backend/tests/test_agent_builder_{bff,client,contract_flow,k7_contract,port,secret_guard,service,settings}.py -q` → **130 passed, 2 skipped, 1 warning in 21.74s**.
  - `npx vitest run tests/agent-builder/page.test.tsx tests/agent-builder/workspace.test.tsx` → **2 files, 21 passed** (в `vitest.config.ts` include только `tests/agent-builder/**/*.test.tsx`).
  - `node --test tests/agent-templates.test.ts` → **4 passed** (файл `tests/agent-templates.test.ts` идёт через `node --test`, не через vitest — `npm test` включает оба раннера).
  - `sha256(templates.response.json)` = `04638932e428cb1ea076efd66cffbf0e91f85a17e19c16f0f47767d1dd4a1481` — совпадает с заявленным и с `manifest.json`; источники СОД (`templates.py`, `external_api/k7_templates.py`) между `14b2870` и `55f1ec4` не менялись → паритет фикстуры с HEAD СОД сохраняется.

### Статически (чтение кода/диффов)
- Волна 4 (`a3caf3b..55f1ec4`): `institute/domain/agent_tools.py`, `agent_prompts_v2.py`, `agent_registry.py`, `agent_run_policy.py`, `agent_catalog.py`, `agent_position_runs.py`, `institute/domain/access.py` (новые `accessible_agent_runs`/`get_visible_agent_run` — фильтр по компании пользователя + `_check_company_access`, как у `accessible_runs`), `services/skill_coverage.py`, `services/observability/position_runs.py`, `views_observability.py`, `urls.py`, шаблоны `skill_coverage.html`, `position_runs.html`, `position_run_detail.html`, `agent_detail.html`, `observability_dashboard.html`, `agent_builder/services/position_runtime.py`, `agent_builder/views_graphs.py`, тесты `institute/tests/test_agent_wave4.py` (589 строк), `agent_builder/tests/test_position_runtime.py` (дифф), `test_agent_registry_v2.py`, `test_agent_catalog_ui.py`, docs (`docs/help/ai-agents.md`, ARCHITECTURE §12.14б, PROGRESS §53, README, tasks.md 4.1–4.6), YAML.
  - Подтверждено: `RUNTIME_ADAPTER_TOOLS == BUILTIN_TOOL_NAMES` (тест паритета); `GRANTABLE_TOOLS = {calculator, search_project_documents}`; `http_request` не выдаётся; `mcp-*`/неизвестные имена → `adapter_absent`; 4 должности без навыков → `()`; `effective_tools = declared ∩ POSITION_TOOLS ∩ GRANTABLE`; в рантайме `registry` фильтруется по `allowed_tools` и `tool_call` при `name not in allowed_tools` → `ToolResult.failure('tool_not_allowed')` + `AgentAuditLog position.tool_denied`; `allowed_tools=frozenset(policy['tools'])`; `apply_position_policy` глубоко копирует граф, сужает `data.tools` только у agent/multi-agent узлов, ставит `timeout_ms`/`max_cost` (более строгие); `record_position_start` идемпотентен по событию `position.context` (повтор после HITL не дублирует аудит), пишет `position.tools_granted` без секретов; `position_payload` не включает тексты шагов (`steps`) — только коды/заголовки/prompt_refs/allowlist/лимиты; `_safe_context` — белый список полей; `build_position_run_detail` — спаны только фиксированные поля, аудит только `position.tools_granted`/`position.tool_denied`; шаблоны без `|safe`/`mark_safe`; CSV — `_safe_cell` против формул `= + - @`, UTF-8 BOM, `text/csv`, `attachment`; все 4 вьюхи — `@_gated` (`AI_CHECKS_ENABLED` → 404, затем login → 302) + `require_GET` (POST → 405) + `ensure_panel_access` (без компании → 403); чужая компания → 404/пустой список/пустой CSV; `_attestation_links` — только `is_staff ∧ can_manage_attestation`; авто-аттестации/записи в БД в панелях нет (`build_coverage`, `position_runs` — только SELECT); `approve_skill` в волне 4 не вызывается (grep диффа — нет).
  - Промпты: 5 базовых промптов с блоками РОЛЬ/ГРАНИЦЫ/ЧТО СДЕЛАТЬ/НА ЧТО ОПИРАТЬСЯ/ЗАПРЕТ/ФОРМАТ РЕЗУЛЬТАТА/ЕСЛИ ДАННЫХ НЕ ХВАТАЕТ, И1-границы, запрет выдумывать нормативы, эскалация человеку; 37 профилей дисциплин (assert полноты по `DISCIPLINE_CODES`), 3 уточнения стадии (ПП — «предпроектная проработка»), `OWNER_PENDING`/`EVAL_PENDING_NOTE` в описании/owner/changelog; `build_skill_entry` → `status='draft'`, `version=1`, `eval_ref=''`; валидатор реестра отклоняет unknown/foreign/empty tools и approved-навык.
  - Модель: `apply_position_policy` подставляет `primary_model or fallback_model` только в LLM-узлы без `model`; `templates.py:123` уже задаёт `GigaChat-4-708B-A41` явно; `GigaChat-4-708B-A41` и `GigaChat-2-Max` есть в `AI_AVAILABLE_MODELS` (`sod_core/settings.py:248-253`).
  - Волна 3 (`6cd79ce..a3caf3b`): `execution.py` (position_runtime → graph_json/allowlist → фильтр `ToolRegistry`, `tool_call` deny + аудит), `runs.py` (`create_run(idempotency_key=...)`: блокировка строки графа, поиск существующего в компании, чужой граф → 409 `idempotency_key_conflict`, `IntegrityError` → 409; `None/''` — прежнее поведение), `views_graphs.py` (создание из шаблона), `agent_builder/models.py` (nullable FK `position`, `idempotency_key` + условный unique `company, idempotency_key` при непустом).
  - К7/шаблоны: волна 4 не меняла `templates.py`/K7 — 27 шаблонов (3 builtin + 24 institute) и структура `{schema_version, templates, count}` сохраняются; тесты K7 в составе 1971 прогона зелёные.
  - ГИП: `agentTemplates.ts` (группировка builtin → institute → other, метки «СОД»/«Институт», подписи), `agentBuilderApi.ts` (`metadata?` аддитивно, старый ответ без metadata совместим), `AgentBuilderPage.tsx` (группы/счётчик/бейджи/`position_code`, создание графа тем же `createGraph` с `graph_json` как есть), фикстура + manifest.
  - Docs: `tasks.md` 4.1–4.5 `[x]`, 4.6 `[ ]` с пометкой «архивация НЕ выполнена — после приёмки владельцем», change не архивирован; ARCHITECTURE §12.14б, PROGRESS §53, README, справка — согласованы с кодом (кроме INFO-3/INFO-4).

### Не проверял
- `ai_checks` (2 известных предсуществующих падения архитектурных тестов — вне диапазона; не запускал), `storage`/`issues`/прочие приложения — не запускались (вне объёма изменений).
- Полный набор ГИП фронтенда (69 Vitest / 163 node — заявлено) — не перезапускал целиком; запущены только затронутые: page + workspace (21) и `agent-templates` (4). `npm run build`, `oxlint`, `playwright` e2e — не перезапускал (заявлено исполнителем; волной 4 ГИП не менялся).
- Волны 1–3: детально перечитан дифф волны 3 (рантайм/идемпотентность/views) и волны 4; волны 1–2 перепроверены выборочно (реестр/YAML/матрица/каталог/шаблоны) + их тесты в составе 1971 прогона; поштучный независимый пересчёт матрицы v2 (37 дисциплин, 53 пары, применимость/ведущие) не делал — доверяю зелёным тестам волны 1 и сверке YAML/резолвера.
- Реальный LLM/Cloud.ru smoke, тариф `GigaChat-4-708B-A41`, живые прод-БД/ГИП-БД, прод-значения `Position.tools`/`SkillStep.tools` — не проверялись (вне объёма, read-only).
- ГИП backend 2 skipped — причины не разбирал (существующие).

---

## 5. Готовый текст отчёта для сохранения в СОД: `docs/audit/2026-12-26-institute-agent-skills.md`

```markdown
# Аудит change `institute-agent-skills` — волны 1–4 + адаптация ГИП (2026-12-26)

> **Независимая внутренняя ревизия (внешний Аудитор chat.z.ai был недоступен).** Проведена отдельным экспертом-ревьюером, в реализации не участвовавшим: read-only по репозиториям, запуск тестов на `test_`-БД, без правок кода/веток/коммитов. Дата: 26.12.2026.

## Объекты

СОД (github.com/ABEL678/sod-project, `C:/Users/abelo/sod-project`):
- `main` @ `128fa74` (= origin/main, прод-код) — не тронут, ветки не смержены, на прод не выкладывались.
- `feat/institute-agent-skills` @ `6cd79ce` (= origin/…), диапазон `128fa74..6cd79ce` — волны 1–2, политика модели (`GigaChat-4-708B-A41` приоритетная, fallback `GigaChat-2-Max`), переименование кодов инженеров `*-КОНСТР-* → *-ИНЖ-*`, OpenSpec change `institute-agent-skills`.
- `feat/institute-agent-runs` @ `a3caf3b` (= origin/…), диапазон `6cd79ce..a3caf3b` — волна 3 (привязка графа к должности, запуск агента должности, идемпотентность, allowlist/аудит).
- `feat/institute-agent-w4` @ `55f1ec4` (= origin/…, worktree `.dsh-wt-w4`), диапазон `a3caf3b..55f1ec4` — волна 4 (инструменты, промпты-черновики, покрытие, наблюдаемость, справка); миграций и новых моделей нет.

ГИП (github.com/ABEL678/gip-assistant, `C:/Users/abelo/GIP-Assistant/gip-assistant`):
- `main` @ `2451b80` (= origin/main) — не тронут.
- `feat/institute-agent-templates` @ `c9a8e79` (= origin/…), диапазон `2451b80..c9a8e79` — адаптация к К7-шаблонам (27 = 3 `builtin:*` + 24 `institute:<position_code>`), фикстура `backend/tests/fixtures/k7/templates.response.json` (sha256 `04638932e428cb1ea076efd66cffbf0e91f85a17e19c16f0f47767d1dd4a1481`), обратная совместимость со списком из 3.

Прод-данные (не код): переименованы `Position.code` у 5 инженеров; 43 выдачи `SkillGrant` целы; backup/протокол в `_analysis` — вне объёма этой ревизии (не перепроверялись по прод-БД).

## 1. Вердикт

**CHANGES REQUIRED** — только для `feat/institute-agent-w4` (`a3caf3b..55f1ec4`): **BLOCKER 0, MAJOR 1**, MINOR 5, INFO 6.
Волны 1–3 (`128fa74..6cd79ce`, `6cd79ce..a3caf3b`) и ГИП (`2451b80..c9a8e79`) — **APPROVE** (обязательных находок нет; в рамках объёма проверок).

## 2. Таблица направлений

| Направление / объект | Вердикт | BLOCKER | MAJOR | MINOR | INFO |
|---|---|---|---|---|---|
| A. Матрица/резолвер (волна 1) | APPROVE | 0 | 0 | 0 | 0 |
| B. Реестр/политика/коды, переименование | APPROVE | 0 | 0 | 0 | 0 |
| C. UI-каталог должностей (волна 2) | APPROVE | 0 | 0 | 0 | 0 |
| D. Шаблоны/К7/ГИП (27, фикстура, группировка) | APPROVE | 0 | 0 | 0 | 0 |
| E. Волна 3: рантайм должности, allowlist, идемпотентность | APPROVE | 0 | 0 | 0 | 0 |
| F4.1. Промпты-черновики (5 функций + 37 профилей / 53 пары, 258 draft) | APPROVE | 0 | 0 | 0 | 2 |
| F4.2. Инструменты: POSITION_TOOLS, fail-closed, аудит выдачи | APPROVE | 0 | 0 | 1 | 1 |
| F4.3. Покрытие навыков (панель, фильтры, права, GET-only) | APPROVE | 0 | 0 | 0 | 1 |
| F4.4. Наблюдаемость запусков должностей (список/деталь/CSV) | APPROVE | 0 | 0 | 3 | 1 |
| F4.5. Справка/доки/tasks | APPROVE | 0 | 0 | 0 | 1 |
| G. Остатки волны 3: авто-привязка графа, модель должности | CHANGES REQUIRED | 0 | 1 | 1 | 0 |
| H. Качество/регресс (check, makemigrations, 1971 тест, openspec) | APPROVE | 0 | 0 | 0 | 0 |
| **ИТОГО** | **CHANGES REQUIRED (только w4)** | **0** | **1** | **5** | **6** |

## 3. Находки

### Обязательные (BLOCKER/MAJOR)

**MAJOR-1. Авто-привязка графа из `institute:<code>` — только серверная страница «Графы агентов»; К7/ГИП-путь привязку не получает; теста нет.**
`agent_builder/views_graphs.py:89-98` (только `_create_from_post`) / `agent_builder/api/graphs.py` (create/import), `external_api` К7 create и ГИП `AgentBuilderPage.tsx:128-134` `createFromTemplate` → BFF `createGraph` → СОД K7 API привязку `position` не выставляют (`git grep position` по API/K7 пуст). Граф из institute-шаблона, созданный из ГИП/API/импорта, остаётся `position=NULL` → запуск должности (контекст/навыки/лимиты/allowlist) по нему не сработает без ручной привязки в админке. Теста на `graph.position` после создания из шаблона нет (`test_graphs_pages.py`, `test_agent_wave4.py`).
**Исправить:** перенести привязку в общий путь создания/импорта (параметр `position_code` из метаданных шаблона в `graph_service.import_graph/create_graph` либо в API/K7-создании: совпадение с institute-шаблоном/переданный id → `Position` по коду); тесты: создание `institute:<code>` через `views_graphs` и через API/К7 → `position` проставлена; `builtin:*`/неизвестный код → NULL без 500.

### Необязательные (MINOR/INFO)

- **MINOR-1.** `institute/domain/agent_run_policy.py:50-76`, `agent_builder/services/position_runtime.py:83-91,94` — `SkillStep.tools` сужают allowlist должности объединением по всем выданным навыкам: объявление любого инструмента в шаге отбирает у должности инструменты, которых нет ни в одном шаге (напр. `calculator` у расчётчика пропадёт при шаге `['search_project_documents']`). Латентно (в YAML все `steps[].tools == []`; прод-БД не проверялась). `http_request`/неизвестные имена шагов не валидируются (в effective allowlist не попадают — безопасно, но могут обнулить allowlist). **Исправить:** валидация `SkillStep.tools ⊆ GRANTABLE_TOOLS ∩ POSITION_TOOLS[position]` при генерации/утверждении; описать семантику в справке/ARCHITECTURE; тест с реальным адаптером (должность `calculator`, выдан навык с шагом `tools=['calculator']` → effective `('calculator',)`, вызов `search_project_documents` → `tool_not_allowed` + аудит).
- **MINOR-2.** `institute/domain/services/observability/position_runs.py:298-333` — CSV-выгрузка: все id в память, повторный проход по qs, `_context_payload` (`:89-96`) — запрос `AgentRunEvent` на каждый запуск (N+1), нет лимита строк. **Исправить:** `iterator(chunk_size=…)`, один запрос событий по `run_id__in`, лимит/обязательный период.
- **MINOR-3.** `position_runs.py:69-80` vs `:136-170` — фильтр должности по текущей привязке графа (`graph_version__graph__position`), а строка — по снимку из `position.context`: перепривязка/снятие привязки перекрасит или скроет исторические запуски. **Исправить:** фильтровать по снимку `position_code` (или хранить его в запуске); минимум — зафиксировать ограничение.
- **MINOR-4.** `institute/domain/agent_run_policy.py:142-145` — модель должности подставляется из БД без сверки с `AI_AVAILABLE_MODELS`/`AI_LLM_ROUTING_REGISTRY` (сентинел `policy-pending`/неизвестная строка попадёт в `data.model` LLM-узла без модели). Шаблоны института модель задают явно (`templates.py:123`) → для них no-op. **Исправить:** не подставлять неизвестную модель (писать в аудит/`position.context`), тест; или валидировать в `Position`-форме.
- **INFO-1.** Прод-значения `Position.tools`/`SkillStep.tools` не проверялись. Если у живых должностей были `http_request`/`mcp-*` — волна 4 отзывает их у всех привязанных запусков (задумано fail-closed; `http_request` в волне 3 мог реально работать). Владельцу — сверить до выкладки.
- **INFO-2.** Панель покрытия глобального реестра института доступна любому с `ensure_panel_access` и показывает `attested_by`/`attestation_ref`/`eval_ref`/`owner` всех должностей (компанийного скоупа у `Skill`/`SkillGrant` нет — утечки чужих компаний нет; персональные имена/протоколы — подтвердить приемлемость; ссылки админки — только `is_staff ∧ can_manage_attestation`).
- **INFO-3.** `docs/help/ai-agents.md` — 12 разделов уровня `##` (не 13); поправить число в PROGRESS/README.
- **INFO-4.** «37 профилей «дисциплина×стадия» (53 пары)» — 37 профилей дисциплин + 3 уточнения стадии; 53 пары — декартово сочетание по матрице (проверено тестом `len(pairs)==53`). Формулировку уточнить.
- **INFO-5.** Пробелы доказательности: рантайм-тест отказа использует фиктивное имя `'calc'` (`agent_builder/tests/test_position_runtime.py:219-235`), а не реальный адаптер `calculator` на должности без него; нет теста POST→405 для `position_run_detail` (статически `@require_GET` есть); нет негативного теста «staff без `can_manage_attestation` не видит ссылок».
- **INFO-6.** Старые тесты, зависевшие от прежнего поведения, не удалены, а адаптированы осознанно (`test_agent_catalog_ui.py:377-381`, `test_position_runtime.py:203-213`) — ожидаемое изменение (allowlist должности ∩ минимальный набор), не ослабление.

## 4. Проверки

### Запуском (test_-БД; контейнер `sod-db-dev` 5433 из `.env` main-клона; dev-база `sod` не трогалась; тестовые БД созданы и уничтожены Django)
- `feat/institute-agent-w4` @ `55f1ec4` (`.dsh-wt-w4`, `C:\Users\abelo\sod-project\.venv\Scripts\python.exe`):
  - `manage.py check` → «System check identified no issues (0 silenced)».
  - `manage.py makemigrations --check --dry-run` → «No changes detected».
  - `manage.py test institute agent_builder external_api.tests.test_k7_agent_builder_api --parallel 4 --verbosity=1` → **Found 1971; Ran 1971 tests in 466.887s; OK (skipped=1)** (время больше заявленного 217.5s из-за нагрузки; число совпало).
  - `manage.py institute_registry_v2 validate` → «ok; должностей: 16 (заглушек политики: 0); навыков: 258; выдач: 0; предупреждений: 0»; `summary` → 28 всего / 16 в файле (12 новых, 3 объединённых, 1 переименованная), дисциплин 37, навыков 258 (PP 54 / PD 99 / RD 105; development 53 / calculation 51 / drawing 48 / normcontrol 53 / review 53), «Совпадение с генератором: да».
  - `openspec validate institute-agent-skills` → «Change 'institute-agent-skills' is valid».
  - Разбор YAML (PyYAML): 16 должностей / 258 навыков; все `draft`, `version=1`, `owner` — «Ожидает владельца-человека…», `eval_ref=''`; `grants` в файле нет; `steps[].tools` пусты у всех 258; `tools` должностей: 14×`('search_project_documents',)` + 2×`('search_project_documents','calculator')`; `meta.prompts_status='draft'`, `prompts_owner='pending_human'`, `eval_ref='pending_human'`, `wave=4`.
- ГИП @ `c9a8e79`:
  - `pytest backend/tests/test_agent_builder_{bff,client,contract_flow,k7_contract,port,secret_guard,service,settings}.py -q` → **130 passed, 2 skipped, 1 warning in 21.74s**.
  - `npx vitest run tests/agent-builder/page.test.tsx tests/agent-builder/workspace.test.tsx` → **2 files, 21 passed** (`vitest.config.ts` include — только `tests/agent-builder/**/*.test.tsx`).
  - `node --test tests/agent-templates.test.ts` → **4 passed** (идёт через `node --test` в `npm test`).
  - `sha256(templates.response.json)` = `04638932e428cb1ea076efd66cffbf0e91f85a17e19c16f0f47767d1dd4a1481` — совпадает с `manifest.json` и заявленным; `git diff --stat 14b2870..55f1ec4 -- agent_builder/services/templates.py external_api/k7_templates.py` пуст → паритет фикстуры с HEAD СОД сохраняется.

### Статически
- Волна 4: `institute/domain/agent_tools.py`; `agent_prompts_v2.py`; `agent_registry.py`; `agent_run_policy.py`; `agent_catalog.py`; `agent_position_runs.py`; `institute/domain/access.py` (`accessible_agent_runs` — компания пользователя + `_check_company_access`, как у `accessible_runs`; `get_visible_agent_run` → 404); `services/skill_coverage.py`; `services/observability/position_runs.py`; `views_observability.py`; `urls.py`; шаблоны (`skill_coverage.html`, `position_runs.html`, `position_run_detail.html`, `agent_detail.html`, `observability_dashboard.html`); `agent_builder/services/position_runtime.py`; `agent_builder/views_graphs.py`; тесты (`institute/tests/test_agent_wave4.py` 589 строк; `agent_builder/tests/test_position_runtime.py`; `test_agent_registry_v2.py`; `test_agent_catalog_ui.py`); docs (`docs/help/ai-agents.md`, ARCHITECTURE §12.14б, PROGRESS §53, README, tasks.md); YAML.
  - Инструменты: `RUNTIME_ADAPTER_TOOLS == BUILTIN_TOOL_NAMES` (тест паритета); `GRANTABLE_TOOLS = {calculator, search_project_documents}`; `http_request` не выдаётся; `mcp-*`/неизвестные → `adapter_absent`; 4 должности без навыков → `()`; `effective = declared ∩ POSITION_TOOLS ∩ GRANTABLE`; в рантайме `ToolRegistry` фильтруется по `allowed_tools`, `tool_call` при `name not in allowed_tools` → `ToolResult.failure('tool_not_allowed')` + `AgentAuditLog position.tool_denied`.
  - Политика: граф — глубокая копия; `data.tools` сужаются только у agent/multi-agent; `timeout_ms`/`max_cost` — более строгий; модель — только в LLM-узлы без явной модели; `record_position_start` идемпотентен по событию `position.context` (повтор после HITL не дублирует аудит), пишет `position.tools_granted` без секретов; `position_payload` не включает тексты шагов; `_safe_context` — белый список; деталь — спаны фиксированных полей, аудит только `position.tools_granted`/`position.tool_denied`; шаблоны без `|safe`; CSV — `_safe_cell` (формулы `= + - @`), BOM, `text/csv`, `attachment`; все 4 вьюхи — `@_gated` (флаг → 404, login → 302) + `require_GET` + `ensure_panel_access` (без компании → 403); чужая компания → 404/пусто; ссылки переаттестации — только `is_staff ∧ can_manage_attestation`; записей в БД/авто-аттестации в панелях нет; `approve_skill` не вызывался.
  - Промпты: 5 функций (7 смысловых блоков, И1-границы, запрет выдумывать нормативы, эскалация), 37 профилей дисциплин (assert полноты по `DISCIPLINE_CODES`), 3 уточнения стадии (ПП — предпроектная проработка), `OWNER_PENDING`/`EVAL_PENDING_NOTE`; `build_skill_entry` → `draft`/v1/`eval_ref=''`; валидатор реестра отклоняет unknown/foreign/empty tools и approved-навык.
  - Модель: `GigaChat-4-708B-A41` и `GigaChat-2-Max` в `AI_AVAILABLE_MODELS` (`sod_core/settings.py:248-253`); `templates.py:123` задаёт модель явно.
  - Волна 3: `execution.py` (position_runtime → graph_json/allowlist → фильтр `ToolRegistry`; deny + аудит); `runs.py` (`create_run(idempotency_key=…)`: блокировка строки графа, поиск существующего в компании, другой граф → 409 `idempotency_key_conflict`, `IntegrityError` → 409; `None/''` — прежнее поведение); `models.py` (nullable FK `position`; `idempotency_key` + условный unique `(company, idempotency_key)` при непустом).
  - К7/шаблоны: волна 4 не меняла `templates.py`/K7 — 27 шаблонов (3 builtin + 24 institute), структура `{schema_version, templates, count}` и `metadata` аддитивно; тесты K7 в составе прогона зелёные.
  - ГИП: `agentTemplates.ts` (builtin → institute → other без потерь; метки «СОД»/«Институт»; подписи запуска), `agentBuilderApi.ts` (`metadata?` аддитивно; старый список 3 без `metadata` совместим), `AgentBuilderPage.tsx` (группы/счётчик/бейджи/`position_code`; создание — существующим `createGraph` с `graph_json` как есть), фикстура + manifest.
  - Docs: tasks 4.1–4.5 `[x]`, 4.6 `[ ]` («архивация НЕ выполнена — после приёмки владельцем»); change не архивирован; ARCHITECTURE/PROGRESS/README/справка согласованы с кодом (кроме INFO-3/INFO-4).

### Не проверялось
- `ai_checks` (2 известных предсуществующих падения архитектурных тестов — вне диапазона) и прочие приложения, не входящие в затронутые, — не запускались.
- Полный набор ГИП-фронтенда (69 Vitest / 163 node — заявлено), `npm run build`, `oxlint`, `playwright` e2e — не перезапускались (волной 4 ГИП не менялся); запущены только затронутые test-файлы.
- Поштучный независимый пересчёт матрицы v2 (37 дисциплин, 53 пары, применимость/ведущие) не делал — зелёные тесты волны 1 + сверка YAML/резолвера.
- Реальный LLM/Cloud.ru smoke, тариф `GigaChat-4-708B-A41`, живые прод-БД/ГИП-БД, прод-значения `Position.tools`/`SkillStep.tools`, прод-переименование кодов и 43 выдачи — не проверялись (вне объёма, read-only). Причина 2 skipped в ГИП-pytest не разбиралась (существующие).

## 5. Что доработать до мержа/выкладки и что учесть владельцу
- **До мержа w4:** закрыть MAJOR-1 (привязка графа к должности в общем пути создания/импорта + тесты для `views_graphs` и API/К7/ГИП) — или явно принять как ограничение и зафиксировать в справке/ARCHITECTURE. Желательно: MINOR-1 (валидация `SkillStep.tools` + тест), MINOR-4 (валидация модели).
- **Владельцу:** сверить `Position.tools` в прод-БД (не отзываются ли реально используемые `http_request` и т.п. — это намеренный fail-closed, но изменение поведения); подтвердить показ `attested_by`/протоколов в панели покрытия; назначить владельцев-людей и `eval_ref` (D-08/S-43a) — навыки остаются `draft`, аттестация только человеком; тариф `GigaChat-4-708B-A41` не задан → `cost_status=unknown` (лимит стоимости fail-closed); авто-аттестации нет; change не архивировать до приёмки (4.6).
```

---

## 6. Кратко: что доработать / что учесть владельцу

- **До мержа `feat/institute-agent-w4`:** MAJOR-1 — авто-привязка графа из institute-шаблона к должности только в `views_graphs._create_from_post`; создание через API/К7 (а ГИП создаёт граф именно так) привязку не получает, теста на неё нет. Перенести привязку в общий путь `import_graph`/K7-create + тесты. Желательно (необязательно): валидация `SkillStep.tools`/модели должности, фильтр наблюдаемости по снимку должности, ограничение CSV.
- **Волны 1–3 и ГИП:** обязательных находок нет; тесты воспроизведены (1971 OK skipped=1; ГИП 130 passed/2 skipped; vitest 21; node 4); фикстура ГИП совпадает по sha256 и паритет с HEAD СОД сохраняется.
- **Владельцу:** проверить прод-`Position.tools` (отзыв `http_request`/`mcp-*` для привязанных запусков — намеренно, но поведенческое изменение); подтвердить видимость `attested_by`/протоколов в панели покрытия; владельцы-люди и `eval_ref` ждут человека; тариф `GigaChat-4-708B-A41` не задан (`cost_status=unknown`, лимит стоимости fail-closed); change `institute-agent-skills` не архивирован (4.6 `[ ]`).

---

_Логи прогонов: `_analysis\_w4_test_run.log`, `_analysis\_gip_pytest.log`, `_analysis\_gip_vitest.log`._

_Подпись: code-reviewer_

---

## Повторная проверка дельты 55f1ec4..26b0945 (27.12.2026)

> Независимая повторная ревизия только дельты `55f1ec4..26b0945` ветки `feat/institute-agent-w4` (СОД), отдельным экспертом-ревьюером, строго read-only по репозиториям. Код, ветки, коммиты не менялись; в репозиторий СОД/ГИП ничего не писалось (изменён только этот файл отчёта). Прогоны — только test_-БД (контейнер `sod-db-dev`, 5433, уже запущен), тестовые БД созданы и уничтожены Django.

### 0. Факты на момент проверки (read-only `git`)

| Репо | Ветка | HEAD | Изменения за проверку |
|---|---|---|---|
| СОД (`C:\Users\abelo\sod-project`, worktree `.dsh-wt-w4`) | `feat/institute-agent-w4` | `26b0945` (= `origin/feat/institute-agent-w4`, `ls-remote`) | чисто (`git status --short` — 0 файлов) |
| СОД | `feat/institute-agent-skills` | `6cd79ce` | не изменилась |
| СОД | `feat/institute-agent-runs` | `a3caf3b` | не изменилась |
| СОД | `main` | `128fa74` | не изменилась |
| ГИП (`C:\Users\abelo\GIP-Assistant\gip-assistant`) | `main` | `2451b80` | не изменилась; только чужой untracked `gip-assistant_plan_waves_M1-M5.md` |
| ГИП | `feat/institute-agent-templates` | `c9a8e79` | не изменилась |

Дельта: 2 коммита (`17ccae3` — MAJOR-1; `26b0945` — интеграция карточек). Изменено 279 файлов: 258 YAML-карточек + 21 файл кода/тестов/доков/YAML-реестра (список ниже); `+108 975 / −9 483`. Миграций/моделей нет. Вне тестовых модулей `external_api` не менялся (только `external_api/tests/test_k7_agent_builder_api.py`); `agent_builder/services/templates.py` изменён аддитивно (новый `__all__` + новая функция; `institute_templates()`/`builtin_templates()`/`position_template` не тронуты) → вывод К7-шаблонов для фикстуры ГИП не изменился.

Файлы дельты (кроме `institute/data/research_v2/cards/*`): `README.md`, `agent_builder/services/graphs.py`, `agent_builder/services/templates.py`, `agent_builder/tests/test_institute_position_binding.py` (новый), `agent_builder/views_graphs.py`, `docs/PROGRESS.md`, `docs/help/ai-agents.md`, `external_api/tests/test_k7_agent_builder_api.py`, `help/tests/test_content.py`, `institute/data/agent_registry_v2.yaml`, `institute/data/research_v2/{GAPS,INDEX,REPORT,SOURCES}.md`, `institute/data/research_v2/MANIFEST.sha256`, `institute/domain/agent_prompts_v2.py`, `institute/domain/agent_registry.py`, `institute/domain/research_cards_v2.py` (новый), `institute/tests/test_agent_research_cards_v2.py` (новый), `institute/tests/test_agent_wave4.py`, `openspec/changes/institute-agent-skills/tasks.md`.

### 1. Вердикт по дельте

**APPROVE** (по дельте `55f1ec4..26b0945`). **MAJOR-1 закрыт** — привязка графа к должности перенесена в общий сервисный путь и реально работает для веб-формы, внутреннего API (create/import) и К7 create; тесты доказательные. Интеграция исследовательских карточек проверена, ослабления проверок в правках тестов K7/help нет. Обязательных находок (BLOCKER/MAJOR) в дельте нет. Новых MINOR нет (только необязательные INFO); 5 MINOR прошлой ревизии остаются открытыми, как и заявлено (файлы этих путей дельтой не затронуты) — вердикт по MAJOR-1 они не блокируют. Итоговый вердикт по `feat/institute-agent-w4` @ `26b0945`: **APPROVE** (BLOCKER 0 / MAJOR 0 / MINOR 5 — перенесённые из прошлой ревизии, необязательные).

### 2. Таблица по дельте

| Направление | Вердикт | BLOCKER | MAJOR | MINOR | INFO |
|---|---|---|---|---|---|
| 1. Закрытие MAJOR-1: авто-привязка графа к должности в общем пути | APPROVE (MAJOR-1 закрыт) | 0 | 0 | 0 | 2 |
| 2. Интеграция карточек: загрузчик, паритет 258, промпты, TODO-нормы, tools, draft/grants[], YAML | APPROVE | 0 | 0 | 0 | 2 |
| 3. Правки тестов K7/help/wave4 (не ослаблены ли проверки) | APPROVE | 0 | 0 | 0 | 1 |
| 4. Регресс (check, makemigrations, 1996 тест, registry, openspec) | APPROVE | 0 | 0 | 0 | 0 |
| 5. MINOR прошлой ревизии (перенесённые, не закрывались) | фиксируется | 0 | 0 | 5 | — |
| **ИТОГО по дельте** | **APPROVE** | **0** | **0** | **0 новых (5 перенесённых)** | **5** |

### 3. Находки

#### Обязательные (BLOCKER/MAJOR)
Нет.

#### Перенесённые из прошлой ревизии (не закрывались целенаправленно; файлы этих путей дельтой не тронуты — проверено списком изменённых файлов)
- MINOR-1 (бывш. F4.2): валидация `SkillStep.tools` против реальных имён и тест с реальным адаптером на должности без инструмента — `institute/domain/agent_run_policy.py`, `agent_builder/services/position_runtime.py` дельтой не менялись.
- MINOR-2 (бывш. F4.4): неограниченный CSV и N+1 контекста — `institute/domain/services/observability/position_runs.py` не менялся.
- MINOR-3 (бывш. F4.4): атрибуция/фильтр запусков по текущей привязке графа, а не по снимку `position.context` — `position_runs.py` не менялся.
- MINOR-4 (бывш. F4.4/G): подстановка `Position.primary_model` без сверки с реестром маршрутизации — `agent_run_policy.py` не менялся.
- MINOR-5 (бывш. G/справка): количество разделов `##` в `docs/help/ai-agents.md` — по-прежнему 12, не 13 (косметическое расхождение с формулировкой «13 разделов» в PROGRESS остаётся). При этом устаревшая формулировка про «5 базовых промптов + 53 профиля» в справке дельтой заменена на корректную про 258 промптов из карточек (`docs/help/ai-agents.md:210-216`) — то есть содержательная часть замечания про формулировки фактически поправлена, остаётся только счёт разделов.

#### Новые INFO (необязательные)
- **INFO-A. Ветка «нужен адаптер» для реальных карточек не срабатывает ни разу.** В `institute/data/research_v2/cards/*.yaml` заявлены только `search_project_documents` (258 карточек) и `calculator` (52); оба входят в `POSITION_TOOLS`/`GRANTABLE_TOOLS` должностей этих навыков → у всех 258 `research.tools_adapter_needed == []`, `tools_allowed_by_policy` непусто у всех (258 `search_project_documents`, 52 `calculator`). Ветка «нужен адаптер» в `render_tools` (agent_prompts_v2.py:~470) и `tools_policy_note` в `agent_registry.py:262-268` структурно есть, но на реальных данных не срабатывает; покрыта только синтетическим `test_render_tools_marks_adapter_needed`. Это не дефект (заявленное «прочие — нужен адаптер» реализовано и безопасно), но в отчётах координатора стоит говорить «адаптеры не запрашивались карточками», а не «прочие помечены как нужен адаптер». Нет действия.
- **INFO-B. Объём промптов и репозитория вырос.** Длина `description` навыка (промпт-черновик) — min 6 888 / медиана 8 172 / max 9 208 символов (было ~1–2 тыс. символов «базовый промпт + профиль»); `institute/data/agent_registry_v2.yaml` — 6 526 619 байт, 41 027 строк; `research_v2/cards/` — 258 файлов, 4 295 852 байт (плюс 4 MD). Промпты остаются `draft` (в рантайме не используются до аттестации человеком), но при будущей аттестации ~2–3 тыс. токенов на промпт навыка × выдаваемые навыки лягут в стоимость запуска — владельцу учесть при оценке `task_cost_limit`.
- **INFO-C. Границы узнавания шаблона по документу.** `institute_position_code_for_document` (`agent_builder/services/templates.py:198-227`) сравнивает нормализованный документ с 24 институтскими шаблонами. Проверено: нормализованные документы 24 шаблонов уникальны (дублей нет), с 3 файловыми builtin-шаблонами не совпадают; стоимость вызова на одном создании графа — ~3,0 мс (24 × `normalize_graph`, шаблоны 1 336–1 510 символов) — приемлемо, кэш не нужен. Следствия, которые стоит знать (не дефекты, соответствуют заявленному): (а) свой граф, совпавший с шаблоном байт-в-байт после нормализации (или существующий несвязанный граф, в который импортирована новой версией копия шаблона), будет молча привязан к должности — и на него начнёт действовать политика должности (сужение allowlist, подстановка модели); (б) если шаблон когда-либо изменят, графы, созданные из его прежней версии, при повторном импорте старого документа привязку не получат; (в) явно заданная `position` не перетирается никогда, даже при импорте шаблона другой должности (так заявлено и покрыто тестом). При желании — строка в справке/ARCHITECTURE о семантике «привязка по совпадению документа».
- **INFO-D (стиль).** Логика «какие заявленные карточкой инструменты входят в allowlist должности» продублирована в `agent_prompts_v2.build_skill_description` и `agent_registry.build_skill_entry` (два одинаковых генераторных выражения); со временем может разойтись — вынести в один хелпер (`agent_tools`/`research_cards_v2`). Там же косметика: `'ИНСТРУМЕНТЫ (' + 'tools' + ')'` в `agent_prompts_v2.py` (конкатенация констант вместо литерала). Не блокирует.
- **INFO-E (слабое место эвристики).** `_norm_is_unverified` (`agent_prompts_v2.py:409-414`) определяет неподтверждённость по подстрокам «todo/проверить/требует проверки» в `point`/`verification_status`. На текущих данных все 1223 нормы распознаны (100%) и тест `test_todo_norms_are_not_presented_as_confirmed` жёстко требует `norms_unverified_todo == len(norms)` по всем карточкам — при смене формулировок в карточках тест упадёт громко. Ветка `else` в `render_norms` тоже пишет «подлежит проверке», не «подтверждено», т.е. fail-safe по тексту. Действий не требует.

### 4. MAJOR-1 — разбор по коду (закрыт)

- `agent_builder/services/templates.py:198-227` — `institute_position_code_for_document(graph_document)`: не-dict/`GraphSchemaError` → `None`; нормализует документ (`normalize_graph`), сравнивает с нормализованными `graph_json` 24 шаблонов `institute_templates()`, возвращает `metadata.position_code`; для builtin/обычных/изменённых документов — `None`. Добавлена в `__all__`.
- `agent_builder/services/graphs.py:187-215` — `_bind_institute_position(graph, graph_document)`: `graph.position_id` уже задан → no-op; нет кода шаблона → no-op; `Position.objects.filter(code=...).first()` (`institute.domain.models.Position`, импорт ленивый) `None` → no-op; иначе `graph.position = position; graph.save(update_fields=['position','updated_at'])` (`updated_at` — `auto_now`, поле есть, `agent_builder/models.py:67`).
- Вызовы: `create_graph` (`graphs.py:236`, внутри `with transaction.atomic()` — вместе с созданием графа и версии, откат при ошибке цел); `import_graph` новый граф (`graphs.py:332`, внутри atomic); `import_graph` новая версия существующего графа (`graphs.py:319`, внутри atomic, привязка только если `position` не задана).
- Все пути создания графа идут через эти две функции: `git grep "AgentGraph.objects.create"` (без тестов/миграций) даёт только `graphs.py:229` и `graphs.py:324`; вызовы сервисов: `agent_builder/views_graphs.py:86` (веб-шаблон → `import_graph`), `agent_builder/api/graphs.py:51,139` (внутренний API create/import), `external_api/views_k7.py:195` (К7 `POST /api/v1/agent-builder/graphs/` → `create_graph`, тот же контракт, что использует ГИП `createFromTemplate`). Других путей (дублирование/копирование графов) нет.
- `agent_builder/views_graphs.py` — сам больше не привязывает (блок 10 строк удалён, дифф `55f1ec4..26b0945`); локальный импорт `Position` ушёл вместе с блоком, лишних импортов не осталось.
- Ветка К7 проходит (`test_k7_create_from_institute_template_binds_position` зелёный; `graph.company_id == self.company.pk`), builtin/обычные не затрагиваются: `builtin_templates()` возвращает 27 элементов (3 файловых + 24 институтских), из 3 файловых ни один нормализованный документ не совпал с институтскими.
- Тесты `agent_builder/tests/test_institute_position_binding.py` (230 строк, 13 тестов: 10 в `InstitutePositionBindingWebAndApiTests` + 3 в `InstitutePositionBindingK7Tests`) — доказательные, проверяют БД-состояние `AgentGraph.position_id` после реального HTTP POST через веб-форму (`agent_builder:graphs`, 302), внутренний API (`agent_builder:api-graphs` 201, `agent_builder:api-import` 201 `created=true/false`) и К7 (`GRAPHS` 201, шаблон берётся из фактического ответа `GET TEMPLATES`), а не моки; покрывают: веб, внутренний API create, внутренний API import, повторное создание, импорт версии в граф с собственной должностью (не перетирается, версий 2), импорт версии в несвязанный граф (привязывается), builtin + обычный граф (остаются NULL), отсутствие строки `Position` (201, NULL, без 500), изменённый документ (201, NULL), все 24 шаблона → своя должность. Утверждение «13 тестов» подтверждено (файл + прогон).

### 5. Интеграция карточек (26b0945) — разбор

- **Паритет.** Загрузчик `institute/domain/research_cards_v2.py` (87 строк, чистый, без Django): читает `institute/data/research_v2/cards/*.yaml` в сортированном порядке, `lru_cache(maxsize=1)`, дубль кода/пустой код/не-dict/пустой каталог → `ValueError`/`RuntimeError` (fail-closed). Независимый разбор карточек: 258 файлов, 258 кодов, `set(cards) == set(SKILL_CODES)`, дублей нет; сверка полей с матрицей — тест `test_card_fields_match_matrix` (discipline/stage/function/applicability/positions/readiness=draft/needs_owner_review=true) по всем 258 — зелёный. `research.cards_parity_issues(matrix.SKILL_CODES) == []`.
- **Копии источника.** Независимо (не через MANIFEST) сравнил LF-нормализованные sha256 всех 262 содержательных файлов (`cards/*.yaml` 258 + `SOURCES.md`, `GAPS.md`, `REPORT.md`, `INDEX.md`) с источником `C:\Users\abelo\Stream-CAD\AI-agents\` — 262/262 совпали, расхождений/отсутствующих нет; `MANIFEST.sha256` (262 строки) в источнике отсутствует — это производный файл репо; тест `test_research_sources_copied_into_repo_verbatim` проверяет 262 хеша, имена карточек = `<code>.yaml` (NFC). Замечу: тест сравнивает с MANIFEST внутри репо (циклическая проверка), поэтому независимая сверка с источником выше — то, что реально доказывает «не переписано при копировании».
- **Промпты.** `build_skill_description` (`institute/domain/agent_prompts_v2.py:471-585`) строит текст из карточки: РОЛЬ (должность/дисциплина/стадия/применимость), СТАТУС ЧЕРНОВИКА (readiness/needs_owner_review/«не аттестован и не выдан»), НАЗНАЧЕНИЕ (purpose), ГРАНИЦЫ (scope_boundaries + «решение и подпись — за человеком»), ВХОДЫ/ВЫХОДЫ, МЕТОД пошагово (нумерованный), НОРМАТИВНЫЕ ОРИЕНТИРЫ, ЧЕК-ЛИСТ, Критерии приёмки, ПРАВИЛА ЦИТИРОВАНИЯ, ПРАВИЛА ВОЗДЕРЖАНИЯ (+ «недостаточно данных»/эскалация человеку/запрет менять статусы), ИНСТРУМЕНТЫ (`render_tools`), ГРАНИЦЫ ПОЛНОМОЧИЙ (И6), хвост `OWNER_PENDING; EVAL_PENDING_NOTE`. Независимый прогон генератора: 258 навыков, длины 6 888–9 208 символов; содержательные блоки непусты у всех 258 (purpose/scope/method/checklist/gaps — 0 пустых; `inputs` — 0 пустых); выборочно прочитан промпт `АР-PP-development` — осмысленный русскоязычный текст по карточке, без заглушек.
- **TODO-нормы.** Во всех 258 карточках ровно 1 223 нормы, у всех `point == 'TODO: проверить пункт'` (независимый разбор YAML: 1223/1223 распознаны `_norm_is_unverified`); в сгенерированных промптах ровно 1 223 строки `[ориентир, НЕ подтверждён]` = сумме `norms_total` = сумме `norms_unverified_todo` (расхождений по навыкам — 0); шапка блока заявляет «НЕ подтверждённые нормы», «не выдумывай номера СП/ГОСТ…», «пунктов: 1223 из 1223»; `render_norms` для «не-TODO» ветки тоже пишет «подлежит проверке… не подтверждены владельцем» (не «подтверждено»). В `research`-метаданных `norms_status='unverified_landmarks_todo'`, `norms_note`. В YAML нет `status: approved`; `status: active` встречается только у должностей (position.status — существующая схема волн 1–2, не навыки); `grants: []` — один верхнеуровневый список, 258 вхождений `grants: [` — это текст промпта «статусы остаются draft и grants: []».
- **Статусы/политика.** Независимый прогон `build_registry_document()`: 258 навыков, все `status=draft`, `version=1`, `eval_ref=''`, `owner` начинается с «Ожидает владельца-человека (D-08/S-43a)», `doc['grants'] == []`; `steps[0].tools == []` у всех 258; `meta.policy_status='proposal'`, `policy_pending_positions=0`, `prompts_status='draft'`, `prompts_source_cards=258`, `prompts_norms_status='unverified_landmarks_todo'`; у всех 16 должностей `primary_model='GigaChat-4-708B-A41'`, `fallback_model='GigaChat-2-Max'`, `propose_artifacts=[]`. Код `approve_skill` в дельте не вызывается (`grep` по YAML/диффу — нет; в `seed.py` `approve_skill` вызывается только при `status == approved`, а в файле все draft). `'research'`-метаданные импортёру не мешают: `institute/domain/services/seed.py:152-165` читает только известные поля (`status/owner/description/eval_ref/inputs/outputs/acceptance_criteria/citation_rules/abstention_rules/steps`).
- **Tools.** Карточки заявляют только `search_project_documents` (258) и `calculator` (52); `tools_allowed_by_policy` = пересечение с `POSITION_TOOLS` должностей навыка (`search_project_documents` 258, `calculator` 52); 52 навыка с `calculator` — это ровно навыки должностей `calculator` (51) и `cost-engineer` (1), т.е. надмножества фактического рантайм-allowlist нет: для каждой пары (навык, должность) сверил с `agent_tools.effective_tools(position, POSITION_TOOLS[position])` — расхождений 0. `POSITION_TOOLS` содержит только эти два имени (`_minimal_tools`, `agent_tools.py:65-77`), оба в `GRANTABLE_TOOLS`; `http_request`/`mcp-*` не выдавались и не запрашивались. `steps[0].tools=[]` — шаги allowlist не расширяют.
- **YAML/валидатор.** `manage.py institute_registry_v2 validate` → «ok; должностей: 16 (заглушек политики: 0); навыков: 258; выдач: 0; предупреждений: 0»; `summary` → 16 в файле из 28, дисциплин 37, навыков 258 (PP 54 / PD 99 / RD 105; development 53 / calculation 51 / drawing 48 / normcontrol 53 / review 53), «Совпадение с генератором: да». Тест `test_yaml_regenerated_matches_generator_and_valid` подтверждает `yaml.safe_load(YAML) == build_registry_document()`, `validation.errors==()` и `warnings==()`, 16/258/0/0. Файл: 6 526 619 байт, 41 027 строк. **Dry-run импорта в БД не запускал** (тяжёлый, меняет dev/тестовую БД, вне объёма read-only-ревью); вместо него — валидатор, равенство генератору и статическая проверка `seed.py` (импортёр читает только известные поля, лишний ключ `research` игнорируется).

### 6. Правки тестов K7/help/wave4 — не ослаблены

- `external_api/tests/test_k7_agent_builder_api.py:161-166`: `assertNotIn(str(other_company.pk), json.dumps(item))` заменён на `assertNotIn(other_company.name, dump)` + `assertNotIn('"company": <pk>', dump)` + `assertNotIn('"company_id": <pk>', dump)`. Исходная проверка была ложноположительной (голое число pk совпадает с координатой узла `"x": 80`); новая проверяет имя чужой компании (`k7_test_base.py:47-48`: «Компания К7 A»/«Компания К7 B») и оба структурных поля-ссылки в той же сериализации `json.dumps(..., ensure_ascii=False)` (разделители по умолчанию `": "` — шаблон совпадёт). Утечка чужой компании по-прежнему ловится, проверка не ослаблена (замечание-стиль: надёжнее обходить словарь и проверять ключи `company`/`company_id`/`project` рекурсивно, а не строку — необязательно).
- `help/tests/test_content.py:127-140`: ожидания приведены к фактической статье. Проверено `git show 55f1ec4:docs/help/ai-agents.md`: уже на `55f1ec4` заголовок был «ИИ-агенты СОД: должности института, навыки и конструктор графов», разделы «Агент = должность», «Конструктор графов: кратко» — т.е. старые ожидания (`Конструктор ИИ-агентов: как создать…`, раздел «СОД и ГИП: независимость и синхронизация», слово `error`) были устаревшими, тест был красным до дельты и починен без изменения документа под тест. Новые проверки (`Агент = должность`, `не выдаётся`, якорь `конструктор-графов-кратко`) не слабее (проверяют реальные заголовок/якоря/фразу; `error` был случайным словом). Разделов `##` в статье по-прежнему 12 (бывш. INFO-3 как MINOR-5 остаётся косметикой).
- `institute/tests/test_agent_wave4.py:225-231`: `assertIn('типовые артефакты')` и `assertIn('критерии')` заменены на `'Критерии приёмки'`, `'МЕТОД — ПОШАГОВО'`, `'TODO: проверить'` — сильнее и по новому тексту; остальные проверки (дисциплина, стадия, «черновик», `status=draft`, `version=1`) сохранены. Остальные тесты волны 4 зелёные в полном прогоне.

### 7. Что проверено

**Запуском** (интерпретатор `C:\Users\abelo\sod-project\.venv\Scripts\python.exe`, workdir `.dsh-wt-w4`, `feat/institute-agent-w4` @ `26b0945`; test_-БД на `sod-db-dev:5433`, контейнер уже был запущен; логи в `_analysis\_w4delta_*.log`):
- `manage.py check` → «System check identified no issues (0 silenced)».
- `manage.py makemigrations --check --dry-run` → «No changes detected».
- `manage.py institute_registry_v2 validate` → ok (должностей 16, заглушек политики 0, навыков 258, выдач 0, предупреждений 0); `summary` → 16/28 должностей, 37 дисциплин, 258 навыков (PP 54 / PD 99 / RD 105), «Совпадение с генератором: да».
- `openspec validate institute-agent-skills` → «Change 'institute-agent-skills' is valid».
- `manage.py test agent_builder.tests.test_institute_position_binding institute.tests.test_agent_research_cards_v2 institute.tests.test_agent_wave4 --parallel 4 --verbosity=1` → **Ran 56 tests in 11.833s — OK** (лог `_w4delta_new_tests.log`) — 13 новых тестов привязки + 12 новых тестов карточек + 31 тест wave4.
- `manage.py test external_api.tests.test_k7_agent_builder_api help --parallel 4 --verbosity=1` → **Ran 69 tests in 4.401s — OK** (лог `_w4delta_k7_help.log`).
- `manage.py test institute agent_builder external_api.tests.test_k7_agent_builder_api --parallel 4 --verbosity=1` → **Ran 1996 tests in 300.139s — OK (skipped=1)** (лог `_w4delta_full_suite.log`; заявленные 1996 OK/skipped=1 воспроизведены точно; строки `ERROR … finding_verifier упал / ReviewTask … ошибкой` в логе — ожидаемый шум негативных тестов диспетчера, не падения).
- Python-скрипты (read-only, `%TEMP%`): разбор 258 YAML-карточек (коды, поля, нормы, tools, readiness); прогон `build_registry_document()` (статусы/длины промптов/нормы/tools/meta); сверка `tools_allowed_by_policy` с `agent_tools.effective_tools`; сверка 262 файлов с источником `Stream-CAD\AI-agents` по LF-нормализованному sha256 (262/262); уникальность/коллизии нормализованных институтских шаблонов (24 уникальны, с 3 builtin — 0 совпадений) и замер `institute_position_code_for_document` (~3,0 мс/вызов); размеры YAML/карточек; поиск подозрительных конструкций в карточках (инъекции/секреты: `ignore previous`, `system prompt`, `password`, `api_key`, `bearer` — не найдено).

**Статически** (чтение диффов/кода):
- `git diff 55f1ec4..26b0945` по всем 21 файлу (кроме 258 карточек — карточки проверены программно и выборочно глазами); `git grep "AgentGraph.objects.create"` — только 2 места в `agent_builder/services/graphs.py`, вызовы `create_graph`/`import_graph` — только `views_graphs.py`, `api/graphs.py`, `external_api/views_k7.py`; `graphs.py:187-237,302-333` (atomic, порядок вызовов); `templates.py:198-227`; `views_graphs.py` (удалённый блок); `research_cards_v2.py` целиком; `agent_prompts_v2.py` дифф целиком; `agent_registry.py` дифф целиком; `institute/domain/services/seed.py:152-245`; `agent_tools.py:30-100`; `agent_builder/models.py:42,67`; `docs/help/ai-agents.md` (заголовки на `55f1ec4` и `26b0945`); `docs/PROGRESS.md` §54, `README.md`, `tasks.md`; `external_api/tests/k7_test_base.py:47-48`; тесты `test_institute_position_binding.py`, `test_agent_research_cards_v2.py` целиком, диффы `test_agent_wave4.py`, `test_k7_agent_builder_api.py`, `help/tests/test_content.py`.
- ГИП: `git for-each-ref` (`main 2451b80`, `feat/institute-agent-templates c9a8e79` — без изменений), `sha256(backend/tests/fixtures/k7/templates.response.json)` = `04638932e428cb1ea076efd66cffbf0e91f85a17e19c16f0f47767d1dd4a1481` (совпадает с заявленным); дельта СОД не трогала `external_api/k7_templates.py`/`external_api/views_k7.py`, а `agent_builder/services/templates.py` изменён только аддитивно (`institute_templates`/`builtin_templates` без изменений) → фикстура остаётся валидной для `26b0945`.

**Не проверялось:**
- Dry-run импорта `agent_registry_v2.yaml` в БД (тяжёлый, меняет БД; заменено валидатором + равенством генератору + чтением `seed.py`).
- Реальный LLM/Cloud.ru smoke, тариф `GigaChat-4-708B-A41`, прод-БД и прод-`Position.tools` (read-only-ревью, прод не читался).
- Содержательная (предметная) достоверность 1223 нормативных пунктов и инженерных текстов 258 карточек — проверялась только целостность копии относительно источника, полнота полей, паритет с матрицей и честность маркировки «TODO/не подтверждено»; правильность самих норм — за владельцами-людьми (readiness: draft, needs_owner_review: true).
- ГИП-тесты (pytest 130/2, vitest 21, node 4) не перезапускались — ГИП дельтой не менялся; `ai_checks` и прочие приложения вне затронутых — не запускались; CI/GitHub Actions не проверялся.
- Полный набор MINOR-путей (agent_run_policy/position_runtime/position_runs) не перепроверялся углублённо — они не входят в дельту; вывод «не закрыты» сделан по неизменности файлов и прямой записи в PROGRESS §54 п.9.

### 8. Кратко
- **Дельта `55f1ec4..26b0945` — APPROVE; MAJOR-1 закрыт** (общий путь `create_graph`/`import_graph` + `institute_position_code_for_document`, К7 create покрыт тестом, своя должность не перетирается, builtin/обычные/изменённый документ/отсутствие Position — без привязки; 13 доказательных тестов).
- **Интеграция карточек** — паритет 258/258 и поля с матрицей совпадают; 1 223/1 223 норм помечены «[ориентир, НЕ подтверждён]» + TODO; tools — только allowlist (search_project_documents 258, calculator 52, adapter_needed 0); все навыки draft v1, grants [], eval_ref пуст, owner «ожидает человека», policy_status=proposal, модели сохранены; YAML 6.5 МБ / 41 027 строк совпадает с генератором, валидатор 16/258/0/0; копии карточек побайтно равны источнику (262/262 по LF-sha256).
- **Правки тестов K7/help** — это исправление ложноположительного/устаревшего ожидания, не ослабление; wave4-тест усилен.
- **Регресс воспроизведён:** check 0 issues, makemigrations No changes, 56 новых/затронутых OK, 69 K7+help OK, полный заявленный прогон **1996 OK (skipped=1)** за 300 с.
- **Перенесённые 5 MINOR** остаются открытыми (не блокируют); новые замечания — только INFO (ветка «нужен адаптер» на реальных карточках не срабатывает; объём промптов вырос до 6.9–9.2 тыс. символов; семантика привязки по совпадению документа; дублирование расчёта allowed-tools; эвристика TODO-маркера).
- Ветки `feat/institute-agent-skills` @ `6cd79ce`, `feat/institute-agent-runs` @ `a3caf3b`, `main` @ `128fa74`, ГИП `feat/institute-agent-templates` @ `c9a8e79` и `main` @ `2451b80` не изменились; worktree `.dsh-wt-w4` чист; фикстура ГИП `templates.response.json` (sha256 `04638932…a1481`) валидна для `26b0945`.

_Логи прогонов дельты: `_analysis\_w4delta_new_tests.log`, `_analysis\_w4delta_k7_help.log`, `_analysis\_w4delta_full_suite.log`._

_Подпись: code-reviewer_
