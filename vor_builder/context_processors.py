"""Контекст-процессор: URL Вор-билдера для навигации СОД."""

from django.conf import settings


def vor_builder(request):
    """Отдаёт в шаблоны URL интерфейса Вор-билдера и флаг настройки.

    ``vor_builder_ui_url`` пуст — ссылка в навигации не показывается.
    ``vor_builder_configured`` — заданы ли URL и токен API (панель
    «Сгенерировать ВОР» показывает ошибку конфигурации, если нет).
    """
    ui_url = (getattr(settings, 'VOR_BUILDER_UI_URL', '') or '').strip()
    configured = bool(
        (getattr(settings, 'VOR_BUILDER_API_URL', '') or '').strip()
        and (getattr(settings, 'VOR_BUILDER_API_TOKEN', '') or '').strip()
    )
    return {
        'vor_builder_ui_url': ui_url,
        'vor_builder_configured': configured,
    }
