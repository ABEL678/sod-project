"""Шаблонный тег ``vite_asset`` — подключение сборки React-острова (шаг 1.7).

Читает манифест Vite (``manifest.json`` формата Vite 5+), который сборка
``frontend/agent-builder`` пишет в ``static/agent_builder/``, и выводит
``<script type="module">`` для entry-файла и ``<link rel="stylesheet">`` для
перечисленных в записи entry CSS-файлов.

Настройки Django:

- ``AGENT_BUILDER_VITE_MANIFEST`` — путь к ``manifest.json``; по умолчанию
  ``<BASE_DIR>/static/agent_builder/manifest.json``. В тестах подменяется
  через ``override_settings``;
- ``STATIC_URL`` — префикс URL статики (по умолчанию ``/static/``).
"""

import json
from pathlib import Path

from django import template
from django.conf import settings
from django.utils.html import format_html, format_html_join

register = template.Library()

VITE_ENTRY = 'index.html'
STATIC_SUBDIR = 'agent_builder'
MANIFEST_FILENAME = 'manifest.json'
BUILD_HINT = 'выполните `npm ci && npm run build` в frontend/agent-builder'
BUILD_NOT_FOUND_MESSAGE = f'Сборка фронтенда не найдена: {BUILD_HINT}'
BUILD_BROKEN_MESSAGE = f'Сборка фронтенда повреждена: {BUILD_HINT}'


class ViteAssetError(RuntimeError):
    """Сборка фронтенда отсутствует или не соответствует формату Vite."""


def _manifest_path():
    """Путь к манифесту: настройка, иначе дефолт от ``BASE_DIR``."""
    configured = getattr(settings, 'AGENT_BUILDER_VITE_MANIFEST', None)
    if configured:
        return Path(configured)
    return Path(settings.BASE_DIR) / 'static' / STATIC_SUBDIR / MANIFEST_FILENAME


def _load_manifest(path):
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        raise ViteAssetError(
            f'{BUILD_NOT_FOUND_MESSAGE} (нет файла манифеста: {path})'
        ) from None
    except UnicodeDecodeError:
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} ({MANIFEST_FILENAME}: файл не в кодировке UTF-8)'
        ) from None
    except OSError as exc:
        raise ViteAssetError(
            f'{BUILD_NOT_FOUND_MESSAGE} (не удалось прочитать {path}: {exc})'
        ) from None
    try:
        manifest = json.loads(raw)
    except ValueError:
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} ({MANIFEST_FILENAME}: некорректный JSON)'
        ) from None
    if not isinstance(manifest, dict):
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} (ожидался объект манифеста Vite)'
        )
    return manifest


def _asset_url(asset):
    """URL ассета относительно ``static/agent_builder/`` с префиксом статики."""
    if not isinstance(asset, str) or not asset.strip():
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} (пустой путь ассета в манифесте)'
        )
    normalized = asset.replace('\\', '/').lstrip('/')
    parts = [part for part in normalized.split('/') if part]
    if not parts or '..' in parts:
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} (недопустимый путь ассета: {asset!r})'
        )
    static_url = str(settings.STATIC_URL or '/static/')
    return '/'.join([static_url.rstrip('/'), STATIC_SUBDIR, *parts])


def _entry_assets(manifest, entry):
    record = manifest.get(entry)
    if not isinstance(record, dict) or not record.get('file'):
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} (в манифесте нет entry «{entry}» с полем file)'
        )
    css = record.get('css') or []
    if not isinstance(css, list):
        raise ViteAssetError(
            f'{BUILD_BROKEN_MESSAGE} (поле css записи «{entry}» не является списком)'
        )
    return record['file'], css


@register.simple_tag
def vite_asset(entry=VITE_ENTRY):
    """Выводит подключение entry JS (module) и CSS из манифеста Vite."""
    js_file, css_files = _entry_assets(_load_manifest(_manifest_path()), entry)
    links = format_html_join(
        '\n',
        '<link rel="stylesheet" href="{}">',
        ((_asset_url(css_file),) for css_file in css_files),
    )
    script = format_html(
        '<script type="module" src="{}"></script>', _asset_url(js_file)
    )
    if links:
        return format_html('{}\n{}', links, script)
    return script
