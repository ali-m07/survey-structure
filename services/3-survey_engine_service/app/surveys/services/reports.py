import csv, io, json, re
from collections import Counter
from django.http import HttpResponse, JsonResponse
from app.surveys.services.validation import questions
from app.surveys.services.choices import CHOICE_TYPES, NONE_VALUE, OTHER_PREFIX, display_choice

#: Suffixes accepted on ``q.<question_id>__<operator>`` filter parameters.
FILTER_OPERATORS = ('contains', 'gte', 'lte', 'answered', 'empty')
FILTER_LANGUAGES = ('fa', 'en', 'fr')
#: Question types accepted as cross-tab row/column dimensions.
CROSSTAB_TYPES = ('single_choice', 'multiple_choice', 'scale', 'boolean', 'rating', 'nps')


def _is_empty_answer(value):
    return value is None or value == '' or value == [] or value == {}


def _label_map(question):
    """Map each stored option label and stable option id to the current label."""
    options = question.options if isinstance(question.options, list) else []
    ids = question.option_ids if isinstance(question.option_ids, list) else []
    by_id = dict(zip(ids, options))
    by_label = dict(zip(options, options))
    return {**by_label, **by_id}


def _option_label(question, value):
    """Resolve a single stored choice value (label, option id or sentinel) to a label."""
    if isinstance(value, str):
        label = _label_map(question).get(value)
        if label is not None:
            return label
    shown = display_choice(value)
    return shown


def _display_items(question, value, selected=None):
    """Return the readable display item(s) for one stored answer value."""
    kind = question.question_type
    if _is_empty_answer(value):
        return []
    if kind == 'matrix' and isinstance(value, dict):
        return [f'{row}: {column}' for row, column in value.items()]
    if kind in CHOICE_TYPES:
        items = value if isinstance(value, list) else [value]
        if selected and kind in ('single_choice', 'multiple_choice', 'scale', 'ranking'):
            by_id = dict(zip(question.option_ids or [], question.options or []))
            resolved = []
            for option_id in selected:
                if option_id in by_id:
                    resolved.append(by_id[option_id])
            # Keep sentinel values (none/other) that have no stable option id.
            extras = [
                _option_label(question, item) for item in items
                if isinstance(item, str) and (item == NONE_VALUE or item.startswith(OTHER_PREFIX))
            ]
            if resolved or extras:
                return resolved + extras
        return [_option_label(question, item) for item in items]
    if kind == 'ranking' and isinstance(value, list):
        return [_option_label(question, item) for item in value]
    shown = display_choice(value)
    if isinstance(shown, list):
        return [str(item) for item in shown]
    if isinstance(shown, bool):
        return ['true' if shown else 'false']
    return [str(shown)]


def _normalize_filter_value(question, raw, operator):
    """Resolve a predicate value against a question's labels, option ids or scale."""
    if isinstance(raw, str):
        label = _label_map(question).get(raw)
        if label is not None:
            return label
        # Accept boolean/numeric text for typed questions.
        if question.question_type == 'boolean' and raw.lower() in ('true', 'false'):
            return raw.lower() == 'true'
        if question.question_type in ('rating', 'nps', 'number'):
            try:
                number = float(raw)
                return int(number) if number.is_integer() else number
            except ValueError:
                return raw
        if question.question_type == 'scale':
            # Scale answers are stored as labels; numeric positions map through options.
            options = question.options or []
            if raw.lstrip('-').isdigit() and options:
                index = int(raw) - 1
                if 0 <= index < len(options):
                    return options[index]
        return raw
    return raw


def parse_filters(survey, params):
    """Parse the shared response filter contract for one survey.

    Returns a normalized dict ``{start, end, language, participant, revision?,
    predicates: [{question_id, operator, value}]}``. ``start``/``end`` keep the
    existing ISO-date semantics, ``language`` filters ``Submission.metadata``,
    and ``q.<id>`` / ``q.<id>__<operator>`` build answer predicates. The same
    contract is consumed by analytics, exports, the explorer and saved views.
    """
    from datetime import date
    from rest_framework.exceptions import ValidationError

    if hasattr(params, 'lists') and hasattr(params, 'dict'):
        raw_items = list(params.lists())
    elif isinstance(params, dict):
        raw_items = [(key, value if isinstance(value, list) else [value]) for key, value in params.items()]
    else:
        raw_items = []

    normalized = {'start': None, 'end': None, 'language': None, 'participant': None, 'predicates': []}
    by_question = {}
    if isinstance(params, dict) and isinstance(params.get('predicates'), list):
        # Accept the normalized shape stored on SavedReportView.filters.
        for item in params['predicates']:
            if not isinstance(item, dict):
                raise ValidationError({'predicates': 'Each predicate must be an object.'})
            operator = item.get('operator') or 'equals'
            question_id = item.get('question_id')
            if operator not in ('equals',) + FILTER_OPERATORS:
                raise ValidationError({'predicates': f'Unknown operator: {operator}.'})
            key = f'q.{question_id}' if operator == 'equals' else f'q.{question_id}__{operator}'
            raw_value = item.get('value')
            values = raw_value if isinstance(raw_value, list) else [raw_value]
            if operator in ('answered', 'empty'):
                values = ['1' if (value is True or str(value).lower() in ('1', 'true')) else '0' for value in values] or ['1']
            else:
                values = [value for value in values if value is not None and value != '']
            by_question.setdefault(key, []).extend(values)
    for key, values in raw_items:
        if key == 'start' and values and values[-1]:
            normalized['start'] = values[-1]
        elif key == 'end' and values and values[-1]:
            normalized['end'] = values[-1]
        elif key == 'language' and values and values[-1]:
            normalized['language'] = values[-1]
        elif key == 'revision' and values and values[-1] not in ('', None):
            number = str(values[-1])
            if not re.fullmatch(r'[1-9][0-9]{0,9}', number) or int(number) > 2147483647:
                raise ValidationError({'revision': 'Use a positive revision number.'})
            normalized['revision'] = int(number)
        elif key == 'participant' and values and values[-1]:
            normalized['participant'] = values[-1]
        elif key.startswith('q.'):
            by_question.setdefault(key, []).extend(values)
        # Other params (page, sort, format, segment) belong to callers, not filters.

    try:
        start = date.fromisoformat(normalized['start']) if normalized['start'] else None
        end = date.fromisoformat(normalized['end']) if normalized['end'] else None
        if start and end and start > end:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValidationError({'start': 'Use ISO dates and start before end.'})

    if normalized['language'] is not None and normalized['language'] not in FILTER_LANGUAGES:
        raise ValidationError({'language': 'Language must be fa, en or fr.'})

    survey_questions = {q.id: q for q in questions(survey)}
    if normalized['participant'] is not None:
        try:
            normalized['participant'] = int(normalized['participant'])
        except (TypeError, ValueError):
            raise ValidationError({'participant': 'Participant must be an ID.'})

    for key in sorted(by_question):
        body = key[2:]
        operator = 'equals'
        for candidate in FILTER_OPERATORS:
            suffix = '__' + candidate
            if body.endswith(suffix):
                body, operator = body[:-len(suffix)], candidate
                break
        try:
            question_id = int(body)
        except (TypeError, ValueError):
            raise ValidationError({key: 'Question id must be an integer.'})
        question = survey_questions.get(question_id)
        if question is None:
            raise ValidationError({key: 'Question does not belong to this survey.'})
        values = [value for value in by_question[key] if value not in (None, '')]
        if operator in ('answered', 'empty'):
            if not values:
                values = ['1']
            for value in values:
                if str(value).lower() not in ('0', '1', 'true', 'false'):
                    raise ValidationError({key: 'Use 1 or 0.'})
            truthy = any(str(value).lower() in ('1', 'true') for value in values)
            normalized['predicates'].append({
                'question_id': question_id, 'operator': operator, 'value': truthy,
            })
            continue
        if not values:
            if operator == 'contains':
                raise ValidationError({key: 'Contains needs nonempty text.'})
            continue
        if operator in ('gte', 'lte'):
            parsed_values = []
            for value in values:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    raise ValidationError({key: 'Numeric operators need numbers.'})
                parsed_values.append(int(number) if number.is_integer() else number)
            values = parsed_values
        elif operator == 'contains' and any(not isinstance(value, str) for value in values):
            raise ValidationError({key: 'Contains needs text.'})
        resolved = [_normalize_filter_value(question, value, operator) for value in values]
        normalized['predicates'].append({
            'question_id': question_id, 'operator': operator, 'value': resolved,
        })
    return normalized


