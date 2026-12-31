"""180/360 evaluation endpoints (C-2..C-7, D-3, D-4).

Mounted under ``/api/v1/survey/evaluation/...`` alongside the existing
``/evaluations/`` vertical. Permission mapping (reuses existing keys):

* create/edit frameworks and cycles: ``edit_surveys`` (org membership, write)
* launch/close/reopen/assign: ``edit_surveys`` (or ``publish_surveys``)
* score: ``edit_surveys``
* release/revoke: ``publish_surveys``
* results aggregate: ``view_analytics``
* per-subject report: active ``ReportRelease`` for the caller's audience, or
  ``view_analytics`` with ``?preview=1`` (documented preview, not released)
* viewers are read-only: any write needs a non-viewer membership.

All evaluation objects are tenant-scoped; cross-tenant ids resolve to 404.
"""
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import (
    AuditEvent, Behavior, Competency, CompetencyFramework, CycleAssignment,
    CycleGroup, CycleSubject, DevelopmentAction, EvaluationCycle,
    EvaluationResponse, Membership, OrganizationPrivacyPolicy, ReportRelease,
    ScoreRun,
)
from app.surveys.services.evaluation_scoring import score_cycle
from .assignment_states import blocked as _task_blocked, expire_pending, locked_task, transition
from .access import has_permission, organization_member, permissions_for, require_org_permission, tenant

API = '/api/v1/survey/'


def _audit(request, action, obj, **detail):
    cycle_id = detail.pop('cycle_id', None)
    AuditEvent.objects.create(
        tenant_id=tenant(request), user=request.user, action=action,
        object_id=str(obj.pk),
        detail={'model': obj._meta.model_name, 'cycle_id': cycle_id, **detail},
    )


def _member(request, write=False):
    return organization_member(request, write)


def _can(request, key):
    return has_permission(request, key)


def _require(request, key):
    if not _can(request, key):
        raise PermissionDenied('You do not have permission to perform this action.')


def _tenant_cycles(request):
    # The token workflow must never expose or mutate account-bound cycles.
    return EvaluationCycle.objects.filter(tenant_id=_member(request).tenant_id, space__isnull=True)


def _cycle(request, pk):
    return get_object_or_404(_tenant_cycles(request), pk=pk)


def _int(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValidationError({field: 'Provide an integer id.'})
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError({field: 'Provide an integer id.'})


def _bool(value, field):
    if not isinstance(value, bool):
        raise ValidationError({field: 'Must be true or false.'})
    return value


def _decimal(value, field, places='0.01'):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field: 'Provide a number.'})
    if not number.is_finite():
        raise ValidationError({field: 'Provide a number.'})
    return number.quantize(Decimal(places))


# --- Frameworks -------------------------------------------------------------

def _token_frameworks(org):
    return CompetencyFramework.objects.filter(tenant_id=org).exclude(cycles__space__isnull=False)


def _framework_payload(framework):
    return {
        'id': framework.pk,
        'name': framework.name,
        'version': framework.version,
        'description': framework.description,
        'created_by_id': framework.created_by_id,
        'created_at': framework.created_at.isoformat(),
        'competencies': [
            {
                'id': competency.pk, 'code': competency.code, 'name': competency.name,
                'description': competency.description, 'weight': str(competency.weight),
                'order': competency.order,
                'behaviors': [
                    {
                        'id': behavior.pk, 'code': behavior.code,
                        'self_text': behavior.self_text, 'other_text': behavior.other_text,
                        'reverse': behavior.reverse, 'weight': str(behavior.weight),
                        'order': behavior.order,
                    }
                    for behavior in competency.behaviors.all()
                ],
            }
            for competency in framework.competencies.all()
        ],
    }


