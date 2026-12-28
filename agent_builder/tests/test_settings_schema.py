"""Тесты переиспользуемой схемы настроек (settings_schema) и миграции лимитов."""

from django.test import SimpleTestCase

from agent_builder.domain.validation import validate_graph
from agent_builder.domain.validation.settings_schema import (
    FieldSpec,
    SettingsSchema,
    format_issue,
    limits_schema,
    nearest_key,
    patch_settings,
    required_when,
    unknown_key_warnings,
    validate_settings,
)
from agent_builder.tests.graph_helpers import codes, linear_graph


def _normalized_limits(**overrides):
    settings = {
        'max_steps': 20,
        'max_tokens': 100_000,
        'timeout_ms': 60_000,
        'retries': 1,
        'max_handoffs': 5,
        'max_cost': None,
        'stop_rule': None,
    }
    settings.update(overrides)
    return settings


class LimitsSchemaValidationTests(SimpleTestCase):
    def test_defaults_filled(self):
        normalized, issues = validate_settings(limits_schema(), {})
        self.assertEqual(issues, [])
        self.assertEqual(normalized, _normalized_limits())

    def test_numeric_string_coerced(self):
        normalized, issues = validate_settings(
            limits_schema(), {'timeout_ms': '30000'}, apply_defaults=False,
        )
        self.assertEqual(issues, [])
        self.assertEqual(normalized['timeout_ms'], 30000)

    def test_integral_float_coerced_to_int(self):
        normalized, issues = validate_settings(
            limits_schema(), {'max_tokens': 5000.0}, apply_defaults=False,
        )
        self.assertEqual(issues, [])
        self.assertEqual(normalized['max_tokens'], 5000)
        self.assertIsInstance(normalized['max_tokens'], int)

    def test_non_numeric_limit(self):
        _normalized, issues = validate_settings(
            limits_schema(), {'timeout_ms': 'abc'}, apply_defaults=False,
        )
        self.assertEqual([i.code for i in issues], ['invalid_limit'])
        self.assertEqual(issues[0].path, 'timeout_ms')

    def test_negative_limit(self):
        _normalized, issues = validate_settings(
            limits_schema(), {'timeout_ms': -1}, apply_defaults=False,
        )
        self.assertEqual([i.code for i in issues], ['invalid_limit'])
        self.assertEqual(issues[0].path, 'timeout_ms')

    def test_optional_key_without_default_not_added(self):
        schema = SettingsSchema(fields={
            'name': FieldSpec(type='str'),
            'mode': FieldSpec(type='str', default='auto'),
        })
        normalized, issues = validate_settings(schema, {})
        self.assertEqual(issues, [])
        self.assertNotIn('name', normalized)
        self.assertEqual(normalized['mode'], 'auto')

    def test_apply_defaults_false_keeps_absence(self):
        normalized, issues = validate_settings(
            limits_schema(), {}, apply_defaults=False,
        )
        self.assertEqual(issues, [])
        self.assertEqual(normalized, {})

    def test_stop_rule_valid_forms(self):
        for value in ('steps_done', ['steps_done'], {'a': 1}):
            _normalized, issues = validate_settings(
                limits_schema(), {'stop_rule': value}, apply_defaults=False,
            )
            self.assertEqual(issues, [], repr(value))

    def test_stop_rule_empty_or_wrong_type(self):
        for value in ('', '   ', [], {}, 5, True):
            _normalized, issues = validate_settings(
                limits_schema(), {'stop_rule': value}, apply_defaults=False,
            )
            self.assertEqual(
                [(i.code, i.path) for i in issues],
                [('invalid_field', 'stop_rule')], repr(value),
            )

    def test_max_cost_nullable(self):
        normalized, issues = validate_settings(
            limits_schema(), {'max_cost': None}, apply_defaults=False,
        )
        self.assertEqual(issues, [])
        self.assertIsNone(normalized['max_cost'])

    def test_max_cost_positive_number(self):
        normalized, issues = validate_settings(
            limits_schema(), {'max_cost': '1.5'}, apply_defaults=False,
        )
        self.assertEqual(issues, [])
        self.assertEqual(normalized['max_cost'], 1.5)

    def test_max_steps_null_not_allowed(self):
        _normalized, issues = validate_settings(
            limits_schema(), {'max_steps': None}, apply_defaults=False,
        )
        self.assertEqual([i.code for i in issues], ['null_not_allowed'])
        self.assertEqual(issues[0].path, 'max_steps')

    def test_message_path_format_and_array_index(self):
        self.assertEqual(
            format_issue('nodes[2].data.max_steps', 'must be a number'),
            'nodes[2].data.max_steps: must be a number',
        )
        _normalized, issues = validate_settings(
            limits_schema(), {'max_steps': -1},
            apply_defaults=False, prefix='nodes[2].data',
        )
        self.assertEqual(issues[0].path, 'nodes[2].data.max_steps')
        self.assertTrue(
            issues[0].message.startswith('nodes[2].data.max_steps: '),
        )

    def test_secret_value_not_in_message(self):
        _normalized, issues = validate_settings(
            limits_schema(), {'timeout_ms': 'sekret-value-123'},
            apply_defaults=False,
        )
        self.assertEqual(issues[0].code, 'invalid_limit')
        self.assertNotIn('sekret-value-123', issues[0].message)


