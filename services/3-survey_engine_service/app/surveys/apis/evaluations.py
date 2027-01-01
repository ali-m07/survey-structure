"""Confidential, account-bound 180 and 360 assessments."""
import secrets
from decimal import Decimal
from uuid import uuid4

from django.db import transaction, IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from ..models import (
    AuditEvent, Behavior, Competency, CompetencyFramework, CycleAssignment,
    CycleGroup, CycleSubject, DirectoryPerson, EvaluationCycle, EvaluationResponse, Membership,
    OrganizationPrivacyPolicy, ReportRelease, ScoreRun,
)
from .access import allowed_spaces, organization_member, permissions_for
from ..services import development


class BehaviorInput(serializers.Serializer):
    competency = serializers.CharField(max_length=150)
    self_text = serializers.CharField(max_length=500)
    other_text = serializers.CharField(max_length=500)
    reverse = serializers.BooleanField(default=False)
    anchors = serializers.ListField(
        child=serializers.CharField(max_length=160), min_length=5, max_length=5, required=False,
    )
    expected_role = serializers.CharField(max_length=150, required=False)
    expected_level = serializers.IntegerField(min_value=1, max_value=5, required=False)

    def validate(self, data):
        if ('expected_role' in data) != ('expected_level' in data):
            raise ValidationError('Provide both a job title and its expected level.')
        return data


class Setup(serializers.Serializer):
    behaviors = BehaviorInput(many=True, required=False, allow_empty=False, max_length=50)

    space = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=255)
    pattern = serializers.ChoiceField(choices=('180', '360'))
    subject = serializers.CharField()
    reviewer = serializers.CharField()
    manager = serializers.CharField()
    peers = serializers.ListField(child=serializers.CharField(), default=list, max_length=100)
    reports = serializers.ListField(child=serializers.CharField(), default=list, max_length=100)


TEXT = {
    'fa': ('اولویت‌ها را برای تیم توضیح می‌دهم.', 'اولویت‌ها را برای تیم توضیح می‌دهد.'),
    'en': ('I explain priorities to the team.', 'Explains priorities to the team.'),
    'fr': ('J’explique les priorités à mon équipe.', 'Explique les priorités à son équipe.'),
}


def event(request, cycle, operation, **detail):
    AuditEvent.objects.create(tenant_id=cycle.tenant_id, user=request.user,
                              action='evaluation.' + operation, object_id=str(cycle.pk),
                              detail={'round': cycle.revision, **detail})


def directory(space, operator):
    return Membership.objects.filter(
        tenant_id=space.tenant_id, user__is_active=True
    ).filter(Q(role='admin') | Q(space_grants__space=space)).exclude(
        user=operator
    ).select_related('user').distinct().order_by('user__username')


def operator_allowed(member, space):
    return (space.role == 'admin' and member.role != 'viewer'
            and 'edit_surveys' in permissions_for(member, space))


def workspace_policy(tenant_id, lock=False):
    """Keep the workspace defaults when an organization allows a lower floor."""
    policies = OrganizationPrivacyPolicy.objects
    if lock:
        policies = policies.select_for_update()
    policy = policies.filter(tenant_id=tenant_id).first() or OrganizationPrivacyPolicy()
    return {
        'min_group_size': max(3, policy.min_group_size),
        'org_report_min': max(5, policy.org_report_min),
        'coverage_threshold': max(Decimal('0.600'), policy.coverage_threshold),
    }


def assign(cycle, subject, group, user):
    return CycleAssignment.objects.create(
        cycle=cycle, subject=subject, group=group, round_number=cycle.revision,
        rater_user=user, rater_name=user.username, token=secrets.token_hex(32),
    )


