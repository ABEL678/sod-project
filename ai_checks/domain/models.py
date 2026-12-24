"""Модели ИИ-контура (Этап 19, ARCHITECTURE.md 3.2).

Только добавление: существующие модели storage/issues не изменяются.
Ф0.2: InternalDocument и InternalChunk (источники знаний, tenant_scope
по 8.2). Финальная архитектура ИИ-контура: ProjectDocumentChunk (чанки
PDF-версий документов проекта, треб. 1) и RagQuery (история ИИ-поиска,
треб. 2), GeneratedReport (отчёт ГИПу) и LLMCallLog (журнал вызовов).

Зачистка 2026-11-09: ИИ-нормоконтроль СПДС выведен из эксплуатации —
модели RuleDefinition, CheckRun, PendingCheckResult и ReminderRule
удалены (миграция 0013); остался RAG-поиск, база знаний и отчёт ГИПу.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from pgvector.django import VectorField

from sod_core.secret_box import is_fernet_token


class IndexingStatus(models.TextChoices):
    """Единый статус ИИ-индексации (треб. 3: pending/processing/done/error).

    Используется и InternalDocument (база знаний), и DocumentVersion
    (документы проекта) — чтобы UI показывал одинаковые бейджи.
    """

    PENDING = 'pending', 'В очереди'
    PROCESSING = 'processing', 'Индексируется'
    DONE = 'done', 'Готово'
    ERROR = 'error', 'Ошибка'


class InternalDocument(models.Model):
    """Источник знаний ИИ-контура (ARCHITECTURE.md 3.2, 8.2).

    tenant_scope задаёт видимость (8.2): global — всем, company — одной
    компании, project — одному проекту (company наследуется от проекта).
    """

    class TenantScope(models.TextChoices):
        GLOBAL = 'global', 'Глобальный'
        COMPANY = 'company', 'Компания'
        PROJECT = 'project', 'Проект'

    class DocType(models.TextChoices):
        CUSTOMER_REQ = 'customer_req', 'Требования заказчика'
        PAST_ISSUES = 'past_issues', 'Прошлые замечания'
        INTERNAL_STANDARD = 'internal_standard', 'Внутренний стандарт'
        OTHER = 'other', 'Другое'

    tenant_scope = models.CharField(
        max_length=10,
        choices=TenantScope.choices,
        default=TenantScope.COMPANY,
        verbose_name='Уровень видимости',
    )
    company = models.ForeignKey(
        'storage.Company',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='internal_docs',
        verbose_name='Компания',
    )
    project = models.ForeignKey(
        'storage.Project',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='internal_docs',
        verbose_name='Проект',
    )
    source_document = models.ForeignKey(
        'storage.Document',
        on_delete=models.CASCADE,
        related_name='internal_docs',
        verbose_name='Исходный документ',
    )
    doc_type = models.CharField(
        max_length=30,
        choices=DocType.choices,
        verbose_name='Тип источника',
    )
    title = models.CharField(max_length=255, verbose_name='Название')
    is_active = models.BooleanField(
        default=True, verbose_name='Включать в индекс',
    )
    embedding_model = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Модель эмбеддингов',
    )
    indexed_at = models.DateTimeField(
        null=True, blank=True, verbose_name='Проиндексирован',
    )
    indexing_status = models.CharField(
        max_length=10,
        choices=IndexingStatus.choices,
        default=IndexingStatus.PENDING,
        verbose_name='Статус индексации',
    )
    index_error = models.TextField(
        blank=True, verbose_name='Ошибка индексации',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='internal_docs',
        verbose_name='Создал',
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Создан',
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name='Обновлён',
    )

    class Meta:
        verbose_name = 'Внутренний документ'
        verbose_name_plural = 'Внутренние документы'
        ordering = ['-created_at']
        constraints = [
            # ARCHITECTURE.md 8.2: обязательные поля по tenant_scope.
            # global  ⇒ company/project NULL;
            # company ⇒ company NOT NULL И project NULL;
            # project ⇒ project NOT NULL (company наследуется от проекта).
            models.CheckConstraint(
                condition=(
                    models.Q(tenant_scope='global')
                    & models.Q(company__isnull=True)
                    & models.Q(project__isnull=True)
                ) | (
                    models.Q(tenant_scope='company')
                    & models.Q(company__isnull=False)
                    & models.Q(project__isnull=True)
                ) | (
                    models.Q(tenant_scope='project')
                    & models.Q(project__isnull=False)
                ),
                name='ai_internal_doc_tenant_scope',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.title} ({self.get_tenant_scope_display()})'


class InternalChunk(models.Model):
    """Фрагмент источника знаний с вектором bge-m3 (ARCHITECTURE.md 3.2).

    ``embedding_space`` — канонический идентификатор векторного пространства
    (``ai_checks.domain.ai_settings.embedding_space``, план v2 §2.3): вектор
    сравним только с векторами того же пространства, поэтому поиск
    фильтруется по этому полю. Пусто — пространство не задано (совместимость
    с чанками до миграции 0016 и без фильтра).
    """

    document = models.ForeignKey(
        InternalDocument,
        on_delete=models.CASCADE,
        related_name='chunks',
        verbose_name='Внутренний документ',
    )
    seq = models.PositiveIntegerField(verbose_name='Порядок фрагмента')
    text = models.TextField(verbose_name='Текст фрагмента')
    page_from = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Страница с',
    )
    page_to = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Страница по',
    )
    embedding = VectorField(
        dimensions=1024, verbose_name='Вектор (bge-m3 dense)',
    )
    embedding_space = models.CharField(
        max_length=160,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Пространство эмбеддингов',
    )

    class Meta:
        verbose_name = 'Фрагмент внутреннего документа'
        verbose_name_plural = 'Фрагменты внутренних документов'
        ordering = ['document', 'seq']
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'seq'],
                name='ai_internal_chunk_doc_seq',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.document_id} #{self.seq}'


class ProjectDocumentChunk(models.Model):
    """Фрагмент PDF-версии документа проекта (треб. 1).

    Проектный индекс для сквозного RAG (треб. 6): чанки текущих и
    исторических версий документов storage.Document. section/folder —
    снимки принадлежности на момент индексации (для фильтра по разделу
    ОВ/ЭОМ/АР и ссылок в источниках). Вектор — bge-m3 dense, 1024.
    ``embedding_space`` — пространство эмбеддингов чанка (как у InternalChunk,
    план v2 §2.3); у проектных чанков до миграции 0016 тега модели не было,
    бэкфилл проставил системное пространство.
    """

    document = models.ForeignKey(
        'storage.Document',
        on_delete=models.CASCADE,
        related_name='ai_chunks',
        verbose_name='Документ проекта',
    )
    version = models.ForeignKey(
        'storage.DocumentVersion',
        on_delete=models.CASCADE,
        related_name='ai_chunks',
        verbose_name='Версия документа',
    )
    section = models.ForeignKey(
        'storage.Section',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='ai_chunks',
        verbose_name='Раздел',
    )
    folder = models.ForeignKey(
        'storage.Folder',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='ai_chunks',
        verbose_name='Папка',
    )
    seq = models.PositiveIntegerField(verbose_name='Порядок фрагмента')
    text = models.TextField(verbose_name='Текст фрагмента')
    page_from = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Страница с',
    )
    page_to = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Страница по',
    )
    embedding = VectorField(
        dimensions=1024, verbose_name='Вектор (bge-m3 dense)',
    )
    embedding_space = models.CharField(
        max_length=160,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Пространство эмбеддингов',
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Создан',
    )

    class Meta:
        verbose_name = 'Фрагмент документа проекта'
        verbose_name_plural = 'Фрагменты документов проектов'
        ordering = ['document', 'seq']
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'version', 'seq'],
                name='ai_project_chunk_doc_ver_seq',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.document_id}/v{self.version_id} #{self.seq}'


class RagQuery(models.Model):
    """История ИИ-поиска (треб. 2, 9, 10).

    Одна строка = один запрос пользователя: вопрос, снимок источников
    (sources JSON), модель LLM и ссылка на журнал вызова (метаданные:
    провайдер, correlation_id, статус). Видна всем участникам проекта
    (треб. 9); поиск/фильтры/пагинация — по этому индексу (треб. 10).

    FR-9: сырой текст ответа модели в БД не хранится — он возвращается
    пользователю в ответе на запрос и не сохраняется ни в одном поле.
    Тексты промптов в БД также не хранятся.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='rag_queries',
        verbose_name='Автор',
    )
    project = models.ForeignKey(
        'storage.Project',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='rag_queries',
        verbose_name='Проект',
    )
    question = models.TextField(verbose_name='Вопрос')
    sources = models.JSONField(
        default=list, blank=True, verbose_name='Источники',
    )
    model = models.CharField(
        max_length=100, blank=True, verbose_name='Модель LLM',
    )
    # S-03: допустимые метаданные вызова (провайдер, correlation_id,
    # статус, стоимость/токены) остаются в журнале LLMCallLog; ссылка
    # на него не содержит сырого текста ответа.
    llm_call = models.ForeignKey(
        'LLMCallLog',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='rag_queries',
        verbose_name='Вызов LLM',
    )
    created_at = models.DateTimeField(
        auto_now_add=True, db_index=True, verbose_name='Создан',
    )

    class Meta:
        verbose_name = 'Запрос ИИ-поиска'
        verbose_name_plural = 'История ИИ-поиска'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['project', '-created_at'],
                name='ai_rag_project_created_idx',
            ),
        ]

    def __str__(self) -> str:
        return f'RagQuery #{self.pk} ({self.question[:40]})'


