"""S-36 (FR-23): бригады (Brigade) — объединение звеньев под задачу."""

from __future__ import annotations

from django.contrib import admin as django_admin
from django.core.exceptions import PermissionDenied, ValidationError

from institute.admin import (
    BrigadeAdmin,
    BrigadeMemberAdmin,
    LinkAdmin,
    LinkAuditEventAdmin,
)
from institute.domain.link_models import (
    AuditAction,
    Brigade,
    BrigadeMember,
    BrigadeStatus,
    Link,
    LinkAuditEvent,
    LinkStatus,
)
from institute.domain.services import brigade as brigade_services
from institute.domain.services import links as link_services
from institute.domain.services import registry
from institute.domain.services.links import RouteNotFound, resolve_brigade_route
from institute.tests import db_helpers
from institute.tests.test_s36_links import S36Base, make_user


class BrigadeServiceTests(S36Base):
    def _brigade(self, *, actor=None, project='default', coordinator=None, name='Бригада S36'):
        return brigade_services.create_brigade(
            actor=actor or self.admin,
            company=self.company,
            name=name,
            task='Сверка раздела S1',
            coordinator=coordinator or self.gip,
            project=self.project if project == 'default' else project,
        )

    def test_create_brigade_and_audit(self):
        brigade = self._brigade()
        self.assertEqual(brigade.status, BrigadeStatus.ACTIVE)
        self.assertEqual(brigade.company_id, self.company.pk)
        self.assertEqual(brigade.project_id, self.project.pk)
        self.assertEqual(brigade.coordinator_id, self.gip.pk)
        self.assertEqual(brigade.created_by_id, self.admin.pk)
        self.assertEqual(brigade.task, 'Сверка раздела S1')
        event = LinkAuditEvent.objects.get(brigade=brigade, action=AuditAction.BRIGADE_CREATED)
        self.assertEqual(event.payload['coordinator_id'], self.gip.pk)

    def test_coordinator_and_project_must_belong_to_company(self):
        with self.assertRaises(ValidationError) as ctx:
            self._brigade(coordinator=self.outsider)
        self.assertIn('coordinator', ctx.exception.message_dict)
        with self.assertRaises(ValidationError) as ctx:
            self._brigade(project=self.other_project)
        self.assertIn('project', ctx.exception.message_dict)
        with self.assertRaises(ValidationError):
            brigade_services.create_brigade(
                actor=self.admin, company=self.company, name='  ', task='x',
                coordinator=self.gip, project=self.project,
            )
        with self.assertRaises(ValidationError):
            brigade_services.create_brigade(
                actor=self.admin, company=self.company, name='x', task='   ',
                coordinator=self.gip, project=self.project,
            )

    def test_only_admin_or_gip_manage_brigades(self):
        for actor in (self.developer, self.viewer, self.outsider):
            with self.subTest(actor=actor.username):
                with self.assertRaises(PermissionDenied):
                    self._brigade(actor=actor, name=f'Чужая {actor.username}')
        brigade = self._brigade(actor=self.gip)
        link = self._link(section=self.section)
        for actor in (self.developer, self.viewer, self.outsider):
            with self.assertRaises(PermissionDenied):
                brigade_services.archive_brigade(brigade, actor=actor)
            with self.assertRaises(PermissionDenied):
                brigade_services.add_brigade_link(brigade, link, actor=actor)
        # superuser (не член компании) вправе администрировать
        root = make_user('s36-brigade-root', self.other_company, 'admin', superuser=True)
        archived = brigade_services.archive_brigade(brigade, actor=root, reason='root')
        self.assertEqual(archived.status, BrigadeStatus.ARCHIVED)

    def test_duplicate_active_brigade_name_rejected(self):
        self._brigade(name='Unique S36')
        with self.assertRaises(ValidationError):
            self._brigade(name='Unique S36')
        # архивное имя не мешает создать новую действующую бригаду
        first = Brigade.objects.get(name='Unique S36')
        brigade_services.archive_brigade(first, actor=self.admin)
        second = self._brigade(name='Unique S36')
        self.assertNotEqual(second.pk, first.pk)

    def test_add_and_remove_link_with_audit(self):
        brigade = self._brigade()
        link = self._link(section=self.section)
        member = brigade_services.add_brigade_link(
            brigade, link, actor=self.admin, role_in_brigade='сборщик',
        )
        self.assertEqual(member.brigade_id, brigade.pk)
        self.assertEqual(member.link_id, link.pk)
        self.assertEqual(member.added_by_id, self.admin.pk)
        self.assertEqual(member.role_in_brigade, 'сборщик')
        with self.assertRaises(ValidationError):
            brigade_services.add_brigade_link(brigade, link, actor=self.admin)
        self.assertEqual(BrigadeMember.objects.filter(brigade=brigade).count(), 1)
        self.assertEqual(
            [l.pk for l in brigade_services.list_brigade_links(brigade)], [link.pk],
        )
        self.assertTrue(LinkAuditEvent.objects.filter(
            brigade=brigade, action=AuditAction.MEMBER_ADDED,
        ).exists())
        brigade_services.remove_brigade_link(brigade, link, actor=self.admin)
        self.assertFalse(BrigadeMember.objects.filter(brigade=brigade).exists())
        self.assertTrue(LinkAuditEvent.objects.filter(
            brigade=brigade, action=AuditAction.MEMBER_REMOVED,
        ).exists())
        with self.assertRaises(ValidationError):
            brigade_services.remove_brigade_link(brigade, link, actor=self.admin)

    def test_link_must_match_brigade_company_project_and_status(self):
        brigade = self._brigade()  # проект self.project
        # звено другого проекта той же компании
        other_project_link = self._link(section=None, project=self.project2)
        with self.assertRaises(ValidationError) as ctx:
            brigade_services.add_brigade_link(brigade, other_project_link, actor=self.admin)
        self.assertIn('link', ctx.exception.message_dict)
        # звено другой компании
        foreign_link = self._link(
            actor=self.outsider, company=self.other_company,
            project=self.other_project, section=None,
            human_user=self.outsider,
        )
        with self.assertRaises(ValidationError) as ctx:
            brigade_services.add_brigade_link(brigade, foreign_link, actor=self.admin)
        self.assertIn('link', ctx.exception.message_dict)
        # архивное звено
        archived_link = self._link(section=self.section)
        archived_link = link_services.archive_link(archived_link, actor=self.admin)
        with self.assertRaises(ValidationError) as ctx:
            brigade_services.add_brigade_link(brigade, archived_link, actor=self.admin)
        self.assertIn('link', ctx.exception.message_dict)
        # действующее звено того же проекта — можно
        fresh = self._link(section=self.section2)
        brigade_services.add_brigade_link(brigade, fresh, actor=self.admin)

    def test_archived_brigade_composition_is_frozen(self):
        brigade = self._brigade()
        link = self._link(section=self.section)
        brigade_services.archive_brigade(brigade, actor=self.admin)
        with self.assertRaises(ValidationError):
            brigade_services.add_brigade_link(brigade, link, actor=self.admin)
        brigade_services.restore_brigade(brigade, actor=self.admin)
        member = brigade_services.add_brigade_link(brigade, link, actor=self.admin)
        brigade_services.archive_brigade(brigade, actor=self.admin)
        with self.assertRaises(ValidationError):
            brigade_services.remove_brigade_link(brigade, link, actor=self.admin)
        self.assertIsNotNone(member.pk)

    def test_brigade_without_project_accepts_links_of_any_company_project(self):
        brigade = self._brigade(project=None)
        link_a = self._link(section=self.section)
        link_b = self._link(section=None, project=self.project2)
        brigade_services.add_brigade_link(brigade, link_a, actor=self.admin)
        brigade_services.add_brigade_link(brigade, link_b, actor=self.admin)
        self.assertEqual(BrigadeMember.objects.filter(brigade=brigade).count(), 2)

    def test_update_brigade_fields(self):
        brigade = self._brigade()
        updated = brigade_services.update_brigade(
            brigade, actor=self.admin, name='  Новая бригада ', task=' Новая задача ',
            coordinator=self.admin,
        )
        self.assertEqual(updated.name, 'Новая бригада')
        self.assertEqual(updated.task, 'Новая задача')
        self.assertEqual(updated.coordinator_id, self.admin.pk)
        with self.assertRaises(ValueError):
            brigade_services.update_brigade(brigade, actor=self.admin, company=self.other_company)
        with self.assertRaises(ValidationError):
            brigade_services.update_brigade(brigade, actor=self.admin, coordinator=self.outsider)
        with self.assertRaises(ValidationError):
            brigade_services.update_brigade(
                brigade, actor=self.admin, project=self.other_project,
            )

    def test_delete_only_archived_and_audit_kept(self):
        brigade = self._brigade()
        link = self._link(section=self.section)
        brigade_services.add_brigade_link(brigade, link, actor=self.admin)
        with self.assertRaises(ValidationError):
            brigade_services.delete_brigade(brigade, actor=self.admin)
        # архивное звено в бригаде удалить нельзя, пока оно в бригаде
        archived_link = self._link(section=self.section2)
        brigade_services.add_brigade_link(brigade, archived_link, actor=self.admin)
        link_services.archive_link(archived_link, actor=self.admin)
        with self.assertRaises(ValidationError):
            link_services.delete_link(archived_link, actor=self.admin)
        brigade_services.archive_brigade(brigade, actor=self.admin, reason='закрыта')
        brigade_services.delete_brigade(brigade, actor=self.admin)
        self.assertFalse(Brigade.objects.filter(pk=brigade.pk).exists())
        self.assertFalse(BrigadeMember.objects.filter(brigade_id=brigade.pk).exists())
        self.assertTrue(Link.objects.filter(pk=link.pk).exists())
        event = LinkAuditEvent.objects.filter(action=AuditAction.BRIGADE_DELETED).first()
        self.assertIsNotNone(event)
        self.assertIsNone(event.brigade_id)
        self.assertEqual(event.payload['brigade_id'], brigade.pk)
        self.assertEqual(
            event.payload['member_link_ids'], sorted([link.pk, archived_link.pk]),
        )


