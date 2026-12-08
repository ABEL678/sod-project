"""Бизнес-логика приложения storage — доменный сервисный слой.

Пакет собран разбиением прежнего ``storage/domain/services.py``
(шаг ТД-1, план волн §11.1). Имена прежнего модуля реэкспортируются
здесь, поэтому ``from storage.domain.services import X`` и
``services.X`` работают без правок вызывающего кода.
"""

import base64
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import io
import logging
import re
from django.conf import settings
import uuid
from django.contrib.contenttypes.models import ContentType
from PIL import Image, UnidentifiedImageError
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.validators import validate_email
from django.db.models import (
    Count,
    Exists,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
)
from django.db import transaction
from django.utils import timezone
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
    delete_issue,
    delete_issue_crop,
    export_pdf_with_issues,
    get_issue_assignees,
    get_issues_for_version,
    update_issue_answer,
    update_issue_status,
)

from storage.domain.services.project_templates import (
    PRESET_SCOPES,
    _PRESET_STAGES_BY_SCOPE,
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
