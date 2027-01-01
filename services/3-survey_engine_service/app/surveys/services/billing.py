"""Billing and subscription service (X-13).

Contracts:

* ``entitlement(tenant_id, key)`` is the server-side gate. Resolution:
  ``active``/``trialing`` (and ``cancelled`` before ``period_end``) resolve
  the plan's entitlements; ``past_due`` or an expired period keeps only the
  read-only keys in ``READ_ENTITLEMENT_KEYS``; ``suspended`` (or a
  cancelled subscription past its period end) resolves nothing. The gate is
  enforced inside the billing endpoints themselves (see ``apis/billing.py``).
* ``record_usage`` is idempotent per ``(tenant, entry_key)``: a retry
  returns the existing row and never double counts. Product code integrates
  at this single point (the admin ``POST /billing/usage/`` endpoint exists
  so the contract is testable).
* ``check_limit`` evaluates ``{soft, hard}`` limit objects stored in
  ``Plan.entitlements``. ``record_usage_limited`` serializes the count+insert
  on the subscription row with ``select_for_update`` so two sequential
  requests at the hard boundary cannot both pass.
* ``generate_invoice`` uses Decimal math and quantizes to 0.01 with
  ROUND_HALF_UP only at generation; it is idempotent per
  (tenant, period) — a second call raises ValidationError (409).
* The payment provider is a mock: no network calls, no real charges.
  ``BILLING_DISABLED=true`` makes the pay endpoint return 503 while usage
  metering keeps recording.
* Plan changes: an upgrade takes effect immediately (new period starts at
  change time, no proration — deliberately not implemented in this slice);
  a downgrade is stored as a ``PlanChange`` row applied at ``period_end``
  when a read calls ``apply_pending_changes``. Cancel keeps access until
  ``period_end``. Data retention: nothing is deleted on plan change,
  downgrade or cancellation — the existing export endpoints remain the
  owner's export path after expiry.
"""
import calendar
import secrets
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import Invoice, PaymentRecord, Plan, PlanChange, Subscription, UsageAlert, UsageEvent

TWO_PLACES = Decimal('0.01')
# Entitlements that survive a past-due or expired subscription (read-only access).
READ_ENTITLEMENT_KEYS = frozenset({'view_analytics', 'view_responses', 'export'})
INVOICE_CURRENCIES = ('IRT', 'USD', 'EUR')


def billing_disabled():
    """Self-hosted kill switch: pay endpoints 503, metering keeps recording."""
    return bool(getattr(settings, 'BILLING_DISABLED', False))


def _today():
    return timezone.localdate()


def _add_month(day):
    """One calendar month after ``day`` (clamped to the month length)."""
    month, year = day.month + 1, day.year
    if month > 12:
        month, year = 1, year + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _subscription(tenant_id):
    return Subscription.objects.filter(tenant_id=tenant_id).select_related('plan').first()


def entitlement(tenant_id, key):
    """Resolve one entitlement key for a tenant; ``False`` means denied."""
    subscription = _subscription(tenant_id)
    if subscription is None:
        return False
    today = _today()
    expired = subscription.period_end < today
    if subscription.status == 'suspended':
        return False
    if subscription.status == 'cancelled':
        return not expired and _plan_allows(subscription, key)
    if subscription.status == 'past_due' or expired:
        return key in READ_ENTITLEMENT_KEYS and _plan_allows(subscription, key)
    return _plan_allows(subscription, key)


def _plan_allows(subscription, key):
    value = (subscription.plan.entitlements or {}).get(key)
    return bool(value) or isinstance(value, dict)


def _limit_rule(subscription, key):
    """The ``{soft, hard}`` limit object for ``key`` or ``None``."""
    value = (subscription.plan.entitlements or {}).get(key)
    if isinstance(value, dict) and 'hard' in value:
        return value
    return None


def check_limit(tenant_id, key, current_count):
    """Evaluate a ``{soft, hard}`` limit against the current count.

    ``current_count`` includes the request being evaluated: the request is
    allowed while ``current_count <= hard``. ``soft_exceeded`` is true once
    the count reaches the soft bound. Callers that count and insert in one
    transaction (``record_usage_limited``) hold the subscription row lock,
    so two sequential requests at the hard boundary cannot both pass.
    """
    subscription = _subscription(tenant_id)
    if subscription is None:
        return {'allowed': False, 'soft_exceeded': False}
    rule = _limit_rule(subscription, key)
    if rule is None:
        return {'allowed': _plan_allows(subscription, key), 'soft_exceeded': False}
    hard, soft = rule.get('hard'), rule.get('soft')
    if isinstance(hard, bool) or not isinstance(hard, int) or hard < 0:
        return {'allowed': _plan_allows(subscription, key), 'soft_exceeded': False}
    allowed = current_count <= hard
    soft_exceeded = isinstance(soft, int) and not isinstance(soft, bool) and current_count >= soft
    return {'allowed': allowed, 'soft_exceeded': soft_exceeded}


