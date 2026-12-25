"""API-тесты графов, версий, validate и импорта/экспорта (волна 6, шаг 6.1)."""

from agent_builder.models import AgentGraph, AgentGraphVersion
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.graph_helpers import edge, linear_graph, make_graph, node


def invalid_graph():
    """Граф без узла start → missing_start (доменная валидация)."""
    return make_graph(
        [node('llm_1', 'llm', model='m', prompt='p'), node('end_1', 'end')],
        [edge('e1', 'llm_1', 'end_1')],
    )


def graph_with_secret():
    graph = linear_graph()
    graph['nodes'][1]['data']['api_key'] = 'sk-secret-value'
    return graph


class GraphListCreateTests(APITestBase):
    def test_list_only_own_company_and_ignores_company_id(self):
        self.make_graph(name='A1')
        self.make_graph(name='A2')
        self.make_graph(company=self.other_company, name='B1', user=self.other_admin)
        resp = self.get_api('api-graphs', company_id=self.other_company.pk)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['count'], 2)
        self.assertEqual({row['name'] for row in data['graphs']}, {'A1', 'A2'})
        self.assertEqual({row['current_version'] for row in data['graphs']}, {1})

    def test_create_graph_with_first_version(self):
        resp = self.post_api('api-graphs', {
            'name': 'Новый', 'description': 'd', 'mode': 'workflow',
            'graph': linear_graph(),
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        data = resp.json()
        graph = AgentGraph.objects.get(pk=data['graph']['id'])
        self.assertEqual(graph.company_id, self.company.pk)
        self.assertEqual(graph.created_by, self.admin)
        self.assertEqual(graph.name, 'Новый')
        version = AgentGraphVersion.objects.get(graph=graph)
        self.assertEqual(version.version, 1)
        self.assertEqual(data['version']['version'], 1)
        # документ нормализован: безопасные значения лимитов подставлены
        self.assertIn('max_tokens', version.graph_json['settings'])
        self.assertEqual(version.graph_json['name'], 'Тестовый граф')

    def test_create_ignores_company_id_in_body(self):
        resp = self.post_api('api-graphs', {
            'name': 'X', 'graph': linear_graph(),
            'company_id': self.other_company.pk,
            'company': self.other_company.pk,
        })
        self.assertEqual(resp.status_code, 201)
        graph = AgentGraph.objects.get(pk=resp.json()['graph']['id'])
        self.assertEqual(graph.company_id, self.company.pk)

    def test_create_with_foreign_project_forbidden(self):
        foreign = self.make_project(self.other_company, 'B-1')
        before = AgentGraph.objects.count()
        resp = self.post_api('api-graphs', {
            'name': 'X', 'graph': linear_graph(), 'project': foreign.pk,
        })
        data = self.assert_error(resp, 403, 'project_forbidden')
        self.assertEqual(data['issues'], [])
        self.assertEqual(AgentGraph.objects.count(), before)

    def test_create_with_own_project(self):
        own = self.make_project(self.company, 'A-1')
        resp = self.post_api('api-graphs', {
            'name': 'X', 'graph': linear_graph(), 'project': own.pk,
        })
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()['graph']['project'], own.pk)

    def test_create_invalid_graph_422_with_issues(self):
        before = AgentGraph.objects.count()
        resp = self.post_api('api-graphs', {'name': 'X', 'graph': invalid_graph()})
        data = self.assert_error(resp, 422, 'invalid_graph')
        self.assertIn('missing_start', [item['code'] for item in data['issues']])
        for issue in data['issues']:
            self.assertTrue(
                {'severity', 'code', 'message', 'node_id', 'path'} <= set(issue),
            )
        self.assertEqual(AgentGraph.objects.count(), before)

    def test_create_secret_in_graph_rejected(self):
        before = AgentGraph.objects.count()
        resp = self.post_api('api-graphs', {'name': 'X', 'graph': graph_with_secret()})
        data = self.assert_error(resp, 422, 'invalid_graph')
        self.assertIn('secret_in_graph', [item['code'] for item in data['issues']])
        self.assertEqual(AgentGraph.objects.count(), before)

    def test_create_missing_name_400(self):
        resp = self.post_api('api-graphs', {'graph': linear_graph()})
        data = self.assert_error(resp, 400, 'invalid_request')
        self.assertEqual(data['issues'][0]['path'], 'name')
        self.assertEqual(AgentGraph.objects.count(), 0)

    def test_create_non_object_body_400(self):
        resp = self.client.post(
            self.url('api-graphs'), data='[1, 2]',
            content_type='application/json',
        )
        self.assert_error(resp, 400, 'invalid_request')

    def test_create_bad_json_400(self):
        resp = self.client.post(
            self.url('api-graphs'), data='{', content_type='application/json',
        )
        self.assert_error(resp, 400, 'invalid_json')


class GraphDetailVersionTests(APITestBase):
    def setUp(self):
        super().setUp()
        self.graph = self.make_graph(name='Мой граф')

    def test_detail_current_and_versions(self):
        self.add_version(self.graph, 2)
        resp = self.get_api('api-graph-detail', self.graph.pk)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['current_version'], 2)
        self.assertEqual([row['version'] for row in data['versions']], [2, 1])
        self.assertEqual(data['graph']['versions_count'], 2)

    def test_versions_list(self):
        resp = self.get_api('api-graph-versions', self.graph.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['count'], 1)

    def test_version_detail_returns_graph_json(self):
        resp = self.get_api('api-graph-version', self.graph.pk, 1)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['version']['graph_json']['mode'], 'workflow')

    def test_unknown_version_404(self):
        resp = self.get_api('api-graph-version', self.graph.pk, 99)
        self.assert_error(resp, 404, 'graph_version_not_found')

    def test_save_version_increments_and_keeps_old(self):
        document = linear_graph()
        document['name'] = 'Мой граф'
        document['nodes'][1]['data']['prompt'] = 'Новый промпт'
        resp = self.post_api(
            'api-graph-versions',
            {'graph_json': document, 'base_version': 1}, self.graph.pk,
        )
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        self.assertEqual(resp.json()['version']['version'], 2)
        self.assertEqual(AgentGraphVersion.objects.filter(graph=self.graph).count(), 2)
        v1 = self.graph.versions.get(version=1)
        v2 = self.graph.versions.get(version=2)
        self.assertEqual(
            v1.graph_json['nodes'][1]['data']['prompt'],
            'Ответь на вопрос пользователя',
        )
        self.assertEqual(v2.graph_json['nodes'][1]['data']['prompt'], 'Новый промпт')

    def test_save_version_conflict_409_no_version(self):
        resp = self.post_api(
            'api-graph-versions',
            {'graph_json': linear_graph(), 'base_version': 0}, self.graph.pk,
        )
        self.assert_error(resp, 409, 'version_conflict')
        self.assertEqual(self.graph.versions.count(), 1)

    def test_save_version_stale_base_after_second_version(self):
        document = linear_graph()
        document['name'] = 'Мой граф'
        self.post_api(
            'api-graph-versions',
            {'graph_json': document, 'base_version': 1}, self.graph.pk,
        )
        resp = self.post_api(
            'api-graph-versions',
            {'graph_json': document, 'base_version': 1}, self.graph.pk,
        )
        self.assert_error(resp, 409, 'version_conflict')
        self.assertEqual(self.graph.versions.count(), 2)

    def test_save_version_invalid_graph_422_keeps_versions(self):
        resp = self.post_api(
            'api-graph-versions',
            {'graph_json': invalid_graph(), 'base_version': 1}, self.graph.pk,
        )
        self.assert_error(resp, 422, 'invalid_graph')
        self.assertEqual(self.graph.versions.count(), 1)

    def test_save_version_missing_base_version_400(self):
        resp = self.post_api(
            'api-graph-versions', {'graph_json': linear_graph()}, self.graph.pk,
        )
        data = self.assert_error(resp, 400, 'invalid_request')
        self.assertEqual(data['issues'][0]['path'], 'base_version')
        self.assertEqual(self.graph.versions.count(), 1)


