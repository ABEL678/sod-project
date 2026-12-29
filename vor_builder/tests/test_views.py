"""Тесты вьюх интеграции СОД ↔ Вор-билдер (навигация, панель, генерация, health)."""

from __future__ import annotations

from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from storage.domain.models import (
    Company,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from storage.domain.services import upload_document
from vor_builder.errors import VorBuilderTimeoutError

User = get_user_model()

API_SETTINGS = dict(
    VOR_BUILDER_API_URL='https://vor.example.test',
    VOR_BUILDER_API_TOKEN='secret-token',
    VOR_BUILDER_UI_URL='https://vor.example.test/',
    VOR_BUILDER_TIMEOUT=30,
)

RESULT_PAYLOAD = {
    'spec_id': 5,
    'vor_id': 7,
    'metrics': {'work_items_count': 12, 'errors_count': 1},
    'validation_errors': [
        {
            'rule_id': 'GEN-001',
            'severity': 'critical',
            'message': 'Не всё склоняется',
            'work_name': 'Монтаж трубы',
            'source_row_ids': [3],
        }
    ],
    'output_reference': 'data/output/ВОР-ВК.xlsx',
    'status': 'ok',
}


class VorBuilderBaseTest(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания ВБ')
        self.user = User.objects.create_user('gipvb', password='pass')
        UserProfile.objects.update_or_create(
            user=self.user, defaults={'role': 'gip', 'company': self.company}
        )
        self.project = Project.objects.create(
            company=self.company,
            code='VB',
            name='Проект Вор-билдера',
            status='active',
            created_by=self.user,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project,
            user=self.user,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project, code='ВК', name='ВК', order=1
        )
        version = upload_document(
            user=self.user,
            project=self.project,
            section=self.section,
            code='ВК-СО1',
            name='Спецификация оборудования ВК',
            doc_type='other',
            file=SimpleUploadedFile('СО_ВК.xlsx', b'xlsx-spec-bytes'),
            reason_text='Тестовая загрузка СО',
        )
        self.document = version.document
        self.client.login(username='gipvb', password='pass')

    # --- Навигация (4.1) ---

    @override_settings(**API_SETTINGS)
    def test_topbar_shows_vor_builder_link(self):
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk])
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('data-role="vor-builder-nav"', content)
        self.assertIn('https://vor.example.test/', content)

    @override_settings(
        VOR_BUILDER_API_URL='', VOR_BUILDER_API_TOKEN='', VOR_BUILDER_UI_URL=''
    )
    def test_topbar_hides_vor_builder_link_when_not_configured(self):
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk])
        )
        content = response.content.decode('utf-8')
        self.assertNotIn('data-role="vor-builder-nav"', content)

    # --- Панель и health (4.3) ---

    def test_panel_requires_login(self):
        self.client.logout()
        response = self.client.get(
            reverse('vor_builder:panel', args=[self.project.pk])
        )
        self.assertEqual(response.status_code, 302)

    @override_settings(**API_SETTINGS)
    def test_panel_shows_form_and_healthy_status(self):
        with mock.patch(
            'vor_builder.views.client.check_health', return_value=True
        ):
            response = self.client.get(
                reverse('vor_builder:panel', args=[self.project.pk])
            )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('Сгенерировать ВОР', content)
        self.assertIn('Вор-билдер подключён', content)
        self.assertIn(self.document.code, content)

    @override_settings(**API_SETTINGS)
    def test_panel_shows_unavailable_status(self):
        with mock.patch(
            'vor_builder.views.client.check_health', return_value=False
        ):
            response = self.client.get(
                reverse('vor_builder:panel', args=[self.project.pk])
            )
        content = response.content.decode('utf-8')
        self.assertIn('Вор-билдер недоступен', content)

    @override_settings(**API_SETTINGS)
    def test_health_view_ok(self):
        with mock.patch(
            'vor_builder.views.client.check_health', return_value=True
        ):
            response = self.client.get(
                reverse('vor_builder:health', args=[self.project.pk])
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn('Вор-билдер подключён', response.content.decode('utf-8'))

    @override_settings(**API_SETTINGS)
    def test_health_view_unavailable(self):
        with mock.patch(
            'vor_builder.views.client.check_health', return_value=False
        ):
            response = self.client.get(
                reverse('vor_builder:health', args=[self.project.pk])
            )
        self.assertIn('Вор-билдер недоступен', response.content.decode('utf-8'))

    # --- Передача файла ВОР в документы проекта ---

    @override_settings(**API_SETTINGS)
    def test_generate_saves_vor_as_project_document(self):
        """ВОР сохраняется документом проекта и ставится в индексацию."""
        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ), mock.patch(
            'vor_builder.views.client.download_vor_file',
            return_value=b'xlsx-vor-bytes',
        ), mock.patch(
            'vor_builder.views._index_vor_document',
            return_value=True,
        ) as index_mock:
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('data-role="vor-document"', content)
        self.assertNotIn('data-role="vor-document-error"', content)
        from storage.domain.models import Document

        vor_doc = Document.objects.filter(
            project=self.project, code='ВОР-ВК'
        ).first()
        self.assertIsNotNone(vor_doc)
        self.assertEqual(vor_doc.doc_type, 'report')
        self.assertEqual(vor_doc.section_id, self.section.pk)
        self.assertEqual(vor_doc.current_version.file_size, len(b'xlsx-vor-bytes'))
        index_mock.assert_called_once_with(vor_doc.current_version.pk)

    @override_settings(**API_SETTINGS)
    def test_generate_regeneration_reuses_vor_document(self):
        """Повторная генерация не плодит документы ВОР — добавляется версия."""
        from storage.domain.models import Document

        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ), mock.patch(
            'vor_builder.views.client.download_vor_file',
            return_value=b'xlsx-vor-bytes',
        ), mock.patch(
            'vor_builder.views._index_vor_document',
            return_value=True,
        ):
            for _ in range(2):
                self.client.post(
                    reverse('vor_builder:generate', args=[self.project.pk]),
                    {'document_id': str(self.document.pk), 'discipline': 'ВК'},
                )
        vors = Document.objects.filter(project=self.project, code='ВОР-ВК')
        self.assertEqual(vors.count(), 1)
        self.assertEqual(vors.first().versions.count(), 2)

    @override_settings(**API_SETTINGS)
    def test_generate_vor_document_failure_keeps_result(self):
        """Ошибка скачивания/сохранения ВОР показывается, генерация — успешна."""
        from vor_builder.errors import VorBuilderError

        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ), mock.patch(
            'vor_builder.views.client.download_vor_file',
            side_effect=VorBuilderError('файл не найден'),
        ):
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('ВОР сформирована', content)
        self.assertIn('data-role="vor-document-error"', content)

    # --- Вкладка «Сгенерировать ВОР» ---

    @override_settings(**API_SETTINGS)
    def test_project_detail_has_vor_tab_and_no_panel_in_documents(self):
        """Вкладка ВОР есть на странице проекта; в «Документах» слота панели нет."""
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk])
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('data-role="vor-builder-tab"', content)
        self.assertIn('?tab=vor', content)
        self.assertNotIn('data-role="vor-builder-panel-slot"', content)

    @override_settings(**API_SETTINGS)
    def test_project_detail_vor_tab_renders_panel_slot(self):
        """?tab=vor открывает вкладку и рендерит слот панели Вор-билдера."""
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk]),
            {'tab': 'vor'},
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('data-role="vor-builder-panel-slot"', content)
        self.assertIn('vor-builder-tab', content)
        # слот запрашивает HTMX-фрагмент панели
        self.assertIn(
            reverse('vor_builder:panel', args=[self.project.pk]), content
        )

    @override_settings(
        VOR_BUILDER_API_URL='', VOR_BUILDER_API_TOKEN='', VOR_BUILDER_UI_URL=''
    )
    def test_project_detail_hides_vor_tab_when_not_configured(self):
        """Без настроек интеграции вкладки ВОР нет, ?tab=vor откатывается."""
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk]),
            {'tab': 'vor'},
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertNotIn('data-role="vor-builder-tab"', content)
        self.assertNotIn('data-role="vor-builder-panel-slot"', content)

    # --- Генерация ВОР (4.2) ---

    @override_settings(**API_SETTINGS)
    def test_generate_success_shows_result(self):
        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ) as call:
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn('ВОР сформирована', content)
        self.assertIn('ВОР-ВК.xlsx', content)
        self.assertIn('Не всё склоняется', content)
        _, kwargs = call.call_args
        self.assertEqual(kwargs['discipline'], 'ВК')
        self.assertEqual(kwargs['spec_bytes'], b'xlsx-spec-bytes')
        self.assertTrue(kwargs['spec_filename'].startswith('СО_ВК'))
        self.assertTrue(kwargs['spec_filename'].endswith('.xlsx'))

    @override_settings(**API_SETTINGS)
    def test_generate_passes_company_llm_config(self):
        """Настройки LLM компании (openai_compatible) передаются в гибрид."""
        from types import SimpleNamespace

        cfg = SimpleNamespace(
            provider='openai_compatible',
            base_url='https://foundation-models.api.cloud.ru/v1',
            model='GigaChat/GigaChat-4-708B-A41',
            api_key='sk-company-secret',
        )
        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ) as call, mock.patch(
            'ai_checks.domain.ai_settings.resolve_llm_config',
            return_value=cfg,
        ):
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        self.assertEqual(response.status_code, 200)
        _, kwargs = call.call_args
        self.assertEqual(kwargs['generator_type'], 'hybrid')
        self.assertEqual(
            kwargs['llm_config'],
            {
                'provider': 'openai_compatible',
                'base_url': 'https://foundation-models.api.cloud.ru/v1',
                'model': 'GigaChat/GigaChat-4-708B-A41',
                'api_key': 'sk-company-secret',
            },
        )
        self.assertNotIn('sk-company-secret', response.content.decode('utf-8'))

    @override_settings(**API_SETTINGS)
    def test_generate_without_llm_config_uses_template(self):
        """Нет настроек LLM компании → шаблонный генератор без llm_config."""
        from ai_checks.domain.ai_settings import AIProviderConfigError

        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ) as call, mock.patch(
            'ai_checks.domain.ai_settings.resolve_llm_config',
            side_effect=AIProviderConfigError('нет ключа'),
        ):
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        self.assertEqual(response.status_code, 200)
        _, kwargs = call.call_args
        self.assertEqual(kwargs['generator_type'], 'template')
        self.assertIsNone(kwargs['llm_config'])

    @override_settings(**API_SETTINGS)
    def test_generate_gigachat_provider_falls_back_to_template(self):
        """Провайдер gigachat не передаётся (нужен OAuth) → шаблоны."""
        from types import SimpleNamespace

        cfg = SimpleNamespace(
            provider='gigachat',
            base_url='https://api.giga.chat/v1',
            model='GigaChat-2-Max',
            api_key='auth-key',
        )
        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            return_value=RESULT_PAYLOAD,
        ) as call, mock.patch(
            'ai_checks.domain.ai_settings.resolve_llm_config',
            return_value=cfg,
        ):
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        self.assertEqual(response.status_code, 200)
        _, kwargs = call.call_args
        self.assertEqual(kwargs['generator_type'], 'template')
        self.assertIsNone(kwargs['llm_config'])

    @override_settings(**API_SETTINGS)
    def test_generate_unavailable_shows_error_without_success(self):
        with mock.patch(
            'vor_builder.views.client.call_vor_generations',
            side_effect=VorBuilderTimeoutError('таймаут'),
        ):
            response = self.client.post(
                reverse('vor_builder:generate', args=[self.project.pk]),
                {'document_id': str(self.document.pk), 'discipline': 'ВК'},
            )
        content = response.content.decode('utf-8')
        self.assertIn('Вор-билдер недоступен', content)
        self.assertNotIn('ВОР сформирована', content)

    @override_settings(**API_SETTINGS)
    def test_generate_without_document_shows_error(self):
        response = self.client.post(
            reverse('vor_builder:generate', args=[self.project.pk]),
            {'discipline': 'ВК'},
        )
        content = response.content.decode('utf-8')
        self.assertIn('Выберите документ СО', content)
        self.assertNotIn('ВОР сформирована', content)

    def test_generate_requires_login(self):
        self.client.logout()
        response = self.client.post(
            reverse('vor_builder:generate', args=[self.project.pk]),
            {'document_id': str(self.document.pk), 'discipline': 'ВК'},
        )
        self.assertEqual(response.status_code, 302)
