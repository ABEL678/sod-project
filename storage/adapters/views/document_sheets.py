"""Листы документа: реестр и изменения листов по версиям (Ф2.1, R20).

Страница ``documents/<id>/sheets/`` — единственное место, где человек
заводит листы и раскладывает их по видам изменений. Форма 10 читает эту
сущность (``get_document_change_registration_rows``) и потому перестаёт
печатать прочерки там, где данные есть.

Права: чтение — ``check_read_permission`` документа, запись —
``check_write_permission`` раздела документа (эта же пара используется
остальными действиями с документами). Заказчик и проверяющие видят реестр,
но не правят его.

Вьюха намеренно тонкая: вся смысловая проверка — в
``storage.domain.services.document_sheets``, отказы показываются сообщением
``messages`` и возвращают на ту же страницу.
"""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from storage.domain.services import (
    check_read_permission,
    check_write_permission,
    get_accessible_documents,
)
from storage.domain.services.document_sheets import (
    copy_document_registry_to_version,
    create_sheet,
    delete_sheet,
    document_sheets,
    format_sheet_numbers,
    get_sheet_or_error,
    import_affected_sheets,
    registry_scope,
    require_registry,
    set_version_sheet_changes,
    total_sheets,
    update_sheet,
    version_sheet_numbers,
)
from storage.domain.services.sheet_registry_policy import (
    REGISTRY_NONE,
    REGISTRY_VERSION,
    registry_mode,
    registry_mode_label,
    rejected_state_reason,
)
from storage.domain.sheet_models import DocumentSheet, VersionSheetChange

# Поля формы раскладки листов по версии: имя поля → вид изменения.
# Значения совпадают с ``VersionSheetChange.Kind`` — тот же перечень служит
# выбором вида при переносе «затронутых листов» из журнала (M-3).
VERSION_SHEET_FIELDS = (
    ('changed', 'Листы изменённые'),
    ('replaced', 'Листы заменённые'),
    ('new', 'Листы новые'),
    ('annulled', 'Листы аннулированные'),
)


class DocumentSheetsBaseView(LoginRequiredMixin, View):
    """Общее: доступный документ, проверка чтения и записи."""

    def get_document(self, request, document_id):
        document = get_object_or_404(
            get_accessible_documents(request.user).select_related(
                'project', 'section',
            ),
            pk=document_id,
        )
        if not check_read_permission(request.user, document):
            raise PermissionDenied('Нет прав на просмотр документа')
        return document

    def require_write(self, request, document):
        if not check_write_permission(request.user, document.section):
            raise PermissionDenied('Нет прав на изменение листов документа')

    @staticmethod
    def _redirect(document):
        return redirect('storage:document_sheets', document_id=document.pk)


class DocumentSheetsView(DocumentSheetsBaseView):
    """Реестр листов документа + раскладка изменений по версиям."""

    template_name = 'storage/document_sheets.html'

    def get(self, request, document_id):
        document = self.get_document(request, document_id)
        mode = registry_mode(document)
        not_available_reason = rejected_state_reason(document)
        scope_version = self._scope_version(document, request)
        # Всего листов в общем реестре документа — считается один раз: это и
        # «Всего листов в док.» для версии, у которой своего реестра нет, и
        # значение для истории согласования (M-5: раньше счётчик версии
        # запрашивался в области версии даже там, где область — документ).
        document_registry_total = (
            total_sheets(document) if mode != REGISTRY_NONE else 0
        )
        versions = []
        if mode != REGISTRY_NONE:
            for version in (
                document.versions
                .filter(
                    change_permission__isnull=False,
                    change_number__isnull=False,
                )
                .select_related('change_permission')
                .order_by('change_number', 'pk')
            ):
                numbers = version_sheet_numbers(version)
                scope_for_version = registry_scope(document, version)
                versions.append({
                    'version': version,
                    # Выбор вида для переноса из журнала (M-3): «изменённые» —
                    # первый и подписан явно, чтобы перенос не был догадкой.
                    'import_kinds': VERSION_SHEET_FIELDS,
                    # Для полей формы и для показа: подпись графы, номера
                    # «как в форме 10» и то же без диапазонов (для правки).
                    'fields': [
                        {
                            'field': field,
                            'label': label,
                            'printed': format_sheet_numbers(numbers[field]),
                            'input': ', '.join(str(n) for n in numbers[field]),
                        }
                        for field, label in VERSION_SHEET_FIELDS
                    ],
                    # Р20-v2: свой реестр версии-изменения и число листов в
                    # нём; у версии без своего реестра — общий реестр (M-5).
                    'registry_total': (
                        total_sheets(document, version=scope_for_version)
                        if scope_for_version is not None
                        else document_registry_total
                    ),
                    'has_own_registry': scope_for_version is not None,
                })
        # История согласования: строки общего реестра (version IS NULL).
        # Раньше она пропадала из вида, как только страница переходила в
        # область версии; теперь показывается отдельным блоком только для
        # чтения (аудит R20-v2, M-3).
        history_sheets = (
            list(document_sheets(document))
            if mode == REGISTRY_VERSION and scope_version is not None
            else []
        )
        return render(request, self.template_name, {
            'document': document,
            'sheets': (
                document_sheets(document, version=scope_version)
                if mode != REGISTRY_NONE else []
            ),
            'versions': versions,
            # Р20-v2: режим реестра (общий / у версии / не ведётся) и причина,
            # по которой реестр не ведётся вовсе.
            'registry_mode': mode,
            'registry_mode_label': registry_mode_label(document),
            'not_available_reason': not_available_reason,
            'scope_version': scope_version,
            'history_sheets': history_sheets,
            'document_registry_total': document_registry_total,
            'can_write': (
                mode != REGISTRY_NONE
                and check_write_permission(request.user, document.section)
            ),
        })

    @staticmethod
    def _scope_version(document, request):
        """Версия, чей реестр показывается (режим «ранее утверждён»).

        Версию выбирает человек (``?version=<id>``); по умолчанию — текущая
        версия документа. Свой реестр есть только у версии-изменения: для
        первой (утверждённой) версии область — общий реестр документа, он же
        история согласования (``registry_scope``, аудит R20-v2 M-3).
        В остальных режимах реестр общий и версии нет.
        """
        if registry_mode(document) != REGISTRY_VERSION:
            return None
        raw = (request.POST.get('version_id') or request.GET.get('version') or '')
        picked = None
        if str(raw).isdigit():
            picked = document.versions.filter(pk=int(raw)).first()
        return registry_scope(document, picked)

    def post(self, request, document_id):
        document = self.get_document(request, document_id)
        self.require_write(request, document)
        try:
            create_sheet(
                document,
                request.POST.get('number'),
                request.POST.get('title', ''),
                version=self._scope_version(document, request),
            )
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
            return self._redirect(document)
        messages.success(request, 'Лист добавлен в реестр')
        return self._redirect(document)


