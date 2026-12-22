"""Модельные барьеры института: защита И2–И4 от ORM-обхода (S-12/S-13).

- ``FindingQuerySet`` — запрет массовых ``update``/``bulk_create``/``bulk_update``
  для находок (они не вызывают ``clean()/save()`` и могли бы молча записать
  невалидный ``confirmed``).
- ``ImmutableRegistryQuerySet`` — запрет массовых операций для реестров
  (``Skill``/``SkillStep``/``SkillGrant``): обход модельной валидации и
  неизменяемости утверждённых версий.
- ``FindingValidationMixin`` — ``clean()`` прогоняет доменный
  ``validate_finding`` (включая ``reconcile_candidate``) по снимку полей,
  ``save()`` вызывает ``full_clean()`` до записи; ссылки на скиллы должны быть
  утверждёнными версиями, шаг — принадлежать своему скиллу.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models


class FindingQuerySet(models.QuerySet):
    """QuerySet находок: массовые записи в обход доменной валидации запрещены."""

    _BULK_MESSAGE = (
        'Массовые операции с Finding (update/bulk_create/bulk_update) запрещены: '
        'они обходят доменную валидацию И2–И4. Используйте сервис save_finding().'
    )

    def update(self, **kwargs):
        raise ValidationError(self._BULK_MESSAGE)

    def bulk_create(self, objs, *args, **kwargs):
        raise ValidationError(self._BULK_MESSAGE)

    def bulk_update(self, objs, fields, *args, **kwargs):
        raise ValidationError(self._BULK_MESSAGE)


class ImmutableRegistryQuerySet(models.QuerySet):
    """QuerySet реестров: массовые правки/вставки в обход модели запрещены."""

    _BULK_MESSAGE = (
        'Массовые операции с реестром института (update/bulk_create/bulk_update) '
        'запрещены: они обходят модельную валидацию и неизменяемость утверждённых '
        'версий. Используйте сервисы registry или save() с валидацией.'
    )

    def _deny(self):
        from institute.domain.models import ImmutableSkillError

        raise ImmutableSkillError(self._BULK_MESSAGE)

    def update(self, **kwargs):
        self._deny()

    def bulk_create(self, objs, *args, **kwargs):
        self._deny()

    def bulk_update(self, objs, fields, *args, **kwargs):
        self._deny()


class FindingValidationMixin:
    """Модельная валидация Finding через доменный ``validate_finding``."""

    def _as_draft(self):
        """Собрать ``FindingDraft`` из полей записи (для доменной валидации)."""
        from institute.domain.citation import Citation
        from institute.domain.findings import FindingDraft, format_skill_ref
        from institute.domain.models import Position, Skill, SkillStep

        def position_code(position_id):
            if not position_id:
                return ''
            return (
                Position.objects.filter(pk=position_id)
                .values_list('code', flat=True)
                .first()
                or ''
            )

        def skill_ref(skill_id):
            if not skill_id:
                return ''
            row = (
                Skill.objects.filter(pk=skill_id)
                .values_list('code', 'version')
                .first()
            )
            return format_skill_ref(row[0], row[1]) if row else ''

        def step_id(step_pk):
            if not step_pk:
                return ''
            return (
                SkillStep.objects.filter(pk=step_pk)
                .values_list('step_id', flat=True)
                .first()
                or ''
            )

        conflicts = self.conflicts
        if isinstance(conflicts, (list, tuple)):
            conflicts_tuple = tuple(conflicts)
        elif conflicts:
            conflicts_tuple = (conflicts,)
        else:
            conflicts_tuple = ()
        return FindingDraft(
            collector_status=(self.collector_status or '').strip(),
            verifier_status=(self.verifier_status or '').strip(),
            citation=Citation(
                quote=self.quote or '',
                norm_document=self.norm_document or '',
                norm_clause=self.norm_clause or '',
                norm_revision=self.norm_revision or '',
                page_number=self.page_number,
                section=self.section or '',
                fragment_hash=self.fragment_hash or '',
                ocr_confidence=self.ocr_confidence,
            ),
            conflicts=conflicts_tuple,
            collector_position=position_code(self.collector_position_id),
            collector_model=(self.collector_model or '').strip(),
            collector_skill=skill_ref(self.collector_skill_id),
            collector_step=step_id(self.collector_step_id),
            verifier_position=position_code(self.verifier_position_id),
            verifier_model=(self.verifier_model or '').strip(),
            verifier_skill=skill_ref(self.verifier_skill_id),
            verifier_step=step_id(self.verifier_step_id),
            verifier_instruction_ref=(self.verifier_instruction_ref or '').strip(),
            verifier_context_inherits_draft=False,
        )

    def _reference_violations(self):
        """Согласованность ссылок на реестр: скилл утверждён, шаг его (И4)."""
        from institute.domain.models import Skill, SkillStatus, SkillStep
        from institute.domain.violations import Violation

        violations = []
        for side, label in (
            ('collector', 'сборщика'), ('verifier', 'верификатора'),
        ):
            skill_pk = getattr(self, f'{side}_skill_id')
            step_pk = getattr(self, f'{side}_step_id')
            skill_row = (
                Skill.objects.filter(pk=skill_pk).values('status').first()
                if skill_pk else None
            )
            if skill_pk and skill_row is None:
                violations.append(Violation(
                    'skill_not_approved', 'I4',
                    f'Ссылка на неизвестную версию скилла {label} (И4).',
                    f'{side}_skill',
                ))
            elif skill_pk and skill_row['status'] != SkillStatus.APPROVED:
                violations.append(Violation(
                    'skill_not_approved', 'I4',
                    f'Ссылка на неутверждённую версию скилла {label} (И4).',
                    f'{side}_skill',
                ))
            if step_pk:
                step_skill_pk = (
                    SkillStep.objects.filter(pk=step_pk)
                    .values_list('skill_id', flat=True)
                    .first()
                )
                if step_skill_pk is None or step_skill_pk != skill_pk:
                    violations.append(Violation(
                        'step_skill_mismatch', 'I4',
                        f'Шаг {label} не принадлежит указанной версии скилла (И4).',
                        f'{side}_step',
                    ))
        return violations

    def clean(self):
        from institute.domain import invariants
        from institute.domain.models import _errors_from_violations

        violations = invariants.validate_finding(
            self._as_draft(), str(self.candidate_status or ''),
        )
        violations.extend(self._reference_violations())
        if violations:
            raise ValidationError(_errors_from_violations(violations))

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