def _validate_framework(data):
    if not isinstance(data, dict):
        raise ValidationError('Expected an object.')
    name = data.get('name')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
        raise ValidationError({'name': 'Provide a framework name.'})
    version = data.get('version', 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValidationError({'version': 'Version must be a positive integer.'})
    description = data.get('description', '')
    if not isinstance(description, str):
        raise ValidationError({'description': 'Provide text.'})
    raw_competencies = data.get('competencies')
    if not isinstance(raw_competencies, list) or not 1 <= len(raw_competencies) <= 100:
        raise ValidationError({'competencies': 'Provide between 1 and 100 competencies.'})
    seen_codes = set()
    prepared = []
    for index, raw in enumerate(raw_competencies):
        if not isinstance(raw, dict):
            raise ValidationError({'competencies': {index: 'Expected an object.'}})
        code = raw.get('code')
        if not isinstance(code, str) or not code.strip() or len(code.strip()) > 64:
            raise ValidationError({'competencies': {index: 'A code is required.'}})
        code = code.strip()
        if code in seen_codes:
            raise ValidationError({'competencies': {index: f'Duplicate competency code: {code}'}})
        seen_codes.add(code)
        name = raw.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ValidationError({'competencies': {index: 'A name is required.'}})
        weight = _decimal(raw.get('weight', 1), 'weight')
        if weight <= 0:
            raise ValidationError({'competencies': {index: 'Weight must be greater than zero.'}})
        raw_behaviors = raw.get('behaviors', [])
        if not isinstance(raw_behaviors, list):
            raise ValidationError({'competencies': {index: 'Behaviors must be a list.'}})
        behavior_codes = set()
        behaviors = []
        for b_index, behavior in enumerate(raw_behaviors):
            if not isinstance(behavior, dict):
                raise ValidationError({'competencies': {index: 'Expected a behavior object.'}})
            b_code = behavior.get('code')
            if not isinstance(b_code, str) or not b_code.strip() or len(b_code.strip()) > 64:
                raise ValidationError({'competencies': {index: 'A behavior code is required.'}})
            b_code = b_code.strip()
            if b_code in behavior_codes:
                raise ValidationError({'competencies': {index: f'Duplicate behavior code: {b_code}'}})
            behavior_codes.add(b_code)
            self_text = behavior.get('self_text')
            other_text = behavior.get('other_text')
            if not isinstance(self_text, str) or not self_text.strip():
                raise ValidationError({'competencies': {index: 'self_text is required.'}})
            if not isinstance(other_text, str) or not other_text.strip():
                raise ValidationError({'competencies': {index: 'other_text is required.'}})
            b_weight = _decimal(behavior.get('weight', 1), 'weight')
            if b_weight <= 0:
                raise ValidationError({'competencies': {index: 'Behavior weight must be greater than zero.'}})
            reverse = behavior.get('reverse', False)
            if not isinstance(reverse, bool):
                raise ValidationError({'competencies': {index: 'reverse must be true or false.'}})
            order = behavior.get('order', b_index)
            if isinstance(order, bool) or not isinstance(order, int):
                raise ValidationError({'competencies': {index: 'order must be an integer.'}})
            behaviors.append({'code': b_code, 'self_text': self_text.strip(),
                              'other_text': other_text.strip(), 'reverse': reverse,
                              'weight': b_weight, 'order': order})
        order = raw.get('order', index)
        if isinstance(order, bool) or not isinstance(order, int):
            raise ValidationError({'competencies': {index: 'order must be an integer.'}})
        prepared.append({'code': code, 'name': name.strip(),
                         'description': raw.get('description', '') if isinstance(raw.get('description', ''), str) else '',
                         'weight': weight, 'order': order, 'behaviors': behaviors})
    return {'name': name.strip(), 'version': version, 'description': description.strip(),
            'competencies': prepared}


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def frameworks(request):
    org = tenant(request)
    if request.method == 'GET':
        rows = _token_frameworks(org).prefetch_related('competencies__behaviors')
        return Response({'count': rows.count(), 'results': [_framework_payload(row) for row in rows]})
    _member(request, True)
    _require(request, 'edit_surveys')
    cleaned = _validate_framework(request.data)
    if CompetencyFramework.objects.filter(tenant_id=org, name=cleaned['name'], version=cleaned['version']).exists():
        raise ValidationError({'name': 'A framework with this name and version already exists.'})
    framework = CompetencyFramework.objects.create(
        tenant_id=org, name=cleaned['name'], version=cleaned['version'],
        description=cleaned['description'], created_by_id=str(request.user.pk),
    )
    for item in cleaned['competencies']:
        competency = Competency.objects.create(
            framework=framework, code=item['code'], name=item['name'],
            description=item['description'], weight=item['weight'], order=item['order'],
        )
        for behavior in item['behaviors']:
            Behavior.objects.create(competency=competency, **behavior)
    _audit(request, 'evaluation.framework.create', framework)
    return Response(_framework_payload(framework), status=201)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def framework_detail(request, pk):
    framework = get_object_or_404(
        _token_frameworks(_member(request).tenant_id).prefetch_related('competencies__behaviors'),
        pk=pk,
    )
    return Response(_framework_payload(framework))


# --- Cycles -----------------------------------------------------------------

def _group_payload(group):
    return {
        'id': group.pk, 'kind': group.kind, 'name': group.name,
        'weight': str(group.weight), 'min_raters': group.min_raters,
        'required': group.required, 'order': group.order,
    }


def _cycle_payload(cycle):
    counts = {}
    for row in cycle.assignments.values('status'):
        counts[row['status']] = counts.get(row['status'], 0) + 1
    return {
        'id': cycle.pk, 'name': cycle.name, 'pattern': cycle.pattern,
        'status': cycle.status, 'identity_mode': cycle.identity_mode,
        'framework': cycle.framework_id, 'scale_min': cycle.scale_min,
        'scale_max': cycle.scale_max, 'coverage_threshold': str(cycle.coverage_threshold),
        'min_group_size': cycle.min_group_size, 'org_report_min': cycle.org_report_min,
        'self_included_in_others': cycle.self_included_in_others,
        'starts_at': cycle.starts_at.isoformat() if cycle.starts_at else None,
        'ends_at': cycle.ends_at.isoformat() if cycle.ends_at else None,
        'revision': cycle.revision,
        'groups': [_group_payload(group) for group in cycle.groups.all()],
        'subjects': [
            {'id': subject.pk, 'name': subject.name, 'email': subject.email,
             'position': subject.position, 'user': subject.user_id}
            for subject in cycle.subjects.all()
        ],
        'assignment_counts': counts,
    }


def _privacy_floor(tenant_id):
    """Return the organization privacy policy or defaults when none exists."""
    policy = OrganizationPrivacyPolicy.objects.filter(tenant_id=tenant_id).first()
    if policy is None:
        policy = OrganizationPrivacyPolicy(tenant_id=tenant_id)
    return policy


def _check_privacy_floor(org, cleaned):
    """Reject a cycle payload weaker than the organization privacy floor (C-7).

    Applies on create and on any later edit; existing cycles keep their own
    stored values when the policy changes later.
    """
    policy = _privacy_floor(org)
    failures = []
    if cleaned['min_group_size'] < policy.min_group_size:
        failures.append(('min_group_size',
                         f'Must be at least the organization policy floor of {policy.min_group_size}.'))
    if cleaned['org_report_min'] < policy.org_report_min:
        failures.append(('org_report_min',
                         f'Must be at least the organization policy floor of {policy.org_report_min}.'))
    if cleaned['coverage_threshold'] < policy.coverage_threshold:
        failures.append(('coverage_threshold',
                         f'Must be at least the organization policy floor of {policy.coverage_threshold}.'))
    if cleaned['self_included_in_others'] and not policy.self_included_in_others:
        failures.append(('self_included_in_others',
                         'The organization privacy policy does not allow including self ratings in others.'))
    if failures:
        raise ValidationError(dict(failures))


def _validate_cycle(request, data):
    if not isinstance(data, dict):
        raise ValidationError('Expected an object.')
    name = data.get('name')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 255:
        raise ValidationError({'name': 'Provide a cycle name.'})
    pattern = data.get('pattern', '180')
    if pattern not in dict(EvaluationCycle.PATTERN_CHOICES):
        raise ValidationError({'pattern': 'Invalid pattern.'})
    framework_id = _int(data.get('framework'), 'framework')
    framework = _token_frameworks(_member(request).tenant_id).filter(pk=framework_id).first()
    if framework is None:
        raise ValidationError({'framework': 'Framework not found in this organization.'})
    identity_mode = data.get('identity_mode', 'confidential')
    if identity_mode not in dict(EvaluationCycle.IDENTITY_CHOICES):
        raise ValidationError({'identity_mode': 'Invalid identity mode.'})
    scale_min = data.get('scale_min', 1)
    scale_max = data.get('scale_max', 5)
    if isinstance(scale_min, bool) or not isinstance(scale_min, int) or isinstance(scale_max, bool) or not isinstance(scale_max, int) or scale_max <= scale_min:
        raise ValidationError({'scale': 'Scale bounds must be integers with max > min.'})
    coverage = _decimal(data.get('coverage_threshold', '0.600'), 'coverage_threshold', '0.001')
    if not 0 <= coverage <= 1:
        raise ValidationError({'coverage_threshold': 'Must be between 0 and 1.'})
    min_group_size = data.get('min_group_size', 3)
    org_report_min = data.get('org_report_min', 5)
    for field, value, floor in (('min_group_size', min_group_size, 3), ('org_report_min', org_report_min, 5)):
        if type(value) is not int or value < floor:
            raise ValidationError({field: f'Must be an integer of at least {floor}.'})
    self_included = data.get('self_included_in_others', False)
    if not isinstance(self_included, bool):
        raise ValidationError({'self_included_in_others': 'Must be true or false.'})
    raw_groups = data.get('groups')
    if not isinstance(raw_groups, list) or not raw_groups:
        raise ValidationError({'groups': 'Provide at least one group.'})
    groups = []
    kinds = set()
    for index, raw in enumerate(raw_groups):
        if not isinstance(raw, dict):
            raise ValidationError({'groups': {index: 'Expected an object.'}})
        kind = raw.get('kind')
        if kind not in dict(CycleGroup.KIND_CHOICES):
            raise ValidationError({'groups': {index: 'Invalid group kind.'}})
        if kind in kinds:
            raise ValidationError({'groups': {index: f'Duplicate group kind: {kind}'}})
        kinds.add(kind)
        weight = _decimal(raw.get('weight', 0), 'weight')
        if weight < 0 or weight > 100:
            raise ValidationError({'groups': {index: 'Weight must be between 0 and 100.'}})
        min_raters = raw.get('min_raters', 1)
        if isinstance(min_raters, bool) or not isinstance(min_raters, int) or min_raters < 1:
            raise ValidationError({'groups': {index: 'min_raters must be positive.'}})
        required = raw.get('required', True)
        if not isinstance(required, bool):
            raise ValidationError({'groups': {index: 'required must be true or false.'}})
        groups.append({'kind': kind, 'name': raw.get('name') or kind, 'weight': weight,
                       'min_raters': min_raters, 'required': required,
                       'order': raw.get('order', index)})
    if 'self' not in kinds:
        raise ValidationError({'groups': 'A self group is required.'})
    non_self = [g for g in groups if g['kind'] != 'self']
    if not non_self:
        raise ValidationError({'groups': 'Provide at least one non-self rater group.'})
    if sum((g['weight'] for g in non_self), Decimal(0)) != Decimal('100'):
        raise ValidationError({'groups': 'Non-self group weights must sum to 100.'})
    return {
        'name': name.strip(), 'pattern': pattern, 'framework': framework,
        'identity_mode': identity_mode, 'scale_min': scale_min, 'scale_max': scale_max,
        'coverage_threshold': coverage, 'min_group_size': min_group_size,
        'org_report_min': org_report_min, 'self_included_in_others': self_included,
        'groups': groups,
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycles(request):
    org = tenant(request)
    if request.method == 'GET':
        _require(request, 'publish_surveys')
        rows = _tenant_cycles(request).prefetch_related('groups', 'subjects', 'assignments')
        return Response({'count': rows.count(), 'results': [_cycle_payload(row) for row in rows]})
    _member(request, True)
    _require(request, 'edit_surveys')
    cleaned = _validate_cycle(request, request.data)
    _check_privacy_floor(org, cleaned)
    if EvaluationCycle.objects.filter(tenant_id=org, name=cleaned['name']).exists():
        raise ValidationError({'name': 'A cycle with this name already exists.'})
    cycle = EvaluationCycle.objects.create(
        tenant_id=org, name=cleaned['name'], pattern=cleaned['pattern'],
        framework=cleaned['framework'], identity_mode=cleaned['identity_mode'],
        scale_min=cleaned['scale_min'], scale_max=cleaned['scale_max'],
        coverage_threshold=cleaned['coverage_threshold'],
        min_group_size=cleaned['min_group_size'], org_report_min=cleaned['org_report_min'],
        self_included_in_others=cleaned['self_included_in_others'],
        created_by_id=str(request.user.pk),
    )
    for group in cleaned['groups']:
        CycleGroup.objects.create(cycle=cycle, **group)
    _audit(request, 'evaluation.cycle.create', cycle)
    return Response(_cycle_payload(cycle), status=201)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cycle_detail(request, pk):
    return Response(_cycle_payload(_cycle(request, pk)))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_subjects(request, pk):
    cycle = _cycle(request, pk)
    _member(request, True)
    _require(request, 'edit_surveys')
    if cycle.status not in ('draft', 'nomination', 'scheduled'):
        raise ValidationError('Subjects can only be added before launch.')
    data = request.data if isinstance(request.data, dict) else {}
    name = data.get('name')
    email = data.get('email')
    if not isinstance(name, str) or not name.strip():
        raise ValidationError({'name': 'A name is required.'})
    if not isinstance(email, str) or '@' not in email or len(email) > 254:
        raise ValidationError({'email': 'A valid email is required.'})
    email = email.strip().lower()
    if cycle.subjects.filter(email=email).exists():
        raise ValidationError({'email': 'This subject already exists in the cycle.'})
    user = None
    if data.get('user') not in (None, ''):
        user_id = _int(data.get('user'), 'user')
        user = User.objects.filter(pk=user_id, survey_memberships__tenant_id=cycle.tenant_id).first()
        if user is None:
            raise ValidationError({'user': 'User not found.'})
    position = data.get('position', '')
    subject = CycleSubject.objects.create(
        cycle=cycle, user=user, name=name.strip(), email=email,
        position=position if isinstance(position, str) else '',
    )
    _audit(request, 'evaluation.subject.create', subject, cycle_id=cycle.pk)
    return Response({'id': subject.pk, 'name': subject.name, 'email': subject.email,
                     'position': subject.position, 'user': subject.user_id}, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_assignments(request, pk):
    from ..models import DirectoryPerson

    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'edit_surveys')
    if cycle.status not in ('draft', 'scheduled'):
        raise ValidationError('Assignments can only be added before launch.')
    data = request.data if isinstance(request.data, dict) else {}
    subject = cycle.subjects.filter(pk=_int(data.get('subject'), 'subject')).first()
    if subject is None:
        raise ValidationError({'subject': 'Subject not found in this cycle.'})
    group = cycle.groups.filter(pk=_int(data.get('group'), 'group')).first()
    if group is None:
        raise ValidationError({'group': 'Group not found in this cycle.'})
    rater_email = (data.get('rater_email') or '').strip().lower() if isinstance(data.get('rater_email') or '', str) else ''
    rater_name = (data.get('rater_name') or '').strip() if isinstance(data.get('rater_name') or '', str) else ''
    rater_user = None
    if data.get('rater_user') not in (None, ''):
        rater_user = User.objects.filter(pk=_int(data.get('rater_user'), 'rater_user'), survey_memberships__tenant_id=cycle.tenant_id).first()
        if rater_user is None:
            raise ValidationError({'rater_user': 'Rater user not found.'})
    directory_id = data.get('directory_rater')
    if directory_id is not None:
        if not isinstance(directory_id, str) or not directory_id or len(directory_id) > 120:
            raise ValidationError({'directory_rater': 'Provide an external ID.'})
        if cycle.identity_mode == 'anonymous' or rater_user or rater_email:
            raise ValidationError({'directory_rater': 'Select one identity source for a tracked cycle.'})
        profile = DirectoryPerson.objects.filter(
            tenant_id=cycle.tenant_id, external_id=directory_id
        ).values_list('profile', flat=True).first() or {}
        rater_email = profile.get('email', '').lower()
        rater_name = profile.get('name', '')
        if not rater_email:
            raise ValidationError({'directory_rater': 'Select a directory entry with an email address.'})
    if rater_user and rater_email and rater_user.email.lower() != rater_email:
        raise ValidationError({'rater_email': 'The account and email must match.'})
    rater_email = rater_email or (rater_user.email.lower() if rater_user else '')
    is_subject = bool(rater_email and rater_email == subject.email.lower()
                      or rater_user and rater_user.pk == subject.user_id)
    if (group.kind == 'self') != is_subject:
        raise ValidationError({'rater_email': 'Self assessments are only allowed for the subject.'})
    if cycle.identity_mode == 'anonymous':
        rater_email = ''
        rater_name = ''
        rater_user = None
    round_assignments = cycle.assignments.filter(subject=subject, round_number=cycle.revision)
    match = Q(pk__in=[])
    if rater_email:
        match |= Q(rater_email__iexact=rater_email)
    if rater_user:
        match |= Q(rater_user=rater_user)
    conflicts = list(round_assignments.filter(match)[:2])
    if conflicts:
        old = conflicts[0]
        if (len(conflicts) != 1 or old.status != 'invited' or
                data.get('replace_assignment') != old.pk):
            return Response({'rater': 'Choose one role for this rater and subject in this round.',
                             'assignment': old.pk}, status=409)
        _audit(request, 'evaluation.assignment.replace', old, cycle_id=cycle.pk,
               group=old.group_id, new_group=group.pk)
        old.delete()
    assignment = CycleAssignment.objects.create(
        cycle=cycle, subject=subject, group=group, rater_user=rater_user,
        rater_name=rater_name, rater_email=rater_email,
        token=secrets.token_urlsafe(32), status='invited', round_number=cycle.revision,
    )
    _audit(request, 'evaluation.assignment.create', assignment, cycle_id=cycle.pk)
    return Response({'id': assignment.pk, 'token': assignment.token,
                     'subject': subject.pk, 'group': group.pk,
                     'rater_email': assignment.rater_email, 'status': assignment.status}, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_launch(request, pk):
    from django.utils.dateparse import parse_datetime

    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'publish_surveys')
    if cycle.status not in ('draft', 'approval', 'scheduled'):
        raise ValidationError('This cycle cannot be launched.')
    # C-7: the organization privacy policy is shown before start; a cycle below
    # the current floor (for example after the floor was raised) cannot launch.
    _check_privacy_floor(cycle.tenant_id, {
        'min_group_size': cycle.min_group_size,
        'org_report_min': cycle.org_report_min,
        'coverage_threshold': cycle.coverage_threshold,
        'self_included_in_others': cycle.self_included_in_others,
    })
    if not isinstance(request.data, dict):
        raise ValidationError('Invalid schedule.')
    for field in ('starts_at', 'ends_at'):
        if field not in request.data:
            continue
        value = request.data[field]
        try:
            timestamp = parse_datetime(value) if isinstance(value, str) else None
        except ValueError:
            timestamp = None
        if timestamp is None or timezone.is_naive(timestamp):
            raise ValidationError({field: 'Provide a timestamp with a timezone.'})
        setattr(cycle, field, timestamp)
    if cycle.starts_at and cycle.ends_at and cycle.starts_at >= cycle.ends_at:
        raise ValidationError({'ends_at': 'The end must follow the start.'})
    now = timezone.now()
    if cycle.ends_at and cycle.ends_at <= now:
        raise ValidationError('The cycle end time has passed.')
    if cycle.starts_at and cycle.starts_at > now:
        cycle.status = 'scheduled'
        cycle.save(update_fields=['status', 'starts_at', 'ends_at', 'updated_at'])
        _audit(request, 'evaluation.cycle.schedule', cycle, cycle_id=cycle.pk)
        return Response({'status': cycle.status, 'assignments': cycle.assignments.count()})
    cycle.status = 'open'
    if cycle.starts_at is None:
        cycle.starts_at = timezone.now()
    cycle.save(update_fields=['status', 'starts_at', 'ends_at', 'updated_at'])
    _audit(request, 'evaluation.cycle.launch', cycle, cycle_id=cycle.pk)
    return Response({'status': cycle.status, 'assignments': cycle.assignments.count()})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_close(request, pk):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'publish_surveys')
    if cycle.status not in ('open', 'paused'):
        raise ValidationError('Only open or paused cycles can be closed.')
    cycle.status = 'closed'
    cycle.ends_at = timezone.now()
    cycle.save(update_fields=['status', 'ends_at', 'updated_at'])
    expire_pending(cycle)
    _audit(request, 'evaluation.cycle.close', cycle, cycle_id=cycle.pk)
    return Response({'status': cycle.status})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_lifecycle(request, pk, operation):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'publish_surveys')
    operations = {
        'nominate': (('draft',), 'nomination'),
        'accept_nominations': (('nomination',), 'approval'),
        'pause': (('open',), 'paused'),
        'resume': (('paused',), 'open'),
        'cancel': (('draft', 'nomination', 'approval', 'scheduled', 'open', 'paused'), 'cancelled'),
        'follow_up': (('released',), 'follow_up'),
        'archive': (('released', 'follow_up'), 'archived'),
    }
    if operation not in operations:
        raise ValidationError('Unknown lifecycle operation.')
    sources, destination = operations[operation]
    if cycle.status not in sources or (
        operation == 'resume' and cycle.ends_at and cycle.ends_at <= timezone.now()
    ):
        return Response({'detail': 'This cycle cannot make that transition.'}, status=409)
    reason = request.data.get('reason') if isinstance(request.data, dict) else None
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise ValidationError({'reason': 'Provide a reason up to 500 characters.'})
    previous = cycle.status
    cycle.status = destination
    cycle.save(update_fields=['status', 'updated_at'])
    if operation == 'cancel':
        expire_pending(cycle)
    _audit(request, f'evaluation.cycle.{operation}', cycle, cycle_id=cycle.pk,
           previous=previous, status=destination, reason=reason.strip())
    return Response({'status': cycle.status})


