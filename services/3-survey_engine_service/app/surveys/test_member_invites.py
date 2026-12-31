"""Organization member invites (A1-4).

The raw invite code is returned exactly once at creation (or emailed when
the email backend is really configured); only its digest is stored.
Acceptance is single-use, expires, revokes and never discloses whether an
invite or account exists.

The views are exercised through their view functions because
``apis/urls.py`` is wired separately; the exact route lines are reported
with the change.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, APIClient, force_authenticate

from .apis import member_invites
from .models import AuditEvent, Membership, OrgInvite
from .services.invite_codes import token_digest
from .test_authoring import AuthoringFixture

API = "/api/v1/survey/"
FACTORY = APIRequestFactory()


class MemberInviteTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        # The accept endpoint shares the login throttle; keep tests isolated.
        from django.core.cache import cache
        cache.clear()
        # The fixture user is an editor; invites require manage_members.
        self.admin = User.objects.create_user("org_admin")
        self.admin_member = Membership.objects.create(user=self.admin, tenant_id="a", role="admin")

    def call(self, view, method, data, user):
        request = getattr(FACTORY, method)(API + "members/invites/", data, format="json")
        force_authenticate(request, user=user)
        return view(request)

    def create(self, user=None, **fields):
        payload = {"email": "new@example.org", "role": "editor", **fields}
        return self.call(member_invites.member_invites, "post", payload,
                         user or self.admin)

    def listing(self, user=None):
        return self.call(member_invites.member_invites, "get", None, user or self.admin)

    def revoke(self, invite_id, user=None):
        request = FACTORY.post(API + "members/invites/revoke/", {"id": invite_id}, format="json")
        force_authenticate(request, user=user or self.admin)
        return member_invites.member_invite_revoke(request)

    def accept(self, code, username="invitee", password="pass-123456"):
        request = FACTORY.post(API + "auth/accept-invite/",
                               {"invite_code": code, "username": username, "password": password},
                               format="json")
        return member_invites.accept_invite(request)

    def test_create_accept_and_membership_role(self):
        result = self.create(role="viewer")
        self.assertEqual(result.status_code, 201, result.data)
        code = result.data["invite_code"]
        self.assertTrue(code)
        self.assertEqual(result.data["delivery"], "returned")
        self.assertEqual(result.data["email"], "new@example.org")
        self.assertEqual(result.data["role"], "viewer")
        invite = OrgInvite.objects.get()
        self.assertEqual(invite.code_digest, token_digest(code))
        self.assertIsNone(invite.accepted_at)
        accepted = self.accept(code)
        self.assertEqual(accepted.status_code, 200, accepted.data)
        user = User.objects.get(username="invitee")
        self.assertEqual(Membership.objects.get(user=user).role, "viewer")
        self.assertEqual(Membership.objects.get(user=user).tenant_id, "a")
        invite.refresh_from_db()
        self.assertEqual(invite.accepted_by, user)
        self.assertIsNotNone(invite.accepted_at)
        self.assertTrue(AuditEvent.objects.filter(action="create.member_invite").exists())
        # The returned token authenticates and sees the new tenant.
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token " + accepted.data["token"])
        me = client.get(API + "auth/me/")
        self.assertEqual(me.status_code, 200, me.data)
        self.assertIn({"tenant_id": "a", "role": "viewer"}, me.data["tenants"])

    def test_expired_revoked_reused_and_wrong_codes_all_reject_generically(self):
        message = "This invite is invalid or no longer available."
        # Expired.
        expired = self.create(email="expired@example.org").data["invite_code"]
        OrgInvite.objects.update(expires_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(self.accept(expired).status_code, 400)
        self.assertEqual(self.accept(expired).data["detail"], message)
        # Revoked.
        fresh = self.create(email="revoked@example.org").data
        OrgInvite.objects.update(expires_at=timezone.now() + timedelta(hours=2),
                                 revoked_at=timezone.now())
        self.assertEqual(self.accept(fresh["invite_code"]).status_code, 400)
        self.assertEqual(self.accept(fresh["invite_code"]).data["detail"], message)
        # Wrong code.
        wrong = self.accept("not-a-real-code")
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.data["detail"], message)
        # Reuse after acceptance.
        used = self.create(email="used@example.org").data["invite_code"]
        self.assertEqual(self.accept(used).status_code, 200)
        again = self.accept(used, username="other_user")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["detail"], message)
        self.assertFalse(User.objects.filter(username="other_user").exists())

    def test_existing_username_is_refused_without_disclosure(self):
        User.objects.create_user("taken")
        code = self.create().data["invite_code"]
        result = self.accept(code, username="taken")
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.data["detail"], "This invite is invalid or no longer available.")
        # The invite stays usable for its intended recipient.
        self.assertEqual(self.accept(code).status_code, 200)

    def test_duplicate_pending_invite_conflicts(self):
        self.assertEqual(self.create().status_code, 201)
        self.assertEqual(self.create().status_code, 409)
        # After expiry a new invite may be created.
        OrgInvite.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.create().status_code, 201)

    def test_viewer_and_editor_cannot_manage_invites(self):
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.create(user=self.user).status_code, 403)
        self.assertEqual(self.listing(user=self.user).status_code, 403)
        self.assertEqual(self.create().status_code, 201)
        self.member.role = "editor"
        self.member.save()
        self.assertEqual(self.create(user=self.user).status_code, 403)
        self.assertEqual(self.listing(user=self.user).status_code, 403)

    def test_other_tenant_never_sees_or_revokes_invites(self):
        self.create()
        other = User.objects.create_user("other_admin")
        Membership.objects.create(user=other, tenant_id="b", role="admin")
        # The invite list only shows the caller's tenant.
        self.assertEqual(self.listing(user=other).data, [])
        self.assertEqual(self.revoke(OrgInvite.objects.get().pk, user=other).status_code, 404)

    def test_list_never_exposes_the_code(self):
        code = self.create().data["invite_code"]
        rows = self.listing().data
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(sorted(row.keys()),
                         ["accepted_at", "created_at", "email", "expires_at", "id", "revoked_at", "role"])
        self.assertNotIn(code, str(rows))
        self.assertNotIn("invite_code", row)
        self.assertNotIn("code_digest", row)

    def test_revoke_blocks_acceptance_and_audits(self):
        code = self.create().data["invite_code"]
        result = self.revoke(OrgInvite.objects.get().pk)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertIsNotNone(result.data["revoked_at"])
        self.assertEqual(self.accept(code).status_code, 400)
        self.assertFalse(User.objects.filter(username="invitee").exists())
        self.assertTrue(AuditEvent.objects.filter(action="revoke.member_invite").exists())

    def test_email_backend_unconfigured_returns_the_code_once(self):
        # Default test settings have no real SMTP host: the response is the
        # only delivery and there is never a fake "sent".
        result = self.create()
        self.assertEqual(result.data["delivery"], "returned")
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(OrgInvite.objects.exists())

    def test_validation(self):
        for payload in ({"email": "not-an-email", "role": "editor"},
                        {"email": "ok@example.org", "role": "owner"},
                        {"email": "ok@example.org", "expires_hours": 0},
                        {"email": "ok@example.org", "expires_hours": 200}):
            response = self.create(**payload)
            self.assertEqual(response.status_code, 400, payload)
        self.assertEqual(self.revoke("one").status_code, 400)
        # Weak passwords are refused by Django's validators.
        code = self.create().data["invite_code"]
        self.assertEqual(self.accept(code, password="123").status_code, 400)
