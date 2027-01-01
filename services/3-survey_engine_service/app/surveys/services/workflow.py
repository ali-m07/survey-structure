"""Operations workflow rules engine (X-10).

Domain logic only; HTTP concerns live in ``apis/workflows.py``.

Stage modes and their decision semantics (a stage decides when its mode's
condition is met; ``reject`` and ``return`` always decide immediately):

* ``serial``   — the first vote decides the stage.
* ``parallel``/``all`` — every current-role member must approve; a reject
  or return by any member decides immediately.
* ``any``      — one approval decides.
* ``quorum``    — ``quorum`` approvals decide.

A ``return`` (only when the stage allows it) does NOT send the case back to
a previous stage; it sets the case status to ``returned`` and the submitter
resubmits via the same endpoint, which resets all stages to pending and
stage 0 to active. This simplification is deliberate and documented.

Concurrency: every vote runs inside ``transaction.atomic`` with
``select_for_update`` on the case row, so two concurrent deciding votes
serialize; the loser of the race sees the stage already decided and gets a
409 ``already_decided``. Exactly one decision ``CaseEvent`` is written by
whichever vote completes the stage.

Notifications are ``CaseEvent`` rows (the in-app history pattern used by
the evaluation cycles), not outbox deliveries: the outbox channels are
email/graph and this slice has no email template for workflow decisions.
"""
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from app.surveys.models import Case, CaseEvent, CaseStage, CaseVote, Membership, WorkflowTemplate

MODES = ('serial', 'parallel', 'any', 'all', 'quorum')
STAGE_FIELDS = {'id', 'mode', 'quorum', 'roles', 'sla_hours', 'allow_delegate', 'allow_return'}
MAX_STAGES = 20
MAX_ROLES = 20


class AlreadyDecided(Exception):
    """The stage (or case) moved on before this vote landed."""

    def __init__(self, detail):
        self.detail = detail
        super().__init__(detail)


def validate_stages(raw):
    """Validate a template's stage list; returns a cleaned copy.

    Rules: a non-empty list of at most 20 stage objects, unique non-empty
    ids, a known mode, ``quorum`` only with mode ``quorum`` (and only
    there), non-empty roles (permission keys or usernames), and bounded
    ``sla_hours``.
    """
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STAGES:
        raise ValidationError({'stages': f'Provide between 1 and {MAX_STAGES} stages.'})
    cleaned = []
    seen_ids = set()
    for index, stage in enumerate(raw):
        if not isinstance(stage, dict) or set(stage) - STAGE_FIELDS:
            raise ValidationError({'stages': {index: 'Unknown stage field.'}})
        stage_id = stage.get('id')
        if not isinstance(stage_id, str) or not stage_id.strip() or len(stage_id) > 100:
            raise ValidationError({'stages': {index: {'id': 'Provide a stage id up to 100 characters.'}}})
        if stage_id in seen_ids:
            raise ValidationError({'stages': {index: {'id': 'Stage ids must be unique.'}}})
        seen_ids.add(stage_id)
        mode = stage.get('mode')
        if mode not in MODES:
            raise ValidationError({'stages': {index: {'mode': f'Use one of: {", ".join(MODES)}.'}}})
        quorum = stage.get('quorum')
        if quorum is not None:
            if isinstance(quorum, bool) or not isinstance(quorum, int) or not 1 <= quorum <= 50:
                raise ValidationError({'stages': {index: {'quorum': 'Provide an integer between 1 and 50.'}}})
            if mode != 'quorum':
                raise ValidationError({'stages': {index: {'quorum': 'quorum is only valid with mode "quorum".'}}})
        elif mode == 'quorum':
            raise ValidationError({'stages': {index: {'quorum': 'Mode "quorum" requires a quorum size.'}}})
        roles = stage.get('roles')
        if (not isinstance(roles, list) or not 1 <= len(roles) <= MAX_ROLES
                or any(not isinstance(r, str) or not r.strip() or len(r) > 150 for r in roles)):
            raise ValidationError({'stages': {index: {'roles': 'Provide 1 to 20 non-empty roles.'}}})
        sla_hours = stage.get('sla_hours')
        if sla_hours is not None and (isinstance(sla_hours, bool) or not isinstance(sla_hours, int)
                                      or not 1 <= sla_hours <= 8760):
            raise ValidationError({'stages': {index: {'sla_hours': 'Provide hours between 1 and 8760.'}}})
        cleaned.append({
            'id': stage_id,
            'mode': mode,
            'quorum': quorum,
            'roles': [r.strip() for r in roles],
            'sla_hours': sla_hours,
            'allow_delegate': bool(stage.get('allow_delegate', False)),
            'allow_return': bool(stage.get('allow_return', False)),
        })
    return cleaned


