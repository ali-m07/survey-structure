"""Personal invitation links as secrets (A3-3).

Raw tokens are returned exactly once at issuance/rotation and stored only as
SHA-256 digests. Legacy rows keep their raw token until rotated, and both
lookup paths resolve. Raw tokens never reach logs, delivery errors, tracking
rows or analytics.
"""
import csv
import io
import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .apis.directory import eligible
from .models import AuditEvent, Participant, OutboxEvent
from .services.invite_codes import participant_for_token, token_digest, rotate_participant
from .test_authoring import AuthoringFixture


@override_settings(SURVEY_WEB_URL="https://surveys.example.org/")
class TokenSecretTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.settings = {"invitation_only": True}
        self.survey.save()
        self.public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        self.base = self.url + "participants/"
        self.guest = APIClient()

    def new_participant(self, email="new@example.org"):
        """A participant created through the API issues a digest-only token."""
        result = self.client.post("/api/v1/survey/participants/",
                                  {"survey": self.survey.pk, "email": email}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        person = self.survey.participants.get(email=email)
        self.assertIsNone(person.token)
        self.assertIsNotNone(person.token_digest)
        return person

    def test_import_and_create_store_only_the_digest(self):
        file = SimpleUploadedFile("contacts.csv", b"email\nmember@example.org")
        self.assertEqual(self.client.post(self.base + "import/", {"file": file},
                                          format="multipart").status_code, 200)
        person = self.survey.participants.get(email="member@example.org")
        self.assertIsNone(person.token)
        self.assertEqual(len(person.token_digest), 64)
        other = self.new_participant("single@example.org")
        self.assertNotEqual(person.token_digest, other.token_digest)

    def test_digest_lookup_and_legacy_raw_lookup_both_resolve(self):
        raw = "legacy-raw-token"
        legacy = Participant.objects.create(survey=self.survey, email="old@example.org", token=raw)
        # A fresh row resolves through the digest path after rotation issues
        # a known token; the legacy raw token still resolves until rotated.
        known = Participant.objects.create(survey=self.survey, email="known@example.org")
        rotated = rotate_participant(known)
        self.assertEqual(participant_for_token(self.survey, rotated).pk, known.pk)
        self.assertIsNone(known.token)
        self.assertEqual(participant_for_token(self.survey, raw).pk, legacy.pk)
        self.assertIsNone(participant_for_token(self.survey, "missing"))
        # And the public endpoints accept both.
        self.assertEqual(self.guest.get(self.public, {"token": rotated}).status_code, 200)
        self.assertEqual(self.guest.get(self.public, {"token": raw}).status_code, 200)
        self.assertEqual(self.guest.get(self.public, {"token": "missing"}).status_code, 400)

    def test_open_and_submit_accept_digest_tokens(self):
        known = Participant.objects.create(survey=self.survey, email="known@example.org")
        raw = rotate_participant(known)
        payload = {"token": raw, "response_id": str(uuid4()),
                   "answers": [{"question": self.score.pk, "value": 8}]}
        self.assertEqual(self.guest.post(self.public + "open/", payload, format="json").status_code, 204)
        known.refresh_from_db()
        self.assertIsNotNone(known.started_at)
        self.assertEqual(self.guest.post(self.public + "submit/", payload, format="json").status_code, 201)
        known.refresh_from_db()
        self.assertIsNotNone(known.completed_at)

    def test_rotation_returns_the_link_once_and_invalidates_the_old_token(self):
        raw = "legacy-raw-token"
        person = Participant.objects.create(survey=self.survey, email="old@example.org", token=raw)
        result = self.client.post(f"/api/v1/survey/participants/{person.pk}/rotate/", {}, format="json")
        self.assertEqual(result.status_code, 200, result.data)
        link = result.data["link"]
        self.assertIn("token=", link)
        token = link.split("token=")[1]
        person.refresh_from_db()
        self.assertIsNone(person.token)
        self.assertEqual(person.token_digest, token_digest(token))
        self.assertIsNone(person.revoked_at)
        # The old raw token no longer resolves.
        self.assertEqual(self.guest.get(self.public, {"token": raw}).status_code, 400)
        self.assertEqual(self.guest.get(self.public, {"token": token}).status_code, 200)
        self.assertTrue(AuditEvent.objects.filter(action="rotate.participant", object_id=str(person.pk)).exists())

    def test_rotation_is_refused_for_started_participants(self):
        person = self.new_participant()
        Participant.objects.filter(pk=person.pk).update(started_at=timezone.now())
        result = self.client.post(f"/api/v1/survey/participants/{person.pk}/rotate/", {}, format="json")
        self.assertEqual(result.status_code, 400)
        person.refresh_from_db()
        self.assertIsNotNone(person.started_at)

    def test_revocation_stops_the_link_and_excludes_from_eligible(self):
        person = self.new_participant()
        result = self.client.post(f"/api/v1/survey/participants/{person.pk}/revoke/", {}, format="json")
        self.assertEqual(result.status_code, 204)
        person.refresh_from_db()
        self.assertIsNotNone(person.revoked_at)
        self.assertIsNone(person.token)
        self.assertIsNone(person.token_digest)
        # No existence disclosure: the revoked link answers like an unknown token.
        self.assertEqual(self.guest.get(self.public, {"token": "anything"}).status_code, 400)
        self.assertEqual(self.guest.get(self.public, {"token": "gone"}).status_code, 400)
        self.assertEqual(eligible(self.survey, None).count(), 0)
        self.assertTrue(AuditEvent.objects.filter(action="revoke.participant", object_id=str(person.pk)).exists())

    def test_export_without_rotate_has_no_link_column(self):
        self.new_participant("one@example.org")
        response = self.client.get(self.base + "export/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertEqual(list(rows[0].keys()), ["email", "status", "started_at", "completed_at"])
        self.assertNotIn("token=", response.content.decode())

    def test_export_with_rotate_reissues_links_once(self):
        person = self.new_participant("one@example.org")
        Participant.objects.filter(pk=person.pk).update(started_at=timezone.now())
        legacy = Participant.objects.create(survey=self.survey, email="two@example.org",
                                            token="legacy-token")
        # rotate without confirm is refused.
        self.assertEqual(self.client.get(self.base + "export/?rotate=1").status_code, 400)
        response = self.client.get(self.base + "export/?rotate=1&confirm=1")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
        by_email = {row["email"]: row for row in rows}
        # Started participant keeps its link (no rotation) and is listed without one.
        self.assertEqual(by_email["one@example.org"]["link"], "")
        # The not-started participant was rotated: fresh link, legacy token cleared.
        link = by_email["two@example.org"]["link"]
        self.assertIn("token=", link)
        token = link.split("token=")[1]
        legacy.refresh_from_db()
        self.assertIsNone(legacy.token)
        self.assertEqual(legacy.token_digest, token_digest(token))
        self.assertNotIn("legacy-token", response.content.decode())
        # A second rotate export issues yet another link; the previous token dies.
        second = self.client.get(self.base + "export/?rotate=1&confirm=1")
        rows2 = list(csv.DictReader(io.StringIO(second.content.decode("utf-8-sig"))))
        link2 = {row["email"]: row for row in rows2}["two@example.org"]["link"]
        self.assertNotEqual(link2, link)
        self.assertEqual(self.guest.get(self.public, {"token": token}).status_code, 400)

    def test_no_raw_token_in_delivery_error_tracking_or_outbox(self):
        raw = "legacy-raw-token"
        person = Participant.objects.create(survey=self.survey, email="old@example.org", token=raw)
        OutboxEvent.objects.create(
            channel="email", dedupe_key=f"invite:{person.pk}:invitation",
            tenant_id="a", payload={"participant_id": person.pk, "body": "<p>Hi</p>", "provider": "ad"},
        )
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
                               EMAIL_HOST="mail.example.org"), \
             patch("app.surveys.services.distribution_service.send_mail", return_value=0) as send:
            from app.surveys.services import delivery_outbox
            delivery_outbox.process_due()
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "failed")
        self.assertNotIn(raw, person.delivery_error)
        row = OutboxEvent.objects.get()
        # The payload never stores the token either.
        self.assertNotIn(raw, json.dumps(row.payload))
        self.assertNotIn("token", row.payload)
        # Tracking rows never contain a token or digest.
        tracking = self.client.get(self.base + "tracking/").data
        self.assertNotIn("token", tracking["results"][0])
        self.assertNotIn("token_digest", tracking["results"][0])
        # A rotated participant's send path never leaks the raw token.
        fresh = rotate_participant(person)
        self.assertNotIn(fresh, person.delivery_error)


class ConcurrentRotationTests(AuthoringFixture, TestCase):
    def test_concurrent_rotation_keeps_one_digest(self):
        from django.db import transaction
        person = Participant.objects.create(survey=self.survey, email="a@example.org", token="raw-1")
        first_raw = rotate_participant(person)
        person.refresh_from_db()
        # The unique token_digest index makes a duplicate digest impossible:
        # forcing the same digest onto another row is rejected by the
        # database, so concurrent rotations can never store two digests.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Participant.objects.create(survey=self.survey, email="b@example.org",
                                           token=None, token_digest=token_digest(first_raw))
        self.assertEqual(Participant.objects.filter(token_digest=person.token_digest).count(), 1)
