"""S-15/S-16: инфраструктурные сбои сбора/проверки — ручная проверка, не тихий done.

Покрывает M-1 ревью `_analysis/mpi_wave2_collector_review.md` (Finding не
создаётся при ``llm_error``/``llm_limit_stopped``/``retrieval_failed``; временный
сбой повторяется S-14 до ``max_attempts``, лимит S-02 — сразу ручная доработка)
и MINOR m-1 (содержательно иная инструкция верификатора), m-2 (хуки S-13
``use_llm``/``verify_finding`` до вызова LLM), m-5 (``parsed_text`` обязателен
для проектного фрагмента).
"""

from __future__ import annotations

from decimal import Decimal
from unittest import mock

from django.test import TransactionTestCase, override_settings

from ai_checks.domain.models import LLMCallLog
from institute.domain.citation import normalize_quote
from institute.domain.findings import CANDIDATE_INSUFFICIENT
from institute.domain.invariants import InvariantViolation
from institute.domain.models import (
    Finding,
    ReviewTask,
    ReviewTaskFailureReason,
    ReviewTaskStatus,
)
from institute.domain.services.collector import (
    COLLECTOR_SYSTEM_PROMPT,
    collect_evidence,
)
from institute.domain.services.dispatcher import (
    ManualReviewRequired,
    process_review_task,
)
from institute.domain.services.evidence import lexical_retrieve_fragments
from institute.domain.services.pipeline import (
    FindingInfrastructureError,
    collect_finding,
)
from institute.domain.services.verifier import (
    VERIFIER_SYSTEM_PROMPT,
    resolve_verifier,
    verify_evidence,
)
from institute.tests.collector_fixtures import (
    CHUNK_TEXT,
    ISSUE_TEXT,
    CollectorFixtureMixin,
    ScriptedProvider,
    VERIFIER_POSITION_CODE,
    VERIFIER_SKILL_REF,
    confirmed,
)

EXECUTOR_STATE: dict = {
    'collector': None,
    'verifier': None,
    'retriever': None,
    'parser': None,
    'outcome': None,
    'error': None,
}
EXECUTOR_PATH = 'institute.tests.test_review_infra_failures.scripted_executor'


def scripted_executor(task):
    """Исполнитель для INSTITUTE_REVIEW_EXECUTOR: реальный pipeline + fake LLM."""
    from institute.domain.services.pipeline import review_executor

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


def _broken_retriever(**kwargs):
    raise RuntimeError('поиск недоступен (фикстура)')


