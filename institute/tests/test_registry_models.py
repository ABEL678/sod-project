"""S-11: модели реестров — ограничения БД, неизменяемость утверждённых версий, админка."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from institute.admin import SkillAdmin, SkillStepInline
from institute.domain.models import (
    GrantStatus,
    ImmutableSkillError,
    Position,
    PositionStatus,
    Skill,
    SkillGrant,
    SkillStatus,
    SkillStep,
)
from institute.domain.services import registry
from institute.tests import db_helpers

User = get_user_model()


class _MessagesStub:
    def __init__(self):
        self.items = []

    def add(self, level, message, extra_tags=''):
        self.items.append((level, message))


class PositionModelTests(TestCase):
    def _raw_position(self, **overrides):
        data = db_helpers.position_kwargs()
        data.update(overrides)
        return Position.objects.create(**data)

    def test_change_status_defaults_to_none_and_is_db_constrained(self):
        position = self._raw_position()
        self.assertEqual(position.change_status, 'none')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._raw_position(code='TEST-POS-BAD', change_status='change_status')

    def test_status_is_constrained(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._raw_position(code='TEST-POS-BAD', status='fired')

    def test_limits_must_be_positive_when_set(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._raw_position(code='TEST-POS-BAD', task_cost_limit=Decimal('0'))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._raw_position(code='TEST-POS-BAD', parallel_tasks=0)

    def test_code_is_unique(self):
        self._raw_position()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._raw_position()

    def test_full_clean_rejects_invalid_configuration(self):
        position = Position(**db_helpers.position_kwargs(primary_model='', task_cost_limit=None))
        with self.assertRaises(ValidationError) as ctx:
            position.full_clean()
        self.assertIn('primary_model', ctx.exception.message_dict)
        self.assertIn('task_cost_limit', ctx.exception.message_dict)

    def test_limits_may_be_null_in_db_but_validator_rejects(self):
        position = self._raw_position(code='TEST-POS-NOLIMITS', task_cost_limit=None)
        self.assertIsNone(position.task_cost_limit)
        codes = {v.code for v in registry.validate_institute()}
        self.assertIn('cost_limit_missing', codes)


class SkillModelTests(TestCase):
    def test_approved_requires_eval_ref_in_db(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Skill.objects.create(
                    code='TEST-SKILL-BAD', version=1, title='x',
                    status=SkillStatus.APPROVED, owner='Тестовый Владелец (фикстура)',
                    eval_ref='',
                )

    def test_owner_is_required_in_db(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Skill.objects.create(code='TEST-SKILL-BAD', version=1, title='x', owner='')

    def test_code_version_is_unique(self):
        db_helpers.make_skill()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Skill.objects.create(
                    code='TEST-SKILL-01', version=1, title='dup', owner='x',
                )

    def test_step_kind_constraints(self):
        skill = Skill.objects.create(
            code='TEST-SKILL-RAW', version=1, title='x', owner='Тестовый Владелец (фикстура)',
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SkillStep.objects.create(skill=skill, step_id='s1', kind='llm', prompt_ref='')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SkillStep.objects.create(
                    skill=skill, step_id='s2', kind='deterministic', action='',
                )

    def test_full_clean_draft_rejects_missing_owner_and_steps(self):
        skill = Skill(code='TEST-SKILL-X', version=1, title='x', owner='')
        with self.assertRaises(ValidationError) as ctx:
            skill.full_clean()
        self.assertIn('owner', ctx.exception.message_dict)
        self.assertIn('steps', ctx.exception.message_dict)

    def test_full_clean_approved_rejects_missing_eval_ref(self):
        skill = db_helpers.make_skill()
        skill.status = SkillStatus.APPROVED
        skill.eval_ref = ''
        with self.assertRaises(ValidationError) as ctx:
            skill.full_clean()
        self.assertIn('eval_ref', ctx.exception.message_dict)

    def test_approved_version_is_immutable_for_fields(self):
        skill = db_helpers.make_approved_skill()
        before = db_helpers.skill_snapshot(skill.pk)
        skill.title = 'Изменённый заголовок'
        with self.assertRaises(ImmutableSkillError):
            skill.save()
        skill.refresh_from_db()
        self.assertEqual(db_helpers.skill_snapshot(skill.pk), before)

    def test_approved_version_cannot_return_to_draft(self):
        skill = db_helpers.make_approved_skill()
        skill.status = SkillStatus.DRAFT
        with self.assertRaises(ImmutableSkillError):
            skill.save()
        skill.refresh_from_db()
        self.assertEqual(skill.status, SkillStatus.APPROVED)

    def test_approved_version_cannot_be_deleted(self):
        skill = db_helpers.make_approved_skill()
        with self.assertRaises(ImmutableSkillError):
            with transaction.atomic():
                skill.delete()
        self.assertTrue(Skill.objects.filter(pk=skill.pk).exists())

    def test_approved_steps_cannot_be_changed_added_or_deleted(self):
        skill = db_helpers.make_approved_skill()
        step = skill.steps.get(step_id='s2')
        step.prompt_ref = 'TEST-SKILL-01/s2-v999'
        with self.assertRaises(ImmutableSkillError):
            step.save()
        with self.assertRaises(ImmutableSkillError):
            SkillStep.objects.create(
                skill=skill, step_id='s9', kind='deterministic', action='parse_section_index',
            )
        with self.assertRaises(ImmutableSkillError):
            with transaction.atomic():
                step.delete()
        with self.assertRaises(ImmutableSkillError):
            with transaction.atomic():
                SkillStep.objects.filter(skill=skill).delete()
        skill.refresh_from_db()
        self.assertEqual(skill.steps.count(), 2)

    def test_retired_version_is_immutable_and_undeletable(self):
        skill = db_helpers.make_approved_skill()
        registry.retire_skill(skill, by='Тестовый Администратор (фикстура)')
        skill.refresh_from_db()
        self.assertEqual(skill.status, SkillStatus.RETIRED)
        skill.title = 'Изменённый заголовок'
        with self.assertRaises(ImmutableSkillError):
            skill.save()
        with self.assertRaises(ImmutableSkillError):
            with transaction.atomic():
                Skill.objects.filter(pk=skill.pk).delete()

    def test_draft_is_editable(self):
        skill = db_helpers.make_skill()
        skill.title = 'Черновик: уточнённый заголовок'
        skill.save()
        skill.refresh_from_db()
        self.assertEqual(skill.title, 'Черновик: уточнённый заголовок')
        step = skill.steps.get(step_id='s2')
        step.description = 'Уточнено в черновике'
        step.save()

    def test_approved_skill_cannot_be_changed_via_queryset_or_bulk(self):
        skill = db_helpers.make_approved_skill()
        before = db_helpers.skill_snapshot(skill.pk)
        with self.assertRaises(ValidationError):
            Skill.objects.filter(pk=skill.pk).update(title='Обход (фикстура)')
        with self.assertRaises(ValidationError):
            Skill._base_manager.filter(pk=skill.pk).update(title='Обход (фикстура)')
        skill.title = 'Обход (фикстура)'
        with self.assertRaises(ValidationError):
            Skill.objects.bulk_update([skill], ['title'])
        with self.assertRaises(ValidationError):
            Skill.objects.bulk_create([Skill(
                code='TEST-SKILL-BULK', version=1, title='x',
                owner='Тестовый Владелец (фикстура)',
                status=SkillStatus.APPROVED, eval_ref=db_helpers.EVAL_REF,
            )])
        self.assertEqual(db_helpers.skill_snapshot(skill.pk), before)
        self.assertFalse(Skill.objects.filter(code='TEST-SKILL-BULK').exists())

    def test_steps_of_approved_skill_cannot_be_changed_via_queryset_or_bulk(self):
        skill = db_helpers.make_approved_skill()
        step = skill.steps.get(step_id='s2')
        with self.assertRaises(ValidationError):
            SkillStep.objects.filter(pk=step.pk).update(
                prompt_ref='TEST-SKILL-01/s2-v999',
            )
        step.prompt_ref = 'TEST-SKILL-01/s2-v999'
        with self.assertRaises(ValidationError):
            SkillStep.objects.bulk_update([step], ['prompt_ref'])
        with self.assertRaises(ValidationError):
            SkillStep.objects.bulk_create([SkillStep(
                skill=skill, step_id='s9', kind='deterministic',
                action='parse_section_index',
            )])
        step.refresh_from_db()
        self.assertEqual(step.prompt_ref, 'TEST-SKILL-01/s2-v1')
        self.assertFalse(SkillStep.objects.filter(skill=skill, step_id='s9').exists())


class SkillGrantModelTests(TestCase):
    def setUp(self):
        self.position = db_helpers.make_position()
        self.skill = db_helpers.make_approved_skill()

    def test_active_requires_attestation_in_db(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SkillGrant.objects.create(
                    position=self.position, skill=self.skill, status=GrantStatus.ACTIVE,
                    granted_by='Тестовый Руководитель (фикстура)',
                )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SkillGrant.objects.create(
                    position=self.position, skill=self.skill, status=GrantStatus.PENDING,
                    granted_by='',
                )

    def test_position_skill_pair_is_unique(self):
        db_helpers.make_grant(self.position, self.skill)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SkillGrant.objects.create(
                    position=self.position, skill=self.skill, status=GrantStatus.PENDING,
                    granted_by='Тестовый Руководитель (фикстура)',
                )

    def test_full_clean_rejects_active_without_attestation(self):
        grant = SkillGrant(
            position=self.position, skill=self.skill, status=GrantStatus.ACTIVE,
            granted_by='Тестовый Руководитель (фикстура)',
        )
        with self.assertRaises(ValidationError) as ctx:
            grant.full_clean()
        self.assertIn('attested_at', ctx.exception.message_dict)

    def test_full_clean_rejects_grant_on_draft_version(self):
        draft = db_helpers.make_skill(code='TEST-SKILL-02')
        grant = SkillGrant(
            position=self.position, skill=draft, status=GrantStatus.PENDING,
            granted_by='Тестовый Руководитель (фикстура)',
        )
        with self.assertRaises(ValidationError) as ctx:
            grant.full_clean()
        self.assertIn('skill', ctx.exception.message_dict)

    def test_full_clean_accepts_valid_pending_grant(self):
        grant = db_helpers.make_grant(self.position, self.skill)
        grant.full_clean()

    def test_registry_rows_are_protected_from_delete(self):
        grant = db_helpers.make_active_grant(self.position, self.skill)
        self.assertTrue(grant.pk)
        with self.assertRaises(ProtectedError):
            self.position.delete()
        with self.assertRaises(ProtectedError):
            self.skill.delete()

    def test_grant_cannot_be_changed_via_queryset_or_bulk(self):
        grant = db_helpers.make_grant(self.position, self.skill)
        before = db_helpers.grant_snapshot(grant.pk)
        with self.assertRaises(ValidationError):
            SkillGrant.objects.filter(pk=grant.pk).update(
                status=GrantStatus.ACTIVE, attested_at=timezone.now(),
                attested_by='Обход (фикстура)',
                attestation_ref='attestation://bypass',
                eval_ref=db_helpers.EVAL_REF,
            )
        with self.assertRaises(ValidationError):
            SkillGrant._base_manager.filter(pk=grant.pk).update(
                status=GrantStatus.ACTIVE,
            )
        grant.status = GrantStatus.ACTIVE
        grant.attested_at = timezone.now()
        grant.attested_by = 'Обход (фикстура)'
        grant.attestation_ref = 'attestation://bypass'
        grant.eval_ref = db_helpers.EVAL_REF
        with self.assertRaises(ValidationError):
            SkillGrant.objects.bulk_update(
                [grant],
                ['status', 'attested_at', 'attested_by', 'attestation_ref', 'eval_ref'],
            )
        with self.assertRaises(ValidationError):
            SkillGrant.objects.bulk_create([SkillGrant(
                position=self.position, skill=self.skill,
                status=GrantStatus.PENDING,
                granted_by='Тестовый Руководитель (фикстура)',
            )])
        self.assertEqual(db_helpers.grant_snapshot(grant.pk), before)
        self.assertEqual(SkillGrant.objects.count(), 1)


@override_settings(AI_CHECKS_ENABLED=False)
class InstituteAdminTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.superuser = User.objects.create_superuser(
            username='institute-admin', password='test-only', email='admin@example.test',
        )

    def _request(self, user=None, messages=None):
        request = self.factory.get('/admin/')
        request.user = user or self.superuser
        request._messages = messages or _MessagesStub()
        return request

    def test_models_registered_independently_of_ai_flag(self):
        for model in (Position, Skill, SkillGrant):
            self.assertTrue(admin.site.is_registered(model), model)

    def test_skill_admin_is_read_only_for_approved_and_retired(self):
        model_admin = admin.site._registry[Skill]
        self.assertIsInstance(model_admin, SkillAdmin)
        self.assertFalse(model_admin.has_add_permission(self._request()))
        self.assertFalse(model_admin.has_delete_permission(self._request()))

        draft = db_helpers.make_skill()
        request = self._request()
        self.assertTrue(model_admin.has_change_permission(request, draft))
        approved = db_helpers.make_approved_skill(code='TEST-SKILL-02')
        self.assertFalse(model_admin.has_change_permission(request, approved))
        self.assertIn('title', model_admin.get_readonly_fields(request, approved))
        registry.retire_skill(approved, by='Тестовый Администратор (фикстура)')
        approved.refresh_from_db()
        self.assertFalse(model_admin.has_change_permission(request, approved))

    def test_skill_admin_exposes_service_actions(self):
        model_admin = admin.site._registry[Skill]
        request = self._request()
        actions = model_admin.get_actions(request)
        for name in ('approve_selected', 'retire_selected', 'create_next_version'):
            self.assertIn(name, actions)

    def test_inline_is_editable_only_for_draft_parent(self):
        inline = SkillStepInline(Skill, admin.site)
        request = self._request()
        draft = db_helpers.make_skill()
        approved = db_helpers.make_approved_skill(code='TEST-SKILL-02')
        self.assertTrue(inline.has_change_permission(request, draft))
        self.assertTrue(inline.has_add_permission(request, draft))
        self.assertFalse(inline.has_change_permission(request, approved))
        self.assertFalse(inline.has_add_permission(request, approved))
        self.assertFalse(inline.has_delete_permission(request, approved))

    def test_admin_actions_go_through_services(self):
        model_admin = admin.site._registry[Skill]
        draft = db_helpers.make_skill()
        messages = _MessagesStub()
        request = self._request(messages=messages)
        model_admin.approve_selected(request, Skill.objects.filter(pk=draft.pk))
        draft.refresh_from_db()
        self.assertEqual(draft.status, SkillStatus.DRAFT)  # без eval_ref — отказ
        self.assertTrue(any('eval_ref' in text for _, text in messages.items))
        draft.eval_ref = db_helpers.EVAL_REF
        draft.save()
        model_admin.approve_selected(request, Skill.objects.filter(pk=draft.pk))
        draft.refresh_from_db()
        self.assertEqual(draft.status, SkillStatus.APPROVED)

        model_admin.create_next_version(request, Skill.objects.filter(pk=draft.pk))
        next_draft = Skill.objects.get(code=draft.code, version=2)
        self.assertEqual(next_draft.status, SkillStatus.DRAFT)
        self.assertEqual(next_draft.eval_ref, '')
        self.assertEqual(next_draft.steps.count(), draft.steps.count())

        model_admin.retire_selected(request, Skill.objects.filter(pk=draft.pk))
        draft.refresh_from_db()
        self.assertEqual(draft.status, SkillStatus.RETIRED)

    def test_admin_action_reports_errors_for_wrong_state(self):
        model_admin = admin.site._registry[Skill]
        draft = db_helpers.make_skill()
        messages = _MessagesStub()
        request = self._request(messages=messages)
        model_admin.retire_selected(request, Skill.objects.filter(pk=draft.pk))
        self.assertTrue(messages.items)
        draft.refresh_from_db()
        self.assertEqual(draft.status, SkillStatus.DRAFT)

    def test_position_and_grant_admin_forbid_delete(self):
        request = self._request()
        from institute.admin import PositionAdmin, SkillGrantAdmin

        self.assertFalse(admin.site._registry[Position].has_delete_permission(request))
        self.assertFalse(admin.site._registry[SkillGrant].has_delete_permission(request))
        self.assertIsInstance(admin.site._registry[Position], PositionAdmin)
        self.assertIsInstance(admin.site._registry[SkillGrant], SkillGrantAdmin)

    def test_grant_admin_is_read_only(self):
        model_admin = admin.site._registry[SkillGrant]
        request = self._request()
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))
        readonly = model_admin.get_readonly_fields(request)
        for name in (
            'status', 'granted_by', 'attested_at', 'attested_by',
            'attestation_ref', 'eval_ref', 'revoked_at', 'revoked_by',
            'revoke_reason',
        ):
            self.assertIn(name, readonly)
