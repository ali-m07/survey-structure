"""Subscription changes and usage serialize on the tenant account, never globally."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import transaction
from django.db.models import Sum, Count
from django.utils import timezone
from rest_framework import serializers as s
from rest_framework.exceptions import PermissionDenied, ValidationError

from ..models import AuditEvent, Subscription, UsageEntry, Settlement


class Terms(s.Serializer):
    currency = s.RegexField(r'^[A-Z]{3}$')
    zone = s.CharField(default='UTC', max_length=80)
    rounding = s.ChoiceField(choices=['half_up', 'half_even'], default='half_up')
    places = s.IntegerField(min_value=0, max_value=4, default=2)
    tax = s.DecimalField(7, 4, min_value=0, max_value=100, default=Decimal(0))
    discount = s.DecimalField(7, 4, min_value=0, max_value=100, default=Decimal(0))
    soft = s.IntegerField(min_value=1, required=False)
    hard = s.IntegerField(min_value=1, required=False)
    rates = s.DictField(child=s.DecimalField(12, 4, min_value=0))

    def validate(self, data):
        try:
            ZoneInfo(data['zone'])
        except (ValueError, ZoneInfoNotFoundError):
            raise ValidationError('Invalid timezone.')
        if set(data['rates']) - {'submission', 'consulting', 'design', 'sampling'}:
            raise ValidationError('Unknown resource.')
        if data.get('soft', 0) > data.get('hard', float('inf')):
            raise ValidationError('Invalid thresholds.')
        return data


class Plan(s.Serializer):
    plan = s.CharField(max_length=64)
    version = s.IntegerField(min_value=0)
    state = s.ChoiceField(choices=['trial', 'active', 'suspended'])
    trial_until = s.DateTimeField(default=None, allow_null=True)
    terms = Terms()

    def validate(self, data):
        if data['state'] == 'trial' and (not data['trial_until'] or data['trial_until'] <= timezone.now()):
            raise ValidationError('Future trial end required.')
        return data


def period_for(account):
    return timezone.localtime(timezone.now(), ZoneInfo(account.terms['zone'])).strftime('%Y-%m')


@transaction.atomic
def record_usage(tenant, resource, operation):
    account = Subscription.objects.select_for_update().filter(pk=tenant).first()
    if not account:
        return None
    key = dict(account=account, resource=resource, operation=operation)
    existing = UsageEntry.objects.filter(**key).first()
    if existing:
        return existing
    terms = account.terms
    if (resource not in terms['rates'] or account.state == 'suspended' or
            (account.state == 'trial' and account.trial_until <= timezone.now())):
        raise PermissionDenied('Resource unavailable.')
    period = period_for(account)
    if resource == 'submission' and ('hard' in terms or 'soft' in terms):
        count = UsageEntry.objects.filter(account=account, period=period, resource=resource).count()
        if 'hard' in terms and count >= terms['hard']:
            raise PermissionDenied('Response allowance exhausted.')
        if count + 1 == terms.get('soft'):
            AuditEvent.objects.create(tenant_id=tenant, action='billing.soft_limit',
                                      object_id=period, detail={'count': count + 1})
    rate = Decimal(terms['rates'][resource]) if account.state == 'active' else Decimal(0)
    cost = rate * (1 - Decimal(terms['discount']) / 100) * (1 + Decimal(terms['tax']) / 100)
    mode = ROUND_HALF_UP if terms['rounding'] == 'half_up' else ROUND_HALF_EVEN
    amount = cost.quantize(Decimal(1).scaleb(-terms['places']), rounding=mode)
    return UsageEntry.objects.create(**key, period=period, version=account.version,
                                     amount=amount, currency=terms['currency'])


def invoice(account, period):
    usage = UsageEntry.objects.filter(account=account, period=period)
    lines = list(usage.values('currency', 'version', 'resource').annotate(
        quantity=Count('id'), total=Sum('amount')).order_by('currency', 'version', 'resource'))
    balances = {}
    for row in lines:
        code = row['currency']
        balances[code] = balances.get(code, 0) + row['total']
        row['total'] = str(row['total'])
    payments = Settlement.objects.filter(account=account, period=period)
    for row in payments.values('currency').annotate(total=Sum('amount')):
        code = row['currency']
        balances[code] = balances.get(code, 0) - row['total']
    return {'period': period, 'lines': lines, 'balance': {k: str(v) for k, v in balances.items()},
            'soft_limit_reached': bool(account.terms.get('soft') and
                usage.filter(resource='submission').count() >= account.terms['soft'])}
