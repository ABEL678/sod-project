"""P-5b: полировка UI почтового контура по замечаниям приёмки.

Проверяется:
- уверенность категории в форме: «0.1» и «0,1» — оба формата;
  нечисловое/вне [0, 1] — человекочитаемая ошибка без технического текста;
- реестр: название категории из справочника БД, код — вторичной меткой;
  старая/отсутствующая категория показывается как есть, без падения;
- дашборд: пустые состояния с пояснением и действием, подпись
  «контрольный набор в метриках не учитывается», нет служебного «К10»;
- метка контрольного набора: реестр — «Контрольный набор», карточка —
  «Контрольный набор» + русское название золотой категории из БД.
"""

from __future__ import annotations

from django.urls import reverse

from mail.domain.models import EmailCategory, IncomingEmail
from mail.domain.services import (
    parse_category_confidence,
    set_email_category,
)
from mail.tests.base import MailTestBase


class CategoryConfidenceValidationTests(MailTestBase):
    """Пункт 2 приёмки: оба разделителя и человекочитаемая ошибка."""

    def _post_confidence(self, value: str):
        email, _ = self._create_email(f'mid-p5b-conf-{value}@example.ru')
        url = reverse('mail:email_category', args=[email.pk])
        response = self.client.post(
            url,
            {'category': 'INFO', 'category_confidence': value},
            follow=True,
        )
        email.refresh_from_db()
        return email, response

    def test_confidence_accepts_dot_and_comma(self):
        """0.1 и 0,1 сохраняются одинаково (нормализация разделителя)."""
        self.client.force_login(self.mail_operator)
        for index, value in enumerate(('0.1', '0,1')):
            email, response = self._post_confidence(value)
            self.assertEqual(response.status_code, 200, value)
            self.assertEqual(email.category, 'INFO', value)
            self.assertAlmostEqual(email.category_confidence, 0.1, places=6)

    def test_invalid_confidence_banner_is_human_readable(self):
        """Ошибка — «Уверенность — число от 0 до 1», без float()/ValueError."""
        self.client.force_login(self.mail_operator)
        for value in ('abc', '1,5', '2', '0,1,2'):
            email, response = self._post_confidence(value)
            content = response.content.decode()
            self.assertEqual(response.status_code, 200, value)
            self.assertIn('Уверенность — число от 0 до 1', content, value)
            for leak in ('could not convert', 'invalid literal', 'ValueError', 'float()'):
                self.assertNotIn(leak, content, value)
            self.assertIsNone(email.category, value)
            self.assertIsNone(email.category_confidence, value)

    def test_parse_helper_normalizes_and_rejects(self):
        self.assertEqual(parse_category_confidence('0,1'), 0.1)
        self.assertEqual(parse_category_confidence(' 0.25 '), 0.25)
        self.assertIsNone(parse_category_confidence(''))
        self.assertIsNone(parse_category_confidence(None))
        for bad in ('abc', '1,5'):
            with self.assertRaisesMessage(
                ValueError, 'Уверенность — число от 0 до 1',
            ):
                parse_category_confidence(bad)


class RegistryCategoryDisplayTests(MailTestBase):
    """Пункт 3 приёмки: человекочитаемая категория в реестре."""

    def test_registry_shows_title_from_db_and_code_as_secondary(self):
        EmailCategory.objects.create(
            code='CUSTOM_UI',
            title='Своя категория из БД',
            is_active=True,
            sort_order=1,
        )
        email, _ = self._create_email('mid-p5b-cat-title@example.ru')
        set_email_category(self.mail_operator, email.pk, 'CUSTOM_UI')

        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn(
            'data-role="mail-category-title">Своя категория из БД</span>',
            content,
        )
        # Код — вторичной меткой с тултипом, а не вместо названия.
        self.assertIn('title="Код категории: CUSTOM_UI"', content)
        self.assertIn('· CUSTOM_UI', content)

    def test_inactive_category_shown_as_is_without_crash(self):
        """Письмо со старой (отключённой) категорией: 200 и подпись видна."""
        EmailCategory.objects.create(
            code='LEGACY_CAT',
            title='Старая категория',
            is_active=False,
            sort_order=1,
        )
        email, _ = self._create_email('mid-p5b-cat-legacy@example.ru')
        IncomingEmail.objects.filter(pk=email.pk).update(category='LEGACY_CAT')

        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Старая категория', content)
        self.assertIn('LEGACY_CAT', content)

    def test_category_missing_from_catalog_shown_as_code(self):
        """Кода нет в справочнике вовсе — показываем как есть, без 500."""
        email, _ = self._create_email('mid-p5b-cat-missing@example.ru')
        IncomingEmail.objects.filter(pk=email.pk).update(category='GONE_CODE')

        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('GONE_CODE', content)


class DashboardUiPolishTests(MailTestBase):
    """Пункты 4–5 приёмки: пустые состояния и служебные субтитры."""

    def test_empty_dashboard_explains_and_offers_actions(self):
        self.client.force_login(self.mail_operator)
        response = self.client.get(reverse('mail:dashboard'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('За период писем не было — проверьте сбор почты.', content)
        self.assertIn(
            'Категории ещё не проставлялись — обработайте очередь «Подтвердить».',
            content,
        )
        self.assertIn('?pending=1', content)
        self.assertIn('контрольный набор в метриках не учитывается', content)
        # Вместо «—»/«нет данных» — пояснение.
        self.assertNotIn('нет данных', content)
        self.assertNotIn('metric-manual-share-value', content)

    def test_dashboard_has_no_service_subtitle_k10(self):
        self.client.force_login(self.mail_operator)
        content = self.client.get(reverse('mail:dashboard')).content.decode()
        self.assertNotIn('Почтовый контур', content)
        self.assertNotIn('К10', content)
        self.assertIn('за последние 7 дней', content)

    def test_inbox_caption_without_k10(self):
        self.client.force_login(self.developer)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertNotIn('(К10)', content)
        self.assertNotIn('Реестр внешней корреспонденции (К10)', content)
        self.assertIn(
            'Подсказка LLM применяется только после подтверждения человеком.',
            content,
        )


class ControlSetLabelsTests(MailTestBase):
    """Пункт 6 приёмки: метка контрольного набора в реестре и карточке."""

    def _control_email(self):
        email, _ = self._create_email('mid-p5b-control@example.ru')
        IncomingEmail.objects.filter(pk=email.pk).update(
            is_control_set=True,
            control_gold_category='INFO',
        )
        email.refresh_from_db()
        return email

    def test_registry_label_control_set(self):
        self._control_email()
        self.client.force_login(self.developer)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertIn('data-role="mail-control-set"', content)
        self.assertIn('Контрольный набор', content)
        self.assertNotIn('gold', content)

    def test_card_label_control_set_with_russian_gold_title(self):
        email = self._control_email()
        self.client.force_login(self.mail_operator)
        content = self.client.get(
            reverse('mail:email_card', args=[email.pk]),
        ).content.decode()
        self.assertIn(
            'Контрольный набор · Информационное, без действия', content,
        )
        self.assertNotIn('gold', content)
        self.assertNotIn('gold:', content)
