"""Тесты автозаведения демо-доступа (``POST /api/v1/demo-access/``).

Покрытие контракта оркестратора:

* доступ — заголовок ``X-Demo-Token`` против env ``DEMO_ACCESS_TOKEN``:
  без токена, неверный токен, пустой env → ``403 {"detail": "forbidden"}``;
* успешная заявка → ``201`` и созданная компания, пользователь
  ``username = email``, профиль ``role='admin'``, ``company``,
  ``demo_expires_at`` = now + 30 дней (±5 минут), пароль из ответа
  действительно проходит ``check_password``;
* занятый email/username (без учёта регистра) → ``409 {"code": "email_exists"}``
  и ничего не создано и не изменено;
* ``400`` — невалидный email, пустое/длинное название компании, длинное имя,
  длинный комментарий;
* отказ (403/409) не трогает чужого и неактивного пользователя;
* команда ``deactivate_expired_demos`` — деактивирует только активных
  пользователей с истёкшим ``demo_expires_at``, идемпотентна.

Учёт числа компаний и пользователей — **дельтами**: в тестовой базе после
миграций уже есть сидируемая компания («Моя компания»), поэтому «ничего не
создано» проверяется сравнением с базой до запроса, а не абсолютным нулём.
"""

import json
import logging
import os
from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from storage.domain.models import Company, UserProfile

DEMO_ACCESS_URL = '/api/v1/demo-access/'
DEMO_TOKEN = 'test-demo-token'
TOKEN_ENV = 'DEMO_ACCESS_TOKEN'


class DemoAccessTestBase(TestCase):
    """Общая фикстура: env-секрет и помощник POST."""

    def setUp(self):
        self._env = patch.dict(os.environ, {TOKEN_ENV: DEMO_TOKEN})
        self._env.start()
        self.addCleanup(self._env.stop)

    def post_demo(self, payload=None, *, token=DEMO_TOKEN, raw=None):
        headers = {}
        if token is not None:
            headers['HTTP_X_DEMO_TOKEN'] = token
        body = raw if raw is not None else json.dumps(payload or {})
        return self.client.post(
            DEMO_ACCESS_URL,
            data=body,
            content_type='application/json',
            **headers,
        )

    @staticmethod
    def counts():
        return Company.objects.count(), User.objects.count()

    @staticmethod
    def valid_payload(**overrides):
        payload = {
            'name': 'Иван',
            'email': 'guest@example.com',
            'company': 'ООО Демо',
            'comment': 'Хочу посмотреть',
        }
        payload.update(overrides)
        return payload


class DemoAccessTokenTests(DemoAccessTestBase):
    """Проверка секретного заголовка: доступ только со совпавшим токеном."""

    def test_no_token_forbidden(self):
        before = self.counts()
        response = self.post_demo(self.valid_payload(), token=None)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'detail': 'forbidden'})
        self.assertEqual(self.counts(), before)

    def test_wrong_token_forbidden(self):
        before = self.counts()
        response = self.post_demo(self.valid_payload(), token='wrong-token')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'detail': 'forbidden'})
        self.assertEqual(self.counts(), before)

    def test_empty_token_header_forbidden(self):
        response = self.post_demo(self.valid_payload(), token='')
        self.assertEqual(response.status_code, 403)

    def test_env_secret_not_configured_forbidden(self):
        before = self.counts()
        with patch.dict(os.environ, {TOKEN_ENV: ''}):
            response = self.post_demo(self.valid_payload())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'detail': 'forbidden'})
        self.assertEqual(self.counts(), before)

    def test_bearer_token_does_not_replace_demo_token(self):
        response = self.client.post(
            DEMO_ACCESS_URL,
            data=json.dumps(self.valid_payload()),
            content_type='application/json',
            HTTP_AUTHORIZATION='Bearer whatever',
        )
        self.assertEqual(response.status_code, 403)


