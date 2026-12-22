"""S-16: независимый верификатор и исполнитель S-14 (сборка → проверка → Finding)."""

from __future__ import annotations

import json

from django.test import TransactionTestCase, override_settings

from ai_checks.domain.models import LLMCallLog
from institute.domain.citation import normalize_quote
from institute.domain.findings import CANDIDATE_INSUFFICIENT
from institute.domain.models import Finding, ReviewTaskStatus
from institute.domain.services.collector import COLLECTOR_SYSTEM_PROMPT
from institute.domain.services.dispatcher import (
    ManualReviewRequired,
    NonRetryableReviewError,
    process_review_task,
)
from institute.domain.services.evidence import lexical_retrieve_fragments
from institute.domain.services.pipeline import collect_finding, review_executor
from institute.domain.services.verifier import (
    VERIFIER_INSTRUCTION_REF,
    VERIFIER_SYSTEM_PROMPT,
    build_verifier_messages,
    resolve_verifier,
    verify_evidence,
)
from institute.tests.collector_fixtures import (
    CHUNK_TEXT,
    CollectorFixtureMixin,
    ISSUE_TEXT,
    ScriptedProvider,
    VERIFIER_POSITION_CODE,
    VERIFIER_SKILL_REF,
    confirmed,
    insufficient,
    not_confirmed,
)

EXECUTOR_STATE: dict = {
    'collector': None,
    'verifier': None,
    'retriever': None,
    'parser': None,
    'outcome': None,
    'error': None,
}
EXECUTOR_PATH = 'institute.tests.test_verifier.scripted_executor'


def scripted_executor(task):
    """Исполнитель для INSTITUTE_REVIEW_EXECUTOR: реальный pipeline + fake LLM."""
    try:
        EXECUTOR_STATE['outcome'] = review_executor(
            task,
            collector_provider=EXECUTOR_STATE['collector'],
            verifier_provider=EXECUTOR_STATE['verifier'],
            retriever=EXECUTOR_STATE['retriever'],
            parser=EXECUTOR_STATE['parser'],
        )
    except Exception as exc:  # noqa: BLE001 — фиксация для проверок теста
        EXECUTOR_STATE['error'] = exc
        raise


