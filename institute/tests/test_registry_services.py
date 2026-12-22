"""S-11: сервисы реестров — должности, версии скиллов, выдачи, матрица, валидатор."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from institute.domain.invariants import InvariantViolation, validate_grant
from institute.domain.models import (
    GrantStatus,
    ImmutableSkillError,
    Position,
    Skill,
    SkillGrant,
    SkillStatus,
)
from institute.domain.services import registry
from institute.domain.services.snapshots import grant_config, position_config, skill_config
from institute.tests import db_helpers

EVAL_V2 = 'eval://test-fixture/v2'


def codes_of(exc: InvariantViolation) -> set[str]:
    return set(exc.codes)


class PositionServiceTests(TestCase):
    def test_create_position_persists_valid_configuration(self):
        position = db_helpers.make_position()
        position.refresh_from_db()
        self.assertEqual(position.status, 'active')
        self.assertEqual(position.change_status, 'none')
        self.assertEqual(position.task_cost_limit, Decimal('100.00'))
        self.assertEqual(position.parallel_tasks, 2)
        self.assertEqual(position.tools, db_helpers.position_kwargs()['tools'])

    def test_create_position_rejects_missing_limits_and_model(self):
        with self.assertRaises(InvariantViolation) as ctx:
            registry.create_position(**db_helpers.position_kwargs(
                task_cost_limit=None, task_time_limit_seconds=None,
                parallel_tasks=None, primary_model='',
            ))
        self.assertTrue({
            'cost_limit_missing', 'time_limit_missing', 'parallel_limit_missing',
            'model_missing',
        } <= codes_of(ctx.exception))
        self.assertFalse(Position.objects.exists())

    def test_create_position_rejects_empty_tool_name(self):
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_position(tools=['mcp-sod.read', ''])
        self.assertIn('tool_declaration_invalid', codes_of(ctx.exception))

    def test_position_change_status_cannot_be_set_by_service(self):
        # Полномочие «менять статусы» не принимается сервисом вовсе (И1).
        with self.assertRaises(TypeError):
            db_helpers.make_position(change_status='change_status')

    def test_update_position_rejects_unknown_field(self):
        position = db_helpers.make_position()
        with self.assertRaises(ValueError):
            registry.update_position(position, change_status='write')

    def test_model_change_does_not_touch_skills_or_grants(self):
        position = db_helpers.make_position()
        skill = db_helpers.make_approved_skill()
        grant = db_helpers.make_active_grant(position, skill)
        skill_before = db_helpers.skill_snapshot(skill.pk)
        grant_before = db_helpers.grant_snapshot(grant.pk)
        matrix_before = registry.instruction_matrix()

        registry.update_position(
            position, primary_model='test-model-primary-2',
            fallback_model='test-model-fallback-2',
        )

        self.assertEqual(skill.steps.count(), 2)
        self.assertEqual(db_helpers.skill_snapshot(skill.pk), skill_before)
        self.assertEqual(db_helpers.grant_snapshot(grant.pk), grant_before)
        self.assertEqual(registry.instruction_matrix(), matrix_before)
        self.assertEqual(registry.validate_institute(), [])

    def test_update_position_validates_before_save(self):
        position = db_helpers.make_position()
        with self.assertRaises(InvariantViolation) as ctx:
            registry.update_position(position, primary_model='')
        self.assertIn('model_missing', codes_of(ctx.exception))
        position.refresh_from_db()
        self.assertEqual(position.primary_model, 'test-model-primary')


class SkillServiceTests(TestCase):
    def test_create_skill_version_defaults_to_first_draft(self):
        skill = db_helpers.make_skill()
        skill.refresh_from_db()
        self.assertEqual(skill.version, 1)
        self.assertEqual(skill.status, SkillStatus.DRAFT)
        self.assertEqual(skill.eval_ref, '')
        steps = list(skill.steps.order_by('order'))
        self.assertEqual([s.step_id for s in steps], ['s1', 's2'])
        self.assertEqual([s.order for s in steps], [0, 1])
        self.assertEqual(steps[1].prompt_ref, 'TEST-SKILL-01/s2-v1')
        self.assertTrue(steps[1].requires_citations)

    def test_second_draft_of_same_code_is_rejected(self):
        db_helpers.make_skill()
        with self.assertRaises(ValidationError):
            db_helpers.make_skill()

    def test_create_skill_version_validation(self):
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_skill(owner='')
        self.assertIn('skill_owner_missing', codes_of(ctx.exception))
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_skill(steps=[])
        self.assertIn('skill_steps_missing', codes_of(ctx.exception))
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_skill(steps=[
                {'step_id': 's1', 'kind': 'llm', 'prompt_ref': ''},
            ])
        self.assertIn('step_prompt_ref_missing', codes_of(ctx.exception))
        self.assertFalse(Skill.objects.exists())

    def test_explicit_version_is_for_new_record_only(self):
        skill = db_helpers.make_skill(version=4)
        self.assertEqual(skill.version, 4)
        with self.assertRaises(ValidationError):
            db_helpers.make_skill(version=4, title='Другой')

    def test_approve_requires_eval_ref(self):
        skill = db_helpers.make_skill()
        with self.assertRaises(InvariantViolation) as ctx:
            registry.approve_skill(skill)
        self.assertIn('skill_eval_ref_missing', codes_of(ctx.exception))
        skill.refresh_from_db()
        self.assertEqual(skill.status, SkillStatus.DRAFT)
        skill = registry.approve_skill(skill, eval_ref='  eval://test-fixture/v1  ')
        skill.refresh_from_db()
        self.assertEqual(skill.status, SkillStatus.APPROVED)
        self.assertEqual(skill.eval_ref, 'eval://test-fixture/v1')
        with self.assertRaises(ValidationError):
            registry.approve_skill(skill)

    def test_update_draft_edits_fields_and_replaces_steps(self):
        skill = db_helpers.make_skill()
        registry.update_skill_draft(
            skill,
            title='Черновик v1: уточнено',
            owner='Тестовый Владелец 2 (фикстура)',
            inputs=['document_version', 'issue'],
            steps=[
                {'step_id': 's1', 'kind': 'deterministic', 'action': 'parse_section_index'},
                {'step_id': 's3', 'kind': 'llm', 'prompt_ref': 'TEST-SKILL-01/s3-v1'},
            ],
        )
        skill.refresh_from_db()
        self.assertEqual(skill.title, 'Черновик v1: уточнено')
        self.assertEqual(skill.owner, 'Тестовый Владелец 2 (фикстура)')
        self.assertEqual(skill.inputs, ['document_version', 'issue'])
        self.assertEqual(list(skill.steps.values_list('step_id', flat=True)), ['s1', 's3'])

    def test_update_draft_rejects_unknown_field_and_invalid_steps(self):
        skill = db_helpers.make_skill()
        with self.assertRaises(ValueError):
            registry.update_skill_draft(skill, eval_ref='x')
        with self.assertRaises(InvariantViolation) as ctx:
            registry.update_skill_draft(skill, steps=[])
        self.assertIn('skill_steps_missing', codes_of(ctx.exception))
        self.assertEqual(skill.steps.count(), 2)

    def test_update_approved_version_is_rejected(self):
        skill = db_helpers.make_approved_skill()
        with self.assertRaises(ImmutableSkillError):
            registry.update_skill_draft(skill, title='Нельзя')
        skill.refresh_from_db()
        self.assertEqual(skill.title, 'Тестовый скилл (фикстура)')

    def test_new_skill_version_copies_steps_as_draft_without_eval(self):
        v1 = db_helpers.make_approved_skill()
        v2 = registry.new_skill_version(v1, changelog='v2: тестовая правка')
        self.assertEqual(v2.version, 2)
        self.assertEqual(v2.status, SkillStatus.DRAFT)
        self.assertEqual(v2.eval_ref, '')
        self.assertEqual(v2.owner, v1.owner)
        self.assertEqual(
            list(v2.steps.order_by('order').values_list('step_id', 'prompt_ref')),
            list(v1.steps.order_by('order').values_list('step_id', 'prompt_ref')),
        )
        with self.assertRaises(ValidationError):
            registry.new_skill_version(v1)
        # Утверждённая v1 не изменилась.
        v1.refresh_from_db()
        self.assertEqual(v1.status, SkillStatus.APPROVED)

    def test_retire_revokes_open_grants_and_keeps_valid_configuration(self):
        position = db_helpers.make_position()
        skill = db_helpers.make_approved_skill()
        active = db_helpers.make_active_grant(position, skill)
        other_position = db_helpers.make_position(code='TEST-POS-02')
        pending = db_helpers.make_grant(other_position, skill)
        retired = registry.retire_skill(skill, by='Тестовый Администратор (фикстура)')
        self.assertEqual(retired.status, SkillStatus.RETIRED)
        for grant_id in (active.pk, pending.pk):
            grant = SkillGrant.objects.get(pk=grant_id)
            self.assertEqual(grant.status, GrantStatus.REVOKED)
            self.assertIsNotNone(grant.revoked_at)
            self.assertEqual(grant.revoked_by, 'Тестовый Администратор (фикстура)')
            self.assertTrue(grant.revoke_reason)
        self.assertEqual(registry.instruction_matrix(), [])
        self.assertEqual(registry.validate_institute(), [])
        with self.assertRaises(ValidationError):
            registry.retire_skill(retired)

    def test_retire_draft_is_rejected(self):
        skill = db_helpers.make_skill()
        with self.assertRaises(ValidationError):
            registry.retire_skill(skill)


class GrantServiceTests(TestCase):
    def setUp(self):
        self.position = db_helpers.make_position()
        self.skill = db_helpers.make_approved_skill()

    def test_issue_pending_grant(self):
        grant = db_helpers.make_grant(self.position, self.skill)
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.PENDING)
        self.assertIsNone(grant.attested_at)
        self.assertEqual(grant.granted_by, 'Тестовый Руководитель (фикстура)')
        self.assertEqual(registry.instruction_matrix(), [])
        self.assertEqual(registry.pending_grants(), [{
            'position': 'TEST-POS-01', 'skill': 'TEST-SKILL-01',
            'version': 1, 'status': 'pending',
        }])
        self.assertEqual(registry.validate_institute(), [])

    def test_one_instruction_many_positions(self):
        other = db_helpers.make_position(code='TEST-POS-02')
        g1 = db_helpers.make_active_grant(self.position, self.skill)
        g2 = db_helpers.make_active_grant(other, self.skill)
        self.assertEqual(g1.skill_id, g2.skill_id)
        matrix = {row['position']: row for row in registry.instruction_matrix()}
        self.assertEqual(set(matrix), {'TEST-POS-01', 'TEST-POS-02'})
        for row in matrix.values():
            self.assertEqual(row['skills']['TEST-SKILL-01'], {'version': 1, 'status': 'active'})
        self.assertEqual(registry.validate_institute(), [])

    def test_grant_on_draft_version_is_rejected(self):
        draft = db_helpers.make_skill(code='TEST-SKILL-02')
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_grant(self.position, draft)
        self.assertIn('grant_skill_not_approved', codes_of(ctx.exception))
        self.assertFalse(SkillGrant.objects.exists())

    def test_active_grant_without_attestation_is_rejected(self):
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_grant(self.position, self.skill, status='active')
        self.assertIn('grant_unattested', codes_of(ctx.exception))

    def test_grant_without_granted_by_is_rejected(self):
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_grant(self.position, self.skill, granted_by='  ')
        self.assertIn('grant_granted_by_missing', codes_of(ctx.exception))

    def test_attestation_eval_must_match_skill_version(self):
        grant = db_helpers.make_grant(self.position, self.skill)
        with self.assertRaises(InvariantViolation) as ctx:
            registry.attest_grant(
                grant, attested_by='Тестовый Аттестатор (фикстура)',
                attestation_ref='attestation://test-fixture/v1',
                eval_ref='eval://other-set/v9',
            )
        self.assertIn('grant_attestation_eval_mismatch', codes_of(ctx.exception))
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.PENDING)

    def test_attest_supersedes_previous_active_version(self):
        v1_grant = db_helpers.make_active_grant(self.position, self.skill)
        v2 = registry.new_skill_version(self.skill)
        registry.update_skill_draft(v2, steps=[
            {'step_id': 's1', 'kind': 'deterministic', 'action': 'parse_section_index'},
            {'step_id': 's2', 'kind': 'llm', 'prompt_ref': 'TEST-SKILL-01/s2-v2'},
        ])
        registry.approve_skill(v2, eval_ref=EVAL_V2)
        pending_v2 = db_helpers.make_grant(self.position, v2)
        # Пока v2 не аттестована, матрица допусков — по-прежнему v1.
        matrix = registry.instruction_matrix()
        self.assertEqual(matrix[0]['skills']['TEST-SKILL-01'], {'version': 1, 'status': 'active'})
        self.assertEqual(len(registry.pending_grants()), 1)

        v2_grant = registry.attest_grant(
            pending_v2, attested_by='Тестовый Аттестатор (фикстура)',
            attestation_ref='attestation://test-fixture/v2', eval_ref=EVAL_V2,
        )
        v2_grant.refresh_from_db()
        v1_grant.refresh_from_db()
        self.assertEqual(v2_grant.status, GrantStatus.ACTIVE)
        self.assertEqual(v2_grant.eval_ref, EVAL_V2)
        self.assertEqual(v1_grant.status, GrantStatus.REVOKED)
        self.assertIn('v2', v1_grant.revoke_reason)
        matrix = registry.instruction_matrix()
        self.assertEqual(matrix[0]['skills']['TEST-SKILL-01'], {'version': 2, 'status': 'active'})
        self.assertEqual(registry.validate_institute(), [])

    def test_attest_requires_pending_grant(self):
        grant = db_helpers.make_active_grant(self.position, self.skill)
        with self.assertRaises(ValidationError):
            registry.attest_grant(
                grant, attested_by='x', attestation_ref='y', eval_ref=db_helpers.EVAL_REF,
            )

    def test_duplicate_grant_of_same_version_is_rejected(self):
        db_helpers.make_grant(self.position, self.skill)
        with self.assertRaises(ValidationError):
            db_helpers.make_grant(self.position, self.skill)

    def test_grant_to_archived_position_is_rejected(self):
        archived = db_helpers.make_position(code='TEST-POS-ARCH', status='archived')
        with self.assertRaises(InvariantViolation) as ctx:
            db_helpers.make_grant(archived, self.skill)
        self.assertIn('grant_position_archived', codes_of(ctx.exception))

    def test_revoke_and_archive(self):
        grant = db_helpers.make_grant(self.position, self.skill)
        registry.revoke_grant(grant, by='Тестовый Руководитель (фикстура)', reason='тест')
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.REVOKED)
        self.assertEqual(grant.revoked_by, 'Тестовый Руководитель (фикстура)')
        self.assertEqual(grant.revoke_reason, 'тест')
        with self.assertRaises(ValidationError):
            registry.revoke_grant(grant, by='x')
        registry.archive_grant(grant, by='Тестовый Администратор (фикстура)')
        grant.refresh_from_db()
        self.assertEqual(grant.status, GrantStatus.ARCHIVED)
        with self.assertRaises(ValidationError):
            registry.archive_grant(grant, by='x')
        self.assertEqual(registry.instruction_matrix(), [])


class MatrixAndValidatorTests(TestCase):
    def test_matrix_is_derived_from_grants_not_stored(self):
        self.assertEqual(registry.instruction_matrix(), [])
        position = db_helpers.make_position()
        skill = db_helpers.make_approved_skill()
        grant = db_helpers.make_active_grant(position, skill)
        self.assertEqual(registry.instruction_matrix(), [{
            'position': 'TEST-POS-01',
            'title': 'Тестовая должность (фикстура)',
            'skills': {'TEST-SKILL-01': {'version': 1, 'status': 'active'}},
        }])
        registry.revoke_grant(grant, by='Тестовый Руководитель (фикстура)')
        self.assertEqual(registry.instruction_matrix(), [])

    def test_matrix_cells_match_validator(self):
        p1 = db_helpers.make_position()
        p2 = db_helpers.make_position(code='TEST-POS-02')
        skill = db_helpers.make_approved_skill()
        db_helpers.make_active_grant(p1, skill)
        db_helpers.make_active_grant(p2, skill)
        self.assertEqual(registry.validate_institute(), [])

        matrix = registry.instruction_matrix()
        active_grants = list(
            SkillGrant.objects.filter(status=GrantStatus.ACTIVE).select_related('skill', 'position')
        )
        self.assertEqual(sum(len(row['skills']) for row in matrix), len(active_grants))
        for row in matrix:
            for code, cell in row['skills'].items():
                grant = next(
                    g for g in active_grants
                    if g.position.code == row['position'] and g.skill.code == code
                )
                self.assertEqual(cell['version'], grant.skill.version)
                self.assertEqual(cell['status'], 'active')
                violations = validate_grant(
                    grant_config(grant),
                    skill_config(grant.skill),
                    position_config(grant.position),
                )
                self.assertEqual(violations, [])

    def test_validator_catches_duplicate_active_versions_bypassing_service(self):
        position = db_helpers.make_position()
        v1 = db_helpers.make_approved_skill()
        db_helpers.make_active_grant(position, v1)
        v2 = registry.new_skill_version(v1)
        registry.approve_skill(v2, eval_ref=EVAL_V2)
        pending_v2 = db_helpers.make_grant(position, v2)
        # Обход сервиса/clean прямым UPDATE (save_base): DB-констрейнты
        # проходят, но И6 (дубль active-версий) нарушается. QuerySet.update
        # теперь запрещён модельным барьером (см. test_registry_models).
        pending_v2.status = GrantStatus.ACTIVE
        pending_v2.attested_at = timezone.now()
        pending_v2.attested_by = 'Обход (фикстура)'
        pending_v2.attestation_ref = 'attestation://bypass'
        pending_v2.eval_ref = EVAL_V2
        pending_v2.save_base()
        codes = {v.code for v in registry.validate_institute()}
        self.assertIn('grant_duplicate_active', codes)

    def test_validator_reports_skill_violations_bypassing_service(self):
        position = db_helpers.make_position()
        draft = db_helpers.make_skill(code='TEST-SKILL-02')
        # Прямой ORM-обход: у черновика удалены шаги (DB это не запрещает).
        draft.steps.all().delete()
        codes = {v.code for v in registry.validate_institute()}
        self.assertIn('skill_steps_missing', codes)
        self.assertTrue(Position.objects.filter(pk=position.pk).exists())
