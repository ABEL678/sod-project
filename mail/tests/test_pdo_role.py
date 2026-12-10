"""Роли почтового контура после удаления роли «Инженер ПДО» (10.12.2026).

Скоуп прав почты — ``MAIL_OPERATOR_ROLES`` (gip, manager, admin): смена
категории, «спам»/восстановление, конвертации, дашборд почты. Выделенной
роли оператора почты в системе нет: почтовый контур ведёт каждый
сотрудник самостоятельно, а роль ``pdo`` удалена из
``UserProfile.ROLE_CHOICES`` (решение владельца 10.12.2026).

Модуль — регресс прав оператора почты, отказа для внешних и
«непочтовых» ролей и того, что значение ``pdo`` больше не принимается
валидацией модели. Имя файла историческое (тесты P-1.2).
"""

from django.core.exceptions import PermissionDenied, ValidationError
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
from storage.domain.models import UserProfile


class MailOperatorRoleTests(MailTestBase):
    """Права оператора почты и отказ «непочтовым» ролям.

    Учётка оператора почты — ``self.mail_operator`` (роль manager) в
    базовой MailTestBase; глобальный скоуп — gip/manager/admin.
    """

    def test_operator_category_and_spam_rights_positive(self):
        """Позитив: оператор почты меняет категорию и «спам» (сервис + HTTP)."""
        email, _ = self._create_email('mid-operator-1@example.ru')
        self.assertTrue(can_view_mail_registry(self.mail_operator))
        self.assertTrue(can_change_category(self.mail_operator))
        self.assertTrue(can_mark_spam(self.mail_operator))
        set_email_category(
            self.mail_operator, email.pk, 'IRD_REQUEST', confidence=0.8,
        )
        email.refresh_from_db()
        self.assertEqual(email.category, 'IRD_REQUEST')
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)
        mark_email_as_spam(self.mail_operator, email.pk)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        restored = restore_email_from_spam(self.mail_operator, email.pk)
        self.assertEqual(restored.status, IncomingEmail.Status.CLASSIFIED)
        # HTTP-действие карточки под ролью оператора почты.
        self.client.force_login(self.mail_operator)
        response = self.client.post(
            reverse('mail:email_category', args=[email.pk]),
            {'category': 'TASK_REQUEST', 'category_confidence': '0.5'},
        )
        self.assertEqual(response.status_code, 302)
        email.refresh_from_db()
        self.assertEqual(email.category, 'TASK_REQUEST')

    def test_gip_manager_admin_keep_category_and_spam_rights(self):
        """Регресс: скоуп P-1 (ГИП, РО, админ) прав не теряет; привязка — ГИП/РО."""
        for user in (self.gip, self.manager, self.admin_user):
            self.assertTrue(can_change_category(user), user.username)
            self.assertTrue(can_mark_spam(user), user.username)
        email, _ = self._create_email('mid-operator-2@example.ru')
        set_email_category(self.admin_user, email.pk, 'INFO')
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)
        mark_email_as_spam(self.manager, email.pk)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        restored = restore_email_from_spam(self.gip, email.pk)
        self.assertEqual(restored.status, IncomingEmail.Status.CLASSIFIED)
        # Скоуп привязки не менялся: ГИП/РО — да, прочие штатные — нет.
        self.assertTrue(can_assign_email(self.gip))
        self.assertTrue(can_assign_email(self.manager))
        self.assertFalse(can_assign_email(self.developer))
        with self.assertRaises(PermissionDenied):
            assign_email(self.developer, email.pk, assignee_id=self.viewer.pk)

    def test_developer_and_customer_are_denied(self):
        """Отказ: developer и customer прав оператора почты не получают."""
        email, _ = self._create_email('mid-operator-3@example.ru')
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
        # штатная, но после пометки оператором «спам» письмо ему скрыто.
        self.assertFalse(can_view_mail_registry(self.customer))
        self.assertTrue(can_view_mail_registry(self.developer))
        mark_email_as_spam(self.mail_operator, email.pk)
        self.assertNotIn(email, visible_emails(self.developer))

    def test_operator_in_assignee_filter_options_and_assignable(self):
        """Оператор почты — в опциях фильтра «Исполнитель» и назначается."""
        self.mail_operator.first_name = 'Ольга'
        self.mail_operator.last_name = 'Петрова'
        self.mail_operator.save(update_fields=['first_name', 'last_name'])
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Ольга Петрова', response.content.decode())
        email, _ = self._create_email('mid-operator-4@example.ru')
        assign_email(self.gip, email.pk, assignee_id=self.mail_operator.pk)
        email.refresh_from_db()
        self.assertEqual(email.assigned_to, self.mail_operator)
        # Фильтр «Исполнитель» по оператору почты (регрессия P-1.1).
        response = self.client.get(
            reverse('mail:inbox'),
            {'assigned_to': self.mail_operator.pk},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 200)
        emails = list(response.context['emails'])
        self.assertEqual([item.pk for item in emails], [email.pk])

    def test_pdo_is_not_a_valid_role(self):
        """Значение ``pdo`` удалено из ROLE_CHOICES и отвергается валидацией."""
        roles = dict(UserProfile.ROLE_CHOICES)
        self.assertNotIn('pdo', roles)
        self.assertEqual(len(UserProfile.ROLE_CHOICES), 10)
        profile = UserProfile.objects.get(user=self.mail_operator)
        profile.role = 'pdo'
        with self.assertRaises(ValidationError) as ctx:
            profile.full_clean()
        self.assertIn('role', ctx.exception.message_dict)
