"""Контекст-процессор: видимость вкладки «Агенты института» (волна 2).

Вкладка показывается, только если включён ИИ-контур (``AI_CHECKS_ENABLED``) и
пользователь имеет доступ к панели института (``institute.domain.access``:
своя компания или superuser). Сама страница дополнительно закрыта гейтом и
RBAC — видимость вкладки не является источником прав.
"""

from __future__ import annotations

from django.conf import settings

from institute.domain import access


def institute_agents(request):
    enabled = bool(getattr(settings, 'AI_CHECKS_ENABLED', False))
    allowed = enabled and access.can_view_panel(getattr(request, 'user', None))
    return {'institute_agents_allowed': allowed}
