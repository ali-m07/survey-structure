import hashlib
import secrets
from datetime import timedelta

from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from ..models import SharedReport
from ..services.reports import analytics
from .access import allowed_surveys, audit, require_permission


class ShareList(serializers.Serializer):
    limit = serializers.IntegerField(min_value=1, max_value=100, default=20)
    before = serializers.IntegerField(min_value=1, max_value=2 ** 63 - 1, required=False)
    state = serializers.ChoiceField(choices=('all', 'active', 'scheduled', 'expired', 'revoked'), default='all')


class ShareWindow(serializers.Serializer):
    release_at = serializers.DateTimeField(required=False)
    expires_at = serializers.DateTimeField()

    def validate(self, values):
        now = timezone.now()
        values.setdefault('release_at', now)
        if not max(now, values['release_at']) < values['expires_at'] <= now + timedelta(days=90):
            raise serializers.ValidationError('Expiry must follow release and fall within 90 days.')
        return values


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def private_response(data=None, status=200):
    return Response(data, status=status, headers={
        'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
    })


@api_view(['GET', 'POST', 'DELETE'])
@permission_classes([IsAuthenticated])
def report_links(request, pk, link=None):
    survey = get_object_or_404(allowed_surveys(request), pk=pk)
    require_permission(request, 'view_analytics', survey)
    require_permission(request, 'publish_surveys', survey)
    if request.method == 'GET' and link is None:
        rows = survey.shared_reports.order_by('-id').values(
            'id', 'release_at', 'expires_at', 'revoked_at')
        # Keep the original bare array for older clients.
        if not any(key in request.query_params for key in ('limit', 'before', 'state')):
            return private_response(list(rows[:100]))
        options = ShareList(data=request.query_params)
        options.is_valid(raise_exception=True)
        params = options.validated_data
        if 'before' in params:
            rows = rows.filter(pk__lt=params['before'])
        state = params['state']
        now = timezone.now()
        if state == 'revoked':
            rows = rows.filter(revoked_at__isnull=False)
        elif state != 'all':
            rows = rows.filter(revoked_at__isnull=True)
            if state == 'expired':
                rows = rows.filter(expires_at__lte=now)
            elif state == 'scheduled':
                rows = rows.filter(release_at__gt=now, expires_at__gt=now)
            else:
                rows = rows.filter(release_at__lte=now, expires_at__gt=now)
        limit = params['limit']
        found = list(rows[:limit + 1])
        return private_response({
            'results': found[:limit],
            'next_before': found[limit - 1]['id'] if len(found) > limit else None,
            'as_of': now,
        })
    if request.method == 'DELETE' and link is not None:
        row = get_object_or_404(survey.shared_reports, pk=link)
        if survey.shared_reports.filter(pk=link, revoked_at__isnull=True).update(revoked_at=timezone.now()):
            audit(request, 'revoke.report_share', row)
        return private_response(status=204)
    if request.method != 'POST' or link is not None:
        return private_response(status=405)
    window = ShareWindow(data=request.data)
    window.is_valid(raise_exception=True)
    report = analytics(survey, {})
    minimum = max(5, report['minimum_sample_size'])
    if report['total_responses'] < minimum:
        raise serializers.ValidationError('A shareable report requires at least five responses.')
    public_fields = ('text', 'count', 'average', 'nps')
    widgets = [
        {key: item[key] for key in public_fields if key in item}
        for item in report['questions'] if item['count'] >= minimum
    ]
    token = secrets.token_urlsafe(32)
    row = survey.shared_reports.create(
        token_digest=digest(token),
        snapshot={'title': survey.title, 'total_responses': report['total_responses'], 'questions': widgets},
        **window.validated_data,
    )
    audit(request, 'create.report_share', row)
    return private_response({'id': row.pk, 'token': token}, status=201)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def shared_report(request):
    token = request.data.get('token') if isinstance(request.data, dict) else None
    if not isinstance(token, str) or len(token) != 43:
        raise Http404
    now = timezone.now()
    row = get_object_or_404(SharedReport, token_digest=digest(token),
                            release_at__lte=now, expires_at__gt=now, revoked_at__isnull=True)
    return private_response(row.snapshot)
