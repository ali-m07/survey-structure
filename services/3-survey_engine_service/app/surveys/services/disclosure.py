"""Central disclosure service (C-8): one pure gate for aggregate report paths.

Every number that leaves survey analytics, cross-tabs, configured metrics or
the evaluation report bodies passes through these functions before it is
returned to a caller. The service is pure: plain data in, plain data out, no
HTTP or ORM access, so callers stay responsible for authentication and
raw-response permissions (``view_responses`` keeps gating the explorer).

Thresholds
----------
Org-level aggregates (survey analytics, cross-tabs, metrics and the
organization-wide evaluation aggregate) use the shared reporting minimum
``SUPPRESSION_MINIMUM`` (5) or the stricter ``org_report_min`` of the
organization privacy policy. Group-level suppression inside evaluation
scoring keeps its own ``min_group_size``; the disclosure pass only verifies
that suppressed groups never carry numbers.
"""
import random
from dataclasses import dataclass, field

from .metrics import SUPPRESSION_MINIMUM

#: Metric fields that carry a computed number; hidden below the threshold.
NUMBER_FIELDS = ('value', 'score', 'mean', 'top_box')
#: Percentage breakdowns are derivable scores; hidden together with the number.
PERCENT_FIELDS = ('promoter_pct', 'passive_pct', 'detractor_pct')
#: Reason recorded on every suppressed aggregate.
MINIMUM_SAMPLE_SIZE = 'minimum_sample_size'


@dataclass(frozen=True)
class DisclosureContext:
    """Who is looking, at what, under which organization privacy floor."""

    tenant_id: str = ''
    viewer_permissions: frozenset = field(default_factory=frozenset)
    subject_id: int = None
    is_admin: bool = False
    release_active: bool = False
    org_policy: dict = field(default_factory=dict)


def reporting_minimum(ctx):
    """Reporting minimum for org-level aggregates; never below the product floor."""
    policy = ctx.org_policy if isinstance(ctx.org_policy, dict) else {}
    try:
        value = int(policy.get('org_report_min') or SUPPRESSION_MINIMUM)
    except (TypeError, ValueError):
        value = SUPPRESSION_MINIMUM
    return max(value, SUPPRESSION_MINIMUM)


def can_disclose_number(ctx, n):
    """True when a sample of ``n`` clears the reporting minimum."""
    if isinstance(n, bool) or not isinstance(n, (int, float)):
        return False
    return n >= reporting_minimum(ctx)


def disclose_metric(ctx, metric):
    """Return ``metric`` with every computed number hidden below the threshold.

    ``sample_size`` (or ``n``) and raw counts stay visible so every reported
    number can carry its sample size; ``value``/``score``/``mean``/``top_box``
    and the derivable percentage breakdowns become ``None`` with
    ``suppressed: True`` and ``reason: "minimum_sample_size"``.
    """
    if not isinstance(metric, dict):
        return metric
    out = dict(metric)
    n = out.get('sample_size', out.get('n'))
    if not can_disclose_number(ctx, n):
        for key in NUMBER_FIELDS + PERCENT_FIELDS:
            if key in out:
                out[key] = None
        out['suppressed'] = True
        out['reason'] = MINIMUM_SAMPLE_SIZE
    return out


def disclose_matrix(ctx, cross_tab):
    """Enforce cell suppression and drop totals that would reveal hidden cells.

    Cells below the reporting minimum are already nulled by the cross-tab
    builder; this pass re-verifies them and additionally drops a row or
    column total whenever that line mixes disclosed and suppressed cells:
    with the total and the disclosed cells known, every suppressed cell of
    the line could be recovered exactly by subtraction (a complementary
    disclosure). Totals over fully suppressed lines are kept: they only
    bound the sum of the hidden cells — like the response denominators —
    and never pin down a single cell.
    """
    if not isinstance(cross_tab, dict):
        return cross_tab
    out = dict(cross_tab)
    minimum = reporting_minimum(ctx)
    cells = []
    for cell in out.get('cells') or []:
        row = dict(cell)
        count = row.get('count')
        if count is not None and count < minimum:
            row['count'] = None
            row['row_pct'] = None
            row['col_pct'] = None
            row['suppressed'] = True
            row['reason'] = MINIMUM_SAMPLE_SIZE
        cells.append(row)
    out['cells'] = cells
    disclosed_rows = {c.get('row_label') for c in cells if not c.get('suppressed')}
    suppressed_rows = {c.get('row_label') for c in cells if c.get('suppressed')}
    disclosed_cols = {c.get('col_label') for c in cells if not c.get('suppressed')}
    suppressed_cols = {c.get('col_label') for c in cells if c.get('suppressed')}
    drop_rows = disclosed_rows & suppressed_rows
    drop_cols = disclosed_cols & suppressed_cols
    out['row_totals'] = {
        label: None if label in drop_rows else value
        for label, value in (out.get('row_totals') or {}).items()
    }
    out['col_totals'] = {
        label: None if label in drop_cols else value
        for label, value in (out.get('col_totals') or {}).items()
    }
    return out


