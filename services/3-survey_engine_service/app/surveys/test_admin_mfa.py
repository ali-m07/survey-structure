import os
from datetime import datetime, timedelta, timezone

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import AdminMFA, AuditEvent, Membership
from .services import mfa as mfa_service

API = "/api/v1/survey/"

def _code_for(mfa, step_offset=0):
    """Code for a fixed step relative to the current one (deterministic)."""
    current = mfa_service._counter(datetime.now(timezone.utc))
    return mfa_service.totp_code(
        mfa_service.open_secret(mfa.secret), mfa_service.step_start(current + step_offset))


class TotpServiceTests(TestCase):
    def test_generated_codes_roundtrip(self):
        secret = mfa_service.generate_totp_secret()
        now = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)
        code = mfa_service.totp_code(secret, now)
        self.assertEqual(len(code), 6)
        self.assertEqual(mfa_service.verify_totp(secret, code, for_time=now), mfa_service._counter(now))
        # ±1 step window accepts neighbouring codes (fresh markers).
        for offset in (-30, 30):
            shifted = mfa_service.totp_code(secret, now + timedelta(seconds=offset))
            self.assertIsNotNone(
                mfa_service.verify_totp(secret, shifted, for_time=now + timedelta(seconds=offset))
            )
        # Outside the window is rejected.
        far = mfa_service.totp_code(secret, now + timedelta(seconds=120))
        self.assertIsNone(mfa_service.verify_totp(secret, far, for_time=now))

    def test_replay_is_rejected_and_last_used_marker_blocks_earlier_steps(self):
        secret = mfa_service.generate_totp_secret()
        now = datetime.now(timezone.utc)
        code = mfa_service.totp_code(secret, now)
        accepted = mfa_service.verify_totp(secret, code, for_time=now)
        marker = mfa_service.step_start(accepted)
        self.assertEqual(marker.tzinfo, timezone.utc)
        self.assertEqual(mfa_service._counter(marker), accepted)
        # The same code, and codes from earlier steps, are refused afterwards.
        self.assertIsNone(mfa_service.verify_totp(secret, code, for_time=now, last_used_at=marker))
        earlier = mfa_service.totp_code(secret, now - timedelta(seconds=30))
        self.assertIsNone(mfa_service.verify_totp(secret, earlier, for_time=now, last_used_at=marker))
        # A later step still verifies.
        later = mfa_service.totp_code(secret, now + timedelta(seconds=30))
        self.assertIsNotNone(mfa_service.verify_totp(secret, later, for_time=now + timedelta(seconds=30)))

    def test_recovery_codes_are_hashed_and_single_use(self):
        codes = mfa_service.generate_recovery_codes()
        self.assertEqual(len(codes), 8)
        user = User.objects.create_user("mfa_recovery")
        mfa = AdminMFA.objects.create(
            user=user, secret=mfa_service.generate_totp_secret(), confirmed_at=datetime.now(timezone.utc),
            recovery_codes=[mfa_service.hash_recovery_code(c) for c in codes],
        )
        self.assertTrue(mfa_service.use_recovery_code(mfa, codes[0]))
        self.assertFalse(mfa_service.use_recovery_code(mfa, codes[0]))
        self.assertTrue(mfa_service.use_recovery_code(mfa, " " + codes[1] + " "))
        self.assertEqual(len(mfa.recovery_codes), 6)
        self.assertFalse(mfa_service.use_recovery_code(mfa, "not-a-code"))


