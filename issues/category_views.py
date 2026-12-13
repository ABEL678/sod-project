"""Правка категории замечания (решение владельца о категориях).

Вынесено из ``issues/views.py`` отдельным модулем: файл views уже превышает
лимит 800 строк, новая логика добавляется сюда, а не в него.

Категория — самостоятельный признак замечания, дополняющий блокирующий флаг;
связь «категория → блокирует» живёт в
``issues.remark_categories.is_blocking_by_category`` (предварительное
соглашение, ждёт подтверждения владельца).
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views import View

from storage.domain.services import (
    check_read_permission,
    get_accessible_documents,
)

from issues.models import Issue
from issues.services import set_issue_category


class IssueCategoryUpdateView(View):
    """Смена категории замечания (POST ``category`` + необязательное обоснование).

    Право и последствия — ``issues.services.set_issue_category``: смена
    категории пересчитывает блокирующий признак по предварительному
    соглашению и, если признак изменился, пишет ``IssueFlagLog``.
    """

    def post(self, request, issue_id):
        if not request.user.is_authenticated:
            return HttpResponseForbidden('Требуется авторизация')

        issues = Issue.objects.select_related(
            'document', 'document__project', 'author', 'assignee',
        ).filter(document__in=get_accessible_documents(request.user))
        issue = get_object_or_404(issues, pk=issue_id)
        if not check_read_permission(request.user, issue.document):
            return HttpResponseForbidden('Нет доступа к замечанию')

        category = (request.POST.get('category') or '').strip()
        is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'
        try:
            set_issue_category(
                request.user,
                issue,
                category,
                request.POST.get('justification', ''),
            )
        except PermissionDenied as exc:
            if is_ajax:
                return JsonResponse({'error': str(exc)}, status=403)
            return HttpResponseForbidden(str(exc))
        except ValueError as exc:
            if is_ajax:
                return JsonResponse({'error': str(exc)}, status=400)
            messages.error(request, str(exc))
            return redirect(
                'storage:document_detail', pk=issue.document_id,
            )

        if is_ajax:
            return JsonResponse({
                'status': 'ok',
                'category': issue.category,
                'category_label': issue.get_category_display()
                if issue.category else 'категория не указана',
                'is_blocking': bool(issue.is_blocking),
            })

        messages.success(request, 'Категория замечания обновлена.')
        return redirect('storage:document_detail', pk=issue.document_id)
