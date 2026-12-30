"""Organization question bank: reusable question blocks with search, favorites,
archiving and atomic insertion into a survey draft."""
import copy
import re

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from app.surveys.models import Question, QuestionBankFavorite, QuestionBankItem, Section
from app.surveys.services.choices import option_ids as create_option_ids
from app.surveys.services.logic import remap_logic
from app.surveys.services.rich_content import remap_question_piping, sanitize_question_html
from app.surveys.services.validation import validate_structure
from app.surveys.services import bank_gallery
from .access import allowed_surveys, audit, editable, organization_member, require_org_permission, require_permission, tenant
from .serializers import QuestionSerializer, SurveySerializer

MAX_QUESTIONS = 50
MAX_TAGS = 20
MAX_TAG_LENGTH = 40
ALLOWED_QUESTION_FIELDS = {
    'question_text', 'question_html', 'question_type', 'is_required',
    'options', 'validation_rules', 'translations', 'option_translations',
}
PAGE_SIZE = 20


def _validate_questions(raw, request, *, strict_references=False):
    """Validate and normalize a list of question dicts.

    Question text/HTML and validation rules may reference local placeholder ids
    1..N. When ``strict_references`` is true (insert time), every reference must
    point at one of those placeholders so the insert can remap it to a newly
    allocated question id. Bank items may be saved with external references;
    those are rejected at insert time with an explanation.
    """
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_QUESTIONS:
        raise ValidationError({'questions': f'Provide between 1 and {MAX_QUESTIONS} questions.'})
    prepared = []
    placeholders = set(range(1, len(raw) + 1))
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or set(item) - ALLOWED_QUESTION_FIELDS:
            raise ValidationError({'questions': {index: 'Expected a question object with supported fields.'}})
        if not isinstance(item.get('question_text'), str) or not item['question_text'].strip():
            raise ValidationError({'questions': {index: 'A plain question label is required.'}})
        if 'is_required' in item and not isinstance(item['is_required'], bool):
            raise ValidationError({'questions': {index: 'Required must be true or false.'}})
        if 'question_html' in item and not isinstance(item['question_html'], str):
            raise ValidationError({'questions': {index: 'HTML content must be text.'}})
        if strict_references:
            for ref in re.findall(r'\{\{(\d+)\}\}', item.get('question_text', '') + item.get('question_html', '')):
                if int(ref) not in placeholders:
                    raise ValidationError({'questions': {index: f'Unknown question reference {{{{{ref}}}}}: no question with that placeholder id exists in this block.'}})
            rules = item.get('validation_rules') or {}
            if isinstance(rules, dict):
                for ref in _rule_references(rules):
                    if ref not in placeholders:
                        raise ValidationError({'questions': {index: f'Unknown question reference {ref}: no question with that placeholder id exists in this block.'}})
        # Normalize a copy so the serializer can validate options/rules.
        candidate = {k: copy.deepcopy(item[k]) for k in item if k in (
            'question_text', 'question_html', 'question_type', 'is_required',
            'options', 'validation_rules', 'translations', 'option_translations',
        )}
        candidate.setdefault('question_type', 'text')
        candidate.setdefault('options', [])
        candidate.setdefault('validation_rules', {})
        candidate.setdefault('is_required', False)
        candidate.setdefault('question_html', '')
        candidate['question_html'] = sanitize_question_html(candidate['question_html'])
        prepared.append(candidate)
    return prepared


def _rule_references(rules):
    """Yield question ids referenced by condition/branch rules."""
    refs = []
    def walk(node):
        if not isinstance(node, dict):
            return
        if 'question' in node and type(node['question']) is int:
            refs.append(node['question'])
        for group in ('all', 'any'):
            if group in node and isinstance(node[group], list):
                for child in node[group]:
                    walk(child)
    for key in ('display_if', 'page_if'):
        if rules.get(key):
            walk(rules[key])
    for route in rules.get('routes', []) or []:
        if isinstance(route, dict):
            walk(route.get('when'))
            if type(route.get('target')) is int:
                refs.append(route['target'])
    for target in (rules.get('jump_to') or {}).values():
        if type(target) is int:
            refs.append(target)
    return refs


def _validate_with_serializer(questions, section_id, request):
    """Run QuestionSerializer over each question to enforce type/option rules."""
    valid = []
    for index, item in enumerate(questions):
        data = {
            **item,
            'section': section_id,
            'order': index,
        }
        serializer = QuestionSerializer(data=data, context={'request': request})
        if not serializer.is_valid():
            raise ValidationError({'questions': {index: serializer.errors}})
        valid.append(serializer)
    return valid


