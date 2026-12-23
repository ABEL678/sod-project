"""Фикстуры тестов S-15/S-16: реальные файлы версии, чанки, scripted LLM.

Без сети: ``ScriptedProvider`` — fake LLMProvider, отвечающий заранее
заданными JSON-строками/словарями и записывающий реальные messages.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile

from django.conf import settings
from django.test import override_settings

from ai_checks.ports.llm import LLMResponse
from institute.domain.models import SkillGrant
from institute.domain.services import dispatcher, registry
from institute.tests import db_helpers

QUOTE = 'В проекте предусмотрена приточно-вытяжная вентиляция помещений.'
CHUNK_TEXT = f'Раздел ОВ. {QUOTE} Остальные сведения выпуска.'
ISSUE_TEXT = 'Проверьте наличие приточно-вытяжной вентиляции помещений в проекте.'
VERIFIER_POSITION_CODE = 'TEST-VER-POS'
VERIFIER_SKILL_CODE = 'TEST-VERIFY-01'
VERIFIER_SKILL_REF = f'{VERIFIER_SKILL_CODE}@v1'


class ScriptedProvider:
    """Fake LLMProvider: отдаёт запрограммированные ответы и пишет вызовы."""

    def __init__(self, responses=(), *, name='scripted', model='test-model-primary'):
        self.name = name
        self.model = model
        self.responses = list(responses)
        self.calls: list[dict] = []

    def complete(self, messages, *, model=None, json_mode=False):
        self.calls.append({'messages': messages, 'model': model, 'json_mode': json_mode})
        if not self.responses:
            raise AssertionError('ScriptedProvider: нет запрограммированного ответа')
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(messages, model)
        if isinstance(item, dict):
            text = json.dumps(item, ensure_ascii=False)
        else:
            text = str(item)
        return LLMResponse(
            text=text,
            model=model or self.model,
            prompt_tokens=120,
            completion_tokens=40,
            latency_ms=7,
        )


def docx_bytes(paragraphs) -> bytes:
    """Собрать настоящий DOCX (S-18a разберёт его детерминированно)."""
    from docx import Document

    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


class CollectorFixtureMixin:
    """Готовит реестр, документ/версию с файлом, чанк, замечание и задачу."""

    quote = QUOTE
    chunk_text = CHUNK_TEXT
    issue_text = ISSUE_TEXT

    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp(prefix='sod-collector-test-')
        self._media_override = override_settings(MEDIA_ROOT=self.media)
        self._media_override.enable()
        self.addCleanup(self._media_override.disable)
        # S-33: тестовые модели должности должны быть в реестре маршрутизации.
        from institute.tests import routing_fixtures

        self._routing_override = override_settings(
            AI_LLM_ROUTING_REGISTRY=routing_fixtures.routing_registry(),
            INSTITUTE_EVAL_CATALOG_DIR=routing_fixtures.ensure_catalog(),
        )
        self._routing_override.enable()
        self.addCleanup(self._routing_override.disable)
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        self.position = db_helpers.make_position()
        self.skill = db_helpers.make_approved_skill()
        self.grant = db_helpers.make_active_grant(self.position, self.skill)
        self.document, self.version, self.user = db_helpers.make_document_fixture()
        self._attach_version_file(docx_bytes([self.chunk_text]))
        self.section = self.document.section
        self.chunk = self._make_chunk(self.chunk_text)
        self.issue = db_helpers.make_issue(
            self.document, self.version, self.user,
            description=self.issue_text,
        )
        self.task = dispatcher.enqueue_review_task(
            position=self.position,
            skill=self.skill,
            document=self.document,
            version=self.version,
            issue=self.issue,
            enqueue=False,
        )

    # --- построение объектов -------------------------------------------------

    def _attach_version_file(self, data: bytes, filename: str = 'collector-case.docx'):
        rel = f'documents/collector-tests/{filename}'
        path = os.path.join(settings.MEDIA_ROOT, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(data)
        self.version.file = rel
        self.version.save(update_fields=['file'])
        return rel

    def _make_chunk(self, text, *, seq=1, version=None, section=None, page_from=3, page_to=4):
        from ai_checks.domain.models import ProjectDocumentChunk

        return ProjectDocumentChunk.objects.create(
            document=self.document,
            version=version or self.version,
            section=section if section is not None else self.section,
            seq=seq,
            text=text,
            page_from=page_from,
            page_to=page_to,
            embedding=[0.0] * 1024,
            embedding_space='',
        )

    def make_verifier_registry(
        self,
        *,
        position_code=VERIFIER_POSITION_CODE,
        skill_code=VERIFIER_SKILL_CODE,
        model='test-model-verify',
    ):
        """Отдельная должность + утверждённый скилл с отдельным шагом + выдача."""
        position = db_helpers.make_position(
            code=position_code,
            title='Тестовая должность верификатора (фикстура)',
            primary_model=model,
            fallback_model='',
        )
        skill = db_helpers.make_approved_skill(
            code=skill_code,
            title='Тестовый скилл верификатора (фикстура)',
            steps=[{
                'step_id': 'verify',
                'kind': 'llm',
                'prompt_ref': f'{skill_code}/verify-v1',
                'tools': [],
                'requires_citations': True,
            }],
        )
        grant = db_helpers.make_active_grant(position, skill)
        return position, skill, grant

    def revoke_collector_grant(self):
        return registry.revoke_grant(
            self.grant, by='Тестовый Руководитель (фикстура)', reason='фикстура теста',
        )


def confirmed(quote: str, **extra) -> dict:
    data = {'verdict': 'confirmed', 'quote': quote, 'reason': 'скрипт-фикстура'}
    data.update(extra)
    return data


def not_confirmed(quote: str, **extra) -> dict:
    data = {'verdict': 'not_confirmed', 'quote': quote, 'reason': 'скрипт-фикстура'}
    data.update(extra)
    return data


def insufficient(**extra) -> dict:
    data = {'verdict': 'insufficient_data', 'quote': '', 'reason': 'скрипт-фикстура'}
    data.update(extra)
    return data


__all__ = [
    'CHUNK_TEXT',
    'CollectorFixtureMixin',
    'ISSUE_TEXT',
    'QUOTE',
    'ScriptedProvider',
    'VERIFIER_POSITION_CODE',
    'VERIFIER_SKILL_CODE',
    'VERIFIER_SKILL_REF',
    'confirmed',
    'docx_bytes',
    'insufficient',
    'not_confirmed',
]
