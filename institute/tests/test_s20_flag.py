"""S-20: гейт AI_CHECKS_ENABLED для маршрутов института и сплошной проход ai_checks.

- при AI_CHECKS_ENABLED=False все новые маршруты institute → 404 (и аноним, и
  аутентифицированный), данные не меняются;
- при True маршруты работают с RBAC (подробно — test_s17_ui);
- миграции institute 0010/0011 применимы и таблицы доступны независимо от флага
  (данные/схема от гейта не зависят; гейт — на маршрутах);
- сплошной статический проход по всем маршрутам ai_checks: каждая вьюха
  доходит до _ensure_enabled (сама или через helper).
"""

from __future__ import annotations

import inspect
import re

from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.test import override_settings
from django.urls import reverse

from ai_checks import urls as ai_checks_urls
from institute.domain.decision_models import FindingHumanDecision
from institute.domain.services import record_finding_decision
from institute.tests.ui_fixtures import InstituteDataTestCase
from issues.models import Issue, IssueClosureLog
from storage.domain.models import Document

MIGRATION = ('institute', '0010_findinghumandecision')
#: S-35a: eval-миграция перенумерована в 0011 и зависит от 0010 (единый head).
EVAL_MIGRATION = ('institute', '0011_evalrun_evalcaseresult')
#: S-32: кэш сверки (CacheGeneration/VerificationCacheEntry) — 0012, head один.
CACHE_MIGRATION = ('institute', '0012_verification_cache')
#: S-36: звенья/бригады — 0013 после кэша 0012 (единый линейный head).
LINKS_MIGRATION = ('institute', '0013_links_brigade')
#: S-33 fixes: провайдер EvalRun + baseline выдач — 0014 после 0013.
#: S-35: кадровый контур/циклы аттестации — 0015 после 0014.
#: S-45: реестр покрытия разделов — 0016 после 0015 (единый линейный head).
ROUTING_FIX_MIGRATION = ('institute', '0014_llm_provider_binding_and_grant_baseline')
S35_ATTESTATION_MIGRATION = ('institute', '0015_s35_attestation_cycle')
COVERAGE_MIGRATION = ('institute', '0016_coverage_registry')


