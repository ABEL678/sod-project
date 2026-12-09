# JSON_CONTRACTS.md — контракты JSON-ответов `storage` и `issues`

**Версия:** 1.1
**Дата:** 2026-12-09
**Шаг:** `refactor/json-errors` (баг upload-ajax + пилот единого конверта ошибок); предыдущая версия 1.0 — шаг ТД-2 (контрактные тесты JSON-ответов), ветка `test/json-contracts`
**Статус:** действует. Пилот перевёл на единый конверт ошибок шесть эндпоинтов (см. §5); остальные форматы не менялись — в бэклоге.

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
| 3 | `POST /documents/<id>/share/` | `S.DocumentShareLinkView` | `token`, `url`, `expires_at` | `error` — 403 | `static/js/app.js:1322-1408` |
| 4 | `POST /documents/<id>/share/revoke/` | `S.DocumentShareRevokeView` | `status` | `status`, `error` — 403 | `static/js/app.js:1422-1443` |
| 5 | `POST /documents/<id>/move/` | `S.DocumentMoveView` | `status`, `document_id`, `folder_id`, `section_id` | `status`, `error` — 400/403 | `static/js/app.js:940-950,1205-1206` |
| 6 | `POST /documents/<id>/workflow/` | `S.DocumentWorkflowView` | `status`, `document_id`, `zone_code`, `zone_name`, `status_code`, `status_display`, `suitability_code`, `suitability_display`, `internal_status`, `internal_display`, `open_issues`, `message`, `actions` | `status`, `error` — 400/403 | `static/js/app.js:2101-2123`; `storage/adapters/templates/storage/document_detail.html:770-809` |
| 7 | `POST /documents/<id>/internal-status/` | `S.DocumentInternalStatusView` | те же 13 ключей, что № 6 | `status`, `error` — 400/403 | `static/js/app.js:2101-2123` (URL из `actions[].url`), `document_detail.html:770-809` |
| 8 | `POST /documents/<id>/delete/` | `S.DocumentDeleteView` | `status`, `document_id` | `status`, `error` — 400/403 | `static/js/app.js:1474-1480` |
| 9 | `POST /folders/<id>/move/` | `S.FolderMoveView` | `status`, `folder_id`, `parent_id`, `section_id` | `status`, `error` — 400/403 | `static/js/app.js:2437-2452` |
| 10 | `POST /projects/<id>/folders/reorder/` | `S.FolderReorderView` | `status`, `updated` | `status`, `error` — 403 | `static/js/app.js:2597-2606` |
| 11 | `POST /projects/<id>/upload-ajax/` | `S.DocumentUploadAjaxView` | `status`, `version` + заголовок `X-Document-Id` | `error` — 400/403/404 | `static/js/app.js:510-519` |
| 12 | `GET /projects/<id>/folders/suggest/` | `S.FolderSuggestView` | `suggested_code`, `suggested_name` | HTML 403 | потребителя в JS нет: форма `_folder_create_form.html` заполняется сервером |
| 13 | `GET /palette/` | `S.PaletteSearchView` | `projects`, `documents`, `issues` | HTML/redirect (вход) | `static/js/palette.js:89-113` |
| 14 | `GET /projects/<id>/tasks/dashboard/api/` | `S.TaskDashboardApiView` | `summary`, `tasks_requiring_attention` | `error` — 403 | потребителя в `static/js/` нет; API для ГИП-Ассистента (см. docstring вьюхи) |
| 15 | `POST /documents/<id>/issues/create/` | `I.IssueCreateView` (AJAX) | `status`, `issue` (код 201) | `status`, `error` — 400/403 | `static/js/pdf_viewer.js:2681-2718` |
| 16 | `POST /issues/<id>/status/` | `I.IssueUpdateStatusView` (JSON) | `status` | `error` — 400/403 | `static/js/sync.js:216-231`; `issues/templates/issues/_card.html:134` |
| 17 | `POST /issues/<id>/answer/` | `I.IssueAnswerUpdateView` (AJAX) | `status`, `answer_text` | `error` — 403 | `static/js/pdf_viewer.js:2327-2343` (см. п. 3.3) |
| 18 | `POST /issues/<id>/delete/` | `I.IssueDeleteView` (AJAX) | `status` | `error` — 403 | `static/js/pdf_viewer.js:1291-1303` (см. п. 3.3) |
| 19 | `POST /notifications/<id>/read/` | `I.notification_mark_read` | `status`, `unread_count` | HTML 404 | `static/js/notifications.js:67-83` |
| 20 | `POST /issues/<id>/blocking/` | `I.IssueBlockingUpdateView` | `status` | `error` — 400 | потребителя в JS нет |

**Пометка версии 1.1:** у № 5–10 (пилотная группа шага `refactor/json-errors`)
ошибка теперь `status`, `error`, `code`; в колонке «Ошибка» таблицы оставлен
исторический состав ключей ТД-2, актуальный — §5.1. Остальные строки без
изменений.

### 2.1. Вложенные структуры, которые читает фронт

