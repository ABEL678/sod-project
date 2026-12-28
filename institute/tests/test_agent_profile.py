"""Тесты чистого доменного модуля agent_profile (документ AgentProfile)."""

from decimal import Decimal

from django.test import SimpleTestCase

from institute.domain.agent_profile import (
    API_VERSION,
    KIND,
    AgentConfigError,
    agent_config_revision,
    apply_agent_config_patch,
    canonical_agent_config,
    check_profile_secrets,
    parse_agent_config,
)


def _spec(**overrides):
    spec = {
        'position': 'GIP',
        'title': 'Главный инженер проекта',
        'department': 'ПТО',
        'model': {'primary': 'GigaChat', 'fallback': ''},
        'tools': ['search_project_documents'],
        'memory': {'personal': False, 'department': ''},
        'task_limits': {'cost': '12500.00', 'time_seconds': 60, 'parallel': 1},
        'limits': {
            'max_steps': 20,
            'max_tokens': 100_000,
            'timeout_ms': 60_000,
            'retries': 1,
            'max_handoffs': 5,
            'max_cost': None,
            'stop_rule': None,
        },
    }
    spec.update(overrides)
    return spec


def _document(spec=None, observed=None):
    document = {
        'apiVersion': API_VERSION,
        'kind': KIND,
        'spec': _spec() if spec is None else spec,
    }
    if observed is not None:
        document['observed'] = observed
    return document


def _revision(document):
    return agent_config_revision(document['spec'])


class ParseAgentConfigTests(SimpleTestCase):
    def test_valid_document_parses(self):
        document = _document()
        parsed = parse_agent_config(document)
        self.assertEqual(parsed['apiVersion'], 'sod/v1')
        self.assertEqual(parsed['kind'], 'AgentProfile')

    def test_observed_is_optional(self):
        parse_agent_config(_document())
        parse_agent_config(_document(observed={
            'graph': {'id': 1, 'version': 2},
            'last_run': {'id': 5, 'status': 'succeeded'},
        }))

    def test_unsupported_version(self):
        document = _document()
        document['apiVersion'] = 'sod/v2'
        with self.assertRaises(AgentConfigError) as ctx:
            parse_agent_config(document)
        self.assertEqual(ctx.exception.code, 'unsupported_version')
        self.assertEqual(ctx.exception.path, 'apiVersion')

    def test_invalid_kind(self):
        document = _document()
        document['kind'] = 'Agent'
        with self.assertRaises(AgentConfigError) as ctx:
            parse_agent_config(document)
        self.assertEqual(ctx.exception.code, 'invalid_kind')
        self.assertEqual(ctx.exception.path, 'kind')

    def test_extensions_inside_limits_accepted_by_parse(self):
        spec = _spec()
        spec['limits'] = dict(spec['limits'], custom_flag=True)
        parse_agent_config(_document(spec=spec))


class CanonicalRevisionTests(SimpleTestCase):
    def test_key_order_does_not_affect_revision(self):
        first = {'b': 1, 'a': {'z': 2, 'y': 3}}
        second = {'a': {'y': 3, 'z': 2}, 'b': 1}
        self.assertEqual(canonical_agent_config(first), canonical_agent_config(second))
        self.assertEqual(
            agent_config_revision(first), agent_config_revision(second),
        )

    def test_one_and_one_float_same_revision(self):
        self.assertEqual(
            agent_config_revision({'max_steps': 1}),
            agent_config_revision({'max_steps': 1.0}),
        )

    def test_decimal_is_string_with_two_digits(self):
        canonical = canonical_agent_config({'cost': Decimal('12500')})
        self.assertIn('"12500.00"', canonical)
        self.assertEqual(
            canonical_agent_config({'cost': Decimal('12500.00')}),
            canonical_agent_config({'cost': Decimal('12500')}),
        )

    def test_change_field_changes_revision(self):
        first = _revision(_document())
        spec = _spec()
        spec['limits'] = dict(spec['limits'], max_steps=10)
        second = _revision(_document(spec=spec))
        self.assertNotEqual(first, second)

    def test_revision_format_64_hex(self):
        revision = _revision(_document())
        self.assertEqual(len(revision), 64)
        self.assertRegex(revision, r'^[0-9a-f]{64}$')

    def test_observed_does_not_affect_revision(self):
        first = _document(observed={
            'graph': {'id': 1, 'version': 2},
            'last_run': {'id': 5, 'status': 'succeeded'},
        })
        second = _document(observed={
            'graph': {'id': 1, 'version': 3},
            'last_run': {'id': 6, 'status': 'failed'},
        })
        self.assertEqual(_revision(first), _revision(second))


