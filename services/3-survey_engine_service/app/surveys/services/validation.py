from datetime import date
import re
import math
from django.core.validators import validate_email
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError
from .choices import valid_choice, NONE_VALUE, validate_options

SUPPORTED = {'text','single_choice','multiple_choice','rating','scale','matrix','ranking','date','number','email','boolean','nps'}
OPERATORS = {'equals','not_equals','contains','greater_than','less_than','answered'}

def ordered_questions(survey):
    return list(survey.sections.order_by('order','id').prefetch_related('questions').all())

def questions(survey):
    return [q for section in ordered_questions(survey) for q in section.questions.order_by('order','id')]

# Process-local cache of published survey structures (X-16). Published
# structures are immutable: every authoring path guards with editable(survey)
# (apis/access.py), which refuses any change while status != 'draft', and
# publishing creates a new published_revision. Keying the cache by
# (survey pk, published_revision) therefore needs no explicit invalidation:
# a publish bumps the revision and the next submit populates a fresh entry.
# Only the public read paths use this (cached_questions); admin/authoring
# paths keep the uncached questions() so drafts always hit the database.
# The cache is disabled under DEBUG and for the whole test process: Django's
# test runner forces settings.DEBUG=False (DiscoverRunner passes
# debug_mode=False to setup_test_environment), so DEBUG alone cannot keep
# the cache out of the suite; setup_test_environment marks the process via
# django.test.utils._TestState.saved_data for the duration of a run, and
# test-database rollbacks reuse primary keys, which would otherwise let one
# test resurrect a previous test's stale cache entry. Size-capped, no
# dependencies.
_STRUCTURE_CACHE_MAX = 64
_structure_cache = {}

def _in_test_environment():
    try:
        from django.test.utils import _TestState
    except ImportError:  # pragma: no cover - django.test is always available
        return False
    return hasattr(_TestState, 'saved_data')

def _cache_enabled():
    from django.conf import settings
    if getattr(settings, 'DEBUG', False):
        return False
    return not _in_test_environment()

def cached_questions(survey):
    """questions() for an immutable published structure, cached per process.

    Same result as questions(survey): the ordered Question instances of the
    survey. Safe only because the submit path validates against the published
    revision and published structures never mutate; see the module notes above.
    """
    if not _cache_enabled() or survey.published_revision is None:
        return questions(survey)
    key = (survey.pk, survey.published_revision)
    cached = _structure_cache.get(key)
    if cached is None:
        cached = questions(survey)
        if len(_structure_cache) >= _STRUCTURE_CACHE_MAX:
            _structure_cache.clear()
        _structure_cache[key] = cached
    return cached

from .logic import matches, path, validate_flow

def validate_presentation(kind, rules):
    if "option_columns" in rules:
        columns = rules["option_columns"]
        if (kind not in ("single_choice", "multiple_choice", "scale")
                or type(columns) is not int or columns not in (1, 2)):
            raise ValidationError({"option_columns": "Choose one or two columns for choice or scale questions."})
    if "presentation" in rules and (kind != "single_choice" or rules["presentation"] != "dropdown"):
        raise ValidationError({"presentation": "Dropdown presentation requires a single-choice question."})


