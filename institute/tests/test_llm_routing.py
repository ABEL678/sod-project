"""S-33: маршрутизация LLM по задаче и классу данных — политика и интеграция.

Часть 1 — чистая политика ``institute.domain.llm_routing`` (без БД).
Часть 2 — БД-интеграция: сборщик/верификатор/координатор реально проходят
маршрут до вызова провайдера; отказ → ручная проверка без вызова и без
записи LLMCallLog «ok»; смена модели без аттестации S-35a блокируется,
успешный EvalRun для новой модели — разрешает; журнал/лимиты не обходятся.
"""

from __future__ import annotations

from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase, override_settings
from ai_checks.domain.models import LLMCallLog
from institute.domain.coordinator_models import SkillRunStatus, SkillRunStepStatus
from institute.domain.llm_routing import (
    AttestationEvidence,
    DataClass,
    Residency,
    RouteDenied,
    RouteRequest,
    build_registry,
    select_route,
)
from institute.domain.models import Finding, SkillStep
from institute.domain.services import dispatcher
from institute.domain.services.collector import collect_evidence
from institute.domain.services.coordinator import _get_or_create_run, process_skill_run
from institute.domain.services.handlers import register_handler, unregister_handler
from institute.domain.services.llm_routing_gate import (
    data_class_for_task,
    route_for_plain_call,
)
from institute.domain.services.pipeline import collect_finding
from institute.domain.services.verifier import VerifierConfig, verify_evidence
from institute.tests import db_helpers, routing_fixtures
from institute.tests.collector_fixtures import (
    CollectorFixtureMixin,
    ScriptedProvider,
    confirmed,
)

EVID_ALL = frozenset({DataClass.GREEN, DataClass.YELLOW, DataClass.RED})


def _ep(provider, model, residency, classes=EVID_ALL, purposes=()):
    return {
        'provider': provider, 'model': model, 'residency': residency,
        'data_classes': [c.value for c in classes],
        **({'purposes': list(purposes)} if purposes else {}),
    }


REG = build_registry([
    _ep('gigachat', 'GigaChat-2', 'rf'),
    _ep('gigachat', 'GigaChat-2-Max', 'rf'),
    _ep('gigachat', 'OnlyGreen', 'rf', {DataClass.GREEN}),
    _ep('local', 'qwen-local', 'local', {DataClass.RED}),
    _ep('foreign_vendor', 'foreign-gpt', 'foreign'),
    _ep('gigachat', 'verify-only', 'rf', purposes=['finding_verifier']),
])


def ev(model, attested=True, reason='not_attested', provider='gigachat'):
    return AttestationEvidence(model=model, attested=attested, ref='evalrun:1' if attested else '',
                               reason=reason, provider=provider)


