"""S-03 (ТЗ FR-9, D-10): сырые ответы LLM в БД не хранятся.

Проверяется:
- после успешного RAG-ответа в RagQuery/LLMCallLog нет текста модели;
  метаданные (вопрос, источники, модель, пользователь, llm_call с
  correlation_id/провайдером/статусом) сохраняются;
- после генерации отчёта в GeneratedReport.payload нет summary/
  llm_summary и текста модели; агрегаты и llm_call сохраняются;
- вариант A (M-1): резюме текущего запроса возвращается из сервиса
  транзиентно и показывается в свежей карточке отчёта, но в БД не
  попадает; при error/stopped резюме не сформировано (пусто) и карточка
  показывает безопасный статус/причину (m-2), без сырого текста ошибки;
- история отчёта, повторный просмотр и экспорт из БД показывают честную
  пометку «резюме доступно только в момент формирования» и статус вызова;
- история RAG (вьюха) и RAG-PDF не падают без сырого текста;
- кортеж ключей сырого текста в замороженной миграции 0019 совпадает с
  REPORT_LLM_TEXT_KEYS (early-warning);
- миграция 0019 очищает ранее сохранённые тексты, идемпотентна,
  сохраняет записи, а schema downgrade возвращает колонку answer пустой
  (данные необратимы).
"""

from __future__ import annotations

import ast
import io
import json
from importlib import import_module
from pathlib import Path
from unittest import mock

from django.apps import apps as django_apps
from django.contrib.auth.models import User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import (
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse
from django.utils import timezone

from ai_checks import pdfium_tools
from ai_checks.domain import llm_limits, pricing
from ai_checks.domain.models import (
    GeneratedReport,
    InternalChunk,
    InternalDocument,
    LLMCallLog,
    RagQuery,
)
from ai_checks.domain.privacy import (
    RAG_ANSWER_NOT_STORED_NOTICE,
    REPORT_LLM_TEXT_KEYS,
    REPORT_SUMMARY_NOT_STORED_NOTICE,
)
from ai_checks.domain.services import generate_gip_report, rag_answer
from ai_checks.tests.mocks import MockEmbeddingService, MockVectorBackend
from ai_checks.tests.test_llm_accounting import (
    FAKE_PRICE_TABLE,
    FakeLLMProvider,
)
from issues.models import Issue
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    ProjectMembership,
    Section,
)

RAW_RAG_MARKER = 'СЫРОЙ_ОТВЕТ_LLM_9f3a'
RAW_REPORT_MARKER = 'СЫРОЕ_РЕЗЮМЕ_LLM_7c1d'
RAW_PROVIDER_ERROR = 'SECRET_PROVIDER_BODY_5d2e'


class BrokenSecretProvider:
    """Провайдер, падающий с «сырым» текстом в исключении (тело ответа)."""

    name = 'broken-privacy'
    model = 'broken-model'

    def complete(self, messages, *, model=None, json_mode=False):
        raise RuntimeError(f'{RAW_PROVIDER_ERROR}: upstream response body')


def _pdf_text(data: bytes) -> str:
    with pdfium_tools.open_pdf(io.BytesIO(data)) as pdf:
        pages = []
        for index in range(len(pdf)):
            view = pdfium_tools.PdfPageView(pdf, index)
            try:
                pages.append(view.get_text())
            finally:
                view.close()
    return ''.join(pages)


