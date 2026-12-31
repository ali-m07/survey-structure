"""Outbox delivery, bounce ingestion and ambiguous-send tests (B-6, X-2).

The bounce and reconcile endpoints are exercised through their view
functions because ``apis/urls.py`` is wired separately; the exact route
lines are reported with the change.
"""
import hashlib
import hmac
import json
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory, force_authenticate

from .apis import bounces
from .apis.directory import eligible
from .models import DeliveryEvent, Membership, OutboxEvent, Participant, Survey
from .services import delivery_outbox
from .test_authoring import AuthoringFixture

FACTORY = APIRequestFactory()


def no_jitter(low, high):
    return low


def delivery_post(payload, secret="hook-secret", timestamp=None, signature=None):
    """Build a signed ingestion request exactly as a provider would."""
    body = json.dumps(payload).encode("utf-8")
    digest = signature or hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return FACTORY.post(
        "/api/v1/survey/delivery/events/", data=body, content_type="application/json",
        HTTP_X_DELIVERY_SIGNATURE=digest,
        HTTP_X_DELIVERY_TIMESTAMP=str(int(timestamp or time.time())),
    )


@override_settings(SURVEY_WEB_URL="https://surveys.example.org/",
                   DELIVERY_WEBHOOK_SECRET="hook-secret",
                   EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend")
class DeliveryOutboxTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.save()
        self.person = Participant.objects.create(survey=self.survey, email="a@example.org", token="link-1")

    def invite_row(self, participant=None, **fields):
        participant = participant or self.person
        return OutboxEvent.objects.create(
            channel=fields.pop("channel", "email"),
            dedupe_key=fields.pop("dedupe_key", f"invite:{participant.pk}:invitation"),
            tenant_id=fields.pop("tenant_id", self.survey.tenant_id),
            payload={"participant_id": participant.pk, "body": "<p>Hello</p>", "provider": "ad"},
            **fields,
        )

    # -- enqueue idempotency ------------------------------------------------

    def test_enqueue_dedupes_and_reuses_rows(self):
        first, created = delivery_outbox.enqueue("email", "invite:1:invitation", {"participant_id": 1}, "a")
        second, reused = delivery_outbox.enqueue("email", "invite:1:invitation", {"participant_id": 1}, "a")
        self.assertTrue(created)
        self.assertFalse(reused)
        self.assertEqual(OutboxEvent.objects.count(), 1)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.status, "pending")

    def test_enqueue_after_terminal_row_never_resends(self):
        row = delivery_outbox.enqueue("email", "invite:2:reminder", {}, "a")[0]
        delivery_outbox.claim_due()
        delivery_outbox.mark_delivered(row)
        with self.assertRaises(delivery_outbox.AlreadyDelivered):
            delivery_outbox.enqueue("email", "invite:2:reminder", {}, "a")
        dead = delivery_outbox.enqueue("email", "invite:3:reminder", {}, "a")[0]
        delivery_outbox.claim_due()
        delivery_outbox.mark_failed(dead, "boom", retry=False)
        with self.assertRaises(delivery_outbox.AlreadyDelivered):
            delivery_outbox.enqueue("email", "invite:3:reminder", {}, "a")
        self.assertEqual(OutboxEvent.objects.count(), 2)

    # -- claiming -----------------------------------------------------------

    def test_claim_due_returns_disjoint_sets_and_increments_attempts(self):
        now = timezone.now()
        for index in range(6):
            self.invite_row(dedupe_key=f"invite:{index}:invitation",
                            next_attempt_at=now - timedelta(seconds=1))
        claimed_pks = set()
        for round_limit in (2, 2, 2):
            batch = delivery_outbox.claim_due(limit=round_limit, now=now)
            self.assertTrue(batch)
            for row in batch:
                self.assertNotIn(row.pk, claimed_pks)
                claimed_pks.add(row.pk)
        self.assertEqual(delivery_outbox.claim_due(limit=10, now=now), [])
        for row in OutboxEvent.objects.all():
            if row.dedupe_key.startswith("invite:"):
                self.assertEqual(row.status, "claimed")
                self.assertEqual(row.attempts, 1)
                self.assertIsNotNone(row.claimed_at)
                self.assertIsNotNone(row.last_attempt_at)
        # Not due yet, claimed, exhausted or terminal rows are never claimed.
        for spec in (
            {"dedupe_key": "future", "next_attempt_at": now + timedelta(hours=1)},
            {"dedupe_key": "done", "status": "delivered"},
            {"dedupe_key": "buried", "status": "dead"},
            {"dedupe_key": "spent", "attempts": 5, "max_attempts": 5},
            {"dedupe_key": "held", "status": "failed", "outcome": "uncertain",
             "next_attempt_at": now + timedelta(days=365)},
        ):
            self.invite_row(**spec)
        self.assertEqual(delivery_outbox.claim_due(limit=10, now=now), [])

    def test_backoff_growth_and_dead_after_max_attempts(self):
        row = self.invite_row()
        with patch("app.surveys.services.delivery_outbox.random.uniform", no_jitter):
            for expected in (30, 60, 120, 240):
                tick = timezone.now()
                claimed = delivery_outbox.claim_due(limit=1)
                self.assertEqual(len(claimed), 1)
                delivery_outbox.mark_failed(claimed[0], "boom", random_fn=no_jitter, now=tick)
                row.refresh_from_db()
                delay = (row.next_attempt_at - row.last_attempt_at).total_seconds()
                self.assertAlmostEqual(delay, expected, delta=1)
                self.assertEqual(row.status, "failed")
                # Make the row due again for the next measured attempt.
                OutboxEvent.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now())
            # The fifth attempt exhausts max_attempts: the row dead-letters.
            claimed = delivery_outbox.claim_due(limit=1)
            self.assertEqual(len(claimed), 1)
            delivery_outbox.mark_failed(claimed[0], "boom", random_fn=no_jitter)
            row.refresh_from_db()
            self.assertEqual(row.attempts, 5)
            self.assertEqual(row.status, "dead")
            self.assertEqual(delivery_outbox.claim_due(limit=1), [])

    def test_recover_stuck_revives_pending_and_deadletters_exhausted(self):
        now = timezone.now()
        fresh = self.invite_row(dedupe_key="fresh-claim", status="claimed", attempts=1,
                                claimed_at=now - timedelta(seconds=30))
        stuck = self.invite_row(dedupe_key="stuck-claim", status="claimed", attempts=1,
                                claimed_at=now - timedelta(minutes=11))
        exhausted = self.invite_row(dedupe_key="spent-claim", status="claimed", attempts=5,
                                    claimed_at=now - timedelta(minutes=11))
        self.assertEqual(delivery_outbox.recover_stuck(older_than_minutes=10, now=now), 2)
        fresh.refresh_from_db()
        stuck.refresh_from_db()
        exhausted.refresh_from_db()
        self.assertEqual(fresh.status, "claimed")
        self.assertEqual(stuck.status, "pending")
        self.assertEqual(stuck.attempts, 1)
        self.assertEqual(exhausted.status, "dead")
        self.assertEqual(exhausted.attempts, 5)

    # -- process_due channel handling ----------------------------------------

    def test_process_due_delivers_email_and_updates_participant(self):
        row = self.invite_row()
        with patch("app.surveys.services.distribution_service.send_mail", return_value=1) as send:
            delivery_outbox.process_due()
        send.assert_called_once()
        self.assertIn(self.person.token, send.call_args.args[1])
        self.assertIn(self.person.token, send.call_args.kwargs["html_message"])
        row.refresh_from_db()
        self.person.refresh_from_db()
        self.assertEqual(row.status, "delivered")
        self.assertEqual(row.outcome, "sent")
        self.assertEqual(self.person.delivery_status, "sent")
        self.assertIsNotNone(self.person.sent_at)
        self.assertEqual(self.person.delivery_error, "")

    def test_graph_channel_unconfigured_fails_with_clear_error(self):
        row = self.invite_row(channel="graph")
        with patch("app.surveys.services.distribution_service.send_mail") as send:
            delivery_outbox.process_due()
        send.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, "failed")
        self.assertIn("not configured", row.error)
        self.assertIn("GRAPH_SENDER", row.error)
        self.person.refresh_from_db()
        self.assertNotEqual(self.person.delivery_status, "sent")

    def test_unknown_channel_dead_letters(self):
        row = self.invite_row(channel="sms")
        delivery_outbox.process_due()
        row.refresh_from_db()
        self.assertEqual(row.status, "dead")
        self.assertIn("Unknown delivery channel", row.error)

    # -- ambiguous sends ------------------------------------------------------

    def test_uncertain_timeout_is_marked_failed_not_resent(self):
        row = self.invite_row()
        with patch("app.surveys.services.distribution_service.send_mail",
                   side_effect=TimeoutError("connection lost mid-RCPT")):
            delivery_outbox.process_due()
        row.refresh_from_db()
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.outcome, "uncertain")
        self.assertIn("TimeoutError", row.error)
        # process_due must never resend an uncertain row.
        with patch("app.surveys.services.distribution_service.send_mail", return_value=1) as send:
            delivery_outbox.process_due()
        send.assert_not_called()
        row.refresh_from_db()
        self.assertEqual(row.status, "failed")
        self.person.refresh_from_db()
        self.assertEqual(self.person.delivery_status, "failed")

    def test_reconcile_marks_delivered_or_dead(self):
        row = self.invite_row()
        with patch("app.surveys.services.distribution_service.send_mail",
                   side_effect=ConnectionError("lost after DATA")):
            delivery_outbox.process_due()
        other = self.invite_row(dedupe_key="invite:other:invitation")
        delivery_outbox.claim_due()
        delivery_outbox.mark_delivered(other)
        # Only uncertain rows may be reconciled.
        with self.assertRaises(ValidationError):
            delivery_outbox.reconcile_uncertain(other, "delivered")
        resolved = delivery_outbox.reconcile_uncertain(row, "delivered", "recipient confirmed receipt")
        self.assertEqual(resolved.status, "delivered")
        self.assertEqual(resolved.outcome, "reconciled")
        self.assertIn("recipient confirmed receipt", resolved.error)
        late = self.invite_row(dedupe_key="invite:late:invitation")
        with patch("app.surveys.services.distribution_service.send_mail",
                   side_effect=ConnectionError("lost after DATA")):
            delivery_outbox.process_due()
        dropped = delivery_outbox.reconcile_uncertain(late, "dead", "provider reports dropped")
        dropped.refresh_from_db()
        self.assertEqual(dropped.status, "dead")
        # Both stay terminal: re-enqueuing is refused.
        with self.assertRaises(delivery_outbox.AlreadyDelivered):
            delivery_outbox.enqueue("email", "invite:late:invitation", {}, "a")

    # -- reminder loop ---------------------------------------------------------

    def test_reminder_enqueue_dedupe_and_suppression(self):
        self.person.delivery_status = "sent"
        self.person.sent_at = timezone.now() - timedelta(days=8)
        self.person.save()
        self.survey.settings["reminders_enabled"] = True
        self.survey.save()
        bounced = Participant.objects.create(survey=self.survey, email="b@example.org", token="link-2",
                                             delivery_status="bounced",
                                             sent_at=timezone.now() - timedelta(days=8))
        declined = Participant.objects.create(survey=self.survey, email="c@example.org", token="link-3",
                                              delivery_status="sent", declined_at=timezone.now(),
                                              sent_at=timezone.now() - timedelta(days=8))
        done = Participant.objects.create(survey=self.survey, email="d@example.org", token="link-4",
                                           delivery_status="sent", completed_at=timezone.now(),
                                           sent_at=timezone.now() - timedelta(days=8))
        self.assertEqual(delivery_outbox.enqueue_due_reminders(), 1)
        self.assertEqual(delivery_outbox.enqueue_due_reminders(), 0)
        row = OutboxEvent.objects.get()
        self.assertEqual(row.status, "pending")
        self.assertEqual(row.dedupe_key,
                         f"reminder:{self.person.pk}:{self.person.sent_at.date().isoformat()}")
        self.assertEqual(row.payload["participant_id"], self.person.pk)
        for person in (bounced, declined, done):
            self.assertFalse(OutboxEvent.objects.filter(payload__participant_id=person.pk).exists())

    # -- jobs loop ---------------------------------------------------------------

    def test_run_survey_jobs_recovers_and_drains_outbox(self):
        row = self.invite_row()
        OutboxEvent.objects.filter(pk=row.pk).update(status="claimed", attempts=1,
                                                     claimed_at=timezone.now() - timedelta(minutes=30))
        with patch("app.surveys.services.distribution_service.send_mail", return_value=1) as send:
            call_command("run_survey_jobs", "--once", stdout=StringIO(), stderr=StringIO())
        row.refresh_from_db()
        # Recovered from the stuck claim and then delivered in the same cycle.
        self.assertEqual(row.status, "delivered")
        send.assert_called_once()

    # -- eligible() suppression ----------------------------------------------------

    def test_bounced_and_complained_are_excluded_from_eligible(self):
        Participant.objects.create(survey=self.survey, email="bounce@example.org", token="b1",
                                   delivery_status="bounced")
        Participant.objects.create(survey=self.survey, email="complain@example.org", token="c1",
                                   delivery_status="complained")
        self.assertEqual(set(eligible(self.survey, None).values_list("email", flat=True)),
                         {"a@example.org"})


