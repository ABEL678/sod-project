"""М-4-UI-2а-fix-2: регресс растянутого фильтр-бара реестра.

Проверяется:

- в основном ряду фильтров нет Bootstrap-сетки (``row``/``col-*``);
- ряд прижат к левому краю, поля не растягиваются
  (``flex: 0 0 <ширина>px``, ``justify-content: flex-start``);
- ряд кнопок действий не прижат вправо (``ms-auto`` убран);
- критический слой правил есть в шаблоне (не зависит от собранной
  статики/кэша), ширины полей — ровно заданные;
- мобильные брейкпоинты прежние (2 колонки ≤767.98px, 1 ≤575.98px);
- версия redesign.css в base.html поднята (сброс кэша).
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from mail.tests.base import MailTestBase


class FilterBarLayoutTests(MailTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.gip)
        self.response = self.client.get(reverse('mail:inbox'))
        self.content = self.response.content.decode()

    def _primary_row(self) -> str:
        # Якорь — data-role, а не дословный class-атрибут: состав классов
        # ряда меняется (М-4-UI-3-fix-3 добавил mail-filter-bar), контракт
        # «это основной ряд фильтров» держится на data-role.
        match = re.search(
            r'<div\b[^>]*\bdata-role="mail-filter-bar"[^>]*>(.*?)</div>\s*<details',
            self.content,
            re.S,
        )
        self.assertIsNotNone(match, 'основной ряд фильтров не найден')
        return match.group(1)

    def test_no_bootstrap_grid_in_primary_row(self):
        row = self._primary_row()
        self.assertNotRegex(row, r'\brow\b')
        self.assertNotRegex(row, r'\bcol-(lg|md|sm|xl)-\d+')

    def test_primary_row_is_left_aligned_flex(self):
        self.assertIn('justify-content: flex-start', self.content)
        self.assertIn('flex-wrap: wrap', self.content)
        self.assertIn('align-items: flex-end', self.content)

    def test_fields_have_fixed_width_without_growth(self):
        for width, field in (
            (220, 'q'),
            (260, 'sender'),
            (240, 'category'),
            (200, 'status'),
            (200, 'sort'),
        ):
            self.assertIn(
                f'.mail-field--{field} {{ flex: 0 0 {width}px; }}',
                self.content,
            )
        self.assertNotIn('flex: 0 1 220px', self.content)

    def test_inputs_fill_their_wrapper(self):
        self.assertIn('.mail-field .form-control', self.content)
        self.assertIn('.mail-field .form-select', self.content)
        self.assertIn('width: 100%', self.content)

    def test_actions_row_starts_from_left(self):
        self.assertNotIn(
            'ms-auto d-flex align-items-center flex-wrap mail-actions',
            self.content,
        )
        self.assertIn(
            'd-flex align-items-center flex-wrap mail-actions',
            self.content,
        )

    def test_mobile_breakpoints_preserved(self):
        self.assertIn('max-width: 767.98px', self.content)
        self.assertIn('max-width: 575.98px', self.content)
        self.assertIn('flex: 1 1 calc(50% - 4px)', self.content)
        self.assertIn('flex: 1 1 100%', self.content)

    def test_css_version_bumped(self):
        # М-4-UI-3-fix-3: версия поднята под sticky фильтр-бар и пагинацию
        # (правки CSS/JS в этой же серии fix-2 → fix-3).
        self.assertIn('redesign.css?v=20261206-m4ui3-fix3', self.content)


class FilterBarCssSourceTests(TestCase):
    def test_redesign_css_has_strict_flex_rules(self):
        css = (
            Path(settings.BASE_DIR) / 'static' / 'css' / 'redesign.css'
        ).read_text(encoding='utf-8')
        self.assertIn('justify-content: flex-start', css)
        self.assertIn('.mail-field--q { flex: 0 0 220px; }', css)
        self.assertIn('.mail-field--sender { flex: 0 0 260px; }', css)
        self.assertIn('.mail-field--category { flex: 0 0 240px; }', css)
        self.assertIn('.mail-field--status { flex: 0 0 200px; }', css)
        self.assertIn('.mail-field--sort { flex: 0 0 200px; }', css)
        self.assertIn('.mail-field--date { flex: 0 0 140px; }', css)
        self.assertNotIn('.mail-field--q { flex: 0 1 220px; }', css)
        self.assertIn('max-width: 767.98px', css)
        self.assertIn('max-width: 575.98px', css)