def new_tracking_code():
    """Non-guessable case tracking code: ``WF-`` + 10 hex characters."""
    return 'WF-' + secrets.token_hex(5)


def materialize_stages(case, snapshot):
    """Create the runtime CaseStage rows from a validated snapshot."""
    now = timezone.now()
    rows = [
        CaseStage(case=case, index=index, stage_id=stage['id'], mode=stage['mode'],
                  quorum=stage.get('quorum'),
                  state='active' if index == 0 else 'pending',
                  entered_at=now if index == 0 else None)
        for index, stage in enumerate(snapshot)
    ]
    CaseStage.objects.bulk_create(rows)
    return rows


def reset_stages(case):
    """Return-to-draft reset: every stage back to pending, stage 0 active."""
    now = timezone.now()
    case.stages.all().update(state='pending', entered_at=None, exited_at=None)
    case.stages.filter(index=0).update(state='active', entered_at=now)
    case.votes.all().delete()
    case.current_stage_index = 0
    case.status = 'in_stage'
    case.save(update_fields=['current_stage_index', 'status', 'updated_at'])


def stage_config(case, stage):
    """The frozen stage config from the case snapshot for a runtime stage."""
    return case.stage_snapshot[stage.index]


def stage_voters(case, stage):
    """Users who may currently vote on the stage: the configured roles.

    A role entry is either a permission key (any organization member whose
    effective permissions include it) or a username. Delegation does not
    change this set; it changes whose vote counts (see ``apply_vote``).
    """
    config = stage_config(case, stage)
    voters = {}
    for role in config['roles']:
        if role.startswith('user:'):
            from django.contrib.auth.models import User
            user = User.objects.filter(username=role[5:]).first()
            if user:
                voters[user.pk] = user
            continue
        for membership in Membership.objects.filter(tenant_id=case.tenant_id).select_related('user'):
            from app.surveys.apis.access import permissions_for
            if role in permissions_for(membership):
                voters[membership.user_id] = membership.user
    return voters


def _delegations(stage):
    """Map of voter id -> delegate user id for this stage."""
    return {
        vote.voter_id: vote.delegate_to_id
        for vote in stage.votes.filter(action='delegate', delegate_to__isnull=False)
    }


def _effective_votes(stage):
    """Approve/reject/return votes keyed by the acting user id.

    A delegate's vote counts as a normal cast vote; the delegating voter's
    own direct vote is refused by ``apply_vote``, so every vote row here
    carries exactly one effect.
    """
    return {vote.voter_id: vote for vote in stage.votes.exclude(action='delegate')}


def _decide(config, voters, delegations, votes):
    """Whether and how the stage decides.

    ``votes`` maps acting user id -> CaseVote (approve/reject/return only).
    A reject or return by any voter decides immediately. Approvals are
    counted per role-voter slot: a slot is satisfied when the voter
    approved or their delegate approved, so delegation never deadlocks a
    parallel or quorum stage. Returns ``None`` while the stage is open,
    else ``approved``/``rejected``/``returned``.
    """
    if any(vote.action in ('reject', 'return') for vote in votes.values()):
        return 'rejected' if any(vote.action == 'reject' for vote in votes.values()) else 'returned'

    def slot_approved(voter_id):
        vote = votes.get(voter_id)
        if vote is not None:
            return vote.action == 'approve'
        delegate = delegations.get(voter_id)
        return delegate is not None and votes.get(delegate) is not None \
            and votes[delegate].action == 'approve'

    satisfied = sum(1 for voter_id in voters if slot_approved(voter_id))
    mode = config['mode']
    if mode in ('serial', 'any'):
        return 'approved' if satisfied >= 1 else None
    if mode in ('parallel', 'all'):
        return 'approved' if satisfied >= len(voters) else None
    return 'approved' if satisfied >= (config.get('quorum') or 0) else None


def _record(case, kind, actor=None, **detail):
    CaseEvent.objects.create(case=case, kind=kind, detail=detail, actor=actor)


