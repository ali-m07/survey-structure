"""D-2: individual evaluation report as a Persian A4 PDF.

The story builder is pure: the tests assert a suppressed group's number
never reaches the rendered lines. One HTTP test per vertical then checks
200/%PDF-magic/headers/audit, and unauthorized or revoked access is 403.
"""
from django.test import TestCase
from rest_framework.test import APIClient

from .models import AuditEvent, Membership, ScoreRun, Space, SpaceMembership
from .services.evaluation_pdf import NUMERALS
from .services.evaluation_report_pdf import (
    HIDDEN, build_story, sections_from_report_body, sections_from_subject_results,
)
from .test_authoring import AuthoringFixture

EVAL = '/api/v1/survey/evaluation/'
WORKSPACE = '/api/v1/survey/evaluations/'


def fa(text):
    """Translate ASCII digits the way the story builder does."""
    return str(text).translate(NUMERALS)


class StoryBuilderTests(TestCase):
    """Pure story builder: suppressed values never reach the rendered lines."""

    def setUp(self):
        from .models import CompetencyFramework, CycleSubject, EvaluationCycle
        self.framework = CompetencyFramework.objects.create(tenant_id='a', name='F')
        self.cycle = EvaluationCycle.objects.create(
            tenant_id='a', name='Annual 180', pattern='180', framework=self.framework)
        self.subject = CycleSubject.objects.create(
            cycle=self.cycle, name='Subject', email='s@example.org')

    def story_text(self, body):
        sections, meta = sections_from_report_body(body)
        story = build_story(self.cycle, self.subject, sections, meta)
        return '\n'.join(text for _, text in story)

    def test_suppressed_group_number_is_absent_from_the_story(self):
        body = {
            'competencies': [{
                'code': 'clarity',
                'self': {'raw': '4.0000'},
                'groups': [
                    {'kind': 'peer', 'suppressed': True, 'score': '2.7100',
                     'normalized': '42.75', 'raters': 2},
                    {'kind': 'manager', 'suppressed': False, 'score': '3.0000',
                     'normalized': '50.00', 'raters': 1},
                ],
                'others': {'raw': '3.0000', 'normalized': '50.00', 'suppressed': False},
                'self_gap': {'raw': '1.0000', 'normalized': '25.00'},
            }],
            'composite': {'raw': '3.0000', 'normalized': '50.00', 'suppressed': False},
            'meta': {'coverage_threshold': '0.60', 'min_group_size': 3},
            'version': 1,
        }
        text = self.story_text(body)
        # The suppressed peer score renders the hidden marker, never the number.
        self.assertIn(HIDDEN, text)
        self.assertNotIn(fa('2.71'), text)
        self.assertNotIn(fa('42.75'), text)
        # Disclosed values render with their sample size.
        self.assertIn(fa('3.0000'), text)
        self.assertIn(fa('1'), text)
        self.assertIn('خودارزیابی', text)
        self.assertIn(fa('4.0000'), text)
        # Method note and footer carry the version and the coverage floor.
        self.assertIn(fa('0.60'), text)
        self.assertIn('نسخهٔ گزارش', text)

    def test_suppressed_composite_and_others_render_hidden(self):
        body = {
            'competencies': [{
                'code': 'clarity', 'self': {'raw': '4.0000'},
                'groups': [{'kind': 'peer', 'suppressed': True, 'score': '2.7100'}],
                'others': {'raw': None, 'normalized': None, 'suppressed': True,
                           'reason': 'required_group_missing'},
                'self_gap': {'raw': None, 'normalized': None},
            }],
            'composite': {'raw': None, 'normalized': None, 'suppressed': True},
            'meta': {},
        }
        text = self.story_text(body)
        self.assertIn(HIDDEN, text)
        self.assertNotIn(fa('2.71'), text)
        self.assertIn('میانگین کل', text)

    def test_workspace_results_shape_is_supported(self):
        results = {
            'competencies': [{
                'name': 'شفافیت', 'self': 4, 'others': 3, 'gap': 1,
                'groups': {'peer': None, 'manager': 3},
            }],
            'others_100': 50,
        }
        sections, meta = sections_from_subject_results(results)
        story = build_story(self.cycle, self.subject, sections, meta)
        text = '\n'.join(line for _, line in story)
        self.assertIn('شفافیت', text)
        self.assertIn('خودارزیابی', text)
        self.assertIn(fa('4'), text)
        self.assertIn(HIDDEN, text)  # the suppressed peer group
        self.assertIn(fa('3'), text)

    def test_goals_capped_at_three(self):
        sections, meta = sections_from_report_body({'competencies': [], 'meta': {}})
        goals = [{'title': f'goal {index}', 'target': 'x'} for index in range(5)]
        story = build_story(self.cycle, self.subject, sections, meta, goals)
        goal_lines = [text for style, text in story if style == 'goal']
        self.assertEqual(len(goal_lines), 3)

    def test_rendered_pdf_bytes_are_valid(self):
        from .services.evaluation_report_pdf import render_story
        sections, meta = sections_from_report_body({
            'competencies': [], 'meta': {'coverage_threshold': '0.60'}})
        story = build_story(self.cycle, self.subject, sections, meta)
        pdf = render_story(story)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertIn(b'Vazirmatn', pdf)


