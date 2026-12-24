"""S-45 (FR-25): панель покрытия — HTTP-сценарии (флаг, RBAC, фильтры, формы решений)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from institute.domain.coverage_models import (
    CoverageDecision,
    CoverageDecisionAction,
    CoverageStatus,
)
from institute.domain.services import coverage
from institute.tests import ui_fixtures
from institute.tests.test_s45_coverage import CoverageBase
from storage.domain.models import Project


@override_settings(AI_CHECKS_ENABLED=True)
class CoveragePanelTests(CoverageBase):
    def _urls(self):
        return {
            'list': reverse('institute:coverage_list'),
            'detail': reverse('institute:coverage_detail', args=[self.registry.pk]),
            'assign': reverse('institute:coverage_item_assign', args=[self.item.pk]),
            'human_only': reverse('institute:coverage_item_human_only', args=[self.item.pk]),
            'reopen': reverse('institute:coverage_item_reopen', args=[self.item.pk]),
            'archive': reverse('institute:coverage_item_archive', args=[self.item.pk]),
        }

    def test_anonymous_redirected_to_login(self):
        urls = self._urls()
        for name in ('list', 'detail'):
            resp = self.client.get(urls[name])
            self.assertEqual(resp.status_code, 302)
            self.assertIn('/login/', resp['Location'])
        for name in ('assign', 'human_only', 'reopen', 'archive'):
            resp = self.client.post(urls[name], {})
            self.assertEqual(resp.status_code, 302)
            self.assertIn('/login/', resp['Location'])
        self.assertFalse(CoverageDecision.objects.exists())

    def test_user_without_profile_or_company_gets_403(self):
        no_profile = ui_fixtures.make_user('s45-no-profile', None, None)
        self.client.force_login(no_profile)
        self.assertEqual(self.client.get(self._urls()['list']).status_code, 403)
        self.assertEqual(self.client.get(self._urls()['detail']).status_code, 403)
        self.assertEqual(
            self.client.post(self._urls()['assign'], {'grant': self.grant.pk}).status_code,
            403,
        )
        self.assertFalse(CoverageDecision.objects.exists())

    def test_list_shows_sections_items_status_and_filters(self):
        second = coverage.add_coverage_item(
            actor=self.admin, section=self.registry, code='F-02', title='Ручная позиция',
        )
        self._human_only(second)
        self.client.force_login(self.viewer)
        resp = self.client.get(self._urls()['list'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('Панель покрытия разделов', body)
        self.assertIn(self.registry.code, body)
        self.assertIn('F-01', body)
        self.assertIn('F-02', body)
        self.assertIn('Не покрыто', body)
        self.assertIn('Только человек', body)
        self.assertIn(f'data-coverage-section-id="{self.registry.pk}"', body)
        self.assertIn(f'data-coverage-item-id="{self.item.pk}"', body)

        # Фильтр «требует решения» скрывает позицию human_only (в списке позиций).
        resp = self.client.get(self._urls()['list'], {'status': 'requires_decision'})
        body = resp.content.decode()
        self.assertIn('F-01', body)
        self.assertNotIn('F-02', body)

        resp = self.client.get(self._urls()['list'], {'status': 'covered'})
        body = resp.content.decode()
        self.assertNotIn(f'data-coverage-item-id="{self.item.pk}"', body)

        # Фильтр проекта: чужой/другой проект не показывается.
        other = Project.objects.create(
            company=self.company, code='S45-OTHER', name='Другой проект',
            status='active', created_by=self.admin,
        )
        resp = self.client.get(self._urls()['list'], {'project': other.pk})
        body = resp.content.decode()
        self.assertNotIn(self.registry.code, body)
        resp = self.client.get(self._urls()['list'], {'project': self.project.pk})
        self.assertIn(self.registry.code, resp.content.decode())

    def test_detail_shows_unresolved_positions_and_decisions_history(self):
        coverage.assign_skill_unit(self.item, actor=self.admin, grant=self.grant,
                                   reason='Назначен пилотный агент')
        coverage.reopen_item(self.item, actor=self.admin, reason='Пересмотр после отзыва')
        self.client.force_login(self.viewer)
        resp = self.client.get(self._urls()['detail'])
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('F-01', body)
        self.assertIn('Проверка раздела', body)
        self.assertIn('требует решения', body)
        self.assertIn('История решений', body)
        self.assertIn('Пересмотр после отзыва', body)
        self.assertIn('Назначен пилотный агент', body)
        # Viewer не видит форм решений.
        self.assertNotIn('data-coverage-form="assign"', body)
        self.assertNotIn('data-coverage-form="human_only"', body)

    def test_owner_sees_decision_forms(self):
        self.client.force_login(self.developer)
        resp = self.client.get(self._urls()['detail'])
        body = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        self.assertIn('data-coverage-form="assign"', body)
        self.assertIn('data-coverage-form="human_only"', body)
        self.assertIn('data-coverage-form="reopen"', body)
        self.assertIn('data-coverage-form="archive"', body)

    def test_viewer_cannot_decide_via_http(self):
        self.client.force_login(self.viewer)
        urls = self._urls()
        due = self._due().isoformat()
        cases = [
            ('assign', {'grant': self.grant.pk}),
            ('human_only', {
                'responsible': self.developer.pk, 'role': 'Инженер',
                'duty': 'Проверка', 'reason': 'Причина', 'due_date': due,
            }),
            ('reopen', {'reason': 'x'}),
            ('archive', {'reason': 'x'}),
        ]
        for name, payload in cases:
            with self.subTest(route=name):
                resp = self.client.post(urls[name], payload)
                self.assertEqual(resp.status_code, 403)
        self.item.refresh_from_db()
        self.assertIsNone(self.item.position_id)
        self.assertIsNone(self.item.human_owner_id)
        self.assertFalse(CoverageDecision.objects.exists())

    def test_admin_assign_and_owner_human_only_via_http(self):
        self.client.force_login(self.admin)
        resp = self.client.post(
            self._urls()['assign'], {'grant': self.grant.pk, 'reason': 'HTTP-назначение'},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], reverse('institute:coverage_detail', args=[self.registry.pk]))
        self.item.refresh_from_db()
        self.assertEqual(coverage.compute_coverage(self.item).status, CoverageStatus.COVERED)
        self.assertEqual(coverage.get_decisions(self.item).count(), 1)

        self.client.force_login(self.developer)
        resp = self.client.post(self._urls()['human_only'], {
            'responsible': self.developer.pk, 'role': 'Ведущий инженер',
            'duty': 'Ручная проверка', 'reason': 'Агент не применим',
            'due_date': self._due().isoformat(),
        })
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(coverage.compute_coverage(self.item).status, CoverageStatus.HUMAN_ONLY)
        self.assertEqual(coverage.get_decisions(self.item).count(), 2)

        resp = self.client.post(self._urls()['archive'], {'reason': 'В архив'})
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(coverage.compute_coverage(self.item).status, CoverageStatus.ARCHIVED)
        resp = self.client.post(self._urls()['reopen'], {'reason': 'Пересмотр'})
        self.assertEqual(resp.status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(coverage.compute_coverage(self.item).status, CoverageStatus.UNCOVERED)
        self.assertEqual(
            [d.action for d in coverage.get_decisions(self.item)],
            [
                CoverageDecisionAction.REOPEN, CoverageDecisionAction.ARCHIVE,
                CoverageDecisionAction.HUMAN_ONLY, CoverageDecisionAction.ASSIGN_SKILL_UNIT,
            ],
        )

    def test_invalid_human_only_form_shows_error_and_no_change(self):
        self.client.force_login(self.admin)
        resp = self.client.post(self._urls()['human_only'], {
            'responsible': self.developer.pk, 'role': 'Инженер',
            'duty': 'Проверка', 'reason': '', 'due_date': self._due().isoformat(),
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('data-coverage-error', resp.content.decode())
        self.item.refresh_from_db()
        self.assertIsNone(self.item.human_owner_id)
        self.assertFalse(CoverageDecision.objects.exists())

        resp = self.client.post(self._urls()['assign'], {'grant': 999999})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('data-coverage-error', resp.content.decode())
        self.assertFalse(CoverageDecision.objects.exists())

    def test_cross_company_detail_and_post_404(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self._urls()['list']).status_code, 200)
        body = self.client.get(self._urls()['list']).content.decode()
        self.assertNotIn(self.registry.code, body)
        self.assertEqual(self.client.get(self._urls()['detail']).status_code, 404)
        for name in ('assign', 'human_only', 'reopen', 'archive'):
            resp = self.client.post(self._urls()[name], {'grant': self.grant.pk, 'reason': 'x'})
            self.assertEqual(resp.status_code, 404)
        self.assertFalse(CoverageDecision.objects.exists())

    def test_unknown_ids_give_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse('institute:coverage_detail', args=[999999])).status_code, 404,
        )
        for name in ('coverage_item_assign', 'coverage_item_human_only',
                     'coverage_item_reopen', 'coverage_item_archive'):
            resp = self.client.post(reverse(f'institute:{name}', args=[999999]), {})
            self.assertEqual(resp.status_code, 404)


@override_settings(AI_CHECKS_ENABLED=False)
class CoverageFlagOffTests(CoverageBase):
    def test_flag_disabled_gives_404_and_no_writes(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse('institute:coverage_list'))
        self.assertEqual(resp.status_code, 404)
        resp = self.client.get(reverse('institute:coverage_detail', args=[self.registry.pk]))
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(
            reverse('institute:coverage_item_assign', args=[self.item.pk]),
            {'grant': self.grant.pk},
        )
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(CoverageDecision.objects.exists())
        self.item.refresh_from_db()
        self.assertIsNone(self.item.position_id)
