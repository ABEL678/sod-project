"""Фильтры реестра писем (Спека P1: статус, категория, проект,
исполнитель, срок). Стиль — по образцу storage/adapters/filters.py."""

from __future__ import annotations

from datetime import timedelta

from django import forms
from django.contrib.auth.models import User  # type: ignore[attr-defined]
from django.db.models import Q
from django.utils import timezone

import django_filters

from mail.domain.classify import pending_confirmation_filter
from mail.domain.models import IncomingEmail
from mail.domain.services import category_choices

FILTER_FORM_ID = 'mailFiltersForm'

# HTMX-атрибуты полей фильтра: перегрузка только списка (#mail-list).
_HX_FILTER_ATTRS = {
    'hx-get': '',
    'hx-target': '#mail-list',
    'hx-trigger': 'change',
    'hx-include': 'closest form',
}


def assignee_label(user) -> str:
    """Подпись исполнителя в опциях фильтра: ФИО пользователя
    (get_full_name), фолбэк — username. Профиль UserProfile ФИО не
    хранит, а ``str(UserProfile)`` — это «username - роль».
    """
    full_name = user.get_full_name()
    return full_name or user.get_username()


class AssigneeChoiceField(django_filters.fields.ModelChoiceField):
    """Опции «Исполнитель»: подпись — ФИО (не ``str(UserProfile)``)."""

    def label_from_instance(self, obj):
        return assignee_label(obj)


class AssigneeChoiceFilter(django_filters.ModelChoiceFilter):
    """ModelChoiceFilter с подписями опций из AssigneeChoiceField.

    В django-filter 26.2 ``label_from_instance`` — метод поля, а не
    kwarg фильтра, поэтому подпись задаётся через свой класс поля.
    """

    field_class = AssigneeChoiceField


class IncomingEmailFilter(django_filters.FilterSet):
    """Панель фильтров страницы «Почта» (HTMX-перегрузка списка)."""

    status = django_filters.ChoiceFilter(
        field_name='status',
        choices=IncomingEmail.Status.choices,
        label='Статус',
        empty_label='Все статусы',
        widget=forms.Select(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по статусу письма',
            'id': 'mailStatusFilter',
        }),
    )
    category = django_filters.ChoiceFilter(
        # Коды — активный справочник EmailCategory (P5, конфигурируемые
        # данные БД); choices подставляются в __init__ (см. ниже).
        # М-4-UI: фильтр — по ПОДТВЕРЖДЁННОЙ категории (email.category);
        # подсказка LLM (suggested_category) в фильтр не попадает:
        # письма без подтверждения видны только при пустом фильтре.
        field_name='category',
        method='filter_category',
        choices=[],
        label='Категория',
        empty_label='Все категории',
        widget=forms.Select(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по категории LLM-сортировки',
            'id': 'mailCategoryFilter',
        }),
    )
    project = django_filters.ModelChoiceFilter(
        field_name='project',
        label='Проект',
        empty_label='Все проекты',
        queryset=IncomingEmail.objects.none(),  # подставляется во вьюхе
        widget=forms.Select(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по проекту',
            'id': 'mailProjectFilter',
        }),
    )
    assigned_to = AssigneeChoiceFilter(
        field_name='assigned_to',
        label='Исполнитель',
        empty_label='Все исполнители',
        # Модель assigned_to — FK на User: queryset обязан быть User
        # (свой компании — подставляется во вьюхе).
        queryset=User.objects.none(),
        widget=forms.Select(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по исполнителю',
            'id': 'mailAssigneeFilter',
        }),
    )
    due = django_filters.ChoiceFilter(
        method='filter_due',
        label='Срок',
        empty_label='Любой срок',
        choices=[
            ('overdue', 'Просроченные'),
            ('week', 'Срок в течение 7 дней'),
            ('no_due', 'Без срока'),
        ],
        widget=forms.Select(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по сроку отработки',
            'id': 'mailDueFilter',
        }),
    )
    # P-5: очередь «Подтвердить» — признак «требует подтверждения»
    # (подсказка LLM есть, человек категорию не подтверждал).
    pending = django_filters.ChoiceFilter(
        method='filter_pending',
        label='Подтверждение',
        empty_label='Все письма',
        choices=[('1', 'Требует подтверждения')],
        widget=forms.Select(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по очереди подтверждения категории',
            'id': 'mailPendingFilter',
        }),
    )

    # М-4-UI-2: поиск по теме ИЛИ текстовому телу письма (icontains,
    # без учёта регистра). Регистр. № и адреса не входят — это отдельные
    # фильтры; поиск намеренно широкий, но только по двум полям задания.
    q = django_filters.CharFilter(
        method='filter_search',
        label='Поиск',
        widget=forms.TextInput(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-control form-control-sm',
            'type': 'search',
            'placeholder': 'тема или текст письма',
            'id': 'mailSearchFilter',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change, keyup changed delay:500ms',
            'hx-include': 'closest form',
            'aria-label': 'Поиск по теме или тексту письма',
        }),
    )
    sender = django_filters.CharFilter(
        method='filter_sender',
        label='От кого',
        widget=forms.TextInput(attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-control form-control-sm',
            'placeholder': 'адрес или имя',
            'list': 'mailSenderOptions',
            'id': 'mailSenderFilter',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change, keyup changed delay:500ms',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по отправителю: подстрока адреса или имени',
        }),
    )
    received_from = django_filters.DateFilter(
        field_name='received_at',
        lookup_expr='date__gte',
        label='Получено с',
        widget=forms.DateInput(format='%Y-%m-%d', attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-control form-control-sm',
            'type': 'date',
            'id': 'mailReceivedFromFilter',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по дате получения: с (включительно)',
        }),
    )
    received_to = django_filters.DateFilter(
        field_name='received_at',
        lookup_expr='date__lte',
        label='Получено по',
        widget=forms.DateInput(format='%Y-%m-%d', attrs={
            'form': FILTER_FORM_ID,
            'class': 'form-control form-control-sm',
            'type': 'date',
            'id': 'mailReceivedToFilter',
            'hx-get': '',
            'hx-target': '#mail-list',
            'hx-trigger': 'change',
            'hx-include': 'closest form',
            'aria-label': 'Фильтр по дате получения: по (включительно)',
        }),
    )

    class Meta:
        model = IncomingEmail
        fields = [
            'q', 'status', 'category', 'project', 'assigned_to', 'due',
            'pending', 'sender', 'received_from', 'received_to',
        ]

    def __init__(self, *args, **kwargs):
        """Справочник категорий — из БД на момент запроса (P5).

        Правка справочника в админке видна в фильтре без релиза
        (ТЗ 5.2/8.3); неактивные категории в фильтр не попадают.
        """
        super().__init__(*args, **kwargs)
        self.filters['category'].extra['choices'] = category_choices()

    def filter_category(self, queryset, name, value):
        """М-4-UI: подтверждённая категория; пусто — все письма.

        Письма без подтверждённой категории при выбранной категории не
        показываются (они видны только при пустом фильтре); подсказка
        LLM в фильтрации не участвует.
        """
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(category=value)

    def filter_search(self, queryset, name, value):
        """М-4-UI-2: подстрока темы ИЛИ текстового тела (icontains).

        Поиск без учёта регистра; HTML-тело не индексируется — ищем по
        ``body_text`` (текстовая часть уже разобрана адаптером).
        """
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(
            Q(subject__icontains=value) | Q(body_text__icontains=value),
        )

    def filter_sender(self, queryset, name, value):
        """М-4-UI: подстрока адреса ИЛИ имени отправителя."""
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(
            Q(sender_email__icontains=value) | Q(sender_name__icontains=value),
        )

    def filter_due(self, queryset, name, value):
        """Фильтр «срок»: просроченные / в течение недели / без срока."""
        today = timezone.localdate()
        if value == 'overdue':
            return queryset.filter(due_date__lt=today)
        if value == 'week':
            return queryset.filter(
                due_date__isnull=False,
                due_date__lte=today + timedelta(days=7),
            )
        if value == 'no_due':
            return queryset.filter(due_date__isnull=True)
        return queryset

    def filter_pending(self, queryset, name, value):
        """«Требует подтверждения» — очередь «Подтвердить» (P-5)."""
        if value == '1':
            return pending_confirmation_filter(queryset)
        return queryset