class InfraBase(CollectorFixtureMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self._verifier_settings = override_settings(
            INSTITUTE_VERIFIER_POSITION=VERIFIER_POSITION_CODE,
            INSTITUTE_VERIFIER_SKILL=VERIFIER_SKILL_REF,
        )
        self._verifier_settings.enable()
        self.addCleanup(self._verifier_settings.disable)

    def _config(self):
        self.make_verifier_registry()
        return resolve_verifier(
            collector_position=self.position,
            collector_model='test-model-primary',
            collector_skill=self.skill,
            collector_step_id='s2',
        )


class VerifierParsedTextTests(InfraBase):
    def test_project_quote_without_parsed_text_abstains(self):
        # parsed_text=None для проектного фрагмента — отдельная абстенция, а не
        # обход проверки «цитата присутствует в тексте версии».
        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        result = verify_evidence(
            self.task, fragments, None, config=config, llm_provider=provider,
        )
        self.assertEqual(result.status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(result.abstention_reason, 'parsed_text_missing')
        self.assertEqual(result.infra_failure, '')
        self.assertEqual(len(provider.calls), 1)

    def test_project_quote_absent_from_parsed_text_abstains(self):
        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        result = verify_evidence(
            self.task, fragments, 'Совершенно другой текст версии без цитаты.',
            config=config, llm_provider=provider,
        )
        self.assertEqual(result.status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(result.abstention_reason, 'quote_not_in_parsed_version')


class AgentActionHookTests(InfraBase):
    def test_collector_use_llm_hook_denied_before_provider(self):
        provider = ScriptedProvider([confirmed(self.quote)])
        with mock.patch(
            'institute.domain.invariants.AGENT_ALLOWED_ACTIONS', frozenset({'read'}),
        ):
            with self.assertRaises(InvariantViolation):
                collect_evidence(self.task, llm_provider=provider)
        self.assertEqual(provider.calls, [])
        self.assertFalse(LLMCallLog.objects.exists())

    def test_verifier_verify_finding_hook_denied_before_provider(self):
        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        with mock.patch(
            'institute.domain.invariants.AGENT_ALLOWED_ACTIONS',
            frozenset({'read', 'use_llm'}),
        ):
            with self.assertRaises(InvariantViolation):
                verify_evidence(
                    self.task, fragments, normalize_quote(CHUNK_TEXT),
                    config=config, llm_provider=provider,
                )
        self.assertEqual(provider.calls, [])
        self.assertFalse(LLMCallLog.objects.exists())

    def test_verifier_use_llm_hook_denied_before_provider(self):
        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        with mock.patch(
            'institute.domain.invariants.AGENT_ALLOWED_ACTIONS',
            frozenset({'read', 'verify_finding'}),
        ):
            with self.assertRaises(InvariantViolation):
                verify_evidence(
                    self.task, fragments, normalize_quote(CHUNK_TEXT),
                    config=config, llm_provider=provider,
                )
        self.assertEqual(provider.calls, [])
        self.assertFalse(LLMCallLog.objects.exists())


class VerifierInfrastructureTests(InfraBase):
    def test_verifier_llm_error_marks_infra_failure(self):
        config = self._config()
        fragments = lexical_retrieve_fragments(self.task, ISSUE_TEXT, 6)
        provider = ScriptedProvider(
            [TimeoutError('таймаут верификатора')], model='test-model-verify',
        )
        result = verify_evidence(
            self.task, fragments, normalize_quote(CHUNK_TEXT),
            config=config, llm_provider=provider,
        )
        self.assertEqual(result.status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(result.abstention_reason, 'llm_error')
        self.assertEqual(result.infra_failure, 'llm_error')
        log = LLMCallLog.objects.get()
        self.assertEqual(log.purpose, 'finding_verifier')
        self.assertEqual(log.status, 'error')
        self.assertIn('таймаут верификатора', log.error_message)

    def test_verifier_llm_error_is_not_final_and_retry_after_recovery_succeeds(self):
        self.make_verifier_registry()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider(
            [RuntimeError('сбой верификатора (фикстура)')], model='test-model-verify',
        )
        with self.assertRaises(FindingInfrastructureError) as ctx:
            collect_finding(
                self.task, collector_provider=collector, verifier_provider=verifier,
            )
        self.assertEqual(ctx.exception.reason, 'llm_error')
        self.assertEqual(ctx.exception.stage, 'verifier')
        self.assertFalse(Finding.objects.exists())
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual(
            [log.purpose for log in logs], ['finding_collector', 'finding_verifier'],
        )
        self.assertEqual(logs[1].status, 'error')
        self.assertIn('сбой верификатора', logs[1].error_message)
        # После восстановления верификатора повтор по той же задаче успешен.
        verifier_ok = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-verify',
        )
        outcome = collect_finding(
            self.task,
            collector_provider=ScriptedProvider([confirmed(self.quote)]),
            verifier_provider=verifier_ok,
        )
        self.assertFalse(outcome.manual_review_required)
        self.assertEqual(outcome.finding.candidate_status, 'confirmed')
        self.assertEqual(Finding.objects.filter(task=self.task).count(), 1)

    def test_verifier_global_limit_stop_is_immediate_manual_without_finding(self):
        from ai_checks.domain import llm_journal

        self.make_verifier_registry()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-verify',
        )
        real_complete_and_log = llm_journal.complete_and_log

        def limit_only_verifier(provider, messages, **kwargs):
            # Сборщик проходит; для вызова верификатора действует стоп S-02
            # (некорректный глобальный лимит) — тем же реальным конвейером журнала.
            if kwargs.get('purpose') == 'finding_verifier':
                with override_settings(AI_LLM_MAX_CALL_COST_USD=-1):
                    return real_complete_and_log(provider, messages, **kwargs)
            return real_complete_and_log(provider, messages, **kwargs)

        with mock.patch.object(
            llm_journal, 'complete_and_log', side_effect=limit_only_verifier,
        ):
            with self.assertRaises(ManualReviewRequired) as ctx:
                collect_finding(
                    self.task, collector_provider=collector, verifier_provider=verifier,
                )
        self.assertIn('llm_limit_stopped', str(ctx.exception))
        self.assertIn('verifier', str(ctx.exception))
        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(verifier.calls, [])
        self.assertFalse(Finding.objects.exists())
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual(
            [log.purpose for log in logs], ['finding_collector', 'finding_verifier'],
        )
        self.assertEqual(logs[0].status, 'ok')
        self.assertEqual(logs[1].status, 'stopped')
        self.assertEqual(logs[1].stop_reason, 'invalid_limit')
        self.assertEqual(logs[1].correlation_id, f'review-{self.task.pk}-verifier')


@override_settings(INSTITUTE_REVIEW_EXECUTOR=EXECUTOR_PATH, CELERY_TASK_ALWAYS_EAGER=True)
class ExecutorInfraFailureTests(InfraBase):
    def setUp(self):
        super().setUp()
        EXECUTOR_STATE.update(
            collector=None, verifier=None, retriever=None, parser=None,
            outcome=None, error=None,
        )

    def test_executor_transient_llm_error_retried_then_done_after_recovery(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([
            RuntimeError('временный сбой провайдера (фикстура)'),
            confirmed(self.quote),
        ])
        EXECUTOR_STATE['verifier'] = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-verify',
        )
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.DONE)
        self.assertFalse(processed.manual_review_required)
        self.assertEqual(processed.failure_reason, '')
        self.assertEqual(processed.attempts, 2)
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, 'confirmed')
        self.assertEqual(len(EXECUTOR_STATE['collector'].calls), 2)
        self.assertEqual(len(EXECUTOR_STATE['verifier'].calls), 1)
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual(
            [(log.purpose, log.status) for log in logs],
            [('finding_collector', 'error'), ('finding_collector', 'ok'),
             ('finding_verifier', 'ok')],
        )
        self.assertEqual(
            logs[0].correlation_id, f'review-{self.task.pk}-collector',
        )

    def test_executor_llm_error_exhausted_fails_manual_without_finding(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([
            RuntimeError('сбой 1 (фикстура)'),
            TimeoutError('таймаут 2 (фикстура)'),
            RuntimeError('сбой 3 (фикстура)'),
        ])
        EXECUTOR_STATE['verifier'] = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-verify',
        )
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(processed.manual_review_required)
        self.assertEqual(
            processed.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED,
        )
        self.assertEqual(processed.attempts, 3)
        self.assertIn('llm_error', processed.last_error)
        self.assertIsNotNone(processed.finished_at)
        self.assertIsNone(processed.lease_expires_at)
        self.assertFalse(Finding.objects.exists())
        self.assertEqual(len(EXECUTOR_STATE['collector'].calls), 3)
        self.assertEqual(EXECUTOR_STATE['verifier'].calls, [])
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual(len(logs), 3)
        self.assertTrue(all(log.purpose == 'finding_collector' for log in logs))
        self.assertEqual([log.status for log in logs], ['error', 'error', 'error'])
        self.assertIn('сбой 1', logs[0].error_message)
        self.assertIn('таймаут 2', logs[1].error_message)
        self.assertIn('сбой 3', logs[2].error_message)
        # Ручная проверка: повтор из очереди не исполняет задачу и не плодит попытки.
        self.assertIsNone(process_review_task(self.task.pk))
        self.assertEqual(len(EXECUTOR_STATE['collector'].calls), 3)
        # Оператор вернул задачу в очередь после восстановления провайдера
        # (API возврата failed→queued вне объёма S-14; состояние сброшено тестом).
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)])
        ReviewTask.objects.filter(pk=self.task.pk).update(
            status=ReviewTaskStatus.QUEUED, attempts=0,
        )
        recovered = process_review_task(self.task.pk)
        recovered.refresh_from_db()
        self.assertEqual(recovered.status, ReviewTaskStatus.DONE)
        self.assertFalse(recovered.manual_review_required)
        self.assertEqual(recovered.attempts, 1)
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, 'confirmed')
        self.assertEqual(len(EXECUTOR_STATE['verifier'].calls), 1)

    def test_executor_global_limit_stop_fails_manual_without_finding_no_retry(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)])
        with override_settings(AI_LLM_MAX_CALL_COST_USD=-1):
            processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(processed.manual_review_required)
        self.assertEqual(processed.failure_reason, 'manual_review')
        self.assertEqual(processed.attempts, 1)
        self.assertIn('llm_limit_stopped', processed.last_error)
        self.assertEqual(EXECUTOR_STATE['collector'].calls, [])
        self.assertFalse(Finding.objects.exists())
        log = LLMCallLog.objects.get()
        self.assertEqual(log.status, 'stopped')
        self.assertEqual(log.stop_reason, 'invalid_limit')
        self.assertEqual(log.purpose, 'finding_collector')
        # Лимит снят — задача всё равно не повторяется автоматически (failed/manual).
        self.assertIsNone(process_review_task(self.task.pk))
        self.assertEqual(EXECUTOR_STATE['collector'].calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 1)
        self.assertFalse(Finding.objects.exists())

    def test_executor_retrieval_failure_fails_manual_without_finding(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)])
        EXECUTOR_STATE['retriever'] = _broken_retriever
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(processed.manual_review_required)
        self.assertEqual(
            processed.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED,
        )
        self.assertEqual(processed.attempts, 3)
        self.assertIn('retrieval_failed', processed.last_error)
        self.assertFalse(Finding.objects.exists())
        self.assertEqual(EXECUTOR_STATE['collector'].calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)
        # Восстановление поиска и ручной возврат в очередь → успешный результат.
        EXECUTOR_STATE['retriever'] = None
        EXECUTOR_STATE['verifier'] = ScriptedProvider(
            [confirmed(self.quote)], model='test-model-verify',
        )
        ReviewTask.objects.filter(pk=self.task.pk).update(
            status=ReviewTaskStatus.QUEUED, attempts=0,
        )
        recovered = process_review_task(self.task.pk)
        recovered.refresh_from_db()
        self.assertEqual(recovered.status, ReviewTaskStatus.DONE)
        self.assertEqual(Finding.objects.get(task=self.task).candidate_status, 'confirmed')

    def test_executor_collector_budget_exceeded_fails_manual_not_done(self):
        self.make_verifier_registry()
        LLMCallLog.objects.create(
            provider='scripted', model='test-model-primary', purpose='rag_answer',
            cost_est=Decimal('200.00'), cost_status='priced',
            correlation_id=f'review-{self.task.pk}-collector',
            company_id=self.document.project.company_id,
        )
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)])
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(processed.manual_review_required)
        self.assertEqual(processed.failure_reason, 'manual_review')
        self.assertEqual(processed.attempts, 1)
        self.assertIn('task_budget_exceeded', processed.last_error)
        self.assertEqual(EXECUTOR_STATE['collector'].calls, [])
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, CANDIDATE_INSUFFICIENT)
        self.assertEqual(finding.abstention_reason, 'task_budget_exceeded')
        self.assertEqual(LLMCallLog.objects.count(), 1)

    def test_executor_verifier_llm_error_retried_then_done_after_recovery(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([
            confirmed(self.quote), confirmed(self.quote),
        ])
        EXECUTOR_STATE['verifier'] = ScriptedProvider([
            RuntimeError('сбой верификатора 1 (фикстура)'),
            confirmed(self.quote),
        ], model='test-model-verify')
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.DONE)
        self.assertFalse(processed.manual_review_required)
        self.assertEqual(processed.failure_reason, '')
        self.assertEqual(processed.attempts, 2)
        finding = Finding.objects.get(task=self.task)
        self.assertEqual(finding.candidate_status, 'confirmed')
        self.assertEqual(len(EXECUTOR_STATE['collector'].calls), 2)
        self.assertEqual(len(EXECUTOR_STATE['verifier'].calls), 2)
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual(
            [(log.purpose, log.status) for log in logs],
            [('finding_collector', 'ok'), ('finding_verifier', 'error'),
             ('finding_collector', 'ok'), ('finding_verifier', 'ok')],
        )
        self.assertIn('сбой верификатора 1', logs[1].error_message)
        self.assertEqual(logs[1].correlation_id, f'review-{self.task.pk}-verifier')

    def test_executor_verifier_llm_error_exhausted_fails_manual_without_finding(self):
        self.make_verifier_registry()
        EXECUTOR_STATE['collector'] = ScriptedProvider([confirmed(self.quote)] * 3)
        EXECUTOR_STATE['verifier'] = ScriptedProvider([
            TimeoutError('таймаут верификатора 1'),
            RuntimeError('сбой верификатора 2'),
            TimeoutError('таймаут верификатора 3'),
        ], model='test-model-verify')
        processed = process_review_task(self.task.pk)
        processed.refresh_from_db()
        self.assertEqual(processed.status, ReviewTaskStatus.FAILED)
        self.assertTrue(processed.manual_review_required)
        self.assertEqual(
            processed.failure_reason, ReviewTaskFailureReason.ATTEMPTS_EXHAUSTED,
        )
        self.assertEqual(processed.attempts, 3)
        self.assertIn('verifier', processed.last_error)
        self.assertIn('llm_error', processed.last_error)
        self.assertIsNotNone(processed.finished_at)
        self.assertFalse(Finding.objects.exists())
        logs = list(LLMCallLog.objects.order_by('pk'))
        self.assertEqual(
            [log.purpose for log in logs],
            ['finding_collector', 'finding_verifier'] * 3,
        )
        self.assertEqual([log.status for log in logs], ['ok', 'error'] * 3)
        self.assertIsNone(process_review_task(self.task.pk))
        self.assertFalse(Finding.objects.exists())


