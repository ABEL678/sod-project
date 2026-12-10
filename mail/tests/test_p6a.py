"""P-6a: рабочий почтовый поток — ящики, завоз .eml, привязка, задания, досье.

Проверяется:

- парсер .eml (plain, multipart, html, битый файл, Message-ID);
- дедуп по Message-ID в компании;
- классификация при завозе на fake_classify: подсказка записана,
  категория и статус письма не изменены (В12), журнал LLMCallLog связан
  с письмом; сбой модели — письмо без подсказки, но со связью с журналом;
- очередь подтверждения владельца: SPAM-подсказка не попадает, остальные
  письма попадают; чужие неподтверждённые письма не видны;
- подтверждение привязки: письмо открывается в досье объекта, создаётся
  задание только для TASK_REQUEST, срок из эвристики/формы, просрочка;
- права досье: владелец ящика, ответственный задания, оператор почты/админ; чужой — 403;
- «мои задания» и смена статуса задания;
- вьюха завоза .eml (успех, битый файл — 400, дубль) и management-команда.
"""

from __future__ import annotations

import tempfile
from datetime import date as date_cls
from email.message import EmailMessage
from pathlib import Path

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from mail.adapters.fake_classify import FakeMailClassifyProvider
from mail.domain.eml import EmlParseError, html_to_text, parse_eml
from mail.domain.models import IncomingEmail, Mailbox, MailTask
from mail.domain.services import (
    confirm_email_binding,
    guess_object,
    import_eml,
    my_mail_tasks,
    object_dossier,
    owner_confirmation_queue,
    owner_inbox_emails,
    owner_queue_count,
    parse_due_date,
    visible_emails,
)
from mail.tests.base import MailTestBase
from mail.tests.providers import ScriptedProvider
from storage.domain.models import Project


def build_eml(
    *,
    message_id: str | None = '<p6a-1@example.ru>',
    subject: str = 'Поручение по объекту «Северный»',
    body: str = 'Прошу выполнить работы по разделу АР. Срок до 20.12.2026.',
    sender: str = 'Заказчик ООО <zakaz@example.ru>',
    to: str = 'gip@a.example.ru',
    html: str | None = None,
    date: str = 'Fri, 05 Dec 2026 10:00:00 +0300',
) -> bytes:
    """Собирает письмо .eml (RFC 822) для тестов завоза."""
    message = EmailMessage()
    if message_id is not None:
        message['Message-ID'] = message_id
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = to
    message['Date'] = date
    message.set_content(body)
    if html is not None:
        message.add_alternative(html, subtype='html')
    return message.as_bytes()