class PolicyTests(SimpleTestCase):
    def route(self, **kw):
        data = dict(
            purpose='skill_step', data_class='green',
            primary_model='GigaChat-2', provider='gigachat',
            primary_attestation=ev('GigaChat-2'),
        )
        data.update(kw)
        return select_route(RouteRequest(**data), REG)

    def assertDenied(self, code, **kw):
        with self.assertRaises(RouteDenied) as ctx:
            self.route(**kw)
        self.assertEqual(ctx.exception.code, code)
        self.assertTrue(ctx.exception.manual_review)
        return ctx.exception

    def test_allowed_model_selected_by_class(self):
        decision = self.route(data_class='red', primary_model='GigaChat-2',
                              primary_attestation=ev('GigaChat-2'))
        self.assertEqual(decision.model, 'GigaChat-2')
        self.assertEqual(decision.via, 'primary')
        self.assertEqual(decision.data_class, DataClass.RED)
        self.assertEqual(decision.provider, 'gigachat')

    def test_red_allows_local_rf_but_not_foreign(self):
        local = self.route(data_class='red', primary_model='qwen-local', provider='local',
                           primary_attestation=ev('qwen-local', provider='local'))
        self.assertEqual(local.model, 'qwen-local')
        self.assertEqual(local.residency, Residency.LOCAL)
        denied = self.assertDenied(
            'residency_not_allowed', data_class='red', primary_model='foreign-gpt',
            provider='foreign_vendor', primary_attestation=ev('foreign-gpt', provider='foreign_vendor'),
        )
        self.assertIn('residency_not_allowed', ' '.join(denied.reasons))

    def test_foreign_denied_rf_only_even_green(self):
        self.assertDenied(
            'residency_not_allowed', data_class='green', primary_model='foreign-gpt',
            provider='foreign_vendor', primary_attestation=ev('foreign-gpt', provider='foreign_vendor'),
        )

    def test_unknown_class_provider_model_purpose_denied(self):
        self.assertDenied('unknown_data_class', data_class='purple')
        self.assertDenied('provider_not_registered', provider='unknown_provider')
        self.assertDenied('model_not_registered', primary_model='unknown-model')
        self.assertDenied('unknown_purpose', purpose='unknown_task')

    def test_data_class_mismatch_denied(self):
        self.assertDenied('data_class_not_allowed', data_class='red',
                          primary_model='OnlyGreen', primary_attestation=ev('OnlyGreen'))

    def test_purpose_restriction_denied(self):
        self.assertDenied('purpose_not_allowed', purpose='finding_collector',
                          primary_model='verify-only', primary_attestation=ev('verify-only'))

    def test_primary_invalid_fallback_same_class_rf_allowed(self):
        decision = self.route(
            data_class='red', primary_model='unknown-model',
            fallback_model='GigaChat-2-Max', primary_attestation=None,
            fallback_attestation=ev('GigaChat-2-Max'),
        )
        self.assertEqual(decision.via, 'fallback')
        self.assertEqual(decision.model, 'GigaChat-2-Max')
        self.assertEqual(decision.data_class, DataClass.RED)
        self.assertEqual(decision.fallback_reason, 'model_not_registered')

    def test_fallback_foreign_or_other_class_denied(self):
        exc = self.assertDenied(
            'fallback_rejected', data_class='red', primary_model='unknown-model',
            fallback_model='foreign-gpt', primary_attestation=None,
            fallback_attestation=ev('foreign-gpt', provider='foreign_vendor'),
            provider='gigachat',
        )
        self.assertIn('primary:model_not_registered', exc.reasons)
        self.assertIn('fallback:provider_model_mismatch', exc.reasons)
        self.assertDenied('fallback_rejected', data_class='red', primary_model='unknown-model',
                          fallback_model='OnlyGreen', fallback_attestation=ev('OnlyGreen'))

    def test_no_fallback_to_same_model_or_missing_fallback(self):
        self.assertDenied('model_not_registered', primary_model='unknown-model', fallback_model='')
        self.assertDenied('model_not_registered', primary_model='unknown-model',
                          fallback_model='unknown-model')

    def test_class_downgrade_attempt_denied(self):
        self.assertDenied('data_class_downgrade', data_class='red', requested_data_class='green')
        self.assertDenied('data_class_downgrade', data_class='yellow', requested_data_class='green')
        self.assertDenied('unknown_data_class', data_class='red', requested_data_class='nope')
        # равный/более высокий запрос не является понижением
        decision = self.route(data_class='yellow', requested_data_class='yellow')
        self.assertEqual(decision.data_class, DataClass.YELLOW)

    def test_missing_or_failed_attestation_denied(self):
        self.assertDenied('not_attested', primary_attestation=None)
        self.assertDenied('no_eval_run', primary_attestation=ev('GigaChat-2', attested=False,
                                                                 reason='no_eval_run'))
        self.assertDenied('attestation_model_mismatch',
                          primary_attestation=ev('GigaChat-2-Max'))
        self.assertDenied('attestation_provider_mismatch',
                          primary_attestation=ev('GigaChat-2', provider='local'))
        unbound = AttestationEvidence(model='GigaChat-2', attested=True, ref='evalrun:1',
                                      provider='gigachat', provider_bound=False)
        self.assertDenied('attestation_provider_unbound', primary_attestation=unbound)

    def test_fallback_requires_own_attestation(self):
        # primary без аттестации, fallback тоже — отказ, тихого выбора нет
        self.assertDenied('fallback_rejected', primary_attestation=None,
                          primary_model='GigaChat-2', fallback_model='GigaChat-2-Max',
                          fallback_attestation=None)

    def test_registry_rejects_invalid_and_duplicate_entries(self):
        bad = build_registry([
            _ep('gigachat', 'GigaChat-2', 'rf'),
            _ep('gigachat', 'GigaChat-2', 'rf'),  # дубль
            {'provider': 'x', 'model': 'm', 'residency': 'mars', 'data_classes': ['green']},
            {'provider': 'x', 'model': 'm2', 'residency': 'rf', 'data_classes': ['purple']},
            {'provider': 'x', 'model': 'm3', 'residency': 'rf', 'data_classes': ['green'],
             'purposes': ['unknown_purpose']},
        ])
        self.assertEqual(bad.endpoints, ())
        self.assertTrue(any('duplicate' in r for r in bad.rejected))
        with self.assertRaises(RouteDenied):
            select_route(RouteRequest(purpose='skill_step', data_class='green',
                                      primary_model='GigaChat-2', provider='gigachat',
                                      primary_attestation=ev('GigaChat-2')), bad)

    def test_registry_absent_provider_denies(self):
        empty = build_registry([])
        with self.assertRaises(RouteDenied) as ctx:
            select_route(RouteRequest(purpose='skill_step', data_class='green',
                                      primary_model='GigaChat-2', provider='gigachat'), empty)
        self.assertEqual(ctx.exception.code, 'provider_not_registered')

    def test_plain_call_hook_requires_registered_rf_model(self):
        with override_settings(AI_LLM_ROUTING_REGISTRY=routing_fixtures.routing_registry(),
                               INSTITUTE_LLM_DEFAULT_DATA_CLASS='red'):
            decision = route_for_plain_call(
                purpose='rag_answer', primary_model='test-model-primary',
                fallback_model='test-model-fallback',
            )
            self.assertEqual(decision.model, 'test-model-primary')
            with self.assertRaises(RouteDenied):
                route_for_plain_call(purpose='rag_answer', primary_model='unknown-model')


