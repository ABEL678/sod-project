"""S-32 (FR-12): кэш результатов сверки — ключ, TTL, инвалидация, изоляция.

Покрывает: детерминированный канонический SHA-256-ключ (компания/проект/права/
корпус/редакция/версия скилла/модель → разные ключи); hit/TTL/повторную и
конкурентную запись; явную инвалидацию и generation-токены по каждому событию
(права, редакция документа, чанк, версия/утверждение скилла, модель должности,
выдача, замечание, архив проекта); отсутствие межклиентской утечки; отсутствие
сырого ответа LLM/промпта в записи; интеграцию с реальным конвейером
collector → verifier (повторная задача получает hit без вызова LLM, но права и
лимиты проверяются до кэша).
"""

from __future__ import annotations

import json
import threading
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from ai_checks.domain.models import LLMCallLog
from institute.domain.cache_models import CacheGeneration, VerificationCacheEntry
from institute.domain.findings import CANDIDATE_CONFIRMED
from institute.domain.models import ReviewTask
from institute.domain.services import cache, dispatcher, registry
from institute.domain.services.cache import (
    CacheKeyInputs,
    canonical_cache_key,
    canonical_json,
    get_cached,
    get_or_compute,
    invalidate_for_access,
    invalidate_for_company,
    store_cached,
)
from institute.domain.services.collector import CollectorRefusedError, collect_evidence
from institute.domain.services.pipeline import (
    FindingInfrastructureError,
    collect_finding,
)
from institute.tests.collector_fixtures import (
    CHUNK_TEXT,
    ISSUE_TEXT,
    CollectorFixtureMixin,
    ScriptedProvider,
    VERIFIER_POSITION_CODE,
    VERIFIER_SKILL_REF,
    confirmed,
)
from institute.tests import db_helpers
from storage.domain.models import Company, DocumentVersion, ProjectMembership, UserProfile

ALLOWED_COLLECTOR_KEYS = {
    'schema', 'status', 'citation', 'conflicts', 'abstention_reason',
    'position_code', 'model', 'skill_ref', 'step_id',
}
ALLOWED_VERIFIER_KEYS = ALLOWED_COLLECTOR_KEYS | {'instruction_ref'}


def _base_inputs(**overrides) -> CacheKeyInputs:
    data = dict(
        kind='collector',
        company_id=1,
        project_id=2,
        access_scope='scope-a',
        corpus_snapshot_hash='corpus-a',
        input_hash='input-a',
        version_id=10,
        version_hash='ver-a',
        issue_id=20,
        document_id=30,
        skill_id=40,
        skill_code='SK',
        skill_version=1,
        skill_snapshot_hash='skill-snap-a',
        step_id='s2',
        prompt_version='prompt@v1',
        prompt_hash='prompt-hash-a',
        model='model-a',
        position_id=50,
        generations=(('access', 'g1'), ('project:2', 'p1')),
    )
    data.update(overrides)
    return CacheKeyInputs(**data)


