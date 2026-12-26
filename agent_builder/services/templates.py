"""Встроенные шаблоны графов (единый загрузчик для К7 и страниц СОД).

Единственный источник данных — библиотека шаблонов острова
``frontend/agent-builder-editor/src/templates/data/*.json`` (её же проверяет
``agent_builder/tests/test_template_library.py``). Сервер читает файлы на
чтении и отдаёт их как глобальные шаблоны (``builtin: true``); моделей
«шаблон компании» в СОД нет — собственных шаблонов компании загрузчик не
выдумывает и чужих данных не отдаёт. Недоступный каталог шаблонов
деградирует до пустого списка с предупреждением в лог.

Модуль вынесен из ``external_api/k7_templates.py`` (волна 7): страница
«Графы агентов» и внешний К7 API используют один и тот же загрузчик.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from django.conf import settings

__all__ = ['builtin_templates']

logger = logging.getLogger(__name__)

_TEMPLATES_DIR = (
    Path(settings.BASE_DIR) / 'frontend' / 'agent-builder-editor' / 'src' / 'templates' / 'data'
)


def builtin_templates(directory=None):
    """Глобальные встроенные шаблоны: список безопасных карточек с документом."""
    folder = Path(directory) if directory is not None else _TEMPLATES_DIR
    if not folder.is_dir():
        logger.warning('Каталог шаблонов агентов недоступен: %s', folder)
        return []
    templates = []
    for path in sorted(folder.glob('*.json')):
        try:
            document = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            logger.warning('Шаблон %s пропущен: %s', path.name, exc)
            continue
        if not isinstance(document, dict):
            continue
        templates.append({
            'id': f'builtin:{path.stem}',
            'name': str(document.get('name') or path.stem),
            'description': str(document.get('description') or ''),
            'mode': str(document.get('mode') or 'workflow'),
            'builtin': True,
            'graph_json': document,
        })
    return templates