class VerifierBase(CollectorFixtureMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self._verifier_settings = override_settings(
            INSTITUTE_VERIFIER_POSITION=VERIFIER_POSITION_CODE,
            INSTITUTE_VERIFIER_SKILL=VERIFIER_SKILL_REF,
        )
        self._verifier_settings.enable()
        self.addCleanup(self._verifier_settings.disable)


class VerifierIndependenceTests(VerifierBase):
    def test_verifier_context_is_clean_no_collector_draft(self):
        self.make_verifier_registry()
        marker = 'COLLECTOR_DRAFT_MARKER_7391'
        collector = ScriptedProvider([confirmed(self.quote, reason=marker)])
        verifier = ScriptedProvider(
            [confirmed(self.quote, reason='VERIFIER_OWN_REASON')],
            model='test-model-verify',
        )
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, 'confirmed')
        self.assertEqual(len(verifier.calls), 1)
        messages = verifier.calls[0]['messages']
        self.assertEqual([m['role'] for m in messages], ['system', 'user'])
        full_text = '\n'.join(message['content'] for message in messages)
        # Черновик/ответ сборщика в контекст верификатора не попали.
        self.assertNotIn(marker, full_text)
        self.assertNotIn('COLLECTOR_DRAFT', full_text)
        self.assertNotIn('collector_status', full_text)
        self.assertNotIn('verifier_status', full_text)
        self.assertNotIn(json.dumps(confirmed(self.quote, reason=marker), ensure_ascii=False), full_text)
        # Вопрос и разрешённый источник — есть.
        self.assertIn(ISSUE_TEXT, messages[1]['content'])
        self.assertIn(self.quote, messages[1]['content'])
        # Отдельная инструкция/промпт, отличная от сборщика.
        self.assertNotEqual(messages[0]['content'], COLLECTOR_SYSTEM_PROMPT)
        self.assertEqual(messages[0]['content'], VERIFIER_SYSTEM_PROMPT)
        self.assertIn('независимый верификатор', messages[0]['content'])
        self.assertNotIn('Ты — сборщик доказательств', messages[0]['content'])
        # Отдельные ссылки исполнения: другая должность/модель/скилл/шаг.
        finding = outcome.finding
        self.assertEqual(finding.collector_position_id, self.position.pk)
        self.assertEqual(finding.verifier_position.code, VERIFIER_POSITION_CODE)
        self.assertNotEqual(finding.collector_position_id, finding.verifier_position_id)
        self.assertNotEqual(finding.collector_model, finding.verifier_model)
        self.assertNotEqual(finding.collector_skill_id, finding.verifier_skill_id)
        self.assertEqual(finding.verifier_instruction_ref, VERIFIER_INSTRUCTION_REF)
        self.assertEqual(finding.verifier_step.step_id, 'verify')
        # Вызовы — отдельные записи журнала с отдельными correlation_id.
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual([log.purpose for log in logs], ['finding_collector', 'finding_verifier'])
        self.assertEqual(logs[1].correlation_id, f'review-{self.task.pk}-verifier')
        self.assertNotEqual(logs[0].correlation_id, logs[1].correlation_id)
        self.assertEqual(logs[1].status, 'ok')

    def test_verifier_never_sees_draft_even_if_collector_fabricates(self):
        # Сборщик выдумал цитату: верификатор вообще не вызывается.
        verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        collector = ScriptedProvider([confirmed('Выдуманная цитата сборщика 123.')])
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.abstention_reason, 'quote_not_verbatim')
        self.assertEqual(verifier.calls, [])

    def test_build_verifier_messages_contains_only_question_and_fragments(self):
        fragment = type('F', (), {
            'index': 1, 'document_title': 'Док', 'section': 'W1SEC',
            'page_from': 3, 'text': f'Текст {self.quote}',
        })()
        messages = build_verifier_messages('Вопрос?', [fragment])
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]['content'], VERIFIER_SYSTEM_PROMPT)
        self.assertIn('Вопрос?', messages[1]['content'])
        self.assertIn(self.quote, messages[1]['content'])
        self.assertNotIn('confirmed', messages[1]['content'])


