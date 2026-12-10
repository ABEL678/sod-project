"""P-5: очередь «Подтвердить», бейдж-счётчик и карточка письма.

Проверяется:
- очередь = письма с подсказкой LLM без подтверждения человеком
  (архив/спам, контрольный набор и чужая компания не входят);
- фильтр «требует подтверждения» в реестре и признак в строке списка;
- бейдж-счётчик у пункта меню «Почта» — только роли MAIL_OPERATOR_ROLES,
  число писем своей компании;
- карточка: подсказка + «Подтвердить» (пишет category_confirmed_by/at
  через set_email_category) + «Выбрать другую» из справочника БД;
- права: оператор почты (gip/manager/admin) подтверждает, developer/viewer/customer —
  нет; «Запросить подсказку» только ставит письмо в очередь.
"""

from __future__ import annotations

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from mail.domain.classify import (
    classify_email,
    pending_confirmation_filter,
    schedule_email_classify,
)
from mail.domain.models import IncomingEmail
from mail.domain.services import (
    create_incoming_email,
    pending_confirmation_count,
    pending_confirmation_emails,
    set_email_category,
)
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider


class PendingQueueBase(MailTestBase):
    """Одна подсказка в очереди + письма, которые в очередь не входят."""

    def setUp(self):
        super().setUp()
        self.hinted, _ = self._create_email('mid-pend-hint@example.ru')
        self._hint(self.hinted)

        self.confirmed, _ = self._create_email('mid-pend-conf@example.ru')
        self._hint(self.confirmed)
        set_email_category(self.mail_operator, self.confirmed.pk, 'INFO')

        self.plain, _ = self._create_email('mid-pend-plain@example.ru')

        self.control, _ = self._create_email('mid-pend-control@example.ru')
        self._hint(self.control)
        IncomingEmail.objects.filter(pk=self.control.pk).update(
            is_control_set=True,
        )

        self.archived, _ = self._create_email('mid-pend-arch@example.ru')
        self._hint(self.archived)
        IncomingEmail.objects.filter(pk=self.archived.pk).update(
            status=IncomingEmail.Status.ARCHIVED,
        )

        self.other, _ = create_incoming_email(
            self.other_account,
            self._raw('mid-pend-other@example.ru', subject='Чужая подсказка'),
        )
        self._hint(self.other)

    def _hint(self, email, category='IRD_REQUEST', confidence=0.85):
        return classify_email(
            email.pk,
            provider=ScriptedProvider([{
                'category': category, 'confidence': confidence,
            }]),
        )


class PendingQueueServiceTests(PendingQueueBase):
    """Очередь на уровне сервисов (без HTTP)."""

    def test_queue_contains_only_unconfirmed_hints(self):
        self.assertEqual(pending_confirmation_count(self.company), 1)
        emails = list(pending_confirmation_emails(self.company))
        self.assertEqual([email.pk for email in emails], [self.hinted.pk])

    def test_queue_filter_excludes_control_archived_and_other_company(self):
        queryset = pending_confirmation_filter(
            IncomingEmail.objects.filter(company=self.company),
        )
        ids = set(queryset.values_list('pk', flat=True))
        self.assertIn(self.hinted.pk, ids)
        self.assertNotIn(self.confirmed.pk, ids)   # человек подтвердил
        self.assertNotIn(self.plain.pk, ids)       # подсказки нет
        self.assertNotIn(self.control.pk, ids)     # контрольный набор
        self.assertNotIn(self.archived.pk, ids)    # архив — работа закрыта
        self.assertNotIn(self.other.pk, ids)       # чужая компания

    def test_badge_count_is_zero_for_unknown_company(self):
        self.assertEqual(pending_confirmation_count(None), 0)
        self.assertEqual(pending_confirmation_count(self.other_company), 1)

    def test_badge_count_is_single_aggregate(self):
        """Бейдж — не тяжелее одного агрегата на страницу (Спека P5)."""
        with CaptureQueriesContext(connection) as captured:
            count = pending_confirmation_count(self.company)
        self.assertEqual(count, 1)
        self.assertEqual(len(captured), 1)
        self.assertIn('COUNT', captured[0]['sql'].upper())

    def test_row_marker_property_matches_queue_filter(self):
        """Признак в реестре и SQL-очередь — одно правило."""
        queue_ids = set(
            pending_confirmation_filter(
                IncomingEmail.objects.filter(company=self.company),
            ).values_list('pk', flat=True),
        )
        for email in IncomingEmail.objects.filter(company=self.company):
            self.assertEqual(
                email.needs_category_confirmation,
                email.pk in queue_ids,
                email.pk,
            )


