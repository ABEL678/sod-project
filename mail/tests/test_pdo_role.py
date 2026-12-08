"""P-1.2: роль «Инженер ПДО» (решение владельца от 02.12.2026).

Скоуп прав почты: смена категории и «спам»/восстановление —
role in ('pdo', 'gip', 'manager', 'admin'): новая роль добавлена
К прежнему скоупу P-1, прежние роли прав не теряют. Отказ — для
внешних и «непочтовых» ролей (developer, customer). Инженер ПДО —
основная рабочая роль почтового контура: входит в опции фильтра
«Исполнитель» реестра (в exclude его не добавлять) и может быть
назначен исполнителем.
"""

from django.core.exceptions import PermissionDenied
from django.urls import reverse

from mail.domain.models import IncomingEmail
from mail.domain.services import (
    assign_email,
    can_assign_email,
    can_change_category,
    can_mark_spam,
    can_view_mail_registry,
    mark_email_as_spam,
    restore_email_from_spam,
    set_email_category,
    visible_emails,
)
from mail.tests.base import MailTestBase


class PdoRoleTests(MailTestBase):
    """Права роли pdo и сохранение скоупа прежних ролей (P-1.2).

    Фикстура pdo — в базовой MailTestBase (P-2): одна общая учётка
    «mail-pdo» для всех тестов почтового контура.
    """

    def test_pdo_category_and_spam_rights_positive(self):
        """Позитив: pdo меняет категорию и «спам» (сервисы и HTTP-действие)."""
        email, _ = self._create_email('mid-pdo-1@example.ru')
        self.assertTrue(can_view_mail_registry(self.pdo))
        self.assertTrue(can_change_category(self.pdo))
        self.assertTrue(can_mark_spam(self.pdo))
        set_email_category(self.pdo, email.pk, 'IRD_REQUEST', confidence=0.8)
        email.refresh_from_db()
        self.assertEqual(email.category, 'IRD_REQUEST')
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)
        mark_email_as_spam(self.pdo, email.pk)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        restored = restore_email_from_spam(self.pdo, email.pk)
        self.assertEqual(restored.status, IncomingEmail.Status.CLASSIFIED)
        # HTTP-действие карточки под ролью pdo (категория после restore).
        self.client.force_login(self.pdo)
        response = self.client.post(
            reverse('mail:email_category', args=[email.pk]),
            {'category': 'TASK_REQUEST', 'category_confidence': '0.5'},
        )
        self.assertEqual(response.status_code, 302)
        email.refresh_from_db()
        self.assertEqual(email.category, 'TASK_REQUEST')

    def test_gip_manager_admin_keep_category_and_spam_rights(self):
        """Регресс: прежние роли P-1 прав не теряют; привязка — только ГИП/РО."""
        for user in (self.gip, self.manager, self.admin_user):
            self.assertTrue(can_change_category(user), user.username)
            self.assertTrue(can_mark_spam(user), user.username)
        # Представительные действия прежних ролей после P-1.2.
        email, _ = self._create_email('mid-pdo-2@example.ru')
        set_email_category(self.admin_user, email.pk, 'INFO')
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)
        mark_email_as_spam(self.manager, email.pk)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        restored = restore_email_from_spam(self.gip, email.pk)
        self.assertEqual(restored.status, IncomingEmail.Status.CLASSIFIED)
        # Скоуп привязки не менялся: ГИП/РО — да, pdo — нет (Спека P1).
        self.assertTrue(can_assign_email(self.gip))
        self.assertTrue(can_assign_email(self.manager))
        self.assertFalse(can_assign_email(self.pdo))
        with self.assertRaises(PermissionDenied):
            assign_email(self.pdo, email.pk, assignee_id=self.developer.pk)

    def test_developer_and_customer_are_denied(self):
        """Отказ: developer и customer прав ПДО не получают."""
        email, _ = self._create_email('mid-pdo-3@example.ru')
        for user in (self.developer, self.customer):
            self.assertFalse(can_change_category(user), user.username)
            self.assertFalse(can_mark_spam(user), user.username)
        with self.assertRaises(PermissionDenied):
            set_email_category(self.developer, email.pk, 'INFO')
        with self.assertRaises(PermissionDenied):
            mark_email_as_spam(self.developer, email.pk)
        with self.assertRaises(PermissionDenied):
            set_email_category(self.customer, email.pk, 'INFO')
        with self.assertRaises(PermissionDenied):
            mark_email_as_spam(self.customer, email.pk)
        # customer — внешняя роль: реестр недоступен вовсе; developer —
        # штатная, но после пометки pdo «спам» письмо ему скрыто.
        self.assertFalse(can_view_mail_registry(self.customer))
        self.assertTrue(can_view_mail_registry(self.developer))
        mark_email_as_spam(self.pdo, email.pk)
        self.assertNotIn(email, visible_emails(self.developer))

    def test_pdo_in_assignee_filter_options_and_assignable(self):
        """Примечание владельца: pdo в опциях фильтра «Исполнитель»
        реестра (в exclude не добавляется) и назначается исполнителем.
        """
        self.pdo.first_name = 'Ольга'
        self.pdo.last_name = 'Петрова'
        self.pdo.save(update_fields=['first_name', 'last_name'])
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Ольга Петрова', response.content.decode())
        email, _ = self._create_email('mid-pdo-4@example.ru')
        assign_email(self.gip, email.pk, assignee_id=self.pdo.pk)
        email.refresh_from_db()
        self.assertEqual(email.assigned_to, self.pdo)
        # Фильтр «Исполнитель» по pdo (регрессия P-1.1 на новой роли).
        response = self.client.get(
            reverse('mail:inbox'),
            {'assigned_to': self.pdo.pk},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 200)
        emails = list(response.context['emails'])
        self.assertEqual([item.pk for item in emails], [email.pk])