class EmlParserTests(SimpleTestCase):
    """Парсер .eml — stdlib, без БД."""

    def test_parse_plain_email(self):
        parsed = parse_eml(build_eml(subject='Срок до 20.12.2026'))
        self.assertEqual(parsed.message_id, '<p6a-1@example.ru>')
        self.assertEqual(parsed.subject, 'Срок до 20.12.2026')
        self.assertEqual(parsed.sender_name, 'Заказчик ООО')
        self.assertEqual(parsed.sender_email, 'zakaz@example.ru')
        self.assertEqual(parsed.to_addresses, ('gip@a.example.ru',))
        self.assertIn('Прошу выполнить работы', parsed.body_text)
        self.assertIn('20.12.2026', parsed.body_text)
        self.assertTrue(
            parsed.raw_bytes.startswith(b'Message-ID: <p6a-1@example.ru>'),
        )

    def test_parse_multipart_prefers_plain_text(self):
        parsed = parse_eml(build_eml(
            body='Плоский текст письма.',
            html='<p>HTML-версия: <b>жирный</b> текст.</p>',
        ))
        self.assertEqual(parsed.body_text.strip(), 'Плоский текст письма.')
        self.assertIn('<p>HTML-версия', parsed.body_html)
        self.assertNotIn('<p>', parsed.body_text)

    def test_parse_html_only_converted_to_text(self):
        parsed = parse_eml(build_eml(
            body='',
            html='<html><body><p>Первое</p><p>Второе</p></body></html>',
        ))
        self.assertIn('Первое', parsed.body_text)
        self.assertIn('Второе', parsed.body_text)
        self.assertNotIn('<p>', parsed.body_text)

    def test_parse_broken_file_raises_clear_error(self):
        with self.assertRaises(EmlParseError) as captured:
            parse_eml(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>')
        self.assertIn('не похож на письмо', str(captured.exception))

    def test_parse_empty_file_raises_clear_error(self):
        with self.assertRaises(EmlParseError):
            parse_eml(b'   ')

    def test_missing_message_id_gets_stable_surrogate(self):
        first = parse_eml(build_eml(message_id=None))
        second = parse_eml(build_eml(message_id=None))
        self.assertTrue(first.message_id.startswith('<generated-'))
        self.assertEqual(first.message_id, second.message_id)

    def test_html_to_text_strips_tags_and_scripts(self):
        text = html_to_text(
            '<div>Привет</div><script>alert(1)</script>'
            '<style>p{}</style><p>Мир &amp; дружба</p>',
        )
        self.assertIn('Привет', text)
        self.assertIn('Мир & дружба', text)
        self.assertNotIn('alert', text)
        self.assertNotIn('p{}', text)


class DueDateParserTests(SimpleTestCase):
    """Эвристический парсер срока (п. 5 задания)."""

    def test_due_forms_found(self):
        cases = {
            'Срок до 20.12.2026': (2026, 12, 20),
            'просим выполнить к 05.01.2027': (2027, 1, 5),
            'не позднее 31.01.2027': (2027, 1, 31),
            'срок — 15.03.2027': (2027, 3, 15),
            'выполнить до 20.12.26': (2026, 12, 20),
            'срок до 20 декабря 2026': (2026, 12, 20),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                parsed = parse_due_date(text)
                self.assertIsNotNone(parsed, text)
                self.assertEqual((parsed.year, parsed.month, parsed.day), expected)

    def test_due_not_found_returns_none(self):
        self.assertIsNone(parse_due_date('Письмо без срока и дат.'))
        self.assertIsNone(parse_due_date(''))

    def test_invalid_date_skipped(self):
        self.assertIsNone(parse_due_date('срок до 32.13.2026'))
        # Первая (невалидная) дата пропускается, берётся следующая валидная.
        self.assertEqual(
            parse_due_date('срок до 32.13.2026, затем до 10.01.2027'),
            date_cls(2027, 1, 10),
        )


class P6aBase(MailTestBase):
    """Объект «Северный», ящик ГИПа и помощники завоза."""

    def setUp(self):
        super().setUp()
        # Тесты герметичны: локальная LLM в окружении разработчика может
        # быть настроена (MAIL_CLASSIFY_LLM_BASE_URL) — в тестах завоза
        # внешних вызовов нет; подсказки проверяются на fake/scripted.
        hermetics = override_settings(MAIL_CLASSIFY_LLM_BASE_URL='')
        hermetics.enable()
        self.addCleanup(hermetics.disable)
        # Адресат письма — сотрудник системы (ответственный по умолчанию).
        self.gip.email = 'gip@a.example.ru'
        self.gip.save(update_fields=['email'])
        self.object = Project.objects.create(
            company=self.company,
            code='СЕВ-01',
            name='ЖК «Северный»',
            status='active',
            created_by=self.gip,
        )
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='gip@a.example.ru',
            display_name='ГИП',
        )
        self.mail_operator_mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.mail_operator,
            email='operator@a.example.ru',
        )

    def _import(
        self,
        *,
        message_id='<p6a-1@example.ru>',
        subject='Поручение по объекту «Северный»',
        body='Прошу выполнить работы по разделу АР. Срок до 20.12.2026.',
        to='gip@a.example.ru',
        user=None,
        mailbox=None,
        provider=None,
        classify=True,
    ):
        return import_eml(
            build_eml(
                message_id=message_id, subject=subject, body=body, to=to,
            ),
            user=user or self.gip,
            mailbox=mailbox or self.mailbox,
            provider=provider,
            classify=classify,
        )

    def _confirm(self, email, *, category='INFO', object_id=None, assignee_id=None,
                 due_date=None):
        return confirm_email_binding(
            self.gip,
            email.pk,
            category=category,
            object_id=object_id if object_id is not None else self.object.pk,
            assignee_id=assignee_id,
            due_date=due_date,
        )