def _predicate_matches(question, predicate, value, selected):
    """Evaluate one normalized predicate against a stored answer value."""
    operator = predicate['operator']
    empty = _is_empty_answer(value)
    if operator == 'answered':
        return (not empty) == bool(predicate['value'])
    if operator == 'empty':
        return empty == bool(predicate['value'])
    if empty:
        return False
    expected = predicate['value'] if isinstance(predicate['value'], list) else [predicate['value']]
    kind = question.question_type
    if operator == 'gte' or operator == 'lte':
        numbers = []
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numbers = [value]
        elif isinstance(value, list):
            numbers = [item for item in value if isinstance(item, (int, float)) and not isinstance(item, bool)]
        elif isinstance(value, str):
            try:
                numbers = [float(value)]
            except ValueError:
                numbers = []
        if not numbers:
            return False
        if operator == 'gte':
            return any(any(number >= bound for bound in expected) for number in numbers)
        return any(any(number <= bound for bound in expected) for number in numbers)
    if kind == 'matrix' and isinstance(value, dict):
        pairs = [f'{row}:{column}' for row, column in value.items()]
        labels = [f'{row}:{column}' for row, column in value.items()]
        candidates = pairs + labels
        if operator == 'contains':
            return any(any(str(bound) in candidate for bound in expected) for candidate in candidates)
        return any(any(candidate == str(bound) for bound in expected) for candidate in candidates)
    if kind == 'ranking' and isinstance(value, list):
        ordered = [_option_label(question, item) for item in value]
        if operator == 'contains':
            return any(any(str(bound) in label for bound in expected) for label in ordered)
        return any(any(label == str(bound) for bound in expected) for label in ordered)
    if kind in CHOICE_TYPES:
        labels = _display_items(question, value, selected)
        if operator == 'contains':
            return any(any(str(bound).casefold() in label.casefold() for bound in expected) for label in labels)
        return any(any(label == str(bound) for bound in expected) for label in labels)
    if kind in ('rating', 'nps', 'number'):
        if operator == 'contains':
            return any(str(bound) in str(value) for bound in expected)
        return any(value == bound for bound in expected)
    if kind == 'boolean':
        if operator == 'contains':
            return any(str(bound).lower() in ('true' if value else 'false') for bound in expected)
        return any(value == bound for bound in expected)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if operator == 'contains':
        return any(str(bound).casefold() in text.casefold() for bound in expected)
    return any(text == str(bound) for bound in expected)


def _apply_filters(survey, qs, filters):
    """Apply normalized filters to a Submission queryset; returns a filtered queryset."""
    from django.db.models import Q

    if filters['start']:
        qs = qs.filter(submitted_at__date__gte=filters['start'])
    if filters['end']:
        qs = qs.filter(submitted_at__date__lte=filters['end'])
    if filters['language']:
        qs = qs.filter(metadata__language=filters['language'])
    if filters.get('revision') is not None:
        qs = qs.filter(revision=filters['revision'])
    if filters['participant'] is not None:
        qs = qs.filter(participant_id=filters['participant'], participant__is_anonymous=False)
    predicates = filters['predicates']
    if not predicates:
        return qs

    survey_questions = {q.id: q for q in questions(survey)}
    # Collect matching submission ids per predicate in Python so every question
    # type (choices, matrix dicts, rankings, numbers) uses one exact evaluator.
    matching_sets = []
    for predicate in predicates:
        question = survey_questions.get(predicate['question_id'])
        if question is None:
            matching_sets.append(set())
            continue
        rows = question.answers.filter(submission__in=qs).values_list(
            'submission_id', 'answer_value', 'selected_option_ids')
        non_empty = {
            submission_id for submission_id, value, selected in rows
            if not _is_empty_answer(value)
        }
        operator = predicate['operator']
        if operator in ('answered', 'empty'):
            candidates = set(qs.values_list('pk', flat=True))
            positive = non_empty if operator == 'answered' else candidates - non_empty
            matched = positive if bool(predicate['value']) else candidates - positive
        else:
            matched = {
                submission_id for submission_id, value, selected in rows
                if _predicate_matches(question, predicate, value, selected)
            }
        matching_sets.append(matched)
    if not matching_sets:
        return qs
    allowed = set.intersection(*matching_sets)
    if not allowed:
        return qs.none()
    return qs.filter(pk__in=allowed)


