"""К7 «Конструктор агентов»: scopes agent:* в ApiToken.Scope (волна 2.1A, 1.3)."""

from __future__ import annotations

from types import SimpleNamespace

from django.test import SimpleTestCase, TestCase

from external_api.models import ApiToken
from external_api.permissions import HasScope
from storage.domain.models import Company

OLD_SCOPES = {
    'projects:create', 'projects:read', 'issues:sync', 'issues:read',
    'tasks:read', 'project:assign', 'release-stage:sync', 'backlog:sync',
}
NEW_SCOPES = {'agent:read', 'agent:write', 'agent:run', 'agent:resume'}


class AgentBuilderScopeChoicesTests(SimpleTestCase):
    def test_new_scopes_present(self):
        values = set(ApiToken.Scope.values)
        self.assertTrue(NEW_SCOPES <= values, NEW_SCOPES - values)

    def test_old_scopes_unchanged(self):
        values = set(ApiToken.Scope.values)
        self.assertTrue(OLD_SCOPES <= values, OLD_SCOPES - values)

    def test_all_values_unique_and_have_labels(self):
        values = [value for value, _label in ApiToken.Scope.choices]
        self.assertEqual(len(values), len(set(values)))
        self.assertEqual(set(values), OLD_SCOPES | NEW_SCOPES)
        for value, label in ApiToken.Scope.choices:
            self.assertIsInstance(label, str)
            self.assertTrue(label.strip(), value)

    def test_scope_attributes_match_values(self):
        self.assertEqual(ApiToken.Scope.AGENT_READ.value, 'agent:read')
        self.assertEqual(ApiToken.Scope.AGENT_WRITE.value, 'agent:write')
        self.assertEqual(ApiToken.Scope.AGENT_RUN.value, 'agent:run')
        self.assertEqual(ApiToken.Scope.AGENT_RESUME.value, 'agent:resume')


class HasScopeAgentBuilderTests(SimpleTestCase):
    def _token(self, scopes):
        return ApiToken(
            company_id=1, name='ГИП', token_prefix='prefix00',
            token_hash='0' * 64, scopes=list(scopes),
        )

    def _view(self, scope):
        return SimpleNamespace(required_scope=scope)

    def test_agent_scopes_grant_access(self):
        permission = HasScope()
        for scope in NEW_SCOPES:
            request = SimpleNamespace(auth=self._token([scope]))
            self.assertTrue(
                permission.has_permission(request, self._view(scope)), scope,
            )

    def test_agent_scope_does_not_grant_other_agent_scopes(self):
        permission = HasScope()
        request = SimpleNamespace(auth=self._token(['agent:read']))
        self.assertFalse(
            permission.has_permission(
                request, self._view(ApiToken.Scope.AGENT_RUN),
            ),
        )

    def test_old_scopes_do_not_grant_agent_scopes(self):
        permission = HasScope()
        request = SimpleNamespace(auth=self._token(OLD_SCOPES))
        self.assertFalse(
            permission.has_permission(
                request, self._view(ApiToken.Scope.AGENT_READ),
            ),
        )

    def test_agent_scopes_do_not_grant_old_scopes(self):
        permission = HasScope()
        request = SimpleNamespace(auth=self._token(NEW_SCOPES))
        self.assertFalse(
            permission.has_permission(
                request, self._view(ApiToken.Scope.PROJECTS_READ),
            ),
        )


class AgentBuilderScopeStorageTests(TestCase):
    def test_token_with_agent_scopes_saved_and_read_back(self):
        company = Company.objects.create(name='Компания К7')
        token = ApiToken.objects.create(
            company=company, name='ГИП-Ассистент', token_prefix='k7prefix',
            token_hash='b' * 64,
            scopes=['agent:read', 'agent:run', 'agent:resume'],
        )
        token.refresh_from_db()
        self.assertEqual(
            token.scopes, ['agent:read', 'agent:run', 'agent:resume'],
        )
        self.assertNotIn('agent:write', token.scopes)
