"""P-3: конвертации «Создать задание / Зарегистрировать документ /
Перенаправить» вместо заглушек 501; ответы «Re:»; статусы
in_task/registered (Спека P3, критерий: «письмо → два задания →
ответ исх. письмом» без копирования текста вручную).
"""

from unittest import mock

from django.core.exceptions import PermissionDenied
from django.urls import reverse

from mail.adapters.null_transport import NullTransport
from mail.domain.models import (
    EmailDocumentLink,
    EmailTaskLink,
    IncomingEmail,
    OutgoingEmail,
)
from mail.domain.services import (
    assign_email,
    create_task_from_email,
    forward_email,
    register_email_document,
    reply_to_task,
    send_outgoing_email,
)
from mail.ports.mail_transport import RawAttachment
from storage.domain.models import DesignTask, Document

from mail.tests.base import MailTestBase


class CreateTaskFromEmailTests(MailTestBase):
    """«Создать задание»: оператор почты, регресс прежних ролей, отказ внешних."""

    def _args(self, **overrides):
        defaults = dict(
            project_id=self.project.pk,
            source_section_id=self.section.pk,
            target_section_id=self.section.pk,
            title='Подготовить ответ по ГПЗУ',
            description=(self.email.body_text or 'Прошу предоставить ГПЗУ…')[:2000],
        )
        defaults.update(overrides)
        return defaults

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-conv-1@example.ru')

    def test_operator_creates_task_and_status_in_task(self):
        task, email = create_task_from_email(self.mail_operator, self.email.pk, **self._args())
        self.assertEqual(task.status, DesignTask.Status.DRAFT)
        self.assertEqual(task.project, self.project)
        self.assertEqual(task.author, self.mail_operator)
        # Письмо — источник (EmailTaskLink), статус in_task.
        self.assertTrue(
            EmailTaskLink.objects.filter(incoming_email=self.email, task=task).exists(),
        )
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.IN_TASK)

    def test_task_inherits_email_project_and_assignee(self):
        assign_email(self.gip, self.email.pk, project_id=self.project.pk, assignee_id=self.developer.pk)
        task, _ = create_task_from_email(
            self.mail_operator, self.email.pk,
            **self._args(assignee_id=self.developer.pk, due_date=self.tomorrow()),
        )
        self.assertEqual(task.project_id, self.project.pk)
        self.assertEqual(task.assignee, self.developer)
        self.assertEqual(task.due_date, self.tomorrow())

    def test_one_email_several_tasks_allowed(self):
        """Один к одному: письмо → несколько заданий (Спека P3)."""
        first, _ = create_task_from_email(self.mail_operator, self.email.pk, **self._args())
        second, _ = create_task_from_email(
            self.mail_operator, self.email.pk,
            **self._args(title='Второе задание из того же письма'),
        )
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(self.email.task_links.count(), 2)

    def test_gip_manager_admin_keep_conversion_rights(self):
        """Регресс P-1.2: прежние роли прав не теряют."""
        for user in (self.gip, self.manager, self.admin_user):
            task, email = create_task_from_email(
                user, self.email.pk,
                **self._args(title=f'Задание от {user.username}'),
            )
            self.assertIsNotNone(task.pk)

    def test_developer_and_customer_refused(self):
        for user in (self.developer, self.customer):
            with self.assertRaises(PermissionDenied, msg=str(user)):
                create_task_from_email(user, self.email.pk, **self._args())
        # Отказ не меняет статус письма.
        self.email.refresh_from_db()
        self.assertEqual(self.email.status, IncomingEmail.Status.NEW)

    def test_other_company_email_not_found(self):
        with self.assertRaises(ValueError):
            create_task_from_email(self.other_gip, self.email.pk, **self._args())

    def test_archived_and_spam_refused(self):
        self.email.status = IncomingEmail.Status.ARCHIVED
        self.email.save()
        with self.assertRaises(ValueError):
            create_task_from_email(self.mail_operator, self.email.pk, **self._args())
        self.email.status = IncomingEmail.Status.SPAM
        self.email.save()
        with self.assertRaises(ValueError):
            create_task_from_email(self.mail_operator, self.email.pk, **self._args())

    def test_sections_must_belong_to_project(self):
        other_section = self.section.__class__.objects.create(
            project=self.other_project, code='АР-B', name='АР B', order=1,
        )
        with self.assertRaises(ValueError):
            create_task_from_email(
                self.mail_operator, self.email.pk,
                **self._args(source_section_id=other_section.pk),
            )

    def test_title_and_description_required(self):
        with self.assertRaises(ValueError):
            create_task_from_email(self.mail_operator, self.email.pk, **self._args(title=''))
        with self.assertRaises(ValueError):
            create_task_from_email(self.mail_operator, self.email.pk, **self._args(description='  '))


