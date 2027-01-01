"""Шаг 3.2: тест-страж по AST — домен ``agent_builder/domain/`` чист.

Запрещены любые импорты Django (``import django`` / ``from django...``) на
любом уровне вложенности (верх модуля, функция, try/except, класс), а также
импорты инфраструктуры приложения (``agent_builder.models``, ``.api``,
``.adapters`` и т.п.) — допустимы только stdlib и сам пакет
``agent_builder.domain``. Относительные импорты резолвятся в абсолютное имя
модуля, поэтому ``from ...models import ...`` из домена тоже ловится.

Единственное точечное исключение (решение владельца 01.01.2027, шаг 1.1
конвейера ``agent-task-conveyor``): в пакете
``agent_builder/domain/conveyor/`` разрешён импорт
``django.core.exceptions`` — домен конвейера поднимает
``django.core.exceptions.ValidationError`` как единый контракт ошибок
валидации (образец — ``waves/domain/models.py``). Остальные импорты Django
в этом пакете по-прежнему запрещены; в прочих модулях домена запрет без
исключений.

Образец — ``ai_checks/tests/test_embedding_space.py`` (разбор через ``ast``).
"""

import ast
from pathlib import Path

from django.test import SimpleTestCase

DOMAIN_DIR = Path(__file__).resolve().parent.parent / 'domain'
ALLOWED_DOMAIN = 'agent_builder.domain'
CONVEYOR_DOMAIN_MODULE = 'agent_builder.domain.conveyor'
ALLOWED_DJANGO_EXCEPTIONS = 'django.core.exceptions'
FORBIDDEN_INFRA_ROOTS = (
    'django',
    'rest_framework',
    'celery',
    'django_filters',
    'storages',
)


def _module_name(path):
    """Имя модуля для файла внутри ``agent_builder/domain``."""
    relative = path.relative_to(DOMAIN_DIR.parent.parent)
    parts = list(relative.with_suffix('').parts)
    if parts and parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def _resolve_relative(module_name, path, level, module):
    """Абсолютное имя цели относительного ``from ... import``."""
    package = module_name if path.name == '__init__.py' else module_name.rsplit('.', 1)[0]
    parts = package.split('.') if package else []
    keep = len(parts) - (level - 1)
    base = parts[:keep] if keep > 0 else []
    if module:
        base = base + module.split('.')
    return '.'.join(base)


def _is_forbidden(target, module_name=''):
    if not target:
        return False
    if (
        target == ALLOWED_DJANGO_EXCEPTIONS
        and (
            module_name == CONVEYOR_DOMAIN_MODULE
            or module_name.startswith(CONVEYOR_DOMAIN_MODULE + '.')
        )
    ):
        return False
    root = target.split('.')[0]
    if root in FORBIDDEN_INFRA_ROOTS:
        return True
    if root == 'agent_builder':
        return not (target == ALLOWED_DOMAIN or target.startswith(ALLOWED_DOMAIN + '.'))
    return False


