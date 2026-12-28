# Design: Шлюз инструментов и паспорт запуска

## Context

Существующие факты кода:

- `agent_builder/ports/tool.py` — порт `Tool`; реестр
  `agent_builder/adapters/tools/registry.py`: встроенные
  `calculator`, `search_project_documents`, `http_request`, `ToolRegistry`
  (`register`/`get`/`names`/`specs`), `build_default_tools(...,
  company_id, project_id, user, source, approval_provider, run_id)`.
- `agent_builder/services/execution.py::_build_engine`: реестр
  фильтруется allowlist должности (`allowed_tools` из
  `institute.domain.agent_run_policy`), пустой allowlist — пустой реестр;
  `tool_call` проверяет `name not in allowed_tools` →
  `tool_not_allowed` + `record_tool_denied`; инструмент вызывается с
  `timeout_ms`; ошибки → `ToolResult.failure`.
- `agent_builder/domain/runtime/tooling.py`: флаги инструмента
  `dangerous`, `requires_approval`, `idempotent`; ограждения
  `check_tool_call`; `tool.called`/`tool.result`; ретраи только для
  идемпотентных и транзиентных ошибок; `budgets['tool_calls']`.
- HITL и подтверждения: `services/runs.py::resume_run` пишет
  `human.decision` в `AgentRunEvent` и `AgentAuditLog`;
  `services/hitl_approvals.py::resolve_run_approval(run_id)` возвращает
  последнее `approve` из `AgentAuditLog` (используется GIP-инструментами как
  `approval_ref`). `agent_builder/domain/runtime/engine.py` — узел
  `human-in-the-loop`, `paused_human`.
- Институт: `institute/domain/invariants.py::validate_tool_call` (И7):
  режимы `dry_run`/`live`; `live` для CAD/BIM требует `human_validator`;
  `tool_requires_human_validation` ищет токены `cad/bim/autocad/revit`.
  `institute/domain/agent_tools.py`: `RUNTIME_ADAPTER_TOOLS`,
  `GRANTABLE_TOOLS` (`calculator`, `search_project_documents`),
  `ABSENT_ADAPTER_NAMES` (`mcp-*`), минимальный allowlist по должностям;
  `SkillStep.tools` только сужает allowlist.
- Проектные данные: `storage.DocumentVersion.file_hash` (CharField 64,
  «Хеш файла»), `Document`, `Project.stage`, `Section` (`project.sections`,
  `state='active'`, `canonical_mark`); доступ — `institute.domain.access`
  (`accessible_projects`, `accessible_agent_runs`).
- `AgentRun`: `company`, `project`, `graph_version`, `input`, `output`,
  `state`, `status`, `tokens_in/out`, `cost_estimate`, `started_at`,
  `finished_at`, `error_code`, `created_by`; `AgentRunEvent` (seq, type,
  payload); `AgentTraceSpan` (`kind=tool`, `meta` без секретов,
  приватность `run-observability`); `AgentAuditLog` (company, run, actor,
  action, details).
- Связанные change: `position-company-rules-layer` (версии правил),
  `result-verification-independent-check` (`AgentVerification`),
  `agent-lessons-skill-evolution` (`AgentLesson` с сигнатурой и
  `previous_lesson`).

## Goals / Non-Goals

**Goals**

1. Единый шлюз инструментов с типизированными манифестами, allowlist
   должности/шага, классами риска `read`/`write`/`destructive` и
   fail-closed поведением.
2. Подтверждение человеком для `write`/`destructive`, песочница/копия,
   отсутствие записи в исходные документы/статусы (И1).
3. Журнал вызовов и наблюдаемость; запрет произвольного доступа к ФС/shell/
   сети; недоверенные MCP-серверы только через проверенный реестр.
4. Паспорт запуска: воспроизводимый снимок документов/версий/контрольных
   сумм, контекста, модели, лимитов, инструментов, версий навыков/правил,
   проверок и допущений; неизменяемость после запечатывания.
5. Метрики по сохранённым данным и явный барьер против копирования чужих
   идей (без автономности, локальных прав, самоправки, непроверенных
   MCP-серверов).

**Non-Goals**

- Полноценные CAD/BIM-адаптеры в первой волне: сначала read-only
  PDF/таблицы/документы/расчёты; CAD/BIM — подготовленный каталог и
  read-only/dry-run с отдельным решением владельца.
- Автономные фоновые агенты, самостоятельно планирующие бесконечные циклы;
  локальные права ОС; выполнение shell-команд; произвольная сеть.