class PendingQueueViewsTests(PendingQueueBase):
    """Фильтр реестра, бейдж в топбаре, карточка и права."""

    def test_registry_pending_filter_and_marker(self):
        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'), {'pending': '1'})
        self.assertEqual(response.status_code, 200)
        emails = list(response.context['emails'])
        self.assertEqual([email.pk for email in emails], [self.hinted.pk])
        content = response.content.decode()
        self.assertIn('mail-needs-confirm', content)
        self.assertIn(self.hinted.registered_no, content)
        self.assertNotIn(self.confirmed.registered_no, content)

        # Без фильтра письма видны все (кроме спама), признак — только у
        # письма с неподтверждённой подсказкой.
        response_all = self.client.get(reverse('mail:inbox'))
        self.assertEqual(
            response_all.content.decode().count('mail-needs-confirm'), 1,
        )

    def test_topbar_badge_only_for_mail_roles(self):
        self.client.force_login(self.mail_operator)
        response = self.client.get(reverse('storage:project_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['mail_pending_count'], 1)
        self.assertTrue(response.context['can_view_mail_menu'])
        self.assertIn('mail-pending-badge', response.content.decode())

        # developer — штатная роль, но вне MAIL_OPERATOR_ROLES: меню нет,
        # бейджа нет, COUNT не выполняется.
        self.client.force_login(self.developer)
        response = self.client.get(reverse('storage:project_list'))
        self.assertFalse(response.context['can_view_mail_menu'])
        self.assertEqual(response.context['mail_pending_count'], 0)
        self.assertNotIn('mail-pending-badge', response.content.decode())

    def test_card_shows_hint_and_confirm_buttons(self):
        self.client.force_login(self.mail_operator)
        response = self.client.get(
            reverse('mail:email_card', args=[self.hinted.pk]),
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('data-role="mail-suggested-code"', content)
        self.assertIn('IRD_REQUEST', content)
        self.assertIn('mail-confirm-category', content)
        self.assertIn('Выбрать другую', content)
        self.assertIn('mail-classify-request', content)
        # Справочник «другой категории» — из БД (title, не только код).
        self.assertIn('Договоры и ОРД', content)

    def test_confirm_sets_confirmed_fields_and_leaves_queue(self):
        url = reverse('mail:email_category', args=[self.hinted.pk])
        self.client.force_login(self.mail_operator)
        response = self.client.post(
            url, {'category': 'IRD_REQUEST', 'category_confidence': '0.85'},
        )
        self.assertEqual(response.status_code, 302)
        self.hinted.refresh_from_db()
        self.assertEqual(self.hinted.category, 'IRD_REQUEST')
        self.assertEqual(self.hinted.category_confirmed_by, self.mail_operator)
        self.assertIsNotNone(self.hinted.category_confirmed_at)
        self.assertEqual(self.hinted.status, IncomingEmail.Status.CLASSIFIED)
        # Подсказка не стирается — видна история решения модели.
        self.assertEqual(self.hinted.suggested_category, 'IRD_REQUEST')
        self.assertEqual(pending_confirmation_count(self.company), 0)

    def test_choose_another_category(self):
        url = reverse('mail:email_category', args=[self.hinted.pk])
        self.client.force_login(self.gip)
        response = self.client.post(url, {'category': 'CONTRACT'})
        self.assertEqual(response.status_code, 302)
        self.hinted.refresh_from_db()
        self.assertEqual(self.hinted.category, 'CONTRACT')
        self.assertEqual(self.hinted.suggested_category, 'IRD_REQUEST')
        self.assertEqual(self.hinted.category_confirmed_by, self.gip)

    def test_operational_roles_can_confirm(self):
        for index, user in enumerate(
            (self.mail_operator, self.gip, self.manager, self.admin_user),
        ):
            email, _ = self._create_email(f'mid-pend-role-{index}@example.ru')
            self._hint(email)
            self.client.force_login(user)
            response = self.client.post(
                reverse('mail:email_category', args=[email.pk]),
                {'category': 'INFO'},
            )
            self.assertEqual(response.status_code, 302, user.username)
            email.refresh_from_db()
            self.assertEqual(email.category_confirmed_by, user)

    def test_non_operational_roles_cannot_confirm(self):
        url = reverse('mail:email_category', args=[self.hinted.pk])
        self.client.force_login(self.developer)
        self.assertEqual(self.client.post(url, {'category': 'INFO'}).status_code, 403)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url, {'category': 'INFO'}).status_code, 403)
        # Внешняя роль в почтовый контур не допускается вовсе.
        self.client.force_login(self.customer)
        self.assertEqual(self.client.post(url, {'category': 'INFO'}).status_code, 403)
        self.hinted.refresh_from_db()
        self.assertIsNone(self.hinted.category)

    def test_classify_now_enqueues_without_llm_call(self):
        url = reverse('mail:email_classify', args=[self.plain.pk])
        self.client.force_login(self.mail_operator)
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.plain.refresh_from_db()
        self.assertIsNotNone(self.plain.classification_queued_at)
        self.assertIsNone(self.plain.suggested_category)

    def test_classify_now_denied_for_other_roles(self):
        url = reverse('mail:email_classify', args=[self.plain.pk])
        for user in (self.developer, self.viewer, self.customer):
            self.client.force_login(user)
            self.assertEqual(
                self.client.post(url).status_code, 403, user.username,
            )
        self.assertIsNone(
            IncomingEmail.objects.get(pk=self.plain.pk).classification_queued_at,
        )


class ScheduleServiceSmokeTests(MailTestBase):
    """Постановка в очередь доступна сервисом (для команд/задач)."""

    def test_schedule_marks_email(self):
        email, _ = self._create_email('mid-pend-sched@example.ru')
        self.assertTrue(schedule_email_classify(email.pk))
        self.assertIsNotNone(
            IncomingEmail.objects.get(pk=email.pk).classification_queued_at,
        )
