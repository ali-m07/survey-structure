"""Pure experience-metric formulas and the shared ``validation_rules.metric`` contract.

Metric semantics are *assigned by the author* through ``Question.validation_rules.metric``;
nothing here inspects question wording. The contract:

- ``nps`` question: ``{"kind": "nps"}`` only (bounds stay 0..10).
- ``rating`` / ``scale`` question: ``{"kind": "csat" | "ces",
  "direction"?: "higher_better" | "lower_better", "max"?: number}``.
  ``csat`` requires numeric bounds covering 1..5 and defaults to ``higher_better``.
  ``ces`` requires numeric bounds and an explicit ``direction``.

Every helper is pure: it takes plain values and returns plain dictionaries.
"""
import math
from datetime import date

from rest_framework.exceptions import ValidationError

#: Product threshold below which a segment is flagged ``insufficient``.
#: This is a product policy for reporting reliability, not a statistical
#: anonymity guarantee.
SUPPRESSION_MINIMUM = 5

METRIC_KINDS = {"nps", "csat", "ces"}
DIRECTIONS = {"higher_better", "lower_better"}
METRIC_KEYS = {"kind", "direction", "max"}
COMPATIBLE_TYPES = {"nps", "rating", "scale"}
FORMULAS = {
    "nps": "nps_promoter_minus_detractor",
    "csat": "csat_top_box",
    "ces": "ces_mean",
}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_metric(kind, rules):
    """Validate ``rules['metric']`` for a question of ``kind``; raise ``ValidationError``."""
    if not isinstance(rules, dict) or "metric" not in rules:
        return
    metric = rules["metric"]
    if metric is None:
        return
    if not isinstance(metric, dict):
        raise ValidationError({"metric": "Metric must be an object."})
    if kind not in COMPATIBLE_TYPES:
        raise ValidationError({"metric": "Metric is only supported on nps, rating and scale questions."})
    unknown = set(metric) - METRIC_KEYS
    if unknown:
        raise ValidationError({"metric": "Unknown metric setting."})
    metric_kind = metric.get("kind")
    if metric_kind not in METRIC_KINDS:
        raise ValidationError({"metric": "Unknown metric kind."})
    if kind == "nps":
        if metric_kind != "nps" or set(metric) != {"kind"}:
            raise ValidationError({"metric": "NPS questions accept only {kind: 'nps'}."})
        return
    if metric_kind == "nps":
        raise ValidationError({"metric": "NPS metric requires an nps question."})
    direction = metric.get("direction")
    if direction is not None and direction not in DIRECTIONS:
        raise ValidationError({"metric": "Direction must be higher_better or lower_better."})
    low = rules.get("min", 1 if kind in ("rating", "scale") else None)
    high = rules.get("max", 5 if kind in ("rating", "scale") else None)
    if not _is_number(low) or not _is_number(high):
        raise ValidationError({"metric": "Metric requires numeric min and max bounds."})
    if low > high:
        raise ValidationError({"metric": "Minimum must not exceed maximum."})
    if "max" in metric and (not _is_number(metric["max"]) or metric["max"] < 1):
        raise ValidationError({"metric": "Metric max must be a positive number."})
    if metric_kind == "csat" and not (low <= 1 and high >= 5):
        raise ValidationError({"metric": "CSAT requires numeric bounds covering 1 to 5."})
    if metric_kind == "ces":
        if kind != "rating":
            raise ValidationError({"metric": "CES requires a numeric rating question."})
        if direction is None:
            raise ValidationError({"metric": "CES requires an explicit direction."})


def metric_config(question):
    """Return the normalized metric config for a question, or ``None`` when unset."""
    rules = question.validation_rules if isinstance(question.validation_rules, dict) else {}
    metric = rules.get("metric")
    if not isinstance(metric, dict):
        return None
    kind = metric.get("kind")
    if kind not in METRIC_KINDS:
        return None
    qtype = question.question_type
    if qtype == "nps":
        if kind != "nps":
            return None
        low, high = 0, 10
    elif qtype == "rating":
        if kind == "nps":
            return None
        low, high = rules.get("min", 1), rules.get("max", 5)
    elif qtype == "scale":
        if kind == "nps":
            return None
        low, high = rules.get("min", 1), rules.get("max", 5)
    else:
        return None
    if not _is_number(low) or not _is_number(high):
        return None
    direction = metric.get("direction")
    if kind == "csat":
        direction = direction or "higher_better"
    if kind == "ces" and direction not in DIRECTIONS:
        return None
    return {
        "kind": kind,
        "direction": direction if kind != "nps" else None,
        "scale_min": low,
        "scale_max": high,
    }


def _numbers(values, low=None, high=None):
    result = []
    for value in values:
        if not _is_number(value):
            continue
        if low is not None and value < low:
            continue
        if high is not None and value > high:
            continue
        result.append(value)
    return result


def scale_positions(question):
    """Map ``scale`` choice labels to numeric positions.

    The option at index ``i`` maps to ``rules.get('min', 1) + i`` bounded by
    ``rules.get('max', ...)``; answers outside the option list are ignored.
    """
    rules = question.validation_rules if isinstance(question.validation_rules, dict) else {}
    low = rules.get("min", 1)
    if not _is_number(low):
        low = 1
    options = question.options if isinstance(question.options, list) else []
    high = rules.get("max", low + max(len(options) - 1, 0))
    if not _is_number(high):
        high = low + max(len(options) - 1, 0)
    return {label: min(low + index, high) for index, label in enumerate(options) if isinstance(label, str)}


def metric_values(question, values):
    """Extract comparable numeric values for a configured metric question."""
    config = metric_config(question)
    if config is None:
        return []
    if question.question_type == "scale":
        positions = scale_positions(question)
        mapped = [positions[value] for value in values if isinstance(value, str) and value in positions]
        return _numbers(mapped, config["scale_min"], config["scale_max"])
    return _numbers(values, config["scale_min"], config["scale_max"])