def _columns(table: str) -> list[str]:
    with connection.cursor() as cursor:
        return [
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table,
            )
        ]


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class RawLlmTextNotStoredTests(TestCase):
    """Новые записи: сырой текст модели не попадает в БД ни в одно поле."""

    DIM = 1024

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='privacy_user', email='privacy@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания приватности')
        self.project = Project.objects.create(
            company=self.company, code='PRV-1', name='Проект приватности',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section,
            code='PRV-DOC', name='Источник RAG',
            doc_type='report', status='draft', created_by=self.user,
        )
        DocumentVersion.objects.create(
            document=self.document, version_number=1,
            file='documents/test/privacy.pdf', file_size=10,
            uploaded_by=self.user,
            reason_text='Тестовая причина (фикстура)',
        )
        internal = InternalDocument.objects.create(
            tenant_scope='company', company=self.company, project=None,
            source_document=self.document, doc_type='internal_standard',
            title='СП по лифтам', is_active=True, created_by=self.user,
        )
        self.embedding = MockEmbeddingService(dim=self.DIM)
        self.backend = MockVectorBackend()
        self.question = 'Минимальные габариты лифтовой шахты 1500 мм'
        InternalChunk.objects.create(
            document=internal, seq=0, text=self.question,
            embedding=self.embedding.embed_texts([self.question])[0],
        )

    def _rag(self, provider):
        return rag_answer(
            self.question,
            project_id=self.project.pk,
            user=self.user,
            embedding_service=self.embedding,
            vector_backend=self.backend,
            llm_provider=provider,
        )

    def test_rag_answer_not_stored_but_metadata_preserved(self):
        provider = FakeLLMProvider(text=RAW_RAG_MARKER)
        result = self._rag(provider)
        # Ответ по-прежнему возвращается пользователю в ответе на запрос.
        self.assertEqual(result['answer'], RAW_RAG_MARKER)
        self.assertEqual(provider.calls, 1)

        query = RagQuery.objects.get(project=self.project)
        self.assertEqual(query.question, self.question)
        self.assertEqual(query.user, self.user)
        self.assertEqual(query.model, 'fake-model')
        self.assertTrue(query.sources)
        # Метаданные вызова и корреляция сохранены ссылкой на журнал.
        self.assertIsNotNone(query.llm_call_id)
        log = query.llm_call
        self.assertEqual(log.purpose, LLMCallLog.Purpose.RAG_ANSWER)
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.provider, 'fake-llm')
        self.assertEqual(log.model, 'fake-model')
        self.assertEqual(log.company_id, self.company.pk)
        self.assertTrue(log.correlation_id)

        # Сырой ответ не попал ни в одно поле строки истории/журнала.
        row = RagQuery.objects.filter(pk=query.pk).values().get()
        self.assertNotIn('answer', row)
        self.assertNotIn(
            RAW_RAG_MARKER, json.dumps(row, ensure_ascii=False, default=str),
        )
        log_row = LLMCallLog.objects.filter(pk=log.pk).values().get()
        self.assertNotIn(
            RAW_RAG_MARKER,
            json.dumps(log_row, ensure_ascii=False, default=str),
        )

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    def test_rag_stopped_by_limit_stores_no_raw_answer(self):
        result = self._rag(FakeLLMProvider(text=RAW_RAG_MARKER))
        self.assertIn('Ответ ИИ остановлен', result['answer'])
        query = RagQuery.objects.get(project=self.project)
        log = query.llm_call
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_CALL)
        self.assertTrue(log.correlation_id)
        row = RagQuery.objects.filter(pk=query.pk).values().get()
        self.assertNotIn(
            RAW_RAG_MARKER, json.dumps(row, ensure_ascii=False, default=str),
        )

    def test_gip_report_stores_no_raw_summary(self):
        Issue.objects.create(
            document=self.document, author=self.user,
            description='Замечание для отчёта', status='NEW',
        )
        today = timezone.localdate()
        result = generate_gip_report(
            self.project, today, today, self.user,
            llm_provider=FakeLLMProvider(text=RAW_REPORT_MARKER),
        )
        report = result.report
        # Вариант A: резюме текущего запроса возвращается в памяти…
        self.assertEqual(result.summary_text, RAW_REPORT_MARKER)
        # …но в БД не сохраняется.
        payload = report.payload
        # Детерминированные агрегаты сохранены.
        self.assertEqual(payload['total_issues'], 1)
        self.assertIn('by_status', payload)
        self.assertIn('by_document', payload)
        # Сырого резюме модели в payload нет.
        self.assertNotIn('summary', payload)
        self.assertNotIn('llm_summary', payload)
        self.assertNotIn(
            RAW_REPORT_MARKER, json.dumps(payload, ensure_ascii=False),
        )
        # Метаданные вызова сохранены.
        self.assertIsNotNone(report.llm_call_id)
        log = report.llm_call
        self.assertEqual(log.purpose, LLMCallLog.Purpose.GIP_REPORT)
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.company_id, self.company.pk)
        self.assertTrue(log.correlation_id)
        # Сырой текст не просочился и в другие строки.
        row = GeneratedReport.objects.filter(pk=report.pk).values().get()
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(row, ensure_ascii=False, default=str),
        )
        log_row = LLMCallLog.objects.filter(pk=log.pk).values().get()
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(log_row, ensure_ascii=False, default=str),
        )

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    def test_gip_report_stopped_by_limit_stores_no_raw_summary(self):
        today = timezone.localdate()
        result = generate_gip_report(
            self.project, today, today, self.user,
            llm_provider=FakeLLMProvider(text=RAW_REPORT_MARKER),
        )
        report = result.report
        # Останов по лимиту: результат потребителю не отдаётся.
        self.assertEqual(result.summary_text, '')
        self.assertNotIn('summary', report.payload)
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(report.payload, ensure_ascii=False),
        )
        log = report.llm_call
        self.assertEqual(log.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(log.stop_reason, llm_limits.COST_CALL)
        self.assertEqual(log.cost_status, pricing.CostStatus.PRICED)
        self.assertIn('ручная доработка', log.error_message)


@override_settings(AI_CHECKS_ENABLED=True, AI_GIGACHAT_AUTH_KEY='')
class LlmPrivacyViewsTests(TestCase):
    """UI/история/экспорт не падают без сырого текста и честно помечают."""

    def setUp(self):
        self.gip = User.objects.create_superuser(
            username='privacy_gip', email='privacy_gip@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания UI-приватности')
        self.project = Project.objects.create(
            company=self.company, code='PRV-UI', name='Проект UI-приватности',
            status='active', created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='АР', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section,
            code='PRV-UI-DOC', name='Лист UI', doc_type='drawing',
            status='draft', created_by=self.gip,
        )
        self.client.force_login(self.gip)

    def _rag_query(self, **extra):
        log = LLMCallLog.objects.create(
            provider='fake-llm', model='Модель-X',
            purpose=LLMCallLog.Purpose.RAG_ANSWER,
            correlation_id='corr-privacy-1',
        )
        defaults = dict(
            user=self.gip, project=self.project,
            question='Вопрос из истории', model='Модель-X',
            sources=[{
                'type': 'project',
                'document_title': 'ОВ-05 — Отопление',
                'section_code': 'ОВ', 'page': 3,
                'text': 'Цитата из документа', 'score': 0.9,
            }],
            llm_call=log,
        )
        defaults.update(extra)
        return RagQuery.objects.create(**defaults)

    def test_rag_history_list_and_detail_without_stored_answer(self):
        query = self._rag_query()
        list_response = self.client.get(
            reverse('ai_checks:rag_history', args=[self.project.pk]),
        )
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'Вопрос из истории')

        detail = self.client.get(
            reverse(
                'ai_checks:rag_history_item',
                args=[self.project.pk, query.pk],
            ),
        )
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Вопрос из истории')
        self.assertContains(detail, 'Модель-X')
        self.assertContains(detail, 'fake-llm')
        self.assertContains(detail, 'ОВ-05 — Отопление')
        self.assertContains(detail, 'Цитата из документа')
        self.assertContains(detail, RAG_ANSWER_NOT_STORED_NOTICE)
        self.assertNotContains(detail, RAW_RAG_MARKER)

    def test_rag_pdf_export_without_stored_answer_renders_notice(self):
        query = self._rag_query()
        response = self.client.get(
            reverse('ai_checks:rag_report_pdf', args=[query.pk]),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        text = _pdf_text(response.content)
        self.assertIn('Вопрос из истории', text)
        self.assertIn('ОВ-05', text)
        self.assertIn('Текст ответа модели не хранится (FR-9)', text)

    @mock.patch(
        'ai_checks.adapters.llm_http.get_llm_provider',
        return_value=FakeLLMProvider(text=RAW_REPORT_MARKER),
    )
    def test_report_generate_view_shows_transient_summary_but_db_has_none(
        self, _m,
    ):
        """M-1 (вариант A): свежая карточка показывает резюме, БД — нет."""
        today = timezone.localdate()
        response = self.client.post(
            reverse('ai_checks:report_generate', args=[self.project.pk]),
            {
                'period_start': today.isoformat(),
                'period_end': today.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 200)
        # Свежий ответ: резюме модели видно в карточке + статус ok.
        self.assertContains(response, RAW_REPORT_MARKER)
        self.assertContains(response, 'id="aiReportSummary-')
        self.assertContains(response, '>ok<')
        report = GeneratedReport.objects.get(project=self.project)
        self.assertNotIn('summary', report.payload)
        self.assertNotIn('llm_summary', report.payload)
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(report.payload, ensure_ascii=False),
        )
        self.assertIsNotNone(report.llm_call_id)
        self.assertEqual(report.llm_call.status, LLMCallLog.Status.OK)
        # Вся сохранённая строка отчёта и журнал вызова не содержат текста.
        row = GeneratedReport.objects.filter(pk=report.pk).values().get()
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(row, ensure_ascii=False, default=str),
        )
        log_row = LLMCallLog.objects.filter(
            pk=report.llm_call_id,
        ).values().get()
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(log_row, ensure_ascii=False, default=str),
        )
        # История/повторный просмотр из БД: текст не воскресает, вместо
        # него — честная пометка; «сформируйте заново» не обещается.
        panel = self.client.get(
            reverse('ai_checks:report_panel', args=[self.project.pk]),
        )
        self.assertEqual(panel.status_code, 200)
        self.assertContains(panel, REPORT_SUMMARY_NOT_STORED_NOTICE)
        self.assertNotContains(panel, RAW_REPORT_MARKER)
        self.assertNotContains(panel, 'сформируйте отчёт заново')
        self.assertContains(panel, '>ok<')

    @mock.patch(
        'ai_checks.adapters.llm_http.get_llm_provider',
        return_value=BrokenSecretProvider(),
    )
    def test_report_generate_error_shows_status_and_reason_without_raw_error(
        self, _m,
    ):
        """m-2: сбой LLM — карточка честно показывает error и причину."""
        today = timezone.localdate()
        response = self.client.post(
            reverse('ai_checks:report_generate', args=[self.project.pk]),
            {
                'period_start': today.isoformat(),
                'period_end': today.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '>error<')
        self.assertContains(
            response,
            'Резюме модели не сформировано: ошибка вызова LLM',
        )
        # Сырой текст ошибки провайдера в UI не попадает (как в RAG).
        self.assertNotContains(response, RAW_PROVIDER_ERROR)
        self.assertNotContains(response, RAW_REPORT_MARKER)
        report = GeneratedReport.objects.get(project=self.project)
        self.assertEqual(report.llm_call.status, LLMCallLog.Status.ERROR)
        self.assertIn(RAW_PROVIDER_ERROR, report.llm_call.error_message)
        self.assertNotIn('summary', report.payload)
        # История из БД: статус error виден, сырой текст ошибки — нет.
        panel = self.client.get(
            reverse('ai_checks:report_panel', args=[self.project.pk]),
        )
        self.assertContains(panel, '>error<')
        self.assertNotContains(panel, RAW_PROVIDER_ERROR)

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_COST_USD='1',
    )
    @mock.patch(
        'ai_checks.adapters.llm_http.get_llm_provider',
        return_value=FakeLLMProvider(text=RAW_REPORT_MARKER),
    )
    def test_report_generate_limit_stop_shows_reason_and_hides_model_text(
        self, _m,
    ):
        """m-2: останов по лимиту — статус stopped, причина, без текста модели."""
        today = timezone.localdate()
        response = self.client.post(
            reverse('ai_checks:report_generate', args=[self.project.pk]),
            {
                'period_start': today.isoformat(),
                'period_end': today.isoformat(),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '>stopped<')
        self.assertContains(response, 'превышен лимит стоимости вызова')
        self.assertContains(response, 'Резюме модели не сформировано')
        self.assertNotContains(response, RAW_REPORT_MARKER)
        report = GeneratedReport.objects.get(project=self.project)
        self.assertEqual(report.llm_call.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(report.llm_call.stop_reason, llm_limits.COST_CALL)
        row = GeneratedReport.objects.filter(pk=report.pk).values().get()
        self.assertNotIn(
            RAW_REPORT_MARKER,
            json.dumps(row, ensure_ascii=False, default=str),
        )
        panel = self.client.get(
            reverse('ai_checks:report_panel', args=[self.project.pk]),
        )
        self.assertContains(panel, '>stopped<')
        self.assertContains(panel, 'превышен лимит стоимости вызова')
        self.assertNotContains(panel, RAW_REPORT_MARKER)

    @override_settings(
        AI_LLM_PRICE_TABLE=FAKE_PRICE_TABLE,
        AI_LLM_MAX_CALL_DURATION_SECONDS='inf',
    )
    @mock.patch(
        'ai_checks.adapters.llm_http.get_llm_provider',
        return_value=FakeLLMProvider(text='НЕ_ДОЛЖНО_ПОПАСТЬ_В_ОТВЕТ'),
    )
    def test_report_generate_invalid_limit_shows_status_and_reason(self, _m):
        """m-2: некорректный лимит — статус invalid_limit и причина."""
        today = timezone.localdate()
        with self.assertLogs('ai_checks.domain.llm_limits', level='ERROR'):
            response = self.client.post(
                reverse('ai_checks:report_generate', args=[self.project.pk]),
                {
                    'period_start': today.isoformat(),
                    'period_end': today.isoformat(),
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '>invalid_limit<')
        self.assertContains(response, 'некорректный лимит в настройках')
        self.assertContains(response, 'Резюме модели не сформировано')
        self.assertNotContains(response, 'НЕ_ДОЛЖНО_ПОПАСТЬ_В_ОТВЕТ')
        report = GeneratedReport.objects.get(project=self.project)
        self.assertEqual(report.llm_call.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(report.llm_call.stop_reason, llm_limits.INVALID_LIMIT)
        self.assertNotIn('summary', report.payload)
        self.assertNotIn(
            'НЕ_ДОЛЖНО_ПОПАСТЬ_В_ОТВЕТ',
            json.dumps(report.payload, ensure_ascii=False),
        )

    def test_report_pdf_and_docx_without_summary_do_not_fail(self):
        today = timezone.localdate()
        report = GeneratedReport.objects.create(
            project=self.project,
            period=f'{today.isoformat()}..{today.isoformat()}',
            payload={
                'total_issues': 0, 'overdue_count': 0,
                'by_status': {}, 'by_assignee': {}, 'by_document': {},
                'top_issues': [],
            },
            created_by=self.gip,
        )
        pdf_response = self.client.get(
            reverse('ai_checks:report_pdf', args=[report.pk]),
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertIn(
            'Текст резюме модели не хранится (FR-9)',
            _pdf_text(pdf_response.content),
        )
        docx_response = self.client.get(
            reverse('ai_checks:report_docx', args=[report.pk]),
        )
        self.assertEqual(docx_response.status_code, 200)


class LlmPrivacyMigrationTests(TransactionTestCase):
    """Миграция 0019: очистка ранее сохранённых сырых текстов LLM."""

    AI_0018 = ('ai_checks', '0018_llm_call_accounting_limits')
    AI_0019 = ('ai_checks', '0019_stop_storing_raw_llm_text')

    def test_migration_clears_existing_text_and_downgrades_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate([self.AI_0018])
        try:
            old_apps = executor.loader.project_state([self.AI_0018]).apps
            OldRagQuery = old_apps.get_model('ai_checks', 'RagQuery')
            OldReport = old_apps.get_model('ai_checks', 'GeneratedReport')

            user = User.objects.create_superuser(
                username='mig_privacy', email='mig@example.com',
                password='TestPass123',
            )
            company = Company.objects.create(name='Компания миграции')
            project = Project.objects.create(
                company=company, code='MIG-1', name='Проект миграции',
                status='active', created_by=user,
            )
            sources = [{
                'type': 'project', 'document_title': 'Документ-источник',
                'section_code': 'ОВ', 'page': 2,
                'text': 'Цитата-источник', 'score': 0.8,
            }]
            rag = OldRagQuery.objects.create(
                user_id=user.pk, project_id=project.pk,
                question='Старый вопрос', answer=RAW_RAG_MARKER,
                sources=sources, model='legacy-model',
            )
            aggregates = {
                'total_issues': 3, 'overdue_count': 1,
                'by_status': {'open': 3}, 'by_assignee': {'Иван': 3},
                'by_document': {'DOC-1': 3}, 'top_issues': [],
            }
            dirty_payload = dict(
                aggregates, summary=RAW_REPORT_MARKER,
                llm_summary='Ещё один сырой текст LLM',
            )
            report_dirty = OldReport.objects.create(
                project_id=project.pk, period='2026-01-01..2026-01-31',
                payload=dirty_payload, created_by_id=user.pk,
            )
            report_clean = OldReport.objects.create(
                project_id=project.pk, period='2026-02-01..2026-02-28',
                payload=dict(aggregates), created_by_id=user.pk,
            )

            executor = MigrationExecutor(connection)
            executor.migrate([self.AI_0019])

            rag_columns = _columns('ai_checks_ragquery')
            self.assertNotIn('answer', rag_columns)
            self.assertIn('llm_call_id', rag_columns)
            # Запись истории сохранена, метаданные/источники на месте.
            self.assertEqual(RagQuery.objects.count(), 1)
            saved_rag = RagQuery.objects.get(pk=rag.pk)
            self.assertEqual(saved_rag.question, 'Старый вопрос')
            self.assertEqual(saved_rag.model, 'legacy-model')
            self.assertEqual(saved_rag.sources, sources)
            self.assertIsNone(saved_rag.llm_call_id)
            self.assertFalse(hasattr(saved_rag, 'answer'))

            # Отчёты сохранены, сырой текст резюме удалён, агрегаты целы.
            self.assertEqual(GeneratedReport.objects.count(), 2)
            saved_dirty = GeneratedReport.objects.get(pk=report_dirty.pk)
            self.assertEqual(saved_dirty.payload, aggregates)
            self.assertNotIn('summary', saved_dirty.payload)
            self.assertNotIn('llm_summary', saved_dirty.payload)
            saved_clean = GeneratedReport.objects.get(pk=report_clean.pk)
            self.assertEqual(saved_clean.payload, aggregates)

            # Сырых текстов LLM не осталось ни в одной строке этих таблиц.
            all_reports = json.dumps(
                list(GeneratedReport.objects.values()),
                ensure_ascii=False, default=str,
            )
            self.assertNotIn(RAW_REPORT_MARKER, all_reports)
            self.assertNotIn('Ещё один сырой текст LLM', all_reports)
            all_rag = json.dumps(
                list(RagQuery.objects.values()),
                ensure_ascii=False, default=str,
            )
            self.assertNotIn(RAW_RAG_MARKER, all_rag)

            # Идемпотентность: повторный вызов data-функции — no-op.
            migration = import_module(
                'ai_checks.migrations.0019_stop_storing_raw_llm_text',
            )
            migration.clear_report_llm_text(django_apps, None)
            migration.clear_report_llm_text(django_apps, None)
            self.assertEqual(
                GeneratedReport.objects.get(pk=report_dirty.pk).payload,
                aggregates,
            )
            self.assertEqual(GeneratedReport.objects.count(), 2)

            # Schema downgrade: колонка answer возвращается ПУСТОЙ,
            # llm_call убирается; данные не восстанавливаются.
            executor = MigrationExecutor(connection)
            executor.migrate([self.AI_0018])
            downgraded_columns = _columns('ai_checks_ragquery')
            self.assertIn('answer', downgraded_columns)
            self.assertNotIn('llm_call_id', downgraded_columns)
            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT answer FROM ai_checks_ragquery WHERE id = %s',
                    [rag.pk],
                )
                self.assertEqual(cursor.fetchone()[0], '')
            old_apps = executor.loader.project_state([self.AI_0018]).apps
            OldRagQuery = old_apps.get_model('ai_checks', 'RagQuery')
            OldReport = old_apps.get_model('ai_checks', 'GeneratedReport')
            self.assertEqual(OldRagQuery.objects.count(), 1)
            self.assertEqual(OldRagQuery.objects.get(pk=rag.pk).question,
                             'Старый вопрос')
            self.assertEqual(OldReport.objects.count(), 2)
            downgraded_payload = OldReport.objects.get(
                pk=report_dirty.pk,
            ).payload
            self.assertNotIn('summary', downgraded_payload)
            self.assertNotIn('llm_summary', downgraded_payload)
            self.assertEqual(downgraded_payload, aggregates)
        finally:
            # Возвращаем ВСЕ приложения к актуальным миграциям: откат ai_checks
            # до 0018 снимает зависимые institute.* (с 0008) и agent_builder.*
            # (institute.0008 зависит от ai_checks.0019), иначе последующие
            # тесты в --parallel теряют таблицы institute_cachegeneration и др.
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class ReportLlmTextKeysTests(SimpleTestCase):
    """m-4: замороженная копия ключей в миграции 0019 = REPORT_LLM_TEXT_KEYS.

    Миграция не импортирует константу из приложения (замороженные миграции
    не зависят от изменяемого кода), поэтому тест сверяет литерал кортежа
    в её data-функции с early-warning константой privacy.py.
    """

    def test_migration_0019_cleanup_keys_match_privacy_constant(self):
        migration_path = (
            Path(__file__).resolve().parents[1]
            / 'migrations' / '0019_stop_storing_raw_llm_text.py'
        )
        tree = ast.parse(migration_path.read_text(encoding='utf-8'))
        func = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == 'clear_report_llm_text'
        )
        keys = []
        for node in ast.walk(func):
            if isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple):
                keys = [
                    elt.value for elt in node.iter.elts
                    if isinstance(elt, ast.Constant)
                ]
        self.assertEqual(REPORT_LLM_TEXT_KEYS, ('summary', 'llm_summary'))
        self.assertEqual(tuple(keys), REPORT_LLM_TEXT_KEYS)
