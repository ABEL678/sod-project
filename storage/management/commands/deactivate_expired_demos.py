"""Деактивация просроченных демо-доступов.

Демо-доступ живёт 30 дней (``UserProfile.demo_expires_at``, ставит
``POST /api/v1/demo-access/``). Команда находит активных пользователей с
истёкшим сроком и снимает ``is_active``: пользователь больше не входит,
пока администратор не вернёт доступ. Неактивные пользователи, обычные
пользователи (``demo_expires_at`` не заполнен) и пользователи с будущим
сроком не затрагиваются. Повторный запуск безопасен — идемпотентно
(второй прогон деактивирует 0).
"""

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = (
        'Деактивирует пользователей с истёкшим демо-доступом '
        '(userprofile.demo_expires_at <= now, is_active=True).'
    )

    def handle(self, *args, **options):
        now = timezone.now()
        expired = User.objects.filter(
            is_active=True,
            userprofile__demo_expires_at__isnull=False,
            userprofile__demo_expires_at__lte=now,
        )
        deactivated = expired.update(is_active=False)
        self.stdout.write(
            f'Деактивировано демо-пользователей: {deactivated}',
        )