- `actions[]` в ответах № 6/7: `code`, `label`, `icon`, `kind`, `url`
  (`app.js:2149-2158` собирает кнопки из `code`/`label`/`url`).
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

Файл: `storage/tests/test_json_contracts.py` — 33 теста, **17 из 20**
эндпоинтов (все, что читает фронт): № 1–11, 13, 15–19. Для каждого проверяются
точный набор ключей верхнего уровня и типы значений успешного ответа.

Формат ошибки закреплён негативным тестом не везде. **Есть** — № 1, 2, 4–11,
15–18 (14 эндпоинтов). **Нет** — № 3 (`share link create`) и № 19
(`notifications/read`): у этих двух тест проверяет только конверт успеха;
у № 13 (`palette`) JSON-ветки ошибки нет вовсе, тест фиксирует только конверт
успеха. Вне тестового покрытия: № 12 и 20 (нет потребителя в JS), № 14
(внешний потребитель — ГИП-Ассистент; контракт описан таблицей).

**Пилотная группа (§5.1).** Шаг `refactor/json-errors` закрыл пробел по № 10:
у `FolderReorderContractTests` появился негативный тест (403 для viewer), а у
шести эндпоинтов пилота ожидания переведены на точный набор
`{'status', 'error', 'code'}` с проверкой значения `code`. Плюс один групповой
тест `ErrorEnvelopePilotTests.test_group_shares_same_error_envelope` дёргает все
шесть в ошибочном сценарии и сверяет одинаковый набор ключей, `status`,
множество кодов и непустой текст. Ни один существующий тест не удалён и не
ослаблен.

## 4. Найденные расхождения

Решение по каждому пункту — за Координатором. Пункт 4.1 закрыт шагом
`refactor/json-errors`; 4.2 закрыт для пилотной группы шести эндпоинтов
(§5.1), остальные форматы — в бэклоге; 4.3–4.5 без изменений.

### 4.1. `upload-ajax`: фронт читал `data.document_id`, которого нет в JSON — ЗАКРЫТО

Было (`static/js/app.js:510`):

```js
lastDocumentId = response.headers.get('X-Document-Id') || data.document_id;
```

Успешный ответ содержит только `status` и `version`; идентификатор документа
передаётся заголовком `X-Document-Id`. Запасной ключ `data.document_id`
**отсутствует** — если заголовок терялся (прокси, CORS-экспозиция), переход
на карточку документа молча не срабатывал. Сторона: JS ожидал ключ, которого
нет в ответе.

**Решение (шаг `refactor/json-errors`): вариант (б) — убрать мёртвый fallback
в JS, контракт ответа не менять** (он закреплён
`storage/tests/test_json_contracts.py::UploadContractTests`: тело
`{status, version}` + заголовок `X-Document-Id`). В `handleFiles(files, extra)`
id читается **только** из заголовка; если заголовка нет, файл попадает в
`errors` с текстом «Сервер не вернул идентификатор документа: <имя>» и перехода
на карточку не происходит. Ошибка видна через `setUploadStatus`, но только при
одиночной загрузке: при мультивыборе, если хотя бы один файл получил
`X-Document-Id`, страница сразу уходит на карточку (`app.js:529-535` после
`setUploadStatus` в `app.js:526-528`) и сообщение может остаться незамеченным.
Закреплено тестами `UploadAjaxHeaderContractTests` в
`storage/tests/test_td3_js_critical.py` (чтение только из заголовка, отсутствие
`data.document_id` в теле функции, ветка ошибки при пустом заголовке).

### 4.2. Единого конверта ошибок нет: три разных формата

- `{status: "error", error: "<текст>"}` — № 4–10, 15 (у № 5–10 с шага
  `refactor/json-errors` — `{status, error, code}`, см. §5.1);
- `{error: "<текст>"}` — № 3, 11, 14, 16–18, 20;
- `{ok: false, errors: {...}}` — № 1, 2 (форма/поля, как у DRF);
- JSON-ветки ошибки нет — № 13 (redirect на вход), № 19 (HTML 404), см. §4.5.

Фронт учитывает это вручную (`data.error` в `app.js`/`pdf_viewer.js`,
`payload.errors` в `feedback.js`). Это не рассинхрон «ключ есть/нет», а
неоднородность формата.

**Решение (шаг `refactor/json-errors`): минимальный единый конверт
`{status, error, code}` для пилотной группы — шесть эндпоинтов с текущим
форматом `{status, error}` (№ 5–10), HTTP-коды не меняются.** Выбран
минимальный вариант, а не вложенный `{error: {code, message}}`, потому что
фронт читает `data.error` как **строку** в пяти местах вне объёма пилота
(`static/js/app.js:949,1480,2116,2449` и
`storage/adapters/templates/storage/document_detail.html:792-798`): вложенная
форма сломала бы этих потребителей и потребовала бы правки шаблона.
Добавленный `code` даёт машинную дискриминацию без правок потребителей,
`status` сохраняется как в успешном конверте. Детали, таблица по всем 20
эндпоинтам и бэклог — §5.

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

