"""М-4-UI-3-fix-3: липкий фильтр-бар и пагинация писем по 100.

Блок 1 — wiring-тесты sticky фильтр-бара:
- `.mail-filter-bar` (первичный ряд реестра и GET-форма очереди) —
  `position: sticky; top: var(--topbar-h)`, непрозрачный фон, z 1038;
- sticky-thead очереди встаёт ниже бара: `top = topbar + --mail-filter-bar-h`;
- на мобильном (< 1260px) thead не липкий — осознанное решение;
- критический слой продублирован инлайном в оба шаблона;
- версии CSS/JS `?v=20261206-m4ui3-fix3`.

Блок 2 — пагинация:
- реестр и очередь — 100 писем на страницу, `?page=N`, Django Paginator;
- фильтры сохраняются в ссылках страниц ({% querystring %});
- «выделить всё»/счётчик — в пределах текущей страницы (< лимита 200);
- редирект после массового действия сохраняет фильтры и страницу;
  опустевшая страница → редирект на последнюю доступную;
- строка пагинации: «Страница X из Y» + Пред/След + номера.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from mail.domain.models import IncomingEmail, Mailbox
from mail.tests.base import MailTestBase


def _read(relative: str) -> str:
    return (Path(settings.BASE_DIR) / relative).read_text(encoding='utf-8')


def _css_block(css: str, selector: str) -> str:
    match = re.search(rf'{re.escape(selector)}\s*\{{([^}}]*)\}}', css)
    assert match is not None, selector
    return match.group(1)


# ---------------------------------------------------------------------------
# Блок 1. Sticky фильтр-бар
# ---------------------------------------------------------------------------


class StickyFilterBarTests(MailTestBase):
    """CSS-контракт липкого фильтр-бара и смещения thead."""

    def test_filter_bar_is_sticky_below_topbar(self):
        css = _read('static/css/redesign.css')
        block = _css_block(css, '.mail-filter-bar')
        self.assertIn('position: sticky', block)
        self.assertIn('position: -webkit-sticky', block)
        self.assertIn('top: var(--topbar-h)', block)
        self.assertIn('z-index: var(--z-mail-filter-bar)', block)

    def test_filter_bar_background_is_opaque(self):
        css = _read('static/css/redesign.css')
        block = _css_block(css, '.mail-filter-bar')
        self.assertIn('background: var(--c-bg-app)', block)
        self.assertNotIn('background: transparent', block)

    def test_filter_bar_z_index_is_between_head_and_panel(self):
        css = _read('static/css/redesign.css')
        values = {}
        for token in (
            '--z-topbar',
            '--z-mail-sticky-head',
            '--z-mail-filter-bar',
            '--z-mail-bulk-panel',
            '--z-mail-thead',
        ):
            match = re.search(rf'{re.escape(token)}:\s*(\d+)', css)
            self.assertIsNotNone(match, token)
            values[token] = int(match.group(1))
        self.assertEqual(values['--z-mail-filter-bar'], 1038)
        self.assertGreater(
            values['--z-mail-sticky-head'], values['--z-mail-filter-bar'],
        )
        self.assertGreater(
            values['--z-mail-filter-bar'], values['--z-mail-bulk-panel'],
        )
        self.assertGreater(
            values['--z-mail-bulk-panel'], values['--z-mail-thead'],
        )
        self.assertGreater(
            values['--z-topbar'], values['--z-mail-sticky-head'],
        )

    def test_thead_top_is_below_filter_bar(self):
        css = _read('static/css/redesign.css')
        block = _css_block(css, '[data-role="mail-queue-table"] thead th')
        self.assertIn(
            'top: calc(var(--topbar-h) + var(--mail-filter-bar-h))', block,
        )

    def test_filter_bar_height_variable_defined_for_desktop_and_mobile(self):
        css = _read('static/css/redesign.css')
        desktop = re.search(r'--mail-filter-bar-h:\s*64px', css)
        mobile = re.search(
            r'@media \(max-width: 767\.98px\)\s*\{\s*:root\s*\{([^}]*)\}',
            css,
        )
        self.assertIsNotNone(desktop)
        self.assertIsNotNone(mobile)
        self.assertIn('--mail-filter-bar-h: 140px', mobile.group(1))

    def test_thead_sticky_only_on_desktop(self):
        css = _read('static/css/redesign.css')
        media_at = css.find('@media (min-width: 1260px)')
        thead_at = css.find('[data-role="mail-queue-table"] thead th')
        self.assertGreaterEqual(media_at, 0)
        self.assertGreater(thead_at, media_at)
        # На мобильном thead не липкий: отдельного sticky-правила вне
        # desktop-медиа нет (единственное — в очереди есть inline-копия
        # в том же медиа).
        self.assertEqual(
            css.count('[data-role="mail-queue-table"] thead th'), 1,
        )

    def test_inline_critical_css_on_both_pages(self):
        self._create_mailbox()
        self.client.force_login(self.gip)
        inbox = self.client.get(reverse('mail:inbox')).content.decode()
        queue = self.client.get(reverse('mail:owner_queue')).content.decode()
        for content in (inbox, queue):
            self.assertIn('--mail-filter-bar-h: 64px', content)
            self.assertIn('--z-mail-filter-bar: 1038', content)
            self.assertIn('position: sticky', content)
            self.assertIn('top: var(--topbar-h, 56px)', content)
        self.assertIn('.mail-filter-bar', inbox)
        self.assertIn('[data-role="mail-queue-filters"]', queue)
        self.assertIn(
            'calc(var(--topbar-h, 56px) + var(--mail-filter-bar-h))', queue,
        )

    def test_js_syncs_filter_bar_height(self):
        source = _read('static/js/mail_bulk.js')
        self.assertIn('--mail-filter-bar-h', source)
        self.assertIn('syncFilterBarHeight', source)
        self.assertIn('ResizeObserver', source)
        self.assertIn('__mailFilterBarSync', source)

    def test_registry_and_queue_markup_has_filter_bar(self):
        self._create_mailbox()
        self.client.force_login(self.gip)
        inbox = self.client.get(reverse('mail:inbox')).content.decode()
        queue = self.client.get(reverse('mail:owner_queue')).content.decode()
        # Якорь — data-role, а не дословная строка классов: состав классов
        # ряда меняется (М-4-UI-3-fix-3 добавил mail-filter-bar), контракт
        # «это основной ряд фильтров» держится на data-role
        # (образец — _primary_row в test_m4ui2afix2.py).
        primary = re.search(
            r'<div\b[^>]*\bdata-role="mail-filter-bar"[^>]*>', inbox,
        )
        self.assertIsNotNone(primary, 'основной ряд фильтров не найден')
        for css_class in (
            'mail-filters__row', 'mail-filters__primary', 'mail-filter-bar',
        ):
            self.assertIn(css_class, primary.group(0))
        self.assertIn('data-role="mail-filter-bar"', inbox)
        form = re.search(
            r'<form[^>]*data-role="mail-queue-filters"[^>]*>', queue,
        )
        self.assertIsNotNone(form)
        self.assertIn('mail-filter-bar', form.group(0))

    def test_versions_bumped_to_fix3(self):
        for relative in (
            'storage/adapters/templates/storage/base.html',
            'storage/adapters/templates/registration/login.html',
            'mail/templates/mail/inbox.html',
            'mail/templates/mail/queue.html',
        ):
            self.assertIn('20261206-m4ui3-fix3', _read(relative))

    def _create_mailbox(self):
        return Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email=f'sticky-{self._testMethodName[:20]}@a.example.ru',
        )


# ---------------------------------------------------------------------------
# Блок 2. Пагинация
# ---------------------------------------------------------------------------


class RegistryPageSizeTests(MailTestBase):
    """Реестр: 100 писем на страницу, фильтры и страница в ссылках."""

    PAGE_SIZE = 100

    def setUp(self):
        super().setUp()
        now = timezone.now()
        IncomingEmail.objects.bulk_create([
            IncomingEmail(
                company=self.company,
                email_account=self.account,
                message_id=f'fix3-reg-{index}@example.ru',
                subject=f'Письмо реестра {index}',
                sender_email='pager@example.ru',
                received_at=now,
                status=IncomingEmail.Status.NEW,
            )
            for index in range(self.PAGE_SIZE + 1)
        ])
        self.client.force_login(self.gip)

    def test_page_size_is_100(self):
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_size'], self.PAGE_SIZE)
        self.assertEqual(len(response.context['emails']), self.PAGE_SIZE)
        self.assertEqual(response.context['paginator'].count, self.PAGE_SIZE + 1)
        self.assertEqual(response.context['page_obj'].number, 1)

    def test_second_page_has_remainder(self):
        response = self.client.get(reverse('mail:inbox'), {'page': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual(len(response.context['emails']), 1)

    def test_filters_preserved_in_page_links(self):
        response = self.client.get(
            reverse('mail:inbox'), {'status': 'new', 'sort': 'date_asc'},
        )
        content = html.unescape(response.content.decode())
        hrefs = re.findall(r'href="([^"]*page=2[^"]*)"', content)
        self.assertTrue(hrefs)
        self.assertTrue(
            any('status=new' in href and 'sort=date_asc' in href for href in hrefs),
            hrefs,
        )

    def test_pagination_row_has_summary_and_numbers(self):
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertIn('data-role="mail-pagination"', content)
        self.assertIn('Страница 1 из 2', content)
        self.assertIn('mail-pagination__number', content)
        self.assertIn('‹ Пред', content)
        self.assertIn('След ›', content)

    def test_selection_is_limited_to_current_page(self):
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertEqual(
            content.count('data-role="mail-row-check"'), self.PAGE_SIZE,
        )
        self.assertLess(self.PAGE_SIZE, 200)

    def test_out_of_range_page_redirects_to_last(self):
        response = self.client.get(reverse('mail:inbox'), {'page': 99})
        self.assertEqual(response.status_code, 302)
        self.assertIn('page=2', response['Location'])

    def test_bulk_redirect_keeps_filters_and_moves_to_last_page(self):
        # На второй странице одно письмо. После пометки «спам» под
        # фильтром status=new остаётся 100 писем — ровно одна страница.
        last_page_pk = (
            IncomingEmail.objects.order_by('pk').values_list('pk', flat=True).first()
        )
        response = self.client.post(
            reverse('mail:bulk_spam'),
            {
                'ids': [last_page_pk],
                'next': '/mail/?status=new&page=2',
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        final_url = response.redirect_chain[-1][0]
        self.assertIn('status=new', final_url)
        self.assertIn('page=1', final_url)
        self.assertEqual(response.context['page_obj'].number, 1)
        self.assertEqual(
            IncomingEmail.objects.get(pk=last_page_pk).status,
            IncomingEmail.Status.SPAM,
        )


class QueuePageSizeTests(MailTestBase):
    """Очередь: 100 писем на страницу, фильтры в ссылках."""

    PAGE_SIZE = 100

    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='fix3-queue@a.example.ru',
        )
        now = timezone.now()
        IncomingEmail.objects.bulk_create([
            IncomingEmail(
                company=self.company,
                mailbox=self.mailbox,
                message_id=f'fix3-queue-{index}@example.ru',
                subject=f'Письмо очереди {index}',
                sender_email='zakaz@example.ru',
                received_at=now,
                status=IncomingEmail.Status.NEW,
            )
            for index in range(self.PAGE_SIZE + 1)
        ])
        self.client.force_login(self.gip)

    def test_queue_page_size_is_100(self):
        response = self.client.get(reverse('mail:owner_queue'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_size'], self.PAGE_SIZE)
        self.assertEqual(len(response.context['emails']), self.PAGE_SIZE)
        self.assertEqual(
            response.context['paginator'].count, self.PAGE_SIZE + 1,
        )

    def test_queue_second_page_has_remainder(self):
        response = self.client.get(
            reverse('mail:owner_queue'), {'page': 2},
        )
        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual(len(response.context['emails']), 1)

    def test_queue_filters_preserved_in_page_links(self):
        response = self.client.get(
            reverse('mail:owner_queue'),
            {'status': 'new', 'sender': 'zakaz'},
        )
        content = html.unescape(response.content.decode())
        hrefs = re.findall(r'href="([^"]*page=2[^"]*)"', content)
        self.assertTrue(hrefs)
        self.assertTrue(
            any('status=new' in href and 'sender=zakaz' in href for href in hrefs),
            hrefs,
        )

    def test_queue_pagination_row_rendered(self):
        content = self.client.get(reverse('mail:owner_queue')).content.decode()
        self.assertIn('data-role="mail-pagination"', content)
        self.assertIn('Страница 1 из 2', content)
        self.assertIn('Всего писем: 101', content)

    def test_queue_selection_is_limited_and_reset(self):
        content = self.client.get(
            reverse('mail:owner_queue'), {'page': 2},
        ).content.decode()
        self.assertEqual(content.count('data-role="mail-row-check"'), 1)
        self.assertFalse(re.search(r'data-role="mail-row-check"[^>]*checked', content))
        self.assertRegex(
            content, r'data-role="mail-bulk-panel"[^>]*\shidden(\s|>)',
        )

    def test_queue_empty_page_after_bulk_redirects_to_last(self):
        # Вторая страница очереди — одно письмо; после «спама» очередь
        # сокращается до 100 писем и страница 2 исчезает.
        last_page_pk = (
            IncomingEmail.objects.order_by('pk').values_list('pk', flat=True).first()
        )
        response = self.client.post(
            reverse('mail:bulk_spam'),
            {'ids': [last_page_pk], 'next': '/mail/queue/?page=2'},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        final_url = response.redirect_chain[-1][0]
        self.assertIn('/mail/queue/', final_url)
        self.assertIn('page=1', final_url)
        self.assertEqual(response.context['page_obj'].number, 1)


class HtmxBulkNextTests(MailTestBase):
    """HTMX-своп фильтров обновляет next массового действия (fix-3)."""

    def test_htmx_filter_swap_updates_bulk_next(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:inbox') + '?status=new',
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('id="mailBulkNext"', content)
        self.assertIn('hx-swap-oob="true"', content)
        self.assertIn('/mail/?status=new', content)


class PaginationPartialTests(TestCase):
    """Общий шаблон пагинации: без номеров при > 7 страницах."""

    def test_partial_has_prev_next_and_conditional_numbers(self):
        source = _read('mail/templates/mail/_pagination.html')
        self.assertIn('Страница {{ page_obj.number }} из', source)
        self.assertIn('page_obj.paginator.num_pages <= 7', source)
        self.assertIn('page_obj.has_previous', source)
        self.assertIn('page_obj.has_next', source)
        self.assertIn("{% querystring page=", source)
