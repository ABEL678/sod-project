"""S-13: формальный барьер И1 и чистота домена — архитектурный линтер-тест.

AST-сканер исходников ``institute/`` (без тестов и миграций):
- агентские сервисы института не вызывают ``update_issue_status()`` /
  ``update_issue_answer()`` и не пишут в ``Issue``/``Document``/
  ``DocumentVersion`` (ни через ORM, ни присваиванием статуса, ни save/delete);
- неизвестные агентские действия запрещены валидатором (И1, см. test_invariants);
- текст документов не исполняется: нет eval/exec/compile/os.system/subprocess;
- чистый домен (``institute/domain/citation.py``, ``findings.py``,
  ``invariants.py``) не импортирует Django и ORM.

S-17/S-19: добавлены маршруты/панель находок (``institute/views.py``,
``institute/urls.py``) и слой доступа ``institute/domain/access.py``. Слою
доступа разрешено импортировать предикаты ядра (``storage.domain.services``/
``issues``) — по S-19 роли и Company не копируются, а берутся из ядра.
Запрет на запись в ``Issue``/``Document`` и исполнение данных остаётся для
всех модулей института, включая ``access.py``.

Старый код (storage/issues/ai_checks) не меняется — барьер относится к новым
модулям института.
"""

from __future__ import annotations

import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

SKIP_PARTS = {'tests', 'migrations', '__pycache__'}

#: Вызовы, запрещённые в коде института (И1 и «данные не исполняются»).
BANNED_CALL_NAMES = frozenset({
    'update_issue_status', 'update_issue_answer', 'update_document_status',
    'set_verdict', 'eval', 'exec', 'compile', '__import__',
})
BANNED_ATTRIBUTE_CALLS = frozenset({
    'os.system', 'os.popen', 'subprocess.run', 'subprocess.Popen',
    'subprocess.call', 'subprocess.check_call', 'subprocess.check_output',
})
#: ORM-модели, к которым агенту института запрещён прямой доступ.
BANNED_ORM_OBJECTS = frozenset({'Issue', 'Document', 'DocumentVersion', 'IssueClosureLog'})
#: Имена переменных-ссылок на проектные данные: присваивание/мутация запрещены.
BANNED_MUTATION_BASES = frozenset({
    'issue', 'issues', 'document', 'documents', 'version', 'document_version', 'doc',
})
BANNED_MUTATING_METHODS = frozenset({
    'save', 'delete', 'update', 'bulk_create', 'bulk_update',
    'update_or_create', 'get_or_create',
})
BANNED_MODULES = frozenset({'subprocess'})
#: Корни модулей проектных данных: их импорт в institute запрещён как класс.
BANNED_IMPORT_ROOTS = frozenset({'issues', 'storage'})
#: Последние сегменты переменных-ссылок на проектные данные (включая
#: отношения вида ``task.issue``/``task.document``).
BANNED_MUTATION_LEAVES = frozenset({
    'issue', 'issues', 'document', 'documents', 'document_version', 'doc',
})
GETATTR_FUNCS = frozenset({'getattr', 'setattr', 'delattr'})

PURE_DOMAIN_FILES = (
    'institute/domain/__init__.py',
    'institute/domain/citation.py',
    'institute/domain/findings.py',
    'institute/domain/invariants.py',
    'institute/domain/invariant_config.py',
    'institute/domain/violations.py',
    # S-33: чистая политика маршрутизации LLM (без Django/ORM на верхнем уровне).
    'institute/domain/llm_routing.py',
)

#: Единственный модуль института, которому по S-19 разрешены импорты ядра
#: (предикаты ролей/Company/матрицы замечаний). Всё остальное — по-прежнему
#: без прямых импортов ``storage``/``issues``.
ACCESS_LAYER_FILES = frozenset({'institute/domain/access.py'})


def _is_project_data_base(name: str) -> bool:
    """Имя/цепочка ссылается на проектные данные (Issue/Document) или их части."""
    if not name:
        return False
    if name in BANNED_MUTATION_BASES:
        return True
    return name.rsplit('.', 1)[-1] in BANNED_MUTATION_LEAVES


