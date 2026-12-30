import hashlib
import hmac
import json
import socket
import uuid
from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from .models import AuditEvent, Membership, Submission, Webhook, WebhookDelivery
from .services import webhooks as service
from .test_authoring import AuthoringFixture


def fake_addrinfo(ip):
    def resolver(host, port, *args, **kwargs):
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
        return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]
    return resolver


PUBLIC_IP = "93.184.216.34"
PRIVATE_IP = "10.0.0.7"
WEBHOOKS_URL = "/api/v1/survey/"


class WebhookConsoleFixture(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.member.role = "admin"
        self.member.save()
        self.survey.status = "active"
        self.survey.save()
        self.hook = Webhook.objects.create(
            survey=self.survey, url="https://hooks.example.com/receiver", secret="test-secret-value",
        )
        self.hooks_url = f"{WEBHOOKS_URL}surveys/{self.survey.pk}/webhooks/"
        self.hook_url = f"{WEBHOOKS_URL}webhooks/{self.hook.pk}/"

    def submit(self):
        response = self.client.post(
            f"{WEBHOOKS_URL}public/surveys/{self.survey.pk}/submit/",
            {"response_id": str(uuid.uuid4()), "answers": [{"question": self.score.pk, "value": 9}]},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return WebhookDelivery.objects.get(webhook=self.hook, submission_id=response.data["id"])


class WebhookValidationTests(WebhookConsoleFixture):
    def create(self, url):
        return self.client.post(self.hooks_url, {"url": url}, format="json")

    def test_create_rejects_http_public_and_private_ip(self):
        self.assertEqual(self.create("http://hooks.example.com/receiver").status_code, 400)
        with patch("app.surveys.services.webhooks.socket.getaddrinfo", fake_addrinfo(PRIVATE_IP)):
            self.assertEqual(self.create("https://internal.example.com/hook").status_code, 400)
        with patch("app.surveys.services.webhooks.socket.getaddrinfo", fake_addrinfo("127.0.0.1")):
            self.assertEqual(self.create("https://localhost.example.com/hook").status_code, 400)

    def test_create_accepts_https_public_and_returns_raw_secret_once(self):
        with patch("app.surveys.services.webhooks.socket.getaddrinfo", fake_addrinfo(PUBLIC_IP)):
            response = self.create("https://hooks.example.com/receiver")
        self.assertEqual(response.status_code, 201, response.data)
        raw = response.data["secret"]
        self.assertGreaterEqual(len(raw), 32)
        self.assertNotIn(raw, self.client.get(self.hooks_url).content.decode())
        self.assertIn("masked_secret", self.client.get(self.hooks_url).data[0])
        self.assertTrue(AuditEvent.objects.filter(action="create.webhook").exists())

    def test_debug_allows_loopback_http_but_delivery_revalidates(self):
        from django.test import override_settings
        with override_settings(DEBUG=True), patch(
            "app.surveys.services.webhooks.socket.getaddrinfo", fake_addrinfo("127.0.0.1")
        ):
            response = self.create("http://127.0.0.1:9000/hook")
        self.assertEqual(response.status_code, 201, response.data)
        hook = Webhook.objects.get(pk=response.data["id"])
        delivery = self.submit_for(hook)
        with override_settings(DEBUG=False), patch(
            "app.surveys.services.webhooks.requests.post"
        ) as outbound:
            service.deliver(delivery)
            outbound.assert_not_called()
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "dead")
        self.assertIsNone(delivery.next_attempt_at)
        self.assertIn("public HTTPS", delivery.last_error)

    def submit_for(self, hook):
        submission = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        return WebhookDelivery.objects.create(
            webhook=hook, submission=submission, event_id=submission.response_id,
            next_attempt_at=timezone.now(),
        )


class WebhookDeliveryTests(WebhookConsoleFixture):
    def deliver_with(self, delivery, status_code=None, exc=None, random_fn=None):
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post"
        ) as outbound:
            if exc is not None:
                outbound.side_effect = exc
            else:
                outbound.return_value = Mock(status_code=status_code)
            service.deliver(delivery, random_fn=random_fn)
            return outbound

    def test_signature_headers_and_hmac_over_timestamp_body(self):
        delivery = self.submit()
        self.assertIsNotNone(delivery.event_id)
        self.assertEqual(str(delivery.event_id), str(delivery.submission.response_id))
        self.assertEqual(delivery.event_type, "response.completed")
        outbound = self.deliver_with(delivery, 204)
        headers = outbound.call_args.kwargs["headers"]
        body = outbound.call_args.kwargs["data"]
        self.assertEqual(headers["X-Porsnama-Event-Id"], str(delivery.event_id))
        self.assertEqual(headers["X-Porsnama-Signature-Version"], "v1")
        timestamp = headers["X-Porsnama-Timestamp"]
        self.assertTrue(timestamp.isdigit())
        expected = hmac.new(
            b"test-secret-value", timestamp.encode() + b"." + body, hashlib.sha256
        ).hexdigest()
        self.assertEqual(headers["X-Survey-Signature"], expected)
        payload = json.loads(body)
        self.assertEqual(payload["event_id"], str(delivery.event_id))
        self.assertEqual(payload["event"], "response.completed")
        self.assertEqual(outbound.call_args.kwargs["timeout"], 8)
        self.assertFalse(outbound.call_args.kwargs["allow_redirects"])

    def test_timestamp_is_fresh_per_attempt(self):
        delivery = self.submit()
        first = self.deliver_with(delivery, 500, random_fn=lambda a, b: 0)
        first_ts = first.call_args.kwargs["headers"]["X-Porsnama-Timestamp"]
        delivery.refresh_from_db()
        delivery.next_attempt_at = timezone.now()
        delivery.save(update_fields=["next_attempt_at"])
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post", return_value=Mock(status_code=200)
        ) as second, patch("app.surveys.services.webhooks.timezone.now",
                          return_value=timezone.now() + timedelta(seconds=120)):
            service.deliver(delivery, random_fn=lambda a, b: 0)
        self.assertNotEqual(first_ts, second.call_args.kwargs["headers"]["X-Porsnama-Timestamp"])

    def test_2xx_marks_delivered_with_response_status(self):
        delivery = self.submit()
        self.deliver_with(delivery, 202)
        delivery.refresh_from_db()
        self.hook.refresh_from_db()
        self.assertEqual(delivery.status, "delivered")
        self.assertEqual(delivery.response_status, 202)
        self.assertEqual(delivery.attempts, 1)
        self.assertIsNone(delivery.next_attempt_at)
        self.assertEqual(delivery.last_error, "")
        self.assertIsNotNone(delivery.delivered_at)
        self.assertIsNotNone(self.hook.last_success_at)
        self.assertEqual(self.hook.failure_count, 0)

    def test_500_schedules_retry_and_backoff_grows(self):
        delivery = self.submit()
        now = timezone.now()
        self.deliver_with(delivery, 500, random_fn=lambda a, b: 4)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "failed")
        self.assertEqual(delivery.response_status, 500)
        self.assertIn("HTTP 500", delivery.last_error)
        self.assertGreater(delivery.next_attempt_at, now)
        first_delay = (delivery.next_attempt_at - now).total_seconds()
        self.assertAlmostEqual(first_delay, 34, delta=1)
        delivery.next_attempt_at = now
        delivery.save(update_fields=["next_attempt_at"])
        self.deliver_with(delivery, 500, random_fn=lambda a, b: 4)
        delivery.refresh_from_db()
        self.assertEqual(delivery.attempts, 2)
        second_delay = (delivery.next_attempt_at - now).total_seconds()
        self.assertAlmostEqual(second_delay, 64, delta=1)
        self.assertGreater(second_delay, first_delay)
        self.hook.refresh_from_db()
        self.assertEqual(self.hook.failure_count, 2)

    def test_backoff_is_capped(self):
        self.assertEqual(service.backoff_delay(20, lambda a, b: 0), service.RETRY_CAP_SECONDS)
        self.assertEqual(service.backoff_delay(1, lambda a, b: 10), 40)
        self.assertEqual(service.backoff_delay(1, lambda a, b: 0), 30)

    def test_4xx_marks_terminal_failed_without_next_attempt(self):
        for status_code in (400, 404, 422):
            with self.subTest(status=status_code):
                delivery = self.submit()
                self.deliver_with(delivery, status_code, random_fn=lambda a, b: 0)
                delivery.refresh_from_db()
                self.assertEqual(delivery.status, "failed")
                self.assertEqual(delivery.response_status, status_code)
                self.assertIsNone(delivery.next_attempt_at)
                self.assertIn(f"HTTP {status_code}", delivery.last_error)
                delivery.delete()

    def test_408_and_429_are_retryable(self):
        for status_code in (408, 429):
            with self.subTest(status=status_code):
                delivery = self.submit()
                self.deliver_with(delivery, status_code, random_fn=lambda a, b: 0)
                delivery.refresh_from_db()
                self.assertEqual(delivery.status, "failed")
                self.assertIsNotNone(delivery.next_attempt_at)
                delivery.delete()

    def test_network_error_and_timeout_are_retryable_with_real_error(self):
        import requests
        for exc, needle in (
            (requests.ConnectionError("boom"), "Network error"),
            (requests.Timeout("slow"), "timed out"),
        ):
            with self.subTest(error=type(exc).__name__):
                delivery = self.submit()
                self.deliver_with(delivery, exc=exc, random_fn=lambda a, b: 0)
                delivery.refresh_from_db()
                self.assertEqual(delivery.status, "failed")
                self.assertIn(needle, delivery.last_error)
                self.assertIsNotNone(delivery.next_attempt_at)
                delivery.delete()

    def test_after_max_attempts_marks_dead(self):
        delivery = self.submit()
        delivery.max_attempts = 2
        delivery.save(update_fields=["max_attempts"])
        now = timezone.now()
        for _ in range(2):
            delivery.refresh_from_db()
            delivery.next_attempt_at = now
            delivery.save(update_fields=["next_attempt_at"])
            self.deliver_with(delivery, 503, random_fn=lambda a, b: 0)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "dead")
        self.assertEqual(delivery.attempts, 2)
        self.assertIsNone(delivery.next_attempt_at)
        self.assertIn("HTTP 503", delivery.last_error)
        self.assertEqual(service.claim_deliveries(now=timezone.now() + timedelta(hours=2)), [])

    def test_secret_never_appears_in_error_text_or_list_output(self):
        delivery = self.submit()
        self.deliver_with(
            delivery, exc=RuntimeError("bad https://hooks.example.com/r?token=abc123 secret=test-secret-value"),
            random_fn=lambda a, b: 0,
        )
        delivery.refresh_from_db()
        self.assertNotIn("test-secret-value", delivery.last_error)
        self.assertNotIn("abc123", delivery.last_error)
        listing = self.client.get(self.hooks_url)
        self.assertNotIn("test-secret-value", listing.content.decode())
        detail = self.client.get(self.hook_url + "deliveries/")
        self.assertNotIn("test-secret-value", detail.content.decode())


