"""P-5c: закреплённая шапочная зона реестра почты (действия + фильтры).

Проверяется:
- в разметке реестра есть общий sticky-контейнер, внутри него — панель
  действий и форма фильтров (до таблицы);
- на мобильном фильтры сворачиваются (Bootstrap collapse), на ≥768px
  видны всегда (`d-md-block`);
- в CSS панель sticky под топбаром: top: var(--topbar-h), z-index ниже
  топбара (1045) и выше строк, непрозрачный фон; топбар использует ту же
  переменную высоты.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse

from mail.tests.base import MailTestBase


def _css_rule(css: str, selector: str) -> str:
    """Тело первого CSS-правила для точного селектора (без @media)."""
    match = re.search(
        rf'(?m)^\s*{re.escape(selector)}\s*\{{(?P<body>[^}}]*)\}}',
        css,
    )
    assert match is not None, selector
    return match.group('body')


class StickyRegistryHeaderMarkupTests(MailTestBase):
    """Разметка: действия и фильтры — в одном sticky-контейнере."""

    def test_sticky_head_contains_actions_and_filters_before_table(self):
        self.client.force_login(self.gip)
        content = self.client.get(reverse('mail:inbox')).content.decode()

        head_start = content.index('data-role="mail-sticky-head"')
        filters_start = content.index('data-role="mail-filters"')
        table_start = content.index('data-role="mail-list"')
        self.assertLess(head_start, filters_start)
        self.assertLess(filters_start, table_start)

        block = content[head_start:table_start]
        for marker in (
            'mail-dashboard-link',
            'mail-pending-link',
            'mail-fetch-now',
            'mail-refresh',
            'mailFiltersForm',
        ):
            self.assertIn(marker, block, marker)

    def test_mobile_filters_collapse_and_desktop_always_visible(self):
        self.client.force_login(self.gip)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertIn('mail-filters-toggle', content)
        self.assertIn('data-bs-target="#mailFiltersCollapse"', content)
        self.assertIn('id="mailFiltersCollapse"', content)
        self.assertIn('collapse d-md-block', content)


class StickyRegistryHeaderCssTests(SimpleTestCase):
    """CSS: контракт sticky-панели и общей высоты топбара."""

    def test_mail_sticky_head_css(self):
        css = (Path(settings.BASE_DIR) / 'static/css/redesign.css').read_text(
            encoding='utf-8',
        )
        body = _css_rule(css, '.mail-sticky-head')
        self.assertIn('position: sticky', body)
        self.assertIn('top: var(--topbar-h)', body)
        # Двухчастный контракт слоя: правило ссылается на токен шкалы,
        # а числовое значение объявлено в :root (не литерал в правиле).
        self.assertIn('z-index: var(--z-mail-sticky-head)', body)
        self.assertRegex(
            _css_rule(css, ':root'),
            r'--z-mail-sticky-head\s*:\s*1040\s*;',
        )
        self.assertIn('background: var(--c-bg-app)', body)
        self.assertIn('border-bottom:', body)

    def test_topbar_height_variable_shared_with_panels(self):
        css = (Path(settings.BASE_DIR) / 'static/css/redesign.css').read_text(
            encoding='utf-8',
        )
        self.assertIn('--topbar-h: 56px', css)
        self.assertIn('height: var(--topbar-h)', _css_rule(css, '.topbar'))
        # Самый узкий экран: топбар переносится — переменная увеличена.
        self.assertIn('--topbar-h: 84px', css)
