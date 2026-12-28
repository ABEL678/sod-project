# Tasks

## 1. Подготовка и OpenSpec

- [x] 1.1 Создать change `agent-graph-builder-guidance` (proposal, delta-спека `agent-graph-builder-guidance`, design, tasks) и получить `openspec validate agent-graph-builder-guidance --strict` без ошибок.

## 2. Подсказки в интерфейсе СОД

- [x] 2.1 В `agent_builder/templates/agent_builder/graphs.html` и `_graphs_create.html` добавить блок «Какой вариант выбрать?», ссылку «Как собрать граф: пошаговая инструкция» на `/help/ai-agents/` и подсказку для шаблонов `institute:<код>`; проверить тестами `agent_builder.tests.test_graphs_pages`.
- [x] 2.2 В `agent_builder/templates/agent_builder/editor.html` добавить аккордеон «Шпаргалка: режимы и комбинации» (таблица режимов, таблица комбинаций, схема выбора) и подсказки палитры/режима; проверить тестами `agent_builder.tests.test_editor_page`.
- [x] 2.3 Расширить `static/js/agent_builder_editor_hints.js`: подсказки/плейсхолдеры полей `prompt`, `tools`, `max_steps`, `handoffs`, `tool_name`, `rule`, `message`, `operation`, пояснения узлов палитры и ошибок `missing_guardrail`, `tool_not_allowed`, `invalid_handoff`, `no_matching_edge`, `unbounded_cycle` без изменения API.
- [x] 2.4 Добавить `static/js/agent_builder_graphs_hints.js` для динамической подсказки выбранного шаблона должности и подключить его в `_graphs_create.html` / `graphs.html`; проверить отсутствие ошибок JS и адаптивность 360–1440 px.

## 3. Справка СОД

- [x] 3.1 Обновить `docs/help/ai-agents.md`: раздел 4 «Конструктор графов» — два способа создания, таблица режимов, таблица комбинаций, схема выбора, поля, ограничения, 4–5 примеров «собери и запусти»; обновить `updated` и FAQ; проверить тестами `help`.

## 4. Проверка и сдача

- [x] 4.1 Выполнить `python manage.py check`, затронутые тесты (`agent_builder`, `help`) с `--parallel 4`, `git diff --check`; убедиться, что React-пакет не изменялся.
- [x] 4.2 Подготовить отчёт (изменённые файлы, что объяснено, где видно, проверки, ограничения); коммит/пуш — только после отдельного подтверждения владельца.

## 5. Лендинг (отдельный docs-коммит, без OpenSpec)

- [x] 5.1 Создать `docs/kak-sobrat-graf-agenta_2026-12-28.html` (+ PDF) с двумя способами, таблицами режимов и комбинаций, схемой выбора, 4–5 примерами, ограничениями/ошибками, inline SVG-решалкой и 4 мини-диаграммами; проверить alt/aria и мобильную вёрстку.
- [x] 5.2 Подключить страницу в `index.html` (блок «ИИ-агенты», материалы, футер), `sitemap.xml`, оглавление руководства пользователя; пересобрать затронутые HTML/PDF и прогнать `check_links.py`, `check_faq_sync.py`, `check_no_js.py`, `git diff --check`.

