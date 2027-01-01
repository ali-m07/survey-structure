"""Operations workflow endpoints (X-10), mounted under
``/api/v1/survey/workflows/...``.

Permission mapping (reuses existing keys):

* template CRUD: ``edit_surveys`` (organization level)
* case create/submit/resubmit/cancel: the case creator, or ``edit_surveys``
  for submit; cancel also allows ``manage_members``
* vote/delegate: membership in the active stage's roles (permission keys
  or ``user:username`` entries) — checked server-side per vote
* escalate: ``manage_members`` (manual; no automatic SLA scheduler exists)
* export: ``export`` on the case's survey when one is linked, otherwise
  ``export`` at the organization level
* tracking page: public ``AllowAny`` with a submission-scope throttle and
  a minimal payload (code, title, status, current stage name, timestamps)

Visibility rule for the case list and detail (documented per the story):
an authenticated organization member sees the cases in their tenant where
they are the creator, an approver of the active stage, or they hold
``view_responses`` on the case's linked survey. Everyone else — including
uninvolved members of the same tenant — gets 404.

In-flight protection: a case freezes the template stages into
``Case.stage_snapshot`` at submission; editing a template is refused with
409 while any case is in flight (draft or later), so template edits never
shift running workflows.

Attachments are metadata-only (issue #19): names are validated, declared
sizes bounded, and every stored entry carries
``storage: 'pending_real_storage'``; downloading attachment content is
refused with 503 until real storage exists.
"""
import csv
import io

from django.contrib.auth.models import User
from django.db import transaction
from django.http import Http404, HttpResponse
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from app.surveys.models import AuditEvent, Case, CaseVote, Survey, WorkflowTemplate
from app.surveys.services import workflow as service
from .access import allowed_surveys, organization_member, require_org_permission, require_permission, tenant

PAGE_SIZE = 20
MAX_ATTACHMENTS = 20
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
TEMPLATE_FIELDS = {'name', 'stages'}
CASE_FIELDS = {'template', 'survey', 'title', 'data', 'attachments'}


class TrackingThrottle(AnonRateThrottle):
    scope = 'submission'


def _audit(request, action, obj, **detail):
    AuditEvent.objects.create(
        tenant_id=tenant(request), user=request.user, action=action,
        object_id=str(obj.pk),
        detail={'model': obj._meta.model_name, **detail},
    )


def _template_payload(template):
    return {
        'id': template.pk, 'name': template.name, 'stages': template.stages,
        'created_at': template.created_at.isoformat(),
        'updated_at': template.updated_at.isoformat(),
    }


def _in_flight(template):
    return template.cases.exclude(status='cancelled').exists()


# --- Templates -----------------------------------------------------------------

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def templates(request):
    member = organization_member(request, write=request.method == 'POST')
    if request.method == 'POST':
        require_org_permission(request, 'edit_surveys')
        data = request.data if isinstance(request.data, dict) else {}
        if set(data) - TEMPLATE_FIELDS:
            raise ValidationError({'detail': 'Unknown field.'})
        name = data.get('name')
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
            raise ValidationError({'name': 'Provide a name up to 255 characters.'})
        if WorkflowTemplate.objects.filter(tenant_id=member.tenant_id, name=name.strip()).exists():
            raise ValidationError({'name': 'A template with this name already exists.'})
        template = WorkflowTemplate.objects.create(
            tenant_id=member.tenant_id, name=name.strip(),
            stages=service.validate_stages(data.get('stages')),
            created_by_id=str(request.user.pk),
        )
        _audit(request, 'create.workflow_template', template)
        return Response(_template_payload(template), status=201)
    rows = WorkflowTemplate.objects.filter(tenant_id=member.tenant_id).order_by('name', 'id')
    return Response({'count': rows.count(),
                     'results': [_template_payload(row) for row in rows]})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def template_detail(request, pk):
    member = organization_member(request, write=request.method == 'PATCH')
    template = get_object_or_404(WorkflowTemplate.objects.select_for_update(),
                                 pk=pk, tenant_id=member.tenant_id)
    if request.method == 'GET':
        return Response(_template_payload(template))
    require_org_permission(request, 'edit_surveys')
    data = request.data if isinstance(request.data, dict) else {}
    if set(data) - TEMPLATE_FIELDS:
        raise ValidationError({'detail': 'Unknown field.'})
    if 'name' in data:
        name = data['name']
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
            raise ValidationError({'name': 'Provide a name up to 255 characters.'})
        if (WorkflowTemplate.objects.filter(tenant_id=member.tenant_id, name=name.strip())
                .exclude(pk=template.pk).exists()):
            raise ValidationError({'name': 'A template with this name already exists.'})
        template.name = name.strip()
    if 'stages' in data:
        # In-flight cases keep their snapshot; a template with live cases
        # cannot be edited at all (409) so no workflow ever shifts under
        # a running approval.
        if _in_flight(template):
            return Response({'code': 'template_in_use',
                             'detail': 'Cases are in flight on this template; '
                                       'their snapshots are frozen.'}, status=409)
        template.stages = service.validate_stages(data['stages'])
    template.save()
    _audit(request, 'update.workflow_template', template)
    return Response(_template_payload(template))


