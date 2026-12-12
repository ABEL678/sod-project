"""Администрирование проекта: заказчики, разделы, папки, архив/удаление/восстановление.

Перенесено из storage/adapters/views.py (шаг ТД-2).
"""

import re
import zipfile
from io import BytesIO

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Max
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.text import get_valid_filename
from django.views import View
from django.views.generic import TemplateView

from storage.domain.models import (
    Company,
    Folder,
    Project,
    Section,
)
from storage.domain.services import (
    ALL_SECTIONS,
    archive_project,
    can_create_project,
    create_customer,
    ensure_scope_allowed,
    list_customers,
    can_manage_project_participants,
    create_folder,
    create_project_from_template,
    create_section,
    delete_folder,
    delete_project,
    get_accessible_projects,
    get_deleted_projects,
    rename_section,
    get_folder_documents,
    get_user_company,
    pd_volume_name,
    restore_project,
    rename_folder,
    reset_project_structure,
    scope_section_choices,
    update_project,
)


def _folder_archive_segments(folder, base_folder=None):
    """Возвращает относительные сегменты пути папки для ZIP."""
    segments = []
    current = folder
    while current is not None:
        if base_folder is not None and current.pk == base_folder.pk:
            break
        segments.append(get_valid_filename(current.name) or f'folder-{current.pk}')
        current = current.parent
    return list(reversed(segments))


