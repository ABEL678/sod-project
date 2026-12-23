"""S-34: доменный сервис ведомости сверки — содержание четырёх частей.

Проверяется: все четыре части присутствуют и заполнены реальными данными
(исходные данные, применённый инструмент, результат, список непроверенного);
машинные статусы confirmed/not_confirmed/insufficient_data; человеческие
решения и история; несколько находок/задач и области документ/проект;
пустые состояния и причины непроверенного; недостающие данные — честно
«нет данных»/«не указано»; доступ (чужая компания/нет компании); сырой
LLM-текст и секреты в ведомость не попадают; ведомость ничего не пишет.
"""

from __future__ import annotations

import json

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.test import override_settings
from django.utils import timezone

from institute.domain.coordinator_models import SkillRun, SkillRunStep
from institute.domain.models import Finding, ReviewTask
from institute.domain.services import (
    build_review_report,
    create_review_task,
    save_finding,
)
from institute.domain.services.report import (
    NO_ISSUE,
    NO_TASKS,
    RESULTS_EMPTY,
    RUNS_EMPTY,
    STEPS_EMPTY,
    UNCHECKED_EMPTY,
    ReportFormatError,
    export_report,
)
from institute.domain.services.report.common import NO_DATA
from institute.tests import builders, db_helpers, ui_fixtures
from institute.tests.report_fixtures import (
    RUN_CORRELATION,
    RUN_MODEL,
    RUN_PROVIDER,
    ReportDataTestCase,
)
from issues.models import Issue
from storage.domain.models import Document


