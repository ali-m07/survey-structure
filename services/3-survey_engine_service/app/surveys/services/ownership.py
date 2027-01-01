"""Audited owner assignment for surveys without a creator (A1-3).

Domain logic only; HTTP concerns live in ``apis/ownership.py``. Ownership is
stored on ``Survey.created_by_id`` (a user id string) plus an ``AuditEvent``
row. Preview grants are shared by all API workers.

Versioning: a preview returns ``version`` = sha256 over the canonical JSON of
the survey's *current* state (owner, space) plus the proposed target and the
candidate's effective access snapshot. The commit recomputes that hash while
holding the survey row lock; any change between preview and commit (owner,
space or access) produces a different hash and a 409. Each preview is also
registered per actor in the database for ``OWNERSHIP_PREVIEW_TTL_SECONDS`` (default 600);
a commit whose version has no live record is rejected with 410 Gone
(expiry choice: 410, because the preview itself expired — a *changed* survey
is the 409 path).
"""
import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from app.surveys.models import OwnershipPreview
from django.db.models import Q
from django.utils import timezone

from app.surveys.models import Membership, Space, SpaceMembership, Survey, SurveyTemplate
from app.surveys.apis.access import permissions_for

PAGE_SIZE = 20
CANDIDATE_LIMIT = 50
# Canonical fields mapped to the human dimensions named in 409 responses.
DIMENSIONS = (
    ('owner', 'owner'),
    ('space', 'space'),
    ('target_owner', 'owner'),
    ('target_space', 'space'),
    ('access', 'access'),
)


def preview_ttl():
    return int(getattr(settings, 'OWNERSHIP_PREVIEW_TTL_SECONDS', 600))


def unowned_surveys(tenant_id):
    """Surveys whose creator is missing or no longer an active member.

    ``created_by_id`` is a plain user id string, so an owner is "dangling"
    when no active membership row references that user in this tenant.
    Cross-tenant surveys never appear: the query is tenant-scoped.
    """
    active = [str(user_id) for user_id in
              Membership.objects.filter(tenant_id=tenant_id).values_list('user_id', flat=True)]
    return (Survey.objects.filter(tenant_id=tenant_id)
            .filter(Q(created_by_id__isnull=True) | Q(created_by_id='') | ~Q(created_by_id__in=active))
            .order_by('-created_at', '-pk'))


def unowned_page(tenant_id, search, page):
    surveys = unowned_surveys(tenant_id)
    if search:
        surveys = surveys.filter(title__icontains=search)
    count = surveys.count()
    start = (page - 1) * PAGE_SIZE
    results = []
    for survey in surveys.select_related('space')[start:start + PAGE_SIZE]:
        results.append({
            'id': survey.pk,
            'title': survey.title,
            'status': survey.status,
            'space': {'id': survey.space_id, 'name': survey.space.name} if survey.space_id else None,
            'created_at': survey.created_at.isoformat(),
            'submission_count': survey.submissions.count(),
            'participant_count': survey.participants.count(),
            'revision': survey.revision,
            'published_revision': survey.published_revision,
        })
    return {'count': count, 'results': results}


def member_spaces(membership):
    """Spaces the member can access, with the role they hold there."""
    if membership.role == 'admin':
        return [{'id': space.pk, 'name': space.name, 'role': 'admin'}
                for space in Space.objects.filter(tenant_id=membership.tenant_id)]
    grants = SpaceMembership.objects.filter(membership=membership).select_related('space')
    return [{'id': grant.space_id, 'name': grant.space.name, 'role': grant.role} for grant in grants]


def owner_candidates(survey):
    """Members who could own the survey, sorted by username, capped at 50.

    An owner must be able to at least edit, so viewers are excluded. If no
    member holds the edit permission the list falls back to editors and
    administrators by role, and the response is never empty without an
    explanatory note.
    """
    memberships = (Membership.objects.filter(tenant_id=survey.tenant_id)
                   .select_related('user').order_by('user__username', 'pk'))
    candidates = [m for m in memberships if 'edit_surveys' in permissions_for(m)]
    note = None
    if not candidates:
        candidates = [m for m in memberships if m.role in ('admin', 'editor')]
        note = ('No member currently holds the edit permission; editors and '
                'administrators are listed by role.') if candidates else \
               'No active member of this organization can own the survey.'
    rows = [{
        'user_id': m.user_id,
        'username': m.user.username,
        'role': m.role,
        'spaces': member_spaces(m),
    } for m in candidates[:CANDIDATE_LIMIT]]
    destination = [{'id': survey.space_id, 'name': survey.space.name}] if survey.space_id else []
    return {'candidates': rows, 'destination_spaces': destination, 'note': note}


