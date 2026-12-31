"""B-5: response quotas with short reservations and last-slot confirmation.

Capacity accounting is serialized by the SurveyQuota row lock; quota-free
surveys take no lock at all. SQLite (the default test backend) has no real
row locks, so the last-slot guarantee is exercised as a sequential simulation
(the lock only matters for interleaved transactions, which SQLite cannot
represent); the constraint is the same code path PostgreSQL runs.
"""
import uuid
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AuditEvent, Membership, QuotaReservation, SurveyQuota, Submission
from .test_authoring import AuthoringFixture


class QuotaFixture(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.survey.status = "active"
        self.survey.published_revision = self.survey.revision
        self.survey.settings = {"partial_responses": {"enabled": True}}
        self.survey.save()
        self.public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        self.sessions = self.public + "sessions/"
        self.guest = APIClient()
        self.quota_url = self.url + "quota/"

    def set_quota(self, limit=1, ttl=300):
        response = self.client.put(self.quota_url, {"limit": limit, "reservation_ttl_seconds": ttl}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def create_session(self, response_id):
        return self.guest.post(self.sessions, {"response_id": response_id, "consent": True}, format="json")

    def submit(self, response_id, value=9):
        return self.guest.post(self.public + "submit/", {
            "response_id": response_id,
            "answers": [{"question": self.score.pk, "value": value}],
        }, format="json")


class QuotaAdminTests(QuotaFixture):
    def test_get_without_quota_returns_null_limit(self):
        response = self.client.get(self.quota_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"limit": None})

    def test_put_creates_updates_and_deletes_with_audit(self):
        data = self.set_quota(limit=50, ttl=120)
        self.assertEqual(data, {"limit": 50, "reserved": 0, "completed": 0, "reservation_ttl_seconds": 120})
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual((quota.limit, quota.reservation_ttl_seconds), (50, 120))
        self.assertTrue(AuditEvent.objects.filter(action="update.quota", object_id=str(quota.pk)).exists())

        changed = self.client.put(self.quota_url, {"limit": 80}, format="json")
        self.assertEqual(changed.status_code, 200, changed.data)
        self.assertEqual(changed.data["reservation_ttl_seconds"], 300)
        quota.refresh_from_db()
        self.assertEqual(quota.limit, 80)

        removed = self.client.put(self.quota_url, {"limit": None}, format="json")
        self.assertEqual((removed.status_code, removed.data), (200, {"limit": None}))
        self.assertFalse(SurveyQuota.objects.filter(survey=self.survey).exists())

    def test_put_validates_limit_and_ttl(self):
        for body in ({"limit": 0}, {"limit": 1000001}, {"limit": True}, {"limit": "5"}, {},
                     {"limit": 5, "reservation_ttl_seconds": 29},
                     {"limit": 5, "reservation_ttl_seconds": 3601}):
            response = self.client.put(self.quota_url, body, format="json")
            self.assertEqual(response.status_code, 400, body)
        self.assertFalse(SurveyQuota.objects.exists())

    def test_put_requires_publish_permission_and_write_role(self):
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.client.put(self.quota_url, {"limit": 5}, format="json").status_code, 403)
        self.member.role = "editor"
        self.member.permissions = {"publish_surveys": False}
        self.member.save()
        self.assertEqual(self.client.put(self.quota_url, {"limit": 5}, format="json").status_code, 403)
        self.member.permissions = {}
        self.member.save()
        self.assertEqual(self.client.put(self.quota_url, {"limit": 5}, format="json").status_code, 200)
        outsider = APIClient()
        outsider.force_authenticate(User.objects.create_user("stranger"))
        self.assertEqual(outsider.put(self.quota_url, {"limit": 5}, format="json").status_code, 403)

    def test_limit_cannot_drop_below_completed_count(self):
        self.set_quota(limit=5)
        self.submit(str(uuid.uuid4()))
        self.submit(str(uuid.uuid4()))
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual(quota.completed, 2)
        response = self.client.put(self.quota_url, {"limit": 1}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {"limit": "The limit cannot be lower than the completed response count."})
        quota.refresh_from_db()
        self.assertEqual(quota.limit, 5)


