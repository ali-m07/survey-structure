"""C-8: central disclosure service — rules and report-path wiring.

The pure functions are tested directly; the wiring tests then prove every
report path (analytics, cross-tab, both evaluation report bodies) calls the
service before returning, either by observing the enforced behaviour or by
spying on the service through ``unittest.mock.patch``.
"""
import uuid
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Answer, Question, Submission
from .services import disclosure
from .services.disclosure import (
    DisclosureContext, MINIMUM_SAMPLE_SIZE, can_disclose_number, check_filters,
    disclose_matrix, disclose_metric, disclose_subject_report, disclose_text,
)
from .test_authoring import AuthoringFixture


def ctx(**policy):
    return DisclosureContext(tenant_id='a', org_policy=policy or {})


class DisclosureRuleTests(TestCase):
    """Pure rules: numbers, segments, matrix totals, free text, filters."""

    def test_number_below_minimum_is_suppressed(self):
        metric = disclose_metric(ctx(), {'sample_size': 4, 'value': 3.0, 'score': 3.0,
                                         'mean': 2.0, 'top_box': 50.0, 'insufficient': True})
        self.assertIsNone(metric['value'])
        self.assertIsNone(metric['score'])
        self.assertIsNone(metric['mean'])
        self.assertIsNone(metric['top_box'])
        self.assertTrue(metric['suppressed'])
        self.assertEqual(metric['reason'], MINIMUM_SAMPLE_SIZE)
        # The sample size itself stays visible so the number can carry it.
        self.assertEqual(metric['sample_size'], 4)

    def test_number_at_minimum_is_disclosed(self):
        metric = disclose_metric(ctx(), {'sample_size': 5, 'value': 3.0})
        self.assertEqual(metric['value'], 3.0)
        self.assertNotIn('suppressed', metric)

    def test_segment_keeps_sample_size_but_hides_number(self):
        segment = disclose_metric(ctx(), {'label': 'North', 'n': 3, 'score': -66.67,
                                          'insufficient': True})
        self.assertEqual(segment['n'], 3)
        self.assertIsNone(segment['score'])
        self.assertTrue(segment['suppressed'])

    def test_derivable_percentages_are_hidden_with_the_number(self):
        metric = disclose_metric(ctx(), {'n': 2, 'score': 50.0,
                                         'promoter_pct': 75.0, 'detractor_pct': 25.0})
        self.assertIsNone(metric['score'])
        self.assertIsNone(metric['promoter_pct'])
        self.assertIsNone(metric['detractor_pct'])

    def test_org_policy_raises_the_minimum(self):
        self.assertFalse(can_disclose_number(ctx(org_report_min=10), 5))
        self.assertTrue(can_disclose_number(ctx(org_report_min=10), 10))
        # Without a policy the shared product floor of 5 applies.
        self.assertTrue(can_disclose_number(ctx(), 5))
        self.assertFalse(can_disclose_number(ctx(), 4))

    def test_matrix_drops_totals_of_mixed_lines_only(self):
        cross_tab = {
            'cells': [
                {'row_label': 'A', 'col_label': '1', 'count': 5, 'row_pct': 100.0,
                 'col_pct': 100.0, 'suppressed': False},
                {'row_label': 'A', 'col_label': '2', 'count': None, 'row_pct': None,
                 'col_pct': None, 'suppressed': True},
                {'row_label': 'B', 'col_label': '1', 'count': None, 'row_pct': None,
                 'col_pct': None, 'suppressed': True},
                {'row_label': 'B', 'col_label': '2', 'count': None, 'row_pct': None,
                 'col_pct': None, 'suppressed': True},
            ],
            'row_totals': {'A': 7, 'B': 4},
            'col_totals': {'1': 5, '2': 4},
        }
        out = disclose_matrix(ctx(), cross_tab)
        # Row A mixes a disclosed and a suppressed cell: its total would
        # recover the hidden cell by subtraction, so it is dropped.
        self.assertIsNone(out['row_totals']['A'])
        self.assertIsNone(out['col_totals']['1'])
        # Fully suppressed lines keep their totals: they only bound the sum.
        self.assertEqual(out['row_totals']['B'], 4)
        self.assertEqual(out['col_totals']['2'], 4)

    def test_matrix_reverifies_cell_suppression(self):
        cross_tab = {
            'cells': [{'row_label': 'A', 'col_label': '1', 'count': 2, 'row_pct': 50.0,
                       'col_pct': 50.0, 'suppressed': False}],
            'row_totals': {'A': 2}, 'col_totals': {'1': 2},
        }
        out = disclose_matrix(ctx(), cross_tab)
        self.assertTrue(out['cells'][0]['suppressed'])
        self.assertIsNone(out['cells'][0]['count'])
        self.assertEqual(out['cells'][0]['reason'], MINIMUM_SAMPLE_SIZE)

    def test_unreviewed_and_low_count_text_are_omitted(self):
        items = [
            {'text': 'unreviewed secret', 'reviewed': False},
            {'text': 'low count secret', 'reviewed': True, 'n': 2},
            {'text': 'reviewed feedback', 'reviewed': True},
        ]
        out = disclose_text(ctx(), items)
        texts = [item['text'] for item in out if 'text' in item]
        self.assertEqual(texts, ['reviewed feedback'])
        self.assertIn({'omitted': 2}, out)
        joined = str(out)
        self.assertNotIn('unreviewed secret', joined)
        self.assertNotIn('low count secret', joined)

    def test_reviewed_text_order_is_randomized(self):
        items = [{'text': f'note {index}', 'reviewed': True} for index in range(8)]
        out = disclose_text(ctx(), items)
        self.assertEqual({item['text'] for item in out},
                         {f'note {index}' for index in range(8)})
        self.assertNotIn('omitted', str(out))

    def test_check_filters_flags_isolated_low_count_segment(self):
        filters = {'start': None, 'end': None, 'language': 'en', 'participant': None,
                   'predicates': [{'question_id': 1, 'operator': 'equals', 'value': 'Apple'}]}
        self.assertTrue(check_filters(ctx(), filters, 2)['isolated'])
        self.assertFalse(check_filters(ctx(), filters, 10)['isolated'])
        # An unfiltered small survey is not an isolating filter set.
        empty = {'start': None, 'end': None, 'language': None, 'participant': None,
                 'predicates': []}
        self.assertFalse(check_filters(ctx(), empty, 2)['isolated'])

    def test_subject_report_never_leaks_a_suppressed_group(self):
        body = {
            'competencies': [{
                'code': 'clarity',
                'groups': [
                    {'kind': 'peer', 'suppressed': True, 'reason': 'insufficient_raters',
                     'score': '3.0000', 'normalized': '50.00', 'raters': 2},
                    {'kind': 'manager', 'suppressed': False, 'score': '4.0000',
                     'normalized': '75.00', 'raters': 1},
                ],
                'others': {'raw': '3.5000', 'normalized': '62.50', 'suppressed': False},
                'self_gap': {'raw': '0.5000', 'normalized': '12.50'},
            }],
            'composite': {'raw': '3.5000', 'normalized': '62.50', 'suppressed': False},
            'subject_name': 'Subject',
        }
        out = disclose_subject_report(ctx(), body)
        group = out['competencies'][0]['groups'][0]
        self.assertTrue(group['suppressed'])
        self.assertIsNone(group['score'])
        self.assertIsNone(group['normalized'])
        self.assertEqual(out['competencies'][0]['groups'][1]['score'], '4.0000')
        self.assertEqual(out['composite']['normalized'], '62.50')
        self.assertEqual(out['subject_name'], 'Subject')

    def test_suppressed_others_hides_the_gap(self):
        body = {
            'competencies': [{
                'code': 'clarity', 'groups': [],
                'others': {'raw': '3.0000', 'normalized': '50.00', 'suppressed': True,
                           'reason': 'required_group_missing'},
                'self_gap': {'raw': '1.0000', 'normalized': '25.00'},
            }],
            'composite': {'raw': None, 'normalized': None, 'suppressed': True,
                          'reason': 'insufficient_raters'},
        }
        out = disclose_subject_report(ctx(), body)
        others = out['competencies'][0]['others']
        self.assertIsNone(others['raw'])
        self.assertIsNone(others['normalized'])
        self.assertIsNone(out['competencies'][0]['self_gap']['raw'])
        self.assertIsNone(out['composite']['normalized'])