# --- Cases ---------------------------------------------------------------------

def _clean_attachments(raw):
    if not isinstance(raw, list) or len(raw) > MAX_ATTACHMENTS:
        raise ValidationError({'attachments': f'Provide up to {MAX_ATTACHMENTS} attachment objects.'})
    cleaned = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict) or set(entry) - {'name', 'size', 'content_hash'}:
            raise ValidationError({'attachments': {index: 'Expected {name, size, content_hash}.'}})
        name = entry.get('name')
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValidationError({'attachments': {index: {'name': 'Provide a name up to 200 characters.'}}})
        size = entry.get('size')
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_ATTACHMENT_BYTES:
            raise ValidationError({'attachments': {index: {'size': 'Declared size must be at most 10 MB.'}}})
        content_hash = entry.get('content_hash')
        if not isinstance(content_hash, str) or len(content_hash) > 128:
            raise ValidationError({'attachments': {index: {'content_hash': 'Provide the content hash.'}}})
        # Metadata only: real file storage is pending (issue #19), so the
        # entry is flagged and downloads are refused with 503.
        cleaned.append({
            'name': name.strip(), 'size': size, 'content_hash': content_hash,
            'storage': 'pending_real_storage',
        })
    return cleaned


def _case_payload(case, include_detail=False):
    stages = list(case.stages.order_by('index'))
    snapshot = case.stage_snapshot or []
    current = stages[case.current_stage_index] if case.current_stage_index < len(stages) else None
    body = {
        'id': case.pk,
        'tracking_code': case.tracking_code,
        'template': case.template_id,
        'template_name': case.template.name,
        'survey': case.survey_id,
        'title': case.title,
        'created_by': case.created_by_id,
        'status': case.status,
        'current_stage_index': case.current_stage_index,
        'current_stage': (snapshot[current.index].get('id') if current is not None
                           and current.index < len(snapshot) else None),
        'created_at': case.created_at.isoformat(),
        'updated_at': case.updated_at.isoformat(),
        'closed_at': case.closed_at.isoformat() if case.closed_at else None,
    }
    if include_detail:
        body['data'] = case.data
        body['stage_snapshot'] = case.stage_snapshot
        body['attachments'] = case.attachments
        body['stages'] = [{
            'index': stage.index, 'id': stage.stage_id, 'mode': stage.mode,
            'quorum': stage.quorum, 'state': stage.state,
            'entered_at': stage.entered_at.isoformat() if stage.entered_at else None,
            'exited_at': stage.exited_at.isoformat() if stage.exited_at else None,
        } for stage in stages]
        body['votes'] = [{
            'id': vote.pk, 'stage': vote.stage.index, 'action': vote.action,
            'voter': vote.voter_id, 'voter_name': vote.voter.username,
            'delegate_to': vote.delegate_to.username if vote.delegate_to_id else None,
            'note': vote.note, 'created_at': vote.created_at.isoformat(),
        } for vote in case.votes.select_related('voter', 'delegate_to').order_by('pk')]
        body['events'] = [{
            'id': event.pk, 'kind': event.kind, 'detail': event.detail,
            'actor': event.actor.username if event.actor_id else None,
            'created_at': event.created_at.isoformat(),
        } for event in case.events.order_by('pk')]
    return body