class GeneratedReport(models.Model):
    """Сгенерированный отчёт для ГИПа (ARCHITECTURE.md, дополнение к 7).

    payload — только детерминированные агрегаты: total_issues, by_status,
    overdue_count, by_assignee, by_document, top_issues. period —
    ISO-диапазон 'YYYY-MM-DD..YYYY-MM-DD'. Ссылка llm_call хранит
    метаданные вызова (провайдер, модель, correlation_id, статус).

    FR-9: сырой текст резюме модели в payload не хранится (ключей
    summary/llm_summary нет); резюме показывается только в момент
    формирования отчёта (транзиентно) и не сохраняется. Тексты
    промптов/ответов не хранятся, только метаданные.
    """

    project = models.ForeignKey(
        'storage.Project',
        on_delete=models.CASCADE,
        related_name='ai_reports',
        verbose_name='Проект',
    )
    period = models.CharField(
        max_length=64, verbose_name='Период (ISO: start..end)',
    )
    payload = models.JSONField(
        default=dict, verbose_name='Сводка',
    )
    llm_call = models.ForeignKey(
        'LLMCallLog',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reports',
        verbose_name='Вызов LLM',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='ai_reports',
        verbose_name='Создал',
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Создан',
    )

    class Meta:
        verbose_name = 'Отчёт ГИПу'
        verbose_name_plural = 'Отчёты ГИПу'
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'Отчёт #{self.pk} ({self.period})'


