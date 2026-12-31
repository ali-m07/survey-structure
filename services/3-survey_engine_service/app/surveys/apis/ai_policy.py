from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, Throttled, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..models import AIUsageEvent, AuditEvent, OrganizationAIPolicy
from .access import organization_member


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def ai_policy(request):
    member = organization_member(request)
    if member.role != 'admin':
        raise PermissionDenied()
    policy, _ = OrganizationAIPolicy.objects.select_for_update().get_or_create(tenant_id=member.tenant_id)
    if request.method == 'PATCH':
        data = request.data
        if not isinstance(data, dict) or not data or set(data) - {'enabled', 'daily_calls'}:
            raise ValidationError('Provide enabled or daily_calls.')
        enabled = data.get('enabled', policy.enabled)
        daily_calls = data.get('daily_calls', policy.daily_calls)
        if type(enabled) is not bool or type(daily_calls) is not int or not 1 <= daily_calls <= 200:
            raise ValidationError('Use a boolean and a daily call limit from 1 to 200.')
        policy.enabled, policy.daily_calls = enabled, daily_calls
        policy.save(update_fields=['enabled', 'daily_calls'])
        AuditEvent.objects.create(
            tenant_id=member.tenant_id, user=request.user, action='ai.policy.update',
            object_id=str(policy.pk), detail={'enabled': enabled, 'daily_calls': daily_calls},
        )
    return Response({'enabled': policy.enabled, 'daily_calls': policy.daily_calls,
                     'calls_used': policy.calls_used if policy.usage_day == timezone.now().date() else 0})


@transaction.atomic
def reserve_call(*, survey, user, operation, provider, model, output_tokens):
    """Gate one AI provider call on the organization policy (X-7).

    Disabled or over-cap calls raise before anything is logged, matching the
    existing pattern. Accepted calls increment ``calls_used`` and append one
    ``AIUsageEvent`` row; the caller may update ``prompt_chars``,
    ``completion_chars``, ``accepted`` and ``detail`` once the call finished.
    """
    policy = OrganizationAIPolicy.objects.select_for_update().filter(tenant_id=survey.tenant_id).first()
    if policy is None or not policy.enabled:
        raise PermissionDenied('AI drafting is disabled for this organization.')
    today = timezone.now().date()
    if policy.usage_day != today:
        policy.usage_day, policy.calls_used = today, 0
    if policy.calls_used >= policy.daily_calls:
        raise Throttled(detail='The organization reached its daily AI call limit.')
    policy.calls_used += 1
    policy.save(update_fields=['usage_day', 'calls_used'])
    AuditEvent.objects.create(
        tenant_id=survey.tenant_id, user=user, action='ai.provider.call', object_id=str(survey.pk),
        detail={'operation': operation, 'provider': provider, 'model': model,
                'prompt_version': 1, 'output_token_limit': output_tokens},
    )
    feature = operation if operation in dict(AIUsageEvent.FEATURE_CHOICES) else 'generate'
    return AIUsageEvent.objects.create(
        tenant_id=survey.tenant_id, user=user, feature=feature,
        provider=provider, model=model, accepted=True,
        detail={'survey_id': survey.pk, 'operation': operation, 'output_token_limit': output_tokens},
    )
