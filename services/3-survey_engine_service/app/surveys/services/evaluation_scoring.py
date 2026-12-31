"""Decimal scoring for the 180/360 report. Never serialize rater-level records."""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import F


def _rating(raw, behavior, low, high):
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        return None
    value = Decimal(str(raw))
    if not value.is_finite() or not low <= value <= high:
        return None
    return low + high - value if behavior.reverse else value


def _rater_score(answers, behaviors, low, high, threshold):
    possible = covered = total = Decimal(0)
    for behavior in behaviors:
        possible += behavior.weight
        value = _rating(answers.get(behavior.code), behavior, low, high)
        if value is not None:
            covered += behavior.weight
            total += value * behavior.weight
    if not covered or covered < possible * threshold:
        return None
    return total / covered


def _mean(pairs):
    total = weight = Decimal(0)
    for value, share in pairs:
        if value is None:
            return None
        total += value * share
        weight += share
    return total / weight if weight else None


def _number(value):
    return None if value is None else float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _summary(own, others, low, high):
    gap = own - others if own is not None and others is not None else None
    result = {}
    for key, value in (("self", own), ("others", others), ("gap", gap)):
        result[key] = _number(value)
        offset = 0 if key == "gap" else low
        result[key + "_100"] = None if value is None else _number(100 * (value - offset) / (high - low))
    return result


def _group_answers(subject, groups):
    """Count each rater once. Replays cannot meet a disclosure threshold."""
    answers = {g.kind: [] for g in groups}
    seen = {}
    rows = subject.responses.filter(
        assignment__status="submitted", assignment__subject=subject,
        assignment__round_number=subject.cycle.revision,
        assignment__cycle_id=subject.cycle_id, group__cycle_id=subject.cycle_id,
        assignment__group_id=F("group_id"),
    ).select_related("assignment", "group").order_by("assignment_id")
    for row in rows:
        assignment = row.assignment
        kind = row.group.kind
        identities = set()
        if assignment.rater_user_id:
            identities.add(("user", assignment.rater_user_id))
        email = assignment.rater_email.strip().casefold()
        if email:
            identities.add(("email", email))
        if not identities:
            continue
        previous = {seen[i] for i in identities if i in seen}
        if previous - {kind}:
            raise ValueError("A rater cannot represent multiple groups in one review.")
        seen.update(dict.fromkeys(identities, kind))
        if not previous and isinstance(row.answers, dict):
            answers[kind].append(row.answers)
    return answers


def score_subject(subject):
    """Return only disclosable metrics. Callers must also enforce release policy."""
    cycle = subject.cycle
    low, high = Decimal(cycle.scale_min), Decimal(cycle.scale_max)
    threshold = Decimal(str(cycle.coverage_threshold))
    if cycle.framework.tenant_id != cycle.tenant_id:
        raise ValueError("Framework and cycle must belong to the same organization.")
    if low >= high or not 0 <= threshold <= 1 or cycle.min_group_size < 1:
        raise ValueError("Invalid scale, coverage or disclosure threshold.")
    groups = list(cycle.groups.all())
    kinds = {group.kind for group in groups}
    if len(groups) != len(kinds):
        raise ValueError("Group kinds must be unique.")
    if any(group.weight < 0 or group.min_raters < 1 for group in groups):
        raise ValueError("Invalid group weight or minimum.")
    effective = [g for g in groups if g.kind != "self" or cycle.self_included_in_others]
    if effective and sum(g.weight for g in effective) != 100:
        raise ValueError("Effective group weights must sum to 100.")
    answers = _group_answers(subject, groups)
    own_scores, other_scores, items = [], [], []
    codes = set()
    for competency in cycle.framework.competencies.prefetch_related("behaviors"):
        behaviors = list(competency.behaviors.all())
        for behavior in behaviors:
            if behavior.code in codes:
                raise ValueError("Behavior codes must be unique across the framework.")
            codes.add(behavior.code)
        values = {}
        distributions = {}
        for group in groups:
            kind = group.kind
            minimum = group.min_raters
            if kind not in ("self", "manager"):
                minimum = max(minimum, cycle.min_group_size)
            valid = []
            for entry in answers[kind]:
                value = _rater_score(entry, behaviors, low, high, threshold)
                if value is not None:
                    valid.append(value)
            values[kind] = sum(valid) / len(valid) if len(valid) >= minimum else None
            if kind not in ('self', 'manager') and len(valid) >= max(minimum, cycle.org_report_min):
                buckets = [0, 0, 0]
                for value in valid:
                    index = min(2, int(3 * (value - low) / (high - low)))
                    buckets[index] += 1
                if all(count == 0 or count >= cycle.min_group_size for count in buckets):
                    distributions[kind] = buckets

        own = values.get("self")
        # No suppressed group is included in totals, even indirectly. Optional
        # groups may be dropped only when declared inapplicable before launch.
        others = _mean((values[g.kind], g.weight) for g in effective if g.required or g.weight)
        own_scores.append((own, competency.weight))
        other_scores.append((others, competency.weight))
        items.append({
            "code": competency.code, "name": competency.name,
            "expected_role": competency.expected_role, "expected_level": competency.expected_level,
            "target_gap": _number(others - competency.expected_level)
            if others is not None and competency.expected_level is not None else None,
            "groups": {key: _number(value) for key, value in values.items()},
            "distributions": distributions,
            **_summary(own, others, low, high),
        })
    return {
        "competencies": items,
        "scale_min": cycle.scale_min, "scale_max": cycle.scale_max,
        **_summary(_mean(own_scores), _mean(other_scores), low, high),
    }


