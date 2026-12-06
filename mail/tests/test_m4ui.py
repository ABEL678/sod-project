"""М-4-UI: реестр писем — фильтры, сортировка, русские названия категорий.

Только вьюхи/шаблоны/справочник названий; домен и модели не менялись.
М-4-UI-2: поиск по теме/тексту, выгрузка оригинала .eml, пагинация,
фильтры очереди подтверждения и проверка подключения из списка ящиков.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from unittest import mock
from urllib.parse import unquote

from django.urls import reverse
from django.utils import timezone

from mail.domain.models import IncomingEmail, Mailbox
from mail.ports.mail_transport import MailConnectionError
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


class RegistrySearchTests(MailTestBase):
    """М-4-UI-2, п. 1: поиск по теме и текстовому телу (icontains)."""

    def setUp(self):
        super().setUp()
        self.gpzu, _ = self._create_email(
            'm4ui2-search-gpzu@example.ru',
            subject='Запрос ГПЗУ по объекту «Северный»',
            body_text='Просим выдать технические условия на подключение.',
        )
        self.other, _ = self._create_email(
            'm4ui2-search-other@example.ru',
            subject='Совещание по графику',
            body_text='Перенос совещания на пятницу.',
        )
        self.client.force_login(self.gip)

    def _pks(self, **params):
        response = self.client.get(reverse('mail:inbox'), params)
        self.assertEqual(response.status_code, 200)
        return [email.pk for email in response.context['emails']]

    def test_search_by_subject_substring(self):
        self.assertEqual(self._pks(q='гпзу'), [self.gpzu.pk])

    def test_search_by_body_substring(self):
        self.assertEqual(self._pks(q='технические условия'), [self.gpzu.pk])

    def test_search_is_case_insensitive(self):
        self.assertEqual(self._pks(q='ЗАПРОС ГПЗУ'), [self.gpzu.pk])
        self.assertEqual(self._pks(q='ПЕРЕНОС'), [self.other.pk])

    def test_empty_search_returns_all_emails(self):
        self.assertEqual(
            set(self._pks(q='   ')), {self.gpzu.pk, self.other.pk},
        )

    def test_search_input_and_active_chip_present(self):
        response = self.client.get(reverse('mail:inbox'), {'q': 'гпзу'})
        content = response.content.decode()
        self.assertIn('mailSearchFilter', content)
        self.assertIn('Поиск', content)
        self.assertIn('data-role="mail-filter-chip" data-filter="q"', content)
        self.assertIn('Поиск:', content)


class OriginalEmlDownloadTests(MailTestBase):
    """М-4-UI-2, п. 2: «Скачать оригинал .eml» с проверкой прав."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email(
            'm4ui2-original@example.ru',
            raw_bytes=(
                b'From: zakaz@example.ru\r\n'
                b'Subject: Original\r\n\r\nbody'
            ),
        )
        self.url = reverse('mail:email_original', args=[self.email.pk])

    def test_download_returns_raw_bytes_and_content_type(self):
        self.client.force_login(self.developer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'message/rfc822')
        self.assertEqual(
            b''.join(response.streaming_content),
            b'From: zakaz@example.ru\r\nSubject: Original\r\n\r\nbody',
        )

    def test_filename_is_registered_no_with_eml_extension(self):
        self.client.force_login(self.developer)
        disposition = unquote(self.client.get(self.url)['Content-Disposition'])
        self.assertIn(f'{self.email.registered_no}.eml', disposition)

    def test_filename_normalizes_unsafe_characters(self):
        IncomingEmail.objects.filter(pk=self.email.pk).update(
            registered_no='П-26-7 / 8',
        )
        self.client.force_login(self.developer)
        disposition = unquote(self.client.get(self.url)['Content-Disposition'])
        self.assertIn('П-26-7-8.eml', disposition)
        self.assertNotIn('П-26-7 / 8.eml', disposition)

    def test_foreign_company_gets_404(self):
        self.client.force_login(self.other_gip)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_card_contains_download_link(self):
        self.client.force_login(self.gip)
        content = self.client.get(
            reverse('mail:email_card', args=[self.email.pk]),
        ).content.decode()
        self.assertIn(self.url, content)
        self.assertIn('Скачать оригинал .eml', content)

    def test_missing_raw_file_returns_404(self):
        IncomingEmail.objects.filter(pk=self.email.pk).update(raw_file='')
        self.client.force_login(self.gip)
        self.assertEqual(self.client.get(self.url).status_code, 404)


