"""Шаг 4.1: порт Tool, ToolResult и валидация аргументов по схеме.

Без БД и сети: чистый тест контракта ``agent_builder.ports.tool``.
"""

from __future__ import annotations

import unittest

from agent_builder.ports.tool import (
    DEFAULT_TOOL_TIMEOUT_MS,
    ERROR_INVALID_ARGUMENTS,
    ERROR_TIMEOUT,
    Tool,
    ToolArgumentError,
    ToolResult,
    validate_arguments,
)

SCHEMA = {
    'type': 'object',
    'properties': {
        'query': {'type': 'string', 'minLength': 1, 'maxLength': 20},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10},
        'ratio': {'type': 'number', 'minimum': 0, 'maximum': 1},
        'mode': {'type': 'string', 'enum': ['fast', 'full']},
        'strict': {'type': 'boolean'},
        'tags': {
            'type': 'array',
            'items': {'type': 'string'},
            'minItems': 1,
            'maxItems': 2,
        },
        'note': {'type': ['string', 'null']},
        'headers': {
            'type': 'object',
            'additionalProperties': {'type': 'string'},
        },
        'any': {},
    },
    'required': ['query'],
}


class ValidateArgumentsTests(unittest.TestCase):
    def test_valid_arguments_pass(self):
        args = {
            'query': 'лифты',
            'limit': 3,
            'ratio': 0.5,
            'mode': 'fast',
            'strict': True,
            'tags': ['a', 'b'],
            'note': None,
            'headers': {'X-Token': 'abc'},
            'any': {'nested': [1, 'x', None]},
        }
        result = validate_arguments(SCHEMA, args)
        self.assertEqual(result, args)
        self.assertIsInstance(result, dict)

    def test_minimal_arguments_pass(self):
        self.assertEqual(validate_arguments(SCHEMA, {'query': 'a'}),
                         {'query': 'a'})

    def test_missing_required(self):
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(SCHEMA, {'limit': 1})
        self.assertEqual(ctx.exception.path, 'arguments.query')
        self.assertIn('обязательное поле', ctx.exception.message)

    def test_wrong_type(self):
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(SCHEMA, {'query': 123})
        self.assertEqual(ctx.exception.path, 'arguments.query')
        self.assertIn('string', ctx.exception.message)
        self.assertIn('integer', ctx.exception.message)

    def test_integer_rejects_bool_and_float(self):
        for bad in (True, 1.5, '1'):
            with self.subTest(bad=bad):
                with self.assertRaises(ToolArgumentError) as ctx:
                    validate_arguments(SCHEMA, {'query': 'a', 'limit': bad})
                self.assertEqual(ctx.exception.path, 'arguments.limit')

    def test_number_rejects_bool_and_nan(self):
        for bad in (True, float('nan'), float('inf')):
            with self.subTest(bad=bad):
                with self.assertRaises(ToolArgumentError):
                    validate_arguments(SCHEMA, {'query': 'a', 'ratio': bad})

    def test_integer_accepted_as_number(self):
        self.assertEqual(
            validate_arguments(SCHEMA, {'query': 'a', 'ratio': 1})['ratio'], 1,
        )

    def test_unknown_field_rejected_by_default(self):
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(SCHEMA, {'query': 'a', 'extra': 1})
        self.assertEqual(ctx.exception.path, 'arguments.extra')
        self.assertIn('неизвестное поле', ctx.exception.message)

    def test_unknown_field_rejected_when_schema_omits_flag(self):
        schema = {
            'type': 'object',
            'properties': {'a': {'type': 'string'}},
        }
        with self.assertRaises(ToolArgumentError):
            validate_arguments(schema, {'a': 'x', 'b': 'y'})

    def test_unknown_field_allowed_with_additional_true(self):
        schema = {
            'type': 'object',
            'properties': {'a': {'type': 'string'}},
            'additionalProperties': True,
        }
        self.assertEqual(validate_arguments(schema, {'a': 'x', 'b': 1}),
                         {'a': 'x', 'b': 1})

    def test_unknown_field_validated_by_schema(self):
        schema = {
            'type': 'object',
            'properties': {},
            'additionalProperties': {'type': 'string'},
        }
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(schema, {'X-Token': 5})
        self.assertEqual(ctx.exception.path, 'arguments.X-Token')

    def test_nested_unknown_field_in_additional_schema(self):
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(SCHEMA, {'query': 'a', 'headers': {'X': 1}})
        self.assertEqual(ctx.exception.path, 'arguments.headers.X')

    def test_enum(self):
        self.assertEqual(
            validate_arguments(SCHEMA, {'query': 'a', 'mode': 'full'})['mode'],
            'full',
        )
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(SCHEMA, {'query': 'a', 'mode': 'slow'})
        self.assertEqual(ctx.exception.path, 'arguments.mode')
        self.assertIn('fast', ctx.exception.message)

    def test_enum_boolean_distinction(self):
        schema = {'type': 'object', 'properties': {'flag': {'enum': [True]}}}
        with self.assertRaises(ToolArgumentError):
            validate_arguments(schema, {'flag': 1})
        self.assertEqual(validate_arguments(schema, {'flag': True})['flag'],
                         True)

    def test_numeric_bounds(self):
        for bad in (0, 11, -5):
            with self.subTest(bad=bad):
                with self.assertRaises(ToolArgumentError) as ctx:
                    validate_arguments(SCHEMA, {'query': 'a', 'limit': bad})
                self.assertEqual(ctx.exception.path, 'arguments.limit')
        with self.assertRaises(ToolArgumentError):
            validate_arguments(SCHEMA, {'query': 'a', 'ratio': 1.5})

    def test_string_length_bounds(self):
        with self.assertRaises(ToolArgumentError) as ctx:
            validate_arguments(SCHEMA, {'query': ''})
        self.assertEqual(ctx.exception.path, 'arguments.query')
        self.assertIn('короче', ctx.exception.message)
        with self.assertRaises(ToolArgumentError):
            validate_arguments(SCHEMA, {'query': 'a' * 21})

    def test_array_items_and_bounds(self):
        for bad in ([], ['a', 'b', 'c'], [1]):
            with self.subTest(bad=bad):
                with self.assertRaises(ToolArgumentError) as ctx:
                    validate_arguments(SCHEMA, {'query': 'a', 'tags': bad})
                self.assertTrue(
                    ctx.exception.path.startswith('arguments.tags'),
                )

    def test_nullable_type_list(self):
        self.assertEqual(
            validate_arguments(SCHEMA, {'query': 'a', 'note': None})['note'],
            None,
        )
        self.assertEqual(
            validate_arguments(SCHEMA, {'query': 'a', 'note': 'x'})['note'],
            'x',
        )
        with self.assertRaises(ToolArgumentError):
            validate_arguments(SCHEMA, {'query': 'a', 'note': 1})

    def test_non_object_arguments_rejected(self):
        for bad in (None, [], 'x', 1):
            with self.subTest(bad=bad):
                with self.assertRaises(ToolArgumentError) as ctx:
                    validate_arguments(SCHEMA, bad)
                self.assertEqual(ctx.exception.path, 'arguments')

    def test_empty_schema_accepts_anything(self):
        self.assertEqual(validate_arguments({}, {'a': 1}), {'a': 1})
        self.assertEqual(validate_arguments({'properties': {'a': {}}},
                                            {'a': [1, 2]}), {'a': [1, 2]})

    def test_unsupported_schema_type_is_value_error(self):
        with self.assertRaises(ValueError):
            validate_arguments(
                {'type': 'object', 'properties': {'a': {'type': 'date'}}},
                {'a': 'x'},
            )


