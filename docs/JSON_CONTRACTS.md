# JSON_CONTRACTS.md — контракты JSON-ответов `storage` и `issues`

**Версия:** 1.0
**Дата:** 2026-12-09
**Шаг:** ТД-2 (контрактные тесты JSON-ответов), ветка `test/json-contracts`
**Статус:** действует. Код эндпоинтов не менялся — только тесты и документация.

## 1. Назначение и метод

Фронт (`static/js/`) читает поля ручных `JsonResponse` напрямую, контракта не было:
переименование ключа на бэкенде ломало фронт молча. Документ фиксирует:

1. инвентаризацию JSON-эндпоинтов `storage`/`issues`: маршрут, представление,
   ключи успешного ответа, формат ошибки, потребитель в JS;
2. перечень эндпоинтов, закреплённых тестами `storage/tests/test_json_contracts.py`
   (точный состав ключей верхнего уровня, типы, формат ошибки и коды);
3. найденные расхождения «фронт ↔ бэкенд» — решение за Координатором.

**Метод инвентаризации.** `grep JsonResponse` по `storage/adapters/views/*.py` и
`issues/views.py` (на коммите `ab53098`) — 75 точек возврата `JsonResponse(` в
20 представлениях; потребители — `grep fetch(/\.json()/response.json()` по
`static/js/` и `data-*-url` в шаблонах. Порядок ключей и значения данных не
фиксируются: тесты проверяют только множества ключей, типы и коды.

**Расхождение с планом по числу.** В плане волн (§11.1) указано «77 `JsonResponse`»;
на `9bea13c` (HEAD шага; код с `ab53098` не менялся) фактически **75** точек возврата `JsonResponse(` — **54**
в `storage` (`documents.py` 25, `uploads.py` 17, `dashboard.py` 7, `navigation.py` 2,
`task_dashboard.py` 2, `projects_admin.py` 1) и **21** в `issues`; импорты не считались.
Код эндпоинтов с коммита `ab53098` не менялся (`9bea13c` — только тесты и документация),
поэтому разбивка верна и для него. Цифра плана устарела — учтено здесь.

## 2. Сводная таблица «эндпоинт → ключи → потребитель в JS»

Условные обозначения: `S` — `storage`, `I` — `issues`. В колонке «Ошибка» —
ключи JSON-конверта и коды; если стоит «HTML/redirect», JSON-конверта ошибки нет.

