"""T7 плана v2: вьюха «ИИ компании» — права, форма, маска ключей, PRG.

Покрывается (план v2 §2.5, §3.2 T7, §2.10):

- доступ: аноним → 302; роли не ``admin`` → 403 (GET и POST); администратор
  без компании → 403; суперпользователь без компании → 403;
  ``AI_CHECKS_ENABLED=False`` → 404; CSRF; компания — только из профиля
  (``company_id``/``company`` из POST игнорируются);
- хранение ключей: в БД — Fernet-токен, в HTML — только «ключ задан / не
  задан» (ни открытого ключа, ни токена); поля ключей — ``type=password``
  без ``value``; после PRG поле пустое;
- сохранение: пустое поле не затирает ключ, «Очистить ключ» очищает,
  ``updated_by`` — автор правки, успех → ``messages.success`` + редирект;
- валидация: невалидный URL (http/userinfo/query/путь эндпоинта/непубличный
  адрес), ``openai_compatible`` без base_url/модели/ключа, модель GigaChat не
  из ``AI_AVAILABLE_MODELS``, ввод ключа без ``AI_SECRET_KEY`` — ошибка формы,
  запись не изменена/не создана;
- F-1 аудита P2: поля выключенной секции (``*_use_system=True``) не
  валидируются — возврат на системные настройки проходит при невалидном,
  не проходящем allowlist или DNS сохранённом ``base_url`` и при модели не из
  ``AI_AVAILABLE_MODELS``; сохранённые значения не теряются;
- смена пространства эмбеддингов → предупреждение (текст), постоянная
  подсказка о переиндексации в шаблоне;
- ссылка «ИИ компании» в «Панели управления» — только ``admin`` и только при
  включённом ИИ-контуре.

DNS-резолв ``net_guard`` в тестах подменяется: сеть не используется.
"""

from __future__ import annotations

import re
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from ai_checks.domain.crypto import encrypt_ai_secret, is_fernet_token
from ai_checks.domain.models import CompanyAISettings
from storage.domain.models import Company, UserProfile

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
PUBLIC_IP = '93.184.216.34'
PRIVATE_IP = '10.0.0.5'
OPENAI_BASE_URL = 'https://api.example.com/v1'
GIGACHAT_BASE_URL = 'https://api.giga.chat/v1'
OLD_LLM_SECRET = 'sk-old-llm-secret-value'
NEW_LLM_SECRET = 'sk-new-llm-secret-value'

AI_SETTINGS = dict(
    AI_CHECKS_ENABLED=True,
    AI_SECRET_KEY=TEST_AI_SECRET_KEY,
    AI_GIGACHAT_AUTH_KEY='sys-llm-key',
    AI_GIGACHAT_MODEL='GigaChat-2-Max',
    AI_GIGACHAT_TIMEOUT=60,
    AI_GIGACHAT_VERIFY_SSL=True,
    AI_GIGACHAT_API_BASE_URL=GIGACHAT_BASE_URL,
    AI_AVAILABLE_MODELS=[
        ('GigaChat-2', 'GigaChat-2 (Сбер, базовая)'),
        ('GigaChat-2-Max', 'GigaChat-2-Max (Сбер, быстрая)'),
        ('GigaChat-3-Pro', 'GigaChat-3-Pro (Сбер, мощная)'),
    ],
    AI_EMBEDDING_PROVIDER='cloudru',
    AI_EMBEDDING_API_KEY='sys-embed-key',
    AI_EMBEDDING_API_BASE_URL='https://foundation-models.api.cloud.ru',
    AI_EMBEDDING_VERIFY_SSL=True,
    AI_EMBEDDING_DIM=1024,
    AI_EMBEDDING_BATCH_SIZE=8,
    AI_EMBEDDING_TIMEOUT=60,
    AI_EMBEDDING_MODEL='',
    AI_COMPANY_AI_ALLOWED_HOSTS='',
)

ROW_FIELDS = (
    'llm_use_system', 'llm_provider', 'llm_model', 'llm_base_url',
    'llm_api_key_encrypted', 'embedding_use_system', 'embedding_provider',
    'embedding_model', 'embedding_base_url', 'embedding_api_key_encrypted',
)


def _snapshot(company):
    """Снимок полей настроек компании (или None, если записи нет)."""
    row = CompanyAISettings.objects.filter(company=company).first()
    if row is None:
        return None
    return {field: getattr(row, field) for field in ROW_FIELDS}