def validate_structure(survey):
    qs = questions(survey)
    if not qs:
        raise ValidationError('Add at least one question.')
    positions = {q.id:i for i,q in enumerate(qs)}
    for q in qs:
        if q.question_type == 'file_upload':
            from .settings_validation import partial_settings
            from .uploads import enabled
            if not enabled() or survey.settings.get('anonymous') or not partial_settings(survey.settings)['enabled']:
                raise ValidationError('File questions require private storage, scanning and linked sessions.')
            if survey.settings.get('offline'):
                raise ValidationError('File questions are online only.')
        elif q.question_type not in SUPPORTED:
            raise ValidationError(f'Unsupported question type: {q.question_type}')
        rules = q.validation_rules
        if not isinstance(rules, dict) or not isinstance(q.options, list):
            raise ValidationError('Question settings must be an object and options an array.')
        validate_presentation(q.question_type, rules)
        validate_options(q.question_type, rules, q.options)
        from .metrics import validate_metric
        validate_metric(q.question_type, rules)
        if any(not isinstance(v,str) for v in q.options):
            raise ValidationError('Options must be strings.')
        for key in ('min','max','min_length','max_length','min_choices','max_choices'):
            if key in rules and (isinstance(rules[key],bool) or not isinstance(rules[key],(int,float)) or not math.isfinite(rules[key])):
                raise ValidationError('Numeric bounds must be numbers.')
        if not isinstance(rules.get('jump_to',{}),dict) or not isinstance(rules.get('display_if',{}),dict):
            raise ValidationError('Conditions and branches must be objects.')
        for key in ('rows','columns'):
            if key in rules and (not isinstance(rules[key],list) or any(not isinstance(v,str) for v in rules[key])):
                raise ValidationError('Matrix rows and columns must be arrays of text.')
        if q.question_type in ('single_choice','multiple_choice','ranking','scale') and (not q.options or any(not v.strip() for v in q.options) or len(q.options) != len(set(q.options))):
            raise ValidationError('Choice options must be nonempty and unique.')
        if q.question_type == 'multiple_choice' and rules.get('max_choices', len(q.options) + int(bool(rules.get('allow_other')))) > len(q.options) + int(bool(rules.get('allow_other'))):
            raise ValidationError('Maximum choices exceed the available options.')
        if q.question_type == 'matrix' and (not rules.get('rows') or not (rules.get('columns') or q.options)):
            raise ValidationError('Matrix requires rows and columns.')
        for low, high in [('min','max'),('min_length','max_length'),('min_choices','max_choices')]:
            if low in rules and high in rules and rules[low] > rules[high]: raise ValidationError('Minimum must not exceed maximum.')
        for key in ('min_length','max_length','min_choices','max_choices'):
            if key in rules and (int(rules[key]) != rules[key] or rules[key] < 0): raise ValidationError('Count limits must be nonnegative integers.')
        if q.question_type == 'rating' and (rules.get('max',5) > 100 or rules.get('min',1) < 0): raise ValidationError('Rating bounds must be between 0 and 100.')
        for reference in re.findall(r'\{\{(\d+)\}\}',q.question_text + getattr(q, 'question_html', '')):
            source=int(reference)
            if source not in positions or positions[source]>=positions[q.id]: raise ValidationError('Answer piping must refer to earlier questions.')
        if rules.get('jump_to') and q.question_type not in ('single_choice','scale','boolean','number','rating','nps','date','text','email'): raise ValidationError('Branch triggers require scalar answers.')
        for target in rules.get('jump_to', {}).values():
            if not isinstance(target,int) or isinstance(target,bool) or target not in positions or positions[target] <= positions[q.id]:
                raise ValidationError('Branch targets must refer to a later question.')
    if survey.starts_at and survey.ends_at and survey.ends_at <= survey.starts_at:
        raise ValidationError('End date must be after start date.')

    validate_flow(qs)

def active_questions(survey, values):
    return list(path(questions(survey), values))

def validate_value(q, value):
    kind, rules = q.question_type, q.validation_rules
    empty = value is None or value == '' or value == [] or value == {}
    if empty:
        if q.is_required: raise ValidationError('An answer is required.')
        return
    if kind == 'file_upload':
        from .uploads import require_enabled, upload_id
        require_enabled()
        upload_id(value)
        return
    if kind in ('text','email','date'):
        if not isinstance(value,str): raise ValidationError('Expected text.')
        if len(value) < rules.get('min_length',0) or len(value) > rules.get('max_length',100000): raise ValidationError('Invalid text length.')
        if kind == 'email':
            try: validate_email(value)
            except DjangoValidationError: raise ValidationError('Invalid email address.')
        if kind == 'date':
            try: date.fromisoformat(value)
            except ValueError: raise ValidationError('Invalid ISO date.')
    elif kind in ('number','rating','nps'):
        if isinstance(value,bool) or not isinstance(value,(int,float)): raise ValidationError('Expected a number.')
        low, high = (0,10) if kind == 'nps' else (rules.get('min',1 if kind in ('rating','scale') else -1e100),rules.get('max',5 if kind in ('rating','scale') else 1e100))
        if not low <= value <= high or kind == 'nps' and int(value) != value: raise ValidationError('Number is outside the allowed range.')
    elif kind == 'boolean':
        if not isinstance(value,bool): raise ValidationError('Expected true or false.')
    elif kind in ('single_choice','scale'):
        if not valid_choice(value, q.options, rules): raise ValidationError('Unknown option.')
    elif kind in ('multiple_choice','ranking'):
        if not isinstance(value,list) or any(not isinstance(v,str) for v in value) or len(value)!=len(set(value)) or any(not valid_choice(v, q.options, rules) for v in value): raise ValidationError('Invalid selected options.')
        if NONE_VALUE in value and value != [NONE_VALUE]: raise ValidationError('None of the above must be selected by itself.')
        if kind == 'ranking' and set(value)!=set(q.options): raise ValidationError('Rank all options exactly once.')
        if kind == 'multiple_choice' and NONE_VALUE not in value and not rules.get('min_choices',0) <= len(value) <= rules.get('max_choices',len(q.options) + int(bool(rules.get('allow_other')))): raise ValidationError('Invalid number of selections.')
    elif kind == 'matrix':
        rows, columns = rules.get('rows',[]),rules.get('columns') or q.options
        if not isinstance(value,dict) or any(k not in rows or v not in columns for k,v in value.items()) or q.is_required and set(value)!=set(rows): raise ValidationError('Invalid matrix answers.')
    else: raise ValidationError('Unsupported question type.')