# М-4-UI-2: фильтры «Моей очереди подтверждения» (владелец ящика).
QUEUE_FILTER_FORM_ID = 'mailQueueFiltersForm'


class OwnerQueueFilter(django_filters.FilterSet):
    """Статус / категория / отправитель в очереди подтверждения (P-6a).

    Очередь — письма своего ящика без подтверждённой привязки; фильтры
    лишь сужают её. Категория ищется и по подтверждённой, и по подсказке:
    в очереди у письма чаще заполнена подсказка LLM, а подтверждённая
    категория появляется только после действия владельца.
    """

    status = django_filters.ChoiceFilter(
        field_name='status',
        choices=IncomingEmail.Status.choices,
        label='Статус',
        empty_label='Все статусы',
        widget=forms.Select(attrs={
            'form': QUEUE_FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'id': 'mailQueueStatusFilter',
            'aria-label': 'Фильтр очереди по статусу письма',
        }),
    )
    category = django_filters.ChoiceFilter(
        method='filter_category',
        choices=[],
        label='Категория',
        empty_label='Все категории',
        widget=forms.Select(attrs={
            'form': QUEUE_FILTER_FORM_ID,
            'class': 'form-select form-select-sm',
            'id': 'mailQueueCategoryFilter',
            'aria-label': 'Фильтр очереди по категории',
        }),
    )
    sender = django_filters.CharFilter(
        method='filter_sender',
        label='От кого',
        widget=forms.TextInput(attrs={
            'form': QUEUE_FILTER_FORM_ID,
            'class': 'form-control form-control-sm',
            'placeholder': 'адрес или имя',
            'id': 'mailQueueSenderFilter',
            'aria-label': 'Фильтр очереди по отправителю',
        }),
    )

    class Meta:
        model = IncomingEmail
        fields = ['status', 'category', 'sender']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.filters['category'].extra['choices'] = category_choices()

    def filter_category(self, queryset, name, value):
        """Подтверждённая категория ИЛИ подсказка LLM — один код."""
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(
            Q(category=value) | Q(suggested_category=value),
        )

    def filter_sender(self, queryset, name, value):
        """Подстрока адреса ИЛИ имени отправителя (как в реестре)."""
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(
            Q(sender_email__icontains=value) | Q(sender_name__icontains=value),
        )
