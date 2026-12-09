"""POST-действия карточки задания: статус, вложения, чек-лист.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import render
from django.views import View

from storage.domain.models import (
    DesignTaskAttachment,
    DesignTaskChecklistItem,
    Document,
)
from storage.domain.services import (
    ALLOWED_UPLOAD_EXTENSIONS,
    add_task_attachment,
    update_task_status,
    toggle_checklist_item,
)

from .tasks import _DesignTaskCardMixin, _task_attachments_context, _task_card_flags


def _max_upload_size():
    """Действующий лимит размера загружаемого файла.

    Значение читается из пакета ``storage.adapters.views`` в момент
    проверки: тесты карточки задания подменяют
    ``storage.adapters.views.MAX_UPLOAD_SIZE`` мок-патчем, и перенос
    вьюхи в подмодуль не должен отвязывать патч от самой проверки
    (шаг ТД-2, по образцу ``_max_upload_size()`` в
    ``storage/domain/services/documents.py``, шаг ТД-1).
    """
    from storage.adapters import views as views_package

    return views_package.MAX_UPLOAD_SIZE


class TaskStatusActionView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """POST-смена статуса с карточки (спека 4.3, Этап 4).

    Тонкая вьюха над update_task_status: матрица переходов, права,
    обязательный комментарий и требование output-вложения остаются в
    сервисе. Ошибки сервиса показываются пользователю через messages;
    при ошибке статус не меняется. После успеха — redirect на карточку.
    """

    def post(self, request, *args, **kwargs):
        task = self._get_task()
        new_status = (request.POST.get('new_status') or '').strip()
        comment = request.POST.get('comment') or ''
        try:
            update_task_status(request.user, task, new_status, comment)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'Статус задания #{task.pk}: {task.get_status_display()}.',
            )
        return self._redirect_to_task(task)


class TaskAttachmentActionView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """POST-загрузка вложения input/output с карточки (спека 4.3, Этап 4).

    Тонкая вьюха над add_task_attachment: права по kind и статус для
    output проверяет сервис. Вьюха отвечает только за форму запроса:
    с карточки разрешены kind input/output (comment — не форма
    карточки), белый список расширений и лимит размера — те же
    константы, что у версий документов (ALLOWED_UPLOAD_EXTENSIONS /
    MAX_UPLOAD_SIZE). Поле document — опциональный select из
    документов проекта (вьюха проверяет принадлежность документу
    проекта; свободный файл — без привязки).

    HTMX: формы загрузки уходят hx-post'ом — в ответ отдаётся
    обновлённый фрагмент карточки вложений (_task_input_card.html /
    _task_output_card.html) с сообщением результата. Без HTMX —
    классический redirect с messages (прогрессивное улучшение).
    """

    input_fragment = 'storage/_task_input_card.html'
    output_fragment = 'storage/_task_output_card.html'

    def _fragment_response(self, request, task, kind, message, tags):
        """Фрагмент карточки вложений для HTMX-ответа."""
        context = _task_attachments_context(request.user, task)
        context.update(_task_card_flags(request.user, task))
        context['fragment_message'] = message
        context['fragment_message_tags'] = tags
        template = (
            self.input_fragment
            if kind == DesignTaskAttachment.Kind.INPUT
            else self.output_fragment
        )
        return render(request, template, context)

    def _validate_upload_file(self, file):
        """Расширение и размер — та же политика, что у версий документов."""
        filename = getattr(file, 'name', '') or ''
        extension = (
            filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        )
        if extension not in ALLOWED_UPLOAD_EXTENSIONS:
            raise ValueError(
                f"Формат «{extension or 'без расширения'}» не поддерживается. "
                "Разрешены: " + ', '.join(sorted(ALLOWED_UPLOAD_EXTENSIONS))
            )
        file_size = getattr(file, 'size', 0) or 0
        if file_size <= 0:
            raise ValueError("Файл пустой")
        max_upload_size = _max_upload_size()
        if file_size > max_upload_size:
            raise ValueError(
                f"Файл больше {max_upload_size // (1024 * 1024)} МБ — "
                "разбейте его или загрузите через обмен файлами"
            )

    def post(self, request, *args, **kwargs):
        task = self._get_task()
        kind = (request.POST.get('kind') or '').strip()
        is_htmx = bool(request.htmx)

        if kind not in (
            DesignTaskAttachment.Kind.INPUT,
            DesignTaskAttachment.Kind.OUTPUT,
        ):
            error = 'Недопустимый тип вложения для карточки задания.'
            if is_htmx:
                return self._fragment_response(request, task, kind, error, 'error')
            messages.error(request, error)
            return self._redirect_to_task(task)

        file = request.FILES.get('file')
        if file is not None:
            try:
                self._validate_upload_file(file)
            except ValueError as exc:
                if is_htmx:
                    return self._fragment_response(request, task, kind, str(exc), 'error')
                messages.error(request, str(exc))
                return self._redirect_to_task(task)

        document = None
        raw_document = (request.POST.get('document') or '').strip()
        if raw_document:
            document = Document.objects.filter(
                project_id=task.project_id,
                pk=raw_document,
                is_deleted=False,
            ).first() if raw_document.isdigit() else None
            if document is None:
                error = 'Документ не найден в этом проекте.'
                if is_htmx:
                    return self._fragment_response(request, task, kind, error, 'error')
                messages.error(
                    request, error,
                )
                return self._redirect_to_task(task)

        try:
            attachment = add_task_attachment(
                request.user,
                task,
                kind,
                document=document,
                file=file,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            if is_htmx:
                return self._fragment_response(request, task, kind, str(exc), 'error')
            messages.error(request, str(exc))
        else:
            kind_label = attachment.get_kind_display()
            message = f'{kind_label}: вложение добавлено.'
            if is_htmx:
                return self._fragment_response(request, task, kind, message, 'success')
            messages.success(request, message)
        return self._redirect_to_task(task)


class TaskChecklistActionView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """POST-переключение пункта чек-листа с карточки (спека 4.3, Этап 4).

    Тонкая вьюха над toggle_checklist_item: отмечать может только
    исполнитель (или ГИП/админ) — проверяет сервис.

    HTMX: чекбокс — hx-post форма, в ответ отдаётся обновлённый
    фрагмент чек-листа (_task_checklist.html) — мгновенное сохранение
    без перезагрузки страницы. Без HTMX — классический redirect с
    messages (прогрессивное улучшение).
    """

    fragment = 'storage/_task_checklist.html'

    def _fragment_response(self, request, task, message, tags):
        items = list(task.checklist_items.order_by('id'))
        context = {
            'task': task,
            'project': task.project,
            'checklist_items': items,
            'checklist_total': len(items),
            'checklist_done': sum(1 for item in items if item.is_done),
            'fragment_message': message,
            'fragment_message_tags': tags,
        }
        context.update(_task_card_flags(request.user, task))
        return render(request, self.fragment, context)

    def post(self, request, *args, **kwargs):
        task = self._get_task()
        is_htmx = bool(request.htmx)
        raw_item = (request.POST.get('item_id') or '').strip()
        item = None
        if raw_item.isdigit():
            item = DesignTaskChecklistItem.objects.filter(
                task=task, pk=raw_item,
            ).first()
        if item is None:
            error = 'Пункт чек-листа не найден.'
            if is_htmx:
                return self._fragment_response(request, task, error, 'error')
            messages.error(request, error)
            return self._redirect_to_task(task)

        try:
            toggle_checklist_item(request.user, item)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            if is_htmx:
                return self._fragment_response(request, task, str(exc), 'error')
            messages.error(request, str(exc))
        else:
            state = 'отмечен' if item.is_done else 'снят'
            message = f'Пункт «{item.text}» {state}.'
            if is_htmx:
                return self._fragment_response(request, task, message, 'success')
            messages.success(request, message)
        return self._redirect_to_task(task)
