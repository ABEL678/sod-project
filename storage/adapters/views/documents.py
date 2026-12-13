"""Документы: ссылки, перемещение, workflow, удаление, корзина, массовые действия, роли участников.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

import json

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View

from storage.adapters.local_storage import LocalFileStorage
from storage.domain.models import Document, Folder, Section
from storage.domain.outcomes import (
    OVERRIDE_JUSTIFICATION_REQUIRED,
    outcome_override_info,
)
from storage.domain.services import (
    delete_document,
    delete_documents,
    empty_trash,
    generate_share_link,
    get_accessible_documents,
    get_accessible_projects,
    get_accessible_sections,
    reorder_folders,
    get_project_membership,
    revoke_share_link,
    document_actions,
    _effective_zone,
    _open_issues_count,
    transition_document_zone,
    update_internal_status,
    move_document,
    move_document_to_section,
    move_documents,
    move_folder,
    restore_document,
    restore_folder,
    save_document_view,
    update_project_member_role,
)

from .projects_admin import _zip_documents

#: Машинные коды ошибок пилотной группы единого конверта (JSON_CONTRACTS §4.2).
ERROR_CODE_PERMISSION = 'permission_denied'
ERROR_CODE_VALIDATION = 'validation_error'
ERROR_CODE_INVALID = 'invalid_request'

#: Внутренние действия, которые действительно применяют переопределение итога
#: (B-4, аудит 15.12.2026): `approve_internal` ведёт к `ready_to_share`, а
#: `submit_review` уходит в `transition_document_zone`; остальные действия
#: итог не меняют — пустое обоснование на них не является попыткой
#: переопределения.
OVERRIDE_INTERNAL_ACTIONS = ('approve_internal', 'submit_review')


def _json_error(message, code, status):
    """Единый конверт ошибки пилотной группы (шаг ``refactor/json-errors``).

    ``error`` остаётся строкой: фронт (``static/js/app.js``, шаблон карточки)
    читает её напрямую в toast/Error. ``code`` добавлен для машинной
    дискриминации без разбора текста; ``status`` — как в конверте успеха.
    """
    return JsonResponse(
        {'status': 'error', 'error': message, 'code': code},
        status=status,
    )


class DocumentShareLinkView(LoginRequiredMixin, View):
    """Создаёт/продлевает публичную ссылку. Только POST с CSRF."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        try:
            token = generate_share_link(request.user, document)
        except (PermissionDenied, ValueError) as exc:
            return JsonResponse({'error': str(exc)}, status=403)
        url = request.build_absolute_uri(
            reverse('storage:document_detail', args=[document.pk])
        )
        return JsonResponse({
            'token': token,
            'url': f'{url}?share={token}',
            'expires_at': (
                document.public_link_expires_at.isoformat()
                if document.public_link_expires_at else None
            ),
        })


class DocumentShareRevokeView(LoginRequiredMixin, View):
    """Отзывает публичную ссылку. Только POST с CSRF."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        try:
            revoke_share_link(request.user, document)
        except (PermissionDenied, ValueError) as exc:
            return JsonResponse({'status': 'error', 'error': str(exc)}, status=403)
        return JsonResponse({'status': 'ok'})


class DocumentMoveView(LoginRequiredMixin, View):
    """AJAX-перемещение документа при drag-and-drop на папку или раздел."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        folder_id = (request.POST.get('folder_id') or '').strip()
        section_id = (request.POST.get('section_id') or '').strip()
        allow_section_change = request.POST.get('allow_section_change') in (
            '1', 'true', 'on',
        )

        try:
            if folder_id:
                folder = Folder.objects.filter(
                    project=document.project,
                    pk=folder_id,
                    is_deleted=False,
                ).first()
                if folder is None:
                    raise ValueError('Папка не найдена.')
                move_document(
                    request.user,
                    document,
                    folder,
                    allow_section_change=allow_section_change,
                )
            elif section_id:
                section = get_object_or_404(
                    get_accessible_sections(request.user, document.project),
                    pk=section_id,
                )
                # Спринт 7: сброс в корень СВОЕГО раздела (жест «вынести из
                # папки») разрешён без явного подтверждения — марка не меняется.
                # Кросс-разделный перенос требует allow_section_change=1
                # (кнопка «Сменить раздел» или confirm в JS при DnD).
                if section.pk != document.section_id and not allow_section_change:
                    raise ValueError(
                        "Смена раздела через обычное перемещение запрещена"
                    )
                move_document_to_section(request.user, document, section)
            else:
                move_document(
                    request.user,
                    document,
                    None,
                    allow_section_change=allow_section_change,
                )
        except PermissionDenied as exc:
            return _json_error(str(exc), ERROR_CODE_PERMISSION, 403)
        except ValidationError as exc:
            return _json_error(' '.join(exc.messages), ERROR_CODE_VALIDATION, 400)
        except ValueError as exc:
            return _json_error(str(exc), ERROR_CODE_INVALID, 400)

        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
            'folder_id': document.folder_id,
            'section_id': document.section_id,
        })


