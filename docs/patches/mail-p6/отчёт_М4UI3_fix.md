# Отчёт М-4-UI-3-fix — панель массовых операций и sticky-слой шапки/таблицы

**Ветка:** `p2`.
**База задания:** `HEAD origin/p2` на момент старта — `b56e02e`.
**Коммит:** `60280a7` — `mail: М-4-UI-3-fix — показ панели массовых операций (диагностика mail_bulk.js) и корректный sticky-слой шапки/таблицы`.
**Push:** `origin/p2` — `b56e02e..60280a7`.
**Дата:** 06.12.2026.
**Статус:** выполнено. `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes. Тесты дописаны, но **не запускались** (прямой запрет задания: ни полный сьют, ни `manage.py test mail`, ни отдельные модули).

Модели и миграции не менялись. Скриншоты проверки — в `docs/patches/mail-p6/М4UI3_fix_снимки/` (неотслеживаемые).

---

## 1. Симптом 1 — панель не появляется при выделении чекбоксов

### 1.1. Итог диагностики (коротко)

В `p2`/HEAD **тег подключения `mail_bulk.js` не потерян**: он есть и в
`inbox.html`, и в `queue.html`, базовый шаблон `storage/base.html`
рендерит блок `extra_js`, а собранная страница отдаёт запрос
`/static/js/mail_bulk.js?...` (проверено рендером вьюх, живым сервером
`127.0.0.1:8000` и headless Chrome — `window.__mailBulkReady === true`).
Наблюдение «в Network нет запроса `mail_bulk`» воспроизводится не на
текущем коде, а на **устаревшей сборке стенда/прода**:

- `https://stream-cad.ru/static/js/mail_bulk.js` → **404**;
- прод-`redesign.css` → 200, `Content-Length: 28836`,
  `Last-Modified: 06 Nov 2026`, в нём **нет** ни `.mail-bulk-panel`, ни
  `.mail-sticky-head`, ни `.mail-field--q`;
- прод-логин пиновал `redesign.css?v=20261107-s6-search`
  (в p2 уже `?v=20261206-m4ui3-fix`).

То есть collectstatic/шаблоны не доехали до того каталога, который
раздаёт прод, и Ctrl+F5 не мог помочь: браузер получал старую страницу
без тега либо старый CSS без правил панели.

Вторая, уже локальная причина «панель не появляется»: в очереди
**896 строк**, а панель в разметке стоит **после таблицы**, в потоке.
Она включалась (`hidden` снимался), но оказывалась в десятках тысяч
пикселей ниже места клика — визуально «не появлялась». Это исправлено:
панель стала `position: sticky; bottom: 12px`.

Ниже — диагностика по пунктам задания.

### 1.2. Пункт 1. Подключение на queue.html и inbox.html

| Шаблон | Было (HEAD `b56e02e`) | Стало (`60280a7`) |
|---|---|---|
| `mail/templates/mail/inbox.html` | `{% block extra_js %}` → `<script src="{% static 'js/mail_bulk.js' %}?v=20261206-m4ui3" defer>` | тег в `{% block content %}` (в конце), `?v=20261206-m4ui3-fix` |
| `mail/templates/mail/queue.html` | то же | то же |
| `storage/adapters/templates/storage/base.html` | `{% block extra_js %}{% endblock %}` в конце `<body>` — блок есть | не менялся по смыслу (только версия CSS) |

Тег был на **обеих** страницах; «только на реестре» — не наш случай.
Тем не менее подключение перенесено из `extra_js` в `content`: так оно
не зависит от того, отрендерил ли базовый шаблон блок `extra_js`
(именно этот класс отказа — «блок не рендерится» — и проверялся).
В `content` тег стоит после разметки таблицы/формы, скрипт `defer`,
поэтому порядок выполнения не меняется.

### 1.3. Пункт 2. Совпадение data-атрибутов

Сверены селекторы `static/js/mail_bulk.js` и фактическая разметка
обоих шаблонов:

