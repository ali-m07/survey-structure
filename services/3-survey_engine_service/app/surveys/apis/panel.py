"""Research panel endpoints (X-11), mounted under ``/api/v1/survey/panel/...``.

Permission mapping (reuses existing keys): panel management and sends
require ``manage_members``; the opt-out endpoint requires only membership
(read) so a member-facing flow can call it. Cross-tenant ids resolve to
404; viewers get 403 on every write.
"""
import csv
import io

from django.core.exceptions import ValidationError as InvalidEmail
from django.core.validators import validate_email
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import (
    AuditEvent, PanelContactCap, PanelFraudFlag, PanelInvitationLog, PanelMember,
    PanelSegment, Survey,
)
from app.surveys.services import panel as service
from .access import organization_member, require_org_permission, tenant

PAGE_SIZE = 50
IMPORT_MAX_BYTES = 5 * 1024 * 1024
IMPORT_MAX_ROWS = 10_000
SAMPLE_ROWS = 20


def _audit(request, action, obj, **detail):
    AuditEvent.objects.create(
        tenant_id=tenant(request), user=request.user, action=action,
        object_id=str(obj.pk),
        detail={'model': obj._meta.model_name, 'survey_id': None, **detail},
    )


def _member_payload(member):
    return {
        'id': member.pk, 'email': member.email, 'external_id': member.external_id,
        'display_name': member.display_name, 'profile': member.profile,
        'language': member.language, 'consent': member.consent, 'status': member.status,
        'points': str(service.member_balance(member)),
        'created_at': member.created_at.isoformat(),
        'updated_at': member.updated_at.isoformat(),
    }


def _segment_payload(segment):
    return {
        'id': segment.pk, 'name': segment.name, 'rules': segment.rules,
        'created_at': segment.created_at.isoformat(),
    }


def _page(request, total):
    try:
        page = int(request.query_params.get('page', 1))
    except (TypeError, ValueError):
        raise ValidationError({'page': 'Page must be a positive integer.'})
    if page < 1:
        raise ValidationError({'page': 'Page must be a positive integer.'})
    return (page - 1) * PAGE_SIZE


def _member(request, pk, write=False):
    member = organization_member(request, write)
    return get_object_or_404(PanelMember, pk=pk, tenant_id=member.tenant_id)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def members(request):
    if request.method == 'GET':
        member = organization_member(request)
        rows = PanelMember.objects.filter(tenant_id=member.tenant_id).order_by('id')
        offset = _page(request, rows.count())
        return Response({'count': rows.count(), 'results': [
            _member_payload(m) for m in rows[offset:offset + PAGE_SIZE]]})
    require_org_permission(request, 'manage_members')
    data = request.data if isinstance(request.data, dict) else {}
    email = str(data.get('email') or '').strip()
    try:
        validate_email(email)
    except InvalidEmail:
        raise ValidationError({'email': 'Provide a valid email address.'})
    obj = PanelMember(
        tenant_id=tenant(request), email=email,
        external_id=str(data.get('external_id') or '')[:100],
        display_name=str(data.get('display_name') or '')[:120],
        profile=service.validate_profile(data.get('profile')),
        language=str(data.get('language') or 'fa')[:8],
    )
    if obj.language not in ('fa', 'en', 'fr'):
        raise ValidationError({'language': 'Use fa, en or fr.'})
    obj.save()
    if data.get('consent'):
        service.grant_consent(obj, data['consent'].get('version', 'v1'),
                              data['consent'].get('purpose', 'research'))
    _audit(request, 'create.panel_member', obj)
    return Response(_member_payload(obj), status=201)


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_detail(request, pk):
    obj = _member(request, pk, write=request.method != 'GET')
    if request.method == 'GET':
        return Response(_member_payload(obj))
    if request.method == 'DELETE':
        obj.delete()
        _audit(request, 'delete.panel_member', obj)
        return Response(status=204)
    require_org_permission(request, 'manage_members')
    data = request.data if isinstance(request.data, dict) else {}
    if 'email' in data:
        email = str(data['email'] or '').strip()
        try:
            validate_email(email)
        except InvalidEmail:
            raise ValidationError({'email': 'Provide a valid email address.'})
        obj.email = email
    if 'external_id' in data:
        obj.external_id = str(data['external_id'] or '')[:100]
    if 'display_name' in data:
        obj.display_name = str(data['display_name'] or '')[:120]
    if 'profile' in data:
        obj.profile = service.validate_profile(data['profile'])
    if 'language' in data:
        obj.language = str(data['language'] or 'fa')[:8]
        if obj.language not in ('fa', 'en', 'fr'):
            raise ValidationError({'language': 'Use fa, en or fr.'})
    if 'status' in data:
        if data['status'] not in dict(PanelMember.STATUS_CHOICES):
            raise ValidationError({'status': 'Use active, suspended or opted_out.'})
        obj.status = data['status']
    obj.save()
    _audit(request, 'update.panel_member', obj)
    return Response(_member_payload(obj))


