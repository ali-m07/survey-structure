"""Organization-wide privacy policy floor for evaluation cycles (C-7).

``GET /api/v1/survey/evaluation/org-policy/`` requires any organization
membership; ``PUT`` requires the ``manage_members`` permission. Every write
bumps ``version`` and audits the old and new values. The policy is a floor:
cycles may be stricter, never weaker, and existing cycles keep their own
stored values when the policy changes.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..models import AuditEvent, OrganizationPrivacyPolicy
from .access import organization_member, require_org_permission

BOUNDS = {
    'min_group_size': (1, 10),
    'org_report_min': (1, 20),
}


def _policy_payload(policy):
    return {
        'min_group_size': policy.min_group_size,
        'org_report_min': policy.org_report_min,
        'self_included_in_others': policy.self_included_in_others,
        'coverage_threshold': str(policy.coverage_threshold),
        'version': policy.version,
        'updated_at': policy.updated_at.isoformat() if policy.updated_at else None,
    }


def _clean_updates(data):
    """Validate a PUT body; unknown keys and out-of-bounds values are rejected."""
    if not isinstance(data, dict) or not data:
        raise ValidationError('Provide min_group_size, org_report_min, '
                              'self_included_in_others or coverage_threshold.')
    allowed = {'min_group_size', 'org_report_min', 'self_included_in_others', 'coverage_threshold'}
    if set(data) - allowed:
        raise ValidationError({'fields': 'Unknown policy fields: ' +
                              ', '.join(sorted(set(data) - allowed)) + '.'})
    updates = {}
    if 'min_group_size' in data or 'org_report_min' in data:
        for field in ('min_group_size', 'org_report_min'):
            if field not in data:
                continue
            value = data[field]
            low, high = BOUNDS[field]
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValidationError({field: f'Must be an integer between {low} and {high}.'})
            updates[field] = value
    if 'self_included_in_others' in data:
        value = data['self_included_in_others']
        if not isinstance(value, bool):
            raise ValidationError({'self_included_in_others': 'Must be true or false.'})
        updates['self_included_in_others'] = value
    if 'coverage_threshold' in data:
        try:
            value = Decimal(str(data['coverage_threshold'])).quantize(Decimal('0.001'))
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError({'coverage_threshold': 'Provide a number between 0 and 1.'})
        if not value.is_finite() or not 0 <= value <= 1:
            raise ValidationError({'coverage_threshold': 'Must be between 0 and 1.'})
        updates['coverage_threshold'] = value
    return updates


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def org_policy(request):
    member = organization_member(request)
    if request.method == 'PUT':
        require_org_permission(request, 'manage_members')
        policy, _ = OrganizationPrivacyPolicy.objects.select_for_update().get_or_create(tenant_id=member.tenant_id)
        updates = _clean_updates(request.data)
        old = _policy_payload(policy)
        for field, value in updates.items():
            setattr(policy, field, value)
        policy.version += 1
        policy.updated_by_id = str(request.user.pk)
        policy.save(update_fields=[*updates, 'version', 'updated_by_id', 'updated_at'])
        AuditEvent.objects.create(
            tenant_id=member.tenant_id, user=request.user, action='update.org_privacy_policy',
            object_id=str(policy.pk),
            detail={'old': old, 'new': _policy_payload(policy), 'version': policy.version},
        )
    else:
        policy = OrganizationPrivacyPolicy.objects.filter(tenant_id=member.tenant_id).first()
        if policy is None:
            policy = OrganizationPrivacyPolicy(tenant_id=member.tenant_id)
    return Response(_policy_payload(policy))
