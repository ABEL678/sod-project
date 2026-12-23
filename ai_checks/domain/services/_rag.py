"""RAG-поиск по документам проекта и базе знаний (S-21).

Выделено из ai_checks/domain/services.py; публичный API пакета —
ai_checks.domain.services.
"""

from __future__ import annotations

import re

from ai_checks.domain.rag_numbers import (
    unverified_numbers_answer,
    verify_numeric_claims,
)
from ai_checks.domain.models import (
    InternalChunk,
    LLMCallLog,
    ProjectDocumentChunk,
    RagQuery,
)
from ai_checks.ports.embedding import EmbeddingService
from storage.domain.models import Document, Project

from ._common import logger
from ._rag_facts import (
    build_matrix_facts,
    render_matrix_facts_block,
)
from ._rag_sections import (
    RAG_NO_INFO_ANSWER,
    RAG_PROMPT_VERSION,
    parse_rag_sections,
)
from ._reports import LLM_ERROR_SUMMARY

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
    # S-23 (FR-11): «Матрица заданий» встраивается в контекст ИИ-поиска на
    # лету, но не свободным текстом автосводки, а типизированными фактами
    # {id, label, value, unit, source}: числа ответа модели сверяются с
    # полями value этих фактов (rag_numbers). В sources не попадает
    # (схема ответа и UI сохранены); блок фактов в контексте LLM несёт
    # свой номер [N] для цитат.
    # Проект нужен и для матрицы фактов, и для класса данных S-33 (если
    # вызов LLM пойдёт production-путём через routed-слой).
    project_row = None
    if project_id is not None and (source_type in (None, 'project') or llm_provider is None):
        project_row = Project.objects.filter(pk=project_id).first()
    matrix_facts: list[dict] = []
    if project_row is not None and source_type in (None, 'project'):
        matrix_facts = build_matrix_facts(project_row)
    matrix_facts_text = render_matrix_facts_block(matrix_facts)

    answer = RAG_NO_INFO_ANSWER
    used_model = model or ''
    # S-03: ссылка на журнал вызова (метаданные) для истории; сам текст
    # ответа модели в БД не сохраняется (FR-9).
    call_log = None
    facts_index = None
    number_check = {
        'policy': 'strict',
        'ok': None,
        'status': 'not_run',
        'checked': 0,
        'claims': [],
        'violations': [],
    }
    if sources or matrix_facts_text:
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
        if matrix_facts_text:
            facts_index = len(source_lines) + 1
            source_lines.append(
                f'[{facts_index}] {matrix_facts_text}'
            )
        context_text = '\n\n'.join(source_lines)

        # LLM-синтез ответа с цитатами (модель выбирается в UI, треб. 14).
        # S-33: production-путь (llm_provider не передан) идёт через
        # routed-слой — РФ-only, класс данных проекта, реестр моделей и
        # настроенный провайдер. Явный llm_provider — DI-шов тестов/команд.
        from ai_checks.domain import llm_journal

        route = None
        route_denied = None
        if llm_provider is None:
            from institute.domain.llm_routing import RouteDenied
            from institute.domain.services.llm_routing_gate import (
                route_for_plain_call,
            )

            try:
                route = route_for_plain_call(
                    purpose='rag_answer',
                    primary_model=model or '',
                    company_id=company_id,
                    project=project_row,
                )
            except RouteDenied as exc:
                route_denied = exc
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
                    '(структурированные факты)», числа о заданиях, парах '
                    'и статусах бери ТОЛЬКО из поля "value" его фактов '
                    '(они актуальны на момент запроса). Для КАЖДОГО '
                    'такого числа обязательно указывай id факта в '
                    'квадратных скобках сразу после числа или в том же '
                    'предложении, например: «Задач всего: 5 '
                    '[matrix.tasks.total]». Число без [id], с '
                    'несуществующим id или с id другого факта '
                    'считается неподтверждённым. Для чисел из фрагментов '
                    'документов указывай номер источника [N] сразу после '
                    'числа (например: «250 кВт [1]») и приводи единицу '
                    'измерения как в источнике. Не складывай, не вычитай '
                    'и не пересчитывай числа самостоятельно; не '
                    'пересчитывай единицы (кВт и МВт не взаимозаменяемы). '
                    'Число без ссылки [id] или [N], с чужой единицей или '
                    'отсутствующее в источнике не приводи. Номера '
                    'пунктов, рисунков, таблиц, страниц и годы числовыми '
                    'утверждениями не являются. Если ответа нет во '
                    'фрагментах — в поле ОТВЕТ напиши ровно: «Нет '
                    'информации в предоставленных источниках».'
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
        # превышения — единый конвейер llm_journal.complete_routed.
        if route_denied is not None:
            # S-33: провайдер не вызывается, журнал LLMCallLog не пишется;
            # ответ — понятный отказ с ручной проверкой.
            used_model = ''
            answer = (
                'Ответ ИИ остановлен: маршрут LLM не разрешён '
                f'({route_denied.code}); требуется ручная проверка.'
            )
            logger.warning(
                'RAG-ответ остановлен маршрутом LLM (%s): %s',
                route_denied.code, ', '.join(route_denied.reasons),
            )
        else:
            get_provider = None
            if route is not None:
                from ai_checks.adapters.llm_http import get_llm_provider

                get_provider = get_llm_provider
            call_log, response, limit_violation, error = (
                llm_journal.complete_routed(
                    get_provider,
                    messages,
                    route=route,
                    provider=llm_provider,
                    purpose=LLMCallLog.Purpose.RAG_ANSWER,
                    prompt_version=RAG_PROMPT_VERSION,
                    model_arg=model,
                    user=user,
                    company_id=company_id,
                )
            )
            routed_model = route.model if route is not None else ''
            if limit_violation is not None:
                used_model = (
                    routed_model
                    or getattr(llm_provider, 'model', '') or model or 'unknown'
                )
                answer = f'Ответ ИИ остановлен: {limit_violation.message}'
                logger.warning(
                    'RAG-ответ остановлен лимитом (%s)',
                    limit_violation.code,
                )
            elif error is not None:
                used_model = (
                    routed_model
                    or model or getattr(llm_provider, 'model', '') or ''
                )
                answer = LLM_ERROR_SUMMARY
            else:
                answer = re.sub(r'<[^>]+>', '', response.text)
                used_model = response.model or routed_model or model or ''
                # S-23 (FR-11): числовые утверждения модели сверяются с
                # типизированными фактами «Матрицы заданий» и цитатами
                # источников. Неподтверждённый ответ не отдаётся как
                # подтверждённый: явное предупреждение + запись в лог
                # (сырой текст ответа в лог и БД не пишется, FR-9).
                # M-2: текст вопроса пользователя в проверку не передаётся
                # (доказательство — только факты/источники).
                number_check = verify_numeric_claims(
                    answer,
                    sources=sources,
                    facts=matrix_facts,
                    facts_index=facts_index,
                )
                if not number_check['ok']:
                    logger.warning(
                        'RAG-ответ не подтверждён: неподтверждённых чисел — %d',
                        len(number_check['violations']),
                    )
                    answer = unverified_numbers_answer(
                        number_check['violations'],
                    )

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
        # S-23 (FR-11): вердикт детерминированной сверки чисел ответа
        # (policy/ok/status/checked/claims/violations) — в БД не
        # сохраняется, как и сам текст ответа модели (FR-9).
        'number_check': number_check,
    }