def current_owner(survey):
    """The survey's creator, or null when missing/unusable."""
    raw = survey.created_by_id
    if not raw or not str(raw).isdigit():
        return None
    user = User.objects.filter(pk=raw).first()
    if user is None:
        return None
    active = Membership.objects.filter(tenant_id=survey.tenant_id, user_id=user.pk).exists()
    return {'user_id': user.pk, 'username': user.username, 'active': active}


def canonical_state(survey, owner, target_space):
    """Everything a commit must re-verify: current state, target and access."""
    return {
        'survey_id': survey.pk,
        'owner': survey.created_by_id or None,
        'space': survey.space_id,
        'target_owner': owner.user_id,
        'target_space': target_space.pk if target_space else None,
        'access': {
            'owner_role': owner.role,
            'owner_permissions': sorted(permissions_for(owner, target_space)),
        },
    }


def version_hash(state):
    payload = json.dumps(state, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def diff_dimensions(prior, current):
    """Which dimensions of the canonical state moved since the preview."""
    changed = []
    for key, dimension in DIMENSIONS:
        if prior.get(key) != current.get(key) and dimension not in changed:
            changed.append(dimension)
    return changed or ['owner', 'space', 'access']


def impact(survey):
    """Audience and report impact of the assignment (read-only counts)."""
    submissions = survey.submissions.count()
    links = survey.participants.filter(
        sent_at__isnull=False, completed_at__isnull=True, revoked_at__isnull=True).count()
    template_links = 1 if any(
        template.structure.get('id') == survey.pk
        for template in SurveyTemplate.objects.filter(tenant_id=survey.tenant_id)
    ) else 0
    return {
        'submission_count': submissions,
        'participant_count': survey.participants.count(),
        'invitation_links_active': links,
        'webhook_count': survey.webhooks.count(),
        'template_links': template_links,
        # Reminders are the only scheduled job today; they are enabled per
        # survey in settings.reminders_enabled.
        'scheduled_jobs': 1 if survey.settings.get('reminders_enabled') is True else 0,
        'reports': (f'{submissions} submission(s) feed this survey\'s reports; '
                    'the ownership assignment does not change responses or links.'),
    }


def warnings_for(survey, owner, target_space):
    warnings = []
    if target_space is not None and 'edit_surveys' not in permissions_for(owner, target_space):
        warnings.append('owner_lacks_space_access')
    if owner.role == 'viewer':
        # Defensive: the candidate filter should never offer a viewer.
        warnings.append('new_owner_is_viewer')
    if survey.space_id is not None and target_space is None:
        warnings.append('moving_from_space_to_personal')
    if survey.space_id is not None and target_space is not None and survey.space_id != target_space.pk:
        warnings.append('moving_between_spaces')
    return warnings


def compute_preview(survey, owner, target_space):
    state = canonical_state(survey, owner, target_space)
    return {
        'survey': {
            'id': survey.pk,
            'title': survey.title,
            'current_owner': current_owner(survey),
            'space': ({'id': survey.space_id, 'name': survey.space.name}
                       if survey.space_id else None),
        },
        'change': {
            'new_owner': {'user_id': owner.user_id, 'username': owner.user.username},
            'new_space': ({'id': target_space.pk, 'name': target_space.name}
                          if target_space else 'personal'),
        },
        'impact': impact(survey),
        'warnings': warnings_for(survey, owner, target_space),
        'version': version_hash(state),
        'preview_expires_at': (timezone.now() + timedelta(seconds=preview_ttl())).isoformat(),
    }


def register_preview(survey_id, version, state, actor):
    now = timezone.now()
    OwnershipPreview.objects.filter(expires__lte=now).delete()
    OwnershipPreview.objects.update_or_create(
        survey_id=survey_id, actor=actor, version=version,
        defaults={'state': state, 'expires': now + timedelta(seconds=preview_ttl())})


def preview_state(survey_id, version, actor):
    return OwnershipPreview.objects.filter(
        survey_id=survey_id, version=version, actor=actor,
        expires__gt=timezone.now()).values_list('state', flat=True).first()


def apply_assignment(survey, owner, target_space, space_supplied):
    """Set the owner and, only when explicitly supplied, the space.

    Ownership and space metadata are not structural changes: ``revision`` and
    ``published_revision`` stay untouched (ids, links and responses are
    unchanged by contract); only ``updated_at`` moves.
    """
    survey.created_by_id = str(owner.user_id)
    if space_supplied:
        survey.space = target_space
    survey.save(update_fields=['created_by_id', 'space', 'updated_at'])
