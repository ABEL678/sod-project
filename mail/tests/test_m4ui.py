"""М-4-UI: реестр писем — фильтры, сортировка, русские названия категорий.

Только вьюхи/шаблоны/справочник названий; домен и модели не менялись.
"""

from __future__ import annotations

from datetime import datetime

from django.urls import reverse
from django.utils import timezone

from mail.domain.models import IncomingEmail
from mail.tests.base import MailTestBase


def _at(day: int, hour: int = 10) -> datetime:
    return timezone.make_aware(datetime(2026, 12, day, hour, 0))


class CategoryFilterTests(MailTestBase):
    """2а: фильтр по подтверждённой категории; подсказка не фильтруется."""

    def setUp(self):
        super().setUp()
        self.doc, _ = self._create_email('m4-cat-doc@example.ru')
        self.doc.category = 'DOC_DELIVERY'
        self.doc.save(update_fields=['category'])
        self.info, _ = self._create_email('m4-cat-info@example.ru')
        self.info.category = 'INFO'
        self.info.save(update_fields=['category'])
        # Письмо без подтверждения: только подсказка LLM.
        self.hint, _ = self._create_email('m4-cat-hint@example.ru')
        self.hint.suggested_category = 'DOC_DELIVERY'
        self.hint.save(update_fields=['suggested_category'])
        self.client.force_login(self.gip)

    def _emails(self, **params):
        response = self.client.get(reverse('mail:inbox'), params)
        self.assertEqual(response.status_code, 200)
        return [email.pk for email in response.context['emails']]

    def test_category_filter_returns_only_confirmed_category(self):
        self.assertEqual(
            self._emails(category='DOC_DELIVERY'), [self.doc.pk],
        )
        self.assertEqual(self._emails(category='INFO'), [self.info.pk])

    def test_unconfirmed_email_visible_only_without_category_filter(self):
        # Пустой фильтр — все письма (включая подсказку).
        self.assertEqual(
            set(self._emails()), {self.doc.pk, self.info.pk, self.hint.pk},
        )
        # С фильтром категории письмо без подтверждения не показывается,
        # даже если подсказка совпадает с выбранной категорией.
        self.assertNotIn(self.hint.pk, self._emails(category='DOC_DELIVERY'))

    def test_category_options_are_russian_titles(self):
        response = self.client.get(reverse('mail:inbox'))
        content = response.content.decode()
        self.assertIn('Передача документов от контрагента', content)
        self.assertIn('Информационное, без действия', content)


class SenderFilterTests(MailTestBase):
    """2б: «От кого» — свободный ввод по адресу/имени + datalist."""

    def setUp(self):
        super().setUp()
        self.zakaz, _ = self._create_email(
            'm4-snd-a@example.ru',
            sender_email='zakaz@example.ru', sender_name='Заказчик ООО',
        )
        self.podrad, _ = self._create_email(
            'm4-snd-b@example.ru',
            sender_email='podrad@example.ru', sender_name='Подрядчик Плюс',
        )
        self.client.force_login(self.gip)

    def _pks(self, value):
        response = self.client.get(reverse('mail:inbox'), {'sender': value})
        self.assertEqual(response.status_code, 200)
        return [email.pk for email in response.context['emails']]

    def test_sender_email_substring(self):
        self.assertEqual(self._pks('zakaz@'), [self.zakaz.pk])
        self.assertEqual(self._pks('podrad@'), [self.podrad.pk])

    def test_sender_name_substring(self):
        self.assertEqual(self._pks('Заказчик'), [self.zakaz.pk])
        self.assertEqual(self._pks('Подрядчик'), [self.podrad.pk])

    def test_sender_options_actual_senders(self):
        response = self.client.get(reverse('mail:inbox'))
        options = response.context['sender_options']
        values = {option['value'] for option in options}
        self.assertIn('zakaz@example.ru', values)
        self.assertIn('podrad@example.ru', values)
        # Чужая компания в подсказках отсутствует.
        self.assertNotIn('inbox@b.example.ru', values)


