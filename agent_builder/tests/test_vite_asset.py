"""Тесты шаблонного тега ``vite_asset`` (волна 1, шаг 1.7).

Манифест берётся из фикстуры ``agent_builder/tests/fixtures/manifest.json`` —
копии фактического ``static/agent_builder/manifest.json`` сборки Vite.
Тесты не зависят от наличия сборочного артефакта на диске: путь к манифесту
подменяется через ``override_settings(AGENT_BUILDER_VITE_MANIFEST=...)``.
"""

import json
import tempfile
from pathlib import Path

from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings

from agent_builder.templatetags.agent_builder_tags import (
    BUILD_HINT,
    ViteAssetError,
)

FIXTURE_MANIFEST = Path(__file__).resolve().parent / 'fixtures' / 'manifest.json'
ENTRY_JS = 'assets/index-DO_S78MY.js'
ENTRY_CSS = 'assets/index-CQkDJGTq.css'
ENTRY_JS_URL = '/static/agent_builder/assets/index-DO_S78MY.js'
ENTRY_CSS_URL = '/static/agent_builder/assets/index-CQkDJGTq.css'


class ViteAssetTagTests(SimpleTestCase):
    def _render_tag(self):
        template = Template('{% load agent_builder_tags %}{% vite_asset %}')
        return template.render(Context())

    def test_fixture_matches_real_vite_manifest_format(self):
        manifest = json.loads(FIXTURE_MANIFEST.read_text(encoding='utf-8'))
        entry = manifest['index.html']
        self.assertEqual(entry['file'], ENTRY_JS)
        self.assertTrue(entry['isEntry'])
        self.assertEqual(entry['css'], [ENTRY_CSS])

    @override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST))
    def test_renders_module_script_and_stylesheet(self):
        html = self._render_tag()
        self.assertIn(f'<script type="module" src="{ENTRY_JS_URL}"></script>', html)
        self.assertIn(f'<link rel="stylesheet" href="{ENTRY_CSS_URL}">', html)

    @override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST))
    def test_stub_template_contains_root_and_assets(self):
        html = render_to_string('agent_builder/stub.html')
        self.assertIn('id="agent-builder-root"', html)
        self.assertIn(f'<script type="module" src="{ENTRY_JS_URL}"></script>', html)
        self.assertIn(f'<link rel="stylesheet" href="{ENTRY_CSS_URL}">', html)

    @override_settings(AGENT_BUILDER_VITE_MANIFEST=str(FIXTURE_MANIFEST), STATIC_URL='/assets/')
    def test_uses_static_url_prefix(self):
        html = self._render_tag()
        self.assertIn('src="/assets/agent_builder/assets/index-DO_S78MY.js"', html)
        self.assertIn('href="/assets/agent_builder/assets/index-CQkDJGTq.css"', html)

    def test_missing_manifest_raises_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'manifest.json'
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(missing)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        message = str(ctx.exception)
        self.assertIn('Сборка фронтенда не найдена', message)
        self.assertIn(BUILD_HINT, message)
        self.assertNotIsInstance(ctx.exception, FileNotFoundError)

    def test_broken_json_raises_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / 'manifest.json'
            broken.write_text('{"index.html": ', encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(broken)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('Сборка фронтенда повреждена', str(ctx.exception))
        self.assertIn(BUILD_HINT, str(ctx.exception))

    def test_missing_entry_raises_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            manifest.write_text(json.dumps({'other.html': {'file': 'x.js'}}), encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('index.html', str(ctx.exception))
        self.assertIn(BUILD_HINT, str(ctx.exception))

    def test_entry_without_css_renders_only_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            payload = {'index.html': {'file': 'assets/app-abc123.js', 'isEntry': True}}
            manifest.write_text(json.dumps(payload), encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                html = self._render_tag()
        self.assertIn(
            '<script type="module" src="/static/agent_builder/assets/app-abc123.js"></script>',
            html,
        )
        self.assertNotIn('rel="stylesheet"', html)

    def test_non_utf8_manifest_raises_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            manifest.write_bytes(b'\xff\xfe{"index.html": {}}')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('Сборка фронтенда повреждена', str(ctx.exception))
        self.assertIn(BUILD_HINT, str(ctx.exception))

    def test_asset_path_with_parent_segments_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            payload = {'index.html': {'file': '../secret.js', 'isEntry': True}}
            manifest.write_text(json.dumps(payload), encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('Сборка фронтенда повреждена', str(ctx.exception))
        self.assertIn('недопустимый путь ассета', str(ctx.exception))

    def test_manifest_not_an_object_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            manifest.write_text('[1, 2]', encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('ожидался объект манифеста', str(ctx.exception))

    def test_css_not_a_list_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            payload = {'index.html': {'file': 'a.js', 'css': 'a.css'}}
            manifest.write_text(json.dumps(payload), encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('не является списком', str(ctx.exception))

    def test_empty_file_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / 'manifest.json'
            payload = {'index.html': {'file': ''}}
            manifest.write_text(json.dumps(payload), encoding='utf-8')
            with override_settings(AGENT_BUILDER_VITE_MANIFEST=str(manifest)):
                with self.assertRaises(ViteAssetError) as ctx:
                    self._render_tag()
        self.assertIn('Сборка фронтенда повреждена', str(ctx.exception))
