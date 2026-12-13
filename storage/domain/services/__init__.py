"""Бизнес-логика приложения storage — доменный сервисный слой.

Пакет собран разбиением прежнего ``storage/domain/services.py``
(шаг ТД-1, план волн §11.1). Имена прежнего модуля реэкспортируются
здесь, поэтому ``from storage.domain.services import X`` и
``services.X`` работают без правок вызывающего кода.
"""

from storage.adapters.rvi_print import build_change_permission_pdf
from storage.domain.models import (
    CHANGE_PERMISSION_REASON_CHOICES,
    ChangePermission,
    ChangePermissionDocument,
    ChangePermissionOriginal,
    ChangePermissionOriginalRegistry,
    ChangePermissionRegistry,
    ChangePermissionStatusLog,
    ChangeSetEntry,
    Company,
    DesignTask,
    DesignTaskAttachment,
    DesignTaskChecklistItem,
    Customer,
    DesignTaskStatusLog,
    Document,
    DocumentCopyIssue,
    DocumentVersion,
    DocumentView,
    Feedback,
    Folder,
    MailRule,
    Project,
    ProjectMembership,
    RfiTask,
    RfiStatusLog,
    Section,
    Specification,
    TaskTemplate,
    User,
    UserProfile,
    VERSION_REASON_CHOICES_UI,
    VERSION_REASON_INITIAL,
    VorItem,
)
from issues.models import Issue, IssueComment, Notification
from issues.notify import (
    create_notification,
    notify_issue_assigned,
    notify_issue_commented,
    notify_issue_discussion_opened,
    notify_issue_status_changed,
)
from issues.services import (
    ACTIVE_ISSUE_STATUSES,
    APPROVAL_BLOCKED_MESSAGE,
    approval_outcome,
    blocking_issues_for_document,
    open_blocking_issues_count,
)
from storage.domain.design_colors import ISSUE_STATUS_RGB as PDF_ISSUE_COLORS
from storage.domain.project_templates import (
    PRESETS,
    IRD_FOLDERS,
    PD_SECTIONS,
    PROJECT_TEMPLATES,
    RD_SECTIONS,
    ROOT_SUPERFOLDERS,
    ROOT_SUPERFOLDER_NAMES,
)
from storage.domain.tasks_matrix import (
    CELL_CANCELLED_STATUSES,
    CELL_DONE_STATUSES,
    CELL_IN_PROGRESS_STATUSES,
    CELL_OVERDUE_STATUSES,
    CELL_REVIEW_STATUSES,
    CELL_REWORK_STATUSES,
    CELL_WAITING_INFO_STATUSES,
    COUNTER_KEYS,
    compute_cell_status,
)

from storage.domain.services.common import (
    ALLOWED_UPLOAD_EXTENSIONS,
    DOCUMENT_VIEW_COLUMNS,
    DOCUMENT_VIEW_FILTERS,
    DOCUMENT_VIEW_MAX_WIDTH,
    DOCUMENT_VIEW_MIN_WIDTH,
    DOCUMENT_VIEW_SORT_FIELDS,
    LEGACY_VIEW_COLUMN_ALIASES,
    MAX_UPLOAD_SIZE,
    ZONE_STATUS_MAP,
    ZONE_SUITABILITY_MAP,
    _code_prefix,
    _document_row,
    _effective_zone,
    _initial_state_for_folder,
    _is_canonical_zone_folder,
    _states_matching,
    _suitability_for_zone,
    _zone_filter_q,
    generate_gost_code,
    logger,
    ru_plural,
)

from storage.domain.services.access import (
    _allowed_section_ids,
    _check_company_access,
    _clear_profile_cache,
    _ensure_content_manager,
    _ensure_project_access,
    _is_company_admin,
    _is_gip_or_admin,
    _is_organization_manager,
    _is_project_admin,
    _is_project_gip,
    _is_project_participant,
    _is_task_participant,
    _project_gip_user,
    _project_gip_user_id,
    _user_role,
    _validate_gip_role,
    attach_user_to_company,
    can_archive_project,
    can_create_project,
    can_delete_project,
    can_edit_project,
    can_manage_project_participants,
    can_restore_project,
    get_accessible_documents,
    get_accessible_projects,
    get_accessible_sections,
    get_deleted_projects,
    get_my_company,
    get_project_membership,
    get_selectable_sections,
    get_user_company,
    list_project_participants,
)

