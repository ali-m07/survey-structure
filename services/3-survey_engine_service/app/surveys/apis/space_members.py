from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AuditEvent, Membership, SpaceMembership
from .access import allowed_spaces
from .serializers import SpaceSerializer


class ManagedSpaceSerializer(SpaceSerializer):
    role = serializers.CharField(read_only=True)

    class Meta(SpaceSerializer.Meta):
        fields = ["id", "name", "role"]


def _directory(space, user):
    grants = dict(space.grants.values_list("membership_id", "role"))
    members, candidates, org_roles = [], [], {}
    accounts = Membership.objects.filter(tenant_id=space.tenant_id).select_related("user")
    for account in accounts.order_by("user__username"):
        username = account.user.username
        org_roles[username] = account.role
        if account.role != "admin" and account.pk not in grants:
            candidates.append(username)
            continue
        members.append({
            "username": username,
            "role": grants[account.pk] if account.role == "editor" else account.role,
            "locked": account.role == "admin" or account.user_id == user.pk,
        })
    return Response({"members": members, "candidates": candidates, "org_roles": org_roles})


def _manage(request, pk, *, remove=False):
    write = request.method == "POST"
    spaces = allowed_spaces(request, write=write)
    space = get_object_or_404(spaces.select_for_update() if write else spaces, pk=pk)
    if space.role != "admin":
        raise PermissionDenied("Space administrator required.")
    if not write:
        return _directory(space, request.user)
    if not isinstance(request.data, dict) or not isinstance(request.data.get("username"), str):
        raise ValidationError({"username": "Specify an organization member."})
    account = get_object_or_404(
        Membership.objects.select_for_update(), tenant_id=space.tenant_id,
        user__username=request.data["username"],
    )
    if account.role == "admin" or account.user_id == request.user.pk:
        raise PermissionDenied("This membership is protected.")
    if remove:
        grant = get_object_or_404(SpaceMembership, space=space, membership=account)
        grant.delete()
        role = None
    else:
        role = request.data.get("role")
        if role not in ("admin", "editor", "viewer"):
            raise ValidationError({"role": "Invalid role."})
        if account.role == "viewer" and role != "viewer":
            raise ValidationError({"role": "Organization viewers must remain viewers."})
        SpaceMembership.objects.update_or_create(space=space, membership=account, defaults={"role": role})
    AuditEvent.objects.create(
        tenant_id=space.tenant_id, user=request.user, object_id=str(space.pk),
        action="remove.space_member" if remove else "assign.space_member",
        detail={"model": "space", "user_id": account.user_id, "role": role},
    )
    return _directory(space, request.user)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def space_members(request, pk):
    return _manage(request, pk)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def remove_space_member(request, pk):
    return _manage(request, pk, remove=True)