def scan_source(source: str, rel: str, *, allow_core_imports: bool = False) -> list[str]:
    """Вернуть список нарушений барьера И1 для исходника ``source``.

    Сканер строит таблицу связывания имён (``import ... as``,
    ``from ... import ... as``, локальные алиасы-присваивания) и разворачивает
    цепочки атрибутов/вызовов, поэтому обход через ``as``-алиасы, модульные
    алиасы, ``getattr``/``setattr``, ``apps.get_model`` и
    ``importlib.import_module`` детектируется. Чтение через разрешённые
    отношения (``task.issue.status``) и ORM института не блокируется.
    """
    tree = ast.parse(source)
    violations: list[str] = []
    scopes: list[dict[str, str]] = [{}]

    def add(message: str) -> None:
        violations.append(f'{rel}:{message}')

    def lookup(name: str) -> str:
        for scope in reversed(scopes):
            if name in scope:
                return scope[name]
        return name

    def resolve(node) -> str:
        if isinstance(node, ast.Name):
            return lookup(node.id)
        if isinstance(node, ast.Attribute):
            base = resolve(node.value)
            return f'{base}.{node.attr}' if base else ''
        if isinstance(node, ast.Call):
            base = resolve(node.func)
            return f'{base}()' if base else ''
        return ''

    def tail(name: str) -> str:
        return name.rsplit('.', 1)[-1] if name else ''

    def visit_import(node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split('.')[0]
            bound = alias.asname or root
            scopes[-1][bound] = alias.name if alias.asname else root
            if root in BANNED_MODULES:
                add(f'{node.lineno}: импорт {alias.name}')
            if root in BANNED_IMPORT_ROOTS and not allow_core_imports:
                add(f'{node.lineno}: импорт модуля проектных данных {alias.name}')

    def visit_import_from(node: ast.ImportFrom) -> None:
        module = node.module or ''
        root = module.split('.')[0]
        if root in BANNED_MODULES:
            add(f'{node.lineno}: импорт из {module}')
        if root in BANNED_IMPORT_ROOTS and not allow_core_imports:
            add(f'{node.lineno}: импорт из модуля проектных данных {module}')
        for alias in node.names:
            if alias.name == '*':
                continue
            full = f'{module}.{alias.name}' if module and not node.level else alias.name
            bound = alias.asname or alias.name
            scopes[-1][bound] = full

    def visit_call(node: ast.Call) -> None:
        name = resolve(node.func)
        leaf = tail(name)
        base = name.rsplit('.', 1)[0] if '.' in name else ''
        is_bare = isinstance(node.func, ast.Name)
        if leaf in BANNED_CALL_NAMES and leaf not in (
            'eval', 'exec', 'compile', '__import__',
        ):
            add(f'{node.lineno}: запрещённый вызов {name or leaf}()')
        elif leaf in ('eval', 'exec', 'compile', '__import__') and (
            base in ('', 'builtins') or (is_bare and name == leaf)
        ):
            add(f'{node.lineno}: запрещённый вызов {name or leaf}()')
        if name in BANNED_ATTRIBUTE_CALLS:
            add(f'{node.lineno}: запрещённый вызов {name}()')
        if leaf == 'import_module' and base in ('importlib', ''):
            add(f'{node.lineno}: динамический импорт {name}()')
        if leaf == 'get_model':
            # apps.get_model('issues', 'Issue') и прочие динамические резолвы.
            add(f'{node.lineno}: динамический доступ к модели {name or leaf}()')
        if leaf in GETATTR_FUNCS and base in ('', 'builtins'):
            target = node.args[0] if node.args else None
            attr_node = node.args[1] if len(node.args) > 1 else None
            target_name = resolve(target) if target is not None else ''
            attr = (
                attr_node.value
                if isinstance(attr_node, ast.Constant) and isinstance(attr_node.value, str)
                else None
            )
            suspicious = False
            if target_name:
                if tail(target_name) in BANNED_ORM_OBJECTS:
                    suspicious = True
                if target_name.split('.')[0] in BANNED_IMPORT_ROOTS and isinstance(
                    target, (ast.Name, ast.Attribute),
                ):
                    suspicious = True
                if _is_project_data_base(target_name) and (
                    attr is None
                    or attr in BANNED_MUTATING_METHODS
                    or attr == 'objects'
                ):
                    suspicious = True
                if leaf in ('setattr', 'delattr') and _is_project_data_base(target_name):
                    suspicious = True
                if '.objects' in target_name and (
                    attr is None or attr in BANNED_MUTATING_METHODS
                ):
                    suspicious = True
            elif leaf == 'getattr':
                suspicious = True
            if suspicious:
                add(f'{node.lineno}: динамический доступ/мутация {name or leaf}(...)')
        if isinstance(node.func, ast.Attribute) and node.func.attr in BANNED_MUTATING_METHODS:
            mbase = resolve(node.func.value)
            if _is_project_data_base(mbase):
                add(
                    f'{node.lineno}: мутация проектных данных '
                    f'{mbase}.{node.func.attr}()'
                )

    def walk(node) -> None:
        if isinstance(node, ast.Import):
            visit_import(node)
            return
        if isinstance(node, ast.ImportFrom):
            visit_import_from(node)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for sub in getattr(node, 'decorator_list', []):
                walk(sub)
            if isinstance(node, ast.ClassDef):
                for sub in node.bases:
                    walk(sub)
            args = getattr(node, 'args', None)
            if args is not None:
                for default in list(args.defaults) + [
                    d for d in args.kw_defaults if d is not None
                ]:
                    walk(default)
            scopes.append({})
            for stmt in node.body:
                walk(stmt)
            scopes.pop()
            return
        if isinstance(node, ast.Call):
            visit_call(node)
        elif isinstance(node, ast.Attribute):
            if node.attr == 'objects':
                base = resolve(node.value)
                if tail(base) in BANNED_ORM_OBJECTS:
                    add(f'{node.lineno}: прямой ORM-доступ {base}.objects')
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Attribute):
                    base = resolve(target.value)
                    if _is_project_data_base(base):
                        add(f'{node.lineno}: присваивание {base}.{target.attr}')
            value = getattr(node, 'value', None)
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(value, (ast.Name, ast.Attribute))
            ):
                resolved = resolve(value)
                if resolved:
                    scopes[-1][node.targets[0].id] = resolved
        for child in ast.iter_child_nodes(node):
            walk(child)

    walk(tree)
    return violations


