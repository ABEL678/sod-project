"""Страница «Шаблоны контроля готовности» (пакет Ф0.2, спека §2.2 п. 5).

Список шаблонов с пунктами, создание, правка пунктов, включение и
выключение активного шаблона. Права страницы — ГИП или администратор
(``waves.domain.dod.can_manage_dod_templates``); заказчик и остальные
роли получают 403 по прямому URL.

Правка шаблона уже собранные комплекты не меняет: комплект держит
снимок пунктов в ``DoDItem`` (правило снимка) — подсказка страницы
повторяет это прямо в интерфейсе.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from storage.domain.models import Section
from storage.domain.services import get_accessible_projects, get_user_company

from waves.adapters.common import form_error_status
from waves.domain import dod
from waves.domain.models import DoDKind, DoDTemplate, DoDTemplateScope, DoDTemplateItem

# Строк пунктов в форме: минимум 10, для правки — с запасом под
# существующие пункты (динамических строк без JS не добавляем).
BASE_ITEM_ROWS = 10


def _can_manage(request) -> bool:
    return dod.can_manage_dod_templates(request.user)


def _guard(request):
    if not _can_manage(request):
        raise PermissionDenied(dod.MANAGE_TEMPLATES_ERROR)


def _user_company(request):
    """Компания страницы (M-1, аудит 2026-12-20): компания из профиля."""
    return get_user_company(request.user)


def _load_template(request, pk):
    """Шаблон страницы с изоляцией по компании (M-1).

    Свои шаблоны компании и системные (для superuser); чужие компании и
    системные для не-суперпользователя — 404 (неотличимо от несуществующих).
    """
    template = get_object_or_404(
        DoDTemplate.objects.select_related('company'),
        pk=pk,
    )
    if template.company_id is None:
        if not request.user.is_superuser:
            raise Http404('Шаблон не найден')
        return template
    company = _user_company(request)
    if company is None or template.company_id != company.pk:
        raise Http404('Шаблон не найден')
    return template


def _accessible_sections(user):
    """Разделы проектов, доступных пользователю (граница компании).

    Страница шаблонов — ГИП или админ, но и они не видят разделы чужих
    компаний: шифры проектов другой компании в форме — утечка имён.
    """
    return Section.objects.filter(
        project__in=get_accessible_projects(user),
    ).order_by('project__code', 'order', 'code')


def _parse_items(post, rows, user):
    """Пункты шаблона из полей формы: ``label_N``/``kind_N``/``section_N``.

    Пустая подпись — строка пропускается (пустые строки формы не
    считаются пунктами). ``order`` — номер строки, раздел читается только
    для вида «Готовность раздела» и только из числа доступных
    пользователю (подставленный чужой раздел игнорируется).
    """
    sections = _accessible_sections(user)
    items = []
    for row in range(1, rows + 1):
        label = (post.get(f'label_{row}') or '').strip()
        if not label:
            continue
        kind = (post.get(f'kind_{row}') or DoDKind.CUSTOM).strip()
        raw_section = (post.get(f'section_{row}') or '').strip()
        section = None
        if raw_section.isdigit() and kind == DoDKind.SECTION_READINESS:
            section = sections.filter(pk=int(raw_section)).first()
        items.append({
            'label': label,
            'kind': kind,
            'section': section,
            'is_required': bool(post.get(f'is_required_{row}')),
            'order': row,
        })
    return items


def _rows_for(template):
    """Сколько строк пунктов рисовать: существующие + запас, минимум 10."""
    if template is None:
        return BASE_ITEM_ROWS
    return max(BASE_ITEM_ROWS, template.items.count() + 2)


def _form_context(request, template=None, form_data=None, errors=None,
                  rows=None):
    """Контекст формы шаблона: пункты по строкам и справочники выбора.

    Источник значений строки — сохранённый ввод (``form_data``, ошибка
    формы), иначе существующий пункт шаблона, иначе пустая строка.
    """
    template_items = list(dod.template_items(template)) if template else []
    row_count = rows or _rows_for(template)
    submitted = (form_data or {}).get('items') or []
    item_rows = []
    for index in range(1, row_count + 1):
        source = submitted[index - 1] if index <= len(submitted) else None
        existing = template_items[index - 1] if index <= len(
            template_items,
        ) else None
        if source:
            label, kind = source['label'], source['kind']
            section_id = source['section_id']
            is_required = source['is_required']
        elif existing is not None:
            label, kind = existing.label, existing.kind
            section_id, is_required = existing.section_id, existing.is_required
        else:
            label, kind = '', DoDKind.CUSTOM
            section_id, is_required = None, True
        item_rows.append({
            'number': index,
            'label': label,
            'kind': kind,
            'section_id': section_id,
            'is_required': is_required,
        })
    return {
        'template': template,
        'item_rows': item_rows,
        'kind_choices': DoDKind.choices,
        'scope_choices': DoDTemplateScope.choices,
        'sections': _accessible_sections(request.user),
        'form_data': form_data or {
            'name': template.name if template else '',
            'scope': template.scope if template else DoDTemplateScope.PD,
        },
        'errors': errors or [],
    }


def _items_to_form_data(items):
    """Сохранённый ввод → ``form_data['items']`` для повторного рендера."""
    return [
        {
            'label': item['label'],
            'kind': item['kind'],
            'section_id': item['section'].pk if item['section'] else None,
            'is_required': item['is_required'],
        }
        for item in items
    ]

class DoDTemplateListView(LoginRequiredMixin, View):
    """Список шаблонов контроля готовности (ГИП/админ)."""

    template_name = 'waves/dod_templates.html'

    def get(self, request):
        _guard(request)
        templates = list(dod.list_dod_templates(_user_company(request)))
        for template in templates:
            template.item_list = list(dod.template_items(template))
        return render(request, self.template_name, {
            'templates': templates,
            'templates_count': len(templates),
            'active_template': next(
                (t for t in templates if t.is_active), None,
            ),
        })


class DoDTemplateCreateView(LoginRequiredMixin, View):
    """HTMX-форма нового шаблона: GET — фрагмент, POST — создание."""

    template_name = 'waves/_dod_template_form.html'

    def get(self, request):
        _guard(request)
        return render(
            request, self.template_name,
            _form_context(request, template=None),
        )

    def post(self, request):
        _guard(request)
        rows = _rows_for(None)
        items = _parse_items(request.POST, rows, request.user)
        form_data = {
            'name': request.POST.get('name', ''),
            'scope': request.POST.get('scope') or DoDTemplateScope.PD,
            'items': _items_to_form_data(items),
        }
        errors = []
        template = None
        try:
            template = dod.create_dod_template(
                request.user,
                form_data['name'],
                scope=form_data['scope'],
                items=items,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            errors.append(str(exc))

        if errors:
            return render(
                request,
                self.template_name,
                _form_context(
                    request, template=None, form_data=form_data,
                    errors=errors, rows=rows,
                ),
                status=form_error_status(request),
            )

        messages.success(
            request,
            f'Шаблон «{template.name}» создан неактивным — включите его, '
            'чтобы новые комплекты получали его пункты.',
        )
        return redirect('waves:dod_template_list')


class DoDTemplateEditView(LoginRequiredMixin, View):
    """Правка шаблона: название, область, набор пунктов (ГИП/админ)."""

    template_name = 'waves/_dod_template_form.html'

    def get(self, request, pk):
        _guard(request)
        template = _load_template(request, pk)
        return render(
            request, self.template_name,
            _form_context(request, template=template),
        )

    def post(self, request, pk):
        _guard(request)
        template = _load_template(request, pk)
        rows = _rows_for(template)
        items = _parse_items(request.POST, rows, request.user)
        form_data = {
            'name': request.POST.get('name', ''),
            'scope': request.POST.get('scope') or template.scope,
            'items': _items_to_form_data(items),
        }
        errors = []
        try:
            dod.update_dod_template(
                request.user,
                template,
                name=form_data['name'],
                scope=form_data['scope'],
                items=items,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            errors.append(str(exc))

        if errors:
            return render(
                request,
                self.template_name,
                _form_context(
                    request, template=template, form_data=form_data,
                    errors=errors, rows=rows,
                ),
                status=form_error_status(request),
            )

        messages.success(request, f'Шаблон «{template.name}» сохранён.')
        return redirect('waves:dod_template_list')


class DoDTemplateActivateView(LoginRequiredMixin, View):
    """Включение шаблона: активным становится только он."""

    def post(self, request, pk):
        _guard(request)
        template = _load_template(request, pk)
        try:
            dod.activate_dod_template(request.user, template)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'Шаблон «{template.name}» активен: новые комплекты '
                'получат его пункты.',
            )
        return redirect('waves:dod_template_list')


class DoDTemplateDeactivateView(LoginRequiredMixin, View):
    """Выключение шаблона (сборка комплекта без активного запрещена)."""

    def post(self, request, pk):
        _guard(request)
        template = _load_template(request, pk)
        try:
            dod.deactivate_dod_template(request.user, template)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.warning(
                request,
                f'Шаблон «{template.name}» выключен: пока активного '
                'шаблона нет, новые комплекты не собираются.',
            )
        return redirect('waves:dod_template_list')