class WebhookClaimTests(WebhookConsoleFixture):
    def test_submit_rolls_back_outbox_and_response_together(self):
        original = service.enqueue

        def fail_after_enqueue(submission):
            original(submission)
            self.assertTrue(WebhookDelivery.objects.filter(submission=submission).exists())
            raise RuntimeError("abort transaction")

        with patch.object(service, "enqueue", fail_after_enqueue), self.assertRaises(RuntimeError):
            self.submit()
        self.assertFalse(Submission.objects.filter(survey=self.survey).exists())
        self.assertFalse(WebhookDelivery.objects.filter(webhook=self.hook).exists())

    def test_duplicate_producer_and_legacy_command_respect_claim(self):
        from django.core.management import call_command
        delivery = self.submit()
        service.enqueue(delivery.submission)
        self.assertEqual(self.hook.deliveries.count(), 1)
        service.claim_deliveries()
        with patch.object(service, "validate_url"), patch.object(service.requests, "post") as send:
            call_command("deliver_webhooks")
            service.deliver(delivery)
            send.assert_not_called()

    def test_crash_recovery_preserves_event_and_fences_old_result(self):
        delivery = self.submit()
        now = timezone.now()
        old, = service.claim_deliveries(now=now)
        later = now + timedelta(hours=1)
        current, = service.claim_deliveries(now=later)
        self.assertEqual(current.event_id, delivery.event_id)
        self.assertEqual(current.attempts, 2)
        service._finish(old, "success", 200, "", later, None)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "sending")
        delivery.max_attempts = 2
        delivery.save(update_fields=["max_attempts"])
        self.assertEqual(service.claim_deliveries(now=later + timedelta(hours=1)), [])
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "dead")
        self.assertIsNone(delivery.next_attempt_at)

    def test_claim_returns_disjoint_sets_sequentially(self):
        now = timezone.now()
        deliveries = []
        for _ in range(3):
            submission = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
            deliveries.append(WebhookDelivery.objects.create(
                webhook=self.hook, submission=submission, event_id=submission.response_id,
                next_attempt_at=now,
            ))
        first = service.claim_deliveries(now=now)
        second = service.claim_deliveries(now=now)
        first_ids = {item.pk for item in first}
        second_ids = {item.pk for item in second}
        self.assertEqual(len(first_ids), 3)
        self.assertEqual(first_ids & second_ids, set())
        for item in first:
            item.refresh_from_db()
            self.assertEqual(item.status, "sending")
            self.assertEqual(item.attempts, 1)
            self.assertIsNotNone(item.last_attempt_at)

    def test_claim_skips_not_due_disabled_and_exhausted(self):
        now = timezone.now()
        future = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        WebhookDelivery.objects.create(webhook=self.hook, submission=future, next_attempt_at=now + timedelta(minutes=5))
        exhausted = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        WebhookDelivery.objects.create(webhook=self.hook, submission=exhausted, next_attempt_at=now, attempts=5)
        dead = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        WebhookDelivery.objects.create(webhook=self.hook, submission=dead, status="dead", next_attempt_at=now)
        self.hook.enabled = False
        self.hook.save(update_fields=["enabled"])
        due = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        WebhookDelivery.objects.create(webhook=self.hook, submission=due, next_attempt_at=now)
        self.assertEqual(service.claim_deliveries(now=now), [])
        self.hook.enabled = True
        self.hook.save(update_fields=["enabled"])
        claimed = service.claim_deliveries(now=now)
        self.assertEqual([item.submission_id for item in claimed], [due.pk])

    def test_process_due_sends_each_claimed_attempt_once(self):
        now = timezone.now()
        for _ in range(2):
            submission = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
            WebhookDelivery.objects.create(
                webhook=self.hook, submission=submission, event_id=submission.response_id,
                next_attempt_at=now,
            )
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post", return_value=Mock(status_code=200)
        ) as outbound:
            results = service.process_due(now=now)
            self.assertEqual(len(results), 2)
            self.assertEqual(outbound.call_count, 2)
            self.assertEqual(service.process_due(now=now), [])
            self.assertEqual(outbound.call_count, 2)
        self.assertTrue(all(item.status == "delivered" for item in results))

    def test_run_survey_jobs_uses_claim_and_retry(self):
        from django.core.management import call_command
        from io import StringIO
        now = timezone.now()
        submission = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        delivery = WebhookDelivery.objects.create(
            webhook=self.hook, submission=submission, event_id=submission.response_id,
            next_attempt_at=now - timedelta(seconds=1),
        )
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post", return_value=Mock(status_code=500)
        ):
            call_command("run_survey_jobs", "--once", stdout=StringIO(), stderr=StringIO())
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, "failed")
        self.assertEqual(delivery.attempts, 1)
        self.assertIsNotNone(delivery.next_attempt_at)


