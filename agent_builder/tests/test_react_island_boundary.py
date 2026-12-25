"""Шаг 7.17 + волна 2.4A (задача 5.3): тест-страж границы React-острова.

Правило (AGENTS.md v1.7, раздел «Интерфейс: React-остров… (исключение)»;
ADR ``docs/adr/0001-react-island-agent-builder.md``): React/JSX/TSX и
React-зависимости допускаются ТОЛЬКО в изолированном фронтенд-подпроекте
``frontend/agent-builder/`` и в переиспользуемом пакете ядра редактора
``frontend/agent-builder-editor/`` (``@sod/agent-builder-editor``, волна 2.4A,
вынесен из острова; вендоренный tarball — ``frontend/agent-builder/vendor/``).
Остальной интерфейс СОД — Bootstrap 5 + HTMX/ванильный JS. Собранные ассеты
``static/agent_builder/`` генерируются сборкой Vite и вручную в git не
коммитятся (каталог в ``.gitignore``); ``node_modules``/``dist`` пакета — тоже.

Что проверяет страж (только чтение, без БД/сети; файлы — видимые git:
отслеживаемые + неотслеживаемые, но не игнорируемые, т.е. всё, что может
попасть в коммит):

* ``package.json`` вне острова — ни в ``dependencies``, ни в
  ``devDependencies``, ни в ``peerDependencies``, ни в ``optionalDependencies``
  нет React-пакетов;
* исходники (``.js/.jsx/.ts/.tsx/.mjs/.cjs/.mts/.cts``) вне острова — нет
  статических ``import``/``export … from``, динамических ``import()``,
  ``require()``/``require.resolve()`` и ``importScripts()`` пакетов React;
  файлы ``.jsx``/``.tsx`` вне острова — нарушение сами по себе;
* шаблоны/HTML (``.html/.htm``) вне острова — нет ``<script src=…react…>``,
  инлайновых импортов React и ``importmap`` с React-пакетом;
* ``static/agent_builder/`` не отслеживается git, каталог есть в
  ``.gitignore`` и правило действительно игнорирует файлы манифеста.

Запрещённые пакеты (минимум из AGENTS.md — ``react``, ``react-dom``,
``@xyflow/react``; расширено осознанно): ``react``, ``react-dom``,
``@xyflow/react``, ``next``, ``preact``; все подпути (``react/jsx-runtime``,
``react-dom/client``, ``@xyflow/react/dist/...``); производные ``react-*``
(``react-router``, ``react-hook-form``…), ``@xyflow/*``, ``@types/react*``,
``@testing-library/react*``. URL-импорты и ``<script src>`` с ``react``/
``preact``/``xyflow`` в адресе тоже ловятся.

Безобидные упоминания в документации/комментариях/обычных строках не
флагуются: анализируются именно объявления импортов, секции зависимостей,
расширения файлов и теги ``<script>``. Самопроверка ниже доказывает, что
детектор падает на синтетическом ``import React from 'react'`` в
``static/js/evil.jsx`` (реальные файлы не редактируются; временный файл —
в ``%TEMP%``).
"""

import json
import re
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ISLAND_PREFIX = 'frontend/agent-builder/'
EDITOR_PACKAGE_PREFIX = 'frontend/agent-builder-editor/'
# Разрешённые места React: остров СОД и пакет ядра редактора (волна 2.4A).
ISLAND_PREFIXES = (ISLAND_PREFIX, EDITOR_PACKAGE_PREFIX)
VENDORED_TARBALL = 'frontend/agent-builder/vendor/sod-agent-builder-editor-0.1.0.tgz'
GENERATED_STATIC_DIR = 'static/agent_builder/'

SOURCE_EXTENSIONS = ('.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.mts', '.cts')
JSX_EXTENSIONS = ('.jsx', '.tsx')
TEMPLATE_EXTENSIONS = ('.html', '.htm')
DEPENDENCY_SECTIONS = (
    'dependencies',
    'devDependencies',
    'peerDependencies',
    'optionalDependencies',
)