from storage.domain.services.permissions import (
    check_read_permission,
    check_write_permission,
    check_zone_permission,
    get_readable_documents,
)

from storage.domain.services.project_views import (
    get_document_view,
    get_project_documents_for_view,
    get_project_documents_queryset,
    get_sections_with_counts,
    list_document_views,
    normalize_document_view_config,
    save_document_view,
    update_project_member_role,
)

from storage.domain.services.folders import (
    _folder_code_chain,
    _folder_code_exists,
    _folder_full_code,
    _folder_subtree_ids,
    _is_absolute_folder_code,
    _next_folder_code,
    _refresh_folder_subtree,
    create_folder,
    get_flat_folders,
    get_folder_mark_id,
    get_folder_tree,
    move_folder,
    rename_folder,
    rename_section,
    reorder_folders,
)

from storage.domain.services.project_structure import (
    _create_ird_structure,
    _create_mark_folder,
    _create_pd_structure,
    _create_rd_structure,
    _ensure_project_sections,
    _ensure_project_zones,
    _ensure_root_superfolders,
    _get_or_create_common_section,
    _populate_project_template,
    reset_project_structure,
)

from storage.domain.services.projects import (
    _UNSET,
    _customer_in_company,
    _refresh_project_full_codes,
    archive_project,
    create_customer,
    create_project,
    create_section,
    delete_project,
    list_customers,
    resolve_customer_name,
    restore_project,
    update_project,
)

from storage.domain.services.section_lifecycle import (
    SECTION_ARCHIVED,
    SECTION_REMOVED,
    archive_section,
    delete_section,
    mark_section_active,
    mark_section_archived,
    remove_section,
    restore_section,
)

from storage.domain.services.document_move import (
    _create_changeset_approval,
    _create_changeset_release,
    move_document,
    move_document_to_section,
    move_documents,
)

from storage.domain.services.trash import (
    _can_manage_share_link,
    can_purge_trash,
    delete_document,
    delete_documents,
    delete_folder,
    empty_trash,
    generate_share_link,
    get_documents_for_archive,
    get_folder_documents,
    get_trash,
    restore_document,
    restore_folder,
    revoke_share_link,
)

from storage.domain.services.change_permission_rules import (
    CHANGE_PERMISSION_REQUIRED_STATES,
    WIP_DOCUMENT_STATES,
    _expected_change_permission_message,
    _get_locked_change_permission_link,
    annul_document,
    can_create_change_permission,
    can_view_change_permission,
    change_permission_required,
    get_visible_change_permissions,
)

from storage.domain.services.change_permissions import (
    _ensure_change_permission_draft_editor,
    _next_change_number_for_document,
    _next_change_permission_code,
    _next_change_permission_original_number,
    _write_change_permission_original,
    abbreviate_document_codes,
    add_change_permission_document,
    annul_change_permission,
    approve_change_permission,
    can_annul_change_permission,
    can_approve_change_permission,
    can_download_change_permission_original,
    can_issue_document_copy,
    change_permission_requires_manager,
    close_document_copy_issues_on_archive_return,
    create_change_permission_draft,
    get_change_permission_print_rows,
    get_document_change_registration_rows,
    get_document_copy_issues_for_user,
    get_unapplied_change_permission,
    get_visible_document_copy_issues,
    issue_document_copy,
    mark_change_permission_applied,
    remove_change_permission_document,
    update_change_permission_draft,
)