class TokenCyclePdfTests(TestCase):
    """HTTP contract of ``/evaluation/reports/<id>/pdf/`` on token cycles."""

    def setUp(self):
        from .models import Competency, CompetencyFramework, CycleGroup, CycleSubject, EvaluationCycle
        from django.contrib.auth.models import User
        self.admin = User.objects.create_user('admin2')
        Membership.objects.create(user=self.admin, tenant_id='a', role='admin')
        self.subject_user = User.objects.create_user('subject9')
        Membership.objects.create(user=self.subject_user, tenant_id='a', role='viewer')
        self.outsider = User.objects.create_user('outside9')
        Membership.objects.create(user=self.outsider, tenant_id='b', role='admin')
        self.client_api = APIClient()
        self.client_api.force_authenticate(self.admin)
        self.subject_client = APIClient()
        self.subject_client.force_authenticate(self.subject_user)
        self.outsider_client = APIClient()
        self.outsider_client.force_authenticate(self.outsider)

        framework = CompetencyFramework.objects.create(tenant_id='a', name='F2')
        competency = Competency.objects.create(framework=framework, code='clarity', name='Clarity')
        from .models import Behavior
        Behavior.objects.create(competency=competency, code='b1',
                                self_text='I explain.', other_text='Explains.')
        self.cycle = EvaluationCycle.objects.create(
            tenant_id='a', name='C2', pattern='180', framework=framework,
            status='released', reviewer=self.admin, created_by_id=str(self.admin.pk))
        self.subject = CycleSubject.objects.create(
            cycle=self.cycle, user=self.subject_user, name='Subject', email='s@example.org')
        self.group = CycleGroup.objects.create(
            cycle=self.cycle, kind='manager', name='Manager', weight=100, min_raters=1)
        self.run = ScoreRun.objects.create(
            cycle=self.cycle, version=1, results={
                'subjects': {str(self.subject.pk): {
                    'competencies': [{
                        'competency_id': competency.pk, 'code': 'clarity',
                        'self': {'raw': '4.0000', 'normalized': '75.00'},
                        'groups': [
                            {'group_id': self.group.pk, 'kind': 'manager', 'raters': 1,
                             'suppressed': False, 'score': '3.0000', 'normalized': '50.00'},
                        ],
                        'others': {'raw': '3.0000', 'normalized': '50.00', 'suppressed': False},
                        'self_gap': {'raw': '1.0000', 'normalized': '25.00'},
                    }],
                    'composite': {'raw': '3.0000', 'normalized': '50.00', 'suppressed': False},
                }},
                'meta': {'coverage_threshold': '0.60', 'min_group_size': 3},
            })
        self.pdf_url = EVAL + f'reports/{self.subject.pk}/pdf/'

    def release(self, audience='subject'):
        from .models import ReportRelease
        return ReportRelease.objects.create(
            cycle=self.cycle, subject=self.subject, audience=audience,
            released_by_id=str(self.admin.pk), released_at=__import__('django.utils.timezone', fromlist=['timezone']).now(),
        )

    def test_unreleased_subject_gets_403(self):
        self.assertEqual(self.subject_client.get(self.pdf_url).status_code, 403)

    def test_released_subject_gets_pdf_and_audit(self):
        self.release()
        response = self.subject_client.get(self.pdf_url)
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertGreater(len(response.content), 1000)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertIn(f'attachment; filename="evaluation-report-{self.subject.pk}.pdf"',
                      response['Content-Disposition'])
        self.assertTrue(AuditEvent.objects.filter(
            action='download.report_pdf', object_id=str(self.subject.pk)).exists())

    def test_revoked_release_gets_403(self):
        from django.utils import timezone
        release = self.release()
        release.revoked_at = timezone.now()
        release.save(update_fields=['revoked_at'])
        self.assertEqual(self.subject_client.get(self.pdf_url).status_code, 403)

    def test_reviewer_preview_is_allowed(self):
        response = self.client_api.get(self.pdf_url + '?preview=1')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_outsider_gets_404(self):
        self.release()
        self.assertEqual(self.outsider_client.get(self.pdf_url).status_code, 404)