EXACT_FORBIDDEN_PACKAGES = frozenset({
    'react',
    'react-dom',
    '@xyflow/react',
    'next',
    'preact',
})
FORBIDDEN_PACKAGE_PREFIXES = (
    'react-',
    '@xyflow/',
    '@types/react',
    '@testing-library/react',
)
# Подстроки адреса ассета/URL-импорта (нижний регистр).
REACT_URL_TOKENS = ('react', 'preact', 'xyflow')


def is_island(relative_path):
    """Путь внутри разрешённой зоны React: остров СОД или пакет ядра редактора."""
    normalized = relative_path.replace('\\', '/').lstrip('./')
    return any(normalized.startswith(prefix) for prefix in ISLAND_PREFIXES)


def is_forbidden_package(name):
    """Имя npm-пакета (без подпути) относится к React-семейству."""
    if not name:
        return False
    package = name.lower()
    if package in EXACT_FORBIDDEN_PACKAGES:
        return True
    return any(package.startswith(prefix) for prefix in FORBIDDEN_PACKAGE_PREFIXES)


def _is_react_asset_url(url):
    lowered = url.lower()
    return any(token in lowered for token in REACT_URL_TOKENS)


def is_forbidden_specifier(specifier):
    """Спецификатор JS-импорта указывает на React-пакет или React-URL."""
    if not specifier:
        return False
    spec = specifier.strip()
    if not spec or spec.startswith(('.', '/', '#', 'data:', 'node:')):
        return False
    if spec.startswith(('http://', 'https://', '//')):
        return _is_react_asset_url(spec)
    package = '/'.join(spec.split('/')[:2]) if spec.startswith('@') else spec.split('/')[0]
    return is_forbidden_package(package)


def strip_js_comments(source):
    """Заменить JS-комментарии пробелами, сохранив длины и переводы строк.

    Однострочные и блочные комментарии вне строковых литералов (``'``, ``"``,
    ````` `````) маскируются, чтобы упоминание ``react`` в комментарии не
    считалось импортом. ``//`` внутри регулярного выражения не распознаётся
    как литерал — известное ограничение простого сканера; на практике импорт
    в той же строке после такого regex не встречается.
    """
    out = []
    index = 0
    length = len(source)
    quote = None
    while index < length:
        char = source[index]
        if quote is not None:
            out.append(char)
            if char == '\\' and index + 1 < length:
                out.append(source[index + 1])
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if char in ('"', "'", '`'):
            quote = char
            out.append(char)
            index += 1
            continue
        if char == '/' and index + 1 < length and source[index + 1] == '/':
            end = source.find('\n', index)
            if end == -1:
                end = length
            out.append(' ' * (end - index))
            index = end
            continue
        if char == '/' and index + 1 < length and source[index + 1] == '*':
            end = source.find('*/', index + 2)
            end = length if end == -1 else end + 2
            out.append(''.join('\n' if c == '\n' else ' ' for c in source[index:end]))
            index = end
            continue
        out.append(char)
        index += 1
    return ''.join(out)


_STATIC_IMPORT_RE = re.compile(
    r"""(?<![\w$.])import\s+(?:[\w$*{}\s,]+?\s+from\s+)?['"]([^'"]+)['"]""",
)
_EXPORT_FROM_RE = re.compile(
    r"""(?<![\w$.])export\s+(?:\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s+from\s*['"]([^'"]+)['"]""",
)
_DYNAMIC_IMPORT_RE = re.compile(
    r"""(?<![\w$.])import\s*\(\s*['"`]([^'"`]+)['"`]""",
)
_REQUIRE_RE = re.compile(
    r"""(?<![\w$.])require(?:\.resolve)?\s*\(\s*['"`]([^'"`]+)['"`]""",
)
# Вызывается и как ``self.importScripts(...)`` в service worker — точка перед
# именем допустима, поэтому здесь запрет только на буквенный префикс.
_IMPORT_SCRIPTS_RE = re.compile(r"""(?<![\w$])importScripts\s*\(([^)]*)\)""")
_QUOTED_RE = re.compile(r"""['"]([^'"]+)['"]""")