# Ф2.1 (R20): реестр листов документа и изменения листов по версиям.
from storage.domain.services.document_sheets import (
    SHEET_KINDS,
    SHEET_KIND_FIELDS,
    copy_document_registry_to_version,
    create_sheet,
    delete_sheet,
    document_sheets,
    format_sheet_numbers,
    get_sheet_or_error,
    import_affected_sheets,
    normalize_sheet_kind,
    normalize_sheet_number,
    parse_sheet_numbers,
    register_version_sheets,
    require_registry,
    require_registry_filled_for_upload,
    set_version_sheet_changes,
    total_sheets,
    update_sheet,
    version_sheet_numbers,
)

# Р20-v2 (решение владельца 16.12.2026): режимы реестра листов.
from storage.domain.services.sheet_registry_policy import (
    FORM_10_NOT_PRINTED_REASON,
    FORM_9_NOT_PRINTED_REASON,
    REGISTRY_DOCUMENT,
    REGISTRY_MODE_LABELS,
    REGISTRY_NONE,
    REGISTRY_NOT_MAINTAINED_REASON,
    REGISTRY_VERSION,
    WIP_STATES,
    change_permission_print_blocked_reason,
    registry_is_maintained,
    registry_mode,
    registry_mode_label,
    version_registry_applies,
)

from storage.domain.services.change_registration import (
    change_table_unavailable_reason,
)

from storage.domain.services.workflow import (
    INTERNAL_ACTION_SPECS,
    STATUS_TRANSITIONS,
    SUITABILITY_TRANSITIONS,
    TRANSITION_ROLES,
    ZONE_WORKFLOW_ACTIONS,
    _STATUS_SUITABILITY,
    _ZONE_BY_STATUS,
    _apply_state,
    _clear_outcome_override,
    _get_or_create_zone_folder,
    _internal_permissions,
    _notify_zone_transition,
    _open_issues_count,
    _workflow_role_allowed,
    apply_outcome_override,
    approval_override_action,
    can_override_outcome,
    can_transition,
    document_actions,
    document_internal_actions,
    document_workflow_actions,
    get_zone_counts,
    sync_outcome_override,
    transition_document_zone,
    update_internal_status,
    validate_transition,
)

from storage.domain.services.documents import (
    DOC_TYPE_BY_EXTENSION,
    _detect_doc_type,
    _generate_document_code,
    _validate_version_reason,
    generate_vedomost,
    get_document_version_for_view,
    get_document_versions,
    search_documents,
    upload_document,
)

from storage.domain.services.issues import (
    ISSUE_CLOSED_STATUSES,
    ISSUE_CLOSING_LABELS,
    ISSUE_CREATOR_ROLES,
    ISSUE_DEVELOPER_STATUSES,
    ISSUE_REVIEWER_STATUSES,
    _can_edit_issue_answer,
    _decode_crop_image,
    _display_to_user,
    _draw_issue_marker,
    add_issue_comment,
    allowed_issue_statuses,
    check_issue_permission,
    create_issue,
    current_cycle_label,
    decorate_issue_lifecycle,
    delete_issue,
    delete_issue_crop,
    document_remarks,
    export_pdf_with_issues,
    get_issue_assignees,
    get_issues_for_version,
    issue_lifecycle_state,
    update_issue_answer,
    update_issue_status,
)

from storage.domain.services.section_selection import (
    ALL_SECTIONS,
    PRESET_SCOPES_BY_STAGE,
    PRESET_STAGES_BY_SCOPE,
    allowed_deploy_scopes,
    ensure_scope_allowed,
    is_all_sections,
    normalize_selected_section_codes,
    normalize_template_selected_codes,
    resolve_scope_selection,
    resolve_template_selection,
    scope_section_choices,
    scope_section_codes,
    template_section_codes,
)

from storage.domain.services.project_templates import (
    PRESET_SCOPES,
    _RE_SECTION_PREFIX,
    _deploy_mark_folder,
    _ensure_preset_folder,
    _populate_presets,
    _strip_sub_prefix,
    create_project_from_template,
    deploy_preset_to_project,
    pd_volume_name,
)

from storage.domain.services.company import (
    add_company_member,
    get_company_members,
    remove_company_member,
    update_company_info,
)