def validate_transition(case, action, user):
    """Server-side gate for one vote; raises before anything is written.

    * the submitter (``created_by``) can never vote on their own case;
    * only the case's active stage accepts votes, and only while the case
      is ``in_stage``;
    * the voter must be in the stage's roles, or a delegate for a role voter;
    * ``return`` requires ``allow_return``; ``delegate`` requires
      ``allow_delegate`` and a target user;
    * after delegating, the original voter's direct vote 409s (their
      effect is the delegate's) and they cannot delegate twice.
    """
    if case.created_by_id == user.pk:
        raise PermissionDenied('The submitter cannot vote on their own case.')
    if case.status != 'in_stage':
        raise AlreadyDecided({'code': 'not_in_stage', 'detail': 'This case is not in a stage.'})
    stage = case.stages.filter(index=case.current_stage_index).first()
    if stage is None or stage.state != 'active':
        raise AlreadyDecided({'code': 'not_in_stage', 'detail': 'This case is not in an active stage.'})
    config = stage_config(case, stage)
    voters = stage_voters(case, stage)
    delegations = _delegations(stage)
    is_role_voter = user.pk in voters
    is_delegate = user.pk in set(delegations.values())
    if not is_role_voter and not is_delegate:
        raise PermissionDenied('You are not an approver for the current stage.')
    if user.pk in delegations and action != 'delegate':
        # A delegating voter's direct vote no longer has an effect.
        raise AlreadyDecided({'code': 'already_delegated',
                              'detail': 'You delegated your vote for this stage; the delegate votes for you.'})
    if action == 'delegate':
        if not config.get('allow_delegate'):
            raise ValidationError({'action': 'This stage does not allow delegation.'})
        if user.pk in delegations:
            # They already delegated; their effect is the delegate's.
            raise AlreadyDecided({'code': 'already_delegated',
                                  'detail': 'You already delegated your vote for this stage.'})
    if action == 'return' and not config.get('allow_return'):
        raise ValidationError({'action': 'This stage does not allow return.'})
    if CaseVote.objects.filter(stage=stage, voter=user).exists():
        raise AlreadyDecided({'code': 'already_voted',
                              'detail': 'You already voted on this stage.'})
    return stage, config


def apply_vote(case, action, user, note='', delegate_to=None):
    """Record one vote and advance the case under the row lock.

    Runs inside ``transaction.atomic`` with ``select_for_update`` on the
    case row so two concurrent deciding votes serialize: the winner writes
    the single decision ``CaseEvent`` and moves the case; the loser sees
    the stage decided and raises ``AlreadyDecided`` (HTTP 409).
    """
    with transaction.atomic():
        case = Case.objects.select_for_update().select_related('template').get(pk=case.pk)
        stage, config = validate_transition(case, action, user)
        vote = CaseVote.objects.create(stage=stage, case=case, voter=user, action=action,
                                       delegate_to=delegate_to, note=note)
        if action == 'delegate':
            _record(case, 'case.delegated', actor=user, stage=stage.index,
                    delegate_to=delegate_to.username if delegate_to else None)
            return vote, case, None
        votes = _effective_votes(stage)
        voters = stage_voters(case, stage)
        delegations = _delegations(stage)
        outcome = _decide(config, voters, delegations, votes)
        if outcome is None:
            return vote, case, None
        now = timezone.now()
        stage.state = 'done' if outcome == 'approved' else outcome
        stage.exited_at = now
        stage.save(update_fields=['state', 'exited_at'])
        if outcome == 'rejected':
            case.status = 'rejected'
            case.closed_at = now
            case.save(update_fields=['status', 'closed_at', 'updated_at'])
            _record(case, 'case.rejected', actor=user, stage=stage.index)
            _record(case, 'case.decided', actor=user, stage=stage.index, outcome='rejected')
            return vote, case, 'rejected'
        if outcome == 'returned':
            case.status = 'returned'
            case.save(update_fields=['status', 'updated_at'])
            _record(case, 'case.returned', actor=user, stage=stage.index)
            _record(case, 'case.decided', actor=user, stage=stage.index, outcome='returned')
            return vote, case, 'returned'
        # outcome == 'approved': advance to the next stage or finish.
        case.current_stage_index = stage.index + 1
        next_stage = case.stages.filter(index=case.current_stage_index).first()
        if next_stage is None:
            case.status = 'approved'
            case.closed_at = now
            case.save(update_fields=['current_stage_index', 'status', 'closed_at', 'updated_at'])
            _record(case, 'case.approved', actor=user, stage=stage.index)
            _record(case, 'case.decided', actor=user, stage=stage.index, outcome='approved')
            return vote, case, 'approved'
        next_stage.state = 'active'
        next_stage.entered_at = now
        next_stage.save(update_fields=['state', 'entered_at'])
        case.status = 'in_stage'
        case.save(update_fields=['current_stage_index', 'status', 'updated_at'])
        _record(case, 'case.stage_entered', actor=user, stage=next_stage.index)
        _record(case, 'case.decided', actor=user, stage=stage.index, outcome='approved')
        return vote, case, 'advanced'


def overdue_stages(case):
    """Active stages whose SLA window has elapsed (escalation listing)."""
    now = timezone.now()
    overdue = []
    for stage in case.stages.filter(state='active'):
        config = stage_config(case, stage)
        hours = config.get('sla_hours')
        if hours and stage.entered_at and now >= stage.entered_at + timedelta(hours=hours):
            overdue.append((stage, hours))
    return overdue
