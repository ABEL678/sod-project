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
Множества ``KNOWN_OPEN_STATUS_DIVERGENCES`` и ``KNOWN_MISSING_DOM_IDS``
остаются в коде пустыми: механизм «новое расхождение валит тест, запись
удаляется после исправления» сохранён, записей нет.

Плашка публикации: видимость учитывает активное переопределение ГИПа
(``sync.js`` читает ``data-outcome-override`` из шаблона; при override
итог B — плашка не раскрывается ни при каком числе открытых блокирующих),
словоформы счётчика согласованы с серверным ``ru_plural``.

Контрактные ассерты самих JSON-ответов не дублируются: их держит
``storage/tests/test_json_contracts.py`` (ТД-2), здесь используются только
его фикстуры.

Без браузера не проверяемы (остаток, зафиксирован в отчёте шага): DOM/canvas
рендеринг, ``IntersectionObserver``, мини-карта, сравнение версий, drag
слайдера, ``devicePixelRatio``-масштабирование, фактическое исполнение
lifecycle service worker (установка, активация, перехват запросов),
реальные fetch-запросы и офлайн-кэш.
"""

import importlib.util
import re
from importlib import import_module
from pathlib import Path

from django.test import SimpleTestCase, TestCase
from django.urls import get_resolver, reverse

from issues.models import Issue
from issues.services import ACTIVE_ISSUE_STATUSES
from storage.domain.outcomes import (
    ACTIVE_ISSUE_STATUSES as DOMAIN_ACTIVE_ISSUE_STATUSES,
)
from storage.tests.test_json_contracts import JsonContractTestBase

PROJECT_ROOT = Path(__file__).resolve().parents[2]

PDF_VIEWER_JS = 'static/js/pdf_viewer.js'
SYNC_JS = 'static/js/sync.js'
SW_JS = 'static/js/sw.js'
SW_BYPASS_JS = 'static/js/sw-bypass-list.js'
DOCUMENT_DETAIL_HTML = 'storage/adapters/templates/storage/document_detail.html'
TOKENS_CSS = 'static/design-tokens/tokens.css'
SW_GENERATOR = 'scripts/build_design_tokens.py'

TEMPLATE_DIRS = (
    'ai_checks/templates',
    'external_api/templates',
    'help/templates',
    'issues/templates',
    'mail/templates',
    'storage/adapters/templates',
)

# URLConf, подключённые в sod_core/urls.py (корневые include('') и под
# литеральными префиксами). Используются тестом bypass-списка как источник
# фактических маршрутов — без обращения к генератору артефакта.
APP_URLCONFS = (
    'issues.urls',
    'storage.adapters.urls',
    'external_api.ui_urls',
    'external_api.urls',
    'mail.adapters.urls',
    'ai_checks.urls',
    'help.urls',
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

# Известные расхождения клиента с сервером/шаблонами. Записей нет:
# расхождения закрыты шагом fix/js-hygiene. Множества сохранены как
# механизм — новое расхождение валит тест, а запись в множество его
# маскирует и требует удаления после исправления.
KNOWN_OPEN_STATUS_DIVERGENCES = frozenset()
KNOWN_MISSING_DOM_IDS = frozenset()


def read_text(relative_path):
    return (PROJECT_ROOT / relative_path).read_text(encoding='utf-8')


def array_body(source, assignment):
    """Тело литерала массива, присвоенного ``assignment``."""
    pattern = re.escape(assignment) + r'\s*=\s*\[([^\]]*)\]'
    match = re.search(pattern, source, re.S)
    if match is None:
        raise AssertionError(
            'не найден массив после {0!r}'.format(assignment),
        )
    return match.group(1)


def string_items(body):
    return re.findall(r"'([^']*)'", body)


def number_items(body):
    return [float(value) for value in re.findall(r'-?\d+(?:\.\d+)?', body)]


def function_body(source, signature):
    """Тело функции по её сигнатуре (подсчёт фигурных скобок)."""
    start = source.index(signature)
    opening = source.index('{', start + len(signature))
    depth = 0
    for index in range(opening, len(source)):
        char = source[index]
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                return source[opening:index + 1]
    raise AssertionError('не закрыто тело {0!r}'.format(signature))


def parse_bypass_file(source):
    return string_items(array_body(source, 'self.SOD_SW_BYPASS'))


def load_sw_generator():
    """Загружает генератор артефактов статики (scripts не является пакетом)."""
    path = PROJECT_ROOT / SW_GENERATOR
    spec = importlib.util.spec_from_file_location('td3_sw_generator', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def static_dom_ids(source):
    """ID из ``getElementById`` с одинарными кавычками без конкатенации.

    Форма поиска намеренно узкая: учитываются только литералы
    ``document.getElementById('...')``. Вне сверки осознанно остаются:

    * классовые селекторы — часть классов ``sync.js`` строит в рантайме;
    * ID-селекторы через ``querySelector('#...')`` (пример —
      ``static/js/sync.js:182``, ``#statusTabs``);
    * ``getElementById`` с двойными кавычками или шаблонной
      строкой/конкатенацией — извлекаются только статические одинарные.

    Новый отсутствующий ID в этих формах тест не поймает: при добавлении
    такого селектора в ``sync.js`` нужна ручная сверка с шаблонами.
    """
    ids = set()
    for match in re.finditer(r"document\.getElementById\('([^']+)'\)", source):
        if source[match.end():].lstrip().startswith('+'):
            continue
        ids.add(match.group(1))
    return ids


def template_id_attributes():
    """Множество ``id="..."`` по шаблонам приложений из ``TEMPLATE_DIRS``."""
    ids = set()
    for directory in TEMPLATE_DIRS:
        for path in sorted((PROJECT_ROOT / directory).rglob('*.html')):
            ids |= set(re.findall(
                r'id="([A-Za-z0-9_-]+)"',
                path.read_text(encoding='utf-8'),
            ))
    return ids


def route_head(pattern_object):
    """Первый литеральный сегмент маршрута; ``''`` — параметр/re_path."""
    text = str(getattr(pattern_object, 'pattern', '') or '')
    head = text.split('/', 1)[0]
    if not re.fullmatch(r'[A-Za-z0-9_-]+', head):
        return ''
    return head


def urlconf_heads(patterns):
    """Префиксы первых литеральных сегментов набора маршрутов."""
    heads = set()
    for pattern in patterns:
        head = route_head(pattern)
        if head and head != 'sw.js':
            heads.add('/{0}/'.format(head))
    return heads


def app_urlconf_heads(module_name):
    """Префиксы первого уровня URLConf приложения."""
    return urlconf_heads(import_module(module_name).urlpatterns)


def root_urlconf_heads():
    """Префиксы первого уровня sod_core/urls.py (без админки)."""
    heads = set()
    for pattern in get_resolver().url_patterns:
        if getattr(pattern, 'app_name', None) == 'admin':
            continue
        head = route_head(pattern)
        if head and head != 'sw.js':
            heads.add('/{0}/'.format(head))
    return heads


def real_route_heads():
    """Все префиксы, объявленные в URLConf: корень + включённые приложения.

    Ожидание собирается из фактических маршрутов, а не из вывода
    ``scripts/build_design_tokens.py``: дрейф артефакта и ошибка самого
    генератора валят тест bypass-списка.
    """
    heads = root_urlconf_heads()
    for module_name in APP_URLCONFS:
        heads |= app_urlconf_heads(module_name)
    heads.add('/media/')
    return heads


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
        """Алиасы mail — под-пути приложения, а не корневые маршруты."""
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

    def test_publication_banner_counts_only_open_blocking_rows(self):
        """Плашка считает только открытые строки с ``data-blocking="1"``.

        Клиентский набор открытых равен серверному (включая ``DISCUSSION``);
        счётчик пишется в ``[data-open-issues-count]``, ``d-none`` — по нулю
        или при активном переопределении ГИПа.
        """
        body = function_body(self.js, 'function refreshPublicationBanner()')
        counted = string_items(array_body(body, 'const openStatuses'))
        self.assertEqual(set(counted), set(ACTIVE_ISSUE_STATUSES))
        self.assertIn("row.dataset.blocking === '1'", body)
        self.assertIn(
            "banner.querySelector('[data-open-issues-count]')", body,
        )
        self.assertIn(
            "banner.querySelector('[data-open-issues-phrase]')", body,
        )

    def test_publication_banner_visibility_respects_outcome_override(self):
        """Видимость плашки учитывает активное переопределение ГИПа.

        Сервер рендерит плашку скрытой при итоге B, а число открытых
        блокирующих сохраняет (1). JS обязан читать признак override из
        разметки и не раскрывать плашку: удаление учёта (или замена
        условия на ``openCount === 0``) валит тест.
        """
        body = function_body(self.js, 'function refreshPublicationBanner()')
        self.assertIn("banner.dataset.outcomeOverride === '1'", body)
        self.assertIn(
            "banner.classList.toggle('d-none', "
            "overrideActive || openCount === 0)", body,
        )

        # Селектор JS (dataset.outcomeOverride) соответствует data-атрибуту
        # в разметке плашки: переименование одной стороны валит тест.
        dataset_key = 'outcomeOverride'
        self.assertIn('banner.dataset.{0}'.format(dataset_key), body)
        attribute = 'data-{0}'.format(
            re.sub(r'([A-Z])', r'-\1', dataset_key).lower(),
        )
        html = read_text(DOCUMENT_DETAIL_HTML)
        self.assertIn('id="publicationBlockedBanner"', html)
        banner_tag = html.split(
            'id="publicationBlockedBanner"', 1,
        )[1].split('>', 1)[0]
        self.assertIn(attribute + '=', banner_tag)

    def test_publication_banner_wordforms_match_server(self):
        """Словоформы счётчика согласованы: шаблон ↔ ``refreshPublicationBanner``.

        Сервер рендерит словоформу фильтром ``plural_ru`` (обёртка над
        ``ru_plural``), JS обновляет её живьём тем же правилом (11–14 →
        many, 1 → one, 2–4 → few). Селектор ``[data-open-issues-phrase]``
        есть в разметке плашки; формы в коде обеих сторон совпадают.
        """
        body = function_body(self.js, 'function refreshPublicationBanner()')
        js_match = re.search(
            r"ruPlural\(\s*openCount,\s*'([^']+)',\s*'([^']+)',\s*'([^']+)'",
            body,
        )
        self.assertIsNotNone(
            js_match, msg='нет словоформ счётчика в refreshPublicationBanner',
        )
        js_forms = js_match.groups()
        self.assertEqual(js_forms, (
            'блокирующее замечание',
            'блокирующих замечания',
            'блокирующих замечаний',
        ))

        html = read_text(DOCUMENT_DETAIL_HTML)
        self.assertIn('data-open-issues-phrase', html)
        server_match = re.search(r'plural_ru:"([^"]+)"', html)
        self.assertIsNotNone(
            server_match, msg='нет plural_ru у счётчика плашки',
        )
        server_forms = tuple(
            form.strip() for form in server_match.group(1).split(',')
        )
        self.assertEqual(server_forms, js_forms)

        helper = function_body(
            self.js, 'function ruPlural(number, one, few, many)',
        )
        self.assertIn('mod100 >= 11 && mod100 <= 14', helper)
        self.assertIn('mod10 === 1', helper)
        self.assertIn('mod10 >= 2 && mod10 <= 4', helper)

    def test_status_change_order_row_then_counters_then_event_then_banner(self):
        row_update = self.js.index('row.dataset.status = newStatus;')
        counters = self.js.index('window.updateIssueCounters();')
        dispatch = self.js.index(
            "document.dispatchEvent(new CustomEvent('issue:status-changed'",
        )
        banner_call = self.js.index('refreshPublicationBanner();', dispatch)
        self.assertLess(row_update, counters)
        self.assertLess(counters, dispatch)
        self.assertLess(dispatch, banner_call)

    def test_counted_open_statuses_match_backend_open_statuses(self):
        """Клиентский набор открытых статусов равен серверному.

        ``ACTIVE_ISSUE_STATUSES`` (``issues/services.py`` =
        ``storage/domain/outcomes.py``) — ``NEW``, ``IN_PROGRESS``,
        ``REJECTED``, ``DISCUSSION``; ``const openStatuses`` в ``sync.js``
        обязан совпадать с ним. Проверка строгая: любое расхождение,
        удаление или добавление статуса валит тест. Пустые множества
        ``KNOWN_*`` — механизм без маскирующих записей.
        """
        valid = {code for code, _ in Issue.STATUS_CHOICES}
        counted = set(string_items(array_body(self.js, 'const openStatuses')))
        server = set(ACTIVE_ISSUE_STATUSES)
        self.assertTrue(counted)
        self.assertLessEqual(counted, valid)
        self.assertEqual(
            set(DOMAIN_ACTIVE_ISSUE_STATUSES), server,
            msg='серверные наборы открытых статусов разошлись: '
                'issues/services.py:37 vs storage/domain/outcomes.py:12',
        )
        self.assertFalse(
            KNOWN_OPEN_STATUS_DIVERGENCES,
            msg='известных расхождений быть не должно: запись удаляется '
                'вместе с исправлением',
        )
        self.assertEqual(
            counted, server,
            msg='клиентский список открытых статусов разошёлся с серверным; '
                'исправьте sync.js, а не добавляйте запись в '
                'KNOWN_OPEN_STATUS_DIVERGENCES',
        )

    def test_dom_ids_looked_up_by_sync_exist_in_templates(self):
        """ID, которые ``sync.js`` ищет в DOM, объявлены в шаблонах.

        ``static/js/sync.js`` ищет ``#publicationBlockedBanner`` через
        ``getElementById``; плашка объявлена в
        ``storage/adapters/templates/storage/document_detail.html`` и
        рендерится сервером для авторизованного просмотра. Известных
        отсутствующих ID нет: ``KNOWN_MISSING_DOM_IDS`` пуст, поэтому
        новый отсутствующий ID в сверяемых формах сразу валит тест.

        Сверка узкая (детали — в ``static_dom_ids``), и это оговорено
        осознанно: вне её остаются классовые селекторы (часть классов
        ``sync.js`` строит в рантайме, например ``.pdf-markup`` и тултипы),
        ID-селекторы через ``querySelector('#...')`` (пример —
        ``static/js/sync.js:182``, ``#statusTabs``) и ``getElementById`` с
        двойными кавычками или шаблонной строкой/конкатенацией
        (извлекаются только статические одинарные). Новый отсутствующий ID
        в этих формах тест не поймает, поэтому при добавлении такого
        селектора в ``sync.js`` нужна ручная сверка с шаблонами.
        """
        lookup = static_dom_ids(self.js)
        self.assertIn('publicationBlockedBanner', lookup)
        missing = lookup - template_id_attributes()
        self.assertFalse(
            KNOWN_MISSING_DOM_IDS,
            msg='известных отсутствующих ID быть не должно: запись '
                'удаляется вместе с исправлением',
        )
        self.assertEqual(
            missing, set(),
            msg='sync.js ищет ID, которых нет в шаблонах; исправьте шаблон, '
                'а не добавляйте запись в KNOWN_MISSING_DOM_IDS',
        )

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
