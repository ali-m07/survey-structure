"""Review comments, survey activity feed and draft review handoff (issue #14).

Permission model
----------------
* Reading comments and activity only requires read access to the survey
  (``allowed_surveys(request)``), which also scopes everything to the caller's
  organization; surveys in another tenant resolve to 404.
* Posting a comment requires write access (``allowed_surveys(request, True)``)
  or, for read-only members, an explicit opt-in on the survey:
  ``survey.settings["allow_viewer_comments"] is True``. The setting is read
  directly from the JSON settings and defaults to false.
* Resolving, reopening, editing and deleting a comment require write access
  or being the comment's author.
* Review status changes require write access. They only touch
  ``survey.settings["review"]`` metadata and never bump ``survey.revision``,
  so a review handoff does not invalidate in-flight draft edits.
"""
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AuditEvent, Question, SurveyComment
from .access import allowed_surveys, audit, require_permission

COMMENT_MAX_LENGTH = 4000
REVIEW_NOTE_MAX_LENGTH = 500
REVIEW_STATUSES = ('draft', 'in_review', 'approved', 'changes_requested')
ACTIVITY_PAGE_SIZE = 50
ACTIVITY_DETAIL_KEYS = ('model', 'survey_id', 'question_id', 'section_id')


def _can_write(request, survey):
    try:
        return allowed_surveys(request, True).filter(pk=survey.pk).exists()
    except PermissionDenied:
        return False


def _viewer_comments_allowed(survey):
    settings = survey.settings
    return isinstance(settings, dict) and settings.get('allow_viewer_comments', False) is True


def _can_comment(request, survey):
    return _can_write(request, survey) or _viewer_comments_allowed(survey)


