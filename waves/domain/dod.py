"""Шаблоны контроля готовности (R3, спека 4.0, §2.2).

Шаблон — источник чек-листа комплекта: при сборке комплекта пункты
шаблона копируются снимком в ``DoDItem``. Поэтому правка шаблона уже
собранные комплекты не меняет (правило снимка), а активный шаблон один
в пределах своей организации: включение нового снимает ``is_active`` с
активного того же скоупа (M-1, аудит 2026-12-20 — шаблон принадлежит
компании, ``company IS NULL`` — системный, правит только superuser).

Права: настройка шаблонов — ГИП и администратор (спека §5, страница
«Шаблоны контроля готовности»). Сервисы шаблонов в §4 спеки не описаны
(там только комплект и гейт) — сигнатуры ниже минимально достаточны для
страницы шаблонов Ф0.2 и помечены в отчёте пакета как восполнение
пробела спеки.
"""

import logging

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q as models_q

from storage.domain.models import Company, Section, User

from waves.domain.models import (
    DoDKind,
    DoDTemplate,
    DoDTemplateItem,
    DoDTemplateScope,
)

logger = logging.getLogger(__name__)

# Подписи видов пунктов для отказов «пункт закрывается ролью …».
DOD_KIND_LABELS = dict(DoDKind.choices)

MANAGE_TEMPLATES_ERROR = (
    'Настраивать шаблоны контроля готовности может ГИП или администратор'
)
ACTIVE_TEMPLATE_MISSING = (
    'Активный шаблон контроля готовности не задан — включите шаблон на '
    'странице «Шаблоны контроля готовности»'
)


def _profile(user):
    return getattr(user, 'userprofile', None)