@override_settings(**AI_SETTINGS)
class AISettingsTestBase(TestCase):
    """Общие фикстуры: компании A/B, администратор A, DNS-заглушка."""

    def setUp(self):
        self.company_a = Company.objects.create(name='ИИ-Компания A')
        self.company_b = Company.objects.create(name='ИИ-Компания B')
        self.admin_a = self._user('ai_admin_a', 'admin', self.company_a)
        self.url = reverse('ai_checks:ai_settings')
        self._dns = patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            return_value=(PUBLIC_IP,),
        )
        self._dns.start()

    def tearDown(self):
        self._dns.stop()

    def _user(self, username, role, company):
        user = User.objects.create_user(
            username=username, password='TestPass123',
        )
        UserProfile.objects.update_or_create(
            user=user, defaults={'role': role, 'company': company},
        )
        return user

    @staticmethod
    def payload(**overrides):
        """POST-данные формы: по умолчанию — «системные настройки»."""
        data = {
            'llm_use_system': 'on',
            'llm_provider': 'gigachat',
            'llm_model': '',
            'llm_api_key': '',
            'llm_base_url': '',
            'embedding_use_system': 'on',
            'embedding_provider': 'cloudru',
            'embedding_model': '',
            'embedding_api_key': '',
            'embedding_base_url': '',
        }
        data.update(overrides)
        return data

    def make_row(self, company=None, **overrides):
        """Сохранить настройки компании (по умолчанию — с ключами LLM/эмбеддингов)."""
        fields = {
            'llm_use_system': False,
            'llm_provider': 'gigachat',
            'llm_model': 'GigaChat-2-Max',
            'llm_api_key_encrypted': encrypt_ai_secret(OLD_LLM_SECRET),
            'llm_base_url': '',
            'embedding_use_system': False,
            'embedding_provider': 'cloudru',
            'embedding_model': 'BAAI/bge-m3',
            'embedding_api_key_encrypted': encrypt_ai_secret('sk-old-embed'),
            'embedding_base_url': '',
        }
        fields.update(overrides)
        return CompanyAISettings.objects.create(
            company=company or self.company_a, **fields,
        )