# ---------------------------------------------------------------------------
# Pure reference scoring (C-6, §7). Takes and returns plain dicts; no DB access.
# Output serialises Decimals as strings: raw means 4 dp, normalised 2 dp.
# ---------------------------------------------------------------------------
from decimal import InvalidOperation  # noqa: E402

NOT_OBSERVED = 'not_observed'
PURE_TWO = Decimal('0.01')
PURE_FOUR = Decimal('0.0001')
CONFIDENTIAL_KINDS = ('peer', 'direct_report', 'customer', 'custom')


def _dec(value):
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _q2(value):
    return None if value is None else str(Decimal(value).quantize(PURE_TWO, rounding=ROUND_HALF_UP))


def _q4(value):
    return None if value is None else str(Decimal(value).quantize(PURE_FOUR, rounding=ROUND_HALF_UP))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def normalize(value, scale_min, scale_max, reverse=False):
    """Map a valid integer answer to a 0..100 Decimal; reverse flips ``min + max - x``."""
    if not _is_int(scale_min) or not _is_int(scale_max) or scale_max <= scale_min:
        raise ValueError('Scale bounds must be integers with scale_max > scale_min.')
    if not _is_int(value):
        raise ValueError('Answer must be an integer.')
    if value < scale_min or value > scale_max:
        raise ValueError('Answer is outside the scale bounds.')
    if reverse:
        value = scale_min + scale_max - value
    return Decimal(100) * Decimal(value - scale_min) / Decimal(scale_max - scale_min)