class ValidateTests(APITestBase):
    def test_valid_graph(self):
        resp = self.post_api('api-validate', {'graph_json': linear_graph()})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['is_valid'])
        self.assertEqual(resp.json()['issues'], [])

    def test_invalid_issue_format(self):
        resp = self.post_api('api-validate', {'graph_json': invalid_graph()})
        data = resp.json()
        self.assertFalse(data['is_valid'])
        issue = data['issues'][0]
        for key in ('severity', 'code', 'message', 'node_id', 'path'):
            self.assertIn(key, issue)
        self.assertEqual(issue['severity'], 'error')

    def test_unknown_node_type_issue(self):
        document = linear_graph()
        document['nodes'][1]['type'] = 'magic'
        resp = self.post_api('api-validate', {'graph_json': document})
        self.assertFalse(resp.json()['is_valid'])
        self.assertIn(
            'unknown_node_type', [item['code'] for item in resp.json()['issues']],
        )

    def test_warnings_do_not_block(self):
        document = linear_graph()
        document['settings'] = {}
        resp = self.post_api('api-validate', {'graph_json': document})
        data = resp.json()
        self.assertTrue(data['is_valid'])
        self.assertIn('missing_limit', [item['code'] for item in data['issues']])
        self.assertEqual(
            {item['severity'] for item in data['issues']}, {'warning'},
        )

    def test_validate_does_not_create_anything(self):
        before = (AgentGraph.objects.count(), AgentGraphVersion.objects.count())
        self.post_api('api-validate', {'graph_json': linear_graph()})
        self.assertEqual(
            (AgentGraph.objects.count(), AgentGraphVersion.objects.count()), before,
        )