class InstructionIndependenceTests(InfraBase):
    def test_verifier_instruction_is_substantively_different_from_collector(self):
        # Не только другая роль: у верификатора своя состязательная процедура —
        # сначала попытка опровержения, затем подтверждение, своя шкала вердиктов.
        self.assertIn('состязательный контролёр', VERIFIER_SYSTEM_PROMPT)
        self.assertIn('Шаг B. Сначала попробуй опровергнуть', VERIFIER_SYSTEM_PROMPT)
        self.assertIn('косвенное сходство', VERIFIER_SYSTEM_PROMPT)
        self.assertNotIn('опровергнуть', COLLECTOR_SYSTEM_PROMPT)
        self.assertNotIn('косвенное сходство', COLLECTOR_SYSTEM_PROMPT)
        self.assertNotIn('Правила:', VERIFIER_SYSTEM_PROMPT)
        self.assertIn('Правила:', COLLECTOR_SYSTEM_PROMPT)
        # Дословно общих правил нет: пересекаются только строки JSON-схемы ответа.
        verifier_lines = {
            line.strip() for line in VERIFIER_SYSTEM_PROMPT.splitlines()
            if len(line.strip()) > 30
        }
        collector_lines = {
            line.strip() for line in COLLECTOR_SYSTEM_PROMPT.splitlines()
            if len(line.strip()) > 30
        }
        shared = verifier_lines & collector_lines
        self.assertTrue(all('verdict' in line for line in shared), shared)


__all__ = [
    'AgentActionHookTests',
    'ExecutorInfraFailureTests',
    'InstructionIndependenceTests',
    'VerifierInfrastructureTests',
    'VerifierParsedTextTests',
]