from storage.domain.services.feedback import (
    FEEDBACK_ADMIN_COMMENT_MAX_LENGTH,
    FEEDBACK_SCREENSHOT_EXTENSIONS,
    FEEDBACK_SCREENSHOT_MAX_SIZE,
    FEEDBACK_SCREENSHOT_TYPES,
    FEEDBACK_SUBMIT_RATE_LIMIT,
    FEEDBACK_SUBMIT_RATE_WINDOW_SECONDS,
    FeedbackRateLimited,
    _check_feedback_rate_limit,
    _notify_feedback_status_changed,
    _resolve_feedback_company,
    list_feedback,
    submit_feedback,
    update_feedback_status,
)

from storage.domain.services.api_gateway import (
    _check_api_token_admin,
    create_api_token,
    create_vor_items,
    get_pending_issues,
    get_project_specifications,
    list_api_tokens,
    revoke_api_token,
    sync_issues,
)

from storage.domain.services.design_tasks import (
    _COMMENT_REQUIRED,
    _DESIGN_TASK_FINAL_STATUSES,
    _DESIGN_TASK_TRANSITIONS,
    _NOT_TERMINAL_TASK_STATUSES,
    _design_task_url,
    _log_status_change,
    _notify_task,
    add_task_attachment,
    can_view_all_tasks,
    create_task,
    issue_task,
    list_tasks,
    task_summary_for_gip,
    tasks_matrix_for_project,
    tasks_requiring_attention,
    toggle_checklist_item,
    update_task_status,
)

from storage.domain.services.design_task_reminders import (
    _NOT_CLOSED_TASK_STATUSES,
    _OPEN_TASK_STATUSES,
    _deadline_tasks,
    _reminder_recipients,
    _send_task_deadline_notifications,
    notify_tasks_due_soon,
    notify_tasks_due_today,
    notify_tasks_overdue,
)

from storage.domain.services.rfi import (
    _RFI_ALLOWED_TRANSITIONS,
    _RFI_CAN_CHANGE,
    _RFI_STATUS_TRANSITIONS,
    _rfi_can_create,
    _rfi_check_can_change,
    _rfi_do_transition,
    _rfi_folder,
    _rfi_notify,
    _rfi_project_access,
    _rfi_url,
    _rfi_write_status_log,
    answer_rfi,
    attach_rfi_document,
    close_rfi,
    create_rfi,
    escalate_overdue_rfis,
    escalate_rfi,
    get_or_create_ird_subfolder,
    get_or_create_rfi_folder,
    list_rfis,
    register_rfi_response,
    rfi_summary_for_gip,
    rfis_requiring_attention,
    send_rfi,
    upload_rfi_document,
)

from storage.domain.services.spine_sections import (
    MAX_SNAPSHOT_SECTIONS,
    ORIGIN_MANUAL,
    ORIGIN_PRESET,
    SCHEMA_PRESET,
    SCHEMA_SECTIONS,
    STATE_ACTIVE,
    STATE_ARCHIVED,
    PresetNotFound,
    SectionSnapshotOverflow,
    build_preset_snapshot,
    build_preset_row,
    build_section_row,
    build_sections_snapshot,
    canonical_json,
    canonical_mark,
    iso_z,
    preset_key,
)

from storage.domain.services.spine_external_ids import (
    EXTERNAL_ID_MAX_LENGTH,
    STATUS_DUPLICATE,
    STATUS_OK,
    ExternalIdConflict,
    ExternalIdFactInvalid,
    ExternalIdObjectMismatch,
    ExternalIdRegistryError,
    ExternalIdVersionRollback,
    RegistrationResult,
    get_external_id,
    list_external_ids,
    register_external_id,
)

from storage.domain.services.external_id_duplicates import (
    DuplicateValue,
    FieldDuplicates,
    collect_external_id_duplicates,
)

