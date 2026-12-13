"""Карточка документа, замечания-копии, шифр документа.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

import json
import uuid
from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseGone,
)
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView

from storage.domain.models import (
    ChangePermission,
    ChangeSetEntry,
    DesignTask,
    Document,
    DocumentCopyIssue,
    DocumentVersion,
    Folder,
    User,
)
from storage.domain.outcomes import outcome_override_info
from storage.domain.services import (
    approval_outcome,
    approval_override_action,
    blocking_issues_for_document,
    can_override_outcome,
    allowed_issue_statuses,
    check_issue_permission,
    check_read_permission,
    can_issue_document_copy,
    issue_document_copy,
    get_accessible_documents,
    get_document_version_for_view,
    get_document_versions,
    decorate_issue_lifecycle,
    document_remarks,
    get_issue_assignees,
    open_blocking_issues_count,
    _effective_zone,
    _open_issues_count,
    ru_plural,
)

from issues.models import Issue
from issues.remark_categories import category_choices

from .common import TASK_STATUS_BADGES, _document_breadcrumbs, _remember_document
from .documents import _workflow_actions_payload


def _issue_payload(issue):
    document_url = reverse(
        'storage:document_detail', args=[issue.document_id]
    )
    return {
        'id': issue.pk,
        'page_number': issue.page_number,
        'x_ratio': issue.x_ratio,
        'y_ratio': issue.y_ratio,
        'x1_ratio': issue.x1_ratio,
        'y1_ratio': issue.y1_ratio,
        'x2_ratio': issue.x2_ratio,
        'y2_ratio': issue.y2_ratio,
        'status': issue.status,
        'status_label': issue.get_status_display(),
        'is_blocking': bool(issue.is_blocking),
        'category': issue.category,
        'category_label': (
            issue.get_category_display() if issue.category else ''
        ),
        'description': issue.description,
        'author': issue.author.get_full_name() or issue.author.username,
        'assignee': (
            issue.assignee.get_full_name() or issue.assignee.username
            if issue.assignee else ''
        ),
        'version': issue.version.version_number if issue.version else None,
        'department': issue.department,
        'project_organization': issue.project_organization,
        'due_date': issue.due_date.isoformat() if issue.due_date else '',
        'actual_fix_date': (
            issue.actual_fix_date.isoformat() if issue.actual_fix_date else ''
        ),
        'revision': issue.revision,
        'answer_text': issue.answer_text,
        'crop_image_url': issue.crop_image.url if issue.crop_image else '',
        'document_url': document_url,
        'status_options': [],
    }


class DocumentDetailView(LoginRequiredMixin, DetailView):
    model = Document
    template_name = 'storage/document_detail.html'
    context_object_name = 'document'

    def dispatch(self, request, *args, **kwargs):
        share_token = request.GET.get('share')
        if share_token:
            try:
                token = uuid.UUID(str(share_token))
            except (TypeError, ValueError, AttributeError):
                raise Http404
            document = (
                Document.objects.filter(
                    pk=kwargs['pk'],
                    public_link_token=token,
                    is_deleted=False,
                )
                .select_related(
                    'project',
                    'section',
                    'current_version',
                    'current_version__uploaded_by',
                )
                .first()
            )
            if document is None:
                raise Http404
            if (
                document.public_link_expires_at is None
                or document.public_link_expires_at <= timezone.now()
            ):
                return HttpResponseGone('Срок действия ссылки истек')
            self.object = document
            self.public_view = True
            _remember_document(request, document.pk)
            context = self.get_context_data(object=document)
            context['public_view'] = True
            return self.render_to_response(context)
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return get_accessible_documents(self.request.user).select_related(
            'project',
            'section',
            'current_version',
            'current_version__uploaded_by',
        )

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        if not check_read_permission(request.user, self.object):
            return HttpResponseForbidden('Нет прав на просмотр документа')
        _remember_document(request, self.object.pk)
        context = self.get_context_data(object=self.object)
        return self.render_to_response(context)

    def _resolve_selected_version(self):
        """Версия для просмотра с учётом ?version=<id>."""
        document = self.object
        if getattr(self, 'public_view', False):
            return document.current_version, True

        if 'version' not in self.request.GET:
            return document.current_version, True

        raw_version = self.request.GET.get('version', '')
        try:
            version_id = int(raw_version)
        except (TypeError, ValueError):
            raise Http404

        try:
            version = get_document_version_for_view(
                self.request.user, document, version_id
            )
        except (DocumentVersion.DoesNotExist, PermissionDenied, ValueError):
            raise Http404
        return version, version.pk == document.current_version_id

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        selected_version, is_current_version = self._resolve_selected_version()

        if getattr(self, 'public_view', False):
            versions = self.object.versions.select_related('uploaded_by').order_by(
                '-version_number'
            )
        else:
            versions = get_document_versions(self.request.user, self.object)

        if selected_version is not None:
            pdf_url = reverse(
                'storage:document_download', args=[selected_version.pk]
            )
        else:
            pdf_url = ''

        if is_current_version or self.object.current_version_id is None:
            pdf_url_current = ''
        else:
            pdf_url_current = reverse(
                'storage:document_download',
                args=[self.object.current_version_id],
            )

        share_query = ''
        if getattr(self, 'public_view', False):
            share_token = self.request.GET.get('share')
            if share_token:
                share_query = '?' + urlencode({'share': share_token})
        if share_query:
            if pdf_url:
                pdf_url += share_query
            if pdf_url_current:
                pdf_url_current += share_query

        params = self.request.GET.copy()
        params.pop('version', None)
        current_version_url = self.request.path
        if params:
            current_version_url += '?' + params.urlencode()

        context['breadcrumbs'] = _document_breadcrumbs(self.object)
        context['versions'] = versions
        context['selected_version'] = selected_version
        # SPEC 2.0, волна 0, п. 8: журнал изменений по всем версиям документа.
        if getattr(self, 'public_view', False):
            context['changeset_entries'] = []
        else:
            context['changeset_entries'] = (
                ChangeSetEntry.objects
                .filter(version__document=self.object)
                .select_related('version', 'created_by', 'version__content_type')
                .order_by('-version__version_number', 'created_at')
            )
        context['is_current_version'] = is_current_version
        context['pdf_url'] = pdf_url
        context['pdf_url_current'] = pdf_url_current
        context['current_version_url'] = current_version_url

        # Спринт 8: сравнение доступно из ЛЮБОЙ версии — цель сравнения
        # выбирается в выпадающем меню (текущая версия по умолчанию).
        pdf_urls = {}
        for version_item in versions:
            url = reverse(
                'storage:document_download', args=[version_item.pk],
            )
            if share_query:
                url += share_query
            pdf_urls[str(version_item.pk)] = url
        context['pdf_urls_json'] = json.dumps(pdf_urls)
        context['selected_version_pk'] = (
            selected_version.pk if selected_version else None
        )
        context['open_issues_count'] = 0
        context['issues_registry_url'] = ''
        issues = document_remarks(self.object)

        # Спринт 5: по публичной share-ссылке аноним не должен получать
        # тексты, статусы, авторов и ответы замечаний — отдаём пустые
        # списки и пропускаем ролевые вычисления по каждому замечанию.
        if getattr(self, 'public_view', False):
            context['issues'] = []
            context['issues_json'] = []
            context['issue_assignees'] = []
            # Этап 4 (спека 7): задания по документу анониму не отдаём.
            context['related_tasks'] = []
        else:
            # Этап 4 (спека 7): блок «Связанные задания» в карточке
            # документа — задания, у которых input/output-вложение
            # ссылается на этот документ. Один запрос с select_related
            # (без N+1); бейдж статуса — тот же TASK_STATUS_BADGES.
            related_tasks = list(
                DesignTask.objects.filter(
                    attachments__document=self.object,
                )
                .distinct()
                .select_related('project', 'assignee')
                .order_by('-updated_at')
            )
            for related in related_tasks:
                related.status_badge = TASK_STATUS_BADGES.get(
                    related.status, 'text-bg-secondary',
                )
            context['related_tasks'] = related_tasks
            # Решение владельца 22.12.2026: замечания видны за документом
            # независимо от цикла — в карточке показываем весь список и
            # состояние каждого (открыто/снято/аннулировано, кто и когда).
            issues = decorate_issue_lifecycle(issues)
            status_labels = dict(Issue.STATUS_CHOICES)
            for issue in issues:
                issue.allowed_status_options = [
                    (code, status_labels[code])
                    for code in allowed_issue_statuses(self.request.user, issue)
                ]
                issue.allowed_status_json = json.dumps(
                    [
                        {'code': code, 'label': label}
                        for code, label in issue.allowed_status_options
                    ],
                    ensure_ascii=False,
                )
            context['issues'] = issues
            payloads = []
            for issue in issues:
                payload = _issue_payload(issue)
                payload['status_options'] = [
                    {'code': code, 'label': label}
                    for code, label in issue.allowed_status_options
                ]
                payloads.append(payload)
            context['issues_json'] = payloads
            context['issue_assignees'] = get_issue_assignees(
                self.request.user, self.object
            )
            open_issues = _open_issues_count(self.object)
            context['open_issues_count'] = open_issues
            # Грамматика заголовка кнопки для 1/2–4/5+ (см. title в
            # document_detail.html; бэта-тест 2026-11-08: «4 открытых
            # замечаний» — неверно). Джанговский pluralize трёх форм
            # не поддерживает, поэтому считаем здесь.
            context['open_issues_phrase'] = (
                f'{open_issues} '
                + ru_plural(
                    open_issues,
                    'открытое замечание', 'открытых замечания',
                    'открытых замечаний',
                )
            )
            context['issues_registry_url'] = '{}?{}'.format(
                reverse('issues:issue_registry', args=[self.object.project_id]),
                urlencode({'q': self.object.code}),
            )
        context['can_create_issue'] = check_issue_permission(
            self.request.user, self.object
        )
        # Категория замечания (решение владельца): выбор в форме создания.
        context['category_choices'] = category_choices()
        # SPEC 2.0 w0 п. 6: итог согласования A/B/C — вычисляемый.
        outcome = approval_outcome(self.object)
        override_action = approval_override_action(self.object)
        context['approval_outcome'] = outcome
        # Отдельный явный случай (решение владельца 21.12.2026): пометка
        # в карточке — кто, когда, C → B, обоснование.
        context['outcome_override_info'] = outcome_override_info(self.object)
        context['open_blocking_issues_count'] = open_blocking_issues_count(
            self.object,
        )
        context['blocking_issues'] = (
            list(blocking_issues_for_document(self.object))
            if outcome == 'C' else []
        )
        context['can_override_outcome'] = can_override_outcome(
            self.request.user, self.object,
        )
        context['override_action'] = override_action
        if override_action == 'approve_internal':
            context['override_action_url'] = reverse(
                'storage:document_internal_status_update',
                args=[self.object.pk],
            )
        elif override_action:
            context['override_action_url'] = reverse(
                'storage:document_workflow', args=[self.object.pk],
            )
        else:
            context['override_action_url'] = ''
        context['workflow_actions'] = _workflow_actions_payload(
            self.request.user, self.object
        )
        # UI-аудит (треб. 1.3/2.3): панель свойств документа — пояснение
        # статуса, состояние текстом и право править шифр (admin/gip).
        context['suitability_hint'] = Document.SUITABILITY_DESCRIPTIONS.get(
            self.object.suitability_code, '',
        )
        context['zone_label'] = dict(Folder.ZONE_CHOICES).get(
            _effective_zone(self.object), '',
        )
        context['can_edit_code'] = _document_code_edit_allowed(
            self.request.user, self.object,
        )
        context['code_updated'] = self.request.GET.get('code') == 'saved'

        # W5-2: учёт движения документов — статус копии и регистрационный
        # журнал выдач (кому, кем, когда, РВИ, возврат). Кнопка «Выдать
        # копию» видна только Руководителю организации.
        copy_issues = list(
            DocumentCopyIssue.objects
            .filter(document=self.object)
            .select_related('change_permission', 'issued_to', 'issued_by')
            .order_by('-issued_at', '-pk')
        )
        open_copy_issue = next(
            (issue for issue in copy_issues if issue.returned_at is None),
            None,
        )
        context['copy_issues'] = copy_issues
        context['open_copy_issue'] = open_copy_issue
        context['copy_issue_status_text'] = (
            f'выдана копия по РВИ №{open_copy_issue.change_permission.code or open_copy_issue.change_permission_id}'
            if open_copy_issue is not None
            else 'в Архиве'
        )
        context['can_issue_document_copy'] = (
            self.object.state == Document.STATE_ARCHIVED
            and self.object.change_permission_links.filter(
                permission__status=ChangePermission.STATUS_APPROVED,
            ).exists()
            and can_issue_document_copy(
                self.request.user,
                self.object.change_permission_links.filter(
                    permission__status=ChangePermission.STATUS_APPROVED,
                ).first().permission,
            )
        )
        context['issue_copy_modal_url'] = reverse(
            'storage:document_copy_issue_modal',
            args=[self.object.pk],
        )
        context['issue_copy_partial_url'] = reverse(
            'storage:document_copy_issues_partial',
            args=[self.object.pk],
        )
        return context


class DocumentCopyIssuePartialView(LoginRequiredMixin, DetailView):
    """HTMX-фрагмент регистрационного журнала выдач копий документа (W5-2).

    Отдаёт только таблицу журнала для ``hx-get`` из карточки документа.
    """
    model = Document
    template_name = 'storage/_document_copy_issues.html'
    context_object_name = 'document'

    def get_queryset(self):
        return get_accessible_documents(self.request.user).select_related(
            'project', 'section',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['copy_issues'] = list(
            DocumentCopyIssue.objects
            .filter(document=self.object)
            .select_related('change_permission', 'issued_to', 'issued_by')
            .order_by('-issued_at', '-pk')
        )
        context['can_issue_document_copy'] = (
            self.object.state == Document.STATE_ARCHIVED
            and self.object.change_permission_links.filter(
                permission__status=ChangePermission.STATUS_APPROVED,
            ).exists()
            and can_issue_document_copy(
                self.request.user,
                self.object.change_permission_links.filter(
                    permission__status=ChangePermission.STATUS_APPROVED,
                ).first().permission,
            )
        )
        context['issue_copy_modal_url'] = reverse(
            'storage:document_copy_issue_modal',
            args=[self.object.pk],
        )
        return context


class DocumentCopyIssueCreateView(LoginRequiredMixin, View):
    def post(self, request, document_id: int):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related('project', 'section'),
            pk=document_id,
            is_deleted=False,
        )
        approved_link = (
            document.change_permission_links
            .filter(permission__status=ChangePermission.STATUS_APPROVED)
            .select_related('permission')
            .first()
        )
        if approved_link is None:
            return HttpResponseForbidden('Нет утверждённого РВИ по документу')
        if not can_issue_document_copy(request.user, approved_link.permission):
            return HttpResponseForbidden(
                'Выдавать копию может только Руководитель организации'
            )

        issued_to_id = request.POST.get('issued_to')
        basis = (request.POST.get('basis') or '').strip()
        if not issued_to_id or not basis:
            return HttpResponseBadRequest('Получатель и основание обязательны')
        issued_to = get_object_or_404(User, pk=issued_to_id)

        try:
            issue = issue_document_copy(
                request.user,
                approved_link.permission,
                document,
                issued_to,
                basis=basis,
            )
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return HttpResponseBadRequest(str(exc))

        response = HttpResponse(status=204)
        response['HX-Trigger'] = 'copyIssueChanged'
        return response


class DocumentCopyIssueModalView(LoginRequiredMixin, DetailView):
    """HTMX-модалка «Выдать копию» (W5-2): получатель + основание (ссылка на РВИ).

    Видна только Руководителю организации (``can_issue_document_copy``).
    """
    model = Document
    template_name = 'storage/_document_copy_issue_modal.html'
    context_object_name = 'document'

    def get_queryset(self):
        return get_accessible_documents(self.request.user).select_related(
            'project', 'section',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        approved_link = (
            self.object.change_permission_links
            .filter(permission__status=ChangePermission.STATUS_APPROVED)
            .select_related('permission')
            .first()
        )
        context['can_issue_document_copy'] = (
            self.object.state == Document.STATE_ARCHIVED
            and approved_link is not None
            and can_issue_document_copy(self.request.user, approved_link.permission)
        )
        context['approved_change_permission'] = (
            approved_link.permission if approved_link is not None else None
        )
        return context


class DocumentCopyIssueCreateView(LoginRequiredMixin, View):
    """Создание записи выдачи электронной копии (W5-2).

    POST из модалки; после успеха — HTMX-обновление журнала и статуса
    (``HX-Trigger: copyIssueChanged``), модалка закрывается на клиенте.
    """

    def post(self, request, document_id: int):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related('project', 'section'),
            pk=document_id,
            is_deleted=False,
        )
        approved_link = (
            document.change_permission_links
            .filter(permission__status=ChangePermission.STATUS_APPROVED)
            .select_related('permission')
            .first()
        )
        if approved_link is None:
            return HttpResponseForbidden('Нет утверждённого РВИ по документу')
        if not can_issue_document_copy(request.user, approved_link.permission):
            return HttpResponseForbidden(
                'Выдавать копию может только Руководитель организации'
            )

        issued_to_id = request.POST.get('issued_to')
        basis = (request.POST.get('basis') or '').strip()
        if not issued_to_id or not basis:
            return HttpResponseBadRequest('Получатель и основание обязательны')
        issued_to = get_object_or_404(User, pk=issued_to_id)

        try:
            issue = issue_document_copy(
                request.user,
                approved_link.permission,
                document,
                issued_to,
                basis=basis,
            )
        except (ValidationError, PermissionDenied, ValueError) as exc:
            return HttpResponseBadRequest(str(exc))

        response = HttpResponse(status=204)
        response['HX-Trigger'] = 'copyIssueChanged'
        return response


def _document_code_edit_allowed(user, document: Document) -> bool:
    """Право править шифр (треб. 2.3): только admin/gip."""
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role in ('admin', 'gip'):
        return True
    return document.project.memberships.filter(user=user, role_in_project='gip').exists()


class DocumentCodeUpdateView(LoginRequiredMixin, View):
    """Правка шифра документа (треб. 2.3) — только admin/gip."""

    def post(self, request, document_id: int):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related('project'),
            pk=document_id,
            is_deleted=False,
        )
        if not _document_code_edit_allowed(request.user, document):
            return HttpResponseForbidden('Шифр могут менять только администратор или ГИП')

        new_code = (request.POST.get('code') or '').strip()
        if not new_code:
            return redirect(
                'storage:document_detail', document.pk,
            )  # пустое значение — просто без изменений
        if len(new_code) > 100:
            return redirect(
                f'{reverse("storage:document_detail", args=[document.pk])}?code=toolong',
            )
        duplicate = Document.objects.filter(
            project=document.project,
            section=document.section,
            code=new_code,
        ).exclude(pk=document.pk).exists()
        if duplicate:
            return redirect(
                f'{reverse("storage:document_detail", args=[document.pk])}?code=duplicate',
            )
        document.code = new_code
        # Обход FSM-охраны не нужен: поля статуса не меняются.
        document.save(update_fields=['code', 'updated_at'])
        return redirect(
            f'{reverse("storage:document_detail", args=[document.pk])}?code=saved',
        )