def _zip_documents(documents, filename='documents.zip', base_folder=None):
    """Собирает ZIP из текущих версий документов с сохранением папок."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for document in documents:
            version = document.current_version
            if version is None or not version.file:
                continue
            extension = version.file.name.rsplit('.', 1)[-1]
            if extension and len(extension) <= 8:
                extension = f'.{extension}'
            else:
                extension = ''
            document_filename = (
                get_valid_filename(document.code) or f'document-{document.pk}'
            )
            archive_name = '/'.join(
                _folder_archive_segments(document.folder, base_folder)
                + [f'{document_filename}_v{version.version_number}{extension}']
            )
            try:
                with version.file.open('rb') as source:
                    archive.writestr(archive_name, source.read())
            except (FileNotFoundError, OSError):
                continue

    response = HttpResponse(buffer.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


def _customer_id_from_post(request):
    """id карточки заказчика из формы; _UNSET, если поле не передано."""
    from storage.domain.services import _UNSET

    if 'customer_id' not in request.POST:
        return _UNSET
    return request.POST.get('customer_id') or None


def _object_type_from_post(request):
    """Тип объекта из формы правки; _UNSET, если поле не передавалось.

    Поле добавлено в карточку проекта правкой С14: человек в СОД должен иметь
    возможность исправить значение, заданное разовым заданием ГИП (§3.7:
    «после ручной правки значения в СОД признак снимается»). Формы, которые
    поле не присылают (старые страницы, команды), значение не трогают —
    иначе сохранение карточки обнуляло бы тип объекта.
    """
    from storage.domain.services import _UNSET

    if 'object_type' not in request.POST:
        return _UNSET
    return (request.POST.get('object_type') or '').strip() or None


class ProjectCreateView(LoginRequiredMixin, View):
    def post(self, request):
        if not can_create_project(request.user):
            return HttpResponseForbidden('Нет прав на создание проекта')

        company = get_user_company(request.user)
        if company is None and request.user.is_superuser:
            company = Company.objects.first()
        if company is None:
            messages.error(request, 'Не удалось определить компанию пользователя.')
            return redirect('storage:project_list')

        gip = None
        gip_id = request.POST.get('gip')
        if gip_id:
            gip = get_user_model().objects.filter(pk=gip_id).first()

        # Форма присылает маркер, когда список разделов набора был показан:
        # без маркера выбор не передавался (команды, API, старые клиенты) —
        # разворачивается весь набор, как раньше.
        section_codes = ALL_SECTIONS
        if request.POST.get('sections_submitted'):
            section_codes = request.POST.getlist('sections')

        try:
            project = create_project_from_template(
                company=company,
                code=request.POST.get('code', '').strip(),
                name=request.POST.get('name', '').strip(),
                customer_id=request.POST.get('customer_id') or None,
                gip=gip,
                created_by=request.user,
                base_code=request.POST.get('base_code', '').strip(),
                object_type=request.POST.get('object_type') or None,
                deploy_scope=request.POST.get('deploy_scope') or 'rd',
                section_codes=section_codes,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
            return redirect('storage:project_list')

        if getattr(project, '_restored_from_trash', False):
            messages.success(
                request,
                f'Проект «{project.name}» восстановлен из корзины и обновлён.',
            )
        else:
            messages.success(request, f'Проект «{project.name}» создан.')
        return redirect('storage:project_detail', pk=project.pk)


class ProjectSectionsFormView(LoginRequiredMixin, TemplateView):
    """HTML-фрагмент чекбоксов разделов набора для формы создания (HTMX).

    Набор — пара «стадия (состав) × тип объекта»; при смене любого из двух
    селектов формы список перерисовывается без перезагрузки страницы, поэтому
    введённые шифр/название не теряются. Все разделы отмечены по умолчанию.

    ``stage`` (необязательный GET-параметр) — стадия проекта: если она
    передана, набор берётся по ней (у ПП — ПП-пресет), а пара «область ×
    стадия» проверяется тем же доменным правилом, что и запись
    (`ensure_scope_allowed`): ``'full'`` для ПП — отказ, список не строится.
    Форма создания стадию не собирает (её задаёт область разворачивания),
    поэтому PP через неё недостижим; параметр нужен, чтобы фрагмент не
    предлагал недопустимый набор, когда стадия станет частью формы.
    """

    template_name = 'storage/_project_sections.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        object_type = (self.request.GET.get('object_type') or '').strip() or None
        deploy_scope = (self.request.GET.get('deploy_scope') or 'rd').strip()
        stage = (self.request.GET.get('stage') or '').strip() or None
        try:
            ensure_scope_allowed(deploy_scope, stage)
            choices = scope_section_choices(object_type, deploy_scope, stage)
        except ValueError as exc:
            choices = ()
            context['selection_error'] = str(exc)
        context.update({
            'section_choices': choices,
            'object_type': object_type,
            'deploy_scope': deploy_scope,
            'stage': stage or '',
        })
        return context


class CustomerListView(LoginRequiredMixin, TemplateView):
    """Карточки организаций-заказчиков компании пользователя."""

    template_name = 'storage/customer_list.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        company = get_user_company(self.request.user)
        context['customers'] = list_customers(company) if company else []
        context['can_create_customer'] = company is not None
        return context


class CustomerCreateView(LoginRequiredMixin, View):
    def post(self, request):
        company = get_user_company(request.user)
        if company is None:
            messages.error(request, 'Не удалось определить компанию пользователя.')
            return redirect('storage:customer_list')
        try:
            customer = create_customer(
                request.user,
                company,
                request.POST.get('name', ''),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Организация «{customer.name}» добавлена.')
        return redirect('storage:customer_list')


class ProjectEditView(LoginRequiredMixin, View):
    """Редактирование карточки проекта (админ, ГИП своего проекта, суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        gip = None
        gip_id = (request.POST.get('gip') or '').strip()
        if gip_id:
            gip = get_user_model().objects.filter(pk=gip_id).first()
            if gip is None:
                messages.error(request, 'ГИП не найден.')
                return redirect('storage:project_list')

        try:
            update_project(
                request.user,
                project,
                code=request.POST.get('code', ''),
                name=request.POST.get('name', ''),
                customer_id=_customer_id_from_post(request),
                base_code=request.POST.get('base_code', ''),
                status=request.POST.get('status') or project.status,
                stage=request.POST.get('stage', ''),
                gip=gip,
                object_type=_object_type_from_post(request),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» обновлён.')
        return redirect('storage:project_list')


class ProjectArchiveView(LoginRequiredMixin, View):
    """Архивирование проекта (только админ/суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            archive_project(request.user, project)
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» перемещён в архив.')
        return redirect('storage:project_list')


class ProjectDeleteView(LoginRequiredMixin, View):
    """Мягкое удаление проекта (только админ/суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            delete_project(request.user, project)
        except PermissionDenied as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» удалён.')
        return redirect('storage:project_list')


class ProjectRestoreView(LoginRequiredMixin, View):
    """Восстанавливает проект из корзины (только админ/суперюзер)."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_deleted_projects(request.user),
            pk=project_id,
        )
        try:
            restore_project(request.user, project)
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f'Проект «{project.name}» восстановлен.')
        return redirect('storage:project_list')


class ProjectResetStructureView(LoginRequiredMixin, View):
    """Пересоздаёт папки проекта по сохранённому шаблону."""

    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            stats = reset_project_structure(request.user, project)
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                'Структура пересоздана: '
                f"папок — {stats['created_folders']}, "
                f"разделов — {stats['created_sections']}.",
            )
        return redirect('storage:project_list')


class SectionCreateView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        try:
            order = request.POST.get('order')
            if not order:
                max_order = Section.objects.filter(project=project).aggregate(
                    Max('order')
                )['order__max'] or 0
                order = max_order + 1
            create_section(
                project=project,
                code=request.POST.get('code', ''),
                name=request.POST.get('name', ''),
                order=order,
                user=request.user,
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Раздел создан.')
        return redirect('storage:project_detail', pk=project.pk)


class SectionRenameView(LoginRequiredMixin, View):
    def post(self, request, section_id):
        section = get_object_or_404(
            Section.objects.select_related('project'),
            pk=section_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            rename_section(
                request.user,
                section,
                request.POST.get('name', ''),
                request.POST.get('code'),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Раздел переименован.')
        return redirect('storage:project_detail', pk=section.project_id)


class FolderCreateView(LoginRequiredMixin, View):
    def post(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        section = None
        section_id = request.POST.get('section')
        if section_id:
            section = Section.objects.filter(project=project, pk=section_id).first()
            if section is None:
                messages.error(request, 'Раздел не найден.')
                return redirect('storage:project_detail', pk=project.pk)
        parent = None
        parent_id = request.POST.get('parent')
        if parent_id:
            parent = Folder.objects.filter(project=project, pk=parent_id).first()
            if parent is None:
                messages.error(request, 'Родительская папка не найдена.')
                return redirect('storage:project_detail', pk=project.pk)

        try:
            create_folder(
                user=request.user,
                project=project,
                name=request.POST.get('name', ''),
                section=section,
                parent=parent,
                code=request.POST.get('code', ''),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Папка создана.')
        return redirect('storage:project_detail', pk=project.pk)


class FolderCreateFormView(LoginRequiredMixin, TemplateView):
    """HTML-фрагмент формы создания папки для Bootstrap modal (HTMX)."""

    template_name = 'storage/_folder_create_form.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = get_object_or_404(
            get_accessible_projects(self.request.user),
            pk=self.kwargs['project_id'],
        )
        if not can_manage_project_participants(self.request.user, project):
            raise PermissionDenied("Недостаточно прав для создания папки")

        parent = None
        parent_id = (self.request.GET.get('parent') or '').strip()
        if parent_id.isdigit():
            parent = Folder.objects.filter(
                project=project,
                pk=int(parent_id),
                is_deleted=False,
            ).select_related('section').first()

        section = parent.section if parent is not None else None
        section_id = (self.request.GET.get('section') or '').strip()
        if section is None and section_id.isdigit():
            section = Section.objects.filter(
                project=project,
                pk=int(section_id),
            ).first()

        suggestion = _folder_suggestion(project, parent, section)
        context.update({
            'project': project,
            'parent': parent,
            'section': section,
            'suggested_code': suggestion['suggested_code'],
            'suggested_name': suggestion['suggested_name'],
        })
        return context


_RE_PART_PREFIX = re.compile(r'^Раздел\s+\d+\.\s*')
_RE_SUB_PREFIX = re.compile(r'^Подраздел\s+\d+\.\d+\.\s*')


def _first_free_number(used_codes: set[str], make_code, start: int = 1) -> int:
    """Первый свободный номер K, для которого make_code(K) не занят."""
    k = start
    while make_code(k) in used_codes:
        k += 1
    return k


def _folder_suggestion(project: Project, parent, section) -> dict:
    """Предзаполнение «Новая папка» по родителю (МИКРО-4).

    a) родитель — ИОС-подраздел (код пуст, имя «Подраздел N.M. …»):
       код {base}-ИОС{M}.{K}, имя «Часть {K}. {имя без префикса}».
       База {base}-ИОС{M} берётся из номера в имени подраздела (5.M),
       а не из его кода: подраздел имеет code=''. Занятость — по кодам томов.
    б) родитель — раздел ПД (код пуст, имя «Раздел N. …»):
       код {base}-{шифр раздела}{K}, имя «Часть {K}. {имя без префикса}».
    в) родитель — дисциплина РД (код пуст, section совпадает с родителем):
       код {base}-{mark}{K}, имя = имя дисциплины.
    г) иные родители / без родителя — пустые значения.
    """
    empty = {'suggested_code': '', 'suggested_name': ''}
    if parent is None or parent.is_deleted:
        return empty
    base = (project.base_code or '').strip()
    prefix = f'{base}-' if base else ''
    name = (parent.name or '').strip()
    siblings = Folder.objects.filter(
        project=project, parent=parent, is_deleted=False,
    ).values_list('code', 'name')
    used_codes = {code for code, _ in siblings if code}

    # а) ИОС-подраздел
    if parent.section and parent.section.code == 'ИОС' and _RE_SUB_PREFIX.match(name):
        sub_match = re.match(r'^Подраздел\s+\d+\.(\d+)\.\s*(.*)$', name)
        if sub_match is None:
            return empty
        sub_name = sub_match.group(2).strip()
        sub_number = sub_match.group(1)
        # Схема (решение владельца): подраздел 5.N → {base}-ИОС{N}, том → {base}-ИОС{N}.K.
        sub_code = f'{prefix}ИОС{sub_number}'
        make = lambda k: f'{sub_code}.{k}'  # noqa: E731
        k = _first_free_number(used_codes, make, start=1)
        return {'suggested_code': make(k), 'suggested_name': f'Часть {k}. {sub_name}'}

    # б) раздел ПД
    if parent.section and not parent.code and _RE_PART_PREFIX.match(name) and parent.parent is not None and parent.parent.name.startswith('ПД'):
        mark = parent.section.code
        make = lambda k: f'{prefix}{mark}{k}'  # noqa: E731
        k = _first_free_number(used_codes, make, start=1)
        return {'suggested_code': make(k), 'suggested_name': pd_volume_name(k, name)}

    # в) дисциплина РД
    if parent.section and not parent.code and parent.parent is not None and parent.parent.name.startswith('РД'):
        mark = parent.section.code
        make = lambda k: f'{prefix}{mark}{k}'  # noqa: E731
        k = _first_free_number(used_codes, make, start=1)
        return {'suggested_code': make(k), 'suggested_name': f'Комплект {mark}{k}'}

    return empty


class FolderSuggestView(LoginRequiredMixin, View):
    """JSON: предзаполнение «Новая папка» по родителю (МИКРО-4)."""

    def get(self, request, project_id):
        project = get_object_or_404(
            get_accessible_projects(request.user),
            pk=project_id,
        )
        if not can_manage_project_participants(request.user, project):
            raise PermissionDenied("Недостаточно прав для создания папки")
        parent = None
        parent_id = (request.GET.get('parent') or '').strip()
        if parent_id.isdigit():
            parent = Folder.objects.filter(
                project=project, pk=int(parent_id), is_deleted=False,
            ).select_related('section', 'parent').first()
        return JsonResponse(_folder_suggestion(project, parent, None))


class FolderRenameFormView(LoginRequiredMixin, TemplateView):
    """HTML-фрагмент формы переименования папки для Bootstrap modal (HTMX)."""

    template_name = 'storage/_folder_rename_form.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        folder = get_object_or_404(
            Folder.objects.select_related('project', 'section', 'parent'),
            pk=self.kwargs['folder_id'],
            project__in=get_accessible_projects(self.request.user),
        )
        if not can_manage_project_participants(self.request.user, folder.project):
            raise PermissionDenied("Недостаточно прав для переименования папки")
        context.update({'folder': folder, 'project': folder.project})
        return context


class FolderRenameView(LoginRequiredMixin, View):
    def post(self, request, folder_id):
        folder = get_object_or_404(
            Folder,
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            rename_folder(
                request.user,
                folder,
                request.POST.get('name', ''),
                request.POST.get('code'),
            )
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Папка переименована.')
        return redirect('storage:project_detail', pk=folder.project_id)


class FolderDeleteView(LoginRequiredMixin, View):
    def post(self, request, folder_id):
        folder = get_object_or_404(
            Folder,
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            delete_folder(request.user, folder)
        except (PermissionDenied, ValueError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, 'Папка перемещена в корзину.')
        return redirect('storage:project_detail', pk=folder.project_id)


class FolderDownloadView(LoginRequiredMixin, View):
    def get(self, request, folder_id):
        folder = get_object_or_404(
            Folder,
            pk=folder_id,
            project__in=get_accessible_projects(request.user),
        )
        try:
            documents = list(get_folder_documents(request.user, folder))
        except (PermissionDenied, ValueError) as exc:
            return HttpResponseForbidden(str(exc))
        return _zip_documents(documents, 'folder.zip', base_folder=folder)