- Изменение процесса аттестации и матрицы навыков, замена HITL или
  `Finding`.
- Хранение сырых содержимых документов/промптов/секретов в журнале и
  паспорте.

## Decisions

### D1. Шлюз как слой над `Tool`-портом, а не новый транспорт

`agent_builder/domain/gateway/` (чистый домен):

- `manifest.py`: `GatewayToolSpec` — `name`, `title`, `server_id`
  (`builtin` или id проверенного MCP-сервера), `server_version`,
  `manifest_digest` (SHA-256 канонического манифеста), `risk_class`
  (`read`/`write`/`destructive`), `scopes` (`company`/`project`/
  `document`/`section`), `input_schema` (JSON-схема типизированных
  аргументов), `output_schema`/`summary_fields`, `idempotent`,
  `requires_human`, `sandbox_required`, `enabled`.
- `catalog.py`: реестр манифестов, проверка целостности/версии; инструмент
  вне каталога или с `enabled=False` недоступен; для `Position.tools` имя
  инструмента сопоставляется с манифестом (старые имена
  `calculator`/`search_project_documents` получают манифесты `read` с тем же
  именем — обратная совместимость allowlist).
- `policy.py`: эффективный допуск = `Position.tools` ∩ `SkillStep.tools`
  (сужение) ∩ разрешённые компании манифесты/риск-классы; пустое — доступ
  закрыт (fail-closed); попытка вызвать инструмент вне допуска →
  `tool_not_allowed`/`gateway_denied` + журнал/аудит.
- `arguments.py`: проверка аргументов по схеме и запрет опасных полей:
  никаких `path`/`filepath`/`command`/`cmd`/`shell`/`url`/`exec` в
  аргументах шлюза; только типизированные ссылки (`document_id`,
  `version_id`, `section_code`, `project_id`, `company_id`, диапазоны
  страниц/таблиц, выражения калькулятора). Строки с `..`, абсолютными
  путями, ведущими к shell-конструкциям, отклоняются `invalid_arguments`.

Адаптеры вызываются через существующий `Tool.call(arguments, timeout_ms)`;
`execution.py::tool_call` пропускает вызов через шлюз (проверка допуска,
риска, подтверждения, песочницы → вызов адаптера → журнал/результат).
Транспорт MCP (если сервер внешний) — на стороне адаптера внутри
проверенного реестра; ядро шлюза не выполняет произвольный код и не ходит в
сеть само.

### D2. Классы риска

- `read`: только чтение разрешённых ресурсов компании/проекта; без
  подтверждения; без песочницы; без побочных эффектов. Первая волна:
  чтение PDF (`documents.read_pdf`), извлечение таблиц
  (`tables.extract`), поиск/чтение документов проекта
  (`documents.search`/`documents.read`), расчёты (`calculation.evaluate`),
  совместимые имена `calculator`/`search_project_documents`.
- `write`: создаёт только предложенный артефакт/черновик в песочнице или
  копии (не меняет оригинал и не меняет статусы `Issue`/`Document`);
  требует подтверждения человека; `sandbox_required=True`.
- `destructive`: любые потенциально необратимые операции (удаление,
  перезапись, массовые изменения) — всегда подтверждение человека +
  песочница/копия + человек-валидатор; в первой волне манифестов с таким
  классом нет (механизм готов, но по умолчанию отключён); включение —
  отдельным решением владельца.

Класс риска задаётся манифестом; узел графа и `SkillStep` не могут его
понизить (могут лишь сузить allowlist). Политика компании может дополнительно
ограничить максимальный класс риска (например, только `read-only`).

### D3. Подтверждение человеком

- Для `write`/`destructive` шлюз требует действующее подтверждение человека,
  привязанное к `run_id`, `tool_name`, `arguments_digest` (SHA-256
  канонических аргументов) и `manifest_digest`. Источник подтверждения —
  существующий HITL-поток: узел `human-in-the-loop` / решение
  `approve` (`AgentAuditLog human.decision approve` через
  `resolve_run_approval`-совместимый резолвер); сервис шлюза вычисляет
  `approval_ref` и проверяет, что в решении сохранены `arguments_digest` и
  `manifest_digest` (для HITL-узла — в payload решения/события).
- Без подтверждения вызов не выполняется: возвращается
  `ToolResult.failure('approval_required', ...)`, пишется журнал/аудит;
  повторное использование одобрения для других аргументов/инструмента
  запрещено (новый `arguments_digest` → новое подтверждение). Агент не может
  одобрить сам себя: решение человека принимается только через
  `resume_run`/аутентифицированного пользователя; у агента нет такого
  действия.
