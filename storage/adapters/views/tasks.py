"""Задания: создание, выдача, карточка, карточки-миксины, дашборд ГИПа и экспорт.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

from datetime import date

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from storage.domain.models import (
    DesignTask,
    DesignTaskAttachment,
    Section,
    TaskTemplate,
)
from storage.domain.services import (
    can_view_all_tasks,
    create_task,
    get_accessible_projects,
    get_readable_documents,
    get_sections_with_counts,
    get_selectable_sections,
    issue_task,
    ru_plural,
)

from .common import TASK_STATUS_BADGES


def _can_issue_task(user, project):
    """Может ли пользователь выдавать задания в проекте (спека 4.1–4.2).

    Не зависит от наличия разделов — проверяет только роль пользователя
    и его связь с проектом.
    """
    if user.is_superuser:
        return True
    profile = getattr(user, 'userprofile', None)
    if profile is not None and profile.role == 'admin':
        return True
    return project.memberships.filter(user=user, role_in_project='gip').exists()


class TaskCreateView(LoginRequiredMixin, View):
    """Форма создания задания (спека 4.2, Этап 3).

    GET — обычная HTML-форма (без HTMX по условию Этапа 3). POST —
    create_task: права и проверки разделов остаются в сервисе, вьюха
    только разбирает ввод и показывает ошибки. Кнопка «Выдать» создаёт
    задание и сразу переводит его в ISSUED через issue_task.
    """

    template_name = 'storage/task_form.html'

    def _get_project(self, request, project_id):
        return get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )

    def _project_sections(self, request, project):
        """Разделы проекта для формы — как во вкладке «Задания».

        get_sections_with_counts исключает сервисный COMMON: задания
        выдаются между смежными проектными разделами (спека 2.1). Архивные
        разделы в выбор не попадают (§3.5, ``get_selectable_sections``):
        архив — факт, а не рабочий раздел, но из чтения он не исчезает.
        """
        selectable = set(
            get_selectable_sections(request.user, project).values_list(
                'pk', flat=True,
            )
        )
        return [
            section for section in get_sections_with_counts(request.user, project)
            if section.pk in selectable
        ]

    def _form_context(self, request, project, form_data=None, errors=None):
        """Разделы, участники, шаблоны + сохранённый ввод при ошибках."""
        # Для тех, у кого есть право на выдачу — показываем все разделы
        # проекта (без COMMON). get_sections_with_counts может вернуть
        # пусто из-за get_accessible_sections, поэтому берём напрямую.
        if _can_issue_task(request.user, project):
            sections = list(
                Section.objects.filter(
                    project=project,
                    state=Section.STATE_ACTIVE,
                ).exclude(
                    code='COMMON'
                ).order_by('code', 'name')
            )
        else:
            sections = self._project_sections(request, project)
        writable_sections = sections
        # Исполнители — участники проекта (спека 4.2) плюс ГИП проекта,
        # даже если он не заведён в участники. Прямое чтение memberships:
        # список нужен любому автору с write-доступом к своему разделу,
        # а list_project_participants разрешён только ГИПу/админу.
        # Права на само создание всё равно проверяет create_task.
        members = (
            project.memberships.select_related('user')
            .order_by('user__last_name', 'user__first_name', 'user__username')
        )
        assignee_choices = []
        seen_ids = set()
        for membership in members:
            if membership.user_id in seen_ids:
                continue
            seen_ids.add(membership.user_id)
            assignee_choices.append(membership.user)
        gip = project.gip
        if gip is not None and gip.pk not in seen_ids:
            assignee_choices.append(gip)

        return {
            'project': project,
            'writable_sections': writable_sections,
            'all_sections': sections,
            'assignee_choices': assignee_choices,
            'task_templates': TaskTemplate.objects.filter(
                company=project.company, is_active=True,
            ).order_by('title'),
            'priority_choices': DesignTask.Priority.choices,
            'form_data': form_data or {},
            'errors': errors or [],
        }

    def get(self, request, project_id):
        project = self._get_project(request, project_id)
        if not _can_issue_task(request.user, project):
            messages.error(
                request,
                'У вас нет прав на выдачу заданий в этом проекте.',
            )
            return redirect(
                reverse('storage:project_detail', args=[project.pk])
                + '?tab=tasks'
            )
        return render(
            request, self.template_name, self._form_context(request, project),
        )

    def _section_or_none(self, project, raw_id):
        """Раздел проекта по id из формы; чужой/битый id → None."""
        if raw_id and str(raw_id).isdigit():
            return Section.objects.filter(project=project, pk=raw_id).first()
        return None

    def _resolve_input(self, project, form_data):
        """Разбор ввода формы. Возвращает (cleaned, errors)."""
        errors = []
        cleaned = {}

        source = self._section_or_none(project, form_data['source_section'])
        if source is None:
            errors.append(
                'Выберите раздел-источник (доступен только раздел '
                'с правом записи).'
            )
        target = self._section_or_none(project, form_data['target_section'])
        if target is None:
            errors.append('Выберите раздел-цель проекта.')
        cleaned['source_section'] = source
        cleaned['target_section'] = target

        title = (form_data['title'] or '').strip()
        if not title:
            errors.append('Укажите краткое название задания.')
        elif len(title) > 255:
            errors.append('Название не должно превышать 255 символов.')
        cleaned['title'] = title

        description = (form_data['description'] or '').strip()
        if not description:
            errors.append('Опишите суть задания.')
        cleaned['description'] = description

        due_date = None
        raw_due = (form_data['due_date'] or '').strip()
        if raw_due:
            try:
                due_date = date.fromisoformat(raw_due)
            except ValueError:
                errors.append('Некорректный формат срока.')
        cleaned['due_date'] = due_date

        assignee = None
        raw_assignee = (form_data['assignee'] or '').strip()
        if raw_assignee:
            candidate = None
            if str(raw_assignee).isdigit():
                candidate = get_user_model().objects.filter(pk=raw_assignee).first()
            if candidate is None or not project.memberships.filter(user=candidate).exists():
                errors.append('Исполнитель должен быть участником проекта.')
            else:
                assignee = candidate
        cleaned['assignee'] = assignee

        template = None
        raw_template = (form_data['template'] or '').strip()
        if raw_template:
            if str(raw_template).isdigit():
                template = TaskTemplate.objects.filter(
                    company=project.company, pk=raw_template, is_active=True,
                ).first()
            if template is None:
                errors.append('Шаблон не найден.')
        cleaned['template'] = template

        priority = form_data['priority'] or 'normal'
        if priority not in DesignTask.Priority.values:
            errors.append(f'Неизвестный приоритет: {priority}')
        cleaned['priority'] = priority

        return cleaned, errors

    def post(self, request, project_id):
        project = self._get_project(request, project_id)
        form_data = {
            'source_section': request.POST.get('source_section', ''),
            'target_section': request.POST.get('target_section', ''),
            'title': request.POST.get('title', ''),
            'description': request.POST.get('description', ''),
            'due_date': request.POST.get('due_date', ''),
            'assignee': request.POST.get('assignee', ''),
            'template': request.POST.get('template', ''),
            'priority': request.POST.get('priority', 'normal'),
            'action': request.POST.get('action', 'draft'),
        }

        cleaned, errors = self._resolve_input(project, form_data)
        task = None
        if not errors:
            try:
                task = create_task(
                    request.user,
                    project,
                    cleaned['source_section'],
                    cleaned['target_section'],
                    title=cleaned['title'],
                    description=cleaned['description'],
                    due_date=cleaned['due_date'],
                    assignee=cleaned['assignee'],
                    template=cleaned['template'],
                    priority=cleaned['priority'],
                )
            except (PermissionDenied, ValueError, ValidationError) as exc:
                errors.append(str(exc))

        if errors:
            context = self._form_context(
                request, project, form_data=form_data, errors=errors,
            )
            return render(request, self.template_name, context, status=400)

        issue_failed = None
        if form_data['action'] == 'issue':
            try:
                issue_task(request.user, task)
            except (PermissionDenied, ValueError, ValidationError) as exc:
                # Черновик уже создан — сообщаем и оставляем его в списке.
                issue_failed = str(exc)

        if issue_failed is not None:
            messages.warning(
                request,
                f'Задание #{task.pk} сохранено как черновик, но выдать '
                f'не удалось: {issue_failed}',
            )
        elif form_data['action'] == 'issue':
            messages.success(request, f'Задание #{task.pk} выдано.')
        else:
            messages.success(
                request, f'Задание #{task.pk} сохранено как черновик.',
            )
        return redirect(
            reverse('storage:project_detail', args=[project.pk]) + '?tab=tasks'
        )


class TaskIssueActionView(LoginRequiredMixin, View):
    """Выдача черновика из списка заданий (колонка «Действия», Этап 3).

    Тонкая POST-вьюха над issue_task: права и статус проверяет сервис.
    Карточка задания с полным набором действий — Этап 4.3 (спека 4.3).
    """

    def post(self, request, project_id, task_id):
        project = get_object_or_404(
            get_accessible_projects(request.user), pk=project_id,
        )
        task = get_object_or_404(
            DesignTask.objects.filter(project=project), pk=task_id,
        )
        try:
            issue_task(request.user, task)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Задание #{task.pk} выдано.')
        return redirect(
            reverse('storage:project_detail', args=[project.pk]) + '?tab=tasks'
        )


# ============================================================================
# Этап 4 (спека 4.3): карточка задания
# ============================================================================

# Статусы, в которых живой дедлайн ещё «давит». Терминальные (ACCEPTED,
# CANCELLED) исключаются — тот же принцип, что у issue_extras для
# замечаний. Сам фильтр deadline_label переиспользовать нельзя: там
# ACTIVE_STATUSES — статусы Issue (NEW/IN_PROGRESS/DISCUSSION/REJECTED),
# с DesignTask совпадает только «IN_PROGRESS», поэтому бейдж показывался
# бы исключительно в работе. Аналог ниже — с Bootstrap-классами
# (новый CSS по условию Этапа 4 не добавляется).
TASK_DEADLINE_ACTIVE_STATUSES = frozenset({
    DesignTask.Status.DRAFT,
    DesignTask.Status.ISSUED,
    DesignTask.Status.IN_PROGRESS,
    DesignTask.Status.ON_HOLD,
    DesignTask.Status.COMPLETED,
    DesignTask.Status.REVIEW,
    DesignTask.Status.RETURNED,
})


def _design_task_deadline(task):
    """Живой дедлайн задания (спека 4.3): {'label', 'badge'} или None.

    «осталось N дней» / «срок сегодня» / «просрочено на N дней».
    Классы — только Bootstrap: просрочка красным, ≤3 дней жёлтым,
    остальное нейтральным. Плюрализация — сервис ru_plural (как в
    issue_extras, но для DesignTask). Флаг overdue — для иконки
    (bi-alarm-fill у просрочки) без изменения цвета в шаблоне.
    """
    due = task.due_date
    if due is None or task.status not in TASK_DEADLINE_ACTIVE_STATUSES:
        return None
    days = (due - timezone.localdate()).days
    if days > 0:
        label = f'осталось {days} {ru_plural(days, "день", "дня", "дней")}'
        badge = 'text-bg-warning' if days <= 3 else 'text-bg-secondary'
    elif days == 0:
        label, badge = 'срок сегодня', 'text-bg-warning'
    else:
        overdue_days = abs(days)
        label = (
            f'просрочено на {overdue_days} '
            f'{ru_plural(overdue_days, "день", "дня", "дней")}'
        )
        badge = 'text-bg-danger'
    return {'label': label, 'badge': badge, 'overdue': days < 0}


class _DesignTaskCardMixin:
    """Общий доступ к заданию проекта для вьюх карточки (спека 4.3).

    Проект — только из get_accessible_projects (чужой проект → 404),
    задание — только из этого проекта (чужое задание → 404). Права на
    конкретные действия проверяют сервисы; здесь только поиск объектов.
    """

    def _get_task(self):
        if not hasattr(self, '_task_cache'):
            project = get_object_or_404(
                get_accessible_projects(self.request.user),
                pk=self.kwargs['project_id'],
            )
            self._task_cache = get_object_or_404(
                DesignTask.objects.select_related(
                    'project', 'source_section', 'target_section',
                    'author', 'assignee', 'template', 'closed_by',
                ),
                pk=self.kwargs['task_id'],
                project=project,
            )
        return self._task_cache

    def _redirect_to_task(self, task):
        """После POST — назад на карточку (спека 4.3)."""
        return redirect('storage:task_detail', task.project_id, task.pk)


def _task_card_flags(user, task):
    """UI-флаги видимости кнопок и форм карточки (спека 4.3, Этап 4).

    Общий источник для TaskDetailView и HTMX-фрагментов действий:
    сами матрица переходов, права и условия (обязательный комментарий,
    output-вложение) проверяются сервисами update_task_status /
    add_task_attachment / toggle_checklist_item — здесь только
    подсказка «какие кнопки имеет смысл показать» для текущей роли
    и статуса. Значения согласованы с интерпретацией матрицы п. 3
    в сервисе: CANCELLED недоступен из финальных (ACCEPTED/CANCELLED),
    output — только в IN_PROGRESS.
    """
    is_author = task.author_id == user.pk
    is_assignee = task.assignee_id == user.pk
    can_manage = can_view_all_tasks(user, task.project)
    status = task.status
    is_final = status in (
        DesignTask.Status.ACCEPTED, DesignTask.Status.CANCELLED,
    )
    return {
        'is_author': is_author,
        'is_assignee': is_assignee,
        'can_manage': can_manage,
        'can_start_work': is_assignee and status in (
            DesignTask.Status.ISSUED, DesignTask.Status.RETURNED,
        ),
        'can_hold': is_assignee and status == DesignTask.Status.IN_PROGRESS,
        'can_resume': is_assignee and status == DesignTask.Status.ON_HOLD,
        'can_complete': is_assignee
        and status == DesignTask.Status.IN_PROGRESS,
        'can_send_review': (is_author or can_manage)
        and status == DesignTask.Status.COMPLETED,
        'can_review': (is_author or can_manage)
        and status == DesignTask.Status.REVIEW,
        'can_cancel': (is_author or can_manage) and not is_final,
        # Вложение input — автор/ГИП/админ (правило сервиса),
        # output — только исполнитель в статусе «В работе».
        'can_add_input': is_author or can_manage,
        'can_add_output': is_assignee
        and status == DesignTask.Status.IN_PROGRESS,
        'can_toggle_checklist': is_assignee or can_manage,
    }


def _task_attachments_context(user, task):
    """Списки вложений и справочник документов для фрагментов карточки.

    select_related убирает N+1 по document/uploaded_by; для свободных
    файлов показывается только имя файла, а не путь хранения.
    """
    attachments_by_kind = {}
    for kind in (DesignTaskAttachment.Kind.INPUT, DesignTaskAttachment.Kind.OUTPUT):
        kind_attachments = list(
            task.attachments.filter(kind=kind)
            .select_related('document', 'uploaded_by')
        )
        for attachment in kind_attachments:
            if attachment.file:
                attachment.file_name = attachment.file.name.rsplit(
                    '/', 1,
                )[-1]
        attachments_by_kind[kind] = kind_attachments
    return {
        'task': task,
        'project': task.project,
        'input_attachments': attachments_by_kind[
            DesignTaskAttachment.Kind.INPUT
        ],
        'output_attachments': attachments_by_kind[
            DesignTaskAttachment.Kind.OUTPUT
        ],
        'document_choices': get_readable_documents(
            user, task.project,
        ).order_by('code'),
    }


class TaskDetailView(LoginRequiredMixin, _DesignTaskCardMixin, View):
    """Карточка задания /projects/<id>/tasks/<task_id>/ (спека 4.3, Этап 4).

    GET — только чтение: шапка (заголовок, статус-бейдж, приоритет,
    живой дедлайн), блоки «Суть», «Входные данные», «Результат»,
    «Чек-лист», «История» и панель действий. Видимость кнопок —
    UI-подсказка по роли и текущему статусу: сама матрица переходов,
    права и условия (обязательный комментарий, output-вложение)
    проверяются сервисами update_task_status / add_task_attachment /
    toggle_checklist_item, дублировать матрицу во вьюхе запрещено.
    POST-действия — в TaskStatusActionView / TaskAttachmentActionView /
    TaskChecklistActionView.
    """

    template_name = 'storage/task_detail.html'
    deadline_partial = 'storage/_task_deadline.html'

    def get(self, request, *args, **kwargs):
        task = self._get_task()
        user = request.user

        # HTMX-поллинг живого дедлайна (аудит Этапа 4): шапка опрашивает
        # этот же URL с ?partial=deadline раз в 60 секунд и заменяет
        # только слот бейджа. Эндпоинт защищён тем же LoginRequiredMixin
        # и проверкой доступа к проекту в _get_task (чужой проект → 404).
        if request.GET.get('partial') == 'deadline':
            return render(request, self.deadline_partial, {
                'task': task,
                'deadline': _design_task_deadline(task),
            })

        flags = _task_card_flags(user, task)
        attachments_context = _task_attachments_context(user, task)

        # История: статусы в логе — CharField без choices (спека 2.2),
        # подписи и бейджи подставляем здесь, чтобы шаблон не собирал
        # их сам (тот же TASK_STATUS_BADGES, что в шапке и списке).
        status_labels = dict(DesignTask.Status.choices)
        status_logs = list(task.status_logs.select_related('changed_by'))
        for log in status_logs:
            log.old_label = status_labels.get(log.old_status, log.old_status)
            log.new_label = status_labels.get(log.new_status, log.new_status)
            log.old_badge = TASK_STATUS_BADGES.get(
                log.old_status, 'text-bg-secondary',
            )
            log.new_badge = TASK_STATUS_BADGES.get(
                log.new_status, 'text-bg-secondary',
            )

        checklist_items = list(task.checklist_items.order_by('id'))

        # Ф0.1 (ТЗ 4.0, R1): поле «Цикл» в карточке задания. Список
        # доступных циклов и права привязки — сервисы waves; заказчику
        # циклы недоступны, поэтому блок не собирается вовсе.
        from waves.domain.services import (
            can_assign_task_wave,
            can_view_cycles,
            waves_for_task_assignment,
        )

        task_cycles_visible = can_view_cycles(user, task.project)
        wave_options = (
            list(waves_for_task_assignment(task.project))
            if task_cycles_visible else []
        )

        # P-3 (Спека P3 п. 3): блок «Источники» — письма-источники задания
        # (EmailTaskLink) и черновик ответа «Re: …». Импорт на уровне
        # функции: storage не зависит от mail на уровне модуля.
        from mail.domain.services import can_convert_email

        email_sources = list(
            task.email_links.select_related(
                'incoming_email__email_account',
            ).order_by('pk')
        )
        reply_subject = ''
        if email_sources:
            source_subject = email_sources[0].incoming_email.subject or '(без темы)'
            reply_subject = (
                source_subject
                if source_subject.lower().startswith('re:')
                else f'Re: {source_subject}'
            )

        context = {
            'task': task,
            'project': task.project,
            'status_badge': TASK_STATUS_BADGES.get(
                task.status, 'text-bg-secondary',
            ),
            'deadline': _design_task_deadline(task),
            'input_attachments': attachments_context['input_attachments'],
            'output_attachments': attachments_context['output_attachments'],
            'document_choices': attachments_context['document_choices'],
            'checklist_items': checklist_items,
            'checklist_total': len(checklist_items),
            'checklist_done': sum(
                1 for item in checklist_items if item.is_done
            ),
            'status_logs': status_logs,
            'email_sources': email_sources,
            'can_reply_email': bool(email_sources) and can_convert_email(user),
            'reply_subject': reply_subject,
            # Ф0.1: блок «Цикл» карточки задания.
            'can_view_cycles': task_cycles_visible,
            'can_assign_wave': (
                task_cycles_visible
                and can_assign_task_wave(user, task)
            ),
            'wave_options': wave_options,
        }
        # Ф0.2 (спека 4.0 §2.2 п. 5): блок «Приёмка работы» — кнопки
        # «Принять работу» (руководитель группы раздела-цели, ГИП, админ)
        # и «Назначить исполнителя» (руководитель раздела-источника).
        from waves.adapters.section_views import task_section_work_context

        context.update(task_section_work_context(user, task))
        context.update(flags)
        return render(request, self.template_name, context)


# --- Этап 6 (спека 4.4): дашборд ГИПа -------------------------------------

# Причины попадания в таблицу «Требуют внимания» → бейдж и подпись.
# Классы — те же Bootstrap-бейджи, что и TASK_STATUS_BADGES (без нового CSS).
TASK_ATTENTION_BADGES = {
    'overdue': 'text-bg-danger',
    'review': 'text-bg-warning',
    'on_hold': 'text-bg-info',
    'blocked': 'text-bg-secondary',
}
TASK_ATTENTION_LABELS = {
    'overdue': 'Просрочено',
    'review': 'Ожидает проверки',
    'on_hold': 'На уточнении',
    'blocked': 'Блокировано замечанием',
}


def _safe_excel_value(value):
    """Защита от Formula Injection (как в реестре замечаний): строка,
    начинающаяся с =, +, - или @, экранируется апострофом."""
    if value is None:
        return ''
    if not isinstance(value, str):
        return value
    if value[:1] in ('=', '+', '-', '@'):
        return "'" + value
    return value