def _validate_question_bank_payload(data, request, *, partial=False):
    allowed = {'title', 'description', 'category', 'tags', 'language', 'questions'}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValidationError('Expected an object with title, description, category, tags, language and questions.')
    result = {}
    if 'title' in data or not partial:
        title = data.get('title')
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 255:
            raise ValidationError({'title': 'Title must be 1 to 255 characters.'})
        result['title'] = title.strip()
    if 'description' in data or not partial:
        description = data.get('description', '')
        if not isinstance(description, str) or len(description) > 4000:
            raise ValidationError({'description': 'Description must be text up to 4000 characters.'})
        result['description'] = description.strip()
    if 'category' in data or not partial:
        category = data.get('category', 'custom')
        if category not in dict(QuestionBankItem.CATEGORY_CHOICES):
            raise ValidationError({'category': 'Unsupported category.'})
        result['category'] = category
    if 'language' in data or not partial:
        language = data.get('language', 'fa')
        if language not in dict(QuestionBankItem.LANGUAGES):
            raise ValidationError({'language': 'Language must be fa, en or fr.'})
        result['language'] = language
    if 'tags' in data or not partial:
        tags = data.get('tags', [])
        if not isinstance(tags, list) or len(tags) > MAX_TAGS:
            raise ValidationError({'tags': f'Provide up to {MAX_TAGS} tags.'})
        cleaned = []
        for tag in tags:
            if not isinstance(tag, str) or not tag.strip() or len(tag.strip()) > MAX_TAG_LENGTH:
                raise ValidationError({'tags': f'Each tag must be 1 to {MAX_TAG_LENGTH} characters.'})
            cleaned.append(tag.strip())
        if len(set(cleaned)) != len(cleaned):
            raise ValidationError({'tags': 'Tags must be unique.'})
        result['tags'] = cleaned
    if 'questions' in data or not partial:
        questions = data.get('questions')
        if questions is None:
            raise ValidationError({'questions': 'Provide a list of questions.'})
        result['questions'] = _validate_questions(questions, request)
        _validate_question_definitions(result['questions'], request)
    return result


def _validate_question_definitions(questions, request):
    """Validate question type, options, rules and translations independently of a section."""
    from app.surveys.services.validation import SUPPORTED, validate_presentation
    from app.surveys.services.choices import validate_options
    for index, item in enumerate(questions):
        kind = item.get('question_type', 'text')
        if kind not in SUPPORTED:
            raise ValidationError({'questions': {index: f'Unsupported question type: {kind}'}})
        rules = item.get('validation_rules', {})
        options = item.get('options', [])
        if not isinstance(rules, dict) or not isinstance(options, list) or any(not isinstance(v, str) for v in options):
            raise ValidationError({'questions': {index: 'Settings must be an object and options an array of text.'}})
        if kind in ('voice', 'file_upload'):
            raise ValidationError({'questions': {index: 'File and voice uploads are not supported.'}})
        validate_presentation(kind, rules)
        validate_options(kind, rules, options)
        if kind in ('single_choice', 'multiple_choice', 'ranking', 'scale') and not options:
            raise ValidationError({'questions': {index: 'Choice questions need options.'}})
        if kind == 'matrix' and (not rules.get('rows') or not (rules.get('columns') or options)):
            raise ValidationError({'questions': {index: 'Matrix questions need rows and columns.'}})
        translations = item.get('translations', {})
        if not isinstance(translations, dict) or any(
            locale not in {'fa', 'en', 'fr'} or not isinstance(fields, dict) or any(
                key not in {'question_text', 'question_html'} or not isinstance(value, str)
                for key, value in fields.items()
            )
            for locale, fields in translations.items()
        ):
            raise ValidationError({'questions': {index: 'Translations must map fa, en or fr to question text.'}})
        option_translations = item.get('option_translations', {})
        if not isinstance(option_translations, dict) or any(
            not isinstance(key, str) or not key.isdigit() or int(key) >= len(options)
            or not isinstance(locales, dict)
            or any(locale not in {'fa', 'en', 'fr'} or not isinstance(label, str) or len(label) > 500 for locale, label in locales.items())
            for key, locales in option_translations.items()
        ):
            raise ValidationError({'questions': {index: 'Option translations must map option indexes to fa, en or fr text.'}})


def _serialize(item, favorite=False):
    questions = item.questions or []
    types = []
    for q in questions:
        if isinstance(q, dict) and q.get('question_type') and q['question_type'] not in types:
            types.append(q['question_type'])
    return {
        'id': item.id,
        'title': item.title,
        'description': item.description,
        'category': item.category,
        'tags': item.tags,
        'language': item.language,
        'questions': questions,
        'question_types': types,
        'version': item.version,
        'favorite': favorite,
        'archived': item.archived,
        'created_at': item.created_at,
        'updated_at': item.updated_at,
    }


