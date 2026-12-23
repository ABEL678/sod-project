"""S-36 (FR-23): звенья Link, маршрутизация из выдач звена, интеграция с S-14/S-31a."""

from __future__ import annotations

import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings

from institute.domain.link_models import AuditAction, Link, LinkAuditEvent, LinkStatus
from institute.domain.models import Position, ReviewTaskStatus, SkillGrant
from institute.domain.services import dispatcher, links as link_services, registry
from institute.domain.services.coordinator import _get_or_create_run
from institute.domain.services.dispatcher import NonRetryableReviewError
from institute.domain.services.links import (
    RouteNotFound,
    create_link,
    enqueue_from_route,
    resolve_route,
    route_task,
)
from institute.tests import db_helpers
from issues.models import Issue
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    Section,
)

User = get_user_model()
_UNSET = object()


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


class S36Base(TestCase):
    def setUp(self):
        suffix = uuid.uuid4().hex[:8]
        self.company = Company.objects.create(name=f'S36 Co A {suffix}')
        self.other_company = Company.objects.create(name=f'S36 Co B {suffix}')
        self.admin = make_user(f's36-admin-{suffix}', self.company, 'admin')
        self.gip = make_user(f's36-gip-{suffix}', self.company, 'gip')
        self.developer = make_user(f's36-dev-{suffix}', self.company, 'developer')
        self.viewer = make_user(f's36-viewer-{suffix}', self.company, 'viewer')
        self.outsider = make_user(f's36-out-{suffix}', self.other_company, 'admin')
        self.project = Project.objects.create(
            company=self.company, code=f'S36-P-{suffix}', name='S36 project',
            status='active', created_by=self.admin,
        )
        self.project2 = Project.objects.create(
            company=self.company, code=f'S36-P2-{suffix}', name='S36 project 2',
            status='active', created_by=self.admin,
        )
        self.other_project = Project.objects.create(
            company=self.other_company, code=f'S36-PB-{suffix}', name='S36 foreign',
            status='active', created_by=self.outsider,
        )
        self.section = Section.objects.create(
            project=self.project, code='S1', name='Section 1', order=1,
        )
        self.section2 = Section.objects.create(
            project=self.project, code='S2', name='Section 2', order=2,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section, code=f'S36-D-{suffix}',
            name='Doc', doc_type='report', created_by=self.admin,
        )
        self.version = DocumentVersion.objects.create(
            document=self.document, version_number=1,
            file='documents/institute-test/fixture.pdf', file_size=1,
            file_hash='', comment='', uploaded_by=self.admin,
        )
        self.issue = Issue.objects.create(
            document=self.document, version=self.version, author=self.admin,
            description='S36 issue',
        )
        self.position = db_helpers.make_position(code='S36-POS-01')
        self.skill = db_helpers.make_approved_skill(code='S36-SKILL-01')
        self.grant = db_helpers.make_active_grant(self.position, self.skill)
        self._tasks = {}

    def _agent(self, code, skill_code, *, step_tools=None, tools=None):
        overrides = {}
        if tools is not None:
            overrides['tools'] = tools
        position = db_helpers.make_position(code=code, **overrides)
        steps = db_helpers.skill_step_payload()
        if step_tools is not None:
            steps = [
                {'step_id': 's1', 'kind': 'deterministic', 'action': 'parse_section_index'},
                {
                    'step_id': 's2', 'kind': 'llm', 'prompt_ref': f'{skill_code}/s2-v1',
                    'tools': list(step_tools), 'requires_citations': True,
                },
            ]
        skill = db_helpers.make_approved_skill(code=skill_code, steps=steps)
        grant = db_helpers.make_active_grant(position, skill)
        return position, skill, grant

    def _link(self, *, actor=_UNSET, agent_position=None, agent_grant=None,
              project=None, section=None, obj=None, priority=100,
              human_user=None, company=None, human_role=''):
        if actor is _UNSET:
            actor = self.admin
        position = agent_position or self.position
        return create_link(
            actor=actor,
            company=company or self.company,
            human_user=human_user or self.developer,
            human_role=human_role,
            agent_position=position,
            agent_grant=agent_grant,
            project=project or self.project,
            section=section,
            obj=obj,
            priority=priority,
        )

    def _task(self, *, position=None, skill=None, issue=None):
        position = position or self.position
        skill = skill or self.skill
        issue = self.issue if issue is None else issue
        key = (position.pk, skill.pk, getattr(issue, 'pk', None))
        if key not in self._tasks:
            self._tasks[key] = dispatcher.enqueue_review_task(
                position=position, skill=skill, document=self.document,
                version=self.version, issue=issue, enqueue=False,
            )
        return self._tasks[key]


