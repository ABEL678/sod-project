"""Инструмент ``calculator``: безопасный арифметический вычислитель (4.3).

Реализует порт ``agent_builder.ports.tool.Tool`` на ``ast``: никаких eval
и exec — выражение разбирается ``ast.parse(..., mode='eval')`` и
обсчитывается рекурсивным обходом разрешённых узлов:

- числа (int/float; ``bool``/комплексные/строки запрещены);
- ``+``, ``-``, ``*``, ``/``, ``//``, ``%``, ``**``;
- унарные ``+``/``-``; скобки — группировка;
- константы ``pi``, ``e``, ``tau`` и функции из белого списка ``math``:
  ``sqrt, sin, cos, tan, asin, acos, atan, atan2, exp, log, log10, log2,
  floor, ceil, fabs, hypot, radians, degrees`` (только позиционные
  аргументы).

Защита: длина выражения <= 500 символов, число узлов AST <= 600,
показатель степени по модулю <= 1000, прогноз переполнения (|base|^exp >
1e300), предел результата (float |x| <= 1e300 и конечность; int <= 1024
бит). Деление/остаток/отрицательная степень нуля → ``division_by_zero``;
слишком большое число → ``value_too_large``; синтаксис, неизвестные имена,
атрибуты, строки, вызовы не из белого списка → ``invalid_expression``;
прочие математические сбои (sqrt(-1), log(-1), complex-результат) →
``calculation_error``.

Аргумент: ``{"expression": "<строка>"}`` (обязателен, 1..500 символов).
Результат: ``ok=True``, ``output = {"expression": ..., "value": число}``.
Инструмент идемпотентен, не опасен, подтверждения не требует.
"""

from __future__ import annotations

import ast
import math
import time
from typing import Any

from agent_builder.ports.tool import (
    ERROR_CALCULATION,
    ERROR_DIVISION_BY_ZERO,
    ERROR_INVALID_ARGUMENTS,
    ERROR_INVALID_EXPRESSION,
    ERROR_VALUE_TOO_LARGE,
    Tool,
    ToolArgumentError,
    ToolResult,
)

__all__ = [
    'ALLOWED_CONSTANTS',
    'ALLOWED_FUNCTIONS',
    'MAX_EXPRESSION_LENGTH',
    'CalculatorTool',
    'evaluate_expression',
]

MAX_EXPRESSION_LENGTH = 500
MAX_AST_NODES = 600
MAX_EXPONENT = 1000
MAX_FLOAT_MAGNITUDE = 1e300
MAX_INT_BITS = 1024

ALLOWED_CONSTANTS: dict[str, float] = {
    'pi': math.pi,
    'e': math.e,
    'tau': math.tau,
}

ALLOWED_FUNCTIONS: dict[str, Any] = {
    'sqrt': math.sqrt,
    'sin': math.sin,
    'cos': math.cos,
    'tan': math.tan,
    'asin': math.asin,
    'acos': math.acos,
    'atan': math.atan,
    'atan2': math.atan2,
    'exp': math.exp,
    'log': math.log,
    'log10': math.log10,
    'log2': math.log2,
    'floor': math.floor,
    'ceil': math.ceil,
    'fabs': math.fabs,
    'hypot': math.hypot,
    'radians': math.radians,
    'degrees': math.degrees,
}


