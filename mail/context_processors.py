"""Контекст-процессор пункта меню «Почта» (P-2/P-5, UI-навигация).

Добавляет в каждый шаблон:

- ``can_view_mail_menu`` — пункт основного меню виден оператору почты:
  ГИПу, руководителю и админу (mail.domain.services, скоуп
  MAIL_OPERATOR_ROLES);
- ``mail_pending_count`` — бейдж-счётчик очереди «Подтвердить» (P-5):
  письма компании с подсказкой LLM без подтверждения человеком.

Стоимость — не тяжелее ОДНОГО агрегата на страницу (Спека P5): один
``COUNT`` для ролей MAIL_OPERATOR_ROLES с компанией профиля. Для остальных
ролей и анонимов запроса нет вовсе. На приложных страницах
дополнительного запроса к профилю нет: топбар и так обращается к
``user.userprofile``, Django кэширует обратную OneToOne в рамках
запроса.
"""

from mail.domain.services import (
    can_view_mail_menu,
    get_mail_company,
    pending_confirmation_count,
)


def mail_menu(request):
    if not request.user.is_authenticated:
        return {'can_view_mail_menu': False, 'mail_pending_count': 0}
    allowed = can_view_mail_menu(request.user)
    if not allowed:
        return {'can_view_mail_menu': False, 'mail_pending_count': 0}
    return {
        'can_view_mail_menu': True,
        'mail_pending_count': pending_confirmation_count(
            get_mail_company(request.user),
        ),
    }