class ReceivedPeriodFilterTests(MailTestBase):
    """2в: период получения, обе границы включительно, пусто — без границ."""

    def setUp(self):
        super().setUp()
        self.d1, _ = self._create_email(
            'm4-day-1@example.ru', received_at=_at(1),
        )
        self.d2, _ = self._create_email(
            'm4-day-2@example.ru', received_at=_at(2),
        )
        self.d3, _ = self._create_email(
            'm4-day-3@example.ru', received_at=_at(3),
        )
        self.client.force_login(self.gip)

    def _pks(self, **params):
        response = self.client.get(reverse('mail:inbox'), params)
        self.assertEqual(response.status_code, 200)
        return [email.pk for email in response.context['emails']]

    def test_from_bound_inclusive(self):
        self.assertEqual(
            set(self._pks(received_from='2026-12-02')),
            {self.d2.pk, self.d3.pk},
        )

    def test_to_bound_inclusive(self):
        self.assertEqual(
            set(self._pks(received_to='2026-12-02')),
            {self.d1.pk, self.d2.pk},
        )

    def test_both_bounds_one_day(self):
        self.assertEqual(
            self._pks(received_from='2026-12-02', received_to='2026-12-02'),
            [self.d2.pk],
        )

    def test_empty_bounds_no_restriction(self):
        self.assertEqual(
            set(self._pks()), {self.d1.pk, self.d2.pk, self.d3.pk},
        )


class ReceivedSortTests(MailTestBase):
    """2г: сортировка по дате получения — по убыванию дефолт, переключение."""

    def setUp(self):
        super().setUp()
        self.old, _ = self._create_email(
            'm4-sort-old@example.ru', received_at=_at(1),
        )
        self.mid, _ = self._create_email(
            'm4-sort-mid@example.ru', received_at=_at(2),
        )
        self.new, _ = self._create_email(
            'm4-sort-new@example.ru', received_at=_at(3),
        )
        self.client.force_login(self.gip)

    def _pks(self, **params):
        response = self.client.get(reverse('mail:inbox'), params)
        self.assertEqual(response.status_code, 200)
        self.assertIn(response.context['sort'], ('date_desc', 'date_asc'))
        return [email.pk for email in response.context['emails']]

    def test_default_desc(self):
        self.assertEqual(
            self._pks(), [self.new.pk, self.mid.pk, self.old.pk],
        )

    def test_asc(self):
        self.assertEqual(
            self._pks(sort='date_asc'), [self.old.pk, self.mid.pk, self.new.pk],
        )


class CategoryTitlesUiTests(MailTestBase):
    """2д: русские названия категорий в карточке/подтверждении."""

    def test_card_shows_title_and_code(self):
        email, _ = self._create_email('m4-title-card@example.ru')
        email.suggested_category = 'DOC_DELIVERY'
        email.suggested_confidence = 0.9
        email.save(update_fields=['suggested_category', 'suggested_confidence'])
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:email_card', args=[email.pk]))
        content = response.content.decode()
        self.assertIn('Передача документов от контрагента', content)
        self.assertIn('DOC_DELIVERY', content)
        # Код — вторичная мелкая подпись, а не единственное название.
        self.assertNotIn(
            'mail-suggested-code">DOC_DELIVERY</strong>', content,
        )

    def test_confirm_binding_shows_title(self):
        email, _ = self._create_email('m4-title-confirm@example.ru')
        email.suggested_category = 'IRD_REQUEST'
        email.save(update_fields=['suggested_category'])
        # Подтверждение привязки — владелец ящика; суперюзер проходит.
        self.gip.is_superuser = True
        self.gip.save(update_fields=['is_superuser'])
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:confirm_binding', args=[email.pk]),
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Запрос ИРД / исходных данных', content)
        self.assertIn('IRD_REQUEST', content)


class RegistryFilterOptionsTests(MailTestBase):
    """2е (часть): новые контролы присутствуют на странице реестра."""

    def test_filter_controls_present(self):
        self._create_email('m4-options@example.ru')
        self.client.force_login(self.gip)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        for marker in (
            'mailSenderFilter', 'mailReceivedFromFilter',
            'mailReceivedToFilter', 'mailSortFilter', 'mailSenderOptions',
        ):
            self.assertIn(marker, content)
        self.assertIn('От кого', content)
        self.assertIn('Получено с', content)
        self.assertIn('Получено по', content)
        self.assertIn('Сначала новые', content)
