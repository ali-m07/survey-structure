import hashlib
import json
import re
from io import BytesIO
from zipfile import ZipFile

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import Question
from app.surveys.services.rich_content import sanitize_question_html
from .access import allowed_surveys, audit, editable, require_permission


def collect(survey, locale, write):
    rows = []
    targets = {}

    def field(obj, name, original, option=False):
        if not original:
            return
        key = f"{obj._meta.model_name}.{obj.pk}.{name}"
        value = (obj.option_translations.get(name, {}).get(locale, "") if option
                 else obj.translations.get(locale, {}).get(name, ""))
        if name == "secondary_text":
            value = obj.validation_rules["secondary_text"]
        kind = "option" if option or name.startswith("matrix_") else name
        rows.append(dict(key=key, kind=kind, original=original, value=value))
        targets[key] = (obj, name, option)

    field(survey, "title", survey.title)
    field(survey, "description", survey.description)
    sections = survey.sections.order_by("order", "pk")
    if write:
        sections = sections.select_for_update()
    questions = Question.objects.filter(section__survey=survey).order_by("order", "pk")
    if write:
        questions = questions.select_for_update()
    sections = list(sections)
    grouped = {s.pk: [] for s in sections}
    for q in questions:
        grouped[q.section_id].append(q)
    for section in sections:
        field(section, "title", section.title)
        field(section, "description", section.description)
        for q in grouped[section.pk]:
            field(q, "question_text", q.question_text)
            if q.validation_rules.get("secondary_text"):
                field(q, "secondary_text", q.question_text)
            field(q, "question_html", q.question_html)
            if q.question_type == "matrix":
                for axis in ("rows", "columns"):
                    for label in q.validation_rules.get(axis, []):
                        field(q, f"matrix_{axis}_{label}", label)
            for key, label in zip(q.option_ids, q.options):
                field(q, key, label, True)
    version = hashlib.sha256(json.dumps([locale, rows], sort_keys=True).encode()).hexdigest()
    return {"title": survey.title, "rows": rows, "version": version}, targets


def header(locale, data):
    return ["Key", "Original", locale, data["version"]]


def workbook(data, locale):
    book = Workbook()
    sheet = book.active
    sheet.title = locale
    sheet.freeze_panes = "C2"
    sheet.sheet_view.rightToLeft = locale == "fa"
    sheet.column_dimensions["A"].width = 28
    for column in ("B", "C"):
        sheet.column_dimensions[column].width = 60
    sheet.column_dimensions["D"].hidden = True
    sheet.append(header(locale, data))
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="623371")
    for index, row in enumerate(data["rows"], 2):
        for column, name in enumerate(("key", "original", "value"), 1):
            text = row[name]
            if len(text) > 32767:
                raise ValidationError("This value exceeds the Excel cell limit.")
            cell = sheet.cell(index, column, text)
            cell.data_type = "s"
    output = BytesIO()
    book.save(output)
    response = HttpResponse(output.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="translations-{locale}.xlsx"'
    response["Cache-Control"] = "private, no-store"
    return response


def read_sheet(upload, data, locale):
    if upload.size > 5 * 1024 * 1024:
        raise ValidationError("File exceeds 5 MiB.")
    try:
        with ZipFile(upload) as archive:
            if sum(item.file_size for item in archive.infolist()) > 25 * 1024 * 1024:
                raise ValidationError("Workbook too large.")
        upload.seek(0)
        book = load_workbook(upload, read_only=True, keep_links=False)
        try:
            if book.active.max_row != len(data["rows"]) + 1:
                raise ValidationError("Incorrect row count.")
            records = book.active.iter_rows(max_col=4, max_row=len(data["rows"]) + 1)
            if [cell.value for cell in next(records)] != header(locale, data):
                raise ValidationError("Wrong language or outdated template.")
            originals = {row["key"]: row["original"] for row in data["rows"]}
            values = {}
            for key, original, translation, _ in records:
                if key.value not in originals or original.value != originals.pop(key.value):
                    raise ValidationError("Source text or row identifier changed.")
                if translation.data_type == "f":
                    raise ValidationError("Enter text rather than formulas.")
                values[key.value] = "" if translation.value is None else str(translation.value)
            if originals:
                raise ValidationError("Missing rows.")
            return values
        finally:
            book.close()
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("Invalid workbook.") from exc


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def translations(request, pk, locale):
    if locale not in ("fa", "en", "fr"):
        raise ValidationError("Unsupported language.")
    upload = request.FILES.get("file")
    write = request.method == "POST" and upload is None
    surveys = allowed_surveys(request, True)
    survey = get_object_or_404(surveys.select_for_update() if write else surveys, pk=pk)
    if request.method == 'POST':
        require_permission(request, 'edit_surveys', survey)
    editable(survey)
    data, targets = collect(survey, locale, write)
    if request.method == "GET":
        return workbook(data, locale) if request.query_params.get("xlsx") else Response(data)
    if upload:
        values = read_sheet(upload, data, locale)
    else:
        if not isinstance(request.data, dict) or request.data.get("version") != data["version"]:
            return Response({"detail": "Refresh the translation workspace."}, status=409)
        values = request.data.get("values")
    if not isinstance(values, dict) or values.keys() != targets.keys():
        raise ValidationError("Invalid translation keys.")
    changed = set()
    for row in data["rows"]:
        obj, name, option = targets[row["key"]]
        value = values[row["key"]]
        if not isinstance(value, str) or len(value) > (500 if option else 50000):
            raise ValidationError("Invalid translation length.")
        value = value.strip()
        if name == "question_html":
            value = sanitize_question_html(value)
        if name in ("question_text", "question_html") and value:
            references = lambda text: sorted(re.findall(r"\{\{\d+\}\}", text))
            if references(value) != references(row["original"]):
                raise ValidationError("Preserve answer references.")
        if value == row["value"]:
            continue
        row["value"] = value
        if name == "secondary_text":
            obj.validation_rules[name] = value
        elif option:
            obj.option_translations.setdefault(name, {})[locale] = value
        else:
            obj.translations.setdefault(locale, {})[name] = value
        changed.add(obj)
    if write:
        for obj in changed:
            fields = ["translations", "option_translations", "validation_rules"] if isinstance(obj, Question) else ["translations"]
            obj.save(update_fields=fields)
        if changed:
            survey.save(update_fields=["updated_at"])
            audit(request, "translate.survey." + locale, survey)
        data, _ = collect(survey, locale, False)
    return Response(data)