def _parse_import(upload):
    """Parse a panel CSV: header row + ``email``/``external_id``/``display_name`` columns."""
    if not upload or upload.size > IMPORT_MAX_BYTES:
        raise ValidationError({'file': 'Upload a UTF-8 CSV of up to 5 MiB.'})
    rows = []
    try:
        text = upload.read().decode('utf-8-sig')
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = None
        for row in reader:
            if not row or not any(cell.strip() for cell in row):
                continue
            if header is None:
                header = [cell.strip().casefold() for cell in row]
                continue
            rows.append((reader.line_num, row, header))
            if len(rows) > IMPORT_MAX_ROWS:
                raise ValidationError({'file': 'At most 10,000 contacts per import.'})
    except (UnicodeDecodeError, csv.Error):
        raise ValidationError({'file': 'Invalid UTF-8 CSV.'})
    if header is None or 'email' not in header:
        raise ValidationError({'file': 'The CSV needs a header with an email column.'})
    return rows, header


def _import_rows(request, commit):
    """Shared preview/commit body: preview mutates nothing."""
    rows, header = _parse_import(request.FILES.get('file'))
    col = header.index('email')
    ext = header.index('external_id') if 'external_id' in header else None
    name = header.index('display_name') if 'display_name' in header else None
    existing = set()
    for address in PanelMember.objects.filter(tenant_id=tenant(request)).values_list('email', flat=True):
        existing.add(address.strip().casefold())
    valid = invalid = duplicates = 0
    seen = set()
    parsed = []
    for line, row, _ in rows:
        address = (row[col].strip() if col < len(row) else '')
        try:
            validate_email(address)
        except InvalidEmail:
            invalid += 1
            parsed.append((line, None, ''))
            continue
        key = address.casefold()
        if key in seen:
            duplicates += 1
            parsed.append((line, None, ''))
            continue
        seen.add(key)
        valid += 1
        parsed.append((line, address,
                       row[ext].strip() if ext is not None and ext < len(row) else ''))
    new = [key for key in seen if key not in existing]
    if commit:
        created = 0
        for line, address, external in parsed:
            if address is None or address.casefold() in existing:
                continue
            _, created_now = PanelMember.objects.get_or_create(
                tenant_id=tenant(request), email=address,
                defaults={'external_id': external[:100]})
            created += 1 if created_now else 0
            existing.add(address.casefold())
        _audit(request, 'import.panel_members', request.user, created=created)
        return Response({
            'created': created, 'valid': valid, 'duplicates': duplicates,
            'invalid': invalid, 'existing': len(seen) - len(new),
            'total_rows': len(rows)})
    sample = [
        {'row': line, 'email': address or None,
         'status': 'invalid' if address is None else ('existing' if address.casefold() in existing else 'new')}
        for line, address, _ in parsed[:SAMPLE_ROWS]
    ]
    return Response({
        'created': 0, 'valid': valid, 'duplicates': duplicates, 'invalid': invalid,
        'existing': len(seen) - len(new), 'new': len(new), 'total_rows': len(rows),
        'sample': sample,
    }, headers={'Cache-Control': 'private, no-store'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
def members_import_preview(request):
    """Report what importing a panel CSV would do without touching any data."""
    organization_member(request)
    return _import_rows(request, commit=False)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
@transaction.atomic
def members_import(request):
    require_org_permission(request, 'manage_members')
    return _import_rows(request, commit=True)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def segments(request):
    member = organization_member(request, write=request.method == 'POST')
    if request.method == 'GET':
        rows = PanelSegment.objects.filter(tenant_id=member.tenant_id).order_by('id')
        offset = _page(request, rows.count())
        return Response({'count': rows.count(), 'results': [
            _segment_payload(s) for s in rows[offset:offset + PAGE_SIZE]]})
    require_org_permission(request, 'manage_members')
    data = request.data if isinstance(request.data, dict) else {}
    name = str(data.get('name') or '').strip()
    if not name or len(name) > 120:
        raise ValidationError({'name': 'Provide a name of up to 120 characters.'})
    obj = PanelSegment(tenant_id=member.tenant_id, name=name,
                       rules=service.validate_rules(data.get('rules')))
    obj.save()
    _audit(request, 'create.panel_segment', obj)
    return Response(_segment_payload(obj), status=201)


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def segment_detail(request, pk):
    member = organization_member(request, write=request.method != 'GET')
    obj = get_object_or_404(PanelSegment, pk=pk, tenant_id=member.tenant_id)
    if request.method == 'GET':
        return Response(_segment_payload(obj))
    if request.method == 'DELETE':
        require_org_permission(request, 'manage_members')
        obj.delete()
        _audit(request, 'delete.panel_segment', obj)
        return Response(status=204)
    require_org_permission(request, 'manage_members')
    data = request.data if isinstance(request.data, dict) else {}
    if 'name' in data:
        name = str(data['name'] or '').strip()
        if not name or len(name) > 120:
            raise ValidationError({'name': 'Provide a name of up to 120 characters.'})
        obj.name = name
    if 'rules' in data:
        obj.rules = service.validate_rules(data['rules'])
    obj.save()
    _audit(request, 'update.panel_segment', obj)
    return Response(_segment_payload(obj))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def segment_sample(request, pk):
    """Run a deterministic stratified draw for one segment and record it."""
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    segment = get_object_or_404(PanelSegment, pk=pk, tenant_id=member.tenant_id)
    data = request.data if isinstance(request.data, dict) else {}
    result = service.stratified_sample(
        [segment], data.get('per_segment_count'), str(data.get('seed') or ''),
        reason=str(data.get('reason') or ''))
    return Response(result, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_invite(request, pk):
    """Consent-gated, capped invitation: refuses before the outbox enqueue."""
    require_org_permission(request, 'manage_members')
    member = _member(request, pk, write=True)
    data = request.data if isinstance(request.data, dict) else {}
    survey = None
    if data.get('survey'):
        survey = get_object_or_404(Survey, pk=data['survey'], tenant_id=member.tenant_id)
    log = service.send_invitation(
        member, survey=survey, campaign=str(data.get('campaign') or '')[:100],
        kind=data.get('kind') or 'invitation')
    _audit(request, 'send.panel_invitation', log.member, log_id=log.pk)
    return Response({'id': log.pk, 'member': member.pk, 'kind': log.kind,
                     'sent_at': log.sent_at.isoformat()}, status=201)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def invitation_logs(request):
    member = organization_member(request)
    rows = PanelInvitationLog.objects.filter(
        member__tenant_id=member.tenant_id).select_related('member').order_by('-id')
    if request.query_params.get('member'):
        rows = rows.filter(member_id=request.query_params['member'])
    if request.query_params.get('survey'):
        rows = rows.filter(survey_id=request.query_params['survey'])
    offset = _page(request, rows.count())
    return Response({'count': rows.count(), 'results': [{
        'id': r.pk, 'member': r.member_id, 'member_email': r.member.email,
        'survey': r.survey_id, 'campaign': r.campaign, 'kind': r.kind,
        'sent_at': r.sent_at.isoformat()} for r in rows[offset:offset + PAGE_SIZE]]})


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_points(request, pk):
    """List a member ledger or award points (idempotent on ``entry_key``)."""
    member = _member(request, pk)
    if request.method == 'GET':
        rows = member.ledger.order_by('created_at', 'id')
        return Response({'balance': str(service.member_balance(member)), 'results': [{
            'id': r.pk, 'entry_key': r.entry_key, 'delta': str(r.delta),
            'balance_after': str(r.balance_after), 'kind': r.kind,
            'reference': r.reference, 'note': r.note,
            'created_at': r.created_at.isoformat()} for r in rows]})
    require_org_permission(request, 'manage_members')
    data = request.data if isinstance(request.data, dict) else {}
    entry, created = service.award_points(
        member, data.get('entry_key'), data.get('delta'),
        kind=data.get('kind') or 'award', reference=str(data.get('reference') or ''))
    if created:
        _audit(request, 'award.panel_points', entry.member, entry_key=entry.entry_key)
    return Response({
        'id': entry.pk, 'entry_key': entry.entry_key, 'delta': str(entry.delta),
        'balance_after': str(entry.balance_after), 'kind': entry.kind, 'created': created,
    }, status=201 if created else 200)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_points_reverse(request, pk):
    """Compensate one entry exactly once (idempotent reversal)."""
    require_org_permission(request, 'manage_members')
    member = _member(request, pk)
    data = request.data if isinstance(request.data, dict) else {}
    entry, created = service.reverse_points(str(data.get('entry_key') or ''),
                                            reason=str(data.get('reason') or ''))
    if created:
        _audit(request, 'reverse.panel_points', member, entry_key=entry.entry_key)
    return Response({
        'id': entry.pk, 'entry_key': entry.entry_key, 'delta': str(entry.delta),
        'balance_after': str(entry.balance_after), 'kind': entry.kind, 'created': created,
    }, status=201 if created else 200)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def fraud_flags(request):
    member = organization_member(request)
    rows = PanelFraudFlag.objects.filter(
        member__tenant_id=member.tenant_id).select_related('member').order_by('-id')
    if request.query_params.get('status'):
        if request.query_params['status'] not in dict(PanelFraudFlag.STATUS_CHOICES):
            raise ValidationError({'status': 'Use open or reviewed.'})
        rows = rows.filter(status=request.query_params['status'])
    if request.query_params.get('member'):
        rows = rows.filter(member_id=request.query_params['member'])
    offset = _page(request, rows.count())
    return Response({'count': rows.count(), 'results': [{
        'id': r.pk, 'member': r.member_id, 'reason': r.reason, 'detail': r.detail,
        'status': r.status, 'created_at': r.created_at.isoformat()} for r in rows[offset:offset + PAGE_SIZE]]})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def fraud_flag_resolve(request, pk):
    """Resolve an open flag for review; the member is never auto-suspended."""
    require_org_permission(request, 'manage_members')
    member = organization_member(request)
    flag = get_object_or_404(PanelFraudFlag, pk=pk, member__tenant_id=member.tenant_id)
    service.resolve_fraud_flag(flag)
    _audit(request, 'resolve.panel_fraud_flag', flag.member, flag_id=flag.pk)
    return Response({'id': flag.pk, 'status': flag.status})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_consent(request, pk):
    """Grant or revoke consent; revocation opts the member out and blocks sends."""
    obj = _member(request, pk)
    data = request.data if isinstance(request.data, dict) else {}
    if data.get('action') == 'revoke':
        consent = service.revoke_consent(obj, reason=str(data.get('reason') or ''))
        _audit(request, 'revoke.panel_consent', obj)
    else:
        require_org_permission(request, 'manage_members')
        consent = service.grant_consent(obj, data.get('version') or 'v1',
                                        data.get('purpose') or 'research')
        _audit(request, 'grant.panel_consent', obj)
    return Response({'consent': consent, 'status': obj.status})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_optout(request, pk):
    """Opt-out: no future sampling or sending for this member."""
    obj = _member(request, pk)
    consent = service.revoke_consent(obj, reason='member opt-out')
    _audit(request, 'optout.panel_member', obj)
    return Response({'consent': consent, 'status': obj.status})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def contact_caps(request, pk):
    """Monthly contact counters for one member (read-only diagnostic)."""
    member = _member(request, pk)
    rows = PanelContactCap.objects.filter(member=member).order_by('period_start')
    return Response({'count': rows.count(), 'results': [{
        'period_start': r.period_start.isoformat(), 'count': r.count} for r in rows]})
