"""Контрактные тесты критичного клиентского JS (шаг ТД-3).

Покрываются ``static/js/pdf_viewer.js`` (масштаб/страница/поворот),
``static/js/sync.js`` (смена статуса, комментарий, навигация к замечанию)
и ``static/js/sw.js`` + ``static/js/sw-bypass-list.js`` (service worker).

Механизма исполнения JS в проекте нет: только stdlib + Django, Node и
сборщиков не добавляем. Поэтому, как и в существующих проверках клиента
(``test_sprint8.py``, ``test_w2_dnd.py``, ``test_sprint7.py``,
``test_w2_mobile_kebab.py``, ``test_json_contracts.py``), здесь проверяются
не дословные строки, а извлекаемые из исходника инварианты:

* данные — bypass-список service worker читается как список строк и
  сверяется с генератором ``scripts/build_design_tokens.py`` (тот же
  источник — корневой URLConf);
* арифметика — лестница масштаба, её границы clamp, шаг зума, формула
  вписывания, нормирование поворота и монотонность шага извлекаются из
  исходника и проверяются как числа;
* договорённости между файлами — имена CSS-переменных статусов, набор
  открытых статусов, событие ``issue:status-changed``, опциональные хуки
  ``updateIssueCounters``/``statusGroup``/``openIssueCard``/``showIssueList``
  сверяются с их фактическими определениями в Python/шаблоне, а ID,
  которые ``sync.js`` ищет в DOM, — с разметкой шаблонов;
* ветки исходника — guard метода и origin в ``fetch``, удаление старых
  кэшей на ``activate``, guard ``!pdfDocument`` и фолбэк числа страниц
  извлекаются как ветвления и проверяются на наличие, порядок и условие;
* серверная сторона — где инвариант проверяется запросом (``/sw.js``,
  приём JSON-тела смены статуса, редирект комментария), предпочтён запрос.

Известные расхождения клиента с сервером/шаблонами закрыты шагом
``fix/js-hygiene``: ``sync.js`` считает ``DISCUSSION`` открытым и умеет
плашку ``#publicationBlockedBanner``, а сама плашка есть в шаблоне.
Тесты плашки и её механизма известных расхождений
(``KNOWN_OPEN_STATUS_DIVERGENCES``/``KNOWN_MISSING_DOM_IDS``) вынесены в
``storage/tests/test_td3_publication_banner.py`` (разбиение по лимиту
800 строк, решение владельца Д1); общие хелперы чтения исходника —
``storage/tests/js_source_helpers.py``. Ни один тест не удалён и не
ослаблен.

Плашка публикации: видимость учитывает активное переопределение ГИПа
(``sync.js`` читает ``data-outcome-override`` из шаблона; при override
итог B — плашка не раскрывается ни при каком числе открытых блокирующих),
словоформы счётчика согласованы с серверным ``ru_plural`` (числа
1/2/5/11/12/14/21 закреплены в файле плашки).

Контрактные ассерты самих JSON-ответов не дублируются: их держит
``storage/tests/test_json_contracts.py`` (ТД-2), здесь используются только
его фикстуры.

Без браузера не проверяемы (остаток, зафиксирован в отчёте шага): DOM/canvas
рендеринг, ``IntersectionObserver``, мини-карта, сравнение версий, drag
слайдера, ``devicePixelRatio``-масштабирование, фактическое исполнение
lifecycle service worker (установка, активация, перехват запросов),
реальные fetch-запросы и офлайн-кэш.
"""

import re

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from issues.models import Issue
from storage.tests.test_json_contracts import JsonContractTestBase
from storage.tests.js_source_helpers import (
    APP_JS,
    DOCUMENT_DETAIL_HTML,
    PDF_VIEWER_JS,
    SW_BYPASS_JS,
    SW_JS,
    SYNC_JS,
    TOKENS_CSS,
    app_urlconf_heads,
    array_body,
    function_body,
    load_sw_generator,
    number_items,
    parse_bypass_file,
    read_text,
    real_route_heads,
    root_urlconf_heads,
    string_items,
)

