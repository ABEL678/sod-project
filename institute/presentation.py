"""Представление находок для HTMX-панели (S-17): ссылки, подписи, OCR.

Только чтение и форматирование; права/данные — ``institute.domain.access``.
Недостающие значения показываются как «нет данных», неподтверждённые поля
не подставляются.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.urls import reverse

from institute.domain import access
from institute.domain.decision_models import FindingDecision
from institute.domain.services.decisions import get_finding_decisions

NO_DATA = 'нет данных'


def _issue_page(finding):
    issue = finding.issue
    if issue is not None and issue.page_number:
        return issue.page_number, True
    if finding.page_number:
        return finding.page_number, False
    return None, False


def viewer_url(finding) -> str:
    """URL PDF-вьювера на странице замечания/версии (существующий viewer).

    ``storage:document_detail`` понимает ``?version=<id>&page=N`` и
    ``#issue-<id>`` (подсветка замечания на странице). Для находки со
    ссылкой на ``Issue`` берётся ``Issue.page_number`` и якорь замечания;
    для находки вне замечания — страница версии ``Finding.page_number``;
    если страницы нет — вьювер откроет документ без перехода.
    """
    task = finding.task
    url = reverse('storage:document_detail', args=[task.document_id])
    page, anchor_issue = _issue_page(finding)
    params = {'version': task.version_id}
    if page:
        params['page'] = int(page)
    suffix = ''
    if anchor_issue and finding.issue_id:
        suffix = f'#issue-{finding.issue_id}'
    return f'{url}?{urlencode(params)}{suffix}'


def task_viewer_url(task) -> str:
    """URL карточки документа для конкретной версии задачи (без страницы)."""
    url = reverse('storage:document_detail', args=[task.document_id])
    return f'{url}?{urlencode({"version": task.version_id})}'


def ocr_display(finding) -> str:
    """Уверенность OCR: NULL — честное «нет данных», не догадка."""
    if finding.ocr_confidence is None:
        return NO_DATA
    return f'{finding.ocr_confidence:.2f}'


def finding_presentation(user, finding, decisions=None) -> dict:
    """Контекст карточки находки: доступность решения, журнал, ссылки."""
    if decisions is None:
        decisions = list(get_finding_decisions(finding))
    latest = decisions[0] if decisions else None
    return {
        'finding': finding,
        'viewer_url': viewer_url(finding),
        'can_decide': access.can_decide_finding(user, finding),
        'decisions': decisions,
        'latest_decision': latest,
        'ocr_display': ocr_display(finding),
        'decision_choices': FindingDecision.choices,
        'decision_error': '',
        'submitted_decision': '',
        'submitted_comment': '',
    }
