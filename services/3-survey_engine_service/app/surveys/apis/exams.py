"""Exam module endpoints (X-9), mounted under ``/api/v1/survey/exams/...``.

Permission mapping (reuses existing keys):

* config CRUD + item authoring: ``edit_surveys`` on the exam survey
* grading, release/unrelease, certificates: ``publish_surveys``
* candidate endpoints (start/submit/view/result) are token-gated
  ``AllowAny``: the ``attempt_token`` is the credential, deadlines are
  computed and checked on the server, and the answer key (correct
  indices, explanations) never appears in a candidate payload before
  ``ExamConfig.released_at`` is set.

Cross-tenant ids resolve to 404; viewers get 403 on every write.
"""
import hashlib
import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from app.surveys.models import (
    AuditEvent, ExamAttempt, ExamCertificate, ExamConfig, ExamItem, ExamItemBank, Survey,
)
from app.surveys.services import exams as service
from .public import available
from .access import (
    allowed_surveys, organization_member, require_org_permission, require_permission, tenant,
)

PAGE_SIZE = 50
ITEM_FIELDS = {'topic', 'difficulty', 'objective', 'points', 'question_text', 'options', 'correct', 'explanation'}
NAMELESS = 'با نام ثبت‌شده'


class ExamThrottle(AnonRateThrottle):
    scope = 'submission'


def _survey(request, pk, write=False):
    """Tenant-scoped survey lookup; cross-tenant ids resolve to 404."""
    return get_object_or_404(allowed_surveys(request, write), pk=pk)


def _audit(request, action, obj, survey_id=None, **detail):
    AuditEvent.objects.create(
        tenant_id=tenant(request), user=request.user, action=action,
        object_id=str(obj.pk),
        detail={'model': obj._meta.model_name, 'survey_id': survey_id, **detail},
    )


def _int(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValidationError({field: 'Provide an integer.'})
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({field: 'Provide an integer.'})


def _decimal(value, field, low, high):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: 'Provide a number.'})
    if not number.is_finite() or not low <= number <= high:
        raise ValidationError({field: f'Provide a number between {low} and {high}.'})
    return number.quantize(Decimal('0.01'))


def _page(request, total):
    page = _int(request.query_params.get('page', 1), 'page')
    if page < 1:
        raise ValidationError({'page': 'Page must be a positive integer.'})
    return page, (page - 1) * PAGE_SIZE


# --- Config -------------------------------------------------------------------

def _config_payload(config):
    return {
        'configured': True,
        'survey': config.survey_id,
        'bank': config.bank_id,
        'time_limit_minutes': config.time_limit_minutes,
        'max_attempts': config.max_attempts,
        'scoring': config.scoring,
        'negative_penalty': str(config.negative_penalty),
        'partial_credit': config.partial_credit,
        'extra_time_minutes': config.extra_time_minutes,
        'pass_score': str(config.pass_score) if config.pass_score is not None else None,
        'certificate_prefix': config.certificate_prefix,
        'key_version': config.key_version,
        'draw_count': config.draw_count,
        'draw_seed': config.draw_seed,
        'draw_topics': config.draw_topics,
        'draw_difficulties': config.draw_difficulties,
        'released_at': config.released_at.isoformat() if config.released_at else None,
        'created_at': config.created_at.isoformat(),
        'updated_at': config.updated_at.isoformat(),
    }


