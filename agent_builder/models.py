"""Модели приложения agent_builder (design.md §2, tasks.md 2.1–2.3).

Хранилище визуального конструктора ИИ-агентов: графы и их неизменяемые
версии, запуски, поток событий, трассы и журнал аудита. Компания — tenant;
проект необязателен. Секреты и тексты промптов/ответов LLM в этих таблицах
не хранятся (приватность трасс — правило run-observability).
"""

from django.conf import settings
from django.db import models

from storage.domain.models import Company, Project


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