def record_usage(tenant_id, source, operation, entry_key, quantity=Decimal('1'), amount=Decimal('0')):
    """Idempotent metering: ``(tenant, entry_key)`` counts once.

    Returns ``(event, created)``; a retry with the same key returns the
    existing row (``created=False``) and never double counts. Product code
    integrates here — one call per billable action with a caller-supplied
    stable ``entry_key``.
    """
    for field, value in (('source', source), ('operation', operation), ('entry_key', entry_key)):
        if not isinstance(value, str) or not value.strip() or len(value) > 100:
            raise ValidationError({field: 'Provide a value of up to 100 characters.'})
    quantity = _decimal(quantity, 'quantity', Decimal('0'), Decimal('99999999.99'))
    amount = _decimal(amount, 'amount', Decimal('-99999999.99'), Decimal('99999999.99'))
    event, created = UsageEvent.objects.get_or_create(
        tenant_id=tenant_id, entry_key=entry_key,
        defaults={'source': source, 'operation': operation,
                  'quantity': quantity, 'amount': amount},
    )
    return event, created


def _decimal(value, field, low, high):
    if isinstance(value, bool):
        raise ValidationError({field: 'Provide a number.'})
    try:
        number = Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    except Exception:
        raise ValidationError({field: 'Provide a number.'})
    if not number.is_finite() or not low <= number <= high:
        raise ValidationError({field: f'Provide a number between {low} and {high}.'})
    return number


def _period_start(today=None):
    day = today or _today()
    return day.replace(day=1)


def raise_soft_alert(tenant_id, key, count, soft):
    """Write the soft-limit alert once per tenant period per key."""
    period = _period_start()
    UsageAlert.objects.get_or_create(
        tenant_id=tenant_id, period_start=period, kind=key,
        defaults={'message': f'Soft limit reached for {key}: {count} of soft bound {soft}.'},
    )


@transaction.atomic
def record_usage_limited(tenant_id, source, operation, entry_key, limit_key=None,
                         quantity=Decimal('1'), amount=Decimal('0')):
    """Meter one action under a ``{soft, hard}`` limit, atomically.

    The subscription row is locked for the whole count+insert, so the hard
    boundary is never overshot by sequential requests. Returns
    ``(event, created, limit)`` where ``limit`` is the ``check_limit``
    result for the counted request. A denied request records nothing.
    """
    subscription = Subscription.objects.select_for_update().filter(
        tenant_id=tenant_id).select_related('plan').first()
    if subscription is None:
        raise ValidationError({'subscription': 'No subscription for this organization.'})
    event, created = record_usage(tenant_id, source, operation, entry_key, quantity, amount)
    if limit_key is None:
        return event, created, {'allowed': True, 'soft_exceeded': False}
    if not created:
        # Idempotent retry: the request was already counted (and checked).
        return event, False, {'allowed': True, 'soft_exceeded': False}
    count = UsageEvent.objects.filter(tenant_id=tenant_id, source=source).count()
    limit = check_limit(tenant_id, limit_key, count)
    if limit['soft_exceeded']:
        rule = _limit_rule(subscription, limit_key)
        raise_soft_alert(tenant_id, limit_key, count, rule.get('soft') if rule else None)
    if not limit['allowed']:
        # Roll the just-inserted row back: a denied request is not metered.
        event.delete()
        raise ValidationError({limit_key: f'Hard limit reached for {limit_key}.'})
    return event, True, limit


