"""Тесты SSO-защиты UI Вор-билдера (nginx auth_request + cookie .stream-cad.ru)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from storage.domain.models import Company, UserProfile
from vor_builder import views

User = get_user_model()

UI_URL = 'https://vor-builder.stream-cad.ru/'


@override_settings(
    VOR_BUILDER_UI_URL=UI_URL,
    VOR_SSO_COOKIE_DOMAIN='.stream-cad.ru',
)
class VorBuilderSsoTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания SSO')
        self.user = User.objects.create_user('sso_user', password='pass')
        UserProfile.objects.update_or_create(
            user=self.user, defaults={'role': 'gip', 'company': self.company}
        )
        self.auth_url = reverse('vor_builder:sso_auth')
        self.login_url = reverse('vor_builder:sso_login')
        self.cookie = views._sso_value(self.user)

    def test_auth_without_cookie_returns_401(self):
        response = self.client.get(self.auth_url)
        self.assertEqual(response.status_code, 401)

    def test_auth_with_bad_cookie_returns_401(self):
        self.client.cookies[views._SSO_COOKIE] = 'not-a-valid-cookie'
        response = self.client.get(self.auth_url)
        self.assertEqual(response.status_code, 401)

    def test_auth_with_valid_cookie_returns_200(self):
        self.client.cookies[views._SSO_COOKIE] = self.cookie
        response = self.client.get(self.auth_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-Vor-User'], str(self.user.pk))

    def test_auth_unknown_user_returns_401(self):
        other = User.objects.create_user('ghost', password='pass')
        token = views._sso_value(other)
        other.delete()
        self.client.cookies[views._SSO_COOKIE] = token
        response = self.client.get(self.auth_url)
        self.assertEqual(response.status_code, 401)

    def test_sso_login_requires_authentication(self):
        response = self.client.get(self.login_url, {'next': UI_URL})
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_sso_login_sets_cookie_and_redirects_to_ui(self):
        self.client.force_login(self.user)
        response = self.client.get(self.login_url, {'next': UI_URL + 'x/'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], UI_URL + 'x/')
        cookie = response.cookies.get(views._SSO_COOKIE)
        self.assertIsNotNone(cookie)
        self.assertEqual(cookie['domain'], '.stream-cad.ru')
        self.assertTrue(cookie['httponly'])

    def test_sso_login_rejects_foreign_redirect(self):
        self.client.force_login(self.user)
        response = self.client.get(
            self.login_url, {'next': 'https://evil.example/'}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], UI_URL)

    def test_sso_login_without_next_redirects_to_ui(self):
        self.client.force_login(self.user)
        response = self.client.get(self.login_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], UI_URL)