class WorkspaceCyclePdfTests(TestCase):
    """The same endpoint also serves workspace (space-bound) cycles."""

    def setUp(self):
        from django.contrib.auth.models import User
        from .models import (
            Behavior, Competency, CompetencyFramework, CycleAssignment, CycleGroup,
            CycleSubject, EvaluationCycle, ReportRelease,
        )
        from django.utils import timezone
        self.lead = User.objects.create_user('lead9')
        Membership.objects.create(user=self.lead, tenant_id='one', role='admin')
        self.employee = User.objects.create_user('employee9')
        Membership.objects.create(user=self.employee, tenant_id='one', role='viewer')
        self.reviewer = User.objects.create_user('reviewer9')
        Membership.objects.create(user=self.reviewer, tenant_id='one', role='viewer')
        self.space = Space.objects.create(name='Growth', tenant_id='one')
        for person, role in ((self.lead, 'admin'), (self.employee, 'viewer'),
                             (self.reviewer, 'viewer')):
            SpaceMembership.objects.create(
                space=self.space,
                membership=Membership.objects.get(user=person, tenant_id='one'),
                role=role)
        self.lead_client = APIClient()
        self.lead_client.force_authenticate(self.lead)
        self.employee_client = APIClient()
        self.employee_client.force_authenticate(self.employee)

        framework = CompetencyFramework.objects.create(tenant_id='one', name='W')
        competency = Competency.objects.create(framework=framework, code='clarity', name='Clarity')
        Behavior.objects.create(competency=competency, code='priorities',
                                 self_text='I explain.', other_text='Explains.')
        self.cycle = EvaluationCycle.objects.create(
            tenant_id='one', space=self.space, name='Workspace 180', pattern='180',
            framework=framework, status='released', reviewer=self.reviewer,
            created_by_id=str(self.lead.pk), starts_at=timezone.now())
        self.subject = CycleSubject.objects.create(
            cycle=self.cycle, user=self.employee, name='employee9', email='e@example.org')
        self_group = CycleGroup.objects.create(cycle=self.cycle, kind='self', name='Self',
                                                weight=0, min_raters=1, order=0)
        manager_group = CycleGroup.objects.create(cycle=self.cycle, kind='manager', name='Manager',
                                                  weight=100, min_raters=1, order=1)
        for group, rater in ((self_group, self.employee), (manager_group, self.lead)):
            CycleAssignment.objects.create(
                cycle=self.cycle, subject=self.subject, group=group, rater_user=rater,
                rater_name=rater.username, token='t%d' % rater.pk, round_number=1,
                status='submitted', submitted_at=timezone.now())
        ScoreRun.objects.create(
            cycle=self.cycle, version=1, results={
                'self': 4, 'others': 3, 'gap': 1, 'self_100': 75.0, 'others_100': 50.0,
                'gap_100': 25.0,
                'competencies': [{'name': 'Clarity', 'code': 'clarity', 'self': 4,
                                  'others': 3, 'gap': 1,
                                  'groups': {'self': 4, 'manager': 3}}],
                'scale_min': 1, 'scale_max': 5,
            })
        ReportRelease.objects.create(
            cycle=self.cycle, subject=self.subject, audience='subject',
            released_by_id=str(self.lead.pk), released_at=timezone.now())
        self.pdf_url = EVAL + f'reports/{self.subject.pk}/pdf/'

    def test_released_workspace_subject_gets_pdf(self):
        response = self.employee_client.get(self.pdf_url)
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertTrue(AuditEvent.objects.filter(
            action='download.report_pdf', object_id=str(self.subject.pk)).exists())

    def test_unreleased_workspace_subject_gets_403(self):
        from .models import ReportRelease
        ReportRelease.objects.filter(subject=self.subject).update(revoked_at=__import__('django.utils.timezone', fromlist=['timezone']).now())
        self.assertEqual(self.employee_client.get(self.pdf_url).status_code, 403)