def _cycle_data(cycle):
    return {
        'scale_min': cycle.scale_min, 'scale_max': cycle.scale_max,
        'coverage_threshold': str(cycle.coverage_threshold),
        'min_group_size': cycle.min_group_size,
        'self_included_in_others': cycle.self_included_in_others,
        'identity_mode': cycle.identity_mode,
        'groups': [
            {'id': group.pk, 'kind': group.kind, 'weight': str(group.weight),
             'min_raters': group.min_raters, 'required': group.required}
            for group in cycle.groups.all()
        ],
        'competencies': [
            {
                'id': competency.pk, 'code': competency.code, 'weight': str(competency.weight),
                'behaviors': [
                    {'id': behavior.pk, 'code': behavior.code,
                     'reverse': behavior.reverse, 'weight': str(behavior.weight)}
                    for behavior in competency.behaviors.all()
                ],
            }
            for competency in cycle.framework.competencies.prefetch_related('behaviors')
        ],
        'subjects': [{'id': subject.pk, 'name': subject.name} for subject in cycle.subjects.all()],
    }


def _cycle_responses(cycle):
    rows = []
    responses = EvaluationResponse.objects.filter(subject__cycle=cycle, group__cycle=cycle)
    if cycle.identity_mode == 'anonymous':
        responses = responses.filter(assignment=None, anonymous_round=cycle.revision)
    else:
        responses = responses.filter(
            assignment__cycle=cycle, assignment__status='submitted',
            assignment__round_number=cycle.revision,
        )
    for response in responses.select_related('assignment'):
        assignment = response.assignment
        if assignment is None:
            rater_key = f'anonymous:{response.pk}'
        else:
            rater_key = assignment.rater_email or (f'user:{assignment.rater_user_id}' if assignment.rater_user_id else f'token:{assignment.pk}')
        rows.append({
            'subject_id': response.subject_id,
            'group_id': response.group_id,
            'rater_key': rater_key,
            'answers': response.answers if isinstance(response.answers, dict) else {},
        })
    return rows


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_score(request, pk):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'edit_surveys')
    if cycle.status not in ('closed', 'scoring', 'review'):
        raise ValidationError('Close the cycle before scoring.')
    results = score_cycle(_cycle_data(cycle), _cycle_responses(cycle))
    version = (cycle.score_runs.order_by('-version').values_list('version', flat=True).first() or 0) + 1
    run = ScoreRun.objects.create(
        cycle=cycle, version=version, status='computed', results=results,
        created_by_id=str(request.user.pk),
    )
    cycle.status = 'review'
    cycle.save(update_fields=['status', 'updated_at'])
    _audit(request, 'evaluation.cycle.score', cycle, cycle_id=cycle.pk, version=version)
    return Response({'status': cycle.status, 'version': run.version, 'results': results}, status=201)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def cycle_results(request, pk):
    cycle = _cycle(request, pk)
    _require(request, 'view_analytics')
    if cycle.status not in ('review', 'approved', 'released', 'follow_up', 'archived'):
        return Response({'detail': 'No current score.'}, status=404)
    run = cycle.score_runs.order_by('-version').first()
    if run is None:
        return Response({'detail': 'No score run yet.'}, status=404)
    if request.query_params.get('scope') == 'organization':
        from app.surveys.services.disclosure import DisclosureContext, can_disclose_number
        people = list(cycle.subjects.values('id', 'user_id', 'email'))
        covered = {
            str(subject_id) for subject_id in cycle.subjects.filter(
                responses__anonymous_round=cycle.revision,
            ).values_list('pk', flat=True)
        } if cycle.identity_mode == 'anonymous' else {
            str(subject_id) for subject_id in cycle.subjects.filter(
                responses__assignment__round_number=cycle.revision,
                responses__assignment__status='submitted',
            ).values_list('pk', flat=True)
        }
        scores = [
            (str(row['user_id']) if row['user_id'] else row['email'].strip().casefold(),
             run.results.get('subjects', {}).get(str(row['id']), {}).get('composite', {}).get('normalized'))
            for row in people if str(row['id']) in covered
        ]
        values = {key: Decimal(value) for key, value in scores if key and value is not None}
        # Central disclosure service (C-8): the organization aggregate is a
        # number like any other and must clear the reporting minimum.
        ctx = DisclosureContext(tenant_id=cycle.tenant_id, org_policy={
            'min_group_size': cycle.min_group_size, 'org_report_min': cycle.org_report_min,
            'coverage_threshold': str(cycle.coverage_threshold),
            'self_included_in_others': cycle.self_included_in_others,
        })
        if not can_disclose_number(ctx, len(values)):
            return Response({'suppressed': True})
        return Response({
            'suppressed': False, 'participants': len(values),
            'normalized_mean': str(round(sum(values.values()) / len(values), 2)),
        }, headers={'Cache-Control': 'private, no-store'})
    return Response({'cycle': cycle.pk, 'version': run.version, 'status': run.status,
                     'computed_at': run.computed_at.isoformat(), 'results': run.results})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_approve(request, pk):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'publish_surveys')
    _require(request, 'view_analytics')
    run = cycle.score_runs.order_by('-version').first()
    if (cycle.status != 'review' or not run or not isinstance(request.data, dict)
            or _int(request.data.get('version'), 'version') != run.version):
        return Response({'detail': 'Review the latest score before approval.'}, status=409)
    cycle.status = 'approved'
    cycle.save(update_fields=['status', 'updated_at'])
    _audit(request, 'evaluation.cycle.approve', cycle, cycle_id=cycle.pk, version=run.version)
    return Response({'status': cycle.status, 'version': run.version})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def cycle_reopen(request, pk):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    _member(request, True)
    _require(request, 'publish_surveys')
    data = request.data if isinstance(request.data, dict) else {}
    reason = data.get('reason', '')
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError({'reason': 'Provide a reason.'})
    if cycle.status not in ('closed', 'scoring', 'review', 'approved', 'released', 'follow_up', 'archived'):
        raise ValidationError('This cycle cannot be reopened.')
    now = timezone.now()
    cycle.status = 'open'
    cycle.ends_at = None
    cycle.revision += 1
    cycle.save(update_fields=['status', 'ends_at', 'revision', 'updated_at'])
    cycle.releases.filter(revoked_at__isnull=True).update(revoked_at=now, revoke_reason=reason.strip())
    _audit(request, 'evaluation.cycle.reopen', cycle, cycle_id=cycle.pk, reason=reason.strip())
    return Response({'status': cycle.status})


