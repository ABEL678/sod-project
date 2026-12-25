"""Проверка миграций agent_builder и значения purpose=agent_builder (шаг 2.5).

MigrationExecutor гоняет накат → откат → повторный накат на тестовой БД
Django (test_*), создаваемой раннером; dev-база не участвует.
"""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import TransactionTestCase

from ai_checks.domain.models import LLMCallLog

AB_LATEST = (
    'agent_builder',
    '0005_agentrun_actor_external_id_agentrun_on_behalf_of_and_more',
)
AB_0001 = ('agent_builder', '0001_agentgraph_agentgraphversion')
AI_LATEST = ('ai_checks', '0022_llmcalllog_purpose_agent_builder')
AI_PREV = ('ai_checks', '0021_alter_llmcalllog_purpose_skill_step')
AB_TABLES = {
    'agent_builder_agentgraph',
    'agent_builder_agentgraphversion',
    'agent_builder_agentrun',
    'agent_builder_agentrunevent',
    'agent_builder_agenttracespan',
    'agent_builder_agentauditlog',
}


class AgentBuilderMigrationTests(TransactionTestCase):
    def _migrate(self, targets):
        MigrationExecutor(connection).migrate(targets)

    def _applied(self, app):
        return set(
            MigrationRecorder(connection).migration_qs
            .filter(app=app)
            .values_list('name', flat=True)
        )

    def _tables(self):
        return set(connection.introspection.table_names())

    def test_up_down_reup_agent_builder(self):
        self.assertTrue(AB_TABLES <= self._tables())
        self.assertEqual(len(self._applied('agent_builder')), 5)

        self._migrate([('agent_builder', None)])
        self.assertFalse(AB_TABLES & self._tables())
        self.assertEqual(self._applied('agent_builder'), set())

        self._migrate([AB_0001])
        tables = self._tables()
        self.assertIn('agent_builder_agentgraph', tables)
        self.assertIn('agent_builder_agentgraphversion', tables)
        self.assertNotIn('agent_builder_agentrun', tables)
        self.assertEqual(
            self._applied('agent_builder'),
            {'0001_agentgraph_agentgraphversion'},
        )

        self._migrate([AB_LATEST])
        self.assertTrue(AB_TABLES <= self._tables())
        self.assertEqual(len(self._applied('agent_builder')), 5)

    def test_ai_checks_purpose_migration_reversible(self):
        self.assertIn(AI_LATEST[1], self._applied('ai_checks'))
        self._migrate([AI_PREV])
        self.assertNotIn(AI_LATEST[1], self._applied('ai_checks'))
        self._migrate([AI_LATEST])
        self.assertIn(AI_LATEST[1], self._applied('ai_checks'))

    def test_llm_call_log_purpose_has_agent_builder(self):
        self.assertEqual(LLMCallLog.Purpose.AGENT_BUILDER, 'agent_builder')
        self.assertEqual(LLMCallLog.Purpose.AGENT_BUILDER.label, 'Конструктор ИИ-агентов')
        self.assertIn('agent_builder', LLMCallLog.Purpose.values)