**Граница пилота (№ 5–10).** JSON-конверт покрывает только ветви
`PermissionDenied`/`ValidationError`/`ValueError`: при `get_object_or_404`
пилотные вьюхи отдают **HTML 404**, а при анонимном/просроченном POST
`LoginRequiredMixin` — **302 на вход** (`storage/adapters/views/documents.py`).
Фронт вызывает `response.json()`, получает `SyntaxError` и показывает сырой
`Unexpected token '<'…` при DnD-перемещении (`app.js:960-962`), «Сеть
недоступна» — при workflow (`app.js:2125-2127`), общий текст — при
перемещении папки (`app.js:2456-2457`). Это известная граница шага
`refactor/json-errors`, не регресс (до шага поведение было таким же);
кандидат следующего шага — перехват `Http404` и ответ `{status, error, code}`
с кодом `not_found` (404), см. §5.2.

## 5. Форматы ошибок

Сводка по всем 20 эндпоинтам §2: текущая форма ошибки → целевая. Группировка
по формам, внутри группы перечислены номера и маршруты. Целевая форма
пилотной группы реализована в этом же шаге; остальные не тронуты.

| № §2 | Эндпоинты | Текущая форма (было) | Целевая форма | Статус |
|---|---|---|---|---|
| 5–10 | `POST /documents/<id>/move/`, `POST /documents/<id>/workflow/`, `POST /documents/<id>/internal-status/`, `POST /documents/<id>/delete/`, `POST /folders/<id>/move/`, `POST /projects/<id>/folders/reorder/` | `{status, error}` | `{status, error, code}` | **пилот, реализовано** |
| 4, 15 | `POST /documents/<id>/share/revoke/`, `POST /documents/<id>/issues/create/` | `{status, error}` | `{status, error, code}` | бэклог, не тронуто |
| 3, 11, 14, 16–18, 20 | `POST /documents/<id>/share/`, `POST /projects/<id>/upload-ajax/`, `GET /projects/<id>/tasks/dashboard/api/`, `POST /issues/<id>/status/`, `POST /issues/<id>/answer/`, `POST /issues/<id>/delete/`, `POST /issues/<id>/blocking/` | `{error}` | не определено (бэклог) | бэклог, не тронуто |
| 1, 2 | `POST /feedback/submit/`, `POST /feedback/<id>/status/` | `{ok: false, errors: {...}}` | не определено (бэклог) | бэклог, не тронуто |
| 12, 13, 19 | `GET /projects/<id>/folders/suggest/` (HTML 403), `GET /palette/` (redirect), `POST /notifications/<id>/read/` (HTML 404) | HTML/redirect | не определено (бэклог) | бэклог, не тронуто |

### 5.1. Пилотная группа: `{status, error, code}`

Шесть эндпоинтов, реализация — `storage/adapters/views/documents.py`
(приватный хелпер `_json_error(message, code, status)`). HTTP-коды **не
менялись**: 403 — `PermissionDenied`, 400 — `django.core.exceptions.ValidationError`
и `ValueError` (включая входную проверку «Неверное основание (РВИ)» в
`DocumentWorkflowView`). Бизнес-логика и доменные сервисы не менялись —
переведены только ветви ответа вьюх.

Пример тела ошибки:

```json
{"status": "error", "error": "Папка не найдена.", "code": "invalid_request"}
```

Коды (`code`) и их источники:

| `code` | HTTP | Источник ветви |
|---|---|---|
| `permission_denied` | 403 | `django.core.exceptions.PermissionDenied` |
| `validation_error` | 400 | `django.core.exceptions.ValidationError` |
| `invalid_request` | 400 | `ValueError` и входные проверки вьюхи |

`error` — человекочитаемая непустая строка (её и только её читают
существующие потребители: `static/js/app.js:949,1480,2116,2449`,
`storage/adapters/templates/storage/document_detail.html:792-798`).
`status` сохраняется как в конверте успеха, чтобы не менять разбор на фронте.

### 5.2. Бэклог (в этом шаге не тронуто)

- `{error}` (№ 3, 11, 14, 16–18, 20) — перевод на единый конверт требует
  решения по потребителям `pdf_viewer.js`/`app.js` и внешнему API
  ГИП-Ассистента (№ 14);
- `{ok: false, errors: {...}}` (№ 1, 2) — форма «как у DRF», поле-ориентированная;
  её разбирает `static/js/feedback.js:139-185,243-272`, унификация не начата;
- HTML/redirect без JSON-ошибки (№ 12, 13, 19) — потребителя в JS нет,
  формат не определён;
- **граница пилота (№ 5–10):** на части путей вместо JSON-конверта —
  HTML 404 (`get_object_or_404`) и 302 на вход (`LoginRequiredMixin`),
  из-за чего фронт показывает `Unexpected token '<'…` / «Сеть недоступна»
  (`app.js:960-962,2125-2127,2456-2457`); не регресс шага, детали — §4.5,
  перевод на `_json_error` — следующий шаг;
- № 4 (`share/revoke`) и № 15 (`issues/create`) остаются `{status, error}`:
  они той же формы, что пилот, но в объём пилота не входили — кандидаты
  следующего шага (перевод — механическая замена на `_json_error`).

