"""M-4-UI-3: массовые операции реестра и очереди.

Проверяется:

- чекбоксы в таблицах и «выделить всё» (текущая страница);
- панель массовых действий (разметка/стили/счётчик) в реестре и очереди;
- POST-only + CSRF; лимит 200 id;
- действия «спам», «в архив», «подтвердить привязку» (только очередь);
- построчная проверка ``visible_emails``: чужие id молча игнорируются,
  счётчик «не в вашей области», чужие и несуществующие неотличимы;
- атомарность (ошибка в пачке откатывает всё), идемпотентность и
  честные счётчики, редирект с сохранением фильтров/страницы.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from mail.domain.models import (
    IncomingEmail,
    Mailbox,
    MailTask,
)
from mail.tests.base import MailTestBase


class BulkBase(MailTestBase):
    def setUp(self):
        super().setUp()
        self.mailbox = Mailbox.objects.create(
            company=self.company,
            user=self.gip,
            email='bulk-gip@a.example.ru',
            host='imap.a.example.ru',
            port=993,
            login='bulk-gip@a.example.ru',
            secret='mail-pass',
        )
        self.client.force_login(self.gip)

    def _mailbox_email(self, message_id: str, **overrides) -> IncomingEmail:
        defaults = dict(
            company=self.company,
            mailbox=self.mailbox,
            message_id=message_id,
            subject=f'Письмо {message_id}',
            sender_name='Заказчик',
            sender_email='zakaz@example.ru',
            received_at=timezone.now(),
            status=IncomingEmail.Status.NEW,
        )
        defaults.update(overrides)
        return IncomingEmail.objects.create(**defaults)

    def _messages(self, response):
        if response.context is not None:
            try:
                return [str(message) for message in response.context['messages']]
            except (KeyError, TypeError):
                pass
        return [response.content.decode()]


class BulkMarkupTests(BulkBase):
    def test_registry_has_checkboxes_master_and_panel(self):
        self._create_email('bulk-ui-a@example.ru')
        response = self.client.get(reverse('mail:inbox'))
        content = response.content.decode()
        self.assertIn('data-role="mail-select-all"', content)
        self.assertIn('name="ids"', content)
        self.assertIn('data-role="mail-bulk-panel"', content)
        self.assertIn('data-role="mail-bulk-count"', content)
        self.assertIn(reverse('mail:bulk_spam'), content)
        self.assertIn(reverse('mail:bulk_archive'), content)
        # «Подтвердить привязку» — только очередь.
        self.assertNotIn(reverse('mail:bulk_confirm_binding'), content)

    def test_queue_has_checkboxes_master_and_all_actions(self):
        self._mailbox_email(
            'bulk-ui-q@example.ru',
            suggested_category='INFO',
            suggested_object=self.project,
        )
        response = self.client.get(reverse('mail:owner_queue'))
        content = response.content.decode()
        self.assertIn('data-role="mail-select-all"', content)
        self.assertIn('name="ids"', content)
        self.assertIn('data-role="mail-bulk-panel"', content)
        self.assertIn(reverse('mail:bulk_spam'), content)
        self.assertIn(reverse('mail:bulk_archive'), content)
        self.assertIn(reverse('mail:bulk_confirm_binding'), content)

    def test_bulk_urls_are_post_only(self):
        for name in ('bulk_spam', 'bulk_archive', 'bulk_confirm_binding'):
            response = self.client.get(reverse(f'mail:{name}'))
            self.assertEqual(response.status_code, 405)


class BulkSpamTests(BulkBase):
    def test_bulk_spam_marks_all_visible_emails(self):
        first, _ = self._create_email('bulk-spam-a@example.ru')
        second, _ = self._create_email('bulk-spam-b@example.ru')

        response = self.client.post(
            reverse('mail:bulk_spam'),
            {'ids': [first.pk, second.pk], 'next': '/mail/?status=new'},
            follow=True,
        )

        self.assertEqual(
            response.redirect_chain[-1][0], '/mail/?status=new',
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, IncomingEmail.Status.SPAM)
        self.assertEqual(second.status, IncomingEmail.Status.SPAM)
        messages = self._messages(response)
        self.assertTrue(any('Обработано: 2' in text for text in messages))

    def test_bulk_spam_is_idempotent_with_honest_counters(self):
        email, _ = self._create_email('bulk-spam-idem@example.ru')
        url = reverse('mail:bulk_spam')
        self.client.post(url, {'ids': [email.pk]})
        response = self.client.post(url, {'ids': [email.pk]}, follow=True)

        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.SPAM)
        messages = self._messages(response)
        self.assertTrue(any('Обработано: 0' in text for text in messages))
        self.assertTrue(any('уже в спаме: 1' in text for text in messages))

    def test_spam_requires_right(self):
        email, _ = self._create_email('bulk-spam-rights@example.ru')
        self.client.force_login(self.developer)

        response = self.client.post(
            reverse('mail:bulk_spam'), {'ids': [email.pk]},
        )

        self.assertEqual(response.status_code, 403)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.NEW)


class BulkArchiveTests(BulkBase):
    def test_bulk_archive_moves_visible_emails(self):
        first, _ = self._create_email('bulk-arch-a@example.ru')
        second, _ = self._create_email('bulk-arch-b@example.ru')

        response = self.client.post(
            reverse('mail:bulk_archive'),
            {'ids': [first.pk, second.pk], 'next': '/mail/queue/'},
            follow=True,
        )

        self.assertEqual(
            response.redirect_chain[-1][0], '/mail/queue/',
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, IncomingEmail.Status.ARCHIVED)
        self.assertEqual(second.status, IncomingEmail.Status.ARCHIVED)
        self.assertTrue(
            any('Обработано: 2' in text for text in self._messages(response)),
        )

    def test_bulk_archive_is_idempotent(self):
        email, _ = self._create_email('bulk-arch-idem@example.ru')
        url = reverse('mail:bulk_archive')
        self.client.post(url, {'ids': [email.pk]})
        response = self.client.post(url, {'ids': [email.pk]}, follow=True)

        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.ARCHIVED)
        self.assertTrue(
            any('уже в архиве: 1' in text for text in self._messages(response)),
        )

    def test_archive_requires_right(self):
        email, _ = self._create_email('bulk-arch-rights@example.ru')
        self.client.force_login(self.viewer)

        response = self.client.post(
            reverse('mail:bulk_archive'), {'ids': [email.pk]},
        )

        self.assertEqual(response.status_code, 403)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.NEW)


class BulkConfirmBindingTests(BulkBase):
    def _confirmable(self, message_id: str, **overrides):
        defaults = dict(
            suggested_category='TASK_REQUEST',
            suggested_object=self.project,
        )
        defaults.update(overrides)
        return self._mailbox_email(message_id, **defaults)

    def test_bulk_confirm_applies_only_with_category_and_object(self):
        good = self._confirmable('bulk-conf-good@example.ru')
        no_object = self._mailbox_email(
            'bulk-conf-no-object@example.ru',
            suggested_category='INFO',
        )
        no_category = self._mailbox_email(
            'bulk-conf-no-category@example.ru',
            suggested_object=self.project,
        )

        response = self.client.post(
            reverse('mail:bulk_confirm_binding'),
            {
                'ids': [good.pk, no_object.pk, no_category.pk],
                'next': '/mail/queue/',
            },
            follow=True,
        )

        self.assertEqual(
            response.redirect_chain[-1][0], '/mail/queue/',
        )
        good.refresh_from_db()
        no_object.refresh_from_db()
        no_category.refresh_from_db()
        self.assertIsNotNone(good.binding_confirmed_at)
        self.assertEqual(good.project_id, self.project.pk)
        self.assertEqual(good.category, 'TASK_REQUEST')
        self.assertTrue(MailTask.objects.filter(email=good).exists())
        self.assertIsNone(no_object.binding_confirmed_at)
        self.assertIsNone(no_category.binding_confirmed_at)
        messages = '\n'.join(self._messages(response))
        self.assertIn('Обработано: 1', messages)
        self.assertIn('пропущено: 2', messages)
        self.assertIn('без объекта: 1', messages)
        self.assertIn('без категории: 1', messages)

    def test_bulk_confirm_is_idempotent(self):
        good = self._confirmable('bulk-conf-idem@example.ru')
        url = reverse('mail:bulk_confirm_binding')
        self.client.post(url, {'ids': [good.pk]})
        response = self.client.post(
            url, {'ids': [good.pk], 'next': '/mail/queue/'}, follow=True,
        )

        good.refresh_from_db()
        self.assertIsNotNone(good.binding_confirmed_at)
        messages = '\n'.join(self._messages(response))
        self.assertIn('Обработано: 0', messages)
        self.assertIn('уже подтверждено: 1', messages)

    def test_single_confirmation_scenario_unchanged(self):
        """Единичная форма подтверждения работает как раньше."""
        email = self._confirmable('bulk-conf-single@example.ru')
        response = self.client.post(
            reverse('mail:confirm_binding', args=[email.pk]),
            {
                'object_id': str(self.project.pk),
                'category': 'TASK_REQUEST',
            },
        )
        self.assertEqual(response.status_code, 302)
        email.refresh_from_db()
        self.assertIsNotNone(email.binding_confirmed_at)


class BulkSecurityTests(BulkBase):
    def test_foreign_and_missing_ids_are_indistinguishable(self):
        foreign = IncomingEmail.objects.create(
            company=self.other_company,
            email_account=self.other_account,
            message_id='bulk-foreign@example.ru',
            subject='Чужое письмо',
            received_at=timezone.now(),
            status=IncomingEmail.Status.NEW,
        )
        url = reverse('mail:bulk_spam')

        foreign_response = self.client.post(
            url, {'ids': [foreign.pk]}, follow=True,
        )
        missing_response = self.client.post(
            url, {'ids': [99999999]}, follow=True,
        )

        foreign_messages = '\n'.join(self._messages(foreign_response))
        missing_messages = '\n'.join(self._messages(missing_response))
        self.assertIn('Обработано: 0', foreign_messages)
        self.assertIn('не в вашей области: 1', foreign_messages)
        self.assertIn('Обработано: 0', missing_messages)
        self.assertIn('не в вашей области: 1', missing_messages)
        foreign.refresh_from_db()
        self.assertEqual(foreign.status, IncomingEmail.Status.NEW)

    def test_post_limit_200_ids(self):
        email, _ = self._create_email('bulk-limit@example.ru')
        ids = list(range(1, 202))  # 201 уникальный id

        response = self.client.post(
            reverse('mail:bulk_archive'), {'ids': ids}, follow=True,
        )

        self.assertEqual(
            response.redirect_chain[-1][0], reverse('mail:inbox'),
        )
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.NEW)
        messages = '\n'.join(self._messages(response))
        self.assertIn('не более 200', messages)

    def test_empty_selection_is_reported(self):
        response = self.client.post(
            reverse('mail:bulk_spam'), {}, follow=True,
        )

        self.assertEqual(
            response.redirect_chain[-1][0], reverse('mail:inbox'),
        )
        self.assertIn(
            'Не выбрано ни одного письма',
            '\n'.join(self._messages(response)),
        )

    def test_csrf_is_required(self):
        email, _ = self._create_email('bulk-csrf@example.ru')
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.gip)

        response = csrf_client.post(
            reverse('mail:bulk_spam'), {'ids': [email.pk]},
        )

        self.assertEqual(response.status_code, 403)
        email.refresh_from_db()
        self.assertEqual(email.status, IncomingEmail.Status.NEW)

    def test_action_is_atomic_on_unexpected_error(self):
        first = self._mailbox_email(
            'bulk-atomic-a@example.ru',
            suggested_category='TASK_REQUEST',
            suggested_object=self.project,
        )
        second = self._mailbox_email(
            'bulk-atomic-b@example.ru',
            suggested_category='TASK_REQUEST',
            suggested_object=self.project,
        )

        def broken_confirm(user, email_id, **kwargs):
            if email_id == first.pk:
                IncomingEmail.objects.filter(pk=email_id).update(
                    binding_confirmed_at=timezone.now(),
                )
                return None
            raise RuntimeError('boom')

        self.client.raise_request_exception = False
        with mock.patch(
            'mail.domain.services.confirm_email_binding',
            side_effect=broken_confirm,
        ):
            response = self.client.post(
                reverse('mail:bulk_confirm_binding'),
                {'ids': [first.pk, second.pk]},
            )

        self.assertEqual(response.status_code, 500)
        first.refresh_from_db()
        self.assertIsNone(first.binding_confirmed_at)

    def test_safe_next_rejects_external_redirect(self):
        email, _ = self._create_email('bulk-next@example.ru')

        response = self.client.post(
            reverse('mail:bulk_spam'),
            {'ids': [email.pk], 'next': '//evil.example.com/'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('mail:inbox'))


class BulkPanelWiringTests(BulkBase):
    """М-4-UI-3-fix: подключение mail_bulk.js и sticky-слои панели.

    Проверяется контракт подключения (скрипт есть на обоих экранах, не
    зависит от блока extra_js, форма ищется по data-role) и шкала
    z-index/sticky в исходном redesign.css. Поведение в браузере —
    отдельная ручная проверка, здесь только регрессия разметки/стилей.
    """

    @staticmethod
    def _read(relative: str) -> str:
        return (
            Path(settings.BASE_DIR) / relative
        ).read_text(encoding='utf-8')

    def _registry(self) -> str:
        return self.client.get(reverse('mail:inbox')).content.decode()

    def _queue(self) -> str:
        return self.client.get(
            reverse('mail:owner_queue'),
        ).content.decode()

    def test_mail_bulk_script_is_connected_on_both_pages(self):
        for content in (self._registry(), self._queue()):
            self.assertEqual(content.count('js/mail_bulk.js'), 1)
            self.assertIn('?v=20261206-m4ui3-fix', content)
            self.assertIn('defer', content)

    def test_script_tag_is_not_tied_to_extra_js_block(self):
        for template in (
            'mail/templates/mail/inbox.html',
            'mail/templates/mail/queue.html',
        ):
            source = self._read(template)
            self.assertIn('js/mail_bulk.js', source)
            self.assertNotIn('{% block extra_js %}', source)

    def test_both_forms_have_data_role_instead_of_hardcoded_id(self):
        self.assertIn(
            'id="mailBulkForm" data-role="mail-bulk-form"',
            self._registry(),
        )
        self.assertIn(
            'id="mailQueueBulkForm" data-role="mail-bulk-form"',
            self._queue(),
        )

    def test_panel_is_initially_hidden(self):
        for content in (self._registry(), self._queue()):
            self.assertRegex(
                content,
                r'data-role="mail-bulk-panel"[^>]*\shidden(\s|>)',
            )

    def test_js_scopes_by_data_role_and_exposes_ready_flag(self):
        source = self._read('static/js/mail_bulk.js')
        self.assertIn('[data-role="mail-bulk-form"]', source)
        self.assertIn('[data-role="mail-bulk-panel"]', source)
        self.assertIn('[data-role="mail-bulk-count"]', source)
        self.assertIn('[data-role="mail-select-all"]', source)
        # Ни один id формы не захардкожен: реестр и очередь дают свои id.
        self.assertNotIn('mailBulkForm', source)
        self.assertNotIn('mailQueueBulkForm', source)
        self.assertIn('__mailBulkReady', source)

    def test_css_layer_tokens_are_ordered(self):
        css = self._read('static/css/redesign.css')
        values = {}
        for token in (
            '--z-topbar',
            '--z-mail-sticky-head',
            '--z-mail-bulk-panel',
            '--z-mail-thead',
        ):
            match = re.search(rf'{re.escape(token)}:\s*(\d+)', css)
            self.assertIsNotNone(match, token)
            values[token] = int(match.group(1))
        self.assertGreater(
            values['--z-topbar'], values['--z-mail-sticky-head'],
        )
        self.assertGreater(
            values['--z-mail-sticky-head'], values['--z-mail-bulk-panel'],
        )
        self.assertGreater(
            values['--z-mail-bulk-panel'], values['--z-mail-thead'],
        )

    def test_bulk_panel_is_sticky_at_viewport_bottom(self):
        css = self._read('static/css/redesign.css')
        block = re.search(r'\.mail-bulk-panel\s*\{([^}]*)\}', css)
        self.assertIsNotNone(block)
        body = block.group(1)
        self.assertIn('position: sticky', body)
        self.assertIn('bottom: 12px', body)
        self.assertIn('z-index: var(--z-mail-bulk-panel)', body)

    def test_queue_thead_sticks_under_topbar(self):
        css = self._read('static/css/redesign.css')
        block = re.search(
            r'\[data-role="mail-queue-table"\] thead th\s*\{([^}]*)\}',
            css,
        )
        self.assertIsNotNone(block)
        body = block.group(1)
        self.assertIn('position: sticky', body)
        self.assertIn('top: var(--topbar-h)', body)
        self.assertIn('z-index: var(--z-mail-thead)', body)

    def test_sticky_filter_head_uses_topbar_offset(self):
        css = self._read('static/css/redesign.css')
        block = re.search(r'\.mail-sticky-head\s*\{([^}]*)\}', css)
        self.assertIsNotNone(block)
        body = block.group(1)
        self.assertIn('top: var(--topbar-h)', body)
        self.assertIn('z-index: var(--z-mail-sticky-head)', body)