def rater_competency_score(answers, behaviors, scale_min, scale_max, coverage_threshold):
    """Score one rater on one competency from plain dicts.

    ``behaviors`` items expose ``id``, ``code``, ``reverse`` and ``weight``.
    ``"not_observed"`` and missing answers stay in ``total_weight`` but not the
    numerator, so they reduce coverage. Returns ``raw``/``normalized`` as
    Decimals or ``None`` (``reason == "coverage"``).
    """
    answers = {str(key): value for key, value in (answers or {}).items()} if isinstance(answers, dict) else {}
    threshold = _dec(coverage_threshold)
    if threshold is None:
        threshold = Decimal('0.600')
    total_weight = valid_weight = weighted = Decimal(0)
    missing = []
    answered = 0
    for behavior in behaviors or []:
        weight = _dec(behavior.get('weight', 1))
        if weight is None or weight <= 0:
            weight = Decimal(1)
        total_weight += weight
        value = answers.get(str(behavior.get('id')))
        if _is_int(value) and scale_min <= value <= scale_max:
            effective = scale_min + scale_max - value if behavior.get('reverse') else value
            weighted += Decimal(effective) * weight
            valid_weight += weight
            answered += 1
        else:
            missing.append(behavior.get('code'))
    if total_weight == 0:
        return {'raw': None, 'normalized': None, 'coverage': Decimal(0), 'valid_weight': Decimal(0),
                'total_weight': Decimal(0), 'answered': 0, 'missing': missing, 'reason': 'coverage'}
    coverage = valid_weight / total_weight
    if coverage < threshold:
        return {'raw': None, 'normalized': None, 'coverage': coverage, 'valid_weight': valid_weight,
                'total_weight': total_weight, 'answered': answered, 'missing': missing, 'reason': 'coverage'}
    raw = weighted / valid_weight
    normalized = Decimal(100) * (raw - Decimal(scale_min)) / Decimal(scale_max - scale_min)
    return {'raw': raw, 'normalized': normalized, 'coverage': coverage, 'valid_weight': valid_weight,
            'total_weight': total_weight, 'answered': answered, 'missing': missing, 'reason': None}


def _pure_group_suppressed(kind, count, group, cycle_data):
    minimum = max(int(group.get('min_raters') or 1), 1)
    if count < minimum:
        return 'insufficient_raters'
    protected = kind in CONFIDENTIAL_KINDS or (
        kind != 'self' and cycle_data.get('identity_mode') == 'anonymous'
    )
    if protected and count < max(3, int(cycle_data.get('min_group_size', 3))):
        return 'insufficient_raters'
    return None


def _pure_weighted(pairs):
    weight = sum((w for _, w in pairs), Decimal(0))
    if weight <= 0:
        return None
    return sum((v * w for v, w in pairs), Decimal(0)) / weight


