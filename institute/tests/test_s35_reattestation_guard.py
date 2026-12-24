"""S-35 (M-1): реаттестация не воскрешает исторические/архивные/вытесненные
выдачи и не отзывает активную более новую версию; откат — только к валидной
предыдущей версии. Синтетические фикстуры, без реального LLM/сети."""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError

from institute.domain import attestation as fsm
from institute.domain.attestation_models import AttestationCycle, AttestationEvent
from institute.domain.models import GrantStatus, SkillGrant
from institute.domain.services import registry
from institute.domain.services.attestation import AttestationBlocked
from institute.domain.services.llm_routing_gate import route_for_task
from institute.tests.attestation_fixtures import (
    S35Base,
    attestation,
    make_scripted_run,
    task_stub,
)


class ReattestationGuardTests(S35Base):
    def _activate_v2(self):
        """v1 active → перевод на v2 → PASS по обеим моделям → v2 active, v1 revoked."""
        r1 = self.activate()
        v1 = r1.grant
        v2 = registry.approve_skill(
            registry.new_skill_version(self.skill, changelog='v2 guard fixture'),
            eval_ref=self.skill.eval_ref,
        )
        results = attestation.transfer_skill_version(
            actor=self.admin, skill=self.skill, new_skill=v2, position=r1.position,
            reason='Перевод на v2 (фикстура)',
        )
        self.assertFalse(results[0].passed)
        make_scripted_run(v2, r1.position.primary_model, passed=True)
        make_scripted_run(v2, r1.position.fallback_model, passed=True)
        v1.refresh_from_db()
        v2_grant = SkillGrant.objects.get(position=r1.position, skill=v2)
        self.assertEqual(v1.status, GrantStatus.REVOKED)
        self.assertEqual(v2_grant.status, GrantStatus.ACTIVE)
        return r1.position, v1, v2_grant

    def _snapshot(self, *grants):
        return {
            grant.pk: {
                'status': grant.status,
                'attestation_status': grant.attestation_status,
                'attestation_ref': grant.attestation_ref,
                'attested_at': grant.attested_at,
                'revoked_at': grant.revoked_at,
                'revoked_by': grant.revoked_by,
                'revoke_reason': grant.revoke_reason,
                'updated_at': grant.updated_at,
            }
            for grant in grants
        }

    def test_reattestate_revoked_is_refused_and_active_newer_untouched(self):
        position, v1, v2 = self._activate_v2()
        before = self._snapshot(v1, v2)
        cycles_before = AttestationCycle.objects.filter(grant__in=[v1, v2]).count()
        events_before = AttestationEvent.objects.filter(grant_id__in=[v1.pk, v2.pk]).count()

        for trigger in (fsm.TRIGGER_MANUAL, fsm.TRIGGER_PERIODIC):
            with self.assertRaises(AttestationBlocked) as ctx:
                attestation.reattestate(v1, actor=self.admin, trigger=trigger, reason='нельзя')
            self.assertIn('grant_revoked', str(ctx.exception))

        # То же через management-команду: структурированный отказ, не no-op success.
        with self.assertRaises(CommandError):
            call_command(
                'institute_attestation', '--grant-id', str(v1.pk), '--reattestate',
                '--actor', self.admin.username, '--use-current-evidence',
                stdout=StringIO(),
            )
        v1.refresh_from_db(); v2.refresh_from_db()
        self.assertEqual(self._snapshot(v1, v2), before)
        self.assertEqual(v2.status, GrantStatus.ACTIVE)
        self.assertEqual(v1.status, GrantStatus.REVOKED)
        self.assertEqual(AttestationCycle.objects.filter(grant__in=[v1, v2]).count(), cycles_before)
        self.assertEqual(
            AttestationEvent.objects.filter(grant_id__in=[v1.pk, v2.pk]).count(), events_before,
        )
        # Актуальная v2 по-прежнему допускает исполнение.
        decision = route_for_task(
            task_stub(self.company.pk), purpose='skill_step',
            position=position, skill=v2.skill,
        )
        self.assertEqual(decision.model, position.primary_model)

    def test_reattestate_archived_and_direct_activation_are_refused(self):
        result = self.activate()
        grant = result.grant
        attestation.archive_grant(grant, actor=self.admin, reason='архив (фикстура)')
        grant.refresh_from_db()
        before = self._snapshot(grant)
        cycles_before = AttestationCycle.objects.filter(grant=grant).count()
        events_before = AttestationEvent.objects.filter(grant_id=grant.pk).count()

        with self.assertRaises(AttestationBlocked) as ctx:
            attestation.reattestate(grant, actor=self.admin, reason='нельзя')
        self.assertIn('grant_archived', str(ctx.exception))
        # Прямой вызов ядра в обход reattestate тоже не воскрешает архивную.
        from institute.domain.services.attestation_core import activate_grant

        with self.assertRaises(AttestationBlocked):
            activate_grant(grant, actor=self.admin, reason='нельзя')
        grant.refresh_from_db()
        self.assertEqual(self._snapshot(grant), before)
        self.assertEqual(grant.status, GrantStatus.ARCHIVED)
        self.assertEqual(AttestationCycle.objects.filter(grant=grant).count(), cycles_before)
        self.assertEqual(AttestationEvent.objects.filter(grant_id=grant.pk).count(), events_before)

    def test_reattestate_superseded_older_open_is_refused(self):
        r1 = self.activate()
        v1 = r1.grant
        v2 = registry.approve_skill(
            registry.new_skill_version(self.skill, changelog='v2 fixture'),
            eval_ref=self.skill.eval_ref,
        )
        results = attestation.transfer_skill_version(
            actor=self.admin, skill=self.skill, new_skill=v2, position=r1.position,
            reason='Перевод на v2 (фикстура)',
        )
        self.assertFalse(results[0].passed)
        v1.refresh_from_db()
        v2_grant = SkillGrant.objects.get(position=r1.position, skill=v2)
        self.assertEqual(v1.status, GrantStatus.SUSPENDED)
        self.assertEqual(v2_grant.status, GrantStatus.PENDING)
        before = self._snapshot(v1, v2_grant)
        cycles_before = AttestationCycle.objects.filter(grant__in=[v1, v2_grant]).count()
        events_before = AttestationEvent.objects.filter(grant_id__in=[v1.pk, v2_grant.pk]).count()

        with self.assertRaises(AttestationBlocked) as ctx:
            attestation.reattestate(v1, actor=self.admin, reason='старая v1 (нельзя)')
        self.assertIn('grant_superseded', str(ctx.exception))
        v1.refresh_from_db(); v2_grant.refresh_from_db()
        self.assertEqual(self._snapshot(v1, v2_grant), before)
        self.assertEqual(v1.status, GrantStatus.SUSPENDED)
        self.assertEqual(v2_grant.status, GrantStatus.PENDING)
        self.assertEqual(AttestationCycle.objects.filter(grant__in=[v1, v2_grant]).count(), cycles_before)
        self.assertEqual(
            AttestationEvent.objects.filter(grant_id__in=[v1.pk, v2_grant.pk]).count(), events_before,
        )

    def test_rollback_refuses_archived_target_and_keeps_current_active(self):
        position, v1, v2 = self._activate_v2()
        attestation.archive_grant(v1, actor=self.admin, reason='архив (фикстура)')
        v1.refresh_from_db(); v2.refresh_from_db()
        before = self._snapshot(v1, v2)
        with self.assertRaises(AttestationBlocked) as ctx:
            attestation.rollback_grant(v2, actor=self.admin, target_grant=v1)
        self.assertIn('Архивная', str(ctx.exception))
        v1.refresh_from_db(); v2.refresh_from_db()
        self.assertEqual(self._snapshot(v1, v2), before)
        self.assertEqual(v2.status, GrantStatus.ACTIVE)
        self.assertEqual(v1.status, GrantStatus.ARCHIVED)