def filtered(survey, params):
    """Filtered submissions using the shared filter contract (legacy callers)."""
    filters = parse_filters(survey, params)
    return _apply_filters(survey, survey.submissions.all(), filters)


def _paginate_params(params, default_per_page=25, max_per_page=100):
    from rest_framework.exceptions import ValidationError
    try:
        page = int(params.get('page', 1))
        per_page = int(params.get('per_page', default_per_page))
    except (TypeError, ValueError):
        raise ValidationError({'page': 'Page and per_page must be integers.'})
    if page < 1:
        raise ValidationError({'page': 'Page must be at least 1.'})
    if not 1 <= per_page <= max_per_page:
        raise ValidationError({'per_page': f'per_page must be between 1 and {max_per_page}.'})
    return page, per_page


def _answer_payload(question, answer):
    """Build one explorer answer row with readable display values."""
    value = answer.answer_value if answer else None
    selected = answer.selected_option_ids if answer else []
    selected = selected if isinstance(selected, list) else []
    items = _display_items(question, value, selected)
    if question.question_type == 'matrix' and isinstance(value, dict):
        display = '; '.join(items)
    elif question.question_type == 'ranking' and isinstance(value, list):
        display = ' > '.join(items)
    elif isinstance(value, list):
        display = ', '.join(items)
    else:
        display = items[0] if items else ''
    return {
        'question_id': question.id,
        'text': question.question_text,
        'type': question.question_type,
        'value': value,
        'display': display,
        'option_ids': selected,
        'is_empty': _is_empty_answer(value),
    }


def _response_payload(survey, submission, qs, answers, can_see_participants):
    by_question = {}
    for answer in answers:
        by_question[answer.question_id] = answer
    participant = None
    if can_see_participants and submission.participant_id and not submission.participant.is_anonymous:
        person = submission.participant
        participant = {
            'id': person.id,
            'email': person.email,
            'is_anonymous': person.is_anonymous,
        }
    metadata = submission.metadata if isinstance(submission.metadata, dict) else {}
    return {
        'id': submission.id,
        'response_id': str(submission.response_id) if submission.response_id else None,
        'submitted_at': submission.submitted_at.isoformat(),
        'participant': participant,
        'language': metadata.get('language'),
        'revision': submission.revision,
        'answers': [_answer_payload(q, by_question.get(q.id)) for q in qs],
    }


def _sort_key(question, answer):
    """Return a JSON-serializable sort key for one answer (None sorts last)."""
    if answer is None:
        return None
    value = answer.answer_value
    if _is_empty_answer(value):
        return None
    if question.question_type in ('rating', 'nps', 'number') and isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if question.question_type == 'boolean':
        return 1 if value else 0
    if question.question_type in ('single_choice', 'multiple_choice', 'scale', 'ranking'):
        selected = answer.selected_option_ids or []
        labels = _display_items(question, value, selected)
        return labels[0].casefold() if labels else None
    if question.question_type == 'matrix' and isinstance(value, dict):
        return '; '.join(f'{row}:{column}' for row, column in value.items()).casefold()
    if isinstance(value, list):
        return ', '.join(str(item) for item in value).casefold()
    return str(value).casefold()


def responses_page(survey, params, can_see_participants=False):
    """Paginated, sorted response table using the shared filter contract."""
    from rest_framework.exceptions import ValidationError
    from app.surveys.models import Submission

    filters = parse_filters(survey, params)
    qs = _apply_filters(survey, survey.submissions.all(), filters)
    all_questions = questions(survey)
    page, per_page = _paginate_params(params)

    sort = params.get('sort') or 'submitted_at'
    order = (params.get('order') or ('asc' if sort != 'submitted_at' else 'desc')).lower()
    if order not in ('asc', 'desc'):
        raise ValidationError({'order': 'Order must be asc or desc.'})
    sort_question = None
    if sort == 'submitted_at':
        pass
    elif sort == 'id':
        pass
    elif sort.startswith('q.'):
        try:
            question_id = int(sort[2:])
        except (TypeError, ValueError):
            raise ValidationError({'sort': 'Sort must be submitted_at, id or q.<question_id>.'})
        sort_question = next((q for q in all_questions if q.id == question_id), None)
        if sort_question is None:
            raise ValidationError({'sort': 'Sort question does not belong to this survey.'})
    else:
        raise ValidationError({'sort': 'Sort must be submitted_at, id or q.<question_id>.'})

    total = qs.count()
    pages = (total + per_page - 1) // per_page if total else 0
    if pages and page > pages:
        page = pages
    start = (page - 1) * per_page

    if sort_question is not None:
        # Sort by a question in Python over lightweight (id, value, ids) rows so
        # missing answers always land last and full submissions load only for
        # the requested page.
        rows = list(
            sort_question.answers.filter(submission__in=qs).values_list(
                'submission_id', 'answer_value', 'selected_option_ids')
        )
        keys = {}
        for submission_id, value, selected in rows:
            if _is_empty_answer(value):
                continue
            fake = type('A', (), {'answer_value': value, 'selected_option_ids': selected or []})()
            key = _sort_key(sort_question, fake)
            if key is not None:
                keys[submission_id] = key
        ids = list(qs.values_list('pk', flat=True))
        present = [pk for pk in ids if pk in keys]
        missing = [pk for pk in ids if pk not in keys]
        present.sort(key=lambda pk: (keys[pk], pk), reverse=(order == 'desc'))
        ordered_ids = (present + missing)[start:start + per_page]
    else:
        ordering = {
            ('submitted_at', 'asc'): ('submitted_at', 'id'),
            ('submitted_at', 'desc'): ('-submitted_at', '-id'),
            ('id', 'asc'): ('id',),
            ('id', 'desc'): ('-id',),
        }[(sort, order)]
        ordered_ids = list(qs.order_by(*ordering).values_list('pk', flat=True)[start:start + per_page])

    submissions = {
        row.id: row for row in Submission.objects.filter(pk__in=ordered_ids)
        .select_related('participant').prefetch_related('answers')
    }
    selected_rows = [submissions[pk] for pk in ordered_ids if pk in submissions]
    results = [
        _response_payload(survey, row, all_questions, list(row.answers.all()), can_see_participants)
        for row in selected_rows
    ]
    return {
        'count': total,
        'page': page,
        'per_page': per_page,
        'pages': pages,
        'results': results,
    }


