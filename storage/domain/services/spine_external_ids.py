"""Реестр ``external_id``: регистрация факта и чтение соответствий (§7.1, §7.3).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5. Модуль держит
только доменную логику таблицы ``spine_external_id`` (пакет С7): он не читает
``Idempotency-Key`` из HTTP и не отвечает кодами — это дело роутов пакетов
К2/С14, которые сюда придут. Контракт модуля:

* вход — реквизиты факта (§7.1): сторона ``source``, ``external_id``,
  ``object_type``, PK объекта, версия и хеш факта, ключ идемпотентности;
* выход — :class:`RegistrationResult` со статусом ``ok`` | ``duplicate``
  либо доменное исключение под конкретный код ответа:
  :class:`ExternalIdConflict` → ``409 idempotency_conflict``,
  :class:`ExternalIdVersionRollback` → ``422 version_rollback``,
  :class:`ExternalIdFactInvalid` → ``422`` на некорректный вход.

Правило §7.3 в терминах этого модуля (``rows`` — все строки тройки
``(project, source, external_id)``, включая закрытые):

===============================================  ==========================
вход                                              ответ
===============================================  ==========================
та же версия активной строки, тот же хеш          ``duplicate``, записи нет
та же версия, другой хеш                          ``Conflict`` (409)
хеш совпал с активной строкой другой версии       ``duplicate``, записи нет
хеш совпал с уже закрытой (прежней) версией       ``VersionRollback`` (422)
новая версия (хеша в истории нет)                 ``ok``: прежняя строка
                                                  закрывается, новая
                                                  пишется активной
===============================================  ==========================

«Откат» — не сравнение строк версий (``payload_version`` — это
``<schema>.<sha256 факта>[:12]``, лексикографический порядок здесь ничего не
значит, §7.1), а повтор уже виденного факта: хеш содержимого уже есть в
истории, но соответствующая ему строка закрыта. Это ровно тот случай, который
§7.1 разбирает на смене ``section_scope``: возврат области к прежнему
значению даёт ``422 version_rollback``, а не переиспользование старой строки.

Изоляция проекта обязательна: каждая операция фильтруется по ``project``
(§7.2 — «изоляция проекта»), один и тот же ``external_id`` в двух проектах
не конфликтует.
"""

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from storage.domain.models import Project
from storage.domain.spine_models import SpineExternalId

# Статусы ответа дословно по §7.3 (``200 {status:"ok"}`` /
# ``200 {status:"duplicate"}``). Конверт и коды — забота роутов.
STATUS_OK = 'ok'
STATUS_DUPLICATE = 'duplicate'

# Стороны, присвоившие ``external_id`` (§7.1). Перечень — справочный: ширина
# поля ``source`` зафиксирована §7.2 (varchar 20), а перечень сторон может
# расшириться без миграции, поэтому сервис проверяет форму, а не членство.
SOURCE_SOD = 'sod'
SOURCE_ASSISTANT = 'assistant'
SOURCE_VITRO = 'vitro'

SOURCE_MAX_LENGTH = 20
EXTERNAL_ID_MAX_LENGTH = 100
OBJECT_TYPE_MAX_LENGTH = 30
OBJECT_ID_MAX_LENGTH = 64
PAYLOAD_VERSION_MAX_LENGTH = 80
PAYLOAD_HASH_LENGTH = 64
CALL_KEY_MAX_LENGTH = 120

_HEX_DIGITS = frozenset('0123456789abcdef')


class ExternalIdRegistryError(ValueError):
    """Базовое доменное исключение реестра ``external_id``."""


class ExternalIdFactInvalid(ExternalIdRegistryError):
    """Вход не соответствует §7.1/§7.2 (пустое значение, длина, формат хеша)."""


class ExternalIdConflict(ExternalIdRegistryError):
    """Та же версия факта, другой ``payload_hash`` (§7.3: 409)."""


class ExternalIdVersionRollback(ExternalIdRegistryError):
    """Повтор уже виденной, но закрытой версии факта (§7.3: 422)."""


@dataclass(frozen=True)
class RegistrationResult:
    """Итог регистрации: статус §7.3 и строка, к которой он относится."""

    status: str
    row: SpineExternalId

    @property
    def created(self):
        """Была ли создана новая строка (``False`` только у ``duplicate``)."""
        return self.status == STATUS_OK


def _required_text(name, value, limit):
    """Непустая строка в пределах ширины поля §7.2."""
    if not isinstance(value, str):
        raise ExternalIdFactInvalid(f'{name}: ожидалась строка')
    if not value:
        raise ExternalIdFactInvalid(f'{name}: пустое значение')
    if len(value) > limit:
        raise ExternalIdFactInvalid(
            f'{name}: длина {len(value)} больше {limit} (§7.2)'
        )
    return value


def _optional_text(name, value, limit):
    """Строка в пределах ширины поля; ``None`` и пустая строка — допустимы."""
    if value is None or value == '':
        return ''
    return _required_text(name, value, limit)


def _object_type(value):
    """Тип объекта реестра строго из перечня §7.2."""
    value = _required_text('object_type', value, OBJECT_TYPE_MAX_LENGTH)
    allowed = {choice for choice, _ in SpineExternalId.ObjectType.choices}
    if value not in allowed:
        raise ExternalIdFactInvalid(
            f'object_type: {value!r} нет в перечне §7.2 '
            f'({", ".join(sorted(allowed))})'
        )
    return value