@override_settings(AI_CHECKS_ENABLED=True)
class ReportContentTests(ReportDataTestCase):
    def test_all_four_parts_present_and_filled_with_real_data(self):
        checker = self.user('checker')
        self.close_task()
        self.make_run()
        self.decide(checker, 'accepted', 'Подтверждено человеком.')

        report = build_review_report(self.task.pk, checker)

        self.assertEqual(report.scope, 'task')
        self.assertEqual(report.scope_id, self.task.pk)
        self.assertIn(self.document.code, report.scope_title)
        self.assertIn(self.document.name, report.scope_title)
        self.assertEqual(report.generated_by, checker.username)
        self.assertEqual(report.form_version, '1.0')

        data = report.to_dict()
        section = data['tasks'][0]
        for part in ('source', 'tool', 'result', 'unchecked'):
            self.assertIn(part, section)

        # Часть 1. Исходные данные.
        source = section['source']
        self.assertIn(self.project.code, source['project'])
        self.assertIn(self.project.name, source['project'])
        self.assertIn(self.document.code, source['document'])
        self.assertIn(self.document.name, source['document'])
        self.assertIn('№1', source['version'])
        self.assertIn(self.issue.description, source['issue'])
        self.assertIn(self.author.username, source['issue_author'])
        self.assertNotEqual(source['issue_date'], NO_DATA)
        self.assertIn('попыток: 1 из 3', source['conditions'])
        self.assertIn('лимит стоимости: 100.00', source['conditions'])
        self.assertIn('лимит времени: 3600 с', source['conditions'])
        self.assertEqual(
            [label for label, _value in report.tasks[0].source_rows][:3],
            ['Задача сверки', 'Проект', 'Документ'],
        )

        # Часть 2. Применённый инструмент.
        tool = section['tool']
        self.assertIn('TEST-POS-01', tool['position'])
        self.assertIn('Тестовая должность', tool['position'])
        self.assertIn('TEST-DEPT', tool['position'])
        self.assertIn('TEST-SKILL-01 v1', tool['skill'])
        self.assertIn('Тестовый скилл', tool['skill'])
        self.assertIn('test-model-primary', tool['model_route'])
        self.assertIn('test-model-fallback', tool['model_route'])
        self.assertIn('mcp-norms.search', tool['tools'])
        self.assertEqual(tool['policy_abstention'], 'не задана')
        self.assertEqual(tool['policy_citation'], 'не задана')
        self.assertIn('лимит стоимости: 100.00', tool['limits'])
        self.assertIn(RUN_CORRELATION, tool['correlation'])
        self.assertIn(RUN_CORRELATION, tool['runs'])
        self.assertEqual(tool['model_actual'], RUN_MODEL)
        self.assertEqual(tool['provider'], RUN_PROVIDER)
        self.assertIn('длительность:', tool['time'])
        self.assertIn('завершена', tool['time'])
        self.assertEqual(
            [step['step_id'] for step in section['skill_steps']],
            ['s1', 's2'],
        )
        self.assertEqual(len(section['run_steps']), 2)
        llm_step = [
            step for step in section['run_steps'] if step['step_id'] == 's2'
        ][0]
        self.assertEqual(llm_step['model'], RUN_MODEL)
        self.assertEqual(llm_step['provider'], RUN_PROVIDER)
        self.assertEqual(llm_step['status_label'], 'Готово')
        self.assertEqual(llm_step['latency_ms'], 456)
        self.assertEqual(llm_step['prompt_tokens'], 120)
        self.assertEqual(llm_step['completion_tokens'], 40)
        self.assertEqual(llm_step['cost_est'], '0.0123')
        self.assertEqual(
            [label for label, _value in report.tasks[0].tool_rows][:2],
            ['Должность', 'Скилл (версия)'],
        )

        # Часть 3. Результат.
        result = section['result']
        self.assertEqual(len(result), 1)
        view = result[0]
        self.assertEqual(view['finding_id'], self.finding.pk)
        self.assertEqual(view['candidate_status'], 'confirmed')
        self.assertEqual(view['candidate_label'], 'Подтверждено')
        self.assertEqual(view['quote'], builders.QUOTE)
        self.assertEqual(view['norm_document'], builders.NORM_DOCUMENT)
        self.assertEqual(view['norm_clause'], builders.NORM_CLAUSE)
        self.assertEqual(view['norm_revision'], builders.NORM_REVISION)
        self.assertEqual(view['page_number'], 12)
        self.assertEqual(view['ocr_display'], '0.97')
        self.assertEqual(
            view['fragment_hash'], builders.make_citation().fragment_hash,
        )
        self.assertEqual(view['collector']['position'], 'TEST-POS-01 — Тестовая должность (фикстура)')
        self.assertEqual(view['verifier']['model'], 'test-model-verify')
        latest = view['latest_decision']
        self.assertIsNotNone(latest)
        self.assertEqual(latest['decision'], 'accepted')
        self.assertEqual(latest['decision_label'], 'Принято')
        self.assertEqual(latest['comment'], 'Подтверждено человеком.')
        self.assertEqual(latest['author'], checker.username)
        self.assertEqual(latest['author_role'], 'checker')
        self.assertNotEqual(latest['decided_at'], NO_DATA)
        self.assertEqual(len(view['decisions']), 1)
        self.assertIn('Принято', view['decision_history'])
        self.assertIn('Подтверждено человеком.', view['decision_history'])

        # Часть 4. Непроверенного нет — пустое состояние честное.
        self.assertEqual(section['unchecked'], [])
        self.assertEqual(report.all_unchecked, ())

        # Сводка.
        self.assertEqual(report.summary['tasks'], 1)
        self.assertEqual(report.summary['findings'], 1)
        self.assertEqual(report.summary['confirmed'], 1)
        self.assertEqual(report.summary['accepted'], 1)
        self.assertEqual(report.summary['unchecked'], 0)

    def test_three_machine_statuses_and_insufficient_reason(self):
        checker = self.user('checker')
        not_confirmed = save_finding(
            task=self.task,
            draft=builders.make_draft(
                collector_status='not_confirmed', verifier_status='not_confirmed',
            ),
        )
        insufficient = save_finding(
            task=self.task,
            draft=builders.make_draft(
                collector_status='insufficient_data',
                verifier_status='insufficient_data',
                citation=builders.make_citation(
                    quote='', norm_document='', norm_clause='', norm_revision='',
                    page_number=None, section='', fragment_hash='',
                    ocr_confidence=None,
                ),
                abstention_reason='no_relevant_fragment',
            ),
        )
        self.close_task()

        report = build_review_report(self.task.pk, checker)
        views = {item['finding_id']: item for item in report.tasks[0].result}
        self.assertEqual(len(views), 3)
        self.assertEqual(views[self.finding.pk]['candidate_status'], 'confirmed')
        self.assertEqual(views[not_confirmed.pk]['candidate_status'], 'not_confirmed')
        self.assertEqual(
            views[not_confirmed.pk]['candidate_label'], 'Не подтверждено',
        )
        self.assertEqual(
            views[insufficient.pk]['candidate_status'], 'insufficient_data',
        )
        self.assertEqual(
            views[insufficient.pk]['candidate_label'], 'Недостаточно данных',
        )
        self.assertEqual(report.summary['confirmed'], 1)
        self.assertEqual(report.summary['not_confirmed'], 1)
        self.assertEqual(report.summary['insufficient_data'], 1)
        self.assertEqual(report.summary['findings'], 3)

        unchecked = report.all_unchecked
        self.assertEqual([item.kind for item in unchecked], ['insufficient_data'])
        item = unchecked[0]
        self.assertEqual(item.task_id, self.task.pk)
        self.assertEqual(item.subject, f'Находка #{insufficient.pk}')
        self.assertIn('Недостаточно данных', item.reason)
        self.assertIn('no_relevant_fragment', item.reason)
        self.assertEqual(
            item.missing_fields,
            ('цитата', 'документ НТД', 'пункт НТД', 'редакция НТД',
             'страница/раздел', 'хэш фрагмента', 'уверенность OCR'),
        )
        for field_name in ('цитата', 'документ НТД', 'хэш фрагмента'):
            self.assertIn(field_name, item.reason)
        self.assertEqual(item.kind_label, 'Недостаточно данных')

    def test_human_decisions_history_and_latest_decision(self):
        checker = self.user('checker', name='report-history-checker')
        checker.first_name = 'Иван'
        checker.last_name = 'Проверяющий'
        checker.save(update_fields=['first_name', 'last_name'])
        self.close_task()
        self.decide(checker, 'accepted', 'Согласен с находкой.')
        self.decide(checker, 'rejected', 'Нужна перепроверка цитаты.')

        report = build_review_report(self.task.pk, checker)
        view = report.tasks[0].result[0]
        latest = view['latest_decision']
        self.assertEqual(latest['decision'], 'rejected')
        self.assertEqual(latest['decision_label'], 'Отклонено')
        self.assertEqual(latest['comment'], 'Нужна перепроверка цитаты.')
        self.assertEqual(latest['author'], 'Иван Проверяющий')
        self.assertEqual(
            [item['decision'] for item in view['decisions']],
            ['accepted', 'rejected'],
        )
        history = view['decision_history']
        self.assertIn('Принято', history)
        self.assertIn('Отклонено', history)
        self.assertLess(history.index('Принято'), history.index('Отклонено'))
        self.assertIn('Согласен с находкой.', history)
        self.assertIn('Нужна перепроверка цитаты.', history)
        self.assertIn('Иван Проверяющий', history)
        self.assertIn('checker', history)

        kinds = [item.kind for item in report.all_unchecked]
        self.assertEqual(kinds, ['human_rejected'])
        self.assertIn('Нужна перепроверка цитаты.', report.all_unchecked[0].reason)
        self.assertEqual(report.summary['decisions_total'], 2)
        self.assertEqual(report.summary['accepted'], 1)
        self.assertEqual(report.summary['rejected'], 1)
        self.assertEqual(report.summary['findings_with_decision'], 1)

        self.decide(checker, 'needs_rework', 'Вернуть на доработку.')
        report2 = build_review_report(self.task.pk, checker)
        view2 = report2.tasks[0].result[0]
        self.assertEqual(view2['latest_decision']['decision'], 'needs_rework')
        self.assertEqual(len(view2['decisions']), 3)
        self.assertEqual(
            [item.kind for item in report2.all_unchecked], ['human_rework'],
        )
        self.assertEqual(report2.summary['needs_rework'], 1)
        self.assertEqual(report2.summary['decisions_total'], 3)

    def test_document_and_project_scope_cover_several_tasks_and_uncovered_issues(self):
        checker = self.user('checker')
        self.close_task()

        issue2 = db_helpers.make_issue(
            self.document, self.version, self.author,
            description='Второе замечание (фикстура).',
        )
        task2 = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position,
            skill=self.skill, issue=issue2,
        )
        save_finding(
            task=task2,
            draft=builders.make_draft(
                collector_status='not_confirmed', verifier_status='not_confirmed',
            ),
        )
        ReviewTask.objects.filter(pk=task2.pk).update(status='done')

        doc2, ver2 = ui_fixtures.make_other_document(
            self.project, self.section, self.author, code='zz-doc-second',
        )
        author2 = self.author
        issue3 = db_helpers.make_issue(
            doc2, ver2, author2, description='Замечание второго документа.',
        )
        task3 = create_review_task(
            position=self.position, document=doc2, version=ver2,
            skill=self.skill, issue=issue3,
            tools=('mcp-norms.search',),
        )
        save_finding(task=task3, draft=builders.make_draft())
        ReviewTask.objects.filter(pk=task3.pk).update(status='done')

        loose_issue = db_helpers.make_issue(
            self.document, self.version, self.author,
            description='Замечание без задачи сверки.',
        )

        doc_report = build_review_report(
            user=checker, scope='document', document_id=self.document.pk,
        )
        self.assertEqual(doc_report.scope, 'document')
        self.assertEqual(doc_report.scope_id, self.document.pk)
        self.assertIn(self.document.code, doc_report.scope_title)
        self.assertEqual(
            [section.task_id for section in doc_report.tasks],
            [self.task.pk, task2.pk],
        )
        self.assertEqual(doc_report.summary['tasks'], 2)
        self.assertEqual(doc_report.summary['findings'], 2)
        self.assertEqual(
            doc_report.tasks[1].result[0]['candidate_status'], 'not_confirmed',
        )
        self.assertEqual(
            [item.kind for item in doc_report.uncovered], ['unprocessed_issue'],
        )
        uncovered = doc_report.uncovered[0]
        self.assertIsNone(uncovered.task_id)
        self.assertIn(f'Замечание #{loose_issue.pk}', uncovered.subject)
        self.assertIn(self.document.code, uncovered.subject)
        self.assertIn('не охвачено сверкой', uncovered.reason)
        self.assertEqual(uncovered.missing_fields, ('задача сверки',))
        self.assertEqual(doc_report.tasks[0].unchecked, ())
        self.assertEqual(doc_report.tasks[1].unchecked, ())

        project_report = build_review_report(
            user=checker, scope='project', project_id=self.project.pk,
        )
        self.assertEqual(project_report.scope, 'project')
        self.assertEqual(project_report.scope_id, self.project.pk)
        self.assertIn(self.project.code, project_report.scope_title)
        self.assertEqual(
            [section.task_id for section in project_report.tasks],
            [self.task.pk, task2.pk, task3.pk],
        )
        self.assertIn(doc2.code, [section.source['document'] for section in project_report.tasks][2])
        self.assertEqual(project_report.summary['tasks'], 3)
        self.assertEqual(project_report.summary['findings'], 3)
        self.assertEqual(
            [item.kind for item in project_report.uncovered], ['unprocessed_issue'],
        )
        self.assertEqual(project_report.all_unchecked, project_report.uncovered)

    def test_empty_results_and_task_states_are_explicit(self):
        checker = self.user('checker')
        issue2 = db_helpers.make_issue(
            self.document, self.version, self.author,
            description='Замечание для пустых задач.',
        )
        queued = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position,
            skill=self.skill, issue=issue2,
        )
        report = build_review_report(queued.pk, checker)
        self.assertEqual(report.tasks[0].result, ())
        self.assertIn('Находок нет — результат сверки не сформирован', RESULTS_EMPTY)
        self.assertEqual(
            [item.kind for item in report.all_unchecked], ['task_not_completed'],
        )
        self.assertIn('не завершена', report.all_unchecked[0].reason)
        self.assertIn('«В очереди»', report.all_unchecked[0].reason)

        done_empty = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position,
            skill=self.skill, issue=issue2, status='done',
        )
        report_done = build_review_report(done_empty.pk, checker)
        self.assertEqual(report_done.tasks[0].result, ())
        self.assertEqual(
            [item.kind for item in report_done.tasks[0].unchecked],
            ['no_findings'],
        )
        self.assertIn('не обработано', report_done.all_unchecked[0].reason)

        failed = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position,
            skill=self.skill, issue=issue2,
        )
        ReviewTask.objects.filter(pk=failed.pk).update(
            status='failed', failure_reason='execution_error',
            manual_review_required=True,
        )
        report_failed = build_review_report(failed.pk, checker)
        kinds = [item.kind for item in report_failed.all_unchecked]
        self.assertIn('task_error', kinds)
        self.assertIn('manual_review', kinds)
        reasons = ' | '.join(item.reason for item in report_failed.all_unchecked)
        self.assertIn('Ошибка исполнения', reasons)
        self.assertIn('Требуется проверка человеком', reasons)

        canceled = ui_fixtures.make_raw_task(
            self.document, self.version, position=self.position,
            skill=self.skill, issue=issue2, status='canceled',
        )
        report_canceled = build_review_report(canceled.pk, checker)
        self.assertEqual(
            [item.kind for item in report_canceled.all_unchecked], ['task_error'],
        )
        self.assertIn('отменена', report_canceled.all_unchecked[0].reason)

    def test_missing_data_is_explicit_and_not_invented(self):
        checker = self.user('checker')
        bare_task = ui_fixtures.make_raw_task(
            self.document, self.version, position=None, skill=None,
            issue=None, status='done',
        )
        report = build_review_report(bare_task.pk, checker)
        source = report.tasks[0].source
        tool = report.tasks[0].tool
        self.assertEqual(source['issue'], NO_ISSUE)
        for key in ('issue_author', 'issue_date', 'issue_due', 'issue_answer'):
            self.assertEqual(source[key], NO_DATA, key)
        for key in (
            'position', 'skill', 'model_route', 'tools', 'policy_abstention',
            'policy_citation', 'correlation', 'model_actual', 'provider',
        ):
            self.assertEqual(tool[key], NO_DATA, key)
        self.assertEqual(report.tasks[0].skill_steps, ())
        self.assertEqual(report.tasks[0].run_steps, ())
        kinds = [item.kind for item in report.tasks[0].unchecked]
        self.assertIn('no_findings', kinds)
        self.assertIn('missing_fields', kinds)
        missing = [
            item for item in report.tasks[0].unchecked
            if item.kind == 'missing_fields'
        ]
        self.assertEqual(len(missing), 1)
        self.assertIn('замечание-источник', missing[0].missing_fields)
        self.assertIn('Не указано замечание-источник', missing[0].reason)

        # Находка без уверенности OCR (цифровой текстовый слой) — честное
        # «нет данных» и позиция «недостающие поля», без подстановки числа.
        no_ocr = save_finding(
            task=self.task,
            draft=builders.make_draft(
                citation=builders.make_citation(ocr_confidence=None),
            ),
        )
        self.assertIsNone(no_ocr.ocr_confidence)
        self.close_task()
        report2 = build_review_report(self.task.pk, checker)
        views = {item['finding_id']: item for item in report2.tasks[0].result}
        view = views[no_ocr.pk]
        self.assertIsNone(view['ocr_confidence'])
        self.assertEqual(view['ocr_display'], NO_DATA)
        gap = [
            item for item in report2.tasks[0].unchecked
            if item.kind == 'missing_fields'
        ]
        self.assertEqual(len(gap), 1)
        self.assertEqual(gap[0].missing_fields, ('уверенность OCR',))
        self.assertIn('уверенность OCR', gap[0].reason)
        self.assertEqual(views[self.finding.pk]['ocr_display'], '0.97')

    def test_access_foreign_company_and_user_without_company(self):
        checker = self.user('checker')
        foreign = self.user('checker', company=self.foreign_company())
        with self.assertRaises(Http404):
            build_review_report(self.task.pk, foreign)
        with self.assertRaises(Http404):
            build_review_report(
                user=foreign, scope='document', document_id=self.document.pk,
            )
        with self.assertRaises(Http404):
            build_review_report(
                user=foreign, scope='project', project_id=self.project.pk,
            )

        nobody = ui_fixtures.make_user('report-no-company', None, None)
        with self.assertRaises(PermissionDenied):
            build_review_report(self.task.pk, nobody)
        with self.assertRaises(PermissionDenied):
            build_review_report(self.task.pk, None)

        root = ui_fixtures.make_superuser('report-root')
        self.assertEqual(build_review_report(self.task.pk, root).scope_id, self.task.pk)
        self.assertIn(
            self.document.code,
            build_review_report(
                user=root, scope='document', document_id=self.document.pk,
            ).scope_title,
        )
        self.assertIn(
            self.project.code,
            build_review_report(
                user=root, scope='project', project_id=self.project.pk,
            ).scope_title,
        )
        self.assertEqual(
            build_review_report(self.task.pk, checker).tasks[0].task_id,
            self.task.pk,
        )

    def test_raw_llm_text_and_secrets_do_not_leak(self):
        checker = self.user('checker')
        secret_raw = 'RAW-LLM-OUTPUT-SECRET-9f8a7b'
        secret_token = 'sk-live-secret-token-should-not-leak'
        ReviewTask.objects.filter(pk=self.task.pk).update(
            status='failed', failure_reason='execution_error',
            manual_review_required=True,
            last_error=f'{secret_raw} {secret_token}',
        )
        run = self.make_run()
        SkillRun.objects.filter(pk=run.pk).update(
            last_error=secret_token, manual_review_required=True,
            failure_reason='provider_error', status='failed',
        )
        SkillRunStep.objects.filter(run=run).update(
            error=f'{secret_raw} {secret_token}',
        )

        report = build_review_report(self.task.pk, checker)
        blob = json.dumps(report.to_dict(), ensure_ascii=False, default=str)
        self.assertNotIn(secret_raw, blob)
        self.assertNotIn(secret_token, blob)
        self.assertNotIn('last_error', blob)
        self.assertNotIn('error_message', blob)
        reasons = ' | '.join(item.reason for item in report.all_unchecked)
        self.assertIn('Ошибка исполнения', reasons)
        self.assertIn('Требуется проверка человеком', reasons)
        self.assertIn('Ошибка исполнения', report.tasks[0].source['conditions'])
        self.assertNotIn(secret_raw, reasons)

    def test_report_is_read_only(self):
        checker = self.user('checker')
        self.close_task()
        self.decide(checker, 'accepted', 'Ок.')
        before = {
            'issue': list(Issue.objects.filter(pk=self.issue.pk).values()),
            'document': list(Document.objects.filter(pk=self.document.pk).values()),
            'finding': list(Finding.objects.filter(pk=self.finding.pk).values()),
            'decisions': self.finding.human_decisions.count(),
        }
        build_review_report(self.task.pk, checker)
        after = {
            'issue': list(Issue.objects.filter(pk=self.issue.pk).values()),
            'document': list(Document.objects.filter(pk=self.document.pk).values()),
            'finding': list(Finding.objects.filter(pk=self.finding.pk).values()),
            'decisions': self.finding.human_decisions.count(),
        }
        self.assertEqual(before, after)
        self.assertEqual(Issue.objects.get(pk=self.issue.pk).status, 'NEW')
        generated_at = build_review_report(self.task.pk, checker).generated_at
        self.assertTrue(timezone.is_aware(generated_at))

    def test_scope_and_format_validation(self):
        checker = self.user('checker')
        with self.assertRaises(ValueError):
            build_review_report(self.task.pk, checker, 'bogus')
        with self.assertRaises(ValueError):
            build_review_report(None, checker, 'task')
        with self.assertRaises(ValueError):
            build_review_report(user=checker, scope='document')
        with self.assertRaises(ValueError):
            build_review_report(user=checker, scope='project')
        with self.assertRaises(ValueError):
            build_review_report(
                self.task.pk, checker, 'document', document_id=self.document.pk,
            )
        report = build_review_report(self.task.pk, checker)
        with self.assertRaises(ReportFormatError):
            export_report(report, 'txt')
        with self.assertRaises(ReportFormatError):
            export_report(report, '')

    def test_document_and_project_without_tasks_show_empty_states(self):
        checker = self.user('checker')
        doc2, _ver2 = ui_fixtures.make_other_document(
            self.project, self.section, self.author, code='zz-empty-doc',
        )
        doc_report = build_review_report(
            user=checker, scope='document', document_id=doc2.pk,
        )
        self.assertEqual(doc_report.tasks, ())
        self.assertEqual(doc_report.summary['tasks'], 0)
        self.assertEqual(doc_report.summary['findings'], 0)
        self.assertEqual(doc_report.summary['unchecked'], 0)
        self.assertIn(NO_TASKS, NO_TASKS)
        self.assertTrue(doc_report.scope_title.startswith('Документ '))

        project2 = self.project.__class__.objects.create(
            company=self.company, code='P-EMPTY-REPORT',
            name='Пустой проект ведомости (фикстура)',
            status='active', created_by=self.author,
        )
        proj_report = build_review_report(
            user=checker, scope='project', project_id=project2.pk,
        )
        self.assertEqual(proj_report.tasks, ())
        self.assertEqual(proj_report.uncovered, ())
        self.assertEqual(proj_report.summary['tasks'], 0)
        # Пустые константы — явные фразы (не пустая строка).
        for phrase in (RESULTS_EMPTY, RUNS_EMPTY, STEPS_EMPTY, UNCHECKED_EMPTY, NO_TASKS):
            self.assertTrue(phrase and phrase.strip())
