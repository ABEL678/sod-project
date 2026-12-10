"""P-1: страница «Почта» — реестр с фильтрами, карточка, действия
(HTMX), заглушки P-3, доступ по правам и компаниям (Спека P1)."""

from django.urls import reverse

from mail.tests.base import MailTestBase


class RegistryAccessTests(MailTestBase):
    """Доступ к реестру: вход, роли, мультитенантность."""

    def test_anonymous_redirects_to_login(self):
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_external_role_is_forbidden(self):
        """Заказчик/смежник — внешние роли, реестр недоступен (403)."""
        self.client.force_login(self.customer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 403)

    def test_registry_shows_only_own_company_emails(self):
        """Штатная роль видит письма своей компании; чужие — нет."""
        email_a, _ = self._create_email('mid-view-a@example.ru')
        from mail.domain.services import create_incoming_email

        email_b, _ = create_incoming_email(
            self.other_account,
            self._raw('mid-view-b@example.ru', subject='Письмо чужой компании'),
        )
        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        emails = list(response.context['emails'])
        self.assertIn(email_a, emails)
        self.assertNotIn(email_b, emails)
        content = response.content.decode()
        self.assertIn(email_a.registered_no, content)
        # Чужое письмо в списке не отрисовывается (номера обеих компаний
        # могут совпадать — счётчики раздельные, проверяем уникальную тему).
        self.assertNotIn(email_b.subject, content)


class RegistryFilterTests(MailTestBase):
    """Фильтры реестра (статус, срок) и HTMX-фрагмент."""

    def test_status_and_due_filters(self):
        """Фильтр по статусу и по сроку (просроченные)."""
        overdue, _ = self._create_email('mid-f-o@example.ru')
        overdue.due_date = self.yesterday()
        overdue.save(update_fields=['due_date'])
        self._create_email('mid-f-n@example.ru')  # new без срока

        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:inbox'), {'status': 'new'})
        emails = list(response.context['emails'])
        self.assertEqual(len(emails), 2)
        response = self.client.get(reverse('mail:inbox'), {'due': 'overdue'})
        emails = list(response.context['emails'])
        self.assertEqual([email.pk for email in emails], [overdue.pk])

    def test_htmx_request_renders_partial_only(self):
        """HTMX-запрос перегружает только список (_inbox_table.html)."""
        self._create_email('mid-hx@example.ru')
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:inbox'), HTTP_HX_REQUEST='true')
        self.assertTemplateUsed(response, 'mail/_inbox_table.html')
        self.assertTemplateNotUsed(response, 'mail/inbox.html')
        self.assertIn('mail-list', response.content.decode())

    def test_assigned_to_filter_http_200_and_scoping(self):
        """Регрессия P-1.1 (приёмка 9.1): GET /mail/?assigned_to=<pk>.

        Раньше падал 500: в фильтр подставлялся queryset UserProfile
        при поле assigned_to — FK на User. Теперь ответ 200, в
        фрагменте только письма назначенного исполнителя.
        """
        mine, _ = self._create_email('mid-flt-a@example.ru')
        mine.assigned_to = self.developer
        mine.save(update_fields=['assigned_to'])
        other, _ = self._create_email('mid-flt-b@example.ru')
        other.assigned_to = self.gip  # другой исполнитель компании A
        other.save(update_fields=['assigned_to'])
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:inbox'),
            {'assigned_to': self.developer.pk},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'mail/_inbox_table.html')
        emails = list(response.context['emails'])
        self.assertEqual([email.pk for email in emails], [mine.pk])
        content = response.content.decode()
        self.assertIn(mine.registered_no, content)
        self.assertNotIn(other.registered_no, content)

    def test_assigned_to_filter_options_fullname_and_scope(self):
        """Подписи опций «Исполнитель» — ФИО (get_full_name), не
        «username - роль»; опции — только штатные своей компании.
        """
        self.developer.first_name = 'Иван'
        self.developer.last_name = 'Иванов'
        self.developer.save(update_fields=['first_name', 'last_name'])
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        # Подпись опции — ФИО пользователя (UserProfile ФИО не хранит).
        self.assertIn('Иван Иванов', content)
        # Бывшая подпись «username - роль» (str(UserProfile)) исчезла.
        self.assertNotIn(f'{self.developer.username} - developer', content)
        # Пользователь чужой компании в опциях фильтра отсутствует.
        self.assertNotIn(self.other_gip.username, content)

    def test_assigned_to_filter_no_cross_company_leak(self):
        """Мультитенантность фильтра: pk исполнителя компании B,
        подставленный вручную, не открывает письма чужой компании.
        """
        self._create_email('mid-flt-c@example.ru')
        from mail.domain.services import create_incoming_email

        email_b, _ = create_incoming_email(
            self.other_account,
            self._raw('mid-flt-d@example.ru', subject='Чужое письмо'),
        )
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('mail:inbox'), {'assigned_to': self.other_gip.pk},
        )
        self.assertEqual(response.status_code, 200)
        emails = list(response.context['emails'])
        self.assertNotIn(email_b, emails)
        self.assertNotIn(email_b.subject, response.content.decode())
        for email in emails:
            self.assertEqual(email.company, self.company)


