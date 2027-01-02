"""Модели приложения agent_builder (design.md §2, tasks.md 2.1–2.3).

Хранилище визуального конструктора ИИ-агентов: графы и их неизменяемые
версии, запуски, поток событий, трассы и журнал аудита. Компания — tenant;
проект необязателен. Секреты и тексты промптов/ответов LLM в этих таблицах
не хранятся (приватность трасс — правило run-observability).
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from storage.domain.models import Company, Project, Section


class AgentGraph(models.Model):
    """Граф агента: принадлежит компании, может быть привязан к проекту."""

    class Mode(models.TextChoices):
        WORKFLOW = 'workflow', 'Workflow'
        AGENT = 'agent', 'Agent'
        MULTI_AGENT = 'multi-agent', 'Multi-agent'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='agent_graphs',
        verbose_name='Компания',
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_graphs',
        verbose_name='Проект',
    )
    # Волна 3 institute-agent-skills: привязка графа к должности института.
    # Необязательна (NULL) — существующие графы и К7 работают без привязки.
    # Привязка на уровне графа (не версии): запуск берёт последнюю версию
    # графа, должность задаёт контекст/навыки/политику запуска.
    position = models.ForeignKey(
        'institute.Position',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_graphs',
        verbose_name='Должность института',
    )
    name = models.CharField(max_length=255, verbose_name='Название')
    description = models.TextField(blank=True, default='', verbose_name='Описание')
    mode = models.CharField(
        max_length=20,
        choices=Mode.choices,
        default=Mode.WORKFLOW,
        verbose_name='Режим',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_graphs_created',
        verbose_name='Автор',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        verbose_name = 'Граф агента'
        verbose_name_plural = 'Графы агентов'
        indexes = [
            models.Index(
                fields=['company', 'updated_at'],
                name='ab_graph_comp_upd_idx',
            ),
        ]

    def __str__(self):
        return self.name


class AgentGraphVersion(models.Model):
    """Неизменяемая версия графа: канонический JSON (schema_version: 1)."""

    graph = models.ForeignKey(
        AgentGraph,
        on_delete=models.CASCADE,
        related_name='versions',
        verbose_name='Граф',
    )
    version = models.PositiveIntegerField(verbose_name='Номер версии')
    graph_json = models.JSONField(default=dict, verbose_name='JSON графа')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_graph_versions_created',
        verbose_name='Автор',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')

    class Meta:
        verbose_name = 'Версия графа агента'
        verbose_name_plural = 'Версии графов агентов'
        constraints = [
            models.UniqueConstraint(
                fields=['graph', 'version'],
                name='uniq_agent_graph_version',
            ),
        ]

    def __str__(self):
        return f'{self.graph_id}:v{self.version}'


class AgentRun(models.Model):
    """Запуск графа по конкретной версии (design.md §2, §9).

    Ссылка на версию графа — ``SET_NULL``: удаление графа каскадом удаляет
    его версии, но НЕ запуск и его трассы (run-observability: трассы
    завершённых запусков живут до истечения ретеншена). Обязательность
    версии при создании обеспечивает сервис запуска (волна 5), не схема БД.
    """

    class Status(models.TextChoices):
        QUEUED = 'queued', 'В очереди'
        RUNNING = 'running', 'Выполняется'
        PAUSED_HUMAN = 'paused_human', 'Ожидает человека'
        SUCCEEDED = 'succeeded', 'Успешно'
        FAILED = 'failed', 'Ошибка'
        CANCELLED = 'cancelled', 'Отменён'
        BUDGET_EXCEEDED = 'budget_exceeded', 'Бюджет исчерпан'
        GUARDRAIL_BLOCKED = 'guardrail_blocked', 'Ограждение сработало'

    class Source(models.TextChoices):
        """Источник запуска (К7, волна 2.1A): внутренний СОД или ГИП-Ассистент."""

        SOD = 'sod', 'СОД'
        GIP = 'gip', 'ГИП-Ассистент'

    graph_version = models.ForeignKey(
        AgentGraphVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='runs',
        verbose_name='Версия графа',
    )
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='agent_runs',
        verbose_name='Компания',
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_runs',
        verbose_name='Проект',
    )
    source = models.CharField(
        max_length=8,
        choices=Source.choices,
        default=Source.SOD,
        verbose_name='Источник запуска',
    )
    project_external_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name='Внешний идентификатор проекта',
    )
    actor_external_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name='Внешний инициатор',
    )
    on_behalf_of = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        verbose_name='Действие от имени',
    )
    # Ключ идемпотентности запуска агента должности (волна 3): повторный
    # запрос с тем же ключом в компании возвращает существующий запуск.
    idempotency_key = models.CharField(
        max_length=128,
        null=True,
        blank=True,
        verbose_name='Ключ идемпотентности',
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.QUEUED,
        verbose_name='Статус',
    )
    input = models.JSONField(default=dict, blank=True, verbose_name='Вход')
    output = models.JSONField(default=dict, blank=True, verbose_name='Выход')
    state = models.JSONField(
        default=dict, blank=True, verbose_name='Чекпоинт состояния',
    )
    error_code = models.CharField(
        max_length=64, blank=True, default='', verbose_name='Код ошибки',
    )
    error_message = models.TextField(
        blank=True, default='', verbose_name='Текст ошибки',
    )
    cancel_requested = models.BooleanField(
        default=False, verbose_name='Запрошена отмена',
    )
    tokens_in = models.PositiveIntegerField(default=0, verbose_name='Токенов входа')
    tokens_out = models.PositiveIntegerField(default=0, verbose_name='Токенов выхода')
    cost_estimate = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name='Оценка стоимости',
    )
    trace_purged_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Трасса очищена',
    )
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='Начат')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='Завершён')
    heartbeat_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Признак жизни',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_runs_created',
        verbose_name='Автор',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')

    class Meta:
        verbose_name = 'Запуск агента'
        verbose_name_plural = 'Запуски агентов'
        indexes = [
            models.Index(
                fields=['company', 'created_at'],
                name='ab_run_comp_created_idx',
            ),
            models.Index(
                fields=['status', 'created_at'],
                name='ab_run_status_created_idx',
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'idempotency_key'],
                condition=~models.Q(idempotency_key=''),
                name='uniq_agent_run_company_idempotency_key',
            ),
        ]

    def __str__(self):
        return f'Запуск #{self.pk} ({self.status})'

    def execution_context(self):
        """Доменный контекст исполнения запуска (``ExecutionContext``)."""
        from agent_builder.domain.runtime import ExecutionContext

        return ExecutionContext(
            source=self.source,
            project_external_id=self.project_external_id,
            actor_external_id=self.actor_external_id,
            on_behalf_of=self.on_behalf_of,
        )


class AgentRunEvent(models.Model):
    """Событие запуска для курсорного потока ``after_seq`` (seq монотонен)."""

    run = models.ForeignKey(
        AgentRun,
        on_delete=models.CASCADE,
        related_name='events',
        verbose_name='Запуск',
    )
    seq = models.PositiveIntegerField(verbose_name='Порядковый номер')
    type = models.CharField(max_length=40, verbose_name='Тип события')
    payload = models.JSONField(default=dict, blank=True, verbose_name='Данные')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Событие запуска'
        verbose_name_plural = 'События запусков'
        constraints = [
            models.UniqueConstraint(
                fields=['run', 'seq'],
                name='uniq_agent_run_event_seq',
            ),
        ]

    def __str__(self):
        return f'{self.run_id}:{self.seq} {self.type}'


class AgentTraceSpan(models.Model):
    """Шаг трассы запуска: узел, LLM-вызов, инструмент, ограждение, человек.

    ``meta`` — только безопасные метаданные (модель, токены, длительность,
    маскированные аргументы); тексты промптов/ответов LLM и секреты не
    хранятся (run-observability, приватность).
    """

    class Kind(models.TextChoices):
        NODE = 'node', 'Узел'
        LLM = 'llm', 'Вызов LLM'
        TOOL = 'tool', 'Инструмент'
        GUARDRAIL = 'guardrail', 'Ограждение'
        HUMAN = 'human', 'Человек'

    class Status(models.TextChoices):
        OK = 'ok', 'Успешно'
        ERROR = 'error', 'Ошибка'
        CANCELLED = 'cancelled', 'Отменено'

    run = models.ForeignKey(
        AgentRun,
        on_delete=models.CASCADE,
        related_name='spans',
        verbose_name='Запуск',
    )
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='children',
        verbose_name='Родительский спан',
    )
    node_id = models.CharField(
        max_length=120, blank=True, default='', verbose_name='Узел графа',
    )
    kind = models.CharField(max_length=16, choices=Kind.choices, verbose_name='Вид')
    name = models.CharField(max_length=255, verbose_name='Название')
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.OK,
        verbose_name='Статус',
    )
    started_at = models.DateTimeField(default=timezone.now, verbose_name='Начат')
    ended_at = models.DateTimeField(null=True, blank=True, verbose_name='Завершён')
    duration_ms = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Длительность, мс',
    )
    model = models.CharField(
        max_length=100, blank=True, default='', verbose_name='Модель',
    )
    tokens_in = models.PositiveIntegerField(default=0, verbose_name='Токенов входа')
    tokens_out = models.PositiveIntegerField(default=0, verbose_name='Токенов выхода')
    meta = models.JSONField(
        default=dict, blank=True, verbose_name='Метаданные (без секретов)',
    )

    class Meta:
        verbose_name = 'Спан трассы'
        verbose_name_plural = 'Спаны трасс'
        indexes = [
            models.Index(
                fields=['run', 'started_at'],
                name='ab_span_run_started_idx',
            ),
        ]

    def __str__(self):
        return f'{self.run_id}/{self.kind}:{self.name or self.node_id}'


class AgentAuditLog(models.Model):
    """Журнал аудита: срабатывания ограждений, решения человека, действия."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='agent_audit_logs',
        verbose_name='Компания',
    )
    run = models.ForeignKey(
        AgentRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
        verbose_name='Запуск',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_audit_logs',
        verbose_name='Актор',
    )
    action = models.CharField(max_length=64, verbose_name='Действие')
    details = models.JSONField(default=dict, blank=True, verbose_name='Детали')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Запись аудита агентов'
        verbose_name_plural = 'Журнал аудита агентов'
        indexes = [
            models.Index(
                fields=['company', 'created_at'],
                name='ab_audit_comp_created_idx',
            ),
        ]

    def __str__(self):
        return f'{self.action} ({self.created_at:%Y-%m-%d %H:%M})'