class _CalculationError(Exception):
    """Внутренняя ошибка вычисления с кодом ``ERROR_*``."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def _invalid(message: str) -> _CalculationError:
    return _CalculationError(ERROR_INVALID_EXPRESSION, message)


def _too_large(message: str = 'результат слишком велик') -> _CalculationError:
    return _CalculationError(ERROR_VALUE_TOO_LARGE, message)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_result(value: Any) -> Any:
    """Проверить результат операции на допустимый диапазон/тип."""
    if isinstance(value, bool):
        raise _invalid('недопустимый результат вычисления')
    if isinstance(value, complex):
        raise _CalculationError(
            ERROR_CALCULATION, 'результат не является действительным числом',
        )
    if isinstance(value, int):
        if value.bit_length() > MAX_INT_BITS:
            raise _too_large('результат слишком велик (целое число)')
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or abs(value) > MAX_FLOAT_MAGNITUDE:
            raise _too_large('результат слишком велик (вещественное число)')
        return value
    raise _invalid('недопустимый тип результата вычисления')


def _eval_power(left: Any, right: Any) -> Any:
    if left == 0 and right < 0:
        raise _CalculationError(
            ERROR_DIVISION_BY_ZERO, 'деление на ноль (0 в отрицательной степени)',
        )
    if abs(right) > MAX_EXPONENT:
        raise _too_large(
            f'слишком большая степень (|показатель| > {MAX_EXPONENT})',
        )
    if left != 0 and abs(left) != 1 and right > 0:
        try:
            magnitude = right * math.log10(abs(left))
        except (ValueError, OverflowError):
            raise _too_large()
        if magnitude > 300:
            raise _too_large('слишком большая степень (прогноз переполнения)')
    try:
        return left ** right
    except ZeroDivisionError:
        raise _CalculationError(ERROR_DIVISION_BY_ZERO, 'деление на ноль')
    except OverflowError:
        raise _too_large('слишком большая степень')


def _eval_binop(node: ast.BinOp, evaluate) -> Any:
    left = evaluate(node.left)
    right = evaluate(node.right)
    op = node.op
    if isinstance(op, ast.Pow):
        return _eval_power(left, right)
    if isinstance(op, (ast.Div, ast.FloorDiv, ast.Mod)):
        if right == 0:
            raise _CalculationError(ERROR_DIVISION_BY_ZERO, 'деление на ноль')
    try:
        if isinstance(op, ast.Add):
            result = left + right
        elif isinstance(op, ast.Sub):
            result = left - right
        elif isinstance(op, ast.Mult):
            result = left * right
        elif isinstance(op, ast.Div):
            result = left / right
        elif isinstance(op, ast.FloorDiv):
            result = left // right
        elif isinstance(op, ast.Mod):
            result = left % right
        else:
            raise _invalid(
                f'недопустимая операция: {type(op).__name__}',
            )
    except (ZeroDivisionError,):
        raise _CalculationError(ERROR_DIVISION_BY_ZERO, 'деление на ноль')
    except OverflowError:
        raise _too_large()
    return _check_result(result)


def _eval_call(node: ast.Call, evaluate) -> Any:
    if not isinstance(node.func, ast.Name) or node.func.id not in ALLOWED_FUNCTIONS:
        name = node.func.id if isinstance(node.func, ast.Name) else '?'
        raise _invalid(f'недопустимая функция: {name}')
    if node.keywords:
        raise _invalid('именованные аргументы функций запрещены')
    args = []
    for argument in node.args:
        if isinstance(argument, ast.Starred):
            raise _invalid('распаковка аргументов запрещена')
        args.append(evaluate(argument))
    func = ALLOWED_FUNCTIONS[node.func.id]
    try:
        result = func(*args)
    except ZeroDivisionError:
        raise _CalculationError(ERROR_DIVISION_BY_ZERO, 'деление на ноль')
    except ValueError:
        raise _CalculationError(
            ERROR_CALCULATION,
            f'математическая ошибка в функции {node.func.id}()',
        )
    except OverflowError:
        raise _too_large(f'переполнение в функции {node.func.id}()')
    except TypeError:
        raise _invalid(f'неверное число аргументов для {node.func.id}()')
    return _check_result(result)


def _evaluate_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _evaluate_node(node.body)
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _invalid(
                'допускаются только числовые константы (строки и bool '
                'запрещены)',
            )
        return _check_result(value)
    if isinstance(node, ast.UnaryOp):
        operand = _evaluate_node(node.operand)
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise _invalid(f'недопустимая унарная операция: {type(node.op).__name__}')
    if isinstance(node, ast.BinOp):
        return _eval_binop(node, _evaluate_node)
    if isinstance(node, ast.Name):
        if node.id in ALLOWED_CONSTANTS:
            return ALLOWED_CONSTANTS[node.id]
        raise _invalid(f'неизвестное имя: {node.id}')
    if isinstance(node, ast.Call):
        return _eval_call(node, _evaluate_node)
    raise _invalid(
        f'недопустимая конструкция выражения: {type(node).__name__}',
    )


def evaluate_expression(expression: str) -> Any:
    """Посчитать арифметическое выражение; поднимает ``_CalculationError``.

    Чистая функция без БД/сети; ``ValueError``-наследников наружу не
    отдаёт (кроме программных ошибок схемы).
    """
    text = str(expression or '').strip()
    if not text:
        raise _invalid('пустое выражение')
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise _invalid(
            f'выражение длиннее {MAX_EXPRESSION_LENGTH} символов',
        )
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError:
        raise _invalid('синтаксическая ошибка в выражении')
    except (RecursionError, MemoryError):
        raise _invalid('выражение слишком сложное')
    node_count = sum(1 for _ in ast.walk(tree))
    if node_count > MAX_AST_NODES:
        raise _invalid('выражение слишком сложное')
    try:
        value = _evaluate_node(tree)
    except RecursionError:
        raise _invalid('выражение слишком глубоко вложено')
    except MemoryError:
        raise _too_large()
    return _check_result(value)


class CalculatorTool(Tool):
    """Безопасный арифметический вычислитель на ``ast``."""

    name = 'calculator'
    description = (
        'Вычисляет арифметическое выражение (числа, + - * / // % **, '
        'скобки, унарный минус, константы pi/e/tau и функции math: sqrt, '
        'sin, cos, tan, log, exp, floor, ceil и др.). Аргумент: expression.'
    )
    idempotent = True
    dangerous = False
    requires_approval = False
    timeout_ms = 5_000
    input_schema = {
        'type': 'object',
        'properties': {
            'expression': {
                'type': 'string',
                'minLength': 1,
                'maxLength': MAX_EXPRESSION_LENGTH,
            },
        },
        'required': ['expression'],
        'additionalProperties': False,
    }

    def call(
        self,
        arguments: dict[str, Any],
        *,
        timeout_ms: int | None = None,
    ) -> ToolResult:
        started = time.monotonic()

        def _elapsed() -> int:
            return int((time.monotonic() - started) * 1000)

        try:
            args = self.validate(arguments)
        except ToolArgumentError as exc:
            return ToolResult.failure(
                ERROR_INVALID_ARGUMENTS, str(exc),
                duration_ms=_elapsed(), attempts=1,
            )
        if timeout_ms is not None:
            try:
                self.resolve_timeout_ms(timeout_ms)
            except ValueError as exc:
                return ToolResult.failure(
                    ERROR_INVALID_ARGUMENTS, str(exc),
                    duration_ms=_elapsed(), attempts=1,
                )
        expression = args['expression'].strip()
        if not expression:
            return ToolResult.failure(
                ERROR_INVALID_ARGUMENTS,
                'arguments.expression: пустое выражение',
                duration_ms=_elapsed(), attempts=1,
            )
        try:
            value = evaluate_expression(expression)
        except _CalculationError as exc:
            return ToolResult.failure(
                exc.code, exc.message, duration_ms=_elapsed(), attempts=1,
            )
        return ToolResult.success(
            {'expression': expression, 'value': value},
            duration_ms=_elapsed(), attempts=1,
        )