def _workflow_actions_payload(user, document):
    actions = document_actions(user, document)
    for action in actions:
        if action.get('kind') == 'internal':
            action['url'] = reverse(
                'storage:document_internal_status_update',
                args=[document.pk],
            )
        else:
            action['url'] = reverse(
                'storage:document_workflow',
                args=[document.pk],
            )
    return actions


class DocumentWorkflowView(LoginRequiredMixin, View):
    """Workflow зон ISO 19650 (Волна 3): «Подать на согласование» и т.д.

    POST action=submit_review|return_wip|publish|archive.
    Возвращает JSON с новой зоной/статусом и списком доступных действий —
    строка таблицы обновляется точечно, без перезагрузки.
    """

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        action = (request.POST.get('action') or '').strip()
        # Обоснование передаётся только если поле есть в форме: пустая
        # строка — явная попытка переопределения без обоснования (ValueError).
        override_justification = request.POST.get('override_justification')
        if override_justification is not None and not override_justification.strip():
            # Отдельный явный случай (решение владельца 21.12.2026):
            # переопределение без причины не применяется.
            return _json_error(
                OVERRIDE_JUSTIFICATION_REQUIRED, ERROR_CODE_VALIDATION, 400,
            )
        change_permission_id = (
            request.POST.get('change_permission_id') or ''
        ).strip() or None
        if change_permission_id is not None and not str(
            change_permission_id
        ).isdigit():
            return _json_error(
                'Неверное основание (РВИ)', ERROR_CODE_INVALID, 400,
            )
        try:
            transition_document_zone(
                request.user,
                document,
                action,
                override_justification=override_justification,
                change_permission=(
                    int(change_permission_id)
                    if change_permission_id is not None else None
                ),
            )
        except PermissionDenied as exc:
            return _json_error(str(exc), ERROR_CODE_PERMISSION, 403)
        except ValidationError as exc:
            return _json_error(' '.join(exc.messages), ERROR_CODE_VALIDATION, 400)
        except ValueError as exc:
            return _json_error(str(exc), ERROR_CODE_INVALID, 400)

        effective_zone = _effective_zone(document)
        zone_name = dict(Folder.ZONE_CHOICES).get(effective_zone, effective_zone)
        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
            'zone_code': effective_zone,
            'zone_name': zone_name,
            'status_code': document.status,
            'status_display': document.get_status_display(),
            'suitability_code': document.suitability_code,
            'suitability_display': document.get_suitability_code_display(),
            'internal_status': document.internal_status,
            'internal_display': document.get_internal_status_display(),
            'open_issues': _open_issues_count(document),
            'outcome_override': outcome_override_info(document),
            'message': '{} — {}'.format(document.code, zone_name),
            'actions': _workflow_actions_payload(request.user, document),
        })


