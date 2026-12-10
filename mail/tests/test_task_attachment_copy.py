"""Часть Г (решение В8 / аудит п. 3): вложения при «Создать задание».

Ссылка на письмо (EmailTaskLink) создаётся всегда; файлы письма
копируются в задание только при включённом чекбоксе «Копировать
вложения в задание» (по умолчанию выключен). Исходные файлы письма
не изменяются и не перемещаются.
"""

from django.urls import reverse

from mail.domain.models import EmailTaskLink
from mail.domain.services import create_task_from_email
from mail.ports.mail_transport import RawAttachment
from mail.tests.base import MailTestBase
from storage.domain.models import DesignTaskAttachment


class CreateTaskAttachmentTests(MailTestBase):
    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email(
            'mid-att-copy@example.ru',
            attachments=[
                RawAttachment('gpzu.pdf', b'%PDF-1.4 first'),
                RawAttachment('письмо.pdf', b'%PDF-1.4 second'),
            ],
        )

    def _args(self, **overrides):
        defaults = dict(
            project_id=self.project.pk,
            source_section_id=self.section.pk,
            target_section_id=self.section.pk,
            title='Задание из письма с вложениями',
            description='Прошу предоставить ГПЗУ…',
        )
        defaults.update(overrides)
        return defaults

    def test_default_tick_only_link_no_files(self):
        task, _ = create_task_from_email(self.mail_operator, self.email.pk, **self._args())
        self.assertTrue(
            EmailTaskLink.objects.filter(
                incoming_email=self.email, task=task,
            ).exists(),
        )
        self.assertEqual(task.attachments.count(), 0)
        # Файлы письма остались на месте.
        self.assertEqual(self.email.attachments.count(), 2)

    def test_copy_flag_copies_files_and_keeps_email(self):
        source_paths = {
            attachment.file.name for attachment in self.email.attachments.all()
        }
        source_contents = {
            attachment.filename: attachment.file.read()
            for attachment in self.email.attachments.all()
        }
        task, _ = create_task_from_email(
            self.mail_operator, self.email.pk, **self._args(copy_attachments=True),
        )
        self.assertEqual(task.attachments.count(), 2)
        self.assertEqual(
            {attachment.kind for attachment in task.attachments.all()},
            {DesignTaskAttachment.Kind.INPUT},
        )
        copied_paths = {
            attachment.file.name for attachment in task.attachments.all()
        }
        # Копия физически новая: это вложения задания, а не файлы письма.
        self.assertTrue(
            all(path.startswith('design_tasks/attachments/') for path in copied_paths),
        )
        self.assertFalse(copied_paths & source_paths)
        # Содержимое скопировано, письмо не изменено.
        copied = {
            attachment.file.name.rsplit('/', 1)[-1]: attachment.file.read()
            for attachment in task.attachments.all()
        }
        self.assertEqual(
            sorted(copied.values()), sorted(source_contents.values()),
        )
        self.assertEqual(self.email.attachments.count(), 2)
        self.assertEqual(
            {attachment.file.name for attachment in self.email.attachments.all()},
            source_paths,
        )

    def test_view_checkbox_posts_copy(self):
        self.client.force_login(self.mail_operator)
        data = {
            'project_id': str(self.project.pk),
            'source_section_id': str(self.section.pk),
            'target_section_id': str(self.section.pk),
            'title': 'Задание с копией вложений',
            'description': 'Описание',
            'assignee_id': '',
            'due_date': '',
            'priority': 'normal',
            'copy_attachments': '1',
        }
        response = self.client.post(
            reverse('mail:email_create_task', args=[self.email.pk]), data,
        )
        self.assertEqual(response.status_code, 302)
        task = self.email.task_links.first().task
        self.assertEqual(task.attachments.count(), 2)

    def test_view_checkbox_off_posts_only_link(self):
        self.client.force_login(self.mail_operator)
        data = {
            'project_id': str(self.project.pk),
            'source_section_id': str(self.section.pk),
            'target_section_id': str(self.section.pk),
            'title': 'Задание без копии вложений',
            'description': 'Описание',
            'assignee_id': '',
            'due_date': '',
            'priority': 'normal',
        }
        response = self.client.post(
            reverse('mail:email_create_task', args=[self.email.pk]), data,
        )
        self.assertEqual(response.status_code, 302)
        task = self.email.task_links.first().task
        self.assertEqual(task.attachments.count(), 0)
        self.assertTrue(
            EmailTaskLink.objects.filter(
                incoming_email=self.email, task=task,
            ).exists(),
        )

    def test_copy_requires_conversion_right(self):
        self.client.force_login(self.developer)
        response = self.client.get(
            reverse('mail:email_create_task', args=[self.email.pk]),
        )
        self.assertEqual(response.status_code, 403)
