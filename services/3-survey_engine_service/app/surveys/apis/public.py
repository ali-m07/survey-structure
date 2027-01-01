import secrets
import uuid
from datetime import timedelta
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.throttling import AnonRateThrottle
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from app.surveys.models import Survey, Participant, Submission, Answer, Question, ResponseSession
from .serializers import SurveySerializer
from app.surveys.services.invite_codes import participant_for_token, token_digest
from app.surveys.services.validation import cached_questions, path, validate_value
from app.surveys.services.display_order import display_order
from app.surveys.services.choices import CHOICE_TYPES, selected_ids
from app.surveys.services.settings_validation import partial_settings
from app.surveys.services import quotas as quota_service

def anonymous(survey, participant):
    return survey.settings.get('anonymous') is True or bool(participant and participant.is_anonymous)


def available(survey, token=None):
    now = timezone.now()
    if survey.status != 'active' or survey.starts_at and now < survey.starts_at or survey.ends_at and now >= survey.ends_at:
        raise ValidationError('This survey is not accepting responses.')
    participant = None
    if token:
        participant = participant_for_token(survey, token)
        # A revoked invitation answers exactly like an unknown token so the
        # response never discloses that the invitation exists.
        if not participant or participant.revoked_at:
            raise ValidationError('Invalid invitation token.')
        if participant.declined_at or participant.delivery_status == 'revoked':
            raise ValidationError('This invitation is no longer available.')
        if participant.revision is not None and participant.revision != survey.published_revision:
            raise ValidationError('This invitation belongs to another published revision.')
        if participant.completed_at and not survey.settings.get('allow_multiple',False): raise ValidationError('This invitation has already been completed.')
    elif survey.settings.get('invitation_only',False): raise ValidationError('An invitation is required.')
    return participant

@api_view(['GET'])
@permission_classes([AllowAny])
def public_survey(request, pk, offline=False):
    survey = get_object_or_404(Survey, pk=pk)
    participant = available(survey, request.query_params.get('token'))
    if participant and not anonymous(survey, participant):
        Participant.objects.filter(pk=participant.pk, received_at=None).update(received_at=timezone.now())
    data = SurveySerializer(survey).data
    for key in ('can_edit','space','tenant_id','created_by_id','participant_count','submission_count','blockchain_hash'): data.pop(key,None)
    data['settings'] = {k:v for k,v in survey.settings.items() if k in ('language','secondary_language','welcome','allow_multiple','invitation_only','randomize_questions','randomize_options','partial_responses','theme')}
    if not survey.settings.get('invitation_only'):
        from app.surveys.services.embed import validate_embed_origins
        try:
            data['settings']['embed_origins'] = validate_embed_origins(survey.settings.get('embed_origins', []))
        except ValidationError:
            data['settings']['embed_origins'] = []
    if anonymous(survey, participant):
        data['settings']['partial_responses'] = {'enabled': False}
        data['settings']['anonymous'] = True
    if offline:
        if not offline_allowed(survey):
            return Response({'code': 'offline_unavailable'}, status=403)
        from django.core import signing
        data['offline'] = {
            'revision': survey.published_revision,
            'ticket': signing.dumps(offline_identity(survey, participant), salt='survey.offline'),
            'ttl_seconds': 86400,
        }
        return Response(data, headers={'Cache-Control': 'private, no-store'})
    return Response(data)


def offline_allowed(survey):
    return (survey.settings.get('offline') is True and survey.published_revision is not None
            and not survey.settings.get('sensitive') and not survey.settings.get('exam'))


def offline_identity(survey, participant):
    from django.utils.crypto import salted_hmac
    binding = salted_hmac('offline.invite', str(participant.pk), algorithm='sha256').hexdigest() if participant else None
    return [survey.pk, survey.published_revision, binding]


