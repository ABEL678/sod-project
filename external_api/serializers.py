from decimal import Decimal
import re

from django.utils import timezone
from rest_framework import serializers

from issues.models import Issue
from storage.domain.models import DesignTask, Project, RfiTask, Specification
from storage.domain.services.spine_assignments import (
    EXTERNAL_ID_MAX_LENGTH,
    INITIATOR_LABEL_MAX_LENGTH,
    NAME_MAX_LENGTH,
    REASON_MAX_LENGTH,
    REASON_REQUIRED,
    AssignmentReasonRequired,
    AssignmentRejected,
    clean_assignment_input,
)
from storage.domain.services.spine_backlog import (
    REASON_EMPTY_ITEMS,
    RELEASE_STAGE_EXTERNAL_ID_MAX_LENGTH,
    BacklogEmptyItems,
    BacklogRejected,
    clean_backlog_envelope,
)
from storage.domain.services.spine_release_stages import (
    CREATED_BY_LABEL_MAX_LENGTH,
    REASON_UNKNOWN_STAGE,
    ReleaseStageEmptyScope,
    ReleaseStageRejected,
    ReleaseStageUnknownStage,
    clean_stage_input,
)
from storage.domain.services.spine_stage_scope import (
    REASON_EMPTY_SECTION_SCOPE,
    SECTION_CODE_MAX_LENGTH,
    SECTION_SCOPE_MAX_ITEMS,
)


# Маппинг статусов DesignTask → ga_status (раздел 10.4 плана RFI).
GA_STATUS_MAP = {
    DesignTask.Status.DRAFT: 'NOT_STARTED',
    DesignTask.Status.ISSUED: 'NOT_STARTED',
    DesignTask.Status.IN_PROGRESS: 'IN_PROGRESS',
    DesignTask.Status.ON_HOLD: 'REWORK',
    DesignTask.Status.COMPLETED: 'REVIEW',
    DesignTask.Status.REVIEW: 'REVIEW',
    DesignTask.Status.ACCEPTED: 'DONE',
    DesignTask.Status.RETURNED: 'REWORK',
    DesignTask.Status.CANCELLED: 'CANCELLED',
}


def _user_data(user):
    if user is None:
        return None
    return {'username': user.username, 'full_name': user.get_full_name() or user.username}


class ApiTaskReadSerializer(serializers.Serializer):
    """Дизайн-задание для внешнего API (формат раздела 10.4)."""

    id = serializers.IntegerField()
    external_id = serializers.CharField(allow_null=True)
    title = serializers.CharField()
    description = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField(source='get_status_display')
    ga_status = serializers.SerializerMethodField()
    priority = serializers.CharField()
    priority_label = serializers.CharField(source='get_priority_display')
    source_section = serializers.SerializerMethodField()
    target_section = serializers.SerializerMethodField()
    author = serializers.SerializerMethodField()
    assignee = serializers.SerializerMethodField()
    due_date = serializers.DateField(allow_null=True)
    is_overdue = serializers.SerializerMethodField()
    overdue_days = serializers.SerializerMethodField()
    days_until_deadline = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    url = serializers.SerializerMethodField()

    def get_ga_status(self, task):
        return GA_STATUS_MAP.get(task.status, 'NOT_STARTED')

    def get_source_section(self, task):
        s = task.source_section
        return {'code': s.code, 'name': s.name} if s else None

    def get_target_section(self, task):
        s = task.target_section
        return {'code': s.code, 'name': s.name} if s else None

    def get_author(self, task):
        return _user_data(task.author)

    def get_assignee(self, task):
        return _user_data(task.assignee)

    def get_is_overdue(self, task):
        today = timezone.localdate()
        return bool(task.due_date and task.due_date < today)

    def get_overdue_days(self, task):
        today = timezone.localdate()
        if task.due_date and task.due_date < today:
            return (today - task.due_date).days
        return 0

    def get_days_until_deadline(self, task):
        today = timezone.localdate()
        if task.due_date:
            delta = (task.due_date - today).days
            return max(delta, 0)
        return None

    def get_url(self, task):
        from django.urls import reverse
        return reverse('storage:task_detail', args=[task.project_id, task.pk])


