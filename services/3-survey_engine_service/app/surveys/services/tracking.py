"""Exclusive participation states for the invitation tracking endpoint (A3-4).

Every participant gets exactly one state, evaluated in priority order:

``revoked``       delivery was revoked (``delivery_status == "revoked"``).
``completed``     ``completed_at`` is set.
``not_delivered`` never opened and never accepted for delivery: no
                  ``started_at``, no ``sent_at``, no live partial answers and
                  ``delivery_status`` not in
                  ``sent/delivered/accepted/queued/sending``. This is the only
                  state excluded from the completion-rate denominator: those
                  invitations never became reachable, so they are not failures
                  of participation. Delivery failures (``failed`` without
                  ``sent_at``) land here too — they are a delivery problem, not
                  a participation state.
``expired``       the survey deadline (``ends_at``) has passed (or the survey is
                  closed) and the participant was reached but has not
                  completed, so the link can no longer be used. Evaluated after
                  ``not_delivered`` so a never-delivered invitation stays
                  excluded after close.
``in_progress``   a live partial ``ResponseSession`` (status ``partial``, not
                  expired, not a test, non-empty ``answers``) references the
                  participant by FK — the "first save" event. ``started_at`` may
                  or may not be set.
``opened``        ``started_at`` is set (a real page view / ``record_open``),
                  not completed, no partial answers. Opening a link never
                  consumes an invite.
``invited``       not opened, but delivery was accepted (``sent_at`` set or
                  ``delivery_status`` in sent/delivered/accepted/queued/sending).

``completion_rate`` is ``completed / denominator`` where ``denominator`` is
``total - excluded`` and ``excluded`` is the ``not_delivered`` count. It is
``null`` when the denominator is 0 ("not calculable"). Because the states are
exclusive, ``sum(states.values()) == total == denominator + excluded``.

``sessions_started`` and ``sessions_partial`` report the linked, non-test
``ResponseSession`` rows behind the ``in_progress`` count for auditing.
"""
from django.db.models import Case, Count, Q, Value, When
from django.utils import timezone

from ..models import ResponseSession

INVITED_DELIVERY = ("sent", "delivered", "accepted", "queued", "sending")
STATES = ("revoked", "declined", "completed", "expired", "in_progress", "opened", "invited", "not_delivered")


def partial_participant_ids(survey, now=None):
    """Participant IDs with a live, non-test partial session holding answers.

    A materialised ID set is used instead of a correlated ``Exists`` subquery:
    the subquery re-scans the JSON ``answers`` column per participant row and is
    an order of magnitude slower on SQLite for the 4000-row fixture.
    """
    now = now or timezone.now()
    return set(ResponseSession.objects.filter(
        survey=survey, participant__isnull=False, status="partial",
        expires_at__gt=now, is_test=False,
    ).exclude(answers={}).values_list("participant_id", flat=True))


def state_conditions(survey, partial_ids, now=None):
    """Ordered ``(state, Q)`` pairs; the first matching predicate wins in a CASE."""
    now = now or timezone.now()
    survey_ended = (survey.ends_at is not None and survey.ends_at <= now) or survey.status == "closed"
    reached = Q(sent_at__isnull=False) | Q(delivery_status__in=INVITED_DELIVERY)
    conditions = [
        ("revoked", Q(delivery_status="revoked")),
        ("declined", Q(declined_at__isnull=False)),
        ("completed", Q(completed_at__isnull=False)),
        ("not_delivered", Q(started_at__isnull=True) & ~reached & ~Q(pk__in=partial_ids)),
    ]
    if survey_ended:
        conditions.append(("expired", Q(pk__isnull=False)))
    return conditions + [
        ("in_progress", Q(pk__in=partial_ids)),
        ("opened", Q(started_at__isnull=False)),
    ]


def participants_with_state(survey, now=None):
    """Participants annotated with their exclusive ``state``."""
    now = now or timezone.now()
    conditions = state_conditions(survey, partial_participant_ids(survey, now), now)
    return survey.participants.annotate(state=Case(
        *[When(predicate, then=Value(name)) for name, predicate in conditions],
        default=Value("invited"),
    ))


def state_counts(survey, now=None, *, campaign=...):
    """Exclusive ``states`` counts plus denominator, excluded and completion_rate."""
    now = now or timezone.now()
    people = participants_with_state(survey, now)
    if campaign is not ...:
        people = people.filter(campaign=campaign)
    counts = dict(people.order_by()
                  .values("state").annotate(n=Count("pk")).values_list("state", "n"))
    states = {name: counts.get(name, 0) for name in STATES}
    total = sum(states.values())
    excluded = states["not_delivered"]
    denominator = total - excluded
    sessions = ResponseSession.objects.filter(
        survey=survey, participant__isnull=False, is_test=False
    )
    if campaign is not ...:
        sessions = sessions.filter(participant__campaign=campaign)
    return {
        "states": states,
        "denominator": denominator,
        "excluded": excluded,
        "completion_rate": round(states["completed"] / denominator, 4) if denominator else None,
        "sessions_started": sessions.count(),
        "sessions_partial": sessions.filter(
            status="partial", expires_at__gt=now
        ).exclude(answers={}).count(),
    }