def _favorite_ids(request, item_ids):
    if not item_ids:
        return set()
    return set(
        QuestionBankFavorite.objects.filter(user=request.user, item_id__in=item_ids)
        .values_list('item_id', flat=True)
    )


def _get_item(request, pk, write=False):
    org = tenant(request, write)
    item = get_object_or_404(QuestionBankItem, pk=pk, tenant_id=org)
    return item


@api_view(['GET', 'POST'])
def question_bank(request):
    org = tenant(request, request.method == 'POST')
    if request.method == 'POST':
        organization_member(request, True)
        require_org_permission(request, 'edit_surveys')
        payload = _validate_question_bank_payload(request.data, request)
        item = QuestionBankItem.objects.create(
            tenant_id=org,
            created_by_id=str(request.user.pk),
            **payload,
        )
        audit(request, 'create.questionbankitem', item)
        return Response(_serialize(item, favorite=False), status=201)

    queryset = QuestionBankItem.objects.filter(tenant_id=org)
    search = request.query_params.get('search', '').strip()
    if search:
        # JSONField icontains is not portable across SQLite/Postgres, so match
        # title, description and tags in Python over the tenant's items.
        needle = search.lower()
        matched = [
            item.pk for item in queryset
            if needle in ' '.join([item.title, item.description, *[str(t) for t in (item.tags or [])]]).lower()
        ]
        queryset = queryset.filter(pk__in=matched)
    category = request.query_params.get('category')
    if category:
        queryset = queryset.filter(category=category)
    language = request.query_params.get('language')
    if language:
        queryset = queryset.filter(language=language)
    archived = request.query_params.get('archived', '0')
    if archived == '1':
        queryset = queryset.filter(archived=True)
    else:
        queryset = queryset.filter(archived=False)
    favorite = request.query_params.get('favorite')
    if favorite in ('1', 'true'):
        fav_ids = list(QuestionBankFavorite.objects.filter(user=request.user).values_list('item_id', flat=True))
        queryset = queryset.filter(pk__in=fav_ids)
    type_filter = request.query_params.get('type')
    if type_filter:
        matched = []
        for item in queryset:
            if any(isinstance(q, dict) and q.get('question_type') == type_filter for q in (item.questions or [])):
                matched.append(item.pk)
        queryset = queryset.filter(pk__in=matched)

    try:
        page = int(request.query_params.get('page', 1))
    except (TypeError, ValueError):
        page = 0
    if page < 1:
        raise ValidationError({'page': 'Page must be a positive integer.'})
    total = queryset.count()
    start = (page - 1) * PAGE_SIZE
    items = list(queryset.order_by('-updated_at', '-id')[start:start + PAGE_SIZE])
    fav_ids = _favorite_ids(request, [i.pk for i in items])
    return Response({
        'count': total,
        'results': [_serialize(item, favorite=item.pk in fav_ids) for item in items],
    })


@api_view(['GET', 'PATCH', 'DELETE'])
@transaction.atomic
def question_bank_detail(request, pk):
    write = request.method in ('PATCH', 'DELETE')
    org = tenant(request, write)
    if write:
        require_org_permission(request, 'edit_surveys')
    item = get_object_or_404(QuestionBankItem, pk=pk, tenant_id=org)
    if request.method == 'GET':
        fav_ids = _favorite_ids(request, [item.pk])
        return Response(_serialize(item, favorite=item.pk in fav_ids))
    if request.method == 'PATCH':
        payload = _validate_question_bank_payload(request.data, request, partial=True)
        for key, value in payload.items():
            setattr(item, key, value)
        item.version += 1
        item.save()
        audit(request, 'update.questionbankitem', item)
        fav_ids = _favorite_ids(request, [item.pk])
        return Response(_serialize(item, favorite=item.pk in fav_ids))
    # DELETE archives by default.
    if request.query_params.get('purge') == '1':
        item.delete()
        return Response(status=204)
    item.archived = True
    item.save(update_fields=['archived', 'updated_at'])
    audit(request, 'archive.questionbankitem', item)
    return Response(status=204)


@api_view(['POST'])
@transaction.atomic
def question_bank_favorite(request, pk):
    org = tenant(request, True)
    item = get_object_or_404(QuestionBankItem, pk=pk, tenant_id=org)
    fav = QuestionBankFavorite.objects.filter(item=item, user=request.user).first()
    if fav:
        fav.delete()
        state = False
    else:
        QuestionBankFavorite.objects.create(item=item, user=request.user)
        state = True
    return Response({'favorite': state})


