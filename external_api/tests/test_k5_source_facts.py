"""К5 «исходы предъявлений»: сторож источника и его границ (не маршрута).

**Что здесь.** С ревизии 2.7 контракта маршрут ``/presentations/`` отдаёт
частичный ``200`` — его ответы и честность снимка проверяет
``test_k5_presentations_api.py``. Этот модуль держит **другую** границу:
источник К5 в СОД (модели Ф0.3 и связь замечания с протоколом) на месте, а
единственный писатель исхода — доменный сервис. Когда источник изменится,
покраснеет именно здесь — с указанием, что делать, вместо тихой поломки
снимка.

**Зачем отдельный модуль.** Снимок К5 опирается на три факта, которые в
кодовой базе легко сломать молча:

1. ``PresentationRecord``/``PresentationOutcome`` существуют и зарегистрированы
   в приложениях Django (без них :mod:`waves.domain.k5_presentations` не
   соберётся, а маршрут вернёт ``500`` вместо снимка);
2. у ``Issue`` есть FK ``presentation`` — иначе «замечания предъявления»
   пришлось бы подставлять из замечаний документов, то есть догадкой (§4.2);
3. исход нельзя записать и переписать в обход :func:`record_outcome`:
   ``PresentationOutcome.objects.update()`` отвергается, перечень исходов не
   расширяется молча (§4.4).

Проверки идут по факту кода, а не по пересказу: ``apps.get_models()``,
``_meta.get_fields()``, фактический вызов ``QuerySet.update()``.
"""

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.test import TestCase

from external_api.tests.test_k3_sets_api import STAGE_ID, K3TestBase
from issues.models import Issue
from waves.domain.models import (
    INCREMENT_STATUS_CHANGE_ERROR,
    Increment,
    IncrementStatusLog,
)

#: Модели, объявленные источником К5 (§1.1) и приземлённые пакетом Ф0.3.
K5_SOURCE_MODELS = ('PresentationRecord', 'PresentationOutcome')

#: Статусы комплекта, означающие «предъявление состоялось» и «есть исход».
PRESENTATION_STATUSES = (
    Increment.Status.PRESENTED,
    Increment.Status.ACCEPTED,
    Increment.Status.ACCEPTED_WITH_REMARKS,
    Increment.Status.REJECTED,
)


class K5TestBase(K3TestBase):
    """Окружение К3 (этапы, компании, токены) — второй фикстуры не заводится."""

    def _stage_increment(self):
        """Комплект, отнесённый к этапу (§5.3), плюс запись журнала «предъявлен»."""
        wave = self._wave(sections=[self.section_ar])
        self.bind(wave, STAGE_ID)
        last_number = (
            Increment.objects.filter(project=self.project)
            .aggregate(last=Max('number'))['last']
            or 0
        )
        increment = Increment.objects.create(
            project=self.project,
            wave=wave,
            number=last_number + 1,
            name='Комплект К5',
            created_by=self.admin,
        )
        log = IncrementStatusLog.objects.create(
            increment=increment,
            old_status=Increment.Status.READY,
            new_status=Increment.Status.PRESENTED,
            changed_by=self.admin,
        )
        return increment, log


class K5SourceFactsTests(K5TestBase):
    """Источник К5 в СОД: модели, связь замечания с протоколом, единственный писатель."""

    def test_presentation_source_models_exist(self):
        """§1.1: ``PresentationRecord``/``PresentationOutcome`` заведены Ф0.3."""
        known = {model.__name__ for model in apps.get_models()}
        missing = sorted(name for name in K5_SOURCE_MODELS if name not in known)

        self.assertEqual(
            missing, [],
            'Модели источника К5 {} исчезли. Снимок К5 ('
            'waves/domain/k5_presentations.py) без них собрать нельзя: '
            'см. пакет Ф0.3 и docs/MASTER_SPEC_4.0.md §7.'.format(missing),
        )

    def test_issue_is_linked_to_presentation(self):
        """Замечание предъявления относится к протоколу (§4.2, ``remarks[]``).

        Через ``Issue.presentation → PresentationRecord.wave`` замечание
        получает цикл и этап выпуска — это и есть условие включения
        ``remarks[]`` в снимок К5.
        """
        relation = [
            field for field in Issue._meta.get_fields()
            if field.is_relation and getattr(field, 'name', '') == 'presentation'
        ]

        self.assertEqual(len(relation), 1)
        self.assertEqual(relation[0].related_model.__name__, 'PresentationRecord')
        self.assertTrue(relation[0].null)

    def test_outcome_cannot_be_written_outside_service(self):
        """§7.2: исход не создаётся и не правится в обход сервиса."""
        from waves.domain.presentation_models import (
            PresentationOutcome,
            presentation_external_id,
        )

        self.assertEqual(
            {value for value in PresentationOutcome.Outcome.values},
            {'accepted', 'accepted_with_remarks', 'rejected'},
        )
        self.assertEqual(presentation_external_id('P1', 3), 'pres:P1:3')
        with self.assertRaises(ValueError):
            PresentationOutcome.objects.all().update(outcome='accepted')
        increment_fields = {
            field.name for field in Increment._meta.get_fields()
        }
        self.assertIn('presentation_record', increment_fields)

    def test_presentation_outcome_guard_covers_save_only(self):
        """Сторож смены статуса закрывает ``save()`` и **не** закрывает ORM-обходы.

        Проверяется ровно то, что есть в коде:

        * ``Increment.save()`` — смену статуса отвергает (Ф0.2);
        * ``QuerySet.update()`` — проходит молча: ``save()`` не вызывается;
        * ``IncrementStatusLog.objects.create(new_status=PRESENTED)`` — создаёт
          «факт предъявления» в журнале одной строкой ORM (это делает и
          фикстура модуля).

        Вывод: статусы комплекта по-прежнему меняет только домен (снимок К5
        читает журнал и поле), а обходы фиксируются явно, а не замалчиваются.
        """
        increment, log = self._stage_increment()
        # 1) журнал: факт «предъявлен» уже создан напрямую, в обход модели.
        self.assertEqual(log.new_status, Increment.Status.PRESENTED)

        # 2) save(): единственный закрытый путь смены статуса.
        increment.status = Increment.Status.ACCEPTED
        with self.assertRaisesMessage(
            ValidationError, INCREMENT_STATUS_CHANGE_ERROR,
        ):
            increment.save()
        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.DRAFT)
        self.assertNotIn(increment.status, PRESENTATION_STATUSES)

        # 3) queryset.update(): обход открыт — фиксируем явно, а не замалчиваем.
        Increment.objects.filter(pk=increment.pk).update(
            status=Increment.Status.ACCEPTED,
        )
        increment.refresh_from_db()
        self.assertEqual(
            increment.status,
            Increment.Status.ACCEPTED,
            'QuerySet.update() больше не обходит Increment.save() — обход '
            'закрыт. Перепишите этот тест и уберите оговорку «защищён только '
            'save()» из docs/ARCHITECTURE.md и docs/PROGRESS.md.',
        )
