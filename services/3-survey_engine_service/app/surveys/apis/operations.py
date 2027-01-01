"""Case inbox, decisions and privacy-safe public status lookup."""
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import Submission
from app.surveys.operations_models import OperationAttachment, OperationCase, OperationEvent
from app.surveys.services import operations as ops
from .access import allowed_surveys, audit, organization_member, permissions_for, require_permission


def identifier(**kwargs):
    return serializers.IntegerField(min_value=1, max_value=2147483647, **kwargs)


class Stage(serializers.Serializer):
    title = serializers.CharField(max_length=100)
    reviewers = serializers.ListField(child=identifier(), min_length=1, max_length=20)
    quorum = identifier(required=False)

    def validate(self, attrs):
        users = attrs["reviewers"]
        if len(users) != len(set(users)) or attrs.setdefault("quorum", len(users)) > len(users):
            raise ValidationError("Use unique reviewers and a reachable quorum.")
        return attrs


class NewCase(serializers.Serializer):
    survey_id = identifier()
    submission_id = identifier(required=False)
    subject = serializers.CharField(max_length=200)
    description = serializers.CharField(max_length=10000, required=False)
    deadline = serializers.DateTimeField()
    stages = Stage(many=True, allow_empty=False, max_length=20)

    def validate_deadline(self, value):
        if value <= timezone.now():
            raise ValidationError("Choose a future deadline.")
        return value


class Action(serializers.Serializer):
    version = identifier()
    action = serializers.ChoiceField(choices=[
        "approve", "reject", "return", "resubmit", "close", "note", "delegate", "refer",
    ])
    note = serializers.CharField(max_length=2000, required=False)
    description = serializers.CharField(max_length=10000, required=False)
    user_id = identifier(required=False)
    expires = serializers.DateTimeField(required=False)


class Upload(serializers.Serializer):
    version = identifier()
    file = serializers.FileField()


class Tracking(serializers.Serializer):
    tracking = serializers.UUIDField()


