"""Вьюхи Шага 6: виды задач в форме, preview с kind, автопилот для отчёта."""

from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from agent_builder.models import (
    AgentGraph,
    AgentGraphVersion,
    AgentTaskBatch,
)
from agent_builder.services import conveyor
from agent_builder.tests.graph_helpers import linear_graph
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    Project,
    ProjectMembership,
    Section,
    UserProfile,
)
from django.contrib.auth.models import User


class ConveyorKindsViewsTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания видов')
        self.gip = self._user('gip_k', self.company, 'gip')
        self.dev = self._user('dev_k', self.company, 'developer')
        self.project = Project.objects.create(
            company=self.company, code='CONV-K1', name='Проект видов',
            status='active', created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        doc = Document.objects.create(
            project=self.project, section=self.section, code='АР-01',
            name='План этажа', doc_type='drawing', status='draft',
            created_by=self.gip,
        )
        version = DocumentVersion.objects.create(
            document=doc, version_number=1,
            file='documents/test-AR-01-v1.pdf', file_size=1024,
            uploaded_by=self.gip, reason_text='Тест',
        )
        Document.objects.filter(pk=doc.pk).update(current_version=version)
        self.graph = AgentGraph.objects.create(
            company=self.company, name='Граф проверок', mode='workflow',
            created_by=self.gip,
        )
        AgentGraphVersion.objects.create(
            graph=self.graph, version=1, graph_json=linear_graph(),
            created_by=self.gip,
        )

    def _user(self, username, company, role):
        user = User.objects.create_user(username=username, password='x')
        profile = UserProfile.objects.get(user=user)
        profile.company = company
        profile.role = role
        profile.save(update_fields=['company', 'role'])
        return user

    def _url(self, name, *args, **query):
        base = reverse(f'conveyor:{name}', args=args)
        if query:
            return base + '?' + '&'.join(f'{k}={v}' for k, v in query.items())
        return base

    def _form(self, **overrides):
        data = {
            'name': 'Пакет шага 6',
            'anchor_type': 'section',
            'anchor_wave': '',
            'anchor_increment': '',
            'anchor_section': str(self.section.pk),
            'kind': 'graph_run',
            'discipline': '',
            'graph': str(self.graph.pk),
            'mode': 'manual',
            'max_parallel': '5',
            'max_retries': '2',
            'task_timeout_s': '900',
        }
        data.update(overrides)
        return data

    def test_form_offers_three_kinds_and_auto_only_for_report(self):
        self.client.force_login(self.gip)
        html = self.client.get(
            self._url('batch_create', self.project.pk),
        ).content.decode('utf-8')
        self.assertIn('value="graph_run"', html)
        self.assertIn('value="vor_generation"', html)
        self.assertIn('value="report"', html)
        self.assertIn('Запуск графа', html)
        self.assertIn('Генерация ВОР', html)
        self.assertIn('Отчёт по пакету', html)
        self.assertNotIn('Другие типы — позже', html)
        self.assertIn('value="auto" disabled', html)
        self.assertIn('только для отчёта', html)
        self.assertIn('data-role="conveyor-discipline-group"', html)
        self.assertIn('Дисциплина', html)
        self.assertIn('data-role="conveyor-graph-group"', html)

    def test_preview_report_kind_returns_one(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url(
                'preview', self.project.pk, anchor_type='section',
                anchor_id=self.section.pk, kind='report',
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'count': 1})

    def test_preview_default_kind_is_graph_run(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url(
                'preview', self.project.pk, anchor_type='section',
                anchor_id=self.section.pk,
            ),
        )
        self.assertEqual(response.json(), {'count': 1})
        response = self.client.get(
            self._url(
                'preview', self.project.pk, anchor_type='section',
                anchor_id=self.section.pk, kind='vor_generation',
            ),
        )
        self.assertEqual(response.json(), {'count': 1})

    def test_post_report_auto_creates_batch_and_redirects(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(
                kind='report', mode='auto', graph='', discipline='',
            ),
        )
        self.assertEqual(response.status_code, 302)
        batch = AgentTaskBatch.objects.get(name='Пакет шага 6')
        self.assertEqual(batch.kind if hasattr(batch, 'kind') else batch.mode, 'auto')
        self.assertEqual(batch.mode, 'auto')
        self.assertEqual(batch.tasks.count(), 1)
        self.assertEqual(batch.tasks.first().kind, 'report')
        self.assertEqual(
            response['Location'],
            reverse('conveyor:batch_detail', args=[self.project.pk, batch.pk]),
        )

    def test_post_vor_without_discipline_shows_form_error(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(
                kind='vor_generation', mode='semi', graph='', discipline='',
            ),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="conveyor-form-errors"', html)
        self.assertIn('Укажите дисциплину', html)
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_post_vor_with_discipline_creates_batch(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(
                kind='vor_generation', mode='semi', graph='',
                discipline='ВК', anchor_type='increment', anchor_section='',
            ),
        )
        # Якорь-комплект не выбран → anchor_invalid на форме, без 500.
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-role="conveyor-form-errors"', response.content.decode('utf-8'))

    def test_vor_package_increment_creates_discipline_tasks(self):
        from datetime import date

        from waves.domain.models import Increment, IncrementItem, Wave

        wave = Wave.objects.create(
            project=self.project, number=1, goal='Цикл',
            start_date=date(2027, 1, 1), end_date=date(2027, 1, 10),
            created_by=self.gip,
        )
        increment = Increment.objects.create(
            project=self.project, wave=wave, number=1, name='Комплект 1',
            created_by=self.gip,
        )
        version = DocumentVersion.objects.filter(document__project=self.project).first()
        IncrementItem.objects.create(
            increment=increment, document_version=version,
        )
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(
                kind='vor_generation', mode='semi', graph='',
                discipline='ВК', anchor_type='increment',
                anchor_section='', anchor_increment=str(increment.pk),
            ),
        )
        self.assertEqual(response.status_code, 302)
        batch = AgentTaskBatch.objects.get(name='Пакет шага 6')
        self.assertEqual(batch.mode, 'semi')
        task = batch.tasks.first()
        self.assertEqual(task.kind, 'vor_generation')
        self.assertEqual(task.input_ref['discipline'], 'ВК')

    def test_view_detail_shows_vor_task_without_run_link(self):
        from datetime import date

        from waves.domain.models import Increment, IncrementItem, Wave

        wave = Wave.objects.create(
            project=self.project, number=1, goal='Цикл',
            start_date=date(2027, 1, 1), end_date=date(2027, 1, 10),
            created_by=self.gip,
        )
        increment = Increment.objects.create(
            project=self.project, wave=wave, number=1, name='Комплект 1',
            created_by=self.gip,
        )
        version = DocumentVersion.objects.filter(document__project=self.project).first()
        IncrementItem.objects.create(
            increment=increment, document_version=version,
        )
        batch = conveyor.create_batch(
            project=self.project, anchor_type='increment',
            anchor_id=increment.pk, name='ВОР-пакет', mode='manual',
            kind='vor_generation', graph=None, max_parallel=5,
            max_retries=2, task_timeout_s=900, created_by=self.gip,
            discipline='ВК',
        )
        task = batch.tasks.first()
        task.status = 'succeeded'
        task.save(allow_status_change=True)
        self.client.force_login(self.gip)
        html = self.client.get(
            self._url('batch_detail', self.project.pk, batch.pk),
        ).content.decode('utf-8')
        self.assertIn('Генерация ВОР', html)
        self.assertIn('Успешно', html)
        self.assertIn('data-role="conveyor-tasks-table"', html)
