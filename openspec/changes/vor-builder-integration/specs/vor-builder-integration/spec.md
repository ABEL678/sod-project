# Spec Delta

## Purpose

Интеграция Вор-билдера (внешний Python/NiceGUI сервис генерации ведомостей объёмов работ из спецификаций оборудования) с Стрим-кад: навигация СОД, API-клиент СОД → Вор-билдер и деплой на сервере. Обеспечивает открытие Вор-билдера из Стрим-кад и вызов его API для генерации ВОР из спецификаций проекта.

## ADDED Requirements

### Requirement: Навигация СОД открывает Вор-билдер
The system (Streamcad, СОД) SHALL display a «Вор-билдер» entry in the top navigation (next to the «Конструктор ИИ-агентов» link) that opens the vor-builder service URL.

#### Scenario: Вор-билдер открывается из Стрим-кад
- **WHEN** авторизованный пользователь открывает Стрим-кад и переходит по ссылке «Вор-билдер» в навигации
- **THEN** в браузере открывается интерфейс Вор-билдера по внешнему URL

### Requirement: СОД вызывает API генерации ВОР (СО → ВОР)
The system SHALL let a user trigger ВОР generation from a project card/list in СОД. СОД SHALL call the vor-builder API to generate the ВОР from the СО, and SHALL show the result (metrics, validation errors, text reference to the output).

#### Scenario: Генерация ВОР из карточки проекта
- **WHEN** пользователь выбирает спецификацию проекта и нажимает «Сгенерировать ВОР»
- **THEN** СОД передаёт СО → Вор-билдер возвращает результат → СОД показывает метрики, ошибки валидации и текстовую ссылку на результат

#### Scenario: Вор-билдер недоступен во время вызова
- **WHEN** вызов API завершается ошибкой, таймаутом или 5xx-ответом
- **THEN** СОД показывает понятную ошибку и не создаёт запись об успешно сгенерированной ВОР

### Requirement: Health-проверка и статус доступности
The system SHALL surface the vor-builder availability status in СОД (via a health-check call to the vor-builder API).

#### Scenario: Сервис доступен
- **WHEN** СОД выполняет health-запрос и получает успешный ответ
- **THEN** СОД показывает индикатор «Вор-билдер подключён»

#### Scenario: Сервис недоступен
- **WHEN** health-запрос не отвечает или возвращает ошибку
- **THEN** СОД показывает «Вор-билдер недоступен» и не блокирует остальные действия

### Requirement: Контракт REST API Вор-билдера
The vor-builder service SHALL expose a REST API accepting a СО (file/metadata) and returning the generated ВОР result (metrics, validation errors, output reference, status).

#### Scenario: Успешная генерация
- **WHEN** POST /api/v1/generations с валидным СО и дисциплиной
- **THEN** сервис возвращает 201 с результатом генерации: количество позиций, метрики, ошибки валидации, ссылка на xlsx

#### Scenario: Невалидное тело запроса
- **WHEN** POST с невалидной дисциплиной или отсутствующим СО
- **THEN** сервис возвращает 400 с текстом ошибки

### Requirement: Аутентификация и секреты API-подключения
The API connection SHALL authenticate with a shared token transmitted in headers; secrets SHALL NOT be exposed in the UI, logs or git.

#### Scenario: Токен не раскрывается
- **WHEN** проверяются настройки, логи и git-репозиторий СОД
- **THEN** токен интеграции не выводится в чат/логи и не коммитится

#### Scenario: UI защищён SSO, API — токеном
- **WHEN** неавторизованный пользователь открывает URL Вор-билдера
- **THEN** nginx/auth-proxy перенаправляет на SSO и не отдаёт интерфейс; маршруты `/api/v1/*` SSO не перехватывает — они закрыты токеном (401 без валидного заголовка)

### Requirement: Доступ к Вор-билдеру только через HTTP/HTTPS; хранение изолировано
The vor-builder service SHALL be reachable from СОД over HTTP/HTTPS; its SQLite storage and application internals SHALL NOT be directly accessible over the network.

#### Scenario: Данные недоступны извне
- **WHEN** с внешнего адреса сети запрашиваются SQLite/данные Вор-билдера напрямую
- **THEN** запрос не отдаёт данные (404/403), доступ только через публичный REST API и UI
