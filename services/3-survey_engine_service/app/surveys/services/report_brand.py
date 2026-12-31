import re

from rest_framework.exceptions import ValidationError


def validate_report_brand(data):
    fields = {'name', 'subtitle', 'accent'}
    if not isinstance(data, dict) or data.keys() - fields:
        raise ValidationError({'brand': 'Use name, subtitle and accent.'})
    result = {}
    for field, limit in (('name', 80), ('subtitle', 200)):
        value = data.get(field, '')
        if not isinstance(value, str) or len(value) > limit or (value and not value.isprintable()):
            raise ValidationError({field: f'Enter up to {limit} characters on one line.'})
        result[field] = value.strip()
    accent = data.get('accent', '#5A427A')
    if not isinstance(accent, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', accent):
        raise ValidationError({'accent': 'Enter a six-digit hex color.'})
    result['accent'] = accent.upper()
    return result


def report_brand(survey):
    try:
        return validate_report_brand(survey.settings.get('report_brand', {}))
    except ValidationError:
        return validate_report_brand({})