def _payload_hash(value):
    """``sha256`` канонического JSON факта — полный hex, 64 символа (§7.1)."""
    value = _required_text('payload_hash', value, PAYLOAD_HASH_LENGTH)
    if len(value) != PAYLOAD_HASH_LENGTH or not set(value.lower()) <= _HEX_DIGITS:
        raise ExternalIdFactInvalid(
            'payload_hash: ожидался sha256 в hex (64 символа, §7.1)'
        )
    return value.lower()


def register_external_id(
    *,
    project,
    source,
    external_id,
    object_type,
    object_id,
    payload_version,
    payload_hash,
    call_key='',
):
    """Зарегистрировать факт в реестре по правилам §7.1/§7.3.

    Возвращает :class:`RegistrationResult`; ``duplicate`` означает, что такая
    же версия того же факта уже активна и запись не выполнялась.
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise ExternalIdFactInvalid('project: не указан проект')
    source = _required_text('source', source, SOURCE_MAX_LENGTH)
    external_id = _required_text(
        'external_id', external_id, EXTERNAL_ID_MAX_LENGTH,
    )
    object_type = _object_type(object_type)
    object_id = _required_text('object_id', object_id, OBJECT_ID_MAX_LENGTH)
    payload_version = _required_text(
        'payload_version', payload_version, PAYLOAD_VERSION_MAX_LENGTH,
    )
    payload_hash = _payload_hash(payload_hash)
    call_key = _optional_text('call_key', call_key, CALL_KEY_MAX_LENGTH)

    with transaction.atomic():
        # Блокировка строки проекта сериализует регистрации в его пределах:
        # две параллельные «первые» версии одного ``external_id`` не могут
        # обе увидеть пустую историю и оставить две активные строки.
        Project.objects.select_for_update().only('pk').get(pk=project.pk)
        rows = list(
            SpineExternalId.objects
            .select_for_update()
            .filter(
                project=project,
                source=source,
                external_id=external_id,
            )
            .order_by('id')
        )
        active = next((row for row in rows if row.is_active), None)

        # 1. Точный повтор активной версии — идемпотентный повтор (§7.3).
        if active is not None and active.payload_version == payload_version:
            if active.payload_hash == payload_hash:
                return RegistrationResult(STATUS_DUPLICATE, active)
            raise ExternalIdConflict(
                f'версия {payload_version} уже зарегистрирована с другим '
                f'payload_hash (активная строка id={active.pk})'
            )

        # 2. Версия уже встречалась, но активна другая.
        same_version = [r for r in rows if r.payload_version == payload_version]
        if same_version:
            if any(row.payload_hash != payload_hash for row in same_version):
                raise ExternalIdConflict(
                    f'версия {payload_version} уже зарегистрирована с другим '
                    f'payload_hash'
                )
            raise ExternalIdVersionRollback(
                f'версия {payload_version} закрыта '
                f'(id={same_version[-1].pk}): откат к прежнему факту (§7.1)'
            )

        # 3. Тот же факт уже активен под другим написанием версии — записи нет.
        if active is not None and active.payload_hash == payload_hash:
            return RegistrationResult(STATUS_DUPLICATE, active)

        # 4. Факт уже был в истории и закрыт — это откат, а не новая версия.
        for row in rows:
            if row.payload_hash == payload_hash:
                raise ExternalIdVersionRollback(
                    f'payload_hash уже зарегистрирован закрытой версией '
                    f'{row.payload_version} (id={row.pk}) — откат (§7.1)'
                )

        # 5. Новая версия: прежняя закрывается, новая пишется активной.
        if active is not None:
            active.is_active = False
            active.superseded_at = timezone.now()
            active.save(update_fields=['is_active', 'superseded_at'])
        row = SpineExternalId.objects.create(
            project=project,
            source=source,
            external_id=external_id,
            object_type=object_type,
            object_id=object_id,
            payload_version=payload_version,
            payload_hash=payload_hash,
            call_key=call_key,
            is_active=True,
        )
        return RegistrationResult(STATUS_OK, row)


def get_external_id(*, project, source, external_id):
    """Активное соответствие по тройке ``(project, source, external_id)``.

    ``None`` — соответствия нет (честное отсутствие, §2.3 контракта).
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise ExternalIdFactInvalid('project: не указан проект')
    source = _required_text('source', source, SOURCE_MAX_LENGTH)
    external_id = _required_text(
        'external_id', external_id, EXTERNAL_ID_MAX_LENGTH,
    )
    return (
        SpineExternalId.objects
        .filter(
            project=project,
            source=source,
            external_id=external_id,
            is_active=True,
        )
        .first()
    )


def list_external_ids(*, project, object_type, active_only=False):
    """Журнал соответствий проекта по типу объекта реестра (§7.2).

    История заданий читается так: ``object_type="assignment"``
    (``active_only=False`` — все версии, свежие сверху).
    """
    if project is None or getattr(project, 'pk', None) is None:
        raise ExternalIdFactInvalid('project: не указан проект')
    object_type = _object_type(object_type)
    queryset = SpineExternalId.objects.filter(
        project=project,
        object_type=object_type,
    )
    if active_only:
        queryset = queryset.filter(is_active=True)
    return queryset.order_by('-created_at', '-id')
