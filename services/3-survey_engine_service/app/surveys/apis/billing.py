"""Read-only tenant invoices. Plan and simulated ledger writes require platform admin."""
import re

from django.conf import settings
from django.db import transaction
from django.urls import path
from rest_framework import serializers as s
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from ..models import AuditEvent, Subscription, Settlement
from ..services.billing import Plan, invoice, period_for, record_usage
from .access import organization_member


MONTH = r'[0-9]{4}-(?:0[1-9]|1[012])'


def access(request):
    member = organization_member(request)
    if member.role != 'admin' or (request.method != 'GET' and not request.user.is_superuser):
        raise PermissionDenied()
    return member.tenant_id


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def billing(request):
    tenant = access(request)
    controls = {
        'can_manage': request.user.is_superuser,
        'can_simulate': request.user.is_superuser and getattr(settings, 'BILLING_SIMULATION', False),
    }
    headers = {'Cache-Control': 'private, no-store'}
    requested = request.query_params.get('period')
    if requested is not None and not re.fullmatch(MONTH, requested):
        raise ValidationError('Invalid period.')
    account = Subscription.objects.select_for_update().filter(pk=tenant).first()
    if request.method == 'PUT':
        plan = Plan(data=request.data)
        plan.is_valid(raise_exception=True)
        data = dict(plan.validated_data)
        version = data.pop('version')
        if version != (account.version if account else 0):
            return Response({'detail': 'Stale plan version.'}, status=409)
        data['terms'] = dict(plan.data['terms'])
        if account is None:
            account, created = Subscription.objects.get_or_create(pk=tenant, defaults=data)
            if not created:
                return Response({'detail': 'Plan already exists.'}, status=409)
        else:
            for field, value in data.items():
                setattr(account, field, value)
            account.version += 1
            account.save()
        AuditEvent.objects.create(tenant_id=tenant, action='billing.plan', user=request.user,
                                  object_id=str(account.version), detail=Plan(account).data)
    if not account:
        return Response({'plan': None, **controls}, headers=headers)
    current = period_for(account)
    return Response({**Plan(account).data, **controls, 'current_period': current,
                     'invoice': invoice(account, requested or current)}, headers=headers)


class Event(s.Serializer):
    event = s.CharField(max_length=128)
    period = s.RegexField('^' + MONTH + '$')
    currency = s.RegexField(r'^[A-Z]{3}$')
    amount = s.DecimalField(24, 4, min_value=0)
    reversal = s.CharField(max_length=128, required=False)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def simulate(request):
    tenant = access(request)
    if not getattr(settings, 'BILLING_SIMULATION', False):
        raise PermissionDenied()
    data = Event(data=request.data)
    data.is_valid(raise_exception=True)
    fields = dict(data.validated_data)
    ref = fields.pop('reversal', None)
    account = Subscription.objects.select_for_update().filter(pk=tenant).first()
    if not account or not fields['amount']:
        raise ValidationError('Subscription and positive amount required.')
    rows = Settlement.objects.filter(account=account)
    original = None
    if ref:
        original = rows.filter(event=ref, reversal_of=None, amount=fields['amount'],
                               currency=fields['currency'], period=fields['period']).first()
        if not original or rows.filter(reversal_of=original).exclude(event=fields['event']).exists():
            return Response({'detail': 'Missing or reversed payment.'}, status=409)
        fields['amount'] *= -1
    event = fields.pop('event')
    fields['reversal_of'] = original
    row, created = rows.get_or_create(account=account, event=event, defaults=fields)
    if any(getattr(row, key) != value for key, value in fields.items()):
        return Response({'detail': 'Event mismatch.'}, status=409)
    return Response({'id': row.pk}, status=201 if created else 200)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def service(request):
    tenant = access(request)
    if not isinstance(request.data, dict) or request.data.get('resource') not in ('consulting','design','sampling'):
        raise ValidationError('Unknown service.')
    operation = s.CharField(max_length=128).run_validation(request.data.get('operation'))
    entry = record_usage(tenant, request.data['resource'], operation)
    if not entry:
        raise ValidationError('Subscription required.')
    return Response({'id': entry.pk, 'amount': str(entry.amount)})


urlpatterns = [path('', billing), path('simulate/', simulate), path('services/', service)]