def _line_number(text, position):
    return text.count('\n', 0, position) + 1


def _string_spans(text):
    """Интервалы строковых/шаблонных литералов (комментарии уже замаскированы)."""
    spans = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char not in ('"', "'", '`'):
            index += 1
            continue
        start = index
        index += 1
        while index < length:
            current = text[index]
            if current == '\\':
                index += 2
                continue
            index += 1
            if current == char:
                break
        spans.append((start, index))
    return spans


def _inside_span(position, spans):
    for start, end in spans:
        if start < position < end:
            return True
    return False


def find_react_imports(source, filename='<source>'):
    """Нарушения в JS/TS-исходнике: список ``(строка, оператор, спецификатор)``.

    ``filename`` используется только в сообщениях об ошибке разбора.
    """
    cleaned = strip_js_comments(source)
    spans = _string_spans(cleaned)
    violations = []
    for pattern in (_STATIC_IMPORT_RE, _EXPORT_FROM_RE, _DYNAMIC_IMPORT_RE, _REQUIRE_RE):
        for match in pattern.finditer(cleaned):
            if _inside_span(match.start(), spans):
                continue
            specifier = match.group(1)
            if is_forbidden_specifier(specifier):
                statement = ' '.join(match.group(0).split())
                violations.append((_line_number(cleaned, match.start()), statement, specifier))
    for match in _IMPORT_SCRIPTS_RE.finditer(cleaned):
        if _inside_span(match.start(), spans):
            continue
        for url in _QUOTED_RE.findall(match.group(1)):
            if _is_react_asset_url(url):
                statement = ' '.join(match.group(0).split())
                violations.append((_line_number(cleaned, match.start()), statement, url))
    violations.sort(key=lambda item: item[0])
    return violations


def _strip_html_comments(html):
    """Заменить HTML- и Django-комментарии пробелами с сохранением строк."""
    def _blank(match):
        return ''.join('\n' if c == '\n' else ' ' for c in match.group(0))

    cleaned = re.sub(r'<!--.*?-->', _blank, html, flags=re.DOTALL)
    cleared = re.sub(r'\{#.*?#\}', _blank, cleaned, flags=re.DOTALL)
    cleared = re.sub(r'\{%\s*comment\s*%\}.*?\{%\s*endcomment\s*%\}', _blank, cleared,
                     flags=re.DOTALL)
    return cleared


