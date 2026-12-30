from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from app.surveys.models import AudienceSegment, Participant
from .access import allowed_surveys, audit, permissions_for, organization_member, require_permission
from .bulk import MAX_ROWS, _existing_keys, selected_campaign


@transaction.atomic
def segments(request, pk):
    surveys = allowed_surveys(request, write=request.method == 'POST')
    if request.method == 'POST':
        surveys = surveys.select_for_update()
    survey = get_object_or_404(surveys, pk=pk)
    require_permission(request, 'view_invitations', survey)
    require_permission(request, 'view_identity', survey)
    member = organization_member(request)
    visible = allowed_surveys(request).filter(space_id=survey.space_id, tenant_id=survey.tenant_id)
    visible_ids = [
        source.pk for source in visible.select_related('space')
        if {'view_identity', 'view_invitations'} <= set(permissions_for(member, source.space))
    ]
    available = AudienceSegment.objects.filter(source_id__in=visible_ids)
    if request.method == 'GET':
        return Response(list(available.order_by('name', 'pk').values('id', 'name')[:500]))
    data = request.data if isinstance(request.data, dict) else {}
    campaign = selected_campaign(request, survey)

    if data.get('action') == 'save':
        name = data.get('name')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            raise ValidationError({'name': 'Enter a segment name up to 100 characters.'})
        if available.filter(source=survey, name=name.strip()).exists():
            raise ValidationError({'name': 'This segment name already exists for this survey.'})
        emails = list(survey.participants.filter(campaign=campaign).exclude(
            is_anonymous=True
        ).filter(declined_at__isnull=True).exclude(delivery_status='revoked').order_by('pk')
            .values_list('email', flat=True)[:MAX_ROWS + 1])
        if not 1 <= len(emails) <= MAX_ROWS:
            raise ValidationError('A segment must contain between 1 and 10,000 contacts.')
        segment = AudienceSegment.objects.create(source=survey, name=name.strip(), emails=emails)
        audit(request, 'save.audience_segment', survey)
        return Response({'id': segment.pk, 'name': segment.name}, status=201)

    if data.get('action') in ('preview', 'apply', 'delete') and type(data.get('id')) is int:
        segment = get_object_or_404(available, pk=data['id'])
        if data['action'] == 'delete':
            if segment.source_id != survey.pk:
                raise PermissionDenied('Delete the segment from its source survey.')
            segment.delete()
            audit(request, 'delete.audience_segment', survey)
            return Response(status=204)
        contacts = {email.casefold(): email for email in segment.emails}
        current = _existing_keys(survey, contacts, campaign)
        pending = [email for key, email in contacts.items() if key not in current]
        if data['action'] == 'apply':
            Participant.objects.bulk_create([
                Participant(survey=survey, campaign=campaign, email=email, token=None,
                            revision=survey.published_revision) for email in pending
            ], batch_size=500)
            audit(request, 'apply.audience_segment', survey)
        return Response({'new': len(pending), 'existing': len(current)})

    raise ValidationError('Select an audience segment action.')
