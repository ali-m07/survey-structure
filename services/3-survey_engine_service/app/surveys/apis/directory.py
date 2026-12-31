import secrets
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from ..models import InvitationBatch, Participant, Survey
from ..services.delivery_schedule import delivery_window, validate_schedule
from ..services.directory import capabilities, contacts
from ..services.distribution_service import DistributionService, invitation_html, web_origin
from ..services.rich_content import sanitize_question_html
from .access import allowed_surveys, audit, organization_member, require_permission
from .bulk import selected_campaign


def eligible(survey, campaign):
    return survey.participants.filter(campaign=campaign, token__isnull=False,
                                      declined_at=None, completed_at=None, sent_at=None, delivery_status="pending")


def accepting(survey):
    now = timezone.now()
    return (survey.status == "active" and (not survey.starts_at or survey.starts_at <= now)
            and (not survey.ends_at or survey.ends_at > now))


@api_view(["GET", "POST"])
def invitations(request, pk):
    available = allowed_surveys(request, True)
    survey = get_object_or_404(available, pk=pk)
    require_permission(request, "view_invitations", survey)
    campaign = selected_campaign(request, survey)
    options = capabilities(survey.tenant_id)
    admin = organization_member(request).role == "admin"
    if request.method == "GET":
        counts = survey.participants.filter(campaign=campaign).values("delivery_status").annotate(total=Count("pk"))
        return Response({"providers": options, "admin": admin, "eligible": eligible(survey, campaign).count(),
                         "delivery": {row["delivery_status"]: row["total"] for row in counts}})
    if not isinstance(request.data, dict):
        raise ValidationError("Invalid request")
    provider = request.data.get("provider")
    action = request.data.get("action")
    if provider not in ("ad", "entra"):
        raise ValidationError("Unknown provider")
    if action == "retry":
        if request.data.get("confirm") is not True or not options[provider]["mail"]:
            raise ValidationError("Confirm retry and provider")
        updated = survey.participants.filter(
            campaign=campaign, invitation_batch__provider=provider, delivery_status="failed",
            sent_at=None, token__isnull=False, declined_at=None, completed_at=None,
        ).update(delivery_status="queued")
        audit(request, "retry.invitations", survey)
        return Response({"queued": updated}, status=202)
    if action in ("list", "import"):
        if not admin or not options[provider]["directory"]:
            raise PermissionDenied()
        try:
            addresses = contacts(provider)
        except Exception:
            return Response({"detail": "Directory unavailable"}, status=502)
        if action == "list":
            return Response({"addresses": addresses}, headers={"Cache-Control": "no-store"})
        selected = request.data.get("addresses")
        if not isinstance(selected, list) or not selected or len(selected) > 10000 or not all(
                isinstance(item, str) for item in selected) or not set(selected).issubset(addresses):
            raise ValidationError("Review the current directory selection.")
        with transaction.atomic():
            survey = get_object_or_404(available.select_for_update(), pk=pk)
            existing = {email.casefold() for email in survey.participants.filter(campaign=campaign).values_list("email", flat=True)}
            defer = campaign is not None or request.data.get("defer_links") is True
            unique = {email.casefold(): email for email in selected}
            rows = [Participant(survey=survey, revision=survey.published_revision, email=email,
                                campaign=campaign, token=None if defer else secrets.token_urlsafe(32))
                    for key, email in unique.items() if key not in existing]
            Participant.objects.bulk_create(rows, batch_size=500)
            audit(request, "import.directory", survey)
        return Response({"created": len(rows)})
    body = sanitize_question_html(request.data.get("html"))
    if not strip_tags(body).strip():
        raise ValidationError("Enter email content")
    if action == "preview":
        return Response({"html": invitation_html(survey, body, "#")})
    if action != "send" or request.data.get("confirm") is not True or not options[provider]["mail"]:
        raise ValidationError("Confirm the provider and recipients")
    web_origin()
    schedule = validate_schedule(request.data.get("schedule"))
    with transaction.atomic():
        survey = get_object_or_404(available.select_for_update(), pk=pk)
        recipients = eligible(survey, campaign)
        count = recipients.count()
        if not accepting(survey) or not count or count != request.data.get("count"):
            raise ValidationError("Check survey availability and recipient count")
        batch = InvitationBatch.objects.create(survey=survey, owner=request.user, provider=provider, html=body,
                                               schedule=schedule)
        if recipients.update(invitation_batch=batch, delivery_status="queued") != count:
            raise ValidationError("Recipient list changed")
        audit(request, "queue.invitations", survey)
    return Response({"queued": count}, status=202)


def claim_invitation(participant, batch, now):
    with transaction.atomic():
        survey = Survey.objects.select_for_update().get(pk=participant.survey_id)
        if batch:
            window = delivery_window(batch.schedule, now)
            if window is None and (not survey.ends_at or survey.ends_at > now) and survey.status == 'active':
                return False
            cap = batch.schedule.get('contact_cap', 0)
            if cap and window and Participant.objects.filter(
                survey=survey, email__iexact=participant.email,
            ).filter(Q(delivery_status='sending') | Q(sent_at__gte=window)).count() >= cap:
                return False
        return Participant.objects.filter(pk=participant.pk, delivery_status="queued").update(
            delivery_status="sending") == 1


def deliver_pending():
    pending = Participant.objects.filter(delivery_status="queued").select_related(
        "survey", "invitation_batch__owner").order_by("pk")
    processed = 0
    now = timezone.now()
    for participant in pending.iterator(chunk_size=100):
        batch = participant.invitation_batch
        survey = participant.survey
        if not claim_invitation(participant, batch, now):
            continue
        processed += 1
        participant.refresh_from_db()
        permitted = False
        if batch and batch.survey_id == survey.pk == participant.survey_id and batch.owner.is_active:
            scope = SimpleNamespace(user=batch.owner, headers={"X-Tenant-ID": survey.tenant_id})
            try:
                permitted = allowed_surveys(scope, True).filter(pk=survey.pk).exists()
                if permitted:
                    require_permission(scope, 'view_invitations', survey)
            except PermissionDenied:
                permitted = False
        if (not permitted or participant.completed_at or participant.declined_at or not accepting(participant.survey)
                or not capabilities(survey.tenant_id)[batch.provider]["mail"]):
            participant.delivery_status = "skipped"
            Participant.objects.filter(pk=participant.pk, delivery_status="sending").update(delivery_status="skipped")
        else:
            DistributionService().invite(participant, batch.html, batch.provider)
        if processed >= 100:
            break