class RegisterDocumentFromEmailTests(MailTestBase):
    """«Зарегистрировать документ»: вложения → версии через upload_document."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email(
            'mid-regdoc-1@example.ru',
            attachments=[
                RawAttachment('запрос.pdf', b'%PDF-1.4 first'),
                RawAttachment('приложение.pdf', b'%PDF-1.4 second'),
            ],
        )

    def test_operator_registers_document_with_versions(self):
        document, email = register_email_document(
            self.mail_operator, self.email.pk, section_id=self.section.pk,
            name='Входящий пакет от заказчика',
        )
        self.assertEqual(document.name, 'Входящий пакет от заказчика')
        # Документ один, вложения — версии того же документа.
        self.assertEqual(document.versions.count(), 2)
        # EmailDocumentLink и статус registered.
        self.assertTrue(
            EmailDocumentLink.objects.filter(
                incoming_email=self.email, document=document,
            ).exists(),
        )
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.REGISTERED)

    def test_document_traceable_from_mail_card(self):
        """Прослеживаемость: документ виден в блоке «Связи» карточки
        письма (редирект после регистрации — в карточку письма;
        прослеживаемость через блок «Связи»)."""
        document, _ = register_email_document(
            self.mail_operator, self.email.pk, section_id=self.section.pk,
        )
        self.client.force_login(self.mail_operator)
        page = self.client.get(reverse('mail:email_card', args=[self.email.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse('storage:document_detail', args=[document.pk]))
        # ГИП открывает карточку документа ядра (manager — чтение всей
        # компании по check_read_permission; Project.gip в фикстуре не задан).
        self.client.force_login(self.manager)
        self.assertEqual(
            self.client.get(
                reverse('storage:document_detail', args=[document.pk]),
            ).status_code,
            200,
        )

    def test_gip_keeps_right(self):
        document, _ = register_email_document(
            self.gip, self.email.pk, section_id=self.section.pk,
        )
        self.assertIsNotNone(document.pk)

    def test_developer_and_customer_refused(self):
        for user in (self.developer, self.customer):
            with self.assertRaises(PermissionDenied, msg=str(user)):
                register_email_document(user, self.email.pk, section_id=self.section.pk)

    def test_email_without_attachments_refused(self):
        email, _ = self._create_email('mid-noatt@example.ru', attachments=[])
        with self.assertRaises(ValueError):
            register_email_document(self.mail_operator, email.pk, section_id=self.section.pk)

    def test_section_of_other_company_refused(self):
        other_section = self.section.__class__.objects.create(
            project=self.other_project, code='АР-B', name='АР B', order=1,
        )
        with self.assertRaises(ValueError):
            register_email_document(
                self.mail_operator, self.email.pk, section_id=other_section.pk,
            )


class ForwardEmailTests(MailTestBase):
    """«Перенаправить»: черновик «Fwd: …» с цитатой; отправка — отдельное действие."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-fwd-1@example.ru')

    def test_operator_creates_forward_draft(self):
        draft = forward_email(
            self.mail_operator, self.email.pk,
            recipient='colleague@example.ru',
            comment='Прошу взглянуть',
        )
        self.assertEqual(draft.status, OutgoingEmail.Status.DRAFT)
        self.assertTrue(draft.subject.startswith('Fwd: '))
        self.assertIn('Перенаправление письма', draft.body_text)
        self.assertIn(self.email.body_text, draft.body_text)
        self.assertIn('Комментарий: Прошу взглянуть', draft.body_text)
        self.assertEqual(draft.to_addresses, ['colleague@example.ru'])
        # Прослеживаемость: related_object — само письмо.
        self.assertEqual(draft.related_object.pk, self.email.pk)
        # Статус письма не меняется.
        self.email.refresh_from_db()
        self.assertEqual(self.email.status, IncomingEmail.Status.NEW)

    def test_invalid_recipient_refused(self):
        with self.assertRaises(ValueError):
            forward_email(self.mail_operator, self.email.pk, recipient='not-an-address')

    def test_developer_refused(self):
        with self.assertRaises(PermissionDenied):
            forward_email(self.developer, self.email.pk, recipient='x@example.ru')