def nps_breakdown(values):
    """Promoters 9-10, passives 7-8, detractors 0-6 over valid 0..10 answers."""
    valid = _numbers(values, 0, 10)
    n = len(valid)
    promoters = sum(value >= 9 for value in valid)
    detractors = sum(value <= 6 for value in valid)
    passives = n - promoters - detractors
    if not n:
        return {
            "score": None, "promoters": 0, "passives": 0, "detractors": 0, "n": 0,
            "promoter_pct": None, "passive_pct": None, "detractor_pct": None,
            "insufficient": True,
        }
    promoter_pct = round(100 * promoters / n, 2)
    passive_pct = round(100 * passives / n, 2)
    detractor_pct = round(100 * detractors / n, 2)
    return {
        "score": round(promoter_pct - detractor_pct, 2),
        "promoters": promoters, "passives": passives, "detractors": detractors, "n": n,
        "promoter_pct": promoter_pct, "passive_pct": passive_pct, "detractor_pct": detractor_pct,
        "insufficient": n < SUPPRESSION_MINIMUM,
    }


def csat_score(values, min=1, max=5):
    """Top-box percentage: valid answers at or above ``max - 1``."""
    valid = _numbers(values, min, max)
    n = len(valid)
    if not n:
        return {"score": None, "top_box": None, "n": 0, "insufficient": True}
    top_box = sum(value >= max - 1 for value in valid)
    return {
        "score": round(100 * top_box / n, 2),
        "top_box": round(100 * top_box / n, 2),
        "top_box_count": top_box,
        "n": n,
        "insufficient": n < SUPPRESSION_MINIMUM,
    }


def ces_score(values, direction):
    """Mean of valid numeric answers with the author's explicit direction."""
    if direction not in DIRECTIONS:
        raise ValidationError({"metric": "CES requires an explicit direction."})
    valid = _numbers(values)
    n = len(valid)
    if not n:
        return {"mean": None, "score": None, "n": 0, "direction": direction, "insufficient": True}
    mean = round(sum(valid) / n, 2)
    return {
        "mean": mean,
        "score": mean,
        "n": n,
        "direction": direction,
        "insufficient": n < SUPPRESSION_MINIMUM,
    }


def metric_result(question, values):
    """Compute the configured metric for a question; ``None`` when unconfigured."""
    config = metric_config(question)
    if config is None:
        return None
    numbers = metric_values(question, values)
    kind = config["kind"]
    if kind == "nps":
        computed = nps_breakdown(numbers)
    elif kind == "csat":
        computed = csat_score(numbers, config["scale_min"], config["scale_max"])
    else:
        computed = ces_score(numbers, config["direction"])
    return {
        "kind": kind,
        "direction": config["direction"],
        "scale_min": config["scale_min"],
        "scale_max": config["scale_max"],
        "formula": FORMULAS[kind],
        "sample_size": computed["n"],
        "insufficient": computed["insufficient"],
        "value": computed.get("score"),
        **computed,
    }


def trend(submissions_with_dates, values, kind, bucket="day", min=1, max=5, direction="higher_better"):
    """Group metric values by ISO date and compute the metric per bucket.

    ``submissions_with_dates`` is a list of ``(submission, values)`` pairs where
    ``values`` is the sequence of raw answer values for the question (or a
    callable returning that sequence). Alternatively pass a list of submissions
    and a parallel list of value sequences as ``values``. Dates are UTC calendar
    days taken from ``submission.submitted_at.date()``; ``bucket`` is ``"day"``
    or ``"week"`` (weeks start Monday and are labelled with that Monday's ISO
    date). Buckets with no valid answers are omitted from the result.
    ``min``/``max`` bound CSAT answers and ``direction`` is recorded for CES.
    """
    from datetime import datetime
    if bucket not in ("day", "week"):
        raise ValidationError("Trend bucket must be day or week.")
    groups = {}
    if values is None:
        pairs = submissions_with_dates
    else:
        pairs = zip(submissions_with_dates, values)
    for submission, answer_values in pairs:
        submitted = submission if isinstance(submission, datetime) else getattr(submission, "submitted_at", None)
        if submitted is None:
            continue
        day = submitted.date() if hasattr(submitted, "date") else submitted
        if not isinstance(day, date):
            continue
        if bucket == "week":
            day = date.fromordinal(day.toordinal() - day.weekday())
        items = answer_values() if callable(answer_values) else answer_values
        if kind == "nps":
            groups.setdefault(day, []).extend(_numbers(items, 0, 10))
        else:
            groups.setdefault(day, []).extend(_numbers(items, min, max))
    rows = []
    for day in sorted(groups):
        sample = groups[day]
        if not sample:
            continue
        if kind == "nps":
            result = nps_breakdown(sample)
            value = result["score"]
        elif kind == "csat":
            result = csat_score(sample, min, max)
            value = result["score"]
        elif kind == "ces":
            result = ces_score(sample, direction)
            value = result["mean"]
        else:
            raise ValidationError("Unknown metric kind.")
        row = {"bucket": day.isoformat(), "value": value, "n": result["n"]}
        if kind == "csat":
            row["score"] = result["score"]
        elif kind == "ces":
            row["mean"] = result["mean"]
        rows.append(row)
    return rows


def suppression(n, minimum=SUPPRESSION_MINIMUM):
    """Flag a segment below the product reporting threshold.

    The threshold is a product policy for hiding unreliable tiny samples, not a
    claim of statistical anonymity or a guarantee of privacy.
    """
    return {"n": n, "insufficient": n < minimum, "minimum": minimum}
