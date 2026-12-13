"""Представления storage: пакет собран разбиением ``storage/adapters/views.py`` (шаг ТД-2).

Имена прежнего модуля реэкспортируются здесь, поэтому ``from storage.adapters.views import X``
и ``views.X`` работают без правок вызывающего кода (urls.py, issues/views.py, тесты).
"""

from .common import (
    RECENT_DOCUMENTS_SESSION_KEY,
    RECENT_DOCUMENTS_TS_KEY,
    RECENT_DOCUMENTS_LIMIT,
    DOCUMENT_VIEW_COLUMN_LABELS,
    DEFAULT_COLUMN_WIDTHS,
    DOCUMENT_TABLE_COLUMN_MAP,
    ALWAYS_VISIBLE_TABLE_COLUMNS,
    ZONE_WORKFLOW_ICONS,
    FILTER_QUERY_KEYS,
    FILTER_CHIP_FIELDS,
    DOCUMENT_SORT_COLUMN_MAP,
    TASK_STATUS_BADGES,
    MATRIX_CELL_STATUS_META,
    MATRIX_LEGEND_RULES,
    HIGHLIGHT_ROW_SECONDS,
    _document_column_defs,
    _overlay_request_filters,
    _folder_chain,
    _folder_has_superfolder_ancestor,
    _project_breadcrumbs,
    _document_breadcrumbs,
    _remember_document,
    _recent_documents,
)

from .projects import (
    ProjectListView,
    ProjectDetailView,
)

from .tasks import (
    _can_issue_task,
    TaskCreateView,
    TaskIssueActionView,
    TASK_DEADLINE_ACTIVE_STATUSES,
    _design_task_deadline,
    _DesignTaskCardMixin,
    _task_card_flags,
    _task_attachments_context,
    TaskDetailView,
    TASK_ATTENTION_BADGES,
    TASK_ATTENTION_LABELS,
    _safe_excel_value,
)

from .task_dashboard import (
    TaskDashboardView,
    TaskDashboardExportView,
    TaskDashboardApiView,
)

from .tasks_matrix import (
    _matrix_cell_text,
    _matrix_totals_text,
    _matrix_pdf_font,
    _matrix_export_xlsx,
    _matrix_export_pdf,
    MatrixExportView,
)

# Ф2.1 (R4), шаг 1: оценки заданий в нормо-часах и фильтр «по циклам».
# Шаг 2: скорость цикла из принятых комплектов (К4) и ручное разрешение
# расхождения локальной оценки со снимком ГИП.
from .task_estimates import (
    CycleSpeedApiView,
    TaskEstimateGipDecisionView,
    TaskEstimateHistoryApiView,
    TaskEstimateSetView,
    TaskEstimatesApiView,
    TaskListApiView,
)

# Плановый объём работ в чел-часах по разделам (решение владельца: «объем
# работ в чел-часах вводят Руководители разделов по результату своей
# оценки») — страница, форма и JSON-API. Правила — в сервисе plan_volume.
from .section_plan_volumes import (
    SectionPlanVolumeSetView,
    SectionPlanVolumesApiView,
    SectionPlanVolumesView,
)

from .rfi import (
    RFI_STATUS_BADGES,
    RFI_ATTENTION_BADGES,
    RFI_ATTENTION_LABELS,
    _RFI_OPEN_STATUSES,
    RfiCreateView,
    RfiDetailView,
    RfiStatusActionView,
    RfiDocumentActionView,
)

from .task_actions import (
    TaskStatusActionView,
    TaskAttachmentActionView,
    TaskChecklistActionView,
)

from .projects_admin import (
    _folder_archive_segments,
    _zip_documents,
    _customer_id_from_post,
    ProjectCreateView,
    ProjectSectionsFormView,
    CustomerListView,
    CustomerCreateView,
    ProjectEditView,
    ProjectArchiveView,
    ProjectDeleteView,
    ProjectRestoreView,
    ProjectResetStructureView,
    SectionCreateView,
    SectionRenameView,
    FolderCreateView,
    FolderCreateFormView,
    _RE_PART_PREFIX,
    _RE_SUB_PREFIX,
    _first_free_number,
    _folder_suggestion,
    FolderSuggestView,
    FolderRenameFormView,
    FolderRenameView,
    FolderDeleteView,
    FolderDownloadView,
)

from .documents import (
    DocumentShareLinkView,
    DocumentShareRevokeView,
    DocumentMoveView,
    _workflow_actions_payload,
    DocumentWorkflowView,
    DocumentInternalStatusView,
    DocumentDeleteView,
    FolderMoveView,
    FolderReorderView,
    DocumentBulkActionView,
    TrashRestoreView,
    TrashClearView,
    DocumentViewSaveView,
    MembershipRoleUpdateView,
)

from .navigation import (
    PaletteSearchView,
    ServiceWorkerView,
    OfflineView,
    SearchView,
)

from .documents_detail import (
    _issue_payload,
    DocumentDetailView,
    DocumentCopyIssuePartialView,
    DocumentCopyIssueCreateView,
    DocumentCopyIssueModalView,
    _document_code_edit_allowed,
    DocumentCodeUpdateView,
)

from .change_permissions import (
    _gip_projects,
    _get_visible_change_permission_or_404,
    _forbidden,
    ChangePermissionListView,
    ChangePermissionDetailView,
    ChangePermissionCreateView,
    ChangePermissionEditView,
    ChangePermissionDocumentAddView,
    ChangePermissionDocumentRemoveView,
    ChangePermissionApproveView,
    ChangePermissionAnnulView,
    ChangePermissionPrintView,
    ChangePermissionPrintPdfView,
    DocumentChangeTablePrintView,
    DocumentChangeTablePdfView,
)

from .uploads import (
    DocumentUploadAjaxView,
    DocumentDownloadView,
    document_pdf_with_issues,
    ExportVedomostView,
)

# Ф2.1 (R20): листы документа как сущность.
from .document_sheets import (
    DocumentSheetActionView,
    DocumentSheetsView,
    DocumentVersionSheetsView,
)

from .mail import (
    SimulateMailImportView,
)

from .dashboard import (
    EditMemberForm,
    EditMemberView,
    DeleteMemberView,
    DashboardView,
    AttachCompanyView,
    FEEDBACK_STATUS_BADGE,
    FEEDBACK_CATEGORY_BADGE,
    SubmitFeedbackView,
    FeedbackListView,
    FeedbackStatusUpdateView,
)

# Лимит размера файла прежний модуль брал из сервисов; имя остаётся
# доступным как `views.MAX_UPLOAD_SIZE` — на него опирается мок-патч
# `storage.adapters.views.MAX_UPLOAD_SIZE` в
# `storage/tests/test_design_tasks_views.py` (см. `_max_upload_size()`
# в `task_actions.py`).
from storage.domain.services import MAX_UPLOAD_SIZE