class BrigadeRoutingTests(S36Base):
    def _brigade(self, *, project='default'):
        return brigade_services.create_brigade(
            actor=self.admin, company=self.company, name='Бригада-маршрут',
            task='Маршрут из звеньев', coordinator=self.gip,
            project=self.project if project == 'default' else project,
        )

    def test_brigade_route_uses_only_active_member_links_and_grants(self):
        pos2, skill2, grant2 = self._agent('S36-POS-11', 'S36-SKILL-11')
        pos3, skill3, grant3 = self._agent('S36-POS-12', 'S36-SKILL-12')
        brigade = self._brigade()
        link1 = self._link(section=self.section)
        link2 = self._link(agent_position=pos2, agent_grant=grant2, section=self.section)
        link3 = self._link(agent_position=pos3, agent_grant=grant3, section=self.section2)
        for link in (link1, link2, link3):
            brigade_services.add_brigade_link(brigade, link, actor=self.admin)
        # Выдача звена 2 отозвана → цель не выдаётся
        registry.revoke_grant(grant2, by='test', reason='отозвана')
        # Звено 3 архивировано → не участвует
        link_services.archive_link(link3, actor=self.admin)
        decision = resolve_brigade_route(brigade)
        self.assertTrue(decision.routed)
        self.assertEqual({t.link.pk for t in decision.targets}, {link1.pk})
        self.assertEqual({t.position.pk for t in decision.targets}, {self.position.pk})
        self.assertEqual({t.grant.pk for t in decision.targets}, {self.grant.pk})
        reasons = {item['reason'] for item in decision.excluded}
        self.assertIn('grant_not_active', reasons)
        self.assertIn('link_archived', reasons)
        # Ссылка/человек/должность не смешиваются
        target = decision.primary
        self.assertEqual(target.human.pk, self.developer.pk)
        self.assertEqual(target.position.pk, self.position.pk)

    def test_archived_brigade_has_no_route_and_no_silent_fallback(self):
        brigade = self._brigade()
        link = self._link(section=self.section)
        brigade_services.add_brigade_link(brigade, link, actor=self.admin)
        self.assertTrue(resolve_brigade_route(brigade).routed)
        archived = brigade_services.archive_brigade(brigade, actor=self.admin)
        decision = resolve_brigade_route(archived)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.code, 'no_route')
        with self.assertRaises(RouteNotFound):
            decision.require()
        restored = brigade_services.restore_brigade(archived, actor=self.admin)
        self.assertTrue(resolve_brigade_route(restored).routed)

    def test_empty_brigade_route_is_explicit(self):
        brigade = self._brigade()
        decision = resolve_brigade_route(brigade)
        self.assertFalse(decision.routed)
        self.assertEqual(decision.code, 'no_route')
        self.assertIn('нет действующих звеньев', decision.reason.lower())

    def test_brigade_route_actor_company_check(self):
        brigade = self._brigade()
        self._link(section=self.section)
        with self.assertRaises(PermissionDenied):
            resolve_brigade_route(brigade, actor=self.outsider)
        viewer_decision = resolve_brigade_route(brigade, actor=self.viewer)
        self.assertFalse(viewer_decision.routed)
        self.assertEqual(viewer_decision.code, 'no_route')


