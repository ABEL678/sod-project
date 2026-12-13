"""К5 «исходы предъявлений»: контрактные тесты заглушки и сторож блокеров.

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md``: §1.1 (источник К5 —
модели ``PresentationRecord`` и ``Issue``), §2.3 и П3 (:271–297, правило
различения «источника нет» / «данных нет по факту»), С10 (:798: «К4/К5 —
явный ``501`` на весь роут **+ тест** на отсутствие пустого успеха»), §5.1
(неизвестный этап → ``404``).

**Зачем этот модуль, если ``501`` уже покрыт** (``test_k0_sections_api.py``,
``test_not_implemented_contracts_keep_project_isolation``). Тот тест доказывает
форму ответа, но не доказывает, что ``501`` **не устарел**: он пройдёт и в том
случае, когда источник К5 появится, а маршрут продолжит отдавать отказ. Здесь
две группы:

* ``K5RouteTests`` — контрактные требования маршрута, включая С10 в сильной
  форме: отказ проверяется **при наличии данных этапа** (цикл с привязкой к
  этапу и комплект в нём), то есть ровно там, где соблазн отдать «пустой
  успех» максимален;
* ``K5BlockerFactsTests`` — **исполнимое обоснование** заглушки: разведка
  27.12.2026 показала, что источника К5 в СОД нет, и эти тесты фиксируют
  факты, на которых заглушка держится. Когда пакет Ф0.3 приземлит
  ``PresentationRecord``/``PresentationOutcome`` и связь ``Issue`` с этапом,
  сторож покраснеет с указанием, что делать, — вместо тихого «501 навсегда».

**Состав и честные границы (правки по аудиту от 15.12.2026).** В модуле **9**
содержательных тестов (6 маршрутных + 3 сторожевых). Вакуумных заготовок нет:
три теста «версия на факт» (§7.1) сняты по замечанию К5-A2 — они хешировали
локальный словарь и не могли покраснеть ни при какой реализации К5; §7.1 к К5
проверяется вместе со снимком в Ф0.3. Формулировка блокера 3 приведена к факту
(К5-A1): защита ``Increment.save()`` закрывает только ``save()``, а обходы
``QuerySet.update()`` и ``IncrementStatusLog.objects.create()`` доступны и
зафиксированы сторожем явно.

Почему ``501`` остаётся (разведка — факты проверяются ниже, а не
пересказываются):

1. ``PresentationRecord`` — модели нет ни в одном приложении; контракт §1.1
   называет её источником истины К5. По плану она в пакете Ф0.3
   (``docs/MASTER_SPEC_4.0.md`` §7), веха Ф3.3 — 20.05–02.06.2027.
2. ``Issue`` (``issues/models.py``) привязано к ``Document``/``DocumentVersion``
   и **не имеет** FK/M2M на ``Wave``, ``Increment`` или ``SpineReleaseStage`` —
   «замечания предъявления» к этапу не относятся ни напрямую, ни через
   владельца, поэтому подставить их в снимок можно только догадкой.
3. Статусы ``Increment.Status.PRESENTED``/``ACCEPTED``/… заведены перечнем
   (Ф0.2 «чтобы миграция Ф0.3 не меняла перечень»), но **сервиса-писателя и UI
   нет**: переход ``ready → presented`` и исходы протокола — пакет Ф0.3.
   ``Increment.save()`` отвергает смену статуса, но это защита **только этого
   пути**: ``QuerySet.update()`` и ``IncrementStatusLog.objects.create()``
   технически доступны, и фикстура модуля сама пишет ``PRESENTED``-лог
   напрямую. Поэтому блокер К5 держится не на защите модели, а на отсутствии
   пакета Ф0.3. На dev-базе ``sod`` (27.12.2026) фактов предъявлений нет:
   2 комплекта (``draft``, ``ready``), 1 запись журнала статусов (``→ ready``),
   6 замечаний — все вне привязки к этапу.

Вывод, зафиксированный в §2.3: «источника нет» — это ``501``, а не ``200`` с
пустым ``presentations``; второй вариант приёмник ГИП прочитал бы как факт
«предъявлений не было». Тем же правилом закрыт К4 (вердикт аудита
``docs/audit/2026-12-15-k4-speed.md``). Полевой схемы К5 контракт не
enumerates — разведка с числами и перечень 11 открытых вопросов к ревизии 2.7
— отчёт аудита ``docs/audit/2026-12-15-k5-presentations.md`` (§1, §5).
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

PRESENTATIONS_URL = '/api/v1/projects/{code}/presentations/'

#: Модели, объявленные источником К5 (§1.1) и планом Ф0.3 (§7 MASTER_SPEC).
K5_SOURCE_MODELS = ('PresentationRecord', 'PresentationOutcome')

#: Статусы комплекта, означающие «предъявление состоялось» и «есть исход».
PRESENTATION_STATUSES = (
    Increment.Status.PRESENTED,
    Increment.Status.ACCEPTED,
    Increment.Status.ACCEPTED_WITH_REMARKS,
    Increment.Status.REJECTED,
)

#: Признаки привязки замечания к этапу: цикл, комплект, запись этапа.
STAGE_BINDING_TARGETS = ('Wave', 'Increment', 'SpineReleaseStage')


class K5TestBase(K3TestBase):
    """Окружение К3 (этапы, компании, токены) + помощник запроса К5.

    Второй фикстуры не заводится: снимок К5 отвечает на тот же вопрос «что
    относится к этому этапу», что и К3, поэтому этап, компании и токены — те
    же. Локальный ``_get`` вместо ``K3TestBase.get`` — потому что помощник К3
    подставляет ``release_stage_external_id`` по умолчанию, а здесь
    проверяется в том числе запрос **без** параметра.
    """

    def _get(self, code=None, params=None, raw=None):
        if raw is None:
            raw = self.tasks_raw
        headers = {'HTTP_AUTHORIZATION': f'Bearer {raw}'} if raw else {}
        return self.client.get(
            PRESENTATIONS_URL.format(code=code or self.project.code),
            params or {},
            **headers,
        )

    def _stage_increment(self):
        """Комплект, реально отнесённый к этапу (§5.3) + запись журнала.

        Возвращает ``(increment, log)``. Запись журнала создаётся **напрямую
        через ORM, в обход модели**: перехода ``ready → presented`` в СОД нет
        (Ф0.3), а ``IncrementStatusLog.objects.create()`` статус комплекта не
        проверяет — это ровно тот обход, который фиксирует сторож
        ``test_presentation_outcome_guard_covers_save_only``.

        Номер берётся как ``max(number) + 1`` по проекту: уникальность объявлена
        по проекту (``UniqueConstraint(project, number)``), поэтому глобальный
        ``count() + 1`` был бы верен лишь случайно (правка К5-S2).
        """
        wave = self._wave(sections=[self.section_ar])
        wave.release_stage_external_id = STAGE_ID
        wave.save()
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


class K5RouteTests(K5TestBase):
    """Маршрут ``/projects/{code}/presentations/`` — ответы заглушки (§2.3, С10)."""

    def test_returns_501_with_error_envelope(self):
        response = self._get(params={'release_stage_external_id': STAGE_ID})

        self.assertEqual(response.status_code, 501, response.content)
        payload = response.json()
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(payload['code'], 'not_implemented')
        # §2.2: конверт один на весь API; снимка в теле нет ни под каким именем.
        self.assertNotIn('schema_version', payload)
        self.assertNotIn('presentations', payload)

    def test_returns_501_without_stage_param(self):
        """§798: ``501`` на весь роут, а не отказ «по параметру».

        Приёмник не должен получать ``400`` там, где контракт обещает «ещё не
        реализовано»: различение §2.3 съехало бы на ошибку схемы запроса.
        """
        response = self._get(params={})

        self.assertEqual(response.status_code, 501, response.content)
        self.assertEqual(response.json()['code'], 'not_implemented')

    def test_returns_501_for_unknown_stage(self):
        """Неизвестный этап не превращает заглушку в ``404`` (§798 против §5.1).

        Пока маршрут объявлен нереализованным, параметр не читается вовсе;
        порядок «этап → снимок» включается вместе со снятием ``501``. Это
        расхождение §5.1 и §798 вынесено в открытые вопросы ревизии 2.7
        (``docs/audit/2026-12-15-k5-presentations.md`` §5, вопрос К5-8), а не
        решено молча.
        """
        response = self._get(
            params={'release_stage_external_id': 'gip-stage-k5-does-not-exist'},
        )

        self.assertEqual(response.status_code, 501, response.content)

    def test_foreign_project_returns_404(self):
        """Изоляция по компании: чужой проект неотличим от несуществующего."""
        response = self._get(code=self.foreign_project.code)

        self.assertEqual(response.status_code, 404, response.content)
        self.assertEqual(response.json()['code'], 'not_found')

    def test_requires_tasks_read_scope(self):
        """§2.1: К5 читается под ``tasks:read``; токен без scope → ``403``."""
        response = self._get(raw=self.narrow_raw)

        self.assertEqual(response.status_code, 403, response.content)

    def test_no_empty_success_when_stage_has_data(self):
        """С10 в сильной форме: данные этапа не открывают «пустой ``200``».

        У этапа есть цикл с привязкой и комплект с записью журнала
        «предъявлен» — все факты, из которых наивная реализация собрала бы
        ``presentations: []`` (или строку без идентификатора протокола) и
        отдала ``200``. Пока источник К5 объявлен отсутствующим, ответ обязан
        остаться ``501``.
        """
        increment, log = self._stage_increment()

        self.assertEqual(increment.wave.release_stage_external_id, STAGE_ID)
        self.assertEqual(log.new_status, Increment.Status.PRESENTED)
        response = self._get(params={'release_stage_external_id': STAGE_ID})

        self.assertEqual(response.status_code, 501, response.content)
        self.assertEqual(response.json()['code'], 'not_implemented')
        self.assertNotIn('presentations', response.json())


class K5SourceFactsTests(K5TestBase):
    """Источник К5 в СОД: модели и связи есть, снимок ещё не собирается.

    До пакета Ф0.3 здесь стоял сторож отсутствия (``PresentationRecord`` нет,
    у ``Issue`` нет связи с протоколом). Пакет Ф0.3 эти факты закрыл, поэтому
    сторож стал проверкой готовности: модели на месте, у замечаний есть
    протокол, а исход нельзя записать мимо доменного сервиса. Маршрут при этом
    по-прежнему обязан отдавать ``501``: полевой схемы К5 в контракте нет
    (ревизия 2.7), а строку снимка собирать пока не из чего — это решение
    владельца, а не недоделка пакета.
    """

    def test_presentation_source_models_exist(self):
        """§1.1: ``PresentationRecord``/``PresentationOutcome`` заведены Ф0.3."""
        known = {model.__name__ for model in apps.get_models()}
        missing = sorted(name for name in K5_SOURCE_MODELS if name not in known)

        self.assertEqual(
            missing, [],
            'Модели источника К5 {} исчезли. Снимок К5 без них собрать '
            'нельзя: см. пакет Ф0.3 и docs/MASTER_SPEC_4.0.md §7.'.format(
                missing,
            ),
        )

    def test_issue_is_linked_to_presentation(self):
        """Замечание предъявления относится к протоколу, а не «висит» отдельно.

        Через ``Issue.presentation → PresentationRecord.wave`` замечание
        получает цикл и этап выпуска (``release_stage_external_id``) — это и
        есть условие включения ``remarks[]`` в снимок К5 (вопрос К5-3).
        """
        relation = [
            field for field in Issue._meta.get_fields()
            if field.is_relation and getattr(field, 'name', '') == 'presentation'
        ]

        self.assertEqual(len(relation), 1)
        self.assertEqual(relation[0].related_model.__name__, 'PresentationRecord')
        self.assertTrue(relation[0].null)

    def test_outcome_cannot_be_written_outside_service(self):
        """§7.2/К5-A1: исход не создаётся и не правится в обход сервиса.

        Проверка на уровне QuerySet (``update``) и на уровне БД (триггер
        ``waves/0008``) — в ``waves.tests.test_presentation_protocol``;
        здесь фиксируется, что маршрут не может наполнить К5 «своими руками»
        и что перечень исходов не расширяется молча.
        """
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

        Проверяется ровно то, что есть в коде (правка К5-A1: прежняя
        формулировка «нельзя записать и в обход» была сильнее факта):

        * ``Increment.save()`` — смену статуса отвергает (Ф0.2);
        * ``QuerySet.update()`` — проходит молча: ``save()`` не вызывается
          (общий контракт Django, оговорён и в докстринге ``Increment.save()``);
        * ``IncrementStatusLog.objects.create(new_status=PRESENTED)`` — создаёт
          «факт предъявления» в журнале одной строкой ORM (это делает и
          фикстура модуля).

        Вывод, на котором держится ``501``: блокер К5 — не в защите модели, а в
        отсутствии пакета Ф0.3 (сервис-писатель исходов и UI). Когда обходы
        закроют, третья проверка покраснеет с указанием, что переписать.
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
            'закрыт. Уберите из докстринга вьюхи, docs/ARCHITECTURE.md 1.59, '
            'docs/MASTER_SPEC_4.0.md Ф3.3 и docs/PROGRESS.md оговорку '
            '«защищён только save()» и перепишите этот тест.',
        )