- Для инструментов с токенами `cad/bim/autocad/revit` в боевом режиме
  дополнительно действует `institute.invariants.validate_tool_call`
  (И7): только `live` с `human_validator`; иначе — `dry_run`.

### D4. Песочница и копия

- `write`/`destructive` не получают путь к исходному файлу/хранилищу.
  Адаптер работает через порт хранилища СОД: берёт исходную версию по id,
  создаёт управляемую копию/черновик в песочнице (отдельная область
  хранения с привязкой к компании/проекту/запуску, TTL, автоматическая
  очистка) и возвращает результат: `sandbox_ref`, дайджест/дифф/сводку
  предложенного изменения.
- Исходные `Document`/`DocumentVersion` и их статусы, статусы `Issue` и
  вердикты не изменяются (И1); создание новой версии документа — только
  человеком через `services.upload_document()` вне шлюза. Шлюз не вызывает
  `upload_document`, не пишет в проектные таблицы.
- Адаптер шлюза не использует `os`/`subprocess`/shell и не получает
  произвольный доступ к ФС хоста; проверка — архитектурный/линтер-тест по
  модулям шлюза (запрет `os.system`, `subprocess`, `eval/exec` и т.п.).

### D5. Журнал вызовов `ToolCallJournal`

Новая модель в `agent_builder` (миграция):

- `company` (FK), `run` (FK `AgentRun`, `SET_NULL`/`CASCADE` — по аналогии с
  аудитом лучше `SET_NULL`, чтобы журнал жил после удаления запуска по
  ретеншену; решить в реализации, в tasks фиксируется требование
  сохранности метаданных), `node_id`, `tool_name`, `risk_class`,
  `server_id`, `server_version`, `manifest_digest`, `input_digest`,
  `input_summary` (маскированная сводка аргументов, без содержимого файлов
  и секретов), `output_digest`, `output_summary` (краткая сводка/код),
  `status` (`ok`, `denied`, `invalid_arguments`, `approval_required`,
  `error`, `timeout`, `blocked`), `error_code`, `approval_ref`,
  `approved_by_label`, `sandbox_ref`, `duration_ms`, `created_at`.
- Append-only guard (запрет update/delete/bulk), индексы по
  `(company, created_at)`, `(run, tool_name)`, `(risk_class, status)`.
- Пишется в `execution.py`/шлюзе на каждый вызов (успешный, отклонённый,
  ожидающий подтверждения); дополняет существующие `tool.called`/
  `tool.result`, спан `tool` и `AgentAuditLog` (`position.tool_denied`,
  `tool.gateway_denied`, `tool.approval_required`) без дублирования сырых
  данных и секретов (приватность `run-observability`).
- Срок хранения — настраиваемый (по умолчанию 180 дней для метаданных, без
  сырых содержимых); очистка не трогает паспорта/аудит.

### D6. CAD/BIM — вторая волна, read-only/dry-run

- Каталог заранее допускает манифесты `cad.read_model`, `bim.read_model`
  (класс `read`, режим `dry_run` по умолчанию; `live` требует
  человека-валидатора И7 и отдельного решения владельца).
- Запись в модели CAD/BIM (`write`/`destructive`) в первой волне не
  включается: для неё понадобятся отдельный реестр проверенных адаптеров,
  песочница-копия модели, подтверждение и, вероятно, отдельный change.
- Манифест CAD/BIM проходит проверку реестра (server_id/version/digest,
  `enabled=False` по умолчанию).

### D7. Барьер: без автономности, локальных прав, самоправки, непроверенных MCP

- **Без автономности**: запуск инициирует человек; действуют лимиты
  (`max_steps`, `max_tokens`, `timeout_ms`, `max_cost`, `max_handoffs`),
  отмена, HITL; `write`/`destructive` требуют человека; никаких фоновых
  саморасширяющихся циклов.
- **Без локальных прав**: у агента и шлюза нет OS-пользователя, доступа к
  ФС хоста, shell/`subprocess`, произвольной сети; только типизированные
  ресурсы СОД через адаптеры; `http_request` не выдаётся агентам
  должностей (как и сейчас).
- **Без самоправки**: агент не может менять правила, навыки, манифесты
  шлюза, allowlist, список MCP-серверов, паспорт/журнал; предложения — только
  через `agent-lessons-skill-evolution`, утверждение — человеком.