class RegistryPaginationTests(MailTestBase):
    """М-4-UI-3-fix-3: 100 писем/страница, фильтры в ссылках страниц."""

    PAGE_SIZE = 100

    def setUp(self):
        super().setUp()
        now = timezone.now()
        IncomingEmail.objects.bulk_create([
            IncomingEmail(
                company=self.company,
                email_account=self.account,
                message_id=f'm4ui2-page-{index}@example.ru',
                subject=f'Письмо пагинации {index}',
                sender_email='pager@example.ru',
                received_at=now,
                status=IncomingEmail.Status.NEW,
            )
            for index in range(self.PAGE_SIZE + 1)
        ])
        self.client.force_login(self.gip)

    def test_first_page_has_page_size_emails(self):
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['emails']), self.PAGE_SIZE)
        self.assertEqual(response.context['paginator'].count, self.PAGE_SIZE + 1)
        self.assertEqual(response.context['page_obj'].number, 1)

    def test_second_page_has_remainder(self):
        response = self.client.get(reverse('mail:inbox'), {'page': 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['emails']), 1)
        self.assertEqual(response.context['page_obj'].number, 2)

    def test_filter_params_preserved_in_page_links(self):
        response = self.client.get(
            reverse('mail:inbox'),
            {'status': 'new', 'sort': 'date_asc'},
        )
        content = html.unescape(response.content.decode())
        hrefs = re.findall(r'href="([^"]*page=2[^"]*)"', content)
        self.assertTrue(hrefs, 'нет ссылки на вторую страницу')
        self.assertTrue(
            any('status=new' in href and 'sort=date_asc' in href for href in hrefs),
            hrefs,
        )

    def test_pagination_markup_present(self):
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertIn('data-role="mail-pagination"', content)
        self.assertIn('Страница 1 из 2', content)
        self.assertIn('Всего писем: 101', content)

    def test_out_of_range_page_redirects_to_last_page(self):
        # М-4-UI-3-fix-3: страница за пределами выборки (в т.ч. опустевшая
        # после массового действия) — редирект на последнюю доступную.
        response = self.client.get(reverse('mail:inbox'), {'page': 99})
        self.assertEqual(response.status_code, 302)
        self.assertIn('page=2', response['Location'])

        response = self.client.get(
            reverse('mail:inbox'), {'page': 99}, follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual(len(response.context['emails']), 1)

    def test_invalid_page_returns_first_page(self):
        response = self.client.get(reverse('mail:inbox'), {'page': 'abc'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_obj'].number, 1)


class SmallRegistryPaginationTests(MailTestBase):
    """Меньше страницы (100) — пагинация не выводится (один полный список)."""

    def test_no_pagination_below_page_size(self):
        self._create_email('m4ui2-small-1@example.ru')
        self._create_email('m4ui2-small-2@example.ru')
        self.client.force_login(self.gip)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertNotIn('data-role="mail-pagination"', content)
        self.assertIn('Всего писем: 2', content)


class QueueFilterTests(MailTestBase):
    """М-4-UI-2, п. 4: фильтры очереди — статус/категория/отправитель."""

    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='gip-queue@example.ru',
        )
        self.hinted = self._queue_email(
            'm4ui2-q-hinted@example.ru',
            subject='Поручение по объекту',
            sender_email='zakaz@example.ru',
            sender_name='Заказчик ООО',
            suggested_category='IRD_REQUEST',
            suggested_object=self.project,
        )
        self.plain = self._queue_email(
            'm4ui2-q-plain@example.ru',
            subject='Информационное письмо',
            sender_email='podrad@example.ru',
            sender_name='Подрядчик Плюс',
            status=IncomingEmail.Status.CLASSIFIED,
            category='INFO',
        )
        self.other_owner_mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.other_gip,
            email='other-queue@example.ru',
        )
        self.foreign = self._queue_email(
            'm4ui2-q-foreign@example.ru',
            subject='Чужой ящик',
            mailbox=self.other_owner_mailbox,
        )
        self.client.force_login(self.gip)

    def _queue_email(self, message_id, *, mailbox=None, **kwargs):
        defaults = {
            'subject': 'Письмо очереди',
            'sender_email': 'sender@example.ru',
            'sender_name': 'Отправитель',
            'status': IncomingEmail.Status.NEW,
        }
        defaults.update(kwargs)
        return IncomingEmail.objects.create(
            company=self.company,
            mailbox=mailbox or self.mailbox,
            message_id=message_id,
            received_at=timezone.now(),
            **defaults,
        )

    def _pks(self, **params):
        response = self.client.get(reverse('mail:owner_queue'), params)
        self.assertEqual(response.status_code, 200)
        return [email.pk for email in response.context['emails']]

    def test_status_filter(self):
        self.assertEqual(
            self._pks(status='classified'), [self.plain.pk],
        )

    def test_category_filter_matches_hint_or_confirmed(self):
        # Подсказка LLM (у письма ещё нет подтверждённой категории).
        self.assertEqual(self._pks(category='IRD_REQUEST'), [self.hinted.pk])
        # Подтверждённая категория — тоже попадает в фильтр.
        self.assertEqual(self._pks(category='INFO'), [self.plain.pk])

    def test_sender_filter_by_address_and_name(self):
        self.assertEqual(self._pks(sender='zakaz@'), [self.hinted.pk])
        self.assertEqual(self._pks(sender='Подрядчик'), [self.plain.pk])

    def test_filter_controls_present(self):
        content = self.client.get(reverse('mail:owner_queue')).content.decode()
        for marker in (
            'mailQueueFiltersForm', 'mailQueueStatusFilter',
            'mailQueueCategoryFilter', 'mailQueueSenderFilter',
            'Применить', 'Сбросить',
        ):
            self.assertIn(marker, content)
        self.assertIn(
            f'action="{reverse("mail:owner_queue")}"', content,
        )

    def test_foreign_owner_email_never_in_queue(self):
        self.assertNotIn(self.foreign.pk, self._pks())
        self.assertNotIn(self.foreign.pk, self._pks(sender='sender@example.ru'))


class QueueBadgeTests(MailTestBase):
    """М-4-UI-2, п. 4: бейджи «без подсказки / без объекта»."""

    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='gip-badges@example.ru',
        )
        IncomingEmail.objects.create(
            company=self.company,
            mailbox=self.mailbox,
            message_id='m4ui2-badge-plain@example.ru',
            subject='Без подсказки и объекта',
            received_at=timezone.now(),
        )
        IncomingEmail.objects.create(
            company=self.company,
            mailbox=self.mailbox,
            message_id='m4ui2-badge-full@example.ru',
            subject='С подсказкой и объектом',
            received_at=timezone.now(),
            suggested_category='INFO',
            suggested_object=self.project,
        )
        self.client.force_login(self.gip)

    def test_no_hint_badge_present(self):
        content = self.client.get(reverse('mail:owner_queue')).content.decode()
        self.assertIn('data-role="mail-no-hint-badge"', content)
        self.assertIn('без подсказки', content)

    def test_no_object_badge_present(self):
        content = self.client.get(reverse('mail:owner_queue')).content.decode()
        self.assertIn('data-role="mail-no-object-badge"', content)
        self.assertIn('без объекта', content)
        # У письма с подсказкой объекта бейдж не выводится.
        self.assertEqual(content.count('data-role="mail-no-object-badge"'), 1)