def _scoped_cases(request):
    """A workflow role must never bypass the linked survey's workspace."""
    return Case.objects.filter(tenant_id=tenant(request)).filter(
        Q(survey_id__isnull=True) | Q(survey_id__in=allowed_surveys(request).values('pk'))
    )


def _visible_case(request, pk):
    """Fetch a case the requesting member is involved with, else 404.

    Involved = creator, approver of the active stage, or ``view_responses``
    on the case's linked survey (documented visibility rule). Uninvolved
    members of the same tenant get 404, like cross-tenant callers.
    """
    member = organization_member(request)
    case = get_object_or_404(
        _scoped_cases(request).select_related('template', 'survey'), pk=pk, tenant_id=member.tenant_id)
    if case.created_by_id == request.user.pk:
        return case
    stage = case.stages.filter(index=case.current_stage_index).first()
    if stage is not None and request.user.pk in service.stage_voters(case, stage):
        return case
    if case.survey is not None:
        from .access import has_permission
        if has_permission(request, 'view_responses', case.survey):
            return case
    raise Http404('You are not involved with this case.')


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cases(request):
    member = organization_member(request, write=request.method == 'POST')
    if request.method == 'POST':
        require_org_permission(request, 'edit_surveys')
        data = request.data if isinstance(request.data, dict) else {}
        if set(data) - CASE_FIELDS:
            raise ValidationError({'detail': 'Unknown field.'})
        for field in ('template', 'survey'):
            if field == 'survey' and data.get(field) is None:
                continue
            if type(data.get(field)) is not int or not 0 < data[field] < 2**63:
                raise ValidationError({field: 'Expected a positive identifier.'})
        template = WorkflowTemplate.objects.filter(pk=data.get('template'),
                                                   tenant_id=member.tenant_id).first()
        if template is None:
            raise ValidationError({'template': 'Unknown workflow template.'})
        survey = None
        if data.get('survey') is not None:
            survey = allowed_surveys(request, write=True).filter(pk=data['survey']).first()
            if survey is None:
                raise ValidationError({'survey': 'Unknown survey.'})
            require_permission(request, 'edit_surveys', survey)
        title = data.get('title')
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 255:
            raise ValidationError({'title': 'Provide a title up to 255 characters.'})
        case_data = data.get('data', {})
        if not isinstance(case_data, dict):
            raise ValidationError({'data': 'Expected an object of form answers.'})
        attachments = _clean_attachments(data.get('attachments', []))
        case = Case.objects.create(
            tenant_id=member.tenant_id, template=template, survey=survey,
            tracking_code=service.new_tracking_code(), title=title.strip(),
            created_by=request.user, data=case_data, attachments=attachments,
        )
        service._record(case, 'case.created', actor=request.user)
        _audit(request, 'create.case', case, template=template.pk, survey=survey.pk if survey else None)
        return Response(_case_payload(case), status=201)
    rows = _scoped_cases(request).select_related('template', 'survey')
    status = request.query_params.get('status')
    if status:
        if status not in dict(Case.STATUS_CHOICES):
            raise ValidationError({'status': 'Unknown case status.'})
        rows = rows.filter(status=status)
    visible = []
    for case in rows.order_by('-pk'):
        payload = None
        if case.created_by_id == request.user.pk:
            visible.append(_case_payload(case))
            continue
        stage = case.stages.filter(index=case.current_stage_index).first()
        if stage is not None and request.user.pk in service.stage_voters(case, stage):
            visible.append(_case_payload(case))
            continue
        if case.survey is not None:
            from .access import has_permission
            if has_permission(request, 'view_responses', case.survey):
                visible.append(_case_payload(case))
    page = request.query_params.get('page', '1')
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1
    if page < 1:
        raise ValidationError({'page': 'Page must be a positive integer.'})
    start = (page - 1) * PAGE_SIZE
    return Response({'count': len(visible), 'results': visible[start:start + PAGE_SIZE]})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def case_detail(request, pk):
    case = _visible_case(request, pk)
    return Response(_case_payload(case, include_detail=True), headers={'Cache-Control': 'private, no-store'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def case_submit(request, pk):
    member = organization_member(request)
    case = get_object_or_404(_scoped_cases(request).select_for_update(), pk=pk, tenant_id=member.tenant_id)
    # Only the creator (or a member with edit_surveys) submits.
    if case.created_by_id != request.user.pk:
        require_org_permission(request, 'edit_surveys')
    if case.status != 'draft':
        return Response({'code': 'not_draft', 'detail': 'Only draft cases can be submitted.'},
                        status=409)
    if not isinstance(case.data, dict) or not case.data:
        raise ValidationError({'data': 'Fill the form data before submitting.'})
    # Freeze the template stages: later template edits never reach this case.
    case.stage_snapshot = service.validate_stages(list(case.template.stages))
    case.status = 'in_stage'
    case.save(update_fields=['stage_snapshot', 'status', 'updated_at'])
    service.materialize_stages(case, case.stage_snapshot)
    service._record(case, 'case.submitted', actor=request.user)
    _audit(request, 'submit.case', case, template=case.template_id)
    return Response(_case_payload(case, include_detail=True))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def case_resubmit(request, pk):
    member = organization_member(request)
    case = get_object_or_404(_scoped_cases(request).select_for_update(), pk=pk, tenant_id=member.tenant_id)
    if case.created_by_id != request.user.pk:
        raise PermissionDenied('Only the submitter can resubmit this case.')
    if case.status not in ('returned', 'draft'):
        return Response({'code': 'not_resubmittable',
                         'detail': 'Only returned or draft cases can be resubmitted.'}, status=409)
    data = request.data if isinstance(request.data, dict) else {}
    if 'data' in data:
        if not isinstance(data['data'], dict) or not data['data']:
            raise ValidationError({'data': 'Fill the form data before resubmitting.'})
        case.data = data['data']
        case.save(update_fields=['data', 'updated_at'])
    if not case.data:
        raise ValidationError({'data': 'Fill the form data before resubmitting.'})
    if not case.stage_snapshot:
        case.stage_snapshot = service.validate_stages(list(case.template.stages))
        case.save(update_fields=['stage_snapshot', 'updated_at'])
    # A return resets every stage to pending and stage 0 to active; votes
    # from the previous round are discarded (documented simplification).
    service.reset_stages(case)
    service._record(case, 'case.resubmitted', actor=request.user)
    _audit(request, 'resubmit.case', case, template=case.template_id)
    return Response(_case_payload(case, include_detail=True))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def case_vote(request, pk):
    member = organization_member(request)
    case = get_object_or_404(_scoped_cases(request).select_related('template'), pk=pk, tenant_id=member.tenant_id)
    data = request.data if isinstance(request.data, dict) else {}
    action = data.get('action')
    if action not in dict(CaseVote.ACTION_CHOICES):
        raise ValidationError({'action': 'Use approve, reject, return or delegate.'})
    note = data.get('note', '')
    if not isinstance(note, str) or len(note) > 2000:
        raise ValidationError({'note': 'Provide text up to 2000 characters.'})
    delegate_to = None
    if action == 'delegate':
        target = data.get('delegate_to')
        if not isinstance(target, str) or not target.strip():
            raise ValidationError({'delegate_to': 'Provide the delegate username.'})
        delegate_to = User.objects.filter(username=target.strip()).first()
        if delegate_to is None:
            raise ValidationError({'delegate_to': 'Unknown user.'})
    try:
        vote, case, outcome = service.apply_vote(case, action, request.user, note, delegate_to)
    except service.AlreadyDecided as decided:
        return Response(decided.detail, status=409)
    _audit(request, f'{action}.case', case, stage=case.current_stage_index, outcome=outcome)
    return Response({
        'vote': vote.pk, 'action': vote.action, 'outcome': outcome,
        'case_status': case.status,
        'current_stage_index': case.current_stage_index,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def case_cancel(request, pk):
    member = organization_member(request)
    case = get_object_or_404(_scoped_cases(request).select_for_update(), pk=pk, tenant_id=member.tenant_id)
    if case.created_by_id != request.user.pk:
        # Only the creator or an admin (manage_members) can cancel.
        require_org_permission(request, 'manage_members')
    if case.status in ('approved', 'rejected', 'cancelled', 'closed'):
        return Response({'code': 'already_decided',
                         'detail': 'This case is already decided.'}, status=409)
    now = timezone.now()
    case.status = 'cancelled'
    case.closed_at = now
    case.save(update_fields=['status', 'closed_at', 'updated_at'])
    service._record(case, 'case.cancelled', actor=request.user)
    _audit(request, 'cancel.case', case)
    return Response(_case_payload(case))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def case_escalate(request, pk):
    member = organization_member(request)
    require_org_permission(request, 'manage_members')
    case = get_object_or_404(_scoped_cases(request).select_for_update(), pk=pk, tenant_id=member.tenant_id)
    # Manual escalation listing (no automatic SLA scheduler exists in this
    # slice): overdue active stages are recorded as escalation events.
    overdue = service.overdue_stages(case)
    for stage, hours in overdue:
        service._record(case, 'case.escalated', actor=request.user,
                        stage=stage.index, sla_hours=hours)
    _audit(request, 'escalate.case', case, overdue=len(overdue))
    return Response({'overdue': [
        {'stage': stage.index, 'id': stage.stage_id, 'sla_hours': hours}
        for stage, hours in overdue
    ]})


def _guard(value):
    """CSV formula-injection guard (same contract as the other exports)."""
    text = str(value)
    return "'" + text if text.startswith(('=', '+', '-', '@')) else text


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def case_export(request, pk):
    member = organization_member(request)
    case = _visible_case(request, pk)
    if case.survey is not None:
        require_permission(request, 'export', case.survey)
    else:
        require_org_permission(request, 'export')
    fmt = request.query_params.get('format', 'json')
    _audit(request, 'export.case', case, format=fmt)
    if fmt == 'json':
        return Response(_case_payload(case, include_detail=True),
                        headers={'Cache-Control': 'private, no-store'})
    if fmt != 'csv':
        raise ValidationError({'format': 'Use json or csv.'})
    body = _case_payload(case, include_detail=True)
    output = io.StringIO()
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(['kind', 'stage', 'actor', 'action', 'detail', 'created_at'])
    for event in body['events']:
        writer.writerow([
            _guard(event['kind']), _guard(event['detail'].get('stage', '')),
            _guard(event['actor'] or ''), _guard(event['detail'].get('outcome', '')),
            _guard(event['detail']), _guard(event['created_at']),
        ])
    for vote in body['votes']:
        writer.writerow([
            _guard('vote'), _guard(vote['stage']), _guard(vote['voter_name']),
            _guard(vote['action']), _guard(vote['note']), _guard(vote['created_at']),
        ])
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="case-{case.tracking_code}.csv"'
    response['Cache-Control'] = 'private, no-store'
    response.write('\ufeff')
    response.write(output.getvalue())
    return response


@api_view(['GET'])
@permission_classes([AllowAny])
@throttle_classes([TrackingThrottle])
def case_track(request, tracking_code):
    """Public tracking page: minimal, non-sensitive payload only."""
    case = Case.objects.filter(tracking_code=tracking_code).first()
    if case is None:
        return Response({'detail': 'Unknown tracking code.'}, status=404)
    snapshot = case.stage_snapshot or []
    current = snapshot[case.current_stage_index].get('id') \
        if case.current_stage_index < len(snapshot) else None
    last_event = case.events.order_by('-pk').first()
    return Response({
        'tracking_code': case.tracking_code,
        'title': case.title,
        'status': case.status,
        'current_stage': current,
        'created_at': case.created_at.isoformat(),
        'last_event_kind': last_event.kind if last_event else None,
        'last_event_at': last_event.created_at.isoformat() if last_event else None,
    }, headers={'Cache-Control': 'private, no-store'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def case_attachment(request, pk):
    """Attachment metadata is served; content downloads stay blocked (503)
    until real file storage lands (issue #19)."""
    _visible_case(request, pk)
    return Response({'detail': 'attachment storage not configured'}, status=503)
