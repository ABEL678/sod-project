"""Авто-привязка графа к должности из шаблона ``institute:<code>`` (MAJOR-1 волны 4).

Привязка выполняется в общем пути создания графа
(``agent_builder.services.graphs.create_graph`` / ``import_graph``), а не в
веб-вьюхе: граф, созданный из шаблона должности через веб-форму, внутренний
API (создание/импорт), К7 (``POST /api/v1/agent-builder/graphs/`` — тот же
контракт, что использует ГИП ``createFromTemplate``), получает
``AgentGraph.position`` по ``metadata.position_code`` шаблона.

Проверяется также обратное: ``builtin:*`` и обычные графы остаются без
привязки; повторное создание и импорт новой версии не перетирают уже
заданную должность; отсутствие должности в реестре БД не ломает создание;
изменённый (не совпадающий с шаблоном) документ не привязывается.
"""

from __future__ import annotations

from django.urls import reverse

from agent_builder.models import AgentGraph
from agent_builder.services.templates import (
    builtin_templates,
    institute_templates,
)
from agent_builder.tests.api_helpers import APITestBase
from external_api.tests.k7_test_base import GRAPHS, TEMPLATES, K7TestBase
from institute.domain.models import Position


def make_position(code='architect', title='Архитектор'):
    return Position.objects.create(
        code=code, title=title, department='Институт',
        primary_model='GigaChat-4-708B-A41',
    )


def template_by_id(template_id):
    return next(
        item for item in builtin_templates() if item['id'] == template_id
    )


class _PositionMixin:
    """Действия по созданию графов, общие для веб/внутреннего API и К7."""

    def create_via_web(self, template_id):
        self.client.force_login(getattr(self, 'admin', None) or self.owner)
        return self.client.post(
            reverse('agent_builder:graphs'),
            {'action': 'template', 'template': template_id},
        )

    def create_via_internal_api(self, template_id):
        template = template_by_id(template_id)
        return self.client.post(
            reverse('agent_builder:api-graphs'),
            data={
                'name': template['name'],
                'mode': template['mode'],
                'graph': template['graph_json'],
            },
            content_type='application/json',
        )

    def import_via_internal_api(self, template_id, **extra):
        template = template_by_id(template_id)
        payload = {'graph': template['graph_json'], **extra}
        return self.client.post(
            reverse('agent_builder:api-import'), data=payload,
            content_type='application/json',
        )

    def create_via_k7(self, template_id):
        template = template_by_id(template_id)
        return self.post(GRAPHS, {
            'name': template['name'],
            'mode': template['mode'],
            'graph': template['graph_json'],
        })