@override_settings(AI_CHECKS_ENABLED=False)
class FeatureFlagOffTests(InstituteDataTestCase):
    def _routes(self):
        return {
            'review_list': reverse('institute:review_list'),
            'review_detail': reverse('institute:review_detail', args=[self.task.pk]),
            'finding_list': reverse('institute:finding_list'),
            'finding_detail': reverse('institute:finding_detail', args=[self.finding.pk]),
        }

    def test_all_institute_routes_return_404_when_flag_off_anonymous(self):
        for name, url in self._routes().items():
            with self.subTest(route=name):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 404, (name, resp.status_code))
        decision_url = reverse(
            'institute:finding_decision', args=[self.finding.pk],
        )
        resp = self.client.post(decision_url, {'decision': 'accepted', 'comment': 'x'})
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(
            decision_url, {'decision': 'accepted', 'comment': 'x'},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(FindingHumanDecision.objects.exists())

    def test_all_routes_return_404_when_flag_off_authenticated_and_data_unchanged(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        finding_before = self.finding.__class__.objects.values().get(pk=self.finding.pk)
        issue_before = Issue.objects.values().get(pk=self.issue.pk)
        document_before = Document.objects.values().get(pk=self.document.pk)

        for name, url in self._routes().items():
            with self.subTest(route=name):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 404, (name, resp.status_code))

        decision_url = reverse(
            'institute:finding_decision', args=[self.finding.pk],
        )
        before_count = FindingHumanDecision.objects.count()
        resp = self.client.post(decision_url, {
            'decision': 'accepted', 'comment': 'флаг выключен',
        })
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(
            decision_url, {'decision': 'accepted', 'comment': 'флаг выключен'},
            HTTP_HX_REQUEST='true',
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(FindingHumanDecision.objects.count(), before_count)
        self.assertEqual(
            FindingHumanDecision.objects.filter(finding=self.finding).count(), 0,
        )
        self.assertEqual(self.finding.__class__.objects.values().get(pk=self.finding.pk), finding_before)
        self.assertEqual(Issue.objects.values().get(pk=self.issue.pk), issue_before)
        self.assertEqual(Document.objects.values().get(pk=self.document.pk), document_before)
        self.assertFalse(IssueClosureLog.objects.exists())
        self.assertEqual(Issue.objects.get(pk=self.issue.pk).status, 'NEW')

    def test_migration_applied_and_single_head_regardless_of_flag(self):
        # Гейт False — а миграции 0010/0011 уже применены и таблицы доступны.
        # S-35a: 0011 (eval) зависит от 0010 (решения человека) — head один.
        loader = MigrationLoader(connection, ignore_no_migrations=True)
        self.assertIn(MIGRATION, loader.disk_migrations)
        self.assertIn(EVAL_MIGRATION, loader.disk_migrations)
        self.assertIn(CACHE_MIGRATION, loader.disk_migrations)
        self.assertIn(LINKS_MIGRATION, loader.disk_migrations)
        self.assertIn(ROUTING_FIX_MIGRATION, loader.disk_migrations)
        self.assertIn(S35_ATTESTATION_MIGRATION, loader.disk_migrations)
        self.assertIn(COVERAGE_MIGRATION, loader.disk_migrations)
        self.assertEqual(loader.graph.leaf_nodes('institute'), [COVERAGE_MIGRATION])
        applied = MigrationRecorder(connection).applied_migrations()
        self.assertIn(MIGRATION, applied)
        self.assertIn(EVAL_MIGRATION, applied)
        self.assertIn(CACHE_MIGRATION, applied)
        self.assertIn(ROUTING_FIX_MIGRATION, applied)
        self.assertIn(S35_ATTESTATION_MIGRATION, applied)
        self.assertIn(COVERAGE_MIGRATION, applied)
        self.assertIn(LINKS_MIGRATION, applied)
        tables = connection.introspection.table_names()
        for table in (
            'institute_findinghumandecision',
            'institute_evalrun',
            'institute_evalcaseresult',
            'institute_cachegeneration',
            'institute_verificationcacheentry',
            'institute_link',
            'institute_brigade',
            'institute_brigademember',
            'institute_linkauditevent',
            'institute_attestationcycle',
            'institute_attestationevent',
            'institute_positionemployment',
            'institute_coveragesection',
            'institute_coverageitem',
            'institute_coveragedecision',
        ):
            self.assertIn(table, tables)
        # Схема/слой данных от фича-флага не зависит: запись сервисом (не
        # HTTP-маршрут) при False технически возможна — гейт стоит на вьюхах.
        checker = self.user('checker')
        row = record_finding_decision(
            user=checker, finding=self.finding,
            decision='accepted', comment='данные не зависят от флага',
        )
        self.assertTrue(row.pk)
        self.assertEqual(FindingHumanDecision.objects.count(), 1)

    def test_ai_checks_every_routed_view_reaches_ensure_enabled(self):
        """Сплошной проход по ai_checks/urls.py: пропусков гейта нет."""
        patterns = list(ai_checks_urls.urlpatterns)
        self.assertGreater(len(patterns), 0)
        missing = []
        for pattern in patterns:
            view = pattern.callback
            source = inspect.getsource(view)
            if '_ensure_enabled(' in source:
                continue
            module = inspect.getmodule(view)
            helper_hit = False
            for name in set(re.findall(r'([A-Za-z_]\w*)\(', source)):
                helper = getattr(module, name, None)
                if helper is None or not callable(helper):
                    continue
                try:
                    helper_source = inspect.getsource(helper)
                except (OSError, TypeError):
                    continue
                if '_ensure_enabled(' in helper_source:
                    helper_hit = True
                    break
            if not helper_hit:
                missing.append(getattr(pattern, 'name', None) or str(view))
        self.assertEqual(missing, [], f'Вьюхи ai_checks без гейта флага: {missing}')


@override_settings(AI_CHECKS_ENABLED=True)
class FeatureFlagOnSmokeTests(InstituteDataTestCase):
    def test_routes_work_with_flag_on_and_rbac(self):
        checker = self.user('checker')
        self.client.force_login(checker)
        self.assertEqual(
            self.client.get(reverse('institute:review_list')).status_code, 200,
        )
        self.assertEqual(
            self.client.get(reverse('institute:finding_detail', args=[self.finding.pk])).status_code,
            200,
        )
        resp = self.client.post(
            reverse('institute:finding_decision', args=[self.finding.pk]),
            {'decision': 'accepted', 'comment': 'флаг включён'},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(FindingHumanDecision.objects.count(), 1)
        # observer при включённом флаге по-прежнему только читает
        viewer = self.user('viewer')
        self.client.force_login(viewer)
        self.assertEqual(
            self.client.get(reverse('institute:finding_detail', args=[self.finding.pk])).status_code,
            200,
        )
        resp = self.client.post(
            reverse('institute:finding_decision', args=[self.finding.pk]),
            {'decision': 'accepted', 'comment': 'нельзя'},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(FindingHumanDecision.objects.count(), 1)
