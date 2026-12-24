"""S-35: найм, допуск только после PASS S-35a, blocked/manual, RBAC/Company,
архивация, владелец/история/append-only аудит (синтетические фикстуры)."""

from __future__ import annotations

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import override_settings

from institute.domain import attestation as fsm
from institute.domain.attestation_models import (
    AttestationCycle,
    AttestationEvent,
    PositionEmployment,
)
from institute.domain.llm_routing import RouteDenied
from institute.domain.models import GrantAttestationStatus, GrantStatus, Position
from institute.domain.services import registry
from institute.domain.services.attestation import AttestationBlocked
from institute.domain.services.llm_routing_gate import (
    attestation_evidence,
    load_registry,
    route_for_task,
)
from institute.tests.attestation_fixtures import (
    S35Base,
    attestation,
    db_helpers,
    make_scripted_run,
    task_stub,
)


class S35HireTests(S35Base):
    def test_hire_creates_only_pending_grant_trainee_and_scheduled_cycles(self):
        result = self.hire()
        self.assertEqual(result.position.status, 'trainee')
        self.assertEqual(result.grant.status, GrantStatus.PENDING)
        self.assertEqual(result.grant.owner, self.gip.username)
        self.assertEqual(result.grant.eval_ref, self.skill.eval_ref)
        self.assertEqual(result.grant.skill.version, self.skill.version)
        self.assertEqual(result.grant.attestation_status, GrantAttestationStatus.REQUIRED)
        self.assertEqual(result.employment.company_id, self.company.pk)
        self.assertEqual(result.employment.owner_user_id, self.gip.pk)
        self.assertEqual(PositionEmployment.objects.filter(position=result.position).count(), 1)
        cycles = list(AttestationCycle.objects.filter(grant=result.grant).order_by('cycle_no'))
        self.assertEqual(len(cycles), 2)
        self.assertEqual({c.model_name for c in cycles},
                         {'test-model-primary', 'test-model-fallback'})
        self.assertTrue(all(c.status == fsm.CYCLE_SCHEDULED for c in cycles))
        self.assertTrue(all(c.trigger == fsm.TRIGGER_HIRE for c in cycles))
        self.assertEqual([c.cycle_no for c in cycles], [1, 2])
        self.assertFalse(result.passed)
        actions = list(AttestationEvent.objects.filter(grant=result.grant).values_list('action', flat=True))
        self.assertIn('hired', actions)
        self.assertIn('grant_issued', actions)
        self.assertEqual(actions.count('cycle_scheduled'), 2)
        with self.assertRaises(RouteDenied) as ctx:
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=result.position, skill=result.grant.skill,
            )
        self.assertIn('grant_missing', ' '.join(ctx.exception.reasons))

    def test_hire_opens_active_grant_and_position_only_after_all_models_pass(self):
        result = self.hire()
        position, grant, skill = result.position, result.grant, result.grant.skill
        first = make_scripted_run(skill, position.primary_model)
        self.assertEqual(first.status, 'pass')
        grant.refresh_from_db(); position.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.PENDING)  # резерв ещё не аттестован
        self.assertEqual(position.status, 'trainee')
        second = make_scripted_run(skill, position.fallback_model)
        self.assertEqual(second.status, 'pass')
        grant.refresh_from_db(); position.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.ACTIVE)
        self.assertEqual(grant.attestation_status, GrantAttestationStatus.ATTESTED)
        self.assertEqual(position.status, 'active')
        self.assertEqual(grant.attestation_ref, f'evalrun:{second.run.pk}')
        self.assertEqual(grant.eval_ref, skill.eval_ref)
        self.assertEqual(grant.owner, self.gip.username)
        cycles = list(AttestationCycle.objects.filter(grant=grant).order_by('cycle_no'))
        self.assertEqual({c.status for c in cycles}, {fsm.CYCLE_PASSED})
        self.assertTrue(all(c.eval_run_id for c in cycles))
        actions = list(AttestationEvent.objects.filter(grant=grant).values_list('action', flat=True))
        self.assertIn('grant_activated', actions)
        self.assertIn('cycle_passed', actions)
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=position, skill=skill,
        )
        self.assertEqual(decision.model, position.primary_model)
        self.assertTrue(decision.attestation_ref.startswith('evalrun:'))

    @override_settings(INSTITUTE_EVAL_CATALOG_DIR='')
    def test_reattestate_without_catalog_is_blocked_not_pass(self):
        result = self.activate()
        grant = result.grant
        # Каталог недоступен → verify_eval_run закрывает допуск, не PASS.
        outcome = attestation.reattestate(
            grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            reason='Проверка fail-closed', idempotency_key='s35-no-catalog',
        )
        self.assertFalse(outcome.passed)
        self.assertIn(outcome.status, (fsm.CYCLE_BLOCKED, fsm.CYCLE_FAILED))
        grant.refresh_from_db()
        self.assertNotEqual(grant.status, GrantStatus.ACTIVE)
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=result.position, skill=grant.skill,
            )

    def test_reattestate_without_eval_runs_is_blocked(self):
        result = self.hire()
        grant = result.grant
        outcome = attestation.reattestate(
            grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            reason='Нет прогонов', idempotency_key='s35-no-runs',
        )
        self.assertFalse(outcome.passed)
        self.assertTrue(outcome.cycles)
        self.assertTrue(all(c.status == fsm.CYCLE_BLOCKED for c in outcome.cycles))
        self.assertTrue(all('no_eval_run' in (c.result_reason or '') for c in outcome.cycles))
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.PENDING)

    def test_skill_without_eval_ref_cannot_be_hired(self):
        draft = db_helpers.make_skill(code='S35-DRAFT-NO-EVAL')
        with self.assertRaises(AttestationBlocked):
            self.hire(skill=draft)
        self.assertFalse(Position.objects.filter(code=f'S35-POS-{self.code_seq}').exists())
        approved = db_helpers.make_approved_skill(code='S35-BAD-REF', eval_ref='eval-missing.v9')
        result = self.hire(skill=approved)
        self.assertEqual(result.grant.status, GrantStatus.PENDING)
        outcome = attestation.reattestate(
            result.grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            idempotency_key='s35-bad-ref',
        )
        self.assertFalse(outcome.passed)
        self.assertTrue(all(c.status == fsm.CYCLE_BLOCKED for c in outcome.cycles))
        self.assertTrue(any('no_eval_run' in (c.result_reason or '') for c in outcome.cycles))

    def test_wrong_eval_ref_on_grant_is_blocked(self):
        result = self.hire()
        grant = result.grant
        make_scripted_run(grant.skill, result.position.primary_model)
        grant.refresh_from_db()
        grant.eval_ref = 'eval-wrong.v1'
        grant.save(update_fields=['eval_ref'])
        outcome = attestation.reattestate(
            grant, actor=self.admin, trigger=fsm.TRIGGER_MANUAL,
            idempotency_key='s35-wrong-ref',
        )
        self.assertFalse(outcome.passed)
        self.assertTrue(any('skill_eval_ref_mismatch' in (c.result_reason or '') for c in outcome.cycles))

    def test_owner_must_be_human_and_not_agent_position(self):
        with self.assertRaises(ValidationError):
            self.hire(owner_user=None)
        result = self.hire()
        from institute.domain.attestation import validate_human_owner
        self.assertFalse(validate_human_owner('').ok)
        self.assertFalse(validate_human_owner('agent:collector').ok)
        self.assertFalse(validate_human_owner(
            result.position.code, position_codes=(result.position.code,),
        ).ok)
        self.assertTrue(validate_human_owner(self.gip.username).ok)
        # Агентская должность не может быть владельцем-пользователем.
        with self.assertRaises(ValidationError):
            self.hire(position_code=self.next_code('S35-AGENT'), owner_user=result.position)


