import csv
import io
from datetime import date
from itertools import islice
from zipfile import ZipFile

from django.db import transaction
from django.core.validators import validate_email
from django.core.exceptions import ValidationError as InvalidEmail
from openpyxl import load_workbook
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .access import require_org_permission, organization_member, audit
from ..models import DirectoryPerson, Membership

FIELDS = ('external_id', 'name', 'email', 'unit', 'title', 'level', 'job_family', 'location',
          'direct_manager', 'matrix_manager', 'project_team', 'relationship_start',
          'relationship_end', 'language')


def read_rows(file):
    if file.size > 2_000_000:
        raise ValidationError('Upload a file smaller than 2 MB.')
    try:
        if file.name.lower().endswith('.xlsx'):
            with ZipFile(file) as archive:
                if sum(entry.file_size for entry in archive.infolist()) > 16_000_000:
                    raise ValueError
            file.seek(0)
            workbook = load_workbook(file, read_only=True, data_only=True)
            try:
                rows = list(islice(workbook.active.values, 2002))
            finally:
                workbook.close()
        elif file.name.lower().endswith('.csv'):
            rows = list(islice(csv.reader(io.StringIO(file.read().decode('utf-8-sig'))), 2002))
        else:
            raise ValueError
        if not rows or len(rows) > 2001 or any(len(row) > 64 for row in rows):
            raise ValueError
        return [[str(cell).strip() if cell is not None else '' for cell in row] for row in rows]
    except Exception as exc:
        raise ValidationError('Use a CSV or XLSX with up to 2000 entries and 64 columns.') from exc


def clean_profile(profile):
    if not profile['external_id'] or len(profile['external_id']) > 120 or not profile['name']:
        return 'External ID and name are required. External ID is limited to 120 characters.'
    if any(len(value) > 255 for value in profile.values()):
        return 'Each field is limited to 255 characters.'
    if profile['email']:
        try:
            validate_email(profile['email'])
        except InvalidEmail:
            return 'Invalid email.'
    if profile['language'] not in ('', 'fa', 'en', 'fr'):
        return 'Language must be fa, en or fr.'
    try:
        start, end = [date.fromisoformat(profile[key]) if profile[key] else None
                      for key in ('relationship_start', 'relationship_end')]
    except ValueError:
        return 'Relationship dates must use YYYY-MM-DD.'
    if start and end and end < start:
        return 'Relationship end precedes the start.'
    return None


def manager_errors(graph):
    managers = ('direct_manager', 'matrix_manager')
    missing = {person for person, profile in graph.items()
               if any(profile.get(key) and profile[key] not in graph for key in managers)}
    pending = {person: {profile[key] for key in managers if profile.get(key) in graph}
               for person, profile in graph.items()}
    reverse = {}
    for person, parents in pending.items():
        for manager in parents:
            reverse.setdefault(manager, []).append(person)
    ready = [person for person, parents in pending.items() if not parents]
    while ready:
        person = ready.pop()
        for child in reverse.get(person, []):
            pending[child].discard(person)
            if not pending[child]:
                ready.append(child)
    return missing | {person for person, parents in pending.items() if parents}


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def organization_directory(request):
    member = require_org_permission(request, 'manage_members')
    people = DirectoryPerson.objects.filter(tenant_id=member.tenant_id)
    headers = {'Cache-Control': 'private, no-store'}
    if request.method == 'GET':
        try:
            page = int(request.query_params.get('page', 1))
            if not 1 <= page <= 10000:
                raise ValueError
        except ValueError:
            raise ValidationError('Invalid page.')
        start = (page - 1) * 50
        return Response({'total': people.count(), 'fields': FIELDS, 'results': [
            {'external_id': person.external_id, **person.profile}
            for person in people.order_by('external_id')[start:start + 50]
        ]}, headers=headers)
    organization_member(request, write=True)
    action = request.data.get('action')
    if action not in ('inspect', 'preview', 'apply') or 'file' not in request.FILES:
        raise ValidationError('Provide a file and import action.')
    header, *rows = read_rows(request.FILES['file'])
    if action == 'inspect':
        return Response({'columns': header, 'fields': FIELDS, 'sample': rows[:5]}, headers=headers)
    import json
    try:
        mapping = json.loads(request.data.get('mapping', '{}'))
        if not isinstance(mapping, dict) or not {'external_id', 'name'} <= mapping.keys():
            raise ValueError
        if any(field not in FIELDS or type(index) is not int or not 0 <= index < len(header)
               for field, index in mapping.items()) or len(set(mapping.values())) != len(mapping):
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError('Map distinct file columns, including external_id and name.')
    if action == 'apply':
        Membership.objects.filter(tenant_id=member.tenant_id).order_by('pk').select_for_update().first()
    previous = dict(people.values_list('external_id', 'profile'))
    incoming, errors, seen = {}, [], set()
    for line, row in enumerate(rows, 2):
        if not any(row):
            continue
        profile = {field: row[mapping[field]] if field in mapping and mapping[field] < len(row) else ''
                   for field in FIELDS}
        bad = clean_profile(profile)
        person = profile.pop('external_id')
        if bad or person in seen:
            errors.append({'row': line, 'error': bad or 'Duplicate external ID in file.'})
        else:
            incoming[person] = (line, profile)
        seen.add(person)
    graph = {**previous, **{key: profile for key, (_, profile) in incoming.items()}}
    for person in sorted(manager_errors(graph)):
        line, _ = incoming.get(person, (None, None))
        errors.append({'row': line, 'external_id': person, 'error': 'Unknown manager or circular reporting relationship.'})
    changed = [key for key, (_, profile) in incoming.items() if previous.get(key) != profile]
    if action == 'apply' and not errors:
        for key in changed:
            _, profile = incoming[key]
            people.update_or_create(external_id=key, defaults={'tenant_id': member.tenant_id, 'profile': profile})
        if changed:
            audit(request, 'import.directory', member)
    return Response({'rows': len(incoming), 'changed': len(changed), 'errors': errors,
                     'sample': [{'external_id': key, **profile} for key, (_, profile) in list(incoming.items())[:5]]},
                    status=400 if action == 'apply' and errors else 200, headers=headers)
