# Spec Delta

## Purpose

Пакетная оркестрация ИИ-задач в СОД (конвейер): пакеты задач с якорем на
цикл работ/комплект/раздел проекта, генерация задач из состава якоря,
детерминированный диспетчер с лимитами и retry-политикой, режимы доверия
`manual`/`semi`/`auto` с fail-closed guard'ом, стоп-кран и пауза, холст
пакета, повтор сеанса (append-only журнал) и отчёт диспетчера. Конвейер —
аддитивный слой планирования поверх существующего рантайма агентов;
инвариант И1 (агент не меняет статусы `Issue`/`Document`) сохраняется:
результаты суть артефакты, применение — только человеком.

## ADDED Requirements

### Requirement: Пакет ИИ-задач привязывается к якорю проекта
The system SHALL let a project manager (ГИП/админ) create an agent task batch anchored to exactly one of: a work cycle (`waves.Wave`), a presented increment (`waves.Increment`), or a section (`storage.Section`).

#### Scenario: Пакет по комплекту перед предъявлением
- **WHEN** ГИП открывает вкладку «Конвейер» проекта и создаёт пакет с якорем «комплект N»
- **THEN** пакет создаётся со ссылкой на этот комплект и виден в списке пакетов проекта

#### Scenario: Якорь не указан
- **WHEN** форма создания пакета отправлена без якоря (цикл/комплект/раздел)
- **THEN** система возвращает валидационную ошибку и пакет не создаётся

### Requirement: Задачи пакета генерируются из состава якоря
The system SHALL generate one task per anchor composition item: for an increment — per `IncrementItem` (references to document versions, not copies); for a section — per document of the section (current versions fixed at creation time in the task input).

#### Scenario: Генерация по составу комплекта
- **WHEN** пакет с якорем-комплектом создаётся с типом задачи `graph_run`
- **THEN** создаётся по одной задаче на каждую позицию состава, вход задачи — ссылка на версию документа из позиции

#### Scenario: Пустой состав
- **WHEN** у якоря нет позиций состава (комплект без документов)
- **THEN** система предупреждает на форме (счётчик задач = 0) и не создаёт пустой пакет в `running`

### Requirement: Диспетчер запускает задачи по детерминированным правилам
The system SHALL dispatch batch tasks through a deterministic dispatcher on Celery: parallelism limit (`max_parallel`), per-task timeout, and retry only for transient error codes (`timeout`, `unavailable`, `5xx`, `rate_limited`) up to `max_retries`; guardrail/verification/invalid-input failures SHALL NOT be retried.

#### Scenario: Лимит параллельности
- **WHEN** в пакете 20 задач и `max_parallel = 5`
- **THEN** одновременно в статусе `running` находится не более 5 задач; следующие стартуют по освобождению слотов

#### Scenario: Retry только для transient
- **WHEN** задача завершилась с кодом `timeout` и осталось меньше `max_retries` попыток
- **THEN** диспетчер ставит повтор (событие `retry` в журнале) и увеличивает счётчик попыток

#### Scenario: Guardrail без повтора
- **WHEN** задача завершилась с кодом `guardrail_violation` или `verification_failed`
- **THEN** повтор не выполняется: проектная задача уходит в `awaiting_human` (эскалация), вспомогательная — в `failed`

### Requirement: Режимы доверия manual/semi/auto с fail-closed guard'ом
The system SHALL support batch modes `manual`, `semi` and `auto`. In `manual` every task start SHALL require a human action. In `semi` the dispatcher SHALL start tasks itself; verification SHALL be per task kind: `graph_run` project tasks SHALL run with a verification node, `vor_generation` tasks SHALL escalate to a human on non-empty validation errors, and `ai_check` results SHALL remain informational (findings for human review, never auto-applied); no task SHALL succeed silently on a verification discrepancy. Mode `auto` SHALL be allowed only for auxiliary task kinds from a fixed whitelist (`report` in MVP); creating an `auto` batch containing non-whitelisted kinds SHALL be rejected.

#### Scenario: Ручной режим
- **WHEN** пакет создан в режиме `manual`
- **THEN** задачи остаются `pending` до нажатия кнопки запуска человеком

#### Scenario: Полуавтомат с расхождением верификации
- **WHEN** задача проектного типа в `semi` получила вердикт `verification_failed` (расхождение независимого прохода)
- **THEN** задача переходит в `awaiting_human`, эскалация видна ГИПу/руководителю группы раздела в уведомлениях, а пакет продолжает остальные задачи

#### Scenario: Автопилот запрещён для проектных задач
- **WHEN** на форме создания выбран режим `auto` и в пакете есть задачи вида `graph_run`/`vor_generation`/`ai_check`
- **THEN** система отклоняет создание (валидационная ошибка), а не создаёт пакет с авто-запуском проектных задач

