"""AI insight endpoints over collected responses (X-7).

All routes are authenticated, tenant-scoped and require ``view_analytics``
on the survey's space. Every accepted provider call is gated by the
organization AI policy (``reserve_call``) and logged as an ``AIUsageEvent``.
Honest failure states only: on a missing or failing provider the endpoints
return 503 with ``{"status": "unavailable"|"timeout"|"invalid", "error"}`` —
never fabricated content.
"""
from django.shortcuts import Http404
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied, Throttled, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..models import Question
from ..services import ai_insights
from ..services.reports import parse_filters
from .access import allowed_surveys, require_permission
from .ai_policy import reserve_call
from .views import GenerationThrottle


def _survey(request, pk):
    survey = allowed_surveys(request).filter(pk=pk).first()
    if survey is None:
        # Members without access to this survey get the same answer as a
        # missing id; non-members already raised PermissionDenied above.
        raise Http404
    require_permission(request, 'view_analytics', survey)
    return survey


def _authorize(survey, request, operation):
    def call(provider, model, limit):
        return reserve_call(survey=survey, user=request.user, operation=operation,
                            provider=provider, model=model, output_tokens=limit)
    return call


def _policy_rejected(response):
    """Map policy rejections (403/429) to a 503 honest-unavailable body (X-7)."""
    if isinstance(response, PermissionDenied):
        return Response({'status': 'unavailable', 'error': str(response.detail)}, status=503)
    if isinstance(response, Throttled):
        return Response({'status': 'unavailable', 'error': str(response.detail),
                         'reason': 'daily_cap'}, status=503)
    return response


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([GenerationThrottle])
def translate(request, pk):
    survey = _survey(request, pk)
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    texts = request.data.get('texts')
    if not isinstance(texts, dict) or not texts:
        raise ValidationError({'texts': 'Provide an object of texts to translate.'})
    if len(texts) > ai_insights.MAX_TEXTS:
        raise ValidationError({'texts': f'Provide at most {ai_insights.MAX_TEXTS} texts.'})
    target_locales = request.data.get('target_locales')
    if not isinstance(target_locales, list) or not target_locales:
        raise ValidationError({'target_locales': 'Provide target locales.'})
    try:
        result = ai_insights.translate_content(
            survey.tenant_id, texts, target_locales,
            authorize_call=_authorize(survey, request, 'translate'),
        )
    except (PermissionDenied, Throttled) as exc:
        return _policy_rejected(exc)
    if result['status'] != 'ok':
        return Response(result, status=503)
    return Response(result)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([GenerationThrottle])
def cluster(request, pk):
    survey = _survey(request, pk)
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    question_id = request.data.get('question')
    if isinstance(question_id, bool) or not isinstance(question_id, int):
        raise ValidationError({'question': 'Provide a text question id.'})
    question = Question.objects.filter(section__survey=survey, pk=question_id).first()
    if question is None:
        raise ValidationError({'question': 'Question not found in this survey.'})
    if question.question_type != 'text':
        raise ValidationError({'question': 'Clustering supports text questions.'})
    rows = [
        {'id': answer_id, 'text': text}
        for answer_id, text in question.answers.filter(
            submission__survey=survey, answer_text__gt='').values_list('id', 'answer_text')
    ][:ai_insights.MAX_ANSWERS]
    if not rows:
        raise ValidationError({'answers': 'This question has no answers to cluster.'})
    try:
        result = ai_insights.cluster_free_text(
            survey.tenant_id, question.question_text, rows,
            authorize_call=_authorize(survey, request, 'cluster'),
        )
    except (PermissionDenied, Throttled) as exc:
        return _policy_rejected(exc)
    if result['status'] != 'ok':
        return Response(result, status=503)
    return Response(result)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([GenerationThrottle])
def summarize(request, pk):
    survey = _survey(request, pk)
    # The body may carry the shared filter params (start/end/q.*); empty is fine.
    data = request.data if isinstance(request.data, dict) else {}
    filters = parse_filters(survey, data)
    try:
        result = ai_insights.summarize_responses(
            survey.tenant_id, survey, filters,
            authorize_call=_authorize(survey, request, 'summarize'),
        )
    except (PermissionDenied, Throttled) as exc:
        return _policy_rejected(exc)
    if result['status'] != 'ok':
        return Response(result, status=503)
    return Response(result)