# --- Token-based task endpoints (AllowAny, no login) ------------------------

def _task_payload(assignment):
    group = assignment.group
    cycle = assignment.cycle
    kind = group.kind
    behaviors = []
    for competency in cycle.framework.competencies.prefetch_related('behaviors'):
        for behavior in competency.behaviors.all():
            behaviors.append({
                'id': behavior.pk,
                'code': behavior.code,
                'competency': competency.code,
                'text': behavior.self_text if kind == 'self' else behavior.other_text,
            })
    return {
        'cycle_name': cycle.name,
        'subject_name': assignment.subject.name,
        'group_kind': kind,
        'group_name': group.name,
        'scale_min': cycle.scale_min,
        'scale_max': cycle.scale_max,
        'identity_mode': cycle.identity_mode,
        'min_group_size': cycle.min_group_size,
        'org_report_min': cycle.org_report_min,
        'status': assignment.status,
        'behaviors': behaviors,
    }


@api_view(['GET'])
@permission_classes([AllowAny])
@transaction.atomic
def task_detail(request, token):
    assignment = locked_task(token)
    blocked = _task_blocked(assignment)
    if blocked:
        return blocked
    if assignment.status == 'submitted':
        return Response({'status': 'submitted'})
    if assignment.status == 'declined':
        return Response({'status': 'declined'})
    if request.method == 'GET' and assignment.status == 'invited':
        transition(assignment, 'seen')
    return Response(_task_payload(assignment))


