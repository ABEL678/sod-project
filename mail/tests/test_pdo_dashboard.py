"""P-5: дашборд почты — три метрики, периоды, права, компания.

Проверяется:
- метрики: объём входящей за период, доля писем без ручной правки
  категории (планка ≥ 70 % — ориентир), просроченная отработка
  (due_date < сегодня вне in_task/registered/archived);
- селектор периода 7/30 дней;
- права: оператор почты (gip/manager/admin) — да, developer/viewer/
  customer — нет (роль pdo удалена 10.12.2026);
- разграничение по компании;
- контрольный набор писем в метрики не входит.

Имя файла историческое (тесты P-5); экран называется «Дашборд почты».
"""

from __future__ import annotations

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from mail.domain.classify import classify_email
from mail.domain.control_set import generate_control_set, run_control_set
from mail.adapters.fake_classify import FakeMailClassifyProvider
from mail.domain.models import IncomingEmail
from mail.domain.services import (
    MAIL_DASHBOARD_PERIODS,
    can_view_mail_dashboard,
    mail_dashboard_metrics,
    pending_confirmation_count,
    set_email_category,
)
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider


class DashboardBase(MailTestBase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.overdue = self._email(
            'mid-dash-overdue@example.ru',
            days_ago=1,
            due=self.today - timedelta(days=2),
        )
        # Подсказка совпала с решением человека — «без ручной правки».
        self.same = self._email(
            'mid-dash-same@example.ru', hint='INFO', category='INFO',
        )
        # Человек выбрал другую категорию — ручная правка.
        self.changed = self._email(
            'mid-dash-changed@example.ru', hint='INFO', category='CONTRACT',
        )
        # Без подсказки, категория выбрана вручную — ручная правка.
        self.manual = self._email(
            'mid-dash-manual@example.ru', category='CONTRACT',
        )
        # Просрочено, но уже «в задании» — в просрочку не входит.
        self.in_task = self._email(
            'mid-dash-intask@example.ru',
            due=self.today - timedelta(days=5),
        )
        IncomingEmail.objects.filter(pk=self.in_task.pk).update(
            status=IncomingEmail.Status.IN_TASK,
        )

    def _email(
        self,
        message_id: str,
        *,
        days_ago: int = 0,
        due=None,
        hint: str | None = None,
        category: str | None = None,
    ):
        email, _ = self._create_email(message_id)
        updates = {}
        if days_ago:
            updates['received_at'] = timezone.now() - timedelta(days=days_ago)
        if due is not None:
            updates['due_date'] = due
        if updates:
            IncomingEmail.objects.filter(pk=email.pk).update(**updates)
        if hint:
            classify_email(
                email.pk,
                provider=ScriptedProvider([{
                    'category': hint, 'confidence': 0.9,
                }]),
            )
        if category:
            set_email_category(self.mail_operator, email.pk, category)
        email.refresh_from_db()
        return email


class DashboardMetricsTests(DashboardBase):
    """Три метрики на уровне сервиса (без HTTP)."""

    def test_volume_manual_share_and_overdue(self):
        metrics = mail_dashboard_metrics(self.company, 7)
        self.assertEqual(metrics['days'], 7)
        self.assertEqual(metrics['volume'], 5)
        self.assertEqual(metrics['manual_total'], 3)
        self.assertEqual(metrics['manual_without'], 1)
        self.assertEqual(metrics['manual_count'], 2)
        self.assertAlmostEqual(metrics['manual_share'], 1 / 3)
        self.assertFalse(metrics['manual_share_met'])
        self.assertEqual(metrics['overdue_count'], 1)
        self.assertEqual(
            [email.pk for email in metrics['overdue_emails']],
            [self.overdue.pk],
        )

    def test_manual_share_target_met(self):
        """Планка ≥ 70 %: 7 из 9 подтверждены как предложено моделью."""
        for index in range(6):
            self._email(
                f'mid-dash-good-{index}@example.ru',
                hint='INFO',
                category='INFO',
            )
        metrics = mail_dashboard_metrics(self.company, 7)
        self.assertEqual(metrics['manual_total'], 9)
        self.assertEqual(metrics['manual_without'], 7)
        self.assertAlmostEqual(metrics['manual_share'], 7 / 9)
        self.assertTrue(metrics['manual_share_met'])

    def test_period_bounds_7_and_30_days(self):
        self._email('mid-dash-old@example.ru', days_ago=20)
        seven = mail_dashboard_metrics(self.company, 7)
        thirty = mail_dashboard_metrics(self.company, 30)
        self.assertEqual(seven['volume'], 5)
        self.assertEqual(thirty['volume'], 6)
        self.assertEqual(seven['periods'], MAIL_DASHBOARD_PERIODS)

    def test_metrics_scoped_to_company(self):
        from mail.domain.services import create_incoming_email

        create_incoming_email(
            self.other_account,
            self._raw('mid-dash-other@example.ru', subject='Чужое письмо'),
        )
        metrics = mail_dashboard_metrics(self.company, 7)
        self.assertEqual(metrics['volume'], 5)
        other = mail_dashboard_metrics(self.other_company, 7)
        self.assertEqual(other['volume'], 1)

    def test_control_set_excluded_from_metrics(self):
        generate_control_set(self.company, 7)
        run_control_set(self.company, FakeMailClassifyProvider())
        metrics = mail_dashboard_metrics(self.company, 7)
        self.assertEqual(metrics['volume'], 5)
        self.assertEqual(metrics['manual_total'], 3)
        self.assertEqual(metrics['overdue_count'], 1)
        self.assertEqual(pending_confirmation_count(self.company), 0)


class DashboardViewTests(DashboardBase):
    """HTTP: селектор периода, права ролей, разграничение по компании."""

    def test_dashboard_renders_three_metrics(self):
        self.client.force_login(self.mail_operator)
        response = self.client.get(reverse('mail:dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'mail/dashboard.html')
        self.assertEqual(response.context['volume'], 5)
        self.assertEqual(response.context['overdue_count'], 1)
        self.assertAlmostEqual(response.context['manual_share'], 1 / 3)
        content = response.content.decode()
        for marker in (
            'metric-volume', 'metric-manual-share', 'metric-overdue',
            'mail-dashboard-period',
        ):
            self.assertIn(marker, content)

    def test_period_selector_switches_metrics(self):
        self._email('mid-dash-old@example.ru', days_ago=20)
        self.client.force_login(self.gip)
        seven = self.client.get(reverse('mail:dashboard'), {'period': '7'})
        thirty = self.client.get(reverse('mail:dashboard'), {'period': '30'})
        self.assertEqual(seven.context['days'], 7)
        self.assertEqual(seven.context['volume'], 5)
        self.assertEqual(thirty.context['days'], 30)
        self.assertEqual(thirty.context['volume'], 6)
        # Некорректный период — значения по умолчанию (7 дней), без 500.
        broken = self.client.get(reverse('mail:dashboard'), {'period': 'vse'})
        self.assertEqual(broken.status_code, 200)
        self.assertEqual(broken.context['days'], 7)

    def test_dashboard_rights(self):
        for user in (self.mail_operator, self.gip, self.manager, self.admin_user):
            self.assertTrue(can_view_mail_dashboard(user), user.username)
            self.client.force_login(user)
            response = self.client.get(reverse('mail:dashboard'))
            self.assertEqual(response.status_code, 200, user.username)

    def test_dashboard_forbidden_for_other_roles(self):
        for user in (self.developer, self.viewer, self.customer):
            self.assertFalse(can_view_mail_dashboard(user), user.username)
            self.client.force_login(user)
            response = self.client.get(reverse('mail:dashboard'))
            self.assertEqual(response.status_code, 403, user.username)

    def test_dashboard_link_visible_only_for_operational_roles(self):
        self.client.force_login(self.mail_operator)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertIn('mail-dashboard-link', content)
        self.client.force_login(self.developer)
        content = self.client.get(reverse('mail:inbox')).content.decode()
        self.assertNotIn('mail-dashboard-link', content)