def _validate_config(data, tenant_id):
    cleaned = {}
    for field, low, high in (('time_limit_minutes', 1, 600), ('max_attempts', 1, 10),
                             ('extra_time_minutes', 0, 600), ('draw_count', 1, 200)):
        if field in data:
            value = _int(data[field], field)
            if not low <= value <= high:
                raise ValidationError({field: f'Provide an integer between {low} and {high}.'})
            cleaned[field] = value
    if 'scoring' in data:
        if data['scoring'] not in dict(ExamConfig.SCORING_CHOICES):
            raise ValidationError({'scoring': 'Use last or best.'})
        cleaned['scoring'] = data['scoring']
    if 'negative_penalty' in data:
        cleaned['negative_penalty'] = _decimal(data['negative_penalty'], 'negative_penalty',
                                               Decimal(0), Decimal('99.99'))
    if 'partial_credit' in data:
        if not isinstance(data['partial_credit'], bool):
            raise ValidationError({'partial_credit': 'Must be true or false.'})
        cleaned['partial_credit'] = data['partial_credit']
    if 'pass_score' in data:
        cleaned['pass_score'] = None if data['pass_score'] is None else _decimal(
            data['pass_score'], 'pass_score', Decimal(0), Decimal('9999.99'))
    if 'certificate_prefix' in data:
        prefix = data['certificate_prefix']
        # The certificate code is prefix + '-' + 16 hex chars in a 24-char column.
        if not isinstance(prefix, str) or not 1 <= len(prefix) <= 7 or not prefix.isalnum():
            raise ValidationError({'certificate_prefix': 'Use 1 to 7 letters or digits.'})
        cleaned['certificate_prefix'] = prefix
    if 'draw_seed' in data:
        seed = data['draw_seed']
        if not isinstance(seed, str) or len(seed) > 32:
            raise ValidationError({'draw_seed': 'Provide up to 32 characters.'})
        cleaned['draw_seed'] = seed
    if 'draw_topics' in data:
        topics = data['draw_topics']
        if (not isinstance(topics, list) or len(topics) > 50
                or any(not isinstance(t, str) or not t.strip() or len(t) > 100 for t in topics)):
            raise ValidationError({'draw_topics': 'Provide a list of topic names.'})
        cleaned['draw_topics'] = [t.strip() for t in topics]
    if 'draw_difficulties' in data:
        diffs = data['draw_difficulties']
        if (not isinstance(diffs, list) or len(diffs) > 5
                or any(isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 5 for d in diffs)):
            raise ValidationError({'draw_difficulties': 'Provide difficulties between 1 and 5.'})
        cleaned['draw_difficulties'] = diffs
    if 'bank' in data:
        bank_id = _int(data['bank'], 'bank')
        bank = ExamItemBank.objects.filter(pk=bank_id, tenant_id=tenant_id).first()
        if bank is None:
            raise ValidationError({'bank': 'Unknown item bank.'})
        cleaned['bank'] = bank
    return cleaned


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_config(request, pk):
    write = request.method == 'PUT'
    survey = _survey(request, pk, write=write)
    if request.method == 'GET':
        config = ExamConfig.objects.filter(survey=survey).first()
        if config is None:
            return Response({'configured': False, 'survey': survey.pk})
        return Response(_config_payload(config))
    require_permission(request, 'edit_surveys', survey)
    data = request.data if isinstance(request.data, dict) else {}
    cleaned = _validate_config(data, survey.tenant_id)
    bump = data.get('key_version_bump')
    if bump is not None and not isinstance(bump, bool):
        raise ValidationError({'key_version_bump': 'Must be true or false.'})
    config = ExamConfig.objects.select_for_update().filter(survey=survey).first()
    created = config is None
    if created:
        config = ExamConfig(survey=survey)
    for field, value in cleaned.items():
        setattr(config, field, value)
    if bump:
        # Key rotation (independent of item edits): bumping invalidates
        # in-flight attempts - they are revoked with a recorded reason.
        config.key_version += 1
    config.save()
    if bump:
        now = timezone.now()
        revoked = config.survey.exam_attempts.filter(status__in=('in_progress', 'submitted'))
        count = revoked.count()
        revoked.update(status='revoked', revoked_at=now, revoke_reason='exam key rotated')
        _audit(request, 'rotate.exam_key', config, survey_id=survey.pk,
               key_version=config.key_version, revoked=count)
    _audit(request, 'create.exam_config' if created else 'update.exam_config',
           config, survey_id=survey.pk)
    return Response(_config_payload(config), status=201 if created else 200)