class DocumentInternalStatusView(LoginRequiredMixin, View):
    """Выполнение внутреннего workflow-действия WIP-документа."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        action = (request.POST.get('action') or '').strip()
        override_justification = request.POST.get('override_justification')
        # B-4 (аудит 15.12.2026): проверка только там, где переопределение
        # действительно применяется, — иначе «send_to_review» с пустым
        # override_justification получал бы отказ про переопределение,
        # хотя итог это действие не меняет.
        if (
            action in OVERRIDE_INTERNAL_ACTIONS
            and override_justification is not None
            and not override_justification.strip()
        ):
            return _json_error(
                OVERRIDE_JUSTIFICATION_REQUIRED, ERROR_CODE_VALIDATION, 400,
            )
        try:
            update_internal_status(
                request.user,
                document,
                action,
                override_justification=override_justification,
            )
        except PermissionDenied as exc:
            return _json_error(str(exc), ERROR_CODE_PERMISSION, 403)
        except ValidationError as exc:
            return _json_error(' '.join(exc.messages), ERROR_CODE_VALIDATION, 400)
        except ValueError as exc:
            return _json_error(str(exc), ERROR_CODE_INVALID, 400)

        effective_zone = _effective_zone(document)
        zone_name = dict(Folder.ZONE_CHOICES).get(effective_zone, effective_zone)
        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
            'zone_code': effective_zone,
            'zone_name': zone_name,
            'status_code': document.status,
            'status_display': document.get_status_display(),
            'suitability_code': document.suitability_code,
            'suitability_display': document.get_suitability_code_display(),
            'internal_status': document.internal_status,
            'internal_display': document.get_internal_status_display(),
            'open_issues': _open_issues_count(document),
            'outcome_override': outcome_override_info(document),
            'message': '{} — {}'.format(document.code, zone_name),
            'actions': _workflow_actions_payload(request.user, document),
        })


class DocumentDeleteView(LoginRequiredMixin, View):
    """AJAX-отправка документа в корзину из контекстного меню."""

    def post(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user),
            pk=document_id,
            is_deleted=False,
        )
        try:
            delete_document(request.user, document)
        except PermissionDenied as exc:
            return _json_error(str(exc), ERROR_CODE_PERMISSION, 403)
        except ValueError as exc:
            return _json_error(str(exc), ERROR_CODE_INVALID, 400)
        return JsonResponse({
            'status': 'ok',
            'document_id': document.pk,
        })


class FolderMoveView(LoginRequiredMixin, View):
    """AJAX-перемещение папки в другую папку или раздел."""

    def post(self, request, folder_id):
        folder = get_object_or_404(
            Folder.objects.select_related('project', 'section', 'parent'),
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
            is_deleted=False,
        )
        parent_id = (request.POST.get('parent_id') or '').strip()
        section_id = (request.POST.get('section_id') or '').strip()
        allow_section_change = request.POST.get('allow_section_change') in (
            '1', 'true', 'on',
        )
        parent = None
        section = None

        try:
            if parent_id:
                parent = Folder.objects.filter(
                    project=folder.project,
                    pk=parent_id,
                    is_deleted=False,
                ).first()
                if parent is None:
                    raise ValueError('Целевая папка не найдена.')
            elif section_id:
                section = Section.objects.filter(
                    project=folder.project,
                    pk=section_id,
                ).first()
                if section is None:
                    raise ValueError('Целевой раздел не найден.')

            move_folder(
                request.user,
                folder,
                parent=parent,
                section=section,
                to_project_root=not parent_id and not section_id,
                allow_section_change=allow_section_change,
            )
        except PermissionDenied as exc:
            return _json_error(str(exc), ERROR_CODE_PERMISSION, 403)
        except ValueError as exc:
            return _json_error(str(exc), ERROR_CODE_INVALID, 400)

        return JsonResponse({
            'status': 'ok',
            'folder_id': folder.pk,
            'parent_id': folder.parent_id,
            'section_id': folder.section_id,
        })


class FolderReorderView(LoginRequiredMixin, View):
    """AJAX-переупорядочивание папок в дереве."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            updated = reorder_folders(
                request.user,
                project,
                request.POST.getlist('ids'),
            )
        except PermissionDenied as exc:
            return _json_error(str(exc), ERROR_CODE_PERMISSION, 403)
        return JsonResponse({'status': 'ok', 'updated': updated})


