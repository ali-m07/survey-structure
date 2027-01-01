"""Attachment admission by session token, download only by authorized members."""
from django.core import signing
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import Question, ResponseSession, Survey
from app.surveys.services import uploads
from app.surveys.services.settings_validation import partial_settings
from app.surveys.upload_models import ResponseUpload
from .access import allowed_surveys, audit, require_permission
from .public import SubmissionThrottle, anonymous, available


TTL = 60
SALT = "survey.upload.download"


@api_view(["GET"])
@permission_classes([AllowAny])
def limits(request):
    return Response(uploads.limits(), headers={"Cache-Control": "no-store"})


def session_for(request, pk, response_id, lock=False):
    if not 0 < pk < 2 ** 63:
        raise ValidationError("Invalid survey.")
    uploads.require_enabled()
    surveys = Survey.objects.select_for_update() if lock else Survey.objects
    sessions = ResponseSession.objects.select_for_update() if lock else ResponseSession.objects
    survey = get_object_or_404(surveys, pk=pk)
    session = get_object_or_404(sessions, survey=survey, response_id=response_id)
    uploads.check_token(session, request.headers.get("X-Resume-Token"))
    participant = available(survey, request.headers.get("X-Invitation-Token"))
    if (not survey.published_revision or session.revision != survey.published_revision
            or not partial_settings(survey.settings)["enabled"]
            or anonymous(survey, participant) or session.participant_id != getattr(participant, "pk", None)):
        raise PermissionDenied("File uploads unavailable for this session.")
    return session


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([SubmissionThrottle])
def create(request, pk, response_id):
    session = session_for(request, pk, response_id)
    file = serializers.FileField().run_validation(request.FILES.get("file"))
    qid = serializers.IntegerField(min_value=1, max_value=2147483647).run_validation(
        request.data.get("question"))
    question = get_object_or_404(Question, pk=qid, section__survey_id=session.survey_id,
                                 question_type="file_upload")
    upload = None
    try:
        path, extension, clean = uploads.stage(file)
        try:
            with transaction.atomic():
                session = session_for(request, pk, response_id, lock=True)
                upload = uploads.accept(session, question, file, path, extension, clean)
        except Exception:
            if upload:
                uploads.delete_object(upload.pk)
            raise
        finally:
            path.unlink(missing_ok=True)
    except OSError as exc:
        raise uploads.UploadUnavailable() from exc
    if not clean:
        return Response({"state": "rejected"}, status=422)
    return Response({"upload_id": str(upload.pk), "state": "clean", "size": upload.size,
                     "extension": upload.extension}, status=201)


@api_view(["DELETE"])
@permission_classes([AllowAny])
@throttle_classes([SubmissionThrottle])
@transaction.atomic
def remove(request, pk, response_id, upload_id):
    session = session_for(request, pk, response_id, lock=True)
    upload = get_object_or_404(ResponseUpload.objects.select_for_update(), pk=upload_id,
                               session=session, submission=None, revision=session.revision)
    upload.delete()
    return Response(status=204)


def authorized(request, upload_id):
    uploads.require_enabled()
    item = get_object_or_404(ResponseUpload, pk=upload_id, state="clean", submission__isnull=False,
                             survey__in=allowed_surveys(request), expires_at__gt=timezone.now())
    require_permission(request, "view_responses", item.survey)
    require_permission(request, "export", item.survey)
    return item


def identity(request, item):
    return [request.user.pk, item.survey.tenant_id, str(item.pk), item.submission_id]


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def authorize(request, upload_id):
    item = authorized(request, upload_id)
    ticket = signing.dumps(identity(request, item), salt=SALT)
    return Response({"ticket": ticket, "ttl_seconds": TTL}, headers={"Cache-Control": "private, no-store"})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def download(request, upload_id):
    item = authorized(request, upload_id)
    if not isinstance(request.data, dict):
        raise ValidationError("Expected a download ticket.")
    ticket = request.data.get("ticket")
    if not isinstance(ticket, str) or len(ticket) > 1024 or not ticket.isascii():
        raise PermissionDenied()
    try:
        if signing.loads(ticket, salt=SALT, max_age=TTL) != identity(request, item):
            raise PermissionDenied()
    except signing.BadSignature:
        raise PermissionDenied("Invalid or expired download ticket.")
    audit(request, "upload.download", item)
    try:
        stream = uploads.object_path(item.pk).open("rb")
    except OSError as exc:
        raise uploads.UploadUnavailable() from exc
    response = FileResponse(stream, as_attachment=True, content_type="application/octet-stream",
                            filename=f"attachment-{item.pk}.{item.extension}")
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


urlpatterns = [
    path("limits/", limits),
    path("<int:pk>/sessions/<uuid:response_id>/", create),
    path("<int:pk>/sessions/<uuid:response_id>/<uuid:upload_id>/", remove),
    path("<uuid:upload_id>/authorize/", authorize),
    path("<uuid:upload_id>/download/", download),
]
