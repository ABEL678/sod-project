"""Автозаведение демо-доступа (внутренний API ``POST /api/v1/demo-access/``).

Демо-доступ — одноразовое создание компании и администратора компании по
заявке гостя: компания с названием, которое ввёл гость, пользователь с
``username = email`` и ролью ``admin`` в новом профиле, срок действия —
30 дней с момента создания (``UserProfile.demo_expires_at``).

Правила шага (контракт оркестратора, менять нельзя):

* создание компании, пользователя и правка профиля — одной транзакцией;
* занятый email/username (без учёта регистра) — :class:`DemoEmailExists`;
  гонка двух одинаковых заявок тоже даёт :class:`DemoEmailExists`
  (``IntegrityError`` уникальности ``username`` откатывает транзакцию —
  компания-сирота не остаётся);
* письмо отправляет сервис stream-forms, СОД почту не шлёт; пароль
  генерируется здесь и в логи не пишется;
* профиль создаётся сигналом ``storage.domain.signals.create_user_profile``
  (роль ``viewer``, компания ``None``) — здесь он дополняется до
  ``admin`` + компания + срок действия.
"""

import secrets
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from storage.domain.models import Company, UserProfile

#: Срок жизни демо-доступа, дней.
DEMO_ACCESS_DAYS = 30

#: Длина случайного пароля (``secrets.token_urlsafe``).
DEMO_PASSWORD_BYTES = 12


class DemoEmailExists(Exception):
    """Пользователь с таким email/username уже есть (без учёта регистра)."""


def create_demo_access(*, email, company, name=''):
    """Создаёт демо-компанию и администратора; возвращает реквизиты входа.

    Ничего не отправляет по почте и не пишет пароль в лог. Вызывать из
    тонкой вьюхи; ошибка занятого email — :class:`DemoEmailExists`.
    """
    expires_at = timezone.now() + timedelta(days=DEMO_ACCESS_DAYS)
    password = secrets.token_urlsafe(DEMO_PASSWORD_BYTES)

    try:
        with transaction.atomic():
            if User.objects.filter(
                Q(username__iexact=email) | Q(email__iexact=email),
            ).exists():
                raise DemoEmailExists()
            company_obj = Company.objects.create(name=company)
            user = User.objects.create_user(
                username=email,
                email=email,
                password=password,
                first_name=name,
                is_active=True,
            )
            profile, _ = UserProfile.objects.get_or_create(user_id=user.pk)
            profile.company = company_obj
            profile.role = 'admin'
            profile.demo_expires_at = expires_at
            profile.save(update_fields=['company', 'role', 'demo_expires_at'])
    except IntegrityError as exc:
        # Гонка: параллельная заявка с тем же email успела вставить
        # пользователя между проверкой и созданием. Транзакция откачена.
        raise DemoEmailExists() from exc

    return {
        'login': email,
        'password': password,
        'expires_at': expires_at,
        'company': company_obj.name,
    }


__all__ = [
    'DEMO_ACCESS_DAYS',
    'DEMO_PASSWORD_BYTES',
    'DemoEmailExists',
    'create_demo_access',
]
