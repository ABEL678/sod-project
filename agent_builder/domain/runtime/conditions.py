"""Безопасный вычислитель условий ``router`` (шаг 5.3, design.md §7).

Чистый модуль (только stdlib), без ``eval``/``exec``/``compile``: выражение
разбирается через :mod:`ast` и вычисляется обходом белого списка узлов.

Синтаксис (подмножество Python, близкое к выражениям JSON Logic):

* литералы: числа, строки, ``true``/``false``/``null`` (а также
  ``True``/``False``/``None``);
* имена — переменные ``state.vars`` (``score``); ``vars`` — тот же словарь
  целиком, ``state.vars.score`` — обращение к нему; отсутствующее имя даёт
  ``None``;
* сравнения ``== != < <= > >= in not in is is not``;
* логика ``and`` / ``or`` / ``not`` (с коротким замыканием);
* арифметика ``+ - * / // % **`` и унарные ``+ -``; степень ограничена
  показателем |exp| <= 1000;
* индексация ``a['key']`` / ``a[0]`` и атрибуты словаря ``a.key``;
* вызовы белого списка функций: ``len, abs, min, max, int, float, str, bool``
  и методов строк ``lower, upper, strip, startswith, endswith``;
* кортежи/списки/словари-литералы.

Слово ``default`` (регистр не важен) и пустое условие трактуются ребром
``router`` как «всегда истинно» (ребро по умолчанию); проверяется в порядке
объявления рёбер. Любая конструкция вне белого списка или ошибка вычисления
поднимает :class:`ConditionError` — рантайм завершает запуск кодом
``invalid_condition``.
"""

from __future__ import annotations

import ast
import operator

__all__ = [
    'ConditionError',
    'MAX_EXPONENT',
    'DEFAULT_CONDITION',
    'is_default_condition',
    'evaluate_condition',
]

MAX_EXPONENT = 1000
DEFAULT_CONDITION = 'default'

_TRUE_NAMES = {'true': True, 'True': True}
_FALSE_NAMES = {'false': False, 'False': False}
_NULL_NAMES = {'null': None, 'None': None}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}
_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda left, right: left in right,
    ast.NotIn: lambda left, right: left not in right,
    ast.Is: operator.is_,
    ast.IsNot: operator.is_not,
}
_FUNCTIONS = {
    'len': len,
    'abs': abs,
    'min': min,
    'max': max,
    'int': int,
    'float': float,
    'str': str,
    'bool': bool,
}
_STR_METHODS = {'lower', 'upper', 'strip', 'startswith', 'endswith'}
_MAX_AST_NODES = 200


class ConditionError(ValueError):
    """Некорректное или запрещённое выражение условия."""


def is_default_condition(condition):
    """Является ли условие ребром по умолчанию (``default`` / пусто)."""
    if condition is None:
        return True
    if not isinstance(condition, str):
        raise ConditionError(
            f'Условие ребра должно быть строкой, получено {type(condition).__name__}.',
        )
    text = condition.strip()
    return not text or text.lower() == DEFAULT_CONDITION


def _check_nodes(tree):
    count = 0
    for node in ast.walk(tree):
        count += 1
        if count > _MAX_AST_NODES:
            raise ConditionError(
                f'Условие слишком сложное (более {_MAX_AST_NODES} узлов AST).',
            )