class ApiRfiReadSerializer(serializers.Serializer):
    """RFI для внешнего API (формат раздела 10.5)."""

    id = serializers.IntegerField()
    number = serializers.IntegerField()
    number_display = serializers.SerializerMethodField()
    external_id = serializers.CharField(allow_null=True)
    title = serializers.CharField(source='subject')
    description = serializers.CharField(source='reason')
    status = serializers.CharField()
    status_label = serializers.CharField(source='get_status_display')
    ga_rfi_state = serializers.CharField(source='status')
    author = serializers.SerializerMethodField()
    assignee = serializers.SerializerMethodField()
    rfi_due_date = serializers.DateField(allow_null=True)
    is_overdue = serializers.SerializerMethodField()
    overdue_days = serializers.SerializerMethodField()
    sent_at = serializers.DateTimeField(allow_null=True)
    answered_at = serializers.DateTimeField(allow_null=True)
    registered_at = serializers.DateTimeField(allow_null=True)
    escalated_at = serializers.DateTimeField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    request_document = serializers.SerializerMethodField()
    response_document = serializers.SerializerMethodField()
    url = serializers.SerializerMethodField()

    def get_number_display(self, rfi):
        return f'RFI-{rfi.number:02d}'

    def get_author(self, rfi):
        return _user_data(rfi.author)

    def get_assignee(self, rfi):
        return _user_data(rfi.assignee)

    def get_is_overdue(self, rfi):
        today = timezone.localdate()
        return bool(rfi.rfi_due_date and rfi.rfi_due_date < today)

    def get_overdue_days(self, rfi):
        today = timezone.localdate()
        if rfi.rfi_due_date and rfi.rfi_due_date < today:
            return (today - rfi.rfi_due_date).days
        return 0

    def get_request_document(self, rfi):
        if rfi.document_request:
            return {'code': rfi.document_request.code, 'name': rfi.document_request.name}
        return None

    def get_response_document(self, rfi):
        if rfi.document_response:
            return {'code': rfi.document_response.code, 'name': rfi.document_response.name}
        return None

    def get_url(self, rfi):
        from django.urls import reverse
        return reverse('storage:rfi_detail', args=[rfi.project_id, rfi.pk])


class ProjectCreateSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=255)
    customer = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        default="",
    )
    base_code = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        default="",
    )
    template_key = serializers.ChoiceField(
        choices=["PD_87", "RD_GOST", "FULL"],
        required=False,
        default="FULL",
    )

    def validate_code(self, value):
        if Project.objects.filter(code=value).exists():
            raise serializers.ValidationError(
                "Проект с таким кодом уже существует."
            )
        return value


class SpecificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Specification
        fields = [
            "id",
            "code",
            "name",
            "section_code",
            "unit",
            "quantity",
            "note",
        ]


class VorItemSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=100)
    name = serializers.CharField(max_length=255)
    unit = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )
    quantity = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
    )
    section_code = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )


class IssueSyncSerializer(serializers.Serializer):
    external_id = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=100,
    )
    document_code = serializers.CharField(max_length=100)
    issue_text = serializers.CharField()
    status = serializers.ChoiceField(
        # Схема принимает все статусы, включая закрывающие: закрытие из канала
        # — отказ ПО ЭЛЕМЕНТУ (``rejected[]`` ответа 200), а не 422 на конверт.
        # Решение владельца: «Внешний канал … может сам прислать замечанию
        # статус "закрыто" или "аннулировано". закрытие через него запрещаем.»
        # Правило живёт в домене (``sync_issues`` /
        # ``external_channel_status_rejection``), не здесь.
        choices=[code for code, _ in Issue.STATUS_CHOICES],
        required=False,
        default="NEW",
    )
    page_number = serializers.IntegerField(
        required=False, allow_null=True, min_value=1
    )
    x_ratio = serializers.FloatField(
        required=False, allow_null=True, min_value=0, max_value=1
    )
    y_ratio = serializers.FloatField(
        required=False, allow_null=True, min_value=0, max_value=1
    )

    def validate(self, attrs):
        has_page = attrs.get("page_number") is not None
        has_x = attrs.get("x_ratio") is not None
        has_y = attrs.get("y_ratio") is not None
        if any((has_page, has_x, has_y)) and not all(
            (has_page, has_x, has_y)
        ):
            raise serializers.ValidationError(
                "page_number, x_ratio и y_ratio задаются вместе"
            )
        return attrs


class IssuePendingSerializer(serializers.ModelSerializer):
    document_code = serializers.CharField(source="document.code")
    text = serializers.CharField(source="description")
    external_id = serializers.CharField(allow_null=True)
    assignee_username = serializers.SerializerMethodField()

    class Meta:
        model = Issue
        fields = [
            "id",
            "external_id",
            "document_code",
            "text",
            "status",
            "created_at",
            "assignee_username",
        ]

    def get_assignee_username(self, issue):
        return issue.assignee.username if issue.assignee else None


