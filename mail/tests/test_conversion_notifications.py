"""Инвариант «один факт — один уведомитель» на пути конвертации P-3.

Фактический путь: ``create_task_from_email`` создаёт ``DesignTask`` в статусе
DRAFT, ``EmailTaskLink`` и переводит письмо в ``in_task``; ``Notification``
на этом шаге не создаётся (почтовый контур уведомлений не рассылает — факт
конвертации фиксируется статусом письма и связью с заданием). Уведомление
«Вам выдано задание» создаёт сервис задания ядра (``issue_task`` →
``issues.notify.create_notification``) — ровно один раз на факт выдачи;
повторная выдача отклоняется матрицей статусов, поэтому второго
уведомления о том же факте быть не может. Конвертация не добавляет
дублирующего уведомления к этому факту.
"""

from __future__ import annotations

from issues.models import Notification
from mail.domain.models import EmailTaskLink, IncomingEmail
from mail.domain.services import create_task_from_email
from mail.tests.base import MailTestBase
from storage.domain.models import DesignTask
from storage.domain.services import issue_task


class ConversionNotificationInvariantTests(MailTestBase):
    """Конвертация не уведомляет; факт выдачи задания — одно уведомление."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-notify@example.ru')

    def _convert(self):
        return create_task_from_email(
            self.mail_operator,
            self.email.pk,
            project_id=self.project.pk,
            source_section_id=self.section.pk,
            target_section_id=self.section.pk,
            title='Подготовить ответ по ГПЗУ',
            description='Прошу предоставить ГПЗУ…',
            assignee_id=self.developer.pk,
        )

    def test_conversion_itself_creates_no_notification(self):
        task, email = self._convert()

        # Путь конвертации реально выполнился (иначе «ноль уведомлений»
        # ничего не доказывает): задание DRAFT, связь с письмом, статус.
        self.assertEqual(task.status, DesignTask.Status.DRAFT)
        self.assertTrue(
            EmailTaskLink.objects.filter(
                incoming_email=self.email, task=task,
            ).exists(),
        )
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.IN_TASK)

        self.assertEqual(Notification.objects.count(), 0)

    def test_task_assignment_notifies_once_and_cannot_be_duplicated(self):
        task, _ = self._convert()
        self.assertEqual(Notification.objects.count(), 0)

        # Автор задания — инициатор конвертации (оператор почты), исполнитель получает
        # одно уведомление о выдаче.
        issue_task(self.mail_operator, task)

        notifications = Notification.objects.filter(
            recipient=self.developer, verb='assigned', url__contains=f'/{task.pk}/',
        )
        self.assertEqual(notifications.count(), 1)
        self.assertIn(f'#{task.pk}', notifications.get().message)

        # Второй выдачи того же задания нет — второго уведомления о том же
        # факте тоже нет (инвариант «один факт — один уведомитель»).
        with self.assertRaises(ValueError):
            issue_task(self.mail_operator, task)
        self.assertEqual(Notification.objects.count(), 1)
