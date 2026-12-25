"""Тест-страж волны 6 (шаг 5.12): лимит 800 строк и тонкие tasks.py/API-вьюхи.

* .py-файлы agent_builder (кроме migrations/ и tests/) — не длиннее 800 строк;
* задачи Celery (tasks.py) импортируют только celery и agent_builder.services,
  не содержат доменной логики/LLM/инструментов/транзакций;
* API-вьюхи (api/*.py) не импортируют адаптеры LLM/инструментов и
  services.execution, не вызывают execute_run и .delay() — только сервисы.
"""

from __future__ import annotations

import ast
from pathlib import Path

import agent_builder
from django.test import SimpleTestCase

APP_DIR = Path(agent_builder.__file__).resolve().parent
EXCLUDED_PARTS = {'migrations', 'tests'}


def python_files():
    for path in sorted(APP_DIR.rglob('*.py')):
        relative = path.relative_to(APP_DIR)
        if EXCLUDED_PARTS & set(relative.parts):
            continue
        yield path, relative


def parse(path):
    return ast.parse(path.read_text(encoding='utf-8'), filename=str(path))


def imported_modules(tree):
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
    return modules


def delay_calls(tree):
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'delay'
    ]


class FileSizeGuardTests(SimpleTestCase):
    def test_python_files_not_over_800_lines(self):
        offenders = []
        for path, relative in python_files():
            lines = len(path.read_text(encoding='utf-8').splitlines())
            if lines > 800:
                offenders.append(f'{relative}: {lines}')
        self.assertEqual(
            offenders, [], 'Файлы длиннее 800 строк: ' + ', '.join(offenders),
        )

    def test_guard_sees_agent_builder_modules(self):
        relatives = {relative.as_posix() for _path, relative in python_files()}
        self.assertIn('services/execution.py', relatives)
        self.assertIn('models.py', relatives)
        self.assertNotIn('tests/test_api_structure.py', relatives)


class ThinTasksTests(SimpleTestCase):
    def test_tasks_import_only_celery_and_services(self):
        tree = parse(APP_DIR / 'tasks.py')
        self.assertEqual(set(imported_modules(tree)), {'celery', 'agent_builder.services'})

    def test_tasks_have_no_business_logic_calls(self):
        tree = parse(APP_DIR / 'tasks.py')
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    called.add(node.func.id)
                elif isinstance(node.func, ast.Attribute):
                    called.add(node.func.attr)
        forbidden = {
            'validate_graph', 'call_llm', 'build_default_tools', 'execute_run',
            'RuntimeEngine', 'delay',
        }
        self.assertEqual(called & forbidden, set())
        self.assertEqual(delay_calls(tree), [])


class ThinAPITests(SimpleTestCase):
    def test_api_modules_do_not_import_llm_or_tools(self):
        forbidden_prefixes = (
            'agent_builder.adapters', 'agent_builder.services.execution',
        )
        for path in sorted((APP_DIR / 'api').glob('*.py')):
            with self.subTest(module=path.name):
                for module in imported_modules(parse(path)):
                    for prefix in forbidden_prefixes:
                        self.assertFalse(
                            module == prefix or module.startswith(prefix + '.'),
                            f'{path.name}: импорт {module} недопустим в API',
                        )

    def test_api_modules_do_not_execute_or_schedule_runs(self):
        for path in sorted((APP_DIR / 'api').glob('*.py')):
            with self.subTest(module=path.name):
                tree = parse(path)
                self.assertEqual(
                    delay_calls(tree), [],
                    f'{path.name}: .delay() в API недопустим (планирует сервис)',
                )
                imported_names = set()
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.ImportFrom)
                        and node.module
                        and (node.module == 'agent_builder.services'
                             or node.module.startswith('agent_builder.services.'))
                    ):
                        imported_names.update(alias.name for alias in node.names)
                self.assertNotIn('execute_run', imported_names, path.name)
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                    ):
                        self.assertNotEqual(
                            node.func.id, 'execute_run',
                            f'{path.name}: execute_run в API недопустим',
                        )
