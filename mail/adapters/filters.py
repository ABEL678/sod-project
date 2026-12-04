"""Фильтры реестра писем (Спека P1: статус, категория, проект,
исполнитель, срок). Стиль — по образцу storage/adapters/filters.py."""

from __future__ import annotations

from datetime import timedelta

from django import forms
from django.contrib.auth.models import User  # type: ignore[attr-defined]
from django.utils import timezone

import django_filters

from mail.domain.classify import pending_confirmation_filter
from mail.domain.models import IncomingEmail
from mail.domain.services import category_choices

FILTER_FORM_ID = 'mailFiltersForm'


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
        }),
    )
    category = django_filters.ChoiceFilter(
        # Коды — активный справочник EmailCategory (P5, конфигурируемые
        # данные БД); choices подставляются в __init__ (см. ниже).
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
        }),
    )

    class Meta:
        model = IncomingEmail
        fields = ['status', 'category', 'project', 'assigned_to', 'due', 'pending']

    def __init__(self, *args, **kwargs):
        """Справочник категорий — из БД на момент запроса (P5).

        Правка справочника в админке видна в фильтре без релиза
        (ТЗ 5.2/8.3); неактивные категории в фильтр не попадают.
        """
        super().__init__(*args, **kwargs)
        self.filters['category'].extra['choices'] = category_choices()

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