class VerifierReconciliationTests(VerifierBase):
    def test_mismatch_gives_insufficient_and_manual_flag(self):
        self.make_verifier_registry()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider(
            [not_confirmed(self.quote)], model='test-model-verify',
        )
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        finding = outcome.finding
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.collector_status, 'confirmed')
        self.assertEqual(finding.verifier_status, 'not_confirmed')
        self.assertEqual(finding.abstention_reason, 'verifier_mismatch')
        self.assertTrue(outcome.manual_review_required)
        self.assertIn('Расхождение', outcome.message)
        # Цитата сборщика была проверена детерминированно и сохранена как
        # основание (но кандидат — не положительный).
        self.assertEqual(finding.quote, normalize_quote(self.quote))
        self.assertEqual(finding.verifier_position.code, VERIFIER_POSITION_CODE)
        self.assertEqual(LLMCallLog.objects.count(), 2)

    def test_verifier_abstention_gives_insufficient_manual(self):
        self.make_verifier_registry()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider([insufficient()], model='test-model-verify')
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        finding = outcome.finding
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.abstention_reason, 'verifier_model_abstained')
        self.assertTrue(outcome.manual_review_required)

    def test_verifier_fabricated_quote_gives_insufficient_manual(self):
        self.make_verifier_registry()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider(
            [confirmed('Верификатор выдумал цитату 999.')], model='test-model-verify',
        )
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        finding = outcome.finding
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.abstention_reason, 'verifier_quote_not_verbatim')
        self.assertEqual(finding.verifier_status, CANDIDATE_INSUFFICIENT)
        self.assertTrue(outcome.manual_review_required)

    def test_verifier_unavailable_gives_insufficient_manual(self):
        # Реестр верификатора не создан; настройки указывают на отсутствующие коды.
        collector = ScriptedProvider([confirmed(self.quote)])
        outcome = collect_finding(self.task, collector_provider=collector)
        finding = outcome.finding
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.abstention_reason, 'verifier_unavailable')
        self.assertEqual(finding.collector_status, 'confirmed')
        self.assertEqual(finding.verifier_status, '')
        self.assertIsNone(finding.verifier_position_id)
        self.assertEqual(finding.verifier_instruction_ref, '')
        self.assertEqual(finding.collector_correlation_id, f'review-{self.task.pk}-collector')
        self.assertEqual(finding.verifier_correlation_id, '')
        self.assertTrue(outcome.manual_review_required)
        logs = list(LLMCallLog.objects.all())
        self.assertEqual([log.purpose for log in logs], ['finding_collector'])

    def test_same_model_allowed_only_with_separate_position_documented(self):
        self.make_verifier_registry(model='test-model-primary')
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-primary',
        )
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        finding = outcome.finding
        self.assertEqual(finding.candidate_status, 'confirmed')
        # Задокументированное ограничение: модель та же, но должность/скилл/
        # инструкция — отдельные (независимость обеспечена контуром).
        self.assertEqual(finding.collector_model, finding.verifier_model)
        self.assertNotEqual(finding.collector_position_id, finding.verifier_position_id)
        self.assertNotEqual(finding.collector_skill_id, finding.verifier_skill_id)
        self.assertEqual(finding.verifier_instruction_ref, VERIFIER_INSTRUCTION_REF)

    def test_auto_discovery_picks_approved_granted_verifier(self):
        self.make_verifier_registry()
        with override_settings(
            INSTITUTE_VERIFIER_POSITION='', INSTITUTE_VERIFIER_SKILL='',
        ):
            config = resolve_verifier(
                collector_position=self.position,
                collector_model='test-model-primary',
                collector_skill=self.skill,
                collector_step_id='s2',
            )
            self.assertIsNotNone(config)
            self.assertEqual(config.position.code, VERIFIER_POSITION_CODE)
            self.assertEqual(config.model, 'test-model-verify')
            collector = ScriptedProvider([confirmed(self.quote)])
            verifier = ScriptedProvider(
                [confirmed(self.quote)], model='test-model-verify',
            )
            outcome = collect_finding(
                self.task, collector_provider=collector, verifier_provider=verifier,
            )
            self.assertEqual(outcome.finding.candidate_status, 'confirmed')
            self.assertEqual(
                outcome.finding.verifier_position.code, VERIFIER_POSITION_CODE,
            )


