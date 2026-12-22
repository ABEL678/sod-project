"""Ф2: точечные тесты RAG (rag_answer) — источники, изоляция тенантов.

Векторный поиск на SQLite имитируется MockVectorBackend (ORM + то же
правило видимости 8.2); эмбеддинги — детерминированный MockEmbeddingService.
"""

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from ai_checks.domain.models import InternalChunk, InternalDocument
from ai_checks.domain.services import rag_answer
from ai_checks.tests.mocks import MockEmbeddingService, MockVectorBackend
from storage.domain.models import (
    Company,
    Document,
    Project,
    Section,
)


@override_settings(
    AI_GIGACHAT_AUTH_KEY='',
)
class RagAnswerTests(TestCase):
    DIM = 1024

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='rag_user', email='rag@example.com',
            password='TestPass123',
        )
        self.company_a = Company.objects.create(name='Компания А')
        self.company_b = Company.objects.create(name='Компания Б')

        self.project_a = self._project(self.company_a, 'A-1', 'Проект А')
        self.project_b = self._project(self.company_b, 'B-1', 'Проект Б')

        self.embedding = MockEmbeddingService(dim=self.DIM)
        self.backend = MockVectorBackend()

        self.question = 'Какие минимальные габариты лифтовой шахты?'
        self.answer_text = self.question  # вектор совпадёт с вопросом

    def _project(self, company, code, name):
        project = Project.objects.create(
            company=company, code=code, name=name,
            status='active', created_by=self.user,
        )
        section = Section.objects.create(
            project=project, code='АР', name='Архитектура', order=1,
        )
        document = Document.objects.create(
            project=project, section=section,
            code=f'{code}-DOC', name=f'Источник {code}',
            doc_type='report', status='draft', created_by=self.user,
        )
        return project

    def _internal_doc(self, project, title, tenant_scope='company',
                      company='auto', doc_type='internal_standard',
                      is_active=True):
        document = Document.objects.filter(
            project=project, code__endswith='-DOC',
        ).first()
        if company == 'auto':
            company = None if tenant_scope == 'global' else project.company
        return InternalDocument.objects.create(
            tenant_scope=tenant_scope,
            company=company,
            project=project if tenant_scope == 'project' else None,
            source_document=document,
            doc_type=doc_type,
            title=title,
            is_active=is_active,
            created_by=self.user,
        )

    def _chunk(self, internal_doc, text, seq=0):
        return InternalChunk.objects.create(
            document=internal_doc,
            seq=seq,
            text=text,
            embedding=self.embedding.embed_texts([text])[0],
        )

    def test_rag_returns_matching_source(self):
        internal = self._internal_doc(self.project_a, 'СП по лифтам')
        chunk = self._chunk(internal, self.answer_text)

        result = rag_answer(
            self.question,
            company_id=self.company_a.pk,
            project_id=self.project_a.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )

        self.assertNotEqual(result['answer'], 'Ничего не найдено')
        self.assertEqual(len(result['sources']), 1)
        source = result['sources'][0]
        self.assertEqual(source['chunk_id'], chunk.pk)
        self.assertEqual(source['document_title'], 'СП по лифтам')
        self.assertEqual(source['tenant_scope'], 'company')
        self.assertGreater(source['score'], 0.99)
        self.assertEqual(self.backend.calls[0]['filters'], {
            'company_id': self.company_a.pk,
            'project_id': self.project_a.pk,
        })

    def test_other_company_chunk_is_isolated(self):
        # Одинаковый текст в обеих компаниях → одинаковые векторы:
        # изоляция должна отсечь чужой чанк до ранжирования.
        internal_a = self._internal_doc(self.project_a, 'Источник А')
        chunk_a = self._chunk(internal_a, self.answer_text)
        internal_b = self._internal_doc(self.project_b, 'Источник Б')
        chunk_b = self._chunk(internal_b, self.answer_text)

        result = rag_answer(
            self.question,
            company_id=self.company_a.pk,
            project_id=None,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )

        returned_ids = {source['chunk_id'] for source in result['sources']}
        self.assertIn(chunk_a.pk, returned_ids)
        self.assertNotIn(chunk_b.pk, returned_ids)

    def test_empty_result(self):
        result = rag_answer(
            self.question,
            company_id=self.company_a.pk,
            project_id=self.project_a.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        # UI-аудит (треб. 6.1): новая формулировка при отсутствии информации.
        self.assertEqual(
            result['answer'],
            'Нет информации в предоставленных источниках',
        )
        self.assertEqual(result['sources'], [])

    def test_matrix_summary_injected_into_context(self):
        """S-23: «Матрица заданий» встраивается типизированными фактами.

        Проект с заданиями, но без проиндексированных PDF: векторный поиск
        пуст, ответ всё равно синтезируется — факты матрицы попадают в
        контекст LLM (строятся детерминированно из tasks_matrix_for_project,
        ноль новых моделей/миграций). Свободного текста «автосводки» в
        промпте больше нет: только JSON фактов с id и источником. В sources
        блок не попадает — схема ответа и UI не меняются. Числа в ответе
        модели сверяются с value фактов (number_check).
        """
        from ai_checks.domain.services import RAG_NO_INFO_ANSWER
        from ai_checks.tests.mocks import MockLLMProvider
        from storage.domain.models import DesignTask, Section

        section_kr = Section.objects.create(
            project=self.project_a, code='KR', name='Конструкции', order=2,
        )
        DesignTask.objects.create(
            project=self.project_a,
            source_section=Section.objects.filter(
                project=self.project_a, code='АР',
            ).first(),
            target_section=section_kr,
            author=self.user,
            title='Задание RAG',
            description='Описание',
            status=DesignTask.Status.IN_PROGRESS,
        )

        from ai_checks.ports.llm import LLMResponse
        llm = MockLLMProvider(responses=[LLMResponse(
            text=(
                'ОТВЕТ: Задач всего: 1 [matrix.tasks.total], '
                'в работе: 1 [matrix.tasks.in_progress].'
            ),
            model='mock-model', prompt_tokens=10, completion_tokens=5,
            latency_ms=1,
        )])
        result = rag_answer(
            self.question,
            project_id=self.project_a.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
            llm_provider=llm,
        )

        self.assertNotEqual(result['answer'], RAG_NO_INFO_ANSWER)
        self.assertEqual(result['sources'], [])
        user_message = llm.calls[0]['messages'][-1]['content']
        self.assertIn(
            'Матрица заданий (структурированные факты):', user_message,
        )
        self.assertIn(
            '{"id": "matrix.tasks.total", "label": "Задач всего", '
            '"value": 1, "unit": "задач", '
            '"source": "tasks_matrix_for_project", "kind": "count"}',
            user_message,
        )
        self.assertNotIn('Матрица заданий (автосводка)', user_message)
        self.assertNotIn('Задач всего: 1', user_message)
        system_message = llm.calls[0]['messages'][0]['content']
        self.assertIn('"value" его фактов', system_message)
        self.assertIn('[matrix.tasks.total]', system_message)
        self.assertEqual(result['number_check']['status'], 'verified')
        self.assertTrue(result['number_check']['ok'])

    def test_matrix_summary_task_lines_in_context(self):
        """S-23/M6.1: построчный список заданий — типизированные факты.

        Значение строки «источник → цель — статус» (kind=text); CANCELLED и
        пара с COMMON вне универсума (как в агрегатах); больше 30 строк —
        первые 30 фактов и отдельный факт matrix.rows.hidden.
        """
        from ai_checks.tests.mocks import MockLLMProvider
        from storage.domain.models import DesignTask, Section

        section_ar = Section.objects.filter(
            project=self.project_a, code='АР',
        ).first()
        section_kr = Section.objects.create(
            project=self.project_a, code='КР', name='Конструкции', order=2,
        )
        section_common = Section.objects.create(
            project=self.project_a, code='COMMON', name='Общий', order=0,
        )

        def _task(source, target, title, status):
            return DesignTask.objects.create(
                project=self.project_a,
                source_section=source,
                target_section=target,
                author=self.user,
                title=title,
                description='Описание',
                status=status,
            )

        for _ in range(30):
            _task(section_ar, section_kr, 'Задание RAG',
                  DesignTask.Status.IN_PROGRESS)
        _task(section_kr, section_ar, 'За лимитом', DesignTask.Status.DRAFT)
        _task(section_ar, section_kr, 'Отменённое',
              DesignTask.Status.CANCELLED)
        _task(section_ar, section_common, 'Вне осей',
              DesignTask.Status.IN_PROGRESS)

        from ai_checks.ports.llm import LLMResponse
        llm = MockLLMProvider(responses=[LLMResponse(
            text='ОТВЕТ: Задач всего: 31 [matrix.tasks.total].',
            model='mock-model', prompt_tokens=10, completion_tokens=5,
            latency_ms=1,
        )])
        result = rag_answer(
            self.question,
            project_id=self.project_a.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
            llm_provider=llm,
        )

        self.assertEqual(result['sources'], [])
        user_message = llm.calls[0]['messages'][-1]['content']
        # Агрегаты — раньше построчных фактов.
        self.assertLess(
            user_message.index('"id": "matrix.tasks.total"'),
            user_message.index('"id": "matrix.row.a"'),
        )
        self.assertIn(
            '{"id": "matrix.tasks.total", "label": "Задач всего", '
            '"value": 31, "unit": "задач", '
            '"source": "tasks_matrix_for_project", "kind": "count"}',
            user_message,
        )
        self.assertEqual(
            user_message.count('"id": "matrix.row.'), 30,
        )
        self.assertIn(
            '"label": "Задание АР → КР", "value": "АР → КР — В работе", '
            '"unit": "", "source": "DesignTask", "kind": "text"',
            user_message,
        )
        # 31-е задание за лимитом; CANCELLED и пара с COMMON — вне списка.
        self.assertIn(
            '{"id": "matrix.rows.hidden", '
            '"label": "Заданий сверх лимита списка", "value": 1, '
            '"unit": "заданий", '
            '"source": "tasks_matrix_for_project", "kind": "count"}',
            user_message,
        )
        self.assertNotIn('КР → АР', user_message)
        self.assertNotIn('Отменено', user_message)
        self.assertNotIn('COMMON', user_message)
        self.assertNotIn('…и ещё', user_message)
        self.assertEqual(result['number_check']['status'], 'verified')
        self.assertTrue(result['number_check']['ok'])

    def test_project_scope_requires_project_context(self):
        internal = self._internal_doc(
            self.project_a, 'Проектное знание', tenant_scope='project',
        )
        chunk = self._chunk(internal, self.answer_text)

        without_project = rag_answer(
            self.question,
            company_id=self.company_a.pk,
            project_id=None,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        self.assertNotIn(
            chunk.pk,
            {source['chunk_id'] for source in without_project['sources']},
        )

        with_project = rag_answer(
            self.question,
            company_id=self.company_a.pk,
            project_id=self.project_a.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        self.assertIn(
            chunk.pk,
            {source['chunk_id'] for source in with_project['sources']},
        )

    def test_global_scope_visible_to_all_companies(self):
        internal = self._internal_doc(
            self.project_a, 'Общий стандарт', tenant_scope='global',
        )
        chunk = self._chunk(internal, self.answer_text)
        result = rag_answer(
            self.question,
            company_id=self.company_b.pk,
            project_id=None,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        self.assertIn(
            chunk.pk,
            {source['chunk_id'] for source in result['sources']},
        )

    def test_inactive_document_excluded(self):
        internal = self._internal_doc(
            self.project_a, 'Отключённый', is_active=False,
        )
        chunk = self._chunk(internal, self.answer_text)
        result = rag_answer(
            self.question,
            company_id=self.company_a.pk,
            project_id=self.project_a.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        self.assertNotIn(
            chunk.pk,
            {source['chunk_id'] for source in result['sources']},
        )

    def test_blank_question_raises(self):
        with self.assertRaises(ValueError):
            rag_answer(
                '   ',
                company_id=self.company_a.pk,
                embedding_service=self.embedding,
                vector_backend=self.backend,
            )


@override_settings(
    AI_GIGACHAT_AUTH_KEY='',
)
class RagAnswerStubLLMTests(TestCase):
    """RAG-ответ через StubLLMProvider (без API-ключа).

    Проверяет, что ответ — связный текст, а не склейка чанков.
    Быстрые тесты: без MockVectorBackend, проверяем только StubLLMProvider.
    """

    DIM = 1024

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='rag_stub', email='stub@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания Тест')
        self.project = self._project(self.company, 'T-1', 'Проект Тест')
        self.embedding = MockEmbeddingService(dim=self.DIM)

        self.question = 'Какая общая нагрузка электроснабжения?'
        self.answer_text = (
            'Общая нагрузка электроснабжения составляет 250 кВт. '
            'Включает: освещение 50 кВт, розетки 150 кВт, '
            'специальное оборудование 50 кВт.'
        )

    def _project(self, company, code, name):
        project = Project.objects.create(
            company=company, code=code, name=name,
            status='active', created_by=self.user,
        )
        section = Section.objects.create(
            project=project, code='ЭОМ', name='Электроснабжение', order=1,
        )
        document = Document.objects.create(
            project=project, section=section,
            code=f'{code}-DOC', name=f'Источник {code}',
            doc_type='report', status='draft', created_by=self.user,
        )
        return project

    def _internal_doc(self, project, title, tenant_scope='company',
                      company='auto', doc_type='internal_standard',
                      is_active=True):
        document = Document.objects.filter(
            project=project, code__endswith='-DOC',
        ).first()
        if company == 'auto':
            company = None if tenant_scope == 'global' else project.company
        return InternalDocument.objects.create(
            tenant_scope=tenant_scope,
            company=company,
            project=project if tenant_scope == 'project' else None,
            source_document=document,
            doc_type=doc_type,
            title=title,
            is_active=is_active,
            created_by=self.user,
        )

    def test_stub_llm_formats_coherent_answer(self):
        """StubLLMProvider формирует связный ответ, а не склейку чанков."""
        from ai_checks.adapters.llm_http import StubLLMProvider
        from ai_checks.domain.services import LLM_ERROR_SUMMARY

        provider = StubLLMProvider()
        context_text = (
            '[1] ЭОМ-DOC (лист 5):\n'
            'Общая нагрузка электроснабжения составляет 250 кВт. '
            'Освещение 50 кВт, розетки 150 кВт, спец. оборудование 50 кВт.'
        )
        response = provider.complete([
            {'role': 'system', 'content': 'Ты помощник ГИПа.'},
            {'role': 'user',
             'content': f'Вопрос: {self.question}\n\nФрагменты документов:\n{context_text}'},
        ])

        # Ответ — связный текст, не [N] title:\ntext.
        self.assertNotIn('[1] ЭОМ-DOC', response.text[:30])
        self.assertIn('250', response.text)
        self.assertIn('кВт', response.text)

    def test_stub_llm_includes_source_reference(self):
        """Ответ содержит ссылку на источник (документ, лист)."""
        from ai_checks.adapters.llm_http import StubLLMProvider

        provider = StubLLMProvider()
        context_text = '[1] Расчёт нагрузок (лист 5):\n250 кВт.'
        response = provider.complete([
            {'role': 'system', 'content': 'Ты помощник.'},
            {'role': 'user',
             'content': f'Вопрос: Нагрузка?\n\nФрагменты:\n{context_text}'},
        ])

        self.assertIn('Расчёт нагрузок', response.text)

    def test_llm_error_summary_constant(self):
        """LLM_ERROR_SUMMARY определён и содержит правильный текст."""
        from ai_checks.domain.services import LLM_ERROR_SUMMARY

        self.assertEqual(LLM_ERROR_SUMMARY, 'Резюме недоступно (ошибка LLM)')
