"""РВИ: реестр, карточка, черновик, утверждение, печатные формы, таблица изменений.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import get_valid_filename
from django.views import View
from django.views.generic import TemplateView

from storage.adapters.change_table_print import build_form_not_applicable_pdf
from storage.adapters.rvi_print import (
    build_change_permission_pages,
    build_change_permission_pdf,
    build_document_change_table_pdf,
    first_sheet_label,
)
from storage.domain.models import (
    CHANGE_PERMISSION_REASON_CHOICES,
    ChangePermission,
    Document,
    Project,
    ProjectMembership,
)
from storage.domain.services import (
    add_change_permission_document,
    check_read_permission,
    check_write_permission,
    create_change_permission_draft,
    approve_change_permission,
    annul_change_permission,
    can_annul_change_permission,
    can_approve_change_permission,
    can_create_change_permission,
    change_permission_print_blocked_reason,
    change_table_unavailable_reason,
    get_change_permission_print_rows,
    get_document_change_registration_rows,
    get_visible_change_permissions,
    remove_change_permission_document,
    update_change_permission_draft,
    get_accessible_documents,
    get_accessible_projects,
)


def _gip_projects(user):
    """Проекты, где пользователь ГИП (для создания РВИ)."""
    return (
        Project.objects
        .filter(
            memberships__user=user,
            memberships__role_in_project='gip',
        )
        .distinct()
        .order_by('code')
    )


def _get_visible_change_permission_or_404(user, permission_id):
    return get_object_or_404(
        get_visible_change_permissions(user),
        pk=permission_id,
    )


def _forbidden(message):
    return HttpResponseForbidden(str(message))


class ChangePermissionListView(LoginRequiredMixin, TemplateView):
    """Раздел «РВИ»: список разрешений на внесение изменений."""

    template_name = 'storage/change_permission_list.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        queryset = get_visible_change_permissions(self.request.user)
        profile = getattr(self.request.user, 'userprofile', None)
        role = getattr(profile, 'role', '')
        if not self.request.user.is_superuser:
            if role == 'viewer':
                raise PermissionDenied("Нет доступа к разделу РВИ")
            if profile is None or profile.company_id is None:
                raise PermissionDenied("Нет доступа к разделу РВИ")
            if role not in ('manager', 'admin', 'gip'):
                if not ProjectMembership.objects.filter(
                    user=self.request.user,
                ).exists():
                    raise PermissionDenied("Нет доступа к разделу РВИ")

        project_id = (self.request.GET.get('project') or '').strip()
        status = (self.request.GET.get('status') or '').strip()
        if project_id.isdigit():
            queryset = queryset.filter(project_id=int(project_id))
        if status in dict(ChangePermission.STATUS_CHOICES):
            queryset = queryset.filter(status=status)

        queryset = queryset.prefetch_related(
            'document_links__document',
        ).order_by('code', '-created_at', '-pk')
        context.update({
            'permissions': queryset,
            'status_choices': ChangePermission.STATUS_CHOICES,
            'project_choices': (
                Project.objects
                .filter(change_permissions__in=queryset)
                .distinct()
                .order_by('code')
            ),
            'selected_project': project_id,
            'selected_status': status,
            'reason_choices': CHANGE_PERMISSION_REASON_CHOICES,
            'can_create': _gip_projects(self.request.user).exists(),
        })
        return context


class ChangePermissionDetailView(LoginRequiredMixin, TemplateView):
    """Карточка РВИ: формы 9/9а, документы, история статусов."""

    template_name = 'storage/change_permission_detail.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        permission = _get_visible_change_permission_or_404(
            self.request.user, self.kwargs['permission_id'],
        )
        links = (
            permission.document_links
            .select_related('document')
            .order_by('document__code', 'change_number')
        )
        available_documents = (
            Document.objects
            .filter(
                project=permission.project,
                is_deleted=False,
                annulled_at__isnull=True,
            )
            .exclude(change_permission_links__permission=permission)
            .select_related('section')
            .order_by('code')
        )
        context.update({
            'permission': permission,
            'document_links': links,
            'status_logs': permission.status_logs.select_related(
                'changed_by',
            ),
            'reason_choices': CHANGE_PERMISSION_REASON_CHOICES,
            'status_choices': ChangePermission.STATUS_CHOICES,
            'available_documents': available_documents,
            'is_draft': permission.status == ChangePermission.STATUS_DRAFT,
            'can_edit': (
                permission.status == ChangePermission.STATUS_DRAFT
                and can_create_change_permission(
                    self.request.user, permission.project
                )
            ),
            'can_approve': can_approve_change_permission(
                self.request.user, permission,
            ),
            'can_annul': can_annul_change_permission(
                self.request.user, permission,
            ),
        })
        return context


class ChangePermissionCreateView(LoginRequiredMixin, View):
    """Создание черновика РВИ ГИПом проекта."""

    template_name = 'storage/change_permission_form.html'

    def get(self, request):
        projects = _gip_projects(request.user)
        if not projects.exists() and not request.user.is_superuser:
            raise PermissionDenied(
                "Создавать РВИ может ГИП проекта"
            )
        selected_project = (request.GET.get('project') or '').strip()
        context = {
            'projects': projects,
            'selected_project': selected_project,
            'reason_choices': CHANGE_PERMISSION_REASON_CHOICES,
        }
        return render(request, self.template_name, context)

    def post(self, request):
        project_id = (request.POST.get('project') or '').strip()
        if not project_id.isdigit():
            messages.error(request, 'Выберите проект')
            return self.get(request)
        project = get_accessible_projects(request.user).filter(
            pk=int(project_id),
        ).first()
        if project is None:
            raise PermissionDenied("Проект недоступен")
        if not can_create_change_permission(request.user, project):
            raise PermissionDenied(
                "Создавать РВИ может ГИП проекта"
            )
        try:
            permission = create_change_permission_draft(
                request.user,
                project,
                content=(request.POST.get('content') or '').strip(),
                reason_code=(request.POST.get('reason_code') or '').strip(),
                note=(request.POST.get('note') or '').strip(),
            )
        except (ValueError, ValidationError, PermissionDenied) as exc:
            messages.error(request, str(exc))
            return self.get(request)
        messages.success(
            request,
            'Черновик РВИ создан. Добавьте документы и утвердите разрешение.',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionEditView(LoginRequiredMixin, View):
    """Редактирование черновика РВИ. Утверждённое РВИ неизменяемо."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        try:
            update_change_permission_draft(
                request.user,
                permission,
                content=(request.POST.get('content') or '').strip(),
                reason_code=(request.POST.get('reason_code') or '').strip(),
                note=(request.POST.get('note') or '').strip(),
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(request, 'Черновик РВИ обновлён')
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionDocumentAddView(LoginRequiredMixin, View):
    """Добавление документа в черновик РВИ (номер изменения — авто)."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        document_id = (request.POST.get('document_id') or '').strip()
        if not document_id.isdigit():
            return _forbidden('Выберите документ')
        document = (
            Document.objects
            .filter(
                pk=int(document_id),
                project=permission.project,
                is_deleted=False,
                annulled_at__isnull=True,
            )
            .first()
        )
        if document is None:
            return _forbidden('Документ не найден в проекте')
        try:
            add_change_permission_document(
                request.user,
                permission,
                document,
                sheets=(request.POST.get('sheets') or '').strip(),
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(
            request,
            f'Документ {document.code} добавлен в РВИ',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionDocumentRemoveView(LoginRequiredMixin, View):
    """Удаление документа из черновика РВИ."""

    def post(self, request, permission_id, document_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        document = Document.objects.filter(pk=document_id).first()
        if document is None:
            return _forbidden('Документ не найден')
        try:
            remove_change_permission_document(
                request.user, permission, document,
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(request, 'Документ исключён из РВИ')
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionApproveView(LoginRequiredMixin, View):
    """Утверждение РВИ (Руководитель всегда; ГИП — по матрице W4-1)."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        try:
            approve_change_permission(request.user, permission)
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(
            request, 'РВИ утверждено — обозначение присвоено',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionAnnulView(LoginRequiredMixin, View):
    """Аннулирование РВИ (черновик — автор/Руководитель, утверждённое —
    Руководитель или ГИП по правилу архива). POST с подтверждением."""

    def post(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        try:
            annul_change_permission(
                request.user,
                permission,
                comment=(request.POST.get('comment') or '').strip(),
            )
        except PermissionDenied as exc:
            return _forbidden(exc)
        except (ValidationError, ValueError) as exc:
            return _forbidden(exc)
        messages.success(
            request,
            'РВИ аннулировано. Обозначение осталось занятым в журнале.',
        )
        return redirect(
            'storage:change_permission_detail', permission_id=permission.pk,
        )


class ChangePermissionPrintView(LoginRequiredMixin, TemplateView):
    """Печатная форма 9/9а (HTML): первый лист — форма 9, далее 9а.

    Решение владельца 16.12.2026: формы 9 и 10 не выпускаются для изменений
    версий «В разработке». Вместо бланка печатается лист с причиной —
    пустая форма читалась бы как ошибка данных.
    """

    template_name = 'storage/change_permission_print.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        permission = _get_visible_change_permission_or_404(
            self.request.user, self.kwargs['permission_id'],
        )
        reason = change_permission_print_blocked_reason(permission)
        if reason:
            context.update({
                'permission': permission,
                'print_data': None,
                'pages': [],
                'first_sheet_label': '',
                'not_available_reason': reason,
            })
            return context
        data = get_change_permission_print_rows(permission)
        pages = build_change_permission_pages(data)
        context.update({
            'permission': permission,
            'print_data': data,
            'pages': pages,
            'first_sheet_label': first_sheet_label(len(pages)),
            'not_available_reason': '',
        })
        return context


class ChangePermissionPrintPdfView(LoginRequiredMixin, View):
    """Экспорт печатной формы 9/9а в PDF (reportlab)."""

    def get(self, request, permission_id):
        permission = _get_visible_change_permission_or_404(
            request.user, permission_id,
        )
        reason = change_permission_print_blocked_reason(permission)
        if reason:
            buffer = build_form_not_applicable_pdf(
                permission,
                reason,
                title='Форма 9 (приложение К)',
                subtitle='РВИ {code} — {project}'.format(
                    code=permission.code or permission.pk,
                    project=permission.project.name,
                ),
            )
        else:
            data = get_change_permission_print_rows(permission)
            buffer = build_change_permission_pdf(data)
        filename = 'rvi_{code}.pdf'.format(
            code=get_valid_filename(permission.code or permission.pk),
        )
        return FileResponse(
            buffer,
            as_attachment=True,
            filename=filename,
            content_type='application/pdf',
        )


class DocumentChangeTablePrintView(LoginRequiredMixin, View):
    """Форма 10 (приложение М): таблица регистрации изменений документа."""

    template_name = 'storage/document_change_table.html'

    def _get_document(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related(
                'project', 'section',
            ),
            pk=document_id,
        )
        if not check_read_permission(request.user, document):
            raise PermissionDenied('Нет прав на просмотр документа')
        return document

    @staticmethod
    def _sheet_data_gaps(rows):
        """Номера изменений, у которых данных о листах ещё нет (Ф2.1, R20)."""
        return [
            row['change_number'] for row in rows if not row['has_sheet_data']
        ]

    def get(self, request, document_id):
        document = self._get_document(request, document_id)
        reason = change_table_unavailable_reason(document)
        if reason:
            # Р20-v2: для «В работе» форма 10 не печатается — вместо пустой
            # таблицы страница объясняет причину (решение владельца 16.12.2026).
            return render(request, self.template_name, {
                'document': document,
                'rows': [],
                'not_available_reason': reason,
                'sheet_data_gaps': [],
                'can_edit_sheets': False,
            })
        rows = get_document_change_registration_rows(document)
        return render(request, self.template_name, {
            'document': document,
            'rows': rows,
            'not_available_reason': '',
            # Оговорка при показе: прочерк/«нет данных» в графах листов —
            # не безмолвный (решение №5 закрывается сущностью листа).
            'sheet_data_gaps': self._sheet_data_gaps(rows),
            'can_edit_sheets': check_write_permission(
                request.user, document.section,
            ),
        })


class DocumentChangeTablePdfView(DocumentChangeTablePrintView):
    """Экспорт формы 10 в PDF (reportlab)."""

    def get(self, request, document_id):
        document = self._get_document(request, document_id)
        reason = change_table_unavailable_reason(document)
        if reason:
            # Р20-v2: PDF тоже не пустой бланк, а лист с причиной.
            buffer = build_form_not_applicable_pdf(document, reason)
        else:
            rows = get_document_change_registration_rows(document)
            buffer = build_document_change_table_pdf(document, rows)
        filename = 'izmeneniya_{code}.pdf'.format(
            code=get_valid_filename(document.code or document.pk),
        )
        return FileResponse(
            buffer,
            as_attachment=True,
            filename=filename,
            content_type='application/pdf',
        )
