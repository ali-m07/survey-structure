from uuid import uuid4
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITestCase
from .models import AuditEvent, Membership, Survey, UsageEntry, Settlement, Subscription
from .services.billing import period_for


class BillingOfflineTests(APITestCase):
    url = '/api/v1/survey/billing/'

    def setUp(self):
        self.user = User.objects.create(username='admin', is_superuser=True)
        Membership.objects.create(user=self.user, tenant_id='a', role='admin')
        self.client.force_authenticate(self.user)
        self.survey = Survey.objects.create(tenant_id='a', title='Field', status='active',
                                            published_revision=1, settings={'offline': True})
        self.public = f'/api/v1/survey/public/surveys/{self.survey.pk}/'
        self.plan = dict(plan='Team', version=0, state='active',
                         terms=dict(currency='EUR', soft=1, hard=1, tax='20', discount='10',
                                    rates={'submission': '2', 'design': '5'}))

    def configure(self):
        result = self.client.put(self.url, self.plan, format='json')
        self.assertEqual(result.status_code, 200, result.data)

    def send(self, **fields):
        return self.client.post(self.public+'submit/', dict(answers=[], **fields), format='json')

    def test_metering(self):
        self.configure()
        key = str(uuid4())
        self.assertEqual(self.send(response_id=key).status_code, 201)
        self.assertEqual(self.send(response_id=key).status_code, 200)
        self.assertEqual(self.send(response_id=str(uuid4())).status_code, 403)
        self.assertEqual(self.survey.submissions.count(), 1)
        self.assertEqual(UsageEntry.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action='billing.soft_limit').count(), 1)
        bill = self.client.get(self.url).data['invoice']
        self.assertTrue(bill['soft_limit_reached'])
        self.assertAlmostEqual(float(bill['balance']['EUR']), 2.16)
        self.assertEqual(self.client.put(self.url, self.plan, format='json').status_code, 409)

    def test_access(self):
        self.user.is_superuser = False
        self.assertEqual(self.client.put(self.url, self.plan, format='json').status_code, 403)
        self.assertEqual(self.client.get(self.url, HTTP_X_TENANT_ID='b').status_code, 403)
        self.assertEqual(self.client.post(self.url+'simulate/').status_code, 403)

    @override_settings(BILLING_SIMULATION=True)
    def test_browser_controls_follow_effective_permissions(self):
        empty = self.client.get(self.url)
        self.assertTrue(empty.data['can_manage'])
        self.assertIn('no-store', empty['Cache-Control'])
        self.assertEqual(self.client.put(self.url + '?period=bad', self.plan, format='json').status_code, 400)
        self.assertFalse(Subscription.objects.exists())
        self.configure()
        operator = self.client.get(self.url + '?period=2024-02')
        self.assertTrue(operator.data['can_simulate'])
        self.assertEqual(operator.data['invoice']['period'], '2024-02')
        self.assertEqual(operator.data['current_period'], period_for(Subscription.objects.get()))
        self.user.is_superuser = False
        reader = self.client.get(self.url)
        self.assertFalse(reader.data['can_manage'])
        self.assertFalse(reader.data['can_simulate'])
        Membership.objects.filter(user=self.user).update(role='editor')
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_service(self):
        self.configure()
        for _ in range(2):
            self.assertEqual(self.client.post(self.url+'services/', {'resource':'design','operation':'A'}).status_code, 200)
        self.assertEqual(UsageEntry.objects.count(), 1)
        self.assertEqual(self.client.post(self.url+'simulate/').status_code, 403)

    @override_settings(BILLING_SIMULATION=True)
    def test_reversal(self):
        self.configure()
        url = self.url+'simulate/'
        pay = dict(event='p', currency='EUR', amount='10', period=period_for(Subscription.objects.get()))
        refund = dict(pay, event='r', reversal='p')
        for body, expected in [(refund,409),(pay,201),(pay,200),(refund,201),(refund,200),
                               (dict(refund,event='other'),409)]:
            self.assertEqual(self.client.post(url, body, format='json').status_code, expected)
        self.assertEqual(Settlement.objects.count(), 2)
        self.assertEqual(float(self.client.get(self.url).data['invoice']['balance']['EUR']), 0)

    def test_offline(self):
        ticket = self.client.get(self.public+'offline/').data['offline']['ticket']
        data = dict(response_id=str(uuid4()), answers=[], ticket=ticket)
        sync = lambda: self.client.post(self.public+'sync/', data, format='json')
        first = sync()
        self.assertEqual(first.status_code, 201, first.data)
        self.survey.published_revision = 2
        self.survey.save()
        self.assertEqual(sync().data, first.data)
        data['response_id'] = str(uuid4())
        self.assertEqual(sync().status_code, 409)
        data['ticket'] += 'x'
        self.assertEqual(sync().status_code, 400)
        self.survey.settings['sensitive'] = True
        self.survey.save()
        self.assertEqual(self.client.get(self.public+'offline/').status_code, 403)

    def test_trial_and_suspension_preserve_history(self):
        from datetime import timedelta
        from django.utils import timezone
        self.plan.update(state='trial', trial_until=(timezone.now()+timedelta(days=1)).isoformat())
        self.configure()
        self.assertEqual(self.send(response_id=str(uuid4())).status_code, 201)
        self.assertEqual(UsageEntry.objects.get().amount, 0)
        Subscription.objects.update(trial_until=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.send(response_id=str(uuid4())).status_code, 403)
        self.plan.update(state='suspended', version=1, trial_until=None)
        self.configure()
        self.assertEqual(self.send(response_id=str(uuid4())).status_code, 403)
        self.assertEqual(self.client.get(self.url).data['invoice']['lines'][0]['quantity'], 1)
        self.plan.update(state='active', version=2)
        self.plan['terms']['hard'] = 2
        self.configure()
        self.assertEqual(self.send(response_id=str(uuid4())).status_code, 201)
        self.assertEqual(UsageEntry.objects.count(), 2)


from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.exceptions import PermissionDenied
from .services.billing import record_usage


@skipUnless(connection.vendor == 'postgresql', 'Requires row-level locking')
class UsageRaceTests(TransactionTestCase):
    def test_last_slot(self):
        Subscription.objects.create(tenant_id='race', state='active', plan='test',
            terms=dict(currency='EUR', rates={'submission':'1'}, zone='UTC', tax='0',
                       discount='0', rounding='half_up', places=2, hard=1, soft=1))
        barrier = Barrier(2)

        def submit(key):
            try:
                barrier.wait(10)
                return record_usage('race', 'submission', key).operation
            except PermissionDenied:
                return None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(2) as executor:
            outcomes = list(executor.map(submit, ['a', 'b']))
        self.assertEqual(outcomes.count(None), 1)
        winner = UsageEntry.objects.get()
        self.assertEqual(record_usage('race', 'submission', winner.operation).pk, winner.pk)
        self.assertEqual(AuditEvent.objects.filter(action='billing.soft_limit').count(), 1)