- **Без непроверенных MCP**: внешние MCP-серверы только из проверенного
  реестра (id, версия, дайджест манифеста, подпись/проверка владельцем),
  по умолчанию выключены, включаются решением владельца для компании;
  автоматическое обнаружение/подключение неизвестных серверов и исполнение
  их кода запрещены.

### D8. Паспорт запуска `AgentRunPassport`

Новая модель в `agent_builder` (миграция):

- `run` (OneToOne/FK `AgentRun`, `CASCADE` — паспорт живёт с запуском),
  `company` (FK), `status` (`open`/`sealed`), `payload` (JSON-снимок),
  `payload_digest` (SHA-256 канонического JSON), `project_id` (FK
  `storage.Project` `SET_NULL`, nullable; или nullable id — по стилю
  `AgentRun.project` использовать FK), `position_code`, `stage`,
  `created_at`, `sealed_at`.
- `payload` (фиксированная схема `passport.v1`):
  - `run`: id, graph_id/version, source, created_by_id, started_at,
    finished_at, status, error_code;
  - `project`: id, code, name; `sections`: [{id, code, canonical_mark,
    state}]; `stage`;
  - `documents`: [{document_id, version_id, version_number, title,
    file_hash, hash_present, source}] — `file_hash` берётся из
    `DocumentVersion.file_hash` (64 hex); пустой хеш фиксируется
    `hash_present=false` и не выдумывается; снимок делается на момент
    формирования и не меняется при последующих версиях;
  - `model`: {provider, name, resolution: 'company'|'system'|'unknown'};
  - `limits`: {timeout_ms, max_cost, max_steps, max_tokens, max_handoffs};
  - `tools`: [{name, risk_class, server_id, server_version,
    manifest_digest}];
  - `skills`: [{code, version, grant_id, prompt_refs, status}];
  - `rules`: [{scope, rule_set_id, version, digest}] (из
    `position.context`/change правил; пусто — явно);
  - `verification`: {verdict, confidence, result_digest,
    requires_human_review} (из change проверок; `null` — проверки не
    запускались);
  - `assumptions`: список строк (из результата проверки/плана);
  - `human_decisions`: [{decision, actor_label, ref}] (без сырых
    комментариев/секретов).
- Создание: при создании/первом исполнении запуска (`open`), заполнение
  контекстом — при сборке движка (`build_position_runtime`/`create_run`),
  запечатывание (`sealed`) — в той же транзакции, что и финализация запуска
  (`_checkpoint`/`finalize_run`), после чего изменение/удаление запрещено
  (guard). Запечатанный паспорт доступен на чтение с правами доступа к
  запуску (`access.accessible_agent_runs`) и компании; мультитенантность.
- Если запуск завершился до получения контекста (например,
  `rules_not_approved`), паспорт всё равно запечатывается с тем, что
  известно, и `error_code`; поля неизвестны → `null`/`hash_present=false`,
  не выдумываются.
- Паспорт не хранит сырые промпты/ответы LLM/секреты/содержимое файлов.

### D9. Метрики

Определения (сервис метрик в `agent_builder`/наблюдаемости, фильтры по
компании/должности/периоду; счёт по сохранённым данным):

1. **Цитаты/источники** — доля проверенных запусков/результатов, где есть
   непустые `sources` и нет `fail` проверки цитат/источников; знаменатель —
   запуски с выполненной проверкой; нет проверок → «неизвестно».
2. **Доля правок человеком** — доля решений HITL `edit`/`reject` среди
   всех решений HITL (или доля запусков с HITL-правкой); источник —
   `AgentAuditLog human.decision`/события `human.decision` и
   `AgentLesson`; знаменатель — решения HITL; пусто → «неизвестно».
3. **Ошибки, пойманные проверками** — число/доля `fail`/`inconsistent`
   исходов `AgentVerification` по кодам проверок и по должностям; связь с
   `AgentVerification.result_digest`; нет проверок → «неизвестно».
4. **Время до черновика** — медиана/среднее (без «замеров до/после»
   производительности, это продуктовая телеметрия) времени от
   `AgentRun.started_at`/`created_at` до события получения результата/
   `verification.completed`/выхода `succeeded`; считается по событиям
   запуска; нет данных → «неизвестно».
5. **Повторные ошибки после урока** — число уроков с
   `previous_lesson`/совпадающей сигнатурой после применённого урока
   (`status='applied'`) / число применённых уроков; источник —
   `AgentLesson` (change `agent-lessons-skill-evolution`); нет уроков →
   «неизвестно».

Метрики не подменяют аудит и не влияют на права/статусы; отсутствие данных
показывается как «неизвестно», а не 0 (как `cost_status='unknown'` в
существующем учёте стоимости).