class AssignmentDateTimeField(serializers.DateTimeField):
    """Момент спайна: ISO-8601 **с часовым поясом** (§2 контракта).

    DRF приводит наивную строку к aware-значению в текущем поясе, то есть
    молча достраивает то, чего клиент не сказал. Для контракта это недопустимо:
    «14:30:00» без пояса — либо UTC, либо местное время, и угадывание сдвигает
    факт задания на часы. Поэтому пояс требуется в самой строке; формат ответа
    и хранения — UTC с ``Z`` (§2).
    """

    _TZ_SUFFIX_RE = re.compile(r'(Z|z|[+-]\d{2}:?\d{2})$')

    def to_internal_value(self, value):
        moment = super().to_internal_value(value)
        if isinstance(value, str) and not self._TZ_SUFFIX_RE.search(value.strip()):
            raise serializers.ValidationError(
                'ожидался момент с часовым поясом (Z или +hh:mm) — §2'
            )
        return moment


class AssignmentSyncSerializer(serializers.Serializer):
    """Задание сверху — схема ``k6-assignment-v1`` (§3.7 контракта спайна).

    Тело несёт ровно один объект: тип объекта проекта **или** один раздел.
    Поля и границы — дословно из таблицы атрибутов §3.7. Проверка значений —
    :func:`storage.domain.services.clean_assignment_input` (единственная точка
    правил домена): сериализатор отвечает только за типы, длины и за то, чтобы
    отказ домена превратился в ``422 payload_rejected`` с нужным
    ``details.reason`` (``reason_required`` — отдельный код §2.3).

    ``project_code`` сверяется с кодом из пути: путь — периметр запроса, и
    расхождение с телом не «пустое совпадение», а неверное тело (``422``), а не
    ``404``: проект из пути существует, но задание адресовано другому.
    """

    external_id = serializers.CharField(
        max_length=EXTERNAL_ID_MAX_LENGTH,
    )
    project_code = serializers.CharField(max_length=50)
    kind = serializers.CharField(max_length=20)
    # Точная граница значения (≤20 по §3.7) — правило домена: у `kind` разные
    # перечни, поэтому здесь только грубый предел длины, чтобы отказ формы был
    # внятным ("value: длина … больше 20"), а не "max_length".
    value = serializers.CharField(max_length=255)
    name = serializers.CharField(
        max_length=NAME_MAX_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    reason = serializers.CharField(
        max_length=REASON_MAX_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    initiator_label = serializers.CharField(
        max_length=INITIATOR_LABEL_MAX_LENGTH,
    )
    assigned_at = AssignmentDateTimeField()
    payload_version = serializers.CharField(max_length=40)

    def validate(self, attrs):
        expected_code = self.context.get("project_code")
        if expected_code and attrs["project_code"] != expected_code:
            raise serializers.ValidationError(
                "project_code не совпадает с кодом проекта в пути",
                code="project_code_mismatch",
            )
        try:
            cleaned = clean_assignment_input(
                kind=attrs["kind"],
                value=attrs["value"],
                name=attrs.get("name", ""),
                reason=attrs.get("reason", ""),
                initiator_label=attrs["initiator_label"],
                assigned_at=attrs["assigned_at"],
                payload_version=attrs["payload_version"],
            )
        except AssignmentReasonRequired as exc:
            raise serializers.ValidationError(str(exc), code=REASON_REQUIRED)
        except AssignmentRejected as exc:
            raise serializers.ValidationError(str(exc), code="payload_rejected")
        attrs.update(cleaned)
        return attrs


class GoalCandidateSerializer(serializers.Serializer):
    """Кандидат цели цикла (§5.2, ``goal_candidate``).

    Кандидат, а не цель: ``Wave.goal`` фиксирует СОД по своей процедуре (§5.7),
    поэтому в К2 едет только формулировка и момент утверждения в ГИП.
    """

    formulation = serializers.CharField(max_length=500)
    approved_at = AssignmentDateTimeField(required=False, allow_null=True)


class ReleaseStageSyncSerializer(serializers.Serializer):
    """Этап выпуска — схема ``k2-stage-v1`` (§5.2 контракта спайна).

    Поля и границы — дословно из таблицы §5.2. Проверка значений —
    :func:`storage.domain.services.clean_stage_input` (единственная точка
    правил домена): сериализатор отвечает за типы и длины, а домен — за
    перечни ``stage``/``status`` и за отказы с ``details.reason``
    (``unknown_stage`` — §1.3, ``empty_section_scope`` — §5.2.1).

    **Сверка ``section_scope`` с составом проекта здесь не выполняется**:
    неизвестный код — это ``409 state_conflict`` (§5.2.1), а не отказ схемы.
    Сериализатор проверяет только форму списка (строки ≤20, ≤200 элементов);
    существование кодов и архивный признак проверяет сервис до записи.

    ``milestones`` принимается списком «как есть», без поэлементной проверки:
    отклонённая веха — это ``partial`` с ``rejected[]`` (§5.3 шаг 6), а не
    ``422`` на весь конверт, поэтому элементы разбирает сервис.
    """

    payload_version = serializers.CharField(max_length=40)
    project_code = serializers.CharField(max_length=50)
    external_id = serializers.CharField(max_length=EXTERNAL_ID_MAX_LENGTH)
    name = serializers.CharField(max_length=NAME_MAX_LENGTH)
    stage = serializers.CharField(max_length=2)
    status = serializers.CharField(max_length=20)
    planned_start_date = serializers.DateField(
        required=False, allow_null=True, default=None,
    )
    planned_end_date = serializers.DateField(
        required=False, allow_null=True, default=None,
    )
    actual_start_date = serializers.DateField(
        required=False, allow_null=True, default=None,
    )
    actual_end_date = serializers.DateField(
        required=False, allow_null=True, default=None,
    )
    created_by_label = serializers.CharField(
        max_length=CREATED_BY_LABEL_MAX_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    approved_at = AssignmentDateTimeField(required=False, allow_null=True)
    milestones = serializers.ListField()
    goal_candidate = GoalCandidateSerializer(required=False, allow_null=True)
    notified_by_owner = serializers.BooleanField()
    section_scope = serializers.ListField(
        child=serializers.CharField(
            max_length=SECTION_CODE_MAX_LENGTH,
            allow_blank=False,
        ),
        max_length=SECTION_SCOPE_MAX_ITEMS,
        required=False,
        allow_null=True,
        default=None,
    )

    def validate(self, attrs):
        expected_code = self.context.get("project_code")
        if expected_code and attrs["project_code"] != expected_code:
            raise serializers.ValidationError(
                "project_code не совпадает с кодом проекта в пути",
                code="project_code_mismatch",
            )
        try:
            cleaned = clean_stage_input(
                external_id=attrs["external_id"],
                name=attrs["name"],
                stage=attrs["stage"],
                status=attrs["status"],
                planned_start_date=attrs.get("planned_start_date"),
                planned_end_date=attrs.get("planned_end_date"),
                actual_start_date=attrs.get("actual_start_date"),
                actual_end_date=attrs.get("actual_end_date"),
                created_by_label=attrs.get("created_by_label", ""),
                approved_at=attrs.get("approved_at"),
                milestones=attrs["milestones"],
                goal_candidate=attrs.get("goal_candidate"),
                notified_by_owner=attrs["notified_by_owner"],
                section_scope=attrs.get("section_scope"),
                payload_version=attrs["payload_version"],
            )
        except ReleaseStageEmptyScope as exc:
            raise serializers.ValidationError(
                str(exc), code=REASON_EMPTY_SECTION_SCOPE,
            )
        except ReleaseStageUnknownStage as exc:
            raise serializers.ValidationError(
                str(exc), code=REASON_UNKNOWN_STAGE,
            )
        except ReleaseStageRejected as exc:
            raise serializers.ValidationError(str(exc), code="payload_rejected")
        attrs.update(cleaned)
        return attrs


class BacklogSyncSerializer(serializers.Serializer):
    """Состав работ — схема ``k1-backlog-v1`` (§1.1, §13 контракта спайна).

    Конверт ГИП (сверено с отправителем ``spine_sync_service.push_backlog_items``
    в репозитории ``gip-assistant``): ``payload_version``, ``project_code``,
    ``release_stage_external_id``, ``items[]``. Поля элемента — ``external_id``,
    ``formulation``, ``estimate_norm_hours``, ``priority``, ``order_index``,
    ``section_code``, ``state`` и необязательный ``implementation_plan``.

    **Поэлементная проверка здесь не выполняется:** отклонённый элемент — это
    ``rejected[]`` в ответе ``200`` (§3.5, §13), а не ``422`` на весь конверт,
    поэтому элементы разбирает сервис
    (:func:`storage.domain.services.clean_item_input`). Сериализатор отвечает
    только за конверт: обязательные реквизиты, совпадение ``project_code`` с
    путём и непустой ``items`` (П3 — пустой успешный ответ запрещён).
    """

    payload_version = serializers.CharField(max_length=40)
    project_code = serializers.CharField(max_length=50)
    release_stage_external_id = serializers.CharField(
        max_length=RELEASE_STAGE_EXTERNAL_ID_MAX_LENGTH,
        required=False,
        allow_blank=True,
        default="",
    )
    items = serializers.ListField()

    def validate(self, attrs):
        expected_code = self.context.get("project_code")
        if expected_code and attrs["project_code"] != expected_code:
            raise serializers.ValidationError(
                "project_code не совпадает с кодом проекта в пути",
                code="project_code_mismatch",
            )
        try:
            clean_backlog_envelope(
                payload_version=attrs["payload_version"],
                items=attrs["items"],
            )
        except BacklogEmptyItems as exc:
            raise serializers.ValidationError(
                str(exc), code=REASON_EMPTY_ITEMS,
            )
        except BacklogRejected as exc:
            raise serializers.ValidationError(str(exc), code="payload_rejected")
        return attrs
