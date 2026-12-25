"""Хелперы чтения исходников JS/шаблонов для контрактных тестов (шаг ТД-3).

Модуль намеренно не называется ``test_*``: это не тест-модуль, а общий
набор функций и констант для ``test_td3_js_critical.py`` и
``test_td3_publication_banner.py`` (разбиение по лимиту 800 строк, шаг
``fix/js-hygiene``). Своего набора тестов у модуля нет.

Механизма исполнения JS в проекте нет (stdlib + Django, без Node и
сборщиков), поэтому здесь собраны только операции над текстом исходника:
чтение, извлечение тел функций/массивов, DOM-ID и префиксы URLConf.
"""

import importlib.util
import re
from importlib import import_module
from pathlib import Path

from django.urls import get_resolver

PROJECT_ROOT = Path(__file__).resolve().parents[2]

PDF_VIEWER_JS = 'static/js/pdf_viewer.js'
SYNC_JS = 'static/js/sync.js'
APP_JS = 'static/js/app.js'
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
    # Веха Ф0: шаблоны контура циклов (waves/templates/waves/*.html).
    'waves/templates',
)

# URLConf, подключённые в sod_core/urls.py (корневые include('') и под
# литеральными префиксами). Используются тестом bypass-списка как источник
# фактических маршрутов — без обращения к генератору артефакта.
APP_URLCONFS = (
    'issues.urls',
    'storage.adapters.urls',
    # Веха Ф0: контур циклов подключён в sod_core/urls.py:31.
    'waves.adapters.urls',
    'external_api.ui_urls',
    'external_api.urls',
    'mail.adapters.urls',
    'ai_checks.urls',
    'help.urls',
    # Волна 2 S-17…S-20: панель находок института (root include('/institute/')).
    'institute.urls',
    # Волна 7 (шаг 7.12): страницы запусков agent_builder (root include('/agent-builder/')):
    # graphs/, runs/, api/ — префиксы первого уровня URLConf приложения.
    'agent_builder.urls',
)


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
      ``static/js/sync.js:219``, ``#statusTabs``);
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