def scan_imports(source: str, rel: str) -> list[str]:
    """Импорты Django/ORM в файле чистого домена."""
    tree = ast.parse(source)
    violations: list[str] = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or '']
        for name in names:
            if name == 'django' or name.startswith('django.'):
                violations.append(f'{rel}:{node.lineno}: импорт {name}')
            if name.startswith(('institute.domain.models', 'institute.domain.services')):
                violations.append(f'{rel}:{node.lineno}: импорт ORM/сервисов {name}')
    return violations


def _institute_files():
    base = Path(settings.BASE_DIR)
    root = base / 'institute'
    for path in sorted(root.rglob('*.py')):
        rel_parts = set(path.relative_to(root).parts[:-1])
        if rel_parts & SKIP_PARTS:
            continue
        yield path, path.relative_to(base).as_posix()


class InvariantI1ArchitectureTests(SimpleTestCase):
    def test_agent_services_do_not_write_issue_or_document(self):
        violations: list[str] = []
        scanned = 0
        for path, rel in _institute_files():
            scanned += 1
            violations.extend(scan_source(
                path.read_text(encoding='utf-8'), rel,
                allow_core_imports=rel in ACCESS_LAYER_FILES,
            ))
        self.assertGreater(scanned, 0, 'сканер не нашёл исходников institute')
        self.assertEqual(
            violations, [],
            'Агентские модули института пишут в Issue/Document или исполняют '
            'данные (нарушение И1):\n' + '\n'.join(violations),
        )

    def test_scanner_detects_forbidden_issue_writes(self):
        source = '\n'.join([
            'def bad(issue, document, user):',
            "    update_issue_status(user, issue, 'CLOSED')",
            "    Issue.objects.filter(pk=issue.pk).update(status='CLOSED')",
            "    issue.status = 'CLOSED'",
            '    issue.save()',
            "    document.status = 'DONE'",
            '    document.delete()',
            "    eval('1 + 1')",
            "    os.system('echo hi')",
        ])
        found = scan_source(source, 'institute/domain/synthetic.py')
        joined = '\n'.join(found)
        self.assertIn('update_issue_status', joined)
        self.assertIn('Issue.objects', joined)
        self.assertIn('issue.status', joined)
        self.assertIn('issue.save()', joined)
        self.assertIn('document.status', joined)
        self.assertIn('document.delete()', joined)
        self.assertIn('eval()', joined)
        self.assertIn('os.system', joined)

    def test_scanner_does_not_flag_registry_mutations(self):
        source = '\n'.join([
            'def ok(skill, position, grant):',
            '    skill.status = "retired"',
            '    skill.save()',
            '    position.primary_model = "model-2"',
            '    position.save()',
            '    grant.status = "revoked"',
            '    grant.save()',
            '    return position.primary_model',
        ])
        self.assertEqual(scan_source(source, 'institute/domain/synthetic.py'), [])

    def test_scanner_flags_subprocess_import(self):
        source = 'import subprocess\nsubprocess.run(["cmd"])\n'
        found = scan_source(source, 'institute/domain/synthetic.py')
        self.assertTrue(any('subprocess' in item for item in found), found)

    def test_scanner_detects_import_alias_of_issue_service(self):
        source = '\n'.join([
            'from issues.domain.services import update_issue_status as u',
            'def f(issue):',
            "    u(None, issue, 'CLOSED')",
        ])
        found = scan_source(source, 'institute/domain/synthetic.py')
        joined = '\n'.join(found)
        self.assertIn('update_issue_status', joined)
        self.assertIn('импорт', joined)

    def test_scanner_detects_module_alias_orm_writes(self):
        source = '\n'.join([
            'import issues.models as m',
            'def f(issue):',
            "    m.Issue.objects.filter(pk=issue.pk).update(status='CLOSED')",
            "    m.Issue.objects.create(description='x')",
            '    m.Issue.objects.filter(pk=issue.pk).delete()',
            '    return m.Issue.objects.none()',
        ])
        found = scan_source(source, 'institute/domain/synthetic.py')
        joined = '\n'.join(found)
        self.assertIn('issues.models.Issue.objects', joined)
        self.assertIn('импорт', joined)

    def test_scanner_detects_from_import_alias_and_chain(self):
        source = '\n'.join([
            'from storage.domain.models import Document as D',
            'from issues.domain import services as s',
            'def f(document):',
            "    D.objects.filter(pk=document.pk).update(status='DONE')",
            "    s.update_issue_status(None, document, 'CLOSED')",
        ])
        found = scan_source(source, 'institute/domain/synthetic.py')
        joined = '\n'.join(found)
        self.assertIn('storage.domain.models.Document.objects', joined)
        self.assertIn('issues.domain.services.update_issue_status', joined)

    def test_scanner_detects_local_alias_assignment(self):
        source = '\n'.join([
            'from issues.models import Issue as I',
            'def f(issue):',
            '    alias = I',
            "    alias.objects.filter(pk=issue.pk).update(status='CLOSED')",
        ])
        found = scan_source(source, 'institute/domain/synthetic.py')
        self.assertTrue(any('objects' in item for item in found), found)

    def test_scanner_detects_dynamic_getattr_get_model_importlib(self):
        source = '\n'.join([
            'from django.apps import apps',
            'import importlib',
            'def f(issue):',
            "    getattr(Issue, 'objects').filter(pk=1).update(status='CLOSED')",
            "    getattr(issue, 'save')()",
            "    setattr(issue, 'status', 'CLOSED')",
            "    apps.get_model('issues', 'Issue')",
            "    importlib.import_module('issues.domain.services')",
        ])
        found = scan_source(source, 'institute/domain/synthetic.py')
        joined = '\n'.join(found)
        self.assertIn('getattr', joined)
        self.assertIn('setattr', joined)
        self.assertIn('get_model', joined)
        self.assertIn('import_module', joined)

    def test_scanner_detects_aliased_os_system(self):
        for source in (
            "import os as o\no.system('echo hi')\n",
            "from os import system as run\nrun('echo hi')\n",
            "from subprocess import run as r\nr(['cmd'])\n",
        ):
            with self.subTest(source=source):
                found = scan_source(source, 'institute/domain/synthetic.py')
                self.assertTrue(found, source)

    def test_scanner_allows_read_only_queries_and_institute_orm(self):
        source = '\n'.join([
            'from institute.domain.models import ReviewTask as RT, SkillGrant as G',
            'def ok(task, skill):',
            "    tasks = RT.objects.filter(status='running').values_list('issue_id', flat=True)",
            "    grants = G.objects.filter(skill=skill, status='active')",
            "    issue_status = task.issue.status",
            "    rows = RT.objects.filter(pk=task.pk).count()",
            '    return tasks, grants, issue_status, rows',
        ])
        self.assertEqual(scan_source(source, 'institute/domain/synthetic.py'), [])

    def test_no_direct_issue_module_orm_in_institute(self):
        # Ни один модуль института не импортирует issues.*/storage.* (ни
        # буквально, ни через алиас): только строковые FK и чтение через связи.
        # Исключение по S-19 — слой доступа institute/domain/access.py: ему
        # разрешено использовать предикаты ядра (роли/Company/матрица
        # замечаний), а не копировать их.
        for path, rel in _institute_files():
            if rel in ACCESS_LAYER_FILES:
                continue
            text = path.read_text(encoding='utf-8')
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(
                            alias.name.split('.')[0], BANNED_IMPORT_ROOTS,
                            f'{rel}:{node.lineno}: {alias.name}',
                        )
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn(
                        (node.module or '').split('.')[0], BANNED_IMPORT_ROOTS,
                        f'{rel}:{node.lineno}: {node.module}',
                    )


