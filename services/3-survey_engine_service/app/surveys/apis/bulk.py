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
from app.surveys.services.distribution_service import DistributionService
from .access import allowed_surveys, audit, require_permission


MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000


def _parse(upload):
    if not upload or upload.size > MAX_BYTES:
        raise ValidationError({"file": "Upload a UTF-8 CSV of up to 5 MiB."})
    emails = {}
    duplicates = 0
    invalid = []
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
                continue
            key = address.casefold()
            if key in emails:
                duplicates += 1
            else:
                emails[key] = address
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValidationError({"file": "Invalid UTF-8 CSV."}) from exc
    if not count:
        raise ValidationError({"file": "The CSV has no contacts."})
    return emails, duplicates, invalid


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
def import_participants(request, pk):
    surveys = allowed_surveys(request, True)
    survey = get_object_or_404(surveys, pk=pk)
    require_permission(request, 'view_invitations', survey)
    emails, duplicates, invalid = _parse(request.FILES.get("file"))
    with transaction.atomic():
        survey = get_object_or_404(surveys.select_for_update(), pk=pk)
        existing = 0
        for address in survey.participants.values_list("email", flat=True).iterator():
            if emails.pop(address.strip().casefold(), None) is not None:
                existing += 1
        contacts = [
            Participant(survey=survey, email=address, token=secrets.token_urlsafe(32))
            for address in emails.values()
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
    })


def _safe_cell(value):
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def export_participants(request, pk):
    survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
    require_permission(request, 'export', survey)
    require_permission(request, 'view_identity', survey)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="survey-{survey.pk}-links.csv"'
    response["Cache-Control"] = "private, no-store"
    response.write("\ufeff")
    writer = csv.writer(response, quoting=csv.QUOTE_ALL)
    writer.writerow(["email", "link", "status", "started_at", "completed_at"])
    distribution = DistributionService()
    for person in survey.participants.order_by("pk").iterator():
        status = "completed" if person.completed_at else "started" if person.started_at else "pending"
        writer.writerow([
            _safe_cell(person.email),
            _safe_cell(distribution.generate_survey_link(person)),
            status,
            person.started_at.isoformat() if person.started_at else "",
            person.completed_at.isoformat() if person.completed_at else "",
        ])
    audit(request, "export.participants", survey)
    return response