class DocumentBulkActionView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        document_ids = request.POST.getlist('document_ids')
        documents = list(
            get_accessible_documents(request.user).filter(
                project=project,
                pk__in=document_ids,
                is_deleted=False,
            )
        )
        if not documents:
            messages.error(request, 'Не выбраны документы.')
            return redirect('storage:project_detail', pk=project.pk)

        action = request.POST.get('action')
        try:
            if action == 'download':
                return _zip_documents(documents)
            if action == 'move':
                folder = None
                folder_id = request.POST.get('folder')
                if folder_id:
                    folder = Folder.objects.filter(
                        project=project,
                        pk=folder_id,
                        is_deleted=False,
                    ).first()
                    if folder is None:
                        raise ValueError('Папка не найдена.')
                move_documents(request.user, documents, folder)
                messages.success(request, f'Перемещено документов: {len(documents)}.')
            elif action == 'delete':
                delete_documents(request.user, documents)
                messages.success(request, f'В корзину отправлено: {len(documents)}.')
            else:
                messages.error(request, 'Неизвестное действие.')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))

        return redirect('storage:project_detail', pk=project.pk)


class TrashRestoreView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        item_type = request.POST.get('item_type')
        item_id = request.POST.get('item_id')
        try:
            if item_type == 'document':
                document = get_object_or_404(
                    Document,
                    pk=item_id,
                    project=project,
                    is_deleted=True,
                )
                restore_document(request.user, document)
            elif item_type == 'folder':
                folder = get_object_or_404(
                    Folder,
                    pk=item_id,
                    project=project,
                    is_deleted=True,
                )
                restore_folder(request.user, folder)
            else:
                raise ValueError('Неизвестный тип элемента корзины')
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Элемент восстановлен.')
        return redirect(f"{reverse('storage:project_detail', args=[project.pk])}?tab=trash")


class TrashClearView(LoginRequiredMixin, View):
    """Безвозвратная очистка корзины проекта (только администратор)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            result = empty_trash(request.user, project, LocalFileStorage())
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                'Корзина очищена: удалено документов — '
                f"{result['documents']}, папок — {result['folders']}.",
            )
        return redirect(f"{reverse('storage:project_detail', args=[project.pk])}?tab=trash")


class DocumentViewSaveView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )

        raw_widths = (request.POST.get('widths') or '').strip()
        widths = {}
        if raw_widths:
            try:
                widths = json.loads(raw_widths)
            except (TypeError, ValueError):
                messages.error(request, 'Некорректные ширины столбцов.')
                return redirect('storage:project_detail', pk=project.pk)

        config = {
            'columns': request.POST.getlist('columns'),
            'widths': widths,
            'filters': {
                'section': request.POST.get('section', ''),
                'doc_type': request.POST.get('doc_type', ''),
                'status': request.POST.get('status', ''),
            },
            'sort': request.POST.get('sort', ''),
        }

        try:
            view = save_document_view(
                user=request.user,
                project=project,
                name=request.POST.get('name', ''),
                config=config,
                is_shared=request.POST.get('is_shared') == 'on',
            )
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect('storage:project_detail', pk=project.pk)

        messages.success(request, f'Вид «{view.name}» сохранён.')
        project_url = reverse('storage:project_detail', args=[project.pk])
        return redirect(f'{project_url}?view={view.pk}')


class MembershipRoleUpdateView(LoginRequiredMixin, View):
    def post(self, request, project_id, membership_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            membership = get_project_membership(
                request.user,
                project,
                membership_id,
            )
            if membership is None:
                raise Http404("Участник проекта не найден")

            update_project_member_role(
                request.user,
                membership,
                request.POST.get('role', ''),
            )
        except PermissionDenied as exc:
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
            project_url = reverse('storage:project_detail', args=[project.pk])
            return redirect(f'{project_url}?tab=participants')

        messages.success(
            request,
            f'Роль участника {membership.user.get_full_name() or membership.user.username} обновлена.',
        )
        project_url = reverse('storage:project_detail', args=[project.pk])
        return redirect(f'{project_url}?tab=participants')