def response_detail(survey, submission_id, can_see_participants=False):
    """Return one full response row, or None when it is outside the survey."""
    from app.surveys.models import Submission
    submission = (
        Submission.objects.filter(survey=survey, pk=submission_id)
        .select_related('participant').prefetch_related('answers').first()
    )
    if submission is None:
        return None
    all_questions = questions(survey)
    return _response_payload(survey, submission, all_questions, list(submission.answers.all()), can_see_participants)


def _cross_tab_labels(question):
    """Ordered choice labels used as cross-tab axes (includes observed extras)."""
    labels = []
    if question.question_type == 'boolean':
        labels = ['true', 'false']
    elif question.question_type in ('rating', 'nps'):
        rules = question.validation_rules if isinstance(question.validation_rules, dict) else {}
        low = rules.get('min', 0 if question.question_type == 'nps' else 1)
        high = rules.get('max', 10 if question.question_type == 'nps' else 5)
        if isinstance(low, (int, float)) and isinstance(high, (int, float)) and high - low <= 20:
            labels = [str(value) for value in range(int(low), int(high) + 1)]
    else:
        labels = [str(label) for label in (question.options or [])]
    return labels


def _cross_tab_values(question, answer):
    """Return the axis label(s) one answer contributes to the cross-tab."""
    if answer is None:
        return []
    value = answer.answer_value
    if _is_empty_answer(value):
        return []
    if question.question_type == 'boolean':
        return ['true' if value else 'false']
    if question.question_type in ('rating', 'nps'):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return []
        number = int(value) if float(value).is_integer() else value
        return [str(number)]
    if question.question_type == 'matrix' and isinstance(value, dict):
        return []
    if question.question_type in ('single_choice', 'multiple_choice', 'scale', 'ranking'):
        return _display_items(question, value, answer.selected_option_ids or [])
    return [str(value)]


def cross_tab(survey, params):
    """Cross-tabulate two single-valued dimension questions with explicit denominators."""
    from rest_framework.exceptions import ValidationError
    from app.surveys.services import metrics as metric_rules

    row_param = params.get('row')
    col_param = params.get('col')
    try:
        row_id = int(row_param)
        col_id = int(col_param)
    except (TypeError, ValueError):
        raise ValidationError({'row': 'Row and column must be question IDs.'})
    if row_id == col_id:
        raise ValidationError({'col': 'Row and column questions must differ.'})
    all_questions = {q.id: q for q in questions(survey)}
    row_question = all_questions.get(row_id)
    col_question = all_questions.get(col_id)
    if row_question is None or col_question is None:
        raise ValidationError({'row': 'Row and column must be questions of this survey.'})
    for name, question in (('row', row_question), ('col', col_question)):
        if question.question_type not in CROSSTAB_TYPES:
            raise ValidationError({name: f'Cross-tabs support {", ".join(CROSSTAB_TYPES)} questions.'})

    filters = parse_filters(survey, params)
    qs = _apply_filters(survey, survey.submissions.all(), filters)
    submission_ids = set(qs.values_list('pk', flat=True))
    total_responses = len(submission_ids)

    row_answers = {
        submission_id: answer
        for submission_id, answer in (
            (answer.submission_id, answer) for answer in row_question.answers.filter(submission_id__in=submission_ids)
        )
    }
    col_answers = {
        submission_id: answer
        for submission_id, answer in (
            (answer.submission_id, answer) for answer in col_question.answers.filter(submission_id__in=submission_ids)
        )
    }
    row_values = {sid: _cross_tab_values(row_question, row_answers.get(sid)) for sid in submission_ids}
    col_values = {sid: _cross_tab_values(col_question, col_answers.get(sid)) for sid in submission_ids}
    answered_row = sum(1 for values in row_values.values() if values)
    answered_col = sum(1 for values in col_values.values() if values)
    answered_both = sum(1 for sid in submission_ids if row_values[sid] and col_values[sid])

    row_labels = _cross_tab_labels(row_question)
    col_labels = _cross_tab_labels(col_question)
    for values in row_values.values():
        for label in values:
            if label not in row_labels:
                row_labels.append(label)
    for values in col_values.values():
        for label in values:
            if label not in col_labels:
                col_labels.append(label)

    counts = Counter()
    row_totals = Counter()
    col_totals = Counter()
    for sid in submission_ids:
        for row_label in row_values[sid]:
            row_totals[row_label] += 1
        for col_label in col_values[sid]:
            col_totals[col_label] += 1
        for row_label in row_values[sid]:
            for col_label in col_values[sid]:
                counts[(row_label, col_label)] += 1

    minimum = metric_rules.SUPPRESSION_MINIMUM
    cells = []
    for row_label in row_labels:
        for col_label in col_labels:
            count = counts.get((row_label, col_label), 0)
            suppressed = count < minimum
            row_total = row_totals.get(row_label, 0)
            col_total = col_totals.get(col_label, 0)
            cells.append({
                'row_label': row_label,
                'col_label': col_label,
                'count': None if suppressed else count,
                'row_pct': None if suppressed or not row_total else round(100 * count / row_total, 2),
                'col_pct': None if suppressed or not col_total else round(100 * count / col_total, 2),
                'suppressed': suppressed,
            })
    # Central disclosure service (C-8): verify cell suppression and drop
    # row/column totals that would let a suppressed cell be recovered by
    # subtraction from the disclosed cells of the same line.
    from app.surveys.services.disclosure import DisclosureContext, disclose_matrix
    disclosed = disclose_matrix(DisclosureContext(tenant_id=getattr(survey, 'tenant_id', '')), {
        'cells': cells,
        'row_totals': {label: row_totals.get(label, 0) for label in row_labels},
        'col_totals': {label: col_totals.get(label, 0) for label in col_labels},
    })
    return {
        'row_question': {'id': row_question.id, 'text': row_question.question_text, 'type': row_question.question_type},
        'col_question': {'id': col_question.id, 'text': col_question.question_text, 'type': col_question.question_type},
        'total_responses': total_responses,
        'denominators': {
            'responses': total_responses,
            'answered_row': answered_row,
            'answered_col': answered_col,
            'answered_both': answered_both,
        },
        'suppressed': any(cell['suppressed'] for cell in disclosed['cells']),
        'minimum_sample_size': minimum,
        'row_labels': row_labels,
        'col_labels': col_labels,
        'row_totals': disclosed['row_totals'],
        'col_totals': disclosed['col_totals'],
        'cells': disclosed['cells'],
    }