# 9 префиксов mail/adapters/urls.py: алиасы под-путей приложения под
# include('/mail/'). В корневом URLConf их нет, запросы перекрываются
# '/mail/' (sw.js сравнивает pathname.startsWith(prefix)).
MAIL_ALIAS_PREFIXES = frozenset({
    '/bulk/',
    '/fetch/',
    '/import/',
    '/mailboxes/',
    '/my-tasks/',
    '/objects/',
    '/outgoing/',
    '/queue/',
    '/tasks/',
})


class ServiceWorkerBypassListTests(SimpleTestCase):
    """``sw-bypass-list.js`` — чистые данные: список префиксов network-only."""

    def setUp(self):
        self.source = read_text(SW_BYPASS_JS)
        self.prefixes = parse_bypass_file(self.source)

    def test_bypass_list_is_well_formed_data(self):
        self.assertTrue(self.prefixes)
        self.assertEqual(
            len(self.prefixes), len(set(self.prefixes)),
            msg='в bypass-списке есть дубли',
        )
        self.assertEqual(self.prefixes, sorted(self.prefixes))
        for prefix in self.prefixes:
            self.assertRegex(prefix, r'^/[A-Za-z0-9_-]+/$')

    def test_bypass_list_covers_critical_prefixes(self):
        critical = {
            '/api/',
            '/documents/',
            '/download/',
            '/folders/',
            '/issues/',
            '/media/',
            '/my-issues/',
            '/notifications/',
            '/offline/',
            '/palette/',
            '/projects/',
            '/sections/',
        }
        self.assertLessEqual(critical, set(self.prefixes))

    def test_bypass_list_covers_urlconf_without_gaps(self):
        """Артефакт равен набору префиксов фактических маршрутов URLConf.

        Ожидание собирается из ``sod_core/urls.py`` и URLConf включённых
        приложений (``real_route_heads``), а не из вывода генератора:
        сравнение с файлом того же генератора не сверяет фактические
        маршруты, поэтому согласованный дрейф «генератор ↔ артефакт» и
        семантическая ошибка генератора остались бы незамеченными. Девять
        префиксов ``mail`` — алиасы под-путей ``mail/adapters/urls.py``:
        в корневом URLConf их нет, при включении под ``include('/mail/')``
        запросы перекрываются ``/mail/`` (``sw.js`` сравнивает
        ``pathname.startsWith(prefix)``), поэтому функционально они
        безвредны и в корневом списке не значатся. CI-проверка дрейфа
        (``scripts/build_design_tokens.py --check``,
        ``.github/workflows/design-tokens.yml``) держит равенство файлов;
        здесь инвариант проверяется со стороны клиента и URLConf.

        Решение владельца Д3 (шаг ``fix/js-hygiene``): контракт строгий —
        артефакт обязан содержать все первые сегменты URLConf приложений,
        включая девять алиасов ``mail``. Список не «чистится» семантически:
        алиасы перекрываются ``/mail/``, но их наличие в артефакте
        обязательно. Удаление алиаса или правка правила — осознанное
        решение владельца с одновременной правкой этого теста, а не
        случайное падение; запись в ``KNOWN_*`` такой дрейф не маскирует.
        """
        self.assertEqual(set(self.prefixes), real_route_heads())

    def test_sw_bypass_generator_renders_without_errors(self):
        """Генератор артефакта исполняется; его вывод — не эталон списка.

        Отдельная проверка нужна, чтобы ошибка генератора
        (``scripts/build_design_tokens.py``) валила тесты, а не только
        CI-шаг ``--check``: основной тест сверяет файл с фактическими
        маршрутами URLConf и от вывода генератора не зависит.
        """
        rendered = load_sw_generator().render_sw_bypass()
        self.assertTrue(parse_bypass_file(rendered))

    def test_mail_alias_prefixes_are_covered_by_app_root(self):
        """Алиасы mail — под-пути приложения, а не корневые маршруты.

        Решение владельца Д3: все девять алиасов ``MAIL_ALIAS_PREFIXES``
        обязательны в артефакте; удаление любого валит тест осознанно.
        """
        mail_heads = app_urlconf_heads('mail.adapters.urls')
        root_heads = root_urlconf_heads()
        self.assertIn('/mail/', self.prefixes)
        self.assertLessEqual(mail_heads, set(self.prefixes))
        self.assertLessEqual(MAIL_ALIAS_PREFIXES, mail_heads)
        self.assertLessEqual(mail_heads, real_route_heads())
        for alias in MAIL_ALIAS_PREFIXES:
            self.assertNotIn(
                alias, root_heads,
                msg='алиас {0} объявлен корневым маршрутом'.format(alias),
            )

    def test_sw_imports_shared_list_instead_of_own_copy(self):
        sw = read_text(SW_JS)
        self.assertIn(
            "importScripts('/static/js/sw-bypass-list.js')", sw,
        )
        self.assertIn('self.SOD_SW_BYPASS ||', sw)
        self.assertRegex(sw, r'const BYPASS_PREFIXES = self\.SOD_SW_BYPASS')

        fallback_match = re.search(
            r'self\.SOD_SW_BYPASS \|\| \[([^\]]*)\]', sw, re.S,
        )
        self.assertIsNotNone(fallback_match)
        fallback = string_items(fallback_match.group(1))
        self.assertTrue(fallback)
        # Фолбэк включается только при сбое importScripts; его префиксы
        # обязаны быть подмножеством сгенерированного списка. Исключение —
        # '/admin/': генератор намеренно не берёт админку из URLConf.
        self.assertLessEqual(set(fallback) - {'/admin/'}, set(self.prefixes))
        self.assertNotIn('/admin/', self.prefixes)

    def test_bypass_list_is_part_of_precache(self):
        sw = read_text(SW_JS)
        precache = string_items(array_body(sw, 'const PRECACHE_URLS'))
        self.assertIn('/static/js/sw-bypass-list.js', precache)
        self.assertIn('/offline/', precache)
        self.assertIn("caches.match('/offline/')", sw)

    def test_dynamic_requests_include_query_strings(self):
        sw = read_text(SW_JS)
        self.assertRegex(sw, r'url\.search\.length > 0')
        self.assertRegex(sw, r'url\.pathname\.startsWith\(prefix\)')