class _Evaluator:
    def __init__(self, variables):
        if variables is None:
            variables = {}
        if not isinstance(variables, dict):
            raise ConditionError('state.vars должен быть словарём.')
        self.variables = variables

    def eval(self, node):
        if isinstance(node, ast.Expression):
            return self.eval(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self._name(node.id)
        if isinstance(node, ast.BoolOp):
            return self._boolop(node)
        if isinstance(node, ast.UnaryOp):
            return self._unary(node)
        if isinstance(node, ast.BinOp):
            return self._binop(node)
        if isinstance(node, ast.Compare):
            return self._compare(node)
        if isinstance(node, ast.Attribute):
            return self._attribute(self.eval(node.value), node.attr)
        if isinstance(node, ast.Subscript):
            return self._subscript(self.eval(node.value), self.eval(node.slice))
        if isinstance(node, (ast.List, ast.Tuple)):
            items = [self.eval(item) for item in node.elts]
            return tuple(items) if isinstance(node, ast.Tuple) else items
        if isinstance(node, ast.Dict):
            if any(key is None for key in node.keys):
                raise ConditionError('Распаковка ** в словаре не поддерживается.')
            return {self.eval(k): self.eval(v) for k, v in zip(node.keys, node.values)}
        if isinstance(node, ast.Call):
            return self._call(node)
        raise ConditionError(
            f'Конструкция {type(node).__name__} не разрешена в условии.',
        )

    def _name(self, name):
        if name in _TRUE_NAMES:
            return True
        if name in _FALSE_NAMES:
            return False
        if name in _NULL_NAMES:
            return None
        if name == 'vars':
            return self.variables
        if name == 'state':
            return {'vars': self.variables}
        return self.variables.get(name)

    def _boolop(self, node):
        if isinstance(node.op, ast.And):
            result = True
            for value in node.values:
                result = self.eval(value)
                if not result:
                    return result
            return result
        result = False
        for value in node.values:
            result = self.eval(value)
            if result:
                return result
        return result

    def _unary(self, node):
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise ConditionError(
                f'Унарный оператор {type(node.op).__name__} не разрешён.',
            )
        return op(self.eval(node.operand))

    def _binop(self, node):
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise ConditionError(
                f'Оператор {type(node.op).__name__} не разрешён.',
            )
        left = self.eval(node.left)
        right = self.eval(node.right)
        if isinstance(node.op, ast.Pow):
            if isinstance(right, (int, float)) and abs(right) > MAX_EXPONENT:
                raise ConditionError(
                    f'Показатель степени превышает предел {MAX_EXPONENT}.',
                )
        try:
            return op(left, right)
        except ConditionError:
            raise
        except Exception as exc:  # ZeroDivisionError, TypeError и т.п.
            raise ConditionError(f'Ошибка вычисления выражения: {exc}') from exc

    def _compare(self, node):
        left = self.eval(node.left)
        for op_node, comparator in zip(node.ops, node.comparators):
            op = _CMP_OPS.get(type(op_node))
            if op is None:
                raise ConditionError(
                    f'Сравнение {type(op_node).__name__} не разрешено.',
                )
            right = self.eval(comparator)
            try:
                matched = op(left, right)
            except Exception as exc:
                raise ConditionError(f'Ошибка сравнения: {exc}') from exc
            if not matched:
                return False
            left = right
        return True

    def _attribute(self, obj, name):
        if name.startswith('_'):
            raise ConditionError(
                f'Доступ к служебному атрибуту {name!r} запрещён.',
            )
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
            raise ConditionError(f'Ключ {name!r} отсутствует в объекте условия.')
        if isinstance(obj, str) and name in _STR_METHODS:
            return getattr(obj, name)
        raise ConditionError(f'Атрибут {name!r} не разрешён в условии.')

    def _subscript(self, obj, key):
        try:
            return obj[key]
        except ConditionError:
            raise
        except Exception as exc:
            raise ConditionError(f'Ошибка индексации: {exc}') from exc

    def _call(self, node):
        if node.keywords:
            raise ConditionError('Именованные аргументы в условии не поддерживаются.')
        args = [self.eval(arg) for arg in node.args]
        if isinstance(node.func, ast.Name):
            name = node.func.id
            func = _FUNCTIONS.get(name)
            if func is None:
                raise ConditionError(f'Функция {name!r} не разрешена в условии.')
        elif isinstance(node.func, ast.Attribute):
            if node.func.attr.startswith('_'):
                raise ConditionError('Вызов служебного метода запрещён.')
            obj = self.eval(node.func.value)
            if not isinstance(obj, str) or node.func.attr not in _STR_METHODS:
                raise ConditionError(
                    f'Метод {node.func.attr!r} не разрешён в условии.',
                )
            func = getattr(obj, node.func.attr)
        else:
            raise ConditionError('Вызов допустим только для функций белого списка.')
        try:
            return func(*args)
        except ConditionError:
            raise
        except Exception as exc:
            raise ConditionError(f'Ошибка вызова функции: {exc}') from exc


def evaluate_condition(expression, variables):
    """Вычислить условие перехода и вернуть ``bool``.

    Args:
        expression: строка условия; ``default``/пустая строка → ``True``.
        variables: словарь ``state.vars`` (может быть пустым).

    Raises:
        ConditionError: синтаксическая ошибка, запрещённая конструкция
            или ошибка вычисления.
    """
    if is_default_condition(expression):
        return True
    text = expression.strip()
    try:
        tree = ast.parse(text, mode='eval')
    except SyntaxError as exc:
        raise ConditionError(f'Синтаксическая ошибка условия: {exc.msg}') from exc
    _check_nodes(tree)
    return bool(_Evaluator(variables).eval(tree))