# --- Items --------------------------------------------------------------------

def _validate_item(raw, index):
    if not isinstance(raw, dict) or set(raw) - ITEM_FIELDS:
        raise ValidationError({'items': {index: 'Expected an item object with supported fields.'}})
    topic = raw.get('topic')
    if not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 100:
        raise ValidationError({'items': {index: {'topic': 'Provide a topic up to 100 characters.'}}})
    difficulty = raw.get('difficulty')
    if isinstance(difficulty, bool) or not isinstance(difficulty, int) or not 1 <= difficulty <= 5:
        raise ValidationError({'items': {index: {'difficulty': 'Use a difficulty between 1 and 5.'}}})
    objective = raw.get('objective', '')
    if not isinstance(objective, str) or len(objective) > 200:
        raise ValidationError({'items': {index: {'objective': 'Provide text up to 200 characters.'}}})
    points = _decimal(raw.get('points', '1.00'), 'points', Decimal('0.01'), Decimal('999.99'))
    question_text = raw.get('question_text')
    if not isinstance(question_text, str) or not question_text.strip() or len(question_text) > 5000:
        raise ValidationError({'items': {index: {'question_text': 'Provide the question text.'}}})
    options = raw.get('options', [])
    if (not isinstance(options, list) or len(options) > 26
            or any(not isinstance(o, str) or not o.strip() or len(o) > 300 for o in options)):
        raise ValidationError({'items': {index: {'options': 'Options must be non-empty text.'}}})
    correct = raw.get('correct', [])
    if not isinstance(correct, list):
        raise ValidationError({'items': {index: {'correct': 'Provide a list of option indices.'}}})
    if options:
        if not correct:
            raise ValidationError({'items': {index: {'correct': 'Mark at least one correct option.'}}})
        seen = set()
        for position in correct:
            if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position < len(options):
                raise ValidationError({'items': {index: {'correct': 'Correct indices must reference an option.'}}})
            if position in seen:
                raise ValidationError({'items': {index: {'correct': 'Duplicate correct index.'}}})
            seen.add(position)
    elif correct:
        raise ValidationError({'items': {index: {'correct': 'Essay items take no correct indices.'}}})
    explanation = raw.get('explanation', '')
    if not isinstance(explanation, str) or len(explanation) > 5000:
        raise ValidationError({'items': {index: {'explanation': 'Provide text.'}}})
    return {
        'topic': topic.strip(), 'difficulty': difficulty, 'objective': objective.strip(),
        'points': points, 'question_text': question_text, 'options': options,
        'correct': correct, 'explanation': explanation,
    }


def _item_payload(item):
    """Admin item payload; authors manage the key so it is included here."""
    return {
        'id': item.pk, 'bank': item.bank_id, 'topic': item.topic,
        'difficulty': item.difficulty, 'objective': item.objective,
        'points': str(item.points), 'question_text': item.question_text,
        'options': item.options, 'correct': item.correct,
        'explanation': item.explanation, 'version': item.version,
        'created_at': item.created_at.isoformat(), 'updated_at': item.updated_at.isoformat(),
    }


