"""Защищённая раздача MEDIA (аудит 2026-12-20, B-1).

Раньше ``urls.py`` подключал ``static(settings.MEDIA_URL, ...)`` —
``django.views.static.serve`` без какой-либо аутентификации. При nginx,
который проксирует ``/media/`` на Django (а не отдаёт сам), все файлы
хранилища — версии документов, маркапы замечаний, скриншоты обратной
связи, вложения заданий, подлинники РВИ, вложения и оригиналы писем —
были доступны анониму по предсказуемому пути ``/media/documents/<год>/<месяц>/<имя>``.
Файл ``deploy/nginx.conf`` с ``location /media/ internal`` закрывал это
только в одном конкретном развёртывании и одновременно ломал легитимные
картинки UI (логотип, маркапы) — ``X-Accel-Redirect`` в коде не используется.

Теперь медиа отдаёт эта вьюха: вход обязателен, каждый префикс хранилища
сопоставлен своей модели и своей проверке прав (те же правила, что у
HTML-страниц и download-вьюх). Неизвестный префикс и запись без объекта —
404: несуществующий файл неотличим от «нет доступа». В dev это работает
так же (пользователь залогинен), отдельный ветвления по DEBUG нет.

Пути файлов ``..``/null-байты отсекаются до обращений к БД; выдача —
``FileResponse`` поверх ``FileField.open()`` (имя файла приходит из БД,
не из URL).
"""

import logging

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.views.decorators.http import require_GET

from issues.models import Issue
from storage.domain.models import (
    ChangePermissionOriginal,
    Company,
    DesignTaskAttachment,
    DocumentVersion,
    Feedback,
)
from storage.domain.services.access import (
    _check_company_access,
    _is_project_gip,
    get_accessible_projects,
)
from storage.domain.services.permissions import check_read_permission

logger = logging.getLogger(__name__)


def _clean_path(file_path: str) -> str:
    """Путь внутри MEDIA без ``..``/null-байтов; иначе — отказ (Http404)."""
    if not file_path or '\x00' in file_path or file_path.endswith('/'):
        raise Http404('Файл не найден')
    if any(part == '..' for part in file_path.split('/')):
        raise Http404('Файл не найден')
    return file_path


def _serve(
    file_field,
    as_attachment: bool = False,
    filename: str | None = None,
    content_type: str | None = None,
):
    """Файл по пути из БД; потерян на диске — 404 (не 500)."""
    if not file_field:
        raise Http404('Файл не найден')
    try:
        stream = file_field.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('Файл недоступен') from None
    return FileResponse(
        stream,
        as_attachment=as_attachment,
        filename=filename,
        content_type=content_type,
    )


def _document_version(request, file_path: str):
    """Версия документа: права чтения документа (check_read_permission)."""
    version = (
        DocumentVersion.objects
        .select_related('document__project__company', 'document__section')
        .filter(file=file_path)
        .first()
    )
    if version is None:
        raise Http404('Файл не найден')
    if not check_read_permission(request.user, version.document):
        raise Http404('Файл не найден')
    return _serve(version.file)


def _issue_crop(request, file_path: str):
    """Маркап замечания: права чтения документа замечания."""
    issue = (
        Issue.objects
        .select_related('document__project__company', 'document__section')
        .filter(crop_image=file_path)
        .first()
    )
    if issue is None:
        raise Http404('Файл не найден')
    if not check_read_permission(request.user, issue.document):
        raise Http404('Файл не найден')
    return _serve(issue.crop_image)


def _feedback_screenshot(request, file_path: str):
    """Скриншот обратной связи: автор или админ компании обращения."""
    feedback = (
        Feedback.objects
        .select_related('company', 'author')
        .filter(screenshot=file_path)
        .first()
    )
    if feedback is None:
        raise Http404('Файл не найден')
    user = request.user
    is_author = feedback.author_id == user.pk
    is_company_admin = (
        feedback.company_id is not None
        and _check_company_access(user, feedback.company_id)
        and getattr(getattr(user, 'userprofile', None), 'role', '') == 'admin'
    )
    if not (is_author or is_company_admin or user.is_superuser):
        raise Http404('Файл не найден')
    return _serve(feedback.screenshot)


