from django.conf import settings
from django.db import models


class ApiToken(models.Model):
    """API-ключ для внешних систем (ГИП-Ассистент, ВОР-билдер, Витро-трекер)."""

    class Scope(models.TextChoices):
        PROJECTS_CREATE = "projects:create", "Создание проектов"
        PROJECTS_READ = "projects:read", "Чтение проектов"
        ISSUES_SYNC = "issues:sync", "Синхронизация замечаний"
        ISSUES_READ = "issues:read", "Чтение замечаний"
        TASKS_READ = "tasks:read", "Чтение заданий и RFI (ГИП-Ассистент)"
        # Входящий write-scope задания сверху (контракт спайна ред. 2.5,
        # §2.1/§3.7, пакет С14). Отдельный от `projects:create`: право задать
        # одно значение проекта — не право создавать проекты, и оно не
        # становится постоянным режимом записи ГИП в правду СОД.
        PROJECT_ASSIGN = (
            "project:assign",
            "Задание сверху: тип объекта или раздел проекта (ГИП-Ассистент)",
        )
        # Входящий write-scope приёма этапа выпуска (К2 контракта спайна
        # ред. 2.5, §2.1/§5, пакет С4). Значение утверждено владельцем (В12 от
        # 12.12.2026) и **не переименовывается**: конвенция СОД
        # `<ресурс>:<действие>`, где `sync` — входящая запись от контрагента.
        # Смысл с ред. 2 переопределён: было «приём рамки проектирования»,
        # стало «приём управленческого решения об этапе выпуска» (§2.1, §5):
        # поток ГИП → СОД, СОД этап не читает, поэтому отдельный read-scope не
        # заводится.
        RELEASE_STAGE_SYNC = (
            "release-stage:sync",
            "Приём этапа выпуска: управленческое решение ГИП (К2)",
        )
        # Входящий write-scope приёма состава работ (К1 вниз контракта спайна
        # ред. 2.5/2.6, §1.1/§2.1/§13). Значение утверждено владельцем (В12 от
        # 12.12.2026) вместе с `release-stage:sync` и **не переименовывается**:
        # состав работ и оценки нормо-часов — правда ГИП (§1.1), СОД их только
        # принимает, поэтому отдельного read-scope нет.
        BACKLOG_SYNC = (
            "backlog:sync",
            "Приём состава работ и оценок нормо-часов (К1 вниз)",
        )
        # К7 «Конструктор агентов» (волна 2.1A, docs/SPINE_CONTRACTS_K7_AGENT_BUILDER.md):
        # внешний доступ ГИП-Ассистента к конструктору агентов СОД. Значения
        # утверждены design.md §1 (gip-agent-builder-integration); компания —
        # из токена, проект — по реестру external_id.
        AGENT_READ = (
            "agent:read",
            "Конструктор агентов: чтение графов, шаблонов, запусков и трассы (К7)",
        )
        AGENT_WRITE = (
            "agent:write",
            "Конструктор агентов: создание/изменение графов и валидация (К7)",
        )
        AGENT_RUN = (
            "agent:run",
            "Конструктор агентов: запуск и отмена запусков (К7)",
        )
        AGENT_RESUME = (
            "agent:resume",
            "Конструктор агентов: решения HITL — resume/approve/reject/edit (К7)",
        )

    company = models.ForeignKey(
        "storage.Company",
        on_delete=models.CASCADE,
        related_name="api_tokens",
        verbose_name="Компания",
    )
    name = models.CharField(max_length=100, verbose_name="Название (для кого)")
    token_prefix = models.CharField(
        max_length=8,
        verbose_name="Префикс токена (первые 8 символов, для поиска)",
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        verbose_name="SHA-256 хэш токена",
    )
    scopes = models.JSONField(default=list, verbose_name="Scopes")
    is_active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_api_tokens",
        verbose_name="Создатель",
    )
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["company", "is_active"])]
        verbose_name = "API-токен"
        verbose_name_plural = "API-токены"

    def __str__(self):
        return f"{self.name} ({self.token_prefix}…)"