class LinkAdminReadOnlyTests(S36Base):
    def test_admin_is_registered_read_only(self):
        site = django_admin.site
        self.assertIsInstance(site._registry.get(type(self._link(section=self.section))), LinkAdmin)
        link = Link.objects.first()
        link_admin = site._registry[Link]
        self.assertFalse(link_admin.has_add_permission(None))
        self.assertFalse(link_admin.has_change_permission(None, link))
        self.assertFalse(link_admin.has_delete_permission(None, link))
        brigade_admin = site._registry[Brigade]
        self.assertIsInstance(brigade_admin, BrigadeAdmin)
        for method in ('has_add_permission', 'has_delete_permission'):
            self.assertFalse(getattr(brigade_admin, method)(None))
        self.assertFalse(brigade_admin.has_change_permission(None))
        self.assertFalse(site._registry[BrigadeMember].has_delete_permission(None))
        self.assertIsInstance(site._registry[BrigadeMember], BrigadeMemberAdmin)
        audit_admin = site._registry[LinkAuditEvent]
        self.assertIsInstance(audit_admin, LinkAuditEventAdmin)
        self.assertFalse(audit_admin.has_add_permission(None))
        self.assertFalse(audit_admin.has_change_permission(None))
        self.assertFalse(audit_admin.has_delete_permission(None))