| Что ищет JS | Реестр (`inbox.html` + `_inbox_table.html`) | Очередь (`queue.html`) |
|---|---|---|
| форма | `data-role="mail-bulk-form"` (id `mailBulkForm`) | `data-role="mail-bulk-form"` (id `mailQueueBulkForm`) |
| чекбоксы строк | `input[data-role="mail-row-check"]`, `name="ids"` | то же |
| «выделить всё» | `[data-role="mail-select-all"]` | то же |
| панель | `[data-role="mail-bulk-panel"]`, изначально `hidden` | то же |
| счётчик | `[data-role="mail-bulk-count"]` | то же |

**Про id формы:** JS **не хардкодил** ни `mailBulkForm`, ни
`mailQueueBulkForm` — он и раньше искал панель/счётчик/чекбоксы по
`data-role` на документе. Разные id (`mailBulkForm` / `mailQueueBulkForm`)
поэтому панель в очереди не ломали. Чтобы это не сломалось в будущем,
теперь **все** элементы ищутся внутри формы `[data-role="mail-bulk-form"]`
(скоуп), а id формы в скрипте не встречаются вообще; на обеих формах
есть `data-role="mail-bulk-form"`. Это и есть требуемый «починить через
data-атрибуты, не через два id в скрипте».

### 1.4. Пункт 3. Ошибки выполнения JS

- Синтаксис: `node --check static/js/mail_bulk.js` → 0.
- Обращения к `null`: панель/счётчик/«выделить всё» проверяются на
  существование (`if (panel)`, `if (counter)`, `if (master)`); при
  отсутствии формы `root()` откатывается на `document`.
- Порядок подключения: `defer`, тег стоит после разметки; инициализация
  идёт на `DOMContentLoaded` (если документ ещё грузится) либо сразу.
- В headless Chrome на обеих страницах и обеих ширинах:
  `window.__mailBulkReady === true`, ошибок выполнения нет; клик по
  чекбоксу → `hidden` снимается, счётчик `1`, «выделить всё» —
  `indeterminate`; повторный клик → `hidden` возвращается, счётчик `0`.

### 1.5. Пункт 4. Версия подключения

Было `?v=20261206-m4ui3` (не без версии — уже хорошо). Так как
`mail_bulk.js` и `redesign.css` в этом шаге изменены, версия поднята:
`?v=20261206-m4ui3-fix` — и для скрипта (оба шаблона), и для CSS
(`base.html`, `login.html`). Это сбрасывает кэш после collectstatic.

### 1.6. Пункт 5. Панель изначально скрыта

В обоих шаблонах: `<div class="mail-bulk-panel" data-role="mail-bulk-panel" hidden>`
и CSS `.mail-bulk-panel[hidden] { display: none !important; }`.
Показывает её **только** JS (`panel.hidden = count === 0`), а не наоборот.
Добавлен `aria-live="polite"` на счётчик.

### 1.7. Что изменено по симптому 1

- `static/js/mail_bulk.js`: скоуп по `[data-role="mail-bulk-form"]`;
  поиск панели/счётчика/«выделить всё» внутри формы; сброс по
  `htmx:afterSwap` (`#mail-list`/`[data-role="mail-list"]`); флаг
  `window.__mailBulkReady` для диагностики; id форм не упоминаются.
- `mail/templates/mail/inbox.html`, `queue.html`: тег скрипта перенесён
  в `content`, версия `?v=20261206-m4ui3-fix`; `aria-live` на счётчике.
- `static/css/redesign.css`: панель — `position: sticky; bottom: 12px;
  z-index: var(--z-mail-bulk-panel)`; фон непрозрачный, чтобы строки не
  просвечивали.

---

## 2. Симптом 2 — sticky-слой шапки/таблицы

### 2.1. Диагностика слоёв

Найдены sticky-элементы:

| Элемент | `position` | `top` | `z-index` | Где |
|---|---|---|---|---|
| шапка сайта `.topbar` | sticky | `0` | 1045 | все страницы |
| зона фильтров `.mail-sticky-head` | sticky | `var(--topbar-h)` = 56px | 1040 | реестр |
| `thead` таблицы очереди | **static** (было) | — | auto | очередь |
| панель `.mail-bulk-panel` | static (было) | — | auto | реестр/очередь |

Замеры **до** фикса (headless Chrome, 1280×800, прокрутка 900px):

- реестр: `.topbar` — `0..56`, z 1045; `.mail-sticky-head` после
  прокрутки — `top: 56`, z 1040 — наложения нет, зона стоит ровно под
  шапкой;