class LinkModelServiceTests(S36Base):
    def test_create_link_records_human_agent_scope_and_audit(self):
        link = self._link(section=self.section, human_role='ведущий по разделу')
        self.assertEqual(link.status, LinkStatus.ACTIVE)
        self.assertEqual(link.human_user_id, self.developer.pk)
        self.assertEqual(link.agent_position_id, self.position.pk)
        self.assertEqual(link.agent_grant_id, None)
        self.assertEqual(link.project_id, self.project.pk)
        self.assertEqual(link.section_id, self.section.pk)
        self.assertEqual(link.owner_id, self.admin.pk)
        self.assertEqual(link.created_by_id, self.admin.pk)
        self.assertEqual(link.human_role, 'ведущий по разделу')
        event = LinkAuditEvent.objects.get(link=link, action=AuditAction.LINK_CREATED)
        self.assertEqual(event.actor_id, self.admin.pk)
        self.assertEqual(event.payload['human_user_id'], self.developer.pk)
        self.assertEqual(event.payload['agent_position_id'], self.position.pk)

    def test_human_and_agent_are_distinct_fields(self):
        link = self._link(section=self.section)
        # Человек — субъект (User), агент — должность (Position); это разные сущности.
        self.assertNotEqual(link.human_user_id, link.agent_position_id)
        decision = route_task(self._task())
        target = decision.primary
        self.assertEqual(target.human.pk, self.developer.pk)
        self.assertEqual(target.position.pk, self.position.pk)
        self.assertIsInstance(target.human, User)
        self.assertIsInstance(target.position, Position)
        self.assertEqual(target.human.pk, self.developer.pk)
        self.assertNotEqual(target.human.pk, target.position.pk)

    def test_human_must_belong_to_company(self):
        with self.assertRaises(ValidationError) as ctx:
            self._link(section=self.section, human_user=self.outsider)
        self.assertIn('human_user', ctx.exception.message_dict)

    def test_scope_must_stay_inside_company_and_project(self):
        with self.assertRaises(ValidationError) as ctx:
            self._link(project=self.other_project)
        self.assertIn('project', ctx.exception.message_dict)

        foreign_section = Section.objects.create(
            project=self.other_project, code='SB', name='Foreign section', order=1,
        )
        with self.assertRaises(ValidationError):
            self._link(section=foreign_section)

        with self.assertRaises(ValidationError) as ctx:
            self._link(project=self.project2, section=self.section)
        self.assertIn('section', ctx.exception.message_dict)

        other_doc = Document.objects.create(
            project=self.other_project,
            section=Section.objects.create(
                project=self.other_project, code='SB2', name='s', order=2,
            ),
            code='S36-FOREIGN-DOC', name='foreign', doc_type='report',
            created_by=self.outsider,
        )
        with self.assertRaises(ValidationError) as ctx:
            self._link(section=None, obj=other_doc)
        self.assertIn('object_id', ctx.exception.message_dict)
        # Неподдерживаемый generic-объект (Company) отвергается.
        with self.assertRaises(ValidationError) as ctx:
            self._link(obj=self.company)
        self.assertIn('object_content_type', ctx.exception.message_dict)

    def test_active_link_requires_active_position_and_active_grant(self):
        pending_pos = db_helpers.make_position(code='S36-POS-PEND')
        pending_skill = db_helpers.make_approved_skill(code='S36-SKILL-PEND')
        pending_grant = db_helpers.make_grant(pending_pos, pending_skill)
        with self.assertRaises(ValidationError) as ctx:
            self._link(agent_position=pending_pos, agent_grant=pending_grant)
        self.assertIn('agent_grant', ctx.exception.message_dict)

        archived_pos = db_helpers.make_position(code='S36-POS-ARCH', status='archived')
        with self.assertRaises(ValidationError) as ctx:
            self._link(agent_position=archived_pos)
        self.assertIn('agent_position', ctx.exception.message_dict)

        other_pos = db_helpers.make_position(code='S36-POS-OTHER')
        other_skill = db_helpers.make_approved_skill(code='S36-SKILL-OTHER')
        other_grant = db_helpers.make_active_grant(other_pos, other_skill)
        with self.assertRaises(ValidationError) as ctx:
            self._link(agent_grant=other_grant)  # выдача другой должности
        self.assertIn('agent_grant', ctx.exception.message_dict)

    def test_duplicate_active_scope_rejected_and_archived_frees_scope(self):
        link = self._link(section=self.section)
        with self.assertRaises(ValidationError):
            self._link(section=self.section)
        link_services.archive_link(link, actor=self.admin, reason='тест')
        second = self._link(section=self.section)
        self.assertNotEqual(second.pk, link.pk)
        self.assertEqual(Link.objects.filter(status=LinkStatus.ACTIVE).count(), 1)

    def test_archive_restore_and_history(self):
        link = self._link(section=self.section)
        archived = link_services.archive_link(link, actor=self.gip, reason='нет задачи')
        self.assertEqual(archived.status, LinkStatus.ARCHIVED)
        self.assertIsNotNone(archived.archived_at)
        self.assertEqual(archived.archived_by_id, self.gip.pk)
        self.assertEqual(archived.archive_reason, 'нет задачи')
        with self.assertRaises(ValidationError):
            link_services.archive_link(archived, actor=self.admin)
        restored = link_services.restore_link(archived, actor=self.admin)
        self.assertEqual(restored.status, LinkStatus.ACTIVE)
        self.assertIsNone(restored.archived_at)
        actions = list(
            link_services.link_history(restored).values_list('action', flat=True)
        )
        self.assertEqual(actions, [
            AuditAction.LINK_RESTORED, AuditAction.LINK_ARCHIVED, AuditAction.LINK_CREATED,
        ])

    def test_update_link_only_allowed_fields(self):
        link = self._link(section=self.section)
        updated = link_services.update_link(
            link, actor=self.admin, priority=5, human_role='  координатор звена  ',
        )
        self.assertEqual(updated.priority, 5)
        self.assertEqual(updated.human_role, 'координатор звена')
        with self.assertRaises(ValueError):
            link_services.update_link(link, actor=self.admin, human_user=self.viewer)
        with self.assertRaises(ValueError):
            link_services.update_link(link, actor=self.admin, status='archived')

    def test_delete_only_archived_and_role(self):
        link = self._link(section=self.section)
        with self.assertRaises(ValidationError):
            link_services.delete_link(link, actor=self.admin)  # active нельзя
        link_services.archive_link(link, actor=self.admin)
        with self.assertRaises(PermissionDenied):
            link_services.delete_link(link, actor=self.developer)
        link_services.delete_link(link, actor=self.admin)
        self.assertFalse(Link.objects.filter(pk=link.pk).exists())
        event = LinkAuditEvent.objects.filter(action=AuditAction.LINK_DELETED).first()
        self.assertIsNotNone(event)
        self.assertIsNone(event.link_id)
        self.assertEqual(event.payload['link_id'], link.pk)

    def test_only_admin_or_gip_manage_links(self):
        for actor in (self.developer, self.viewer, None, AnonymousUser()):
            with self.subTest(actor=repr(actor)):
                with self.assertRaises(PermissionDenied):
                    self._link(actor=actor, section=self.section)
        link = self._link(section=self.section)
        for actor in (self.developer, self.viewer):
            with self.assertRaises(PermissionDenied):
                link_services.archive_link(link, actor=actor)
            with self.assertRaises(PermissionDenied):
                link_services.delete_link(link, actor=actor)
        # gip вправе архивировать/создавать
        created = self._link(actor=self.gip, section=self.section2)
        self.assertEqual(created.created_by_id, self.gip.pk)

    def test_foreign_company_admin_cannot_manage_links(self):
        with self.assertRaises(PermissionDenied):
            self._link(actor=self.outsider, section=self.section)
        link = self._link(section=self.section)
        with self.assertRaises(PermissionDenied):
            link_services.archive_link(link, actor=self.outsider)
        # superuser управляет в любой компании
        superuser = make_user('s36-root', self.other_company, 'admin', superuser=True)
        superuser.userprofile.company = self.other_company
        link_services.archive_link(link, actor=superuser)
        link.refresh_from_db()
        self.assertEqual(link.status, LinkStatus.ARCHIVED)