class WebhookConsoleEndpointTests(WebhookConsoleFixture):
    def setUp(self):
        super().setUp()
        self.outside = User.objects.create_user("outsider")
        Membership.objects.create(user=self.outside, tenant_id="b", role="admin")
        self.viewer = User.objects.create_user("viewer")
        Membership.objects.create(user=self.viewer, tenant_id="a", role="viewer")
        self.delivery = self.submit()

    def test_deliveries_list_paginated_filtered(self):
        response = self.client.get(self.hook_url + "deliveries/?status=pending")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        row = response.data["results"][0]
        for key in ("id", "event_id", "event_type", "status", "attempts", "max_attempts",
                    "next_attempt_at", "last_attempt_at", "response_status", "last_error",
                    "delivered_at", "created_at", "submission"):
            self.assertIn(key, row)
        self.assertEqual(row["event_id"], str(self.delivery.event_id))
        self.assertEqual(response.data["results"], response.data["results"][:20])
        self.assertEqual(self.client.get(self.hook_url + "deliveries/?status=bogus").status_code, 400)

    def test_replay_resets_preserves_event_id_and_audits(self):
        self.delivery.status = "dead"
        self.delivery.attempts = 5
        self.delivery.max_attempts = 3
        self.delivery.next_attempt_at = None
        self.delivery.last_error = "HTTP 503"
        self.delivery.save()
        event_id = str(self.delivery.event_id)
        response = self.client.post(self.hook_url + f"deliveries/{self.delivery.pk}/replay/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, "pending")
        self.assertEqual(self.delivery.attempts, 0)
        self.assertEqual(self.delivery.max_attempts, 5)
        self.assertIsNotNone(self.delivery.next_attempt_at)
        self.assertEqual(str(self.delivery.event_id), event_id)
        self.assertEqual(response.data["event_id"], event_id)
        self.assertTrue(AuditEvent.objects.filter(action="replay.webhook_delivery").exists())

    def test_replay_delivered_or_sending_returns_409(self):
        for status in ("delivered", "sending"):
            with self.subTest(status=status):
                WebhookDelivery.objects.filter(pk=self.delivery.pk).update(status=status)
                response = self.client.post(self.hook_url + f"deliveries/{self.delivery.pk}/replay/", {}, format="json")
                self.assertEqual(response.status_code, 409)

    def test_replay_authorization_viewer_403_other_tenant_404(self):
        WebhookDelivery.objects.filter(pk=self.delivery.pk).update(status="failed")
        replay_url = self.hook_url + f"deliveries/{self.delivery.pk}/replay/"
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.client.post(replay_url, {}, format="json").status_code, 403)
        self.assertEqual(self.client.get(self.hook_url + "deliveries/").status_code, 404)
        self.client.force_authenticate(self.outside)
        self.assertEqual(self.client.post(replay_url, {}, format="json").status_code, 404)
        self.assertEqual(self.client.get(self.hook_url + "deliveries/").status_code, 404)
        self.client.force_authenticate(self.user)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, "failed")

    def test_rotate_secret_returns_new_secret_once_and_masks_list(self):
        old = self.hook.secret
        response = self.client.post(self.hook_url + "rotate-secret/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        new_secret = response.data["secret"]
        self.assertNotEqual(new_secret, old)
        self.assertGreaterEqual(len(new_secret), 32)
        self.hook.refresh_from_db()
        self.assertEqual(self.hook.secret, new_secret)
        self.assertIsNotNone(self.hook.rotated_at)
        self.assertTrue(AuditEvent.objects.filter(action="rotate.webhook").exists())
        listing = self.client.get(self.hooks_url)
        self.assertNotIn(new_secret, listing.content.decode())
        row = listing.data[0]
        self.assertEqual(row["masked_secret"], "••••" + new_secret[-4:])
        self.assertEqual(row["rotated_at"] is not None, True)
        for key in ("event_types", "last_success_at", "failure_count", "disabled_at",
                    "pending_count", "dead_count"):
            self.assertIn(key, row)
        self.assertEqual(row["pending_count"], 1)

    def test_rotate_secret_authorization(self):
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.client.post(self.hook_url + "rotate-secret/", {}, format="json").status_code, 403)
        self.client.force_authenticate(self.outside)
        self.assertEqual(self.client.post(self.hook_url + "rotate-secret/", {}, format="json").status_code, 404)
        self.hook.refresh_from_db()
        self.assertEqual(self.hook.secret, "test-secret-value")

    def test_test_endpoint_reports_real_outcome(self):
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post", return_value=Mock(status_code=500)
        ) as outbound:
            failed = self.client.post(self.hook_url + "test/", {}, format="json")
        self.assertEqual(failed.status_code, 200)
        self.assertEqual(failed.data["status"], "failed")
        self.assertEqual(failed.data["response_status"], 500)
        self.assertIn("500", failed.data["error"])
        headers = outbound.call_args.kwargs["headers"]
        body = json.loads(outbound.call_args.kwargs["data"])
        self.assertEqual(body["event"], "webhook.test")
        self.assertEqual(headers["X-Porsnama-Event-Id"], body["event_id"])
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post", return_value=Mock(status_code=204)
        ):
            delivered = self.client.post(self.hook_url + "test/", {}, format="json")
        self.assertEqual(delivered.data["status"], "delivered")
        self.assertEqual(delivered.data["response_status"], 204)
        self.assertEqual(delivered.data["error"], "")
        self.assertNotEqual(delivered.data["event_id"], body["event_id"])

    def test_test_endpoint_requires_write_and_tenant(self):
        self.client.force_authenticate(self.viewer)
        self.assertEqual(self.client.post(self.hook_url + "test/", {}, format="json").status_code, 403)
        self.client.force_authenticate(self.outside)
        self.assertEqual(self.client.post(self.hook_url + "test/", {}, format="json").status_code, 404)

    def test_legacy_detail_post_delivers_due_once(self):
        self.delivery.next_attempt_at = timezone.now()
        self.delivery.save(update_fields=["next_attempt_at"])
        with patch("app.surveys.services.webhooks.validate_url"), patch(
            "app.surveys.services.webhooks.requests.post", return_value=Mock(status_code=200)
        ) as outbound:
            response = self.client.post(self.hook_url, {}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(outbound.call_count, 1)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, "delivered")