def score_cycle(cycle_data, responses):
    """Score every subject in a cycle from plain dicts; see module docstring."""
    scale_min = int(cycle_data.get('scale_min', 1))
    scale_max = int(cycle_data.get('scale_max', 5))
    threshold = _dec(cycle_data.get('coverage_threshold', '0.600')) or Decimal('0.600')
    min_group_size = int(cycle_data.get('min_group_size', 3))
    self_included = bool(cycle_data.get('self_included_in_others', False))
    groups = list(cycle_data.get('groups', []))
    competencies = list(cycle_data.get('competencies', []))
    expected = cycle_data.get('expected') or {}
    by_subject = {}
    for response in responses or []:
        subject_key = str(response.get('subject_id'))
        group_key = response.get('group_id')
        rater_key = response.get('rater_key')
        bucket = by_subject.setdefault(subject_key, {}).setdefault(str(group_key), {})
        bucket[rater_key] = response.get('answers') or {}

    subjects_out = {}
    for subject in cycle_data.get('subjects', []):
        subject_key = str(subject.get('id'))
        subject_responses = by_subject.get(subject_key, {})
        competency_rows = []
        included = []
        for competency in competencies:
            behaviors = list(competency.get('behaviors', []))
            group_rows = []
            group_metrics = {}
            self_rater = None
            for group in groups:
                kind = group.get('kind')
                group_key = str(group.get('id'))
                raters = subject_responses.get(group_key, {})
                scores = []
                for rater_answers in raters.values():
                    scored = rater_competency_score(rater_answers, behaviors, scale_min, scale_max, threshold)
                    if kind == 'self' and self_rater is None:
                        self_rater = scored
                    if scored['normalized'] is not None:
                        scores.append(scored)
                count = len(scores)
                reason = _pure_group_suppressed(kind, count, group, cycle_data)
                suppressed = reason is not None or count == 0
                if suppressed:
                    raw = normalized = None
                    reason = reason or 'insufficient_raters'
                else:
                    raw = sum((s['raw'] for s in scores), Decimal(0)) / count
                    normalized = sum((s['normalized'] for s in scores), Decimal(0)) / count
                row = {'group_id': group.get('id'), 'kind': kind,
                       'raters': None if suppressed and cycle_data.get('identity_mode') == 'anonymous' else count,
                       'score': _q4(raw), 'normalized': _q2(normalized),
                       'suppressed': suppressed, 'reason': reason if suppressed else None}
                group_rows.append(row)
                group_metrics[group_key] = {'kind': kind, 'group': group, 'raw': raw,
                                            'normalized': normalized, 'suppressed': suppressed}
            # others: non-self groups (plus self when included), weighted mean.
            effective = []
            required_missing = False
            for group in groups:
                kind = group.get('kind')
                if kind == 'self' and not self_included:
                    continue
                metrics = group_metrics[str(group.get('id'))]
                if metrics['suppressed']:
                    if group.get('required', True):
                        required_missing = True
                    continue
                weight = _dec(group.get('weight', 0)) or Decimal(0)
                if weight > 0:
                    effective.append((metrics, weight))
            if required_missing:
                others_raw = others_norm = None
                others_suppressed, others_reason = True, 'required_group_missing'
            else:
                total_weight = sum((w for _, w in effective), Decimal(0))
                if not effective or total_weight <= 0:
                    others_raw = others_norm = None
                    others_suppressed, others_reason = True, 'insufficient_raters'
                else:
                    others_raw = sum((m['raw'] * w for m, w in effective), Decimal(0)) / total_weight
                    others_norm = sum((m['normalized'] * w for m, w in effective), Decimal(0)) / total_weight
                    others_suppressed, others_reason = False, None
            self_raw = self_rater['raw'] if self_rater else None
            self_norm = self_rater['normalized'] if self_rater else None
            self_coverage = self_rater['coverage'] if self_rater else Decimal(0)
            self_missing = self_rater['missing'] if self_rater else [b.get('code') for b in behaviors]
            if self_raw is not None and others_raw is not None:
                gap_raw = self_raw - others_raw
                gap_norm = self_norm - others_norm
            else:
                gap_raw = gap_norm = None
            target_gap = None
            if others_raw is not None and competency.get('code') in expected:
                expected_level = _dec(expected[competency['code']])
                if expected_level is not None:
                    target_gap = others_raw - expected_level
            competency_rows.append({
                'competency_id': competency.get('id'),
                'code': competency.get('code'),
                'self': {'raw': _q4(self_raw), 'normalized': _q2(self_norm),
                         'coverage': _q2(self_coverage), 'missing': self_missing},
                'groups': group_rows,
                'others': {'raw': _q4(others_raw), 'normalized': _q2(others_norm),
                           'suppressed': others_suppressed, 'reason': others_reason},
                'self_gap': {'raw': _q4(gap_raw), 'normalized': _q2(gap_norm)},
                'target_gap': _q4(target_gap),
            })
            if others_raw is not None:
                included.append((others_raw, others_norm, competency.get('weight', 1)))
        if included:
            comp_weight = sum((_dec(w) or Decimal(1) for _, _, w in included), Decimal(0))
            composite_raw = sum((r * (_dec(w) or Decimal(1)) for r, _, w in included), Decimal(0)) / comp_weight
            composite_norm = sum((n * (_dec(w) or Decimal(1)) for _, n, w in included), Decimal(0)) / comp_weight
            composite = {'raw': _q4(composite_raw), 'normalized': _q2(composite_norm),
                         'suppressed': False, 'reason': None,
                         'competencies_included': [c.get('code') for c in competencies
                                                   if c.get('code') in {
                                                       row['code'] for row in competency_rows
                                                       if row['others']['raw'] is not None}]}
        else:
            composite = {'raw': None, 'normalized': None, 'suppressed': True,
                         'reason': 'insufficient_raters', 'competencies_included': []}
        subjects_out[subject_key] = {'competencies': competency_rows, 'composite': composite}
    return {
        'subjects': subjects_out,
        'meta': {'scale_min': scale_min, 'scale_max': scale_max,
                 'coverage_threshold': _q2(threshold), 'min_group_size': min_group_size,
                 'self_included_in_others': self_included},
    }