class CrossFieldCheckTests(SimpleTestCase):
    def _schema(self):
        return SettingsSchema(
            fields={
                'provider': FieldSpec(type='str'),
                'base_url': FieldSpec(type='str', nullable=True),
                'model': FieldSpec(type='str', nullable=True),
            },
            checks=(required_when(
                'provider', 'openai_compatible', ('base_url', 'model'),
            ),),
        )

    def test_openai_compatible_requires_base_url(self):
        _normalized, issues = validate_settings(
            self._schema(),
            {'provider': 'openai_compatible', 'base_url': '', 'model': 'm'},
        )
        self.assertEqual(
            [(i.code, i.path) for i in issues],
            [('missing_required_field', 'base_url')],
        )

    def test_openai_compatible_requires_model(self):
        _normalized, issues = validate_settings(
            self._schema(),
            {'provider': 'openai_compatible', 'base_url': 'https://x', 'model': ''},
        )
        self.assertEqual(
            [(i.code, i.path) for i in issues],
            [('missing_required_field', 'model')],
        )

    def test_all_required_fields_set(self):
        _normalized, issues = validate_settings(
            self._schema(),
            {'provider': 'openai_compatible', 'base_url': 'https://x', 'model': 'm'},
        )
        self.assertEqual(issues, [])

    def test_other_provider_skips_check(self):
        _normalized, issues = validate_settings(
            self._schema(), {'provider': 'gigachat'}, apply_defaults=False,
        )
        self.assertEqual(issues, [])


class NearestKeyTests(SimpleTestCase):
    def test_typo_suggestion(self):
        self.assertEqual(
            nearest_key('max_stepz', ['max_steps', 'max_tokens']), 'max_steps',
        )

    def test_case_insensitive(self):
        self.assertEqual(nearest_key('Max_Steps', ['max_steps']), 'max_steps')

    def test_no_close_key(self):
        self.assertIsNone(
            nearest_key('custom_extension', ['max_steps', 'timeout_ms']),
        )

    def test_threshold_boundary_8_and_7(self):
        # длина 8: max(len)=8 → порог 2, расстояние 2 → подсказка есть
        self.assertEqual(nearest_key('abcdXXgh', ['abcdefgh']), 'abcdefgh')
        # длина 7: max(len)=7 → порог 1, расстояние 2 → подсказки нет
        self.assertIsNone(nearest_key('abcdXXg', ['abcdefg']))

    def test_tie_is_lexicographically_first(self):
        self.assertEqual(nearest_key('ba', ['ca', 'aa']), 'aa')


class UnknownKeyWarningsTests(SimpleTestCase):
    def test_typo_warning_with_suggestion_and_message(self):
        issues = unknown_key_warnings(
            {'max_stepz': 10}, limits_schema(), prefix='settings',
        )
        self.assertEqual(len(issues), 1)
        issue = issues[0]
        self.assertEqual(issue.code, 'unknown_key')
        self.assertEqual(issue.path, 'settings.max_stepz')
        self.assertEqual(issue.suggestion, 'max_steps')
        self.assertIn('max_steps', issue.message)
        self.assertIn('settings.max_stepz', issue.message)

    def test_case_variant(self):
        issues = unknown_key_warnings(
            {'Max_Steps': 10}, limits_schema(), prefix='settings',
        )
        self.assertEqual(issues[0].suggestion, 'max_steps')

    def test_no_suggestion_for_far_key(self):
        issues = unknown_key_warnings(
            {'custom_extension': 1}, limits_schema(),
        )
        self.assertEqual(len(issues), 1)
        self.assertIsNone(issues[0].suggestion)

    def test_exactly_one_warning_per_key(self):
        issues = unknown_key_warnings(
            {'max_stepz': 10}, limits_schema(), prefix='settings',
        )
        self.assertEqual(len(issues), 1)

    def test_validate_settings_does_not_emit_unknown_key_and_preserves_key(self):
        normalized, issues = validate_settings(
            limits_schema(), {'max_stepz': 10}, apply_defaults=False,
        )
        self.assertNotIn('unknown_key', codes(issues))
        self.assertEqual(normalized['max_stepz'], 10)