class AISettingsAccessTests(AISettingsTestBase):
    """Права и гейт (GET/POST одинаково)."""

    def test_anonymous_redirected_to_login(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        response = self.client.post(self.url, self.payload())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith('/login/'))

    def test_non_admin_roles_forbidden(self):
        self.make_row()
        before = _snapshot(self.company_a)
        for index, role in enumerate(
            ('gip', 'manager', 'developer', 'viewer', 'normocontrol', 'checker'),
        ):
            user = self._user(f'ai_role_{index}', role, self.company_a)
            self.client.force_login(user)
            with self.subTest(role=role, method='GET'):
                self.assertEqual(self.client.get(self.url).status_code, 403)
            with self.subTest(role=role, method='POST'):
                response = self.client.post(
                    self.url,
                    self.payload(
                        llm_use_system='',
                        llm_api_key='sk-hacked',
                        company_id=self.company_b.pk,
                    ),
                )
                self.assertEqual(response.status_code, 403)
        self.assertEqual(_snapshot(self.company_a), before)
        self.assertIsNone(_snapshot(self.company_b))

    def test_admin_without_company_forbidden(self):
        admin = self._user('ai_admin_nocompany', 'admin', None)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        response = self.client.post(
            self.url,
            self.payload(llm_use_system='', llm_api_key='sk-any'),
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(CompanyAISettings.objects.exists())

    def test_superuser_without_company_forbidden(self):
        root = User.objects.create_superuser(
            username='ai_root_nocompany', email='root@example.com',
            password='TestPass123',
        )
        UserProfile.objects.update_or_create(
            user=root, defaults={'role': 'admin', 'company': None},
        )
        self.client.force_login(root)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.payload()).status_code, 403)
        self.assertFalse(CompanyAISettings.objects.exists())

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_disabled_feature_returns_404(self):
        row = self.make_row()
        self.client.force_login(self.admin_a)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        response = self.client.post(
            self.url, self.payload(llm_use_system='', llm_api_key='sk-x'),
        )
        self.assertEqual(response.status_code, 404)
        self.assertIsNotNone(row.pk)
        self.assertEqual(
            _snapshot(self.company_a)['llm_api_key_encrypted'],
            row.llm_api_key_encrypted,
        )

    def test_csrf_token_required(self):
        self.client.force_login(self.admin_a)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin_a)
        response = client.post(
            self.url, self.payload(llm_use_system='', llm_api_key='sk-csrf'),
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(CompanyAISettings.objects.exists())

        page = client.get(self.url)
        self.assertEqual(page.status_code, 200)
        token = client.cookies['csrftoken'].value
        response = client.post(self.url, self.payload(
            llm_use_system='', llm_api_key='sk-csrf', csrfmiddlewaretoken=token,
        ))
        self.assertEqual(response.status_code, 302)
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertNotEqual(row.llm_api_key_encrypted, '')


class AISettingsPageTests(AISettingsTestBase):
    """Страница «ИИ компании»: маска ключей, PRG, валидация."""

    def setUp(self):
        super().setUp()
        self.row = self.make_row()
        self.client.force_login(self.admin_a)

    def test_get_page_shows_mask_without_secrets(self):
        token = self.row.llm_api_key_encrypted
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('ИИ компании', content)
        self.assertIn('ключ задан', content)
        self.assertNotIn(OLD_LLM_SECRET, content)
        self.assertNotIn('sk-old-embed', content)
        self.assertNotIn(token, content)
        self.assertNotIn(self.row.embedding_api_key_encrypted, content)
        # Поля ключей — type=password и без value (даже при сохранённом ключе).
        for name in ('llm_api_key', 'embedding_api_key'):
            match = re.search(
                rf'<input[^>]*name="{name}"[^>]*>', content,
            )
            self.assertIsNotNone(match, name)
            tag = match.group(0)
            self.assertIn('type="password"', tag)
            self.assertNotIn('value=', tag)

    def test_get_page_without_row_shows_keys_not_set(self):
        CompanyAISettings.objects.all().delete()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('ключ не задан', content)
        self.assertIn('переиндексаци', content)

    def test_post_new_key_saves_ciphertext_and_prg(self):
        response = self.client.post(
            self.url,
            self.payload(llm_use_system='', llm_api_key=NEW_LLM_SECRET),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url)
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertTrue(is_fernet_token(row.llm_api_key_encrypted))
        self.assertNotIn(NEW_LLM_SECRET, row.llm_api_key_encrypted)
        self.assertEqual(row.updated_by_id, self.admin_a.pk)
        # Ключ не затирает эмбеддинговый; пустое поле эмбеддингов — не менять.
        self.assertEqual(
            row.embedding_api_key_encrypted,
            self.row.embedding_api_key_encrypted,
        )

        page = self.client.get(self.url)
        content = page.content.decode()
        self.assertNotIn(NEW_LLM_SECRET, content)
        self.assertNotIn(row.llm_api_key_encrypted, content)
        self.assertIn('ключ задан', content)
        match = re.search(
            r'<input[^>]*name="llm_api_key"[^>]*>', content,
        )
        self.assertNotIn('value=', match.group(0))

        follow = self.client.post(
            self.url,
            self.payload(llm_use_system='', llm_api_key=''),
        )
        self.assertEqual(follow.status_code, 302)
        row.refresh_from_db()
        self.assertTrue(is_fernet_token(row.llm_api_key_encrypted))

    def test_success_message_and_redirect(self):
        response = self.client.post(
            self.url,
            self.payload(llm_use_system='', embedding_use_system=''),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Настройки ИИ компании сохранены.')
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertFalse(row.llm_use_system)
        self.assertFalse(row.embedding_use_system)

    def test_empty_key_field_does_not_overwrite(self):
        before = self.row.llm_api_key_encrypted
        response = self.client.post(
            self.url,
            self.payload(llm_use_system='', llm_api_key=''),
        )
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.llm_api_key_encrypted, before)

    def test_clear_key_checkbox_empties_field(self):
        response = self.client.post(
            self.url,
            self.payload(llm_clear_key='on'),
        )
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.llm_api_key_encrypted, '')
        self.assertTrue(self.row.embedding_api_key_encrypted)
        response = self.client.post(
            self.url,
            self.payload(embedding_clear_key='on'),
        )
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.embedding_api_key_encrypted, '')
        self.assertEqual(self.row.llm_api_key_encrypted, '')

    def test_clear_key_does_not_require_secret_key(self):
        with override_settings(AI_SECRET_KEY=''):
            response = self.client.post(
                self.url,
                self.payload(llm_clear_key='on'),
            )
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertEqual(self.row.llm_api_key_encrypted, '')

    def test_clear_key_while_own_settings_active_requires_key(self):
        """Очистка ключа при активных своих настройках — ошибка формы."""
        before = _snapshot(self.company_a)
        response = self.client.post(
            self.url,
            self.payload(llm_use_system='', llm_clear_key='on'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('llm_api_key', response.context['form'].errors)
        self.assertEqual(_snapshot(self.company_a), before)

    def test_post_ignores_company_id_from_request(self):
        before_b = _snapshot(self.company_b)
        response = self.client.post(
            self.url,
            self.payload(
                llm_use_system='',
                llm_api_key=NEW_LLM_SECRET,
                llm_provider='openai_compatible',
                llm_model='gpt-4o-mini',
                llm_base_url=OPENAI_BASE_URL,
                company_id=self.company_b.pk,
                company=self.company_b.pk,
            ),
        )
        self.assertEqual(response.status_code, 302)
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertEqual(row.llm_provider, 'openai_compatible')
        self.assertEqual(row.llm_base_url, OPENAI_BASE_URL)
        self.assertEqual(_snapshot(self.company_b), before_b)

    def test_superuser_works_only_in_own_profile_company(self):
        root = User.objects.create_superuser(
            username='ai_root', email='root@example.com',
            password='TestPass123',
        )
        UserProfile.objects.update_or_create(
            user=root, defaults={'role': 'admin', 'company': self.company_a},
        )
        self.client.force_login(root)
        before_b = _snapshot(self.company_b)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        response = self.client.post(
            self.url,
            self.payload(
                llm_use_system='', llm_api_key='sk-root-new',
                company_id=self.company_b.pk,
            ),
        )
        self.assertEqual(response.status_code, 302)
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertEqual(row.updated_by_id, root.pk)
        self.assertEqual(_snapshot(self.company_b), before_b)

    def test_invalid_urls_rejected_and_row_unchanged(self):
        before = _snapshot(self.company_a)
        cases = (
            ('http://api.example.com/v1', 'https'),
            ('https://user:pass@api.example.com/v1', 'userinfo'),
            ('https://api.example.com/v1?token=abc', 'query'),
            ('https://api.example.com/v1#frag', 'fragment'),
            ('https://api.example.com/v1/chat/completions', 'эндпоинт'),
            ('https://api.example.com/v1/embeddings', 'эндпоинт'),
        )
        for bad_url, expected in cases:
            with self.subTest(url=bad_url):
                response = self.client.post(self.url, self.payload(
                    llm_use_system='',
                    llm_provider='openai_compatible',
                    llm_model='gpt-4o-mini',
                    llm_api_key=NEW_LLM_SECRET,
                    llm_base_url=bad_url,
                ))
                self.assertEqual(response.status_code, 200)
                self.assertIn('llm_base_url', response.context['form'].errors)
                self.assertIn(
                    expected,
                    ' '.join(response.context['form'].errors['llm_base_url']),
                )
                # Ошибка формы не возвращает введённый ключ в HTML.
                self.assertNotIn(NEW_LLM_SECRET, response.content.decode())
                self.assertEqual(_snapshot(self.company_a), before)

    def test_private_ip_url_rejected(self):
        before = _snapshot(self.company_a)
        with patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            return_value=(PRIVATE_IP,),
        ):
            response = self.client.post(self.url, self.payload(
                llm_use_system='',
                llm_provider='openai_compatible',
                llm_model='gpt-4o-mini',
                llm_api_key=NEW_LLM_SECRET,
                llm_base_url=OPENAI_BASE_URL,
            ))
        self.assertEqual(response.status_code, 200)
        errors = response.context['form'].errors['llm_base_url']
        self.assertIn('непубличный адрес', ' '.join(errors))
        self.assertEqual(_snapshot(self.company_a), before)

    def test_public_host_url_accepted(self):
        response = self.client.post(self.url, self.payload(
            llm_use_system='',
            llm_provider='openai_compatible',
            llm_model='gpt-4o-mini',
            llm_api_key=NEW_LLM_SECRET,
            llm_base_url=OPENAI_BASE_URL + '/',
        ))
        self.assertEqual(response.status_code, 302)
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertEqual(row.llm_base_url, OPENAI_BASE_URL)

    def test_own_settings_require_key(self):
        CompanyAISettings.objects.filter(company=self.company_a).update(
            llm_api_key_encrypted='',
        )
        before = _snapshot(self.company_a)
        response = self.client.post(
            self.url, self.payload(llm_use_system=''),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('llm_api_key', response.context['form'].errors)
        self.assertEqual(_snapshot(self.company_a), before)

    def test_openai_compatible_requires_url_model_and_key(self):
        CompanyAISettings.objects.filter(company=self.company_a).update(
            llm_api_key_encrypted='',
        )
        before = _snapshot(self.company_a)
        response = self.client.post(
            self.url,
            self.payload(llm_use_system='', llm_provider='openai_compatible'),
        )
        self.assertEqual(response.status_code, 200)
        errors = response.context['form'].errors
        for field in ('llm_base_url', 'llm_model', 'llm_api_key'):
            with self.subTest(field=field):
                self.assertIn(field, errors)
        self.assertEqual(_snapshot(self.company_a), before)

        CompanyAISettings.objects.filter(company=self.company_a).update(
            embedding_api_key_encrypted='',
        )
        before = _snapshot(self.company_a)
        response = self.client.post(
            self.url,
            self.payload(
                embedding_use_system='',
                embedding_provider='openai_compatible',
            ),
        )
        self.assertEqual(response.status_code, 200)
        errors = response.context['form'].errors
        for field in (
            'embedding_base_url', 'embedding_model', 'embedding_api_key',
        ):
            with self.subTest(field=field):
                self.assertIn(field, errors)
        self.assertEqual(_snapshot(self.company_a), before)

    def test_unknown_gigachat_model_rejected(self):
        before = _snapshot(self.company_a)
        response = self.client.post(self.url, self.payload(
            llm_use_system='',
            llm_provider='gigachat',
            llm_model='Not-A-Real-Model',
        ))
        self.assertEqual(response.status_code, 200)
        self.assertIn('llm_model', response.context['form'].errors)
        self.assertEqual(_snapshot(self.company_a), before)

    # --- F-1 аудита P2: выключенная секция не валидируется ----------------

    def test_return_to_system_with_invalid_saved_base_url(self):
        """F-1: невалидный сохранённый URL выключенной секции не блокирует.

        При ``*_use_system=True`` поля секции резолвером игнорируются:
        сохранение проходит, флаги — True, сохранённые URL не теряются.
        """
        bad_llm_url = 'http://api.example.com/v1'
        bad_embed_url = OPENAI_BASE_URL + '/embeddings'
        CompanyAISettings.objects.filter(pk=self.row.pk).update(
            llm_provider='openai_compatible',
            llm_model='gpt-4o-mini',
            llm_base_url=bad_llm_url,
            embedding_provider='openai_compatible',
            embedding_model='text-embedding-1024',
            embedding_base_url=bad_embed_url,
        )
        response = self.client.post(self.url, self.payload(
            llm_use_system='on',
            llm_provider='openai_compatible',
            llm_model='gpt-4o-mini',
            llm_base_url=bad_llm_url,
            embedding_use_system='on',
            embedding_provider='openai_compatible',
            embedding_model='text-embedding-1024',
            embedding_base_url=bad_embed_url,
        ))
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertTrue(self.row.llm_use_system)
        self.assertTrue(self.row.embedding_use_system)
        self.assertEqual(self.row.llm_base_url, bad_llm_url)
        self.assertEqual(self.row.embedding_base_url, bad_embed_url)

    def test_return_to_system_with_url_not_in_allowlist(self):
        """F-1: хост выпал из ``AI_COMPANY_AI_ALLOWED_HOSTS`` — сохранение идёт."""
        CompanyAISettings.objects.filter(pk=self.row.pk).update(
            llm_provider='openai_compatible',
            llm_model='gpt-4o-mini',
            llm_base_url=OPENAI_BASE_URL,
        )
        with override_settings(AI_COMPANY_AI_ALLOWED_HOSTS='only.example.com'):
            response = self.client.post(self.url, self.payload(
                llm_use_system='on',
                llm_provider='openai_compatible',
                llm_model='gpt-4o-mini',
                llm_base_url=OPENAI_BASE_URL,
            ))
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertTrue(self.row.llm_use_system)
        self.assertEqual(self.row.llm_base_url, OPENAI_BASE_URL)

    def test_return_to_system_with_unresolvable_url(self):
        """F-1: сохранённый хост перестал резолвиться в DNS — сохранение идёт."""
        CompanyAISettings.objects.filter(pk=self.row.pk).update(
            llm_provider='openai_compatible',
            llm_model='gpt-4o-mini',
            llm_base_url=OPENAI_BASE_URL,
        )
        with patch(
            'ai_checks.adapters.net_guard.resolve_host_addresses',
            side_effect=OSError('DNS недоступен'),
        ):
            response = self.client.post(self.url, self.payload(
                llm_use_system='on',
                llm_provider='openai_compatible',
                llm_model='gpt-4o-mini',
                llm_base_url=OPENAI_BASE_URL,
            ))
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertTrue(self.row.llm_use_system)
        self.assertEqual(self.row.llm_base_url, OPENAI_BASE_URL)

    def test_return_to_system_with_model_not_in_allowlist(self):
        """F-1: модель убрана из ``AI_AVAILABLE_MODELS`` — возврат идёт."""
        CompanyAISettings.objects.filter(pk=self.row.pk).update(
            llm_model='Retired-Model',
        )
        response = self.client.post(self.url, self.payload(
            llm_use_system='on',
            llm_provider='gigachat',
            llm_model='Retired-Model',
        ))
        self.assertEqual(response.status_code, 302)
        self.row.refresh_from_db()
        self.assertTrue(self.row.llm_use_system)
        self.assertEqual(self.row.llm_model, 'Retired-Model')

    def test_key_without_ai_secret_key_rejected_and_nothing_created(self):
        CompanyAISettings.objects.all().delete()
        with override_settings(AI_SECRET_KEY=''):
            response = self.client.post(
                self.url,
                self.payload(llm_use_system='', llm_api_key=NEW_LLM_SECRET),
            )
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertTrue(form.non_field_errors())
        self.assertIn('AI_SECRET_KEY', ' '.join(form.non_field_errors()))
        self.assertFalse(CompanyAISettings.objects.exists())
        self.assertNotIn(NEW_LLM_SECRET, response.content.decode())

    def test_gigachat_embeddings_use_llm_key_as_fallback(self):
        CompanyAISettings.objects.filter(company=self.company_a).update(
            embedding_api_key_encrypted='',
        )
        response = self.client.post(self.url, self.payload(
            llm_use_system='on',
            embedding_use_system='',
            embedding_provider='gigachat',
            embedding_model='Embeddings',
            embedding_api_key='',
        ))
        self.assertEqual(response.status_code, 302)
        row = CompanyAISettings.objects.get(company=self.company_a)
        self.assertFalse(row.embedding_use_system)
        self.assertEqual(row.embedding_provider, 'gigachat')
        self.assertEqual(row.embedding_api_key_encrypted, '')

    def test_space_change_warning_after_save(self):
        response = self.client.post(
            self.url,
            self.payload(
                embedding_use_system='',
                embedding_provider='gigachat',
                embedding_model='Embeddings',
                embedding_api_key='sk-giga-embed',
            ),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('Пространство эмбеддингов меняется', content)
        self.assertIn('gigachat-embeddings:Embeddings:1024', content)
        self.assertIn('переиндексаци', content)

    def test_same_space_has_no_warning(self):
        response = self.client.post(
            self.url,
            self.payload(
                embedding_use_system='',
                embedding_provider='cloudru',
                embedding_model='BAAI/bge-m3',
            ),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            'Пространство эмбеддингов меняется', response.content.decode(),
        )


class AISettingsDashboardLinkTests(AISettingsTestBase):
    """Ссылка «ИИ компании» в «Панели управления» (§2.5)."""

    def setUp(self):
        super().setUp()
        self.dashboard_url = reverse('storage:dashboard')

    def test_link_shown_for_admin_when_enabled(self):
        self.client.force_login(self.admin_a)
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('ai_checks:ai_settings'))
        self.assertContains(response, 'ИИ компании')

    def test_link_hidden_for_gip(self):
        gip = self._user('ai_dash_gip', 'gip', self.company_a)
        self.client.force_login(gip)
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('ai_checks:ai_settings'))

    @override_settings(AI_CHECKS_ENABLED=False)
    def test_link_hidden_when_ai_disabled(self):
        self.client.force_login(self.admin_a)
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('ai_checks:ai_settings'))
