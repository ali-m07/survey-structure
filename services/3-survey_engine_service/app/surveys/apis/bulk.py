"""Workspace-scoped personalized links. Import never delivers email."""
import csv
import io
import secrets

from django.core.exceptions import ValidationError as InvalidEmail
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import Participant
from app.surveys.services.invite_codes import participant_link, rotate_participant, token_digest
from .access import allowed_surveys, audit, require_permission


MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000
SAMPLE_ROWS = 20


def _parse(upload):
    """Parse a participant CSV into unique addresses, duplicates and invalid rows.

    Shared by the import and preview endpoints so both accept exactly the same
    format: UTF-8 with optional BOM, an ``email`` header or a single-column
    list, ``,`` ``;`` or tab delimiters, quoted fields, up to 5 MiB / 10,000
    rows. Returns ``(emails, duplicates, invalid, total_rows, rows)`` where
    ``emails`` maps casefolded address to the first spelling seen, ``invalid``
    holds the reader line numbers of rejected rows, ``total_rows`` is the
    number of data rows (valid and invalid) and ``rows`` is the ordered list of
    ``(line_number, address_or_None)`` pairs for previews.
    """
    if not upload or upload.size > MAX_BYTES:
        raise ValidationError({"file": "Upload a UTF-8 CSV of up to 5 MiB."})
    emails = {}
    duplicates = 0
    invalid = []
    rows = []
    column = None
    count = 0
    try:
        text = upload.read().decode("utf-8-sig")
        first = next((line for line in text.splitlines() if line.strip()), "")
        delimiter = max(",;\t", key=first.count)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        for row in reader:
            if not row or not any(cell.strip() for cell in row):
                continue
            if column is None:
                header = [cell.strip().casefold() for cell in row]
                if "email" in header:
                    column = header.index("email")
                    continue
                if len(row) != 1:
                    raise ValidationError({"file": "A multi-column CSV needs an email header."})
                column = 0
            count += 1
            if count > MAX_ROWS:
                raise ValidationError({"file": "At most 10,000 contacts per import."})
            address = row[column].strip() if column < len(row) else ""
            try:
                if len(address) > 254 or any(char in address for char in "\r\n\x00"):
                    raise InvalidEmail("Invalid email.")
                validate_email(address)
            except InvalidEmail:
                invalid.append(reader.line_num)
                rows.append((reader.line_num, None))
                continue
            key = address.casefold()
            if key in emails:
                duplicates += 1
            else:
                emails[key] = address
            rows.append((reader.line_num, address))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValidationError({"file": "Invalid UTF-8 CSV."}) from exc
    if not count:
        raise ValidationError({"file": "The CSV has no contacts."})
    return emails, duplicates, invalid, count, rows


def selected_campaign(request, survey):
    value = request.query_params.get("campaign")
    if value is None:
        return None
    if not value.isascii() or not value.isdigit() or len(value) > 18:
        raise ValidationError({"campaign": "Invalid campaign."})
    return get_object_or_404(survey.campaigns, pk=int(value))


def _existing_keys(survey, keys, campaign):
    """Return the subset of casefolded ``keys`` already in the survey."""
    if not keys:
        return set()
    present = set()
    for address in survey.participants.filter(campaign=campaign).values_list("email", flat=True).iterator():
        key = address.strip().casefold()
        if key in keys:
            present.add(key)
    return present


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
def import_participants(request, pk):
    surveys = allowed_surveys(request, True)
    survey = get_object_or_404(surveys, pk=pk)
    require_permission(request, 'view_invitations', survey)
    require_permission(request, 'view_identity', survey)
    emails, duplicates, invalid, total_rows, _rows = _parse(request.FILES.get("file"))
    with transaction.atomic():
        survey = get_object_or_404(surveys.select_for_update(), pk=pk)
        require_permission(request, 'view_invitations', survey)
        require_permission(request, 'view_identity', survey)
        valid = len(emails)
        campaign = selected_campaign(request, survey)
        present = _existing_keys(survey, emails, campaign)
        defer = campaign is not None or request.data.get("defer_links") == "1"
        existing = len(present)
        # New participants get a raw token exactly once; only its SHA-256
        # digest is stored (token stays NULL until a legacy row is rotated).
        contacts = [
            Participant(survey=survey, revision=survey.published_revision, email=address,
                        campaign=campaign, token=None,
                        token_digest=None if defer else token_digest(secrets.token_urlsafe(32)))
            for key, address in emails.items() if key not in present
        ]
        if contacts:
            try:
                Participant.objects.bulk_create(contacts, batch_size=500)
            except IntegrityError as exc:
                raise ValidationError({"file": "Participants changed. Retry this import."}) from exc
            audit(request, "import.participants", survey)
    return Response({
        "created": len(contacts),
        "existing": existing,
        "duplicates": duplicates,
        "invalid": len(invalid),
        "invalid_rows": invalid,
        "valid": valid,
        "total_rows": total_rows,
    })


