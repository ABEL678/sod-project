"""S-23 (FR-11): числа RAG-ответа — из фактов/источников, не из модели.

Два уровня:
- чистые тесты ``ai_checks.domain.rag_numbers`` (парсер чисел и сверка);
- интеграционные через ``rag_answer``: подмена числа моделью отклоняется
  явным предупреждением, число из типизированного факта «Матрицы заданий»
  или из цитаты источника принимается, ответ без чисел не ломается.
"""

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from ai_checks.domain.models import InternalChunk, InternalDocument
from ai_checks.domain.rag_numbers import (
    RAG_UNVERIFIED_NUMBERS_NOTICE,
    extract_numeric_claims,
    unverified_numbers_answer,
    verify_numeric_claims,
)
from ai_checks.domain.services import (
    RAG_NO_INFO_ANSWER,
    generate_gip_report,
    rag_answer,
)
from ai_checks.ports.llm import LLMResponse
from ai_checks.tests.mocks import (
    MockEmbeddingService,
    MockLLMProvider,
    MockVectorBackend,
)
from storage.domain.models import (
    Company,
    DesignTask,
    Document,
    Project,
    Section,
)
from issues.models import Issue


class NumericClaimsParserTests(SimpleTestCase):
    def test_units_percent_separators_ranges(self):
        text = (
            'Нагрузка 250 кВт, освещение 50 кВт, 15,0 кВт; 2 350 м2; '
            '25%; 10–15 мм; 250кВт; 1 500 000 руб.; 40–60 %; -5 °C.'
        )
        claims = extract_numeric_claims(text)
        triples = [(c.value, c.unit) for c in claims]
        self.assertEqual(triples, [
            ('250', 'квт'),
            ('50', 'квт'),
            ('15', 'квт'),
            ('2350', 'м2'),
            ('25', '%'),
            ('10', ''),
            ('15', 'мм'),
            ('250', 'квт'),
            ('1500000', 'руб'),
            ('40', ''),
            ('60', '%'),
            ('-5', '°с'),
        ])
        # 2 350 и 2,350 — одно значение; пробел-разделитель тысяч снят.
        self.assertEqual(
            extract_numeric_claims('2 350 м2')[0].value, '2350',
        )
        self.assertEqual(extract_numeric_claims('15,0 кВт')[0].value, '15')

    def test_identifiers_citations_and_list_markers_ignored(self):
        self.assertEqual(
            extract_numeric_claims(
                'ОВ-01, LLM_9f3a, 9f3a, 5G, 3D-модель, [1], [2, 3]',
            ),
            [],
        )
        self.assertEqual(
            extract_numeric_claims('1. Первый\n2. Второй\n- 3. Третий'),
            [],
        )

    def test_dates_and_times_canonical(self):
        claims = extract_numeric_claims('Срок 31.12.2026 и 2026-12-31, 09:30')
        self.assertEqual(
            [(c.kind, c.value) for c in claims],
            [
                ('date', '2026-12-31'),
                ('date', '2026-12-31'),
                ('time', '09:30'),
            ],
        )

    def test_verify_source_number_with_unit_and_range(self):
        result = verify_numeric_claims(
            'Влажность 40–60 % [1].',
            sources=[{'text': 'Влажность 40–60 %, не более 5 %.'}],
        )
        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['checked'], 2)
        self.assertEqual(result['claims'][0]['matched'], ['source:1'])

    def test_verify_rejects_unknown_and_unit_mismatch(self):
        sources = [{'text': 'Общая нагрузка 250 кВт.'}]
        unknown = verify_numeric_claims('Нагрузка 350 кВт [1].', sources=sources)
        self.assertFalse(unknown['ok'])
        self.assertEqual(unknown['violations'][0]['token'], '350')
        self.assertEqual(
            unknown['violations'][0]['reason'],
            'число не найдено в цитируемом источнике',
        )
        mismatch = verify_numeric_claims('Нагрузка 250 МВт [1].', sources=sources)
        self.assertFalse(mismatch['ok'])
        self.assertEqual(
            mismatch['violations'][0]['reason'],
            'единица числа не совпадает с источником',
        )

    def test_verify_fact_requires_id_and_question_is_not_evidence(self):
        facts = [{
            'id': 'matrix.tasks.total', 'label': 'Задач всего',
            'value': 3, 'unit': 'задач',
            'source': 'tasks_matrix_for_project', 'kind': 'count',
        }]
        ok = verify_numeric_claims(
            'Всего задач: 3 [matrix.tasks.total].', facts=facts,
        )
        self.assertTrue(ok['ok'])
        self.assertEqual(ok['claims'][0]['matched'],
                         ['fact:matrix.tasks.total'])
        self.assertEqual(ok['claims'][0]['fact_refs'],
                         ['matrix.tasks.total'])
        # B-1: без ссылки [id] число не подтверждается даже при совпадении.
        no_ref = verify_numeric_claims('Всего задач: 3.', facts=facts)
        self.assertFalse(no_ref['ok'])
        self.assertEqual(
            no_ref['violations'][0]['reason'],
            'число не привязано к факту или источнику',
        )
        # M-2: текст вопроса пользователя — не доказательство.
        question_only = verify_numeric_claims(
            'Рабочая температура 20 °C.',
            sources=[{'text': 'документ'}],
            question='Какая температура при 20 °C?',
        )
        self.assertFalse(question_only['ok'])
        self.assertEqual(question_only['claims'][0]['matched'], [])

    def test_references_and_years_are_not_numeric_claims(self):
        self.assertEqual(
            extract_numeric_claims(
                'См. п. 5.1, пп. 2.3, рис. 3, табл. 2, разд. 4, '
                'гл. 2, стр. 12, лист 7, прил. 2, № 5, '
                'ГОСТ 21.101-2026, СП 20.13330.2016, 2026 г., '
                '5.1.2, а также 2026.',
            ),
            [],
        )
        claims = extract_numeric_claims(
            'Нагрузка 250 кВт, 30%, 5 задач, диапазон 10–15 мм.',
        )
        self.assertEqual(
            [(c.value, c.unit) for c in claims],
            [('250', 'квт'), ('30', '%'), ('5', 'задач'),
             ('10', ''), ('15', 'мм')],
        )
        # Полный ответ с нормативными ссылками и верными числами не ломается.
        result = verify_numeric_claims(
            'Согласно п. 5.1 и рис. 3 нагрузка 250 кВт [1].',
            sources=[{'text': 'Нагрузка 250 кВт.'}],
        )
        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'verified')

    def test_fact_binding_rejects_swapped_equal_values(self):
        facts = [
            {'id': 'matrix.tasks.total', 'label': 'Задач всего',
             'value': 5, 'unit': 'задач', 'kind': 'count'},
            {'id': 'matrix.tasks.overdue', 'label': 'Задач просрочено',
             'value': 5, 'unit': 'задач', 'kind': 'count'},
            {'id': 'matrix.tasks.in_progress', 'label': 'Задач в работе',
             'value': 3, 'unit': 'задач', 'kind': 'count'},
        ]
        ok = verify_numeric_claims(
            'Всего задач: 5 [matrix.tasks.total]. '
            'Просрочено: 5 [matrix.tasks.overdue]. '
            'В работе: 3 [matrix.tasks.in_progress].',
            facts=facts,
        )
        self.assertTrue(ok['ok'])
        self.assertEqual(
            [claim['matched'] for claim in ok['claims']],
            [['fact:matrix.tasks.total'], ['fact:matrix.tasks.overdue'],
             ['fact:matrix.tasks.in_progress']],
        )
        # Значение 5 есть, но id чужой (total=overdue=5) — отклонено.
        swapped = verify_numeric_claims(
            'Всего задач: 5 [matrix.tasks.overdue].', facts=facts,
        )
        self.assertFalse(swapped['ok'])
        self.assertEqual(
            swapped['violations'][0]['reason'],
            'утверждение не соответствует указанному факту',
        )
        swapped_back = verify_numeric_claims(
            'Просрочено: 5 [matrix.tasks.total].', facts=facts,
        )
        self.assertFalse(swapped_back['ok'])
        # Без id даже верное число и субъект — не подтверждено.
        no_id = verify_numeric_claims('Всего задач: 5.', facts=facts)
        self.assertFalse(no_id['ok'])
        # Несуществующий id.
        unknown = verify_numeric_claims(
            'Всего задач: 5 [matrix.tasks.missing].', facts=facts,
        )
        self.assertFalse(unknown['ok'])
        self.assertEqual(
            unknown['violations'][0]['reason'],
            'ссылка на несуществующий факт',
        )
        # Число и id есть, а значение — другое.
        wrong_value = verify_numeric_claims(
            'Всего задач: 2 [matrix.tasks.total].', facts=facts,
        )
        self.assertFalse(wrong_value['ok'])
        self.assertEqual(
            wrong_value['violations'][0]['reason'],
            'значение не совпадает с указанным фактом',
        )

    def test_fact_units_are_strict(self):
        facts = [{
            'id': 'f.unit', 'label': 'Нагрузка', 'value': 250,
            'unit': 'кВт', 'source': 'calc', 'kind': 'count',
        }]
        ok = verify_numeric_claims(
            'Нагрузка 250 кВт [f.unit].', facts=facts,
        )
        self.assertTrue(ok['ok'])
        wrong_unit = verify_numeric_claims(
            'Нагрузка 250 МВт [f.unit].', facts=facts,
        )
        self.assertFalse(wrong_unit['ok'])
        self.assertEqual(
            wrong_unit['violations'][0]['reason'],
            'единица числа не совпадает с фактом',
        )
        # Размерный факт не подтверждает число без единицы.
        no_unit = verify_numeric_claims(
            'Нагрузка 250 [f.unit].', facts=facts,
        )
        self.assertFalse(no_unit['ok'])
        # Факт без единицы не подтверждает число с единицей.
        unitless = [{
            'id': 'f.nounit', 'label': 'Нагрузка', 'value': 250,
            'unit': '', 'source': 'calc', 'kind': 'count',
        }]
        self.assertFalse(verify_numeric_claims(
            'Нагрузка 250 кВт [f.nounit].', facts=unitless,
        )['ok'])
        self.assertTrue(verify_numeric_claims(
            'Нагрузка 250 [f.nounit].', facts=unitless,
        )['ok'])

    def test_page_metadata_does_not_confirm_unit_quantity(self):
        sources = [{
            'text': 'Общая нагрузка 250 кВт.',
            'page': 350,
            'document_title': '350 кВт',
            'section_code': '350',
        }]
        page = verify_numeric_claims(
            'Нагрузка 350 кВт [1].', sources=sources,
        )
        self.assertFalse(page['ok'])
        self.assertEqual(
            page['violations'][0]['reason'],
            'число не найдено в цитируемом источнике',
        )
        ok = verify_numeric_claims(
            'Нагрузка 250 кВт [1].', sources=sources,
        )
        self.assertTrue(ok['ok'])
        self.assertEqual(ok['claims'][0]['matched'], ['source:1'])

    def test_text_kind_fact_is_not_numeric_evidence(self):
        facts = [{
            'id': 'report.issue.a', 'label': 'Основная проблема',
            'value': '99 критичных замечаний', 'unit': '',
            'kind': 'text',
        }]
        result = verify_numeric_claims(
            'Всего замечаний: 99 [report.issue.a].', facts=facts,
        )
        self.assertFalse(result['ok'])
        self.assertEqual(
            result['violations'][0]['reason'],
            'ссылка на факт без числового значения',
        )

    def test_question_echo_in_answer_is_ignored(self):
        facts = [{
            'id': 'matrix.tasks.total', 'label': 'Задач всего',
            'value': 2, 'unit': 'задач', 'kind': 'count',
        }]
        result = verify_numeric_claims(
            'ВОПРОС: Всего задач 5?\n'
            'ОТВЕТ: Задач всего: 2 [matrix.tasks.total].',
            facts=facts,
        )
        self.assertTrue(result['ok'])
        self.assertEqual(result['checked'], 1)

    def test_verify_no_numbers_is_ok(self):
        result = verify_numeric_claims('Нет информации в источниках.')
        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'no_numbers')
        self.assertEqual(result['checked'], 0)

    def test_unverified_answer_warning_lists_tokens(self):
        text = unverified_numbers_answer([{'token': '350'}, {'token': '42'}])
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, text)
        self.assertIn('350, 42', text)
        self.assertIn('не выдан как подтверждённый', text)


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class RagNumbersIntegrationTests(TestCase):
    DIM = 1024

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='rag_num_user', email='ragnum@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания Чисел')
        self.project = Project.objects.create(
            company=self.company, code='NUM-1', name='Проект чисел',
            status='active', created_by=self.user,
        )
        self.section_ar = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section_ar,
            code='NUM-1-DOC', name='Источник NUM-1',
            doc_type='report', status='draft', created_by=self.user,
        )
        self.embedding = MockEmbeddingService(dim=self.DIM)
        self.backend = MockVectorBackend()

    # ── helpers ──────────────────────────────────────────────────────────
    def _llm(self, text: str) -> MockLLMProvider:
        return MockLLMProvider(responses=[LLMResponse(
            text=text, model='mock-model', prompt_tokens=10,
            completion_tokens=5, latency_ms=1,
        )])

    def _add_task(self, status=DesignTask.Status.IN_PROGRESS):
        section_kr = Section.objects.get_or_create(
            project=self.project, code='КР',
            defaults={'name': 'Конструкции', 'order': 2},
        )[0]
        return DesignTask.objects.create(
            project=self.project,
            source_section=self.section_ar,
            target_section=section_kr,
            author=self.user,
            title='Задание S-23',
            description='Описание',
            status=status,
        )

    def _add_chunk(self, text: str, title: str = 'СП по нагрузкам'):
        internal = InternalDocument.objects.create(
            tenant_scope='company', company=self.company, project=None,
            source_document=self.document, doc_type='internal_standard',
            title=title, is_active=True, created_by=self.user,
        )
        return InternalChunk.objects.create(
            document=internal, seq=0, text=text,
            embedding=self.embedding.embed_texts([text])[0],
        )

    def _ask(self, question: str, provider) -> dict:
        return rag_answer(
            question,
            project_id=self.project.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
            llm_provider=provider,
        )

    # ── tests: matrix structured facts ───────────────────────────────────
    def test_substituted_matrix_number_is_rejected(self):
        """Модель подменила число факта (2 вместо 1) — ответ не подтверждён."""
        self._add_task()
        question = 'Сколько всего заданий в матрице?'
        raw = 'ОТВЕТ: Задач всего: 2.'
        result = self._ask(question, self._llm(raw))

        self.assertNotEqual(result['answer'], raw)
        self.assertNotIn('Задач всего: 2', result['answer'])
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertIn('2', result['answer'])
        check = result['number_check']
        self.assertFalse(check['ok'])
        self.assertEqual(check['status'], 'unverified')
        self.assertEqual(check['checked'], 1)
        self.assertEqual(check['violations'][0]['token'], '2')
        self.assertEqual(
            check['violations'][0]['reason'],
            'число не привязано к факту или источнику',
        )
        # В историю (как и раньше) идёт запрос, а не текст ответа.
        self.assertEqual(result['sources'], [])

    def test_structured_fact_number_is_accepted(self):
        """Число из поля value типизированного факта — принимается."""
        self._add_task()
        question = 'Сколько всего заданий в матрице?'
        raw = (
            'ОТВЕТ: Задач всего: 1 [matrix.tasks.total], '
            'в работе: 1 [matrix.tasks.in_progress].'
        )
        result = self._ask(question, self._llm(raw))

        self.assertEqual(result['answer'], raw)
        check = result['number_check']
        self.assertTrue(check['ok'])
        self.assertEqual(check['status'], 'verified')
        self.assertEqual(check['checked'], 2)
        self.assertIn(
            'fact:matrix.tasks.total', check['claims'][0]['matched'],
        )
        self.assertIn(
            'fact:matrix.tasks.in_progress', check['claims'][1]['matched'],
        )

    def test_substituted_number_cited_to_facts_block_is_rejected(self):
        """Ссылка [N] на блок фактов не подтверждает подменённое число."""
        self._add_task()
        question = 'Сколько всего заданий в матрице?'
        raw = 'ОТВЕТ: Задач всего: 5 [1].'
        result = self._ask(question, self._llm(raw))

        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertNotEqual(result['answer'], raw)
        check = result['number_check']
        self.assertFalse(check['ok'])
        self.assertEqual(check['violations'][0]['citations'], [1])
        self.assertEqual(
            check['violations'][0]['reason'],
            'ссылка на блок фактов без id факта',
        )

    def test_matrix_fact_swap_same_value_is_rejected(self):
        """B-1/M-4: total=5, overdue=1 — «всего» со ссылкой на overdue."""
        for _ in range(4):
            self._add_task(status=DesignTask.Status.IN_PROGRESS)
        overdue_task = self._add_task(status=DesignTask.Status.IN_PROGRESS)
        overdue_task.due_date = timezone.localdate() - timedelta(days=1)
        overdue_task.save(update_fields=['due_date'])
        raw = 'ОТВЕТ: Всего задач: 1 [matrix.tasks.overdue].'
        result = self._ask('Сколько всего заданий?', self._llm(raw))
        check = result['number_check']
        self.assertFalse(check['ok'])
        self.assertNotEqual(result['answer'], raw)
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertEqual(
            check['violations'][0]['reason'],
            'утверждение не соответствует указанному факту',
        )
        good = self._ask(
            'Сколько всего заданий?',
            self._llm(
                'ОТВЕТ: Всего задач: 5 [matrix.tasks.total], '
                'просрочено: 1 [matrix.tasks.overdue].',
            ),
        )
        self.assertTrue(good['number_check']['ok'])
        self.assertEqual(
            [claim['matched'] for claim in good['number_check']['claims']],
            [['fact:matrix.tasks.total'], ['fact:matrix.tasks.overdue']],
        )

    def test_matrix_number_without_fact_id_is_rejected(self):
        self._add_task()
        raw = 'ОТВЕТ: Задач всего: 1.'
        result = self._ask('Сколько всего заданий?', self._llm(raw))
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertFalse(result['number_check']['ok'])
        self.assertEqual(
            result['number_check']['violations'][0]['reason'],
            'число не привязано к факту или источнику',
        )

    def test_question_number_is_not_evidence(self):
        """M-2: число есть только в вопросе, в фактах другое."""
        self._add_task()
        raw = 'ОТВЕТ: Задач всего: 5.'
        result = self._ask('Всего задач 5?', self._llm(raw))
        check = result['number_check']
        self.assertFalse(check['ok'])
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertEqual(check['violations'][0]['matched'], [])

    def test_prompt_has_typed_facts_with_id_and_source(self):
        """В промпте — типизированные факты, а не свободный текст автосводки."""
        self._add_task()
        llm = self._llm('ОТВЕТ: Задач всего: 1.')
        self._ask('Сколько всего заданий?', llm)

        user_message = llm.calls[0]['messages'][-1]['content']
        self.assertIn('Матрица заданий (структурированные факты):', user_message)
        self.assertIn('"id": "matrix.tasks.total"', user_message)
        self.assertIn('"source": "tasks_matrix_for_project"', user_message)
        self.assertNotIn('Матрица заданий (автосводка)', user_message)
        self.assertNotIn('Задач всего: 1;', user_message)
        system_message = llm.calls[0]['messages'][0]['content']
        self.assertIn('[matrix.tasks.total]', system_message)
        self.assertIn('КАЖДОГО', system_message)

    # ── tests: source chunks ─────────────────────────────────────────────
    def test_number_from_source_chunk_with_unit_is_accepted(self):
        self._add_chunk(
            'Общая нагрузка электроснабжения составляет 250 кВт, '
            'освещение 50 кВт.',
        )
        question = 'Какая общая нагрузка электроснабжения?'
        raw = 'ОТВЕТ: Общая нагрузка составляет 250 кВт [1].'
        result = self._ask(question, self._llm(raw))

        self.assertEqual(result['answer'], raw)
        check = result['number_check']
        self.assertTrue(check['ok'])
        self.assertEqual(check['status'], 'verified')
        self.assertEqual(check['claims'][0]['value'], '250')
        self.assertEqual(check['claims'][0]['unit'], 'квт')
        self.assertIn('source:1', check['claims'][0]['matched'])

    def test_number_without_source_citation_is_rejected(self):
        """B-1: число из текста источника без [N] не подтверждается."""
        self._add_chunk('Общая нагрузка составляет 250 кВт.')
        raw = 'ОТВЕТ: Общая нагрузка составляет 250 кВт.'
        result = self._ask('Какая общая нагрузка?', self._llm(raw))
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertEqual(
            result['number_check']['violations'][0]['reason'],
            'число не привязано к факту или источнику',
        )

    def test_substituted_source_number_and_unit_mismatch_rejected(self):
        self._add_chunk(
            'Общая нагрузка электроснабжения составляет 250 кВт.',
        )
        question = 'Какая общая нагрузка электроснабжения?'
        swapped = 'ОТВЕТ: Общая нагрузка составляет 350 кВт [1].'
        result = self._ask(question, self._llm(swapped))
        self.assertNotEqual(result['answer'], swapped)
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertFalse(result['number_check']['ok'])
        self.assertEqual(result['number_check']['violations'][0]['token'], '350')

        wrong_unit = 'ОТВЕТ: Общая нагрузка составляет 250 МВт [1].'
        result = self._ask(question, self._llm(wrong_unit))
        self.assertNotEqual(result['answer'], wrong_unit)
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result['answer'])
        self.assertEqual(
            result['number_check']['violations'][0]['reason'],
            'единица числа не совпадает с источником',
        )

    def test_answer_without_numbers_is_not_broken(self):
        self._add_chunk('Общая нагрузка электроснабжения составляет 250 кВт.')
        question = 'Какая общая нагрузка электроснабжения?'
        raw = 'ОТВЕТ: Нет информации в предоставленных источниках.'
        result = self._ask(question, self._llm(raw))

        self.assertEqual(result['answer'], raw)
        check = result['number_check']
        self.assertTrue(check['ok'])
        self.assertEqual(check['status'], 'no_numbers')
        self.assertEqual(check['checked'], 0)

    def test_no_sources_no_facts_keeps_old_no_info_answer(self):
        result = rag_answer(
            'Вопрос без источников?',
            project_id=self.project.pk,
            embedding_service=self.embedding,
            vector_backend=self.backend,
        )
        self.assertEqual(result['answer'], RAG_NO_INFO_ANSWER)
        self.assertEqual(result['number_check']['status'], 'not_run')


