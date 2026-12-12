"""``skipped_assigned`` с учётом области этапа — §5.3 шаг 5, §5.3.1 (пункт С5-2).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5: §5.3 шаг 5
(кандидаты автоматики — циклы в рамке, а при заданной области только те, у
кого хотя бы один раздел входит в ``section_scope``), §5.4 (диагностика
приёма видима человеку: молчание вместо диагностики запрещено).

``skipped_assigned`` — диагностика для лида: сколько **кандидатов** пропущено,
потому что цикл уже отнесён (§5.3 шаг 5, В2). Пока счётчик не применял область,
при заданной ``section_scope`` он завышался на циклы, кандидатами не бывшие —
в том числе отнесённые к другим этапам вне области. Теперь фильтр тот же, что
у автоматики; матрица:

* привязанный цикл рамки, разделы которого вне области, — не пропущен, не счёт;
* привязанный цикл рамки с разделом в области — пропущен, в счёте;
* ручной ``attach`` вне области (разделы есть и ни один не в области) — не
  пропуск, а учёт «вне области» (:attr:`~WaveGroupingResult.manual_out_of_scope`);
  привязка при этом не меняется — ручное решение приоритетнее области (§5.3.1).

Окружение и фабрики берутся из доменного модуля пакета С5 — второй фикстуры
не заводится.
"""

from waves.domain.models import Wave
from waves.domain.release_stage_grouping import LeadDecision
from waves.tests.test_release_stage_grouping import (
    FRAME_END,
    FRAME_START,
    STAGE_OTHER,
    WaveGroupingTestBase,
)


class GroupingSkippedAssignedScopeTest(WaveGroupingTestBase):
    """Счётчик пропусков считает только кандидатов автоматики (§5.3 шаг 5)."""

    def test_bound_wave_out_of_scope_is_not_counted(self):
        """Посторонний привязанный цикл области — не кандидат, не пропуск."""
        foreign = self._wave(
            FRAME_START, FRAME_END, increment_sections=[self.section_kr],
        )
        Wave.objects.filter(pk=foreign.pk).update(
            release_stage_external_id=STAGE_OTHER,
        )

        result = self._group(section_scope=['АР'])

        self.assertEqual(result.skipped_assigned, 0)
        self.assertEqual(result.grouped, ())
        self.assertEqual(self._bound(foreign), STAGE_OTHER)

    def test_bound_wave_in_scope_is_counted(self):
        """Привязанный цикл с разделом в области — пропущен и посчитан."""
        bound = self._wave(
            FRAME_START, FRAME_END, increment_sections=[self.section_ar],
        )
        Wave.objects.filter(pk=bound.pk).update(
            release_stage_external_id=STAGE_OTHER,
        )

        result = self._group(section_scope=['АР'])

        self.assertEqual(result.skipped_assigned, 1)
        self.assertEqual(self._bound(bound), STAGE_OTHER)

    def test_manual_attach_out_of_scope_is_not_a_skip(self):
        """Ручной ``attach`` вне области: не пропуск кандидата, отдельный счёт.

        Ручное решение приоритетнее области (§5.3.1), поэтому цикл из
        ``attach`` областью **не** отсекается: привязка у него уже занята —
        она и остаётся (поведение не меняется). Но пропуском этапа он не был:
        все его разделы вне области, значит он уходит в учёт «вне области».
        """
        foreign = self._wave(
            FRAME_START, FRAME_END, increment_sections=[self.section_kr],
        )
        Wave.objects.filter(pk=foreign.pk).update(
            release_stage_external_id=STAGE_OTHER,
        )

        result = self._group(
            section_scope=['АР'], decision=LeadDecision(attach=(foreign.pk,)),
        )

        self.assertEqual(result.skipped_assigned, 0)
        self.assertEqual(result.manual_out_of_scope, 1)
        # Поведение не изменилось: привязка другого этапа не перевешена.
        self.assertEqual(self._bound(foreign), STAGE_OTHER)

    def test_manual_attach_in_scope_is_still_a_skip(self):
        """Ручной ``attach`` с разделом в области — прежний счёт пропусков."""
        bound = self._wave(
            FRAME_START, FRAME_END, increment_sections=[self.section_ar],
        )
        Wave.objects.filter(pk=bound.pk).update(
            release_stage_external_id=STAGE_OTHER,
        )

        result = self._group(
            section_scope=['АР'], decision=LeadDecision(attach=(bound.pk,)),
        )

        self.assertEqual(result.skipped_assigned, 1)
        self.assertEqual(result.manual_out_of_scope, 0)
        self.assertEqual(self._bound(bound), STAGE_OTHER)
