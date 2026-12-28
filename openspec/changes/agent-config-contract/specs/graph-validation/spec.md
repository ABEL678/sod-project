# Spec Delta

## MODIFIED Requirements

### Requirement: Формат результата валидации
Система SHALL возвращать результат проверки как список замечаний с полями `severity` (`error` или `warning`), `code`, `message`, `node_id` и `path`; замечание MAY содержать поле `suggestion` — ближайший известный ключ для предупреждения об опечатке. Наличие хотя бы одной ошибки MUST блокировать запуск; предупреждения MUST не блокировать запуск, но отображаться пользователю.

#### Scenario: Ошибка блокирует запуск
- **WHEN** проверка вернула замечание с `severity: "error"`
- **THEN** кнопка запуска недоступна, а пользователю показано это замечание

#### Scenario: Только предупреждения
- **WHEN** проверка вернула только замечания с `severity: "warning"`
- **THEN** запуск разрешён, а предупреждения перечислены рядом с кнопкой

#### Scenario: Подсказка об опечатке в сообщении
- **WHEN** проверка вернула предупреждение `unknown_key` с `suggestion: "max_steps"`
- **THEN** поле `suggestion` равно `"max_steps"`, а `message` содержит текст с предлагаемым ключом `max_steps` и показывается существующим UI

## ADDED Requirements

### Requirement: Неизвестные ключи настроек и узлов
Система SHALL находить неизвестные ключи в `settings` графа и в `data` узлов и возвращать предупреждение `unknown_key` с `path` и необязательным `suggestion`. Общие ключи `NODE_LIMIT_KEYS + ('stop_rule',)` MUST быть допустимы у всех типов узлов, включая `start`/`end`; дополнительные ключи `data` MUST задаваться единой картой по типам (включая `arguments` и поля `guardrail`). Неизвестные ключи MUST сохраняться в JSON, а предупреждение MUST NOT блокировать сохранение и запуск.

#### Scenario: Опечатка в лимите графа
- **WHEN** в `settings` графа передан `max_stepz: 10`
- **THEN** валидация возвращает предупреждение `unknown_key` с `path: "settings.max_stepz"` и `suggestion: "max_steps"`, граф сохраняется с ключом `max_stepz`

#### Scenario: Неизвестный ключ в data узла
- **WHEN** в `data` узла `llm_1` передан ключ `temprature`
- **THEN** валидация возвращает предупреждение `unknown_key` с `node_id: "llm_1"`, `path: "data.temprature"` и `suggestion: "temperature"`

#### Scenario: Все типы узлов без ложных срабатываний
- **WHEN** узел любого типа, включая `start` и `end`, содержит только известные ключи (включая общие лимиты, `stop_rule`, `arguments` и поля `guardrail`)
- **THEN** предупреждение `unknown_key` для него не выдаётся

#### Scenario: Предупреждение не блокирует запуск
- **WHEN** запускается граф, у которого единственное замечание — предупреждение `unknown_key`
- **THEN** запуск разрешён

### Requirement: Секреты в настройках графа
Система SHALL сканировать `settings` графа на секреты так же, как `data` узлов: поле с именем-секретом и непустым не-ссылочным значением или значение, похожее на токен, MUST давать ошибку `secret_in_graph` с `path` вида `settings.<ключ>`. Ссылки (`${VAR}`, `$VAR`, `env:VAR`, пустое значение) MUST быть допустимы.

#### Scenario: Ключ в settings
- **WHEN** в `settings` графа передан `api_key` со значением
- **THEN** валидация возвращает ошибку `secret_in_graph` с `path: "settings.api_key"`, граф не сохраняется

#### Scenario: Ссылка на переменную в settings
- **WHEN** в `settings` передано `api_key: "env:OPENAI_API_KEY"`
- **THEN** ошибка `secret_in_graph` не выдаётся

### Requirement: Проверка лимитов и единственный эмиттер unknown_key
Система SHALL сохранять существующие замечания по лимитам: `missing_limit` (по исходным ключам до подстановки дефолтов), `invalid_limit` для числовых лимитов, `invalid_field` для `stop_rule`, `token_budget_exceeded` и узловые проверки (`NODE_LIMIT_CHECK_KEYS`, `approval_timeout_ms`, `missing_limit` llm-узла в режиме `agent`). Предупреждение `unknown_key` MUST выдаваться единственной проверкой неизвестных ключей — ровно одно на ключ.

#### Scenario: Отсутствующий лимит не теряется
- **WHEN** в `settings` отсутствует `max_steps`
- **THEN** валидация возвращает предупреждение `missing_limit` с путём `settings.max_steps`

#### Scenario: Отрицательный лимит
- **WHEN** в `settings` передан `timeout_ms: -1`
- **THEN** валидация возвращает ошибку `invalid_limit` с путём `settings.timeout_ms`

#### Scenario: Узловые проверки сохраняются
- **WHEN** у узла указан `retries: -1` или `approval_timeout_ms: -1`
- **THEN** валидация возвращает ошибку `invalid_limit` с `node_id` и путём `data.<поле>`

#### Scenario: Ровно одно предупреждение на ключ
- **WHEN** в `settings` передан один неизвестный ключ `max_stepz`
- **THEN** результат содержит ровно одно предупреждение `unknown_key` для `settings.max_stepz`

#### Scenario: Бюджет токенов сохраняется
- **WHEN** сумма `max_tokens` llm-узлов превышает настроенный предел запуска
- **THEN** валидация возвращает предупреждение `token_budget_exceeded`