class ServiceWorkerLifecycleGuardTests(SimpleTestCase):
    """Ветки ``sw.js``, проверяемые без браузера: guards fetch и очистка кэшей.

    Тест ловит смысловую регрессию — удаление или инверсию условия, — но
    чувствителен к формату там, где условие берётся регэкспом: guard'ы
    ``fetch`` ожидают ``{`` в той же строке, а в ``activate`` фильтр кэшей
    и ``.map(function (key) {`` проверяются литеральными формами. При
    рефакторинге формата запись в тесте обновляется вместе с кодом; смысл
    проверки при этом не ослабляется.
    """

    def setUp(self):
        self.sw = read_text(SW_JS)

    def test_non_get_requests_are_not_intercepted(self):
        """sw.js:100 — не-GET запрос выходит из обработчика до любых веток.

        Ассерт ловит удаление guard и инверсию условия: пропуск POST/PUT в
        кэш-стратегию service worker'а — регресс (данные формы отдавались бы
        из кэша как статика).
        """
        fetch = function_body(
            self.sw, "self.addEventListener('fetch', function (event)",
        )
        guard = re.search(
            r"if \(request\.method !== 'GET'\) \{([^}]*)\}", fetch,
        )
        self.assertIsNotNone(guard, msg='нет guard метода в fetch')
        self.assertRegex(
            guard.group(1), r'\breturn\b',
            msg='guard не-GET не выходит из обработчика',
        )
        self.assertLess(
            fetch.index("request.method !== 'GET'"),
            fetch.index('event.respondWith'),
            msg='guard не-GET должен стоять до кэш-веток',
        )

    def test_cross_origin_requests_are_not_intercepted(self):
        """sw.js:104 — чужой origin выходит из обработчика до кэш-веток.

        Удаление/инверсия условия означало бы, что service worker отвечает
        на запросы других origin (в т.ч. отдаёт им ``/offline/``).
        """
        fetch = function_body(
            self.sw, "self.addEventListener('fetch', function (event)",
        )
        guard = re.search(
            r"if \(url\.origin !== self\.location\.origin\) \{([^}]*)\}", fetch,
        )
        self.assertIsNotNone(guard, msg='нет guard origin в fetch')
        self.assertRegex(
            guard.group(1), r'\breturn\b',
            msg='guard origin не выходит из обработчика',
        )
        self.assertLess(
            fetch.index('url.origin !== self.location.origin'),
            fetch.index('event.respondWith'),
            msg='guard origin должен стоять до кэш-веток',
        )

    def test_activate_deletes_every_cache_except_current(self):
        """sw.js:80-96 — на activate удаляются все кэши, кроме CACHE_NAME.

        Регресс утечки кэша (волна 3): если фильтр убрать или инвертировать,
        от старых версий останутся кэши, и клиент может получить устаревшую
        статику после обновления service worker'а.
        """
        activate = function_body(
            self.sw, "self.addEventListener('activate', function (event)",
        )
        self.assertIn('caches.keys()', activate)
        stale = re.search(
            r'\.filter\(function \(key\) \{\s*return key !== CACHE_NAME;\s*\}\)',
            activate,
        )
        self.assertIsNotNone(
            stale, msg='нет фильтра «все кэши, кроме текущего»',
        )
        self.assertIn('.map(function (key) {', activate)
        self.assertRegex(activate, r'return caches\.delete\(key\);')
        self.assertLess(
            activate.index('caches.keys()'),
            activate.index('caches.delete(key)'),
        )
        self.assertIn('self.clients.claim()', activate)