- очередь: `thead` — `position: static`, после прокрутки
  `top: -656.2` — **шапка таблицы уехала под хедер и исчезла**;
  у `.table-responsive` (`overflow-x: auto`) нет своего sticky-контекста
  для вьюпорта, поэтому даже добавленный `position: sticky` на `th` без
  снятия `overflow` «прилипал» бы к контейнеру, а не к экрану.

То есть конфликт был не в `z-index` шапки, а в том, что **шапка
таблицы очереди не была липкой вообще** и уходила под хедер; плюс не
было единой шкалы слоёв для новых sticky-элементов (панель, thead).

### 2.2. Что изменено по симптому 2

`static/css/redesign.css`:

- введена шкала слоёв в `:root`:
  `--z-topbar: 1045`, `--z-mail-sticky-head: 1040`,
  `--z-mail-bulk-panel: 1035`, `--z-mail-thead: 1030`;
- `.topbar` и `.mail-sticky-head` переведены на эти переменные
  (значения прежние);
- `[data-role="mail-queue-table"] thead th` на десктопе **≥1280px**:
  `position: sticky; top: var(--topbar-h); z-index: var(--z-mail-thead);
  background: var(--c-bg-surface)`; у `.table-responsive` на этой ширине
  `overflow: visible`, иначе sticky не работает относительно вьюпорта;
- панель массовых действий: `sticky; bottom: 12px;
  z-index: var(--z-mail-bulk-panel)` — видна поверх строк таблицы, но
  **ниже** зоны фильтров и шапки;
- в реестре отдельный sticky-thead не добавлялся: верх таблицы уже
  закрыт `.mail-sticky-head` (иначе thead бесполезно прятался бы под
  ним);
- на мобильном (`<1280px`) очередь сохраняет горизонтальную прокрутку
  `.table-responsive`; sticky-thead там сознательно не включается.

### 2.3. Замеры после фикса (headless Chrome)

| Экран / ширина | `.topbar` | sticky-зона | `thead` после прокрутки | панель после выделения |
|---|---|---|---|---|
| Реестр 1280 | `0..56`, z 1045 | `top: 56`, z 1040 | не липкий (закрыт зоной фильтров) | `739..788`, z 1035 |
| Реестр 390 | `0..56`, z 1045 | `top: 56`, z 1040, высота 570.8 | не липкий | `686.3..788`, z 1035 |
| Очередь 1280 | `0..56`, z 1045 | нет | `top: 56`, z 1030 | `739..788`, z 1035 |
| Очередь 390 | `0..56`, z 1045 | нет | `static` (гориз. прокрутка) | `649.3..788`, z 1035 |

Проверено: `stickyHead.top >= topbar.bottom` и `thead.top >=
topbar.bottom` (56 ≥ 56), т.е. ни один sticky-элемент не перекрывает
шапку; z-порядок 1045 > 1040 > 1035 > 1030. Панель при выделении
появляется сразу в нижней части вьюпорта («Выбрано: 1», кнопки), при
снятии последнего чекбокса — скрывается (`hidden`, `display: none`).
Скриншоты: `М4UI3_fix_снимки/реестр-1280-выделено.png`,
`реестр-390-выделено.png`, `очередь-1280-выделено.png`,
`очередь-390-выделено.png`, `очередь-1280-прокрутка-thead.png`,
`реестр-390-прокрутка.png`.

---

## 3. Тесты (дописаны, не запускались)

`mail/tests/test_m4ui3_bulk.py`, новый класс `BulkPanelWiringTests`:

- `test_mail_bulk_script_is_connected_on_both_pages` — на `/mail/` и
  `/mail/queue/` ровно один тег `js/mail_bulk.js` с
  `?v=20261206-m4ui3-fix` и `defer`;
- `test_script_tag_is_not_tied_to_extra_js_block` — в обоих шаблонах тег
  есть, `{% block extra_js %}` для него не используется;
- `test_both_forms_have_data_role_instead_of_hardcoded_id` — у форм
  реестра и очереди разные id, но общий
  `data-role="mail-bulk-form"`;
- `test_panel_is_initially_hidden` — панель в разметке идёт с `hidden`;
- `test_js_scopes_by_data_role_and_exposes_ready_flag` — JS ищет форму/
  панель/счётчик/«выделить всё» по `data-role`, не содержит id форм,
  выставляет `__mailBulkReady`;