class InstitutePositionBindingWebAndApiTests(_PositionMixin, APITestBase):
    def setUp(self):
        super().setUp()
        self.architect = make_position('architect', 'Архитектор')
        self.drafter = make_position('drafter', 'Чертёжник')

    def test_web_form_creation_from_institute_template_binds_position(self):
        response = self.create_via_web('institute:architect')
        self.assertEqual(response.status_code, 302)
        graph = AgentGraph.objects.get(company=self.company)
        self.assertEqual(graph.position_id, self.architect.pk)

    def test_internal_api_create_from_institute_template_binds_position(self):
        response = self.create_via_internal_api('institute:architect')
        self.assertEqual(response.status_code, 201, response.content[:400])
        graph = AgentGraph.objects.get(company=self.company)
        self.assertEqual(graph.position_id, self.architect.pk)
        self.assertEqual(response.json()['graph']['id'], graph.pk)

    def test_internal_api_import_from_institute_template_binds_position(self):
        response = self.import_via_internal_api('institute:architect')
        self.assertEqual(response.status_code, 201, response.content[:400])
        self.assertTrue(response.json()['created'])
        graph = AgentGraph.objects.get(company=self.company)
        self.assertEqual(graph.position_id, self.architect.pk)

    def test_repeated_creation_binds_each_new_graph(self):
        self.create_via_web('institute:architect')
        self.create_via_internal_api('institute:architect')
        graphs = list(AgentGraph.objects.filter(company=self.company))
        self.assertEqual(len(graphs), 2)
        self.assertTrue(all(g.position_id == self.architect.pk for g in graphs))

    def test_import_new_version_does_not_overwrite_own_position(self):
        response = self.create_via_internal_api('institute:architect')
        graph = AgentGraph.objects.get(pk=response.json()['graph']['id'])
        graph.position = self.drafter
        graph.save(update_fields=['position'])
        # Импорт графа другого институтского шаблона в существующий граф:
        # своя должность уже задана — не перетирается.
        response = self.import_via_internal_api(
            'institute:calculator', target_graph_id=graph.pk, base_version=1,
        )
        self.assertEqual(response.status_code, 201, response.content[:400])
        self.assertFalse(response.json()['created'])
        graph.refresh_from_db()
        self.assertEqual(graph.position_id, self.drafter.pk)
        self.assertEqual(graph.versions.count(), 2)

    def test_import_new_version_binds_existing_unbound_graph(self):
        graph = self.make_graph(name='Без привязки')
        self.assertIsNone(graph.position_id)
        response = self.import_via_internal_api(
            'institute:architect', target_graph_id=graph.pk, base_version=1,
        )
        self.assertEqual(response.status_code, 201, response.content[:400])
        graph.refresh_from_db()
        self.assertEqual(graph.position_id, self.architect.pk)

    def test_builtin_template_and_plain_graph_stay_unbound(self):
        response = self.create_via_web('builtin:support-bot')
        self.assertEqual(response.status_code, 302)
        graph = AgentGraph.objects.get(company=self.company, name='Чат-бот поддержки')
        self.assertIsNone(graph.position_id)
        response = self.create_via_internal_api('builtin:rag-agent')
        self.assertEqual(response.status_code, 201, response.content[:400])
        graph = AgentGraph.objects.get(pk=response.json()['graph']['id'])
        self.assertIsNone(graph.position_id)

    def test_missing_position_row_leaves_graph_unbound(self):
        Position.objects.filter(pk=self.architect.pk).delete()
        response = self.create_via_internal_api('institute:architect')
        self.assertEqual(response.status_code, 201, response.content[:400])
        graph = AgentGraph.objects.get(pk=response.json()['graph']['id'])
        self.assertIsNone(graph.position_id)

    def test_modified_template_document_is_not_bound(self):
        template = template_by_id('institute:architect')
        document = template['graph_json']
        llm = document['nodes'][1]
        llm['data']['prompt'] = 'Другой промпт — это уже не копия шаблона.'
        response = self.client.post(
            reverse('agent_builder:api-graphs'),
            data={'name': 'Свой граф', 'mode': 'workflow', 'graph': document},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content[:400])
        graph = AgentGraph.objects.get(pk=response.json()['graph']['id'])
        self.assertIsNone(graph.position_id)

    def test_every_institute_template_binds_its_own_position(self):
        codes = [
            item['metadata']['position_code'] for item in institute_templates()
        ]
        self.assertEqual(len(codes), 24)
        Position.objects.all().delete()
        for code in codes:
            make_position(code, f'Должность {code}')
        for item in institute_templates():
            with self.subTest(template=item['id']):
                response = self.create_via_internal_api(item['id'])
                self.assertEqual(response.status_code, 201, response.content[:400])
                graph = AgentGraph.objects.get(pk=response.json()['graph']['id'])
                self.assertEqual(
                    graph.position.code, item['metadata']['position_code'],
                )


class InstitutePositionBindingK7Tests(_PositionMixin, K7TestBase):
    def setUp(self):
        super().setUp()
        self.architect = make_position('architect', 'Архитектор')
        self.drafter = make_position('drafter', 'Чертёжник')

    def test_k7_create_from_institute_template_binds_position(self):
        listing = self.get(TEMPLATES)
        self.assertEqual(listing.status_code, 200)
        item = next(
            t for t in listing.json()['templates']
            if t['id'] == 'institute:architect'
        )
        response = self.post(GRAPHS, {
            'name': item['name'],
            'description': item.get('description', ''),
            'mode': item['mode'],
            'graph': item['graph_json'],
        })
        self.assertEqual(response.status_code, 201, response.content[:500])
        graph_id = response.json()['graph']['id']
        graph = AgentGraph.objects.get(pk=graph_id)
        self.assertEqual(graph.position_id, self.architect.pk)
        self.assertEqual(graph.company_id, self.company.pk)

    def test_k7_create_builtin_stays_unbound(self):
        item = template_by_id('builtin:support-bot')
        response = self.post(GRAPHS, {
            'name': item['name'], 'mode': item['mode'], 'graph': item['graph_json'],
        })
        self.assertEqual(response.status_code, 201, response.content[:500])
        graph = AgentGraph.objects.get(pk=response.json()['graph']['id'])
        self.assertIsNone(graph.position_id)

    def test_k7_two_creations_do_not_overwrite_each_other(self):
        self.create_via_k7('institute:architect')
        self.create_via_k7('institute:architect')
        created = AgentGraph.objects.filter(
            company=self.company, position=self.architect,
        )
        self.assertEqual(created.count(), 2)
