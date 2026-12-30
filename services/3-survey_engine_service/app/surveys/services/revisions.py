"""Explicit survey revisions, snapshots and optimistic write protection."""
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError


class RevisionConflict(APIException):
    status_code = 409
    default_detail = 'The survey changed since it was loaded.'
    default_code = 'revision_conflict'

    def __init__(self, expected, current, published):
        self.detail = {
            'code': 'revision_conflict',
            'detail': 'The survey changed since it was loaded.',
            'expected': expected,
            'current': current,
            'published_revision': published,
        }


def expected_revision(request):
    header = request.headers.get('If-Match')
    if header is not None:
        value = header.strip()
        if value.startswith('W/'):
            value = value[2:].strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        if value == '*':
            return None
        if not value.isdigit():
            raise ValidationError({'expected_revision': 'Provide a whole revision number.'})
        return int(value)
    data = request.data if hasattr(request, 'data') else None
    value = data.get('expected_revision') if isinstance(data, dict) else None
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValidationError({'expected_revision': 'Provide a whole revision number.'})
    return value


def check_revision(survey, expected):
    if expected is not None and expected != survey.revision:
        raise RevisionConflict(expected, survey.revision, survey.published_revision)


def bump(survey):
    """Increment revision and updated_at; call inside the write transaction."""
    from app.surveys.models import Survey
    now = timezone.now()
    Survey.objects.filter(pk=survey.pk).update(revision=F('revision') + 1, updated_at=now)
    survey.revision = (survey.revision or 0) + 1
    survey.updated_at = now
    return survey.revision


def snapshot(survey):
    """Deterministic full structure of a survey for an immutable revision."""
    return {
        'title': survey.title,
        'description': survey.description,
        'settings': survey.settings,
        'translations': survey.translations,
        'sections': [
            {
                'title': section.title,
                'description': section.description,
                'translations': section.translations,
                'order': section.order,
                'questions': [
                    {
                        'id': q.id,
                        'question_text': q.question_text,
                        'question_html': q.question_html,
                        'question_type': q.question_type,
                        'is_required': q.is_required,
                        'order': q.order,
                        'options': q.options,
                        'option_ids': q.option_ids,
                        'option_translations': q.option_translations,
                        'validation_rules': q.validation_rules,
                        'translations': q.translations,
                    }
                    for q in section.questions.order_by('order', 'id')
                ],
            }
            for section in survey.sections.order_by('order', 'id')
        ],
    }