@override_settings(SURVEY_WEB_URL="https://surveys.example.org/",
                   DELIVERY_WEBHOOK_SECRET="hook-secret")
class BounceIngestionTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.save()
        self.other = Survey.objects.create(title="Other", tenant_id="b", status="active")
        self.person = Participant.objects.create(survey=self.survey, email="hit@example.org", token="t1")
        self.same_email = Participant.objects.create(survey=self.survey, email="HIT@example.org", token="t2")
        self.admin = User.objects.create_user("delivery-admin")
        Membership.objects.create(user=self.admin, tenant_id="a", role="admin")

    def post_events(self, events, channel="email", **kwargs):
        request = delivery_post({"channel": channel, "events": events}, **kwargs)
        return bounces.delivery_events(request)

    def test_hmac_valid_events_are_recorded_and_replay_is_idempotent(self):
        result = self.post_events([
            {"external_id": "p1", "kind": "sent", "email": "hit@example.org"},
            {"external_id": "p2", "kind": "bounced", "email": "hit@example.org",
             "detail": "550 mailbox unavailable"},
            {"external_id": "p3", "kind": "complained", "email": "other@example.org"},
            {"external_id": "p4", "kind": "dropped", "email": "gone@example.org"},
        ])
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["created"], 4)
        self.assertEqual(result.data["duplicates"], 0)
        self.assertEqual(result.data["participants_updated"], 2)
        self.person.refresh_from_db()
        self.assertEqual(self.person.delivery_status, "bounced")
        self.assertIn("550", self.person.delivery_error)
        self.same_email.refresh_from_db()
        self.assertEqual(self.same_email.delivery_status, "bounced")
        # All surveys: every participant with that address is suppressed.
        foreign = Participant.objects.create(survey=self.other, email="hit@example.org", token="t3")
        replay = self.post_events([{"external_id": "p2", "kind": "bounced", "email": "hit@example.org"}])
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay.data["created"], 0)
        self.assertEqual(replay.data["duplicates"], 1)
        self.assertEqual(DeliveryEvent.objects.count(), 4)
        foreign.refresh_from_db()
        self.assertEqual(foreign.delivery_status, "pending")

    def test_complained_marks_status_and_suppresses(self):
        result = self.post_events([{"external_id": "c1", "kind": "complained", "email": "hit@example.org"}])
        self.assertEqual(result.status_code, 200, result.data)
        self.person.refresh_from_db()
        self.assertEqual(self.person.delivery_status, "complained")
        self.assertEqual(eligible(self.survey, None).count(), 0)

    def test_single_event_object_is_accepted(self):
        request = delivery_post({"channel": "email", "external_id": "solo",
                                 "kind": "sent", "email": "hit@example.org"})
        result = bounces.delivery_events(request)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["created"], 1)

    def test_unknown_kind_rejected(self):
        result = self.post_events([{"external_id": "x", "kind": "opened", "email": "hit@example.org"}])
        self.assertEqual(result.status_code, 400)
        self.assertFalse(DeliveryEvent.objects.exists())

    def test_invalid_signature_rejected(self):
        result = self.post_events([{"external_id": "p9", "kind": "sent", "email": "hit@example.org"}],
                                  signature="0" * 64)
        self.assertEqual(result.status_code, 403)
        self.assertFalse(DeliveryEvent.objects.exists())
        # A missing signature header is also refused, never silently accepted.
        request = delivery_post({"channel": "email", "events": [{"external_id": "p9", "kind": "sent"}]})
        request.META.pop("HTTP_X_DELIVERY_SIGNATURE")
        self.assertEqual(bounces.delivery_events(request).status_code, 403)

    def test_stale_timestamp_rejected(self):
        result = self.post_events([{"external_id": "p8", "kind": "sent", "email": "hit@example.org"}],
                                  timestamp=time.time() - 600)
        self.assertEqual(result.status_code, 400)
        self.assertFalse(DeliveryEvent.objects.exists())

    def test_unconfigured_secret_returns_503(self):
        with override_settings(DELIVERY_WEBHOOK_SECRET=""):
            result = self.post_events([{"external_id": "p7", "kind": "sent"}])
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.data["detail"], "Delivery event ingestion is not configured.")
        self.assertFalse(DeliveryEvent.objects.exists())

    def test_response_never_exposes_participant_data(self):
        result = self.post_events([{"external_id": "p6", "kind": "bounced", "email": "hit@example.org"}])
        self.assertNotIn("hit@example.org", json.dumps(result.data))
        self.assertNotIn("token", json.dumps(result.data))

    def get_listing(self, survey=None):
        survey = survey or self.survey
        request = FACTORY.get(f"/api/v1/survey/surveys/{survey.pk}/participants/delivery-events/")
        force_authenticate(request, user=self.user)
        return bounces.participant_delivery_events(request, pk=survey.pk)

    def test_delivery_events_listing_permissions_and_counts(self):
        for external_id, kind, email in (("e1", "bounced", "hit@example.org"),
                                         ("e2", "complained", "HIT@example.org"),
                                         ("e3", "sent", "missing@example.org")):
            self.assertEqual(self.post_events([{"external_id": external_id, "kind": kind,
                                               "email": email}]).status_code, 200)
        result = self.get_listing()
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["count"], 2)
        self.assertEqual(result.data["counts"], {"sent": 0, "bounced": 1, "complained": 1, "dropped": 0})
        rows = result.data["results"]
        self.assertEqual({row["kind"] for row in rows}, {"bounced", "complained"})
        for row in rows:
            for key in ("id", "channel", "external_id", "kind", "email", "occurred_at", "created_at"):
                self.assertIn(key, row)
        # View invitations permission is enforced.
        self.member.permissions = {"view_invitations": False}
        self.member.save()
        self.assertEqual(self.get_listing().status_code, 403)
        self.member.permissions = {}
        self.member.save()
        # Other tenants get a 404.
        outsider = User.objects.create_user("outsider")
        Membership.objects.create(user=outsider, tenant_id="b", role="admin")
        request = FACTORY.get(f"/api/v1/survey/surveys/{self.survey.pk}/participants/delivery-events/")
        force_authenticate(request, user=outsider)
        self.assertEqual(bounces.participant_delivery_events(request, pk=self.survey.pk).status_code, 404)

    def test_reconcile_endpoint_marks_delivered_or_dead(self):
        row = OutboxEvent.objects.create(channel="email", dedupe_key="invite:9:invitation",
                                         tenant_id="a", attempts=1, status="failed",
                                         outcome="uncertain", error="TimeoutError",
                                         payload={"participant_id": self.person.pk})

        def reconcile(user, data):
            request = FACTORY.post("/api/v1/survey/delivery/reconcile/", data, format="json")
            force_authenticate(request, user=user)
            return bounces.reconcile_uncertain_events(request)

        result = reconcile(self.admin, {"id": row.pk, "resolution": "delivered", "note": "confirmed"})
        self.assertEqual(result.status_code, 200, result.data)
        row.refresh_from_db()
        self.assertEqual(row.status, "delivered")
        self.assertEqual(row.outcome, "reconciled")
        # The reconciled row is terminal: only uncertain rows may be resolved.
        self.assertEqual(reconcile(self.admin, {"id": row.pk, "resolution": "dead"}).status_code, 400)
        # Non-admins are refused.
        other = OutboxEvent.objects.create(channel="email", dedupe_key="invite:10:invitation",
                                           tenant_id="a", attempts=1, status="failed",
                                           outcome="uncertain", payload={})
        self.assertEqual(reconcile(self.user, {"id": other.pk, "resolution": "dead"}).status_code, 403)
        other.refresh_from_db()
        self.assertEqual(other.status, "failed")
        # An invalid resolution is rejected.
        self.assertEqual(reconcile(self.admin, {"id": other.pk, "resolution": "resend"}).status_code, 400)