def _valid_answer(value, cycle):
    if value == 'not_observed':
        return True
    return isinstance(value, int) and not isinstance(value, bool) and cycle.scale_min <= value <= cycle.scale_max


@api_view(['POST'])
@permission_classes([AllowAny])
@transaction.atomic
def task_submit(request, token):
    assignment = locked_task(token)
    blocked = _task_blocked(assignment)
    if blocked:
        return blocked
    if assignment.status == 'submitted':
        return Response({'detail': 'This task was already submitted.'}, status=409)
    if assignment.status == 'declined':
        return Response({'detail': 'This task was declined.'}, status=409)
    cycle = assignment.cycle
    data = request.data if isinstance(request.data, dict) else {}
    answers = data.get('answers')
    if not isinstance(answers, dict):
        raise ValidationError({'answers': 'Provide a map of behavior id to value.'})
    behavior_ids = [
        str(behavior.pk)
        for competency in cycle.framework.competencies.prefetch_related('behaviors')
        for behavior in competency.behaviors.all()
    ]
    expected = set(behavior_ids)
    supplied = set(str(key) for key in answers)
    unknown = supplied - expected
    if unknown:
        raise ValidationError({'answers': 'Answers contain unknown behaviors.'})
    missing = expected - supplied
    if missing:
        raise ValidationError({'answers': 'Answer every behavior or mark it not_observed.'})
    cleaned = {}
    for key in behavior_ids:
        value = answers.get(key)
        if not _valid_answer(value, cycle):
            raise ValidationError({'answers': {key: 'Provide a value in range or not_observed.'}})
        cleaned[key] = value
    if EvaluationResponse.objects.filter(assignment=assignment).exists():
        return Response({'detail': 'This task was already submitted.'}, status=409)
    ip = None
    if cycle.identity_mode != 'anonymous':
        ip = request.META.get('REMOTE_ADDR') or None
    if cycle.identity_mode == 'anonymous':
        EvaluationResponse.objects.create(
            subject=assignment.subject, group=assignment.group, answers=cleaned,
            submitted_at=None, anonymous_round=cycle.revision,
        )
        assignment.status = 'submitted'
        assignment.opened_at = assignment.started_at = assignment.submitted_at = None
        assignment.save(update_fields=['status', 'opened_at', 'started_at', 'submitted_at'])
    else:
        EvaluationResponse.objects.create(
            assignment=assignment, subject=assignment.subject, group=assignment.group,
            answers=cleaned, ip_address=ip,
        )
        transition(assignment, 'submitted')
    return Response({'status': 'submitted'}, status=201)