def disclose_text(ctx, items):
    """Free-text items: only reviewed items are included, in randomized order.

    An item is included when it carries ``reviewed: true`` and its sample
    size (``n``, when the item carries one) clears the reporting minimum.
    Unreviewed or low-count text is never returned; omitted items are
    summarized as one ``{'omitted': count}`` placeholder so callers can show
    how many responses were hidden without ever showing their content.
    """
    included, omitted = [], 0
    for item in items or []:
        if isinstance(item, str):
            item = {'text': item}
        if not isinstance(item, dict):
            omitted += 1
            continue
        text = item.get('text')
        n = item.get('n')
        if (
            item.get('reviewed') is True and isinstance(text, str) and text.strip()
            and (n is None or can_disclose_number(ctx, n))
        ):
            included.append({'text': text, 'reviewed': True})
        else:
            omitted += 1
    random.shuffle(included)
    if omitted:
        included.append({'omitted': omitted})
    return included


def check_filters(ctx, filters, n):
    """Flag a filter set that isolates a segment below the reporting minimum.

    Raw response browsing stays permission-gated (``view_responses``); this
    guard tells aggregated report paths (analytics, cross-tabs, metrics)
    that the filtered population is too small to derive free-text or
    per-row content from, so those outputs must omit it.
    """
    if not isinstance(filters, dict):
        filters = {}
    active = any(filters.get(key) for key in ('start', 'end', 'language', 'participant', 'revision')) \
        or bool(filters.get('predicates'))
    return {'isolated': bool(active and not can_disclose_number(ctx, n)), 'n': n}


def disclose_subject_report(ctx, body):
    """Evaluation report body: suppressed groups never carry numbers.

    The scorer already hides groups below their minimum; this pass is the
    final gate before the body leaves the service layer, so a stored score
    run computed under older rules can never leak a suppressed group,
    others aggregate or composite. Both body shapes are supported: token
    cycles carry a list of group rows with ``suppressed`` flags, workspace
    cycles carry a ``{kind: value}`` map whose suppressed groups are
    already ``None``. Every other key of the body is preserved.
    """
    if not isinstance(body, dict):
        return body
    out = dict(body)
    competencies = []
    for item in out.get('competencies') or []:
        if not isinstance(item, dict):
            competencies.append(item)
            continue
        row = dict(item)
        groups = row.get('groups')
        if isinstance(groups, list):
            cleaned = []
            for group in groups:
                entry = dict(group) if isinstance(group, dict) else group
                if isinstance(entry, dict) and entry.get('suppressed'):
                    entry['score'] = None
                    entry['normalized'] = None
                cleaned.append(entry)
            row['groups'] = cleaned
        others = row.get('others')
        if isinstance(others, dict) and others.get('suppressed'):
            row['others'] = {**others, 'raw': None, 'normalized': None}
            gap = row.get('self_gap')
            if isinstance(gap, dict):
                row['self_gap'] = {**gap, 'raw': None, 'normalized': None}
        competencies.append(row)
    out['competencies'] = competencies
    if isinstance(out.get('composite'), dict):
        composite = dict(out['composite'])
        if composite.get('suppressed'):
            composite['raw'] = None
            composite['normalized'] = None
        out['composite'] = composite
    return out