def _int_id(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValidationError({field: 'Provide an id.'})
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({field: 'Provide an id.'})


def _clean_body(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({'body': 'Write a comment.'})
    if len(value) > COMMENT_MAX_LENGTH:
        raise ValidationError({'body': f'Comments are limited to {COMMENT_MAX_LENGTH} characters.'})
    return value.strip()


def _comment_payload(comment, replies=None):
    question = comment.question if comment.question_id else None
    return {
        'id': comment.id,
        'question': comment.question_id,
        'question_text': question.question_text if question else None,
        'revision': comment.revision,
        'body': comment.body,
        'status': comment.status,
        'parent': comment.parent_id,
        'resolved_by_id': comment.resolved_by_id,
        'resolved_at': comment.resolved_at.isoformat() if comment.resolved_at else None,
        'created_by_id': comment.created_by_id,
        'created_by_name': comment.created_by_name,
        'created_at': comment.created_at.isoformat(),
        'updated_at': comment.updated_at.isoformat(),
        'replies': [_comment_payload(reply, []) for reply in (replies or [])],
    }


def _audit_comment(request, verb, comment):
    AuditEvent.objects.create(
        tenant_id=comment.survey.tenant_id,
        user=request.user,
        action=verb,
        object_id=str(comment.pk),
        detail={
            'model': 'surveycomment',
            'survey_id': comment.survey_id,
            'question_id': comment.question_id,
        },
    )


def _list_comments(request, pk):
    survey = get_object_or_404(allowed_surveys(request), pk=pk)
    state = request.query_params.get('status', 'all')
    if state not in ('open', 'resolved', 'all'):
        raise ValidationError({'status': 'Use open, resolved or all.'})
    threads = SurveyComment.objects.filter(survey=survey, parent__isnull=True).select_related('question')
    if state != 'all':
        threads = threads.filter(status=state)
    question = request.query_params.get('question')
    if question not in (None, ''):
        threads = threads.filter(question_id=_int_id(question, 'question'))
    threads = list(threads.order_by('created_at', 'id'))
    replies = {}
    if threads:
        nested = SurveyComment.objects.filter(
            parent_id__in=[thread.id for thread in threads]
        ).select_related('question').order_by('created_at', 'id')
        for reply in nested:
            replies.setdefault(reply.parent_id, []).append(reply)
    results = [_comment_payload(thread, replies.get(thread.id, [])) for thread in threads]
    return Response({'count': len(results), 'results': results})


@transaction.atomic
def _create_comment(request, pk):
    survey = get_object_or_404(allowed_surveys(request), pk=pk)
    if not _can_comment(request, survey):
        raise PermissionDenied('This role is read only.')
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    body = _clean_body(request.data.get('body'))
    parent = None
    raw_parent = request.data.get('parent')
    if raw_parent not in (None, ''):
        parent = SurveyComment.objects.select_related('question').filter(
            pk=_int_id(raw_parent, 'parent'), survey=survey
        ).first()
        if parent is None:
            raise ValidationError({'parent': 'Reply to a comment on this survey.'})
        if parent.parent_id is not None:
            raise ValidationError({'parent': 'Replies cannot be nested.'})
    question = None
    raw_question = request.data.get('question')
    if raw_question not in (None, ''):
        question = Question.objects.filter(
            pk=_int_id(raw_question, 'question'), section__survey=survey
        ).first()
        if question is None:
            raise ValidationError({'question': 'Question does not belong to this survey.'})
    if parent is not None:
        if question is None:
            question = parent.question
        elif parent.question_id is not None and question.pk != parent.question_id:
            raise ValidationError({'question': 'Question does not match the parent comment.'})
    comment = SurveyComment.objects.create(
        survey=survey,
        question=question,
        parent=parent,
        revision=survey.revision,
        body=body,
        created_by_id=str(request.user.pk),
        created_by_name=request.user.username[:150],
    )
    _audit_comment(request, 'comment.create', comment)
    return Response(_comment_payload(comment, []), status=201)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def comments(request, pk):
    if request.method == 'GET':
        return _list_comments(request, pk)
    return _create_comment(request, pk)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def comment_detail(request, pk):
    comment = get_object_or_404(
        SurveyComment.objects.select_related('survey', 'question').filter(
            survey__pk__in=allowed_surveys(request).values('pk')
        ),
        pk=pk,
    )
    is_author = comment.created_by_id == str(request.user.pk)
    can_write = _can_write(request, comment.survey)
    if not (is_author or can_write):
        raise PermissionDenied('Only the author or an editor can change this comment.')
    if request.method == 'DELETE':
        _audit_comment(request, 'comment.delete', comment)
        comment.delete()
        return Response(status=204)
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    data = request.data
    has_status = 'status' in data
    has_body = 'body' in data
    if not has_status and not has_body:
        raise ValidationError('Provide status or body.')
    new_status = data.get('status')
    if has_status and new_status not in ('open', 'resolved'):
        raise ValidationError({'status': 'Use open or resolved.'})
    new_body = _clean_body(data.get('body')) if has_body else None
    with transaction.atomic():
        comment = SurveyComment.objects.select_for_update(of=('self',)).select_related('survey', 'question').get(pk=comment.pk)
        if has_body:
            comment.body = new_body
        if has_status:
            if new_status == 'resolved':
                if comment.status != 'resolved':
                    comment.status = 'resolved'
                    comment.resolved_by_id = str(request.user.pk)
                    comment.resolved_at = timezone.now()
            else:
                comment.status = 'open'
                comment.resolved_by_id = None
                comment.resolved_at = None
        comment.save()
        _audit_comment(request, 'comment.update', comment)
        replies = []
        if comment.parent_id is None:
            replies = list(comment.replies.select_related('question').order_by('created_at', 'id'))
    return Response(_comment_payload(comment, replies))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def survey_activity(request, pk):
    survey = get_object_or_404(allowed_surveys(request), pk=pk)
    try:
        page = int(request.query_params.get('page', 1))
    except (TypeError, ValueError):
        raise ValidationError({'page': 'Provide a page number.'})
    if not 1 <= page <= 1000000:
        raise ValidationError({'page': 'Provide a page number.'})
    events = AuditEvent.objects.filter(
        tenant_id=survey.tenant_id, detail__survey_id=survey.id
    ).select_related('user').order_by('-created_at', '-id')
    count = events.count()
    start = (page - 1) * ACTIVITY_PAGE_SIZE
    results = []
    for event in events[start:start + ACTIVITY_PAGE_SIZE]:
        detail = event.detail if isinstance(event.detail, dict) else {}
        results.append({
            'id': event.id,
            'action': event.action,
            'model': detail.get('model'),
            'created_at': event.created_at.isoformat(),
            'user': event.user.username if event.user_id and event.user else None,
            'detail': {key: detail[key] for key in ACTIVITY_DETAIL_KEYS if key in detail},
        })
    return Response({'count': count, 'results': results})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def survey_review(request, pk):
    survey = get_object_or_404(allowed_surveys(request, True).select_for_update(), pk=pk)
    require_permission(request, 'edit_surveys', survey)
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    status_value = request.data.get('status')
    if status_value not in REVIEW_STATUSES:
        raise ValidationError({'status': 'Use draft, in_review, approved or changes_requested.'})
    note = request.data.get('note', '')
    if note is None:
        note = ''
    if not isinstance(note, str):
        raise ValidationError({'note': 'Provide a note.'})
    if len(note) > REVIEW_NOTE_MAX_LENGTH:
        raise ValidationError({'note': f'Notes are limited to {REVIEW_NOTE_MAX_LENGTH} characters.'})
    settings = dict(survey.settings) if isinstance(survey.settings, dict) else {}
    review = {
        'status': status_value,
        'note': note.strip(),
        'by_id': str(request.user.pk),
        'at': timezone.now().isoformat(),
        'revision': survey.revision,
    }
    settings['review'] = review
    survey.settings = settings
    # Metadata only: keep the revision untouched so draft editors are not
    # forced into a conflict by a review handoff.
    survey.save(update_fields=['settings', 'updated_at'])
    audit(request, 'review.survey', survey)
    return Response(review)
