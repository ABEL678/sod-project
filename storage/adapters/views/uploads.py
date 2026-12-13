"""Загрузка, скачивание и выгрузка: AJAX-загрузка, PDF с замечаниями, ведомость.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

import uuid
from io import BytesIO

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseForbidden,
    HttpResponseGone,
    HttpResponseNotFound,
    JsonResponse,
)
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.views import View
from openpyxl import Workbook
from openpyxl.styles import Font

from storage.domain.models import (
    ChangePermission,
    DesignTask,
    Document,
    DocumentVersion,
    Folder,
    RfiTask,
    Section,
)
from storage.domain.services import (
    check_read_permission,
    export_pdf_with_issues,
    get_accessible_documents,
    get_accessible_projects,
    get_user_company,
    upload_document,
)

from issues.models import Issue

from .common import _remember_document


class DocumentUploadAjaxView(LoginRequiredMixin, View):
    def handle_no_permission(self):
        return JsonResponse({'error': 'Требуется авторизация'}, status=403)

    def post(self, request, project_id):
        project = get_accessible_projects(request.user).filter(pk=project_id).first()
        if project is None:
            return JsonResponse({'error': 'Проект не найден'}, status=404)

        section_id = request.POST.get('section_id')
        folder_id = request.POST.get('folder_id')
        file = request.FILES.get('file')
        if file is None:
            return JsonResponse({'error': 'Файл не выбран'}, status=400)

        folder = None
        if folder_id:
            folder = Folder.objects.filter(
                project=project,
                pk=folder_id,
                is_deleted=False,
            ).first()
            if folder is None:
                return JsonResponse({'error': 'Папка не найдена'}, status=400)

        if folder is not None and folder.section_id is not None:
            section = folder.section
            if section_id and str(section.pk) != str(section_id):
                return JsonResponse(
                    {'error': 'Раздел не совпадает с разделом папки'},
                    status=400,
                )
        else:
            if not section_id:
                return JsonResponse({'error': 'Не выбран раздел'}, status=400)
            try:
                section = Section.objects.get(
                    pk=section_id,
                    project__company=project.company,
                )
            except (Section.DoesNotExist, ValueError, TypeError):
                return JsonResponse({'error': 'Раздел не найден'}, status=400)

        if folder is not None and folder.project_id != project.pk:
            return JsonResponse({'error': 'Папка не найдена'}, status=400)

        code = (request.POST.get('code') or '').strip()
        name = (request.POST.get('name') or file.name).strip()
        # UI-аудит (треб. 2.1/3.1): пустые code/doc_type разрешены —
        # upload_document сгенерирует шифр по ГОСТ Р 21.101 и определит
        # тип по расширению файла.
        doc_type = (request.POST.get('doc_type') or '').strip()

        # §3.5: архивный раздел — факт, а не рабочий раздел. **Новый** документ
        # в него не заводится (иначе архив снова ведёт себя как активный), а
        # новая версия существующего документа архивного раздела — законная
        # работа с фактами: раздел и код у неё уже заданы документом.
        if section.state != Section.STATE_ACTIVE:
            already_exists = bool(code) and Document.objects.filter(
                project=project,
                section=section,
                code=code,
            ).exists()
            if not already_exists:
                return JsonResponse(
                    {'error': 'Раздел в архиве: загрузка нового документа запрещена'},
                    status=400,
                )

        # SPEC 2.0, волна 0, п. 5: причина версии из формы. Источник
        # передаётся строкой «<тип>:<id>» и проверяется на принадлежность
        # проекту (issue — через документ), чтобы нельзя было сослаться
        # на чужой объект.
        reason_type = (request.POST.get('reason_type') or 'other').strip()
        reason_text = (request.POST.get('reason_text') or '').strip()
        affected_sheets = (request.POST.get('affected_sheets') or '').strip()
        # Р20-v2 (решение владельца 16.12.2026): заполнять реестр листов при
        # загрузке новой версии обязательно — там, где реестр ведётся. Состав
        # листов версии передаётся полем «version_sheets»; отказ приходит из
        # домена с причиной (для «В работе» и первой версии реестр не нужен).
        version_sheets = (request.POST.get('version_sheets') or '').strip()
        change_permission = None
        raw_change_permission = (
            request.POST.get('change_permission_id') or ''
        ).strip()
        if raw_change_permission:
            if not raw_change_permission.isdigit():
                return JsonResponse(
                    {'error': 'Неверное основание изменения (РВИ)'},
                    status=400,
                )
            change_permission = (
                ChangePermission.objects
                .filter(pk=raw_change_permission, project=project)
                .first()
            )
            if change_permission is None:
                return JsonResponse(
                    {'error': 'Основание изменения (РВИ) не найдено'},
                    status=400,
                )
        reason_object = None
        raw_reason_object = (request.POST.get('reason_object') or '').strip()
        if raw_reason_object:
            source_type, _, source_id = raw_reason_object.partition(':')
            if not source_id.isdigit():
                return JsonResponse({'error': 'Неверный источник причины'}, status=400)
            source_querysets = {
                'issue': Issue.objects.filter(
                    document__project=project,
                    document__is_deleted=False,
                ),
                'task': DesignTask.objects.filter(project=project),
                'rfi': RfiTask.objects.filter(project=project),
            }
            source_queryset = source_querysets.get(source_type)
            if source_queryset is None:
                return JsonResponse({'error': 'Неверный источник причины'}, status=400)
            reason_object = source_queryset.filter(pk=int(source_id)).first()
            if reason_object is None:
                return JsonResponse({'error': 'Источник причины не найден'}, status=400)
            if source_type != reason_type:
                return JsonResponse(
                    {'error': 'Источник причины не соответствует типу'},
                    status=400,
                )

        try:
            version = upload_document(
                user=request.user,
                project=project,
                section=section,
                code=code,
                name=name,
                doc_type=doc_type,
                file=file,
                comment=request.POST.get('comment', ''),
                folder=folder,
                reason_type=reason_type,
                reason_object=reason_object,
                reason_text=reason_text,
                affected_sheets=affected_sheets,
                change_permission=change_permission,
                version_sheets=version_sheets,
                require_sheet_registry=True,
            )
        except ValidationError as exc:
            return JsonResponse(
                {'error': ' '.join(exc.messages)},
                status=400,
            )
        except (PermissionDenied, ValueError) as exc:
            return JsonResponse({'error': str(exc)}, status=400)

        response = JsonResponse({
            'status': 'ok',
            'version': version.version_number,
        })
        response['X-Document-Id'] = str(version.document_id)
        return response


class DocumentDownloadView(View):
    def get(self, request, version_id):
        share_token = (request.GET.get('share') or '').strip()
        versions = DocumentVersion.objects.select_related('document__project').filter(
            document__is_deleted=False,
        )

        if share_token:
            try:
                token = uuid.UUID(share_token)
            except (TypeError, ValueError, AttributeError):
                raise Http404
            version = versions.filter(
                pk=version_id,
                document__public_link_token=token,
            ).first()
            if version is None:
                raise Http404
            # Аудит 6.0: share-ссылка публикует согласованную версию —
            # токен действует только на текущую версию документа, иначе
            # по ссылке утекали WIP-версии (/download/<любой version_id>/).
            if version.document.current_version_id != version.pk:
                raise Http404
            expires_at = version.document.public_link_expires_at
            if expires_at is None or expires_at <= timezone.now():
                return HttpResponseGone('Срок действия ссылки истек')
        else:
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if not request.user.is_superuser:
                company = get_user_company(request.user)
                if company is None:
                    return HttpResponseForbidden('Нет прав на скачивание файла')
                versions = versions.filter(document__project__company=company)

            version = get_object_or_404(versions, pk=version_id)
            if not check_read_permission(request.user, version.document):
                return HttpResponseForbidden('Нет прав на скачивание файла')

        _remember_document(request, version.document_id)

        if not version.file:
            return HttpResponseNotFound('Файл не найден')

        try:
            file_handle = version.file.open('rb')
        except FileNotFoundError:
            return HttpResponseNotFound('Файл не найден')

        filename = version.file.name.rsplit('/', 1)[-1]
        # Спринт 5: отдаём файл под осмысленным именем из шифра документа;
        # get_valid_filename обезвреживает кавычки/переносы строк из кода.
        extension = filename.rsplit('.', 1)[-1] if '.' in filename else 'pdf'
        download_name = get_valid_filename(
            f'{version.document.code}.{extension}'
        )
        return FileResponse(file_handle, as_attachment=True, filename=download_name)


@login_required
def document_pdf_with_issues(request, document_id):
    document = get_object_or_404(
        get_accessible_documents(request.user).select_related('current_version'),
        pk=document_id,
    )
    try:
        pdf_bytes = export_pdf_with_issues(request.user, document)
    except PermissionDenied as exc:
        return HttpResponseForbidden(str(exc))
    except (ValueError, FileNotFoundError) as exc:
        return HttpResponseNotFound(str(exc))

    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="{get_valid_filename(document.code)}.pdf"'
    )
    return response


class ExportVedomostView(LoginRequiredMixin, View):
    def get(self, request, project_id):
        project = get_object_or_404(get_accessible_projects(request.user), pk=project_id)

        documents = get_accessible_documents(request.user).filter(project=project).select_related(
            'section',
            'current_version',
            'current_version__uploaded_by',
        ).order_by('section__order', 'code')

        section_id = request.GET.get('section_id')
        if section_id:
            try:
                documents = documents.filter(section_id=int(section_id))
            except (TypeError, ValueError):
                return HttpResponseBadRequest('Неверный идентификатор раздела')

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Ведомость'

        sheet.append(['Шифр', 'Название', 'Тип', 'Версия', 'Дата', 'Автор'])
        for cell in sheet[1]:
            cell.font = Font(bold=True)

        for row, document in enumerate(documents, start=2):
            version = document.current_version

            sheet.cell(row=row, column=1, value=document.code)

            name_cell = sheet.cell(row=row, column=2, value=document.name)
            if version is not None:
                download_url = request.build_absolute_uri(
                    reverse('storage:document_download', args=[version.pk])
                )
                name_cell.hyperlink = download_url
                name_cell.font = Font(color='0563C1', underline='single')

            sheet.cell(row=row, column=3, value=document.get_doc_type_display())
            sheet.cell(row=row, column=4, value=version.version_number if version else '-')
            sheet.cell(
                row=row,
                column=5,
                value=self._format_datetime(version.uploaded_at if version else None),
            )
            sheet.cell(row=row, column=6, value=self._format_author(version))

        for column, width in {'A': 18, 'B': 40, 'C': 22, 'D': 10, 'E': 18, 'F': 24}.items():
            sheet.column_dimensions[column].width = width

        buffer = BytesIO()
        workbook.save(buffer)
        buffer.seek(0)

        return FileResponse(
            buffer,
            as_attachment=True,
            filename='vedomost.xlsx',
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

    @staticmethod
    def _format_datetime(value):
        if value is None:
            return ''
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime('%d.%m.%Y %H:%M')

    @staticmethod
    def _format_author(version):
        if version is None:
            return ''
        return version.uploaded_by.get_full_name() or version.uploaded_by.username