@api_view(['POST'])
@permission_classes([AllowAny])
def record_open(request, pk):
    token = request.data.get('token') if isinstance(request.data, dict) else None
    if not isinstance(token, str) or not token or len(token) > 255:
        raise ValidationError('Invalid invitation token.')
    survey = get_object_or_404(Survey, pk=pk)
    participant = available(survey, token)
    if anonymous(survey, participant):
        return Response(status=204)
    Participant.objects.filter(pk=participant.pk, started_at__isnull=True).update(started_at=timezone.now())
    return Response(status=204)


@api_view(['POST'])
@permission_classes([AllowAny])
@transaction.atomic
def decline_invitation(request, pk):
    survey = get_object_or_404(Survey.objects.select_for_update(), pk=pk)
    token = request.data.get('token') if isinstance(request.data, dict) else None
    if not isinstance(token, str) or not token or request.data.get('confirm') is not True:
        raise ValidationError('Confirm the invitation decline.')
    participant = available(survey, token)
    if anonymous(survey, participant) or participant.completed_at:
        raise ValidationError('This invitation cannot be declined.')
    participant.response_sessions.filter(status='partial').update(status='abandoned', answers={})
    participant.declined_at = timezone.now()
    participant.save(update_fields=['declined_at'])
    return Response(status=204)


class SubmissionThrottle(AnonRateThrottle):
    scope = 'submission'

    def get_cache_key(self, request, view):
        # A shared office network can have thousands of distinct invitees.
        token = request.data.get('token') if isinstance(request.data, dict) else None
        token = token or request.query_params.get('token')
        if isinstance(token, str) and 0 < len(token) <= 255:
            person = Participant.objects.filter(
                survey_id=view.kwargs['pk'], token_digest=token_digest(token)
            ).values_list('pk', flat=True).first()
            if person is None:
                person = Participant.objects.filter(
                    survey_id=view.kwargs['pk'], token=token
                ).values_list('pk', flat=True).first()
            if person:
                return self.cache_format % {'scope': self.scope, 'ident': f'invite-{person}'}
        return super().get_cache_key(request, view)


def survey_open(survey):
    now = timezone.now()
    if survey.status != 'active' or survey.starts_at and now < survey.starts_at or survey.ends_at and now >= survey.ends_at:
        raise ValidationError('This survey is not accepting responses.')