from storage.domain.services.spine_assignments import (
    KIND_OBJECT_TYPE,
    KIND_SECTION,
    REASON_REQUIRED,
    SCHEMA_ASSIGNMENT,
    VALUE_ALREADY_SET,
    AssignmentOutcome,
    AssignmentReasonRequired,
    AssignmentRejected,
    AssignmentValueAlreadySet,
    apply_assignment,
    build_assignment_fact,
    clean_assignment_input,
    list_assignments,
)

from storage.domain.services.spine_release_stages import (
    REASON_EMPTY_SECTION_SCOPE,
    REASON_UNKNOWN_STAGE,
    SCHEMA_STAGE,
    STATUS_PARTIAL,
    WARNING_ARCHIVED_SECTION,
    ReleaseStageEmptyScope,
    ReleaseStageOutcome,
    ReleaseStageRejected,
    ReleaseStageUnknownSections,
    ReleaseStageUnknownStage,
    apply_release_stage,
    build_stage_fact,
    clean_stage_input,
    get_release_stage,
    list_release_stages,
    merge_milestones,
    normalize_section_scope,
    validate_section_scope,
)

from storage.domain.services.spine_backlog import (
    REASON_EMPTY_ITEMS,
    REASON_IDEMPOTENCY_CONFLICT,
    REASON_OBJECT_MISMATCH,
    REASON_PAYLOAD_REJECTED,
    REASON_UNKNOWN_SECTION_CODE,
    REASON_VERSION_ROLLBACK,
    SCHEMA_BACKLOG,
    WARNING_ARCHIVED_SECTION,
    BacklogEmptyItems,
    BacklogItemRejected,
    BacklogOutcome,
    BacklogRejected,
    apply_backlog,
    build_envelope_version,
    build_item_fact,
    clean_backlog_envelope,
    clean_item_input,
    list_backlog_items,
    section_state_map,
)

# Ф2.1 (R4), шаг 1: оценки заданий в нормо-часах и фильтр «по циклам».
from storage.domain.services.task_cycle_filter import (
    CYCLE_FILTER_UNASSIGNED,
    cycle_choices,
    cycle_filter_label,
    cycle_filter_value,
    filter_estimates_by_cycle,
    filter_queryset_by_cycle,
    filter_tasks_by_cycle,
    parse_cycle_filter,
)

# Ф2.1, шаг 2: скорость цикла из оценок принятых комплектов (К4).
from storage.domain.services.cycle_speed import (
    ACCEPTED_INCREMENT_STATUSES,
    current_increment_statuses,
    cycle_speed,
    speed_payload,
)

from storage.domain.services.task_estimates import (
    BACKLOG_EXTERNAL_ID_MAX_LENGTH,
    COMMENT_MAX_LENGTH,
    MAX_NORM_HOURS,
    MIN_NORM_HOURS,
    UNSET_BINDING,
    EstimateAccessDenied,
    EstimateConflict,
    EstimateInputInvalid,
    accept_gip_estimate,
    backlog_choices,
    can_manage_estimates,
    discrepancy_counts,
    discrepancy_counts_by_cycle,
    estimate_for_task,
    estimates_by_task,
    estimates_for_project,
    history_for_estimate,
    keep_local_estimate,
    norm_hours_totals_by_cycle_accepted,
    norm_hours_totals_by_cycle_all,
    parse_norm_hours,
    set_estimate,
    sync_gip_snapshots,
)

# Плановый объём работ в чел-часах по разделам и отклонение факт↔план
# (решение владельца: «объем работ в чел-часах вводят Руководители разделов
# по результату своей оценки»). Публичный API — как у оценок заданий.
from storage.domain.services.plan_volume import (
    FACT_BASIS,
    PLAN_BASIS as PLAN_VOLUME_BASIS,
    PlanVolumeAccessDenied,
    PlanVolumeInputInvalid,
    can_manage_section_plan,
    delete_section_plan_volume,
    history_for_volume,
    managed_section_ids,
    parse_plan_hours,
    plan_volume_for_section,
    plan_volume_not_available_reason,
    plan_volume_report,
    plan_volumes_by_section,
    set_section_plan_volume,
)
