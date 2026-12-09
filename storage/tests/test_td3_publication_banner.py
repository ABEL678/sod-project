"""Контрактные тесты плашки публикации (шаг ТД-3, шаг ``fix/js-hygiene``).

Плашка ``#publicationBlockedBanner`` — гибрид: начальное состояние и число
рендерит сервер (``approval_outcome`` A/B/C, ``open_blocking_issues_count``),
живое число и словоформу обновляет ``refreshPublicationBanner`` в
``static/js/sync.js``. Здесь закреплены контракты, общие для сервера,
шаблона и клиента: набор открытых статусов, учёт активного переопределения
ГИПа, согласованность словоформ и селекторы ``sync.js``.

Файл выделен из ``test_td3_js_critical.py`` по лимиту 800 строк (решение
владельца Д1, шаг ``fix/js-hygiene``); общие хелперы чтения исходника —
``storage/tests/js_source_helpers.py``. Ни один тест не удалён и не
ослаблен.
"""

import re

from django.test import SimpleTestCase
from django.urls import reverse

from issues.models import Issue
from issues.services import ACTIVE_ISSUE_STATUSES
from issues.templatetags.issue_extras import plural_ru as plural_ru_filter
from storage.domain.outcomes import (
    ACTIVE_ISSUE_STATUSES as DOMAIN_ACTIVE_ISSUE_STATUSES,
)
from storage.domain.services import ru_plural
from storage.tests.js_source_helpers import (
    DOCUMENT_DETAIL_HTML,
    PROJECT_ROOT,
    SYNC_JS,
    TEMPLATE_DIRS,
    array_body,
    function_body,
    read_text,
    static_dom_ids,
    string_items,
    template_id_attributes,
)
from storage.tests.test_json_contracts import JsonContractTestBase

# Известные расхождения клиента с сервером/шаблонами. Записей нет:
# расхождения закрыты шагом fix/js-hygiene. Множества сохранены как
# механизм — новое расхождение валит тест, а запись в множество его
# маскирует и требует удаления после исправления.
KNOWN_OPEN_STATUS_DIVERGENCES = frozenset()
KNOWN_MISSING_DOM_IDS = frozenset()


class PublicationBannerContractTests(SimpleTestCase):
    """``sync.js`` ↔ шаблон: плашка, её счётчик, словоформы и селекторы."""

    def setUp(self):
        self.js = read_text(SYNC_JS)

    def test_publication_banner_counts_only_open_blocking_rows(self):
        """Плашка считает только открытые строки с ``data-blocking="1"``.

        Клиентский набор открытых равен серверному (включая ``DISCUSSION``);
        счётчик пишется в ``[data-open-issues-count]``, ``d-none`` — по нулю
        или при активном переопределении ГИПа. В одном условии ``if``
        обязаны быть обе проверки: открытый статус из ``openStatuses`` и
        ``data-blocking="1"``; удаление любой из них валит тест.
        """
        body = function_body(self.js, 'function refreshPublicationBanner()')
        counted = string_items(array_body(body, 'const openStatuses'))
        self.assertEqual(set(counted), set(ACTIVE_ISSUE_STATUSES))
        counting_guard = re.search(
            r"if\s*\(\s*openStatuses\.indexOf\(row\.dataset\.status\)\s*"
            r"!==\s*-1\s*&&\s*row\.dataset\.blocking\s*===\s*'1'\s*\)",
            body,
        )
        self.assertIsNotNone(
            counting_guard,
            msg='счётчик обязан учитывать и блокирующий флаг, и '
                'принадлежность статуса клиентскому набору открытых '
                'статусов openStatuses',
        )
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

        Решение владельца Д4: два источника правды (серверный ``ru_plural``
        и JS-``ruPlural``) остаются, поэтому согласованность закреплена
        матрицей чисел 1/2/5/11/12/14/21 на обеих сторонах. Правило JS
        извлекается из исходника (пороговые значения) и исполняется здесь
        на Python — расхождение порогов с сервером валит тест. Порядок
        ветвей тоже контракт: ``11–14`` раньше ``mod10 === 1``, а
        ``mod10 === 1`` раньше ``2–4``; проверка идёт по позициям
        извлечённых фрагментов, поэтому перестановка ветвей валит тест.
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
        many_range = re.search(
            r'mod100\s*>=\s*(\d+)\s*&&\s*mod100\s*<=\s*(\d+)', helper,
        )
        one_case = re.search(r'mod10\s*===\s*(\d+)', helper)
        few_range = re.search(
            r'mod10\s*>=\s*(\d+)\s*&&\s*mod10\s*<=\s*(\d+)', helper,
        )
        self.assertIsNotNone(many_range, msg='нет порога 11–14 в ruPlural')
        self.assertIsNotNone(one_case, msg='нет условия mod10 === 1')
        self.assertIsNotNone(few_range, msg='нет порога 2–4 в ruPlural')
        many_low, many_high = (int(value) for value in many_range.groups())
        one_mod = int(one_case.group(1))
        few_low, few_high = (int(value) for value in few_range.groups())
        self.assertEqual((many_low, many_high), (11, 14))
        self.assertEqual(one_mod, 1)
        self.assertEqual((few_low, few_high), (2, 4))

        # Порядок ветвей — часть контракта: 11–14 проверяется раньше
        # mod10 === 1, а mod10 === 1 — раньше 2–4. Позиции берутся у
        # извлечённых фрагментов, а не у номеров строк, поэтому проверка
        # не ломается от переформатирования, но падает от перестановки.
        self.assertLess(
            many_range.start(), one_case.start(),
            msg='ветвь 11–14 должна проверяться раньше mod10 === 1',
        )
        self.assertLess(
            one_case.start(), few_range.start(),
            msg='ветвь mod10 === 1 должна проверяться раньше 2–4',
        )

        def js_ru_plural(number):
            """Правило JS, исполненное по извлечённым из исходника порогам.

            Порядок ветвей — тот же, что в ``sync.js``: 11–14, затем
            ``mod10 === 1``, затем 2–4.
            """
            mod100 = abs(int(number)) % 100
            if many_low <= mod100 <= many_high:
                return js_forms[2]
            mod10 = mod100 % 10
            if mod10 == one_mod:
                return js_forms[0]
            if few_low <= mod10 <= few_high:
                return js_forms[1]
            return js_forms[2]

        expected = {
            1: js_forms[0],
            2: js_forms[1],
            5: js_forms[2],
            11: js_forms[2],
            12: js_forms[2],
            14: js_forms[2],
            21: js_forms[0],
        }
        forms_argument = ','.join(server_forms)
        for count, form in expected.items():
            self.assertEqual(
                js_ru_plural(count), form,
                msg='JS-правило ruPlural разошлось для {0}'.format(count),
            )
            self.assertEqual(
                ru_plural(count, *server_forms), form,
                msg='серверный ru_plural разошёлся с JS для {0}'.format(count),
            )
            self.assertEqual(
                plural_ru_filter(count, forms_argument), form,
                msg='фильтр plural_ru разошёлся с JS для {0}'.format(count),
            )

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

        ``ACTIVE_ISSUE_STATUSES`` (``issues/services.py:38`` =
        ``storage/domain/outcomes.py:12``) — ``NEW``, ``IN_PROGRESS``,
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
                'issues/services.py:38 vs storage/domain/outcomes.py:12',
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
        ``static/js/sync.js:219``, ``#statusTabs``) и ``getElementById`` с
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