| № | Эндпоинт (метод) | Представление | Ключи успеха | Ошибка | Потребитель в JS |
|---|---|---|---|---|---|
| 1 | `POST /feedback/submit/` | `S.SubmitFeedbackView` | `ok`, `id` | `ok`, `errors` — 400/403/429 | `static/js/feedback.js:139-185` |
| 2 | `POST /feedback/<id>/status/` | `S.FeedbackStatusUpdateView` | `ok`, `id`, `status`, `status_display`, `status_class` | `ok`, `errors` — 400/403 | `static/js/feedback.js:243-272` |
| 3 | `POST /documents/<id>/share/` | `S.DocumentShareLinkView` | `token`, `url`, `expires_at` | `error` — 403 | `static/js/app.js:1313-1399` |
| 4 | `POST /documents/<id>/share/revoke/` | `S.DocumentShareRevokeView` | `status` | `status`, `error` — 403 | `static/js/app.js:1413-1434` |
| 5 | `POST /documents/<id>/move/` | `S.DocumentMoveView` | `status`, `document_id`, `folder_id`, `section_id` | `status`, `error` — 400/403 | `static/js/app.js:933-943,1197` |
| 6 | `POST /documents/<id>/workflow/` | `S.DocumentWorkflowView` | `status`, `document_id`, `zone_code`, `zone_name`, `status_code`, `status_display`, `suitability_code`, `suitability_display`, `internal_status`, `internal_display`, `open_issues`, `message`, `actions` | `status`, `error` — 400/403 | `static/js/app.js:2092-2114`; `storage/adapters/templates/storage/document_detail.html:804-819` |
| 7 | `POST /documents/<id>/internal-status/` | `S.DocumentInternalStatusView` | те же 13 ключей, что № 6 | `status`, `error` — 400/403 | `static/js/app.js:2092-2114` (URL из `actions[].url`), `document_detail.html:804-819` |
| 8 | `POST /documents/<id>/delete/` | `S.DocumentDeleteView` | `status`, `document_id` | `status`, `error` — 400/403 | `static/js/app.js:1465-1471` |
| 9 | `POST /folders/<id>/move/` | `S.FolderMoveView` | `status`, `folder_id`, `parent_id`, `section_id` | `status`, `error` — 400/403 | `static/js/app.js:2428-2443` |
| 10 | `POST /projects/<id>/folders/reorder/` | `S.FolderReorderView` | `status`, `updated` | `status`, `error` — 403 | `static/js/app.js:2588-2597` |
| 11 | `POST /projects/<id>/upload-ajax/` | `S.DocumentUploadAjaxView` | `status`, `version` + заголовок `X-Document-Id` | `error` — 400/403/404 | `static/js/app.js:501-510` |
| 12 | `GET /projects/<id>/folders/suggest/` | `S.FolderSuggestView` | `suggested_code`, `suggested_name` | HTML 403 | потребителя в JS нет: форма `_folder_create_form.html` заполняется сервером |
| 13 | `GET /palette/` | `S.PaletteSearchView` | `projects`, `documents`, `issues` | HTML/redirect (вход) | `static/js/palette.js:89-113` |
| 14 | `GET /projects/<id>/tasks/dashboard/api/` | `S.TaskDashboardApiView` | `summary`, `tasks_requiring_attention` | `error` — 403 | потребителя в `static/js/` нет; API для ГИП-Ассистента (см. docstring вьюхи) |
| 15 | `POST /documents/<id>/issues/create/` | `I.IssueCreateView` (AJAX) | `status`, `issue` (код 201) | `status`, `error` — 400/403 | `static/js/pdf_viewer.js:2681-2718` |
| 16 | `POST /issues/<id>/status/` | `I.IssueUpdateStatusView` (JSON) | `status` | `error` — 400/403 | `static/js/sync.js:216-231`; `issues/templates/issues/_card.html:134` |
| 17 | `POST /issues/<id>/answer/` | `I.IssueAnswerUpdateView` (AJAX) | `status`, `answer_text` | `error` — 403 | `static/js/pdf_viewer.js:2327-2343` (см. п. 3.3) |
| 18 | `POST /issues/<id>/delete/` | `I.IssueDeleteView` (AJAX) | `status` | `error` — 403 | `static/js/pdf_viewer.js:1291-1303` (см. п. 3.3) |
| 19 | `POST /notifications/<id>/read/` | `I.notification_mark_read` | `status`, `unread_count` | HTML 404 | `static/js/notifications.js:67-83` |
| 20 | `POST /issues/<id>/blocking/` | `I.IssueBlockingUpdateView` | `status` | `error` — 400 | потребителя в JS нет |

### 2.1. Вложенные структуры, которые читает фронт

- `actions[]` в ответах № 6/7: `code`, `label`, `icon`, `kind`, `url`
  (`app.js:2140-2148` собирает кнопки из `code`/`label`/`url`).
- `issue` в ответе № 15 — 24 ключа `_issue_payload()`:
  `id`, `page_number`, `x_ratio`, `y_ratio`, `x1_ratio`, `y1_ratio`,
  `x2_ratio`, `y2_ratio`, `status`, `status_label`, `is_blocking`,
  `description`, `author`, `assignee`, `version`, `department`,
  `project_organization`, `due_date`, `actual_fix_date`, `revision`,
  `answer_text`, `crop_image_url`, `document_url`, `status_options`
  (`status_options[]` — `code`, `label`).
- Паттерн `projects[]` в № 13: `title`, `url`; `documents[]` и `issues[]`:
  `title`, `meta`, `url` (`palette.js:101-141`).
- № 14: `summary` — `total`, `overdue`, `on_hold`, `awaiting_review`;
  `tasks_requiring_attention[]` — `id`, `title`, `reason`, `reason_label`,
  `status`, `status_label`, `assignee`, `due_date`, `is_overdue`,
  `overdue_days`, `url`.