class CacheKeyTests(SimpleTestCase):
    def test_same_inputs_same_key_and_generation_order_irrelevant(self):
        first = canonical_cache_key(_base_inputs())
        second = canonical_cache_key(_base_inputs())
        reordered = canonical_cache_key(_base_inputs(
            generations=(('project:2', 'p1'), ('access', 'g1')),
        ))
        self.assertEqual(first, second)
        self.assertEqual(first, reordered)
        self.assertEqual(len(first), 64)
        int(first, 16)

    def test_every_key_component_changes_key(self):
        base = canonical_cache_key(_base_inputs())
        variants = {
            'kind': dict(kind='verifier'),
            'company_id': dict(company_id=999),
            'project_id': dict(project_id=999),
            'access_scope': dict(access_scope='scope-b'),
            'corpus_snapshot_hash': dict(corpus_snapshot_hash='corpus-b'),
            'input_hash': dict(input_hash='input-b'),
            'version_id': dict(version_id=999),
            'version_hash': dict(version_hash='ver-b'),
            'issue_id': dict(issue_id=999),
            'document_id': dict(document_id=999),
            'skill_id': dict(skill_id=999),
            'skill_code': dict(skill_code='SK2'),
            'skill_version': dict(skill_version=2),
            'skill_snapshot_hash': dict(skill_snapshot_hash='skill-snap-b'),
            'step_id': dict(step_id='verify'),
            'prompt_version': dict(prompt_version='prompt@v2'),
            'prompt_hash': dict(prompt_hash='prompt-hash-b'),
            'model': dict(model='model-b'),
            'position_id': dict(position_id=999),
            'generations': dict(generations=(('access', 'g2'), ('project:2', 'p1'))),
            'key_version': dict(key_version='institute.verification_cache.v2'),
        }
        for name, change in variants.items():
            with self.subTest(field=name):
                self.assertNotEqual(base, canonical_cache_key(_base_inputs(**change)))

    def test_canonical_json_is_order_independent(self):
        self.assertEqual(canonical_json({'b': 1, 'a': [2, {'d': 4, 'c': 3}]}),
                         canonical_json({'a': [2, {'c': 3, 'd': 4}], 'b': 1}))

    def test_corpus_hash_tracks_fragment_text_and_parsed_text(self):
        class _F:
            index, source_type, chunk_id = 1, 'project', 7
            text, document_title = 'Текст А', 'Док'
            norm_document, norm_clause, norm_revision = 'СП', '1.1', 'v1'
            section, page_from, page_to, ocr_confidence = 'W1', 1, 2, None

        first = cache.corpus_snapshot_hash([_F()], 'полный текст')
        self.assertEqual(first, cache.corpus_snapshot_hash([_F()], 'полный текст'))
        self.assertNotEqual(first, cache.corpus_snapshot_hash([_F()], 'другой текст'))
        _F.text = 'Текст Б'
        self.assertNotEqual(first, cache.corpus_snapshot_hash([_F()], 'полный текст'))


class CacheStorageTests(TransactionTestCase):
    def test_store_get_hit_metadata_and_ttl(self):
        now = timezone.now()
        key = 'a' * 64
        store_cached(key, {'status': 'confirmed', 'n': 1}, kind='test', ttl_seconds=60, now=now)
        self.assertEqual(get_cached(key, now=now + timedelta(seconds=30)),
                         {'status': 'confirmed', 'n': 1})
        entry = VerificationCacheEntry.objects.get(key=key)
        self.assertEqual(entry.hit_count, 1)
        self.assertIsNotNone(entry.last_hit_at)
        # Повторный hit инкрементит счётчик; истёкший ключ удаляется → None.
        self.assertIsNotNone(get_cached(key, now=now + timedelta(seconds=59)))
        self.assertIsNone(get_cached(key, now=now + timedelta(seconds=61)))
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    @override_settings(INSTITUTE_CACHE_TTL_SECONDS=5)
    def test_ttl_from_setting_and_purge_expired(self):
        now = timezone.now()
        store_cached('t' * 64, {'ok': True}, now=now)
        entry = VerificationCacheEntry.objects.get(key='t' * 64)
        self.assertEqual(entry.expires_at, now + timedelta(seconds=5))
        self.assertEqual(cache.purge_expired(now=now + timedelta(seconds=6)), 1)
        self.assertFalse(VerificationCacheEntry.objects.exists())

    def test_get_or_compute_hit_skips_compute_but_calls_authorize(self):
        calls = {'compute': 0, 'authorize': 0}

        def compute():
            calls['compute'] += 1
            return {'status': 'confirmed', 'n': calls['compute']}

        def authorize():
            calls['authorize'] += 1

        key = 'b' * 64
        first = get_or_compute(key, compute, authorize=authorize, cacheable=lambda r: True,
                               kind='test', company_id=1, project_id=2, access_scope='s')
        second = get_or_compute(key, compute, authorize=authorize, cacheable=lambda r: True,
                                kind='test', company_id=1, project_id=2, access_scope='s')
        self.assertEqual(first, {'status': 'confirmed', 'n': 1})
        self.assertEqual(second, first)
        self.assertEqual(calls['compute'], 1)
        self.assertEqual(calls['authorize'], 2)

    def test_get_or_compute_authorize_denies_even_on_cache_hit(self):
        key = 'c' * 64
        store_cached(key, {'status': 'confirmed'}, kind='test')
        called = {'compute': 0}

        def compute():
            called['compute'] += 1
            return {'status': 'confirmed'}

        def deny():
            raise PermissionError('нет прав')

        with self.assertRaises(PermissionError):
            get_or_compute(key, compute, authorize=deny, cacheable=lambda r: True)
        self.assertEqual(called['compute'], 0)

    def test_get_or_compute_does_not_cache_without_explicit_permission(self):
        key = 'd' * 64
        calls = {'compute': 0}

        def compute():
            calls['compute'] += 1
            return {'status': 'insufficient_data'}

        get_or_compute(key, compute)
        get_or_compute(key, compute, cacheable=lambda r: False)
        self.assertEqual(calls['compute'], 2)
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_repeat_write_single_row_latest_payload(self):
        key = 'e' * 64
        now = timezone.now()
        store_cached(key, {'rev': 1}, kind='test', ttl_seconds=60, now=now)
        store_cached(key, {'rev': 2}, kind='test', ttl_seconds=120, now=now)
        entries = VerificationCacheEntry.objects.filter(key=key)
        self.assertEqual(entries.count(), 1)
        entry = entries.get()
        self.assertEqual(entry.payload, {'rev': 2})
        self.assertEqual(entry.expires_at, now + timedelta(seconds=120))

    def test_concurrent_store_same_key_one_row(self):
        key = 'f' * 64
        results: list[str] = []
        lock = threading.Lock()

        def writer(number: int):
            try:
                store_cached(key, {'writer': number}, kind='test', ttl_seconds=60)
                with lock:
                    results.append('ok')
            except Exception as exc:  # noqa: BLE001 — фиксируем для ассерта
                with lock:
                    results.append(f'{type(exc).__name__}: {exc}')
            finally:
                connections.close_all()

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results, ['ok'] * 4)
        self.assertEqual(VerificationCacheEntry.objects.filter(key=key).count(), 1)
        self.assertIn(get_cached(key)['writer'], (0, 1, 2, 3))

    def test_invalidate_company_isolated_between_tenants(self):
        key_a = '1' * 64
        key_b = '2' * 64
        store_cached(key_a, {'tenant': 'A'}, kind='collector', company_id=1, project_id=10)
        store_cached(key_b, {'tenant': 'B'}, kind='collector', company_id=2, project_id=20)
        invalidate_for_company(1)
        self.assertIsNone(get_cached(key_a))
        self.assertEqual(get_cached(key_b), {'tenant': 'B'})


class CacheAccessScopeTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self._suffix = timezone.now().strftime('%H%M%S%f')
        self.company = Company.objects.create(name=f'Cache Co A {self._suffix}')
        self.other_company = Company.objects.create(name=f'Cache Co B {self._suffix}')
        user_model = get_user_model()
        self.user = user_model.objects.create_user(f'cache-user-{self._suffix}', password='x')
        self.other = user_model.objects.create_user(f'cache-other-{self._suffix}', password='x')
        # storage-сигнал создаёт UserProfile при создании User; привязываем
        # компанию и роль существующему профилю.
        self.profile = UserProfile.objects.get(user=self.user)
        self.profile.company = self.company
        self.profile.role = 'viewer'
        self.profile.save()

    def test_different_rights_give_different_scope(self):
        scope_viewer = cache.access_scope_for_user(self.user)
        self.profile.role = 'admin'
        self.profile.save()
        scope_admin = cache.access_scope_for_user(self.user)
        self.assertNotEqual(scope_viewer, scope_admin)

        other_profile = UserProfile.objects.get(user=self.other)
        other_profile.company = self.company
        other_profile.role = 'viewer'
        other_profile.save()
        scope_other_user = cache.access_scope_for_user(self.other)
        self.assertNotEqual(scope_viewer, scope_other_user)
        other_profile.role = 'gip'
        other_profile.save()
        self.assertNotEqual(scope_other_user, cache.access_scope_for_user(self.other))

    def test_company_superuser_membership_sections_change_scope(self):
        base = cache.access_scope_for_user(self.user)
        self.profile.company = self.other_company
        self.profile.save()
        changed_company = cache.access_scope_for_user(self.user)
        self.assertNotEqual(base, changed_company)

        # superuser-признак и membership также входят в отпечаток.
        self.user.is_superuser = True
        self.user.save(update_fields=['is_superuser'])
        self.assertNotEqual(changed_company, cache.access_scope_for_user(self.user))

        project = self._make_project()
        before_membership = cache.access_scope_for_user(self.user)
        membership = ProjectMembership.objects.create(
            project=project, user=self.user, role_in_project='viewer',
        )
        after_membership = cache.access_scope_for_user(self.user)
        self.assertNotEqual(before_membership, after_membership)
        membership.delete()
        self.assertEqual(before_membership, cache.access_scope_for_user(self.user))

    def test_role_change_signal_invalidates_entries(self):
        key = '9' * 64
        store_cached(key, {'r': 1}, kind='collector', company_id=self.company.pk,
                     access_scope=cache.access_scope_for_user(self.user))
        self.profile.role = 'admin'
        self.profile.save()
        self.assertIsNone(get_cached(key))
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_membership_signal_invalidates_entries(self):
        project = self._make_project()
        key = '8' * 64
        store_cached(key, {'r': 1}, kind='collector', company_id=self.company.pk,
                     project_id=project.pk)
        ProjectMembership.objects.create(project=project, user=self.user, role_in_project='viewer')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_allowed_sections_m2m_change_invalidates_entries(self):
        from storage.domain.models import Section
        project = self._make_project()
        section = Section.objects.create(
            project=project, code='CACHE-SEC', name='Раздел (фикстура)', order=1,
        )
        key = '7' * 64
        store_cached(key, {'r': 1}, kind='collector', company_id=self.company.pk)
        self.profile.allowed_sections.add(section)
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def _make_project(self):
        from storage.domain.models import Project
        return Project.objects.create(
            company=self.company, code=f'CACHE-{self._suffix}', name='Cache проект',
            status='active', created_by=self.user,
        )