class _EchoTool(Tool):
    name = 'echo'
    description = 'Echo tool'
    input_schema = {
        'type': 'object',
        'properties': {'text': {'type': 'string'}},
        'required': ['text'],
    }
    idempotent = True
    timeout_ms = 1000

    def __init__(self):
        self.calls = []

    def call(self, arguments, *, timeout_ms=None):
        self.calls.append((arguments, timeout_ms))
        return ToolResult.success({'text': arguments['text']})


class PortContractTests(unittest.TestCase):
    def test_tool_is_abstract(self):
        with self.assertRaises(TypeError):
            Tool()

    def test_tool_result_success_and_failure(self):
        ok = ToolResult.success({'x': 1}, duration_ms=5, attempts=1)
        self.assertTrue(ok.ok)
        self.assertEqual(ok.output, {'x': 1})
        self.assertIsNone(ok.error_code)
        self.assertEqual(ok.to_dict(), {
            'ok': True,
            'output': {'x': 1},
            'error_code': None,
            'error_message': '',
            'duration_ms': 5,
            'attempts': 1,
        })
        bad = ToolResult.failure(ERROR_TIMEOUT, 'таймаут', duration_ms=10)
        self.assertFalse(bad.ok)
        self.assertEqual(bad.error_code, ERROR_TIMEOUT)
        self.assertEqual(bad.error_message, 'таймаут')
        self.assertEqual(bad.attempts, 1)

    def test_validate_delegates_to_schema(self):
        tool = _EchoTool()
        self.assertEqual(tool.validate({'text': 'a'}), {'text': 'a'})
        with self.assertRaises(ToolArgumentError):
            tool.validate({'text': 1})

    def test_call_contract_and_timeout_resolution(self):
        tool = _EchoTool()
        self.assertEqual(tool.resolve_timeout_ms(), 1000)
        self.assertEqual(tool.resolve_timeout_ms(2500), 2500)
        for bad in (0, -1, 1.5, '10', True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    tool.resolve_timeout_ms(bad)
        result = tool.call({'text': 'hi'}, timeout_ms=2500)
        self.assertTrue(result.ok)
        self.assertEqual(tool.calls, [({'text': 'hi'}, 2500)])

    def test_default_timeout_and_flags(self):
        self.assertEqual(DEFAULT_TOOL_TIMEOUT_MS, 60_000)
        self.assertEqual(Tool.timeout_ms, 60_000)
        self.assertFalse(Tool.idempotent)
        self.assertFalse(Tool.dangerous)
        self.assertFalse(Tool.requires_approval)

    def test_spec_contains_declaration(self):
        spec = _EchoTool().spec()
        self.assertEqual(spec['name'], 'echo')
        self.assertEqual(spec['description'], 'Echo tool')
        self.assertEqual(spec['input_schema'], _EchoTool.input_schema)
        self.assertTrue(spec['idempotent'])
        self.assertFalse(spec['dangerous'])
        self.assertFalse(spec['requires_approval'])
        self.assertEqual(spec['timeout_ms'], 1000)

    def test_error_codes_are_stable_strings(self):
        self.assertEqual(ERROR_INVALID_ARGUMENTS, 'invalid_arguments')
        self.assertEqual(ERROR_TIMEOUT, 'timeout')


if __name__ == '__main__':
    unittest.main()
