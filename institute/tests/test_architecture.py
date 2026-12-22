"""S-13: формальный барьер И1 и чистота домена — архитектурный линтер-тест.

AST-сканер исходников ``institute/`` (без тестов и миграций):
- агентские сервисы института не вызывают ``update_issue_status()`` /
  ``update_issue_answer()`` и не пишут в ``Issue``/``Document``/
  ``DocumentVersion`` (ни через ORM, ни присваиванием статуса, ни save/delete);
- неизвестные агентские действия запрещены валидатором (И1, см. test_invariants);
- текст документов не исполняется: нет eval/exec/compile/os.system/subprocess;
- чистый домен (``institute/domain/citation.py``, ``findings.py``,
  ``invariants.py``) не импортирует Django и ORM.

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

PURE_DOMAIN_FILES = (
    'institute/domain/__init__.py',
    'institute/domain/citation.py',
    'institute/domain/findings.py',
    'institute/domain/invariants.py',
    'institute/domain/invariant_config.py',
    'institute/domain/violations.py',
)


def _dotted(node) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return '.'.join(reversed(parts))
    return ''


def scan_source(source: str, rel: str) -> list[str]:
    """Вернуть список нарушений барьера И1 для исходника ``source``."""
    tree = ast.parse(source)
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            leaf = name.rsplit('.', 1)[-1] if name else (
                node.func.id if isinstance(node.func, ast.Name) else ''
            )
            is_bare = isinstance(node.func, ast.Name)
            if leaf in BANNED_CALL_NAMES and leaf not in ('eval', 'exec', 'compile', '__import__'):
                violations.append(f'{rel}:{node.lineno}: запрещённый вызов {name or leaf}()')
            elif is_bare and leaf in ('eval', 'exec', 'compile', '__import__'):
                violations.append(f'{rel}:{node.lineno}: запрещённый вызов {leaf}()')
            elif name.startswith('builtins.') and leaf in ('eval', 'exec', 'compile', '__import__'):
                violations.append(f'{rel}:{node.lineno}: запрещённый вызов {name}()')
            if name in BANNED_ATTRIBUTE_CALLS:
                violations.append(f'{rel}:{node.lineno}: запрещённый вызов {name}()')
            if isinstance(node.func, ast.Attribute) and node.func.attr in BANNED_MUTATING_METHODS:
                base = _dotted(node.func.value)
                if base in BANNED_MUTATION_BASES:
                    violations.append(
                        f'{rel}:{node.lineno}: мутация проектных данных {base}.{node.func.attr}()'
                    )
        elif isinstance(node, ast.Attribute) and node.attr == 'objects':
            base = _dotted(node.value)
            if base in BANNED_ORM_OBJECTS:
                violations.append(f'{rel}:{node.lineno}: прямой ORM-доступ {base}.objects')
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if not isinstance(target, ast.Attribute):
                    continue
                base = _dotted(target.value)
                if base in BANNED_MUTATION_BASES:
                    violations.append(
                        f'{rel}:{node.lineno}: присваивание {base}.{target.attr}'
                    )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split('.')[0] in BANNED_MODULES:
                    violations.append(f'{rel}:{node.lineno}: импорт {alias.name}')
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ''
            if module.split('.')[0] in BANNED_MODULES:
                violations.append(f'{rel}:{node.lineno}: импорт из {module}')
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
            violations.extend(scan_source(path.read_text(encoding='utf-8'), rel))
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

    def test_no_direct_issue_module_orm_in_institute(self):
        # Ни один модуль института не обращается к Issue/Document через ORM
        # (только строковые FK и чтение через сервисы/связи).
        for path, rel in _institute_files():
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('from issues.models import', text, rel)
            self.assertNotIn('from storage.domain.models import', text, rel)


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

    def test_institute_has_no_views_or_urls_yet(self):
        # S-12/S-13 не добавляют маршрутов; фича-флаг/UI — S-20/S-17 (не этот пакет).
        base = Path(settings.BASE_DIR) / 'institute'
        self.assertFalse((base / 'views.py').exists())
        self.assertFalse((base / 'urls.py').exists())