@override_settings(AI_GIGACHAT_AUTH_KEY='')
class GipReportNumbersTests(TestCase):
    """S-23: резюме отчёта ГИПа тоже сверяется с типизированными фактами."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='report_num_user', email='repnum@example.com',
            password='TestPass123',
        )
        self.company = Company.objects.create(name='Компания Отчёта Чисел')
        self.project = Project.objects.create(
            company=self.company, code='REP-1', name='Проект отчёта чисел',
            status='active', created_by=self.user,
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектура', order=1,
        )
        self.document = Document.objects.create(
            project=self.project, section=self.section,
            code='REP-1-DOC', name='Лист отчёта',
            doc_type='drawing', status='draft', created_by=self.user,
        )
        Issue.objects.create(
            document=self.document, author=self.user,
            description='Замечание для сверки чисел', status='NEW',
        )

    def _report(self, text: str):
        llm = MockLLMProvider(responses=[LLMResponse(
            text=text, model='mock-model', prompt_tokens=10,
            completion_tokens=5, latency_ms=1,
        )])
        today = timezone.localdate()
        result = generate_gip_report(
            self.project, today, today, self.user, llm_provider=llm,
        )
        return result, llm

    def test_substituted_report_number_is_rejected(self):
        raw = 'Всего замечаний: 99. Просрочено: 0. В работе: 0.'
        result, llm = self._report(raw)

        self.assertNotEqual(result.summary_text, raw)
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result.summary_text)
        self.assertIn('99', result.summary_text)
        self.assertFalse(result.number_check['ok'])
        self.assertEqual(result.number_check['violations'][0]['token'], '99')
        prompt = llm.calls[0]['messages'][-1]['content']
        self.assertIn('Отчёт ГИПа: структурированные факты:', prompt)
        self.assertIn('"id": "report.total_issues"', prompt)
        self.assertNotIn('Всего замечаний: 1', prompt)

    def test_report_fact_number_is_accepted(self):
        raw = (
            'Всего замечаний: 1 [report.total_issues]. '
            'Просрочено: 0 [report.overdue_count]. '
            'Открыто: 1 [report.status.open].'
        )
        result, _llm = self._report(raw)
        self.assertEqual(result.summary_text, raw)
        self.assertTrue(result.number_check['ok'])
        self.assertEqual(result.number_check['status'], 'verified')
        self.assertIn(
            'fact:report.total_issues',
            result.number_check['claims'][0]['matched'],
        )

    def test_report_number_without_id_is_rejected(self):
        raw = 'Всего замечаний: 1. Просрочено: 0. Открыто: 1.'
        result, _llm = self._report(raw)
        self.assertNotEqual(result.summary_text, raw)
        self.assertIn(RAG_UNVERIFIED_NUMBERS_NOTICE, result.summary_text)
        self.assertFalse(result.number_check['ok'])
        self.assertEqual(
            result.number_check['violations'][0]['reason'],
            'число не привязано к факту или источнику',
        )

    def test_report_summary_without_numbers_is_not_broken(self):
        result, _llm = self._report('Краткое резюме')
        self.assertEqual(result.summary_text, 'Краткое резюме')
        self.assertEqual(result.number_check['status'], 'no_numbers')
        self.assertTrue(result.number_check['ok'])
