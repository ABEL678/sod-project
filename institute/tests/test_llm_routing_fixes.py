"""S-33 fixes: MAJOR-2 (привязка EvalRun к провайдеру) и MAJOR-3 (grandfathering).

MAJOR-2: ``run_eval`` пишет фактического провайдера в ``EvalRun.provider`` и
``report['identity']['provider']``; gate сверяет provider+model; один и тот же
model у двух провайдеров различается; legacy-прогон без провайдера засчитывается
только при однозначности модели в реестре.

MAJOR-3: действовавшие active-выдачи без EvalRun получают baseline миграцией
0014 (``grandfathered``: провайдер + primary/fallback модели должности) и
работают, пока связка не изменилась; смена модели/провайдера → нужен PASS
S-35a; новые выдачи без PASS → deny; backfill идемпотентен и обратим.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, override_settings

from institute.domain.eval_models import EvalRun, EvalRunStatus
from institute.domain.llm_routing import DataClass, RouteDenied, build_registry
from institute.domain.models import GrantAttestationStatus
from institute.domain.services import registry
from institute.domain.services.eval_harness import run_eval, verify_eval_run
from institute.domain.services.llm_routing_gate import (
    attestation_evidence,
    route_for_plain_call,
    route_for_task,
)
from institute.tests import db_helpers, routing_fixtures
from institute.tests import eval_fixtures as fx

MIGRATION = 'institute.migrations.0014_llm_provider_binding_and_grant_baseline'
TWO_PROVIDERS = [
    {'provider': 'gigachat', 'model': 'test-model-primary', 'residency': 'rf',
     'data_classes': ['green', 'yellow', 'red']},
    {'provider': 'local', 'model': 'test-model-primary', 'residency': 'local',
     'data_classes': ['green', 'yellow', 'red']},
    {'provider': 'gigachat', 'model': 'test-model-fallback', 'residency': 'rf',
     'data_classes': ['green', 'yellow', 'red']},
]


def _historical_apps(migration_name='0014_llm_provider_binding_and_grant_baseline'):
    executor = MigrationExecutor(connection)
    state = executor.loader.project_state([('institute', migration_name)])
    return state.apps


def _task_stub():
    """Задача-заглушка для route_for_task: проект без светофора → дефолт red."""
    return SimpleNamespace(
        document_id=1,
        document=SimpleNamespace(project=SimpleNamespace(
            company_id=None, data_security_level=None,
        )),
    )


class ProviderBindingGateTests(TestCase):
    """MAJOR-2: провайдер прогона пишется и сверяется gate'ом."""

    def setUp(self):
        self.catalog = routing_fixtures.ensure_catalog()
        self.position = db_helpers.make_position(code='TEST-POS-PB-01')
        self.skill = db_helpers.make_approved_skill(code='TEST-SKILL-PB-01')
        grant = db_helpers.make_grant(self.position, self.skill)
        self.grant = registry.attest_grant(
            grant,
            attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://pb-fixture/v1',
            eval_ref=db_helpers.EVAL_REF,
        )
        self.registry = build_registry(TWO_PROVIDERS)

    def _run(self, model='test-model-primary', provider='gigachat'):
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            outcome = run_eval(
                routing_fixtures.ROUTING_EVAL_REF,
                evaluator=fx.accuracy_evaluator(model=model),
                skill=self.skill, model=model, provider=provider, persist=True,
            )
        return outcome

    def test_run_eval_records_actual_provider(self):
        outcome = self._run(provider='gigachat')
        self.assertEqual(outcome.status, EvalRunStatus.PASS)
        run = outcome.run
        self.assertEqual(run.provider, 'gigachat')
        run.refresh_from_db()
        self.assertEqual(run.provider, 'gigachat')
        self.assertEqual(run.model_name, 'test-model-primary')
        self.assertEqual(run.report['identity']['provider'], 'gigachat')
        self.assertEqual(run.report['identity']['model'], 'test-model-primary')
        self.assertEqual(run.report['identity']['skill']['id'], self.skill.pk)

    def test_same_model_two_providers_distinguished(self):
        self._run(provider='gigachat')
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            passed = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=self.registry,
                position=self.position,
            )
            other = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='local', registry=self.registry,
                position=self.position,
            )
        self.assertTrue(passed.attested, passed.reason)
        self.assertTrue(passed.ref.startswith('evalrun:'))
        self.assertTrue(passed.provider_bound)
        # тот же model, но другой провайдер — без нового PASS запрещено
        self.assertFalse(other.attested)
        self.assertEqual(other.reason, 'provider_not_attested')

    def test_pass_only_for_attested_provider_and_model(self):
        self._run(model='test-model-primary', provider='gigachat')
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            other_model = attestation_evidence(
                self.skill, self.grant, model='test-model-fallback',
                provider='gigachat', registry=self.registry,
                position=self.position,
            )
            attested = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=self.registry,
                position=self.position,
            )
        self.assertFalse(other_model.attested)
        self.assertEqual(other_model.reason, 'no_eval_run')
        self.assertTrue(attested.attested)

    def test_run_for_second_provider_allows_only_that_pair(self):
        self._run(provider='gigachat')
        self._run(provider='local')
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            gigachat = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=self.registry,
                position=self.position,
            )
            local = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='local', registry=self.registry,
                position=self.position,
            )
        self.assertTrue(gigachat.attested, gigachat.reason)
        self.assertTrue(local.attested, local.reason)
        self.assertNotEqual(gigachat.ref, local.ref)

    def test_legacy_run_without_provider_ambiguous_denied(self):
        outcome = self._run(provider=None)
        self.assertEqual(outcome.status, EvalRunStatus.PASS)
        self.assertEqual(outcome.run.provider, '')
        self.assertEqual(outcome.run.report['identity']['provider'], '')
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            ambiguous = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=self.registry,
                position=self.position,
            )
        self.assertFalse(ambiguous.attested)
        self.assertEqual(ambiguous.reason, 'attestation_provider_unbound')

    def test_legacy_run_without_provider_allowed_only_when_unambiguous(self):
        self._run(provider=None)
        single = build_registry([
            {'provider': 'gigachat', 'model': 'test-model-primary',
             'residency': 'rf', 'data_classes': ['green', 'yellow', 'red']},
        ])
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=single,
                position=self.position,
            )
        self.assertTrue(evidence.attested, evidence.reason)
        self.assertTrue(evidence.provider_bound)

    def test_tampered_provider_column_invalidates_run_and_denies(self):
        outcome = self._run(provider='gigachat')
        run = outcome.run
        # исторический «читерский» сдвиг колонки провайдера мимо run_eval
        EvalRun.objects.filter(pk=run.pk).update(provider='local')
        run.refresh_from_db()
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            verified = verify_eval_run(run, catalog_dir=self.catalog)
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=self.registry,
                position=self.position,
            )
        self.assertEqual(verified.status, EvalRunStatus.INVALID)
        self.assertFalse(verified.access_allowed)
        self.assertIn('provider_identity_mismatch', verified.invalid_reason)
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'provider_not_attested')