class PatchSettingsTests(SimpleTestCase):
    def _source(self, **overrides):
        return _normalized_limits(**overrides)

    def test_absent_kept(self):
        merged, issues = patch_settings(
            self._source(), {'max_steps': 10}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(merged['max_steps'], 10)
        self.assertEqual(merged['max_tokens'], 100_000)

    def test_null_clears_nullable(self):
        merged, issues = patch_settings(
            self._source(max_cost=500), {'max_cost': None}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertIsNone(merged['max_cost'])

    def test_null_not_allowed(self):
        merged, issues = patch_settings(
            self._source(), {'max_steps': None}, limits_schema(),
        )
        self.assertEqual([i.code for i in issues], ['null_not_allowed'])
        self.assertEqual(issues[0].path, 'max_steps')
        self.assertEqual(merged['max_steps'], 20)

    def test_unknown_patch_key(self):
        _merged, issues = patch_settings(
            self._source(), {'max_stepz': 10}, limits_schema(),
        )
        self.assertEqual([i.code for i in issues], ['unknown_field'])
        self.assertEqual(issues[0].path, 'max_stepz')

    def test_dict_merge_field_by_field(self):
        merged, issues = patch_settings(
            self._source(stop_rule={'a': 1, 'b': 2}),
            {'stop_rule': {'b': 2, 'c': 3}}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(merged['stop_rule'], {'a': 1, 'b': 2, 'c': 3})

    def test_nested_dict_merge_preserves_siblings(self):
        source = self._source(stop_rule={'a': {'x': 1, 'z': 0}})
        merged, issues = patch_settings(
            source, {'stop_rule': {'a': {'x': 2}}}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(merged['stop_rule'], {'a': {'x': 2, 'z': 0}})
        self.assertEqual(source['stop_rule'], {'a': {'x': 1, 'z': 0}})

    def test_nested_dict_merge_replaces_scalars_and_lists(self):
        merged, issues = patch_settings(
            self._source(stop_rule={'a': {'x': 1}, 'b': [1, 2], 'c': 'old'}),
            {'stop_rule': {'a': {'y': 2}, 'b': [3], 'c': 'new', 'd': {}}},
            limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(
            merged['stop_rule'],
            {'a': {'x': 1, 'y': 2}, 'b': [3], 'c': 'new', 'd': {}},
        )

    def test_list_replaced(self):
        merged, issues = patch_settings(
            self._source(stop_rule=['max_steps']),
            {'stop_rule': ['steps_done']}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(merged['stop_rule'], ['steps_done'])

    def test_scalar_replaced(self):
        merged, issues = patch_settings(
            self._source(), {'max_cost': 12.5}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(merged['max_cost'], 12.5)

    def test_empty_stop_rule_in_patch_is_invalid_not_noop(self):
        for value in ({}, [], '', '   '):
            merged, issues = patch_settings(
                self._source(stop_rule={'a': 1}),
                {'stop_rule': value}, limits_schema(),
            )
            self.assertEqual([i.code for i in issues], ['invalid_field'], repr(value))
            self.assertEqual(issues[0].path, 'stop_rule')
            self.assertEqual(merged['stop_rule'], {'a': 1})

    def test_extension_keys_of_source_preserved(self):
        merged, issues = patch_settings(
            self._source(custom={'x': 1}), {'max_steps': 10}, limits_schema(),
        )
        self.assertEqual(issues, [])
        self.assertEqual(merged['custom'], {'x': 1})

    def test_validation_after_merge(self):
        _merged, issues = patch_settings(
            self._source(), {'max_steps': -1}, limits_schema(),
        )
        self.assertEqual([i.code for i in issues], ['invalid_limit'])
        self.assertEqual(issues[0].path, 'max_steps')


class CheckLimitsMigrationTests(SimpleTestCase):
    def test_missing_limit_warnings_preserved(self):
        graph = linear_graph()
        graph['settings'] = {}
        result = validate_graph(graph)
        self.assertEqual(
            [(i.severity, i.code, i.path) for i in result.issues],
            [('warning', 'missing_limit', f'settings.{key}') for key in
             ('max_steps', 'max_tokens', 'timeout_ms', 'retries')],
        )

    def test_negative_settings_limit(self):
        graph = linear_graph()
        graph['settings']['timeout_ms'] = -1
        result = validate_graph(graph)
        self.assertIn(
            ('invalid_limit', 'settings.timeout_ms'),
            [(i.code, i.path) for i in result.issues],
        )

    def test_node_limits_and_approval_timeout(self):
        graph = linear_graph()
        graph['nodes'][1]['data']['retries'] = -1
        graph['nodes'][1]['data']['approval_timeout_ms'] = -1
        result = validate_graph(graph)
        found = [
            (i.code, i.node_id, i.path) for i in result.issues
            if i.code == 'invalid_limit'
        ]
        self.assertEqual(found, [
            ('invalid_limit', 'llm_1', 'data.retries'),
            ('invalid_limit', 'llm_1', 'data.approval_timeout_ms'),
        ])

    def test_stop_rule_valid_forms(self):
        for value in ('steps_done', ['steps_done'], {'a': 1}):
            graph = linear_graph()
            graph['settings']['stop_rule'] = value
            result = validate_graph(graph)
            self.assertNotIn('invalid_field', codes(result.issues))

    def test_stop_rule_empty_invalid(self):
        graph = linear_graph()
        graph['settings']['stop_rule'] = '   '
        result = validate_graph(graph)
        self.assertIn(
            ('invalid_field', 'settings.stop_rule'),
            [(i.code, i.path) for i in result.issues],
        )