# Тексты отказа смены статуса в обход сервисов (образец — waves.Wave).
BATCH_STATUS_CHANGE_ERROR = 'Статус пакета меняется только сервисами конвейера'
TASK_STATUS_CHANGE_ERROR = 'Статус задачи меняется только сервисами конвейера'
APPEND_ONLY_ERROR = 'Журнал конвейера только добавляется'


class AgentTaskBatch(models.Model):
    """Пакет ИИ-задач конвейера: якорь на цикл/комплект/раздел проекта.

    Пакет — единица пакетной оркестрации ИИ-задач (change
    ``agent-task-conveyor``): якорь задаёт состав (генератор задач шага 2.1),
    ``mode`` — режим доверия (``manual``/``semi``/``auto``), лимиты —
    ограничители диспетчера. ``report`` — сводка диспетчера (JSON); null
    означает «отчёта нет» («неизвестно», не ноль).

    Смена статуса — только сервисами конвейера: прямая правка ``status`` в
    обход ``save(allow_status_change=True)`` отклоняется (образец —
    ``waves.Wave``). Хотя бы один якорь обязателен (CheckConstraint
    ``batch_anchor_required``).
    """

    class BatchStatus(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        RUNNING = 'running', 'В работе'
        PAUSED = 'paused', 'Пауза'
        STOPPING = 'stopping', 'Останавливается'
        CANCELLED = 'cancelled', 'Отменён'
        COMPLETED = 'completed', 'Завершён'

    class BatchMode(models.TextChoices):
        MANUAL = 'manual', 'Ручной'
        SEMI = 'semi', 'Полуавтомат'
        AUTO = 'auto', 'Автопилот'

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='agent_task_batches',
        verbose_name='Компания',
    )
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='agent_task_batches',
        verbose_name='Проект',
    )
    wave = models.ForeignKey(
        'waves.Wave',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='agent_task_batches',
        verbose_name='Цикл работ',
    )
    increment = models.ForeignKey(
        'waves.Increment',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='agent_task_batches',
        verbose_name='Комплект',
    )
    section = models.ForeignKey(
        Section,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='agent_task_batches',
        verbose_name='Раздел',
    )
    name = models.CharField(max_length=255, verbose_name='Название')
    mode = models.CharField(
        max_length=8,
        choices=BatchMode.choices,
        default=BatchMode.MANUAL,
        verbose_name='Режим доверия',
    )
    status = models.CharField(
        max_length=16,
        choices=BatchStatus.choices,
        default=BatchStatus.DRAFT,
        db_index=True,
        verbose_name='Статус',
    )
    max_parallel = models.PositiveSmallIntegerField(
        default=5, verbose_name='Максимум параллельных задач',
    )
    max_retries = models.PositiveSmallIntegerField(
        default=2, verbose_name='Максимум повторов',
    )
    task_timeout_s = models.PositiveIntegerField(
        default=900, verbose_name='Таймаут задачи, с',
    )
    report = models.JSONField(
        null=True,
        blank=True,
        verbose_name='Отчёт диспетчера',
        help_text='Сводка по пакету; null — отчёта нет («неизвестно»)',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='agent_task_batches_created',
        verbose_name='Автор',
    )
    stopped_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_task_batches_stopped',
        verbose_name='Остановил',
    )
    stopped_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Остановлен',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        verbose_name = 'Пакет ИИ-задач'
        verbose_name_plural = 'Пакеты ИИ-задач'
        indexes = [
            models.Index(
                fields=['project', 'status'],
                name='ab_batch_proj_status_idx',
            ),
            models.Index(
                fields=['company', 'created_at'],
                name='ab_batch_comp_created_idx',
            ),
        ]
        constraints = [
            # Якорь обязателен: без цикла/комплекта/раздела состав пакета
            # пуст (задачи не из чего генерировать).
            models.CheckConstraint(
                condition=(
                    models.Q(wave__isnull=False)
                    | models.Q(increment__isnull=False)
                    | models.Q(section__isnull=False)
                ),
                name='batch_anchor_required',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.status})'

    def save(self, *args, **kwargs):
        """Запрет смены статуса в обход сервисов конвейера.

        Единственный разрешённый путь перехода — сервисы конвейера; они
        передают ``allow_status_change=True``. Прямая правка ``status``
        отклоняется (образец — ``waves.Wave``).
        """
        allow_status_change = kwargs.pop('allow_status_change', False)
        if not self._state.adding and not allow_status_change:
            old_status = (
                AgentTaskBatch.objects.filter(pk=self.pk)
                .values_list('status', flat=True)
                .first()
            )
            if old_status is not None and old_status != self.status:
                raise ValidationError(BATCH_STATUS_CHANGE_ERROR)
        super().save(*args, **kwargs)