class VerifierJournalLimitTests(VerifierBase):
    def _config(self):
        self.make_verifier_registry()
        return resolve_verifier(
            collector_position=self.position,
            collector_model='test-model-primary',
            collector_skill=self.skill,
            collector_step_id='s2',
        )

    def test_verifier_limit_stop_is_logged_before_provider(self):
        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        with override_settings(AI_LLM_MAX_CALL_COST_USD=-1):
            result = verify_evidence(
                self.task, fragments, normalize_quote(CHUNK_TEXT),
                config=config, llm_provider=provider,
            )
        self.assertEqual(result.status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(result.abstention_reason, 'llm_limit_stopped')
        self.assertEqual(provider.calls, [])
        log = LLMCallLog.objects.get()
        self.assertEqual(log.purpose, 'finding_verifier')
        self.assertEqual(log.status, 'stopped')
        self.assertEqual(log.stop_reason, 'invalid_limit')
        self.assertEqual(log.correlation_id, f'review-{self.task.pk}-verifier')
        self.assertEqual(log.prompt_version, VERIFIER_INSTRUCTION_REF)

    def test_verifier_task_budget_exhausted_abstains(self):
        from decimal import Decimal

        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        LLMCallLog.objects.create(
            provider='scripted', model='test-model-primary', purpose='finding_collector',
            cost_est=Decimal('150.00'), cost_status='priced',
            correlation_id=f'review-{self.task.pk}-collector',
            company_id=self.document.project.company_id,
        )
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        result = verify_evidence(
            self.task, fragments, normalize_quote(CHUNK_TEXT),
            config=config, llm_provider=provider,
        )
        self.assertEqual(result.status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(result.abstention_reason, 'task_budget_exceeded')
        self.assertEqual(provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 1)


@override_settings(INSTITUTE_REVIEW_EXECUTOR=EXECUTOR_PATH, CELERY_TASK_ALWAYS_EAGER=True)
class ReviewExecutorIntegrationTests(VerifierBase):
    def setUp(self):
        super().setUp()
        EXECUTOR_STATE.update(
            collector=None, verifier=None, retriever=None, parser=None,
            outcome=None, error=None,
        )

    def test_executor_runs_collector_verifier_and_finishes_done(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)])
        EXECUTOR_STATE['verifier'] = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-verify',
        )
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.DONE)
        self.assertFalse(processed.manual_review_required)
        self.assertEqual(processed.failure_reason, '')
        self.assertEqual(processed.attempts, 1)
        self.assertIsNotNone(processed.finished_at)
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, 'confirmed')
        self.assertEqual(finding.verifier_status, 'confirmed')
        self.assertEqual(LLMCallLog.objects.count(), 2)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')
        self.assertIsNotNone(EXECUTOR_STATE['outcome'])

    def test_executor_mismatch_fails_to_manual_review_without_retry(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)])
        EXECUTOR_STATE['verifier'] = ScriptedProvider(
            [not_confirmed(self.quote)], model='test-model-verify',
        )
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(processed.manual_review_required)
        self.assertEqual(processed.failure_reason, 'manual_review')
        self.assertEqual(processed.attempts, 1)
        self.assertIn('ManualReviewRequired', processed.last_error)
        self.assertIsInstance(EXECUTOR_STATE['error'], ManualReviewRequired)
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.abstention_reason, 'verifier_mismatch')
        self.assertEqual(LLMCallLog.objects.count(), 2)
        # Повторный вызов не исполняет задачу и не плодит находки.
        self.assertIsNone(process_review_task(self.task.pk))
        self.assertEqual(Finding.objects.filter(task=self.task).count(), 1)
        EXECUTOR_STATE['collector'] = ScriptedProvider([])
        EXECUTOR_STATE['verifier'] = ScriptedProvider([])
        processed_again = process_review_task(self.task.pk)
        self.assertIsNone(processed_again)

    def test_executor_collector_abstention_finishes_done(self):
        EXECUTOR_STATE['collector'] = ScriptedProvider([insufficient()])
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.DONE)
        self.assertFalse(processed.manual_review_required)
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.abstention_reason, 'model_abstained')
        self.assertEqual(LLMCallLog.objects.count(), 1)
        self.assertEqual(LLMCallLog.objects.get().purpose, 'finding_collector')

    def test_executor_collector_refused_maps_to_nonretryable(self):
        self.revoke_collector_grant()
        with self.assertRaises(NonRetryableReviewError) as ctx:
            review_executor(self.task, collector_provider=ScriptedProvider([]))
        self.assertIn('grant_not_active', str(ctx.exception))
        self.assertFalse(Finding.objects.exists())

    def test_executor_uses_override_settings_factory(self):
        from institute.domain.services.dispatcher import get_executor

        self.assertIs(get_executor(), scripted_executor)
        with override_settings(
            INSTITUTE_REVIEW_EXECUTOR='institute.domain.services.pipeline.review_executor',
        ):
            self.assertIs(get_executor(), review_executor)
        with override_settings(
            INSTITUTE_REVIEW_EXECUTOR='institute.domain.services.review_executor',
        ):
            self.assertIs(get_executor(), review_executor)


__all__ = [
    'ReviewExecutorIntegrationTests',
    'VerifierIndependenceTests',
    'VerifierReconciliationTests',
]
