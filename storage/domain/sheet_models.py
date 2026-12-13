"""Листы документа как сущность — Ф2.1, R20 (решение владельца №5).

Форма 10 (таблица регистрации изменений, прил. М ГОСТ Р 21.101-2026) пять
граф отдавала прочерком, потому что листов в модели не было: состав
изменений хранился свободным текстом ``ChangeSetEntry.affected_sheets``
(«листы 3, 7–9»), а модель прямо оставляла долг — «строгая валидация
номеров появится, когда листы станут сущностью». Здесь этот долг
закрывается двумя моделями и ничем больше:

1. :class:`DocumentSheet` — **реестр листов документа**: номер листа и его
   наименование. Лист принадлежит документу (``Document`` уже связан с
   проектом и разделом), а не проекту/разделу/комплекту напрямую: комплект
   (``waves.Increment``) ссылается на версии документов, а не на листы
   (реестр рисков R-Н2 ТЗ 4.0).
2. :class:`VersionSheetChange` — **что произошло с листом в версии**:
   изменён / заменён / новый / аннулирован. Это ровно четыре графы формы 10,
   которые раньше печатались прочерком; «Всего листов в док.» считается по
   реестру.

Режим реестра (Р20-v2, решение владельца 16.12.2026). Пакет R20 вёл реестр
листов «общим на документ всегда» — это оказалось неверно. Правила:

- документ **«На согласовании»** — реестр **общий на документ**
  (``DocumentSheet.version = NULL``);
- документ **ранее утверждён** (``approved``/``archived``) и в него вносятся
  изменения — реестр **свой у каждой такой версии** (``version`` задан);
- документ **«В работе»** (рабочие версии) — реестр **не ведётся**, формы
  9 и 10 не формируются.

Режим вычисляет ``storage/domain/services/sheet_registry_policy.py``;
модель хранит только область строки. Чего эти модели сознательно не делают:
привязки листа к комплекту и автоматического разбора PDF (вопросы к
владельцу — ``_analysis/sod_r20_sheets_v2.md``).
"""

from django.db import models

# Границы номера листа — единственный источник для сервиса, модели и
# миграции. Нижняя — листы нумеруются с 1; верхняя — разумный предел
# ``PositiveIntegerField`` для номера листа тома (ГОСТ не ограничивает, но
# опечатка в 10^9 — это ошибка ввода, а не лист).
SHEET_NUMBER_MIN = 1
SHEET_NUMBER_MAX = 9999


class DocumentSheet(models.Model):
    """Лист документа в реестре листов (номер + наименование)."""

    document = models.ForeignKey(
        'storage.Document',
        on_delete=models.CASCADE,
        related_name='sheets',
        verbose_name='Документ',
    )
    # Р20-v2 (решение владельца 16.12.2026): реестр листов ведётся в двух
    # режимах, и это решает ОБЛАСТЬ строки, а не отдельная таблица:
    #
    # - ``version IS NULL`` — **общий реестр документа**: документ в статусе
    #   «На согласовании» (``Document.STATE_SHARED``), реестр один на документ;
    # - ``version`` задан — **свой реестр версии**: документ ранее утверждён
    #   (``approved``/``archived``) и в него вносится изменение, у каждой
    #   такой версии свой состав листов.
    #
    # Режим вычисляет домен (``services/sheet_registry_policy.py``), модель
    # хранит только область. Для документов «В работе» реестр не ведётся
    # вовсе — строк не создаётся.
    version = models.ForeignKey(
        'storage.DocumentVersion',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='sheets',
        verbose_name='Версия документа (реестр версии)',
    )
    number = models.PositiveIntegerField(verbose_name='Номер листа')
    title = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name='Наименование листа',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата создания',
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name='Дата изменения',
    )

    class Meta:
        verbose_name = 'Лист документа'
        verbose_name_plural = 'Листы документа'
        ordering = ('document_id', 'number')
        constraints = [
            # Два частичных уникальных ключа вместо одного: номер уникален
            # внутри своей области — в общем реестре документа и, отдельно,
            # в реестре каждой версии. Один общий ключ запрещал бы версии
            # иметь лист №3, если он уже есть в общем реестре документа.
            models.UniqueConstraint(
                fields=('document', 'number'),
                condition=models.Q(version__isnull=True),
                name='uniq_document_sheet_number',
            ),
            models.UniqueConstraint(
                fields=('version', 'number'),
                condition=models.Q(version__isnull=False),
                name='uniq_version_sheet_number',
            ),
            models.CheckConstraint(
                condition=models.Q(
                    number__gte=SHEET_NUMBER_MIN,
                    number__lte=SHEET_NUMBER_MAX,
                ),
                name='document_sheet_number_bounds',
            ),
        ]
        indexes = [
            models.Index(
                fields=('document', 'number'),
                name='document_sheet_doc_number_idx',
            ),
        ]

    def __str__(self):
        return f'лист {self.number} — {self.document.code}'


class VersionSheetChange(models.Model):
    """Изменение листа в версии документа (четыре графы формы 10)."""

    class Kind(models.TextChoices):
        CHANGED = 'changed', 'Листы изменённые'
        REPLACED = 'replaced', 'Листы заменённые'
        NEW = 'new', 'Листы новые'
        ANNULLED = 'annulled', 'Листы аннулированные'

    version = models.ForeignKey(
        'storage.DocumentVersion',
        on_delete=models.CASCADE,
        related_name='sheet_changes',
        verbose_name='Версия документа',
    )
    # RESTRICT (а не PROTECT): лист, попавший в изменения версии, — часть
    # истории формы 10, в одиночку он не удаляется (сервис ``delete_sheet``
    # отказывает раньше и с понятным текстом). Но при удалении документа
    # (очистка корзины, удаление раздела/проекта, админка) лист и эта строка
    # уходят одним каскадом: PROTECT бросал бы ``ProtectedError`` даже там,
    # где ограничение соблюдено, — RESTRICT разрешает удаление, если
    # ссылающаяся строка удаляется в той же операции (аудит R20, B-1).
    sheet = models.ForeignKey(
        'storage.DocumentSheet',
        on_delete=models.RESTRICT,
        related_name='version_changes',
        verbose_name='Лист',
    )
    kind = models.CharField(
        max_length=10,
        choices=Kind.choices,
        verbose_name='Характер изменения',
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Дата записи',
    )

    class Meta:
        verbose_name = 'Изменение листа в версии'
        verbose_name_plural = 'Изменения листов в версиях'
        ordering = ('version_id', 'kind', 'sheet__number')
        # Один лист — одно значение в версии: лист не может быть одновременно
        # «изменённым» и «заменённым».
        constraints = [
            models.UniqueConstraint(
                fields=('version', 'sheet'),
                name='uniq_version_sheet_change',
            ),
        ]

    def __str__(self):
        return f'{self.get_kind_display()}: лист {self.sheet_id}'