class ReplyToTaskTests(MailTestBase):
    """«Ответить письмом» из задания: черновик «Re: …» отправителю."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-reply-1@example.ru')
        self.task, _ = create_task_from_email(self.mail_operator, self.email.pk, **dict(
            project_id=self.project.pk,
            source_section_id=self.section.pk,
            target_section_id=self.section.pk,
            title='Задание с источником',
            description='Описание',
        ))

    def test_operator_creates_re_draft_to_sender(self):
        draft = reply_to_task(self.mail_operator, self.task.pk, body_text='Ответ: ГПЗУ направляем.')
        self.assertEqual(draft.status, OutgoingEmail.Status.DRAFT)
        self.assertEqual(draft.subject, 'Re: Запрос исходных данных')
        self.assertEqual(draft.to_addresses, [self.email.sender_email])
        self.assertIn('Ответ: ГПЗУ направляем.', draft.body_text)
        # related_object — задание.
        self.assertEqual(draft.related_object.pk, self.task.pk)

    def test_re_prefix_not_doubled(self):
        self.email.subject = 'Re: уже ответ'
        self.email.save()
        draft = reply_to_task(self.mail_operator, self.task.pk)
        self.assertEqual(draft.subject, 'Re: уже ответ')

    def test_task_without_email_source_refused(self):
        orphan_task = self._make_task('Задание без письма')
        with self.assertRaises(ValueError):
            reply_to_task(self.mail_operator, orphan_task.pk)

    def test_developer_refused(self):
        with self.assertRaises(PermissionDenied):
            reply_to_task(self.developer, self.task.pk)

    def test_full_spec_scenario_letter_two_tasks_reply(self):
        """Критерий P3: письмо → два задания → ответ исх. письмом,
        все связи прослеживаются из реестра и из задания."""
        second_task, _ = create_task_from_email(
            self.mail_operator, self.email.pk,
            project_id=self.project.pk,
            source_section_id=self.section.pk,
            target_section_id=self.section.pk,
            title='Второе задание',
            description='Описание',
        )
        draft = reply_to_task(self.gip, second_task.pk)
        self.assertEqual(draft.subject, 'Re: Запрос исходных данных')
        # Отправка черновика ГИПом через тестовый транспорт.
        sent = send_outgoing_email(self.gip, draft.pk, transport=NullTransport())
        self.assertEqual(sent.status, OutgoingEmail.Status.SENT)
        self.assert_ish_no(sent.registered_no)


class ConversionViewTests(MailTestBase):
    """HTTP-путь конвертаций (правило 3): формы, права, редиректы."""

    def setUp(self):
        super().setUp()
        self.email, _ = self._create_email('mid-view-1@example.ru')
        self.email.project = self.project
        self.email.save()

    def _form_data(self):
        return {
            'project_id': str(self.project.pk),
            'source_section_id': str(self.section.pk),
            'target_section_id': str(self.section.pk),
            'title': 'Задание из письма (UI)',
            'description': 'Прошу предоставить ГПЗУ…',
            'assignee_id': str(self.developer.pk),
            'due_date': self.tomorrow().isoformat(),
            'priority': 'normal',
        }

    def test_create_task_form_prefilled_and_post(self):
        self.client.force_login(self.mail_operator)
        form = self.client.get(reverse('mail:email_create_task', args=[self.email.pk]))
        self.assertEqual(form.status_code, 200)
        # Предзаполнение: тема → название (Спека P3 п. 1).
        self.assertContains(form, 'value="Запрос исходных данных"')
        response = self.client.post(
            reverse('mail:email_create_task', args=[self.email.pk]),
            self._form_data(),
        )
        self.assertEqual(response.status_code, 302)
        task = DesignTask.objects.order_by('-pk').first()
        self.assertEqual(response.url, reverse('storage:task_detail', args=[self.project.pk, task.pk]))
        self.email.refresh_from_db()
        self.assertEqual(self.email.status, IncomingEmail.Status.IN_TASK)

    def test_create_task_form_denied_for_developer(self):
        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:email_create_task', args=[self.email.pk]))
        self.assertEqual(response.status_code, 403)

    def test_register_document_form_and_redirect(self):
        self.client.force_login(self.mail_operator)
        form = self.client.get(reverse('mail:email_register_document', args=[self.email.pk]))
        self.assertEqual(form.status_code, 200)
        response = self.client.post(
            reverse('mail:email_register_document', args=[self.email.pk]),
            {'section_id': str(self.section.pk), 'name': 'Пакет документов', 'code': ''},
        )
        self.assertEqual(response.status_code, 302)
        document = Document.objects.order_by('-pk').first()
        # Редирект — в карточку письма (см. расхождение check_read_permission в отчёте).
        self.assertEqual(response.url, reverse('mail:email_card', args=[self.email.pk]))
        self.email.refresh_from_db()
        self.assertEqual(self.email.status, IncomingEmail.Status.REGISTERED)
        self.assertTrue(
            EmailDocumentLink.objects.filter(
                incoming_email=self.email, document=document,
            ).exists(),
        )

    def test_forward_form_creates_outgoing_draft(self):
        self.client.force_login(self.mail_operator)
        response = self.client.post(
            reverse('mail:email_forward', args=[self.email.pk]),
            {'recipient': 'colleague@example.ru', 'comment': ''},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('mail:outgoing_card', args=[OutgoingEmail.objects.latest('pk').pk]), response.url)

    def test_draft_prepared_by_admin_sent_by_gip(self):
        """Разделение «готовит / отправляет»: черновик — оператору почты,
        отправка — ГИП/РО (``can_convert_email`` vs ``can_assign_email``).

        Пока ``pdo`` была жива, разрыв был между ПДО и ГИПом; после её
        удаления разрыв держится на администраторе: он готовит черновик,
        но ни кнопки, ни POST отправки у него нет (403), отправляет ГИП.
        """
        forward_url = reverse('mail:email_forward', args=[self.email.pk])
        # 1) Администратор готовит черновик «Fwd:» — право конвертации есть.
        self.client.force_login(self.admin_user)
        prepared = self.client.post(
            forward_url,
            {'recipient': 'colleague@example.ru', 'comment': ''},
        )
        self.assertEqual(prepared.status_code, 302)
        admin_draft = OutgoingEmail.objects.latest('pk')
        self.assertEqual(admin_draft.created_by, self.admin_user)
        self.assertEqual(admin_draft.status, OutgoingEmail.Status.DRAFT)
        # 2) Отправка администратору недоступна: ни кнопки, ни POST.
        card = self.client.get(
            reverse('mail:outgoing_card', args=[admin_draft.pk]),
        )
        self.assertEqual(card.status_code, 200)
        self.assertNotContains(card, 'data-role="outgoing-send"')
        denied = self.client.post(
            reverse('mail:outgoing_send', args=[admin_draft.pk]),
        )
        self.assertEqual(denied.status_code, 403)
        admin_draft.refresh_from_db()
        self.assertEqual(admin_draft.status, OutgoingEmail.Status.DRAFT)
        # 3) ГИП и готовит, и отправляет.
        self.client.force_login(self.gip)
        prepared = self.client.post(
            forward_url,
            {'recipient': 'manager@example.ru', 'comment': ''},
        )
        self.assertEqual(prepared.status_code, 302)
        gip_draft = OutgoingEmail.objects.latest('pk')
        self.assertContains(
            self.client.get(reverse('mail:outgoing_card', args=[gip_draft.pk])),
            'data-role="outgoing-send"',
        )
        with mock.patch(
            'mail.domain.services.default_transport',
            return_value=NullTransport(),
        ):
            sent = self.client.post(
                reverse('mail:outgoing_send', args=[gip_draft.pk]),
            )
        self.assertEqual(sent.status_code, 302)
        gip_draft.refresh_from_db()
        self.assertEqual(gip_draft.status, OutgoingEmail.Status.SENT)
        self.assert_ish_no(gip_draft.registered_no)

    def test_task_reply_action_and_outgoing_card(self):
        """Критерий P3 (UI): из задания «Ответить письмом» → черновик «Re:»
        → карточка исходящего → отправка ГИПом → «ИСХ-YY-N»."""
        create_task_from_email(
            self.mail_operator, self.email.pk,
            project_id=self.project.pk,
            source_section_id=self.section.pk,
            target_section_id=self.section.pk,
            title='Задание для ответа',
            description='Описание',
        )
        task = self.email.task_links.first().task
        # «Источники» на карточке задания + право ответа.
        self.client.force_login(self.mail_operator)
        detail = self.client.get(reverse('storage:task_detail', args=[self.project.pk, task.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'data-role="task-email-sources"')
        self.assertContains(detail, 'data-role="task-reply-email"')
        # POST «Ответить письмом» → карточка исходящего.
        response = self.client.post(
            reverse('mail:task_reply', args=[task.pk]),
            {'body_text': 'Направляем ГПЗУ.', 'next': reverse('storage:task_detail', args=[self.project.pk, task.pk])},
        )
        self.assertEqual(response.status_code, 302)
        draft = OutgoingEmail.objects.latest('pk')
        self.assertEqual(draft.subject, 'Re: Запрос исходных данных')
        self.assertEqual(draft.related_object.pk, task.pk)
        # Карточка исходящего: оператор почты (руководитель) видит черновик
        # с кнопкой отправки — отправка в скоупе ГИП/РО (`can_assign_email`).
        card = self.client.get(reverse('mail:outgoing_card', args=[draft.pk]))
        self.assertEqual(card.status_code, 200)
        self.assertContains(card, 'data-role="outgoing-send"')
        # Разработчик черновик видит, но кнопки отправки у него нет.
        self.client.force_login(self.developer)
        card = self.client.get(reverse('mail:outgoing_card', args=[draft.pk]))
        self.assertEqual(card.status_code, 200)
        self.assertNotContains(card, 'data-role="outgoing-send"')
        # Отправка — ГИП (тестовый транспорт через подмену дефолта).
        self.client.force_login(self.gip)
        card = self.client.get(reverse('mail:outgoing_card', args=[draft.pk]))
        self.assertContains(card, 'data-role="outgoing-send"')
        with mock.patch(
            'mail.domain.services.default_transport',
            return_value=NullTransport(),
        ):
            sent = self.client.post(reverse('mail:outgoing_send', args=[draft.pk]))
        self.assertEqual(sent.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(draft.status, OutgoingEmail.Status.SENT)
        self.assert_ish_no(draft.registered_no)

    def test_outgoing_card_tenant_isolation(self):
        draft = forward_email(self.gip, self.email.pk, recipient='x@example.ru')
        self.client.force_login(self.other_gip)
        response = self.client.get(reverse('mail:outgoing_card', args=[draft.pk]))
        self.assertEqual(response.status_code, 404)

    def test_card_conversion_buttons_gated(self):
        """Кнопки конвертаций в карточке письма — только MAIL_OPERATOR_ROLES."""
        self.client.force_login(self.mail_operator)
        page = self.client.get(reverse('mail:email_card', args=[self.email.pk]))
        self.assertContains(page, 'data-role="mail-create-task"')
        self.client.force_login(self.developer)
        page = self.client.get(reverse('mail:email_card', args=[self.email.pk]))
        self.assertNotContains(page, 'data-role="mail-create-task"')