class S35AccessAuditTests(S35Base):
    def test_rbac_only_admin_gip_or_superuser(self):
        result = self.hire()
        for user in (self.developer, self.viewer):
            with self.subTest(role=user.userprofile.role):
                with self.assertRaises(PermissionDenied):
                    self.hire(actor=user, position_code=self.next_code('S35-DENY'))
                with self.assertRaises(PermissionDenied):
                    attestation.reattestate(result.grant, actor=user)
                with self.assertRaises(PermissionDenied):
                    attestation.change_position(result.position, actor=user, title='x')
                with self.assertRaises(PermissionDenied):
                    attestation.archive_position(result.position, actor=user)
        gip_result = self.hire(actor=self.gip)
        self.assertEqual(gip_result.grant.owner, self.gip.username)
        superuser = self._make_superuser()
        self.assertEqual(attestation.reattestate(result.grant, actor=superuser).status,
                         fsm.CYCLE_BLOCKED)

    def _make_superuser(self):
        from institute.tests.attestation_fixtures import make_user
        return make_user(f's35-root-{self.company.pk}', self.other_company, 'viewer', superuser=True)

    def test_foreign_company_and_position_are_denied(self):
        result = self.hire()
        with self.assertRaises(PermissionDenied):
            self.hire(actor=self.outsider, position_code=self.next_code('S35-FOREIGN'))
        for action in (
            lambda: attestation.reattestate(result.grant, actor=self.outsider),
            lambda: attestation.change_position(result.position, actor=self.outsider, title='x'),
            lambda: attestation.archive_position(result.position, actor=self.outsider),
            lambda: attestation.archive_grant(result.grant, actor=self.outsider),
            lambda: attestation.rollback_grant(result.grant, actor=self.outsider),
        ):
            with self.assertRaises(PermissionDenied):
                action()
        # Своя компания — но чужая выдача/должность: объект не раскрывается.
        self.assertEqual(result.position.status, 'trainee')
        self.assertEqual(result.grant.status, GrantStatus.PENDING)

    def test_events_are_append_only_and_contain_who_when_what_reason_result(self):
        result = self.hire(reason='Приказ о найме №1 (фикстура)')
        event = AttestationEvent.objects.filter(grant=result.grant, action='hired').first()
        self.assertIsNotNone(event)
        self.assertEqual(event.actor_id, self.admin.pk)
        self.assertEqual(event.actor_label, self.admin.username)
        self.assertEqual(event.company_id, self.company.pk)
        self.assertIn('Приказ о найме', event.reason)
        self.assertEqual(event.result, 'trainee')
        self.assertIsNotNone(event.created_at)
        payload = dict(event.payload)
        event.action = 'tampered'
        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            AttestationEvent.objects.filter(pk=event.pk).update(action='tampered')
        with self.assertRaises(ValidationError):
            AttestationEvent.objects.filter(pk=event.pk).delete()
        event.refresh_from_db()
        self.assertEqual(event.action, 'hired')
        self.assertEqual(dict(event.payload), payload)
        self.assertTrue(attestation.attestation_history(grant=result.grant).exists())

    def test_archive_position_and_grant_block_and_audit(self):
        result = self.activate()
        position, grant = result.position, result.grant
        archived = attestation.archive_position(
            position, actor=self.gip, reason='Ликвидация должности (фикстура)',
        )
        self.assertEqual(archived.status, 'archived')
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.ARCHIVED)
        actions = list(AttestationEvent.objects.filter(position=position).values_list('action', flat=True))
        self.assertIn('grant_archived', actions)
        self.assertIn('position_archived', actions)
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=archived, skill=grant.skill,
            )
        with self.assertRaises(ValidationError):
            attestation.archive_position(archived, actor=self.admin)
        # Архивная выдача не аттестуется повторно как активная.
        self.assertNotEqual(grant.status, GrantStatus.ACTIVE)

    def test_archive_grant_wrapper(self):
        result = self.activate()
        archived = attestation.archive_grant(result.grant, actor=self.admin, reason='Отзыв (фикстура)')
        self.assertEqual(archived.status, GrantStatus.ARCHIVED)
        self.assertEqual(archived.revoke_reason, 'Отзыв (фикстура)')
        self.assertTrue(AttestationEvent.objects.filter(action='grant_archived').exists())

    def test_s33_gate_respects_suspended_status(self):
        result = self.activate()
        grant = result.grant
        core = __import__(
            'institute.domain.services.attestation_core', fromlist=['suspend_grant'],
        )
        core.suspend_grant(grant, reason='Падение качества (фикстура)', actor=self.admin)
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.SUSPENDED)
        evidence = attestation_evidence(
            grant.skill, grant, model=result.position.primary_model,
            provider='gigachat', registry=load_registry(), position=result.position,
        )
        self.assertFalse(evidence.attested)
        self.assertEqual(evidence.reason, 'grant_not_active')
        with self.assertRaises(RouteDenied):
            route_for_task(
                task_stub(self.company.pk), purpose='skill_step',
                position=result.position, skill=grant.skill,
            )


