"""Шаблонные фильтры печатных форм РВИ (форма 9/9а, прил. K)."""
from django import template

register = template.Library()


@register.filter
def short_name(user):
    """ФИО в формате «Фамилия И. О.» для узких граф подписей (10).

    Логика совпадает с ``rvi_print._short_name``: get_full_name или
    username, первый токен — фамилия, остальные — инициалы.
    """
    if user is None:
        return '—'
    full = user.get_full_name() or user.username
    parts = str(full).split()
    if len(parts) >= 3:
        return f'{parts[0]} {parts[1][0]}. {parts[2][0]}.'
    if len(parts) == 2:
        return f'{parts[0]} {parts[1][0]}.'
    return full
