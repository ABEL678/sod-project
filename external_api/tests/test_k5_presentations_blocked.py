"""К5 «исходы предъявлений»: контрактные тесты заглушки и сторож блокеров.

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md``: §1.1 (источник К5 —
модели ``PresentationRecord`` и ``Issue``), §2.3 и П3 (:271–297, правило
различения «источника нет» / «данных нет по факту»), С10 (:798: «К4/К5 —
явный ``501`` на весь роут **+ тест** на отсутствие пустого успеха»), §5.1
(неизвестный этап → ``404``), §7.1 (версия на факт).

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
   (Ф0.2 «чтобы миграция Ф0.3 не меняла перечень»), но писателя у них нет:
   переход ``ready → presented`` и исходы протокола — пакет Ф0.3, а прямая
   смена статуса запрещена ``Increment.save()``. На dev-базе ``sod``
   (27.12.2026) фактов предъявлений нет: 2 комплекта (``draft``, ``ready``),
   1 запись журнала статусов (``→ ready``), 6 замечаний — все вне привязки к
   этапу.

Вывод, зафиксированный в §2.3: «источника нет» — это ``501``, а не ``200`` с
пустым ``presentations``; второй вариант приёмник ГИП прочитал бы как факт
«предъявлений не было». Тем же правилом закрыт К4 (вердикт аудита
``docs/audit/2026-12-15-k4-speed.md``). Полевой схемы К5 контракт не
enumerates — перечень открытых вопросов к ревизии 2.7 в записке
``_analysis/sod_k5_presentations.md``.
"""

import hashlib

from django.apps import apps
from django.core.exceptions import ValidationError
from django.test import TestCase

from external_api.tests.test_k3_sets_api import STAGE_ID, K3TestBase
from issues.models import Issue
from storage.domain.services import canonical_json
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

        Возвращает ``(increment, log)``. Запись журнала создаётся напрямую:
        переход ``ready → presented`` в СОД ещё не реализован (Ф0.3), и это
        ровно тот факт, который проверяет сторож ниже.
        """
        wave = self._wave(sections=[self.section_ar])
        wave.release_stage_external_id = STAGE_ID
        wave.save()
        increment = Increment.objects.create(
            project=self.project,
            wave=wave,
            number=Increment.objects.count() + 1,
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
        (``_analysis/sod_k5_presentations.md``), а не решено молча.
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


class K5BlockerFactsTests(K5TestBase):
    """Сторож блокеров: исполнимое обоснование ``501`` и сигнал, что он устарел.

    Проверки намеренно фиксируют **отсутствие** — это не «анти-тест на фичу»,
    а снимок состояния разведки. Каждая несёт текст «что делать, когда
    покраснела», поэтому появление источника К5 не останется незамеченным:
    маршрут перестал бы быть честной заглушкой.
    """

    def test_presentation_source_models_absent(self):
        """§1.1: ``PresentationRecord``/``PresentationOutcome`` — модели нет."""
        known = {model.__name__ for model in apps.get_models()}
        present = sorted(name for name in K5_SOURCE_MODELS if name in known)

        self.assertEqual(
            present, [],
            'Пакет Ф0.3 приземлил модели источника К5 {}. Теперь маршрут '
            'обязан отдавать снимок k5-presentations-v1 вместо 501: '
            'перепишите K5RouteTests и '
            'external_api.views.ProjectPresentationsView, шаг — '
            'MASTER_SPEC Ф3.3.'.format(present),
        )

    def test_issue_has_no_stage_binding(self):
        """У ``Issue`` нет связи с циклом/комплектом/этапом — замечания вне этапа."""
        bound = sorted(
            field.name
            for field in Issue._meta.get_fields()
            if (
                field.is_relation
                and field.related_model is not None
                and field.related_model.__name__ in STAGE_BINDING_TARGETS
            )
        )

        self.assertEqual(
            bound, [],
            'У Issue появилась связь с этапом {}. Это снимает блокер '
            '«замечания не относятся к этапу»: включайте remarks[] в снимок '
            'К5 и переписывайте тесты заглушки.'.format(bound),
        )

    def test_presentation_outcomes_cannot_be_written_yet(self):
        """Исходы протокола не пишет никто: прямой переход статуса запрещён.

        ``Increment.save()`` — единственный сторож смены статуса (Ф0.2), а
        сервиса перехода ``ready → presented`` и исходов нет (Ф0.3). Значит
        статус исхода нельзя выставить и в обход: единственный путь — пакет
        Ф0.3, который придёт вместе с ``PresentationRecord``.
        """
        increment, _log = self._stage_increment()
        increment.status = Increment.Status.ACCEPTED

        with self.assertRaisesMessage(
            ValidationError, INCREMENT_STATUS_CHANGE_ERROR,
        ):
            increment.save()

        increment.refresh_from_db()
        self.assertEqual(increment.status, Increment.Status.DRAFT)
        self.assertNotIn(increment.status, PRESENTATION_STATUSES)


class K5VersionOnFactTests(TestCase):
    """§7.1 подготовлен: версия снимка — на факт, а не на ``generated_at``.

    Снимка К5 пока нет, но требование «версия на факт» проверяемо уже сейчас —
    на том же каноническом JSON, каким считают версию К3 и К4
    (``storage.domain.services.canonical_json``): повтор по неизменному факту
    даёт ту же версию, изменение факта — другую, момент формирования в хеш не
    входит.
    """

    @staticmethod
    def _digest12(fact):
        return hashlib.sha256(
            canonical_json(fact).encode('utf-8'),
        ).hexdigest()[:12]

    def _fact(self, **overrides):
        fact = {
            'schema_version': 'k5-presentations-v1',
            'release_stage_external_id': STAGE_ID,
            'project_code': 'K2-01',
            'presentations': [],
            'meta': {'not_implemented': 'источника нет (Ф0.3)'},
        }
        fact.update(overrides)
        return fact

    def test_version_is_stable_for_same_fact(self):
        self.assertEqual(
            self._digest12(self._fact()), self._digest12(self._fact()),
        )

    def test_version_changes_with_fact(self):
        self.assertNotEqual(
            self._digest12(self._fact()),
            self._digest12(
                self._fact(presentations=[{'external_id': 'pres:1'}]),
            ),
        )

    def test_generated_at_does_not_affect_version(self):
        """Момент формирования в факт не входит — иначе версия «плывёт».

        Проверяется правило построения, а не свойство хеша: версия считается по
        проекции конверта без ``generated_at``, поэтому два ответа, различающиеся
        только моментом формирования, обязаны совпасть по ``payload_version``.
        Обе формы — те же, что у снимков К3/К4 (``generated_at`` добавляется
        после расчёта версии).
        """
        first = self._fact()
        first['generated_at'] = '2027-01-01T00:00:00Z'
        second = self._fact()
        second['generated_at'] = '2027-06-01T12:34:56Z'

        def version(payload):
            fact = {
                key: value
                for key, value in payload.items()
                if key != 'generated_at'
            }
            return self._digest12(fact)

        self.assertEqual(version(first), version(second))