def responses_export(survey, params):
    """CSV export of explorer responses using the shared filter contract.

    Columns match the existing ``export`` contract (``response_id``,
    ``submitted_at``, one column per question and ``[codes]`` columns for
    questions with stable option ids). Display cells carry readable labels
    and are guarded against spreadsheet formula injection.
    """
    from rest_framework.exceptions import ValidationError

    kind = params.get('format', 'csv')
    if kind != 'csv':
        raise ValidationError('Supported format: csv.')
    all_questions = questions(survey)
    rows = []
    for submission in _apply_filters(survey, survey.submissions.all(), parse_filters(survey, params)).prefetch_related('answers').order_by('id'):
        by_question = {answer.question_id: answer for answer in submission.answers.all()}
        values = {qid: answer.answer_value for qid, answer in by_question.items()}
        ids = {qid: (answer.selected_option_ids or []) for qid, answer in by_question.items()}
        rows.append((submission, values, ids, by_question))
    coded = [q for q in all_questions if any(ids.get(q.id) for _, _, ids, _ in rows)]
    headers = (
        ['response_id', 'submitted_at']
        + [f'{q.id}: {q.question_text}' for q in all_questions]
        + [f'{q.id}: {q.question_text} [codes]' for q in coded]
    )

    def guard(value):
        text = str(value)
        return "'" + text if text.startswith(('=', '+', '-', '@')) else text

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    for submission, values, ids, by_question in rows:
        row = [submission.id, submission.submitted_at.isoformat()]
        for question in all_questions:
            raw = by_question.get(question.id)
            if raw is None:
                row.append('')
                continue
            items = _display_items(question, raw.answer_value, raw.selected_option_ids or [])
            if question.question_type == 'matrix':
                row.append('; '.join(items))
            elif question.question_type == 'ranking':
                row.append(' > '.join(items))
            else:
                row.append(', '.join(items))
        for question in coded:
            row.append(json.dumps(ids.get(question.id, []), ensure_ascii=False))
        writer.writerow([guard(value) for value in row])
    response = HttpResponse(
        bytes([239, 187, 191]) + output.getvalue().encode('utf-8'),
        content_type='text/csv; charset=utf-8',
    )
    response['Content-Disposition'] = f'attachment; filename="survey-{survey.id}-responses.csv"'
    response['Cache-Control'] = 'private, no-store'
    return response

