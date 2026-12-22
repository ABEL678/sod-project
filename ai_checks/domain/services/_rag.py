"""RAG-поиск по документам проекта и базе знаний (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

import re

from django.db import models as db_models

from ai_checks.domain.models import (
    InternalChunk,
    LLMCallLog,
    ProjectDocumentChunk,
    RagQuery,
)
from ai_checks.ports.embedding import EmbeddingService
from storage.domain.models import DesignTask, Document, Project

from ._common import logger
from ._rag_sections import (
    RAG_NO_INFO_ANSWER,
    RAG_PROMPT_VERSION,
    parse_rag_sections,
)
from ._reports import LLM_ERROR_SUMMARY

# M6.1 (решение Управляющего): построчный список заданий в блоке
# автосводки матрицы — модель отвечает о конкретных заданиях, а не
# только об агрегатах («2 задачи, 1 в работе»).
RAG_MATRIX_TASK_LINE_LIMIT = 30


def _matrix_task_lines_text(project) -> str:
    """Построчный список заданий проекта для блока автосводки (M6.1).

    Одна строка на задание — «источник → цель — статус» (лейбл Status).
    Универсум — как у агрегатов матрицы: CANCELLED вне решётки
    (non_cancelled), диагональ и пары с COMMON в решётку не попадают
    (tasks_matrix_for_project) — те же фильтры, чтобы строки сходились
    с числами агрегатов. Порядок по id — детерминированный. Больше
    30 строк — первые 30 и «…и ещё N».
    """
    tasks = (
        DesignTask.objects.filter(project=project)
        .exclude(status=DesignTask.Status.CANCELLED)
        .exclude(source_section=db_models.F('target_section'))
        .exclude(source_section__code='COMMON')
        .exclude(target_section__code='COMMON')
        .order_by('id')
        .select_related('source_section', 'target_section')
    )
    total = tasks.count()
    if total == 0:
        return ''
    status_labels = dict(DesignTask.Status.choices)
    lines = [
        f'- {task.source_section.code} → {task.target_section.code}'
        f' — {status_labels.get(task.status, task.status)}'
        for task in tasks[:RAG_MATRIX_TASK_LINE_LIMIT]
    ]
    hidden = total - len(lines)
    if hidden:
        lines.append(f'…и ещё {hidden}')
    return '\n'.join(['Задания:'] + lines)


# top_k=4 (было 5) — замер бюджета контекста: фрагмент теперь уходит до
# модели целиком (до 1400 символов против прежних 600), поэтому четыре
# полных фрагмента несут больше текста, чем пять обрезанных, а контекст
# вместе с блоком «Матрица заданий» укладывается в ~10 000 символов
# в предельном случае.
def rag_answer(
    question: str,
    project_id: int | None = None,
    user=None,
    company_id: int | None = None,
    section_code: str | None = None,
    source_type: str | None = None,
    model: str | None = None,
    top_k: int = 4,
    embedding_service: EmbeddingService | None = None,
    vector_backend=None,
    project_backend=None,
    llm_provider=None,
) -> dict:
    """Сквозной RAG-ответ: документы проекта + база знаний (треб. 6).

    Вопрос → эмбеддинг → поиск по ProjectDocumentChunk (project_id,
    опционально section_code) и по InternalChunk (tenant_scope 8.2:
    project/company + глобальные) → объединение, сортировка по score,
    top_k → LLM-синтез с цитатами [N] → запись RagQuery (история,
    треб. 9). Возвращает {answer, sources}. FR-9: текст ответа модели
    возвращается вызывающему, но в БД не сохраняется (в истории —
    вопрос, источники, модель и ссылка на журнал вызова llm_call).

    Формат sources (треб. 6): [{type, document_title, section_code,
    page, text, score}]; дополнительно chunk_id/tenant_scope для UI.
    type: 'project' — PDF-документы проекта, 'standard' — база знаний.
    source_type: None — все источники, 'project'/'standard' — один блок.

    DI-параметры (embedding_service/vector_backend/project_backend/
    llm_provider) — для тестов и смены адаптеров; company_id можно
    передать явно (иначе берётся из проекта). SQLite-режим: проектный
    поиск недоступен (pgvector), внутренний — через mock-бэкенд тестов.
    """
    question = (question or '').strip()
    if not question:
        raise ValueError('Пустой вопрос')
    if source_type not in (None, 'project', 'standard'):
        raise ValueError('Тип источника: project или standard')

    # company_id: явный аргумент (совместимость со старыми вызовами) или
    # компания проекта — для tenant-фильтра базы знаний (8.2).
    # План v2 §2.8: определяется ДО фабрики эмбеддингов — компания нужна
    # для выбора её конфигурации/пространства.
    if company_id is None and project_id is not None:
        company_id = (
            Document.objects
            .filter(project_id=project_id)
            .values_list('project__company_id', flat=True)
            .first()
        )

    if embedding_service is None:
        from ai_checks.adapters.embedding_factory import (
            get_embedding_service,
        )

        embedding_service = get_embedding_service(company=company_id)

    # R1 (§2.3): пространство фильтрует оба поиска; пусто (DI-мок без
    # space) — фильтр не добавляется (совместимость тестов).
    space = getattr(embedding_service, 'space', '')

    vectors = embedding_service.embed_texts([question])
    if not vectors:
        raise ValueError('EmbeddingService не вернул вектор вопроса')
    question_vector = vectors[0]

    merged_hits: list[dict] = []  # {source_type, hit}
    project_search_failed = False
    internal_search_failed = False

    # 1) Документы проекта (ProjectDocumentChunk, треб. 6).
    if source_type in (None, 'project') and project_id is not None:
        if project_backend is None:
            from ai_checks.adapters.vector_pg import ProjectChunkVectorBackend

            project_backend = ProjectChunkVectorBackend(
                dimension=embedding_service.dim,
            )
        try:
            project_filters = {
                'project_id': project_id,
                'section_code': section_code,
            }
            if space:
                project_filters['embedding_space'] = space
            project_hits = project_backend.search(
                question_vector,
                project_filters,
                top_k,
            )
        except NotImplementedError:
            project_search_failed = True
            project_hits = []
        merged_hits.extend(
            {'source_type': 'project', 'hit': hit}
            for hit in project_hits
        )

    # 2) База знаний (InternalChunk, tenant-фильтры 8.2).
    if source_type in (None, 'standard'):
        if vector_backend is None:
            from ai_checks.adapters.vector_pg import PgVectorBackend

            vector_backend = PgVectorBackend(dimension=embedding_service.dim)
        filters = {
            'company_id': company_id,
            'project_id': project_id,
        }
        if space:
            filters['embedding_space'] = space
        try:
            internal_hits = vector_backend.search(
                question_vector, filters, top_k,
            )
        except NotImplementedError:
            internal_search_failed = True
            internal_hits = []
        merged_hits.extend(
            {'source_type': 'standard', 'hit': hit}
            for hit in internal_hits
        )

    # Треб. 6: объединить, отсортировать по score, взять top_k.
    merged_hits.sort(
        key=lambda entry: entry['hit'].get('score') or 0.0,
        reverse=True,
    )
    merged_hits = merged_hits[:max(1, int(top_k or 1))]

    sources = []
    for entry in merged_hits:
        hit = entry['hit']
        if entry['source_type'] == 'project':
            chunk = (
                ProjectDocumentChunk.objects
                .select_related('document', 'section', 'version')
                .filter(pk=hit['id'])
                .first()
            )
            if chunk is None:
                continue
            sources.append({
                'type': 'project',
                'chunk_id': chunk.pk,
                'document_title': (
                    f'{chunk.document.code} — {chunk.document.name}'
                ),
                'section_code': (
                    chunk.section.code if chunk.section_id else None
                ),
                'page': hit.get('page_from'),
                'text': chunk.text,
                'score': hit.get('score'),
                'tenant_scope': 'project',
            })
        else:
            chunk = (
                InternalChunk.objects
                .select_related('document')
                .filter(pk=hit['id'])
                .first()
            )
            if chunk is None:
                continue
            sources.append({
                'type': 'standard',
                'chunk_id': chunk.pk,
                'document_title': chunk.document.title,
                'section_code': None,
                'page': hit.get('page_from'),
                'text': chunk.text,
                'score': hit.get('score'),
                'tenant_scope': chunk.document.tenant_scope,
            })

    # Регрессия 0951fd8: при пустом списке источников used_model не был
    # определён — RagQuery.objects.create падал с NameError. Инициализируем
    # до ветки LLM-синтеза.
    # M6 (план :283, решение Координатора 1): автосводка «Матрицы заданий»
    # встраивается в контекст ИИ-поиска на лету — строится из
    # tasks_matrix_for_project, ноль новых SQL/моделей, без эндпоинта,
    # кнопок и триггера. В sources не попадает (схема ответа и UI
    # сохранены); в контексте LLM несёт свой номер [N] для цитат.
    matrix_summary_text = ''
    matrix_task_lines_text = ''
    if project_id is not None and source_type in (None, 'project'):
        from storage.domain.services import tasks_matrix_for_project
        from storage.domain.tasks_matrix import build_ai_summary

        project_row = Project.objects.filter(pk=project_id).first()
        if project_row is not None:
            matrix_summary_text = build_ai_summary(
                tasks_matrix_for_project(project_row),
            )
            # M6.1: построчный список заданий после агрегатов —
            # «источник → цель — статус», лимит 30 + «…и ещё N».
            if matrix_summary_text:
                matrix_task_lines_text = _matrix_task_lines_text(project_row)

    answer = RAG_NO_INFO_ANSWER
    used_model = model or ''
    # S-03: ссылка на журнал вызова (метаданные) для истории; сам текст
    # ответа модели в БД не сохраняется (FR-9).
    call_log = None
    if sources or matrix_summary_text:
        # Формируем контекст для LLM-синтеза.
        source_lines = []
        for index, source in enumerate(sources, start=1):
            meta_parts = []
            if source.get('section_code'):
                meta_parts.append(f'раздел {source["section_code"]}')
            if source.get('page'):
                meta_parts.append(f'лист {source["page"]}')
            meta = f' ({", ".join(meta_parts)})' if meta_parts else ''
            # Срез 1400 ≥ CHUNK_SIZE + CHUNK_OVERLAP: чанк доезжает до
            # модели целиком, иначе обрезанный хвост фрагмента и даёт
            # честное «Нет информации…» на вопрос, ответ на который лежит
            # в отрезанной части.
            source_lines.append(
                f'[{index}] {source["document_title"]}{meta}:\n'
                f'{source["text"][:1400]}'
            )
        if matrix_summary_text:
            matrix_block = (
                f'[{len(source_lines) + 1}] Матрица заданий (автосводка):\n'
                f'{matrix_summary_text[:1200]}'
            )
            if matrix_task_lines_text:
                # M6.1: список добавляется после агрегатов целиком;
                # его длину ограничивает 30-строчный отбор, срез [:1200]
                # агрегатов не трогаем.
                matrix_block += '\n' + matrix_task_lines_text
            source_lines.append(matrix_block)
        context_text = '\n\n'.join(source_lines)

        # LLM-синтез ответа с цитатами (модель выбирается в UI, треб. 14).
        from ai_checks.domain import llm_journal

        if llm_provider is None:
            from ai_checks.adapters.llm_http import get_llm_provider

            llm_provider = get_llm_provider(model=model, company=company_id)
        messages = [
            {
                'role': 'system',
                'content': (
                    'Ты — помощник ГИПа. Ответь на вопрос, используя '
                    'ТОЛЬКО предоставленные фрагменты документов. '
                    'Оформи ответ справкой строго в следующем формате '
                    '(с этими заголовками, каждый с новой строки):\n'
                    'ВОПРОС: <текст вопроса>\n'
                    'ОТВЕТ: <связный текст с числами и ссылками на '
                    'источники в квадратных скобках [N]>\n'
                    'ИСТОЧНИКИ: <список: документ, лист/раздел, краткая '
                    'цитата — одна строка на источник>\n'
                    'ВЫВОДЫ: <что это значит для проекта>\n'
                    'РЕКОМЕНДАЦИИ: <что делать ГИПу>\n'
                    'Правила оформления: не используй LaTeX и '
                    'математическую разметку (знаки доллара, \\frac, '
                    '\\times и т.п.) — числа пиши как есть, с запятой '
                    'в качестве десятичного разделителя (например: '
                    '15,0 кВт; 2 350 м2 без степеней и формул). '
                    'Не используй HTML-теги (таблицы, <table>, <row>, '
                    '<cell>, <br> и т.д.). Пиши обычным текстом. Для '
                    'списков используй перенос строки и дефис. '
                    'Не выдумывай факты и числа. '
                    'Если фрагменты относятся к теме вопроса, но прямого '
                    'ответа не содержат, кратко укажи, что найдено и чего '
                    'не хватает, прежде чем писать «Нет информации». '
                    'Если в контексте есть блок «Матрица заданий '
                    '(автосводка)», используй его числа для вопросов '
                    'о заданиях, парах и статусах — они актуальны на '
                    'момент запроса. '
                    'Если ответа нет во фрагментах — в поле ОТВЕТ '
                    'напиши ровно: «Нет информации в предоставленных '
                    'источниках».'
                ),
            },
            {
                'role': 'user',
                'content': (
                    f'Вопрос: {question}\n\n'
                    f'Фрагменты документов:\n{context_text}'
                ),
            },
        ]
        # S-01/S-02: один correlation_id на операцию «RAG-ответ»; guard
        # лимитов до вызова, журнал стоимости/токенов/latency и стоп после
        # превышения — единый конвейер llm_journal.complete_and_log.
        call_log, response, limit_violation, error = (
            llm_journal.complete_and_log(
                llm_provider,
                messages,
                purpose=LLMCallLog.Purpose.RAG_ANSWER,
                prompt_version=RAG_PROMPT_VERSION,
                model_arg=model,
                user=user,
                company_id=company_id,
            )
        )
        if limit_violation is not None:
            used_model = (
                getattr(llm_provider, 'model', '') or model or 'unknown'
            )
            answer = f'Ответ ИИ остановлен: {limit_violation.message}'
            logger.warning(
                'RAG-ответ остановлен лимитом (%s)',
                limit_violation.code,
            )
        elif error is not None:
            used_model = model or getattr(llm_provider, 'model', '') or ''
            answer = LLM_ERROR_SUMMARY
        else:
            answer = re.sub(r'<[^>]+>', '', response.text)
            used_model = response.model or model or ''

    # Треб. 6/9: запрос попадает в историю (RagQuery) — её видят все
    # участники проекта; пользователь может быть анонимным (API) → null.
    if project_search_failed and internal_search_failed:
        # Оба векторных пути недоступны (например, SQLite-режим) —
        # честно отдаём ошибку вместо пустого «Ничего не найдено».
        raise NotImplementedError(
            'Векторный поиск доступен только на PostgreSQL. '
            'Поднимите dev-стек: docker compose -f docker-compose.dev.yml up -d.'
        )

    # Очистка sources от HTML перед сохранением в БД.
    # Источники могут содержать HTML (из chunk.text), который
    # reportlab Paragraph интерпретирует как теги — чистим на входе.
    def _strip_html(text) -> str:
        return re.sub(r'<[^>]+>', '', str(text or ''))

    clean_sources = [
        {
            **s,
            'document_title': _strip_html(s.get('document_title', '')),
            'text': _strip_html(s.get('text', '')),
            'section_code': _strip_html(s.get('section_code', '')),
        }
        for s in sources
    ]

    query_record = RagQuery.objects.create(
        user=user if getattr(user, 'is_authenticated', user is not None) else None,
        project_id=project_id,
        question=question,
        sources=clean_sources,
        model=used_model[:100],
        llm_call=call_log,
    )

    return {
        'answer': answer,
        'sources': sources,
        # UI-аудит (треб. 6.3): pk записи истории — для кнопки
        # «Скачать справку (PDF)».
        'query_id': query_record.pk,
        # UI-аудит (треб. 6.2): ответ, разобранный на блоки справки.
        'sections': parse_rag_sections(answer),
    }
