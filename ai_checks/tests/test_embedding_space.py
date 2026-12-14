"""T3 плана v2: пространство эмбеддингов на чанках и фильтр поиска (R1).

Покрытие по §3.2 T3:
- чистая функция ``embedding_space(provider, model, dim)`` — правила §2.3.1;
- бэкфилл-маппинг миграции ``ai_checks.0016`` (замороженная логика §2.3.8);
- фильтр ``embedding_space`` в ``PgVectorBackend.search`` и
  ``ProjectChunkVectorBackend.search`` (на PostgreSQL — два пространства и
  поиск без фильтра);
- ``visibility_filter`` не меняется.
"""

import ast
import importlib
import inspect
from pathlib import Path
from unittest import skipUnless

from django.contrib.auth.models import User
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings

from ai_checks.adapters.vector_pg import (
    PgVectorBackend,
    ProjectChunkVectorBackend,
    visibility_filter,
)
from ai_checks.domain.ai_settings import embedding_space

MIGRATION_NAME = 'ai_checks.migrations.0016_chunk_embedding_space'
OTHER_SPACE = 'gigachat-embeddings:Embeddings:1024'


def _unit_vector(index):
    """Единичный вектор размерности 1024 с единицей в позиции index."""
    vector = [0.0] * 1024
    vector[index] = 1.0
    return vector


class EmbeddingSpaceFunctionTests(SimpleTestCase):
    """Правила канонического пространства — план v2 §2.3.1."""

    def test_cloudru_bge_m3_is_shared_bge_space(self):
        self.assertEqual(
            embedding_space('cloudru', 'BAAI/bge-m3', 1024),
            'bge-m3:1024',
        )

    def test_onnx_bge_m3_is_same_bge_space(self):
        self.assertEqual(
            embedding_space('onnx', 'bge-m3', 1024), 'bge-m3:1024',
        )

    def test_bge_aliases_are_normalized(self):
        self.assertEqual(
            embedding_space('  CloudRu ', ' baai/BGE-M3 ', 1024),
            'bge-m3:1024',
        )
        self.assertEqual(
            embedding_space('ONNX', 'BAAI/bge-m3', 1024), 'bge-m3:1024',
        )

    def test_gigachat_space(self):
        self.assertEqual(
            embedding_space('gigachat', 'Embeddings', 1024),
            'gigachat-embeddings:Embeddings:1024',
        )

    def test_openai_compatible_space(self):
        self.assertEqual(
            embedding_space('openai_compatible', 'text-embedding-3-small', 1024),
            'openai-embeddings:text-embedding-3-small:1024',
        )

    def test_openai_compatible_bge_m3_is_separate_space(self):
        """Даже bge-m3 у клиента — отдельное пространство (§2.3.1)."""
        self.assertEqual(
            embedding_space('openai_compatible', 'bge-m3', 1024),
            'openai-embeddings:bge-m3:1024',
        )

    def test_unknown_provider_falls_back_to_generic_form(self):
        self.assertEqual(
            embedding_space('custom', 'my-model', 768), 'custom:my-model:768',
        )

    def test_dim_is_part_of_space(self):
        self.assertNotEqual(
            embedding_space('cloudru', 'BAAI/bge-m3', 1024),
            embedding_space('cloudru', 'BAAI/bge-m3', 768),
        )

    def test_function_is_deterministic(self):
        args = ('openai_compatible', 'model-x', 1024)
        self.assertEqual(embedding_space(*args), embedding_space(*args))

    def test_module_has_no_top_level_django_dependency(self):
        """T4 добавил в модуль резолверы с ленивыми импортами Django.

        Поэтому проверяется то, что действительно нужно: на верхнем уровне
        модуля Django не импортируется (модуль импортируем без настроенного
        Django), а сама ``embedding_space`` остаётся чистой — в её теле нет
        обращений к Django.
        """
        source = Path(inspect.getsourcefile(embedding_space)).read_text(
            encoding='utf-8',
        )
        tree = ast.parse(source)
        top_level_imports = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_level_imports.update(
                    alias.name.split('.')[0] for alias in node.names
                )
            elif (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
            ):
                top_level_imports.add(node.module.split('.')[0])
        self.assertNotIn('django', top_level_imports)
        self.assertNotIn('django', inspect.getsource(embedding_space).lower())