def analytics(survey, params):
    from django.db.models import Min, Max
    from rest_framework.exceptions import ValidationError
    from app.surveys.services import metrics as metric_rules
    from app.surveys.services.disclosure import (
        DisclosureContext, can_disclose_number, check_filters, disclose_metric,
    )

    filters = parse_filters(survey, params)
    submissions = _apply_filters(survey, survey.submissions.all(), filters)
    all_questions = questions(survey)
    # Central disclosure service (C-8): every metric, trend, segment and
    # free-text insight below passes through the disclosure gate before it
    # is returned; a filter set that isolates a segment below the reporting
    # minimum additionally drops all free-text insights.
    ctx = DisclosureContext(tenant_id=getattr(survey, 'tenant_id', ''))
    isolated = check_filters(ctx, filters, submissions.count())['isolated']

    # Optional segment question: must be a single_choice/scale question of this survey.
    segment_question = None
    segment_param = params.get('segment')
    if segment_param not in (None, ''):
        try:
            segment_id = int(segment_param)
        except (TypeError, ValueError):
            raise ValidationError({'segment': 'Segment must be a question ID.'})
        segment_question = next(
            (q for q in all_questions if q.id == segment_id and q.question_type in ('single_choice', 'scale')),
            None,
        )
        if segment_question is None:
            raise ValidationError({'segment': 'Segment must be a single_choice or scale question of this survey.'})

    # Trend window: day buckets for a filtered range of at most 60 days, week buckets beyond.
    bounds = submissions.aggregate(first=Min('submitted_at'), last=Max('submitted_at'))
    if bounds['first'] and bounds['last'] and (bounds['last'].date() - bounds['first'].date()).days > 60:
        trend_bucket = 'week'
    else:
        trend_bucket = 'day'

    result = []
    metrics_summary = []
    segment_summary = []
    for q in all_questions:
        rows = list(q.answers.filter(submission__in=submissions).values_list('answer_value','selected_option_ids'))
        values = [value for value,_ in rows]
        by_id = dict(zip(q.option_ids, q.options))
        dist = Counter()
        with_ids = 0
        for value, ids in rows:
            items = value if isinstance(value,list) else [value]
            if ids and q.question_type in CHOICE_TYPES:
                with_ids += 1
                shown_items = [by_id.get(option_id, option_id) for option_id in ids]
                shown_items += [
                    display_choice(item) for item in items
                    if item == NONE_VALUE or isinstance(item,str) and item.startswith(OTHER_PREFIX)
                ]
            else:
                shown_items = [display_choice(item) for item in items]
            for shown in shown_items:
                dist[json.dumps(shown,ensure_ascii=False) if isinstance(shown,dict) else str(shown)] += 1
        item = {
            'id':q.id,
            'text':q.question_text,
            'type':q.question_type,
            'count':len(values),
            'answers_with_ids':with_ids,
            # Free-text answers are per-row content: below the reporting
            # minimum (or in an isolated filtered segment) the distribution
            # would quote answers verbatim, so it is omitted entirely.
            'distribution':{} if (q.question_type=='text' and (isolated or not can_disclose_number(ctx, len(values)))) else dict(dist),
            'options':[{'id': option_id, 'label': label} for label, option_id in zip(q.options, q.option_ids)],
        }
        nums = [v for v in values if isinstance(v,(float,int)) and not isinstance(v,bool)]
        if q.question_type=='text':
            stop={'the','and','a','an','to','of','in','is','it','for','on','with','this','that','از','به','در','و','که','این','را','با','برای','یک','است','هم','بود','من'}
            words=Counter(word.casefold() for value in values if isinstance(value,str) for word in re.findall(r'[^\W\d_]+',value,flags=re.UNICODE) if len(word)>1 and word.casefold() not in stop)
            if isolated or not can_disclose_number(ctx, len(values)):
                # Free-text keywords could isolate an individual answer in a
                # small or heavily filtered sample; show the omission only.
                item['text_insights']={'method':'keyword_frequency','keywords':[], 'omitted': True}
            else:
                item['text_insights']={'method':'keyword_frequency','keywords':[{'word':word,'count':count} for word,count in words.most_common(20)]}
        if nums and can_disclose_number(ctx, len(nums)): item['average'] = sum(nums)/len(nums)
        if q.question_type == 'nps' and nums and can_disclose_number(ctx, len(nums)): item['nps'] = 100*(sum(v>=9 for v in nums)-sum(v<=6 for v in nums))/len(nums)

        config = metric_rules.metric_config(q)
        if config:
            metric_rows = list(q.answers.filter(submission__in=submissions).values_list(
                'answer_value', 'submission_id', 'submission__submitted_at'))
            metric = metric_rules.metric_result(q, [value for value, _, _ in metric_rows])
            item['metric'] = metric
            if q.question_type == 'scale':
                positions = metric_rules.scale_positions(q)
                mapped_rows = [
                    (positions.get(value) if isinstance(value, str) else None, submission_id, submitted_at)
                    for value, submission_id, submitted_at in metric_rows
                ]
            else:
                mapped_rows = [(value, submission_id, submitted_at) for value, submission_id, submitted_at in metric_rows]
            pairs = [(submitted_at, [value]) for value, _, submitted_at in mapped_rows if submitted_at is not None]
            item['trend'] = [
                disclose_metric(ctx, row)
                for row in metric_rules.trend(
                    pairs, None, config['kind'], trend_bucket,
                    min=config['scale_min'], max=config['scale_max'],
                    direction=config['direction'] or 'higher_better',
                )
            ]
            metrics_summary.append({
                **disclose_metric(ctx, metric),
                'question_id': q.id,
                'text': q.question_text,
                'type': q.question_type,
            })
            if segment_question is not None:
                segment_answers = {
                    submission_id: display_choice(segment_value)
                    for submission_id, segment_value in segment_question.answers.filter(
                        submission__in=submissions).values_list('submission_id', 'answer_value')
                    if isinstance(segment_value, str)
                }
                grouped = {}
                for value, submission_id, _ in metric_rows:
                    if submission_id not in segment_answers:
                        continue
                    if isinstance(value, list) or value is None:
                        continue
                    grouped.setdefault(segment_answers[submission_id], []).append(value)
                labels = [label for label in segment_question.options if isinstance(label, str)]
                for label in grouped:
                    if label not in labels:
                        labels.append(label)
                groups = []
                for label in labels:
                    computed = metric_rules.metric_result(q, grouped.get(label, []))
                    groups.append({**disclose_metric(ctx, computed), 'label': label})
                segment_summary.append({
                    'question_id': q.id,
                    'text': q.question_text,
                    'kind': config['kind'],
                    'overall': disclose_metric(ctx, metric),
                    'items': groups,
                })
                item['segments'] = segment_summary[-1]

        result.append(item)
    payload = {
        'survey_id':survey.id,
        'revision':filters.get('revision', survey.published_revision),
        'available_revisions':sorted(
            set(survey.revisions.filter(published=True).values_list('number', flat=True))
            | set(survey.submissions.exclude(revision=None).order_by().values_list('revision', flat=True).distinct()),
            reverse=True,
        ),
        'total_responses':submissions.count(),
        'questions':result,
        'metrics': metrics_summary,
        'trend_bucket': trend_bucket,
        'minimum_sample_size': metric_rules.SUPPRESSION_MINIMUM,
    }
    if segment_question is not None:
        payload['segments'] = {
            'question_id': segment_question.id,
            'text': segment_question.question_text,
            'questions': segment_summary,
        }
    return payload


