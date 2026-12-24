"""S-35: повторные циклы/идемпотентность, регламентное реаттестование,
регресс при смене модели/версии/провайдера, откат выдачи, интеграция с S-33
gate и S-35a (только синтетические фикстуры, без реального LLM/сети)."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from institute.domain import attestation as fsm
from institute.domain.attestation_models import AttestationCycle, AttestationEvent
from institute.domain.eval_models import EvalRun
from institute.domain.llm_routing import RouteDenied
from institute.domain.models import (
    GrantAttestationStatus,
    GrantStatus,
    SkillGrant,
)
from institute.domain.services import registry
from institute.domain.services.attestation import AttestationBlocked
from institute.domain.services.llm_routing_gate import route_for_task
from institute.tests.attestation_fixtures import (
    S35Base,
    attestation,
    make_scripted_run,
    task_stub,
)


class S35CycleTests(S35Base):
    def test_repeated_reattestation_is_idempotent_and_keeps_history(self):
        result = self.activate()
        grant = result.grant
        self.assertEqual(AttestationCycle.objects.filter(grant=grant).count(), 2)
        first = attestation.reattestate(
            grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            reason='Повторный цикл (фикстура)', idempotency_key='s35-repeat-1',
        )
        self.assertTrue(first.passed)
        self.assertEqual(sorted(c.cycle_no for c in first.cycles), [3, 4])
        ids = [c.pk for c in first.cycles]
        self.assertEqual(AttestationCycle.objects.filter(grant=grant).count(), 4)
        second = attestation.reattestate(
            grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            reason='Повторный цикл (фикстура)', idempotency_key='s35-repeat-1',
        )
        self.assertTrue(second.passed)
        self.assertEqual([c.pk for c in second.cycles], ids)
        self.assertEqual(AttestationCycle.objects.filter(grant=grant).count(), 4)
        third = attestation.reattestate(
            grant, actor=self.gip, trigger=fsm.TRIGGER_MANUAL,
            reason='Ещё один цикл (фикстура)', idempotency_key='s35-repeat-2',
        )
        self.assertTrue(third.passed)
        self.assertEqual(sorted(c.cycle_no for c in third.cycles), [5, 6])
        self.assertEqual(AttestationCycle.objects.filter(grant=grant).count(), 6)
        self.assertGreaterEqual(
            AttestationEvent.objects.filter(grant=grant, action='cycle_passed').count(), 6,
        )
        self.assertTrue(all(c.eval_run_id for c in AttestationCycle.objects.filter(grant=grant)))
        self.assertEqual(grant.attestation_ref, f'evalrun:{third.cycles[-1].eval_run_id}')

    def test_periodic_reattestation_requires_fresh_run_and_expired_is_blocked(self):
        result = self.activate()
        grant = result.grant
        future = timezone.now() + timedelta(days=2)
        first = attestation.run_periodic_reattestation(
            period_days=1, now=future, actor=self.admin,
            company_id=self.company.pk, require_fresh=True,
        )
        self.assertEqual(len(first), 1)
        self.assertFalse(first[0].passed)
        self.assertTrue(first[0].cycles)
        self.assertTrue(all(c.trigger == fsm.TRIGGER_PERIODIC for c in first[0].cycles))
        self.assertTrue(all(c.require_fresh for c in first[0].cycles))
        self.assertTrue(any('stale_eval_run' in (c.result_reason or '') for c in first[0].cycles))
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        ids = [c.pk for c in first[0].cycles]
        # Повтор той же регламентной команды: выдача уже не active (приостановлена),
        # новых циклов не создаётся — история цикла сохраняется.
        count_before = AttestationCycle.objects.filter(grant=grant).count()
        second = attestation.run_periodic_reattestation(
            period_days=1, now=future, actor=self.admin,
            company_id=self.company.pk, require_fresh=True,
        )
        self.assertEqual(second, [])
        self.assertEqual(AttestationCycle.objects.filter(grant=grant).count(), count_before)
        self.assertEqual(
            list(AttestationCycle.objects.filter(grant=grant, trigger=fsm.TRIGGER_PERIODIC)
                 .order_by('pk').values_list('pk', flat=True)),
            sorted(ids),
        )
        # Свежий PASS S-35a возвращает допуск (новый прогон после старта цикла).
        make_scripted_run(grant.skill, result.position.primary_model)
        make_scripted_run(grant.skill, result.position.fallback_model)
        grant.refresh_from_db(); result.position.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertEqual(result.position.status, 'active')
        # В реальном «сейчас» выдача уже не просрочена (attested_at обновлён).
        not_due = attestation.run_periodic_reattestation(
            period_days=1, actor=self.admin, company_id=self.company.pk,
        )
        self.assertEqual(not_due, [])

    def test_periodic_with_current_evidence_passes_idempotently(self):
        result = self.activate()
        future = timezone.now() + timedelta(days=2)
        first = attestation.run_periodic_reattestation(
            period_days=1, now=future, actor=self.admin,
            company_id=self.company.pk, require_fresh=False,
        )
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0].passed, first[0].reasons)
        ids = [c.pk for c in first[0].cycles]
        second = attestation.run_periodic_reattestation(
            period_days=1, now=future, actor=self.admin,
            company_id=self.company.pk, require_fresh=False,
        )
        self.assertEqual([c.pk for c in second[0].cycles], ids)
        self.assertTrue(second[0].passed)
        self.assertEqual(AttestationCycle.objects.filter(
            grant=result.grant, trigger=fsm.TRIGGER_PERIODIC,
        ).count(), 2)


class S35RegressionGateTests(S35Base):
    def test_model_change_suspends_blocks_regression_then_pass_reactivates(self):
        result = self.activate()
        position, grant = result.position, result.grant
        changed = attestation.change_position(
            position, actor=self.admin, primary_model='test-model-primary-v2',
            fallback_model='', reason='Перевод на новую модель (фикстура)',
        )
        self.assertEqual(changed.primary_model, 'test-model-primary-v2')
        self.assertEqual(changed.status, 'trainee')
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        self.assertEqual(grant.attestation_status, GrantAttestationStatus.REQUIRED)
        new_cycles = AttestationCycle.objects.filter(
            grant=grant, trigger=fsm.TRIGGER_MODEL_CHANGE,
        )
        self.assertEqual(new_cycles.count(), 1)
        self.assertEqual(new_cycles.first().model_name, 'test-model-primary-v2')
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=changed, skill=grant.skill,
            )
        bad = make_scripted_run(grant.skill, 'test-model-primary-v2', passed=False)
        self.assertEqual(bad.status, 'degraded')
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        blocked = attestation.reattestate(
            grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            idempotency_key='s35-v2-regression', reason='Регресс (фикстура)',
        )
        self.assertFalse(blocked.passed)
        self.assertEqual(blocked.status, fsm.CYCLE_FAILED)
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=changed, skill=grant.skill,
            )
        good = make_scripted_run(grant.skill, 'test-model-primary-v2', passed=True)
        self.assertEqual(good.status, 'pass')
        grant.refresh_from_db(); changed.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertEqual(changed.status, 'active')
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=changed, skill=grant.skill,
        )
        self.assertEqual(decision.model, 'test-model-primary-v2')

    def test_skill_version_regression_blocks_all_affected_transfers(self):
        r1 = self.activate()
        r2 = self.activate()
        old_grants = [r1.grant, r2.grant]
        v2 = registry.new_skill_version(self.skill, changelog='v2 синтетическая фикстура')
        v2 = registry.approve_skill(v2, eval_ref=self.skill.eval_ref)
        bad = make_scripted_run(v2, 'test-model-primary', passed=False)
        self.assertEqual(bad.status, 'degraded')
        results = attestation.transfer_skill_version(
            actor=self.admin, skill=self.skill, new_skill=v2,
            reason='Перевод на v2 (фикстура)',
        )
        self.assertEqual(len(results), 2)
        self.assertTrue(all(not item.passed for item in results))
        for old in old_grants:
            old.refresh_from_db()
            self.assertEqual(old.status, GrantStatus.SUSPENDED)
        new_grants = list(SkillGrant.objects.filter(skill=v2).order_by('position_id'))
        self.assertEqual(len(new_grants), 2)
        self.assertTrue(all(g.status == GrantStatus.PENDING for g in new_grants))
        self.assertEqual(SkillGrant.objects.filter(
            position__in=[r1.position, r2.position], status=GrantStatus.ACTIVE,
        ).count(), 0)
        for position in (r1.position, r2.position):
            with self.assertRaises(RouteDenied):
                route_for_task(
                    task_stub(self.company.pk), purpose='skill_step',
                    position=position, skill=self.skill,
                )
            with self.assertRaises(RouteDenied):
                route_for_task(
                    task_stub(self.company.pk), purpose='skill_step',
                    position=position, skill=v2,
                )
        # Успешный PASS на обе модели новой версии переводит ВСЕ затронутые выдачи.
        make_scripted_run(v2, 'test-model-primary', passed=True)
        make_scripted_run(v2, 'test-model-fallback', passed=True)
        for new in new_grants:
            new.refresh_from_db()
            self.assertEqual(new.status, GrantStatus.ACTIVE)
            self.assertEqual(new.skill.version, 2)
        for old in old_grants:
            old.refresh_from_db()
            self.assertEqual(old.status, GrantStatus.REVOKED)
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=r1.position, skill=v2,
        )
        self.assertEqual(decision.model, 'test-model-primary')
        self.assertTrue(decision.attestation_ref.startswith('evalrun:'))

    def test_degradation_on_same_model_suspends_and_new_pass_restores(self):
        result = self.activate()
        grant = result.grant
        bad = make_scripted_run(grant.skill, result.position.primary_model, passed=False)
        self.assertEqual(bad.status, 'degraded')
        self.assertTrue(bad.run.degraded)
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        ev = AttestationEvent.objects.filter(grant=grant, action='grant_suspended').latest('pk')
        self.assertIn('eval_degraded', ev.reason)
        self.assertEqual(ev.result, 'blocked')
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=result.position, skill=grant.skill,
            )
        make_scripted_run(grant.skill, result.position.primary_model, passed=True)
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=result.position, skill=grant.skill,
        )
        self.assertEqual(decision.model, 'test-model-primary')

    def test_provider_change_suspends_grants_and_schedules_reattestation(self):
        result = self.activate()
        grant = result.grant
        cycles = attestation.on_provider_change(
            actor=self.admin, company=self.company, new_provider='local',
            reason='Смена провайдера (фикстура)',
        )
        self.assertEqual(len(cycles), 2)
        self.assertTrue(all(c.trigger == fsm.TRIGGER_PROVIDER_CHANGE for c in cycles))
        self.assertTrue(all(c.provider == 'local' for c in cycles))
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        self.assertEqual(grant.attestation_status, GrantAttestationStatus.REQUIRED)
        self.assertTrue(AttestationEvent.objects.filter(
            grant=grant, action='grant_suspended',
        ).exists())
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=result.position, skill=grant.skill,
            )


class S35GrandfatherRollbackTests(S35Base):
    def _make_grandfathered(self, result):
        grant, position = result.grant, result.position
        grant.attestation_status = GrantAttestationStatus.GRANDFATHERED
        grant.baseline_provider = 'gigachat'
        grant.baseline_primary_model = position.primary_model
        grant.baseline_fallback_model = position.fallback_model
        grant.save(update_fields=[
            'attestation_status', 'baseline_provider',
            'baseline_primary_model', 'baseline_fallback_model', 'updated_at',
        ])
        return grant

    def test_grandfathering_works_until_model_changed_then_gate_denies(self):
        result = self.activate()
        grant = self._make_grandfathered(result)
        EvalRun.objects.filter(skill=grant.skill).delete()
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=result.position, skill=grant.skill,
        )
        self.assertEqual(decision.model, result.position.primary_model)
        self.assertEqual(decision.attestation_ref, f'grandfathered:{grant.pk}')
        # Смена модели в обход S-35 (registry.update_position): before execute
        # гасит baseline, но сохраняет S-33-код отказа no_eval_run.
        registry.update_position(
            result.position, primary_model='test-model-primary-v2', fallback_model='',
        )
        with self.assertRaises(RouteDenied) as ctx:
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=result.position, skill=grant.skill,
            )
        self.assertEqual(ctx.exception.code, 'no_eval_run')
        grant.refresh_from_db()
        self.assertEqual(grant.attestation_status, GrantAttestationStatus.REQUIRED)
        self.assertEqual(grant.baseline_provider, '')
        self.assertEqual(grant.baseline_primary_model, '')
        self.assertEqual(grant.baseline_fallback_model, '')
        self.assertTrue(AttestationEvent.objects.filter(
            grant=grant, action='baseline_invalidated', result='required',
        ).exists())
        self.assertTrue(AttestationCycle.objects.filter(
            grant=grant, trigger=fsm.TRIGGER_MODEL_CHANGE,
            model_name='test-model-primary-v2',
        ).exists())

    def test_before_execute_invalidates_grandfathered_baseline_on_provider_change(self):
        result = self.activate()
        grant = self._make_grandfathered(result)
        attestation.before_execute(
            position=result.position, skill=grant.skill, grant=grant, provider='local',
        )
        grant.refresh_from_db()
        self.assertEqual(grant.attestation_status, GrantAttestationStatus.REQUIRED)
        self.assertEqual(grant.baseline_provider, '')
        self.assertTrue(AttestationCycle.objects.filter(
            grant=grant, trigger=fsm.TRIGGER_PROVIDER_CHANGE, provider='local',
        ).exists())
        self.assertTrue(AttestationEvent.objects.filter(
            grant=grant, action='baseline_invalidated',
        ).exists())

    def test_rollback_restores_previous_version_with_valid_pass(self):
        r1 = self.activate()
        v1_grant = r1.grant
        v2 = registry.new_skill_version(self.skill, changelog='v2 фикстура')
        v2 = registry.approve_skill(v2, eval_ref=self.skill.eval_ref)
        results = attestation.transfer_skill_version(
            actor=self.admin, skill=self.skill, new_skill=v2, position=r1.position,
            reason='Перевод на v2',
        )
        self.assertFalse(results[0].passed)  # нет прогонов v2 — blocked, не pass
        make_scripted_run(v2, r1.position.primary_model, passed=True)
        make_scripted_run(v2, r1.position.fallback_model, passed=True)
        v2_grant = SkillGrant.objects.get(position=r1.position, skill=v2)
        v1_grant.refresh_from_db()
        self.assertEqual(v2_grant.status, GrantStatus.ACTIVE)
        self.assertEqual(v1_grant.status, GrantStatus.REVOKED)
        restored = attestation.rollback_grant(
            v2_grant, actor=self.admin, reason='Возврат на проверенную v1 (фикстура)',
        )
        self.assertEqual(restored.pk, v1_grant.pk)
        restored.refresh_from_db(); v2_grant.refresh_from_db()
        self.assertEqual(restored.status, GrantStatus.ACTIVE)
        self.assertEqual(v2_grant.status, GrantStatus.REVOKED)
        self.assertIn('Возврат', v2_grant.revoke_reason)
        ev = AttestationEvent.objects.filter(action='rollback').latest('pk')
        self.assertEqual(ev.actor_id, self.admin.pk)
        self.assertEqual(ev.result, 'active')
        self.assertIsNotNone(ev.eval_run_id)
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=r1.position, skill=restored.skill,
        )
        self.assertEqual(decision.model, r1.position.primary_model)

    def test_rollback_without_target_or_with_invalid_target_is_blocked(self):
        r1 = self.activate()
        with self.assertRaises(AttestationBlocked):
            attestation.rollback_grant(r1.grant, actor=self.admin)
        r1.grant.refresh_from_db()
        self.assertEqual(r1.grant.status, GrantStatus.ACTIVE)
        v2 = registry.new_skill_version(self.skill, changelog='v2 фикстура')
        v2 = registry.approve_skill(v2, eval_ref=self.skill.eval_ref)
        attestation.transfer_skill_version(
            actor=self.admin, skill=self.skill, new_skill=v2, position=r1.position,
        )
        make_scripted_run(v2, r1.position.primary_model, passed=True)
        make_scripted_run(v2, r1.position.fallback_model, passed=True)
        v2_grant = SkillGrant.objects.get(position=r1.position, skill=v2)
        self.assertEqual(v2_grant.status, GrantStatus.ACTIVE)
        # Деградация старой версии: её PASS больше не действует → откат запрещён.
        bad = make_scripted_run(r1.grant.skill, r1.position.primary_model, passed=False)
        self.assertEqual(bad.status, 'degraded')
        with self.assertRaises(AttestationBlocked):
            attestation.rollback_grant(v2_grant, actor=self.admin)
        v2_grant.refresh_from_db()
        self.assertEqual(v2_grant.status, GrantStatus.ACTIVE)

    def test_management_command_reattestate_and_periodic_not_dead_code(self):
        result = self.activate()
        out = StringIO()
        call_command(
            'institute_attestation', '--grant-id', str(result.grant.pk),
            '--reattestate', '--actor', self.admin.username,
            '--idempotency-key', 'cmd-s35-1', '--use-current-evidence',
            stdout=out,
        )
        text = out.getvalue()
        self.assertIn('passed=True', text)
        self.assertIn('passed', text)
        out2 = StringIO()
        call_command(
            'institute_attestation', '--periodic', '--company-id', str(self.company.pk),
            '--actor', self.admin.username, '--use-current-evidence',
            stdout=out2,
        )
        self.assertIn('S-35 periodic', out2.getvalue())
        self.assertEqual(AttestationCycle.objects.filter(
            grant=result.grant, trigger=fsm.TRIGGER_MANUAL,
        ).count(), 2)