class ServiceWorkerEndpointTests(TestCase):
    """``/sw.js`` отдаётся сервером с подставленной версией кэша."""

    def test_service_worker_serves_filled_cache_version(self):
        response = self.client.get(reverse('storage:service_worker'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response['Content-Type'].split(';')[0],
            'application/javascript',
        )
        self.assertEqual(response['Service-Worker-Allowed'], '/')
        body = response.content.decode()
        self.assertNotIn('__CACHE_VERSION__', body)
        self.assertRegex(body, r"const CACHE_NAME = 'sod-shell-[0-9a-f]{10}';")
        self.assertIn("importScripts('/static/js/sw-bypass-list.js')", body)


class PdfViewerZoomTests(SimpleTestCase):
    """Масштаб PDF: лестница зума и её границы согласованы между собой."""

    def setUp(self):
        self.js = read_text(PDF_VIEWER_JS)
        self.ladder = number_items(array_body(self.js, 'const ZOOM_OPTIONS'))

    def test_zoom_ladder_is_strictly_ascending(self):
        self.assertGreater(len(self.ladder), 2)
        self.assertEqual(self.ladder, sorted(self.ladder))
        self.assertEqual(len(self.ladder), len(set(self.ladder)))

    def test_zoom_ladder_matches_toolbar_select(self):
        html = read_text(DOCUMENT_DETAIL_HTML)
        select = html.split('id="zoomSelect"', 1)[1].split('</select>', 1)[0]
        values = [int(value) for value in re.findall(
            r'<option value="(\d+)"', select,
        )]
        self.assertEqual(values, [int(round(scale * 100)) for scale in self.ladder])
        self.assertIn('parseFloat(this.value) / 100', select)

    def test_set_zoom_clamps_to_ladder_bounds(self):
        body = function_body(self.js, 'window.setZoom = function (scale)')
        match = re.search(
            r'Math\.min\(\s*([0-9.]+)\s*,\s*Math\.max\(\s*([0-9.]+)\s*,'
            r'\s*scale\s*\)\s*\)',
            body,
        )
        self.assertIsNotNone(match, msg='нет clamp масштаба в setZoom')
        self.assertEqual(float(match.group(1)), self.ladder[-1])
        self.assertEqual(float(match.group(2)), self.ladder[0])
        self.assertIn('if (!isFinite(scale))', body)
        self.assertIn('scale = 1;', body)
        self.assertIn(1.0, self.ladder)

    def test_zoom_steps_move_exactly_one_ladder_step(self):
        zoom_in = function_body(self.js, 'window.zoomIn = function ()')
        zoom_out = function_body(self.js, 'window.zoomOut = function ()')
        self.assertIn('ZOOM_OPTIONS.find', zoom_in)
        self.assertIn('ZOOM_OPTIONS[ZOOM_OPTIONS.length - 1]', zoom_in)
        self.assertIn('.reverse()', zoom_out)
        self.assertIn('ZOOM_OPTIONS[0]', zoom_out)
        self.assertIn('window.setZoom', zoom_in)
        self.assertIn('window.setZoom', zoom_out)

        step_in = float(re.search(
            r'currentScale\s*\+\s*([0-9.]+)', zoom_in,
        ).group(1))
        step_out = float(re.search(
            r'currentScale\s*-\s*([0-9.]+)', zoom_out,
        ).group(1))
        self.assertEqual(step_in, step_out)
        smallest_gap = min(
            later - earlier
            for earlier, later in zip(self.ladder, self.ladder[1:])
        )
        # Допуск должен быть меньше половины минимального шага лестницы,
        # иначе одно нажатие перепрыгнет два значения.
        self.assertGreater(step_in, 0)
        self.assertLess(step_in, smallest_gap / 2)

    def test_set_zoom_reports_percent_everywhere(self):
        body = function_body(self.js, 'window.setZoom = function (scale)')
        self.assertEqual(body.count('Math.round(scale * 100)'), 3)

    def test_fit_actions_use_viewport_ratio_and_own_guards(self):
        width = function_body(self.js, 'window.fitWidth = function ()')
        page = function_body(self.js, 'window.fitPage = function ()')
        for body in (width, page):
            self.assertIn('if (!pdfDocument || comparison.active)', body)
            self.assertIn('scale: 1', body)
            self.assertIn('rotation: currentRotation', body)
            self.assertIn('fitAvailableSize()', body)
        self.assertRegex(width, r'available\.width / base\.width')
        self.assertRegex(
            page,
            r'Math\.min\(\s*available\.width / base\.width,\s*'
            r'available\.height / base\.height\s*\)',
        )
        self.assertIn('window.fitToPage = window.fitWidth', self.js)

        available = function_body(self.js, 'function fitAvailableSize()')
        minimum = re.findall(r'Math\.max\((\d+),', available)
        self.assertEqual(minimum, ['200', '200'])


class PdfViewerPageTests(SimpleTestCase):
    """Страница PDF: clamp номера, границы навигации, контракт goToPage."""

    def setUp(self):
        self.js = read_text(PDF_VIEWER_JS)

    def test_page_clamp_matches_toolbar_input(self):
        html = read_text(DOCUMENT_DETAIL_HTML)
        min_attr = re.search(r'id="pageInput"[^>]*min="(\d+)"', html, re.S)
        self.assertIsNotNone(min_attr)
        lower_bound = min_attr.group(1)

        render = function_body(self.js, 'function renderPage(pageNumber)')
        controls = function_body(self.js, 'function updatePageControls()')
        self.assertIn('const total = pdfDocument.numPages;', render)
        for body in (render, controls):
            self.assertRegex(
                body,
                r'Math\.min\(\s*Math\.max\(\s*' + lower_bound + r',\s*'
                r'Number\((?:pageNumber|currentPage)\)\s*\|\|\s*1\s*\)'
                r'\s*,\s*total\s*\)',
            )
        self.assertIn('input.max = String(total);', controls)

    def test_page_navigation_respects_document_bounds(self):
        previous = function_body(self.js, 'window.prevPage = function ()')
        following = function_body(self.js, 'window.nextPage = function ()')
        self.assertIn('comparison.page > 1', previous)
        self.assertIn('pdfDocument && currentPage > 1', previous)
        self.assertIn('comparison.page < comparisonTotalPages()', following)
        self.assertIn('currentPage < pdfDocument.numPages', following)
        # Нижняя граница prevPage и clamp номера страницы — одно и то же.
        self.assertIn('Math.max(1, Number(pageNumber) || 1)', self.js)

    def test_go_to_page_returns_promise_for_async_scroll(self):
        body = function_body(self.js, 'window.goToPage = function (pageNumber)')
        self.assertIn('if (comparison.active)', body)
        self.assertIn('return renderComparisonPage(pageNumber);', body)
        self.assertIn('const rendered = renderPage(pageNumber);', body)
        self.assertIn("typeof rendered.then === 'function'", body)
        self.assertIn('return rendered.then', body)
        self.assertIn('return rendered;', body)

    def test_current_page_getters_read_live_state(self):
        current = function_body(self.js, 'window.getCurrentPage = function ()')
        self.assertIn(
            'return comparison.active ? comparison.page : currentPage;',
            current,
        )
        legacy = function_body(
            self.js, 'window.PdfViewerGetCurrentPage = function ()',
        )
        self.assertIn('return currentPage;', legacy)

    def test_rotation_is_normalised_and_whitelisted(self):
        body = function_body(self.js, 'window.rotatePage = function ()')
        self.assertIn('(currentRotation - 90 + 360) % 360', body)
        whitelist = number_items(re.search(
            r'\[([0-9,\s]+)\]\.includes\(saved\)', self.js,
        ).group(1))
        self.assertEqual(whitelist, [0, 90, 180, 270])
        for angle in whitelist:
            self.assertEqual(angle % 90, 0)
            self.assertGreaterEqual(angle, 0)
            self.assertLess(angle, 360)

    def test_render_page_without_document_is_a_noop(self):
        """pdf_viewer.js:999-1002 и :984 — без документа нет исключения и мусора.

        ``renderPage`` обязан выйти до чтения ``numPages``/записи
        ``currentPage`` (guard ``if (!pdfDocument)``); ``updatePageControls``
        берёт общее число страниц из фолбэка ``1``, поэтому не выставляет
        невалидный номер (0/NaN). Удаление guard или фолбэка, а также
        инверсия условия валят тест.

        Тест чувствителен к формату в двух местах и не приписывает себе
        больше, чем проверяет: guard берётся литерально как
        ``if (!pdfDocument) {\\s*return;\\s*}`` (эквивалентная brace-less
        запись ``if (!pdfDocument) return;`` упадёт), а фолбэк — как
        литеральная строка
        ``const total = pdfDocument ? pdfDocument.numPages : 1;``
        (переформатирование или эквивалентный рефакторинг потребует правки
        теста). Ловится смысловая регрессия — удаление или инверсия
        условия; при рефакторинге формата запись в тесте обновляется вместе
        с кодом, смысл проверки не ослабляется.
        """
        render = function_body(self.js, 'function renderPage(pageNumber)')
        guard = re.search(r'if \(!pdfDocument\) \{\s*return;\s*\}', render)
        self.assertIsNotNone(guard, msg='нет guard !pdfDocument в renderPage')
        guard_start = render.index('if (!pdfDocument)')
        self.assertLess(
            guard_start, render.index('currentPage ='),
            msg='currentPage меняется до проверки документа',
        )
        self.assertLess(
            guard_start, render.index('pdfDocument.numPages'),
            msg='numPages читается до проверки документа',
        )

        controls = function_body(self.js, 'function updatePageControls()')
        fallback = re.search(
            r'const total = pdfDocument \? pdfDocument\.numPages : 1;',
            controls,
        )
        self.assertIsNotNone(
            fallback, msg='нет фолбэка общего числа страниц (ожидается 1)',
        )
        self.assertIn(
            'Math.min(Math.max(1, Number(currentPage) || 1), total)',
            controls,
        )
        self.assertNotIn('total = 0', controls)
        self.assertNotIn('total = NaN', controls)


class SyncFileContractTests(SimpleTestCase):
    """``sync.js``: разбор ответов, навигация и договорённости с вьювером."""

    def setUp(self):
        self.js = read_text(SYNC_JS)
        self.viewer = read_text(PDF_VIEWER_JS)

    def test_change_status_posts_json_to_issue_status_route(self):
        body = function_body(
            self.js,
            'window.changeStatus = function (issueId, newStatus, label)',
        )
        self.assertIn(
            "fetch('/issues/' + issueId + '/status/'",
            body,
        )
        self.assertIn('JSON.stringify({status: newStatus})', body)
        self.assertIn("'Content-Type': 'application/json'", body)
        self.assertIn("'X-CSRFToken': csrfToken()", body)
        self.assertIn("credentials: 'same-origin'", body)
        self.assertEqual(
            reverse('issues:issue_status', args=[7]),
            '/issues/7/status/',
        )

    def test_change_status_reads_only_error_envelope(self):
        body = function_body(
            self.js,
            'window.changeStatus = function (issueId, newStatus, label)',
        )
        # Успех определяется кодом ответа: тело не читается, поэтому
        # переименование ключей успешного ответа sync.js не ломает.
        self.assertIn('if (response.ok)', body)
        self.assertEqual(body.count('response.json()'), 1)
        self.assertRegex(body, r'data\.error \|\|')
        self.assertIn('refreshIssueAfterStatusChange(issueId, newStatus, label)', body)

    def test_comment_handler_matches_backend_route_and_headers(self):
        body = function_body(
            self.js, "document.addEventListener('submit', function (event)",
        )
        self.assertIn('form[action*="/comment/"]', body)
        parser = r'issues\/(\d+)\/comment\/'
        self.assertIn(parser, body)
        self.assertIn("'X-Requested-With': 'XMLHttpRequest'", body)
        self.assertIn("'X-CSRFToken':", body)
        self.assertIn('if (!response.ok)', body)
        self.assertNotIn('response.json()', body)
        self.assertNotIn('.text()', body)
        backend_url = reverse('issues:add_comment', args=[7])
        self.assertIsNotNone(re.search(parser, backend_url))
        self.assertEqual(
            int(re.search(parser, backend_url).group(1)), 7,
        )

    def test_select_issue_navigation_contract_with_viewer(self):
        body = function_body(self.js, 'window.selectIssue = function (event, issueId)')
        self.assertIn('Number(card.dataset.page)', body)
        self.assertIn("typeof window.goToPage === 'function'", body)
        self.assertIn("typeof window.getCurrentPage !== 'function'", body)
        self.assertIn(
            'Number(window.getCurrentPage()) !== pageNumber', body,
        )
        self.assertIn('const result = window.goToPage(pageNumber);', body)
        self.assertIn("typeof result.then === 'function'", body)
        self.assertIn('result.then(finish);', body)
        self.assertIn("window.focusIssue(issueId, { navigate: false })", body)
        self.assertIn('window.centerMarkup(issueId)', body)

        # Сторона вьювера: объекты, на которые опирается навигация.
        self.assertIn('window.goToPage = function (pageNumber)', self.viewer)
        self.assertIn('window.getCurrentPage = function ()', self.viewer)
        self.assertIn('window.focusIssue = focusIssue;', self.viewer)

    def test_status_change_event_contract_with_viewer(self):
        self.assertIn(
            "new CustomEvent('issue:status-changed'", self.js,
        )
        detail = re.search(r'detail:\s*\{([^}]*)\}', self.js)
        self.assertIsNotNone(detail)
        keys = {
            part.split(':')[0].strip()
            for part in detail.group(1).split(',')
            if part.strip()
        }
        self.assertEqual(keys, {'id', 'status'})
        self.assertIn("document.addEventListener('issue:status-changed'", self.viewer)
        self.assertIn('event.detail.id', self.viewer)
        self.assertIn('event.detail.status', self.viewer)
        self.assertIn('Number(event.detail.id)', self.viewer)

    def test_optional_hooks_exist_in_document_detail(self):
        html = read_text(DOCUMENT_DETAIL_HTML)
        for hook in ('updateIssueCounters', 'statusGroup', 'openIssueCard'):
            self.assertIn('function {0}('.format(hook), html)
            self.assertIn('window.{0}'.format(hook), self.js)
        self.assertIn('window.showIssueList = closeIssueCard;', html)

    def test_status_tokens_cover_every_issue_status(self):
        css = read_text(TOKENS_CSS)
        for status, _ in Issue.STATUS_CHOICES:
            key = status.lower()
            for name in (
                '--status-{0}:'.format(key),
                '--status-{0}-bg:'.format(key),
                '--status-{0}-on:'.format(key),
            ):
                self.assertIn(name, css)
        self.assertIn("'var(--status-' + key + '-on)'", self.js)
        self.assertIn("'var(--status-' + key + '-bg)'", self.js)


class SyncBackendHandshakeTests(JsonContractTestBase):
    """Ответы эндпоинтов, на которые опирается ``sync.js``.

    Точные наборы ключей закреплены в ``test_json_contracts.py`` (ТД-2):
    ``IssueStatusContractTests.test_success_shape`` уже проверяет приём
    тела смены статуса, поэтому здесь этот запрос не дублируется. Новое —
    ответ комментария: ``sync.js`` проверяет только ``response.ok`` и не
    парсит тело, значит сервер обязан отвечать редиректом, а не JSON.
    """

    def test_comment_post_redirects_instead_of_json(self):
        issue = self._make_issue()
        self.client.force_login(self.gip)
        referer = reverse('storage:document_detail', args=[self.document.pk])
        response = self.client.post(
            reverse('issues:add_comment', args=[issue.pk]),
            {'text': 'Комментарий без перезагрузки'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            HTTP_REFERER=referer,
        )
        # sync.js проверяет только response.ok: ответ обязан быть
        # редиректом на страницу, а не JSON-телом с ключами.
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], referer)
        self.assertNotIn('application/json', response['Content-Type'])