class MultilineTemplateCommentTests(JsonContractTestBase):
    """Многострочный комментарий шаблона не протекает в HTML карточки.

    Django-тег ``{# ... #}`` работает только в одну строку: если ``#}``
    нет на той же строке, открывающая строка не вырезается и её текст
    рендерится в HTML как обычный текст. Поэтому многострочные
    пояснения оформляются ``{% comment %} ... {% endcomment %}``.
    """

    def test_document_detail_renders_without_raw_comment_markers(self):
        """HTML карточки не содержит остатков ``{#``/``#}``.

        До исправления многострочные ``{# ... #}`` (плашка публикации и
        workflow-кнопки вьюера) просачивались на страницу текстом
        «Гибридная плашка блокировки» / «Этап 19». Это дефект именно
        многострочного ``{# #}``: DTL вырезает такой комментарий, только
        если ``#}`` стоит на той же строке.
        """
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:document_detail', args=[self.document.pk]),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for marker in ('{#', '#}'):
            self.assertNotIn(
                marker, html,
                msg='в HTML карточки документа остался маркер {0!r}: '
                    'многострочный {{# ... #}} не вырезается Django '
                    'Template Language и рендерится текстом; '
                    'оформляйте его как {{% comment %}} ... '
                    '{{% endcomment %}}'.format(marker),
            )


class TemplateSourceCommentScanTests(SimpleTestCase):
    """Статический скан шаблонов: нет незакрытых в той же строке ``{#``."""

    def test_no_multiline_hash_comment_in_templates(self):
        """Ни в одном шаблоне ``TEMPLATE_DIRS`` нет многострочного ``{#``.

        Признак дефекта — строка с ``{#``, после которой на той же строке
        нет ``#}``. Такой комментарий DTL не вырезает, и его текст
        протекает на страницу (дефект карточки документа). Тест закрывает
        весь класс протечек в репозитории, а не только карточку.
        """
        offenders = []
        scanned = []
        for directory in TEMPLATE_DIRS:
            for path in sorted((PROJECT_ROOT / directory).rglob('*.html')):
                relative_path = path.relative_to(PROJECT_ROOT).as_posix()
                scanned.append(relative_path)
                for number, line in enumerate(
                    read_text(relative_path).splitlines(), start=1,
                ):
                    start = line.find('{#')
                    if start == -1:
                        continue
                    if '#}' not in line[start + 2:]:
                        offenders.append(
                            '{0}:{1}'.format(relative_path, number),
                        )
        self.assertIn(
            DOCUMENT_DETAIL_HTML, scanned,
            msg='обход не дошёл до карточки документа: TEMPLATE_DIRS пуст '
                'или сломан, и тест проверяет пустое множество файлов — '
                'это не отсутствие дефектов, а неработающий сторож',
        )
        self.assertEqual(
            offenders, [],
            msg='многострочный {# ... #} не вырезается Django Template '
                'Language и рендерится текстом; замените на '
                '{% comment %} ... {% endcomment %}. Файлы и строки: '
                + ', '.join(offenders),
        )
