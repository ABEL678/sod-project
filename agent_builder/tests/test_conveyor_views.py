"""Тесты вкладки «Конвейер» и страниц пакетов (шаг 2.2, change agent-task-conveyor).

Проверяют: не-управляющий не видит вкладку и получает отказ на прямые URL;
GET списка/формы/страницы пакета — 200; POST создания → redirect и пакет
создан; POST запуска пакета и задачи → redirect + статус ``running``;
preview → ``{"count": N}``; чужой проект/пакет → 404; отображение вкладки
управляющему (ГИП) на странице проекта.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from agent_builder.models import (
    AgentGraph,
    AgentGraphVersion,
    AgentTaskBatch,
    AgentTaskEvent,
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
from waves.domain.models import Increment, IncrementItem, Wave


class ConveyorViewsTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Компания конвейера')
        self.other_company = Company.objects.create(name='Чужая компания')
        self.gip = self._user('gip_v', self.company, 'gip')
        self.dev = self._user('dev_v', self.company, 'developer')
        self.other_admin = self._user('admin_v', self.other_company, 'admin')
        self.project = Project.objects.create(
            company=self.company, code='CONV-V1', name='Проект конвейера',
            status='active', created_by=self.gip,
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.gip,
            defaults={'role_in_project': 'gip'},
        )
        ProjectMembership.objects.update_or_create(
            project=self.project, user=self.dev,
            defaults={'role_in_project': 'developer'},
        )
        self.other_project = Project.objects.create(
            company=self.other_company, code='CONV-O1', name='Чужой проект',
            status='active', created_by=self.other_admin,
        )
        ProjectMembership.objects.update_or_create(
            project=self.other_project, user=self.other_admin,
            defaults={'role_in_project': 'gip'},
        )
        self.other_section = Section.objects.create(
            project=self.other_project, code='КР', name='Конструкции', order=1,
        )
        self.other_doc = Document.objects.create(
            project=self.other_project, section=self.other_section,
            code='КР-01', name='Чужой документ', doc_type='drawing',
            status='draft', created_by=self.other_admin,
        )
        other_version = DocumentVersion.objects.create(
            document=self.other_doc, version_number=1,
            file='documents/test-KR-01-v1.pdf', file_size=1024,
            uploaded_by=self.other_admin, reason_text='Тест',
        )
        Document.objects.filter(pk=self.other_doc.pk).update(
            current_version=other_version,
        )
        self.other_graph = self._graph(self.other_company, 'Чужой граф')
        self.section = Section.objects.create(
            project=self.project, code='АР', name='Архитектурные решения',
            order=1,
        )
        self.doc = Document.objects.create(
            project=self.project, section=self.section, code='АР-01',
            name='План этажа', doc_type='drawing', status='draft',
            created_by=self.gip,
        )
        self.version = DocumentVersion.objects.create(
            document=self.doc, version_number=1,
            file='documents/test-AR-01-v1.pdf', file_size=1024,
            uploaded_by=self.gip, reason_text='Тест',
        )
        Document.objects.filter(pk=self.doc.pk).update(current_version=self.version)
        self.graph = self._graph(self.company, 'Граф проверок')
        self.delay_patch = patch('agent_builder.tasks.execute_run.delay')
        self.delay = self.delay_patch.start()
        self.addCleanup(self.delay_patch.stop)
        enqueue_patch = patch('agent_builder.services.runs._enqueue_execute')
        self.enqueue = enqueue_patch.start()
        self.addCleanup(enqueue_patch.stop)

    def _user(self, username, company, role):
        from django.contrib.auth.models import User

        user = User.objects.create_user(username=username, password='x')
        profile = UserProfile.objects.get(user=user)
        profile.company = company
        profile.role = role
        profile.save(update_fields=['company', 'role'])
        return user

    def _graph(self, company, name):
        graph = AgentGraph.objects.create(
            company=company, name=name, mode='workflow', created_by=self.gip,
        )
        AgentGraphVersion.objects.create(
            graph=graph, version=1, graph_json=linear_graph(),
            created_by=self.gip,
        )
        return graph

    def _batch(self, project=None, **kwargs):
        project = project or self.project
        defaults = {
            'project': project,
            'anchor_type': 'section',
            'anchor_id': self.section.pk,
            'name': 'Пакет проверок',
            'mode': 'manual',
            'kind': 'graph_run',
            'graph': self.graph,
            'max_parallel': 5,
            'max_retries': 2,
            'task_timeout_s': 900,
            'created_by': self.gip,
        }
        defaults.update(kwargs)
        return conveyor.create_batch(**defaults)

    def _url(self, name, *args, **query):
        base = reverse(f'conveyor:{name}', args=args)
        if query:
            return base + '?' + '&'.join(f'{k}={v}' for k, v in query.items())
        return base


class ConveyorAccessTests(ConveyorViewsTestBase):
    def test_urls(self):
        self.assertEqual(self._url('panel', 1), '/projects/1/conveyor/')
        self.assertEqual(self._url('preview', 1), '/projects/1/conveyor/preview/')
        self.assertEqual(self._url('batch_create', 1), '/projects/1/conveyor/new/')
        self.assertEqual(self._url('batch_detail', 1, 2), '/projects/1/conveyor/2/')
        self.assertEqual(
            self._url('batch_start', 1, 2), '/projects/1/conveyor/2/start/',
        )
        self.assertEqual(
            self._url('task_start', 1, 2, 3),
            '/projects/1/conveyor/2/tasks/3/start/',
        )

    def test_manager_sees_tab_on_project_page(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk])
            + '?tab=conveyor',
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="conveyor-tab"', html)
        self.assertIn('?tab=conveyor', html)
        self.assertIn('agent_builder/conveyor/_tab.html', [
            t.name for t in response.templates if t.name
        ])

    def test_non_manager_does_not_see_tab(self):
        self.client.force_login(self.dev)
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk]),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertNotIn('conveyorTab', html)
        self.assertNotIn('conveyor-tab', html)
        self.assertNotIn('data-role="conveyor-tab"', html)
        self.assertNotIn('agent_builder/conveyor/_tab.html', [
            t.name for t in response.templates if t.name
        ])
        # Прямой URL вкладки мягко откатывается на «Документы».
        response = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk])
            + '?tab=conveyor',
        )
        self.assertEqual(response.status_code, 200)
        names = [t.name for t in response.templates if t.name]
        self.assertNotIn('agent_builder/conveyor/_tab.html', names)

    def test_non_manager_direct_urls_forbidden(self):
        batch = self._batch()
        task = batch.tasks.order_by('pk').first()
        self.client.force_login(self.dev)
        urls = [
            self._url('panel', self.project.pk),
            self._url('preview', self.project.pk, anchor_type='section',
                      anchor_id=self.section.pk),
            self._url('batch_create', self.project.pk),
            self._url('batch_detail', self.project.pk, batch.pk),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(
            self.client.post(
                self._url('batch_start', self.project.pk, batch.pk),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                self._url('task_start', self.project.pk, batch.pk, task.pk),
            ).status_code,
            403,
        )

    def test_foreign_project_404(self):
        self.client.force_login(self.gip)
        self.assertEqual(
            self.client.get(self._url('panel', self.other_project.pk)).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(self._url('batch_create', self.other_project.pk)).status_code,
            404,
        )

    def test_foreign_batch_404(self):
        other_batch = self._batch(
            project=self.other_project, anchor_type='section',
            anchor_id=self.other_section.pk, graph=self.other_graph,
            created_by=self.other_admin,
        )
        self.client.force_login(self.gip)
        self.assertEqual(
            self.client.get(
                self._url('batch_detail', self.project.pk, other_batch.pk),
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                self._url('batch_start', self.project.pk, other_batch.pk),
            ).status_code,
            404,
        )


class ConveyorPanelAndDetailTests(ConveyorViewsTestBase):
    def test_panel_200_lists_batches(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        response = self.client.get(self._url('panel', self.project.pk))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Пакет проверок', html)
        self.assertIn(f'/projects/{self.project.pk}/conveyor/{batch.pk}/', html)
        self.assertEqual(batch.tasks.count(), 1)
        self.assertIn('0/1', html)
        self.assertIn('Создать пакет', html)

    def test_form_get_200(self):
        self.client.force_login(self.gip)
        response = self.client.get(self._url('batch_create', self.project.pk))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="conveyor-batch-form"', html)
        self.assertIn('conveyor_batch_form.js', html)
        self.assertIn('Граф проверок', html)
        self.assertIn('АР — Архитектурные решения', html)

    def test_detail_200_with_tasks(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url('batch_detail', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Пакет проверок', html)
        self.assertIn('Проверка: План этажа', html)
        self.assertIn('Запустить пакет', html)
        self.assertNotIn('Стоп-кран', html)
        self.assertNotIn('Пауза', html)

    def test_detail_404_for_missing_batch(self):
        self.client.force_login(self.gip)
        self.assertEqual(
            self.client.get(
                self._url('batch_detail', self.project.pk, 999999),
            ).status_code,
            404,
        )


class ConveyorCreatePostTests(ConveyorViewsTestBase):
    def _form(self, **overrides):
        data = {
            'name': 'Новый пакет',
            'anchor_type': 'section',
            'anchor_wave': '',
            'anchor_increment': '',
            'anchor_section': str(self.section.pk),
            'kind': 'graph_run',
            'graph': str(self.graph.pk),
            'mode': 'manual',
            'max_parallel': '5',
            'max_retries': '2',
            'task_timeout_s': '900',
        }
        data.update(overrides)
        return data

    def test_post_creates_batch_and_redirects(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk), data=self._form(),
        )
        batch = AgentTaskBatch.objects.get(name='Новый пакет')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'],
            reverse('conveyor:batch_detail', args=[self.project.pk, batch.pk]),
        )
        self.assertEqual(batch.status, 'draft')
        self.assertEqual(batch.section, self.section)
        self.assertEqual(batch.tasks.count(), 1)
        self.assertEqual(batch.tasks.first().input_ref, {
            'document_version_id': self.version.pk,
            'document_id': self.doc.pk,
        })
        self.assertTrue(
            AgentTaskEvent.objects.filter(batch=batch, kind='created').exists(),
        )

    def test_post_validation_error_shown_on_form_without_500(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(mode='auto'),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('data-role="conveyor-form-errors"', html)
        self.assertIn('автопилот', html.lower())
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_post_missing_name_shows_error(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(name=''),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Укажите название пакета', html)
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_post_empty_section_shows_error(self):
        self.doc.delete()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk), data=self._form(),
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode('utf-8')
        self.assertIn('Состав якоря пуст', html)
        self.assertEqual(AgentTaskBatch.objects.count(), 0)

    def test_post_by_increment_via_form(self):
        wave = Wave.objects.create(
            project=self.project, number=1, goal='Цикл',
            start_date=date(2027, 1, 1), end_date=date(2027, 1, 10),
            created_by=self.gip,
        )
        increment = Increment.objects.create(
            project=self.project, wave=wave, number=1, name='Комплект',
            created_by=self.gip,
        )
        IncrementItem.objects.create(
            increment=increment, document_version=self.version,
        )
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._form(
                anchor_type='increment', anchor_section='',
                anchor_increment=str(increment.pk),
            ),
        )
        self.assertEqual(response.status_code, 302)
        batch = AgentTaskBatch.objects.get(name='Новый пакет')
        self.assertEqual(batch.increment, increment)
        self.assertEqual(batch.tasks.count(), 1)


class ConveyorPreviewTests(ConveyorViewsTestBase):
    def test_preview_returns_count_json(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url(
                'preview', self.project.pk,
                anchor_type='section', anchor_id=self.section.pk,
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'count': 1})

    def test_preview_invalid_anchor_400_json(self):
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url(
                'preview', self.project.pk,
                anchor_type='section', anchor_id=999999,
            ),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['count'], 0)
        self.assertEqual(response.json()['error'], 'anchor_invalid')


class ConveyorStartTests(ConveyorViewsTestBase):
    def test_post_batch_start_running_and_redirect(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_start', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'],
            reverse('conveyor:batch_detail', args=[self.project.pk, batch.pk]),
        )
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'running')

    def test_post_batch_start_twice_shows_flash_no_500(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        self.client.post(self._url('batch_start', self.project.pk, batch.pk))
        response = self.client.post(
            self._url('batch_start', self.project.pk, batch.pk), follow=True,
        )
        self.assertEqual(response.status_code, 200)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'running')

    def test_post_task_start_running(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.order_by('pk').first()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('task_start', self.project.pk, batch.pk, task.pk),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'],
            reverse('conveyor:batch_detail', args=[self.project.pk, batch.pk]),
        )
        task.refresh_from_db()
        self.assertEqual(task.status, 'running')
        self.assertEqual(task.attempts, 1)
        self.assertIsNotNone(task.agent_run_id)

    def test_task_start_button_only_in_running_manual(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        detail_url = self._url('batch_detail', self.project.pk, batch.pk)
        html = self.client.get(detail_url).content.decode('utf-8')
        self.assertNotIn('data-role="conveyor-start-task"', html)
        self.assertIn('data-role="conveyor-start-batch"', html)
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        html = self.client.get(detail_url).content.decode('utf-8')
        self.assertIn('data-role="conveyor-start-task"', html)
        self.assertNotIn('data-role="conveyor-start-batch"', html)

    def test_detail_syncs_run_status_before_render(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        run = task.agent_run
        run.status = 'succeeded'
        run.save(update_fields=['status'])
        self.client.force_login(self.gip)
        response = self.client.get(
            self._url('batch_detail', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 200)
        task.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(task.status, 'succeeded')
        self.assertEqual(batch.status, 'completed')
        html = response.content.decode('utf-8')
        self.assertIn('Завершён', html)


class ConveyorSemiAndBadgeTests(ConveyorViewsTestBase):
    def _semi_form(self, **overrides):
        data = {
            'name': 'Полуавтомат-пакет',
            'anchor_type': 'section',
            'anchor_section': str(self.section.pk),
            'kind': 'graph_run',
            'graph': str(self.graph.pk),
            'mode': 'semi',
            'max_parallel': '5',
            'max_retries': '2',
            'task_timeout_s': '900',
        }
        data.update(overrides)
        return data

    def test_post_create_semi_batch_passes(self):
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_create', self.project.pk),
            data=self._semi_form(),
        )
        batch = AgentTaskBatch.objects.get(name='Полуавтомат-пакет')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(batch.mode, 'semi')
        self.assertEqual(
            response['Location'],
            reverse('conveyor:batch_detail', args=[self.project.pk, batch.pk]),
        )

    def test_form_has_semi_option_and_disabled_auto(self):
        self.client.force_login(self.gip)
        html = self.client.get(
            self._url('batch_create', self.project.pk),
        ).content.decode('utf-8')
        self.assertIn('value="semi"', html)
        self.assertIn('Полуавтомат', html)
        self.assertIn('value="auto" disabled', html)
        self.assertIn('Автопилот (позже)', html)

    def test_semi_batch_detail_shows_note_and_skipped_error_code(self):
        batch = self._batch(mode='semi')
        conveyor.start_batch(batch, self.gip)
        conveyor.dispatch_batch(batch)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'completed')
        self.assertTrue(all(
            t.status == 'skipped' and t.error_code == 'verification_required'
            for t in batch.tasks.all()
        ))
        self.client.force_login(self.gip)
        html = self.client.get(
            self._url('batch_detail', self.project.pk, batch.pk),
        ).content.decode('utf-8')
        self.assertIn('data-role="conveyor-dispatcher-note"', html)
        self.assertIn('задачи запускает диспетчер автоматически', html)
        self.assertIn('data-role="conveyor-task-error-code"', html)
        self.assertIn('verification_required', html)
        self.assertIn('Пропущена', html)
        self.assertNotIn('data-role="conveyor-start-batch"', html)

    def test_tab_badge_shown_when_awaiting_human(self):
        batch = self._batch()
        task = batch.tasks.order_by('pk').first()
        task.status = 'awaiting_human'
        task.save(allow_status_change=True)
        self.client.force_login(self.gip)
        html = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk])
            + '?tab=conveyor',
        ).content.decode('utf-8')
        self.assertIn('data-role="conveyor-awaiting-badge"', html)
        self.assertIn('data-role="conveyor-awaiting-badge">1<', html)
        self.assertIn('ждёт человека: 1', html)

    def test_non_manager_does_not_see_badge(self):
        batch = self._batch()
        task = batch.tasks.order_by('pk').first()
        task.status = 'awaiting_human'
        task.save(allow_status_change=True)
        self.client.force_login(self.dev)
        html = self.client.get(
            reverse('storage:project_detail', args=[self.project.pk]),
        ).content.decode('utf-8')
        self.assertNotIn('data-role="conveyor-awaiting-badge"', html)

    def test_detail_shows_hitl_link_for_awaiting_human(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        task = batch.tasks.order_by('pk').first()
        conveyor.start_task(task, self.gip)
        task.refresh_from_db()
        run = task.agent_run
        run.status = 'paused_human'
        run.save(update_fields=['status'])
        self.client.force_login(self.gip)
        html = self.client.get(
            self._url('batch_detail', self.project.pk, batch.pk),
        ).content.decode('utf-8')
        task.refresh_from_db()
        self.assertEqual(task.status, 'awaiting_human')
        self.assertIn('Ждёт человека', html)
        self.assertIn('data-role="conveyor-hitl-link"', html)
        self.assertIn('решить в конструкторе', html)
        self.assertIn(f'/agent-builder/runs/{run.pk}/', html)


class ConveyorStep4ViewsTests(ConveyorViewsTestBase):
    """Стоп-кран, пауза/резюм, отчёт: views шага 4.1–4.2."""

    def _detail_url(self, batch):
        return reverse('conveyor:batch_detail', args=[self.project.pk, batch.pk])

    def test_step4_urls(self):
        self.assertEqual(
            self._url('batch_stop', 7, 3), '/projects/7/conveyor/3/stop/',
        )
        self.assertEqual(
            self._url('batch_pause', 7, 3), '/projects/7/conveyor/3/pause/',
        )
        self.assertEqual(
            self._url('batch_resume', 7, 3), '/projects/7/conveyor/3/resume/',
        )
        self.assertEqual(
            self._url('batch_report', 7, 3), '/projects/7/conveyor/3/report/',
        )

    def test_post_stop_running_batch_redirects_and_cancels(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_stop', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], self._detail_url(batch))
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'cancelled')

    def test_post_pause_and_resume_redirect_and_change_status(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_pause', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], self._detail_url(batch))
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'paused')
        response = self.client.post(
            self._url('batch_resume', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 302)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'running')

    def test_post_pause_on_draft_flashes_and_redirects_without_500(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_pause', self.project.pk, batch.pk), follow=True,
        )
        self.assertEqual(response.status_code, 200)
        batch.refresh_from_db()
        self.assertEqual(batch.status, 'draft')

    def test_post_report_builds_report_for_running_batch(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_report', self.project.pk, batch.pk),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], self._detail_url(batch))
        batch.refresh_from_db()
        self.assertIsNotNone(batch.report)
        self.assertEqual(batch.report['total_tasks'], 1)
        event = AgentTaskEvent.objects.filter(
            batch=batch, task=None, kind='report_built',
        ).latest('pk')
        self.assertEqual(event.actor_id, self.gip.pk)

    def test_post_report_on_draft_flashes_error(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        response = self.client.post(
            self._url('batch_report', self.project.pk, batch.pk), follow=True,
        )
        self.assertEqual(response.status_code, 200)
        batch.refresh_from_db()
        self.assertIsNone(batch.report)
        html = response.content.decode('utf-8')
        self.assertIn('Отчёт доступен только для запущенного пакета.', html)

    def test_non_manager_post_actions_forbidden(self):
        batch = self._batch()
        self.client.force_login(self.dev)
        for name in ('batch_stop', 'batch_pause', 'batch_resume', 'batch_report'):
            response = self.client.post(
                self._url(name, self.project.pk, batch.pk),
            )
            self.assertEqual(response.status_code, 403, name)

    def test_foreign_batch_post_actions_return_404(self):
        foreign = self._batch(
            project=self.other_project, anchor_id=self.other_section.pk,
            graph=self.other_graph, created_by=self.other_admin,
        )
        self.client.force_login(self.gip)
        for name in ('batch_stop', 'batch_pause', 'batch_resume', 'batch_report'):
            response = self.client.post(
                self._url(name, self.project.pk, foreign.pk),
            )
            self.assertEqual(response.status_code, 404, name)

    def test_buttons_by_status(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertIn('data-role="conveyor-cancel-batch"', html)
        self.assertNotIn('data-role="conveyor-build-report"', html)
        self.assertNotIn('data-role="conveyor-stop-batch"', html)
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertIn('data-role="conveyor-pause-batch"', html)
        self.assertIn('data-role="conveyor-stop-batch"', html)
        self.assertIn('data-role="conveyor-build-report"', html)
        self.assertNotIn('data-role="conveyor-cancel-batch"', html)
        self.assertIn('Остановить пакет? Незавершённые запуски будут отменены', html)
        conveyor.pause_batch(batch, self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertIn('data-role="conveyor-resume-batch"', html)
        self.assertIn('data-role="conveyor-stop-batch"', html)
        self.assertNotIn('data-role="conveyor-pause-batch"', html)

    def test_detail_shows_report_block_after_build(self):
        batch = self._batch()
        conveyor.start_batch(batch, self.gip)
        batch.refresh_from_db()
        conveyor.store_batch_report(batch, user=self.gip)
        self.client.force_login(self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertIn('data-role="conveyor-report"', html)
        self.assertIn('Отчёт диспетчера', html)
        self.assertIn('сформирован ', html)
        self.assertIn('неизвестно', html)
        self.assertIn('непроверено независимым проходом: 1', html)
        self.assertIn('Нет ошибок.', html)
        self.assertIn('data-role="conveyor-build-report"', html)

    def test_detail_without_report_has_no_report_block(self):
        batch = self._batch()
        self.client.force_login(self.gip)
        html = self.client.get(self._detail_url(batch)).content.decode('utf-8')
        self.assertNotIn('data-role="conveyor-report"', html)


# Шаг 5: тесты живого холста и «Повтора сеанса» вынесены в отдельный модуль
# (лимит 800 строк на файл); импорт подключает их к прогону
# agent_builder.tests.test_conveyor_views.
from agent_builder.tests.test_conveyor_live import (  # noqa: E402, F401
    ConveyorStep5ViewsTests,
)
