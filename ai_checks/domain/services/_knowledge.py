"""База знаний ИИ-контура: загрузка, индексация, удаление (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

from ai_checks.domain.models import IndexingStatus, InternalDocument

from ._common import logger
from ._indexing import index_document

KNOWLEDGE_DOC_TYPES = ('customer_req', 'internal_standard', 'past_issues')


def upload_knowledge_document(
    user,
    project,
    uploaded_file,
    title: str,
    doc_type: str,
    tenant_scope: str,
    folder=None,
) -> InternalDocument:
    """Загрузка документа в базу знаний (файл — через storage/FileField).

    Создаёт storage.Document + версию сервисом upload_document (единый
    FileStorage-путь проекта), затем InternalDocument с tenant_scope.
    Индексация запускается отдельно (Celery-задача).

    folder — необязательная папка ИРД (например, «Внутренние стандарты»);
    если задана, документ сохраняется в неё.
    """
    from uuid import uuid4

    from storage.domain.models import Section
    from storage.domain.services import upload_document

    if doc_type not in KNOWLEDGE_DOC_TYPES:
        raise ValueError('Неизвестный тип документа базы знаний')
    if tenant_scope not in ('project', 'company'):
        raise ValueError('Область видимости: только проект или компания')

    if folder is not None and getattr(folder, 'section_id', None):
        section = folder.section
    else:
        section = (
            Section.objects.filter(project=project)
            .order_by('order', 'pk').first()
        )
    if section is None:
        raise ValueError(
            'В проекте нет разделов — нельзя сохранить файл базы знаний',
        )

    version = upload_document(
        user=user,
        project=project,
        section=section,
        code=f'KB-{uuid4().hex[:10].upper()}',
        name=title or uploaded_file.name,
        doc_type='report',
        file=uploaded_file,
        folder=folder,
        # База знаний индексируется в InternalChunk, а не в проектный
        # индекс ProjectDocumentChunk (треб. 6: тип источника
        # «проект» = PDF-документы проекта, «стандарт» = база знаний).
        skip_ai_index=True,
        reason_text='Загружено в базу знаний ИИ-контура',
    )
    document = version.document if hasattr(version, 'document') else version

    return InternalDocument.objects.create(
        tenant_scope=tenant_scope,
        company=project.company if tenant_scope == 'company' else None,
        project=project if tenant_scope == 'project' else None,
        source_document=document,
        doc_type=doc_type,
        title=title or uploaded_file.name,
        created_by=user,
        indexing_status=IndexingStatus.PENDING,
    )


def index_internal_document(internal_document_id: int) -> int:
    """Индексация InternalDocument со статусами (pending→processing→done/error)."""
    try:
        internal = InternalDocument.objects.select_related(
            'source_document',
        ).get(pk=internal_document_id)
    except InternalDocument.DoesNotExist:
        return 0

    internal.indexing_status = IndexingStatus.PROCESSING
    internal.save(update_fields=['indexing_status'])
    try:
        version = internal.source_document.current_version
        if version is None:
            raise ValueError('У исходного документа нет текущей версии')
        count = index_document(internal, version.file.path)
        internal.indexing_status = IndexingStatus.DONE
        internal.index_error = ''
        internal.save(update_fields=['indexing_status', 'index_error'])
        return count
    except Exception as exc:  # noqa: BLE001 — статус важнее трейса
        logger.exception('Индексация базы знаний #%s упала: %s', internal.pk, exc)
        internal.indexing_status = IndexingStatus.ERROR
        internal.index_error = str(exc)[:1000]
        internal.save(update_fields=['indexing_status', 'index_error'])
        return 0


def remove_knowledge_document(internal_document) -> None:
    """Мягкое удаление из базы знаний (is_active=False)."""
    internal_document.is_active = False
    internal_document.save(update_fields=['is_active'])


def knowledge_documents(project):
    """Документы базы знаний проекта: проектные + компанейские (активные)."""
    from django.db.models import Count, Q

    return (
        InternalDocument.objects
        .filter(is_active=True)
        .filter(
            Q(tenant_scope='project', project=project)
            | Q(tenant_scope='company', company=project.company)
        )
        .select_related('source_document')
        .annotate(chunk_count=Count('chunks'))
        .order_by('-created_at', '-pk')
    )