class ApplyPatchTests(SimpleTestCase):
    def setUp(self):
        self.document = _document()
        self.revision = _revision(self.document)

    def _apply(self, patch, *, expected=None):
        body = {'expectedConfigurationRevision': self.revision, **patch}
        if expected is not None:
            body['expectedConfigurationRevision'] = expected
        return apply_agent_config_patch(self.document, body)

    def _error(self, patch, *, expected=None):
        with self.assertRaises(AgentConfigError) as ctx:
            self._apply(patch, expected=expected)
        return ctx.exception

    def test_valid_limits_patch_returned(self):
        result = self._apply({'spec': {'limits': {'max_steps': 10}}})
        self.assertEqual(result, {'max_steps': 10})

    def test_empty_patch_returns_empty_dict(self):
        self.assertEqual(self._apply({}), {})

    def test_observed_not_allowed(self):
        error = self._error({'observed': {'graph': None}})
        self.assertEqual(error.code, 'observed_read_only')
        self.assertEqual(error.path, 'observed')

    def test_api_version_read_only(self):
        error = self._error({'apiVersion': 'sod/v1'})
        self.assertEqual(error.code, 'read_only_field')

    def test_unknown_top_level_key_invalid_patch(self):
        error = self._error({'extra': 1})
        self.assertEqual(error.code, 'invalid_patch')

    def test_spec_must_be_object(self):
        error = self._error({'spec': ['x']})
        self.assertEqual(error.code, 'invalid_patch')

    def test_global_field_read_only(self):
        error = self._error({'spec': {'tools': ['calculator']}})
        self.assertEqual(error.code, 'read_only_field')
        self.assertEqual(error.path, 'tools')

    def test_position_immutable(self):
        error = self._error({'spec': {'position': 'GIP'}})
        self.assertEqual(error.code, 'immutable_field')
        self.assertEqual(error.path, 'position')

    def test_unknown_spec_key(self):
        error = self._error({'spec': {'max_stepz': 10}})
        self.assertEqual(error.code, 'unknown_field')
        self.assertEqual(error.path, 'max_stepz')

    def test_secret_priority_over_unknown_field(self):
        error = self._error({'spec': {'api_key': 'sk-test-123456789'}})
        self.assertEqual(error.code, 'secret_in_config')
        self.assertEqual(error.path, 'api_key')

    def test_raw_secret_under_ref_field(self):
        error = self._error({'spec': {'api_key_ref': 'sk-test-secret'}})
        self.assertEqual(error.code, 'secret_in_config')
        self.assertEqual(error.path, 'api_key_ref')

    def test_limits_null_not_allowed(self):
        error = self._error({'spec': {'limits': None}})
        self.assertEqual(error.code, 'null_not_allowed')
        self.assertEqual(error.path, 'limits')

    def test_limits_must_be_object(self):
        error = self._error({'spec': {'limits': ['x']}})
        self.assertEqual(error.code, 'invalid_field')
        self.assertEqual(error.path, 'limits')

    def test_missing_or_bad_revision(self):
        body = {'spec': {'limits': {'max_steps': 10}}}
        with self.assertRaises(AgentConfigError) as ctx:
            apply_agent_config_patch(self.document, body)
        self.assertEqual(ctx.exception.code, 'invalid_revision')
        error = self._error({'spec': {'limits': {'max_steps': 10}}}, expected='abc')
        self.assertEqual(error.code, 'invalid_revision')

    def test_stale_revision_conflict(self):
        error = self._error(
            {'spec': {'limits': {'max_steps': 10}}}, expected='0' * 64,
        )
        self.assertEqual(error.code, 'revision_conflict')


class CheckProfileSecretsTests(SimpleTestCase):
    def test_api_key_raw_value(self):
        errors = check_profile_secrets({'api_key': 'sk-test-123456789'})
        self.assertEqual([(e.code, e.path) for e in errors],
                         [('secret_in_config', 'api_key')])

    def test_nested_limits_secret_path(self):
        errors = check_profile_secrets({'limits': {'api_key': 'raw'}})
        self.assertEqual([e.path for e in errors], ['limits.api_key'])

    def test_ref_field_requires_reference_value(self):
        errors = check_profile_secrets({'api_key_ref': 'sk-test-secret'})
        self.assertEqual([(e.code, e.path) for e in errors],
                         [('secret_in_config', 'api_key_ref')])

    def test_reference_values_allowed(self):
        for value in ('', None, '${VAR}', '$VAR', 'env:OPENAI_API_KEY',
                      'secret:openai'):
            self.assertEqual(
                check_profile_secrets({'api_key_ref': value}), [], repr(value),
            )
            self.assertEqual(
                check_profile_secrets({'api_key': value}), [], repr(value),
            )
