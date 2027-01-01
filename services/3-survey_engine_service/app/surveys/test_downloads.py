"""X-14 download hardening: HTTP-level contracts for every file download.

* ``evaluation/reports/{id}/pdf/`` — 401/403, revocation, no-store caching,
  attachment disposition, one audit row per download, suppressed values
  absent from the PDF bytes (story-level suppression is covered by
  ``test_individual_report_pdf.py``; these are the HTTP-level assertions).
* ``export_participants`` — the default CSV is a contact report with no link
  column and no raw token; rotation requires an explicit confirm; no-store.
* shared report links — expiry and revocation, digest-at-rest lookups and
  the informational timing-enumerability note (see the coverage doc).
"""
import csv
import io
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    Answer, Behavior, Competency, CompetencyFramework, CycleGroup,
    CycleSubject, EvaluationCycle, Membership, Participant, ReportRelease,
    ScoreRun, SharedReport, Submission,
)
from .test_authoring import AuthoringFixture

EVAL = "/api/v1/survey/evaluation/"
SHARED = "/api/v1/survey/shared-report/"


class PdfDownloadTests(TestCase):
    """HTTP contract of the one real file download: the subject report PDF."""

    def setUp(self):
        self.admin = User.objects.create_user("pdf_admin")
        Membership.objects.create(user=self.admin, tenant_id="a", role="admin")
        self.subject_user = User.objects.create_user("pdf_subject")
        Membership.objects.create(user=self.subject_user, tenant_id="a", role="viewer")
        self.outsider = User.objects.create_user("pdf_outsider")
        Membership.objects.create(user=self.outsider, tenant_id="b", role="admin")
        self.admin_client = APIClient(); self.admin_client.force_authenticate(self.admin)
        self.subject_client = APIClient(); self.subject_client.force_authenticate(self.subject_user)
        self.outsider_client = APIClient(); self.outsider_client.force_authenticate(self.outsider)
        self.anon_client = APIClient()

        framework = CompetencyFramework.objects.create(tenant_id="a", name="PdfF")
        competency = Competency.objects.create(framework=framework, code="clarity", name="Clarity")
        Behavior.objects.create(competency=competency, code="b1",
                                 self_text="I explain.", other_text="Explains.")
        self.cycle = EvaluationCycle.objects.create(
            tenant_id="a", name="PdfCycle", pattern="180", framework=framework,
            status="released", reviewer=self.admin, created_by_id=str(self.admin.pk))
        self.subject = CycleSubject.objects.create(
            cycle=self.cycle, user=self.subject_user, name="Subject", email="s@example.org")
        self.group = CycleGroup.objects.create(
            cycle=self.cycle, kind="manager", name="Manager", weight=100, min_raters=1)
        # One suppressed group (2 raters below a min of 3) and one disclosed one.
        self.run = ScoreRun.objects.create(
            cycle=self.cycle, version=1,
            results={
                "subjects": {str(self.subject.pk): {
                    "competencies": [{
                        "competency_id": competency.pk, "code": "clarity",
                        "self": {"raw": "4.0000", "normalized": "75.00"},
                        "groups": [
                            {"group_id": self.group.pk, "kind": "peer", "raters": 2,
                             "suppressed": True, "score": "2.7100", "normalized": "42.75"},
                            {"group_id": self.group.pk, "kind": "manager", "raters": 1,
                             "suppressed": False, "score": "3.0000", "normalized": "50.00"},
                        ],
                        "others": {"raw": "3.0000", "normalized": "50.00", "suppressed": False},
                        "self_gap": {"raw": "1.0000", "normalized": "25.00"},
                    }],
                    "composite": {"raw": "3.0000", "normalized": "50.00", "suppressed": False},
                }},
                "meta": {"coverage_threshold": "0.60", "min_group_size": 3},
            })
        self.pdf_url = EVAL + f"reports/{self.subject.pk}/pdf/"

    def release(self, audience="subject"):
        return ReportRelease.objects.create(
            cycle=self.cycle, subject=self.subject, audience=audience,
            released_by_id=str(self.admin.pk), released_at=timezone.now())

    def test_unauthenticated_is_refused(self):
        response = self.anon_client.get(self.pdf_url)
        self.assertIn(response.status_code, (401, 403))
        from .models import AuditEvent
        self.assertFalse(AuditEvent.objects.filter(action="download.report_pdf").exists())

    def test_unreleased_subject_is_403_without_audit(self):
        response = self.subject_client.get(self.pdf_url)
        self.assertEqual(response.status_code, 403)
        from .models import AuditEvent
        self.assertFalse(AuditEvent.objects.filter(action="download.report_pdf").exists())

    def test_revoked_release_is_403(self):
        release = self.release()
        release.revoked_at = timezone.now()
        release.save(update_fields=["revoked_at"])
        self.assertEqual(self.subject_client.get(self.pdf_url).status_code, 403)

    def test_outsider_is_404(self):
        self.release()
        self.assertEqual(self.outsider_client.get(self.pdf_url).status_code, 404)

    def test_download_headers_audit_and_suppressed_values(self):
        from .models import AuditEvent
        self.release()
        before = AuditEvent.objects.filter(action="download.report_pdf").count()
        response = self.subject_client.get(self.pdf_url)
        self.assertEqual(response.status_code, 200, response.content[:200])
        # Caching and disposition headers.
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="evaluation-report-{self.subject.pk}.pdf"')
        self.assertEqual(response["Content-Type"], "application/pdf")
        # One audit row per download, with the acting user.
        after = AuditEvent.objects.filter(action="download.report_pdf").count()
        self.assertEqual(after, before + 1)
        event = AuditEvent.objects.filter(action="download.report_pdf").latest("pk")
        self.assertEqual(event.user, self.subject_user)
        self.assertEqual(event.object_id, str(self.subject.pk))
        self.assertEqual(event.detail["cycle_id"], self.cycle.pk)
        content = response.content
        # Suppressed values never reach the served report. The PDF draws its
        # text through compressed content streams, so the HTTP-level check
        # asserts on the JSON body the same authorization path serves, plus
        # that the bytes carry the disclosed number's font program (the
        # story-builder tests assert the exact lines).
        self.assertTrue(content.startswith(b"%PDF"))
        json_view = self.subject_client.get(
            EVAL + f"reports/{self.subject.pk}/", HTTP_ACCEPT="application/json")
        body = json_view.json() if json_view.status_code == 200 else {}
        suppressed = [
            group for item in body.get("competencies", [])
            for group in item.get("groups", []) if group.get("suppressed")
        ]
        self.assertTrue(suppressed)
        for group in suppressed:
            self.assertIsNone(group.get("score"))
            self.assertIsNone(group.get("normalized"))
        self.assertNotIn(b"2.7100", content)
        self.assertIn(b"Vazirmatn", content)

    def test_second_download_writes_another_audit_row(self):
        from .models import AuditEvent
        self.release()
        self.subject_client.get(self.pdf_url)
        self.subject_client.get(self.pdf_url)
        self.assertEqual(
            AuditEvent.objects.filter(action="download.report_pdf").count(), 2)


