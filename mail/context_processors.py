"""Контекст-процессор пункта меню «Почта» (P-2, UI-навигация).

Добавляет в каждый шаблон флаг ``can_view_mail_menu``: пункт основного
меню виден инженеру ПДО, ГИПу, РО и админу (mail.domain.services,
скоуп MAIL_PDO_ROLES). На приложных страницах дополнительного запроса
нет: топбар уже обращается к ``user.userprofile``, и Django кэширует
обратную OneToOne-связь на объекте пользователя в рамках запроса.
"""

from mail.domain.services import can_view_mail_menu


def mail_menu(request):
    if not request.user.is_authenticated:
        return {'can_view_mail_menu': False}
    return {'can_view_mail_menu': can_view_mail_menu(request.user)}
