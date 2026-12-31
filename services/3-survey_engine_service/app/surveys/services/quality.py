"""Response quality heuristics (X-3).

``flag_submission`` runs at the end of a successful ``submit`` inside the same
transaction and records review-only ``QualityFlag`` rows. Flags never delete
or alter the submission; every flag starts ``status='open'`` and a human
decides what happens next.

Heuristics implemented:

- ``fast``: the elapsed time from session start to submission is below
  ``max(10, 5 * answered questions)`` seconds (non-test submissions with a
  session only).
- ``pattern`` (straight-lining): at least five answered scalar values
  (scale/rating/nps/matrix questions) of which >= 90% are identical.
- ``duplicate``: an identical answer map (same question ids to same values,
  at least five answers) exists among the survey's most recent other
  submissions within a bounded window of answer rows (200 rows, i.e. the
  most recent submissions that fit).

Not implemented:

- ``robot``: there is no honest bot signal available at submit time (no
  honeypot fields, no interaction telemetry, no request-pattern history), so
  no heuristic is attempted; a wrong one would poison the review queue.
- ``contradiction``: requires authored contradiction pairs which the survey
  model does not carry yet.

Test submissions (``session.is_test``) are excluded from heuristics and from
the duplicate comparison pool.
"""
from collections import Counter

from django.utils import timezone

from app.surveys.models import Answer, QualityFlag, ResponseSession, Submission

SCALAR_TYPES = ("scale", "rating", "nps", "matrix")
# Duplicate detection window, measured in fetched answer rows so the cost per
# submit stays bounded regardless of survey length (200 rows ≈ 2 submissions
# of a 100-question survey).
DUPLICATE_CANDIDATE_ROWS = 200
MIN_DUPLICATE_ANSWERS = 5
MIN_PATTERN_VALUES = 5
PATTERN_IDENTICAL_RATIO = 0.9


def _flag(submission, flag_type, reason, score):
    QualityFlag.objects.get_or_create(
        submission=submission, flag_type=flag_type,
        defaults={"reason": reason, "score": score, "status": "open"},
    )


def _scalar_values(rows):
    values = []
    for question_id, question_type, value in rows:
        if question_type in SCALAR_TYPES:
            if isinstance(value, (int, float, str)) and not isinstance(value, bool):
                values.append(value)
    return values


def _check_fast(submission, session, answer_count):
    if session is None or session.is_test:
        return
    elapsed = (timezone.now() - session.created_at).total_seconds()
    minimum = max(10, 5 * answer_count)
    if elapsed < minimum:
        _flag(
            submission, "fast",
            "Submitted {:.1f}s after the session started, below the {:.0f}s "
            "minimum for {} answered questions.".format(elapsed, minimum, answer_count),
            {"elapsed": round(elapsed, 1), "answers": answer_count},
        )


def _check_pattern(submission, rows):
    values = _scalar_values(rows)
    if len(values) < MIN_PATTERN_VALUES:
        return
    distribution = Counter(values)
    most, count = distribution.most_common(1)[0]
    if count / len(values) >= PATTERN_IDENTICAL_RATIO:
        _flag(
            submission, "pattern",
            "{:.0%} of {} scalar answers are identical ({}).".format(
                count / len(values), len(values), most),
            {"total": len(values), "distribution": {str(key): value for key, value in distribution.items()}},
        )


def _check_duplicate(submission, survey, answer_map):
    """Flag when the survey's most recent other submissions contain an
    identical answer map (same question ids to same values).

    Bounded: one query fetches the candidate answers as flat tuples and the
    maps are compared in Python. The candidate window is sized in rows, not
    submissions (``DUPLICATE_CANDIDATE_ROWS``): fetching up to 200
    submissions x 100 answers meant materializing 20k tuples per submit, so
    the window caps the fetched answer rows instead.
    """
    if len(answer_map) < MIN_DUPLICATE_ANSWERS:
        return
    # Test submissions never form the comparison pool. ResponseSession has no
    # FK to Submission, so the test response_ids are resolved first.
    test_ids = set(
        ResponseSession.objects.filter(survey=survey, is_test=True)
        .values_list("response_id", flat=True)
    )
    base = Submission.objects.filter(survey=survey).exclude(pk=submission.pk)
    if test_ids:
        base = base.exclude(response_id__in=test_ids)
    per_map = max(1, len(answer_map))
    max_candidates = max(1, DUPLICATE_CANDIDATE_ROWS // per_map)
    candidates = list(
        base.order_by("-submitted_at", "-pk")
        .values_list("pk", flat=True)[:max_candidates]
    )
    if not candidates:
        return
    candidate_maps = {}
    for candidate_id, question_id, value in Answer.objects.filter(
        submission_id__in=candidates
    ).values_list("submission_id", "question_id", "answer_value"):
        candidate_maps.setdefault(candidate_id, {})[question_id] = value
    for candidate_id, candidate_map in candidate_maps.items():
        if candidate_map == answer_map:
            _flag(
                submission, "duplicate",
                "An identical answer map matches submission #{}.".format(candidate_id),
                {"matched_submission": candidate_id, "answers": len(answer_map)},
            )
            return


def flag_submission(submission, session=None, participant=None, survey=None):
    """Record review-only quality flags for a freshly created submission."""
    survey = survey or submission.survey
    rows = list(
        submission.answers.values_list(
            "question_id", "question__question_type", "answer_value"
        )
    )
    if session is not None and session.is_test:
        return
    _check_fast(submission, session, len(rows))
    _check_pattern(submission, rows)
    _check_duplicate(submission, survey, {row[0]: row[2] for row in rows})
