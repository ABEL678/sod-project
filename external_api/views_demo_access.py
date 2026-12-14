"""Маршрут демо-доступа — ``POST /api/v1/demo-access/``.

Внутренний эндпоинт автозаведения демо-доступа: по заявке гостя создаёт
компанию и администратора с доступом на 30 дней (``UserProfile.demo_expires_at``).
Аутентификация — **не** Bearer-токен спайна, а отдельный заголовок
``X-Demo-Token`` со значением из env ``DEMO_ACCESS_TOKEN`` (сравнение
``hmac.compare_digest``); не совпало или пусто — ``403 {"detail": "forbidden"}``.
DRF-аутентификация для вьюхи отключена (``authentication_classes = []``,
``permission_classes = []``): маршрут не относится к контрактам К0–К5 и
намеренно не даёт прав иного рода.

Тело запроса JSON: ``name`` (опц., ≤100), ``email`` (обяз., валидный),
``company`` (обяз., 1–255), ``comment`` (опц., ≤2000). Ответы:
``400`` — тело не проходит схему; ``409 {"code": "email_exists"}`` — такой
email/username (без учёта регистра) уже занят; ``201`` —
``{"login", "password", "expires_at", "company"}``. Бизнес-логика —
доменный сервис :func:`storage.domain.services.demo_access.create_demo_access`.
"""

import hmac
import os

from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from storage.domain.services.demo_access import (
    DemoEmailExists,
    create_demo_access,
)

#: Имя env-переменной с секретом заголовка ``X-Demo-Token``.
DEMO_TOKEN_ENV = 'DEMO_ACCESS_TOKEN'

#: Предел username в Django ``User`` — email длиннее не станет username.
USERNAME_MAX_LENGTH = 150


class DemoAccessSerializer(serializers.Serializer):
    """Схема тела заявки на демо-доступ (пределы — из контракта)."""

    name = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        default='',
    )
    email = serializers.EmailField()
    company = serializers.CharField(max_length=255)
    comment = serializers.CharField(
        max_length=2000,
        required=False,
        allow_blank=True,
        default='',
    )

    def validate_email(self, value):
        if len(value) > USERNAME_MAX_LENGTH:
            raise serializers.ValidationError(
                f'email длиннее {USERNAME_MAX_LENGTH} символов не может стать '
                f'username пользователя.',
            )
        return value


def _token_matches(request):
    """Проверяет ``X-Demo-Token``; без настроенного секрета — отказ (fail-closed)."""
    expected = os.environ.get(DEMO_TOKEN_ENV, '')
    presented = request.headers.get('X-Demo-Token', '')
    if not expected or not presented:
        return False
    return hmac.compare_digest(
        expected.encode('utf-8'),
        presented.encode('utf-8'),
    )


class DemoAccessView(APIView):
    """POST /api/v1/demo-access/ — создание демо-компании и администратора."""

    authentication_classes = []
    permission_classes = []
    # Общий троттлинг DRF (anon 20/min) этому маршруту не подходит: контракт
    # знает только 403/400/409/201, а 429 читался бы сервисом stream-forms
    # как сбой потока; от злоупотреблений защищает секретный заголовок.
    throttle_classes = []

    def post(self, request):
        if not _token_matches(request):
            return Response({'detail': 'forbidden'}, status=status.HTTP_403_FORBIDDEN)

        serializer = DemoAccessSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = create_demo_access(
                email=data['email'],
                company=data['company'],
                name=data.get('name', ''),
            )
        except DemoEmailExists:
            return Response(
                {'code': 'email_exists'},
                status=status.HTTP_409_CONFLICT,
            )

        return Response(
            {
                'login': result['login'],
                'password': result['password'],
                'expires_at': result['expires_at'].isoformat(),
                'company': result['company'],
            },
            status=status.HTTP_201_CREATED,
        )


__all__ = ['DemoAccessView', 'DemoAccessSerializer', 'DEMO_TOKEN_ENV']