class MigrationBackfillMappingTests(SimpleTestCase):
    """Замороженный маппинг бэкфилла миграции 0016 (план v2 §2.3.8)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.migration = importlib.import_module(MIGRATION_NAME)

    def test_bge_m3_onnx_version_maps_to_bge_space(self):
        self.assertEqual(
            self.migration._space_from_model_version(
                'bge-m3-onnx-v1', 'system-space',
            ),
            'bge-m3:1024',
        )

    def test_bge_m3_cloudru_version_maps_to_bge_space(self):
        self.assertEqual(
            self.migration._space_from_model_version(
                'bge-m3-cloudru:BAAI/bge-m3:v1', 'system-space',
            ),
            'bge-m3:1024',
        )

    def test_gigachat_version_maps_to_gigachat_space(self):
        self.assertEqual(
            self.migration._space_from_model_version(
                'gigachat:Embeddings:v1', 'system-space',
            ),
            'gigachat-embeddings:Embeddings:1024',
        )

    def test_empty_version_uses_system_space(self):
        self.assertEqual(
            self.migration._space_from_model_version('', 'system-space'),
            'system-space',
        )

    def test_unknown_version_uses_system_space(self):
        self.assertEqual(
            self.migration._space_from_model_version(
                'some-other-model:v9', 'system-space',
            ),
            'system-space',
        )

    @override_settings(AI_EMBEDDING_PROVIDER='cloudru')
    def test_system_space_for_cloudru(self):
        self.assertEqual(self.migration._system_space(), 'bge-m3:1024')

    @override_settings(AI_EMBEDDING_PROVIDER='onnx')
    def test_system_space_for_onnx(self):
        self.assertEqual(self.migration._system_space(), 'bge-m3:1024')

    @override_settings(
        AI_EMBEDDING_PROVIDER='gigachat', AI_EMBEDDING_MODEL='Embeddings',
    )
    def test_system_space_for_gigachat(self):
        self.assertEqual(
            self.migration._system_space(),
            'gigachat-embeddings:Embeddings:1024',
        )

    def test_migration_mapping_matches_domain_function(self):
        cases = (
            ('cloudru', 'BAAI/bge-m3', 1024),
            ('onnx', 'bge-m3', 1024),
            ('gigachat', 'Embeddings', 1024),
            ('openai_compatible', 'text-embedding-3-small', 1024),
            ('custom', 'my-model', 768),
        )
        for provider, model, dim in cases:
            with self.subTest(provider=provider):
                self.assertEqual(
                    self.migration._space(provider, model, dim),
                    embedding_space(provider, model, dim),
                )

    def test_migration_does_not_import_application_code(self):
        source = Path(
            inspect.getsourcefile(self.migration),
        ).read_text(encoding='utf-8')
        self.assertNotIn('from ai_checks', source)
        self.assertNotIn('import ai_checks', source)


class VisibilityFilterUnchangedTests(TestCase):
    """Пространство добавляется поверх tenant-фильтра, не меняя его."""

    def test_embedding_space_is_not_part_of_visibility_filter(self):
        self.assertEqual(
            str(visibility_filter({
                'company_id': 7, 'embedding_space': 'bge-m3:1024',
            })),
            str(visibility_filter({'company_id': 7})),
        )

    def test_visibility_rules_are_unchanged(self):
        without_tenant = str(visibility_filter({}))
        self.assertIn("'document__tenant_scope', 'global'", without_tenant)
        self.assertNotIn('company_id', without_tenant)
        with_company = str(visibility_filter({'company_id': 7}))
        self.assertIn("'document__company_id', 7", with_company)
        with_project = str(
            visibility_filter({'company_id': 7, 'project_id': 11}),
        )
        self.assertIn("'document__project_id', 11", with_project)


@skipUnless(
    connection.vendor == 'postgresql',
    'Фильтр embedding_space PgVectorBackend доступен только на PostgreSQL',
)
class PgVectorBackendEmbeddingSpaceTests(TestCase):
    """End-to-end: фильтр embedding_space по InternalChunk (PostgreSQL)."""

    def setUp(self):
        from ai_checks.domain.models import InternalChunk, InternalDocument
        from storage.domain.models import (
            Company, Document, Project, Section,
        )

        self.user = User.objects.create_user(
            username='space_pg_user', password='space-pass',
        )
        self.company = Company.objects.create(name='Space PG Компания')
        self.project = Project.objects.create(
            company=self.company, code='SP-1', name='Проект пространств',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section, code='SP-SRC',
            name='Источник', doc_type='report', status='draft',
            created_by=self.user,
        )
        self.internal = InternalDocument.objects.create(
            tenant_scope='company', company=self.company, project=None,
            source_document=self.document, doc_type='internal_standard',
            title='Стандарт пространств', created_by=self.user,
        )
        for seq, (text, space) in enumerate((
            ('своё пространство 0', 'bge-m3:1024'),
            ('своё пространство 1', 'bge-m3:1024'),
            ('чужое пространство', OTHER_SPACE),
        )):
            InternalChunk.objects.create(
                document=self.internal, seq=seq, text=text,
                embedding=_unit_vector(seq), embedding_space=space,
            )
        self.vector = _unit_vector(0)

    def test_filter_returns_only_matching_space(self):
        hits = PgVectorBackend().search(
            self.vector,
            {
                'company_id': self.company.pk,
                'embedding_space': 'bge-m3:1024',
            },
            top_k=10,
        )
        self.assertEqual(
            {hit['text'] for hit in hits},
            {'своё пространство 0', 'своё пространство 1'},
        )

    def test_filter_by_other_space(self):
        hits = PgVectorBackend().search(
            self.vector,
            {'company_id': self.company.pk, 'embedding_space': OTHER_SPACE},
            top_k=10,
        )
        self.assertEqual([hit['text'] for hit in hits], ['чужое пространство'])

    def test_without_filter_behaviour_is_unchanged(self):
        hits = PgVectorBackend().search(
            self.vector, {'company_id': self.company.pk}, top_k=10,
        )
        self.assertEqual(
            {hit['text'] for hit in hits},
            {
                'своё пространство 0',
                'своё пространство 1',
                'чужое пространство',
            },
        )

    def test_unknown_space_returns_nothing(self):
        hits = PgVectorBackend().search(
            self.vector,
            {'company_id': self.company.pk, 'embedding_space': 'нет:такого:1024'},
            top_k=10,
        )
        self.assertEqual(hits, [])

    def test_space_filter_does_not_bypass_tenant_isolation(self):
        from ai_checks.domain.models import InternalChunk, InternalDocument
        from storage.domain.models import (
            Company, Document, Project, Section,
        )

        other_company = Company.objects.create(name='Space PG Чужая')
        other_project = Project.objects.create(
            company=other_company, code='SP-2', name='Чужой проект',
            status='active', created_by=self.user,
        )
        other_section = Section.objects.create(
            project=other_project, code='АР', name='Архитектура', order=1,
        )
        other_document = Document.objects.create(
            project=other_project, section=other_section, code='SP-OTHER',
            name='Чужой источник', doc_type='report', status='draft',
            created_by=self.user,
        )
        other_internal = InternalDocument.objects.create(
            tenant_scope='company', company=other_company, project=None,
            source_document=other_document, doc_type='internal_standard',
            title='Чужой стандарт', created_by=self.user,
        )
        InternalChunk.objects.create(
            document=other_internal, seq=0, text='чужая компания',
            embedding=_unit_vector(5), embedding_space='bge-m3:1024',
        )
        hits = PgVectorBackend().search(
            self.vector,
            {
                'company_id': self.company.pk,
                'embedding_space': 'bge-m3:1024',
            },
            top_k=10,
        )
        self.assertNotIn('чужая компания', {hit['text'] for hit in hits})
        self.assertEqual(len(hits), 2)


@skipUnless(
    connection.vendor == 'postgresql',
    'Фильтр embedding_space ProjectChunkVectorBackend доступен только на PostgreSQL',
)
class ProjectChunkVectorBackendEmbeddingSpaceTests(TestCase):
    """End-to-end: фильтр embedding_space по проектным чанкам (PostgreSQL)."""

    def setUp(self):
        from ai_checks.domain.models import ProjectDocumentChunk
        from storage.domain.models import (
            Company, Document, DocumentVersion, Project, Section,
        )

        self.user = User.objects.create_user(
            username='space_proj_user', password='space-pass',
        )
        self.company = Company.objects.create(name='Space Project Компания')
        self.project = Project.objects.create(
            company=self.company, code='SPP-1', name='Проектный проект',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='ОВ', name='Отопление', order=2,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section, code='SPP-SRC',
            name='Проектный документ', doc_type='report', status='draft',
            created_by=self.user,
        )
        self.version = DocumentVersion.objects.create(
            document=self.document, version_number=1,
            file='documents/test/space.pdf', file_size=10,
            uploaded_by=self.user,
            reason_text='Тестовая причина (фикстура)',
        )
        self.bge_chunk = ProjectDocumentChunk.objects.create(
            document=self.document, version=self.version,
            section=self.section, seq=0, text='проектное своё 0',
            embedding=_unit_vector(0), embedding_space='bge-m3:1024',
        )
        self.other_chunk = ProjectDocumentChunk.objects.create(
            document=self.document, version=self.version,
            section=self.section, seq=1, text='проектное чужое',
            embedding=_unit_vector(1), embedding_space=OTHER_SPACE,
        )
        self.vector = _unit_vector(0)

    def test_filter_returns_only_matching_space(self):
        hits = ProjectChunkVectorBackend().search(
            self.vector,
            {'project_id': self.project.pk, 'embedding_space': 'bge-m3:1024'},
            top_k=10,
        )
        # В hits проектного бэкенда текста нет — различаем чанки по id.
        self.assertEqual([hit['id'] for hit in hits], [self.bge_chunk.pk])

    def test_without_filter_behaviour_is_unchanged(self):
        hits = ProjectChunkVectorBackend().search(
            self.vector, {'project_id': self.project.pk}, top_k=10,
        )
        self.assertEqual(
            {hit['id'] for hit in hits},
            {self.bge_chunk.pk, self.other_chunk.pk},
        )

    def test_section_and_space_filters_apply_together(self):
        hits = ProjectChunkVectorBackend().search(
            self.vector,
            {
                'project_id': self.project.pk,
                'section_code': 'ОВ',
                'embedding_space': OTHER_SPACE,
            },
            top_k=10,
        )
        self.assertEqual([hit['id'] for hit in hits], [self.other_chunk.pk])
        hits = ProjectChunkVectorBackend().search(
            self.vector,
            {
                'project_id': self.project.pk,
                'section_code': 'АР',
                'embedding_space': OTHER_SPACE,
            },
            top_k=10,
        )
        self.assertEqual(hits, [])
