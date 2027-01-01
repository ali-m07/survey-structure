"""Billing and subscription tests (X-13)."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.test.utils import override_settings
from rest_framework.test import APIClient

from .models import (
    Invoice, Membership, PaymentRecord, Plan, PlanChange, Subscription, UsageAlert, UsageEvent,
)
from .services import billing as service

BILLING = '/api/v1/survey/billing'


class BillingFixture:
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('billing-admin')
        self.member = Membership.objects.create(user=self.user, tenant_id='a', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.basic = service.create_plan(
            'a', 'basic', 'Basic', Decimal('100'), currency='IRT', is_public=True,
            entitlements={'billing.usage': True, 'export': True,
                          'surveys': {'soft': 2, 'hard': 5}})
        self.pro = service.create_plan(
            'a', 'pro', 'Pro', Decimal('300'), currency='IRT', is_public=True,
            entitlements={'billing.usage': True, 'ai': True, 'export': True,
                          'surveys': {'soft': 1, 'hard': 2}})
        self.subscription = Subscription.objects.create(
            tenant_id='a', plan=self.basic, status='active',
            period_start=date.today().replace(day=1),
            period_end=service._add_month(date.today().replace(day=1)))

    def usage(self, entry_key, **extra):
        payload = {'source': 'survey', 'operation': 'create', 'entry_key': entry_key,
                   'limit_key': 'surveys'}
        payload.update(extra)
        return self.client.post(f'{BILLING}/usage/', payload, format='json')


class EntitlementTests(BillingFixture, TestCase):
    def test_resolution_per_subscription_status(self):
        self.assertTrue(service.entitlement('a', 'billing.usage'))
        self.assertTrue(service.entitlement('a', 'surveys'))
        self.assertFalse(service.entitlement('a', 'ai'))
        self.assertFalse(service.entitlement('a', 'missing'))
        self.assertFalse(service.entitlement('b', 'billing.usage'))
        # past_due keeps only read entitlements.
        Subscription.objects.filter(tenant_id='a').update(status='past_due')
        self.assertTrue(service.entitlement('a', 'export'))
        self.assertFalse(service.entitlement('a', 'billing.usage'))
        # suspended resolves nothing.
        Subscription.objects.filter(tenant_id='a').update(status='suspended')
        self.assertFalse(service.entitlement('a', 'export'))
        # cancelled keeps access until period end, none after.
        Subscription.objects.filter(tenant_id='a').update(status='cancelled', cancelled_at=date.today())
        self.assertTrue(service.entitlement('a', 'billing.usage'))
        Subscription.objects.filter(tenant_id='a').update(period_end=date.today() - timedelta(days=1))
        self.assertFalse(service.entitlement('a', 'billing.usage'))
        # expired active keeps read-only keys.
        Subscription.objects.filter(tenant_id='a').update(status='active')
        self.assertTrue(service.entitlement('a', 'export'))
        self.assertFalse(service.entitlement('a', 'billing.usage'))

    def test_denied_key_blocks_the_usage_endpoint(self):
        Subscription.objects.filter(tenant_id='a').update(status='suspended')
        response = self.usage('denied-1')
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(response.data['entitlement'], 'billing.usage')
        self.assertEqual(UsageEvent.objects.count(), 0)


class UsageTests(BillingFixture, TestCase):
    def test_same_entry_key_counts_once(self):
        first = self.usage('resp:1')
        self.assertEqual(first.status_code, 201, first.data)
        retry = self.usage('resp:1')
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertFalse(retry.data['created'])
        self.assertEqual(UsageEvent.objects.count(), 1)

    def test_sequential_requests_at_the_hard_limit(self):
        # basic plan: surveys {soft: 2, hard: 5}
        for index in range(5):
            response = self.usage(f'hard-{index}')
            self.assertEqual(response.status_code, 201, response.data)
            self.assertTrue(response.data['limit']['allowed'])
        denied = self.usage('hard-5')
        self.assertEqual(denied.status_code, 400, denied.data)
        self.assertEqual(UsageEvent.objects.count(), 5)

    def test_soft_limit_alert_written_exactly_once(self):
        # soft bound 2: the second request crosses it once for the period.
        self.usage('soft-1')
        self.usage('soft-2')
        self.assertEqual(UsageAlert.objects.count(), 1)
        self.assertEqual(UsageAlert.objects.get().kind, 'surveys')
        self.usage('soft-3')
        self.assertEqual(UsageAlert.objects.count(), 1)
        # A denied request at the hard limit adds no new alert kind.
        for index in range(3, 5):
            self.usage(f'soft-{index}')
        self.assertEqual(UsageAlert.objects.count(), 1)


class InvoiceTests(BillingFixture, TestCase):
    def test_invoice_idempotent_and_decimal_rounding(self):
        from decimal import Decimal
        self.usage('u1', amount='10.005')
        self.usage('u2', amount='0.004')
        period_start = date.today().replace(day=1)
        period_end = service._add_month(period_start) - timedelta(days=1)
        first = self.client.post(f'{BILLING}/invoices/', {
            'period_start': period_start.isoformat(),
            'period_end': period_end.isoformat()}, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data['amount'], '110.01')  # 100 + 10.005 + 0.004 -> 110.01 HALF_UP
        self.assertTrue(first.data['number'].startswith('INV-'))
        self.assertEqual(first.data['status'], 'issued')
        retry = self.client.post(f'{BILLING}/invoices/', {
            'period_start': period_start.isoformat(),
            'period_end': period_end.isoformat()}, format='json')
        self.assertEqual(retry.status_code, 400, retry.data)
        self.assertIn('invoice', retry.data)
        self.assertEqual(Invoice.objects.count(), 1)

    def test_invoice_lines_summarize_usage(self):
        self.usage('u1')
        self.usage('u2')
        period_start = date.today().replace(day=1)
        period_end = service._add_month(period_start) - timedelta(days=1)
        response = self.client.post(f'{BILLING}/invoices/', {
            'period_start': period_start.isoformat(),
            'period_end': period_end.isoformat()}, format='json')
        lines = response.data['lines']
        self.assertEqual(lines[0]['kind'], 'plan')
        usage_line = [line for line in lines if line.get('source') == 'survey'][0]
        self.assertEqual(usage_line['events'], 2)


class PaymentTests(BillingFixture, TestCase):
    def _invoice(self):
        period_start = date.today().replace(day=1)
        period_end = service._add_month(period_start) - timedelta(days=1)
        return service.generate_invoice('a', period_start, period_end)

    def test_pay_replay_creates_one_record(self):
        invoice = self._invoice()
        first = self.client.post(f'{BILLING}/invoices/{invoice.pk}/pay/',
                                 {'idempotency_key': 'pay-1'}, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data['payment']['status'], 'captured')
        self.assertEqual(first.data['invoice']['status'], 'paid')
        replay = self.client.post(f'{BILLING}/invoices/{invoice.pk}/pay/',
                                  {'idempotency_key': 'pay-1'}, format='json')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertFalse(replay.data['created'])
        self.assertEqual(PaymentRecord.objects.count(), 1)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, 'paid')

    def test_refund_compensates(self):
        invoice = self._invoice()
        self.client.post(f'{BILLING}/invoices/{invoice.pk}/pay/',
                         {'idempotency_key': 'pay-1'}, format='json')
        response = self.client.post(f'{BILLING}/invoices/{invoice.pk}/refund/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['invoice']['status'], 'refunded')
        self.assertEqual(PaymentRecord.objects.get().status, 'refunded')
        # Refunding twice stays compensated.
        self.client.post(f'{BILLING}/invoices/{invoice.pk}/refund/', {}, format='json')
        self.assertEqual(PaymentRecord.objects.count(), 1)

    @override_settings(BILLING_DISABLED=True)
    def test_billing_disabled_pay_503_usage_still_recorded(self):
        invoice = self._invoice()
        response = self.client.post(f'{BILLING}/invoices/{invoice.pk}/pay/',
                                    {'idempotency_key': 'pay-2'}, format='json')
        self.assertEqual(response.status_code, 503, response.data)
        self.assertTrue(response.data['billing_disabled'])
        self.assertEqual(PaymentRecord.objects.count(), 0)
        usage = self.usage('still-metered')
        self.assertEqual(usage.status_code, 201, usage.data)
        self.assertEqual(UsageEvent.objects.count(), 1)


class PlanChangeTests(BillingFixture, TestCase):
    def test_upgrade_takes_effect_immediately(self):
        today = date.today()
        response = self.client.post(f'{BILLING}/subscription/change/',
                                    {'plan_code': 'pro'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['outcome'], 'upgraded')
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.plan_id, self.pro.pk)
        self.assertEqual(self.subscription.period_start, today)
        self.assertEqual(self.subscription.period_end, service._add_month(today))
        self.assertEqual(PlanChange.objects.count(), 0)

    def test_downgrade_deferred_to_period_end(self):
        self.client.post(f'{BILLING}/subscription/change/', {'plan_code': 'pro'}, format='json')
        # The upgrade reset the period; expire it so the scheduled downgrade is due.
        Subscription.objects.filter(tenant_id='a').update(
            period_end=date.today() - timedelta(days=1))
        response = self.client.post(f'{BILLING}/subscription/change/',
                                    {'plan_code': 'basic'}, format='json')
        self.assertEqual(response.data['outcome'], 'downgrade_scheduled')
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.plan_id, self.pro.pk)
        change = PlanChange.objects.get()
        self.assertEqual(change.to_plan_id, self.basic.pk)
        self.assertFalse(change.applied)
        # The next subscription read applies the due downgrade.
        self.client.get(f'{BILLING}/subscription/')
        change.refresh_from_db()
        self.assertTrue(change.applied)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.plan_id, self.basic.pk)

    def test_cancel_keeps_access_until_period_end(self):
        response = self.client.post(f'{BILLING}/subscription/cancel/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.status, 'cancelled')
        self.assertIsNotNone(self.subscription.cancelled_at)
        self.assertTrue(service.entitlement('a', 'billing.usage'))

    def test_admin_suspend_and_reactivate(self):
        response = self.client.post(f'{BILLING}/subscription/admin/',
                                    {'status': 'suspended'}, format='json')
        self.assertEqual(response.data['subscription']['status'], 'suspended')
        self.assertFalse(service.entitlement('a', 'billing.usage'))
        response = self.client.post(f'{BILLING}/subscription/admin/',
                                    {'status': 'active'}, format='json')
        self.assertEqual(response.data['subscription']['status'], 'active')
        self.assertTrue(service.entitlement('a', 'billing.usage'))

    def test_plan_versioning_never_mutates_history(self):
        edited = service.update_plan(self.basic, name='Basic 2027')
        self.assertEqual(edited.version, 2)
        self.basic.refresh_from_db()
        self.assertEqual(self.basic.name, 'Basic')
        self.assertEqual(self.basic.version, 1)
        self.assertEqual(Plan.objects.filter(code='basic').count(), 2)

    def test_plans_listing_and_tenant_isolation(self):
        response = self.client.get(f'{BILLING}/plans/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 2)
        other = User.objects.create_user('billing-b')
        Membership.objects.create(user=other, tenant_id='b', role='admin')
        client_b = APIClient()
        client_b.force_authenticate(other)
        self.assertEqual(client_b.get(f'{BILLING}/plans/').data['count'], 0)
        self.assertEqual(client_b.get(f'{BILLING}/subscription/').data['subscription'], None)
        self.assertEqual(client_b.post(f'{BILLING}/usage/',
                                       {'source': 's', 'operation': 'o', 'entry_key': 'x'},
                                       format='json').status_code, 403)
        # Cross-tenant invoice id resolves to 404.
        invoice = service.generate_invoice('a', date.today().replace(day=1),
                                           service._add_month(date.today().replace(day=1)) - timedelta(days=1))
        self.assertEqual(client_b.post(f'{BILLING}/invoices/{invoice.pk}/pay/',
                                       {'idempotency_key': 'isolation'}, format='json').status_code, 404)

    def test_alerts_listing(self):
        UsageAlert.objects.create(tenant_id='a', period_start=date.today().replace(day=1),
                                   kind='surveys', message='soft reached')
        response = self.client.get(f'{BILLING}/alerts/')
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['kind'], 'surveys')
