"""Фикстуры тестов панели находок S-17/S-19/S-20 (не тестовый модуль).

База: одна компания, проект, раздел, документ с версией, замечание, задача
сверки и подтверждённая находка (через сервисы института, не в обход).
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase

from institute.domain.services import create_review_task, save_finding
from institute.tests import builders, db_helpers
from storage.domain.models import (
    Company,
    Document,
    DocumentVersion,
    ProjectMembership,
    UserProfile,
)

TASK_TOOLS = ('mcp-norms.search',)


def make_user(username, company, role, *, password='test-only'):
    """Пользователь с профилем (роль) в компании; role=None — без профиля."""
    user_model = get_user_model()
    user = user_model.objects.create_user(username, password=password)
    # storage.domain.signals создаёт UserProfile новому пользователю
    # (role='viewer', company=None) — поэтому не create(), а update_or_create.
    if role is not None:
        UserProfile.objects.update_or_create(
            user=user, defaults={'company': company, 'role': role},
        )
    return user


def make_superuser(username):
    user_model = get_user_model()
    return user_model.objects.create_superuser(
        username, f'{username}@example.test', 'test-only',
    )


def add_member(project, user, role_in_project):
    return ProjectMembership.objects.create(
        project=project, user=user, role_in_project=role_in_project,
    )


def make_other_document(project, section, author, code='W1-DOC-OTHER'):
    """Второй документ в том же проекте (для фильтров/IDOR)."""
    document = Document.objects.create(
        project=project, section=section, code=code,
        name='Второй тестовый документ (фикстура)', doc_type='report',
        created_by=author,
    )
    version = DocumentVersion.objects.create(
        document=document, version_number=1,
        file='documents/institute-test/fixture-2.pdf', file_size=1,
        file_hash='', comment='', uploaded_by=author,
    )
    return document, version


def make_raw_task(document, version, position=None, skill=None, issue=None,
                  status='queued'):
    """Задача сверки напрямую ORM (для фильтров/пагинации/IDOR-сценариев)."""
    from institute.domain.models import ReviewTask

    return ReviewTask.objects.create(
        position=position, document=document, version=version,
        skill=skill, issue=issue, status=status,
    )


class InstituteDataTestCase(TestCase):
    """Общая база данных для UI/RBAC/S-20 тестов панели находок."""

    @classmethod
    def setUpTestData(cls):
        cls.position = db_helpers.make_position()
        cls.skill = db_helpers.make_approved_skill()
        db_helpers.make_active_grant(cls.position, cls.skill)
        # Верификатор — отдельные должность/скилл/выдача (И2: независимость).
        verifier_skill = db_helpers.make_approved_skill(
            code='TEST-SKILL-VERIFY',
            title='Тестовый верификатор (фикстура)',
            steps=[{
                'step_id': 'v1', 'kind': 'llm',
                'prompt_ref': 'TEST-SKILL-VERIFY/v1',
            }],
        )
        verifier_position = db_helpers.make_position(
            code='TEST-POS-VERIFY', primary_model='test-model-verify',
            tools=['mcp-sod.read', 'mcp-norms.search'],
        )
        db_helpers.make_active_grant(verifier_position, verifier_skill)
        cls.document, cls.version, cls.author = db_helpers.make_document_fixture()
        cls.company = cls.document.project.company
        cls.project = cls.document.project
        cls.section = cls.document.section
        cls.issue = db_helpers.make_issue(
            cls.document, cls.version, cls.author,
            page_number=7, x_ratio=0.25, y_ratio=0.5,
            x1_ratio=0.2, y1_ratio=0.45, x2_ratio=0.4, y2_ratio=0.55,
        )
        cls.task = create_review_task(
            position=cls.position, document=cls.document,
            version=cls.version, skill=cls.skill, issue=cls.issue,
            tools=TASK_TOOLS,
        )
        cls.finding = save_finding(
            task=cls.task, draft=builders.make_draft(),
        )

    @classmethod
    def user(cls, role, name=None, company=None, membership=None):
        """Создать пользователя нужной роли; membership — роль в проекте."""
        name = name or f's17-{role}-{cls._user_seq()}'
        user = make_user(name, company or cls.company, role)
        if membership:
            add_member(cls.project, user, membership)
        return user

    @classmethod
    def _user_seq(cls):
        cls._user_counter = getattr(cls, '_user_counter', 0) + 1
        return cls._user_counter

    def foreign_company(self):
        return Company.objects.create(name='Чужая тестовая компания (фикстура)')