class RoutingTests(S36Base):
    def test_route_task_returns_human_position_grant_skill_and_granted_tools(self):
        self._link(section=self.section)
        task = self._task()
        decision = route_task(task)
        self.assertTrue(decision.routed)
        self.assertEqual(decision.code, 'ok')
        self.assertEqual(decision.task_id, task.pk)
        self.assertEqual(decision.company_id, self.company.pk)
        target = decision.primary
        self.assertEqual(target.human.pk, self.developer.pk)
        self.assertEqual(target.position.pk, self.position.pk)
        self.assertEqual(target.grant.pk, self.grant.pk)
        self.assertEqual(target.skill.pk, self.skill.pk)
        self.assertEqual(target.skill_tools, ('mcp-norms.search',))
        self.assertIn('mcp-norms.search', target.tools)
        self.assertEqual(set(target.tools), set(self.position.tools))
        self.assertEqual(decision.links, (target.link,))
        self.assertEqual(decision.positions, (self.position,))
        self.assertEqual(decision.humans, (self.developer,))
        self.assertEqual(decision.grants, (self.grant,))
        self.assertEqual(decision.skills, (self.skill,))

    def test_pending_or_revoked_grant_not_routed(self):
        self._link(section=self.section)
        pos, skill, grant = self._agent('S36-POS-02', 'S36-SKILL-02')
        link = self._link(agent_position=pos, agent_grant=grant, section=self.section2)
        decision = route_task(self._task())  # задача на раздел S1 — линк S2 не участвует
        self.assertEqual(decision.primary.position, self.position)
        # Звено на section2: пока выдача active — маршрут есть
        routed = resolve_route(section=self.section2)
        self.assertEqual(routed.primary.grant.pk, grant.pk)
        self.assertIsNotNone(link.pk)
        # Отзыв выдачи инвалидирует маршрут: не active → не участвует
        registry.revoke_grant(grant, by='test', reason='отозвана')
        decision = resolve_route(section=self.section2)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.code, 'no_route')
        self.assertTrue(any(
            item.get('reason') == 'grant_not_active' for item in decision.excluded
        ))
        self.assertIn('действующей выдачи', decision.reason)

    def test_pending_grant_only_yields_explicit_no_route(self):
        pos = db_helpers.make_position(code='S36-POS-03')
        skill = db_helpers.make_approved_skill(code='S36-SKILL-03')
        db_helpers.make_grant(pos, skill)  # pending, допуск закрыт
        self._link(agent_position=pos, section=self.section2)
        decision = resolve_route(section=self.section2)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.code, 'no_route')
        self.assertEqual(
            decision.excluded[0]['reason'], 'no_active_grant',
        )

    def test_revoked_grant_and_retired_skill_invalidate_route(self):
        link = self._link(section=self.section)
        self.assertTrue(resolve_route(section=self.section).routed)
        registry.retire_skill(self.skill, by='test', reason='выведен')
        self.grant.refresh_from_db()
        self.assertEqual(self.grant.status, 'revoked')
        decision = resolve_route(section=self.section)
        self.assertFalse(decision.routed)
        self.assertTrue(any(
            item.get('reason') in ('grant_not_active', 'no_active_grant')
            for item in decision.excluded
        ))

    def test_archived_link_not_routed(self):
        link = self._link(section=self.section)
        self.assertTrue(resolve_route(section=self.section).routed)
        link_services.archive_link(link, actor=self.admin)
        decision = resolve_route(section=self.section)
        self.assertFalse(decision.routed)
        self.assertIn('Нет действующих звеньев', decision.reason)

    def test_archived_position_or_deactivated_human_not_routed(self):
        link = self._link(section=self.section)
        registry.update_position(self.position, status='archived')
        self.position.refresh_from_db()
        decision = resolve_route(section=self.section)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.excluded[0]['reason'], 'position_not_active')
        registry.update_position(self.position, status='active')
        human_link = self._link(section=self.section2, human_user=self.viewer)
        # Человек деактивирован после создания звена → цель не выдаётся.
        self.viewer.is_active = False
        self.viewer.save(update_fields=['is_active'])
        decision = resolve_route(section=self.section2)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.excluded[0]['reason'], 'human_not_active')
        self.assertIsNotNone(human_link.pk)

    def test_company_isolation_of_route(self):
        # Звено чужой компании на её проект — в маршрут нашей компании не попадает.
        self._link(actor=self.outsider, company=self.other_company,
                   project=self.other_project, section=None, human_user=self.outsider)
        self.assertFalse(Link.objects.filter(company=self.company).exists())
        decision = resolve_route(project=self.project)
        self.assertFalse(decision.routed)
        with self.assertRaises(PermissionDenied):
            resolve_route(section=self.section, actor=self.outsider)
        with self.assertRaises(PermissionDenied):
            resolve_route(project=self.other_project, actor=self.admin)

    def test_tools_outside_position_allowlist_never_granted(self):
        # Скилл шага требует инструмент вне allowlist должности → цель исключается.
        pos, skill, grant = self._agent(
            'S36-POS-04', 'S36-SKILL-04',
            tools=['mcp-sod.read'], step_tools=['mcp-sod.read', 'mcp-norms.search'],
        )
        self._link(agent_position=pos, agent_grant=grant, section=self.section2)
        decision = resolve_route(section=self.section2)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.excluded[0]['reason'], 'tool_not_granted')
        self.assertEqual(decision.excluded[0]['tools'], ['mcp-norms.search'])
        # Инструменты решения никогда не выходят за allowlist должности.
        self._link(section=self.section)
        decision = route_task(self._task())
        self.assertTrue(set(decision.tools) <= set(self.position.tools))
        self.assertNotIn('mcp-norms.search', set(
            t for target in decision.targets if target.position_id == pos.pk
            for t in target.tools
        ))

    def test_specificity_beats_priority_and_overlap_is_reported(self):
        project_link = self._link(section=None, priority=1)  # проект
        section_link = self._link(section=self.section, priority=100)  # раздел
        decision = route_task(self._task())
        self.assertEqual(decision.primary.link.pk, section_link.pk)
        self.assertEqual(decision.primary.specificity, 2)
        self.assertEqual(
            [item['link_id'] for item in decision.overridden], [project_link.pk],
        )
        # Без section-звена проектное участвует
        link_services.archive_link(section_link, actor=self.admin)
        decision = route_task(self._task())
        self.assertEqual(decision.primary.link.pk, project_link.pk)
        self.assertEqual(decision.primary.specificity, 1)

    def test_priority_number_wins_within_same_specificity(self):
        pos2, skill2, grant2 = self._agent('S36-POS-PR2', 'S36-SKILL-PR2')
        low = self._link(section=self.section, priority=5)
        high = self._link(
            agent_position=pos2, agent_grant=grant2, section=self.section, priority=50,
        )
        decision = route_task(self._task())
        self.assertEqual([t.link.pk for t in decision.targets], [low.pk])
        self.assertEqual([item['link_id'] for item in decision.overridden], [high.pk])
        self.assertEqual(decision.primary.priority, 5)

    def test_equal_priority_same_scope_keeps_all_agents(self):
        pos2, skill2, grant2 = self._agent('S36-POS-05', 'S36-SKILL-05')
        first = self._link(section=self.section, priority=10)
        second = self._link(
            agent_position=pos2, agent_grant=grant2, section=self.section, priority=10,
        )
        decision = route_task(self._task())
        self.assertEqual(len(decision.targets), 2)
        self.assertEqual({t.link.pk for t in decision.targets}, {first.pk, second.pk})
        self.assertEqual(
            [t.position.code for t in decision.targets],
            sorted([self.position.code, pos2.code]),
        )
        self.assertEqual(decision.overridden, ())

    def test_object_specific_link_beats_section_and_issue_beats_document(self):
        section_link = self._link(section=self.section, priority=1)
        doc_link = self._link(obj=self.document, priority=60)
        decision = route_task(self._task())
        self.assertEqual(decision.primary.link.pk, doc_link.pk)
        self.assertEqual(decision.primary.specificity, 3)
        issue_link = self._link(obj=self.issue, priority=50)
        decision = route_task(self._task())
        self.assertEqual(decision.primary.link.pk, issue_link.pk)
        self.assertIn(
            section_link.pk, [item['link_id'] for item in decision.overridden],
        )

    def test_route_by_section_and_object(self):
        self._link(section=self.section)
        self._link(section=self.section2)
        decision = resolve_route(section=self.section2)
        self.assertTrue(decision.routed)
        self.assertEqual(decision.primary.link.section_id, self.section2.pk)
        by_doc = resolve_route(obj=self.document)
        self.assertTrue(by_doc.routed)
        self.assertEqual(by_doc.primary.link.section_id, self.section.pk)
        by_issue = resolve_route(obj=self.issue)
        self.assertTrue(by_issue.routed)
        # Звенья только на разделах: запрос «проект целиком» без раздела их не
        # подхватывает (нет контекста раздела) — явный no_route, не fallback.
        by_project = resolve_route(project=self.project)
        self.assertFalse(by_project.routed)
        self.assertEqual(by_project.code, 'no_route')
        # Проектное звено (без раздела) отвечает на запрос проекта.
        project_link = self._link(section=None, priority=200)
        by_project = resolve_route(project=self.project)
        self.assertTrue(by_project.routed)
        self.assertEqual([t.link.pk for t in by_project.targets], [project_link.pk])

    def test_no_route_is_explicit_and_route_task_raises(self):
        decision = resolve_route(section=self.section)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.code, 'no_route')
        self.assertTrue(decision.reason)
        self.assertIsNone(decision.primary)
        with self.assertRaises(RouteNotFound) as ctx:
            route_task(self._task())
        self.assertEqual(ctx.exception.code, 'no_route')
        with self.assertRaises(ValueError):
            resolve_route(company=self.company)
        with self.assertRaises(ValidationError):
            resolve_route(obj=self.company)
        with self.assertRaises(ValueError):
            resolve_route(task=self._task(), section=self.section)

    def test_route_actor_must_see_task(self):
        self._link(section=self.section)
        task = self._task()
        # developer без членства в проекте не читает документ → отказ
        with self.assertRaises(PermissionDenied):
            resolve_route(task=task, actor=self.developer)
        # viewer компании читает документ → маршрут доступен
        decision = resolve_route(task=task, actor=self.viewer)
        self.assertTrue(decision.routed)
        with self.assertRaises(PermissionDenied):
            resolve_route(task=task, actor=self.outsider)

    def test_pinned_grant_limits_route_to_one_skill(self):
        pos = db_helpers.make_position(code='S36-POS-06')
        skill_a = db_helpers.make_approved_skill(code='S36-SKILL-06A')
        skill_b = db_helpers.make_approved_skill(code='S36-SKILL-06B')
        grant_a = db_helpers.make_active_grant(pos, skill_a)
        grant_b = db_helpers.make_active_grant(pos, skill_b)
        linked = self._link(
            agent_position=pos, agent_grant=grant_b, section=self.section2,
        )
        decision = resolve_route(section=self.section2)
        self.assertEqual({t.grant.pk for t in decision.targets}, {grant_b.pk})
        self.assertEqual({t.skill.pk for t in decision.targets}, {skill_b.pk})
        # Тот же линк без закреплённой выдачи отдаёт обе действующие выдачи.
        link_services.update_link(linked, actor=self.admin, agent_grant=None)
        decision = resolve_route(section=self.section2)
        self.assertEqual({t.grant.pk for t in decision.targets}, {grant_a.pk, grant_b.pk})

    def test_position_model_change_is_reflected_in_route(self):
        self._link(section=self.section)
        task = self._task()
        first = route_task(task)
        self.assertEqual(first.primary.position.primary_model, 'test-model-primary')
        registry.update_position(self.position, primary_model='test-model-v2')
        second = route_task(task)
        self.assertEqual(second.primary.position.primary_model, 'test-model-v2')
        self.assertEqual(second.primary.grant.pk, self.grant.pk)

    def test_no_issue_or_document_mutation(self):
        issue_before = Issue.objects.values().get(pk=self.issue.pk)
        document_before = Document.objects.values().get(pk=self.document.pk)
        version_before = DocumentVersion.objects.values().get(pk=self.version.pk)

        link = self._link(section=self.section)
        decision = route_task(self._task())
        self.assertTrue(decision.routed)
        other_issue = Issue.objects.create(
            document=self.document, version=self.version, author=self.admin,
            description='S36 second issue',
        )
        enqueue_from_route(
            resolve_route(section=self.section), document=self.document,
            version=self.version, issue=other_issue, enqueue=False,
        )
        link_services.update_link(link, actor=self.admin, priority=7)
        link_services.archive_link(link, actor=self.admin)

        self.assertEqual(Issue.objects.values().get(pk=self.issue.pk), issue_before)
        self.assertEqual(Document.objects.values().get(pk=self.document.pk), document_before)
        self.assertEqual(
            DocumentVersion.objects.values().get(pk=self.version.pk), version_before,
        )


