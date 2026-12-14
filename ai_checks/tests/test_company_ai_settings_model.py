"""T2: модель ``CompanyAISettings`` (план v2 §2.2, §3.2 T2).

Покрывает: OneToOne с компанией и его уникальность, дефолты полей
(системные настройки по умолчанию, провайдеры ``gigachat``/``cloudru``),
перечни допустимых провайдеров, инвариант «нет открытого ключа»
(``save()`` с не-Fernet значением → ``ValidationError``, с Fernet — ок),
свойства ``llm_key_set``/``embedding_key_set``, каскад при удалении
компании, ``SET_NULL`` у ``updated_by``, реэкспорт в ``ai_checks.models``.
"""

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

import ai_checks.models as ai_models
from ai_checks.domain.crypto import encrypt_ai_secret
from ai_checks.domain.models import CompanyAISettings
from storage.domain.models import Company

TEST_AI_SECRET_KEY = Fernet.generate_key().decode()
PLAIN_LLM_KEY = 'sk-llm-SecretKey123!'
PLAIN_EMBEDDING_KEY = 'sk-emb-SecretKey456!'


class CompanyAISettingsDefaultsTests(TestCase):
    """Дефолты новой записи: компания пока на системных настройках."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-компания A')

    def test_defaults(self):
        settings_obj = CompanyAISettings.objects.create(company=self.company)
        self.assertTrue(settings_obj.llm_use_system)
        self.assertTrue(settings_obj.embedding_use_system)
        self.assertEqual(settings_obj.llm_provider, 'gigachat')
        self.assertEqual(settings_obj.embedding_provider, 'cloudru')
        self.assertEqual(settings_obj.llm_model, '')
        self.assertEqual(settings_obj.llm_base_url, '')
        self.assertEqual(settings_obj.embedding_model, '')
        self.assertEqual(settings_obj.embedding_base_url, '')
        self.assertEqual(settings_obj.llm_api_key_encrypted, '')
        self.assertEqual(settings_obj.embedding_api_key_encrypted, '')
        self.assertIsNone(settings_obj.updated_by)
        self.assertIsNotNone(settings_obj.created_at)
        self.assertIsNotNone(settings_obj.updated_at)

    def test_provider_choices_are_the_planned_sets(self):
        self.assertEqual(
            [value for value, _ in CompanyAISettings.LLMProvider.choices],
            ['gigachat', 'openai_compatible'],
        )
        self.assertEqual(
            [value for value, _ in CompanyAISettings.EmbeddingProvider.choices],
            ['cloudru', 'gigachat', 'openai_compatible'],
        )

    def test_openai_compatible_is_accepted_by_both_sections(self):
        settings_obj = CompanyAISettings.objects.create(
            company=self.company,
            llm_use_system=False,
            llm_provider='openai_compatible',
            llm_model='client-model',
            llm_base_url='https://api.example.com/v1',
            embedding_use_system=False,
            embedding_provider='openai_compatible',
            embedding_model='client-embed',
            embedding_base_url='https://api.example.com/v1',
        )
        settings_obj.refresh_from_db()
        self.assertEqual(settings_obj.llm_provider, 'openai_compatible')
        self.assertEqual(settings_obj.embedding_provider, 'openai_compatible')
        self.assertEqual(settings_obj.llm_base_url, 'https://api.example.com/v1')

    def test_str_names_the_company(self):
        settings_obj = CompanyAISettings.objects.create(company=self.company)
        self.assertIn('ИИ-компания A', str(settings_obj))
        self.assertEqual(str(CompanyAISettings()), 'Настройки ИИ компании')

    def test_reverse_related_name_and_reexport(self):
        settings_obj = CompanyAISettings.objects.create(company=self.company)
        self.assertEqual(self.company.ai_settings, settings_obj)
        self.assertIs(ai_models.CompanyAISettings, CompanyAISettings)
        self.assertIn('CompanyAISettings', ai_models.__all__)


class CompanyAISettingsOnetoOneTests(TestCase):
    """OneToOne: одна запись на компанию, вторая — ошибка БД."""

    def test_second_record_for_same_company_is_rejected(self):
        company = Company.objects.create(name='ИИ-компания B')
        CompanyAISettings.objects.create(company=company)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CompanyAISettings.objects.create(company=company)
        self.assertEqual(
            CompanyAISettings.objects.filter(company=company).count(), 1,
        )

    def test_two_companies_have_their_own_records(self):
        first = Company.objects.create(name='ИИ-компания C')
        second = Company.objects.create(name='ИИ-компания D')
        first_settings = CompanyAISettings.objects.create(
            company=first, llm_model='model-c',
        )
        second_settings = CompanyAISettings.objects.create(
            company=second, llm_model='model-d',
        )
        self.assertNotEqual(first_settings.pk, second_settings.pk)
        first_settings.refresh_from_db()
        second_settings.refresh_from_db()
        self.assertEqual(first_settings.llm_model, 'model-c')
        self.assertEqual(second_settings.llm_model, 'model-d')


@override_settings(AI_SECRET_KEY=TEST_AI_SECRET_KEY)
class CompanyAISettingsKeyInvariantTests(TestCase):
    """Инвариант «нет открытого ключа»: save() страхует Fernet-токен."""

    def setUp(self):
        self.company = Company.objects.create(name='ИИ-компания E')

    def test_plaintext_llm_key_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            CompanyAISettings.objects.create(
                company=self.company, llm_api_key_encrypted=PLAIN_LLM_KEY,
            )
        self.assertIn('llm_api_key_encrypted', ctx.exception.message_dict)
        self.assertFalse(
            CompanyAISettings.objects.filter(company=self.company).exists(),
        )

    def test_plaintext_embedding_key_is_rejected(self):
        with self.assertRaises(ValidationError) as ctx:
            CompanyAISettings.objects.create(
                company=self.company,
                embedding_api_key_encrypted=PLAIN_EMBEDDING_KEY,
            )
        self.assertIn('embedding_api_key_encrypted', ctx.exception.message_dict)
        self.assertFalse(
            CompanyAISettings.objects.filter(company=self.company).exists(),
        )

    def test_validation_error_does_not_echo_the_secret(self):
        with self.assertRaises(ValidationError) as ctx:
            CompanyAISettings.objects.create(
                company=self.company, llm_api_key_encrypted=PLAIN_LLM_KEY,
            )
        self.assertNotIn(PLAIN_LLM_KEY, str(ctx.exception))

    def test_plaintext_rejected_on_update_of_existing_record(self):
        settings_obj = CompanyAISettings.objects.create(company=self.company)
        settings_obj.llm_api_key_encrypted = PLAIN_LLM_KEY
        with self.assertRaises(ValidationError):
            settings_obj.save()
        settings_obj.refresh_from_db()
        self.assertEqual(settings_obj.llm_api_key_encrypted, '')

    def test_fernet_tokens_are_accepted_and_stored_verbatim(self):
        llm_token = encrypt_ai_secret(PLAIN_LLM_KEY)
        embedding_token = encrypt_ai_secret(PLAIN_EMBEDDING_KEY)
        settings_obj = CompanyAISettings.objects.create(
            company=self.company,
            llm_api_key_encrypted=llm_token,
            embedding_api_key_encrypted=embedding_token,
        )
        settings_obj.refresh_from_db()
        self.assertEqual(settings_obj.llm_api_key_encrypted, llm_token)
        self.assertEqual(
            settings_obj.embedding_api_key_encrypted, embedding_token,
        )
        self.assertNotIn(PLAIN_LLM_KEY, settings_obj.llm_api_key_encrypted)
        self.assertNotIn(
            PLAIN_EMBEDDING_KEY, settings_obj.embedding_api_key_encrypted,
        )

    def test_empty_keys_need_no_secret_key(self):
        with override_settings(AI_SECRET_KEY=''):
            settings_obj = CompanyAISettings.objects.create(
                company=self.company, llm_use_system=False,
            )
        self.assertEqual(settings_obj.llm_api_key_encrypted, '')
        self.assertEqual(settings_obj.embedding_api_key_encrypted, '')

    def test_key_set_properties(self):
        settings_obj = CompanyAISettings.objects.create(company=self.company)
        self.assertFalse(settings_obj.llm_key_set)
        self.assertFalse(settings_obj.embedding_key_set)
        settings_obj.llm_api_key_encrypted = encrypt_ai_secret(PLAIN_LLM_KEY)
        settings_obj.save()
        self.assertTrue(settings_obj.llm_key_set)
        self.assertFalse(settings_obj.embedding_key_set)
        settings_obj.embedding_api_key_encrypted = encrypt_ai_secret(
            PLAIN_EMBEDDING_KEY,
        )
        settings_obj.save()
        self.assertTrue(settings_obj.embedding_key_set)


class CompanyAISettingsRelationTests(TestCase):
    """Каскад компании и SET_NULL у ``updated_by``."""

    def test_company_delete_cascades_settings(self):
        company = Company.objects.create(name='ИИ-компания F')
        CompanyAISettings.objects.create(company=company)
        self.assertTrue(CompanyAISettings.objects.filter(company=company).exists())
        company.delete()
        self.assertFalse(CompanyAISettings.objects.exists())

    def test_updated_by_is_null_after_user_delete(self):
        company = Company.objects.create(name='ИИ-компания G')
        user = get_user_model().objects.create_user(
            username='ai-settings-actor', password='x',
        )
        settings_obj = CompanyAISettings.objects.create(
            company=company, updated_by=user,
        )
        self.assertEqual(settings_obj.updated_by_id, user.pk)
        user.delete()
        settings_obj.refresh_from_db()
        self.assertIsNone(settings_obj.updated_by_id)