class PureDomainArchitectureTests(SimpleTestCase):
    def test_pure_domain_has_no_django_or_orm_imports(self):
        base = Path(settings.BASE_DIR)
        violations: list[str] = []
        for rel in PURE_DOMAIN_FILES:
            path = base / rel
            self.assertTrue(path.exists(), rel)
            violations.extend(scan_imports(path.read_text(encoding='utf-8'), rel))
        self.assertEqual(violations, [], 'Чистый домен зависит от Django/ORM: ' + '; '.join(violations))

    def test_pure_domain_scanner_detects_django_import(self):
        source = 'from django.db import models\nfrom institute.domain.models import Skill\n'
        found = scan_imports(source, 'institute/domain/synthetic.py')
        self.assertEqual(len(found), 2, found)

    def test_institute_s17_views_and_urls_exist_and_are_gated(self):
        # S-17/S-20: маршруты панели появились; каждая вьюха проходит гейт
        # AI_CHECKS_ENABLED через _ensure_enabled (флаг ИИ-контура).
        base = Path(settings.BASE_DIR) / 'institute'
        views_path = base / 'views.py'
        urls_path = base / 'urls.py'
        self.assertTrue(views_path.exists())
        self.assertTrue(urls_path.exists())
        views_text = views_path.read_text(encoding='utf-8')
        self.assertIn('def _ensure_enabled', views_text)
        self.assertIn('AI_CHECKS_ENABLED', views_text)
        urls_text = urls_path.read_text(encoding='utf-8')
        self.assertIn("app_name = 'institute'", urls_text)