class DocumentSheetActionView(DocumentSheetsBaseView):
    """Правка и удаление одной строки реестра листов."""

    def post(self, request, document_id, sheet_id):
        document = self.get_document(request, document_id)
        self.require_write(request, document)
        raw = DocumentSheet.objects.filter(
            document=document, pk=sheet_id,
        ).first()
        if raw is None:
            raise PermissionDenied('Лист не принадлежит документу')
        # Р20-v2 (аудит M-6): прямой POST не должен обходить правило режима.
        # Сначала — «реестр ведётся вообще» (для «В работе» реестра нет), затем
        # — соответствие области строки области реестра документа: строка
        # общего реестра правится только там, где область — документ, строка
        # версии — только в области этой версии.
        try:
            require_registry(document)
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
            return self._redirect(document)
        expected_scope = registry_scope(document, raw.version)
        expected_version_id = (
            expected_scope.pk if expected_scope is not None else None
        )
        if raw.version_id != expected_version_id:
            messages.error(
                request,
                'Реестр этого листа в текущем режиме не ведётся: строка '
                'относится к другой области реестра',
            )
            return self._redirect(document)
        sheet = get_sheet_or_error(document, sheet_id, version=expected_scope)
        action = request.POST.get('action', 'update')
        try:
            if action == 'delete':
                delete_sheet(sheet)
                messages.success(request, 'Лист удалён из реестра')
            else:
                update_sheet(
                    sheet,
                    number=request.POST.get('number'),
                    title=request.POST.get('title', ''),
                )
                messages.success(request, 'Лист обновлён')
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
        return self._redirect(document)


class DocumentVersionSheetsView(DocumentSheetsBaseView):
    """Раскладка листов версии по видам изменения (четыре графы формы 10)."""

    def post(self, request, document_id, version_id):
        document = self.get_document(request, document_id)
        self.require_write(request, document)
        version = document.versions.filter(pk=version_id).first()
        if version is None:
            raise PermissionDenied('Версия не принадлежит документу')
        try:
            if request.POST.get('action') == 'copy_from_document':
                # Р20-v2: у версии ранее утверждённого документа свой реестр.
                # Состав берётся из общего реестра документа явным действием
                # человека — иначе его пришлось бы вводить заново.
                added = copy_document_registry_to_version(version)
                messages.success(
                    request,
                    f'Состав листов скопирован в реестр версии: +{added}',
                )
            elif request.POST.get('action') == 'import':
                # Вид изменения выбирает человек (аудит R20, M-3): журнал
                # называет затронутые листы, но не говорит, что с ними
                # произошло. Без выбора — «изменённые», как раньше.
                kind = request.POST.get('kind') or None
                result = import_affected_sheets(version, kind=kind)
                clean_kind = kind or VersionSheetChange.Kind.CHANGED
                label = dict(VERSION_SHEET_FIELDS)[clean_kind]
                messages.success(
                    request,
                    f'Листы перенесены из журнала версии как «{label}»: '
                    f'{format_sheet_numbers(result[clean_kind])}',
                )
            else:
                set_version_sheet_changes(
                    version,
                    **{
                        field: request.POST.get(field, '')
                        for field, _label in VERSION_SHEET_FIELDS
                    },
                )
                messages.success(request, 'Изменения листов версии сохранены')
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
        return self._redirect(document)