def read(cls, request):
    serializer = cls(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def fetch(request, pk, write=False):
    if not 0 < pk < 2 ** 63:
        raise NotFound()
    source = OperationCase.objects.select_for_update() if write else OperationCase.objects
    case = get_object_or_404(source, pk=pk, survey__in=allowed_surveys(request, write))
    require_permission(request, "view_responses", case.survey)
    if write:
        require_permission(request, "edit_surveys", case.survey)
    if not ops.visible(case, organization_member(request)):
        raise NotFound()
    return case


def render(case, full=False):
    now = timezone.now()
    result = {
        "id": case.pk, "survey_id": case.survey_id, "revision": case.revision,
        "subject": case.subject, "owner_id": case.owner_id, "status": case.status,
        "stage": case.stage, "pending": sorted(ops.pending(case, now)),
        "version": case.version, "deadline": case.deadline,
        "overdue": case.status in ("pending", "returned") and now > case.deadline,
    }
    if full:
        result.update(
            description=case.description, tracking=str(case.tracking), submission_id=case.submission_id,
            stages=case.stages, votes=case.votes, delegates=case.delegates,
            history=list(case.history.values("version", "actor_id", "action", "stage",
                                             "status", "created_at", "detail")),
            attachments=list(case.attachments.values("id", "name", "created_at")),
        )
    return result


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def inbox(request):
    member = organization_member(request)
    if request.method == "GET":
        qs = OperationCase.objects.filter(survey__in=allowed_surveys(request)).select_related(
            "survey__space").order_by("-pk")
        before = request.query_params.get("before")
        if before:
            qs = qs.filter(pk__lt=identifier().run_validation(before))
        results = []
        for case in qs.iterator(chunk_size=100):
            if not ops.visible(case, member):
                continue
            if "view_responses" not in permissions_for(member, case.survey.space):
                continue
            if request.query_params.get("assigned") == "1" and member.user_id not in ops.pending(
                    case, timezone.now()):
                continue
            results.append(render(case))
            if len(results) == 50:
                break
        return Response({"results": results})
    data = read(NewCase, request)
    survey = get_object_or_404(allowed_surveys(request, True).select_for_update(),
                               pk=data.pop("survey_id"))
    require_permission(request, "edit_surveys", survey)
    require_permission(request, "view_responses", survey)
    submission = None
    if "submission_id" in data:
        submission = get_object_or_404(Submission.objects.select_for_update(),
                                       survey=survey, pk=data.pop("submission_id"))
        if OperationCase.objects.filter(submission=submission).exists():
            raise ops.Conflict("A case already exists for this submission.")
    revision = (submission and submission.revision) or survey.published_revision or survey.revision
    case = OperationCase(survey=survey, submission=submission, revision=revision,
                         owner=request.user, **data)
    for uid in {uid for stage in case.stages for uid in stage["reviewers"]}:
        ops.check_reviewer(case, uid)
    case.save()
    ops.record(case, request.user, "created", {})
    return Response(render(case, True), status=201)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def detail(request, pk):
    case = fetch(request, pk, request.method == "POST")
    if request.method == "POST":
        ops.change(case, request.user, read(Action, request))
    return Response(render(case, True))


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def export(request, pk):
    case = fetch(request, pk)
    require_permission(request, "export", case.survey)
    audit(request, "operation.export", case)
    response = JsonResponse(render(case, True))
    response["Content-Disposition"] = f'attachment; filename="case-{case.pk}.json"'
    return response


@api_view(["POST"])
@permission_classes([AllowAny])
def track(request):
    case = get_object_or_404(OperationCase, tracking=read(Tracking, request)["tracking"])
    return Response({"status": {"pending": "processing", "returned": "correction",
                                "approved": "completed", "rejected": "completed",
                                "closed": "completed"}[case.status]})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def attach(request, pk):
    case = fetch(request, pk, True)
    data = read(Upload, request)
    if case.status not in ("pending", "returned") or case.version != data["version"]:
        raise ops.Conflict()
    file = data["file"]
    if (file.size > 256 * 1024 or len(file.name) > 128 or not file.name.lower().endswith(".txt")
            or case.attachments.count() >= 10):
        raise ValidationError("At most 10 UTF-8 text attachments of 256 KiB each.")
    content = file.read()
    try:
        if "\x00" in content.decode("utf-8"):
            raise ValidationError("Binary attachments are not allowed.")
    except UnicodeDecodeError:
        raise ValidationError("Expected UTF-8 text.")
    attachment = OperationAttachment.objects.create(case=case, name=file.name, content=content)
    case.version += 1
    case.save()
    ops.record(case, request.user, "attached", {"attachment": attachment.pk})
    return Response({"id": attachment.pk, "version": case.version}, status=201)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def download(request, pk, attachment):
    case = fetch(request, pk)
    require_permission(request, "export", case.survey)
    if not 0 < attachment < 2 ** 63:
        raise NotFound()
    file = get_object_or_404(case.attachments, pk=attachment)
    audit(request, "operation.download", case)
    response = HttpResponse(bytes(file.content), content_type="application/octet-stream")
    response["Content-Disposition"] = f'attachment; filename="attachment-{file.pk}.txt"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store"
    return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def notifications(request):
    """Return recent inbox alerts only while the user retains access."""
    member = organization_member(request)
    events = OperationEvent.objects.filter(
        case__survey__in=allowed_surveys(request)
    ).select_related("case__survey__space").order_by("-pk")
    before = request.query_params.get("before")
    if before:
        events = events.filter(pk__lt=identifier().run_validation(before))
    results = []
    for event in events.iterator(chunk_size=100):
        if member.user_id not in event.detail.get("notify", []):
            continue
        if not ops.visible(event.case, member):
            continue
        if "view_responses" not in permissions_for(member, event.case.survey.space):
            continue
        results.append({
            "id": event.pk, "case_id": event.case_id, "status": event.status,
            "version": event.version, "action": event.action, "created_at": event.created_at,
        })
        if len(results) == 50:
            break
    return Response({"results": results})


urlpatterns = [
    path("notifications/", notifications),
    path("cases/", inbox),
    path("cases/<int:pk>/", detail),
    path("cases/<int:pk>/export/", export),
    path("cases/<int:pk>/attachments/", attach),
    path("cases/<int:pk>/attachments/<int:attachment>/", download),
    path("track/", track),
]