class LLMCallLog(models.Model):
    """Журнал вызовов LLM (ARCHITECTURE.md 3.2, Этап 19).

    Правило приватности (FR-9): тексты промптов и ответов модели не
    хранятся ни в БД, ни в журнале вызовов — только метаданные вызова.
    Сырые ответы RAG/отчётов запрещены и в RagQuery/GeneratedReport
    (ранее сохранённые значения очищены миграцией 0019).
    """

    class Purpose(models.TextChoices):
        RAG_ANSWER = 'rag_answer', 'Ответ RAG'
        GIP_REPORT = 'gip_report', 'Отчёт ГИПа'
        # P5 (аудит п. 25): классификация входящих писем К10. В журнал
        # пишутся только метаданные вызова (mail.domain.services.
        # record_mail_classification); raw-вывод модели в БД не хранится
        # (правило приватности — см. docstring класса).
        MAIL_CLASSIFY = 'mail_classify', 'Сортировка почты'
        # S-15/S-16: сборщик и независимый верификатор находок института.
        # В журнал пишутся только метаданные вызова (без текста ответа).
        FINDING_COLLECTOR = 'finding_collector', 'Сборщик находок'
        FINDING_VERIFIER = 'finding_verifier', 'Верификатор находок'
        # S-31a: модельный шаг скилла в координаторе института (пишет
        # llm_journal.complete_and_log; трасса шага — SkillRunStep.llm_call).
        SKILL_STEP = 'skill_step', 'Шаг скилла (координатор)'
        # Волна 2 конструктора ИИ-агентов (agent_builder): вызовы LLM рантайма
        # агента; в журнал пишутся только метаданные, без текстов промптов.
        AGENT_BUILDER = 'agent_builder', 'Конструктор ИИ-агентов'

    class Status(models.TextChoices):
        OK = 'ok', 'Успешно'
        ERROR = 'error', 'Ошибка'
        # S-02: вызов остановлен/отклонён лимитом стоимости или
        # длительности; причина — stop_reason + error_message.
        STOPPED = 'stopped', 'Остановлено (лимит)'

    provider = models.CharField(
        max_length=50, verbose_name='Провайдер',
    )
    model = models.CharField(
        max_length=100, verbose_name='Модель',
    )
    purpose = models.CharField(
        max_length=30,
        choices=Purpose.choices,
        verbose_name='Назначение',
    )
    prompt_tokens = models.PositiveIntegerField(
        default=0, verbose_name='Токенов промпта',
    )
    completion_tokens = models.PositiveIntegerField(
        default=0, verbose_name='Токенов ответа',
    )
    cost_est = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name='Оценка стоимости, USD',
    )
    # S-01: статус стоимости — «рассчитана по таблице цен» / «цена
    # неизвестна» / «не применимо (вызов не выполнен)». NULL cost_est при
    # cost_status='unknown' — это явное «цена неизвестна», не ноль.
    cost_status = models.CharField(
        max_length=16,
        choices=[
            ('priced', 'Рассчитана по таблице цен'),
            ('unknown', 'Цена неизвестна'),
            ('not_applicable', 'Не применимо (вызов не выполнен)'),
        ],
        default='unknown',
        verbose_name='Статус стоимости',
    )
    latency_ms = models.PositiveIntegerField(
        null=True, blank=True, verbose_name='Задержка, мс',
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.OK,
        verbose_name='Статус',
    )
    error_message = models.TextField(
        blank=True, verbose_name='Текст ошибки',
    )
    # S-02: код причины останова (cost_call/cost_company/duration_call/
    # duration_company/cost_unknown); пусто — вызов не остановлен лимитом.
    stop_reason = models.CharField(
        max_length=32,
        blank=True,
        default='',
        verbose_name='Причина останова',
    )
    prompt_version = models.CharField(
        max_length=50, blank=True, verbose_name='Версия промпта',
    )
    # S-01: корреляция вызова с операцией/прогоном (один RAG-ответ,
    # отчёт, письмо). Будущая привязка к ReviewTask пойдёт по этому полю.
    correlation_id = models.CharField(
        max_length=64,
        blank=True,
        default='',
        db_index=True,
        verbose_name='Идентификатор корреляции',
    )
    # S-01/S-02: компания-арендатор вызова (потолок расходов компании);
    # NULL — системный контур/исторические строки.
    company = models.ForeignKey(
        'storage.Company',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='company_llm_calls',
        verbose_name='Компания',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='llm_calls',
        verbose_name='Инициатор',
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Создано',
    )

    class Meta:
        verbose_name = 'Вызов LLM'
        verbose_name_plural = 'Журнал вызовов LLM'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['purpose', 'created_at'],
                name='ai_llm_purpose_created_idx',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.provider}/{self.model} ({self.get_purpose_display()})'


