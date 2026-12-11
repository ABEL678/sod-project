"""Вьюхи предъявляемого комплекта и контроля готовности (пакет Ф0.2).

Спека 4.0, §2.2 п. 5: блок «Комплекты» в карточке цикла, карточка
комплекта (состав, чек-лист контроля готовности с кнопками **по
правам**, блок «Замечания комплекта», кнопка «Готов» с отказом при
неполном гейте).

Вьюхи тонкие: права и инварианты — в ``waves.domain.increments``
(``create_increment``, ``add_item``, ``remove_item``, ``set_dod_item``,
``mark_ready``, ``delete_draft_increment``), матрица прав пункта гейта —
``can_close_dod_item``. Здесь только доступ к объектам, разбор ввода и
тексты сообщений.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from storage.domain.models import DocumentVersion
from storage.domain.services import get_accessible_projects

from waves.adapters.common import (
    form_error_status,
    htmx_redirect,
)
from waves.domain import increments
from waves.domain.models import Increment, Wave

INCREMENT_STATUS_LABELS = dict(Increment.Status.choices)

# Сколько версий показывать в форме сборки до поиска (поиск — по шифру и
# названию документа проекта; без него список ограничен, чтобы карточка
# не тянула весь архив проекта).
VERSION_CHOICES_LIMIT = 200


def _increment_or_404(user, pk) -> Increment:
    """Комплект с проверкой видимости: заказчику комплекты закрыты.

    Чужая компания → 404 (как и у проекта), свой проект но роль
    заказчика → 403: заказчик видит проект, но не внутренние экраны.
    """
    increment = get_object_or_404(
        Increment.objects.select_related('project', 'wave', 'created_by'),
        pk=pk,
    )
    if not get_accessible_projects(user).filter(
        pk=increment.project_id,
    ).exists():
        raise Http404('Комплект не найден')
    if not increments.can_view_increments(user, increment.project):
        raise PermissionDenied('Комплекты проекта вам недоступны')
    return increment


def _project_versions(project, needle=''):
    """Версии документов проекта для сборки состава (поиск по шифру/имени).

    Ссылки на версии, а не копии: в состав попадает конкретная версия,
    последующие загрузки документа её не меняют (правило 0.3.2).
    """
    queryset = (
        DocumentVersion.objects.filter(
            document__project=project,
            document__is_deleted=False,
        )
        .select_related('document', 'document__section', 'uploaded_by')
        .order_by(
            'document__section__order', 'document__code',
            'document__name', '-version_number',
        )
    )
    if needle:
        queryset = queryset.filter(
            Q(document__code__icontains=needle)
            | Q(document__name__icontains=needle),
        )
    return list(queryset[:VERSION_CHOICES_LIMIT])


class IncrementCreateView(LoginRequiredMixin, View):
    """HTMX-форма «Новый комплект» (GET — фрагмент, POST — сборка).

    Комплект собирается из существующих версий документов проекта;
    чек-лист контроля готовности создаётся снимком активного шаблона
    (сервис ``create_increment``). Права — ГИП проекта или админ.
    """

    template_name = 'waves/_increment_form.html'

    def _context(self, request, project, wave, form_data=None, errors=None,
                 query=''):
        versions = _project_versions(project, query)
        selected = set(form_data.get('version_ids', ())) if form_data else set()
        for version in versions:
            version.is_selected = str(version.pk) in selected
        return {
            'project': project,
            'wave': wave,
            'versions': versions,
            'query': query,
            'form_data': form_data or {'name': '', 'version_ids': []},
            'errors': errors or [],
        }

    def _guard(self, request, project):
        if not increments.can_view_increments(request.user, project):
            raise PermissionDenied('Комплекты проекта вам недоступны')
        if not increments.can_manage_increments(request.user, project):
            raise PermissionDenied(
                'Собирать комплекты может ГИП проекта или администратор'
            )

    def get(self, request, wave_id):
        wave = get_object_or_404(
            Wave.objects.select_related('project'), pk=wave_id,
        )
        self._guard(request, wave.project)
        return render(request, self.template_name, self._context(
            request, wave.project, wave, query=(request.GET.get('q') or '').strip(),
        ))

    def post(self, request, wave_id):
        wave = get_object_or_404(
            Wave.objects.select_related('project'), pk=wave_id,
        )
        self._guard(request, wave.project)
        form_data = {
            'name': request.POST.get('name', ''),
            'version_ids': request.POST.getlist('version_ids'),
        }
        errors = []
        increment = None
        try:
            increment = increments.create_increment(
                request.user,
                wave.project,
                wave,
                form_data['name'],
                form_data['version_ids'],
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            errors.append(str(exc))

        if errors:
            return render(
                request,
                self.template_name,
                self._context(
                    request, wave.project, wave,
                    form_data=form_data, errors=errors,
                ),
                status=form_error_status(request),
            )

        messages.success(
            request,
            f'Комплект №{increment.number} «{increment.name}» собран: '
            f'позиций — {increment.items.count()}.',
        )
        return htmx_redirect(
            request, reverse('waves:increment_detail', args=[increment.pk]),
        )


class IncrementDetailView(LoginRequiredMixin, View):
    """Карточка комплекта: состав, гейт, замечания, «Готов».

    Кнопка закрытия пункта гейта показывается только тому, кому её
    разрешает матрица ``can_close_dod_item``; текст отказа «Пункт
    закрывается ролью: …» готовит домен. Кнопка «Готов» видна ГИПу и
    админу и при незакрытом гейте возвращает отказ сервиса
    ``mark_ready`` (``require_dod_complete``) — вторая линия защиты
    после скрытия кнопки.
    """

    template_name = 'waves/increment_detail.html'

    def get(self, request, pk):
        increment = _increment_or_404(request.user, pk)
        user = request.user
        items = list(increments.increment_items(increment))
        dod_items = list(increments.increment_dod_items(increment))
        # Права пунктов гейта считаются один раз на карточку: матрица
        # прав по виду пункта одинакова для всех пунктов, а каждый
        # вызов предиката без предрасчёта ходил в БД за доступом.
        rights = increments.close_dod_item_rights(user, increment.project)
        for dod_item in dod_items:
            dod_item.can_close = increments.can_close_dod_item(
                user, dod_item, rights=rights,
            )
            dod_item.permission_error = (
                increments.close_dod_item_permission_error(dod_item)
            )
        # Прогресс и число открытых пунктов — из уже загруженного списка
        # (сервисные агрегаты дали бы ещё два запроса на те же данные).
        progress_total = len(dod_items)
        progress_done = sum(1 for dod_item in dod_items if dod_item.is_done)
        open_required = sum(
            1 for dod_item in dod_items
            if dod_item.is_required and not dod_item.is_done
        )
        can_manage = increments.can_manage_increments(user, increment.project)
        is_draft = increment.status == Increment.Status.DRAFT

        status_logs = list(
            increment.status_logs.select_related('changed_by'),
        )
        for log in status_logs:
            log.old_label = INCREMENT_STATUS_LABELS.get(
                log.old_status, log.old_status,
            )
            log.new_label = INCREMENT_STATUS_LABELS.get(
                log.new_status, log.new_status,
            )

        return render(request, self.template_name, {
            'increment': increment,
            'project': increment.project,
            'wave': increment.wave,
            'items': items,
            'dod_items': dod_items,
            'progress_done': progress_done,
            'progress_total': progress_total,
            'open_required': open_required,
            # Текст отказа «Готов» — из домена (require_dod_complete), чтобы
            # UI и сервис говорили одинаково (критерий §7.2).
            'ready_refusal': _ready_refusal(open_required, progress_total),
            'can_manage_increment': can_manage,
            'is_draft': is_draft,
            'status_badge': increments.INCREMENT_STATUS_BADGES.get(
                increment.status, 'text-bg-secondary',
            ),
            'issues': list(increments.increment_issues(increment)),
            'status_logs': status_logs,
            'available_versions': (
                _available_versions(increment) if can_manage and is_draft
                else []
            ),
        })


def _ready_refusal(open_required, items_total) -> str:
    """Текст отказа «Готов» при неполном комплекте (пустая строка — можно).

    "Готов" дополнительно требует непустой состав, поэтому проверяются
    оба условия сервиса ``mark_ready``. Оба числа уже посчитаны на
    карточке, повторных агрегатов здесь нет; текст отказа берётся у
    домена, чтобы UI и сервис говорили одинаково.
    """
    if not items_total:
        return increments.EMPTY_COMPOSITION_ERROR
    if open_required:
        return increments.dod_incomplete_error(open_required)
    return ''



def _available_versions(increment):
    """Версии проекта, которых ещё нет в составе (для «Добавить версию»)."""
    existing = increment.items.values('document_version_id')
    return list(
        DocumentVersion.objects.filter(
            document__project=increment.project,
            document__is_deleted=False,
        )
        .exclude(pk__in=existing)
        .select_related('document__section')
        .order_by(
            'document__section__order', 'document__code', '-version_number',
        )[:VERSION_CHOICES_LIMIT]
    )


class IncrementItemAddView(LoginRequiredMixin, View):
    """Добавление версии в состав комплекта (только «Черновик»)."""

    def post(self, request, increment_id):
        increment = _increment_or_404(request.user, increment_id)
        raw_version = (request.POST.get('version_id') or '').strip()
        version = (
            DocumentVersion.objects.filter(pk=raw_version).first()
            if raw_version.isdigit() else None
        )
        if version is None:
            messages.error(request, 'Выберите версию документа из проекта.')
            return redirect('waves:increment_detail', increment.pk)
        try:
            increments.add_item(request.user, increment, version)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'В состав добавлена версия {version.document.code} '
                f'№{version.version_number}.',
            )
        return redirect('waves:increment_detail', increment.pk)


class IncrementItemRemoveView(LoginRequiredMixin, View):
    """Удаление версии из состава комплекта (только «Черновик»)."""

    def post(self, request, increment_id, item_id):
        increment = _increment_or_404(request.user, increment_id)
        item = increment.items.select_related('document_version').filter(
            pk=item_id,
        ).first()
        if item is None:
            messages.error(request, 'Позиция состава не найдена.')
            return redirect('waves:increment_detail', increment.pk)
        try:
            increments.remove_item(
                request.user, increment, item.document_version,
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Позиция убрана из состава.')
        return redirect('waves:increment_detail', increment.pk)


class IncrementDoDItemView(LoginRequiredMixin, View):
    """Закрыть/снять пункт контроля готовности (матрица прав по виду)."""

    def post(self, request, increment_id, item_id):
        increment = _increment_or_404(request.user, increment_id)
        dod_item = increment.dod_items.select_related('section').filter(
            pk=item_id,
        ).first()
        if dod_item is None:
            messages.error(request, 'Пункт контроля готовности не найден.')
            return redirect('waves:increment_detail', increment.pk)
        try:
            increments.set_dod_item(
                request.user,
                dod_item,
                comment=(request.POST.get('comment') or '').strip(),
            )
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            state = 'закрыт' if dod_item.is_done else 'снят'
            messages.success(request, f'Пункт «{dod_item.label}» {state}.')
        return redirect('waves:increment_detail', increment.pk)


class IncrementReadyView(LoginRequiredMixin, View):
    """Кнопка «Готов»: переход «Черновик» → «Готов» через ``mark_ready``.

    При незакрытом гейте сервис возвращает
    ``ValueError('Контроль готовности не закрыт: N пунктов')`` — текст
    показывается пользователю как есть (критерий §7.2).
    """

    def post(self, request, increment_id):
        increment = _increment_or_404(request.user, increment_id)
        try:
            increments.mark_ready(request.user, increment)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                f'Комплект №{increment.number} готов к предъявлению.',
            )
        return redirect('waves:increment_detail', increment.pk)


class IncrementDeleteView(LoginRequiredMixin, View):
    """Удаление комплекта в «Черновике» — назад к циклу."""

    def post(self, request, increment_id):
        increment = _increment_or_404(request.user, increment_id)
        wave_pk = increment.wave_id
        number = increment.number
        try:
            increments.delete_draft_increment(request.user, increment)
        except (PermissionDenied, ValueError, ValidationError) as exc:
            messages.error(request, str(exc))
            return redirect('waves:increment_detail', increment_id)
        messages.success(request, f'Комплект №{number} удалён.')
        return redirect(
            reverse('waves:wave_detail', args=[wave_pk]),
        )