class CacheInvalidationTests(CollectorFixtureMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.company_id = self.document.project.company_id
        self.project_id = self.document.project_id

    def _generation_names(self, **ids):
        names = ['access', 'corpus:internal']
        for prefix in ('company', 'project', 'document', 'issue', 'skill', 'position'):
            value = ids.get(f'{prefix}_id')
            if value is not None:
                names.append(f'{prefix}:{value}')
        return names

    def _key(self, **ids):
        gens = cache.current_generations(self._generation_names(**ids))
        inputs = CacheKeyInputs(
            kind='collector',
            company_id=ids.get('company_id'),
            project_id=ids.get('project_id'),
            access_scope='scope-test',
            corpus_snapshot_hash='corpus-test',
            input_hash=cache.issue_input_hash(self.task),
            version_id=self.version.pk,
            version_hash=cache.version_hash(self.task),
            issue_id=ids.get('issue_id'),
            document_id=ids.get('document_id'),
            skill_id=ids.get('skill_id'),
            skill_code='SK',
            skill_version=1,
            skill_snapshot_hash='snap',
            step_id='s2',
            prompt_version='v1',
            prompt_hash='ph',
            model=ids.get('model', 'm'),
            position_id=ids.get('position_id'),
            generations=gens,
        )
        return canonical_cache_key(inputs)

    def _scope_ids(self):
        return dict(
            company_id=self.company_id, project_id=self.project_id,
            document_id=self.document.pk, issue_id=self.issue.pk,
            skill_id=self.skill.pk, position_id=self.position.pk,
        )

    def _put(self, ids, payload=None):
        key = self._key(**ids)
        store_cached(key, payload or {'status': 'confirmed'}, kind='collector', **ids)
        return key

    def test_position_model_change_invalidates(self):
        ids = self._scope_ids()
        key = self._put(ids)
        registry.update_position(self.position, primary_model='test-model-primary-v2')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())
        self.assertNotEqual(key, self._key(**{**ids, 'model': 'test-model-primary-v2'}))

    def test_position_fallback_change_and_archive_invalidate(self):
        ids = self._scope_ids()
        key = self._put(ids)
        registry.update_position(self.position, fallback_model='test-model-fallback-v2')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())
        key = self._put(ids)
        registry.update_position(self.position, status='archived')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_skill_approval_and_retire_invalidate(self):
        draft = db_helpers.make_skill(code='CACHE-DRAFT-SKILL', steps=[
            {'step_id': 's2', 'kind': 'llm', 'prompt_ref': 'cache/s2-v1'},
        ])
        ids = {**self._scope_ids(), 'skill_id': draft.pk}
        key = self._put(ids)
        registry.approve_skill(draft, eval_ref='eval://cache-test/v1')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())
        key = self._put(ids)
        registry.retire_skill(draft, by='Тест (фикстура)', reason='вывод')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_new_skill_version_changes_key(self):
        new_skill = registry.new_skill_version(self.skill, changelog='v2')
        old_ids = self._scope_ids()
        new_ids = {**old_ids, 'skill_id': new_skill.pk}
        self.assertNotEqual(self._key(**old_ids), self._key(**new_ids))

    def test_grant_revoke_invalidates(self):
        ids = self._scope_ids()
        key = self._put(ids)
        registry.revoke_grant(self.grant, by='Тест (фикстура)', reason='отзыв')
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())
        self.assertNotEqual(key, self._key(**ids))  # generation токен сменился

    def test_new_document_version_invalidates_project_entries(self):
        ids = self._scope_ids()
        key = self._put(ids)
        DocumentVersion.objects.create(
            document=self.document, version_number=2,
            file='documents/institute-test/fixture-v2.pdf', file_size=1,
            file_hash='', comment='', uploaded_by=self.user,
        )
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_chunk_edit_invalidates(self):
        ids = self._scope_ids()
        key = self._put(ids)
        self.chunk.text = self.chunk.text + ' Изменённый фрагмент.'
        self.chunk.save()
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_issue_change_invalidates_and_changes_input_hash(self):
        ids = self._scope_ids()
        key = self._put(ids)
        old_hash = cache.issue_input_hash(self.task)
        self.issue.description = 'Изменённое замечание (фикстура).'
        self.issue.save()
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())
        self.task.refresh_from_db()
        self.assertNotEqual(old_hash, cache.issue_input_hash(self.task))

    def test_project_archive_invalidates(self):
        ids = self._scope_ids()
        key = self._put(ids)
        project = self.document.project
        project.status = 'archived'
        project.save()
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_document_save_invalidates(self):
        ids = self._scope_ids()
        key = self._put(ids)
        self.document.name = self.document.name + ' (изм.)'
        self.document.save()
        self.assertFalse(VerificationCacheEntry.objects.filter(key=key).exists())

    def test_generation_row_changes_on_invalidation(self):
        before = cache.current_generations(['position:7'])
        cache.invalidate_for_position(7)
        after = cache.current_generations(['position:7'])
        self.assertNotEqual(before, after)
        self.assertTrue(CacheGeneration.objects.filter(name='position:7').exists())