def _ensure_bank(config, survey, requested=None):
    """Resolve the item bank: explicit id, the config's bank, or a per-survey
    bank created on first use (name is unique per tenant)."""
    if requested is not None:
        bank = ExamItemBank.objects.filter(pk=requested, tenant_id=survey.tenant_id).first()
        if bank is None:
            raise ValidationError({'bank': 'Unknown item bank.'})
        return bank
    if config.bank_id:
        return config.bank
    bank, _ = ExamItemBank.objects.get_or_create(
        tenant_id=survey.tenant_id, name=f'exam-{survey.pk}',
        defaults={'created_by_id': survey.created_by_id},
    )
    config.bank = bank
    config.save(update_fields=['bank', 'updated_at'])
    return bank


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_items(request, pk):
    write = request.method == 'POST'
    survey = _survey(request, pk, write=write)
    require_permission(request, 'edit_surveys', survey)
    config = ExamConfig.objects.filter(survey=survey).first()
    if config is None:
        raise ValidationError('Create the exam config first.')
    if request.method == 'POST':
        data = request.data if isinstance(request.data, dict) else {}
        raw_items = data.get('items')
        if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 200:
            raise ValidationError({'items': 'Provide between 1 and 200 items.'})
        bank = _ensure_bank(config, survey, data.get('bank'))
        cleaned = [_validate_item(raw, index) for index, raw in enumerate(raw_items)]
        created = [ExamItem.objects.create(bank=bank, **item) for item in cleaned]
        _audit(request, 'create.exam_items', config, survey_id=survey.pk,
               bank=bank.pk, count=len(created))
        return Response({'count': len(created), 'results': [_item_payload(item) for item in created]},
                        status=201)
    bank = config.bank
    if request.query_params.get('bank'):
        bank = _ensure_bank(config, survey, _int(request.query_params['bank'], 'bank'))
    rows = bank.items.all() if bank else ExamItem.objects.none()
    topic = request.query_params.get('topic')
    if topic:
        rows = rows.filter(topic=topic)
    difficulty = request.query_params.get('difficulty')
    if difficulty:
        rows = rows.filter(difficulty=_int(difficulty, 'difficulty'))
    rows = rows.order_by('id')
    page, start = _page(request, rows.count())
    return Response({
        'count': rows.count(),
        'results': [_item_payload(item) for item in rows[start:start + PAGE_SIZE]],
    })


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_item_detail(request, pk):
    organization_member(request, True)
    item = get_object_or_404(ExamItem.objects.select_related('bank'), pk=pk,
                             bank__tenant_id=tenant(request))
    require_org_permission(request, 'edit_surveys')
    data = request.data if isinstance(request.data, dict) else {}
    merged = {
        'topic': item.topic, 'difficulty': item.difficulty, 'objective': item.objective,
        'points': item.points, 'question_text': item.question_text,
        'options': item.options, 'correct': item.correct, 'explanation': item.explanation,
        **{key: value for key, value in data.items() if key in ITEM_FIELDS},
    }
    cleaned = _validate_item(merged, 0)
    for field, value in cleaned.items():
        setattr(item, field, value)
    item.version += 1
    item.save()
    _audit(request, 'update.exam_item', item, bank=item.bank_id, version=item.version)
    return Response(_item_payload(item))


# --- Attempts (candidate side) ------------------------------------------------

