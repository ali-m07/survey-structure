"""Billing endpoints (X-13), mounted under ``/api/v1/survey/billing/...``.

Permission mapping: reads require organization membership; plan/subscription
mutations, invoice generation, refunds and admin suspend/reactivate require
``manage_members``. The mock pay endpoint requires membership only (it is
idempotent and charges nothing). ``BILLING_DISABLED=true`` makes pay return
503 with an honest message while usage metering keeps recording.

Entitlement enforcement example: the usage endpoint resolves
``entitlement(tenant, 'billing.usage')`` — a denied key answers 403 — which
is the pattern product code should follow for every metered feature.
"""
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status as http
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import Invoice, Plan, UsageAlert, UsageEvent
from app.surveys.services import billing as service
from .access import organization_member, require_org_permission, tenant

PAGE_SIZE = 50


def _page(request, total):
    try:
        page = int(request.query_params.get('page', 1))
    except (TypeError, ValueError):
        raise ValidationError({'page': 'Page must be a positive integer.'})
    if page < 1:
        raise ValidationError({'page': 'Page must be a positive integer.'})
    return (page - 1) * PAGE_SIZE


def _plan_payload(plan):
    return {
        'id': plan.pk, 'code': plan.code, 'name': plan.name,
        'price_monthly': str(plan.price_monthly), 'currency': plan.currency,
        'entitlements': plan.entitlements, 'version': plan.version,
        'is_public': plan.is_public, 'created_at': plan.created_at.isoformat(),
    }


def _subscription_payload(subscription):
    return {
        'tenant_id': subscription.tenant_id, 'plan': _plan_payload(subscription.plan),
        'status': subscription.status,
        'period_start': subscription.period_start.isoformat(),
        'period_end': subscription.period_end.isoformat(),
        'trial_ends_at': subscription.trial_ends_at.isoformat() if subscription.trial_ends_at else None,
        'cancelled_at': subscription.cancelled_at.isoformat() if subscription.cancelled_at else None,
        'updated_at': subscription.updated_at.isoformat(),
    }