class GrandfatheringTests(TestCase):
    """MAJOR-3: baseline действовавших active-выдач, обратимость, отказы."""

    def setUp(self):
        self.catalog = routing_fixtures.ensure_catalog()
        self.position = db_helpers.make_position(code='TEST-POS-GF-01')
        self.skill = db_helpers.make_approved_skill(code='TEST-SKILL-GF-01')
        grant = db_helpers.make_grant(self.position, self.skill)
        self.grant = registry.attest_grant(
            grant,
            attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://gf-fixture/v1',
            eval_ref=db_helpers.EVAL_REF,
        )
        self.assertEqual(EvalRun.objects.filter(skill=self.skill).count(), 0)

    def _apply_migration(self):
        migration = importlib.import_module(MIGRATION)
        apps = _historical_apps()
        migration.grandfather_active_grants(apps, None)
        return migration, apps

    def _route(self, position=None):
        with override_settings(
            AI_LLM_ROUTING_REGISTRY=routing_fixtures.routing_registry(),
            INSTITUTE_EVAL_CATALOG_DIR=self.catalog,
            INSTITUTE_LLM_DEFAULT_DATA_CLASS='red',
        ):
            return route_for_task(
                _task_stub(), purpose='finding_collector',
                position=position or self.position, skill=self.skill,
            )

    def test_backfill_idempotent_and_reversible(self):
        migration, apps = self._apply_migration()
        self.grant.refresh_from_db()
        self.assertEqual(
            self.grant.attestation_status, GrantAttestationStatus.GRANDFATHERED,
        )
        self.assertEqual(self.grant.baseline_provider, 'gigachat')
        self.assertEqual(self.grant.baseline_primary_model, 'test-model-primary')
        self.assertEqual(self.grant.baseline_fallback_model, 'test-model-fallback')
        snapshot = (
            self.grant.attestation_status, self.grant.baseline_provider,
            self.grant.baseline_primary_model, self.grant.baseline_fallback_model,
        )
        # идемпотентно: повторный прогон не меняет baseline
        migration.grandfather_active_grants(apps, None)
        self.grant.refresh_from_db()
        self.assertEqual((
            self.grant.attestation_status, self.grant.baseline_provider,
            self.grant.baseline_primary_model, self.grant.baseline_fallback_model,
        ), snapshot)
        # обратимо: reverse возвращает required и очищает baseline
        migration.revert_grandfathering(apps, None)
        self.grant.refresh_from_db()
        self.assertEqual(self.grant.attestation_status, GrantAttestationStatus.REQUIRED)
        self.assertEqual(self.grant.baseline_provider, '')
        self.assertEqual(self.grant.baseline_primary_model, '')
        self.assertEqual(self.grant.baseline_fallback_model, '')
        # повторный upgrade снова даёт тот же baseline
        migration.grandfather_active_grants(apps, None)
        self.grant.refresh_from_db()
        self.assertEqual((
            self.grant.attestation_status, self.grant.baseline_provider,
            self.grant.baseline_primary_model, self.grant.baseline_fallback_model,
        ), snapshot)
        # PASS-записи EvalRun миграция не подделывает
        self.assertEqual(EvalRun.objects.filter(skill=self.skill).count(), 0)

    def test_existing_active_grant_works_by_baseline_without_eval_run(self):
        self._apply_migration()
        self.assertEqual(EvalRun.objects.filter(skill=self.skill).count(), 0)
        decision = self._route()
        self.assertEqual(decision.model, 'test-model-primary')
        self.assertEqual(decision.via, 'primary')
        self.assertEqual(decision.provider, 'gigachat')
        self.assertEqual(
            decision.attestation_ref, f'grandfathered:{self.grant.pk}',
        )

    def test_model_change_without_pass_denied_then_pass_allows(self):
        self._apply_migration()
        registry.update_position(
            self.position, primary_model='test-model-primary-v2', fallback_model='',
        )
        with self.assertRaises(RouteDenied) as ctx:
            self._route()
        self.assertEqual(ctx.exception.code, 'no_eval_run')
        self.assertIn('primary:no_eval_run', ctx.exception.reasons)
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            routing_fixtures.attest_model(self.skill, 'test-model-primary-v2')
        decision = self._route()
        self.assertEqual(decision.model, 'test-model-primary-v2')
        self.assertTrue(decision.attestation_ref.startswith('evalrun:'))

    def test_provider_change_without_pass_denied_then_pass_allows(self):
        self._apply_migration()
        self.grant.refresh_from_db()
        reg = build_registry(TWO_PROVIDERS)
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='local', registry=reg, position=self.position,
            )
            self.assertFalse(evidence.attested)
            self.assertEqual(evidence.reason, 'no_eval_run')
            # PASS на новую связку provider+model разрешает
            outcome = run_eval(
                routing_fixtures.ROUTING_EVAL_REF,
                evaluator=fx.accuracy_evaluator(model='test-model-primary'),
                skill=self.skill, model='test-model-primary',
                provider='local', persist=True,
            )
            self.assertEqual(outcome.status, EvalRunStatus.PASS)
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='local', registry=reg, position=self.position,
            )
            self.assertTrue(evidence.attested, evidence.reason)
            # старая связка провайдера продолжает действовать по baseline
            old = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat', registry=reg, position=self.position,
            )
            self.assertTrue(old.attested, old.reason)
            self.assertEqual(old.ref, f'grandfathered:{self.grant.pk}')

    def test_new_grant_without_attestation_denied(self):
        position = db_helpers.make_position(
            code='TEST-POS-GF-NEW', primary_model='test-model-primary',
            fallback_model='test-model-fallback',
        )
        skill = db_helpers.make_approved_skill(code='TEST-SKILL-GF-NEW')
        grant = db_helpers.make_grant(position, skill)
        self.grant = registry.attest_grant(
            grant,
            attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://new-fixture/v1',
            eval_ref=db_helpers.EVAL_REF,
        )
        self.skill = skill
        self.position = position
        self.assertEqual(self.grant.attestation_status, GrantAttestationStatus.ATTESTED)
        self.assertEqual(EvalRun.objects.filter(skill=self.skill).count(), 0)
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat',
                registry=build_registry(routing_fixtures.routing_registry()),
                position=self.position,
            )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'no_eval_run')
        with self.assertRaises(RouteDenied):
            self._route()

    def test_unattested_when_baseline_cannot_be_established(self):
        # должность без основной модели: достоверный baseline не установить
        from institute.domain.models import Position

        Position._base_manager.filter(pk=self.position.pk).update(primary_model='')
        self.position.refresh_from_db()
        self._apply_migration()
        self.grant.refresh_from_db()
        self.assertEqual(
            self.grant.attestation_status, GrantAttestationStatus.UNATTESTED,
        )
        self.assertEqual(self.grant.baseline_provider, '')
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat',
                registry=build_registry(routing_fixtures.routing_registry()),
                position=self.position,
            )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'grant_unattested')

    def test_grant_of_other_position_rejected(self):
        other_position = db_helpers.make_position(
            code='TEST-POS-GF-02', primary_model='test-model-primary',
        )
        self.grant.refresh_from_db()
        with override_settings(INSTITUTE_EVAL_CATALOG_DIR=self.catalog):
            evidence = attestation_evidence(
                self.skill, self.grant, model='test-model-primary',
                provider='gigachat',
                registry=build_registry(routing_fixtures.routing_registry()),
                position=other_position,
            )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'grant_position_mismatch')


