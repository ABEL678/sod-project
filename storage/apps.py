import logging

from django.apps import AppConfig
from django.apps import apps as django_apps
from django.db import DatabaseError, connection
from django.db.models.signals import post_migrate

logger = logging.getLogger(__name__)


class StorageConfig(AppConfig):
    name = 'storage'

    def ready(self):
        # Спринт 8, задача 7: автосоздание UserProfile новым пользователям
        # (post_save на User). dispatch_uid в signals.py защищает от
        # повторного подключения при autoreload.
        from storage.domain import signals  # noqa: F401


def _schema_ready(required_columns):
    """Есть ли в БД все колонки, которые трогает обработчик (``post_migrate``).

    ``post_migrate`` вызывается **после** изменения схемы, поэтому на любом
    понижении миграции, удаляющей колонку (например, 0061 и
    ``object_type_source``), запрос по полной строке модели падал
    ``ProgrammingError`` и ломал сам цикл миграции. Интроспекция снимает
    причину, а не следствие: обработчик не пишет данные на схеме, которая не
    совпадает с моделью, и перестаёт зависеть от того, какие поля когда-нибудь
    появятся у моделей. Отсутствие таблиц/колонок — не ошибка: молча выходим.
    """
    try:
        with connection.cursor() as cursor:
            tables = set(connection.introspection.table_names(cursor))
            for table, columns in required_columns.items():
                if table not in tables:
                    return False
                described = {
                    field.name
                    for field in connection.introspection.get_table_description(
                        cursor, table,
                    )
                }
                if set(columns) - described:
                    return False
    except DatabaseError:
        return False
    return True


def _handle_post_migrate(sender, **kwargs):
    """Создаёт зоны для проектов, у которых не все 4 канонические зоны."""
    if sender.name != 'storage':
        return
    try:
        Folder = django_apps.get_model('storage', 'Folder')
        Project = django_apps.get_model('storage', 'Project')
        User = django_apps.get_model('auth', 'User')
    except LookupError:
        return

    # Таблицы и колонки, которых касается обработчик. Проверка обязательна:
    # схема БД на момент `post_migrate` может уже не совпадать с моделью
    # (см. докстринг `_schema_ready`).
    required_columns = {
        Project._meta.db_table: {'id', 'created_by_id'},
        Folder._meta.db_table: {
            'id',
            'project_id',
            'section_id',
            'parent_id',
            'name',
            'order',
            'zone',
            'created_by_id',
        },
    }
    if not _schema_ready(required_columns):
        logger.info(
            'post_migrate storage: схема не совпадает с моделью — '
            'бэкфилл зон пропущен',
        )
        return

    required_zones = {code for code, _ in Folder.ZONE_CHOICES}
    canonical_names = {'01. В работе', '02. На согласовании', '03. Опубликовано', '04. Архив'}

    # Обработчику нужны только ключ и автор: остальные колонки проекта ему не
    # нужны ни сейчас, ни при появлении новых полей модели.
    projects = Project.objects.only('pk', 'created_by_id')
    for project in projects:
        existing = set(
            Folder.objects.filter(
                project=project,
                zone__in=dict(Folder.ZONE_CHOICES),
                parent__isnull=True,
                section__isnull=True,
            ).values_list('zone', flat=True)
        )
        missing_zones = required_zones - existing
        if not missing_zones:
            continue

        creator = project.created_by if project.created_by_id else None
        if not creator:
            continue

        zone_name_map = {
            'WIP': '01. В работе',
            'SHARED': '02. На согласовании',
            'PUBLISHED': '03. Опубликовано',
            'ARCHIVE': '04. Архив',
        }
        zone_order_map = {
            'WIP': 1,
            'SHARED': 2,
            'PUBLISHED': 3,
            'ARCHIVE': 4,
        }
        for zone in missing_zones:
            Folder.objects.create(
                project=project,
                section=None,
                parent=None,
                name=zone_name_map[zone],
                order=zone_order_map[zone],
                zone=zone,
                created_by=creator,
            )


post_migrate.connect(_handle_post_migrate)