def _invitation(survey, data):
    raw = data.get('invitation_token')
    if not raw and survey.settings.get('invitation_only'):
        raw = data.get('candidate_token')
    participant = available(survey, raw)
    if participant:
        # Recheck after acquiring the lock so revocation and rotation serialize
        # with a submission that was waiting on this invitation.
        locked = survey.participants.select_for_update().filter(pk=participant.pk).first()
        if locked is None or available(survey, raw).pk != participant.pk:
            raise ValidationError('Invalid invitation token.')
    return participant


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([ExamThrottle])
@transaction.atomic
def exam_attempt_start(request, pk):
    survey = get_object_or_404(Survey.objects.select_for_update(), pk=pk)
    config = ExamConfig.objects.select_for_update().filter(survey=survey).first()
    if config is None:
        raise ValidationError('This exam is not configured.')
    data = request.data if isinstance(request.data, dict) else {}
    candidate_name = data.get('candidate_name', '')
    if not isinstance(candidate_name, str) or len(candidate_name) > 120:
        raise ValidationError({'candidate_name': 'Provide a name up to 120 characters.'})
    participant = _invitation(survey, data)
    if config.released_at:
        return Response({'code': 'exam_released'}, status=409)
    candidate_user = request.user if request.user.is_authenticated else None
    name = candidate_name.strip() or (candidate_user.username if candidate_user else '')
    if participant:
        # Token rotation must never reset the attempt count.
        candidate_key = f'participant:{participant.pk}'
    elif candidate_user:
        candidate_key = f'user:{candidate_user.pk}'
    else:
        token = data.get('candidate_token')
        if not isinstance(token, str) or not token.strip() or len(token) > 120:
            raise ValidationError({'candidate_token': 'Provide a candidate token up to 120 characters.'})
        candidate_key = hashlib.sha256(b'token:' + token.strip().encode()).hexdigest()
    previous = ExamAttempt.objects.filter(survey=survey, candidate_key=candidate_key).count()
    if previous >= config.max_attempts:
        return Response({'code': 'attempts_exhausted', 'detail': 'No attempts left for this candidate.'},
                        status=409)
    items, seed_used = service.draw_items(config)
    now = timezone.now()
    attempt = ExamAttempt.objects.create(
        survey=survey, tenant_id=survey.tenant_id, candidate_user=candidate_user,
        candidate_key=candidate_key, candidate_name=name,
        attempt_token=secrets.token_urlsafe(32),
        deadline_at=now + timedelta(minutes=config.time_limit_minutes + config.extra_time_minutes),
        attempt_number=previous + 1, key_version=config.key_version, draw_seed=seed_used,
        display_order=[item.pk for item in items],
    )
    return Response({
        'attempt_token': attempt.attempt_token,
        'attempt_number': attempt.attempt_number,
        'deadline_at': attempt.deadline_at.isoformat(),
        'items': [service.candidate_item(item) for item in items],
    }, status=201)


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([ExamThrottle])
@transaction.atomic
def exam_attempt_submit(request, token):
    survey_id = ExamAttempt.objects.filter(attempt_token=token).values_list('survey_id', flat=True).first()
    if not survey_id:
        return Response({'detail': 'Unknown attempt token.'}, status=404)
    # Same lock order as starts and release: survey, configuration, attempt.
    survey = get_object_or_404(Survey.objects.select_for_update(), pk=survey_id)
    config = get_object_or_404(ExamConfig.objects.select_for_update(), survey=survey)
    attempt = get_object_or_404(ExamAttempt.objects.select_for_update(), survey=survey, attempt_token=token)
    if attempt.status == 'revoked':
        return Response({'code': 'revoked', 'detail': 'This attempt was revoked.'}, status=410)
    if attempt.status in ('submitted', 'graded', 'released'):
        # Idempotent duplicate: the first result stands.
        return Response({
            'code': 'already_submitted', 'status': attempt.status,
            'submitted_at': attempt.submitted_at.isoformat() if attempt.submitted_at else None,
        }, status=409)
    if timezone.now() > attempt.deadline_at:
        # The deadline is server-side; late answers are not saved.
        return Response({'code': 'deadline_passed', 'detail': 'The deadline has passed.'}, status=410)
    if config.released_at or config.key_version != attempt.key_version:
        return Response({'code': 'attempt_closed'}, status=409)
    data = request.data if isinstance(request.data, dict) else {}
    participant = _invitation(survey, data)
    if participant or attempt.candidate_key.startswith('participant:'):
        if not participant or attempt.candidate_key != f'participant:{participant.pk}':
            raise ValidationError('Invalid invitation token.')
    items_by_id = {item.pk: item for item in ExamItem.objects.filter(pk__in=attempt.display_order)}
    attempt.raw_answers = service.clean_answers(attempt.display_order, items_by_id, data.get('answers'))
    grading, score, max_score, has_essay = service.grade_objective_items(
        attempt.raw_answers, attempt.display_order, items_by_id, config)
    attempt.grading = grading
    attempt.max_score = max_score
    now = timezone.now()
    attempt.submitted_at = now
    if has_essay:
        attempt.status = 'submitted'
        attempt.score = None
    else:
        attempt.status = 'graded'
        attempt.score = score
        attempt.graded_at = now
    attempt.save()
    return Response({'attempt_id': attempt.pk, 'status': attempt.status,
                     'submitted_at': now.isoformat()}, status=201)