class CoordinatorIntegrationTests(S36Base):
    def test_enqueue_from_route_creates_task_for_routed_target(self):
        self._link(section=self.section)
        decision = resolve_route(section=self.section)
        self.assertTrue(decision.routed)
        created = enqueue_from_route(
            decision, document=self.document, version=self.version,
            issue=self.issue, enqueue=False,
        )
        self.assertEqual(len(created), 1)
        task = created[0]
        self.assertEqual(task.position_id, self.position.pk)
        self.assertEqual(task.skill_id, self.skill.pk)
        self.assertEqual(task.status, ReviewTaskStatus.QUEUED)
        self.assertEqual(task.document_id, self.document.pk)
        self.assertEqual(task.issue_id, self.issue.pk)

    @override_settings(INSTITUTE_ROUTE_ENFORCEMENT=True)
    def test_coordinator_enforcement_allows_routed_task(self):
        self._link(section=self.section)
        task = self._task()
        run = _get_or_create_run(task)
        self.assertEqual(run.position_id, self.position.pk)
        self.assertEqual(run.grant_id, self.grant.pk)
        self.assertEqual(run.skill_id, self.skill.pk)

    @override_settings(INSTITUTE_ROUTE_ENFORCEMENT=True)
    def test_coordinator_enforcement_blocks_task_without_route(self):
        task = self._task()
        with self.assertRaises(NonRetryableReviewError) as ctx:
            _get_or_create_run(task)
        self.assertIn('Маршрут задачи', str(ctx.exception))

    @override_settings(INSTITUTE_ROUTE_ENFORCEMENT=True)
    def test_coordinator_enforcement_blocks_grant_outside_route(self):
        pos2, skill2, grant2 = self._agent('S36-POS-07', 'S36-SKILL-07')
        # Звено на раздел есть, но закреплена другая выдача (skill2) — задача
        # на (после позиция pos2) не должна исполняться по этой выдаче.
        self._link(agent_position=pos2, agent_grant=grant2, section=self.section)
        # Задача на нашей позиции: маршрут из звена даёт только pos2/grant2
        task = self._task()
        with self.assertRaises(NonRetryableReviewError) as ctx:
            _get_or_create_run(task)
        self.assertIn('не подтверждает', str(ctx.exception))

    def test_default_flag_off_keeps_legacy_behavior_without_links(self):
        with override_settings(INSTITUTE_ROUTE_ENFORCEMENT=False):
            task = self._task()
            run = _get_or_create_run(task)
        self.assertEqual(run.position_id, self.position.pk)
        self.assertEqual(SkillGrant.objects.filter(status='active').count(), 1)