### D10. Альтернативы

- **Выдавать агентам сырые MCP-серверы** — отвергнуто (D7): непроверяемые
  серверы, риск доступа к ФС/shell/сети, нет рисков и журнала.
- **Разрешить инструментам работать с исходными файлами под подтверждение
  человека** — отвергнуто: нарушает И1 и обратимость; песочница/копия
  обязательна.
- **Хранить паспорт только в `AgentRun.output`/событиях** — отвергнуто:
  нужен снимок до/во время запуска, неизменяемость после запечатывания,
  дайджест и агрегация метрик; вывод/события могут чиститься по ретеншену.
- **Считать метрики вручную/в отчётах** — отвергнуто: только вычисление из
  сохранённых записей с явным «неизвестно».
- **Включить CAD/BIM запись сразу** — отвергнуто: сначала read-only/
  dry-run и проверенные адаптеры.

## Risks / Trade-offs

- **Безопасность парсеров PDF/таблиц и CAD/BIM**: вредоносные/битые файлы.
  Митигация: изоляция парсинга, лимиты размера/времени, отсутствие shell/ФС,
  таймауты, отказ `invalid_arguments`/`tool_error`, проверенный реестр.
- **Рост объёма журнала и паспортов**. Митигация: только метаданные без
  сырых содержимых, лимиты сводок, настраиваемый ретеншен; паспорт — один на
  запуск.
- **Неполные контрольные суммы у старых версий документов**
  (`DocumentVersion.file_hash` может быть пустым). Митигация: явный
  `hash_present=false`, не выдумывать; опциональное вычисление хеша при
  наличии данных — отдельным решением; не блокировать запуск без решения
  владельца (Open Question).
- **Неполные данные для метрик** → «неизвестно»; это честнее нуля, но может
  выглядеть как пробел. Митигация: показывать знаменатель и число запусков с
  данными.
- **Подтверждения и HITL**: привязка к `arguments_digest` может требовать
  доработки payload решения HITL/UX. Митигация: использовать существующий
  `human.decision` и явно добавить дайджесты в payload; тесты на повторное
  использование и на смену аргументов.
- **Совместимость allowlist**: старые имена инструментов должны остаться
  рабочими; манифесты для `calculator`/`search_project_documents` — `read` с
  теми же именами; регресс-тесты существующих запусков/должностей.
- **Интеграция с change правил/проверок/уроков**: паспорт и метрики зависят
  от их данных; при отсутствии change поля заполняются `null`/пусто, фича не
  падает (последовательная реализация в tasks).

## Migration Plan

1. Миграция `agent_builder`: таблицы `ToolCallJournal` и
   `AgentRunPassport` + индексы; существующие таблицы/данные не меняются.
2. Шлюз (read-only манифесты и адаптеры PDF/таблиц/документов/расчётов),
   интеграция в `execution.py`, журнал; затем подтверждения/песочница для
   `write`; затем паспорт и метрики; CAD/BIM — после отдельного решения.
3. Обратная совместимость: встроенные имена и allowlist должностей
   продолжают работать; новые read-only инструменты не выдаются
   автоматически (allowlist остаётся fail-closed; выдача — решением
   владельца/обновлением политики).
4. Синхронные документы: `docs/ARCHITECTURE.md`, `docs/PROGRESS.md`,
   `docs/help/ai-agents.md`.

## Open Questions

1. Какие read-only инструменты первой волны и под какими именами выдавать
   должностям (PDF/таблицы/документы/расчёты) и обновлять ли минимальный
   allowlist `institute/domain/agent_tools.py` централизованно?
2. Нужно ли требовать контрольную сумму (`file_hash`) у каждого документа
   паспорта или фиксировать `hash_present=false` и допускать запуск с
   предупреждением?
3. Кто включает `write`/`destructive` инструменты и подтверждает песочницу:
   только владелец компании/`admin`/`gip` или также методолог; нужен ли
   отдельный человек-валидатор для всех `write` или только для CAD/BIM?
4. Срок хранения `ToolCallJournal` и паспортов, кто и как их выгружает
   (нужны ли выгрузки для отчётности/аудита)?
5. Какие именно метрики и в каком разрезе нужны владельцу в первой панели
   (должность/проект/период) и acceptable ли «неизвестно» при отсутствии
   проверок/HITL-данных?
6. Для CAD/BIM: какие форматы/адаптеры считать первыми (IFC/DWG/RVT?) и
   достаточно ли read-only/dry-run на первом этапе?
