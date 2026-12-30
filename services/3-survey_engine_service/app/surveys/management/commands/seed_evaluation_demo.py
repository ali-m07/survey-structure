"""Idempotent local demo seed for the 180/360 evaluation vertical.

Creates (or reuses) the ``demo-eval`` organization with a space, demo users
(manager, subject, 3 peers, 3 direct reports, cycle manager, reviewer), a
competency framework with a reverse item, a 180 cycle (self + manager) and a
360 cycle (self + manager + peers + direct reports, weights 40/30/30 excluding
self), subjects and assignments.

Run twice safely: existing rows are reused and no duplicates are created.
Tokens are only printed with ``--show-tokens`` (local demo); CI logs get counts.
"""
import os
import secrets

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from app.surveys.models import (
    Behavior, Competency, CompetencyFramework, CycleAssignment, CycleGroup,
    CycleSubject, EvaluationCycle, Membership, Space, SpaceMembership,
)


class Command(BaseCommand):
    help = 'Seed an idempotent demo organization with 180 and 360 evaluation cycles.'

    def add_arguments(self, parser):
        parser.add_argument('--show-tokens', action='store_true',
                            help='Print task token URLs (local demo only).')

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG and os.environ.get('EVALUATION_DEMO') != '1':
            raise CommandError('Run in DEBUG or set EVALUATION_DEMO=1 for a demo seed.')
        tenant = 'demo-eval'
        space, _ = Space.objects.get_or_create(tenant_id=tenant, name='Evaluation demo')
        Space.objects.get_or_create(tenant_id=tenant, name='Evaluation operations')
        people = {
            'lead': ('demo_lead', 'admin'),
            'manager': ('demo_manager', 'admin'),
            'employee': ('demo_employee', 'viewer'),
            'subject': ('demo_subject', 'viewer'),
            'peer1': ('demo_peer1', 'viewer'),
            'peer2': ('demo_peer2', 'viewer'),
            'peer3': ('demo_peer3', 'viewer'),
            'report1': ('demo_report1', 'viewer'),
            'report2': ('demo_report2', 'viewer'),
            'report3': ('demo_report3', 'viewer'),
            'cycle_manager': ('demo_cycle_manager', 'editor'),
            'reviewer': ('demo_reviewer', 'editor'),
        }
        users = {}
        password = os.environ.get('EVALUATION_DEMO_PASSWORD')
        for key, (username, role) in people.items():
            user, created = User.objects.get_or_create(
                username=username, defaults={'email': f'{username}@example.org'}
            )
            if not created and not user.survey_memberships.filter(tenant_id=tenant).exists():
                raise CommandError('Demo username already belongs to a different account.')
            if password and created:
                user.set_password(password)
                user.save(update_fields=['password'])
            users[key] = user
            member, _ = Membership.objects.get_or_create(
                user=user, tenant_id=tenant, defaults={'role': role}
            )
            SpaceMembership.objects.get_or_create(
                space=space, membership=member, defaults={'role': role}
            )

        framework, _ = CompetencyFramework.objects.get_or_create(
            tenant_id=tenant, name='Demo leadership framework', version=1,
            defaults={'description': 'Local demo only; not psychometrically validated.',
                      'created_by_id': str(users['manager'].pk)},
        )
        competencies = {
            'transparency': ('Transparency', '1.00'),
            'collaboration': ('Collaboration', '1.00'),
            'execution': ('Execution', '1.00'),
        }
        behavior_specs = {
            'transparency': [
                ('explains_priorities', 'اولویت‌ها را برای تیم توضیح می‌دهم.', 'اولویت‌ها را برای تیم توضیح می‌دهد.', False),
                ('shares_context', 'زمینه تصمیم‌ها را به اشتراک می‌گذارم.', 'زمینه تصمیم‌ها را به اشتراک می‌گذارد.', False),
                ('hides_problems', 'مشکلات را پنهان می‌کنم تا تیم نگران نشود.', 'مشکلات را پنهان می‌کند تا تیم نگران نشود.', True),
            ],
            'collaboration': [
                ('asks_input', 'نظر همکاران را پیش از تصمیم می‌پرسم.', 'نظر همکاران را پیش از تصمیم می‌پرسد.', False),
                ('shares_credit', 'اعتبار موفقیت را با تیم تقسیم می‌کنم.', 'اعتبار موفقیت را با تیم تقسیم می‌کند.', False),
            ],
            'execution': [
                ('meets_deadlines', 'تعهدها را سر وقت تحویل می‌دهم.', 'تعهدها را سر وقت تحویل می‌دهد.', False),
                ('follows_up', 'کارهای باز را پیگیری می‌کنم.', 'کارهای باز را پیگیری می‌کند.', False),
            ],
        }
        for order, (code, (name, weight)) in enumerate(competencies.items()):
            competency, _ = Competency.objects.get_or_create(
                framework=framework, code=code,
                defaults={'name': name, 'weight': weight, 'order': order},
            )
            for b_order, (b_code, self_text, other_text, reverse) in enumerate(behavior_specs[code]):
                Behavior.objects.get_or_create(
                    competency=competency, code=b_code,
                    defaults={'self_text': self_text, 'other_text': other_text,
                              'reverse': reverse, 'order': b_order},
                )

        cycle_180, _ = EvaluationCycle.objects.get_or_create(
            tenant_id=tenant, name='Demo 180', defaults={
                'pattern': '180', 'framework': framework, 'status': 'draft',
                'identity_mode': 'confidential', 'created_by_id': str(users['manager'].pk),
            },
        )
        subject, _ = CycleSubject.objects.get_or_create(
            cycle=cycle_180, email=users['subject'].email,
            defaults={'name': users['subject'].username, 'user': users['subject'],
                      'position': 'Demo role'},
        )
        self_group, _ = CycleGroup.objects.get_or_create(
            cycle=cycle_180, kind='self', name='Self',
            defaults={'weight': '0.00', 'min_raters': 1, 'required': False, 'order': 0},
        )
        manager_group, _ = CycleGroup.objects.get_or_create(
            cycle=cycle_180, kind='manager', name='Manager',
            defaults={'weight': '100.00', 'min_raters': 1, 'required': True, 'order': 1},
        )
        CycleAssignment.objects.get_or_create(
            cycle=cycle_180, subject=subject, group=self_group,
            rater_email=subject.email,
            defaults={'rater_user': users['subject'], 'token': secrets.token_urlsafe(32)},
        )
        CycleAssignment.objects.get_or_create(
            cycle=cycle_180, subject=subject, group=manager_group,
            rater_email=users['manager'].email,
            defaults={'rater_user': users['manager'], 'rater_name': users['manager'].username,
                      'token': secrets.token_urlsafe(32)},
        )

        cycle_360, _ = EvaluationCycle.objects.get_or_create(
            tenant_id=tenant, name='Demo 360', defaults={
                'pattern': '360', 'framework': framework, 'status': 'draft',
                'identity_mode': 'confidential', 'created_by_id': str(users['cycle_manager'].pk),
            },
        )
        subject_360, _ = CycleSubject.objects.get_or_create(
            cycle=cycle_360, email=users['subject'].email,
            defaults={'name': users['subject'].username, 'user': users['subject'],
                      'position': 'Demo role'},
        )
        groups_360 = [
            ('self', 'Self', '0.00', 1, False, 0, [(users['subject'], subject_360.email)]),
            ('manager', 'Manager', '40.00', 1, True, 1, [(users['manager'], users['manager'].email)]),
            ('peer', 'Peers', '30.00', 3, True, 2,
             [(users[f'peer{i}'], users[f'peer{i}'].email) for i in (1, 2, 3)]),
            ('direct_report', 'Direct reports', '30.00', 3, True, 3,
             [(users[f'report{i}'], users[f'report{i}'].email) for i in (1, 2, 3)]),
        ]
        for kind, name, weight, min_raters, required, order, raters in groups_360:
            group, _ = CycleGroup.objects.get_or_create(
                cycle=cycle_360, kind=kind, name=name,
                defaults={'weight': weight, 'min_raters': min_raters,
                          'required': required, 'order': order},
            )
            for rater, email in raters:
                CycleAssignment.objects.get_or_create(
                    cycle=cycle_360, subject=subject_360, group=group, rater_email=email,
                    defaults={'rater_user': rater, 'rater_name': rater.username,
                              'token': secrets.token_urlsafe(32)},
                )

        counts = {
            'users': User.objects.filter(username__in=[u for u, _ in people.values()]).count(),
            'frameworks': CompetencyFramework.objects.filter(tenant_id=tenant).count(),
            'competencies': Competency.objects.filter(framework=framework).count(),
            'behaviors': Behavior.objects.filter(competency__framework=framework).count(),
            'cycles': EvaluationCycle.objects.filter(tenant_id=tenant).count(),
            'subjects': CycleSubject.objects.filter(cycle__tenant_id=tenant).count(),
            'assignments': CycleAssignment.objects.filter(cycle__tenant_id=tenant, cycle__space__isnull=True).count(),
        }
        self.stdout.write(self.style.SUCCESS(
            'Demo evaluation seed ready: ' + ', '.join(f'{k}={v}' for k, v in counts.items())
        ))
        if options.get('show_tokens'):
            for assignment in CycleAssignment.objects.filter(cycle__tenant_id=tenant, cycle__space__isnull=True).select_related('cycle', 'subject', 'group'):
                self.stdout.write(
                    f"{assignment.cycle.name} | {assignment.subject.name} | {assignment.group.kind} | "
                    f"/api/v1/survey/evaluation/tasks/{assignment.token}/"
                )