def _task_attachment(request, file_path: str):
    """Вложение задания: участник проекта (вкладка «Задания» открыта всем участникам)."""
    attachment = (
        DesignTaskAttachment.objects
        .select_related('task__project__company')
        .filter(file=file_path)
        .first()
    )
    if attachment is None:
        raise Http404('Файл не найден')
    user = request.user
    project = attachment.task.project
    if user.is_superuser:
        return _serve(attachment.file)
    # Та же граница компании, что у HTML-карточки задания (_get_task:
    # get_accessible_projects). Без неё роль manager/gip/admin любой
    # компании открывала вложения чужого проекта по прямому URL.
    if not get_accessible_projects(user).filter(pk=project.pk).exists():
        raise Http404('Файл не найден')
    profile = getattr(user, 'userprofile', None)
    is_staff_role = profile is not None and profile.role in (
        'manager', 'gip', 'admin',
    )
    is_member = project.memberships.filter(user=user).exists()
    is_gip = _is_project_gip(user, project)
    if not (is_member or is_gip or is_staff_role):
        raise Http404('Файл не найден')
    return _serve(attachment.file)


def _change_permission_original(request, file_path: str):
    """Подлинник РВИ (архив организации): Руководитель/админ организации,
    ГИП проекта РВИ или superuser — та же видимость, что у реестра РВИ."""
    original = (
        ChangePermissionOriginal.objects
        .select_related('permission__project__company', 'permission__project')
        .filter(file=file_path)
        .first()
    )
    if original is None:
        raise Http404('Файл не найден')
    user = request.user
    permission = original.permission
    profile = getattr(user, 'userprofile', None)
    is_manager = profile is not None and profile.role == 'manager' and (
        _check_company_access(user, permission.project.company_id)
    )
    is_admin = profile is not None and profile.role == 'admin' and (
        _check_company_access(user, permission.project.company_id)
    )
    if not (is_manager or is_admin or _is_project_gip(user, permission.project) or user.is_superuser):
        raise Http404('Файл не найден')
    return _serve(original.file)


def _company_logo(request, file_path: str):
    """Логотип компании — брендинг, любой аутентифицированный (в топбаре)."""
    company = Company.objects.filter(logo=file_path).first()
    if company is None:
        raise Http404('Файл не найден')
    return _serve(company.logo)


def _mail_raw(request, file_path: str):
    """Оригинал письма К10: правила видимости ``visible_emails`` (как .eml-выдача)."""
    from mail.domain.services import visible_emails

    email = visible_emails(request.user).filter(raw_file=file_path).first()
    if email is None:
        raise Http404('Файл не найден')
    return _serve(email.raw_file, content_type='message/rfc822')


def _mail_attachment(request, file_path: str):
    """Вложение письма К10: то же правило, что ``MailAttachmentDownloadView``."""
    from mail.domain.models import EmailAttachment
    from mail.domain.services import visible_emails

    attachment = (
        EmailAttachment.objects
        .select_related('incoming_email__company')
        .filter(file=file_path, incoming_email__in=visible_emails(request.user))
        .first()
    )
    if attachment is None:
        raise Http404('Файл не найден')
    return _serve(attachment.file, as_attachment=True, filename=attachment.filename)


# Префикс хранилища → проверка прав. Новый upload_to добавляется сюда,
# иначе его файлы будут недоступны (fail-closed: 404).
_MEDIA_CHECKS = (
    ('documents/', _document_version),
    ('issues/crops/', _issue_crop),
    ('feedback/screenshots/', _feedback_screenshot),
    ('design_tasks/attachments/', _task_attachment),
    ('change_permission_originals/', _change_permission_original),
    ('company_logos/', _company_logo),
    ('mail/raw/', _mail_raw),
    ('mail/attachments/', _mail_attachment),
)


@login_required
@require_GET
def protected_media(request, file_path: str):
    """``GET /media/<путь>`` — файл хранилища после проверки прав."""
    file_path = _clean_path(file_path)
    for prefix, checker in _MEDIA_CHECKS:
        if file_path.startswith(prefix):
            try:
                return checker(request, file_path)
            except PermissionDenied:
                raise Http404('Файл не найден') from None
    raise Http404('Файл не найден')


__all__ = ['protected_media']