def generate_invoice(tenant_id, period_start, period_end):
    """Issue the invoice for one tenant period (idempotent, Decimal math).

    ``amount`` is the plan's monthly price plus the period's usage amounts,
    quantized to 0.01 with ROUND_HALF_UP only here (display rounding).
    A non-void invoice already covering the period raises ValidationError
    (the API maps it to 409).
    """
    subscription = _subscription(tenant_id)
    if subscription is None:
        raise ValidationError({'subscription': 'No subscription for this organization.'})
    if not isinstance(period_start, date) or not isinstance(period_end, date) \
            or period_end < period_start:
        raise ValidationError({'period': 'Provide a valid period.'})
    existing = Invoice.objects.filter(
        tenant_id=tenant_id, period_start=period_start, period_end=period_end,
    ).exclude(status='void').first()
    if existing is not None:
        raise ValidationError({'invoice': 'An invoice for this period was already issued.',
                              'invoice_id': existing.pk})
    usage = UsageEvent.objects.filter(
        tenant_id=tenant_id, created_at__date__gte=period_start,
        created_at__date__lte=period_end,
    ).values('source', 'operation').annotate(
        events=Count('id'), quantity=Sum('quantity'), amount=Sum('amount')).order_by('source', 'operation')
    lines = [{
        'source': row['source'], 'operation': row['operation'],
        'events': row['events'], 'quantity': str(row['quantity'] or Decimal('0')),
        'amount': str(row['amount'] or Decimal('0')),
    } for row in usage]
    usage_total = sum((Decimal(line['amount']) for line in lines), Decimal('0'))
    amount = (subscription.plan.price_monthly + usage_total).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
    with transaction.atomic():
        # Global sequence keeps `number` unique across tenants invoicing the
        # same period (the unique constraint is the final guard).
        number = f'INV-{period_start:%Y%m}-{Invoice.objects.count() + 1:04d}'
        invoice = Invoice.objects.create(
            tenant_id=tenant_id, subscription=subscription,
            period_start=period_start, period_end=period_end,
            amount=amount, currency=subscription.plan.currency,
            lines=[{'kind': 'plan', 'code': subscription.plan.code,
                    'amount': str(subscription.plan.price_monthly)}] + lines,
            status='issued', issued_at=timezone.now(), number=number,
        )
    return invoice


def pay_invoice(invoice, idempotency_key):
    """Mock capture: idempotent per ``idempotency_key``, no network, no real charge.

    Returns ``(payment, created)``. A replay with the same key returns the
    existing record — never a second charge. Refusing states: a paid or
    refunded invoice replays its captured record.
    """
    if billing_disabled():
        raise ValidationError({'billing': 'Billing is disabled on this self-hosted instance; '
                                         'invoices are recorded but payments are not accepted.'})
    if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 100:
        raise ValidationError({'idempotency_key': 'Provide an idempotency key of up to 100 characters.'})
    existing = PaymentRecord.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        return existing, False
    if invoice.status in ('paid', 'refunded'):
        captured = invoice.payments.filter(status__in=('captured', 'refunded')).first()
        if captured is not None:
            return captured, False
    payment = PaymentRecord.objects.create(
        invoice=invoice, provider='mock', provider_ref=f'mock-{secrets.token_hex(8)}',
        amount=invoice.amount, status='captured', idempotency_key=idempotency_key,
        detail={'note': 'mock provider: no real charge, no network calls'},
    )
    Invoice.objects.filter(pk=invoice.pk).update(status='paid')
    return payment, True


def refund_invoice(invoice):
    """Compensating refund: captured payments become ``refunded`` (idempotent)."""
    payments = list(invoice.payments.filter(status='captured'))
    for payment in payments:
        payment.status = 'refunded'
        payment.save(update_fields=['status'])
    if payments and invoice.status != 'refunded':
        Invoice.objects.filter(pk=invoice.pk).update(status='refunded')
    return invoice


def create_plan(tenant_id, code, name, price_monthly, entitlements=None,
                currency='IRT', is_public=False):
    """Create version 1 of a plan code."""
    if not isinstance(code, str) or not code.strip() or len(code) > 50:
        raise ValidationError({'code': 'Provide a code of up to 50 characters.'})
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValidationError({'name': 'Provide a name of up to 120 characters.'})
    if currency not in INVOICE_CURRENCIES:
        raise ValidationError({'currency': f'Use one of {", ".join(INVOICE_CURRENCIES)}.'})
    price = _decimal(price_monthly, 'price_monthly', Decimal('0'), Decimal('999999.99'))
    if Plan.objects.filter(tenant_id=tenant_id, code=code.strip()).exists():
        raise ValidationError({'code': 'A plan with this code already exists.'})
    return Plan.objects.create(
        tenant_id=tenant_id, code=code.strip(), name=name.strip(),
        price_monthly=price, currency=currency,
        entitlements=_validated_entitlements(entitlements), is_public=bool(is_public),
    )


def _validated_entitlements(entitlements):
    if entitlements in (None, ''):
        return {}
    if not isinstance(entitlements, dict) or len(entitlements) > 100:
        raise ValidationError({'entitlements': 'Provide an object of entitlement keys.'})
    for key, value in entitlements.items():
        if not isinstance(key, str) or not key.strip() or len(key) > 100:
            raise ValidationError({'entitlements': {key: 'Keys must be non-empty strings.'}})
        if isinstance(value, bool):
            continue
        if isinstance(value, dict):
            hard = value.get('hard')
            soft = value.get('soft')
            if isinstance(hard, bool) or not isinstance(hard, int) or hard < 0:
                raise ValidationError({'entitlements': {key: 'hard must be a non-negative integer.'}})
            if soft is not None and (isinstance(soft, bool) or not isinstance(soft, int) or soft < 0):
                raise ValidationError({'entitlements': {key: 'soft must be a non-negative integer.'}})
            continue
        raise ValidationError({'entitlements': {key: 'Use true/false or {soft, hard}.'}})
    return dict(entitlements)