#### Scenario: Нет verification-узла у задачи graph_run
- **WHEN** в `semi`/`auto` задача вида `graph_run` ссылается на граф без узла `verification`
- **THEN** задача не запускается (fail-closed, код `verification_required`), в `manual` — запускается с предупреждением в UI

#### Scenario: ВОР с ошибками валидации в полуавтомате
- **WHEN** задача вида `vor_generation` в `semi` вернула непустые `validation_errors`
- **THEN** задача переходит в `awaiting_human` с эскалацией, запись об успешной генерации не создаётся

#### Scenario: Находки ИИ-проверки остаются информацией
- **WHEN** задача вида `ai_check` в `semi` завершилась с находками
- **THEN** находки доступны человеку как артефакт (в отчёте помечены «непроверено независимым проходом»), статусы документов и замечаний не меняются

### Requirement: Стоп-кран и пауза пакета
The system SHALL provide an idempotent batch stop (стоп-кран): cancel unfinished runs via the existing run cancellation mechanism, move pending tasks to `cancelled`, set the batch to `cancelled`; and a pause that lets running tasks finish while preventing new starts.

#### Scenario: Стоп-кран
- **WHEN** ГИП нажимает «Остановить конвейер» на пакете в `running`
- **THEN** незавершённые запуски отменяются, ожидающие задачи получают `cancelled`, пакет — `cancelled`, событие `stopped` пишется в журнал

#### Scenario: Повторный стоп идемпотентен
- **WHEN** «Остановить» нажимается повторно на уже `cancelled` пакете
- **THEN** состояние не меняется и ошибок нет

#### Scenario: Пауза
- **WHEN** пакет переведён в `paused`
- **THEN** новые задачи не стартуют, идущие завершаются сами, возобновление возвращает `running`

### Requirement: Холст пакета — вкладка «Конвейер»
The system SHALL show a «Конвейер» tab on the project page (visible to project managers like other AI tabs) with the batch list, and a batch page with a live task table (title, kind, target/agent, status, verification verdict, attempts, actions), filters, and batch controls (run/pause/stop/report), updated via HTMX without full page reload.

#### Scenario: Живой статус задач
- **WHEN** на странице пакета открыта таблица и задача меняет статус
- **THEN** строка обновляется без перезагрузки страницы

#### Scenario: Доступ только управляющих
- **WHEN** участник без прав управления проектом открывает проект
- **THEN** вкладка «Конвейер» ему не показывается (как ИИ-вкладки), прямой URL пакета — отказ

### Requirement: Повтор сеанса — журнал и лента событий пакета
The system SHALL keep an append-only batch/task event journal (`AgentTaskEvent`: created/dispatched/started/retry/verification/escalated/resumed/stopped/cancelled/completed/failed/report_built) and render a chronological session replay that links each event to the run trace and run passport without duplicating them and without exposing raw prompts or secrets.

#### Scenario: Полная хронология пакета
- **WHEN** пользователь открывает «Повтор сеанса» пакета
- **THEN** он видит хронологическую ленту: создание, диспатчи, старты, retry, вердикты, эскалации, стоп — с раскрытием до трейса и паспорта запуска

#### Scenario: Журнал не редактируется
- **WHEN** любая попытка изменить или удалить запись журнала вне сервисов конвейера
- **THEN** система отклоняет её (append-only, по образцу существующих журналов)

### Requirement: Отчёт диспетчера по пакету
The system SHALL build a deterministic batch report (status counts, verification verdicts, escalations and outcomes, lessons, timings, retries) stored on the batch; missing data SHALL be reported as «неизвестно», not zero. The report SHALL be available on the batch page after completion and on demand.

#### Scenario: Отчёт после завершения
- **WHEN** все задачи пакета достигли терминального статуса
- **THEN** пакет переходит в `completed`, отчёт сохраняется и доступен на странице пакета

#### Scenario: Нет данных по метрике
- **WHEN** у задачи нет данных о верификации
- **THEN** в отчёте метрика отображается как «неизвестно», а не 0

### Requirement: Границы И1 и права
The conveyor SHALL NOT change `Issue`/`Document` statuses or apply any project changes; task results SHALL be artifacts (findings/drafts/diffs/references) applied only by human actions through existing СОД services. Batch creation and control SHALL be restricted to project managers; all dispatcher actions SHALL be auditable.

#### Scenario: Успешная задача не трогает документ
- **WHEN** задача конвейера завершилась `succeeded`
- **THEN** статусы связанных документов и замечаний не изменились; результат доступен как артефакт для решения человека

#### Scenario: Аудит действий конвейера
- **WHEN** проверяется журнал пакета и аудит-лог
- **THEN** каждое действие (создание, диспатч, retry, эскалация, стоп) имеет автора (человек или служебный актор диспетчера) и время
