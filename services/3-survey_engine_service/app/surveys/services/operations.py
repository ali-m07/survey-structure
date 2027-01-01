"""X-10 case state machine. Call under an atomic row lock."""
from datetime import datetime

from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from app.surveys.apis.access import permissions_for
from app.surveys.models import AuditEvent, Membership
from app.surveys.operations_models import OperationEvent


class Conflict(APIException):
    status_code = 409
    default_detail = "The case changed. Reload before taking action."


def check_reviewer(case, uid):
    survey = case.survey
    member = Membership.objects.filter(
        user_id=uid, tenant_id=survey.tenant_id, user__is_active=True,
    ).first()
    if (uid == case.owner_id or not member or member.role == "viewer"
            or (not survey.space_id and member.role != "admin" and survey.created_by_id != str(uid))
            or not {"view_responses", "edit_surveys"} <= permissions_for(member, survey.space)):
        raise ValidationError("Choose an independent reviewer with access to this survey.")


def pending(case, now):
    if case.status != "pending":
        return {}
    reviewers = {}
    for uid in case.stages[case.stage]["reviewers"]:
        if uid in case.votes:
            continue
        delegate = case.delegates.get(str(uid))
        if delegate and now < datetime.fromisoformat(delegate["expires"]):
            reviewers[delegate["user"]] = uid
        else:
            reviewers[uid] = uid
    return reviewers


def visible(case, member):
    uid = member.user_id
    return (member.role == "admin" or uid == case.owner_id
            or any(uid in stage["reviewers"] for stage in case.stages)
            or uid in pending(case, timezone.now()))


def record(case, user, action, detail):
    # One durable inbox event per version, including the transition recipients.
    if action != "note":
        detail["notify"] = sorted(set(pending(case, timezone.now())) | (
            {case.owner_id} if case.owner_id else set()))
    OperationEvent.objects.create(case=case, version=case.version, actor=user, action=action,
                                  status=case.status, stage=case.stage, detail=detail)
    AuditEvent.objects.create(tenant_id=case.survey.tenant_id, user=user,
                              action="operation." + action, object_id=str(case.pk),
                              detail={"survey_id": case.survey_id, "version": case.version})


def change(case, user, data):
    now = timezone.now()
    action = data["action"]
    detail = {"note": data.get("note", "")}
    if case.version != data["version"]:
        raise Conflict()
    if case.status == "closed":
        raise Conflict("Closed cases are immutable.")
    if action == "note":
        if not detail["note"]:
            raise ValidationError("Provide a note.")
    elif action in ("close", "resubmit"):
        if user.pk != case.owner_id:
            raise PermissionDenied()
        if action == "close":
            if case.status not in ("approved", "rejected"):
                raise Conflict()
            case.status = "closed"
        else:
            if case.status != "returned" or not data.get("description"):
                raise ValidationError("Only a returned case may be resubmitted with a correction.")
            case.description = data["description"]
            case.stage = 0
            case.status = "pending"
            case.votes, case.delegates = [], {}
    else:
        slot = pending(case, now).get(user.pk)
        if user.pk == case.owner_id or slot is None:
            raise PermissionDenied("You are not an active reviewer.")
        detail["slot"] = slot
        detail["from_stage"] = case.stage
        if action in ("delegate", "refer"):
            target = data.get("user_id")
            expires = data.get("expires")
            if not target or target in case.stages[case.stage]["reviewers"] or any(
                    target == grant["user"] for grant in case.delegates.values()):
                raise ValidationError("Choose a distinct reviewer.")
            check_reviewer(case, target)
            if user.pk != slot:
                raise PermissionDenied("Delegates cannot delegate again.")
            if action == "delegate" and (not expires or expires <= now or expires > case.deadline):
                raise ValidationError("Delegation must expire by the deadline.")
            if action == "refer":
                expires = case.deadline
                if expires <= now:
                    raise ValidationError("Referral deadline passed.")
            grant = {"user": target, "expires": expires.isoformat()}
            case.delegates[str(slot)] = grant
            detail.update(grant)
        elif action in ("return", "reject"):
            if not detail["note"]:
                raise ValidationError("Provide a reason.")
            case.status = "returned" if action == "return" else "rejected"
        elif action == "approve":
            case.votes.append(slot)
            if len(case.votes) >= case.stages[case.stage]["quorum"]:
                if case.stage + 1 == len(case.stages):
                    case.status = "approved"
                else:
                    case.stage += 1
                    case.votes, case.delegates = [], {}
        else:
            raise ValidationError("Invalid action.")
    case.version += 1
    case.save()
    record(case, user, action, detail)