class MailboxListCheckTests(MailTestBase):
    """М-4-UI-2, п. 5: «Проверить подключение» из списка ящиков."""

    class FakeTransport:
        def __init__(self, error=None):
            self.error = error
            self.calls = 0

        def check_connection(self, mailbox):
            self.calls += 1
            if self.error is not None:
                raise self.error
            return True

    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='gip-check@example.ru',
            host='imap.a.example.ru',
            login='gip@a.example.ru',
            secret='top-secret-pass',
        )
        self.unconfigured = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='gip-no-imap@example.ru',
        )
        self.client.force_login(self.gip)

    def test_list_has_check_button_for_configured_mailbox(self):
        content = self.client.get(reverse('mail:mailboxes')).content.decode()
        self.assertIn('Проверить подключение', content)
        self.assertIn(
            f'action="{reverse("mail:mailbox_check", args=[self.mailbox.pk])}"',
            content,
        )
        self.assertEqual(
            content.count('data-role="mail-mailbox-check-list-form"'), 2,
        )

    def test_unconfigured_mailbox_button_disabled(self):
        content = self.client.get(reverse('mail:mailboxes')).content.decode()
        segments = content.split('data-mailbox-id="')
        configured = next(
            segment for segment in segments
            if segment.startswith(str(self.mailbox.pk))
        )
        unconfigured = next(
            segment for segment in segments
            if segment.startswith(str(self.unconfigured.pk))
        )
        self.assertNotIn('disabled', configured)
        self.assertIn('disabled', unconfigured)

    def test_check_action_from_list_redirects_back_to_list(self):
        transport = self.FakeTransport()
        with mock.patch(
            'mail.domain.services.default_mailbox_transport',
            return_value=transport,
        ):
            response = self.client.post(
                reverse('mail:mailbox_check', args=[self.mailbox.pk]),
                {'next': reverse('mail:mailboxes')},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(transport.calls, 1)
        self.assertEqual(
            response.redirect_chain[-1][0], reverse('mail:mailboxes'),
        )
        self.assertIn(
            'Подключение к imap.a.example.ru:993 установлено',
            response.content.decode(),
        )

    def test_check_action_failure_is_message_not_500(self):
        transport = self.FakeTransport(
            error=MailConnectionError('IMAP-аутентификация не пройдена'),
        )
        with mock.patch(
            'mail.domain.services.default_mailbox_transport',
            return_value=transport,
        ):
            response = self.client.post(
                reverse('mail:mailbox_check', args=[self.mailbox.pk]),
                {'next': reverse('mail:mailboxes')},
                follow=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn('не пройдена', response.content.decode())

    def test_foreign_mailbox_check_is_404(self):
        foreign = Mailbox.objects.create(
            company=self.company,
            user=self.other_gip,
            email='other-check@example.ru',
            host='imap.other.example.ru',
            login='other@example.ru',
            secret='other-secret',
        )
        response = self.client.post(
            reverse('mail:mailbox_check', args=[foreign.pk]),
        )
        self.assertEqual(response.status_code, 404)