class EmailCardTests(MailTestBase):
    """Карточка письма: вложения, действия, LLM-индикатор, доступ."""

    def test_card_shows_attachments_actions_and_llm_placeholder(self):
        """Карточка: вложение с SHA-256, панель действий, блок подсказки LLM."""
        email, _ = self._create_email('mid-card@example.ru')
        self.client.force_login(self.gip)
        response = self.client.get(reverse('mail:email_card', args=[email.pk]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('gpzu_scan.pdf', content)
        self.assertIn(email.attachments.first().sha256[:12], content)
        self.assertIn(reverse('mail:email_create_task', args=[email.pk]), content)
        # P-5: блок подсказки LLM на месте, запрос подсказки доступен роли
        # MAIL_OPERATOR_ROLES (вместо заглушки «этап P-5»).
        self.assertIn('mail-llm-hint', content)
        self.assertIn('mail-classify-request', content)
        self.assertIn(reverse('mail:email_classify', args=[email.pk]), content)
        self.assertIn(email.registered_no, content)

    def test_card_hidden_for_other_company(self):
        """Чужое письмо не открывается (404), даже у той же роли."""
        email, _ = self._create_email('mid-card-b@example.ru')
        self.client.force_login(self.other_gip)
        response = self.client.get(reverse('mail:email_card', args=[email.pk]))
        self.assertEqual(response.status_code, 404)

    def test_assign_action_rights_and_effect(self):
        """POST привязки: ГИП применяет, разработчику 403."""
        email, _ = self._create_email('mid-as@example.ru')
        url = reverse('mail:email_assign', args=[email.pk])
        self.client.force_login(self.developer)
        response = self.client.post(url, {'project_id': self.project.pk})
        self.assertEqual(response.status_code, 403)
        self.client.force_login(self.gip)
        response = self.client.post(
            url, {'project_id': self.project.pk, 'assignee_id': self.developer.pk},
        )
        self.assertEqual(response.status_code, 302)
        email.refresh_from_db()
        self.assertEqual(email.project, self.project)
        self.assertEqual(email.assigned_to, self.developer)

    def test_spam_action_hides_email_and_restores(self):
        """«Спам» через UI: письмо скрывается из реестра разработчика."""
        email, _ = self._create_email('mid-sp@example.ru')
        self.client.force_login(self.gip)
        self.assertEqual(
            self.client.post(reverse('mail:email_spam', args=[email.pk])).status_code, 302,
        )
        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertNotIn(email, list(response.context['emails']))
        self.client.force_login(self.gip)
        self.assertEqual(
            self.client.post(reverse('mail:email_spam_restore', args=[email.pk])).status_code, 302,
        )
        email.refresh_from_db()
        self.assertEqual(email.status, 'new')

    def test_conversion_actions_denied_for_non_converters(self):
        """P-3: заглушки 501 заменены реальными формами; developer
        (вне MAIL_OPERATOR_ROLES) получает 403 на все три конвертации."""
        email, _ = self._create_email('mid-stub@example.ru')
        self.client.force_login(self.developer)
        for url_name in ('email_create_task', 'email_register_document', 'email_forward'):
            response = self.client.get(reverse(f'mail:{url_name}', args=[email.pk]))
            self.assertEqual(response.status_code, 403)

    def test_attachment_download_rights(self):
        """Скачивание вложения — своя компания; чужая — 404."""
        email, _ = self._create_email('mid-att@example.ru')
        attachment = email.attachments.first()
        url = reverse('mail:attachment_download', args=[attachment.pk])
        self.client.force_login(self.developer)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            b''.join(response.streaming_content), b'%PDF-1.4 mail-attachment',
        )
        self.client.force_login(self.other_gip)
        self.assertEqual(self.client.get(url).status_code, 404)