## 3. Закреплено контрактными тестами

Файл: `storage/tests/test_json_contracts.py` — 31 тест, **17 из 20**
эндпоинтов (все, что читает фронт): № 1–11, 13, 15–19. Для каждого проверяются
точный набор ключей верхнего уровня и типы значений успешного ответа.

Формат ошибки закреплён негативным тестом не везде. **Есть** — № 1, 2, 4–9,
11, 15–18 (13 эндпоинтов). **Нет** — № 3 (`share link create`), № 10 (`reorder`
папок), № 19 (`notifications/read`): у этих трёх тест проверяет только конверт
успеха; у № 13 (`palette`) JSON-ветки ошибки нет вовсе, тест фиксирует только
конверт успеха. Вне тестового покрытия: № 12 и 20 (нет потребителя в JS), № 14
(внешний потребитель — ГИП-Ассистент; контракт описан таблицей).

## 4. Найденные расхождения

Решение по каждому пункту — за Координатором; код на шаге ТД-2 не менялся.

### 4.1. `upload-ajax`: фронт читает `data.document_id`, которого нет в JSON

`static/js/app.js:510`:

```js
lastDocumentId = response.headers.get('X-Document-Id') || data.document_id;
```

Успешный ответ содержит только `status` и `version`; идентификатор документа
передаётся заголовком `X-Document-Id`. Запасной ключ `data.document_id`
**отсутствует** — если заголовок потеряется (прокси, CORS-экспозиция), переход
на карточку документа молча не сработает. Сторона: JS ожидает ключ, которого
нет в ответе. Варианты: (а) добавить `document_id` в JSON-ответ (правка кода —
вне объёма ТД-2, кандидат в ТД-5); (б) убрать мёртвый fallback в JS (ТД-3).

### 4.2. Единого конверта ошибок нет: три разных формата

- `{status: "error", error: "<текст>"}` — № 4–10, 15;
- `{error: "<текст>"}` — № 3, 11, 16–18, 20;
- `{ok: false, errors: {...}}` — № 1, 2 (форма/поля, как у DRF);
- JSON-ветки ошибки нет — № 13 (redirect на вход), № 19 (HTML 404), см. §4.5.

Фронт учитывает это вручную (`data.error` в `app.js`/`pdf_viewer.js`,
`payload.errors` в `feedback.js`). Это не рассинхрон «ключ есть/нет», а
неоднородность формата: тесты её фиксируют как факт, унификация —
за шагом ТД-5 (там же решается, нужен ли единый конверт и миграция трёх
потребителей).

### 4.3. `issue_answer`/`issue_delete`: потребитель привязан к отсутствующему якорю

`pdf_viewer.js:1291,2327` строит URL из `details.dataset.deleteUrlTemplate` /
`answerUrlTemplate`, где `details = document.getElementById('issueDetails')`.
В `storage/adapters/templates/storage/document_detail.html` элемента с
`id="issueDetails"` нет (это уже зафиксировано в `docs/ISSUE_PIN_HIGHLIGHT_PLAN.md`),
поэтому ветки «Ответить»/«Удалить» из контекстного меню PDF-просмотрщика
не исполняются. Контракт ответов закреплён тестами (ключи верные), но
потребитель сейчас неактивен. Решение (чинить шаблон или удалить мёртвую
ветку) — за Координатором; на ТД-2 не влияет.

### 4.4. Эндпоинты без потребителя в `static/js/`

№ 12 (`folders/suggest`) — заполняется серверным рендером формы; № 14
(`tasks/dashboard/api`) — API для ГИП-Ассистента; № 20 (`issues/blocking`) —
вызовов в JS/шаблонах нет. Контракты описаны, но тестами не закреплены:
менять их «вслепую» нельзя, пока не определён потребитель.

### 4.5. Ошибки без JSON у эндпоинтов, которые читает фронт

№ 13 (`palette`) при неаутентифицированном запросе отдаёт redirect на вход,
№ 19 (`notifications/read`) при чужом id — HTML 404. Фронт вызывает их только
из авторизованных страниц, поэтому регрессии нет; если появится внешний
потребитель — потребуется JSON-конверт ошибки (кандидат в ТД-5).