@api_view(['GET'])
@permission_classes([AllowAny])
def exam_attempt_view(request, token):
    attempt = ExamAttempt.objects.filter(attempt_token=token).first()
    if attempt is None:
        return Response({'detail': 'Unknown attempt token.'}, status=404)
    payload = {
        'status': attempt.status,
        'attempt_number': attempt.attempt_number,
        'started_at': attempt.started_at.isoformat(),
        'deadline_at': attempt.deadline_at.isoformat(),
        'submitted_at': attempt.submitted_at.isoformat() if attempt.submitted_at else None,
    }
    if attempt.status == 'in_progress':
        items_by_id = {item.pk: item for item in ExamItem.objects.filter(pk__in=attempt.display_order)}
        payload['items'] = [service.candidate_item(items_by_id[item_id])
                            for item_id in attempt.display_order if item_id in items_by_id]
    return Response(payload, headers={'Cache-Control': 'private, no-store'})


# --- Grading, release, results -------------------------------------------------

def _admin_attempt_payload(attempt):
    return {
        'id': attempt.pk, 'candidate_name': attempt.candidate_name,
        'candidate_user': attempt.candidate_user_id, 'status': attempt.status,
        'attempt_number': attempt.attempt_number,
        'started_at': attempt.started_at.isoformat(),
        'deadline_at': attempt.deadline_at.isoformat(),
        'submitted_at': attempt.submitted_at.isoformat() if attempt.submitted_at else None,
        'graded_at': attempt.graded_at.isoformat() if attempt.graded_at else None,
        'score': str(attempt.score) if attempt.score is not None else None,
        'max_score': str(attempt.max_score) if attempt.max_score is not None else None,
        'key_version': attempt.key_version,
        'display_order': attempt.display_order,
        'raw_answers': attempt.raw_answers,
        'grading': attempt.grading,
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def exam_attempts(request, pk):
    survey = _survey(request, pk)
    require_permission(request, 'publish_surveys', survey)
    rows = survey.exam_attempts.all()
    status = request.query_params.get('status')
    if status:
        if status not in dict(ExamAttempt.STATUS_CHOICES):
            raise ValidationError({'status': 'Unknown attempt status.'})
        rows = rows.filter(status=status)
    rows = rows.order_by('-pk')
    page, start = _page(request, rows.count())
    return Response({
        'count': rows.count(),
        'results': [_admin_attempt_payload(row) for row in rows[start:start + PAGE_SIZE]],
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_attempt_grade(request, pk):
    organization_member(request, True)
    attempt = get_object_or_404(ExamAttempt.objects.select_related('survey').select_for_update(), pk=pk,
                                survey__tenant_id=tenant(request))
    require_permission(request, 'publish_surveys', attempt.survey)
    if attempt.status not in ('submitted', 'graded'):
        return Response({'code': 'not_gradeable', 'detail': 'Only submitted attempts can be graded.'},
                        status=409)
    data = request.data if isinstance(request.data, dict) else {}
    item_gradings = data.get('item_gradings')
    if not isinstance(item_gradings, dict):
        raise ValidationError({'item_gradings': 'Expected an object of item id to {points, note}.'})
    items_by_id = {item.pk: item for item in ExamItem.objects.filter(pk__in=attempt.display_order)}
    grading = dict(attempt.grading or {})
    for key, entry in item_gradings.items():
        item_id = _int(key, 'item_gradings')
        if item_id not in items_by_id:
            raise ValidationError({'item_gradings': f'Item {key} is not part of this attempt.'})
        item = items_by_id[item_id]
        if not isinstance(entry, dict):
            raise ValidationError({'item_gradings': {key: 'Expected {points, note}.'}})
        points = _decimal(entry.get('points'), 'points', Decimal(0), item.points)
        note = entry.get('note', '')
        if not isinstance(note, str) or len(note) > 2000:
            raise ValidationError({'item_gradings': {key: {'note': 'Provide text up to 2000 characters.'}}})
        grading[str(item_id)] = {'status': 'graded', 'points': str(points), 'note': note}
    attempt.grading = grading
    pending = service.pending_essays(grading)
    now = timezone.now()
    if not pending:
        attempt.status = 'graded'
        attempt.graded_at = now
        attempt.score = service.total_awarded(grading)
    attempt.save()
    _audit(request, 'grade.exam_attempt', attempt, survey_id=attempt.survey_id, pending=len(pending))
    return Response({
        'status': attempt.status,
        'score': str(attempt.score) if attempt.score is not None else None,
        'pending_essays': pending,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_release(request, pk):
    survey = _survey(request, pk, write=True)
    require_permission(request, 'publish_surveys', survey)
    config = ExamConfig.objects.select_for_update().filter(survey=survey).first()
    if config is None:
        raise ValidationError('This exam is not configured.')
    now = timezone.now()
    config.released_at = now
    config.save(update_fields=['released_at', 'updated_at'])
    survey.exam_attempts.filter(status='graded').update(status='released', released_at=now)
    _audit(request, 'release.exam', config, survey_id=survey.pk)
    return Response({'released_at': now.isoformat()})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_unrelease(request, pk):
    survey = _survey(request, pk, write=True)
    require_permission(request, 'publish_surveys', survey)
    config = ExamConfig.objects.select_for_update().filter(survey=survey).first()
    if config is None:
        raise ValidationError('This exam is not configured.')
    data = request.data if isinstance(request.data, dict) else {}
    reason = data.get('reason', '')
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({'reason': 'Provide a reason.'})
    config.released_at = None
    config.save(update_fields=['released_at', 'updated_at'])
    # Graded scores stay on the rows; candidate visibility is gated by
    # released_at, so the key disappears from results until re-release.
    survey.exam_attempts.filter(status='released').update(status='graded')
    _audit(request, 'unrelease.exam', config, survey_id=survey.pk, reason=reason.strip())
    return Response({'released_at': None})


@api_view(['GET'])
@permission_classes([AllowAny])
def exam_result(request, token):
    attempt = ExamAttempt.objects.select_related('survey').filter(attempt_token=token).first()
    if attempt is None:
        return Response({'detail': 'Unknown attempt token.'}, status=404)
    if attempt.status == 'revoked':
        return Response({'code': 'revoked', 'detail': 'This attempt was revoked.'}, status=410)
    config = ExamConfig.objects.filter(survey=attempt.survey).first()
    if config is None:
        raise ValidationError('This exam is not configured.')
    released = (config.released_at is not None and attempt.status == 'released'
                and attempt.released_at is not None and attempt.key_version == config.key_version)
    body = {
        'status': attempt.status,
        'submitted_at': attempt.submitted_at.isoformat() if attempt.submitted_at else None,
        'released': released,
        'score_visible': False,
    }
    if released and attempt.status in ('graded', 'released'):
        score = service.final_score(attempt, config)
        body['score_visible'] = True
        body['score'] = str(score)
        body['max_score'] = str(attempt.max_score) if attempt.max_score is not None else None
        body['passed'] = config.pass_score is not None and score >= config.pass_score
        items_by_id = {item.pk: item for item in ExamItem.objects.filter(pk__in=attempt.display_order)}
        detail = []
        for item_id in attempt.display_order:
            item = items_by_id.get(item_id)
            if item is None:
                continue
            entry = (attempt.grading or {}).get(str(item_id), {})
            detail.append({
                'id': item.pk, 'topic': item.topic, 'points': str(item.points),
                'question_text': item.question_text, 'options': item.options,
                'correct': item.correct, 'explanation': item.explanation,
                'awarded': entry.get('points'), 'note': entry.get('note', ''),
                'your_answer': (attempt.raw_answers or {}).get(str(item_id)),
            })
        body['items'] = detail
    return Response(body, headers={'Cache-Control': 'private, no-store'})


# --- Certificates --------------------------------------------------------------

@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_certificate_issue(request, pk):
    organization_member(request, True)
    attempt = get_object_or_404(ExamAttempt.objects.select_for_update().select_related('survey'), pk=pk,
                                 survey__tenant_id=tenant(request))
    require_permission(request, 'publish_surveys', attempt.survey)
    config = ExamConfig.objects.filter(survey=attempt.survey).first()
    if config is None:
        raise ValidationError('This exam is not configured.')
    if config.released_at is None:
        return Response({'code': 'not_released', 'detail': 'Release the exam before issuing certificates.'},
                        status=409)
    if attempt.status not in ('graded', 'released') or attempt.score is None:
        return Response({'code': 'not_graded', 'detail': 'Grade the attempt first.'}, status=409)
    if config.pass_score is None:
        return Response({'code': 'no_pass_score', 'detail': 'The exam has no pass score.'}, status=409)
    if attempt.score < config.pass_score:
        return Response({'code': 'not_passed', 'detail': 'The attempt did not pass.'}, status=409)
    certificate = ExamCertificate.objects.filter(attempt=attempt).first()
    if certificate is not None:
        return Response({'code': certificate.code, 'issued_at': certificate.issued_at.isoformat()},
                        status=200)
    certificate = ExamCertificate.objects.create(
        attempt=attempt,
        code=f'{config.certificate_prefix}-{secrets.token_hex(8)}',
    )
    _audit(request, 'issue.exam_certificate', certificate, survey_id=attempt.survey_id)
    return Response({'code': certificate.code, 'issued_at': certificate.issued_at.isoformat()}, status=201)


@api_view(['GET'])
@permission_classes([AllowAny])
def exam_certificate_verify(request, code):
    certificate = (ExamCertificate.objects.select_related('attempt__survey')
                   .filter(code=code).first())
    if certificate is None:
        return Response({'detail': 'Unknown certificate code.'}, status=404)
    attempt = certificate.attempt
    config = ExamConfig.objects.filter(survey=attempt.survey).first()
    return Response({
        'code': certificate.code,
        'exam_title': attempt.survey.title,
        'candidate_name': attempt.candidate_name or NAMELESS,
        'score': str(attempt.score) if attempt.score is not None else None,
        'pass_score': str(config.pass_score) if config and config.pass_score is not None else None,
        'issued_at': certificate.issued_at.isoformat(),
        'revoked': certificate.revoked_at is not None,
        'revoke_reason': certificate.revoke_reason,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def exam_certificate_revoke(request, code):
    organization_member(request, True)
    certificate = get_object_or_404(ExamCertificate.objects.select_related('attempt__survey'),
                                    code=code, attempt__survey__tenant_id=tenant(request))
    require_permission(request, 'publish_surveys', certificate.attempt.survey)
    if certificate.revoked_at is not None:
        return Response({'detail': 'This certificate is already revoked.'}, status=409)
    data = request.data if isinstance(request.data, dict) else {}
    reason = data.get('reason', '')
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({'reason': 'Provide a reason.'})
    certificate.revoked_at = timezone.now()
    certificate.revoke_reason = reason.strip()
    certificate.save(update_fields=['revoked_at', 'revoke_reason'])
    _audit(request, 'revoke.exam_certificate', certificate,
           survey_id=certificate.attempt.survey_id, reason=reason.strip())
    return Response({'revoked': True})