@override_settings(ROOT_URLCONF="app.surveys.test_urlconf")
class MfaApiTests(TestCase):
    """Runs against app.surveys.test_urlconf so the routes resolve even before
    they are added to apis/urls.py (see apis/security_urls.py)."""

    def setUp(self):
        self.user = User.objects.create_user("mfa_user", password="pass-123456")
        Membership.objects.create(user=self.user, tenant_id="a", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.anon = APIClient()

    def enroll(self):
        response = self.client.post(API + "auth/mfa/enroll/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        mfa = AdminMFA.objects.get(user=self.user)
        return response.data, mfa

    def confirm(self, mfa, response_data):
        response = self.client.post(
            API + "auth/mfa/confirm/", {"code": _code_for(mfa)}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_status_requires_authentication(self):
        # SessionAuthentication (first in DEFAULT_AUTHENTICATION_CLASSES) has
        # no authenticate_header, so DRF answers anonymous requests with 403.
        self.assertIn(self.anon.get(API + "auth/mfa/").status_code, (401, 403))

    def test_enroll_confirm_status_and_audit(self):
        data, mfa = self.enroll()
        self.assertIn("secret", data)
        self.assertTrue(data["otpauth_url"].startswith("otpauth://totp/Porsnama:mfa_user?"))
        self.assertEqual(mfa.confirmed_at, None)
        # Confirm requires a valid code.
        self.assertEqual(self.client.post(
            API + "auth/mfa/confirm/", {"code": "000000"}, format="json"
        ).status_code, 400)
        result = self.confirm(mfa, data)
        self.assertEqual(len(result["recovery_codes"]), 8)
        mfa.refresh_from_db()
        self.assertIsNotNone(mfa.confirmed_at)
        # Codes are stored hashed; the plaintext never reappears.
        stored = mfa.recovery_codes
        self.assertNotIn(result["recovery_codes"][0], stored)
        self.assertIn(mfa_service.hash_recovery_code(result["recovery_codes"][0]), stored)
        status = self.client.get(API + "auth/mfa/")
        self.assertEqual(status.status_code, 200)
        self.assertTrue(status.data["confirmed"])
        self.assertEqual(status.data["recovery_codes_remaining"], 8)
        self.assertTrue(AuditEvent.objects.filter(action="mfa.enroll").exists())
        self.assertTrue(AuditEvent.objects.filter(action="mfa.confirm").exists())

    def test_verify_rejects_replayed_code(self):
        _, mfa = self.enroll()
        self.confirm(mfa, None)
        mfa.refresh_from_db()
        # Verify a code from a later step, then one from a still later step.
        first = _code_for(mfa, 1)
        self.assertEqual(self.client.post(API + "auth/mfa/verify/", {"code": first}, format="json").status_code, 200)
        mfa.refresh_from_db()
        # The same code, and the current step's code, are both refused now.
        self.assertEqual(self.client.post(API + "auth/mfa/verify/", {"code": first}, format="json").status_code, 400)
        self.assertEqual(self.client.post(
            API + "auth/mfa/verify/", {"code": _code_for(mfa, 0)}, format="json"
        ).status_code, 400)
        mfa.refresh_from_db()
        # The first code's step is now before the marker: refused.
        self.assertEqual(self.client.post(API + "auth/mfa/verify/", {"code": first}, format="json").status_code, 400)

    def test_remove_requires_current_code(self):
        _, mfa = self.enroll()
        self.confirm(mfa, None)
        mfa.refresh_from_db()
        self.assertEqual(self.client.delete(API + "auth/mfa/").status_code, 400)
        response = self.client.delete(
            API + "auth/mfa/", {"code": _code_for(mfa, 1)}, format="json"
        )
        self.assertEqual(response.status_code, 204, response.data)
        self.assertFalse(AdminMFA.objects.filter(user=self.user).exists())
        # Unconfirmed MFA can be removed without a code.
        self.enroll()
        self.assertEqual(self.client.delete(API + "auth/mfa/").status_code, 204)

    def test_recovery_endpoint_consumes_code_once(self):
        _, mfa = self.enroll()
        result = self.confirm(mfa, None)
        code = result["recovery_codes"][3]
        self.assertEqual(self.client.post(API + "auth/mfa/recovery/", {"code": code}, format="json").status_code, 200)
        self.assertEqual(self.client.post(API + "auth/mfa/recovery/", {"code": code}, format="json").status_code, 400)
        mfa.refresh_from_db()
        self.assertEqual(len(mfa.recovery_codes), 7)


@override_settings(ROOT_URLCONF="app.surveys.test_urlconf")
class LoginMfaFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("mfa_login", password="pass-123456")
        Membership.objects.create(user=self.user, tenant_id="a", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.mfa = AdminMFA.objects.create(user=self.user, secret=mfa_service.generate_totp_secret())
        self.login_url = API + "auth/login/"
        self.anon = APIClient()

    def confirm_mfa(self):
        response = self.client.post(
            API + "auth/mfa/confirm/", {"code": _code_for(self.mfa)}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.mfa.refresh_from_db()
        return response.data

    def login(self, **extra):
        payload = {"username": "mfa_login", "password": "pass-123456"}
        payload.update(extra)
        return self.anon.post(self.login_url, payload, format="json")

    def test_login_without_mfa_when_unconfirmed(self):
        response = self.login()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("token", response.data)

    def test_confirmed_mfa_requires_code_and_issues_token_with_valid_code(self):
        self.confirm_mfa()
        response = self.login()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["detail"], "mfa_required")
        self.assertNotIn("token", response.data)
        # One code string for both logins: the second use is a true replay
        # even if the 30-second TOTP step boundary passes mid-test (recomputing
        # the code after a boundary crossing yields a genuinely new step and
        # made this assertion time-dependent).
        code = _code_for(self.mfa, 1)
        response = self.login(mfa_code=code)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("token", response.data)
        # The used step cannot log in again (replay of that step is refused).
        self.mfa.refresh_from_db()
        self.assertEqual(self.login(mfa_code=code).status_code, 401)

    def test_wrong_code_is_rejected(self):
        self.confirm_mfa()
        response = self.login(mfa_code="000000")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["detail"], "mfa_required")

    def test_recovery_code_works_once_then_is_rejected(self):
        codes = self.confirm_mfa()["recovery_codes"]
        response = self.login(mfa_recovery=codes[0])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("token", response.data)
        response = self.login(mfa_recovery=codes[0])
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["detail"], "mfa_required")
        self.mfa.refresh_from_db()
        self.assertEqual(len(self.mfa.recovery_codes), 7)


@override_settings(MFA_REQUIRED_FOR_ADMINS=True, ROOT_URLCONF="app.surveys.test_urlconf")
class AdminMfaEnforcementTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("enforced_admin", password="pass-123456")
        Membership.objects.create(user=self.admin, tenant_id="a", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_admin_without_confirmed_mfa_is_refused_on_member_admin(self):
        response = self.client.post(
            API + "members/", {"username": "nobody", "role": "viewer"}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("two-factor", str(response.data))
        # A confirmed factor lifts the block.
        mfa = AdminMFA.objects.create(user=self.admin, secret=mfa_service.generate_totp_secret())
        self.client.post(API + "auth/mfa/confirm/", {"code": _code_for(mfa)}, format="json")
        # A second admin exists; adding them as viewer passes the last-admin guard.
        second = User.objects.create_user("second_admin")
        Membership.objects.create(user=second, tenant_id="a", role="admin")
        response = self.client.post(
            API + "members/", {"username": "second_admin", "role": "viewer"}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_setting_defaults_off(self):
        with override_settings(MFA_REQUIRED_FOR_ADMINS=False):
            # The 403 MFA gate is gone; only normal member-admin validation applies.
            response = self.client.post(
                API + "members/", {"username": "nobody", "role": "viewer"}, format="json"
            )
            self.assertEqual(response.status_code, 404)  # unknown user, not an MFA 403
            self.assertNotIn("two-factor", str(response.data))


class SecretSealingTests(TestCase):
    """At-rest sealing of the TOTP secret (X-14)."""

    def test_secret_is_sealed_and_opens(self):
        from unittest import mock
        from app.surveys.services import mfa as service
        plain = service.generate_totp_secret()
        with mock.patch.dict(os.environ, {'MFA_SECRET_KEY': 'unit-test-key'}):
            sealed = service.seal_secret(plain)
            self.assertTrue(sealed.startswith('enc:1:'))
            self.assertNotIn(plain, sealed)
            self.assertEqual(service.open_secret(sealed), plain)
            self.assertTrue(service.mfa_protection_enabled())

    def test_plaintext_rows_still_open(self):
        from app.surveys.services import mfa as service
        self.assertEqual(service.open_secret('JBSWY3DPEHPK3PXP'), 'JBSWY3DPEHPK3PXP')

    def test_sealed_row_without_key_fails_closed(self):
        from unittest import mock
        from app.surveys.services import mfa as service
        with mock.patch.dict(os.environ, {'MFA_SECRET_KEY': 'unit-test-key'}):
            sealed = service.seal_secret('JBSWY3DPEHPK3PXP')
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                service.open_secret(sealed)

    def test_enroll_verify_roundtrip_with_sealing(self):
        from unittest import mock
        from app.surveys.models import AdminMFA
        from django.contrib.auth.models import User
        user = User.objects.create_user('sealed-admin')
        client = APIClient()
        client.force_authenticate(user)
        with mock.patch.dict(os.environ, {'MFA_SECRET_KEY': 'unit-test-key'}):
            enroll = client.post('/api/v1/survey/auth/mfa/enroll/', {}, format='json')
            self.assertEqual(enroll.status_code, 200, enroll.data)
            secret = enroll.data['secret']
            row = AdminMFA.objects.get(user=user)
            self.assertNotIn(secret, row.secret)
            self.assertTrue(row.secret.startswith('enc:1:'))
            code = mfa_service.totp_code(secret, datetime.now(timezone.utc))
            confirm = client.post('/api/v1/survey/auth/mfa/confirm/', {'code': code}, format='json')
            self.assertEqual(confirm.status_code, 200, confirm.data)
            login = client.post('/api/v1/survey/auth/login/',
                                {'username': 'sealed-admin', 'password': 'x'}, format='json')
            self.assertEqual(login.status_code, 401)