def find_forbidden_imports(source, module_name, filename='<source>'):
    """Вернуть список нарушений ``(lineno, statement, target)`` для исходника.

    Разбирает ``source`` через ``ast`` и проверяет каждый импорт на любой
    глубине вложенности. Пустой список — домен чист.
    """
    tree = ast.parse(source, filename=filename)
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_forbidden(alias.name, module_name):
                    violations.append((node.lineno, f'import {alias.name}', alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                target = _resolve_relative(module_name, Path(filename), node.level, node.module)
            else:
                target = node.module or ''
            if _is_forbidden(target, module_name):
                names = ', '.join(alias.name for alias in node.names)
                statement = f'from {"." * node.level}{node.module or ""} import {names}'
                violations.append((node.lineno, statement, target))
    return violations


class DomainBoundaryGuardTests(SimpleTestCase):
    """Реальный пакет ``agent_builder/domain`` не содержит запрещённых импортов."""

    def test_domain_package_has_python_modules(self):
        files = sorted(DOMAIN_DIR.rglob('*.py'))
        names = {path.name for path in files}
        self.assertGreaterEqual(len(files), 2)
        self.assertIn('graph_schema.py', names)

    def test_domain_has_no_django_or_infrastructure_imports(self):
        violations = []
        for path in sorted(DOMAIN_DIR.rglob('*.py')):
            source = path.read_text(encoding='utf-8')
            module_name = _module_name(path)
            for lineno, statement, target in find_forbidden_imports(
                source, module_name, filename=str(path),
            ):
                violations.append(f'{path.relative_to(DOMAIN_DIR)}:{lineno}: {statement} -> {target}')
        self.assertEqual(violations, [], 'Запрещённые импорты в домене:\n' + '\n'.join(violations))

    def test_domain_does_not_reference_django_conf(self):
        for path in sorted(DOMAIN_DIR.rglob('*.py')):
            source = path.read_text(encoding='utf-8')
            self.assertNotIn('django.conf', source, path.name)


class DomainBoundaryGuardSelfTests(SimpleTestCase):
    """Само-проверка: тот же анализатор ловит запрещённые импорты в строках."""

    def _violations(self, source, module_name='agent_builder.domain.sample'):
        return find_forbidden_imports(source, module_name, filename='/x/agent_builder/domain/sample.py')

    def test_catches_plain_import_django(self):
        result = self._violations('import django\n')
        self.assertEqual([item[2] for item in result], ['django'])
        self.assertEqual(result[0][0], 1)

    def test_catches_from_django_import(self):
        result = self._violations('from django.db import models\n')
        self.assertEqual([item[2] for item in result], ['django.db'])

    def test_catches_nested_imports(self):
        source = (
            'def loader():\n'
            '    import django\n'
            '\n'
            'class Service:\n'
            '    def run(self):\n'
            '        from django.utils import timezone\n'
        )
        result = self._violations(source)
        self.assertEqual([item[2] for item in result], ['django', 'django.utils'])
        self.assertEqual([item[0] for item in result], [2, 6])

    def test_catches_import_inside_try_except(self):
        source = 'try:\n    from django.db import connection\nexcept ImportError:\n    connection = None\n'
        self.assertEqual(len(self._violations(source)), 1)

    def test_catches_agent_builder_infrastructure(self):
        self.assertEqual(
            [item[2] for item in self._violations('from agent_builder.models import AgentGraph\n')],
            ['agent_builder.models'],
        )
        self.assertEqual(
            [item[2] for item in self._violations('import agent_builder.api.serializers\n')],
            ['agent_builder.api.serializers'],
        )

    def test_catches_relative_import_escaping_domain(self):
        nested = 'agent_builder.domain.validation.rules'
        result = self._violations('from ...models import AgentGraph\n', nested)
        self.assertEqual([item[2] for item in result], ['agent_builder.models'])
        result = self._violations('from ..api import views\n')
        self.assertEqual([item[2] for item in result], ['agent_builder.api'])
        result = self._violations('from .. import models\n')
        self.assertEqual(len(result), 1)

    def test_allows_stdlib_and_own_domain_imports(self):
        source = (
            'import json\n'
            'from dataclasses import dataclass\n'
            'from .graph_schema import NODE_TYPES\n'
            'from agent_builder.domain.validation import validate_graph\n'
            'from agent_builder.domain import graph_schema\n'
        )
        self.assertEqual(self._violations(source), [])
        nested = self._violations(
            'from ..graph_schema import GraphSchemaError\n',
            'agent_builder.domain.validation.rules',
        )
        self.assertEqual(nested, [])

    def test_allows_django_exceptions_only_in_conveyor_domain(self):
        source = 'from django.core.exceptions import ValidationError\n'
        self.assertEqual(
            self._violations(source, 'agent_builder.domain.conveyor.states'), [],
        )
        self.assertEqual(
            self._violations(source, 'agent_builder.domain.conveyor'), [],
        )
        for module_name in (
            'agent_builder.domain.runtime.statuses',
            'agent_builder.domain.sample',
            'agent_builder.domain.conveyor_other.states',
        ):
            self.assertEqual(
                [item[2] for item in self._violations(source, module_name)],
                ['django.core.exceptions'],
            )

    def test_conveyor_domain_other_django_imports_still_forbidden(self):
        source = 'from django.db import models\n'
        self.assertEqual(
            [item[2] for item in self._violations(source, 'agent_builder.domain.conveyor.states')],
            ['django.db'],
        )
        source = 'import django\n'
        self.assertEqual(
            [item[2] for item in self._violations(source, 'agent_builder.domain.conveyor.states')],
            ['django'],
        )

    def test_self_check_would_fail_if_guard_were_broken(self):
        """Регрессия: анализатор действительно сообщает о ``import django``."""
        self.assertTrue(self._violations('import django'))