def metrics_export(survey, params):
    """CSV export of the configured metric summary and per-bucket trend rows.

    The first section has one row per configured metric question with the
    contract fields ``question_id,question_text,kind,direction,scale_min,
    scale_max,formula,sample_size,value,insufficient``. After a blank line, the
    second section lists trend buckets as ``question_id,bucket,value,n``.
    """
    from rest_framework.exceptions import ValidationError

    kind = params.get('format', 'csv')
    if kind != 'csv':
        raise ValidationError('Supported format: csv.')
    report = analytics(survey, params)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        'question_id', 'question_text', 'kind', 'direction', 'scale_min', 'scale_max',
        'formula', 'sample_size', 'value', 'insufficient',
    ])
    for metric in report['metrics']:
        writer.writerow([
            metric['question_id'], metric['text'], metric['kind'], metric.get('direction') or '',
            metric['scale_min'], metric['scale_max'], metric['formula'], metric['sample_size'],
            '' if metric.get('value') is None else metric['value'], metric['insufficient'],
        ])
    writer.writerow([])
    writer.writerow(['question_id', 'bucket', 'value', 'n'])
    for item in report['questions']:
        for row in item.get('trend', []):
            writer.writerow([item['id'], row['bucket'], '' if row['value'] is None else row['value'], row['n']])
    safe = '\n'.join(
        "'" + line if line.startswith(('=', '+', '-', '@')) else line
        for line in output.getvalue().split('\n')
    )
    response = HttpResponse(bytes([239,187,191]) + safe.encode('utf-8'), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="survey-{survey.id}-metrics.csv"'
    response['Cache-Control'] = 'private, no-store'
    return response

def funnel(survey, params=None):
    from django.db.models import Q
    from django.utils import timezone
    from app.surveys.models import Answer, ResponseSession

    now = timezone.now()
    sessions = ResponseSession.objects.filter(survey=survey)
    submissions = survey.submissions.all()
    revision = parse_filters(survey, params).get('revision') if params else None
    if revision is not None:
        sessions = sessions.filter(revision=revision)
        submissions = submissions.filter(revision=revision)
    non_test = sessions.filter(is_test=False)
    session_response_ids = {
        value for value in sessions.values_list('response_id', flat=True) if value is not None
    }
    test_ids = list(sessions.filter(is_test=True).values_list('response_id', flat=True))
    legacy = submissions.count() - (
        submissions.filter(response_id__in=session_response_ids).count() if session_response_ids else 0
    )
    completed_qs = (
        submissions.filter(Q(response_id__isnull=True) | ~Q(response_id__in=test_ids))
        if test_ids else submissions
    )
    started = non_test.count() + legacy
    completed = completed_qs.count()
    partial = non_test.filter(status='partial', expires_at__gt=now).count()
    expired = non_test.filter(status='partial', expires_at__lte=now).count()
    abandoned = non_test.filter(Q(status='abandoned') | Q(status='partial', expires_at__lte=now)).count()

    answered = Counter()
    for answers in non_test.filter(status='partial', expires_at__gt=now).values_list('answers', flat=True):
        if isinstance(answers, dict):
            for key in answers:
                try:
                    question_id = int(key)
                except (TypeError, ValueError):
                    continue
                answered[question_id] += 1
    for question_id in Answer.objects.filter(submission__in=completed_qs).values_list('question_id', flat=True):
        answered[question_id] += 1

    return {
        'started': started,
        'partial': partial,
        'completed': completed,
        'abandoned': abandoned,
        'expired': expired,
        'conversion_rate': completed / started if started else 0,
        'questions': [
            {
                'id': q.id,
                'text': q.question_text,
                'drop_off': max(0, started - answered.get(q.id, 0)),
            }
            for q in questions(survey)
        ],
    }


def export(survey,params):
    kind = params.get('format','csv')
    if kind == 'summary':
        from .report_brand import report_brand

        report = analytics(survey, params)
        report['brand'] = report_brand(survey)
        selected = params.get('widgets')
        if selected is not None:
            from rest_framework.exceptions import ValidationError
            if len(selected) > 4000 or (selected and not re.fullmatch(r'\d+(?:,\d+)*', selected)):
                raise ValidationError({'widgets': 'Use comma-separated question IDs.'})
            question_ids = set(selected.split(','))
            report['questions'] = [item for item in report['questions'] if str(item['id']) in question_ids]
        response = JsonResponse(report, json_dumps_params={'ensure_ascii': False})
        response['Content-Disposition'] = f'attachment; filename="survey-{survey.pk}-summary.json"'
        response['Cache-Control'] = 'private, no-store'
        return response
    locale = params.get('locale')
    if locale in (None, ''):
        locale = None
    elif locale not in ('fa', 'en', 'fr'):
        from rest_framework.exceptions import ValidationError
        raise ValidationError({'locale': 'Locale must be fa, en or fr.'})
    qs = questions(survey)
    selection = filtered(survey, params)
    entries = []
    if kind != 'dictionary':
        selection = selection.prefetch_related('answers')
    for submission in (() if kind == 'dictionary' else selection):
        answers = list(submission.answers.all())
        values = {a.question_id:a.answer_value for a in answers}
        ids = {a.question_id:(a.selected_option_ids or []) for a in answers}
        entries.append((submission, values, ids))
    coded = [q for q in qs if any(ids.get(q.id) for _, _, ids in entries)]

    def translated_fields(obj):
        if not locale:
            return {}
        translations = getattr(obj, 'translations', None)
        if not isinstance(translations, dict):
            return {}
        fields = translations.get(locale)
        return fields if isinstance(fields, dict) else {}

    def localized_text(obj, field, original):
        if not locale:
            return original
        value = translated_fields(obj).get(field)
        return value.strip() if isinstance(value, str) and value.strip() else original

    def option_label_map(question):
        if not locale:
            return {}
        options = question.options if isinstance(question.options, list) else []
        option_ids = question.option_ids if isinstance(question.option_ids, list) else []
        translations = question.option_translations if isinstance(question.option_translations, dict) else {}
        mapping = {}
        for index, label in enumerate(options):
            if index >= len(option_ids):
                continue
            fields = translations.get(option_ids[index])
            value = fields.get(locale) if isinstance(fields, dict) else None
            if isinstance(value, str) and value.strip():
                mapping[label] = value.strip()
                mapping[option_ids[index]] = value.strip()
        return mapping

    def localize_scalar(question, value):
        if not locale or not isinstance(value, str):
            return value
        if value == NONE_VALUE or value.startswith(OTHER_PREFIX):
            return value
        return option_label_map(question).get(value, value)

    def localize_value(question, value):
        if not locale:
            return value
        if isinstance(value, list):
            return [localize_scalar(question, item) for item in value]
        if isinstance(value, dict) and question.question_type == 'matrix':
            fields = translated_fields(question)
            rules = question.validation_rules if isinstance(question.validation_rules, dict) else {}
            def axis(prefix, labels):
                result = {}
                for label in labels or []:
                    translated = fields.get(f'matrix_{prefix}_{label}')
                    result[label] = (
                        translated.strip()
                        if isinstance(translated, str) and translated.strip() else label
                    )
                return result
            rows_map = axis('rows', rules.get('rows'))
            columns_map = axis('columns', rules.get('columns'))
            return {
                rows_map.get(row, row): columns_map.get(column, column)
                for row, column in value.items()
            }
        return localize_scalar(question, value)

    if kind in ('json', 'dictionary'):
        data = {
            'survey_id': survey.pk,
            'title': localized_text(survey, 'title', survey.title),
            'locale': locale,
            'questions': [
                {
                    'id': q.pk,
                    'question': localized_text(q, 'question_text', q.question_text),
                    'type': q.question_type,
                    'required': q.is_required,
                    'options': [
                        {'id': q.option_ids[index] if index < len(q.option_ids) else None,
                         'label': localize_scalar(q, option)}
                        for index, option in enumerate(q.options)
                    ],
                }
                for q in qs
            ],
        }
        if kind == 'json':
            data['responses'] = [
                {
                    'response_id': submission.pk,
                    'submitted_at': submission.submitted_at.isoformat(),
                    'revision': submission.revision,
                    'answers': {
                        str(q.pk): {'value': display_choice(localize_value(q, values[q.pk])),
                                    'option_ids': ids.get(q.pk, [])}
                        for q in qs if q.pk in values
                    },
                }
                for submission, values, ids in entries
            ]
        response = JsonResponse(data, json_dumps_params={'ensure_ascii': False})
        name = f'survey-{survey.pk}' + ('-dictionary' if kind == 'dictionary' else '')
        response['Content-Disposition'] = f'attachment; filename="{name}.json"'
        response['Cache-Control'] = 'private, no-store'
        return response

    headers = (
        ['response_id','submitted_at']
        + [f'{q.id}: {localized_text(q, "question_text", q.question_text)}' for q in qs]
        + [f'{q.id}: {localized_text(q, "question_text", q.question_text)} [codes]' for q in coded]
    )
    rows = [
        [submission.id,submission.submitted_at.isoformat()]
        + [json.dumps(display_choice(localize_value(q, values.get(q.id,''))),ensure_ascii=False) for q in qs]
        + [json.dumps(ids.get(q.id,[]),ensure_ascii=False) for q in coded]
        for submission, values, ids in entries
    ]
    if kind == 'xlsx':
        from openpyxl import Workbook
        book=Workbook();sheet=book.active;sheet.title='Responses';sheet.append(headers)
        for row in rows: sheet.append(row)
        for row in sheet:
            for cell in row:
                if isinstance(cell.value,str) and cell.value.startswith(('=','+','-','@')): cell.data_type='s'
        output=io.BytesIO();book.save(output)
        response=HttpResponse(output.getvalue(),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    elif kind == 'pdf':
        from reportlab.pdfgen import canvas
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from pathlib import Path
        import arabic_reshaper
        from bidi.algorithm import get_display
        pdfmetrics.registerFont(TTFont('NotoArabic',str(Path(__file__).resolve().parent.parent/'assets'/'NotoSansArabic.ttf')))
        output=io.BytesIO();pdf=canvas.Canvas(output,pagesize=(595,842));y=780;page=1
        def arabic(text): return bool(re.search(r'[\u0600-\u06ff\ufb50-\ufeff]',text))
        def font(char): return 'NotoArabic' if arabic(char) else 'Helvetica'
        def visual(text):
            text=re.sub(r'\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?',lambda match: chr(8234)+match.group(0)+chr(8236),str(text))
            return get_display(arabic_reshaper.reshape(text))
        def width(text,size): return sum(pdfmetrics.stringWidth(c,font(c),size) for c in visual(text))
        def footer():
            pdf.setFont('Helvetica',9);pdf.setFillColorRGB(.4,.4,.4);pdf.drawRightString(550,25,f'{page}');pdf.setFillColorRGB(0,0,0)
        def line(text,size=11):
            nonlocal y,page
            if y<55:
                footer();pdf.showPage();page+=1;y=780
            prepared=visual(text);x=550-width(text,size)
            for char in prepared:
                family=font(char);pdf.setFont(family,size);pdf.drawString(x,y,char);x+=pdfmetrics.stringWidth(char,family,size)
            y-=size+9
        def paragraph(text,size=11):
            words=str(text).split();current=''
            for word in words:
                candidate=(current+' '+word).strip()
                if current and width(candidate,size)>505: line(current,size);current=word
                else: current=candidate
            if current: line(current,size)
        def answer(value):
            value = display_choice(value)
            if value is True: return 'بله'
            if value is False: return 'خیر'
            if isinstance(value,list): return '، '.join(str(v) for v in value)
            if isinstance(value,dict): return '؛ '.join(f'{k}: {v}' for k,v in value.items())
            return str(value)
        paragraph(localized_text(survey, 'title', survey.title),18)
        paragraph('گزارش پاسخ‌های پرسشنامه',13)
        paragraph('تعداد پاسخ‌ها: '+str(len(rows)))
        from django.utils import timezone
        paragraph('تاریخ گزارش به وقت UTC: '+timezone.now().strftime('%Y-%m-%d'))
        y-=10
        report=analytics(survey,params)
        by_id={q.id:q for q in qs}
        for item in report['questions']:
            question=by_id.get(item['id'])
            paragraph(localized_text(question, 'question_text', item['text']) if question else item['text'],13)
            paragraph('تعداد پاسخ: '+str(item['count']))
            if 'average' in item: paragraph('میانگین: '+str(round(item['average'],2)))
            if 'nps' in item: paragraph('NPS: '+str(round(item['nps'],2)))
            for value,count in item['distribution'].items():
                if locale and question:
                    value=option_label_map(question).get(value,value)
                value='بله' if value=='True' else 'خیر' if value=='False' else value
                paragraph(value+' — '+str(count))
            y-=8
        paragraph('جزئیات پاسخ‌ها',14)
        for submission, values, ids in entries:
            paragraph('پاسخ شماره '+str(submission.id)+' | '+submission.submitted_at.strftime('%Y-%m-%d %H:%M')+' UTC',12)
            for q in qs:
                if q.id in values:
                    text = localized_text(q, 'question_text', q.question_text)+': '+answer(localize_value(q, values[q.id]))
                    if ids.get(q.id): text += ' [codes: '+', '.join(map(str,ids[q.id]))+']'
                    paragraph(text)
            y-=8
        footer();pdf.save();response=HttpResponse(output.getvalue(),content_type='application/pdf')
    elif kind == 'csv':
        output=io.StringIO();writer=csv.writer(output);writer.writerow(headers)
        for row in rows: writer.writerow(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v for v in row])
        response=HttpResponse(bytes([239,187,191])+output.getvalue().encode('utf-8'),content_type='text/csv; charset=utf-8')
    else:
        from rest_framework.exceptions import ValidationError
        raise ValidationError('Supported formats: csv, xlsx, pdf, json, dictionary.')
    response['Content-Disposition']=f'attachment; filename="survey-{survey.id}.{kind}"'
    response['Cache-Control'] = 'private, no-store'
    return response
