"""S-35: management command кадрового контура/аттестации.

Примеры:
    python manage.py institute_attestation --periodic --company-id 1
    python manage.py institute_attestation --grant-id 5 --reattestate --actor admin
    python manage.py institute_attestation --grant-id 5 --rollback --actor admin --reason "регресс v2"

Команда не вызывает LLM и не подделывает PASS: она читает только EvalRun
S-35a/каталог и обновляет циклы/выдачи по правилам S-35.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from institute.domain import attestation as fsm
from institute.domain.models import SkillGrant
from institute.domain.services import attestation as attestation_services


class Command(BaseCommand):
    help = 'S-35: регламентное реаттестование, реаттестация и откат выдачи.'

    def add_arguments(self, parser):
        parser.add_argument('--periodic', action='store_true', help='Реаттестовать просроченные active-выдачи.')
        parser.add_argument('--period-days', type=int, default=None, help='Период регламентного реаттестования, дней.')
        parser.add_argument('--grant-id', type=int, default=None, help='ID выдачи SkillGrant.')
        parser.add_argument('--reattestate', action='store_true', help='Реаттестовать выдачу --grant-id.')
        parser.add_argument('--rollback', action='store_true', help='Откатить выдачу --grant-id на предыдущую версию.')
        parser.add_argument('--company-id', type=int, default=None, help='Ограничить компанией.')
        parser.add_argument('--actor', default='', help='Username человека-администратора (admin/gip).')
        parser.add_argument('--reason', default='', help='Причина/основание.')
        parser.add_argument('--idempotency-key', default=None, help='Ключ идемпотентности цикла.')
        parser.add_argument('--use-current-evidence', action='store_true',
                            help='Для периодического: принять текущий PASS (без требования свежего прогона).')

    def _actor(self, username: str):
        if not username:
            return None
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f'Пользователь {username!r} не найден.')
        return user

    def handle(self, *args, **options):
        actor = self._actor(options['actor'])
        actions = sum(bool(options[key]) for key in ('periodic', 'reattestate', 'rollback'))
        if actions != 1:
            raise CommandError('Укажите ровно одно действие: --periodic, --reattestate или --rollback.')
        try:
            if options['periodic']:
                results = attestation_services.run_periodic_reattestation(
                    period_days=options['period_days'], actor=actor,
                    company_id=options['company_id'],
                    require_fresh=not options['use_current_evidence'],
                    reason=options['reason'],
                )
                self.stdout.write(
                    f'S-35 periodic: обработано {len(results)}; '
                    f'passed={sum(1 for r in results if r.passed)}; '
                    f'blocked={sum(1 for r in results if not r.passed)}.'
                )
                return
            grant_id = options['grant_id']
            if grant_id is None:
                raise CommandError('Для --reattestate/--rollback нужен --grant-id.')
            grant = SkillGrant.objects.select_related('position', 'skill').filter(pk=grant_id).first()
            if grant is None:
                raise CommandError(f'SkillGrant #{grant_id} не найден.')
            if options['rollback']:
                if actor is None:
                    raise CommandError('Для отката нужен --actor (admin/gip).')
                restored = attestation_services.rollback_grant(
                    grant, actor=actor, reason=options['reason'],
                )
                self.stdout.write(
                    f'S-35 rollback: grant #{grant.pk} → #{restored.pk} '
                    f'({restored.skill.code} v{restored.skill.version}) active.'
                )
                return
            result = attestation_services.reattestate(
                grant, actor=actor,
                trigger=fsm.TRIGGER_PERIODIC if options['period_days'] else fsm.TRIGGER_MANUAL,
                reason=options['reason'], idempotency_key=options['idempotency_key'],
                require_fresh=not options['use_current_evidence'],
            )
            self.stdout.write(
                f'S-35 reattestate grant #{grant.pk}: {result.status}; '
                f'passed={result.passed}; reasons={"; ".join(result.reasons) or "-"}'
            )
        except ValidationError as exc:
            raise CommandError(str(exc)) from exc