class ImportServiceTests(P6aBase):
    """Завоз .eml: источник, дедуп, классификация, очередь (пп. 2–4)."""

    def test_import_sets_mailbox_source_and_raw_file(self):
        result = self._import()
        self.assertTrue(result.created)
        self.assertEqual(result.email.mailbox_id, self.mailbox.pk)
        self.assertEqual(result.email.status, IncomingEmail.Status.NEW)
        self.assertTrue(result.email.raw_file.name.endswith('.eml'))
        self.assertEqual(
            result.email.to_addresses, ['gip@a.example.ru'],
        )

    def test_duplicate_message_id_not_created_twice(self):
        first = self._import(message_id='<dup@example.ru>')
        second = self._import(message_id='<dup@example.ru>')
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertTrue(second.duplicate)
        self.assertEqual(first.email.pk, second.email.pk)
        self.assertEqual(
            IncomingEmail.objects.filter(
                company=self.company, message_id='<dup@example.ru>',
            ).count(),
            1,
        )

    def test_classification_on_import_is_hint_only_v12(self):
        result = self._import(provider=FakeMailClassifyProvider())
        email = IncomingEmail.objects.get(pk=result.email.pk)
        self.assertEqual(email.suggested_category, 'TASK_REQUEST')
        self.assertGreaterEqual(email.suggested_confidence, 0.6)
        # В12: модель не изменила ни категорию, ни статус письма.
        self.assertIsNone(email.category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        # Связь с журналом LLM и сам журнал — есть.
        self.assertIsNotNone(email.llm_run_id)
        self.assertEqual(email.llm_run.purpose, 'mail_classify')
        self.assertEqual(email.llm_run.prompt_version, 'mail_classify_v4')

    def test_classification_spam_hint_not_in_queue(self):
        result = self._import(
            body='Реклама: акция, скидка, кредит — оформите подписку.',
            provider=FakeMailClassifyProvider(),
        )
        email = IncomingEmail.objects.get(pk=result.email.pk)
        self.assertEqual(email.suggested_category, 'SPAM')
        # п. 4.1: остаётся во входящих владельца, но не в очереди привязки.
        self.assertIn(email.pk, set(
            owner_inbox_emails(self.gip).values_list('pk', flat=True),
        ))
        self.assertNotIn(email.pk, set(
            owner_confirmation_queue(self.gip).values_list('pk', flat=True),
        ))
        self.assertEqual(owner_queue_count(self.gip), 0)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)

    def test_classification_error_keeps_journal_link(self):
        result = self._import(
            provider=ScriptedProvider([RuntimeError('модель недоступна')]),
        )
        email = IncomingEmail.objects.get(pk=result.email.pk)
        self.assertIsNone(email.suggested_category)
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        self.assertIsNotNone(email.llm_run_id)
        self.assertEqual(email.llm_run.status, 'error')

    def test_queue_contains_unconfirmed_non_spam_and_only_own(self):
        own = self._import(
            message_id='<q-own@example.ru>',
            provider=FakeMailClassifyProvider(),
        )
        foreign = self._import(
            message_id='<q-foreign@example.ru>',
            user=self.mail_operator,
            mailbox=self.mail_operator_mailbox,
            to='operator@a.example.ru',
            provider=FakeMailClassifyProvider(),
        )
        own_ids = set(
            owner_confirmation_queue(self.gip).values_list('pk', flat=True),
        )
        self.assertIn(own.email.pk, own_ids)
        self.assertNotIn(foreign.email.pk, own_ids)

    def test_unconfirmed_email_visible_only_to_owner(self):
        result = self._import()
        self.assertIn(result.email.pk, set(
            visible_emails(self.gip).values_list('pk', flat=True),
        ))
        self.assertNotIn(result.email.pk, set(
            visible_emails(self.developer).values_list('pk', flat=True),
        ))
        # Карточка чужого неподтверждённого письма — 404.
        self.client.force_login(self.developer)
        response = self.client.get(
            reverse('mail:email_card', args=[result.email.pk]),
        )
        self.assertEqual(response.status_code, 404)

    def test_object_hint_by_name_and_code(self):
        by_name = self._import(
            message_id='<o-name@example.ru>',
            subject='Поручение по объекту «Северный»',
            body='Просим выполнить работы.',
        )
        self.assertEqual(by_name.email.suggested_object_id, self.object.pk)
        by_code = self._import(
            message_id='<o-code@example.ru>',
            subject='СЕВ-01: замечания',
            body='Просим устранить замечания.',
        )
        self.assertEqual(by_code.email.suggested_object_id, self.object.pk)
        self.assertEqual(
            guess_object(self.company, 'текст без объекта'), None,
        )

    def test_import_view_uploads_and_redirects_to_confirmation(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('mail:import_eml'),
            {
                'mailbox_id': str(self.mailbox.pk),
                'eml': SimpleUploadedFile(
                    'letter.eml', build_eml(message_id='<view@example.ru>'),
                    content_type='message/rfc822',
                ),
            },
        )
        self.assertEqual(response.status_code, 302)
        email = IncomingEmail.objects.get(message_id='<view@example.ru>')
        self.assertEqual(email.mailbox_id, self.mailbox.pk)
        self.assertEqual(
            response['Location'],
            reverse('mail:confirm_binding', args=[email.pk]),
        )

    def test_import_view_broken_file_returns_400_not_500(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('mail:import_eml'),
            {
                'eml': SimpleUploadedFile(
                    'broken.eml', b'%PDF-1.4 not-a-mail',
                    content_type='application/pdf',
                ),
            },
        )
        self.assertEqual(response.status_code, 400)
        content = response.content.decode()
        self.assertIn('не похож на письмо', content)
        self.assertFalse(IncomingEmail.objects.exists())

    def test_import_command_creates_and_reports_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'letter.eml'
            path.write_bytes(build_eml(message_id='<cmd@example.ru>'))
            call_command('import_eml', str(path), '--user', 'mail-gip')
            email = IncomingEmail.objects.get(message_id='<cmd@example.ru>')
            self.assertEqual(email.mailbox_id, self.mailbox.pk)
            call_command('import_eml', str(path), '--user', 'mail-gip')
        self.assertEqual(
            IncomingEmail.objects.filter(message_id='<cmd@example.ru>').count(),
            1,
        )


