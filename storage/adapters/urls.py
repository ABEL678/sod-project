from django.urls import path

from storage.adapters import views

app_name = 'storage'

urlpatterns = [
    path('', views.ProjectListView.as_view(), name='project_list'),
    path('dashboard/', views.DashboardView.as_view(), name='dashboard'),
    path(
        'dashboard/attach-company/',
        views.AttachCompanyView.as_view(),
        name='attach_company',
    ),
    path('feedback/submit/', views.SubmitFeedbackView.as_view(), name='feedback_submit'),
    path(
        'feedback/<int:feedback_id>/status/',
        views.FeedbackStatusUpdateView.as_view(),
        name='feedback_status_update',
    ),
    path('feedback/', views.FeedbackListView.as_view(), name='feedback_list'),
    path(
        'dashboard/member/<int:pk>/edit/',
        views.EditMemberView.as_view(),
        name='edit_member',
    ),
    path(
        'dashboard/member/<int:pk>/delete/',
        views.DeleteMemberView.as_view(),
        name='delete_member',
    ),
    path('customers/', views.CustomerListView.as_view(), name='customer_list'),
    path('customers/create/', views.CustomerCreateView.as_view(), name='customer_create'),
    # SPEC 2.0, волна 4 (W4-2): раздел «РВИ» — отдельная вкладка,
    # не внутри документов. Список/карточка/создание/утверждение.
    path('rvi/', views.ChangePermissionListView.as_view(), name='change_permission_list'),
    path('rvi/create/', views.ChangePermissionCreateView.as_view(), name='change_permission_create'),
    path('rvi/<int:permission_id>/', views.ChangePermissionDetailView.as_view(), name='change_permission_detail'),
    path('rvi/<int:permission_id>/edit/', views.ChangePermissionEditView.as_view(), name='change_permission_edit'),
    path('rvi/<int:permission_id>/approve/', views.ChangePermissionApproveView.as_view(), name='change_permission_approve'),
    path('rvi/<int:permission_id>/annul/', views.ChangePermissionAnnulView.as_view(), name='change_permission_annul'),
    path('rvi/<int:permission_id>/print/', views.ChangePermissionPrintView.as_view(), name='change_permission_print'),
    path('rvi/<int:permission_id>/print/pdf/', views.ChangePermissionPrintPdfView.as_view(), name='change_permission_print_pdf'),
    path('rvi/<int:permission_id>/documents/add/', views.ChangePermissionDocumentAddView.as_view(), name='change_permission_document_add'),
    path('rvi/<int:permission_id>/documents/<int:document_id>/remove/', views.ChangePermissionDocumentRemoveView.as_view(), name='change_permission_document_remove'),
    path('projects/create/', views.ProjectCreateView.as_view(), name='project_create'),
    # Фрагмент чекбоксов разделов набора для формы создания проекта (HTMX):
    # перерисовывается при смене типа объекта или состава разделов.
    path(
        'projects/create/sections/',
        views.ProjectSectionsFormView.as_view(),
        name='project_sections_form',
    ),
    path('projects/<int:project_id>/edit/', views.ProjectEditView.as_view(), name='project_edit'),
    path('projects/<int:project_id>/archive/', views.ProjectArchiveView.as_view(), name='project_archive'),
    path('projects/<int:project_id>/delete/', views.ProjectDeleteView.as_view(), name='project_delete'),
    path(
        'projects/<int:project_id>/restore/',
        views.ProjectRestoreView.as_view(),
        name='project_restore',
    ),
    path(
        'projects/<int:project_id>/reset-structure/',
        views.ProjectResetStructureView.as_view(),
        name='project_reset_structure',
    ),
    path('projects/<int:pk>/', views.ProjectDetailView.as_view(), name='project_detail'),
    # Этап 3 (спека 4.1–4.2): задания между разделами. Список — вкладка
    # ?tab=tasks в ProjectDetailView; форма — отдельная страница.
    path(
        'projects/<int:project_id>/tasks/new/',
        views.TaskCreateView.as_view(),
        name='task_create',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/issue/',
        views.TaskIssueActionView.as_view(),
        name='task_issue',
    ),
    # Этап 6 (спека 4.4): дашборд ГИПа — сводка, «Требуют внимания» и
    # экспорт открытых заданий в Excel. Доступ — только ГИП/админ
    # (can_view_all_tasks). Объявлены до tasks/<int:task_id>/ для
    # читаемости; int-конвертер литерал 'dashboard' не съедает.
    path(
        'projects/<int:project_id>/tasks/dashboard/',
        views.TaskDashboardView.as_view(),
        name='task_dashboard',
    ),
    path(
        'projects/<int:project_id>/tasks/dashboard/export/',
        views.TaskDashboardExportView.as_view(),
        name='task_dashboard_export',
    ),
    path(
        'projects/<int:project_id>/tasks/dashboard/api/',
        views.TaskDashboardApiView.as_view(),
        name='task_dashboard_api',
    ),
    # M6 (план :283): выгрузка «Матрицы заданий» — одна вьюха
    # ?format=xlsx|pdf (формат обязателен), доступ — ГИП/админ.
    path(
        'projects/<int:project_id>/tasks/matrix/export/',
        views.MatrixExportView.as_view(),
        name='task_matrix_export',
    ),
    # Ф2.1 (R4), шаг 1: оценки заданий в нормо-часах (источник — элемент
    # состава работ ГИП по external_id, локальная корректировка с автором)
    # и фильтр «по циклам» в списке заданий. JSON-API и форма вкладки
    # «Задания»; правила — в сервисах task_estimates / task_cycle_filter.
    # Литералы объявлены до tasks/<int:task_id>/, как у dashboard/.
    path(
        'projects/<int:project_id>/tasks/api/',
        views.TaskListApiView.as_view(),
        name='task_list_api',
    ),
    path(
        'projects/<int:project_id>/estimates/api/',
        views.TaskEstimatesApiView.as_view(),
        name='task_estimates_api',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/estimate/',
        views.TaskEstimateSetView.as_view(),
        name='task_estimate_set',
    ),
    # Читаемый путь к полной истории оценок задания (R4, S-1 аудита Ф2.1).
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/estimate/history/',
        views.TaskEstimateHistoryApiView.as_view(),
        name='task_estimate_history_api',
    ),
    # Ф2.1, шаг 2: ручное разрешение расхождения «локальная оценка ↔ снимок
    # ГИП» — два явных действия (принять ГИП / оставить локальное).
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/estimate/gip/',
        views.TaskEstimateGipDecisionView.as_view(),
        name='task_estimate_gip_decision',
    ),
    # Ф2.1, шаг 2: скорость цикла из оценок принятых комплектов (К4).
    path(
        'projects/<int:project_id>/speed/api/',
        views.CycleSpeedApiView.as_view(),
        name='cycle_speed_api',
    ),
    # Плановый объём работ в чел-часах по разделам (решение владельца:
    # «объем работ в чел-часах вводят Руководители разделов по результату
    # своей оценки»): страница с планом, фактом и отклонением, форма ввода и
    # JSON-API. Правила прав и значений — в сервисе plan_volume.
    path(
        'projects/<int:project_id>/plan-volumes/',
        views.SectionPlanVolumesView.as_view(),
        name='section_plan_volumes',
    ),
    path(
        'projects/<int:project_id>/plan-volumes/set/',
        views.SectionPlanVolumeSetView.as_view(),
        name='section_plan_volume_set',
    ),
    path(
        'projects/<int:project_id>/plan-volumes/api/',
        views.SectionPlanVolumesApiView.as_view(),
        name='section_plan_volumes_api',
    ),
    # Этап R2: RFI — запросы информации
    path(
        'projects/<int:project_id>/rfis/new/',
        views.RfiCreateView.as_view(),
        name='rfi_create',
    ),
    path(
        'projects/<int:project_id>/rfis/<int:rfi_id>/',
        views.RfiDetailView.as_view(),
        name='rfi_detail',
    ),
    path(
        'projects/<int:project_id>/rfis/<int:rfi_id>/action/',
        views.RfiStatusActionView.as_view(),
        name='rfi_status',
    ),
    path(
        'projects/<int:project_id>/rfis/<int:rfi_id>/documents/',
        views.RfiDocumentActionView.as_view(),
        name='rfi_document',
    ),
    # Этап 4 (спека 4.3): карточка задания и POST-действия (статус,
    # вложения, чек-лист). Вьюхи тонкие — матрица переходов и права
    # в сервисах update_task_status / add_task_attachment /
    # toggle_checklist_item.
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/',
        views.TaskDetailView.as_view(),
        name='task_detail',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/status/',
        views.TaskStatusActionView.as_view(),
        name='task_status',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/attachments/',
        views.TaskAttachmentActionView.as_view(),
        name='task_attachment',
    ),
    path(
        'projects/<int:project_id>/tasks/<int:task_id>/checklist/',
        views.TaskChecklistActionView.as_view(),
        name='task_checklist',
    ),
    path('projects/<int:project_id>/sections/create/', views.SectionCreateView.as_view(), name='section_create'),
    path('sections/<int:section_id>/rename/', views.SectionRenameView.as_view(), name='section_rename'),
    path('projects/<int:project_id>/folders/create/', views.FolderCreateView.as_view(), name='folder_create'),
    path('projects/<int:project_id>/folders/create-form/', views.FolderCreateFormView.as_view(), name='folder_create_form'),
    path('projects/<int:project_id>/folders/suggest/', views.FolderSuggestView.as_view(), name='folder_suggest'),
    path('documents/<int:document_id>/move/', views.DocumentMoveView.as_view(), name='document_move'),
    path('documents/<int:document_id>/workflow/', views.DocumentWorkflowView.as_view(), name='document_workflow'),
    path('documents/<int:document_id>/internal-status/', views.DocumentInternalStatusView.as_view(), name='document_internal_status_update'),
    path('documents/<int:document_id>/code/', views.DocumentCodeUpdateView.as_view(), name='document_code_update'),
    path('documents/<int:document_id>/delete/', views.DocumentDeleteView.as_view(), name='document_delete'),
    path('folders/<int:folder_id>/move/', views.FolderMoveView.as_view(), name='folder_move'),
    path('projects/<int:project_id>/folders/reorder/', views.FolderReorderView.as_view(), name='folder_reorder'),
    path('projects/<int:project_id>/bulk/', views.DocumentBulkActionView.as_view(), name='document_bulk_action'),
    path('projects/<int:project_id>/trash/restore/', views.TrashRestoreView.as_view(), name='trash_restore'),
    path('projects/<int:project_id>/trash/clear/', views.TrashClearView.as_view(), name='trash_clear'),
    path('folders/<int:folder_id>/rename/', views.FolderRenameView.as_view(), name='folder_rename'),
    path('folders/<int:folder_id>/rename-form/', views.FolderRenameFormView.as_view(), name='folder_rename_form'),
    path('folders/<int:folder_id>/delete/', views.FolderDeleteView.as_view(), name='folder_delete'),
    path('folders/<int:folder_id>/download/', views.FolderDownloadView.as_view(), name='folder_download'),
    path('documents/<int:document_id>/share/', views.DocumentShareLinkView.as_view(), name='document_share_link'),
    path(
        'documents/<int:document_id>/share/revoke/',
        views.DocumentShareRevokeView.as_view(),
        name='document_share_revoke',
    ),
    path('projects/<int:project_id>/search/', views.SearchView.as_view(), name='search'),
    path('projects/<int:project_id>/upload-ajax/', views.DocumentUploadAjaxView.as_view(), name='document_upload_ajax'),
    path('projects/<int:project_id>/views/save/', views.DocumentViewSaveView.as_view(), name='document_view_save'),
    path(
        'projects/<int:project_id>/memberships/<int:membership_id>/role/',
        views.MembershipRoleUpdateView.as_view(),
        name='membership_role_update',
    ),
    path('documents/<int:pk>/', views.DocumentDetailView.as_view(), name='document_detail'),
    path(
        'documents/<int:document_id>/copy-issues/',
        views.DocumentCopyIssuePartialView.as_view(),
        name='document_copy_issues_partial',
    ),
    path(
        'documents/<int:document_id>/copy-issue/modal/',
        views.DocumentCopyIssueModalView.as_view(),
        name='document_copy_issue_modal',
    ),
    path(
        'documents/<int:document_id>/copy-issue/',
        views.DocumentCopyIssueCreateView.as_view(),
        name='document_copy_issue_create',
    ),
    path(
        'documents/<int:document_id>/changes-table/',
        views.DocumentChangeTablePrintView.as_view(),
        name='document_changes_table',
    ),
    path(
        'documents/<int:document_id>/changes-table/pdf/',
        views.DocumentChangeTablePdfView.as_view(),
        name='document_changes_table_pdf',
    ),
    # Ф2.1 (R20): реестр листов документа и раскладка изменений по версиям.
    path(
        'documents/<int:document_id>/sheets/',
        views.DocumentSheetsView.as_view(),
        name='document_sheets',
    ),
    path(
        'documents/<int:document_id>/sheets/<int:sheet_id>/',
        views.DocumentSheetActionView.as_view(),
        name='document_sheet_action',
    ),
    path(
        'documents/<int:document_id>/sheets/version/<int:version_id>/',
        views.DocumentVersionSheetsView.as_view(),
        name='document_version_sheets',
    ),
    path('download/<int:version_id>/', views.DocumentDownloadView.as_view(), name='document_download'),
    path(
        'documents/<int:document_id>/pdf-with-issues/',
        views.document_pdf_with_issues,
        name='document_pdf_with_issues',
    ),
    path('projects/<int:project_id>/export/', views.ExportVedomostView.as_view(), name='export_vedomost'),
    path('projects/<int:project_id>/mail-import/', views.SimulateMailImportView.as_view(), name='simulate_mail_import'),
    path('palette/', views.PaletteSearchView.as_view(), name='palette_search'),
    path('offline/', views.OfflineView.as_view(), name='offline'),
    path('sw.js', views.ServiceWorkerView.as_view(), name='service_worker'),
]
