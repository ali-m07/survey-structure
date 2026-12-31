from django.db import transaction
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AuditEvent, RetentionRule
from .access import organization_member, require_org_permission
from ..services.retention import validate_rule


def _rule_payload(rule):
    return {
        'applies_to': rule.applies_to,
        'keep_days': rule.keep_days,
        'updated_by_id': rule.updated_by_id,
        'created_at': rule.created_at.isoformat(),
        'updated_at': rule.updated_at.isoformat(),
    }


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def retention(request):
    """Read (any member) or write (manage_members) this org's retention rule."""
    member = organization_member(request)
    if request.method == 'PUT':
        require_org_permission(request, 'manage_members')
        applies_to, keep_days = validate_rule(request.data)
        old = RetentionRule.objects.filter(tenant_id=member.tenant_id).first()
        rule, _ = RetentionRule.objects.update_or_create(
            tenant_id=member.tenant_id,
            defaults={'applies_to': applies_to, 'keep_days': keep_days,
                      'updated_by_id': str(request.user.id)},
        )
        AuditEvent.objects.create(
            tenant_id=member.tenant_id, user=request.user,
            action='update.retention_rule', object_id=str(rule.pk),
            detail={'model': 'retentionrule',
                    'old': {'applies_to': old.applies_to, 'keep_days': old.keep_days} if old else None,
                    'new': {'applies_to': applies_to, 'keep_days': keep_days}},
        )
        return Response(_rule_payload(rule))
    rule = RetentionRule.objects.filter(tenant_id=member.tenant_id).first()
    if rule is None:
        return Response({'applies_to': None, 'keep_days': None})
    return Response(_rule_payload(rule))
