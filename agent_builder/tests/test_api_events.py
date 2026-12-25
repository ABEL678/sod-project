"""API-тесты событий по курсору и детальной трассы (волна 6, шаг 6.4)."""

from __future__ import annotations

from unittest.mock import patch

from agent_builder.models import AgentTraceSpan
from agent_builder.services import execute_run
from agent_builder.services.events import append_events
from agent_builder.tests.api_helpers import APITestBase
from agent_builder.tests.graph_helpers import linear_graph
from agent_builder.tests.service_helpers import fake_llm, registry_with


class RunEventsAPITests(APITestBase):
    def setUp(self):
        super().setUp()
        self.graph = self.make_graph()
        self.run = self.make_run(self.graph, status='running')
        append_events(self.run.pk, [
            {'type': 'run.started', 'payload': {}},
            {'type': 'node.started', 'node_id': 'start_1', 'payload': {}},
            {'type': 'node.finished', 'node_id': 'start_1', 'payload': {'duration_ms': 5}},
            {'type': 'token.usage', 'node_id': 'llm_1', 'payload': {'tokens_in': 3}},
            {'type': 'run.finished', 'payload': {'status': 'running'}},
        ])

    def test_first_page(self):
        resp = self.get_api('api-run-events', self.run.pk, after_seq=0, limit=2)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual([e['seq'] for e in data['events']], [1, 2])
        self.assertEqual(data['next_after_seq'], 2)
        self.assertTrue(data['has_more'])
        self.assertEqual(data['status'], 'running')
        self.assertFalse(data['is_terminal'])
        self.assertEqual(data['run_id'], self.run.pk)
        for key in ('seq', 'type', 'payload', 'created_at'):
            self.assertIn(key, data['events'][0])
        self.assertEqual(data['events'][0]['type'], 'run.started')

    def test_paging_no_gaps_no_duplicates_monotonic(self):
        collected = []
        cursor = 0
        pages = 0
        while True:
            data = self.get_api(
                'api-run-events', self.run.pk, after_seq=cursor, limit=2,
            ).json()
            pages += 1
            seqs = [e['seq'] for e in data['events']]
            self.assertEqual(seqs, sorted(seqs))
            collected.extend(seqs)
            cursor = data['next_after_seq']
            if not data['has_more']:
                break
            self.assertLess(pages, 10)
        self.assertEqual(collected, [1, 2, 3, 4, 5])
        self.assertEqual(cursor, 5)
        self.assertEqual(data['next_after_seq'], 5)
        self.assertEqual(pages, 3)

    def test_repeat_same_cursor_is_idempotent(self):
        first = self.get_api('api-run-events', self.run.pk, after_seq=2, limit=2)
        second = self.get_api('api-run-events', self.run.pk, after_seq=2, limit=2)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), second.json())
        self.assertEqual([e['seq'] for e in first.json()['events']], [3, 4])

    def test_after_last_event_empty(self):
        data = self.get_api('api-run-events', self.run.pk, after_seq=5).json()
        self.assertEqual(data['events'], [])
        self.assertEqual(data['next_after_seq'], 5)
        self.assertFalse(data['has_more'])

    def test_cursor_beyond_last(self):
        data = self.get_api('api-run-events', self.run.pk, after_seq=99).json()
        self.assertEqual(data['events'], [])
        self.assertEqual(data['next_after_seq'], 99)
        self.assertFalse(data['has_more'])

    def test_default_limit_returns_all(self):
        data = self.get_api('api-run-events', self.run.pk).json()
        self.assertEqual([e['seq'] for e in data['events']], [1, 2, 3, 4, 5])
        self.assertFalse(data['has_more'])
        self.assertEqual(data['next_after_seq'], 5)

    def test_invalid_query_params_400(self):
        queries = (
            {'after_seq': '-1'}, {'after_seq': 'abc'},
            {'limit': '0'}, {'limit': '9999'}, {'limit': 'x'},
        )
        for query in queries:
            with self.subTest(query=query):
                resp = self.get_api('api-run-events', self.run.pk, **query)
                self.assert_error(resp, 400, 'invalid_request')

    def test_terminal_status_in_response(self):
        run = self.make_run(self.graph, status='succeeded')
        append_events(run.pk, [{
            'type': 'run.finished', 'payload': {'status': 'succeeded'},
        }])
        data = self.get_api('api-run-events', run.pk, after_seq=0).json()
        self.assertEqual(data['status'], 'succeeded')
        self.assertTrue(data['is_terminal'])

    def test_payload_masked_on_read(self):
        append_events(self.run.pk, [{
            'type': 'tool.called',
            'payload': {
                'api_key': 'sk-live-secret',
                'Authorization': 'Bearer tok-abc',
                'args': {'ok': True},
            },
        }])
        resp = self.get_api('api-run-events', self.run.pk, after_seq=5)
        body = resp.content.decode()
        self.assertNotIn('sk-live-secret', body)
        self.assertNotIn('tok-abc', body)
        payload = resp.json()['events'][0]['payload']
        self.assertEqual(payload['api_key'], '***')
        self.assertEqual(payload['args'], {'ok': True})

    def test_foreign_run_events_404(self):
        foreign_graph = self.make_graph(
            company=self.other_company, user=self.other_admin,
        )
        foreign = self.make_run(foreign_graph, input={'secret': 'top-secret-input'})
        append_events(foreign.pk, [{'type': 'run.started', 'payload': {}}])
        resp = self.get_api('api-run-events', foreign.pk)
        self.assert_error(resp, 404, 'run_not_found')
        self.assertNotIn('run.started', resp.content.decode())


