"""S-31a: координатор MVP — успешный прогон, контекст, трассы, лимиты, отказы.

Без живого Redis/LLM: Celery eager, scripted/fake LLMProvider, реальные
переходы БД на test_sod. Фикстуры (коды/модели/владельцы) — тестовые.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from ai_checks.ports.llm import LLMResponse
from institute.domain import invariants
from institute.domain.coordinator_models import (
    SkillRun,
    SkillRunStatus,
    SkillRunStep,
    SkillRunStepStatus,
)
from institute.domain.models import ReviewTask, ReviewTaskStatus
from institute.domain.services import registry
from institute.domain.services.coordinator import (
    CoordinatorDenied,
    _get_or_create_run,
    build_step_context,
    cancel_skill_run,
    coordinator_executor,
    process_skill_run,
)
from institute.domain.services.dispatcher import (
    NonRetryableReviewError,
    cancel_review_task,
    claim_review_task,
    enqueue_review_task,
    finish_success,
    get_executor,
    placeholder_executor,
    process_review_task,
)
from institute.domain.services.handlers import register_handler, unregister_handler
from institute.tasks import (
    recover_stale_skill_runs,
    run_review_task,
    run_skill_run,
)
from institute.tests import db_helpers
from institute.tests.test_dispatcher_tasks import flaky_executor
from issues.models import Issue

PRIMARY = 'test-model-primary'
FALLBACK = 'test-model-fallback'
RESPONSE_TEXT = 'Ответ модели (фикстура): цитата подтверждает вывод.'
HANDLED_ACTION = 'parse_section_index'
HANDLER_STATE: dict = {}
PROVIDER_STATE: dict = {}
CLOCK: dict = {}

FAST = dict(
    CELERY_TASK_ALWAYS_EAGER=True,
    INSTITUTE_COORDINATOR_ENABLED=True,
    INSTITUTE_REVIEW_EXECUTOR='',
    INSTITUTE_LLM_PROVIDER_FACTORY='institute.tests.test_coordinator.provider_factory',
    AI_LLM_PRICE_TABLE={'fake/test-model-primary': {'input_per_1k': '1.00', 'output_per_1k': '2.00'}},
    AI_LLM_MAX_CALL_COST_USD=0,
    AI_LLM_MAX_COMPANY_DAILY_COST_USD=0,
    AI_LLM_MAX_CALL_DURATION_SECONDS=0,
    AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS=0,
)
# S-33: тестовые модели должности — в реестре маршрутизации (только тесты).
from institute.tests import routing_fixtures as _routing_fixtures  # noqa: E402

FAST['AI_LLM_ROUTING_REGISTRY'] = _routing_fixtures.routing_registry()
FAST['INSTITUTE_EVAL_CATALOG_DIR'] = _routing_fixtures.ensure_catalog()


class ScriptedProvider:
    """Фейковый LLMProvider: сценарий ответов/ошибок, без сети."""

    name = 'fake'

    def __init__(self, model=PRIMARY, outcomes=None):
        self.model = model
        self.outcomes = list(outcomes or [])
        self.calls = []

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls.append({'messages': messages, 'model': model})
        callback = PROVIDER_STATE.get('on_call')
        if callback is not None:
            callback()
        outcome = self.outcomes.pop(0) if self.outcomes else llm_response()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def llm_response(prompt_tokens=1000, completion_tokens=500, model=PRIMARY, latency_ms=7, text=RESPONSE_TEXT):
    return LLMResponse(
        text=text, model=model, prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens, latency_ms=latency_ms,
    )


def provider_factory(*, model, company=None):
    provider = PROVIDER_STATE.get('provider')
    if provider is None:
        provider = ScriptedProvider(model=model, outcomes=[llm_response()])
        PROVIDER_STATE['provider'] = provider
    return provider


def parse_handler(context):
    HANDLER_STATE.setdefault('calls', []).append(context)
    if HANDLER_STATE.get('fail_remaining', 0) > 0:
        HANDLER_STATE['fail_remaining'] -= 1
        raise RuntimeError('сбой handler (фикстура)')
    callback = HANDLER_STATE.get('callback')
    if callback is not None:
        HANDLER_STATE['callback_result'] = callback(context)
    advance = HANDLER_STATE.get('advance_seconds', 0)
    if advance:
        CLOCK['now'] = CLOCK['now'] + timedelta(seconds=advance)
    return {'sections': 3, 'inputs_seen': sorted(context.get('inputs', {}).keys())}


@override_settings(**FAST)
class CoordinatorTestBase(TransactionTestCase):
    def setUp(self):
        HANDLER_STATE.clear()
        HANDLER_STATE['calls'] = []
        HANDLER_STATE['fail_remaining'] = 0
        HANDLER_STATE['advance_seconds'] = 0
        PROVIDER_STATE.clear()
        self.provider = ScriptedProvider(model=PRIMARY, outcomes=[llm_response()])
        PROVIDER_STATE['provider'] = self.provider
        CLOCK['now'] = timezone.now()
        register_handler(HANDLED_ACTION, parse_handler)
        self.position = db_helpers.make_position()
        self.skill = self._skill()
        self.grant = db_helpers.make_active_grant(self.position, self.skill)
        self.document, self.version, self.user = db_helpers.make_document_fixture()
        self.issue = db_helpers.make_issue(self.document, self.version, self.user)

    def tearDown(self):
        unregister_handler(HANDLED_ACTION)

    def _skill(self, **overrides):
        data = dict(inputs=['document_id', 'issue_id'])
        data.update(overrides)
        return db_helpers.make_approved_skill(**data)

    def _enqueue(self, *, enqueue=False, position=None, skill=None, **extra):
        return enqueue_review_task(
            position=position or self.position, skill=skill or self.skill,
            document=self.document, version=self.version, issue=self.issue,
            enqueue=enqueue, **extra,
        )

    def _clock(self):
        return CLOCK['now']


class FullSuccessTests(CoordinatorTestBase):
    def test_full_success_deterministic_then_llm_eager_with_trace(self):
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(task.attempts, 1)
        self.assertFalse(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        self.assertEqual(run.correlation_id, run.correlation_id.strip())
        self.assertEqual(len(run.correlation_id), 36)
        self.assertEqual(run.attempts, 1)
        self.assertFalse(run.manual_review_required)
        self.assertEqual(run.cost_spent, Decimal('2.0000'))
        self.assertEqual(run.prompt_tokens, 1000)
        self.assertEqual(run.completion_tokens, 500)
        self.assertEqual(SkillRun.objects.count(), 1)
        steps = list(SkillRunStep.objects.filter(run=run).order_by('order', 'step_id'))
        self.assertEqual([s.step_id for s in steps], ['s1', 's2'])
        s1, s2 = steps
        # Детерминированный шаг
        self.assertEqual(s1.kind, 'deterministic')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s1.attempts, 1)
        self.assertEqual(s1.output, {'sections': 3, 'inputs_seen': ['document_id', 'issue_id']})
        self.assertEqual(len(HANDLER_STATE['calls']), 1)
        # Контекст собран только из выдачи и разрешённых входов
        ctx = HANDLER_STATE['calls'][0]
        self.assertEqual(ctx['inputs'], {'document_id': self.document.pk, 'issue_id': self.issue.pk})
        self.assertEqual(ctx['skill'], {'code': 'TEST-SKILL-01', 'version': 1})
        self.assertEqual(ctx['position_code'], self.position.code)
        self.assertEqual(ctx['model'], PRIMARY)
        self.assertEqual(ctx['correlation_id'], run.correlation_id)
        self.assertEqual(ctx['step']['step_id'], 's1')
        # Модельный шаг: трасса
        self.assertEqual(s2.kind, 'llm')
        self.assertEqual(s2.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(s2.model, PRIMARY)
        self.assertEqual(s2.provider, 'fake')
        self.assertEqual(s2.prompt_tokens, 1000)
        self.assertEqual(s2.completion_tokens, 500)
        self.assertEqual(s2.cost_est, Decimal('2.0000'))
        self.assertEqual(s2.cost_status, 'priced')
        self.assertEqual(s2.latency_ms, 7)
        self.assertEqual(s2.correlation_id, run.correlation_id)
        self.assertEqual(s2.stop_reason, '')
        self.assertEqual(s2.error, '')
        log = s2.llm_call
        self.assertIsNotNone(log)
        self.assertEqual(log.purpose, LLMCallLog.Purpose.SKILL_STEP)
        self.assertEqual(log.correlation_id, run.correlation_id)
        self.assertEqual(log.prompt_version, 'TEST-SKILL-01/s2-v1')
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.cost_est, Decimal('2.0000'))
        self.assertEqual(log.cost_status, 'priced')
        self.assertEqual(log.provider, 'fake')
        self.assertEqual(log.model, PRIMARY)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(self.provider.calls[0]['model'], PRIMARY)
        messages = self.provider.calls[0]['messages']
        self.assertIn('TEST-SKILL-01', messages[0]['content'])
        payload = json.loads(messages[1]['content'])
        self.assertEqual(payload['inputs'], {'document_id': self.document.pk, 'issue_id': self.issue.pk})
        self.assertEqual(payload['previous_outputs']['s1']['sections'], 3)
        # Сырой ответ модели не хранится: только хэш и длина
        self.assertEqual(
            s2.output,
            {'sha256': hashlib.sha256(RESPONSE_TEXT.encode('utf-8')).hexdigest(), 'length': len(RESPONSE_TEXT)},
        )
        self.assertNotIn(RESPONSE_TEXT, json.dumps(run.artifact, ensure_ascii=False))
        self.assertEqual(run.artifact['contract'], 'skill_run.v1')
        self.assertEqual(run.artifact['skill'], 'TEST-SKILL-01@v1')
        self.assertEqual(run.artifact['task_id'], task.pk)
        self.assertEqual(run.artifact['correlation_id'], run.correlation_id)
        self.assertEqual(len(run.artifact['steps']), 2)
        self.assertEqual(run.artifact['totals']['cost_spent'], '2.0000')
        # Issue/Document не изменены (И1)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, 'NEW')
        self.assertEqual(Issue.objects.get(pk=self.issue.pk).status, 'NEW')

    def test_idempotent_reprocessing_done_run_does_not_duplicate(self):
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        run = SkillRun.objects.get(task=task)
        again = process_skill_run(run.pk)
        self.assertEqual(again.status, SkillRunStatus.DONE)
        self.assertIsNone(coordinator_executor(task))
        self.assertEqual(len(HANDLER_STATE['calls']), 1)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(SkillRun.objects.count(), 1)
        self.assertEqual(SkillRunStep.objects.filter(run=run).count(), 2)
        run.refresh_from_db()
        self.assertEqual(run.attempts, 1)
        self.assertEqual(LLMCallLog.objects.filter(correlation_id=run.correlation_id).count(), 1)

    def test_double_start_same_attempt_does_not_duplicate_steps(self):
        task = self._enqueue(enqueue=False)
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=60)
        self.assertEqual(claimed.status, ReviewTaskStatus.RUNNING)
        self.assertIsNone(coordinator_executor(claimed))
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        # Повторный вызов в той же попытке и повторный захват завершённого прогона
        self.assertIsNone(coordinator_executor(claimed))
        self.assertEqual(process_skill_run(run.pk).status, SkillRunStatus.DONE)
        self.assertEqual(len(HANDLER_STATE['calls']), 1)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(SkillRunStep.objects.filter(run=run, status='done').count(), 2)
        run.refresh_from_db()
        self.assertEqual(run.attempts, 1)
        # Задачу завершает S-14 (finish_success владельца попытки)
        done = finish_success(task.pk, worker_id=claimed.worker_id, attempt=claimed.attempts)
        self.assertEqual(done.status, ReviewTaskStatus.DONE)

    def test_reentrant_double_start_while_running_is_noop(self):
        def nested(context):
            return process_skill_run(context['run_id'], worker_id='intruder-worker')

        HANDLER_STATE['callback'] = nested
        task = self._enqueue(enqueue=False)
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=60)
        self.assertIsNone(coordinator_executor(claimed))
        self.assertIsNone(HANDLER_STATE['callback_result'])
        self.assertEqual(len(HANDLER_STATE['calls']), 1)
        self.assertEqual(len(self.provider.calls), 1)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        self.assertEqual(run.attempts, 1)
        self.assertEqual(run.steps.get(step_id='s2').attempts, 1)

    def test_celery_eager_task_runs_coordinator(self):
        task = self._enqueue(enqueue=False)
        run_review_task.delay(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        # Повторный запуск Celery-задачи прогона идемпотентен
        run_skill_run.delay(run.pk)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(len(HANDLER_STATE['calls']), 1)


class ContextAndDenyTests(CoordinatorTestBase):
    def test_context_contains_only_declared_inputs(self):
        skill = db_helpers.make_approved_skill(
            code='TEST-SKILL-NARROW', inputs=['document_id'],
        )
        grant = db_helpers.make_active_grant(self.position, skill)
        self.assertTrue(grant.status == 'active')
        task = self._enqueue(enqueue=False, skill=skill)
        run = _get_or_create_run(task)
        ctx = build_step_context(run, 's1')
        self.assertEqual(ctx['inputs'], {'document_id': self.document.pk})
        self.assertNotIn('issue_id', ctx['inputs'])
        self.assertNotIn('task_id', ctx['inputs'])
        self.assertEqual(ctx['step']['prompt_ref'], '')
        self.assertEqual(ctx['step']['description'], '')

    def test_no_inputs_declared_means_empty_context(self):
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-NOINPUTS')
        db_helpers.make_active_grant(self.position, skill)
        task = self._enqueue(enqueue=False, skill=skill)
        run = _get_or_create_run(task)
        ctx = build_step_context(run, 's1')
        self.assertEqual(ctx['inputs'], {})

    def test_unknown_step_is_denied(self):
        task = self._enqueue(enqueue=False)
        run = _get_or_create_run(task)
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, 'step_not_in_skill')
        self.assertEqual(cm.exception.code, 'unknown_step')
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, '')
        self.assertEqual(cm.exception.code, 'step_missing')

    def test_step_from_other_skill_denied(self):
        other = db_helpers.make_approved_skill(
            code='TEST-SKILL-OTHER',
            steps=[{'step_id': 'hack', 'kind': 'deterministic', 'action': HANDLED_ACTION}],
        )
        task = self._enqueue(enqueue=False)
        run = _get_or_create_run(task)
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, 'hack')
        self.assertEqual(cm.exception.code, 'unknown_step')
        SkillRun.objects.filter(pk=run.pk).update(skill_id=other.pk)
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, 'hack')
        self.assertEqual(cm.exception.code, 'grant_skill_mismatch')

    def test_revoked_grant_denies_context(self):
        task = self._enqueue(enqueue=False)
        run = _get_or_create_run(task)
        registry.revoke_grant(self.grant, by='Тестовый руководитель (фикстура)', reason='фикстура')
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, 's1')
        self.assertEqual(cm.exception.code, 'grant_not_active')

    def test_retired_skill_denies_context(self):
        task = self._enqueue(enqueue=False)
        run = _get_or_create_run(task)
        # Версия выведена (approved → retired) без отзыва выдачи: отказ по статусу скилла.
        from institute.domain.models import Skill

        skill = Skill.objects.get(pk=self.skill.pk)
        skill.status = 'retired'
        skill.save()
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, 's1')
        self.assertEqual(cm.exception.code, 'skill_not_approved')

    def test_step_tool_not_granted_denied_in_context(self):
        task = self._enqueue(enqueue=False)
        run = _get_or_create_run(task)
        # У должности отобрали инструмент шага s2 (mcp-norms.search)
        registry.update_position(self.position, tools=['mcp-sod.read'])
        with self.assertRaises(CoordinatorDenied) as cm:
            build_step_context(run, 's2')
        self.assertEqual(cm.exception.code, 'tool_not_granted')
        # Детерминированный шаг s1 без инструментов остаётся доступен
        self.assertEqual(build_step_context(run, 's1')['step']['step_id'], 's1')

    def test_grant_revoked_between_steps_stops_run_manual(self):
        def revoke(context):
            registry.revoke_grant(self.grant, by='Тестовый руководитель (фикстура)', reason='фикстура')

        HANDLER_STATE['callback'] = revoke
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'invariant_violation')
        self.assertIn('I6', run.last_error)
        s1 = run.steps.get(step_id='s1')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def test_unapproved_draft_skill_denied_before_run(self):
        draft = db_helpers.make_skill(code='TEST-SKILL-DRAFT')
        task = ReviewTask.objects.create(
            position=self.position, issue=self.issue, document=self.document,
            version=self.version, skill=draft, status=ReviewTaskStatus.RUNNING,
            attempts=1, max_attempts=3, cost_limit=self.position.task_cost_limit,
            time_limit_seconds=self.position.task_time_limit_seconds,
        )
        with self.assertRaises(NonRetryableReviewError):
            coordinator_executor(task)
        self.assertEqual(SkillRun.objects.count(), 0)
        self.assertEqual(self.provider.calls, [])

    def test_pending_grant_denied_before_run_and_by_s14(self):
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-PENDING')
        db_helpers.make_grant(self.position, skill)  # pending, не аттестована
        with self.assertRaises(invariants.InvariantViolation):
            self._enqueue(enqueue=False, skill=skill)
        task = ReviewTask.objects.create(
            position=self.position, issue=self.issue, document=self.document,
            version=self.version, skill=skill, status=ReviewTaskStatus.RUNNING,
            attempts=1, max_attempts=3, cost_limit=self.position.task_cost_limit,
            time_limit_seconds=self.position.task_time_limit_seconds,
        )
        with self.assertRaises(NonRetryableReviewError):
            coordinator_executor(task)
        self.assertEqual(SkillRun.objects.count(), 0)

    def test_unknown_deterministic_action_is_denied_without_retry(self):
        skill = db_helpers.make_approved_skill(
            code='TEST-SKILL-UNKNOWN-ACTION',
            steps=[{'step_id': 's1', 'kind': 'deterministic', 'action': 'not_registered_action'}],
        )
        db_helpers.make_active_grant(self.position, skill)
        task = self._enqueue(enqueue=True, skill=skill)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'handler_not_found')
        step = run.steps.get(step_id='s1')
        self.assertEqual(step.status, SkillRunStepStatus.FAILED)
        self.assertEqual(step.attempts, 1)
        self.assertEqual(step.stop_reason, 'handler_not_found')
        self.assertEqual(self.provider.calls, [])


class RetryAndFailureTests(CoordinatorTestBase):
    def test_handler_failure_retried_then_success(self):
        HANDLER_STATE['fail_remaining'] = 1
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.DONE)
        self.assertEqual(len(HANDLER_STATE['calls']), 2)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.DONE)
        s1 = run.steps.get(step_id='s1')
        self.assertEqual(s1.attempts, 2)
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s1.error, '')
        self.assertEqual(len(self.provider.calls), 1)

    def test_handler_failure_exhausted_stops_manual(self):
        HANDLER_STATE['fail_remaining'] = 99
        with self.settings(INSTITUTE_COORDINATOR_STEP_MAX_ATTEMPTS=2):
            task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'handler_error')
        self.assertIn('сбой handler', run.last_error)
        self.assertEqual(len(HANDLER_STATE['calls']), 2)
        s1 = run.steps.get(step_id='s1')
        self.assertEqual(s1.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s1.attempts, 2)
        self.assertEqual(s1.stop_reason, 'handler_error')
        self.assertEqual(run.steps.get(step_id='s2').status, SkillRunStepStatus.CANCELED)
        self.assertEqual(self.provider.calls, [])

    def test_provider_error_stops_manual_without_second_paid_call(self):
        # At-most-once: вызов уже ушёл провайдеру → сбой не ретраится автоматически.
        self.provider.outcomes = [
            RuntimeError('временный сбой провайдера (фикстура)'), llm_response(100, 50),
        ]
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        self.assertEqual(task.attempts, 1)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'provider_error')
        self.assertEqual(run.attempts, 1)
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.attempts, 1)
        self.assertEqual(s2.stop_reason, 'provider_error')
        self.assertIn('временный сбой провайдера', s2.error)
        self.assertIsNotNone(s2.llm_invocation_started_at)
        self.assertEqual(len(self.provider.calls), 1)
        logs = list(LLMCallLog.objects.filter(correlation_id=run.correlation_id))
        self.assertEqual([log.status for log in logs], ['error'])
        self.assertEqual(s2.llm_call_id, logs[0].pk)
        self.assertEqual(run.prompt_tokens, 0)
        self.assertEqual(run.cost_spent, Decimal('0'))

    def test_handler_returning_non_json_is_denied(self):
        def bad_handler(context):
            return {'bad': object()}

        register_handler('bad_json_action', bad_handler)
        try:
            skill = db_helpers.make_approved_skill(
                code='TEST-SKILL-BADJSON',
                steps=[{'step_id': 's1', 'kind': 'deterministic', 'action': 'bad_json_action'}],
            )
            db_helpers.make_active_grant(self.position, skill)
            task = self._enqueue(enqueue=True, skill=skill)
        finally:
            unregister_handler('bad_json_action')
        task.refresh_from_db()
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertEqual(run.failure_reason, 'handler_invalid_output')
        self.assertEqual(run.steps.get(step_id='s1').attempts, 1)
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)


class CostAndLimitTests(CoordinatorTestBase):
    def test_run_cost_limit_exceeded_stops_without_fallback(self):
        position = db_helpers.make_position(code='TEST-POS-LIMIT', task_cost_limit=Decimal('1.00'))
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-LIMIT')
        db_helpers.make_active_grant(position, skill)
        task = self._enqueue(enqueue=True, position=position, skill=skill)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'cost_limit_exceeded')
        self.assertEqual(run.cost_limit, Decimal('1.00'))
        self.assertEqual(run.cost_spent, Decimal('2.0000'))
        s1 = run.steps.get(step_id='s1')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.cost_est, Decimal('2.0000'))
        # Один вызов назначенной модели; подмены/повтора дешёвой моделью нет
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(self.provider.calls[0]['model'], PRIMARY)
        self.assertEqual(LLMCallLog.objects.count(), 1)

    def test_unknown_cost_with_limit_stops_manual(self):
        with self.settings(AI_LLM_PRICE_TABLE={}):
            task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'cost_unknown')
        self.assertTrue(run.cost_unknown)
        self.assertEqual(run.cost_spent, Decimal('0'))
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.DONE)
        self.assertIsNone(s2.cost_est)
        self.assertEqual(s2.cost_status, 'unknown')
        self.assertEqual(len(self.provider.calls), 1)

    def test_llm_journal_limit_violation_stops_run_manual(self):
        with self.settings(AI_LLM_MAX_CALL_COST_USD='1.00'):
            task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertEqual(run.failure_reason, 'cost_call')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.stop_reason, 'cost_call')
        self.assertEqual(s2.llm_call.status, LLMCallLog.Status.STOPPED)
        self.assertEqual(s2.llm_call.stop_reason, 'cost_call')
        self.assertEqual(s2.llm_call.cost_est, Decimal('2.0000'))
        self.assertEqual(s2.attempts, 1)  # лимит не повторяется
        self.assertEqual(len(self.provider.calls), 1)

    def test_run_time_limit_exceeded_stops_manual(self):
        position = db_helpers.make_position(code='TEST-POS-TIMELIMIT', task_time_limit_seconds=5)
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-TIMELIMIT')
        db_helpers.make_active_grant(position, skill)
        task = self._enqueue(enqueue=False, position=position, skill=skill)
        run = _get_or_create_run(task)
        self.assertEqual(run.time_limit_seconds, 5)
        HANDLER_STATE['advance_seconds'] = 10
        result = process_skill_run(run.pk, now_fn=self._clock)
        self.assertEqual(result.status, SkillRunStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, 'time_limit_exceeded')
        self.assertEqual(result.steps.get(step_id='s1').status, SkillRunStepStatus.DONE)
        self.assertEqual(result.steps.get(step_id='s2').status, SkillRunStepStatus.CANCELED)
        self.assertEqual(self.provider.calls, [])

    def test_step_timeout_stops_manual(self):
        with self.settings(INSTITUTE_COORDINATOR_STEP_TIMEOUT_SECONDS=5):
            task = self._enqueue(enqueue=False)
            run = _get_or_create_run(task)
            HANDLER_STATE['advance_seconds'] = 6
            result = process_skill_run(run.pk, now_fn=self._clock)
        self.assertEqual(result.status, SkillRunStatus.FAILED)
        self.assertTrue(result.manual_review_required)
        self.assertEqual(result.failure_reason, 'step_timeout')
        s1 = result.steps.get(step_id='s1')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s1.latency_ms, 6000)
        self.assertEqual(result.steps.get(step_id='s2').status, SkillRunStepStatus.CANCELED)
        self.assertEqual(self.provider.calls, [])

    def test_provider_model_mismatch_before_call_no_fallback(self):
        PROVIDER_STATE['provider'] = ScriptedProvider(model=FALLBACK, outcomes=[llm_response(model=FALLBACK)])
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'model_mismatch')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.attempts, 1)
        self.assertIn(FALLBACK, s2.error)
        self.assertEqual(PROVIDER_STATE['provider'].calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def test_response_from_other_model_stops_manual(self):
        self.provider.outcomes = [llm_response(model='cheap-other-model')]
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'model_mismatch')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.stop_reason, 'model_mismatch')
        self.assertEqual(len(self.provider.calls), 1)
        log = LLMCallLog.objects.get(correlation_id=run.correlation_id)
        self.assertEqual(log.model, 'cheap-other-model')
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(run.cost_unknown, True)  # тариф другой модели неизвестен
        self.assertEqual(s2.attempts, 1)

    def test_response_without_model_is_mismatch_not_success(self):
        self.provider.outcomes = [llm_response(model='')]
        task = self._enqueue(enqueue=True)
        task.refresh_from_db()
        self.assertEqual(task.status, ReviewTaskStatus.FAILED)
        self.assertTrue(task.manual_review_required)
        run = SkillRun.objects.get(task=task)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'model_mismatch')
        s2 = run.steps.get(step_id='s2')
        self.assertEqual(s2.status, SkillRunStepStatus.FAILED)
        self.assertEqual(s2.stop_reason, 'model_mismatch')
        self.assertIn('без указания модели', s2.error)
        self.assertEqual(len(self.provider.calls), 1)
        self.assertEqual(LLMCallLog.objects.get(correlation_id=run.correlation_id).model, 'unknown')


class CancellationTests(CoordinatorTestBase):
    def test_cancel_review_task_cancels_run_and_steps(self):
        task = self._enqueue(enqueue=False)
        run = _get_or_create_run(task)
        canceled = cancel_review_task(task.pk, reason='стоп (фикстура)', by='Тестовый ГИП (фикстура)')
        self.assertEqual(canceled.status, ReviewTaskStatus.CANCELED)
        run.refresh_from_db()
        self.assertEqual(run.status, SkillRunStatus.CANCELED)
        self.assertEqual(run.failure_reason, 'canceled')
        self.assertIn('стоп (фикстура)', run.last_error)
        self.assertEqual(
            set(SkillRunStep.objects.filter(run=run).values_list('status', flat=True)),
            {SkillRunStepStatus.CANCELED},
        )
        self.assertEqual(process_skill_run(run.pk).status, SkillRunStatus.CANCELED)
        self.assertEqual(HANDLER_STATE['calls'], [])
        self.assertEqual(self.provider.calls, [])

    def test_cancel_during_deterministic_step_is_not_overwritten(self):
        HANDLER_STATE['callback'] = lambda context: cancel_skill_run(context['run_id'], reason='отзыв (фикстура)')
        task = self._enqueue(enqueue=False)
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=60)
        run = _get_or_create_run(claimed)
        result = process_skill_run(run.pk, worker_id='worker-A', lease_expires_at=claimed.lease_expires_at)
        self.assertEqual(result.status, SkillRunStatus.CANCELED)
        self.assertEqual(HANDLER_STATE['callback_result'].status, SkillRunStatus.CANCELED)
        s1 = result.steps.get(step_id='s1')
        self.assertEqual(s1.status, SkillRunStepStatus.CANCELED)
        self.assertEqual(result.steps.get(step_id='s2').status, SkillRunStepStatus.CANCELED)
        self.assertEqual(result.cost_spent, Decimal('0'))
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def test_cancel_during_llm_call_discards_result_but_keeps_journal(self):
        task = self._enqueue(enqueue=False)
        claimed = claim_review_task(task.pk, worker_id='worker-A', lease_seconds=60)
        run = _get_or_create_run(claimed)
        PROVIDER_STATE['on_call'] = lambda: cancel_skill_run(run.pk, reason='отмена во время вызова')
        result = process_skill_run(run.pk, worker_id='worker-A', lease_expires_at=claimed.lease_expires_at)
        self.assertEqual(result.status, SkillRunStatus.CANCELED)
        s1 = result.steps.get(step_id='s1')
        s2 = result.steps.get(step_id='s2')
        self.assertEqual(s1.status, SkillRunStepStatus.DONE)
        self.assertEqual(s2.status, SkillRunStepStatus.CANCELED)
        self.assertEqual(s1.output.get('sections'), 3)
        self.assertEqual(len(self.provider.calls), 1)
        log = LLMCallLog.objects.get(correlation_id=run.correlation_id)
        self.assertEqual(log.status, LLMCallLog.Status.OK)
        self.assertEqual(log.purpose, 'skill_step')
        # Результат отброшен: стоимость не списана прогону, шаг не done
        self.assertEqual(result.cost_spent, Decimal('0'))
        self.assertIsNone(s2.cost_est)
        self.assertIsNone(s2.llm_call_id)


class ExecutorSelectionTests(SimpleTestCase):
    @override_settings(INSTITUTE_REVIEW_EXECUTOR='', INSTITUTE_COORDINATOR_ENABLED=False)
    def test_default_remains_placeholder(self):
        self.assertIs(get_executor(), placeholder_executor)

    @override_settings(INSTITUTE_REVIEW_EXECUTOR='', INSTITUTE_COORDINATOR_ENABLED=True)
    def test_coordinator_selected_by_setting(self):
        self.assertIs(get_executor(), coordinator_executor)

    @override_settings(
        INSTITUTE_REVIEW_EXECUTOR='institute.tests.test_dispatcher_tasks.flaky_executor',
        INSTITUTE_COORDINATOR_ENABLED=True,
    )
    def test_explicit_executor_wins(self):
        self.assertIs(get_executor(), flaky_executor)

    def test_celery_task_names_and_beat_entry(self):
        self.assertEqual(run_skill_run.name, 'institute.run_skill_run')
        self.assertEqual(recover_stale_skill_runs.name, 'institute.recover_stale_skill_runs')
        entry = settings.CELERY_BEAT_SCHEDULE['institute-recover-stale-skill-runs']
        self.assertEqual(entry['task'], 'institute.recover_stale_skill_runs')
        self.assertEqual(entry['schedule'], 300.0)
        self.assertFalse(settings.INSTITUTE_COORDINATOR_ENABLED)

    def test_long_prompt_ref_is_hashed_not_silently_truncated(self):
        from institute.domain.services.coordinator import _prompt_version_for_log

        prefix = 'P' * 60
        first = _prompt_version_for_log(prefix + '-variant-a')
        second = _prompt_version_for_log(prefix + '-variant-b')
        self.assertEqual(len(first), 50)
        self.assertEqual(len(second), 50)
        self.assertNotEqual(first, second)
        self.assertNotEqual(first.split(':')[1], second.split(':')[1])
        self.assertEqual(_prompt_version_for_log('short/ref'), 'short/ref')
        self.assertEqual(_prompt_version_for_log(''), '')
