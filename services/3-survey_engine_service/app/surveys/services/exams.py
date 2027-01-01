"""Exam module services (X-9): blueprint draws, Decimal scoring, key gating.

The answer key (``ExamItem.correct`` and ``ExamItem.explanation``) is a
secret until the exam config is released. Nothing here puts those fields
into a candidate-facing payload: candidates only ever see items through
``candidate_item``, which whitelists fields.

Scoring contract for one objective item (``options`` non-empty):

* unanswered                      -> 0
* exact key match                 -> full item points
* ``partial_credit`` on, mixed     -> points x (correct chosen - wrong chosen)
                                      / key size when that fraction is
                                      positive, otherwise the wrong-answer
                                      penalty below
* otherwise (wrong answer)        -> -negative_penalty

The attempt total is floored at 0 and quantized to 0.01 with Decimal.
Essay items (``options`` empty) are stored raw and graded later by rubric
within [0, item.points]; until then their grading entry stays
``pending_essay`` and the attempt score is null.

Draws are repeatable: the pool is the config's item bank filtered by the
blueprint (topics, difficulties), sorted by id, shuffled with
``random.Random(seed)``. With ``draw_seed`` set every attempt draws the
same items in the same order; with it empty a fresh seed is generated per
attempt and recorded on the attempt row.
"""
import random
import secrets
from decimal import Decimal, ROUND_HALF_UP

from rest_framework.exceptions import ValidationError

TWO_PLACES = Decimal('0.01')
MAX_ANSWER_TEXT = 20000


def quantize(value):
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def candidate_item(item):
    """Candidate-facing item payload. The key and explanation are never here."""
    return {
        'id': item.pk,
        'topic': item.topic,
        'difficulty': item.difficulty,
        'points': str(item.points.quantize(TWO_PLACES)),
        'question_text': item.question_text,
        'options': list(item.options or []),
    }


def is_essay(item):
    """An item without options is a free-text essay graded by rubric."""
    return not (item.options or [])


def draw_items(config):
    """Blueprint draw: (items in shown order, seed used)."""
    if config.bank_id is None:
        raise ValidationError('This exam has no item bank.')
    pool = config.bank.items.all()
    topics = config.draw_topics or []
    if topics:
        pool = pool.filter(topic__in=topics)
    difficulties = config.draw_difficulties or []
    if difficulties:
        pool = pool.filter(difficulty__in=difficulties)
    ordered = list(pool.order_by('id'))
    if not ordered:
        raise ValidationError('This exam has no items for the blueprint.')
    seed = config.draw_seed or secrets.token_hex(16)
    rng = random.Random(seed)
    rng.shuffle(ordered)
    return ordered[:config.draw_count], seed


def clean_answer(item, value):
    """Validate one raw answer against its item; returns [indices] or text."""
    if is_essay(item):
        if not isinstance(value, str):
            raise ValidationError({'answers': 'Essay answers must be text.'})
        if len(value) > MAX_ANSWER_TEXT:
            raise ValidationError({'answers': 'Essay answer is too long.'})
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        value = [value]
    if not isinstance(value, list):
        raise ValidationError({'answers': 'Choice answers must be a list of option indices.'})
    cleaned = []
    for index in value:
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValidationError({'answers': 'Choice answers must be option indices.'})
        if not 0 <= index < len(item.options):
            raise ValidationError({'answers': 'Choice answer is outside the option range.'})
        if index in cleaned:
            raise ValidationError({'answers': 'Duplicate option selection.'})
        cleaned.append(index)
    return cleaned


def clean_answers(display_order, items_by_id, payload):
    """Validate ``{item_id: [indices] | "text"}`` against the drawn items."""
    if not isinstance(payload, dict):
        raise ValidationError({'answers': 'Expected an object mapping item ids to answers.'})
    drawn = set(display_order or [])
    cleaned = {}
    for key, value in payload.items():
        if isinstance(key, bool):
            raise ValidationError({'answers': 'Invalid item id.'})
        try:
            item_id = int(key)
        except (TypeError, ValueError):
            raise ValidationError({'answers': 'Invalid item id.'})
        if item_id not in drawn or item_id not in items_by_id:
            raise ValidationError({'answers': f'Item {key} is not part of this attempt.'})
        cleaned[str(item_id)] = clean_answer(items_by_id[item_id], value)
    return cleaned


def score_objective(item, answer, config):
    """Decimal points awarded for one objective item; None for essays."""
    if is_essay(item):
        return None
    key = {index for index in (item.correct or []) if isinstance(index, int)}
    chosen = set(answer or [])
    if not chosen:
        return Decimal(0)
    if chosen == key:
        return item.points
    if config.partial_credit and key:
        hits = len(chosen & key)
        misses = len(chosen - key)
        ratio = Decimal(hits - misses) / Decimal(len(key))
        if ratio > 0:
            return item.points * ratio
    return -config.negative_penalty


def grade_objective_items(raw_answers, display_order, items_by_id, config):
    """Build the grading dict for a submit.

    Returns ``(grading, score, max_score, has_essay)``. Objective items are
    scored immediately; essay items stay ``pending_essay`` and keep the
    attempt score null until rubric grading completes.
    """
    grading = {}
    total = Decimal(0)
    max_score = Decimal(0)
    has_essay = False
    for item_id in display_order:
        item = items_by_id.get(item_id)
        if item is None:
            continue
        max_score += item.points
        if is_essay(item):
            has_essay = True
            grading[str(item_id)] = {'status': 'pending_essay', 'points': None, 'note': ''}
            continue
        awarded = score_objective(item, (raw_answers or {}).get(str(item_id)), config)
        grading[str(item_id)] = {'status': 'objective', 'points': str(quantize(awarded)), 'note': ''}
        total += awarded
    return grading, quantize(max(total, Decimal(0))), quantize(max_score), has_essay


def total_awarded(grading):
    """Attempt total from the grading dict; pending essays keep their None."""
    total = Decimal(0)
    for entry in (grading or {}).values():
        if isinstance(entry, dict) and entry.get('points') is not None:
            total += Decimal(str(entry['points']))
    return quantize(max(total, Decimal(0)))


def pending_essays(grading):
    return [key for key, entry in (grading or {}).items()
            if isinstance(entry, dict) and entry.get('status') == 'pending_essay']


def final_score(attempt, config):
    """Effective score per ``config.scoring``: last graded attempt or best."""
    rows = _attempt_rows(attempt)
    graded = [row for row in rows if row.score is not None and row.status in ('graded', 'released')]
    if not graded:
        return attempt.score
    if config.scoring == 'best':
        return max(row.score for row in graded)
    latest = max(graded, key=lambda row: (row.submitted_at or row.created_at, row.pk))
    return latest.score


def _attempt_rows(attempt):
    from app.surveys.models import ExamAttempt
    if attempt.candidate_key:
        return list(ExamAttempt.objects.filter(survey=attempt.survey, candidate_key=attempt.candidate_key))
    return [attempt]