class CompanyAISettings(models.Model):
    """Настройки ИИ компании (T2, план v2 §2.2): свой LLM и свои эмбеддинги.

    Одна запись на компанию (OneToOne): нет записи — компания работает на
    системных настройках (`settings.AI_*`). Флажки ``*_use_system`` —
    осознанный возврат к системной конфигурации: сохранённые значения
    компании при этом остаются в строке (решение владельца Q3).

    Ключи провайдеров хранятся ТОЛЬКО Fernet-токенами (``AI_SECRET_KEY``,
    см. ``ai_checks.domain.crypto``): открытый ключ в БД не пишется, и
    ``save()`` отклоняет не-Fernet значение поля ключа
    ``ValidationError`` — «страховка» под сервисом сохранения (T4), а не
    замена ему. Размерность эмбеддингов в модели не хранится: она всегда
    ``settings.AI_EMBEDDING_DIM`` (1024), колонки pgvector зафиксированы.
    """

    class LLMProvider(models.TextChoices):
        GIGACHAT = 'gigachat', 'GigaChat'
        OPENAI_COMPATIBLE = 'openai_compatible', 'OpenAI-совместимый'

    class EmbeddingProvider(models.TextChoices):
        CLOUDRU = 'cloudru', 'Cloud.ru'
        GIGACHAT = 'gigachat', 'GigaChat'
        OPENAI_COMPATIBLE = 'openai_compatible', 'OpenAI-совместимый'

    # Поля ключей: единственные, для которых действует инвариант
    # «непустое значение — только Fernet-токен».
    KEY_FIELDS = ('llm_api_key_encrypted', 'embedding_api_key_encrypted')

    company = models.OneToOneField(
        'storage.Company',
        on_delete=models.CASCADE,
        related_name='ai_settings',
        verbose_name='Компания',
    )
    llm_use_system = models.BooleanField(
        default=True,
        verbose_name='Использовать системные настройки LLM',
    )
    llm_provider = models.CharField(
        max_length=24,
        choices=LLMProvider.choices,
        default=LLMProvider.GIGACHAT,
        verbose_name='Провайдер LLM',
    )
    llm_model = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='Модель LLM',
    )
    llm_api_key_encrypted = models.TextField(
        blank=True,
        default='',
        verbose_name='Ключ LLM (Fernet-токен)',
    )
    llm_base_url = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Базовый URL LLM',
    )
    embedding_use_system = models.BooleanField(
        default=True,
        verbose_name='Использовать системные настройки эмбеддингов',
    )
    embedding_provider = models.CharField(
        max_length=24,
        choices=EmbeddingProvider.choices,
        default=EmbeddingProvider.CLOUDRU,
        verbose_name='Провайдер эмбеддингов',
    )
    embedding_model = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='Модель эмбеддингов',
    )
    embedding_api_key_encrypted = models.TextField(
        blank=True,
        default='',
        verbose_name='Ключ эмбеддингов (Fernet-токен)',
    )
    embedding_base_url = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Базовый URL эмбеддингов',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='company_ai_settings_updates',
        verbose_name='Изменил',
    )
    created_at = models.DateTimeField(
        auto_now_add=True, verbose_name='Создан',
    )
    updated_at = models.DateTimeField(
        auto_now=True, verbose_name='Обновлён',
    )

    class Meta:
        verbose_name = 'Настройки ИИ компании'
        verbose_name_plural = 'Настройки ИИ компаний'
        ordering = ['-updated_at']

    def __str__(self) -> str:
        company = self.company if self.company_id else None
        if company is None:
            return 'Настройки ИИ компании'
        return f'ИИ компании «{company}»'

    @property
    def llm_key_set(self) -> bool:
        """True, если ключ LLM компании задан (в поле — Fernet-токен)."""
        return bool(self.llm_api_key_encrypted)

    @property
    def embedding_key_set(self) -> bool:
        """True, если ключ эмбеддингов компании задан."""
        return bool(self.embedding_api_key_encrypted)

    def _validate_key_fields(self) -> None:
        """Инвариант «нет открытого ключа»: непустое значение — токен.

        Значение поля в текст ошибки не попадает: сообщение называет
        только поле и правило.
        """
        for field_name in self.KEY_FIELDS:
            value = getattr(self, field_name) or ''
            if value and not is_fernet_token(value):
                raise ValidationError({
                    field_name: (
                        'Поле ключа хранит только Fernet-токен: значение '
                        'не зашифровано (открытый ключ запрещён). '
                        'Шифруйте через ai_checks.domain.crypto.'
                    ),
                })

    def save(self, *args, **kwargs):
        self._validate_key_fields()
        return super().save(*args, **kwargs)