class ExportImportTests(APITestBase):
    def test_export_contains_name_version_and_graph(self):
        graph = self.make_graph(name='Экспорт')
        resp = self.get_api('api-graph-export', graph.pk)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['name'], 'Экспорт')
        self.assertEqual(data['version'], 1)
        self.assertEqual(data['graph_id'], graph.pk)
        self.assertEqual(data['nodes'], linear_graph()['nodes'])
        self.assertIn('exported_at', data)

    def test_export_specific_version(self):
        graph = self.make_graph(name='E')
        self.add_version(graph, 2)
        data = self.get_api('api-graph-export', graph.pk, version=1).json()
        self.assertEqual(data['version'], 1)

    def test_import_new_graph(self):
        exported = self.get_api(
            'api-graph-export', self.make_graph(name='Импорт').pk,
        ).json()
        before = AgentGraph.objects.count()
        resp = self.post_api('api-import', {'graph': exported})
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        data = resp.json()
        self.assertTrue(data['created'])
        self.assertEqual(AgentGraph.objects.count(), before + 1)
        graph = AgentGraph.objects.get(pk=data['graph']['id'])
        self.assertEqual(graph.company_id, self.company.pk)
        self.assertEqual(graph.name, 'Импорт')
        version = graph.versions.get()
        self.assertEqual(version.version, 1)
        self.assertEqual(
            [(item['id'], item['type']) for item in version.graph_json['nodes']],
            [(item['id'], item['type']) for item in linear_graph()['nodes']],
        )
        self.assertIn('max_tokens', version.graph_json['settings'])

    def test_import_into_existing_graph_new_version(self):
        graph = self.make_graph(name='Цель')
        document = linear_graph()
        document['name'] = 'Цель'
        document['nodes'][1]['data']['prompt'] = 'Импорт'
        resp = self.post_api('api-import', {
            'graph': document, 'target_graph_id': graph.pk, 'base_version': 1,
        })
        self.assertEqual(resp.status_code, 201, resp.content[:400])
        self.assertFalse(resp.json()['created'])
        self.assertEqual(graph.versions.count(), 2)
        self.assertEqual(
            graph.versions.get(version=2).graph_json['nodes'][1]['data']['prompt'],
            'Импорт',
        )

    def test_import_into_existing_graph_conflict_409_no_changes(self):
        graph = self.make_graph(name='Цель')
        before = graph.versions.count()
        resp = self.post_api('api-import', {
            'graph': linear_graph(), 'target_graph_id': graph.pk, 'base_version': 0,
        })
        self.assert_error(resp, 409, 'version_conflict')
        self.assertEqual(graph.versions.count(), before)

    def test_import_unsupported_schema_version_atomic(self):
        graph = self.make_graph(name='Цель')
        document = linear_graph()
        document['schema_version'] = 99
        before = (AgentGraph.objects.count(), AgentGraphVersion.objects.count())
        resp = self.post_api('api-import', {
            'graph': document, 'target_graph_id': graph.pk, 'base_version': 1,
        })
        data = self.assert_error(resp, 422, 'invalid_graph')
        self.assertIn(
            'unsupported_schema_version',
            [item['code'] for item in data['issues']],
        )
        self.assertEqual(
            (AgentGraph.objects.count(), AgentGraphVersion.objects.count()), before,
        )
        self.assertEqual(graph.versions.count(), 1)

    def test_import_invalid_graph_new_atomic(self):
        before = (AgentGraph.objects.count(), AgentGraphVersion.objects.count())
        resp = self.post_api('api-import', {'graph': invalid_graph()})
        self.assert_error(resp, 422, 'invalid_graph')
        self.assertEqual(
            (AgentGraph.objects.count(), AgentGraphVersion.objects.count()), before,
        )

    def test_import_malformed_structure_atomic(self):
        document = linear_graph()
        document['edges'].append({'id': 'e9', 'source': 'start_1', 'target': 'nope'})
        before = AgentGraphVersion.objects.count()
        resp = self.post_api('api-import', {'graph': document})
        data = self.assert_error(resp, 422, 'invalid_graph')
        self.assertIn('edge_unknown_node', [item['code'] for item in data['issues']])
        self.assertEqual(AgentGraphVersion.objects.count(), before)

    def test_import_wrong_type_graph_422(self):
        before = AgentGraph.objects.count()
        resp = self.post_api('api-import', {'graph': [1, 2, 3]})
        self.assert_error(resp, 422, 'invalid_graph')
        self.assertEqual(AgentGraph.objects.count(), before)

    def test_import_foreign_project_forbidden_atomic(self):
        foreign = self.make_project(self.other_company, 'B-1')
        before = AgentGraph.objects.count()
        resp = self.post_api('api-import', {
            'graph': linear_graph(), 'project': foreign.pk,
        })
        self.assert_error(resp, 403, 'project_forbidden')
        self.assertEqual(AgentGraph.objects.count(), before)

    def test_export_import_roundtrip(self):
        created = self.post_api('api-graphs', {
            'name': 'Круговой', 'graph': linear_graph(),
        })
        graph_id = created.json()['graph']['id']
        exported = self.get_api('api-graph-export', graph_id).json()
        resp = self.post_api('api-import', {'graph': exported})
        new_id = resp.json()['graph']['id']
        roundtrip = self.get_api('api-graph-export', new_id).json()
        self.assertEqual(roundtrip['nodes'], exported['nodes'])
        self.assertEqual(roundtrip['edges'], exported['edges'])
        self.assertEqual(roundtrip['mode'], exported['mode'])
        self.assertEqual(roundtrip['name'], exported['name'])