class DataClassMappingTests(SimpleTestCase):
    def test_gip_level_mapping_and_conservative_default(self):
        for level in ('green', 'yellow', 'red'):
            self.assertEqual(DataClass.from_gip_level(level).value, level)
            self.assertEqual(DataClass.from_gip_level(SimpleNamespace(value=level)).value, level)
        self.assertIsNone(DataClass.from_gip_level(None))
        self.assertIsNone(DataClass.from_gip_level('purple'))

    @override_settings(INSTITUTE_LLM_DEFAULT_DATA_CLASS='red')
    def test_project_without_level_defaults_to_red(self):
        task = SimpleNamespace(document_id=1, document=SimpleNamespace(
            project=SimpleNamespace(data_security_level=None)))
        self.assertEqual(data_class_for_task(task), 'red')

    @override_settings(INSTITUTE_LLM_DEFAULT_DATA_CLASS='red')
    def test_project_level_maps_one_to_one(self):
        task = SimpleNamespace(document_id=1, document=SimpleNamespace(
            project=SimpleNamespace(data_security_level='green')))
        self.assertEqual(data_class_for_task(task), DataClass.GREEN)


class CollectorRoutingIntegrationTests(CollectorFixtureMixin, TransactionTestCase):
    """Сборщик: routed-модель, fallback того же класса, отказы до провайдера."""

    def _task_for(self, position, skill):
        return dispatcher.enqueue_review_task(
            position=position, skill=skill, document=self.document,
            version=self.version, issue=self.issue, enqueue=False,
        )

    def test_primary_unregistered_falls_back_to_attested_rf_same_class(self):
        position = db_helpers.make_position(
            code='TEST-POS-FB-01', primary_model='unregistered-model',
            fallback_model='test-model-fallback',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-FB-01')
        db_helpers.make_active_grant(position, skill)
        task = self._task_for(position, skill)
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-fallback')
        result = collect_evidence(task, llm_provider=provider, cache_write=False)
        self.assertEqual(provider.calls[0]['model'], 'test-model-fallback')
        self.assertEqual(result.model, 'test-model-fallback')
        self.assertEqual(result.status, 'confirmed')
        log = LLMCallLog.objects.get(correlation_id=result.correlation_id)
        self.assertEqual(log.model, 'test-model-fallback')
        self.assertEqual(log.purpose, LLMCallLog.Purpose.FINDING_COLLECTOR)
        self.assertEqual(log.status, LLMCallLog.Status.OK)

    def test_denied_route_no_provider_call_no_journal_no_finding(self):
        position = db_helpers.make_position(
            code='TEST-POS-DENY-01', primary_model='unregistered-model',
            fallback_model='',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-DENY-01')
        db_helpers.make_active_grant(position, skill)
        task = self._task_for(position, skill)
        provider = ScriptedProvider([confirmed(self.quote)])
        with self.assertRaises(RouteDenied) as ctx:
            collect_evidence(task, llm_provider=provider, cache_write=False)
        self.assertEqual(ctx.exception.code, 'model_not_registered')
        self.assertEqual(provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)
        provider2 = ScriptedProvider([confirmed(self.quote)])
        with self.assertRaises(dispatcher.ManualReviewRequired):
            collect_finding(task, collector_provider=provider2)
        self.assertEqual(provider2.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)
        self.assertEqual(Finding.objects.filter(task=task).count(), 0)

    def test_missing_attestation_blocks_before_provider(self):
        from institute.domain.eval_models import EvalRun

        EvalRun.objects.filter(skill=self.skill).delete()
        provider = ScriptedProvider([confirmed(self.quote)])
        with self.assertRaises(RouteDenied) as ctx:
            collect_evidence(self.task, llm_provider=provider, cache_write=False)
        self.assertIn('primary:no_eval_run', ctx.exception.reasons)
        self.assertIn('fallback:no_eval_run', ctx.exception.reasons)
        self.assertEqual(provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def test_model_change_blocked_until_new_model_attested(self):
        from institute.domain.services import registry

        position = db_helpers.make_position(
            code='TEST-POS-CHG-01', primary_model='test-model-primary', fallback_model='',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-CHG-01')
        db_helpers.make_active_grant(position, skill)
        task = self._task_for(position, skill)
        registry.update_position(position, primary_model='test-model-primary-v2')
        provider = ScriptedProvider([confirmed(self.quote)], model='test-model-primary-v2')
        with self.assertRaises(RouteDenied) as ctx:
            collect_evidence(task, llm_provider=provider, cache_write=False)
        self.assertEqual(ctx.exception.code, 'no_eval_run')
        self.assertEqual(provider.calls, [])
        routing_fixtures.attest_model(skill, 'test-model-primary-v2')
        result = collect_evidence(task, llm_provider=provider, cache_write=False)
        self.assertEqual(result.model, 'test-model-primary-v2')
        self.assertEqual(provider.calls[0]['model'], 'test-model-primary-v2')
        self.assertEqual(LLMCallLog.objects.get(correlation_id=result.correlation_id).model,
                         'test-model-primary-v2')

    def test_grant_attestation_ref_required(self):
        from institute.domain.services.llm_routing_gate import (
            attestation_evidence,
            load_registry,
        )

        grant = SimpleNamespace(status='active', attestation_ref='', eval_ref=self.skill.eval_ref)
        evidence = attestation_evidence(
            self.skill, grant, model='test-model-primary', provider='gigachat',
            registry=load_registry(),
        )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'grant_attestation_missing')

    def test_inactive_grant_and_eval_ref_mismatch_denied(self):
        from institute.domain.services.llm_routing_gate import (
            attestation_evidence,
            load_registry,
        )

        registry_obj = load_registry()
        pending = SimpleNamespace(status='pending', attestation_ref='att://1',
                                  eval_ref=self.skill.eval_ref)
        evidence = attestation_evidence(
            self.skill, pending, model='test-model-primary', provider='gigachat',
            registry=registry_obj,
        )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'grant_not_active')
        mismatch = SimpleNamespace(status='active', attestation_ref='att://1',
                                   eval_ref='eval-other.v1')
        evidence = attestation_evidence(
            self.skill, mismatch, model='test-model-primary', provider='gigachat',
            registry=registry_obj,
        )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'grant_eval_ref_mismatch')


class VerifierRoutingIntegrationTests(CollectorFixtureMixin, TransactionTestCase):
    """Верификатор: routed-модель и отказ до провайдера."""

    def _config(self, model, *, fallback=''):
        position = db_helpers.make_position(
            code='TEST-VER-POS-R', primary_model=model, fallback_model=fallback,
        )
        skill = db_helpers.make_approved_skill(
            code='TEST-VERIFY-R', steps=[{
                'step_id': 'verify', 'kind': 'llm',
                'prompt_ref': 'TEST-VERIFY-R/verify-v1', 'tools': [],
                'requires_citations': True,
            }],
        )
        db_helpers.make_active_grant(position, skill)
        step = SkillStep.objects.get(skill=skill, step_id='verify')
        return VerifierConfig(position=position, skill=skill, step=step, model=model)

    def test_verify_evidence_uses_fallback_model(self):
        config = self._config('unregistered-verify-model', fallback='test-model-verify')
        provider = ScriptedProvider(
            [confirmed(self.quote)], name='scripted', model='test-model-verify',
        )
        result = verify_evidence(
            self.task, (self._fragment(),), None, config=config, llm_provider=provider,
        )
        self.assertEqual(result.model, 'test-model-verify')
        self.assertEqual(provider.calls[0]['model'], 'test-model-verify')
        log = LLMCallLog.objects.get(correlation_id=f'review-{self.task.pk}-verifier')
        self.assertEqual(log.purpose, LLMCallLog.Purpose.FINDING_VERIFIER)
        self.assertEqual(log.model, 'test-model-verify')

    def test_verify_evidence_denied_without_provider_call(self):
        config = self._config('unregistered-verify-model')
        provider = ScriptedProvider([confirmed(self.quote)])
        with self.assertRaises(RouteDenied) as ctx:
            verify_evidence(
                self.task, (self._fragment(),), None, config=config, llm_provider=provider,
            )
        self.assertEqual(ctx.exception.code, 'model_not_registered')
        self.assertEqual(provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def _fragment(self):
        from institute.domain.services.evidence import SourceFragment

        return SourceFragment(
            index=1, source_type='project', chunk_id=1,
            text=self.chunk_text, document_title='Документ — фикстура',
            norm_document='Документ — фикстура', norm_clause='W1SEC',
            norm_revision='v1', section='W1SEC', page_from=3, page_to=4,
            ocr_confidence=None, score=1.0,
        )


PROVIDER_STATE: dict = {}


def provider_factory(*, model, company=None):
    return PROVIDER_STATE['provider']


def _coordinator_handler(context):
    return {'ok': True}


COORD_FAST = dict(
    INSTITUTE_COORDINATOR_ENABLED=True,
    INSTITUTE_LLM_PROVIDER_FACTORY='institute.tests.test_llm_routing.provider_factory',
    AI_LLM_MAX_CALL_COST_USD=0,
    AI_LLM_MAX_COMPANY_DAILY_COST_USD=0,
    AI_LLM_MAX_CALL_DURATION_SECONDS=0,
    AI_LLM_MAX_COMPANY_DAILY_DURATION_SECONDS=0,
    AI_LLM_ROUTING_REGISTRY=routing_fixtures.routing_registry(),
    INSTITUTE_EVAL_CATALOG_DIR=routing_fixtures.ensure_catalog(),
    # цена известна (иначе при лимите стоимости Position прогон встанет cost_unknown)
    AI_LLM_PRICE_TABLE={
        'scripted/test-model-primary': {'input_per_1k': '1.00', 'output_per_1k': '2.00'},
        'scripted/test-model-fallback': {'input_per_1k': '1.00', 'output_per_1k': '2.00'},
        'scripted/test-model-primary-v2': {'input_per_1k': '1.00', 'output_per_1k': '2.00'},
    },
)


@override_settings(**COORD_FAST)
class CoordinatorRoutingIntegrationTests(TransactionTestCase):
    def setUp(self):
        PROVIDER_STATE.clear()
        register_handler('parse_section_index', _coordinator_handler)
        self.addCleanup(unregister_handler, 'parse_section_index')
        self.document, self.version, self.user = db_helpers.make_document_fixture()
        self.issue = db_helpers.make_issue(self.document, self.version, self.user)

    def _run(self, position, skill):
        task = dispatcher.enqueue_review_task(
            position=position, skill=skill, document=self.document,
            version=self.version, issue=self.issue, enqueue=False,
        )
        run = _get_or_create_run(task)
        return process_skill_run(run.pk)

    def test_coordinator_routes_fallback_model_and_logs(self):
        position = db_helpers.make_position(
            code='TEST-POS-COORD-FB', primary_model='unregistered-model',
            fallback_model='test-model-fallback',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-COORD-FB')
        db_helpers.make_active_grant(position, skill)
        provider = ScriptedProvider([{'ok': True}], model='test-model-fallback')
        PROVIDER_STATE['provider'] = provider
        run = self._run(position, skill)
        self.assertEqual(
            run.status, SkillRunStatus.DONE,
            msg=f'{run.failure_reason}: {run.last_error}',
        )
        self.assertFalse(run.manual_review_required)
        step = run.steps.get(step_id='s2')
        self.assertEqual(step.status, SkillRunStepStatus.DONE)
        self.assertEqual(step.model, 'test-model-fallback')
        self.assertEqual(provider.calls[0]['model'], 'test-model-fallback')
        log = LLMCallLog.objects.get(correlation_id=run.correlation_id)
        self.assertEqual(log.purpose, LLMCallLog.Purpose.SKILL_STEP)
        self.assertEqual(log.model, 'test-model-fallback')
        self.assertEqual(log.status, LLMCallLog.Status.OK)

    def test_coordinator_denies_route_before_provider_and_manual_review(self):
        position = db_helpers.make_position(
            code='TEST-POS-COORD-DENY', primary_model='unregistered-model',
            fallback_model='',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-COORD-DENY')
        db_helpers.make_active_grant(position, skill)
        provider = ScriptedProvider([{'ok': True}])
        PROVIDER_STATE['provider'] = provider
        run = self._run(position, skill)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertTrue(run.manual_review_required)
        self.assertEqual(run.failure_reason, 'llm_route_denied')
        step = run.steps.get(step_id='s2')
        self.assertEqual(step.status, SkillRunStepStatus.FAILED)
        self.assertEqual(step.stop_reason, 'llm_route_denied')
        self.assertEqual(provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)

    def test_coordinator_model_change_without_attestation_blocked(self):
        position = db_helpers.make_position(
            code='TEST-POS-COORD-CHG', primary_model='test-model-primary',
            fallback_model='',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-COORD-CHG')
        db_helpers.make_active_grant(position, skill)
        from institute.domain.services import registry

        registry.update_position(position, primary_model='test-model-primary-v2')
        provider = ScriptedProvider([{'ok': True}], model='test-model-primary-v2')
        PROVIDER_STATE['provider'] = provider
        run = self._run(position, skill)
        self.assertEqual(run.status, SkillRunStatus.FAILED)
        self.assertEqual(run.failure_reason, 'llm_route_denied')
        self.assertEqual(provider.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 0)
        # успешная аттестация новой модели разрешает маршрут
        routing_fixtures.attest_model(skill, 'test-model-primary-v2')
        issue2 = db_helpers.make_issue(
            self.document, self.version, self.user, description='Второе замечание (фикстура).',
        )
        task = dispatcher.enqueue_review_task(
            position=position, skill=skill, document=self.document,
            version=self.version, issue=issue2, enqueue=False,
        )
        run2 = _get_or_create_run(task)
        result = process_skill_run(run2.pk)
        self.assertEqual(result.status, SkillRunStatus.DONE)
        self.assertEqual(provider.calls[0]['model'], 'test-model-primary-v2')
        self.assertEqual(result.steps.get(step_id='s2').model, 'test-model-primary-v2')
