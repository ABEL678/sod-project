"""Шаг 4.3: инструмент calculator — безопасный вычислитель на ast."""

from __future__ import annotations

import ast
import pathlib

from django.test import SimpleTestCase

from agent_builder.adapters.tools.calculator import (
    MAX_EXPRESSION_LENGTH,
    CalculatorTool,
    evaluate_expression,
)
from agent_builder.adapters.tools import calculator as calculator_module
from agent_builder.ports.tool import (
    ERROR_CALCULATION,
    ERROR_DIVISION_BY_ZERO,
    ERROR_INVALID_ARGUMENTS,
    ERROR_INVALID_EXPRESSION,
    ERROR_VALUE_TOO_LARGE,
)


class CalculatorToolTests(SimpleTestCase):
    def setUp(self):
        self.tool = CalculatorTool()

    def _call(self, expression):
        return self.tool.call({'expression': expression})

    def test_precedence(self):
        result = self._call('2 + 2 * 2')
        self.assertTrue(result.ok, result.error_message)
        self.assertEqual(result.output['value'], 6)
        self.assertEqual(result.output['expression'], '2 + 2 * 2')
        self.assertEqual(result.attempts, 1)

    def test_division_and_power(self):
        cases = [
            ('(10 + 2) / 3', 4.0),
            ('7 // 2', 3),
            ('7 % 4', 3),
            ('2 ** 10', 1024),
            ('-3 ** 2', -9),
            ('+5', 5),
            ('-(2 + 3) * -2', 10),
            ('2 ** -1', 0.5),
            ('1.5 * 2', 3.0),
        ]
        for expression, expected in cases:
            with self.subTest(expression=expression):
                result = self._call(expression)
                self.assertTrue(result.ok, result.error_message)
                self.assertEqual(result.output['value'], expected)

    def test_math_functions_and_constants(self):
        cases = [
            ('sqrt(16)', 4.0),
            ('floor(2.9)', 2),
            ('ceil(2.1)', 3),
            ('sqrt(16) + 2', 6.0),
            ('fabs(-3)', 3.0),
            ('hypot(3, 4)', 5.0),
        ]
        for expression, expected in cases:
            with self.subTest(expression=expression):
                result = self._call(expression)
                self.assertTrue(result.ok, result.error_message)
                self.assertEqual(result.output['value'], expected)
        result = self._call('cos(pi)')
        self.assertTrue(result.ok, result.error_message)
        self.assertAlmostEqual(result.output['value'], -1.0)

    def test_division_by_zero(self):
        for expression in ('1 / 0', '1 // 0', '1 % 0', '0 ** -1', '1 / (2 - 2)'):
            with self.subTest(expression=expression):
                result = self._call(expression)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_DIVISION_BY_ZERO)

    def test_huge_power_rejected_without_computation(self):
        for expression in ('10 ** 100000', '10 ** 1001', '2 ** 5000',
                           '1e308 * 10', 'exp(10000)'):
            with self.subTest(expression=expression):
                result = self._call(expression)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_VALUE_TOO_LARGE)

    def test_dangerous_input_rejected(self):
        dangerous = [
            '__import__("os")',
            '__import__("os").system("dir")',
            '(1).__class__',
            '().__class__.__bases__',
            '"abc"',
            "'abc' + 'def'",
            'True',
            'None',
            '[1, 2]',
            'abs(-1)',
            'eval("1+1")',
            'exec("x=1")',
            'open("file")',
            'x + 1',
            'lambda: 1',
            '1; 2',
            '1 if 1 else 2',
            'sqrt(x=4)',
            'sqrt(*[4])',
            '1j',
        ]
        for expression in dangerous:
            with self.subTest(expression=expression):
                result = self._call(expression)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_INVALID_EXPRESSION)

    def test_math_domain_error(self):
        for expression in ('sqrt(-1)', 'log(-1)', 'asin(2)'):
            with self.subTest(expression=expression):
                result = self._call(expression)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_CALCULATION)

    def test_invalid_arguments(self):
        cases = [
            {},
            {'expression': 1},
            {'expression': ''},
            {'expression': '   '},
            {'expression': '1 + 1', 'extra': 1},
            {'expression': '1' * (MAX_EXPRESSION_LENGTH + 1)},
        ]
        for arguments in cases:
            with self.subTest(arguments=str(arguments)[:40]):
                result = self.tool.call(arguments)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, ERROR_INVALID_ARGUMENTS)

    def test_evaluate_expression_returns_number(self):
        self.assertEqual(evaluate_expression('  1 + 2  '), 3)
        with self.assertRaises(calculator_module._CalculationError):
            evaluate_expression('')

    def test_no_eval_or_exec_in_module(self):
        source = pathlib.Path(calculator_module.__file__).read_text(
            encoding='utf-8',
        )
        self.assertNotIn('eval(', source)
        self.assertNotIn('exec(', source)
        tree = ast.parse(source)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        self.assertEqual(imported, {'ast', 'math', 'time'})

    def test_tool_declaration(self):
        tool = CalculatorTool()
        self.assertEqual(tool.name, 'calculator')
        self.assertTrue(tool.idempotent)
        self.assertFalse(tool.dangerous)
        self.assertFalse(tool.requires_approval)
        self.assertGreater(tool.timeout_ms, 0)
        spec = tool.spec()
        self.assertIn('expression', spec['input_schema']['properties'])
        self.assertEqual(spec['input_schema']['required'], ['expression'])