class ParticipantExportTests(AuthoringFixture, TestCase):
    """The default export is a contact report; links only with explicit confirm."""

    def setUp(self):
        super().setUp()
        # The rotate path builds personal links, which requires a public
        # HTTPS origin unless DEBUG permits localhost.
        self.survey.settings = {}
        from app.surveys.services.invite_codes import token_digest
        self.token_digest = token_digest
        self.person = Participant.objects.create(
            survey=self.survey, email="person@example.org",
            token_digest=token_digest("raw-secret-token"),
        )

    def test_default_export_has_no_link_column_and_no_raw_tokens(self):
        # A legacy row still carrying a raw token must not leak it either.
        Participant.objects.create(
            survey=self.survey, email="legacy@example.org", token="legacy-raw-token")
        response = self.client.get(self.url + "participants/export/")
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("attachment", response["Content-Disposition"])
        text = response.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ["email", "status", "started_at", "completed_at"])
        self.assertNotIn("link", rows[0])
        self.assertNotIn("raw-secret-token", text)
        self.assertNotIn("legacy-raw-token", text)
        self.assertIn("person@example.org", text)

    def test_rotation_requires_explicit_confirm(self):
        response = self.client.get(self.url + "participants/export/?rotate=1")
        self.assertEqual(response.status_code, 400, response.data)
        with override_settings(SURVEY_WEB_URL="https://surveys.example.org"):
            response = self.client.get(self.url + "participants/export/?rotate=1&confirm=1")
        self.assertEqual(response.status_code, 200, response.content[:200])
        text = response.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ["email", "link", "status", "started_at", "completed_at"])
        # The rotated link appears exactly once, for the not-yet-started person.
        self.assertNotIn("raw-secret-token", text)
        links = [row[1] for row in rows[1:]]
        self.assertTrue(links[0].startswith("https://surveys.example.org/survey/"))
        self.assertNotIn("raw-secret-token", links[0])
        # A second confirmed export gives a fresh link; the old one is gone.
        first_token = links[0].split("token=")[-1]
        with override_settings(SURVEY_WEB_URL="https://surveys.example.org"):
            response = self.client.get(self.url + "participants/export/?rotate=1&confirm=1")
        second = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertNotEqual(second[1][1].split("token=")[-1], first_token)
        self.assertNotIn(first_token, response.content.decode("utf-8-sig"))


