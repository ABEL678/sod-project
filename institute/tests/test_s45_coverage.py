"""S-45 (FR-25): реестр покрытия разделов — правила, решения, RBAC, панель.

Проверяется: covered только при действующих должности/утверждённом скилле/
active-выдаче/выданных инструментах или явном решении «только человек»;
отсутствие/отзыв/архив → uncovered/partial/archived (не молчаливое покрытие);
assign_skill_unit создаёт назначение и append-only решение; human_only
требует ответственного/роль/обязанность/обоснование/срок; права (admin/gip/
владелец записи, viewer — только чтение); Company-изоляция; панель/фильтры;
флаг AI_CHECKS_ENABLED=False → 404; Issue/Document не меняются; повторный
пересмотр и идемпотентность; админка read-only.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.contrib import admin as django_admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from institute.domain import access
from institute.domain.coverage_models import (
    CoverageDecision,
    CoverageDecisionAction,
    CoverageItem,
    CoverageRecordStatus,
    CoverageSection,
    CoverageStatus,
)
from institute.domain.link_models import Link
from institute.domain.models import GrantStatus, SkillGrant
from institute.domain.services import coverage, links as link_services, registry
from institute.tests import db_helpers
from issues.models import Issue
from storage.domain.models import Company, Document, Project, Section

User = get_user_model()


def make_user(username, company, role='admin', superuser=False):
    user = User.objects.create_user(username, password='test-only')
    profile = user.userprofile
    profile.company = company
    profile.role = role
    profile.save(update_fields=['company', 'role'])
    if superuser:
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=['is_superuser', 'is_staff'])
    return user


class CoverageBase(TestCase):
    def setUp(self):
        suffix = uuid.uuid4().hex[:8]
        self.company = Company.objects.create(name=f'S45 Co A {suffix}')
        self.other_company = Company.objects.create(name=f'S45 Co B {suffix}')
        self.admin = make_user(f's45-admin-{suffix}', self.company, 'admin')
        self.gip = make_user(f's45-gip-{suffix}', self.company, 'gip')
        self.developer = make_user(f's45-dev-{suffix}', self.company, 'developer')
        self.viewer = make_user(f's45-viewer-{suffix}', self.company, 'viewer')
        self.outsider = make_user(f's45-out-{suffix}', self.other_company, 'admin')
        self.superuser = make_user(
            f's45-root-{suffix}', self.company, 'admin', superuser=True,
        )
        self.project = Project.objects.create(
            company=self.company, code=f'S45-P-{suffix}', name='S45 project',
            status='active', created_by=self.admin,
        )
        self.other_project = Project.objects.create(
            company=self.other_company, code=f'S45-PB-{suffix}', name='Foreign project',
            status='active', created_by=self.outsider,
        )
        self.section = Section.objects.create(
            project=self.project, code='S1', name='Раздел АР', order=1,
        )
        self.other_section = Section.objects.create(
            project=self.other_project, code='S1', name='Чужой раздел', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section, code=f'S45-D-{suffix}',
            name='Документ раздела', doc_type='report', created_by=self.admin,
        )
        self.other_document = Document.objects.create(
            project=self.other_project, section=self.other_section,
            code=f'S45-DB-{suffix}', name='Чужой документ', doc_type='report',
            created_by=self.outsider,
        )
        self.position = db_helpers.make_position(code=f'S45-POS-{suffix}')
        self.skill = db_helpers.make_approved_skill(code=f'S45-SKILL-{suffix}')
        self.grant = db_helpers.make_active_grant(self.position, self.skill)
        self.registry = coverage.create_coverage_section(
            actor=self.admin, company=self.company, project=self.project,
            section=self.section, document=self.document,
            code=f'COV-{suffix}', title='Раздел АР', owner=self.developer,
        )
        self.item = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-01',
            title='Проверка раздела', owner=self.developer,
        )

    def _agent(self, tag, *, tools=None, step_tools=None, approved=True):
        overrides = {}
        if tools is not None:
            overrides['tools'] = list(tools)
        position = db_helpers.make_position(code=f'S45-POS-{tag}', **overrides)
        steps = db_helpers.skill_step_payload()
        if step_tools is not None:
            steps = [
                {'step_id': 's1', 'kind': 'deterministic', 'action': 'parse_section_index'},
                {
                    'step_id': 's2', 'kind': 'llm', 'prompt_ref': f'S45-{tag}/s2-v1',
                    'tools': list(step_tools), 'requires_citations': True,
                },
            ]
        skill = db_helpers.make_skill(code=f'S45-SKILL-{tag}', steps=steps)
        if approved:
            skill = registry.approve_skill(skill, eval_ref=db_helpers.EVAL_REF)
        grant = db_helpers.make_active_grant(position, skill)
        return position, skill, grant

    def _link(self, position=None, *, actor=None, section=None, human=None, grant=None):
        return link_services.create_link(
            actor=actor or self.admin, company=self.company,
            human_user=human or self.developer, human_role='Проверяющий',
            agent_position=position or self.position,
            agent_grant=grant, project=self.project, section=section,
        )

    def _due(self, days=30):
        return timezone.localdate() + timedelta(days=days)

    def _human_only(self, item=None, **overrides):
        data = dict(
            actor=self.admin, responsible=self.developer, role='Ведущий инженер',
            duty='Ручная проверка комплектности раздела',
            reason='Автоматическая проверка не применима к данному разделу',
            due_date=self._due(),
        )
        data.update(overrides)
        return coverage.decide_human_only(item or self.item, **data)


class CoverageRulesTests(CoverageBase):
    def test_new_item_is_uncovered_and_requires_decision(self):
        result = coverage.compute_coverage(self.item)
        self.assertEqual(result.status, CoverageStatus.UNCOVERED)
        self.assertIn('no_decision', result.reasons)
        entry = coverage.make_entry(self.item)
        self.assertTrue(entry.requires_decision)
        self.assertEqual(coverage.compute_coverage(self.item).label, 'Не покрыто')
        entries = coverage.uncovered_items(CoverageItem.objects.filter(pk=self.item.pk))
        self.assertEqual([e.item.pk for e in entries], [self.item.pk])

    def test_assign_skill_unit_creates_assignment_and_decision(self):
        item = coverage.assign_skill_unit(
            self.item, actor=self.admin, grant=self.grant, reason='Пилотный агент',
        )
        self.assertEqual(item.position_id, self.position.pk)
        self.assertEqual(item.skill_id, self.skill.pk)
        self.assertEqual(item.grant_id, self.grant.pk)
        self.assertEqual(coverage.compute_coverage(item).status, CoverageStatus.COVERED)
        decisions = list(coverage.get_decisions(item))
        self.assertEqual(len(decisions), 1)
        decision = decisions[0]
        self.assertEqual(decision.action, CoverageDecisionAction.ASSIGN_SKILL_UNIT)
        self.assertEqual(decision.actor_id, self.admin.pk)
        self.assertEqual(decision.actor_role, 'admin')
        self.assertEqual(decision.reason, 'Пилотный агент')
        self.assertEqual(decision.payload['grant_id'], self.grant.pk)
        self.assertEqual(decision.payload['tools_granted'], sorted(self.position.tools))

    def test_assign_derives_grant_from_position_and_skill(self):
        item = coverage.assign_skill_unit(
            self.item, actor=self.admin, position=self.position, skill=self.skill,
        )
        self.assertEqual(item.grant_id, self.grant.pk)
        self.assertEqual(coverage.compute_coverage(item).status, CoverageStatus.COVERED)

    def test_refused_without_active_grant_and_revocation_makes_partial(self):
        pending_position, pending_skill, pending_grant = self._agent('PENDING')
        pending_grant.status = GrantStatus.PENDING
        pending_grant.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(
                self.item, actor=self.admin, grant=pending_grant,
            )
        self.assertFalse(CoverageDecision.objects.filter(item=self.item).exists())

        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        registry.revoke_grant(self.grant, by='s45-test', reason='отзыв')
        self.grant.refresh_from_db()
        self.item.refresh_from_db()
        result = coverage.compute_coverage(self.item)
        self.assertEqual(result.status, CoverageStatus.PARTIAL)
        self.assertIn('grant_not_active', result.reasons)
        self.assertTrue(coverage.make_entry(self.item).requires_decision)

    def test_rejects_draft_skill_and_non_active_position(self):
        draft_skill = db_helpers.make_skill(code=f'S45-DRAFT-{uuid.uuid4().hex[:6]}')
        draft_position, _, draft_grant = self._agent('DRAFT')
        # Отзываем active-выдачу и делаем черновик: назначение невозможно.
        draft_skill_grant = draft_grant
        draft_skill_grant.status = GrantStatus.PENDING
        draft_skill_grant.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(
                self.item, actor=self.admin, position=draft_position, skill=draft_skill,
            )
        registry.update_position(self.position, status='archived')
        self.position.refresh_from_db()
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(
                self.item, actor=self.admin, grant=self.grant,
            )
        self.assertFalse(CoverageDecision.objects.filter(item=self.item).exists())

    def test_covered_requires_tools_and_tool_loss_makes_partial(self):
        position, skill, grant = self._agent('NOTOOL', tools=['mcp-sod.read'])
        item = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-NOTOOL',
            title='Нужны инструменты нормоконтроля',
        )
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(item, actor=self.admin, grant=grant)
        self.assertEqual(coverage.compute_coverage(item).status, CoverageStatus.UNCOVERED)

        # Нужный инструмент позиции явно не выдан (required_tools на позиции).
        other = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-REQTOOL',
            title='Нужен инструмент CAD', required_tools=['mcp-cad-autocad.read'],
        )
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(other, actor=self.admin, grant=grant)

        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        registry.update_position(self.position, tools=['mcp-sod.read'])
        self.item.refresh_from_db()
        result = coverage.compute_coverage(self.item)
        self.assertEqual(result.status, CoverageStatus.PARTIAL)
        self.assertIn('tools_not_granted', result.reasons)
        self.assertIn('mcp-norms.search', result.tools_missing)

    def test_link_assignment_and_archived_link_makes_partial(self):
        link = self._link(grant=self.grant)
        item = coverage.assign_skill_unit(
            self.item, actor=self.admin, grant=self.grant, link=link,
        )
        self.assertEqual(item.link_id, link.pk)
        self.assertEqual(coverage.compute_coverage(item).status, CoverageStatus.COVERED)
        link_services.archive_link(link, actor=self.admin, reason='выведено')
        self.item.refresh_from_db()
        result = coverage.compute_coverage(self.item)
        self.assertEqual(result.status, CoverageStatus.PARTIAL)
        self.assertIn('link_not_active', result.reasons)

    def test_assign_rejects_foreign_or_wrong_position_link(self):
        other_position, _, other_grant = self._agent('OTHERLINK')
        link = self._link(position=other_position, grant=other_grant)
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(
                self.item, actor=self.admin, grant=self.grant, link=link,
            )
        foreign_link = link_services.create_link(
            actor=self.outsider, company=self.other_company,
            human_user=self.outsider, agent_position=other_position,
            project=self.other_project,
        )
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(
                self.item, actor=self.admin, grant=self.grant, link=foreign_link,
            )
        self.assertFalse(CoverageDecision.objects.filter(item=self.item).exists())

    def test_human_only_requires_responsible_reason_role_duty_and_due_date(self):
        base = dict(
            actor=self.admin, responsible=self.developer, role='Инженер',
            duty='Ручная проверка', reason='Нет применимого агента',
            due_date=self._due(),
        )
        missing_responsible = dict(base, responsible=None)
        missing_reason = dict(base, reason='')
        missing_role = dict(base, role=' ')
        missing_duty = dict(base, duty='')
        missing_due = dict(base, due_date=None)
        past_due = dict(base, due_date=self._due(-1))
        for payload in (missing_responsible, missing_reason, missing_role,
                        missing_duty, missing_due, past_due):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    coverage.decide_human_only(self.item, **payload)
        self.assertFalse(CoverageDecision.objects.filter(item=self.item).exists())
        self.assertEqual(coverage.compute_coverage(self.item).status, CoverageStatus.UNCOVERED)

    def test_human_only_sets_zone_and_clears_assignment(self):
        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        item = self._human_only()
        self.assertIsNone(item.position_id)
        self.assertIsNone(item.skill_id)
        self.assertIsNone(item.grant_id)
        self.assertEqual(item.human_owner_id, self.developer.pk)
        self.assertEqual(item.human_role, 'Ведущий инженер')
        self.assertEqual(item.human_duty, 'Ручная проверка комплектности раздела')
        self.assertEqual(item.human_reason, 'Автоматическая проверка не применима к данному разделу')
        self.assertEqual(item.human_due_date, self._due())
        result = coverage.compute_coverage(item)
        self.assertEqual(result.status, CoverageStatus.HUMAN_ONLY)
        self.assertFalse(coverage.make_entry(item).requires_decision)
        actions = [d.action for d in coverage.get_decisions(item)]
        self.assertEqual(actions, [CoverageDecisionAction.HUMAN_ONLY, CoverageDecisionAction.ASSIGN_SKILL_UNIT])

    def test_human_only_expired_due_date_becomes_partial(self):
        item = self._human_only(due_date=self._due(0))
        later = timezone.localdate() + timedelta(days=1)
        result = coverage.compute_coverage(item, today=later)
        self.assertEqual(result.status, CoverageStatus.PARTIAL)
        self.assertIn('human_due_expired', result.reasons)
        self.assertTrue(coverage.make_entry(item, today=later).requires_decision)

    def test_human_only_rejects_foreign_responsible(self):
        with self.assertRaises(ValidationError):
            self._human_only(responsible=self.outsider)
        self.assertFalse(CoverageDecision.objects.filter(item=self.item).exists())

    def test_archive_is_not_coverage_and_requires_reason(self):
        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        with self.assertRaises(ValidationError):
            coverage.archive_item(self.item, actor=self.admin, reason='')
        item = coverage.archive_item(self.item, actor=self.admin, reason='Раздел выведен')
        self.assertEqual(item.status, CoverageRecordStatus.ARCHIVED)
        result = coverage.compute_coverage(item)
        self.assertEqual(result.status, CoverageStatus.ARCHIVED)
        self.assertTrue(coverage.make_entry(item).requires_decision)
        self.assertEqual(coverage.compute_coverage(item).label, 'В архиве')
        # Повторная архивация идемпотентна — новой строки журнала нет.
        count = CoverageDecision.objects.filter(item=item).count()
        coverage.archive_item(item, actor=self.admin, reason='Раздел выведен')
        self.assertEqual(CoverageDecision.objects.filter(item=item).count(), count)
        # Из архива нельзя «назначить» или «только человек» без пересмотра.
        with self.assertRaises(ValidationError):
            coverage.assign_skill_unit(item, actor=self.admin, grant=self.grant)
        with self.assertRaises(ValidationError):
            self._human_only(item)
        item.refresh_from_db()
        self.assertEqual(item.status, CoverageRecordStatus.ARCHIVED)
        self.assertEqual(CoverageDecision.objects.filter(item=item).count(), count)

    def test_reopen_clears_assignment_and_is_idempotent(self):
        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        with self.assertRaises(ValidationError):
            coverage.reopen_item(self.item, actor=self.admin, reason='')
        item = coverage.reopen_item(self.item, actor=self.admin, reason='Пересмотр')
        self.assertIsNone(item.position_id)
        self.assertIsNone(item.grant_id)
        self.assertEqual(item.status, CoverageRecordStatus.ACTIVE)
        self.assertEqual(coverage.compute_coverage(item).status, CoverageStatus.UNCOVERED)
        self.assertEqual(
            [d.action for d in coverage.get_decisions(item)],
            [CoverageDecisionAction.REOPEN, CoverageDecisionAction.ASSIGN_SKILL_UNIT],
        )
        count = CoverageDecision.objects.filter(item=item).count()
        coverage.reopen_item(item, actor=self.admin, reason='Повторно')
        self.assertEqual(CoverageDecision.objects.filter(item=item).count(), count)

    def test_assign_idempotent_new_decision_only_on_change(self):
        coverage.assign_skill_unit(
            self.item, actor=self.admin, grant=self.grant, reason='первое',
        )
        coverage.assign_skill_unit(
            self.item, actor=self.admin, grant=self.grant, reason='повтор',
        )
        self.assertEqual(CoverageDecision.objects.filter(item=self.item).count(), 1)

        new_position, new_skill, new_grant = self._agent('SECOND')
        item = coverage.assign_skill_unit(
            self.item, actor=self.admin, grant=new_grant, reason='второй агент',
        )
        self.assertEqual(item.grant_id, new_grant.pk)
        self.assertEqual(CoverageDecision.objects.filter(item=self.item).count(), 2)
        self.assertEqual(coverage.compute_coverage(item).status, CoverageStatus.COVERED)

    def test_human_only_idempotent(self):
        self._human_only()
        self._human_only()
        self.assertEqual(CoverageDecision.objects.filter(item=self.item).count(), 1)
        self._human_only(reason='Другое обоснование')
        self.assertEqual(CoverageDecision.objects.filter(item=self.item).count(), 2)

    def test_decision_history_append_only(self):
        coverage.assign_skill_unit(
            self.item, actor=self.admin, grant=self.grant, reason='исходное',
        )
        decision = CoverageDecision.objects.get(item=self.item)
        with self.assertRaises(ValueError):
            decision.reason = 'подмена'
            decision.save()
        with self.assertRaises(ValueError):
            decision.delete()
        with self.assertRaises(ValueError):
            CoverageDecision.objects.filter(pk=decision.pk).update(reason='подмена')
        with self.assertRaises(ValueError):
            CoverageDecision.objects.filter(pk=decision.pk).delete()
        with self.assertRaises(ValueError):
            CoverageDecision.objects.bulk_create(
                [CoverageDecision(item=self.item, action='archive', reason='x')],
            )
        # Actor SET_NULL при удалении пользователя допустим, снимок имени остаётся.
        CoverageDecision.objects.filter(pk=decision.pk).update(actor=None)
        decision.refresh_from_db()
        self.assertIsNone(decision.actor_id)
        self.assertEqual(decision.actor_name, self.admin.username)
        self.assertEqual(decision.reason, 'исходное')

    def test_summary_and_uncovered_items(self):
        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        second = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-02', title='Ручная позиция',
        )
        third = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-03', title='Архивная позиция',
        )
        self._human_only(second)
        coverage.archive_item(third, actor=self.admin, reason='выведено')
        entries = coverage.section_entries(self.registry)
        counts = coverage.summarize(entries)
        self.assertEqual(counts[CoverageStatus.COVERED], 1)
        self.assertEqual(counts[CoverageStatus.HUMAN_ONLY], 1)
        self.assertEqual(counts[CoverageStatus.ARCHIVED], 1)
        self.assertEqual(counts['requires_decision'], 1)
        unresolved = coverage.uncovered_items(CoverageItem.objects.filter(section=self.registry))
        self.assertEqual([e.item.pk for e in unresolved], [third.pk])

    def test_available_grants_only_active_approved(self):
        pending_position, pending_skill, pending_grant = self._agent('AVAIL')
        pending_grant.status = GrantStatus.PENDING
        pending_grant.save(update_fields=['status'])
        available = list(coverage.available_grants())
        self.assertIn(self.grant.pk, [g.pk for g in available])
        self.assertNotIn(pending_grant.pk, [g.pk for g in available])
        for grant in available:
            self.assertEqual(grant.status, GrantStatus.ACTIVE)
            self.assertEqual(grant.skill.status, 'approved')
            self.assertEqual(grant.position.status, 'active')


class CoverageAccessTests(CoverageBase):
    def test_create_and_add_require_manage_role_and_company(self):
        for actor in (self.viewer, self.developer, self.outsider):
            with self.subTest(actor=actor.username):
                with self.assertRaises(PermissionDenied):
                    coverage.create_coverage_section(
                        actor=actor, company=self.company, project=self.project,
                        code=f'X-{uuid.uuid4().hex[:6]}', title='Нельзя',
                    )
        with self.assertRaises(PermissionDenied):
            coverage.add_coverage_item(
                actor=self.viewer, section=self.registry, code='F-X', title='Нельзя',
            )
        with self.assertRaises(PermissionDenied):
            coverage.add_coverage_item(
                actor=self.outsider, section=self.registry, code='F-X', title='Нельзя',
            )
        # gip своей компании — можно.
        created = coverage.create_coverage_section(
            actor=self.gip, company=self.company, project=self.project,
            section=self.section, code=f'G-{uuid.uuid4().hex[:6]}', title='ГИП',
        )
        self.assertEqual(created.project_id, self.project.pk)

    def test_section_owner_can_decide_others_cannot(self):
        # Владелец записи (developer) вправе принимать решение.
        item = coverage.assign_skill_unit(
            self.item, actor=self.developer, grant=self.grant,
        )
        self.assertEqual(item.grant_id, self.grant.pk)
        # Обычный viewer и другой developer (не владелец) — нет.
        other_developer = make_user(
            f's45-dev2-{uuid.uuid4().hex[:6]}', self.company, 'developer',
        )
        for actor in (self.viewer, other_developer):
            with self.subTest(actor=actor.username):
                with self.assertRaises(PermissionDenied):
                    coverage.reopen_item(self.item, actor=actor, reason='нельзя')
                with self.assertRaises(PermissionDenied):
                    self._human_only(actor=actor)
        # Чужой admin (другая компания) — тоже нельзя.
        with self.assertRaises(PermissionDenied):
            coverage.reopen_item(self.item, actor=self.outsider, reason='чужая компания')

    def test_cross_company_access_and_visibility(self):
        foreign = coverage.create_coverage_section(
            actor=self.outsider, company=self.other_company, project=self.other_project,
            section=self.other_section, code='FOREIGN', title='Чужой раздел',
        )
        self.assertIn(self.registry.pk, list(
            access.accessible_coverage_sections(self.viewer).values_list('pk', flat=True)))
        self.assertNotIn(foreign.pk, list(
            access.accessible_coverage_sections(self.viewer).values_list('pk', flat=True)))
        self.assertNotIn(self.registry.pk, list(
            access.accessible_coverage_sections(self.outsider).values_list('pk', flat=True)))
        with self.assertRaises(Http404):
            access.get_visible_coverage_section(self.outsider, self.registry.pk)
        with self.assertRaises(Http404):
            access.get_visible_coverage_item(self.outsider, self.item.pk)
        self.assertFalse(access.can_decide_coverage(self.outsider, self.registry))
        self.assertTrue(access.can_decide_coverage(self.developer, self.registry))
        self.assertTrue(access.can_decide_coverage(self.gip, self.registry))
        self.assertFalse(access.can_decide_coverage(self.viewer, self.registry))

    def test_create_section_idempotent_and_conflict(self):
        again = coverage.create_coverage_section(
            actor=self.admin, company=self.company, project=self.project,
            section=self.section, document=self.document,
            code=self.registry.code, title=self.registry.title,
            description=self.registry.description, owner=self.developer,
        )
        self.assertEqual(again.pk, self.registry.pk)
        with self.assertRaises(ValidationError):
            coverage.create_coverage_section(
                actor=self.admin, company=self.company, project=self.project,
                section=self.section, document=self.document,
                code=self.registry.code, title='Другое название',
            )
        # Проектный раздел без section/document — отдельная запись.
        project_level = coverage.create_coverage_section(
            actor=self.admin, company=self.company, project=self.project,
            code='PROJECT-LEVEL', title='Проект целиком',
        )
        self.assertIsNone(project_level.section_id)
        self.assertIsNone(project_level.document_id)

    def test_add_item_idempotent_and_conflict(self):
        again = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-01',
            title='Проверка раздела', owner=self.developer,
        )
        self.assertEqual(again.pk, self.item.pk)
        with self.assertRaises(ValidationError):
            coverage.add_coverage_item(
                actor=self.admin, section=self.registry, code='F-01',
                title='Другое название',
            )

    def test_section_scope_consistency_validation(self):
        with self.assertRaises(ValidationError):
            coverage.create_coverage_section(
                actor=self.admin, company=self.company, project=self.other_project,
                code='BAD-PROJECT', title='Чужой проект',
            )
        with self.assertRaises(ValidationError):
            coverage.create_coverage_section(
                actor=self.admin, company=self.company, project=self.project,
                section=self.other_section, code='BAD-SECTION', title='Чужой раздел',
            )
        with self.assertRaises(ValidationError):
            coverage.create_coverage_section(
                actor=self.admin, company=self.company, project=self.project,
                document=self.document, code='BAD-DOC', title='Документ без раздела',
            )
        with self.assertRaises(ValidationError):
            coverage.create_coverage_section(
                actor=self.admin, company=self.company, project=self.project,
                section=self.section, document=self.other_document,
                code='BAD-DOC2', title='Чужой документ',
            )

    def test_decisions_do_not_touch_issue_and_document(self):
        document, version, author = db_helpers.make_document_fixture()
        issue = db_helpers.make_issue(document, version, author)
        before_issues = list(Issue.objects.order_by('pk').values())
        before_docs = list(Document.objects.order_by('pk').values())
        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant)
        coverage.reopen_item(self.item, actor=self.admin, reason='пересмотр')
        self._human_only()
        coverage.archive_item(self.item, actor=self.admin, reason='архив')
        self.assertEqual(list(Issue.objects.order_by('pk').values()), before_issues)
        self.assertEqual(list(Document.objects.order_by('pk').values()), before_docs)
        self.assertFalse(issue.closure_logs.exists())

    def test_admin_registered_readonly(self):
        site = django_admin.site
        for model in (CoverageSection, CoverageItem, CoverageDecision):
            self.assertIn(model, site._registry)
        self.client.force_login(self.superuser)
        section_admin = site._registry[CoverageSection]
        item_admin = site._registry[CoverageItem]
        decision_admin = site._registry[CoverageDecision]
        for model_admin in (section_admin, item_admin, decision_admin):
            self.assertFalse(model_admin.has_add_permission(None))
            self.assertFalse(model_admin.has_change_permission(None))
            self.assertFalse(model_admin.has_delete_permission(None))
        resp = self.client.get(
            reverse('admin:institute_coveragesection_changelist'),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(self.registry.code, resp.content.decode())
        resp = self.client.get(
            reverse('admin:institute_coveragesection_add'),
        )
        self.assertEqual(resp.status_code, 403)