@transaction.atomic
def launch(request):
    form = Setup(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data
    member = organization_member(request, True)
    space = get_object_or_404(allowed_spaces(request, True).select_for_update(), pk=data['space'])
    if not operator_allowed(member, space):
        raise PermissionDenied()
    policy = workspace_policy(member.tenant_id, lock=True)
    full = data['pattern'] == '360'
    if (full and min(len(data['peers']), len(data['reports'])) < policy['min_group_size']) or (
        not full and (data['peers'] or data['reports'])
    ):
        raise ValidationError('Invalid rater group sizes.')
    names = [data['subject'], data['manager'], data['reviewer'], *data['peers'], *data['reports']]
    people = {row.user.username: row.user for row in directory(space, request.user)}
    if len(set(names)) != len(names) or not set(names).issubset(people):
        raise ValidationError('Select distinct workspace members.')
    owner = str(request.user.pk)
    framework = CompetencyFramework.objects.create(
        tenant_id=member.tenant_id, name='Clarity ' + uuid4().hex, created_by_id=owner)
    if 'behaviors' in data:
        profile_titles = {
            profile.get('title', '').casefold() for profile in
            DirectoryPerson.objects.filter(tenant_id=member.tenant_id, profile__email__iexact=people[data['subject']].email)
            .values_list('profile', flat=True)
        } if people[data['subject']].email else set()
        targets = {}
        for row in data['behaviors']:
            role = row.get('expected_role')
            if role and role.casefold() in profile_titles:
                key = row['competency']
                target = (role, row['expected_level'])
                if key in targets and targets[key][1] != target[1]:
                    raise ValidationError('Provide one expected level for each competency and job title.')
                targets[key] = target
        skills = {}
        for index, row in enumerate(data['behaviors']):
            name = row['competency']
            if name not in skills:
                expected_role, expected_level = targets.get(name, ('', None))
                skills[name] = Competency.objects.create(
                    framework=framework, code=f'c{len(skills)+1}', name=name, order=len(skills),
                    expected_role=expected_role, expected_level=expected_level)
            Behavior.objects.create(
                competency=skills[name], code=f'b{index+1}', order=index,
                self_text=row['self_text'], other_text=row['other_text'], reverse=row['reverse'],
                anchors=row.get('anchors', []))
    else:
        skill = Competency.objects.create(framework=framework, code='clarity', name='شفافیت')
        Behavior.objects.create(competency=skill, code='priorities', self_text=TEXT['fa'][0],
                                other_text=TEXT['fa'][1])
    cycle = EvaluationCycle.objects.create(
        tenant_id=member.tenant_id, space=space, name=data['name'], pattern=data['pattern'],
        framework=framework, created_by_id=owner, reviewer=people[data['reviewer']],
        status='open', starts_at=timezone.now(), **policy)
    person = people[data['subject']]
    subject = CycleSubject.objects.create(cycle=cycle, user=person, name=person.username, email=person.email)
    groups = [('self', 0, [person.username]), ('manager', 40 if full else 100, [data['manager']])]
    if full:
        groups.extend([('peer', 30, data['peers']), ('direct_report', 30, data['reports'])])
    for order, (kind, weight, raters) in enumerate(groups):
        group = CycleGroup.objects.create(cycle=cycle, kind=kind, name=kind, weight=weight,
                                          min_raters=policy['min_group_size'] if order >= 2 else 1, order=order)
        for username in raters:
            assign(cycle, subject, group, people[username])
    event(request, cycle, 'launch')
    return Response({'id': cycle.pk}, status=201)


def cycles(request):
    return EvaluationCycle.objects.filter(
        tenant_id=organization_member(request).tenant_id, space__in=allowed_spaces(request))


def rights(request, cycle, subject):
    manage = (cycle.created_by_id == str(request.user.pk) and
              operator_allowed(organization_member(request),
                               allowed_spaces(request).get(pk=cycle.space_id)))
    reviewer = cycle.reviewer_id == request.user.pk and subject.user_id != request.user.pk
    released = (subject.user_id == request.user.pk and cycle.status in ('released', 'follow_up', 'archived')
                and cycle.releases.filter(subject=subject, audience='subject',
                                          released_at__isnull=False, revoked_at__isnull=True).exists())
    return manage, reviewer, released


@api_view(['GET', 'POST'])
def index(request):
    if request.method == 'POST':
        try:
            return launch(request)
        except IntegrityError:
            return Response({'code': 'cycle_conflict'}, status=409)
    member = organization_member(request)
    minimum = workspace_policy(member.tenant_id)['min_group_size']
    spaces = [{'id': sp.pk, 'name': sp.name, 'min_group_size': minimum,
               'users': [row.user.username for row in directory(sp, request.user)]}
              for sp in allowed_spaces(request) if operator_allowed(member, sp)]
    visible = cycles(request)
    rows = []
    for cycle in visible.filter(Q(created_by_id=str(request.user.pk)) |
                                Q(reviewer=request.user) | Q(subjects__user=request.user)).distinct():
        subject = cycle.subjects.get()
        manage, reviewer, released = rights(request, cycle, subject)
        assignments = cycle.assignments.filter(round_number=cycle.revision)
        if manage or reviewer or subject.user_id == request.user.pk:
            rows.append(dict(id=cycle.pk, name=cycle.name, pattern=cycle.pattern, status=cycle.status,
                             subject=subject.name, min_group_size=cycle.min_group_size,
                             submitted=assignments.filter(status='submitted').count() if manage else 0,
                             total=assignments.count() if manage else 0, can_manage=manage,
                             can_approve=reviewer and cycle.status == 'computed',
                             can_report=released or (reviewer and cycle.status in ('computed', 'approved'))))
    tasks = []
    for task in CycleAssignment.objects.filter(cycle__in=visible, cycle__status='open',
            rater_user=request.user, status='invited').select_related('cycle', 'group', 'subject'):
        if task.round_number != task.cycle.revision:
            continue
        texts = TEXT.get(request.query_params.get('lang'), TEXT['fa'])
        own = task.group.kind == 'self'
        questions = []
        for behavior in Behavior.objects.filter(
                competency__framework_id=task.cycle.framework_id).order_by('order', 'id'):
            text = behavior.self_text if own else behavior.other_text
            if behavior.code == 'priorities':
                text = texts[0 if own else 1]
            questions.append({'code': behavior.code, 'text': text, 'anchors': behavior.anchors})
        tasks.append(dict(id=task.pk, subject=task.subject.name, role=task.group.kind,
                          cycle_name=task.cycle.name, questions=questions, min_group_size=task.cycle.min_group_size))
    feedback = list(development.pending(request.user, visible).values(
        'id', 'subject__cycle_id', 'subject__name', 'title', 'behavior_code', 'baseline', 'target',
        'feedback_requested_at', 'evidence'))
    for item in feedback:
        item['feedback_requested_at'] = item['feedback_requested_at'].isoformat()
    notices = list(visible.filter(
        assignments__rater_user=request.user,
        status__in=('paused', 'cancelled', 'follow_up', 'archived'),
    ).order_by('-updated_at').values('id', 'name', 'status').distinct()[:25])
    return Response({'spaces': spaces, 'cycles': rows, 'tasks': tasks, 'feedback': feedback, 'notices': notices},
                    headers={'Cache-Control': 'no-store'})


@api_view(['POST'])
@transaction.atomic
def submit(request, pk):
    task = get_object_or_404(CycleAssignment, pk=pk, rater_user=request.user, cycle__in=cycles(request))
    cycle = get_object_or_404(cycles(request).select_for_update(), pk=task.cycle_id)
    task.refresh_from_db()
    answers = request.data.get('answers') if isinstance(request.data, dict) else None
    if task.status == 'submitted' and task.response.answers == answers:
        return Response({'id': task.pk})
    if cycle.status != 'open' or task.round_number != cycle.revision or task.status != 'invited':
        return Response(status=409)
    codes = set(Behavior.objects.filter(competency__framework=cycle.framework).values_list('code', flat=True))
    if not codes or not isinstance(answers, dict) or set(answers) != codes:
        raise ValidationError('Invalid answer keys.')
    for value in answers.values():
        if value is not None and (type(value) is not int or not cycle.scale_min <= value <= cycle.scale_max):
            raise ValidationError('Invalid scale value.')
    EvaluationResponse.objects.create(assignment=task, subject=task.subject, group=task.group, answers=answers)
    task.status = 'submitted'
    task.submitted_at = timezone.now()
    task.save(update_fields=['status', 'submitted_at'])
    return Response({'id': task.pk}, status=201)


@api_view(['GET'])
def report(request, pk):
    cycle = get_object_or_404(cycles(request), pk=pk)
    subject = cycle.subjects.get()
    _, reviewer, released = rights(request, cycle, subject)
    if not (released or reviewer and cycle.status in ('computed', 'approved')):
        raise PermissionDenied()
    run = get_object_or_404(ScoreRun, cycle=cycle, version=cycle.revision)
    if request.query_params.get('format_report') == 'pdf':
        from ..services.evaluation_pdf import evaluation_pdf

        event(request, cycle, 'report_download', version=run.version)
        return evaluation_pdf(cycle, subject, run.results)
    event(request, cycle, 'view')
    actions = development.Goal(subject.actions.all(), many=True).data if released else []
    coaches = list(development.coaches(cycle, subject).values('user_id', 'user__username')) if released else []
    language = request.query_params.get('lang')
    if language in ('en', 'fr'):
        for item in run.results.get('competencies', []):
            if item['code'] == 'clarity':
                item['name'] = 'Clarity' if language == 'en' else 'Clarté'
    comparison = None
    if released and run.results.get('others_100') is not None:
        previous = ReportRelease.objects.filter(
            cycle__space_id=cycle.space_id, cycle__tenant_id=cycle.tenant_id,
            cycle__pattern=cycle.pattern, cycle__status__in=('released', 'follow_up', 'archived'),
            subject__user_id=request.user.pk, audience='subject',
            revoked_at=None, released_at__lt=run.computed_at,
        ).exclude(cycle=cycle).select_related('cycle').order_by('-released_at').first()
        if previous:
            earlier = ScoreRun.objects.filter(cycle=previous.cycle, version=previous.cycle.revision).first()
            if earlier and earlier.results.get('others_100') is not None:
                comparison = {'cycle': previous.cycle.name, 'others_100': earlier.results['others_100']}
    # Central disclosure service (C-8): the workspace report body passes
    # through the disclosure gate before it is returned; the scorer has
    # already hidden suppressed groups, this is the final verification.
    # Free text (reviewed feedback) is included only through disclose_text.
    from app.surveys.services.disclosure import (
        DisclosureContext, disclose_subject_report, disclose_text,
    )
    ctx = DisclosureContext(tenant_id=cycle.tenant_id, subject_id=subject.pk,
                            release_active=released)
    feedback = run.results.get('reviewed_feedback', '')
    disclosed_feedback = disclose_text(
        ctx, [{'text': feedback, 'reviewed': True}] if isinstance(feedback, str) and feedback else [])
    feedback = next((item['text'] for item in disclosed_feedback if 'text' in item), '')
    body = disclose_subject_report(
        ctx,
        {**run.results, 'can_plan': released, 'actions': actions, 'coaches': coaches,
         'comparison': comparison, 'reviewed_feedback': feedback,
         'subject_id': subject.pk},
    )
    return Response(body, headers={'Cache-Control': 'private, no-store'})


@api_view(['POST'])
@transaction.atomic
def transition(request, pk, operation):
    cycle = get_object_or_404(cycles(request).select_for_update(), pk=pk)
    subject = cycle.subjects.get()
    manage, reviewer, released = rights(request, cycle, subject)
    if not isinstance(request.data, dict):
        raise ValidationError('Invalid input.')
    if operation == 'feedback':
        goal = development.reply(request.user, cycles(request), subject, request.data)
        event(request, cycle, 'feedback', goal=goal.pk)
        return Response(status=204)
    if operation == 'plan':
        if not released:
            raise PermissionDenied()
        goal = development.update(cycle, subject, request.data)
        event(request, cycle, 'plan', goal=goal.pk, status=goal.status, coach=goal.coach_id)
        return Response(status=204)
    if operation == 'reviewed-feedback':
        if not reviewer:
            raise PermissionDenied()
        if cycle.status != 'computed':
            return Response(status=409)
        text = request.data.get('text')
        if not isinstance(text, str) or len(text) > 4000:
            raise ValidationError({'text': 'Enter up to 4000 characters.'})
        run = get_object_or_404(ScoreRun, cycle=cycle, version=cycle.revision)
        run.results = {**run.results, 'reviewed_feedback': text.strip()}
        run.save(update_fields=['results'])
        event(request, cycle, 'reviewed_feedback', version=run.version)
        return Response(status=204)
    if not (reviewer if operation == 'approve' else manage):
        raise PermissionDenied()
    allowed = {'compute': ['open'], 'approve': ['computed'], 'release': ['approved'],
               'pause': ['open'], 'resume': ['paused'], 'cancel': ['open', 'paused'],
               'follow_up': ['released'], 'archive': ['follow_up'],
               'revoke': ['released', 'follow_up', 'archived'],
               'reopen': ['computed', 'approved', 'released', 'revoked', 'follow_up', 'archived']}
    if cycle.status not in allowed.get(operation, []):
        return Response(status=409)
    now = timezone.now()
    detail = {}
    tasks = cycle.assignments.filter(round_number=cycle.revision)
    if operation in ('pause', 'resume', 'cancel'):
        reason = request.data.get('reason')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValidationError('Reason required.')
        detail['reason'] = reason.strip()
        cycle.status = {'pause': 'paused', 'resume': 'open', 'cancel': 'cancelled'}[operation]
        if operation == 'cancel':
            from .assignment_states import PENDING, transition as transition_assignment
            for task in tasks.select_for_update().filter(status__in=PENDING):
                transition_assignment(task, 'revoked', request.user)
    elif operation in ('follow_up', 'archive'):
        cycle.status = 'follow_up' if operation == 'follow_up' else 'archived'
    elif operation == 'compute':
        from ..services.evaluation_scoring import score_subject
        if tasks.exclude(status='submitted').exists():
            return Response(status=409)
        ScoreRun.objects.create(cycle=cycle, version=cycle.revision, results=score_subject(subject),
                                created_by_id=str(request.user.pk))
        cycle.status = 'computed'
    elif operation == 'approve':
        cycle.status = 'approved'
    elif operation == 'release':
        cycle.releases.update_or_create(subject=subject, audience='subject', defaults={
            'released_by_id': str(request.user.pk), 'released_at': now, 'revoked_at': None, 'revoke_reason': ''})
        cycle.status = 'released'
    else:
        reason = request.data.get('reason')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValidationError('Reason required.')
        detail['reason'] = reason.strip()
        cycle.releases.filter(revoked_at=None).update(revoked_at=now, revoke_reason=reason.strip())
        subject.actions.filter(feedback='', feedback_requested_at__isnull=False).update(
            coach=None, feedback_requested_at=None, updated_at=now)
        cycle.status = 'revoked'
        if operation == 'reopen':
            cycle.revision += 1
            cycle.status = 'open'
            for task in tasks.select_related('group', 'rater_user'):
                if not task.rater_user_id:
                    raise ValidationError('Missing rater.')
                assign(cycle, subject, task.group, task.rater_user)
    cycle.save(update_fields=['status', 'revision', 'updated_at'])
    event(request, cycle, operation, **detail)
    return Response({'status': cycle.status})