@api_view(['GET'])
def templates_gallery(request):
    """Built-in starter sets as editable starting points."""
    tenant(request)
    return Response(bank_gallery.gallery_sets())


@api_view(['POST'])
@transaction.atomic
def insert_bank(request, pk):
    org = tenant(request, True)
    survey = get_object_or_404(allowed_surveys(request, True).select_for_update(), pk=pk)
    require_permission(request, 'edit_surveys', survey)
    editable(survey)
    from app.surveys.services.revisions import bump, check_revision, expected_revision
    check_revision(survey, expected_revision(request))
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    data = request.data
    item = None
    questions = None
    if 'item' in data:
        if isinstance(data['item'], bool) or not isinstance(data['item'], int):
            raise ValidationError({'item': 'Item must be an integer ID.'})
        item = get_object_or_404(QuestionBankItem, pk=data['item'], tenant_id=org)
        questions = copy.deepcopy(item.questions or [])
    elif 'gallery' in data:
        gallery_item = bank_gallery.get_gallery(data['gallery']) if isinstance(data['gallery'], str) else None
        if gallery_item is None:
            raise ValidationError({'gallery': 'Unknown gallery set.'})
        questions = copy.deepcopy(gallery_item['questions'])
    elif 'questions' in data:
        questions = copy.deepcopy(data['questions'])
    else:
        raise ValidationError('Provide an item, a gallery set or questions.')
    questions = _validate_questions(questions, request, strict_references=True)
    section_id = data.get('section')
    if section_id is not None:
        if isinstance(section_id, bool) or not isinstance(section_id, int):
            raise ValidationError({'section': 'Section must be an integer ID.'})
        section = survey.sections.filter(pk=section_id).first()
        if section is None:
            raise ValidationError({'section': 'Invalid section.'})
    else:
        section = survey.sections.order_by('order', 'id').last()
        if section is None:
            section = Section.objects.create(survey=survey, title='Questions', order=0)
    last = section.questions.order_by('-order', '-id').first()
    next_order = last.order + 1 if last else 0
    # Allocate new question ids and build the placeholder remap.
    from app.surveys.apis.serializers import QuestionSerializer
    created = []
    remap = {}
    for index, item_q in enumerate(questions):
        placeholder_id = index + 1
        payload = {
            **{k: v for k, v in item_q.items() if k != 'option_translations'},
            'section': section.pk,
            'order': next_order + index,
        }
        serializer = QuestionSerializer(data=payload, context={'request': request})
        if not serializer.is_valid():
            raise ValidationError({'questions': {index: serializer.errors}})
        obj = serializer.save()
        if item_q.get('translations'):
            obj.translations = copy.deepcopy(item_q['translations'])
            obj.save(update_fields=['translations'])
        item_options = item_q.get('option_translations') or {}
        if item_options:
            obj.option_translations = {
                option_id: copy.deepcopy(item_options[str(position)])
                for position, option_id in enumerate(obj.option_ids or [])
                if str(position) in item_options
            }
            obj.save(update_fields=['option_translations'])
        created.append(obj)
        remap[placeholder_id] = obj.pk
    # Remap local placeholder references to the newly allocated ids.
    remapped = 0
    for obj in created:
        before_rules = copy.deepcopy(obj.validation_rules or {})
        before_text = obj.question_text
        before_html = obj.question_html
        rules = copy.deepcopy(before_rules)
        remap_logic(rules, remap)
        obj.question_text = remap_question_piping(before_text, remap)
        obj.question_html = remap_question_piping(before_html, remap)
        translations = copy.deepcopy(obj.translations or {})
        for fields in translations.values():
            if isinstance(fields, dict):
                for key, value in list(fields.items()):
                    if isinstance(value, str):
                        fields[key] = remap_question_piping(value, remap)
        fields_to_save = []
        if obj.question_text != before_text or obj.question_html != before_html:
            fields_to_save += ['question_text', 'question_html']
        if rules != before_rules:
            obj.validation_rules = rules
            fields_to_save.append('validation_rules')
        if translations != (obj.translations or {}):
            obj.translations = translations
            fields_to_save.append('translations')
        if fields_to_save:
            obj.save(update_fields=fields_to_save)
        for ref in re.findall(r'\{\{(\d+)\}\}', obj.question_text + obj.question_html):
            if int(ref) in remap.values():
                remapped += 1
        for ref in _rule_references(obj.validation_rules or {}):
            if ref in remap.values():
                remapped += 1
    validate_structure(survey)
    bump(survey)
    audit(request, 'insert_bank.survey', survey)
    payload = SurveySerializer(survey, context={'request': request}).data
    payload['remapped_references'] = remapped
    return Response(payload, status=201)