def _row_status(row, seen, present):
    """Classify one parsed data row as invalid, duplicate, existing or new."""
    line, address = row
    if address is None:
        return "invalid"
    key = address.casefold()
    if key in seen:
        return "duplicate"
    seen.add(key)
    return "existing" if key in present else "new"


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
def preview_participants(request, pk):
    """Report what importing a CSV would do without touching any data."""
    survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
    require_permission(request, 'view_invitations', survey)
    require_permission(request, 'view_identity', survey)
    emails, duplicates, invalid, total_rows, rows = _parse(request.FILES.get("file"))
    present = _existing_keys(survey, set(emails), selected_campaign(request, survey))
    existing = len(present)
    valid = len(emails)
    seen = set()
    sample = [
        {"row": line, "email": address, "status": _row_status((line, address), seen, present)}
        for line, address in rows[:SAMPLE_ROWS]
    ]
    return Response({
        "total_rows": total_rows,
        "valid": valid,
        "duplicates": duplicates,
        "existing": existing,
        "invalid": len(invalid),
        "invalid_rows": invalid,
        "new": valid - existing,
        "sample": sample,
    }, headers={"Cache-Control": "private, no-store"})


def _safe_cell(value):
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def _export_status(person):
    return ("declined" if person.declined_at else "revoked" if person.revoked_at
            or person.delivery_status == "revoked"
            else "completed" if person.completed_at else "started" if person.started_at else "pending")


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def export_participants(request, pk):
    """Export the participant list (A3-3).

    Without ``?rotate=1`` the CSV is a contact report: email, status and
    timestamps, never a link. With explicit ``?rotate=1&confirm=1`` every
    participant that has not started gets a fresh link (the re-delivery
    path); started participants keep their link and are listed without one.
    The links are returned once and are not recoverable afterwards.
    """
    from app.surveys.services.distribution_service import web_origin

    survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
    require_permission(request, 'export', survey)
    require_permission(request, 'view_invitations', survey)
    require_permission(request, 'view_identity', survey)
    campaign = selected_campaign(request, survey)
    rotate = request.query_params.get("rotate") == "1"
    confirm = request.query_params.get("confirm") == "1"
    if rotate and not confirm:
        raise ValidationError("Rotation invalidates every exported link. Confirm with rotate=1&confirm=1.")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    filename = f'survey-{survey.pk}-links.csv' if rotate else f'survey-{survey.pk}-contacts.csv'
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response.write("\ufeff")
    writer = csv.writer(response, quoting=csv.QUOTE_ALL)
    writer.writerow(["email", "link", "status", "started_at", "completed_at"] if rotate
                    else ["email", "status", "started_at", "completed_at"])
    origin = web_origin() if rotate else None
    people = list(survey.participants.filter(campaign=campaign).order_by("pk"))
    rotated = 0
    for person in people:
        status = _export_status(person)
        row = [_safe_cell(person.email)]
        if rotate:
            # No CSV-injection cell may contain a leading '=' from a token.
            person = Participant.objects.select_for_update().select_related("survey").get(pk=person.pk)
            if person.started_at is not None or status in ("declined", "revoked"):
                link = ""
            else:
                person.token = None
                person.token_digest = None
                person.revoked_at = None
                link = _safe_cell(participant_link(person.survey_id, rotate_participant(person), origin))
                rotated += 1
            row.append(link)
        row.extend([status,
                    person.started_at.isoformat() if person.started_at else "",
                    person.completed_at.isoformat() if person.completed_at else ""])
        writer.writerow(row)
    audit(request, "export.participants", survey)
    return response
