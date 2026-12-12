"""Реестр ``external_id`` спайна — одна таблица на все контракты (пакет С7).

Источник истины — ``docs/SPINE_CONTRACTS_K1_K5.md`` ред. 2.5, §7.1–7.3:

* §7.2 — состав таблицы ``spine_external_id`` и её ограничения;
* §7.1 — тройка идемпотентности ``(source, external_id, payload_version)``
  и версия факта ``<schema>.<sha256(canonical_json факта)[:12]>``;
* §7.3 — поведение при повторе (реализация — ``services/spine_external_ids``).

Таблица — **append-only журнал соответствий**: смена версии факта не удаляет
прежнюю строку, а закрывает её (``is_active=False`` + ``superseded_at``).
Существующие четыре денормализованных поля ``external_id``
(``Issue``, ``DesignTask``, ``RfiTask``, ``Increment``) остаются
денормализацией; реестр — единственный источник истины о соответствии.

Модель вынесена из ``storage/domain/models.py`` отдельным модулем: правило
репозитория «файл ≤ 800 строк» (AGENTS.md, шаг ТД-1), а ``models.py`` уже
далеко за этим пределом. Django находит модель через цепочку импортов
``storage.models`` → ``storage.domain.models`` → этот модуль, поэтому
``makemigrations`` её видит.

Про ``id`` по §7.2 (bigserial): ``DEFAULT_AUTO_FIELD`` в ``sod_core.settings``
не задан, а значение по умолчанию Django 6.1 — ``BigAutoField``, то есть
первичный ключ создаётся ровно как ``bigserial``. Тип задан явно, чтобы
смена ``DEFAULT_AUTO_FIELD`` в настройках не превратила ключ в ``serial``.
"""

from django.db import models


class SpineExternalId(models.Model):
    """Соответствие «внешний идентификатор ↔ объект СОД» в пределах проекта.

    Ограничения §7.2 (в ``Meta``, а не в ручном SQL: иначе ``makemigrations``
    их не видит и ``makemigrations --check`` показывает расхождение):

    * partial unique ``(project, source, external_id) WHERE is_active`` —
      один активный факт на тройку; закрытые версии этому не мешают;
    * unique ``(project, source, external_id, payload_version)`` — одна и та же
      версия не пишется дважды (история версий при этом живёт: версии разные);
    * index ``(project, object_type, external_id)`` — чтение журнала по типу
      объекта (§7.2: история заданий читается по ``object_type="assignment"``).
    """

    class ObjectType(models.TextChoices):
        """Тип объекта реестра (§7.2).

        Не путать с ``object_type`` К0-a (§3.1) — там тип объекта проекта
        (``residential``/``public``/…); имя совпадает, множества разные.
        """

        BACKLOG_ITEM = 'backlog_item', 'Задача бэклога'
        INCREMENT = 'increment', 'Предъявляемый комплект'
        PRESENTATION = 'presentation', 'Предъявление'
        ISSUE = 'issue', 'Замечание'
        TASK = 'task', 'Задание'
        RFI = 'rfi', 'Запрос информации (RFI)'
        RELEASE_STAGE = 'release_stage', 'Этап выпуска'
        ASSIGNMENT = 'assignment', 'Задание сверху'

    id = models.BigAutoField(primary_key=True, verbose_name='ID')
    project = models.ForeignKey(
        'storage.Project',
        on_delete=models.CASCADE,
        related_name='spine_external_ids',
        verbose_name='Проект',
    )
    source = models.CharField(max_length=20, verbose_name='Сторона-владелец ID')
    external_id = models.CharField(max_length=100, verbose_name='Внешний ID')
    object_type = models.CharField(
        max_length=30,
        choices=ObjectType.choices,
        verbose_name='Тип объекта реестра',
    )
    object_id = models.CharField(
        max_length=64,
        verbose_name='PK объекта (строкой)',
    )
    payload_version = models.CharField(
        max_length=80,
        verbose_name='Версия факта',
    )
    payload_hash = models.CharField(
        max_length=64,
        verbose_name='SHA-256 канонического JSON факта',
    )
    # Значение заголовка Idempotency-Key: диагностика повторов (§7.3).
    # Отсутствие заголовка не отвергается (совместимость 4A–4D), поэтому
    # пустая строка — легальное состояние, а не «нет данных».
    call_key = models.CharField(
        max_length=120,
        blank=True,
        default='',
        verbose_name='Ключ идемпотентности',
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Активная версия',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создана')
    superseded_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Закрыта (заменена новой версией)',
    )

    class Meta:
        # Имя таблицы зафиксировано §7.2 дословно: ``spine_external_id``.
        # Без ``db_table`` Django собрал бы ``storage_spineexternalid``.
        db_table = 'spine_external_id'
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['project', 'source', 'external_id'],
                condition=models.Q(is_active=True),
                name='uniq_spine_external_id_active',
            ),
            models.UniqueConstraint(
                fields=['project', 'source', 'external_id', 'payload_version'],
                name='uniq_spine_external_id_version',
            ),
        ]
        indexes = [
            models.Index(
                fields=['project', 'object_type', 'external_id'],
                name='spine_ext_otype_idx',
            ),
        ]
        verbose_name = 'Реестр external_id'
        verbose_name_plural = 'Реестр external_id'

    def __str__(self):
        return (
            f'{self.source}:{self.external_id}'
            f' → {self.object_type}#{self.object_id}'
            f' @{self.payload_version}{"" if self.is_active else " (закрыта)"}'
        )