def session_payload(session):
    return {
        'response_id': str(session.response_id),
        'resume_token': session.resume_token,
        'expires_at': session.expires_at.isoformat(),
        'status': session.status,
        'revision': session.revision,
    }


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([SubmissionThrottle])
@transaction.atomic
def create_response_session(request, pk):
    if not isinstance(request.data, dict): raise ValidationError('Expected an object.')
    survey = get_object_or_404(Survey.objects.select_for_update(), pk=pk)
    try: response_id = str(uuid.UUID(request.data.get('response_id', '')))
    except (ValueError, TypeError, AttributeError): raise ValidationError({'response_id': 'A UUID response ID is required.'})
    token = request.data.get('token') or request.query_params.get('token')
    participant = available(survey, token)
    if anonymous(survey, participant):
        raise ValidationError('Anonymous responses cannot start a linked session.')
    config = partial_settings(survey.settings)
    if not config['enabled']: raise ValidationError('Partial responses are disabled for this survey.')
    consent = request.data.get('consent', False)
    if not isinstance(consent, bool): raise ValidationError({'consent': 'Consent must be true or false.'})
    if config['consent_text'] and consent is not True:
        raise ValidationError({'consent': 'Consent is required to save partial responses.'})
    language = request.data.get('language', survey.settings.get('language', 'fa'))
    if language not in ('fa', 'en', 'fr'): raise ValidationError('Invalid response language.')
    is_test = request.data.get('is_test', False)
    if not isinstance(is_test, bool): raise ValidationError({'is_test': 'Must be true or false.'})
    existing = ResponseSession.objects.filter(survey=survey, response_id=response_id).first()
    if existing:
        if Question.objects.filter(section__survey=survey, question_type='file_upload').exists():
            from app.surveys.services.uploads import check_token
            check_token(existing, request.headers.get('X-Resume-Token'))
        if existing.revision != survey.published_revision:
            raise ValidationError('This session belongs to another published revision.')
        if existing.participant_id and (participant is None or participant.pk != existing.participant_id):
            raise ValidationError('Invalid invitation token.')
        if existing.status == 'completed':
            return Response(session_payload(existing))
        if existing.status == 'abandoned' or existing.expires_at <= timezone.now():
            return Response({'detail': 'This response session has expired.'}, status=410)
        return Response(session_payload(existing))
    # B-5: a bounded survey hands out a short-lived capacity slot with the
    # session. The quota row lock only serializes quota-holding surveys.
    quota = quota_service.lock_quota(survey)
    if quota is not None:
        quota_service.reserve_session_slot(quota, response_id)
    session = ResponseSession.objects.create(
        survey=survey, participant=participant, response_id=response_id,
        resume_token=secrets.token_urlsafe(32), language=language, revision=survey.published_revision,
        status='partial', consent=consent, is_test=is_test,
        expires_at=timezone.now() + timedelta(days=config['expiration_days']),
    )
    return Response(session_payload(session), status=201)


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([AllowAny])
@throttle_classes([SubmissionThrottle])
@transaction.atomic
def response_session_detail(request, pk, response_id):
    survey = get_object_or_404(Survey, pk=pk)
    if anonymous(survey, None):
        return Response(status=404)
    survey_open(survey)
    session = ResponseSession.objects.select_for_update().filter(survey=survey, response_id=response_id).first()
    if session is None or anonymous(survey, session.participant):
        return Response({'detail': 'Response session not found.'}, status=404)
    if session.participant and (session.participant.declined_at or session.participant.delivery_status == 'revoked'):
        return Response(status=410)
    supplied = request.headers.get('X-Resume-Token') or request.query_params.get('resume_token')
    if not isinstance(supplied, str) or not supplied or not secrets.compare_digest(supplied, session.resume_token):
        return Response({'detail': 'Invalid resume token.'}, status=403)
    if session.revision != survey.published_revision:
        raise ValidationError('This session belongs to another published revision.')
    now = timezone.now()
    expired = session.status == 'partial' and session.expires_at <= now
    if request.method == 'GET':
        if session.status == 'completed':
            submission = survey.submissions.filter(response_id=response_id).first()
            return Response({'status': 'completed', 'submission_id': submission.id if submission else None})
        if session.status == 'abandoned':
            return Response({'detail': 'This response session was withdrawn.'}, status=410)
        if expired:
            return Response({'detail': 'This response session has expired.'}, status=410)
        return Response({
            'answers': session.answers, 'page': session.page, 'language': session.language,
            'status': session.status, 'expires_at': session.expires_at.isoformat(),
            'revision': session.revision,
        })
    if session.status == 'completed':
        return Response({'detail': 'This response session is already completed.'}, status=409)
    if session.status == 'abandoned' or expired:
        return Response({'detail': 'This response session has expired.'}, status=410)
    if request.method == 'DELETE':
        session.answers = {}
        session.status = 'abandoned'
        session.save(update_fields=['answers', 'status', 'updated_at'])
        return Response({
            'status': session.status, 'saved_at': session.updated_at.isoformat(),
            'expires_at': session.expires_at.isoformat(),
        })
    if not isinstance(request.data, dict): raise ValidationError('Expected an object.')
    data = request.data
    if 'answers' in data:
        answers = data['answers']
        if not isinstance(answers, dict): raise ValidationError({'answers': 'Expected an object mapping question IDs to values.'})
        # Only fetch types for the submitted page, even on long questionnaires.
        submitted = {}
        for key, value in answers.items():
            raw = str(key)
            if (isinstance(key, bool) or not isinstance(key, (int, str))
                    or not raw.isdecimal() or len(raw) > 19 or not 0 < int(raw) < 2**63):
                raise ValidationError({'answers': 'Invalid question ID.'})
            if int(raw) in submitted:
                raise ValidationError({'answers': 'Duplicate question ID.'})
            submitted[int(raw)] = value
        question_types = dict(Question.objects.filter(
            section__survey=survey, pk__in=submitted,
        ).values_list('pk', 'question_type'))
        cleaned = {}
        for question_id, value in submitted.items():
            if question_id not in question_types:
                raise ValidationError({'answers': f'Question {question_id} is not part of this survey.'})
            if question_types[question_id] == 'file_upload' and value not in (None, ''):
                from app.surveys.services.uploads import require_enabled, owned_upload
                require_enabled()
                owned_upload(session, question_id, value)
            cleaned[str(question_id)] = value
        session.answers = cleaned
    if 'page' in data:
        page = data['page']
        if isinstance(page, bool) or not isinstance(page, int) or page < 0:
            raise ValidationError({'page': 'Page must be a nonnegative integer.'})
        session.page = page
    if 'language' in data:
        language = data['language']
        if language not in ('fa', 'en', 'fr'): raise ValidationError('Invalid response language.')
        session.language = language
    session.updated_at = now
    session.save(update_fields=['answers', 'page', 'language', 'updated_at'])
    if session.answers and session.participant_id and not session.is_test:
        Participant.objects.filter(pk=session.participant_id, first_saved_at=None).update(first_saved_at=now)
    return Response({
        'status': session.status, 'saved_at': session.updated_at.isoformat(),
        'expires_at': session.expires_at.isoformat(),
    })


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([SubmissionThrottle])
@transaction.atomic
def submit(request, pk, offline=False):
    if not isinstance(request.data,dict): raise ValidationError('Expected an object.')
    # X-15: no survey-row lock here. Concurrent submissions used to serialize
    # on the Survey row (the dominant capacity cost); uniqueness is enforced
    # by the unique_survey_response_id constraint with an IntegrityError
    # fallback below, and quota-holding surveys lock only their quota row.
    survey = get_object_or_404(Survey, pk=pk)
    token = request.data.get('token') or request.query_params.get('token')
    try: response_id = str(uuid.UUID(request.data.get('response_id','')))
    except (ValueError,TypeError,AttributeError): raise ValidationError({'response_id':'A UUID response ID is required.'})
    previous = survey.submissions.filter(response_id=response_id).first()
    if previous:
        if previous.participant_id:
            owner = participant_for_token(survey, token) if token else None
            if owner is None or owner.pk != previous.participant_id: raise ValidationError('Invalid invitation token.')
        return Response({'id':previous.id,'status':'completed'})
    if offline:
        from django.core import signing
        survey = get_object_or_404(Survey.objects.select_for_update(), pk=pk)
        if not offline_allowed(survey):
            return Response({'code': 'offline_unavailable'}, status=403)
        ticket = request.data.get('ticket')
        if not isinstance(ticket, str) or len(ticket) > 512:
            raise ValidationError('Invalid ticket.')
        try:
            identity = signing.loads(ticket, salt='survey.offline', max_age=86400)
        except signing.SignatureExpired:
            return Response({'code': 'ticket_expired'}, status=409)
        except signing.BadSignature:
            raise ValidationError('Invalid ticket.')
        if identity[:2] != [survey.pk, survey.published_revision]:
            return Response({'code': 'version_conflict'}, status=409)
        try:
            survey_open(survey)
        except ValidationError:
            return Response({'code': 'survey_closed'}, status=409)
    session = ResponseSession.objects.select_for_update().filter(survey=survey, response_id=response_id).first()
    resume_token = request.data.get('resume_token') or request.headers.get('X-Resume-Token')
    if session and resume_token is not None and (
        not isinstance(resume_token, str) or not secrets.compare_digest(resume_token, session.resume_token)
    ):
        return Response({'detail': 'Invalid resume token.'}, status=403)
    if token is None and session and session.participant_id:
        # Legacy rows still carry the raw token; digest-only participants
        # cannot be re-identified without the client resending it.
        token = session.participant.token
    participant = available(survey, token)
    if offline and identity != offline_identity(survey, participant):
        return Response({'code': 'invitation_mismatch'}, status=403)
    if session and session.revision != survey.published_revision:
        raise ValidationError('This session belongs to another published revision.')
    if session and session.participant_id and (participant is None or participant.pk != session.participant_id):
        raise ValidationError('Invalid invitation token.')
    rows = request.data.get('answers')
    if not isinstance(rows,list) or len(rows)>1000: raise ValidationError({'answers':'Expected an array.'})
    values = {}
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('question'),int) or row['question'] in values: raise ValidationError('Invalid or duplicate question.')
        values[row['question']] = row.get('answer_value', row.get('value',row.get('answer_text')))
    # X-16: the submit path only serves the published revision, whose structure
    # is immutable, so the question list comes from the process-local cache
    # (services/validation.cached_questions). No other submit behaviour changes.
    authored = cached_questions(survey)
    visible = list(path(authored, values))
    allowed = {q.id:q for q in visible}
    if set(values) - set(allowed): raise ValidationError('Answers contain unknown or hidden questions.')
    errors = {}
    for q in visible:
        try: validate_value(q,values.get(q.id))
        except ValidationError as exc: errors[str(q.id)] = exc.detail
    if errors: raise ValidationError({'answers':errors})
    language = request.data.get("language", survey.settings.get("language", "fa"))
    if language not in ("fa", "en", "fr"):
        raise ValidationError("Invalid response language.")
    # B-5: quota-holding surveys gate capacity here and confirm the slot only
    # after the submission row exists, all under the quota row lock.
    quota = quota_service.lock_quota(survey)
    if quota is not None:
        quota_service.check_submit_capacity(quota, response_id)
    metadata = {'response_id':response_id, 'language':language}
    if survey.settings.get('randomize_options') or survey.settings.get('randomize_questions'):
        metadata['display_order'] = display_order(visible, survey.settings, response_id, authored)
    private = anonymous(survey, participant)
    if private and session:
        raise ValidationError('Anonymous submissions cannot use saved sessions.')
    try:
        with transaction.atomic():
            submission = Submission.objects.create(
                survey=survey, participant=None if private else participant, response_id=response_id,
                revision=survey.published_revision, metadata=metadata,
                ip_address=None if private else request.META.get('REMOTE_ADDR'),
            )
    except IntegrityError:
        # The savepoint rollback leaves the transaction usable. At READ COMMITTED
        # the winning transaction is visible once the unique check unblocks.
        previous = survey.submissions.filter(response_id=response_id).first()
        if not previous:
            raise
        if previous.participant_id and (not participant or previous.participant_id != participant.pk):
            raise ValidationError('Invalid invitation token.')
        return Response({'id': previous.id, 'status': 'completed'})
    from app.surveys.services.billing import record_usage
    record_usage(survey.tenant_id, 'submission', f'{survey.pk}/{response_id}')
    if any(q.question_type == 'file_upload' for q in visible):
        from app.surveys.services.uploads import bind_uploads
        bind_uploads(submission, session, resume_token, allowed, values)
    Answer.objects.bulk_create([
        Answer(
            submission=submission,
            question=allowed[key],
            answer_value=value,
            answer_text=value if isinstance(value, str) else '',
            selected_option_ids=(
                selected_ids(allowed[key], value)
                if allowed[key].question_type in CHOICE_TYPES else []
            ),
        )
        for key, value in values.items()
    ])
    if participant and not private:
        from django.db.models.functions import Coalesce
        from django.db.models import Value
        now = timezone.now()
        Participant.objects.filter(pk=participant.pk).update(
            started_at=Coalesce('started_at', Value(now)), completed_at=now,
        )
    if session:
        if session.participant_id is None and participant is not None:
            session.participant = participant
        session.status = 'completed'
        session.completed_at = timezone.now()
        session.answers = {}
        session.save(update_fields=['status', 'completed_at', 'answers', 'participant', 'updated_at'])
    if quota is not None:
        quota_service.confirm_submit_slot(quota, response_id)
    from app.surveys.services.quality import flag_submission
    flag_submission(submission, session=session, participant=participant, survey=survey)
    from app.surveys.services.webhooks import enqueue
    enqueue(submission)
    return Response({'id':submission.id,'status':'completed'},status=201)