class DemoAccessCreateTests(DemoAccessTestBase):
    """Успешная заявка: компания, пользователь, профиль, срок и пароль."""

    def test_creates_company_user_and_profile(self):
        before_companies, before_users = self.counts()
        started = timezone.now()
        response = self.post_demo({
            'name': 'Иван',
            'email': 'guest@example.com',
            'company': '  ООО Демо  ',
            'comment': 'Хочу посмотреть',
        })
        self.assertEqual(response.status_code, 201)

        body = response.json()
        self.assertEqual(
            set(body), {'login', 'password', 'expires_at', 'company'},
        )
        self.assertEqual(body['login'], 'guest@example.com')
        self.assertEqual(body['company'], 'ООО Демо')

        self.assertEqual(Company.objects.count(), before_companies + 1)
        self.assertEqual(User.objects.count(), before_users + 1)
        company = Company.objects.get(name='ООО Демо')

        user = User.objects.get(username='guest@example.com')
        self.assertEqual(user.email, 'guest@example.com')
        self.assertEqual(user.first_name, 'Иван')
        self.assertTrue(user.is_active)
        self.assertTrue(check_password(body['password'], user.password))

        profile = user.userprofile
        self.assertEqual(profile.company_id, company.pk)
        self.assertEqual(profile.role, 'admin')
        self.assertIsNotNone(profile.demo_expires_at)

        expected = started + timedelta(days=30)
        self.assertLessEqual(
            abs((profile.demo_expires_at - expected).total_seconds()), 300,
        )

        expires_at = datetime.fromisoformat(body['expires_at'])
        self.assertLessEqual(
            abs((expires_at - expected).total_seconds()), 300,
        )

    def test_optional_fields_can_be_omitted(self):
        response = self.post_demo({
            'email': 'no-name@example.com',
            'company': 'ООО Без имени',
        })
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(username='no-name@example.com')
        self.assertEqual(user.first_name, '')

    def test_duplicate_email_conflict(self):
        payload = {
            'email': 'dup@example.com',
            'company': 'ООО Первая',
        }
        self.assertEqual(self.post_demo(payload).status_code, 201)
        count_after_first = Company.objects.count()

        response = self.post_demo({
            'email': 'dup@example.com',
            'company': 'ООО Вторая',
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {'code': 'email_exists'})
        self.assertEqual(Company.objects.count(), count_after_first)
        self.assertEqual(User.objects.filter(username='dup@example.com').count(), 1)
        self.assertFalse(Company.objects.filter(name='ООО Вторая').exists())

    def test_duplicate_email_case_insensitive(self):
        self.assertEqual(
            self.post_demo({
                'email': 'Case@Example.com',
                'company': 'ООО Первая',
            }).status_code,
            201,
        )
        before = self.counts()
        response = self.post_demo({
            'email': 'case@example.com',
            'company': 'ООО Вторая',
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {'code': 'email_exists'})
        self.assertEqual(self.counts(), before)

    def test_duplicate_username_even_if_email_differs_on_other_user(self):
        User.objects.create_user(
            username='taken@example.com',
            email='other@example.com',
            password='x',
        )
        before = self.counts()
        response = self.post_demo({
            'email': 'taken@example.com',
            'company': 'ООО Демо',
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {'code': 'email_exists'})
        self.assertEqual(self.counts(), before)


class DemoAccessValidationTests(DemoAccessTestBase):
    """400 на невалидное тело; ничего не создаётся."""

    def assert_bad_request(self, payload):
        before = self.counts()
        response = self.post_demo(payload)
        self.assertEqual(response.status_code, 400, payload)
        self.assertEqual(self.counts(), before, payload)

    def test_invalid_email(self):
        self.assert_bad_request({'email': 'not-an-email', 'company': 'ООО Демо'})

    def test_email_required(self):
        self.assert_bad_request({'company': 'ООО Демо'})

    def test_empty_company(self):
        self.assert_bad_request({'email': 'a@example.com', 'company': ''})

    def test_blank_company(self):
        self.assert_bad_request({'email': 'a@example.com', 'company': '   '})

    def test_company_too_long(self):
        self.assert_bad_request({
            'email': 'a@example.com',
            'company': 'О' * 256,
        })

    def test_name_too_long(self):
        self.assert_bad_request({
            'email': 'a@example.com',
            'company': 'ООО Демо',
            'name': 'И' * 101,
        })

    def test_comment_too_long(self):
        self.assert_bad_request({
            'email': 'a@example.com',
            'company': 'ООО Демо',
            'comment': 'x' * 2001,
        })

    def test_company_required(self):
        self.assert_bad_request({'email': 'a@example.com'})

    def test_company_max_length_boundary_accepted(self):
        response = self.post_demo({
            'email': 'boundary@example.com',
            'company': 'О' * 255,
        })
        self.assertEqual(response.status_code, 201)


class DemoAccessOtherUsersTests(DemoAccessTestBase):
    """Отказ не трогает чужого и неактивного пользователя."""

    def test_conflict_does_not_touch_inactive_user(self):
        inactive = User.objects.create_user(
            username='inactive@example.com',
            email='inactive@example.com',
            password='old-password',
            is_active=False,
        )
        profile = inactive.userprofile
        profile.role = 'admin'
        profile.demo_expires_at = timezone.now() + timedelta(days=10)
        profile.save()
        old_hash = inactive.password
        before_companies = Company.objects.count()

        response = self.post_demo({
            'email': 'INACTIVE@example.com',
            'company': 'ООО Новая',
        })
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {'code': 'email_exists'})

        inactive.refresh_from_db()
        self.assertFalse(inactive.is_active)
        self.assertEqual(inactive.password, old_hash)
        self.assertEqual(inactive.userprofile.company_id, profile.company_id)
        self.assertEqual(Company.objects.count(), before_companies)
        self.assertFalse(Company.objects.filter(name='ООО Новая').exists())

    def test_conflict_does_not_touch_foreign_company_user(self):
        foreign_company = Company.objects.create(name='ООО Чужая')
        foreign = User.objects.create_user(
            username='foreign@example.com',
            email='foreign@example.com',
            password='foreign-password',
        )
        profile = foreign.userprofile
        profile.company = foreign_company
        profile.role = 'admin'
        profile.save()
        old_hash = foreign.password
        before_companies = Company.objects.count()

        response = self.post_demo({
            'email': 'foreign@example.com',
            'company': 'ООО Новая',
        })
        self.assertEqual(response.status_code, 409)

        foreign.refresh_from_db()
        self.assertTrue(foreign.is_active)
        self.assertEqual(foreign.password, old_hash)
        self.assertEqual(foreign.userprofile.company_id, foreign_company.pk)
        self.assertEqual(Company.objects.count(), before_companies)
        self.assertFalse(Company.objects.filter(name='ООО Новая').exists())

    def test_forbidden_request_does_not_touch_existing_users(self):
        existing = User.objects.create_user(
            username='keep@example.com',
            email='keep@example.com',
            password='keep-password',
        )
        response = self.post_demo({
            'email': 'keep@example.com',
            'company': 'ООО Новая',
        }, token='wrong')
        self.assertEqual(response.status_code, 403)

        existing.refresh_from_db()
        self.assertTrue(existing.is_active)
        self.assertEqual(existing.userprofile.role, 'viewer')
        self.assertIsNone(existing.userprofile.demo_expires_at)


class DeactivateExpiredDemosCommandTests(TestCase):
    """Команда ``deactivate_expired_demos`` — только просроченные демо."""

    def make_user(self, email, *, expires_at=None, is_active=True, role='admin'):
        user = User.objects.create_user(
            username=email,
            email=email,
            password='password',
            is_active=is_active,
        )
        profile = user.userprofile
        profile.role = role
        profile.demo_expires_at = expires_at
        profile.save()
        return user

    def run_command(self):
        from io import StringIO
        out = StringIO()
        call_command('deactivate_expired_demos', stdout=out)
        return out.getvalue()

    def test_deactivates_only_expired_active_demo_users(self):
        now = timezone.now()
        expired = self.make_user(
            'expired@example.com',
            expires_at=now - timedelta(days=1),
        )
        future = self.make_user(
            'future@example.com',
            expires_at=now + timedelta(days=1),
        )
        no_expiry = self.make_user('nodeadline@example.com')
        already_inactive = self.make_user(
            'inactive@example.com',
            expires_at=now - timedelta(days=1),
            is_active=False,
        )
        non_demo_active = self.make_user(
            'nondemo@example.com',
            is_active=True,
        )

        output = self.run_command()

        expired.refresh_from_db()
        future.refresh_from_db()
        no_expiry.refresh_from_db()
        already_inactive.refresh_from_db()
        non_demo_active.refresh_from_db()

        self.assertFalse(expired.is_active)
        self.assertTrue(future.is_active)
        self.assertTrue(no_expiry.is_active)
        self.assertFalse(already_inactive.is_active)
        self.assertTrue(non_demo_active.is_active)
        self.assertRegex(output, r'\b1\b')

    def test_command_is_idempotent(self):
        expired = self.make_user(
            'expired@example.com',
            expires_at=timezone.now() - timedelta(days=1),
        )
        first = self.run_command()
        self.assertRegex(first, r'\b1\b')
        expired.refresh_from_db()
        self.assertFalse(expired.is_active)

        second = self.run_command()
        self.assertRegex(second, r'\b0\b')
        expired.refresh_from_db()
        self.assertFalse(expired.is_active)

    def test_command_without_demo_users_reports_zero(self):
        self.make_user('plain@example.com')
        output = self.run_command()
        self.assertRegex(output, r'\b0\b')


class DemoAccessLoggingTests(DemoAccessTestBase):
    """Пароль из ответа не попадает в лог запроса."""

    def test_password_not_logged(self):
        captured = []

        class _Capture(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        handler = _Capture(level=logging.DEBUG)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            response = self.post_demo({
                'email': 'log@example.com',
                'company': 'ООО Лог',
            })
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)

        self.assertEqual(response.status_code, 201)
        password = response.json()['password']
        self.assertFalse(
            any(password in message for message in captured),
            'пароль из ответа попал в лог',
        )


__all__ = [
    'DeactivateExpiredDemosCommandTests',
    'DemoAccessCreateTests',
    'DemoAccessLoggingTests',
    'DemoAccessOtherUsersTests',
    'DemoAccessTokenTests',
    'DemoAccessValidationTests',
]
