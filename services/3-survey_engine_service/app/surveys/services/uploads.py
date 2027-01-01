"""Private response attachments. UUIDs identify files, never authorize access."""
import os
import secrets
import stat
import subprocess
import tempfile
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from app.surveys.upload_models import ResponseUpload


class UploadUnavailable(APIException):
    status_code = 503
    default_detail = "Private upload service unavailable."


def private_root():
    value = getattr(settings, "SURVEY_UPLOAD_ROOT", "")
    if not value:
        raise UploadUnavailable()
    path = Path(value)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir():
        raise UploadUnavailable()
    path = path.resolve()
    if path == Path(path.anchor) or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise UploadUnavailable()
    for public in (settings.MEDIA_ROOT, settings.STATIC_ROOT, settings.BASE_DIR):
        if public and path.is_relative_to(Path(public).resolve()):
            raise UploadUnavailable()
    if os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise UploadUnavailable()
    return path


def maximum():
    return int(getattr(settings, "SURVEY_UPLOAD_MAX_BYTES", 5 * 1024 * 1024))


def quota():
    return int(getattr(settings, "SURVEY_UPLOAD_QUOTA_BYTES", 100 * 1024 * 1024))


def retention():
    return int(getattr(settings, "SURVEY_UPLOAD_RETENTION_DAYS", 90))


def enabled():
    try:
        private_root()
        scanner = Path(getattr(settings, "SURVEY_UPLOAD_SCANNER", ""))
        return (scanner.is_absolute() and scanner.is_file() and os.access(scanner, os.X_OK)
                and maximum() > 0 and quota() > 0 and 1 <= retention() <= 3650)
    except (UploadUnavailable, OSError, TypeError, ValueError):
        return False


def limits():
    if not enabled():
        return {"enabled": False}
    return {"enabled": True, "max_bytes": min(maximum(), quota()), "extensions": ["txt", "pdf"]}


def require_enabled():
    if not enabled():
        raise UploadUnavailable()


def object_path(key):
    return private_root() / (UUID(str(key)).hex + ".blob")


def delete_object(key):
    object_path(key).unlink(missing_ok=True)


def scan(path):
    """ClamAV clamscan exit codes. Unknown outcomes never release a file."""
    try:
        result = subprocess.run(
            [settings.SURVEY_UPLOAD_SCANNER, "--no-summary", "--", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UploadUnavailable() from exc
    if result.returncode not in (0, 1):
        raise UploadUnavailable()
    return result.returncode == 0


def stage(file):
    require_enabled()
    extension = Path(file.name).suffix.lower().lstrip(".")
    if not 0 < file.size <= min(maximum(), quota()):
        raise ValidationError("File exceeds upload limits or is empty.")
    content = file.read(maximum() + 1)
    if len(content) != file.size:
        raise ValidationError("Incomplete upload.")
    if extension == "txt":
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise ValidationError("Invalid UTF-8 text.")
        if "\x00" in text or text.startswith("%PDF-"):
            raise ValidationError("Invalid text file.")
    elif extension == "pdf":
        if not content.startswith(b"%PDF-") or not content.rstrip().endswith(b"%%EOF"):
            raise ValidationError("Invalid PDF header or trailer.")
    else:
        raise ValidationError("Only PDF and plain text are supported.")
    path = None
    try:
        with tempfile.NamedTemporaryFile(dir=private_root(), prefix="pending-", delete=False) as tmp:
            path = Path(tmp.name)
            tmp.write(content)
        return path, extension, scan(path)
    except BaseException:
        if path:
            path.unlink(missing_ok=True)
        raise


def accept(session, question, file, path, extension, clean):
    """Run after rechecking session and locking survey, outside scanner I/O."""
    survey = session.survey
    used = ResponseUpload.objects.filter(survey=survey, state="clean").aggregate(n=Sum("size"))["n"] or 0
    if used + file.size > quota():
        raise ValidationError("Survey file quota exceeded.")
    upload = ResponseUpload.objects.create(
        survey=survey, session=session, revision=session.revision, question=question,
        size=file.size, extension=extension, state="clean" if clean else "rejected",
        expires_at=session.expires_at,
    )
    if clean:
        os.replace(path, object_path(upload.pk))
    return upload


def check_token(session, supplied):
    if (not session or session.status != "partial" or session.expires_at <= timezone.now()
            or not isinstance(supplied, str) or not supplied.isascii()
            or not secrets.compare_digest(session.resume_token, supplied)):
        raise PermissionDenied("Invalid or expired response session.")


def upload_id(value):
    if not isinstance(value, dict) or set(value) != {"upload_id"} or not isinstance(value["upload_id"], str):
        raise ValidationError("Expected an upload reference.")
    try:
        return UUID(value["upload_id"])
    except ValueError:
        raise ValidationError("Invalid upload reference.")


def owned_upload(session, key, value):
    upload = ResponseUpload.objects.select_for_update().filter(
        pk=upload_id(value), survey_id=session.survey_id, revision=session.revision,
        question_id=key, session=session, submission=None, state="clean", expires_at__gt=timezone.now(),
    ).first()
    if not upload or not object_path(upload.pk).is_file():
        raise ValidationError("File unavailable or not owned by this response.")
    return upload


def bind_uploads(submission, session, resume_token, allowed, values):
    """Call under the submit transaction. Rollback restores any unbound rows."""
    for key, value in values.items():
        if allowed[key].question_type != "file_upload" or value in (None, ""):
            continue
        require_enabled()
        check_token(session, resume_token)
        if (str(session.response_id) != str(submission.response_id) or session.survey_id != submission.survey_id
                or session.revision != submission.revision):
            raise PermissionDenied("Unrelated response session.")
        upload = owned_upload(session, key, value)
        upload.submission = submission
        upload.expires_at = timezone.now() + timedelta(days=retention())
        upload.save(update_fields=["submission", "expires_at"])


def expired(now):
    return ResponseUpload.objects.filter(
        Q(expires_at__lte=now) | Q(state="rejected") | Q(submission=None, session=None)
        | Q(submission=None, session__status__in=["abandoned", "completed"])
    )
