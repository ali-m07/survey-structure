"""Aggregate numeric answers by directory unit and published survey wave."""
from collections import defaultdict
from math import isfinite
from statistics import mean, median, stdev

from app.surveys.models import Answer, DirectoryPerson

MIN_RESPONDENTS = 5
NUMERIC_TYPES = {'rating', 'nps', 'number'}


def _units(survey):
    units = {}
    ambiguous = set()
    for profile in DirectoryPerson.objects.filter(tenant_id=survey.tenant_id).values_list('profile', flat=True):
        email = (profile.get('email') or '').strip().casefold()
        unit = (profile.get('unit') or '').strip()
        if not email or not unit:
            continue
        if email in units and units[email] != unit:
            ambiguous.add(email)
        units[email] = unit
    return {email: unit for email, unit in units.items() if email not in ambiguous}


def _questions(snapshot):
    return {
        question['id']: question
        for section in snapshot.get('sections', [])
        for question in section.get('questions', [])
        if question.get('question_type') in NUMERIC_TYPES
    }


def _definition(question):
    return tuple(question.get(field) for field in
                 ('question_type', 'question_text', 'question_html', 'translations', 'validation_rules'))


def _dispersion(values):
    """Sample standard deviation, or None when fewer than two distinct people."""
    return round(stdev(values), 2) if len(values) >= 2 else None


def _stats(values):
    return {
        'count': len(values),
        'average': round(mean(values), 2),
        'median': round(median(values), 2),
        'dispersion': _dispersion(values),
    }


def analytics_comparison(survey):
    revisions = list(survey.revisions.filter(published=True).order_by('-number')[:2])
    if not revisions or survey.settings.get('anonymous') is True:
        return {'waves': [], 'heatmap': [], 'comparison': []}
    questions_by_wave = {revision.number: _questions(revision.snapshot) for revision in revisions}
    latest = revisions[0].number
    units = _units(survey)
    wave_answers = defaultdict(dict)
    unit_answers = defaultdict(dict)
    rows = Answer.objects.filter(
        submission__survey=survey, submission__revision__in=questions_by_wave,
        submission__participant__survey=survey, submission__participant__is_anonymous=False,
        question_id__in={qid for questions in questions_by_wave.values() for qid in questions},
    ).order_by('-submission__submitted_at', '-submission_id').values_list(
        'submission__revision', 'question_id', 'submission__participant__email', 'answer_value',
    )
    for wave, question, email, value in rows.iterator():
        if question not in questions_by_wave[wave] or type(value) not in (int, float) or not isfinite(value):
            continue
        email = email.strip().casefold()
        if not email:
            continue
        wave_answers[wave, question].setdefault(email, value)
        if wave == latest and email in units:
            unit_answers[question, units[email]].setdefault(email, value)

    # Cells below the suppression threshold (MIN_RESPONDENTS distinct people)
    # are hidden entirely; every published cell carries its explicit denominator.
    heatmap = []
    for (qid, unit), people in sorted(unit_answers.items()):
        if len(people) >= MIN_RESPONDENTS:
            heatmap.append({'unit': unit, 'question_id': qid,
                            'question': questions_by_wave[latest][qid]['question_text'],
                            **_stats(people.values())})

    comparison = []
    if len(revisions) == 2:
        previous = revisions[1].number
        for qid, question in questions_by_wave[latest].items():
            old = questions_by_wave[previous].get(qid)
            before = wave_answers[previous, qid]
            after = wave_answers[latest, qid]
            # Only equivalent questions are compared: same id and an unchanged
            # definition across both published revisions.
            if not old or _definition(old) != _definition(question) or min(len(before), len(after)) < MIN_RESPONDENTS:
                continue
            old_stats, new_stats = _stats(before.values()), _stats(after.values())
            comparison.append({'question_id': qid, 'question': question['question_text'],
                               'previous': old_stats['average'], 'current': new_stats['average'],
                               'delta': round(new_stats['average'] - old_stats['average'], 2),
                               'previous_stats': old_stats, 'current_stats': new_stats})
    return {'waves': [item.number for item in revisions], 'heatmap': heatmap, 'comparison': comparison}