class BindingServiceTests(P6aBase):
    """Подтверждение привязки, задание, срок, просрочка (пп. 4–5)."""

    def test_confirmed_email_opens_in_object_dossier(self):
        result = self._import(provider=FakeMailClassifyProvider())
        confirmed = self._confirm(result.email, category='INFO')
        email = IncomingEmail.objects.get(pk=result.email.pk)
        self.assertEqual(email.binding_confirmed_by_id, self.gip.pk)
        self.assertIsNotNone(email.binding_confirmed_at)
        self.assertEqual(email.project_id, self.object.pk)
        self.assertEqual(email.category, 'INFO')
        self.assertEqual(email.category_confirmed_by_id, self.gip.pk)
        self.assertEqual(email.status, IncomingEmail.Status.CLASSIFIED)
        dossier = object_dossier(self.gip, self.object.pk)
        self.assertIn(email.pk, [item.pk for item in dossier['emails']])
        self.assertEqual(confirmed.task, None)
        # Подтверждённое письмо видно ответственному по объекту? Пока он
        # не назначен — нет; оператор почты видит (операционная роль).
        self.assertIn(email.pk, set(
            visible_emails(self.mail_operator).values_list('pk', flat=True),
        ))

    def test_task_created_for_task_request_with_due_from_text(self):
        result = self._import(
            body='Прошу выполнить работы по разделу АР. Срок до 20.12.2026.',
        )
        confirmed = self._confirm(result.email, category='TASK_REQUEST')
        self.assertIsNotNone(confirmed.task)
        task = confirmed.task
        self.assertEqual(task.object_id, self.object.pk)
        self.assertEqual(task.email_id, result.email.pk)
        self.assertEqual(task.status, MailTask.Status.NEW)
        self.assertEqual(
            task.due_date, date_cls(2026, 12, 20),
        )
        # Ответственный по умолчанию — адресат письма (ГИП в системе).
        self.assertEqual(task.assignee_id, self.gip.pk)
        email = IncomingEmail.objects.get(pk=result.email.pk)
        self.assertEqual(email.status, IncomingEmail.Status.IN_TASK)

    def test_other_category_creates_no_task(self):
        result = self._import()
        confirmed = self._confirm(result.email, category='DOC_DELIVERY')
        self.assertIsNone(confirmed.task)
        self.assertEqual(
            MailTask.objects.filter(email_id=result.email.pk).count(), 0,
        )

    def test_task_created_without_due_when_not_found(self):
        result = self._import(
            body='Прошу выполнить работы по разделу АР без указания срока.',
        )
        confirmed = self._confirm(result.email, category='TASK_REQUEST')
        self.assertIsNotNone(confirmed.task)
        self.assertIsNone(confirmed.task.due_date)
        self.assertFalse(confirmed.task.is_overdue)

    def test_due_from_form_overrides_heuristic_and_assignee_choice(self):
        result = self._import()
        due = date_cls(2027, 2, 1)
        confirmed = self._confirm(
            result.email,
            category='TASK_REQUEST',
            assignee_id=self.developer.pk,
            due_date=due,
        )
        task = confirmed.task
        self.assertEqual(task.due_date, due)
        self.assertEqual(task.assignee_id, self.developer.pk)
        self.assertEqual(
            my_mail_tasks(self.developer).filter(pk=task.pk).exists(), True,
        )

    def test_overdue_is_computed(self):
        result = self._import()
        confirmed = self._confirm(
            result.email,
            category='TASK_REQUEST',
            due_date=self.yesterday(),
        )
        task = confirmed.task
        self.assertTrue(task.is_overdue)
        task.status = MailTask.Status.DONE
        task.completed_at = timezone.now()
        task.save(update_fields=['status', 'completed_at'])
        self.assertFalse(task.is_overdue)

    def test_spam_confirmation_hides_email(self):
        result = self._import(
            body='Реклама: акция, кредит, подписка.',
            provider=FakeMailClassifyProvider(),
        )
        self._confirm(result.email, category='SPAM', object_id=None)
        email = IncomingEmail.objects.get(pk=result.email.pk)
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        self.assertIsNone(email.binding_confirmed_at)

    def test_confirmation_denied_for_non_owner(self):
        result = self._import(
            message_id='<denied@example.ru>',
            user=self.mail_operator,
            mailbox=self.mail_operator_mailbox,
            to='operator@a.example.ru',
        )
        with self.assertRaises(PermissionDenied):
            confirm_email_binding(
                self.gip, result.email.pk, category='INFO',
                object_id=self.object.pk,
            )

    def test_confirm_twice_raises(self):
        result = self._import()
        self._confirm(result.email, category='INFO')
        with self.assertRaises(ValueError):
            self._confirm(result.email, category='INFO')