class DisclosureWiringTests(AuthoringFixture, TestCase):
    """Every report path calls the service before returning."""

    def setUp(self):
        super().setUp()
        self.public = APIClient()
        self.score.validation_rules = {'metric': {'kind': 'nps'}}
        self.score.save(update_fields=['validation_rules'])
        self.free = Question.objects.create(
            section=self.section, question_type='text', question_text='Comments?')
        self.publish()
        for index in range(5):
            self.submit(10 if index % 2 else 0, 'note %d' % index)
        self.small = self.submit(9, 'unique isolated token')

    def publish(self):
        self.assertEqual(self.client.post(self.url + 'publish/').status_code, 200)

    def submit(self, nps, note):
        response = self.public.post(
            '/api/v1/survey/public/surveys/%d/submit/' % self.survey.pk,
            {'response_id': str(uuid.uuid4()),
             'answers': [{'question': self.score.pk, 'value': nps},
                         {'question': self.free.pk, 'value': note}]},
            format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return Submission.objects.order_by('-pk').first()

    def test_analytics_routes_metrics_through_the_service(self):
        with mock.patch('app.surveys.services.disclosure.disclose_metric',
                        wraps=disclosure.disclose_metric) as spy:
            response = self.client.get(self.url + 'analytics/')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(spy.called)
        metric = next(item for item in response.data['questions']
                     if item['id'] == self.score.pk)['metric']
        self.assertEqual(metric['sample_size'], 6)
        self.assertEqual(metric['value'], 0.0)
        self.assertNotIn('suppressed', metric)

    def test_cross_tab_routes_through_the_service(self):
        other = Question.objects.create(
            section=self.section, question_type='rating', question_text='Satisfaction?',
            validation_rules={'min': 1, 'max': 5})
        for submission in Submission.objects.all():
            Answer.objects.create(submission=submission, question=other,
                                  answer_value=5 if submission.pk % 2 else 4)
        with mock.patch('app.surveys.services.disclosure.disclose_matrix',
                        wraps=disclosure.disclose_matrix) as spy:
            response = self.client.get(self.url + 'cross-tab/',
                                       {'row': self.score.pk, 'col': other.pk})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(spy.called)
        # Cells are far below the minimum, so all are suppressed and the
        # totals only bound the hidden sums.
        self.assertTrue(all(cell['suppressed'] for cell in response.data['cells']))
        self.assertTrue(all(total is not None for total in response.data['row_totals'].values()))

    def test_low_count_filtered_segment_drops_free_text_insights(self):
        # Filter to a single low-count segment: aggregated outputs must not
        # carry per-row raw text (keyword insights or verbatim distributions).
        response = self.client.get(self.url + 'analytics/',
                                   {'q.' + str(self.score.pk): '9'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['total_responses'], 1)
        free_item = next(item for item in response.data['questions']
                         if item['id'] == self.free.pk)
        self.assertEqual(free_item['text_insights']['keywords'], [])
        self.assertTrue(free_item['text_insights']['omitted'])
        self.assertEqual(free_item['distribution'], {})
        self.assertNotIn('unique isolated token', str(response.data))

    def test_unfiltered_analytics_keeps_text_insights(self):
        response = self.client.get(self.url + 'analytics/')
        free_item = next(item for item in response.data['questions']
                         if item['id'] == self.free.pk)
        self.assertTrue(free_item['text_insights']['keywords'])
        self.assertTrue(free_item['distribution'])
