"""Exam module tests (X-9).

Security invariants asserted throughout: the answer key (``correct`` option
indices and ``explanation`` texts) never appears in any candidate-facing
payload before the exam config is released; deadlines are enforced
server-side; attempts are bounded per candidate; grading and release are
permission-gated and tenant-scoped.
"""
from datetime import timedelta
from unittest import skipUnless

from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory

from .apis.exams import ExamThrottle, exam_attempt_start
from .models import (
    AuditEvent, ExamAttempt, ExamCertificate, ExamConfig, ExamItem, Membership, Survey,
)
from .test_authoring import AuthoringFixture

# These tests issue many anonymous candidate requests; DRF resolves the
# throttle rate once per process, so pin a high explicit rate on the class.
ExamThrottle.rate = '10000/min'

KEY_FIELDS = ('correct', 'explanation')
SECRET_TEXT = 'secret key explanation'


def walk_pairs(value):
    """Yield every (key, value) pair in a nested payload."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from walk_pairs(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_pairs(item)


def assert_no_key(payload, content):
    """The answer key must be absent from a candidate payload."""
    for key, _value in walk_pairs(payload):
        assert key not in KEY_FIELDS, f'key field {key} leaked in candidate payload'
    assert SECRET_TEXT not in content.decode()


class ExamFixture(AuthoringFixture):
    def setUp(self):
        super().setUp()
        self.survey.status = 'active'
        self.survey.save(update_fields=['status'])
        self.exam = f'/api/v1/survey/exams/surveys/{self.survey.pk}'
        self.anon = APIClient()
        self.put_config({'time_limit_minutes': 30, 'max_attempts': 3, 'draw_count': 10})

    def put_config(self, body):
        return self.client.put(self.exam + '/config/', body, format='json')

    def post_items(self, *items):
        return self.client.post(self.exam + '/items/', {'items': list(items)}, format='json')

    def start(self, candidate_token='cand-1', **extra):
        body = {'candidate_token': candidate_token, **extra}
        return self.anon.post(self.exam + '/attempts/start/', body, format='json')

    def submit(self, token, answers, **extra):
        return self.anon.post(f'/api/v1/survey/exams/attempts/{token}/submit/',
                             {'answers': answers, **extra}, format='json')

    def result(self, token):
        return self.anon.get(f'/api/v1/survey/exams/attempts/{token}/result/')

    @staticmethod
    def objective(topic='algebra', correct=(0, 1), points='2.00', options=('A', 'B', 'C')):
        return {
            'topic': topic, 'difficulty': 2, 'points': points,
            'question_text': f'Q {topic}', 'options': list(options),
            'correct': list(correct), 'explanation': SECRET_TEXT,
        }

    @staticmethod
    def essay(topic='writing', points='5.00'):
        return {
            'topic': topic, 'difficulty': 3, 'points': points,
            'question_text': 'Write an essay', 'options': [], 'correct': [],
            'explanation': SECRET_TEXT,
        }


class ExamConfigTests(ExamFixture, TestCase):
    def test_config_crud_and_bounds(self):
        fresh = Survey.objects.create(title='Fresh', tenant_id='a', created_by_id=str(self.user.pk))
        url = f'/api/v1/survey/exams/surveys/{fresh.pk}/config/'
        self.assertEqual(self.client.get(url).data['configured'], False)
        created = self.client.put(url, {'time_limit_minutes': 90, 'max_attempts': 2,
                                        'scoring': 'best', 'negative_penalty': '0.50',
                                        'partial_credit': True, 'extra_time_minutes': 15,
                                        'pass_score': '10.00', 'certificate_prefix': 'CERT',
                                        'draw_count': 5, 'draw_seed': 's1',
                                        'draw_topics': ['algebra'],
                                        'draw_difficulties': [2, 3]}, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        body = created.data
        self.assertEqual(body['key_version'], 1)  # plain PUT never bumps the key
        self.assertEqual(body['pass_score'], '10.00')
        updated = self.client.put(url, {'time_limit_minutes': 45}, format='json')
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data['time_limit_minutes'], 45)
        self.assertEqual(updated.data['key_version'], 1)
        for bad in ({'time_limit_minutes': 0}, {'time_limit_minutes': 601},
                    {'max_attempts': 0}, {'max_attempts': 11}, {'scoring': 'average'},
                    {'negative_penalty': '-1'}, {'extra_time_minutes': -1},
                    {'certificate_prefix': 'TOOLONG8'}, {'draw_count': 0},
                    {'draw_difficulties': [0, 9]}, {'draw_topics': [5]}):
            response = self.client.put(url, bad, format='json')
            self.assertEqual(response.status_code, 400, bad)

    def test_key_rotation_revokes_in_flight_attempts(self):
        self.post_items(self.objective())
        started = self.start()
        self.assertEqual(started.status_code, 201, started.data)
        token = started.data['attempt_token']
        rotated = self.put_config({'key_version_bump': True})
        self.assertEqual(rotated.data['key_version'], 2)
        self.assertTrue(AuditEvent.objects.filter(action='rotate.exam_key').exists())
        attempt = ExamAttempt.objects.get(attempt_token=token)
        self.assertEqual(attempt.status, 'revoked')
        self.assertIn('rotated', attempt.revoke_reason)
        self.assertEqual(self.submit(token, {}).status_code, 410)
        self.assertEqual(self.result(token).status_code, 410)
        # A fresh attempt under the new key works.
        self.assertEqual(self.start('cand-2').status_code, 201)


class ExamItemTests(ExamFixture, TestCase):
    def test_items_require_config(self):
        bare = Survey.objects.create(title='Bare', tenant_id='a', created_by_id=str(self.user.pk))
        response = self.client.post(f'/api/v1/survey/exams/surveys/{bare.pk}/items/',
                                    {'items': [self.objective()]}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_bulk_create_validation_and_filters(self):
        created = self.post_items(self.objective('algebra'), self.objective('geometry'),
                                  self.essay('writing'))
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['count'], 3)
        ids = {row['id'] for row in created.data['results']}
        for bad in ({'correct': [3]}, {'correct': [0, 0]}, {'correct': []},
                    {'points': '0'}, {'difficulty': 6}, {'options': []},
                    {'question_text': ''}, {'options': ['']}):
            item = self.objective()
            item.update(bad)
            self.assertEqual(self.post_items(item).status_code, 400, bad)
        essay = self.essay()
        essay['correct'] = [0]
        self.assertEqual(self.post_items(essay).status_code, 400)
        listed = self.client.get(self.exam + '/items/', {'topic': 'algebra'})
        self.assertEqual(listed.data['count'], 1)
        self.assertEqual(listed.data['results'][0]['topic'], 'algebra')
        self.assertEqual(listed.data['results'][0]['correct'], [0, 1])
        filtered = self.client.get(self.exam + '/items/', {'difficulty': 3})
        self.assertEqual(filtered.data['count'], 1)
        self.assertEqual(filtered.data['results'][0]['topic'], 'writing')
        self.assertTrue(set(ids))

    def test_patch_bumps_version_and_audits(self):
        created = self.post_items(self.objective())
        item = ExamItem.objects.get(pk=created.data['results'][0]['id'])
        patched = self.client.patch(f'/api/v1/survey/exams/items/{item.pk}/',
                                    {'difficulty': 4}, format='json')
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data['version'], 2)
        self.assertEqual(patched.data['difficulty'], 4)
        item.refresh_from_db()
        self.assertEqual(item.version, 2)
        self.assertTrue(AuditEvent.objects.filter(action='update.exam_item').exists())


class ExamAttemptFlowTests(ExamFixture, TestCase):
    def seed(self, *items):
        response = self.post_items(*items)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['results']

    def test_start_payload_hides_the_key(self):
        self.seed(self.objective(), self.essay())
        started = self.start()
        self.assertEqual(started.status_code, 201, started.data)
        assert_no_key(started.data, started.content)
        view = self.anon.get(f"/api/v1/survey/exams/attempts/{started.data['attempt_token']}/")
        self.assertEqual(view.status_code, 200)
        assert_no_key(view.data, view.content)
        self.assertEqual(view.data['status'], 'in_progress')
        self.assertIn('deadline_at', view.data)

    def test_draw_is_repeatable_with_seed_and_filtered_by_blueprint(self):
        self.put_config({'draw_seed': 'fixed', 'draw_topics': ['algebra'], 'draw_count': 2})
        self.seed(self.objective('algebra'), self.objective('geometry'), self.objective('algebra'))
        first = self.start('cand-a').data
        second = self.start('cand-b').data
        self.assertEqual([item['id'] for item in first['items']],
                         [item['id'] for item in second['items']])
        self.assertTrue(all(item['topic'] == 'algebra' for item in first['items']))
        # Empty seed: each attempt records its own random seed.
        self.put_config({'draw_seed': ''})
        self.seed(self.objective('algebra'))
        one = self.start('cand-a').data
        two = self.start('cand-b').data
        seeds = {ExamAttempt.objects.get(attempt_token=row['attempt_token']).draw_seed
                 for row in (one, two)}
        self.assertEqual(len(seeds), 2)

    def test_attempts_are_bounded_per_candidate(self):
        self.seed(self.objective())
        self.put_config({'max_attempts': 2})
        self.assertEqual(self.start('cand-1').status_code, 201)
        second = self.start('cand-1')
        self.assertEqual(second.status_code, 201)
        self.assertEqual(second.data['attempt_number'], 2)
        exhausted = self.start('cand-1')
        self.assertEqual(exhausted.status_code, 409)
        self.assertEqual(exhausted.data['code'], 'attempts_exhausted')
        self.assertEqual(self.start('cand-2').status_code, 201)

    def test_deadline_is_enforced_server_side(self):
        self.seed(self.objective())
        token = self.start().data['attempt_token']
        ExamAttempt.objects.filter(attempt_token=token).update(
            deadline_at=timezone.now() - timedelta(seconds=1))
        late = self.submit(token, {}, client_time='2099-01-01T00:00:00Z')
        self.assertEqual(late.status_code, 410)
        self.assertEqual(late.data['code'], 'deadline_passed')
        attempt = ExamAttempt.objects.get(attempt_token=token)
        self.assertEqual(attempt.raw_answers, {})  # late answers are not saved
        self.assertEqual(attempt.status, 'in_progress')

    def test_duplicate_submit_returns_the_first_result(self):
        self.seed(self.objective())
        token = self.start().data['attempt_token']
        first = self.submit(token, {})
        self.assertEqual(first.status_code, 201, first.data)
        assert_no_key(first.data, first.content)
        again = self.submit(token, {})
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.data['code'], 'already_submitted')
        self.assertEqual(again.data['status'], 'graded')
        self.assertIsNotNone(again.data['submitted_at'])


class ExamScoringTests(ExamFixture, TestCase):
    def seed(self, *items):
        self.post_items(*items)

    def test_multiple_correct_scoring_with_penalty_and_floor(self):
        self.put_config({'negative_penalty': '0.50', 'partial_credit': False})
        self.seed(self.objective(points='2.00'), self.objective(topic='geometry', correct=(0,), points='1.00'))
        token = self.start().data['attempt_token']
        items = {row['id']: row for row in
                 self.anon.get(f'/api/v1/survey/exams/attempts/{token}/').data['items']}
        algebra = [pk for pk, row in items.items() if row['topic'] == 'algebra'][0]
        geometry = [pk for pk, row in items.items() if row['topic'] == 'geometry'][0]
        # Exact multiple-correct match (2.00) plus one wrong single choice (-0.50).
        response = self.submit(token, {algebra: [0, 1], geometry: [1]})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['status'], 'graded')
        attempt = ExamAttempt.objects.get(attempt_token=token)
        self.assertEqual(attempt.score, 1.50)
        self.assertEqual(attempt.max_score, 3.00)
        # Two wrong answers floor the total at zero.
        token = self.start('cand-2').data['attempt_token']
        self.submit(token, {algebra: [2], geometry: [1]})
        attempt = ExamAttempt.objects.get(attempt_token=token)
        self.assertEqual(attempt.score, 0)

    def test_partial_credit_fraction(self):
        self.put_config({'negative_penalty': '0.25', 'partial_credit': True})
        self.seed(self.objective(correct=(0, 1), points='2.00'))
        token = self.start().data['attempt_token']
        item = ExamAttempt.objects.get(attempt_token=token).display_order[0]
        # One of two correct chosen, none wrong: 2.00 x 1/2 = 1.00.
        self.submit(token, {item: [0]})
        self.assertEqual(ExamAttempt.objects.get(attempt_token=token).score, 1.00)
        # One correct, one wrong: fraction 0 -> penalty.
        token = self.start('cand-2').data['attempt_token']
        item = ExamAttempt.objects.get(attempt_token=token).display_order[0]
        self.submit(token, {item: [0, 2]})
        penalized = ExamAttempt.objects.get(attempt_token=token)
        self.assertEqual(penalized.grading[str(item)]['points'], '-0.25')
        self.assertEqual(penalized.score, 0)  # only the total is floored
        # Unanswered scores zero.
        token = self.start('cand-3').data['attempt_token']
        self.submit(token, {})
        self.assertEqual(ExamAttempt.objects.get(attempt_token=token).score, 0)

    def test_essay_rubric_grading_flow(self):
        self.seed(self.objective(), self.essay())
        token = self.start().data['attempt_token']
        drawn = ExamAttempt.objects.get(attempt_token=token).display_order
        items = {row.pk: row for row in ExamItem.objects.filter(pk__in=drawn)}
        essay = next(pk for pk in drawn if not items[pk].options)
        objective = next(pk for pk in drawn if items[pk].options)
        response = self.submit(token, {objective: [0, 1], essay: 'my essay'})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['status'], 'submitted')
        attempt = ExamAttempt.objects.get(attempt_token=token)
        self.assertIsNone(attempt.score)
        self.assertEqual(attempt.grading[str(essay)]['status'], 'pending_essay')
        # The grading queue lists submitted attempts with raw answers.
        queue = self.client.get(self.exam + '/attempts/', {'status': 'submitted'})
        self.assertEqual(queue.data['count'], 1)
        self.assertEqual(queue.data['results'][0]['raw_answers'][str(essay)], 'my essay')
        # Rubric points must stay within the item bounds.
        over = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/grade/',
                                {'item_gradings': {essay: {'points': '5.01'}}}, format='json')
        self.assertEqual(over.status_code, 400)
        graded = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/grade/',
                                 {'item_gradings': {essay: {'points': '4.00',
                                                             'note': 'clear'}}}, format='json')
        self.assertEqual(graded.status_code, 200, graded.data)
        self.assertEqual(graded.data['status'], 'graded')
        self.assertEqual(graded.data['score'], '6.00')
        attempt.refresh_from_db()
        self.assertEqual(attempt.grading[str(essay)]['note'], 'clear')
        self.assertIsNotNone(attempt.graded_at)
        # Re-grading recomputes the total with Decimal.
        regraded = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/grade/',
                                    {'item_gradings': {essay: {'points': '3.00'}}}, format='json')
        self.assertEqual(regraded.data['score'], '5.00')


class ExamReleaseTests(ExamFixture, TestCase):
    def graded_attempt(self):
        self.post_items(self.objective())
        token = self.start().data['attempt_token']
        item = ExamAttempt.objects.get(attempt_token=token).display_order[0]
        response = self.submit(token, {item: [0, 1]})
        self.assertEqual(response.status_code, 201, response.data)
        return ExamAttempt.objects.get(attempt_token=token)

    def test_the_key_is_gated_by_release(self):
        attempt = self.graded_attempt()
        self.assertEqual(attempt.status, 'graded')
        before = self.result(attempt.attempt_token)
        self.assertEqual(before.status_code, 200)
        assert_no_key(before.data, before.content)
        self.assertEqual(before.data['score_visible'], False)
        self.assertNotIn('score', before.data)
        self.assertNotIn('items', before.data)
        released = self.client.post(self.exam + '/release/', {}, format='json')
        self.assertEqual(released.status_code, 200, released.data)
        after = self.result(attempt.attempt_token)
        self.assertEqual(after.data['score_visible'], True)
        self.assertEqual(after.data['score'], '2.00')
        detail = after.data['items'][0]
        self.assertEqual(detail['correct'], [0, 1])
        self.assertEqual(detail['explanation'], SECRET_TEXT)
        self.assertEqual(detail['awarded'], '2.00')
        self.assertTrue(AuditEvent.objects.filter(action='release.exam').exists())
        # Unrelease revokes future visibility; the stored score stays.
        unreleased = self.client.post(self.exam + '/unrelease/', {'reason': 'key leak'}, format='json')
        self.assertEqual(unreleased.status_code, 200, unreleased.data)
        hidden = self.result(attempt.attempt_token)
        self.assertEqual(hidden.data['score_visible'], False)
        assert_no_key(hidden.data, hidden.content)
        attempt.refresh_from_db()
        self.assertEqual(attempt.score, 2.00)
        self.assertTrue(AuditEvent.objects.filter(action='unrelease.exam').exists())

    def test_unrelease_requires_a_reason(self):
        self.graded_attempt()
        self.assertEqual(self.client.post(self.exam + '/unrelease/', {}, format='json').status_code, 400)


class ExamCertificateTests(ExamFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.put_config({'pass_score': '2.00', 'certificate_prefix': 'PSN'})
        self.post_items(self.objective())

    def passing_attempt(self, candidate='cand-1', name='Ali Rezaei'):
        started = self.start(candidate, candidate_name=name)
        token = started.data['attempt_token']
        item = ExamAttempt.objects.get(attempt_token=token).display_order[0]
        self.submit(token, {item: [0, 1]})
        return ExamAttempt.objects.get(attempt_token=token)

    def test_issue_verify_revoke(self):
        attempt = self.passing_attempt()
        # Certificates require release first.
        early = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/certificate/',
                                 {}, format='json')
        self.assertEqual(early.status_code, 409)
        self.client.post(self.exam + '/release/', {}, format='json')
        issued = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/certificate/',
                                  {}, format='json')
        self.assertEqual(issued.status_code, 201, issued.data)
        code = issued.data['code']
        self.assertTrue(code.startswith('PSN-'))
        # Idempotent: issuing again returns the same certificate.
        again = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/certificate/',
                                 {}, format='json')
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data['code'], code)
        # Public verification carries no answers.
        verified = self.anon.get(f'/api/v1/survey/exams/certificates/{code}/')
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.data['candidate_name'], 'Ali Rezaei')
        self.assertEqual(verified.data['score'], '2.00')
        self.assertEqual(verified.data['pass_score'], '2.00')
        self.assertFalse(verified.data['revoked'])
        assert_no_key(verified.data, verified.content)
        revoked = self.client.post(f'/api/v1/survey/exams/certificates/{code}/revoke/',
                                   {'reason': 'integrity review'}, format='json')
        self.assertEqual(revoked.status_code, 200)
        verified = self.anon.get(f'/api/v1/survey/exams/certificates/{code}/')
        self.assertTrue(verified.data['revoked'])
        self.assertEqual(verified.data['revoke_reason'], 'integrity review')
        repeat = self.client.post(f'/api/v1/survey/exams/certificates/{code}/revoke/',
                                  {'reason': 'again'}, format='json')
        self.assertEqual(repeat.status_code, 409)

    def test_marginal_pass_boundary_and_failure(self):
        # Score exactly at pass_score passes; below it is refused.
        attempt = self.passing_attempt()
        self.assertEqual(attempt.score, 2.00)
        started = self.start('cand-2')
        self.assertEqual(started.status_code, 201)
        failed = ExamAttempt.objects.get(attempt_token=started.data['attempt_token'])
        item = failed.display_order[0]
        self.assertEqual(self.submit(failed.attempt_token, {item: [2]}).status_code, 201)
        failed = ExamAttempt.objects.get(pk=failed.pk)
        self.assertEqual(failed.score, 0)
        self.client.post(self.exam + '/release/', {}, format='json')
        issued = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/certificate/',
                                  {}, format='json')
        self.assertEqual(issued.status_code, 201, issued.data)
        refused = self.client.post(f'/api/v1/survey/exams/attempts/{failed.pk}/certificate/',
                                   {}, format='json')
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(refused.data['code'], 'not_passed')

    def test_nameless_candidate_shows_placeholder(self):
        started = self.start('cand-9')
        token = started.data['attempt_token']
        item = ExamAttempt.objects.get(attempt_token=token).display_order[0]
        self.submit(token, {item: [0, 1]})
        attempt = ExamAttempt.objects.get(attempt_token=token)
        self.client.post(self.exam + '/release/', {}, format='json')
        issued = self.client.post(f'/api/v1/survey/exams/attempts/{attempt.pk}/certificate/',
                                  {}, format='json')
        self.assertEqual(issued.status_code, 201)
        verified = self.anon.get(f"/api/v1/survey/exams/certificates/{issued.data['code']}/")
        self.assertEqual(verified.data['candidate_name'], 'با نام ثبت‌شده')


class ExamAccessTests(ExamFixture, TestCase):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User as DjangoUser
        self.outsider = DjangoUser.objects.create_user('outsider')
        Membership.objects.create(user=self.outsider, tenant_id='b', role='admin')
        self.outside_client = APIClient()
        self.outside_client.force_authenticate(self.outsider)
        self.post_items(self.objective())
        self.started = self.start()
        self.attempt = ExamAttempt.objects.get(attempt_token=self.started.data['attempt_token'])

    def test_cross_tenant_ids_resolve_to_404(self):
        base = f'/api/v1/survey/exams/surveys/{self.survey.pk}'
        self.assertEqual(self.outside_client.get(base + '/config/').status_code, 404)
        self.assertEqual(self.outside_client.put(base + '/config/', {}, format='json').status_code, 404)
        self.assertEqual(self.outside_client.post(base + '/items/',
                         {'items': [self.objective()]}, format='json').status_code, 404)
        self.assertEqual(self.outside_client.get(base + '/attempts/').status_code, 404)
        self.assertEqual(self.outside_client.post(base + '/release/', {}, format='json').status_code, 404)
        grade = f'/api/v1/survey/exams/attempts/{self.attempt.pk}/grade/'
        self.assertEqual(self.outside_client.post(grade, {}, format='json').status_code, 404)
        cert = f'/api/v1/survey/exams/attempts/{self.attempt.pk}/certificate/'
        self.assertEqual(self.outside_client.post(cert, {}, format='json').status_code, 404)

    def test_viewer_writes_are_forbidden(self):
        self.member.role = 'viewer'
        self.member.save()
        self.assertEqual(self.put_config({'time_limit_minutes': 10}).status_code, 403)
        self.assertEqual(self.post_items(self.objective()).status_code, 403)
        self.assertEqual(self.client.get(self.exam + '/attempts/').status_code, 403)
        grade = f'/api/v1/survey/exams/attempts/{self.attempt.pk}/grade/'
        self.assertEqual(self.client.post(grade, {}, format='json').status_code, 403)
        self.assertEqual(self.client.post(self.exam + '/release/', {}, format='json').status_code, 403)
        item = ExamItem.objects.first()
        self.assertEqual(self.client.patch(f'/api/v1/survey/exams/items/{item.pk}/',
                                           {'difficulty': 4}, format='json').status_code, 403)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL row locks')
class ConcurrentExamStartTests(ExamFixture, TransactionTestCase):
    """Two concurrent starts for one candidate cannot exceed max_attempts."""

    def test_concurrent_starts_are_bounded(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import connections
        self.put_config({'max_attempts': 1})
        self.post_items(self.objective())
        url = f'/api/v1/survey/exams/surveys/{self.survey.pk}/attempts/start/'

        def start():
            try:
                request = APIRequestFactory().post(url, {'candidate_token': 'racer'}, format='json')
                return exam_attempt_start(request, self.survey.pk).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = sorted(pool.map(lambda _: start(), range(2)))
        self.assertEqual(codes, [201, 409])
        self.assertEqual(ExamAttempt.objects.count(), 1)
        self.assertLessEqual(len(ExamAttempt.objects.get().candidate_key), 64)


    def test_duplicate_submits_are_serialized(self):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import connections
        from .apis.exams import exam_attempt_submit
        self.post_items(self.objective())
        token = self.start().data['attempt_token']

        def submit():
            try:
                request = APIRequestFactory().post('/', {'answers': {}}, format='json')
                return exam_attempt_submit(request, token).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _: submit(), range(2))), [201, 409])


class ExamAvailabilityTests(ExamFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.post_items(self.objective())

    def test_public_requires_identity_and_open_survey(self):
        self.assertEqual(self.start(None).status_code, 400)
        token = self.start().data['attempt_token']
        for state in ('draft', 'closed', 'archived'):
            self.survey.status = state
            self.survey.save()
            self.assertEqual(self.start().status_code, 400)
            self.assertEqual(self.submit(token, {}).status_code, 400)
        self.survey.status = 'active'
        self.survey.ends_at = timezone.now() - timedelta(minutes=1)
        self.survey.save()
        self.assertEqual(self.start().status_code, 400)

    def test_invitation_required_rechecked_and_bound_even_for_logged_in_user(self):
        from .services.invite_codes import issue_participant_token
        self.put_config({'max_attempts': 1})
        self.survey.settings = {'invitation_only': True}
        self.survey.save()
        person = self.survey.participants.create(email='first@example.org')
        raw = issue_participant_token(person)
        other = issue_participant_token(self.survey.participants.create(email='other@example.org'))
        self.assertEqual(self.start().status_code, 400)
        self.assertEqual(self.client.post(self.exam+'/attempts/start/', {}, format='json').status_code, 400)
        started = self.start(invitation_token=raw)
        self.assertEqual(started.status_code, 201, started.data)
        token = started.data['attempt_token']
        self.assertEqual(self.submit(token, {}, invitation_token=other).status_code, 400)
        raw = issue_participant_token(person)
        self.assertEqual(self.start(raw).status_code, 409)
        person.revoked_at = timezone.now()
        person.save()
        self.assertEqual(self.submit(token, {}, invitation_token=raw).status_code, 400)
        self.assertEqual(ExamAttempt.objects.get().status, 'in_progress')
        self.assertEqual(self.submit(token, {}, invitation_token=issue_participant_token(person)).status_code, 201)

    def test_release_blocks_starts_and_late_finishes(self):
        token = self.start().data['attempt_token']
        self.assertEqual(self.client.post(self.exam + '/release/', {}, format='json').status_code, 200)
        self.assertEqual(self.start().status_code, 409)
        self.assertEqual(self.submit(token, {}).status_code, 409)
        result = self.result(token)
        assert_no_key(result.data, result.content)
        self.assertFalse(result.data['score_visible'])