def update_plan(plan, **changes):
    """Edit a plan by creating the next version row; history is never mutated."""
    fields = {'name', 'price_monthly', 'entitlements', 'currency', 'is_public'}
    unknown = set(changes) - fields
    if unknown:
        raise ValidationError({'plan': f'Unknown fields: {", ".join(sorted(unknown))}.'})
    latest = Plan.objects.filter(tenant_id=plan.tenant_id, code=plan.code).order_by('-version').first()
    data = {
        'name': latest.name, 'price_monthly': latest.price_monthly,
        'entitlements': latest.entitlements, 'currency': latest.currency,
        'is_public': latest.is_public,
    }
    if 'name' in changes:
        if not isinstance(changes['name'], str) or not changes['name'].strip() or len(changes['name']) > 120:
            raise ValidationError({'name': 'Provide a name of up to 120 characters.'})
        data['name'] = changes['name'].strip()
    if 'price_monthly' in changes:
        data['price_monthly'] = _decimal(changes['price_monthly'], 'price_monthly',
                                         Decimal('0'), Decimal('999999.99'))
    if 'currency' in changes:
        if changes['currency'] not in INVOICE_CURRENCIES:
            raise ValidationError({'currency': f'Use one of {", ".join(INVOICE_CURRENCIES)}.'})
        data['currency'] = changes['currency']
    if 'entitlements' in changes:
        data['entitlements'] = _validated_entitlements(changes['entitlements'])
    if 'is_public' in changes:
        data['is_public'] = bool(changes['is_public'])
    return Plan.objects.create(
        tenant_id=plan.tenant_id, code=plan.code, version=latest.version + 1, **data)


def apply_pending_changes(tenant_id):
    """Apply due deferred downgrades; called on subscription reads."""
    subscription = _subscription(tenant_id)
    if subscription is None:
        return 0
    due = PlanChange.objects.filter(tenant_id=tenant_id, applied=False,
                                    effective_at__lte=_today()).order_by('effective_at', 'id')
    applied = 0
    for change in due:
        Subscription.objects.filter(pk=subscription.pk).update(plan=change.to_plan)
        change.applied = True
        change.save(update_fields=['applied'])
        subscription.plan = change.to_plan
        applied += 1
    return applied


@transaction.atomic
def change_plan(tenant_id, plan_code):
    """Change the subscription plan.

    An upgrade (higher or equal monthly price) takes effect immediately: the
    plan is swapped and a fresh period starts at change time (no proration —
    deliberately out of scope for this slice). A downgrade is deferred: a
    ``PlanChange`` row schedules the swap at the current ``period_end``,
    applied lazily on the next subscription read.
    """
    subscription = Subscription.objects.select_for_update().filter(
        tenant_id=tenant_id).select_related('plan').first()
    if subscription is None:
        raise ValidationError({'subscription': 'No subscription for this organization.'})
    target = Plan.objects.filter(tenant_id=tenant_id, code=plan_code).order_by('-version').first()
    if target is None:
        raise ValidationError({'plan_code': 'Unknown plan code.'})
    if target.pk == subscription.plan_id:
        return subscription, 'unchanged'
    if target.price_monthly >= subscription.plan.price_monthly:
        today = _today()
        Subscription.objects.filter(pk=subscription.pk).update(
            plan=target, period_start=today, period_end=_add_month(today),
            updated_at=timezone.now())
        subscription.refresh_from_db()
        return subscription, 'upgraded'
    PlanChange.objects.create(
        tenant_id=tenant_id, from_plan=subscription.plan, to_plan=target,
        effective_at=subscription.period_end)
    return subscription, 'downgrade_scheduled'


def cancel_subscription(tenant_id):
    """Cancel at period end: ``cancelled_at`` is set, access continues until ``period_end``."""
    subscription = _subscription(tenant_id)
    if subscription is None:
        raise ValidationError({'subscription': 'No subscription for this organization.'})
    if subscription.status != 'cancelled':
        Subscription.objects.filter(pk=subscription.pk).update(
            status='cancelled', cancelled_at=_today(), updated_at=timezone.now())
        subscription.refresh_from_db()
    return subscription


def set_subscription_status(tenant_id, status):
    """Admin suspend/reactivate; ``suspended`` resolves no entitlements."""
    if status not in ('suspended', 'active'):
        raise ValidationError({'status': 'Use suspended or active.'})
    subscription = _subscription(tenant_id)
    if subscription is None:
        raise ValidationError({'subscription': 'No subscription for this organization.'})
    Subscription.objects.filter(pk=subscription.pk).update(status=status, updated_at=timezone.now())
    subscription.refresh_from_db()
    return subscription
