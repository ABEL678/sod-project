"""Модели кэша результатов сверки (S-32, FR-12).

Хранилище — обычные таблицы БД (без Redis/новых зависимостей):
- ``CacheGeneration`` — версионируемые generation-токены областей
  (права, проект/документ, скилл, должность, замечание, внутренний корпус).
  Токен входит в канонический ключ; смена токена делает старые ключи
  недостижимыми (защита от гонки «вычисление → инвалидация → запись»).
- ``VerificationCacheEntry`` — безопасный результат/метаданные сверки:
  статус, цитата, конфликты, ссылки на версии. Сырой ответ LLM, промпт,
  ключи и ПД не хранятся (FR-9); запись — только то, что уже сохранено в
  ``Finding`` (цитата/реквизиты/статус) либо производные метаданные.
"""

from __future__ import annotations

from django.db import models


class CacheGeneration(models.Model):
    """Токен поколения области кэша; входит в канонический ключ."""

    name = models.CharField(max_length=128, unique=True, verbose_name='Область кэша')
    token = models.CharField(max_length=64, verbose_name='Токен поколения')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Поколение кэша'
        verbose_name_plural = 'Поколения кэша'
        ordering = ['name']

    def __str__(self) -> str:
        return f'{self.name}={self.token[:8]}'


class VerificationCacheEntry(models.Model):
    """Запись кэша результата сверки (без сырого ответа LLM/промпта/ПД)."""

    key = models.CharField(max_length=64, unique=True, verbose_name='Канонический ключ SHA-256')
    kind = models.CharField(max_length=32, db_index=True, verbose_name='Вид результата')
    company_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    project_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    document_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    issue_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    skill_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    position_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    access_scope = models.CharField(
        max_length=64, blank=True, default='', verbose_name='Отпечаток прав доступа',
    )
    payload = models.JSONField(
        default=dict, blank=True, verbose_name='Безопасный результат/метаданные',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True, verbose_name='Срок действия')
    hit_count = models.PositiveIntegerField(default=0, verbose_name='Попаданий в кэш')
    last_hit_at = models.DateTimeField(null=True, blank=True, verbose_name='Последнее попадание')

    class Meta:
        verbose_name = 'Запись кэша сверки'
        verbose_name_plural = 'Записи кэша сверки'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(
                fields=['kind', 'expires_at'],
                name='institute_cache_kind_exp_idx',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.kind}:{self.key[:12]} (expires {self.expires_at:%Y-%m-%d %H:%M})'