- `test_css_layer_tokens_are_ordered` — 1045 > 1040 > 1035 > 1030;
- `test_bulk_panel_is_sticky_at_viewport_bottom` — `position: sticky;
  bottom: 12px; z-index: var(--z-mail-bulk-panel)`;
- `test_queue_thead_sticks_under_topbar` — `thead` очереди: sticky,
  `top: var(--topbar-h)`, `z-index: var(--z-mail-thead)`;
- `test_sticky_filter_head_uses_topbar_offset` — `.mail-sticky-head`:
  `top: var(--topbar-h)`, `z-index: var(--z-mail-sticky-head)`.

Обновлён существующий `mail/tests/test_m4ui2afix2.py::test_css_version_bumped`
под новую версию CSS (`...-m4ui3-fix`).

---

## 4. Валидация

```
python manage.py check
System check identified no issues (0 silenced).

python manage.py makemigrations --check --dry-run
No changes detected

node --check static/js/mail_bulk.js          # 0
python -m py_compile mail/tests/test_m4ui3_bulk.py mail/tests/test_m4ui2afix2.py  # 0
```

Тесты **не запускались** — ни полный сьют, ни `manage.py test mail`, ни
отдельные модули (прямой запрет задания).

Ручная/браузерная проверка: headless Chrome (CDP) по живому серверу
`127.0.0.1:8000` с временной сессией `abel` (сессия удалена после
проверки): `/mail/` и `/mail/queue/`, ширины 1280×800 и 390×800,
выделение/снятие первого чекбокса, прокрутка 1200px, замеры
`getBoundingClientRect`/`getComputedStyle` (таблица в §2.3).

---

## 5. Файлы коммита

- `static/js/mail_bulk.js` — скоуп по `data-role`, `__mailBulkReady`,
  сброс после HTMX-свопа;
- `mail/templates/mail/inbox.html`, `mail/templates/mail/queue.html` —
  тег `mail_bulk.js` в `content` (не в `extra_js`), версия
  `?v=20261206-m4ui3-fix`, `aria-live`;
- `static/css/redesign.css` — шкала `--z-*`, sticky-панель, sticky-thead
  очереди на десктопе;
- `storage/adapters/templates/storage/base.html`,
  `storage/adapters/templates/registration/login.html` — версия
  `redesign.css?v=20261206-m4ui3-fix`;
- `mail/tests/test_m4ui3_bulk.py` — 9 тестов `BulkPanelWiringTests`;
- `mail/tests/test_m4ui2afix2.py` — версия CSS в существующем тесте;
- `docs/PROGRESS.md` — запись журнала.

---

## 6. Замечания и риски

1. **Прод не обновлён.** Проверка `https://stream-cad.ru`:
   `static/js/mail_bulk.js` → 404, `redesign.css` → 200, 28 836 байт,
   `Last-Modified: 06 Nov 2026`, без правил панели/sticky-зоны; логин
   пиновал `?v=20261107-s6-search`. Пока владелец не выкатит `p2`
   (шаблоны + `collectstatic` + перезапуск воркеров), на проде панели
   не будет — это деплой, а не шаблон. Локальный стенд
   (`DEBUG=True`, `127.0.0.1:8000`) отдаёт актуальные шаблоны/статику,
   проверено.
2. **Длинная очередь.** В очереди 896 писем без пагинации — страница
   тяжёлая (≈1.5 МБ HTML). Sticky-панель решает видимость действий, но
   пагинацию очереди стоит вынести в отдельный шаг (в это задание не
   входит).
3. **Мобильный thead очереди** не липкий: `.table-responsive` с
   горизонтальной прокруткой не даёт sticky относительно вьюпорта;
   сознательный выбор в пользу горизонтальной прокрутки. На десктопе
   ≥1280px thead липнет ровно под шапкой.
4. **Реестр.** Отдельный sticky-thead не добавлялся: верх таблицы уже
   закрыт `.mail-sticky-head`; панель массовых действий липнет к низу.
5. **Кэш.** Версии CSS и JS подняты (`...-m4ui3-fix`), после
   `collectstatic` жёсткое обновление не требуется; при следующей правке
   `mail_bulk.js` версию нужно поднимать ещё раз.