class RunTraceAPITests(APITestBase):
    def test_trace_execution_no_llm_text_and_masked_meta(self):
        graph = self.make_graph(graph_json=linear_graph())
        run = self.make_run(graph, input={'query': 'секретный вопрос'})
        fake, _calls = fake_llm(['СЕКРЕТНЫЙ_ОТВЕТ_LLM'])
        with patch('agent_builder.adapters.llm.call_llm', fake), patch(
            'agent_builder.services.execution.build_default_tools',
            return_value=registry_with(),
        ):
            result = execute_run(run.pk)
        self.assertEqual(result.status, 'succeeded')
        raw = AgentTraceSpan.objects.create(
            run=run, kind='tool', name='http_request', status='ok',
            node_id='tool_1',
            meta={
                'arguments': {
                    'api_key': 'sk-live-123',
                    'Authorization': 'Bearer tok-abc',
                },
            },
        )
        resp = self.get_api('api-run-trace', run.pk)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        data = resp.json()
        self.assertEqual(data['run']['status'], 'succeeded')
        self.assertTrue(data['run']['is_terminal'])
        # тексты LLM (промпт/ответ) и сырые секреты в трассу не попадают
        self.assertNotIn('СЕКРЕТНЫЙ_ОТВЕТ_LLM', body)
        self.assertNotIn('Ответь на вопрос пользователя', body)
        self.assertNotIn('sk-live-123', body)
        self.assertNotIn('tok-abc', body)
        self.assertIn('***', body)
        self.assertNotIn('input', data['run'])
        self.assertNotIn('output', data['run'])
        kinds = {span['kind'] for span in data['spans']}
        self.assertIn('node', kinds)
        self.assertIn('llm', kinds)
        seqs = [event['seq'] for event in data['events']]
        self.assertEqual(seqs, sorted(seqs))
        run.refresh_from_db()
        self.assertGreater(run.tokens_in, 0)
        self.assertEqual(data['summary']['tokens_in'], data['run']['tokens_in'])
        self.assertEqual(data['summary']['tokens_in'], run.tokens_in)
        tool_span = next(span for span in data['spans'] if span['id'] == raw.pk)
        self.assertEqual(tool_span['meta']['arguments']['api_key'], '***')
        self.assertEqual(tool_span['meta']['arguments']['Authorization'], '***')

    def test_trace_spans_parent_tokens_and_events(self):
        run = self.make_run(
            self.make_graph(), status='succeeded', tokens_in=7, tokens_out=3,
        )
        parent = AgentTraceSpan.objects.create(
            run=run, kind='node', name='llm', status='ok', node_id='llm_1',
        )
        child = AgentTraceSpan.objects.create(
            run=run, parent=parent, kind='llm', name='llm', status='ok',
            node_id='llm_1', model='m-1', tokens_in=7, tokens_out=3,
            duration_ms=12,
        )
        append_events(run.pk, [{'type': 'run.started', 'payload': {}}])
        data = self.get_api('api-run-trace', run.pk).json()
        spans = {span['id']: span for span in data['spans']}
        self.assertEqual(spans[child.pk]['parent_id'], parent.pk)
        self.assertEqual(spans[child.pk]['model'], 'm-1')
        self.assertEqual(spans[child.pk]['tokens_in'], 7)
        self.assertEqual(spans[child.pk]['duration_ms'], 12)
        self.assertEqual(data['summary']['spans_count'], 2)
        self.assertEqual(data['summary']['events_count'], 1)
        self.assertEqual(data['summary']['tokens_out'], 3)
        self.assertEqual(data['run']['graph_version'], 1)
        self.assertEqual([event['type'] for event in data['events']], ['run.started'])

    def test_trace_foreign_404(self):
        foreign = self.make_run(
            self.make_graph(company=self.other_company, user=self.other_admin),
            input={'secret': 'top-secret'},
        )
        resp = self.get_api('api-run-trace', foreign.pk)
        self.assert_error(resp, 404, 'run_not_found')
        self.assertNotIn('top-secret', resp.content.decode())

    def test_trace_unknown_404(self):
        resp = self.get_api('api-run-trace', 424242)
        self.assert_error(resp, 404, 'run_not_found')