class S35RegistryCompatTests(S35Base):
    def test_issue_grant_sets_owner_compat_and_suspended_status_valid(self):
        position = db_helpers.make_position(code='S35-COMPAT-POS')
        skill = db_helpers.make_approved_skill(code='S35-COMPAT-SKILL')
        grant = registry.issue_grant(
            position=position, skill=skill, granted_by='Тестовый Руководитель (фикстура)',
        )
        self.assertEqual(grant.owner, 'Тестовый Руководитель (фикстура)')
        self.assertEqual(grant.status, GrantStatus.PENDING)
        # Статус suspended допустим инвариантом и БД-констрейнтом.
        config = __import__('institute.domain.invariants', fromlist=['GrantConfig']).GrantConfig(
            position_code=position.code, skill_code=skill.code, skill_version=skill.version,
            status='suspended', granted_by=grant.granted_by,
            attested_at=grant.attested_at, attested_by=grant.attested_by,
            attestation_ref=grant.attestation_ref, eval_ref=grant.eval_ref,
        )
        violations = __import__('institute.domain.invariants', fromlist=['validate_grant']).validate_grant(
            config, __import__('institute.domain.services.snapshots', fromlist=['skill_config']).skill_config(skill),
            __import__('institute.domain.services.snapshots', fromlist=['position_config']).position_config(position),
        )
        self.assertFalse([v for v in violations if v.field == 'status'])