class PlainCallPolicyTests(TestCase):
    """MAJOR-1: plain-маршрут (RAG/отчёты/почта) — класс данных, РФ-only, дефолты."""

    @override_settings(
        AI_LLM_ROUTING_REGISTRY=routing_fixtures.routing_registry(),
        INSTITUTE_LLM_DEFAULT_DATA_CLASS='red',
    )
    def test_data_class_from_project_or_default_red(self):
        default = route_for_plain_call(
            purpose='rag_answer', primary_model='test-model-primary',
            project=SimpleNamespace(data_security_level=None),
        )
        self.assertEqual(default.data_class, DataClass.RED)
        green = route_for_plain_call(
            purpose='rag_answer', primary_model='test-model-primary',
            project=SimpleNamespace(data_security_level='green'),
        )
        self.assertEqual(green.data_class, DataClass.GREEN)
        with self.assertRaises(RouteDenied) as ctx:
            route_for_plain_call(
                purpose='report_generation', primary_model='test-model-primary',
                project=SimpleNamespace(data_security_level='purple'),
            )
        self.assertEqual(ctx.exception.code, 'unknown_data_class')

    @override_settings(
        AI_LLM_ROUTING_REGISTRY=[
            {'provider': 'gigachat', 'model': 'foreign-model', 'residency': 'foreign',
             'data_classes': ['green', 'yellow', 'red']},
            {'provider': 'gigachat', 'model': 'test-model-primary', 'residency': 'rf',
             'data_classes': ['green', 'yellow', 'red']},
        ],
        INSTITUTE_LLM_DEFAULT_DATA_CLASS='red',
    )
    def test_foreign_residency_denied_for_plain_call(self):
        with self.assertRaises(RouteDenied) as ctx:
            route_for_plain_call(
                purpose='rag_answer', primary_model='foreign-model',
                project=SimpleNamespace(data_security_level=None),
            )
        self.assertTrue(any(
            'residency_not_allowed' in item for item in ctx.exception.reasons
        ))

    @override_settings(
        AI_LLM_ROUTING_REGISTRY=[
            {'provider': 'local-vllm', 'model': 'qwen2.5-7b-instruct',
             'residency': 'local', 'data_classes': ['green', 'yellow', 'red'],
             'purposes': ['mail_classification']},
            {'provider': 'gigachat', 'model': 'GigaChat-2-Max', 'residency': 'rf',
             'data_classes': ['green', 'yellow', 'red']},
        ],
    )
    def test_plain_call_purpose_and_explicit_provider(self):
        mail = route_for_plain_call(
            purpose='mail_classification', primary_model='qwen2.5-7b-instruct',
            provider='local-vllm',
        )
        self.assertEqual(mail.provider, 'local-vllm')
        self.assertEqual(mail.data_class, DataClass.RED)
        # почтовая модель не годится для RAG-назначения
        with self.assertRaises(RouteDenied) as ctx:
            route_for_plain_call(
                purpose='rag_answer', primary_model='qwen2.5-7b-instruct',
                provider='local-vllm',
            )
        self.assertEqual(ctx.exception.code, 'purpose_not_allowed')
        # неизвестная модель не подменяется молча моделью из настроек
        with self.assertRaises(RouteDenied):
            route_for_plain_call(purpose='rag_answer', primary_model='unknown-model')