def can_manage_dod_templates(user: User) -> bool:
    """Права страницы шаблонов: ГИП или администратор."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = _profile(user)
    return profile is not None and profile.role in ('gip', 'admin')


def _ensure_can_manage_templates(user: User) -> None:
    if not can_manage_dod_templates(user):
        raise PermissionDenied(MANAGE_TEMPLATES_ERROR)


def _template_scope_company(user: User) -> 'Company | None':
    """Компания-владелец для создаваемых шаблонов (M-1, аудит 2026-12-20).

    Компания из профиля пользователя; superuser без компании создаёт
    системный шаблон (``company IS NULL``).
    """
    profile = _profile(user)
    return profile.company if profile is not None else None


def _ensure_template_editable(user: User, template: DoDTemplate) -> None:
    """Правка/включение/выключение шаблона с учётом компании (M-1).

    Свой шаблон компании правят её ГИП/админ; системный
    (``company IS NULL``) — только superuser: раньше правка была
    кросс-тенантной — админ любой компании менял общий шаблон всех.
    """
    _ensure_can_manage_templates(user)
    if template.company_id is None:
        if not user.is_superuser:
            raise PermissionDenied(
                'Системный шаблон контроля готовности правит только '
                'владелец платформы; создайте свой шаблон компании и '
                'включите его'
            )
        return
    profile = _profile(user)
    if user.is_superuser:
        return
    if profile is None or profile.company_id != template.company_id:
        raise PermissionDenied('Шаблон контроля готовности другой организации')


def get_active_template(company=None) -> DoDTemplate | None:
    """Активный шаблон контроля готовности (M-1: скоуп по компании).

    Сначала — свой активный шаблон компании; если у компании своего нет —
    системный (``company IS NULL``). Без компании (``company=None``) —
    только системный: вызов без контекста проекта не должен подменять
    чужой активный. Активный — один в пределах организации (спека §2.2).
    """
    queryset = DoDTemplate.objects.filter(is_active=True).prefetch_related('items')
    if company is not None:
        own = queryset.filter(company_id=company.pk).first()
        if own is not None:
            return own
        return queryset.filter(company__isnull=True).first()
    return queryset.filter(company__isnull=True).first()


def require_active_template(company=None) -> DoDTemplate:
    """Активный шаблон компании или системный; иначе ``ValueError`` для UI."""
    template = get_active_template(company)
    if template is None:
        raise ValueError(ACTIVE_TEMPLATE_MISSING)
    return template


def list_dod_templates(company=None):
    """Шаблоны для страницы настройки: свой компании + системные (без N+1).

    Шаблоны чужих компаний не отдаются (M-1): раньше список был общим на
    весь SaaS.
    """
    queryset = (
        DoDTemplate.objects.annotate(items_count=Count('items', distinct=True))
        .select_related('created_by', 'company')
        .order_by('-is_active', 'name')
    )
    if company is not None:
        queryset = queryset.filter(
            models_q(company_id=company.pk) | models_q(company__isnull=True),
        )
    return queryset


def template_items(template: DoDTemplate):
    """Пункты шаблона с разделами (для страницы настройки)."""
    return template.items.select_related('section').order_by('order', 'pk')


def _validate_template_items(items) -> list[dict]:
    """Проверка и нормализация набора пунктов шаблона.

    Пункт: ``{'label', 'kind', 'section', 'is_required', 'order'}``.
    ``section`` допускается только для ``kind='section_readiness'`` —
    в остальных видах раздел не имеет смысла (спека §3 отводит поле
    разделу-источнику готовности).
    """
    normalized = []
    for position, raw in enumerate(items or (), start=1):
        label = str(raw.get('label', '')).strip()
        kind = raw.get('kind') or DoDKind.CUSTOM
        if not label:
            raise ValueError('Пункт шаблона без названия — заполните все строки')
        if len(label) > 255:
            raise ValueError('Название пункта не должно превышать 255 символов')
        if kind not in DoDKind.values:
            raise ValueError(f'Неизвестный вид пункта: {kind}')
        section = raw.get('section')
        if section is not None and kind != DoDKind.SECTION_READINESS:
            raise ValueError(
                'Раздел указывается только для пункта «Готовность раздела»'
            )
        normalized.append({
            'label': label,
            'kind': kind,
            'section': section,
            'is_required': bool(raw.get('is_required', True)),
            'order': int(raw.get('order') or position),
        })
    if not normalized:
        raise ValueError('Шаблон должен содержать хотя бы один пункт')
    return normalized


def _save_template_items(template: DoDTemplate, items) -> None:
    DoDTemplateItem.objects.filter(template=template).delete()
    DoDTemplateItem.objects.bulk_create(
        DoDTemplateItem(
            template=template,
            label=item['label'],
            kind=item['kind'],
            section=item['section'],
            order=item['order'],
            is_required=item['is_required'],
        )
        for item in items
    )


def create_dod_template(
    user: User,
    name: str,
    scope: str = DoDTemplateScope.PD,
    items=None,
) -> DoDTemplate:
    """Создание шаблона контроля готовности (ГИП/админ).

    Новый шаблон создаётся неактивным: активный один, и его включает
    отдельный сервис ``activate_dod_template``.
    М-1 (аудит 2026-12-20): шаблон принадлежит компании пользователя
    (``company`` из профиля); superuser без компании создаёт системный
    (``company IS NULL``) — только он правит системные шаблоны.
    """
    _ensure_can_manage_templates(user)
    cleaned_name = (name or '').strip()
    if not cleaned_name:
        raise ValueError('Название шаблона обязательно')
    if len(cleaned_name) > 100:
        raise ValueError('Название шаблона не должно превышать 100 символов')
    if scope not in DoDTemplateScope.values:
        raise ValueError(f'Неизвестная область применения: {scope}')
    normalized = _validate_template_items(items)

    with transaction.atomic():
        template = DoDTemplate.objects.create(
            name=cleaned_name,
            scope=scope,
            is_active=False,
            company=_template_scope_company(user),
            created_by=user,
        )
        _save_template_items(template, normalized)
    logger.info(
        "create_dod_template: user=%s template=%s items=%s",
        user.pk, template.pk, len(normalized),
    )
    return template


def update_dod_template(
    user: User,
    template: DoDTemplate,
    name: str | None = None,
    scope: str | None = None,
    items=None,
) -> DoDTemplate:
    """Правка шаблона: название, область и набор пунктов.

    Правка не трогает уже собранные комплекты — они держат снимок
    пунктов в ``DoDItem`` (спека §5: подсказка страницы).
    М-1 (аудит 2026-12-20): свой шаблон правит его компания, системный —
    только superuser.
    """
    if template is None:
        raise ValueError('Шаблон не найден')
    _ensure_template_editable(user, template)

    update_fields = []
    if name is not None:
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValueError('Название шаблона обязательно')
        if len(cleaned_name) > 100:
            raise ValueError('Название шаблона не должно превышать 100 символов')
        template.name = cleaned_name
        update_fields.append('name')
    if scope is not None:
        if scope not in DoDTemplateScope.values:
            raise ValueError(f'Неизвестная область применения: {scope}')
        template.scope = scope
        update_fields.append('scope')
    normalized = _validate_template_items(items) if items is not None else None

    with transaction.atomic():
        if update_fields:
            update_fields.append('updated_at')
            template.save(update_fields=update_fields)
        if normalized is not None:
            _save_template_items(template, normalized)
    logger.info(
        "update_dod_template: user=%s template=%s name=%s items=%s",
        user.pk, template.pk, name is not None,
        None if normalized is None else len(normalized),
    )
    return template


def activate_dod_template(user: User, template: DoDTemplate) -> DoDTemplate:
    """Включение шаблона: активным становится только он (ГИП/админ).

    М-1 (аудит 2026-12-20): «активный один» — в пределах скоупа шаблона:
    включение снимает активность только с шаблона той же компании (или с
    системного — при включении системного). Свой активный компании
    приоритетнее системного в ``get_active_template``. Правки чужой
    компании и системного шаблона не-суперпользователем — отказ.
    """
    if template is None:
        raise ValueError('Шаблон не найден')
    _ensure_template_editable(user, template)

    with transaction.atomic():
        siblings = DoDTemplate.objects.filter(is_active=True).exclude(
            pk=template.pk,
        )
        if template.company_id is not None:
            siblings = siblings.filter(company_id=template.company_id)
        else:
            siblings = siblings.filter(company__isnull=True)
        siblings.update(is_active=False)
        if not template.is_active:
            template.is_active = True
            template.save(update_fields=['is_active', 'updated_at'])
    logger.info(
        "activate_dod_template: user=%s template=%s", user.pk, template.pk,
    )
    return template


def deactivate_dod_template(user: User, template: DoDTemplate) -> DoDTemplate:
    """Выключение шаблона (сборка комплекта без активного шаблона запрещена)."""
    if template is None:
        raise ValueError('Шаблон не найден')
    _ensure_template_editable(user, template)
    if template.is_active:
        template.is_active = False
        template.save(update_fields=['is_active', 'updated_at'])
    logger.info(
        "deactivate_dod_template: user=%s template=%s", user.pk, template.pk,
    )
    return template


def template_section_items(template: DoDTemplate) -> dict[int, DoDTemplateItem]:
    """Пункты-шаблоны готовности разделов по ``section_id``.

    Служит для снимка: пункт «Готовность раздела» берёт подпись и
    обязательность из шаблона, если раздел в шаблоне заведён.
    """
    return {
        item.section_id: item
        for item in template.items.filter(kind=DoDKind.SECTION_READINESS)
        if item.section_id is not None
    }


def section_label(section: Section) -> str:
    """Подпись пункта готовности раздела: «Готовность раздела АР»."""
    return f'Готовность раздела {section.code}'