def _invoice_payload(invoice):
    return {
        'id': invoice.pk, 'number': invoice.number, 'status': invoice.status,
        'period_start': invoice.period_start.isoformat(),
        'period_end': invoice.period_end.isoformat(),
        'amount': str(invoice.amount), 'currency': invoice.currency,
        'lines': invoice.lines, 'issued_at': invoice.issued_at.isoformat() if invoice.issued_at else None,
        'created_at': invoice.created_at.isoformat(),
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def plans(request):
    """List the tenant's public plans (plus its private catalog rows)."""
    member = organization_member(request)
    rows = Plan.objects.filter(tenant_id=member.tenant_id).order_by('code', '-version', '-id')
    if request.query_params.get('public') == '1':
        rows = rows.filter(is_public=True)
    latest = {}
    for plan in rows:
        latest.setdefault(plan.code, plan)
    return Response({'count': len(latest), 'results': [
        _plan_payload(plan) for plan in latest.values()]})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def subscription(request):
    """Current subscription; deferred downgrades are applied on read."""
    member = organization_member(request)
    service.apply_pending_changes(member.tenant_id)
    row = service._subscription(member.tenant_id)
    if row is None:
        return Response({'subscription': None})
    return Response({'subscription': _subscription_payload(row)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def subscription_change(request):
    """Change plan: upgrades apply immediately, downgrades at period end (no proration)."""
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    data = request.data if isinstance(request.data, dict) else {}
    row, outcome = service.change_plan(member.tenant_id, str(data.get('plan_code') or ''))
    return Response({'subscription': _subscription_payload(row), 'outcome': outcome})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def subscription_cancel(request):
    """Cancel: access continues until period end; nothing is deleted."""
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    row = service.cancel_subscription(member.tenant_id)
    return Response({'subscription': _subscription_payload(row)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def subscription_admin(request):
    """Admin suspend/reactivate (``{status: suspended|active}``)."""
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    data = request.data if isinstance(request.data, dict) else {}
    row = service.set_subscription_status(member.tenant_id, data.get('status'))
    return Response({'subscription': _subscription_payload(row)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def usage(request):
    """Record one usage event (idempotent per ``(tenant, entry_key)``).

    This admin endpoint exists so the metering contract is testable; product
    code integrates by calling ``services.billing.record_usage`` in one line
    per billable action. An optional ``limit_key`` evaluates the plan's
    ``{soft, hard}`` limit atomically (soft crossing writes one alert per
    period; hard denial records nothing and answers 409).
    """
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    data = request.data if isinstance(request.data, dict) else {}
    if not service.entitlement(member.tenant_id, 'billing.usage'):
        return Response(
            {'detail': 'The current plan does not include usage recording.',
             'entitlement': 'billing.usage'},
            status=http.HTTP_403_FORBIDDEN)
    event, created, limit = service.record_usage_limited(
        member.tenant_id, str(data.get('source') or ''), str(data.get('operation') or ''),
        str(data.get('entry_key') or ''), limit_key=data.get('limit_key'),
        quantity=data.get('quantity', 1), amount=data.get('amount', 0))
    body = {
        'id': event.pk, 'source': event.source, 'operation': event.operation,
        'entry_key': event.entry_key, 'quantity': str(event.quantity),
        'amount': str(event.amount), 'created': created,
    }
    if data.get('limit_key'):
        body['limit'] = limit
    return Response(body, status=201 if created else 200)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def usage_events(request):
    member = organization_member(request)
    rows = UsageEvent.objects.filter(tenant_id=member.tenant_id).order_by('-id')
    offset = _page(request, rows.count())
    return Response({'count': rows.count(), 'results': [{
        'id': r.pk, 'source': r.source, 'operation': r.operation,
        'entry_key': r.entry_key, 'quantity': str(r.quantity), 'amount': str(r.amount),
        'created_at': r.created_at.isoformat()} for r in rows[offset:offset + PAGE_SIZE]]})


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def invoices(request):
    if request.method == 'GET':
        member = organization_member(request)
        rows = Invoice.objects.filter(tenant_id=member.tenant_id).order_by('-id')
        offset = _page(request, rows.count())
        return Response({'count': rows.count(), 'results': [
            _invoice_payload(i) for i in rows[offset:offset + PAGE_SIZE]]})
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    data = request.data if isinstance(request.data, dict) else {}
    invoice = service.generate_invoice(
        member.tenant_id, _date(data.get('period_start'), 'period_start'),
        _date(data.get('period_end'), 'period_end'))
    return Response(_invoice_payload(invoice), status=201)


def _date(value, field):
    if not isinstance(value, str):
        raise ValidationError({field: 'Provide a date as YYYY-MM-DD.'})
    from datetime import date
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError({field: 'Provide a date as YYYY-MM-DD.'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def invoice_pay(request, pk):
    """Mock pay: idempotent per ``idempotency_key``; no network, no real charge."""
    member = organization_member(request)
    invoice = get_object_or_404(Invoice, pk=pk, tenant_id=member.tenant_id)
    if service.billing_disabled():
        return Response(
            {'detail': 'Billing is disabled on this self-hosted instance; '
                       'invoices are recorded but payments are not accepted.',
             'billing_disabled': True},
            status=http.HTTP_503_SERVICE_UNAVAILABLE)
    data = request.data if isinstance(request.data, dict) else {}
    payment, created = service.pay_invoice(invoice, data.get('idempotency_key'))
    invoice.refresh_from_db()
    return Response({
        'payment': {
            'id': payment.pk, 'provider': payment.provider,
            'provider_ref': payment.provider_ref, 'amount': str(payment.amount),
            'status': payment.status, 'idempotency_key': payment.idempotency_key,
        },
        'invoice': {'id': invoice.pk, 'status': invoice.status},
        'created': created,
    }, status=201 if created else 200)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def invoice_refund(request, pk):
    """Refund: captured payments move to ``refunded`` (compensating, idempotent)."""
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    invoice = get_object_or_404(Invoice, pk=pk, tenant_id=member.tenant_id)
    service.refund_invoice(invoice)
    invoice.refresh_from_db()
    return Response({'invoice': {'id': invoice.pk, 'status': invoice.status}})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def alerts(request):
    member = organization_member(request)
    rows = UsageAlert.objects.filter(tenant_id=member.tenant_id).order_by('-id')
    offset = _page(request, rows.count())
    return Response({'count': rows.count(), 'results': [{
        'id': r.pk, 'kind': r.kind, 'message': r.message,
        'period_start': r.period_start.isoformat(),
        'created_at': r.created_at.isoformat()} for r in rows[offset:offset + PAGE_SIZE]]})
