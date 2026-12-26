"""Волна 3 institute-agent-skills: резолв контекста запуска, запуск и форма.

Сервис: проект → стадия → активные разделы → дисциплины → навыки должности
(матрица v2 ∩ активные аттестованные выдачи), отказ без навыков с диагностикой,
привязка графа к должности, идемпотентность запуска, права на проект.
UI: ``/institute/agents/<code>/run/`` — форма, POST-запуск, CSRF, ошибки;
карточка должности показывает кнопку запуска при привязанном графе.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from agent_builder.models import AgentGraph, AgentRun
from agent_builder.tests.graph_helpers import valid_settings
from agent_builder.tests.runtime_helpers import graph_workflow_llm
from institute.domain.models import Position, Skill, SkillGrant, SkillStep
from institute.domain.services import agent_position_runs as service
from institute.domain.services.agent_position_runs import PositionRunError
from institute.tests.ui_fixtures import make_superuser, make_user
from storage.domain.models import Company, Project, Section


def _approved_skill(code, title='Навык (фикстура)', description='Текст промпта навыка.'):
    skill = Skill.objects.create(
        code=code, version=1, title=title, status='draft',
        owner='Тестовый владелец (фикстура)', description=description,
    )
    SkillStep.objects.create(
        skill=skill, step_id='s1', order=0, kind='llm',
        prompt_ref=f'{code}/s1-v1', description='Шаг навыка (фикстура).',
    )
    skill.status = 'approved'
    skill.eval_ref = 'eval-position-runs-fixture.v1'
    skill.save()
    return skill


def _grant(position, skill):
    return SkillGrant.objects.create(
        position=position, skill=skill, status='active',
        granted_by='Тестовый руководитель (фикстура)', attested_at=timezone.now(),
        attested_by='Тестовый аттестатор (фикстура)',
        attestation_ref='attestation://position-runs-fixture/v1',
        eval_ref='eval-position-runs-fixture.v1',
    )


def _position(code, title='Должность (фикстура)', **overrides):
    fields = dict(
        code=code, title=title, department='Отдел (фикстура)',
        primary_model='GigaChat-4-708B-A41', fallback_model='GigaChat-2-Max',
        tools=[], task_cost_limit=Decimal('150.00'),
        task_time_limit_seconds=1800, parallel_tasks=3,
    )
    fields.update(overrides)
    return Position.objects.create(**fields)


class PositionRunBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Компания запуска (фикстура)')
        cls.other_company = Company.objects.create(name='Чужая компания запуска')
        cls.user = make_user('run-user', cls.company, 'viewer')
        cls.other_user = make_user('run-other', cls.other_company, 'viewer')
        cls.admin = make_user('run-admin', cls.company, 'admin')
        cls.root = make_superuser('run-root')
        cls.project_rd = Project.objects.create(
            company=cls.company, code='PRD-1', name='Проект РД (фикстура)',
            status='active', created_by=cls.user, stage='RD',
        )
        for code, name in (('АР', 'Архитектурные решения'), ('КР', 'Конструктивные решения')):
            Section.objects.create(
                project=cls.project_rd, code=code, name=name,
                order=1, folder_template='',
            )
        cls.project_pp_tx = Project.objects.create(
            company=cls.company, code='PPTX-1', name='Проект ПП с ТХ (фикстура)',
            status='active', created_by=cls.user, stage='PP',
        )
        Section.objects.create(
            project=cls.project_pp_tx, code='ТХ', name='Технологические решения',
            order=1, folder_template='',
        )
        cls.position = _position('architect', 'Главный архитектор')
        cls.skill = _approved_skill('АР-RD-development')
        _grant(cls.position, cls.skill)
        cls.graph = AgentGraph.objects.create(
            company=cls.company, name='Агент архитектора (фикстура)',
            mode='workflow', created_by=cls.user, project=cls.project_rd,
            position=cls.position,
        )
        from agent_builder.models import AgentGraphVersion

        AgentGraphVersion.objects.create(
            graph=cls.graph, version=1,
            graph_json=graph_workflow_llm(
                prompt='Поручение: {{ query }}', settings=valid_settings(),
            ),
            created_by=cls.user,
        )


class PositionContextResolveTests(PositionRunBase):
    def test_rd_project_resolves_skills_by_sections_stage_and_grants(self):
        context = service.resolve_position_run_context(self.position, self.project_rd)
        self.assertEqual(context['stage'], 'RD')
        self.assertEqual(context['section_codes'], ['АР', 'КР'])
        self.assertEqual(context['disciplines'], ['АР', 'КР'])
        self.assertEqual([item['code'] for item in context['skills']], ['АР-RD-development'])
        entry = context['skills'][0]
        self.assertEqual(entry['prompt_refs'], ['АР-RD-development/s1-v1'])
        self.assertEqual(entry['description'], 'Текст промпта навыка.')
        self.assertEqual(entry['grant_id'], self.grant_id(entry))
        block = service.build_prompt_block(context)
        self.assertIn('АР-RD-development', block)
        self.assertIn('Текст промпта навыка.', block)

    def grant_id(self, entry):
        return SkillGrant.objects.get(position=self.position, skill__code=entry['code']).pk

    def test_pp_project_without_matching_section_refuses_with_diagnostic(self):
        _grant(self.position, _approved_skill('АР-PP-development', 'Разработка — АР (ПП)'))
        with self.assertRaises(PositionRunError) as caught:
            service.resolve_position_run_context(self.position, self.project_pp_tx)
        self.assertEqual(caught.exception.code, 'no_available_skills')
        text = str(caught.exception)
        self.assertIn('нет ни одного доступного навыка', text)
        self.assertIn('АР-PP-development', text)
        self.assertIn('ТХ', text)

    def test_tx_pp_skill_only_for_project_with_tx_section(self):
        technologist = _position('technologist', 'Главный технолог')
        _grant(technologist, _approved_skill('ТХ-PP-development', 'Разработка — ТХ (ПП)'))
        context = service.resolve_position_run_context(technologist, self.project_pp_tx)
        self.assertEqual([item['code'] for item in context['skills']], ['ТХ-PP-development'])
        with self.assertRaises(PositionRunError) as caught:
            service.resolve_position_run_context(technologist, self.project_rd)
        self.assertEqual(caught.exception.code, 'no_available_skills')

    def test_pending_grant_does_not_open_skill(self):
        position = _position('drafter', 'Инженер-чертёжник')
        SkillGrant.objects.create(
            position=position, skill=_approved_skill('АР-RD-drawing', 'Чертёж — АР (РД)'),
            status='pending', granted_by='Тестовый руководитель (фикстура)',
        )
        with self.assertRaises(PositionRunError) as caught:
            service.resolve_position_run_context(position, self.project_rd)
        self.assertEqual(caught.exception.code, 'no_available_skills')

    def test_section_section_code_narrows_context(self):
        # Сужение до КР: дисциплина АР не входит → навык архитектора недоступен.
        with self.assertRaises(PositionRunError) as caught:
            service.resolve_position_run_context(
                self.position, self.project_rd, section_code='КР',
            )
        self.assertEqual(caught.exception.code, 'no_available_skills')
        # Сужение до собственного раздела АР — навык резолвится.
        context = service.resolve_position_run_context(
            self.position, self.project_rd, section_code='АР',
        )
        self.assertEqual(context['section_codes'], ['АР'])
        self.assertEqual([item['code'] for item in context['skills']], ['АР-RD-development'])

    def test_stage_missing_refused(self):
        self.project_rd.stage = ''
        self.project_rd.save(update_fields=['stage'])
        with self.assertRaises(PositionRunError) as caught:
            service.resolve_position_run_context(self.position, self.project_rd)
        self.assertEqual(caught.exception.code, 'stage_invalid')


class PositionLaunchServiceTests(PositionRunBase):
    def test_launch_creates_run_with_bound_graph_and_input(self):
        with patch('agent_builder.services.runs._enqueue_execute') as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                run = service.launch_position_run(
                    'architect', self.project_rd.pk, user=self.user,
                    input={'query': 'Проверь АР'}, idempotency_key='key-1',
                )
        self.assertEqual(run.status, AgentRun.Status.QUEUED)
        self.assertEqual(run.graph_version.graph_id, self.graph.pk)
        self.assertEqual(run.project_id, self.project_rd.pk)
        self.assertEqual(run.company_id, self.company.pk)
        self.assertEqual(run.input, {'query': 'Проверь АР'})
        self.assertEqual(run.created_by_id, self.user.pk)
        self.assertEqual(run.idempotency_key, 'key-1')
        enqueue.assert_called_once_with(run.pk)

    def test_idempotent_launch_returns_same_run(self):
        with patch('agent_builder.services.runs._enqueue_execute'):
            first = service.launch_position_run(
                'architect', self.project_rd.pk, user=self.user,
                input={'query': 'раз'}, idempotency_key='same-key',
            )
            second = service.launch_position_run(
                'architect', self.project_rd.pk, user=self.user,
                input={'query': 'два'}, idempotency_key='same-key',
            )
            third = service.launch_position_run(
                'architect', self.project_rd.pk, user=self.user,
                input={'query': 'три'}, idempotency_key='other-key',
            )
        self.assertEqual(first.pk, second.pk)
        self.assertNotEqual(first.pk, third.pk)
        self.assertEqual(AgentRun.objects.filter(company=self.company).count(), 2)
        self.assertEqual(first.input, {'query': 'раз'})

    def test_launch_without_skills_refused_no_run_created(self):
        SkillGrant.objects.filter(position=self.position).delete()
        with patch('agent_builder.services.runs._enqueue_execute'):
            with self.assertRaises(PositionRunError) as caught:
                service.launch_position_run(
                    'architect', self.project_rd.pk, user=self.user, input={'query': 'x'},
                )
        self.assertEqual(caught.exception.code, 'no_available_skills')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_launch_without_bound_graph_refused(self):
        position = _position('calculator', 'Инженер-расчётчик')
        _grant(position, _approved_skill('АР-RD-calculation', 'Расчёт — АР (РД)'))
        with self.assertRaises(PositionRunError) as caught:
            service.launch_position_run(
                'calculator', self.project_rd.pk, user=self.user, input={'query': 'x'},
            )
        self.assertEqual(caught.exception.code, 'graph_not_bound')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_launch_unregistered_position_refused(self):
        with self.assertRaises(PositionRunError) as caught:
            service.launch_position_run(
                'reviewer', self.project_rd.pk, user=self.user, input={'query': 'x'},
            )
        self.assertEqual(caught.exception.code, 'position_not_registered')
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_launch_foreign_project_forbidden(self):
        with self.assertRaises(PositionRunError) as caught:
            service.launch_position_run(
                'architect', self.project_rd.pk, user=self.other_user, input={'query': 'x'},
            )
        self.assertEqual(caught.exception.code, 'project_forbidden')
        self.assertEqual(caught.exception.http_status, 403)
        self.assertEqual(AgentRun.objects.count(), 0)


@override_settings(AI_CHECKS_ENABLED=True)
class PositionLaunchUiTests(PositionRunBase):
    def url(self, code='architect'):
        return reverse('institute:agent_launch', args=[code])

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_viewer_gets_form(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-role="agent-run-form"', html)
        self.assertIn('name="project"', html)
        self.assertIn('name="section_code"', html)
        self.assertIn('name="query"', html)
        self.assertIn('name="idempotency_key"', html)
        self.assertIn('PRD-1', html)
        self.assertIn('id_project', html)

    def test_detail_card_shows_launch_button_for_bound_graph(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('institute:agent_detail', args=['architect']))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('data-role="agent-detail-launch"', html)
        self.assertIn(self.url(), html)

    def test_detail_card_without_graph_shows_hint(self):
        AgentGraph.objects.filter(pk=self.graph.pk).update(position=None)
        self.client.force_login(self.user)
        response = self.client.get(reverse('institute:agent_detail', args=['architect']))
        html = response.content.decode()
        self.assertIn('data-role="agent-detail-no-graph"', html)
        self.assertNotIn('data-role="agent-detail-launch"', html)

    def test_post_launches_run_and_redirects(self):
        self.client.force_login(self.user)
        with patch('agent_builder.services.runs._enqueue_execute'):
            response = self.client.post(self.url(), {
                'project': str(self.project_rd.pk), 'section_code': '',
                'query': 'Сформируй предложение по разделу АР',
                'idempotency_key': 'ui-key-1',
            })
        self.assertEqual(response.status_code, 302)
        run = AgentRun.objects.get()
        self.assertEqual(response['Location'], f'/agent-builder/runs/{run.pk}/')
        self.assertEqual(run.input, {'query': 'Сформируй предложение по разделу АР'})
        self.assertEqual(run.graph_version.graph_id, self.graph.pk)
        self.assertEqual(run.idempotency_key, 'ui-key-1')

    def test_post_twice_same_form_key_is_idempotent(self):
        self.client.force_login(self.user)
        payload = {
            'project': str(self.project_rd.pk), 'section_code': '',
            'query': 'раз', 'idempotency_key': 'ui-same',
        }
        with patch('agent_builder.services.runs._enqueue_execute'):
            first = self.client.post(self.url(), payload)
            second = self.client.post(self.url(), payload)
        self.assertEqual(first.status_code, 302)
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(AgentRun.objects.count(), 1)

    def test_post_without_skills_shows_diagnostic_400(self):
        SkillGrant.objects.filter(position=self.position).delete()
        self.client.force_login(self.user)
        with patch('agent_builder.services.runs._enqueue_execute'):
            response = self.client.post(self.url(), {
                'project': str(self.project_rd.pk), 'section_code': '', 'query': 'x',
            })
        self.assertEqual(response.status_code, 400)
        html = response.content.decode()
        self.assertIn('data-role="agent-run-error"', html)
        self.assertIn('data-error-code="no_available_skills"', html)
        self.assertIn('нет ни одного доступного навыка', html)
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_post_without_bound_graph_shows_error(self):
        AgentGraph.objects.filter(pk=self.graph.pk).update(position=None)
        self.client.force_login(self.user)
        response = self.client.post(self.url(), {
            'project': str(self.project_rd.pk), 'section_code': '', 'query': 'x',
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn('data-error-code="graph_not_bound"', response.content.decode())
        self.assertEqual(AgentRun.objects.count(), 0)

    def test_post_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        response = client.post(self.url(), {
            'project': str(self.project_rd.pk), 'query': 'x',
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(AgentRun.objects.count(), 0)
