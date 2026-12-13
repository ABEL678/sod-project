"""Живой дедлайн-бейдж и статус-бейдж для карточки замечания.

Возвращает человеческий ярлык («осталось 5 дней», «просрочено на 2 дня»)
и CSS-класс из дизайн-токенов (cde-deadline / --soon / --overdue).
Использование:
    {% load issue_extras %}
    {{ issue|deadline_label }}
    {{ issue|deadline_class }}
    <span class="{{ issue|status_badge_class }}">{{ issue.get_status_display }}</span>
"""
from datetime import date

from django import template

from issues.services import ACTIVE_ISSUE_STATUSES
from storage.domain.design_colors import DEFAULT_STATUS, ISSUE_STATUS_CLASS
from storage.domain.services import ru_plural

register = template.Library()


@register.filter
def plural_ru(number, forms):
    """Русская плюрализация тремя формами: «е,я,й» ->
    замечание / замечания / замечаний. Джанговский pluralize трёх
    форм не поддерживает (возвращает '' при 3 аргументах)."""
    one, few, many = (part.strip() for part in forms.split(',', 2))
    return ru_plural(number, one, few, many)

# Живой срок показываем только по активным замечаниям:
# у закрытых и аннулированных дедлайн уже не давит.
def _days_left(issue):
    due = getattr(issue, "due_date", None)
    if not due or getattr(issue, "status", "") not in ACTIVE_ISSUE_STATUSES:
        return None
    return (due - date.today()).days


def _plural_days(number):
    number = abs(number)
    if number % 10 == 1 and number % 100 != 11:
        return "день"
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return "дня"
    return "дней"


@register.filter
def deadline_label(issue):
    """Текст живого бейджа срока ответа."""
    days = _days_left(issue)
    if days is None:
        return ""
    if days > 0:
        return "осталось {} {}".format(days, _plural_days(days))
    if days == 0:
        return "срок сегодня"
    return "просрочено на {} {}".format(abs(days), _plural_days(days))


@register.filter
def deadline_class(issue):
    """CSS-классы живого бейджа (см. .cde-deadline в tokens.css)."""
    days = _days_left(issue)
    if days is None:
        return ""
    if days < 0:
        return "cde-deadline cde-deadline--overdue"
    if days <= 3:
        return "cde-deadline cde-deadline--soon"
    return "cde-deadline"


@register.filter
def status_badge_class(issue):
    """CSS-класс статусного бейджа из дизайн-токенов (единый источник:
    tokens.json -> design_colors.py), чтобы реестр, вьювер и экспорт
    красили статусы одинаково."""
    status = getattr(issue, "status", "")
    return ISSUE_STATUS_CLASS.get(status) or ISSUE_STATUS_CLASS[DEFAULT_STATUS]


@register.filter
def get_item(dictionary, key):
    """Template filter для доступа к dict[key] (blocking_links[issue.pk])."""
    return dictionary.get(key)


@register.filter
def category_hint(value):
    """Пояснение категории замечания — дословно по решению владельца."""
    from issues.remark_categories import CATEGORY_HINTS

    return CATEGORY_HINTS.get(value, '')


@register.filter
def category_badge_class(value):
    """CSS-класс бейджа категории (формальное — нейтрально, блокирующие — алый)."""
    return {
        'FORMAL': 'text-bg-secondary',
        'CORRECT': 'text-bg-danger',
        'EXTRA_REQUIREMENT': 'text-bg-warning',
    }.get(value, 'text-bg-light')


@register.simple_tag
def blocking_agreement_text():
    """Подпись соглашения «категория → блокирует» — из единственного источника.

    Текст собирает ``issues.remark_categories.blocking_agreement_text()``
    по таблице ``CATEGORY_BLOCKING``; шаблоны (карточка замечания и форма
    создания) своей копии правила не держат (аудит 2026-12-15, I-3).
    Импорт внутри функции — чтобы ``patch.dict`` таблицы в тестах и правка
    соглашения в одном месте были видны без перезагрузки модуля.
    """
    from issues.remark_categories import blocking_agreement_text as _text

    return _text()

