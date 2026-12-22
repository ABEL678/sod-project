"""Индексация базы знаний и PDF-версий документов проекта (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db import models as db_models
from django.db import transaction
from django.utils import timezone

from ai_checks.domain.models import (
    IndexingStatus,
    InternalChunk,
    ProjectDocumentChunk,
)
from ai_checks.ports.embedding import EmbeddingService
from storage.domain.models import DocumentVersion

from ._common import logger
from ._documents import KB_CODE_PREFIX, extract_pages, split_into_chunks

def index_document(
    internal_doc: InternalDocument,
    file_path: str,
    embedding_service: EmbeddingService | None = None,
) -> int:
    """Индексирует PDF: текст → чанки → векторы → InternalChunk.

    Повторный вызов заменяет прежние фрагменты (идемпотентно) и обновляет
    embedding_model/indexed_at. Возвращает количество созданных чанков.
    """
    if not file_path:
        raise ValueError('Не указан путь к файлу PDF')

    if embedding_service is None:
        from ai_checks.adapters.embedding_factory import (
            get_embedding_service,
        )

        # План v2 §2.8: компания документа — явная (company-scope) или
        # унаследованная от проекта (project-scope); global — None.
        company = internal_doc.company or (
            internal_doc.project.company if internal_doc.project_id else None
        )
        embedding_service = get_embedding_service(company=company)

    chunks = split_into_chunks(extract_pages(file_path))
    if not chunks:
        with transaction.atomic():
            internal_doc.chunks.all().delete()
            internal_doc.embedding_model = embedding_service.model_version
            internal_doc.indexed_at = timezone.now()
            internal_doc.save(update_fields=['embedding_model', 'indexed_at'])
        return 0

    vectors = embedding_service.embed_texts([chunk.text for chunk in chunks])
    if len(vectors) != len(chunks):
        raise ValueError(
            'EmbeddingService вернул неверное число векторов: '
            f'{len(vectors)} != {len(chunks)}'
        )
    dimension = embedding_service.dim
    for vector in vectors:
        if len(vector) != dimension:
            raise ValueError(
                'Размерность вектора не совпадает с EmbeddingService.dim: '
                f'{len(vector)} != {dimension}'
            )

    with transaction.atomic():
        internal_doc.chunks.all().delete()
        # R1 (план v2 §2.3): пространство эмбеддингов — на каждом чанке;
        # getattr — совместимость с DI-моками без свойства space.
        embedding_space = getattr(embedding_service, 'space', '')
        InternalChunk.objects.bulk_create([
            InternalChunk(
                document=internal_doc,
                seq=seq,
                text=chunk.text,
                page_from=chunk.page_from,
                page_to=chunk.page_to,
                embedding=vector,
                embedding_space=embedding_space,
            )
            for seq, (chunk, vector) in enumerate(zip(chunks, vectors))
        ])
        internal_doc.embedding_model = embedding_service.model_version
        internal_doc.indexed_at = timezone.now()
        internal_doc.save(update_fields=['embedding_model', 'indexed_at'])
    return len(chunks)


def index_project_document(
    version_id: int,
    embedding_service: EmbeddingService | None = None,
) -> int:
    """Индексация PDF-версии документа проекта (треб. 4).

    Удаляет прежние ProjectDocumentChunk документа, режет PDF на чанки,
    считает векторы и сохраняет фрагменты со снимком раздела/папки.
    Статус версии (треб. 3): pending → processing → done/error.
    Идемпотентен: повторный вызов заменяет фрагменты. Сбой не роняет
    Celery-задачу — версия помечается error (текст в логе приложения).
    Возвращает число созданных чанков (0 — версия/документ не найдены).
    """
    try:
        version = (
            DocumentVersion.objects
            .select_related(
                'document',
                'document__section',
                'document__folder',
                'document__project__company',
            )
            .get(pk=version_id)
        )
    except DocumentVersion.DoesNotExist:
        logger.warning('Индексация: версия %s не найдена', version_id)
        return 0

    version.indexing_status = IndexingStatus.PROCESSING
    version.save(update_fields=['indexing_status'])
    try:
        if embedding_service is None:
            from ai_checks.adapters.embedding_factory import (
                get_embedding_service,
            )

            # План v2 §2.8: компания — владелец проекта версии.
            embedding_service = get_embedding_service(
                company=version.document.project.company,
            )

        chunks = split_into_chunks(extract_pages(version.file.path))
        vectors: list[list[float]] = []
        if chunks:
            vectors = embedding_service.embed_texts(
                [chunk.text for chunk in chunks],
            )
        if len(vectors) != len(chunks):
            raise ValueError(
                'EmbeddingService вернул неверное число векторов: '
                f'{len(vectors)} != {len(chunks)}'
            )
        dimension = embedding_service.dim
        for vector in vectors:
            if len(vector) != dimension:
                raise ValueError(
                    'Размерность вектора не совпадает с EmbeddingService.dim: '
                    f'{len(vector)} != {dimension}'
                )

        with transaction.atomic():
            # Старые чанки документа (в т.ч. от прошлых версий) сносим:
            # актуальный контекст — только проиндексированная версия.
            ProjectDocumentChunk.objects.filter(
                document=version.document,
            ).delete()
            if chunks:
                embedding_space = getattr(embedding_service, 'space', '')
                ProjectDocumentChunk.objects.bulk_create([
                    ProjectDocumentChunk(
                        document=version.document,
                        version=version,
                        section=version.document.section,
                        folder=version.document.folder,
                        seq=seq,
                        text=chunk.text,
                        page_from=chunk.page_from,
                        page_to=chunk.page_to,
                        embedding=vector,
                        embedding_space=embedding_space,
                    )
                    for seq, (chunk, vector) in enumerate(zip(chunks, vectors))
                ])
            version.indexing_status = IndexingStatus.DONE
            version.save(update_fields=['indexing_status'])
        return len(chunks)
    except Exception as exc:  # noqa: BLE001 — статус версии важнее трейса
        logger.exception(
            'Индексация версии %s упала: %s', version_id, exc,
        )
        version.indexing_status = IndexingStatus.ERROR
        version.save(update_fields=['indexing_status'])
        return 0


def reindex_document(document_id: int, user=None) -> int:
    """Резервная индексация одного документа проекта (треб. 5).

    Ставит текущей версии документа статус pending и задачу Celery.
    user — инициатор (используется вьюхой для проверки прав; сервис
    дополнительно не пускает удалённые документы). Возвращает id версии
    (0 — индексировать нечего: нет документа/версии или это KB-*).
    """
    from ai_checks.tasks import index_project_document_task

    version = (
        DocumentVersion.objects
        .filter(
            document_id=document_id,
            document__is_deleted=False,
            document__current_version=db_models.F('pk'),
        )
        .exclude(document__code__startswith=KB_CODE_PREFIX)
        .first()
    )
    if version is None:
        return 0
    version.indexing_status = IndexingStatus.PENDING
    version.save(update_fields=['indexing_status'])
    index_project_document_task.delay(version.pk)
    return version.pk


def reindex_project(project_id: int, user=None) -> int:
    """Резервная индексация всех документов проекта (треб. 5).

    Все неудалённые документы проекта с текущей PDF-версией получают
    статус pending и задачу index_project_document. user — инициатор:
    если задан, сервис fail-closed перепроверяет доступ к проекту
    (вьюха проверяет права отдельно). Возвращает число поставленных
    задач (не PDF и KB-* — пропускаются).
    """
    from ai_checks.tasks import index_project_document_task

    if user is not None:
        from storage.domain.services import get_accessible_projects

        if not get_accessible_projects(user).filter(pk=project_id).exists():
            raise PermissionDenied('Нет доступа к проекту')

    versions = list(
        DocumentVersion.objects
        .filter(
            document__project_id=project_id,
            document__is_deleted=False,
            document__current_version=db_models.F('pk'),
        )
        .exclude(document__code__startswith=KB_CODE_PREFIX)
        .order_by('document__code')
    )
    if not versions:
        return 0
    DocumentVersion.objects.filter(
        pk__in=[version.pk for version in versions],
    ).update(indexing_status=IndexingStatus.PENDING)
    for version in versions:
        index_project_document_task.delay(version.pk)
    return len(versions)