class CollectorCacheIntegrationTests(CollectorFixtureMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self._verifier_settings = override_settings(
            INSTITUTE_VERIFIER_POSITION=VERIFIER_POSITION_CODE,
            INSTITUTE_VERIFIER_SKILL=VERIFIER_SKILL_REF,
        )
        self._verifier_settings.enable()
        self.addCleanup(self._verifier_settings.disable)

    def _second_task(self):
        # Первая задача уже дала Finding; для второй задачи по тому же
        # замечанию снимаем её с активных (дедупликация S-14), кэш не трогаем.
        ReviewTask.objects.filter(pk=self.task.pk).exclude(
            status__in=['done', 'failed', 'canceled'],
        ).update(status='done')
        return dispatcher.enqueue_review_task(
            position=self.position, skill=self.skill, document=self.document,
            version=self.version, issue=self.issue, enqueue=False,
        )

    def _run_confirmed(self, task):
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        outcome = collect_finding(
            task, collector_provider=collector, verifier_provider=verifier,
        )
        return outcome, collector, verifier

    def test_second_task_gets_collector_and_verifier_hits_without_llm(self):
        self.make_verifier_registry()
        first, collector, verifier = self._run_confirmed(self.task)
        self.assertEqual(first.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(len(verifier.calls), 1)
        self.assertEqual(LLMCallLog.objects.count(), 2)
        self.assertEqual(VerificationCacheEntry.objects.count(), 2)

        task2 = self._second_task()
        self.assertNotEqual(task2.pk, self.task.pk)
        collector2 = ScriptedProvider([])
        verifier2 = ScriptedProvider([], model='test-model-verify')
        second = collect_finding(
            task2, collector_provider=collector2, verifier_provider=verifier2,
        )
        self.assertEqual(second.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertFalse(second.manual_review_required)
        self.assertEqual(collector2.calls, [])
        self.assertEqual(verifier2.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 2)  # новых LLM-вызовов нет
        self.assertEqual(second.finding.collector_correlation_id, f'review-{task2.pk}-collector')
        self.assertEqual(second.finding.verifier_correlation_id, f'review-{task2.pk}-verifier')

    def test_cache_hit_explicitly_traced_and_does_not_reuse_old_call_log(self):
        self.make_verifier_registry()
        self._run_confirmed(self.task)
        task2 = self._second_task()
        hit = collect_evidence(task2, llm_provider=ScriptedProvider([]))
        self.assertTrue(hit.cache_hit)
        self.assertEqual(hit.status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(hit.cache_key), 64)
        self.assertIsNone(hit.call_log_id)
        self.assertEqual(hit.correlation_id, f'review-{task2.pk}-collector')
        entry = VerificationCacheEntry.objects.get(key=hit.cache_key)
        self.assertEqual(entry.kind, 'collector')
        self.assertGreaterEqual(entry.hit_count, 1)
        self.assertIsNotNone(entry.last_hit_at)

    def test_payload_contains_no_raw_llm_text_or_prompt(self):
        self.make_verifier_registry()
        raw_marker = 'RAW-LLM-REASON-MARKER-8842'
        collector = ScriptedProvider([confirmed(self.quote, reason=raw_marker)])
        verifier = ScriptedProvider(
            [confirmed(self.quote, reason=raw_marker)], model='test-model-verify',
        )
        outcome = collect_finding(
            self.task, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        entries = list(VerificationCacheEntry.objects.all())
        self.assertEqual({e.kind for e in entries}, {'collector', 'verifier'})
        for entry in entries:
            dumped = json.dumps(entry.payload, ensure_ascii=False)
            self.assertNotIn(raw_marker, dumped)
            self.assertNotIn('Ты — сборщик доказательств', dumped)
            self.assertNotIn('Ты — независимый верификатор', dumped)
            self.assertNotIn('FRAGMENT', dumped)
            self.assertNotIn('messages', dumped)
            self.assertNotIn('prompt', dumped.lower())
            self.assertIn('citation', entry.payload)
            self.assertEqual(entry.payload['status'], 'confirmed')
            allowed = (ALLOWED_COLLECTOR_KEYS if entry.kind == 'collector'
                       else ALLOWED_VERIFIER_KEYS)
            self.assertTrue(set(entry.payload) <= allowed, set(entry.payload) - allowed)
            self.assertEqual(set(entry.payload['citation']), {
                'quote', 'norm_document', 'norm_clause', 'norm_revision',
                'page_number', 'section', 'fragment_hash', 'ocr_confidence',
            })

    def test_insufficient_result_not_cached(self):
        collector = ScriptedProvider([confirmed('Выдуманная цитата, которой нет в документе 12345.')])
        outcome = collect_finding(self.task, collector_provider=collector)
        self.assertNotEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(VerificationCacheEntry.objects.count(), 0)

    def test_verifier_infra_failure_does_not_cache_collector_or_verifier(self):
        self.make_verifier_registry()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider(
            [RuntimeError('сбой верификатора (фикстура)')], model='test-model-verify',
        )
        with self.assertRaises(FindingInfrastructureError):
            collect_finding(
                self.task, collector_provider=collector, verifier_provider=verifier,
            )
        self.assertEqual(VerificationCacheEntry.objects.count(), 0)
        # После восстановления провайдера повтор снова вызывает сборщик (кэша нет).
        retry_collector = ScriptedProvider([confirmed(self.quote)])
        retry_verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        outcome = collect_finding(
            self.task, collector_provider=retry_collector, verifier_provider=retry_verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(retry_collector.calls), 1)
        self.assertEqual(len(retry_verifier.calls), 1)
        self.assertEqual(VerificationCacheEntry.objects.count(), 2)

    def test_cache_hit_does_not_bypass_grant_check(self):
        self.make_verifier_registry()
        self._run_confirmed(self.task)
        task2 = self._second_task()
        self.revoke_collector_grant()
        provider = ScriptedProvider([])
        with self.assertRaises(CollectorRefusedError) as ctx:
            collect_finding(task2, collector_provider=provider)
        self.assertEqual(ctx.exception.code, 'grant_not_active')
        self.assertEqual(provider.calls, [])

    def test_cache_hit_does_not_bypass_task_budget(self):
        from decimal import Decimal

        self.make_verifier_registry()
        self._run_confirmed(self.task)
        task2 = self._second_task()
        LLMCallLog.objects.create(
            provider='scripted', model='test-model-primary', purpose='finding_collector',
            cost_est=Decimal('500.00'), cost_status='priced',
            correlation_id=f'review-{task2.pk}-collector',
            company_id=self.document.project.company_id,
        )
        provider = ScriptedProvider([])
        outcome = collect_finding(task2, collector_provider=provider)
        self.assertEqual(outcome.abstention_reason, 'task_budget_exceeded')
        self.assertEqual(outcome.finding.collector_status, 'insufficient_data')
        self.assertEqual(provider.calls, [])

    def test_position_model_change_misses_collector_cache(self):
        self.make_verifier_registry()
        self._run_confirmed(self.task)
        registry.update_position(self.position, primary_model='test-model-primary-v2')
        from institute.tests import routing_fixtures

        # S-33: смена модели должности — только после аттестации S-35a новой модели.
        routing_fixtures.attest_model(self.skill, 'test-model-primary-v2')
        task2 = self._second_task()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        outcome = collect_finding(
            task2, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(outcome.finding.collector_model, 'test-model-primary-v2')
        # Верификатор не менялся — его ключ прежний (hit), LLM не вызывается.
        self.assertEqual(verifier.calls, [])
        self.assertEqual(LLMCallLog.objects.count(), 3)

    def test_new_document_version_misses_caches(self):
        self.make_verifier_registry()
        self._run_confirmed(self.task)
        DocumentVersion.objects.create(
            document=self.document, version_number=2,
            file='documents/institute-test/fixture-v2.pdf', file_size=1,
            file_hash='', comment='', uploaded_by=self.user,
        )
        task2 = self._second_task()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        outcome = collect_finding(
            task2, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(collector.calls), 1)
        self.assertEqual(len(verifier.calls), 1)

    def test_changed_issue_loads_fresh_task_relation(self):
        # input_hash читает свежее описание замечания после reload задачи.
        self.make_verifier_registry()
        self._run_confirmed(self.task)
        task2 = self._second_task()
        self.issue.refresh_from_db()
        self.issue.description = self.issue.description + ' Уточнение.'
        self.issue.save()
        task2.refresh_from_db()
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        outcome = collect_finding(
            task2, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(collector.calls), 1)

    def test_different_user_rights_do_not_reuse_same_entry(self):
        self.make_verifier_registry()
        self._run_confirmed(self.task)
        other = get_user_model().objects.create_user(
            f'cache-author-other-{self.task.pk}', password='x',
        )
        # Без сигнала Issue.save: проверяем именно различие ключа по правам,
        # а не инвалидацию от сохранения замечания.
        from issues.models import Issue
        Issue.objects.filter(pk=self.issue.pk).update(author=other)
        task2 = self._second_task()
        task2 = ReviewTask.objects.get(pk=task2.pk)
        collector = ScriptedProvider([confirmed(self.quote)])
        verifier = ScriptedProvider([confirmed(self.quote)], model='test-model-verify')
        outcome = collect_finding(
            task2, collector_provider=collector, verifier_provider=verifier,
        )
        self.assertEqual(outcome.finding.candidate_status, CANDIDATE_CONFIRMED)
        self.assertEqual(len(collector.calls), 1)  # другой access_scope → иной ключ
        self.assertEqual(len(verifier.calls), 1)


__all__ = [
    'CacheAccessScopeTests',
    'CacheInvalidationTests',
    'CacheKeyTests',
    'CacheStorageTests',
    'CollectorCacheIntegrationTests',
]
