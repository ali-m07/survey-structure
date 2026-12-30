"""Publication checks for authored survey translations."""
from rest_framework.exceptions import ValidationError

TRANSLATION_LOCALES = ('fa', 'en', 'fr')
MISSING_TRANSLATION_LIMIT = 50


def validate_required_languages(settings):
    """Return the validated ``required_languages`` list from survey settings.

    An absent setting keeps the legacy behaviour (no requirements). A present
    setting must be a list of unique languages from ``fa``, ``en`` and ``fr``.
    """
    if not isinstance(settings, dict) or 'required_languages' not in settings:
        return []
    value = settings.get('required_languages')
    if (
        not isinstance(value, list)
        or len(value) > len(TRANSLATION_LOCALES)
        or any(not isinstance(item, str) or item not in TRANSLATION_LOCALES for item in value)
        or len(set(value)) != len(value)
    ):
        raise ValidationError({
            'required_languages': 'Use a list of unique languages from fa, en and fr.'
        })
    return value


def _filled(value):
    return isinstance(value, str) and value.strip() != ''


def _fields(translations, locale):
    if not isinstance(translations, dict):
        return {}
    fields = translations.get(locale)
    return fields if isinstance(fields, dict) else {}


def missing_translations(survey, locales, limit=MISSING_TRANSLATION_LIMIT):
    """Return ``(missing, total)`` for every translatable field and locale.

    Each missing entry carries the locale, a key matching the translation
    workbook (``survey.1.title``, ``question.5.question_text``,
    ``question.5.<option_id>``, ``question.5.matrix_rows_<label>``), its kind
    and the original text. The returned list is capped at ``limit`` items while
    ``total`` counts every gap.
    """
    from app.surveys.models import Question

    missing = []
    total = 0

    def record(locale, key, kind, original):
        nonlocal total
        total += 1
        if len(missing) < limit:
            missing.append({
                'locale': locale, 'key': key, 'kind': kind, 'original': original,
            })

    sections = list(survey.sections.order_by('order', 'pk'))
    questions = list(Question.objects.filter(section__survey=survey).order_by('order', 'pk'))
    for locale in locales:
        survey_fields = _fields(survey.translations, locale)
        if survey.title and not _filled(survey_fields.get('title')):
            record(locale, f'survey.{survey.pk}.title', 'title', survey.title)
        if survey.description and not _filled(survey_fields.get('description')):
            record(locale, f'survey.{survey.pk}.description', 'description', survey.description)
        for section in sections:
            section_fields = _fields(section.translations, locale)
            if section.title and not _filled(section_fields.get('title')):
                record(locale, f'section.{section.pk}.title', 'title', section.title)
            if section.description and not _filled(section_fields.get('description')):
                record(locale, f'section.{section.pk}.description', 'description', section.description)
        for question in questions:
            question_fields = _fields(question.translations, locale)
            if question.question_text and not _filled(question_fields.get('question_text')):
                record(
                    locale, f'question.{question.pk}.question_text', 'question_text',
                    question.question_text,
                )
            if question.question_html and not _filled(question_fields.get('question_html')):
                record(
                    locale, f'question.{question.pk}.question_html', 'question_html',
                    question.question_html,
                )
            options = question.options if isinstance(question.options, list) else []
            option_ids = question.option_ids if isinstance(question.option_ids, list) else []
            option_translations = (
                question.option_translations
                if isinstance(question.option_translations, dict) else {}
            )
            for index, label in enumerate(options):
                option_id = option_ids[index] if index < len(option_ids) else None
                if option_id:
                    option_fields = option_translations.get(option_id)
                    translated = option_fields.get(locale, '') if isinstance(option_fields, dict) else ''
                    key = f'question.{question.pk}.{option_id}'
                else:
                    translated = ''
                    key = f'question.{question.pk}.option.{index}'
                if not _filled(translated):
                    record(locale, key, 'option', label)
            rules = question.validation_rules if isinstance(question.validation_rules, dict) else {}
            for axis in ('rows', 'columns'):
                for label in rules.get(axis, []) or []:
                    key = f'matrix_{axis}_{label}'
                    if not _filled(question_fields.get(key)):
                        record(locale, f'question.{question.pk}.{key}', 'option', label)
    return missing, total