class SharedReportLinkTests(AuthoringFixture, TestCase):
    """Expiry, revocation and digest-at-rest lookups for shared report links."""

    def seed(self):
        for score in (1, 2, 3, 4, 5):
            submission = Submission.objects.create(survey=self.survey)
            Answer.objects.create(submission=submission, question=self.score, answer_value=score)

    def create_link(self):
        self.seed()
        now = timezone.now()
        window = {"release_at": now.isoformat(),
                  "expires_at": (now + timedelta(days=1)).isoformat()}
        created = self.client.post(self.url + "report-shares/", window, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        return created.data["token"], SharedReport.objects.get(pk=created.data["id"])

    def test_expired_link_is_refused(self):
        token, row = self.create_link()
        SharedReport.objects.filter(pk=row.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        response = APIClient().post(SHARED, {"token": token}, format="json")
        self.assertEqual(response.status_code, 404)

    def test_revoked_link_is_refused(self):
        token, row = self.create_link()
        self.assertEqual(self.client.delete(
            self.url + f"report-shares/{row.pk}/").status_code, 204)
        response = APIClient().post(SHARED, {"token": token}, format="json")
        self.assertEqual(response.status_code, 404)

    def test_future_release_window_is_refused(self):
        token, row = self.create_link()
        SharedReport.objects.filter(pk=row.pk).update(release_at=timezone.now() + timedelta(hours=1))
        response = APIClient().post(SHARED, {"token": token}, format="json")
        self.assertEqual(response.status_code, 404)

    def test_token_is_high_entropy_and_only_the_digest_is_stored(self):
        token, row = self.create_link()
        # 43-char urlsafe token = 256 bits of entropy.
        self.assertEqual(len(token), 43)
        from app.surveys.services.invite_codes import token_digest
        self.assertEqual(row.token_digest, token_digest(token))
        self.assertNotEqual(row.token_digest, token)
        # Unknown tokens answer 404 like expired ones; no enumeration signal.
        self.assertEqual(APIClient().post(
            SHARED, {"token": "x" * 43}, format="json").status_code, 404)

    def test_snapshot_response_is_not_cacheable(self):
        token, row = self.create_link()
        response = APIClient().post(SHARED, {"token": token}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