class AgentTask(models.Model):
    """Задача пакета конвейера: обёртка над запуском, а не новый вид запуска.

    ``kind`` определяет адаптер исполнения (шаг 3+): ``graph_run`` — рантайм
    ``agent_builder``, ``vor_generation`` — сервис-клиент Вор-билдера,
    ``ai_check`` — существующие ИИ-проверки, ``report`` — сводка диспетчера.
    Цель (``graph``/``position``/``skill``) — необязательная ссылка: удаление
    цели не уносит историю задачи (SET_NULL).

    ``input_ref`` — только типизированные ссылки (id версий документов,
    спецификаций): без путей ФС, команд и URL. ``result_ref`` — результат-
    артефакт (находки/черновик/дифф/ссылки); применение — только человеком
    (И1). ``verdict`` — вердикт верификации (заполняется на шаге 3).
    """

    class TaskKind(models.TextChoices):
        GRAPH_RUN = 'graph_run', 'Запуск графа'
        VOR_GENERATION = 'vor_generation', 'Генерация ВОР'
        AI_CHECK = 'ai_check', 'ИИ-проверка'
        REPORT = 'report', 'Отчёт'

    class TaskStatus(models.TextChoices):
        PENDING = 'pending', 'Ожидает'
        RUNNING = 'running', 'Выполняется'
        AWAITING_HUMAN = 'awaiting_human', 'Ждёт человека'
        SUCCEEDED = 'succeeded', 'Успешно'
        FAILED = 'failed', 'Ошибка'
        CANCELLED = 'cancelled', 'Отменена'
        SKIPPED = 'skipped', 'Пропущена'

    batch = models.ForeignKey(
        AgentTaskBatch,
        on_delete=models.CASCADE,
        related_name='tasks',
        verbose_name='Пакет',
    )
    kind = models.CharField(
        max_length=20, choices=TaskKind.choices, verbose_name='Вид задачи',
    )
    title = models.CharField(max_length=255, verbose_name='Название')
    graph = models.ForeignKey(
        AgentGraph,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conveyor_tasks',
        verbose_name='Граф агента',
    )
    position = models.ForeignKey(
        'institute.Position',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conveyor_tasks',
        verbose_name='Должность института',
    )
    skill = models.ForeignKey(
        'institute.Skill',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conveyor_tasks',
        verbose_name='Навык института',
    )
    input_ref = models.JSONField(default=dict, verbose_name='Вход (ссылки)')
    agent_run = models.ForeignKey(
        AgentRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='conveyor_tasks',
        verbose_name='Запуск агента',
    )
    status = models.CharField(
        max_length=24,
        choices=TaskStatus.choices,
        default=TaskStatus.PENDING,
        db_index=True,
        verbose_name='Статус',
    )
    attempts = models.PositiveSmallIntegerField(
        default=0, verbose_name='Попыток',
    )
    error_code = models.CharField(
        max_length=64, blank=True, default='', verbose_name='Код ошибки',
    )
    result_ref = models.JSONField(
        null=True, blank=True, verbose_name='Результат (ссылки)',
    )
    verdict = models.CharField(
        max_length=32, blank=True, default='', verbose_name='Вердикт верификации',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлена')

    class Meta:
        verbose_name = 'Задача конвейера'
        verbose_name_plural = 'Задачи конвейера'
        indexes = [
            models.Index(
                fields=['batch', 'status'],
                name='ab_task_batch_status_idx',
            ),
        ]

    def __str__(self):
        return f'{self.title} ({self.status})'

    def save(self, *args, **kwargs):
        """Запрет смены статуса в обход сервисов конвейера (как у пакета)."""
        allow_status_change = kwargs.pop('allow_status_change', False)
        if not self._state.adding and not allow_status_change:
            old_status = (
                AgentTask.objects.filter(pk=self.pk)
                .values_list('status', flat=True)
                .first()
            )
            if old_status is not None and old_status != self.status:
                raise ValidationError(TASK_STATUS_CHANGE_ERROR)
        super().save(*args, **kwargs)


class AgentTaskEvent(models.Model):
    """Событие журнала конвейера (повтор сеанса; append-only).

    Журнал только добавляется: повторный ``save()`` существующей записи
    отклоняется ``ValidationError``. ``task=None`` — событие уровня пакета;
    ``run`` — ссылка на запуск для раскрытия до трейса и паспорта. ``meta`` —
    только безопасные метаданные: без промптов, ответов LLM и секретов
    (правило run-observability). ``actor_label`` — служебный актор
    диспетчера (``'dispatcher'``); пусто — человек.
    """

    class EventKind(models.TextChoices):
        CREATED = 'created', 'Создан'
        DISPATCHED = 'dispatched', 'Отправлен'
        STARTED = 'started', 'Начат'
        PAUSED = 'paused', 'Пауза'
        RETRY = 'retry', 'Повтор'
        VERIFICATION = 'verification', 'Верификация'
        ESCALATED = 'escalated', 'Эскалация'
        RESUMED = 'resumed', 'Возобновлён'
        STOPPED = 'stopped', 'Остановлен'
        CANCELLED = 'cancelled', 'Отменён'
        COMPLETED = 'completed', 'Завершён'
        FAILED = 'failed', 'Ошибка'
        REPORT_BUILT = 'report_built', 'Отчёт готов'

    batch = models.ForeignKey(
        AgentTaskBatch,
        on_delete=models.CASCADE,
        related_name='events',
        verbose_name='Пакет',
    )
    # null — событие уровня пакета (без отдельной задачи).
    task = models.ForeignKey(
        AgentTask,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='events',
        verbose_name='Задача',
    )
    kind = models.CharField(
        max_length=24, choices=EventKind.choices, verbose_name='Вид события',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_task_events',
        verbose_name='Актор',
    )
    actor_label = models.CharField(
        max_length=64, blank=True, default='', verbose_name='Служебный актор',
    )
    run = models.ForeignKey(
        AgentRun,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='task_events',
        verbose_name='Запуск агента',
    )
    meta = models.JSONField(
        default=dict, verbose_name='Метаданные (без секретов)',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Событие конвейера'
        verbose_name_plural = 'События конвейера'
        ordering = ['created_at', 'pk']
        indexes = [
            models.Index(
                fields=['batch', 'created_at'],
                name='ab_taskev_batch_created_idx',
            ),
        ]

    def __str__(self):
        return f'{self.batch_id}:{self.kind}'

    def save(self, *args, **kwargs):
        """Только вставка: журнал конвейера append-only."""
        if not self._state.adding:
            raise ValidationError(APPEND_ONLY_ERROR)
        super().save(*args, **kwargs)