_SCRIPT_TAG_RE = re.compile(r'<script\b([^>]*)>(.*?)</script\s*>', re.IGNORECASE | re.DOTALL)
_SRC_ATTR_RE = re.compile(
    r"""\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
    re.IGNORECASE,
)
_IMPORTMAP_TYPE_RE = re.compile(r"""\btype\s*=\s*["']?importmap\b""", re.IGNORECASE)
_IMPORTMAP_KEY_RE = re.compile(r"""["']([^"']+)["']\s*:""")


def find_react_script_violations(html, filename='<template>'):
    """Нарушения в HTML-шаблоне: список ``(строка, описание)``."""
    cleaned = _strip_html_comments(html)
    violations = []
    for match in _SCRIPT_TAG_RE.finditer(cleaned):
        attrs = match.group(1)
        body = match.group(2)
        tag_line = _line_number(cleaned, match.start())
        src_match = _SRC_ATTR_RE.search(attrs)
        if src_match:
            src = next(group for group in src_match.groups() if group is not None)
            if _is_react_asset_url(src):
                violations.append((tag_line, '<script src={0!r}>'.format(src)))
        elif _IMPORTMAP_TYPE_RE.search(attrs):
            for specifier in _IMPORTMAP_KEY_RE.findall(body):
                if is_forbidden_specifier(specifier):
                    violations.append((tag_line, 'importmap: {0!r}'.format(specifier)))
        else:
            for lineno, statement, specifier in find_react_imports(body, filename):
                violations.append((tag_line + lineno - 1, statement))
    return violations


def find_package_dependency_violations(data):
    """Запрещённые React-пакеты в секциях зависимостей package.json."""
    violations = []
    for section in DEPENDENCY_SECTIONS:
        dependencies = data.get(section)
        if not isinstance(dependencies, dict):
            continue
        for name in sorted(dependencies):
            if is_forbidden_package(name):
                violations.append('{0}: {1}'.format(section, name))
    return violations


def file_violations(relative_path, path):
    """Нарушения в одном файле (``relative_path`` — путь от корня репозитория)."""
    if is_island(relative_path):
        return []
    suffix = path.suffix.lower()
    if suffix not in SOURCE_EXTENSIONS + TEMPLATE_EXTENSIONS and path.name != 'package.json':
        return []
    text = path.read_text(encoding='utf-8', errors='replace')
    violations = []
    if path.name == 'package.json':
        try:
            data = json.loads(text)
        except ValueError as exc:
            return ['{0}: некорректный JSON package.json ({1})'.format(relative_path, exc)]
        if not isinstance(data, dict):
            return ['{0}: package.json не содержит объекта'.format(relative_path)]
        for detail in find_package_dependency_violations(data):
            violations.append('{0}: {1}'.format(relative_path, detail))
    elif suffix in SOURCE_EXTENSIONS:
        if suffix in JSX_EXTENSIONS:
            violations.append('{0}: JSX/TSX-файл вне острова'.format(relative_path))
        for lineno, statement, specifier in find_react_imports(text, relative_path):
            violations.append('{0}:{1}: {2} -> {3}'.format(relative_path, lineno, statement, specifier))
    elif suffix in TEMPLATE_EXTENSIONS:
        for lineno, detail in find_react_script_violations(text, relative_path):
            violations.append('{0}:{1}: {2}'.format(relative_path, lineno, detail))
    return violations


def _git_lines(root, *args):
    result = subprocess.run(
        ['git', '-C', str(root), *args],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            'git {0} завершился с кодом {1}: {2}'.format(
                ' '.join(args), result.returncode,
                result.stderr.decode('utf-8', errors='replace').strip(),
            ),
        )
    return [item for item in result.stdout.decode('utf-8', errors='replace').split('\0') if item]


def visible_repository_files(root=PROJECT_ROOT):
    """Файлы, которые могут попасть в коммит: tracked + untracked (не ignored)."""
    return sorted(set(_git_lines(
        root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard',
    )))


def tracked_repository_files(root=PROJECT_ROOT):
    """Только отслеживаемые git файлы (``git ls-files``)."""
    return sorted(set(_git_lines(root, 'ls-files', '-z')))


def collect_repository_violations(root=PROJECT_ROOT):
    """Все нарушения границы острова по видимым git файлам репозитория."""
    violations = []
    for relative_path in visible_repository_files(root):
        path = root / relative_path
        if not path.is_file():
            continue
        violations.extend(file_violations(relative_path, path))
    return violations


def collect_tree_violations(root):
    """Обход произвольного каталога (без git) — для само-проверки на %TEMP%."""
    violations = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        relative_path = path.relative_to(root).as_posix()
        violations.extend(file_violations(relative_path, path))
    return violations


class ReactIslandBoundaryGuardTests(SimpleTestCase):
    """Реальное дерево репозитория соблюдает границу React-острова."""

    def test_repository_has_files_to_guard(self):
        """Страж не проходит вакуумно: сканируются JS/HTML/package.json."""
        visible = visible_repository_files()
        outside = [item for item in visible if not is_island(item)]
        sources = [item for item in outside if Path(item).suffix.lower() in SOURCE_EXTENSIONS]
        templates = [item for item in outside if Path(item).suffix.lower() in TEMPLATE_EXTENSIONS]
        self.assertGreaterEqual(len(sources), 10, sources)
        self.assertGreaterEqual(len(templates), 50)
        self.assertIn('static/js/app.js', sources)

    def test_island_package_declares_react_stack(self):
        """Базовая линия: React-остров действительно использует React Flow."""
        path = PROJECT_ROOT / ISLAND_PREFIX / 'package.json'
        self.assertTrue(path.is_file(), path)
        data = json.loads(path.read_text(encoding='utf-8'))
        names = set()
        for section in ('dependencies', 'devDependencies'):
            names |= set(data.get(section, {}))
        self.assertIn('react', names)
        self.assertIn('react-dom', names)
        self.assertIn('@xyflow/react', names)
        # 5.3: хост зависит от пакета ядра через вендоренный tarball.
        deps = data.get('dependencies', {})
        self.assertEqual(
            deps.get('@sod/agent-builder-editor'),
            'file:vendor/sod-agent-builder-editor-0.1.0.tgz',
        )

    def test_editor_package_declares_react_stack(self):
        """5.1: пакет @sod/agent-builder-editor — ESM 0.1.0, React/@xyflow/react в peerDependencies."""
        path = PROJECT_ROOT / EDITOR_PACKAGE_PREFIX / 'package.json'
        self.assertTrue(path.is_file(), path)
        data = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(data.get('name'), '@sod/agent-builder-editor')
        self.assertEqual(data.get('version'), '0.1.0')
        self.assertEqual(data.get('type'), 'module')
        self.assertFalse(data.get('dependencies'), 'у ядра не должно быть runtime-зависимостей')
        peers = set(data.get('peerDependencies', {}))
        self.assertEqual(peers, {'react', 'react-dom', '@xyflow/react'})
        self.assertIn('dist/index.js', data.get('exports', {}).get('.', {}).get('import', ''))
        self.assertIn('./dist/editor.css', data.get('exports', {}).get('./style.css', ''))

    def test_vendored_tarball_is_tracked_and_not_a_violation(self):
        """5.3: tarball в vendor коммитится и не считается нарушением границы."""
        tarball = PROJECT_ROOT / VENDORED_TARBALL
        self.assertTrue(tarball.is_file(), tarball)
        self.assertTrue(
            VENDORED_TARBALL in tracked_repository_files(),
            'tarball пакета в frontend/agent-builder/vendor/ должен быть добавлен в git',
        )
        self.assertEqual(file_violations(VENDORED_TARBALL, tarball), [])
        # Внутри vendor не должно быть распакованных исходников/package.json с React.
        vendor = PROJECT_ROOT / 'frontend' / 'agent-builder' / 'vendor'
        self.assertEqual(
            sorted(item.name for item in vendor.iterdir() if item.is_file()),
            ['sod-agent-builder-editor-0.1.0.tgz'],
        )

    def test_no_react_package_json_outside_island(self):
        violations = []
        for relative_path in visible_repository_files():
            if is_island(relative_path):
                continue
            path = PROJECT_ROOT / relative_path
            if path.name != 'package.json' or not path.is_file():
                continue
            data = json.loads(path.read_text(encoding='utf-8'))
            for detail in find_package_dependency_violations(data):
                violations.append('{0}: {1}'.format(relative_path, detail))
        self.assertEqual(
            violations, [],
            'React-зависимости в package.json вне острова:\n' + '\n'.join(violations),
        )

    def test_no_jsx_or_tsx_sources_outside_island(self):
        violations = [
            relative_path
            for relative_path in visible_repository_files()
            if not is_island(relative_path)
            and Path(relative_path).suffix.lower() in JSX_EXTENSIONS
            and (PROJECT_ROOT / relative_path).is_file()
        ]
        self.assertEqual(
            violations, [],
            'JSX/TSX-файлы вне frontend/agent-builder/:\n' + '\n'.join(violations),
        )

    def test_no_react_imports_in_sources_outside_island(self):
        violations = []
        for relative_path in visible_repository_files():
            path = PROJECT_ROOT / relative_path
            if is_island(relative_path) or not path.is_file():
                continue
            if path.suffix.lower() not in SOURCE_EXTENSIONS:
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            for lineno, statement, specifier in find_react_imports(text, relative_path):
                violations.append('{0}:{1}: {2} -> {3}'.format(
                    relative_path, lineno, statement, specifier,
                ))
        self.assertEqual(
            violations, [],
            'Импорты React вне frontend/agent-builder/:\n' + '\n'.join(violations),
        )

    def test_no_react_script_tags_in_templates_outside_island(self):
        violations = []
        for relative_path in visible_repository_files():
            path = PROJECT_ROOT / relative_path
            if is_island(relative_path) or not path.is_file():
                continue
            if path.suffix.lower() not in TEMPLATE_EXTENSIONS:
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            for lineno, detail in find_react_script_violations(text, relative_path):
                violations.append('{0}:{1}: {2}'.format(relative_path, lineno, detail))
        self.assertEqual(
            violations, [],
            'Подключение React в шаблонах вне острова:\n' + '\n'.join(violations),
        )

    def test_full_repository_scan_is_clean(self):
        self.assertEqual(
            collect_repository_violations(), [],
            'Нарушения границы React-острова:\n' + '\n'.join(collect_repository_violations()),
        )


class GeneratedAssetsNotTrackedTests(SimpleTestCase):
    """Собранные ассеты острова генерируются сборкой и не коммитятся вручную."""

    def test_static_agent_builder_has_no_tracked_files(self):
        tracked = [
            item for item in tracked_repository_files()
            if item == 'static/agent_builder' or item.startswith(GENERATED_STATIC_DIR)
        ]
        self.assertEqual(
            tracked, [],
            'Собранные ассеты в git (должны быть сгенерированы сборкой):\n' + '\n'.join(tracked),
        )

    def test_git_ls_files_static_agent_builder_is_empty(self):
        self.assertEqual(_git_lines(PROJECT_ROOT, 'ls-files', '-z', '--', 'static/agent_builder'), [])

    def test_gitignore_ignores_generated_static_directory(self):
        lines = [line.strip() for line in
                 (PROJECT_ROOT / '.gitignore').read_text(encoding='utf-8').splitlines()]
        self.assertIn('static/agent_builder/', lines)

    def test_git_check_ignore_marks_manifest_ignored(self):
        result = subprocess.run(
            ['git', '-C', str(PROJECT_ROOT), 'check-ignore', '-q',
             'static/agent_builder/manifest.json'],
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, 'static/agent_builder/manifest.json не игнорируется git')


class ReactDetectorSelfTests(SimpleTestCase):
    """Само-проверка: детектор обязан падать на синтетическом нарушении."""

    def _imports(self, source):
        return find_react_imports(source, filename='static/js/evil.js')

    def _specifiers(self, source):
        return [item[2] for item in self._imports(source)]

    def test_catches_static_react_import(self):
        result = self._imports("import React from 'react'\n")
        self.assertEqual([item[2] for item in result], ['react'])
        self.assertEqual(result[0][0], 1)

    def test_catches_react_dom_client_and_jsx_runtime_subpaths(self):
        source = (
            "import ReactDOM from 'react-dom/client'\n"
            "import { jsx } from 'react/jsx-runtime'\n"
            "import 'react-dom'\n"
        )
        self.assertEqual(
            self._specifiers(source),
            ['react-dom/client', 'react/jsx-runtime', 'react-dom'],
        )

    def test_catches_xyflow_and_derived_react_packages(self):
        source = (
            "import { ReactFlow } from '@xyflow/react'\n"
            "import { BrowserRouter } from 'react-router-dom'\n"
            "import { useForm } from 'react-hook-form'\n"
            "import { render } from '@testing-library/react'\n"
            "import type { FC } from 'react'\n"
        )
        self.assertEqual(len(self._specifiers(source)), 5)

    def test_catches_dynamic_import_require_and_export_from(self):
        source = (
            "export async function load() {\n"
            "  const flow = await import('@xyflow/react')\n"
            "  return flow\n"
            "}\n"
            "const legacy = require('react-dom')\n"
            "const runtime = require.resolve(\"react/jsx-runtime\")\n"
            "export * from 'react'\n"
            "export { default as R } from 'react-dom/server'\n"
        )
        self.assertEqual(
            [item[2] for item in self._imports(source)],
            ['@xyflow/react', 'react-dom', 'react/jsx-runtime', 'react', 'react-dom/server'],
        )

    def test_catches_import_inside_nested_block_and_cdn_url(self):
        source = (
            "try {\n"
            "  const R = await import('react')\n"
            "} catch (e) {}\n"
            "import R from 'https://esm.sh/react@18'\n"
            "self.importScripts('https://unpkg.com/react@18/umd/react.production.min.js')\n"
        )
        specs = self._specifiers(source)
        self.assertEqual(len(specs), 3, self._imports(source))

    def test_ignores_comments_and_plain_strings(self):
        source = (
            "// import React from 'react'\n"
            "/* export * from 'react-dom'\n"
            "   require('@xyflow/react') */\n"
            "const label = 'React-остров только в frontend/agent-builder/'\n"
            "const other = \"import React from 'react'\"\n"
            "export const note = `react-dom`\n"
        )
        self.assertEqual(self._imports(source), [])

    def test_allows_non_react_and_relative_imports(self):
        source = (
            "import htmx from 'htmx.org'\n"
            "import Sortable from './vendor/Sortable.min.js'\n"
            "import { helper } from './react-utils'\n"
            "import { other } from '../react/helpers'\n"
            "const cfg = require('./config')\n"
        )
        self.assertEqual(self._imports(source), [])

    def test_jsx_file_outside_island_is_violation_including_react_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'static' / 'js' / 'evil.jsx'
            target.parent.mkdir(parents=True)
            target.write_text("import React from 'react'\nexport default () => <div />\n",
                              encoding='utf-8')
            relative_path = 'static/js/evil.jsx'
            self.assertFalse(is_island(relative_path))
            violations = file_violations(relative_path, target)
            self.assertTrue(any('JSX/TSX-файл вне острова' in item for item in violations), violations)
            self.assertTrue(any("import React from 'react'" in item for item in violations), violations)

    def test_island_files_are_exempt(self):
        self.assertTrue(is_island('frontend/agent-builder/src/App.tsx'))
        self.assertTrue(is_island('frontend/agent-builder-editor/src/editor/AgentBuilderEditor.tsx'))
        self.assertTrue(is_island('frontend/agent-builder-editor/src/canvas/GraphEditor.tsx'))
        self.assertTrue(is_island('frontend/agent-builder-editor/package.json'))
        self.assertFalse(is_island('frontend/agent-builder-other/src/App.tsx'))
        self.assertFalse(is_island('frontend/agent-builder-editor-evil/src/App.tsx'))
        self.assertFalse(is_island('static/js/evil.jsx'))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'App.tsx'
            target.write_text("import React from 'react'\n", encoding='utf-8')
            self.assertEqual(file_violations('frontend/agent-builder/src/App.tsx', target), [])
            self.assertEqual(
                file_violations('frontend/agent-builder-editor/src/App.tsx', target), [],
            )
            # соседний каталог с похожим именем — уже нарушение (JSX + импорт React)
            evil = file_violations('frontend/agent-builder-editor-evil/src/App.tsx', target)
            self.assertTrue(any('JSX/TSX-файл вне острова' in item for item in evil), evil)
            self.assertTrue(any("import React from 'react'" in item for item in evil), evil)

    def test_package_json_react_dependencies_are_violations(self):
        for section in DEPENDENCY_SECTIONS:
            data = {section: {'react': '^19.0.0'}}
            self.assertEqual(
                find_package_dependency_violations(data),
                ['{0}: react'.format(section)],
            )
        data = {
            'dependencies': {'htmx.org': '^2.0.0', 'vite': '^8.0.0'},
            'devDependencies': {'@xyflow/react': '^12.0.0', 'typescript-eslint': '^8.0.0'},
            'peerDependencies': {'react-dom': '^19.0.0', 'next': '^16.0.0'},
            'optionalDependencies': {'preact': '^10.0.0', '@types/react': '^19.0.0'},
        }
        self.assertEqual(
            find_package_dependency_violations(data),
            [
                'devDependencies: @xyflow/react',
                'peerDependencies: next',
                'peerDependencies: react-dom',
                'optionalDependencies: @types/react',
                'optionalDependencies: preact',
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / 'package.json'
            package.write_text(json.dumps({'dependencies': {'react': '^19.0.0'}}), encoding='utf-8')
            violations = file_violations('static/package.json', package)
            self.assertEqual(len(violations), 1, violations)
            self.assertIn('dependencies: react', violations[0])

    def test_template_with_react_script_src_is_violation(self):
        html = (
            '<div id="root"></div>\n'
            '<script src="https://unpkg.com/react@18/umd/react.production.min.js"></script>\n'
            '<script src="https://unpkg.com/react-dom@18/umd/react-dom.production.min.js"></script>\n'
        )
        result = find_react_script_violations(html)
        self.assertEqual([item[0] for item in result], [2, 3], result)

    def test_template_with_inline_react_import_and_importmap_is_violation(self):
        html = (
            '<script type="module">\n'
            '  import React from "react"\n'
            '  import { createRoot } from "react-dom/client"\n'
            '</script>\n'
            '<script type="importmap">{"imports": {"@xyflow/react": "/vendor/flow.js"}}</script>\n'
        )
        result = find_react_script_violations(html)
        self.assertEqual([item[0] for item in result], [2, 3, 5], result)

    def test_template_with_safe_scripts_and_comments_passes(self):
        html = (
            '{% load static %}\n'
            '<!-- <script src="https://unpkg.com/react@18/umd/react.production.min.js"></script> -->\n'
            '{# <script src="react.js"></script> #}\n'
            '<script src="{% static \'js/app.js\' %}"></script>\n'
            '<script>const title = "React-остров"; window.__NOTE__ = "react";</script>\n'
            '<script src="{% static \'js/sync.js\' %}" defer></script>\n'
        )
        self.assertEqual(find_react_script_violations(html), [])


class ReactGuardWouldFailOnRealFileTests(SimpleTestCase):
    """Сквозная проверка сканера файлов: настоящий файл в %TEMP% ловится."""

    def test_scanner_reports_synthetic_violation_from_real_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evil = root / 'static' / 'js' / 'evil.js'
            evil.parent.mkdir(parents=True)
            evil.write_text("import React from 'react'\nReact.createElement('div')\n", encoding='utf-8')
            violations = collect_tree_violations(root)
            self.assertEqual(len(violations), 1, violations)
            self.assertIn('static/js/evil.js', violations[0])
            self.assertIn("import React from 'react'", violations[0])
            self.assertIn('-> react', violations[0])

    def test_scanner_reports_synthetic_template_violation_from_real_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            page = root / 'storage' / 'templates' / 'page.html'
            page.parent.mkdir(parents=True)
            page.write_text(
                '<script src="https://cdn.example.com/react.production.min.js"></script>\n',
                encoding='utf-8',
            )
            violations = collect_tree_violations(root)
            self.assertEqual(len(violations), 1, violations)
            self.assertIn('storage/templates/page.html:1:', violations[0])