class QuotaReservationTests(QuotaFixture):
    def test_session_creation_reserves_and_retry_reuses_the_slot(self):
        self.set_quota(limit=2)
        response_id = str(uuid.uuid4())
        first = self.create_session(response_id)
        self.assertEqual(first.status_code, 201, first.data)
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual(quota.reserved, 1)
        self.assertEqual(QuotaReservation.objects.filter(quota=quota, released_at=None).count(), 1)

        retry = self.create_session(response_id)
        self.assertEqual(retry.status_code, 200, retry.data)
        quota.refresh_from_db()
        self.assertEqual(quota.reserved, 1)
        self.assertEqual(QuotaReservation.objects.filter(quota=quota).count(), 1)

    def test_full_quota_rejects_session_creation(self):
        self.set_quota(limit=1)
        taken = self.create_session(str(uuid.uuid4()))
        self.assertEqual(taken.status_code, 201, taken.data)
        rejected = self.create_session(str(uuid.uuid4()))
        self.assertEqual(rejected.status_code, 400, rejected.data)
        self.assertEqual(rejected.data, {"quota": "This survey has reached its response capacity."})

    def test_expired_reservation_frees_capacity_on_next_check(self):
        self.set_quota(limit=1, ttl=30)
        self.create_session(str(uuid.uuid4()))
        QuotaReservation.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        again = self.create_session(str(uuid.uuid4()))
        self.assertEqual(again.status_code, 201, again.data)
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual(quota.reserved, 1)
        self.assertTrue(QuotaReservation.objects.filter(released_at__isnull=False).exists())


class QuotaSubmitTests(QuotaFixture):
    def test_submit_confirms_reservation_and_increments_completed(self):
        self.set_quota(limit=2)
        response_id = str(uuid.uuid4())
        self.create_session(response_id)
        submitted = self.submit(response_id)
        self.assertEqual(submitted.status_code, 201, submitted.data)
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual(quota.completed, 1)
        self.assertEqual(quota.reserved, 0)
        reservation = QuotaReservation.objects.get(quota=quota, response_id=response_id)
        self.assertIsNotNone(reservation.confirmed_at)
        self.assertIsNone(reservation.released_at)

    def test_submit_without_session_creates_and_confirms_a_reservation(self):
        self.set_quota(limit=2)
        submitted = self.submit(str(uuid.uuid4()))
        self.assertEqual(submitted.status_code, 201, submitted.data)
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual(quota.completed, 1)
        self.assertTrue(QuotaReservation.objects.filter(quota=quota, confirmed_at__isnull=False).exists())

    def test_last_slot_two_distinct_submissions_yield_one_success(self):
        self.set_quota(limit=1)
        first = self.submit(str(uuid.uuid4()))
        second = self.submit(str(uuid.uuid4()))
        self.assertEqual((first.status_code, second.status_code), (201, 400), (first.data, second.data))
        self.assertEqual(second.data, {"quota": "This survey has reached its response capacity."})
        self.assertEqual(SurveyQuota.objects.get(survey=self.survey).completed, 1)
        self.assertLessEqual(SurveyQuota.objects.get(survey=self.survey).completed, 1)

    def test_same_response_id_retry_is_idempotent_and_does_not_double_count(self):
        self.set_quota(limit=1)
        response_id = str(uuid.uuid4())
        first = self.submit(response_id)
        self.assertEqual(first.status_code, 201, first.data)
        retry = self.submit(response_id)
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["id"], first.data["id"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(SurveyQuota.objects.get(survey=self.survey).completed, 1)

    def test_full_quota_rejects_submit_with_distinct_response_id(self):
        self.set_quota(limit=1)
        self.submit(str(uuid.uuid4()))
        rejected = self.submit(str(uuid.uuid4()))
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.data, {"quota": "This survey has reached its response capacity."})

    def test_deleting_quota_removes_limits_and_rows(self):
        self.set_quota(limit=1)
        response_id = str(uuid.uuid4())
        self.create_session(response_id)
        self.client.put(self.quota_url, {"limit": None}, format="json")
        # The previously reserved respondent can still submit, and the survey
        # now accepts unlimited further responses.
        self.assertEqual(self.submit(response_id).status_code, 201)
        self.assertEqual(self.submit(str(uuid.uuid4())).status_code, 201)
        self.assertFalse(SurveyQuota.objects.exists())
        self.assertFalse(QuotaReservation.objects.exists())

    def test_completed_never_exceeds_limit_across_many_submissions(self):
        self.set_quota(limit=3)
        statuses = [self.submit(str(uuid.uuid4())).status_code for _ in range(10)]
        self.assertEqual(statuses, [201, 201, 201] + [400] * 7)
        quota = SurveyQuota.objects.get(survey=self.survey)
        self.assertEqual(quota.completed, 3)
        self.assertLessEqual(quota.completed, quota.limit)