def matching_brace(source, opening):
    """Позиция закрывающей скобки, парной скобке в позиции ``opening``."""
    depth = 0
    for index in range(opening, len(source)):
        char = source[index]
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                return index
    raise AssertionError('не закрыта фигурная скобка в исходнике')


def else_branch_body(source, condition):
    """Тело ``else``-ветви после ``if (<condition>) { ... }``.

    Возвращается срез **между** фигурными скобками ветви, поэтому проверки
    не задевают соседние ветви (например, ``catch`` с собственным
    ``errors.push``).
    """
    if_index = source.index('if ({0})'.format(condition))
    then_open = source.index('{', if_index)
    then_close = matching_brace(source, then_open)
    else_match = re.search(r'\belse\b', source[then_close:])
    if else_match is None:
        raise AssertionError(
            'у условия {0!r} нет else-ветви'.format(condition),
        )
    else_open = source.index('{', then_close + else_match.end())
    else_close = matching_brace(source, else_open)
    return source[else_open + 1:else_close]


class UploadAjaxHeaderContractTests(SimpleTestCase):
    """``handleFiles`` в ``app.js``: id документа только из заголовка.

    Контракт ``POST /projects/<id>/upload-ajax/`` (``docs/JSON_CONTRACTS.md``
    §2, № 11): тело ответа — только ``status`` и ``version``, идентификатор
    передаётся заголовком ``X-Document-Id``. Прежний fallback на
    ``data.document_id`` был мёртвым (ключа в теле нет) и маскировал потерю
    заголовка молчаливым отсутствием перехода на карточку (шаг
    ``refactor/json-errors``, п. 4.1 доки).
    """

    #: Любые обращения к идентификатору документа из разобранного тела
    #: ответа: `data.document_id` дал бы мёртвый fallback снова.
    DOCUMENT_ID_READS = (
        'data.document_id',
        "data['document_id']",
        'data["document_id"]',
        'data.documentId',
        "data['documentId']",
        'data["documentId"]',
    )

    def setUp(self):
        self.body = function_body(
            read_text(APP_JS), 'function handleFiles(files, extra)',
        )

    def test_document_id_read_only_from_response_header(self):
        self.assertIn("response.headers.get('X-Document-Id')", self.body)
        for read in self.DOCUMENT_ID_READS:
            self.assertNotIn(
                read, self.body,
                msg='id документа читается из тела ответа: {0}'.format(read),
            )

    def test_missing_header_pushes_visible_error(self):
        self.assertIn('if (documentId)', self.body)
        self.assertIn('Сервер не вернул идентификатор документа', self.body)
        branch = else_branch_body(self.body, 'documentId')
        # (a) видимая ошибка формируется именно в else-ветви;
        self.assertRegex(
            branch,
            r"errors\.push\(\s*'Сервер не вернул идентификатор документа",
        )
        # (b) без идентификатора нет запоминания id и перехода на карточку;
        self.assertNotRegex(branch, r'lastDocumentId\s*=')
        self.assertNotIn('window.location', branch)