@api_view(['POST'])
@permission_classes([AllowAny])
@transaction.atomic
def task_decline(request, token):
    assignment = locked_task(token)
    blocked = _task_blocked(assignment)
    if blocked:
        return blocked
    if assignment.status == 'submitted':
        return Response({'detail': 'This task was already submitted.'}, status=409)
    if assignment.status == 'declined':
        return Response({'status': 'declined'})
    data = request.data if isinstance(request.data, dict) else {}
    reason = data.get('reason', '')
    assignment.decline_reason = (
        reason.strip() if isinstance(reason, str) and assignment.cycle.identity_mode != 'anonymous' else ''
    )
    transition(assignment, 'declined')
    return Response({'status': 'declined'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_tasks(request):
    member = organization_member(request)
    query = Q(rater_user=request.user)
    assignments = CycleAssignment.objects.filter(
        query, cycle__in=_tenant_cycles(request),
    ).exclude(cycle__identity_mode='anonymous').select_related('cycle', 'subject', 'group')
    return Response({'count': assignments.count(), 'results': [
        {
            'id': assignment.pk, 'token': assignment.token,
            'cycle': assignment.cycle_id, 'cycle_name': assignment.cycle.name,
            'subject': assignment.subject_id, 'subject_name': assignment.subject.name,
            'group_kind': assignment.group.kind, 'status': assignment.status,
        }
        for assignment in assignments
    ]})


# --- Reports and release ----------------------------------------------------

def _report_body(cycle, subject, run):
    from app.surveys.services.disclosure import DisclosureContext, disclose_subject_report
    results = run.results if isinstance(run.results, dict) else {}
    subject_result = (results.get('subjects') or {}).get(str(subject.pk), {})
    competencies = []
    for item in subject_result.get('competencies', []):
        competencies.append({
            'competency_id': item.get('competency_id'),
            'code': item.get('code'),
            'self': item.get('self'),
            'groups': [
                {
                    'group_id': group.get('group_id'), 'kind': group.get('kind'),
                    'raters': group.get('raters'), 'suppressed': group.get('suppressed'),
                    'reason': group.get('reason'),
                    'score': None if group.get('suppressed') else group.get('score'),
                    'normalized': None if group.get('suppressed') else group.get('normalized'),
                }
                for group in item.get('groups', [])
            ],
            'others': item.get('others'),
            'self_gap': item.get('self_gap'),
            'target_gap': item.get('target_gap'),
        })
    body = {
        'cycle': cycle.pk, 'cycle_name': cycle.name, 'subject': subject.pk,
        'subject_name': subject.name, 'version': run.version,
        'scale_min': cycle.scale_min, 'scale_max': cycle.scale_max,
        'competencies': competencies,
        'composite': subject_result.get('composite'),
        'meta': results.get('meta', {}),
        'formula_notes': [
            'Each rater score is the weighted mean of answered behaviors; reverse items use min + max - x.',
            'Group score is the mean over unique valid raters; groups below the minimum are hidden.',
            'Others is the weighted mean of non-self groups; required hidden groups hide others.',
            'Self gap is self minus others; normalized gap is on the 0..100 scale.',
        ],
    }
    # Central disclosure service (C-8): final gate before the body leaves
    # the service layer; a suppressed group can never carry a number.
    return disclose_subject_report(DisclosureContext(
        tenant_id=cycle.tenant_id, subject_id=subject.pk, release_active=True,
    ), body)


def _subject_in_tenant(request, subject_id):
    return get_object_or_404(
        CycleSubject.objects.select_related('cycle', 'user').filter(
            pk=subject_id, cycle__in=_tenant_cycles(request)
        )
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def subject_release(request, pk, subject_id):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    subject = get_object_or_404(cycle.subjects, pk=subject_id)
    _member(request, True)
    _require(request, 'publish_surveys')
    if cycle.status not in ('approved', 'released') or not cycle.score_runs.exists():
        return Response({'detail': 'Approve the current score first.'}, status=409)
    data = request.data if isinstance(request.data, dict) else {}
    audience = data.get('audience', 'subject')
    if audience not in dict(ReportRelease.AUDIENCE_CHOICES):
        raise ValidationError({'audience': 'Use subject, manager or coach.'})
    recipient = None
    if audience != 'subject':
        recipient = get_object_or_404(
            Membership.objects.filter(tenant_id=cycle.tenant_id, user__is_active=True)
            .exclude(user_id=subject.user_id),
            user_id=_int(data.get('recipient_user_id'), 'recipient_user_id'),
        )
    release, _ = ReportRelease.objects.update_or_create(
        cycle=cycle, subject=subject, audience=audience,
        defaults={'released_by_id': str(request.user.pk), 'released_at': timezone.now(),
                  'recipient': recipient, 'revoked_at': None, 'revoke_reason': ''},
    )
    cycle.status = 'released'
    cycle.save(update_fields=['status', 'updated_at'])
    _audit(request, 'evaluation.report.release', release, cycle_id=cycle.pk, audience=audience,
           recipient=release.recipient_id, subject=subject.pk)
    return Response({'id': release.pk, 'audience': audience, 'active': release.active,
                     'released_at': release.released_at.isoformat()}, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def subject_revoke(request, pk, subject_id):
    cycle = get_object_or_404(_tenant_cycles(request).select_for_update(), pk=pk)
    subject = get_object_or_404(cycle.subjects, pk=subject_id)
    _member(request, True)
    _require(request, 'publish_surveys')
    data = request.data if isinstance(request.data, dict) else {}
    audience = data.get('audience')
    if audience is not None and audience not in dict(ReportRelease.AUDIENCE_CHOICES):
        raise ValidationError({'audience': 'Use subject, manager or coach.'})
    reason = data.get('reason', '')
    now = timezone.now()
    releases = cycle.releases.filter(subject=subject, revoked_at__isnull=True)
    if audience:
        releases = releases.filter(audience=audience)
    updated = releases.update(revoked_at=now, revoke_reason=reason.strip() if isinstance(reason, str) else '')
    _audit(request, 'evaluation.report.revoke', subject, cycle_id=cycle.pk, audience=audience or 'all',
           revoked=updated)
    return Response({'revoked': updated})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def subject_report(request, subject_id):
    subject = _subject_in_tenant(request, subject_id)
    cycle = subject.cycle
    run, mode, blocked = _report_access(request, subject)
    if blocked is not None:
        return blocked
    preview = mode == 'preview'
    body = _report_body(cycle, subject, run)
    body['preview'] = preview
    body['released'] = not preview
    headers = {'Cache-Control': 'private, no-store'}
    if preview:
        _audit(request, 'evaluation.report.preview', subject, cycle_id=cycle.pk, version=run.version)
        return Response(body, headers=headers)
    download = request.query_params.get('download') == '1'
    if download:
        headers['Content-Disposition'] = f'attachment; filename="report-{subject.pk}-v{run.version}.json"'
    _audit(request, 'evaluation.report.download' if download else 'evaluation.report.view',
           subject, cycle_id=cycle.pk, version=run.version)
    return Response(body, headers=headers)


def _report_access(request, subject):
    """Resolve subject-report access: ``(run, mode, blocked)``.

    Mirrors the checks of ``subject_report`` so the PDF endpoint and the JSON
    endpoint share one authorization contract. ``mode`` is ``'preview'`` for
    the documented reviewer preview or ``'released'`` for an active release
    of the caller's audience; ``blocked`` carries the error response.
    """
    cycle = subject.cycle
    if cycle.status not in ('review', 'approved', 'released', 'follow_up', 'archived'):
        return None, None, Response({'detail': 'No current score.'}, status=404)
    member = organization_member(request)
    preview = request.query_params.get('preview') == '1'
    run = cycle.score_runs.order_by('-version').first()
    if run is None:
        return None, None, Response({'detail': 'No score run yet.'}, status=404)
    is_subject = subject.user_id == request.user.pk
    releases = cycle.releases.filter(subject=subject, released_at__isnull=False, revoked_at__isnull=True)
    if preview and not is_subject and has_permission(request, 'view_analytics') and (
        cycle.reviewer_id == request.user.pk or (
            cycle.reviewer_id is None and cycle.created_by_id == str(request.user.pk)
        )
    ):
        return run, 'preview', None
    if is_subject:
        if not releases.filter(audience='subject').exists():
            return None, None, Response({'detail': 'This report has not been released.'}, status=403)
    elif not releases.filter(audience__in=('manager', 'coach'), recipient=member).exists():
        return None, None, Response({'detail': 'This report has not been released.'}, status=403)
    return run, 'released', None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def subject_report_pdf(request, subject_id):
    """Persian individual evaluation report as an A4 PDF (D-2).

    Token cycles (``space`` unset) share the exact ``subject_report``
    authorization: an active release for the caller's audience, or the
    documented ``?preview=1`` for the reviewer. Workspace cycles use the
    same rights as their report view. Revoked releases never render.
    """
    member = organization_member(request)
    subject = CycleSubject.objects.select_related('cycle').filter(
        pk=subject_id, cycle__tenant_id=member.tenant_id,
    ).first()
    if subject is None:
        return Response({'detail': 'Not found.'}, status=404)
    cycle = subject.cycle
    if cycle.space_id is None:
        run, mode, blocked = _report_access(request, subject)
        if blocked is not None:
            return blocked
        from app.surveys.services.evaluation_report_pdf import report_pdf
        response = report_pdf(cycle, subject, _report_body(cycle, subject, run))
        version = run.version
    else:
        blocked = _space_report_access(request, cycle, subject)
        if blocked is not None:
            return blocked
        run = cycle.score_runs.filter(version=cycle.revision).order_by('-id').first()
        if run is None:
            return Response({'detail': 'No score run yet.'}, status=404)
        from app.surveys.services.disclosure import DisclosureContext, disclose_subject_report
        from app.surveys.services.evaluation_report_pdf import report_pdf_from_results
        body = disclose_subject_report(
            DisclosureContext(tenant_id=cycle.tenant_id, subject_id=subject.pk),
            dict(run.results) if isinstance(run.results, dict) else {},
        )
        response = report_pdf_from_results(cycle, subject, body)
        version = run.version
    response['Content-Disposition'] = f'attachment; filename="evaluation-report-{subject.pk}.pdf"'
    _audit(request, 'download.report_pdf', subject, cycle_id=cycle.pk, version=version)
    return response


def _space_report_access(request, cycle, subject):
    """Workspace-cycle PDFs follow the rights of the evaluations report view."""
    from .access import allowed_spaces
    from .evaluations import rights
    if not allowed_spaces(request).filter(pk=cycle.space_id).exists():
        return Response({'detail': 'Not found.'}, status=404)
    _, reviewer, released = rights(request, cycle, subject)
    if not (released or reviewer and cycle.status in ('computed', 'approved')):
        return Response({'detail': 'This report has not been released.'}, status=403)
    return None


# --- Development actions (D-4) ----------------------------------------------

def _action_payload(action):
    return {
        'id': action.pk, 'subject': action.subject_id, 'title': action.title,
        'behavior_code': action.behavior_code, 'baseline': action.baseline,
        'target': action.target, 'owner_name': action.owner_name,
        'resources': action.resources,
        'check_in_30': action.check_in_30.isoformat() if action.check_in_30 else None,
        'check_in_60': action.check_in_60.isoformat() if action.check_in_60 else None,
        'check_in_90': action.check_in_90.isoformat() if action.check_in_90 else None,
        'private_note': action.private_note, 'status': action.status,
        'created_at': action.created_at.isoformat(), 'updated_at': action.updated_at.isoformat(),
    }


def _parse_date(value, field):
    if value in (None, ''):
        return None
    try:
        return date.fromisoformat(value) if isinstance(value, str) else value
    except ValueError:
        raise ValidationError({field: 'Use an ISO date.'})


def _clean_action(data, partial=False):
    cleaned = {}
    if 'title' in data or not partial:
        title = data.get('title')
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 200:
            raise ValidationError({'title': 'Provide a title up to 200 characters.'})
        cleaned['title'] = title.strip()
    for field in ('behavior_code', 'baseline', 'target', 'owner_name', 'resources', 'private_note'):
        if field in data or not partial:
            value = data.get(field, '')
            if not isinstance(value, str):
                raise ValidationError({field: 'Provide text.'})
            cleaned[field] = value.strip() if field != 'private_note' else value
    for field in ('check_in_30', 'check_in_60', 'check_in_90'):
        if field in data or not partial:
            cleaned[field] = _parse_date(data.get(field), field)
    if 'status' in data:
        if data['status'] not in dict(DevelopmentAction.STATUS_CHOICES):
            raise ValidationError({'status': 'Use open or closed.'})
        cleaned['status'] = data['status']
    return cleaned


def _can_manage_actions(request, subject):
    return subject.user_id == request.user.pk


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def subject_actions(request, subject_id):
    subject = _subject_in_tenant(request, subject_id)
    if request.method == 'GET':
        owner = _can_manage_actions(request, subject)
        if not owner and not subject.releases.filter(
            cycle=subject.cycle, audience='coach', recipient=_member(request),
            revoked_at__isnull=True, released_at__isnull=False,
        ).exists():
            raise PermissionDenied('No access to this plan.')
        rows = [_action_payload(a) for a in subject.actions.all()]
        if not owner:
            for row in rows:
                row.pop('private_note', None)
        return Response({'count': len(rows), 'results': rows}, headers={'Cache-Control': 'private, no-store'})
    if not _can_manage_actions(request, subject):
        raise PermissionDenied('Only the subject can edit this plan.')
    data = request.data if isinstance(request.data, dict) else {}
    cleaned = _clean_action(data)
    action = DevelopmentAction.objects.create(
        subject=subject, created_by_id=str(request.user.pk), **cleaned,
    )
    _audit(request, 'evaluation.action.create', action, cycle_id=subject.cycle_id)
    return Response(_action_payload(action), status=201)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def action_detail(request, pk):
    action = get_object_or_404(
        DevelopmentAction.objects.select_related('subject').filter(
            pk=pk, subject__cycle__in=_tenant_cycles(request)
        )
    )
    subject = action.subject
    if not _can_manage_actions(request, subject):
        raise PermissionDenied('Only the subject can edit this plan.')
    if request.method == 'DELETE':
        _audit(request, 'evaluation.action.delete', action, cycle_id=subject.cycle_id)
        action.delete()
        return Response(status=204)
    data = request.data if isinstance(request.data, dict) else {}
    cleaned = _clean_action(data, partial=True)
    for field, value in cleaned.items():
        setattr(action, field, value)
    action.save()
    _audit(request, 'evaluation.action.update', action, cycle_id=subject.cycle_id)
    return Response(_action_payload(action))