class DossierAndTasksTests(P6aBase):
    """Досье объекта, права, «мои задания», смена статуса (пп. 6–7)."""

    def _confirmed_task(self, *, category='TASK_REQUEST', **kwargs):
        result = self._import(
            message_id=kwargs.pop('message_id', '<dossier@example.ru>'),
            provider=FakeMailClassifyProvider(),
        )
        return self._confirm(result.email, category=category, **kwargs)

    def test_dossier_closed_for_stranger(self):
        self._confirmed_task()
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse('mail:object_dossier', args=[self.object.pk]),
        )
        self.assertEqual(response.status_code, 403)

    def test_dossier_open_for_owner_assignee_and_admin(self):
        confirmed = self._confirmed_task(assignee_id=self.developer.pk)
        url = reverse('mail:object_dossier', args=[self.object.pk])
        # Владелец ящика (ГИП), ответственный задания (разработчик) и админ.
        for user in (self.gip, self.developer, self.admin_user):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, user.username)
        self.client.force_login(self.gip)
        content = self.client.get(url).content.decode()
        self.assertIn(self.object.code, content)
        self.assertIn(confirmed.task.title[:20], content)

    def test_dossier_closed_for_gip_without_mailbox_or_task(self):
        """F1 (аудит 10.12.2026): досье не открывается «по роли ГИП/РО».

        ГИП, который не владеет ящиком объекта и не ответственный по его
        заданиям, получает 403 — удаление роли ``pdo`` не расширяло круг
        лиц, видящих досье. Руководитель отдела (``manager``) — так же.
        """
        self._confirmed_task(assignee_id=self.developer.pk)
        url = reverse('mail:object_dossier', args=[self.object.pk])
        stranger_gip = self._user('mail-gip-2', 'gip', self.company)
        for user in (stranger_gip, self.mail_operator):
            self.client.force_login(user)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, user.username)
        # Контроль: тот же объект у ГИПа-владельца ящика — открыт.
        self.client.force_login(self.gip)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_dossier_shows_only_confirmed_emails_and_overdue_highlight(self):
        unconfirmed = self._import(message_id='<unconfirmed@example.ru>')
        confirmed = self._confirmed_task(
            due_date=self.yesterday(),
        )
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:object_dossier', args=[self.object.pk]),
        )
        content = response.content.decode()
        self.assertIn(confirmed.email.registered_no, content)
        self.assertNotIn(unconfirmed.email.registered_no, content)
        self.assertIn('table-danger', content)
        self.assertIn('Просрочено', content)
        self.assertIn('data-role="dossier-task-row"', content)

    def test_my_tasks_page_and_status_action(self):
        confirmed = self._confirmed_task(assignee_id=self.developer.pk)
        task = confirmed.task
        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:my_tasks'))
        self.assertEqual(response.status_code, 200)
        self.assertIn(task.title[:20], response.content.decode())
        response = self.client.post(
            reverse('mail:task_status', args=[task.pk]),
            {'status': MailTask.Status.IN_PROGRESS},
        )
        self.assertEqual(response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, MailTask.Status.IN_PROGRESS)
        # Чужой пользователь (не ответственный и не автор) — 403.
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse('mail:task_status', args=[task.pk]),
            {'status': MailTask.Status.DONE},
        )
        self.assertEqual(response.status_code, 403)
        task.refresh_from_db()
        self.assertEqual(task.status, MailTask.Status.IN_PROGRESS)

    def test_confirm_binding_form_prefilled(self):
        result = self._import(provider=FakeMailClassifyProvider())
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:confirm_binding', args=[result.email.pk]),
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('mail-confirm-binding-form', content)
        self.assertIn(self.object.code, content)
        self.assertIn('value="%s"' % self.object.pk, content)
        self.assertIn('TASK_REQUEST', content)
        self.assertIn('2026-12-20', content)

    def test_confirm_binding_view_creates_task_and_opens_dossier(self):
        result = self._import()
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('mail:confirm_binding', args=[result.email.pk]),
            {
                'object_id': str(self.object.pk),
                'category': 'TASK_REQUEST',
                'assignee_id': str(self.developer.pk),
                'due_date': '2027-01-15',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'],
            reverse('mail:object_dossier', args=[self.object.pk]),
        )
        task = MailTask.objects.get(email_id=result.email.pk)
        self.assertEqual(task.assignee_id, self.developer.pk)
        self.assertEqual(
            task.due_date, date_cls(2027, 1, 15),
        )

    def test_confirm_binding_view_requires_object_for_non_spam(self):
        result = self._import()
        self.client.force_login(self.gip)
        response = self.client.post(
            reverse('mail:confirm_binding', args=[result.email.pk]),
            {'object_id': '', 'category': 'INFO'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(
            IncomingEmail.objects.get(pk=result.email.pk).binding_confirmed_at,
        )
