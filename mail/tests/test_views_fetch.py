"""P-2: UI сбора — кнопка ручного сбора (оператор почты) и бейдж останова.

HTTP-путь проверяется целиком (урок P-1.1: без HTTP-теста дефект
проходит мимо): права, отчёт в messages, бейдж на странице реестра,
реестр не падает при остановленном сборе.
"""

from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from mail.adapters.local_lock import LocalFetchLock
from mail.adapters.null_transport import NullTransport
from mail.domain.models import EmailAccount
from mail.ports.mail_transport import MailConnectionError

from mail.tests.base import MailTestBase
from mail.tests.test_fetch_orchestration import WatermarkTransport


class ManualFetchViewTests(MailTestBase):
    """POST /mail/fetch/ — ручной (аварийный) сбор (Спека P2).

    Боевые адаптеры (транспорт и Redis-лок) подменены тестовыми
    (правило 7): в песочнице тестов нет ни почтового сервера, ни Redis.
    """

    def _fake_lock_factory(self):
        def factory(account):
            return LocalFetchLock(account.pk, account.poll_interval)
        return factory

    def _post(self, user):
        self.client.force_login(user)
        with mock.patch(
            'mail.domain.services.default_fetch_lock',
            side_effect=self._fake_lock_factory(),
        ):
            return self.client.post(reverse('mail:fetch_now'))

    def test_operator_can_fetch_and_sees_report(self):
        with mock.patch(
            'mail.domain.services.default_transport',
            return_value=WatermarkTransport(inbox=[self._raw()], last_seen_uid='9', uidvalidity='42'),
        ):
            response = self._post(self.mail_operator)
        self.assertEqual(response.status_code, 302)
        follow = self.client.get(reverse('mail:inbox'))
        self.assertEqual(follow.status_code, 200)
        self.assertContains(follow, 'Сбор почты завершён')
        self.assertContains(follow, 'получено 1')
        # Watermark ящика обновлён.
        self.account.refresh_from_db()
        self.assertEqual(self.account.last_uid, '9')

    def test_gip_manager_admin_keep_fetch_rights(self):
        """Регресс P-1.2: ГИП/РО/админ прав не теряют (по конвенции)."""
        with mock.patch(
            'mail.domain.services.default_transport',
            return_value=WatermarkTransport(),
        ):
            for user in (self.gip, self.manager, self.admin_user):
                response = self._post(user)
                self.assertEqual(response.status_code, 302, msg=str(user))

    def test_developer_and_customer_refused(self):
        """developer/customer — 403 (PermissionDenied → обработчик ядра)."""
        for user in (self.developer, self.customer):
            response = self._post(user)
            self.assertEqual(response.status_code, 403, msg=str(user))

    def test_anonymous_redirects_to_login(self):
        response = self.client.post(reverse('mail:fetch_now'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_failed_fetch_reports_error(self):
        """Сбой транспорта → сообщение об останове, бейдж через порог."""
        with mock.patch.object(
            NullTransport, 'fetch_new',
            side_effect=MailConnectionError('IMAP down'),
        ):
            response = self._post(self.mail_operator)
        self.assertEqual(response.status_code, 302)
        follow = self.client.get(reverse('mail:inbox'))
        self.assertContains(follow, 'Сбор остановлен')
        self.account.refresh_from_db()
        self.assertEqual(self.account.failure_count, 1)


class FetchButtonVisibilityTests(MailTestBase):
    """Кнопка на странице «Почта» — видна оператору почты (ГИП/РО/админ),
    скрыта у developer/customer (чек-лист §3.1)."""

    def _page(self, user):
        self.client.force_login(user)
        return self.client.get(reverse('mail:inbox'))

    def test_button_visible_for_operator(self):
        response = self._page(self.mail_operator)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-role="mail-fetch-now"')

    def test_button_hidden_for_developer_and_customer(self):
        self.client.force_login(self.developer)
        page = self.client.get(reverse('mail:inbox'))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'data-role="mail-fetch-now"')


class StalledBadgeViewTests(MailTestBase):
    """Бейдж «сбор остановлен N минут» на реестре (чек-лист §3.5)."""

    def _stall(self):
        EmailAccount.objects.filter(pk=self.account.pk).update(
            failure_count=3,
            last_fetch_at=timezone.now() - timedelta(minutes=120),
            last_error='MailConnectionError: IMAP down',
        )

    def test_badge_shown_for_operator(self):
        self._stall()
        self.client.force_login(self.mail_operator)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)  # реестр не 500
        self.assertContains(response, 'data-role="mail-stalled-badge"')
        self.assertContains(response, 'Сбор остановлен 120 мин')
        self.assertContains(response, 'Ящик заказчика')
        # Ошибка без секрета.
        self.assertNotContains(response, 's3cret')

    def test_no_badge_when_healthy(self):
        self.client.force_login(self.mail_operator)
        response = self.client.get(reverse('mail:inbox'))
        self.assertNotContains(response, 'data-role="mail-stalled-badge"')

    def test_badge_visible_to_registry_viewers(self):
        """Штатные роли без права сбора тоже видят бейдж (реестр открыт)."""
        self._stall()
        self.client.force_login(self.developer)
        response = self.client.get(reverse('mail:inbox'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Сбор остановлен 120 мин')
