"""Analytic checks on synthetic examples, not external specialist certification."""
from collections import Counter
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory, force_authenticate

from .apis.studies import evaluate_study
from .services.studies import crossing, evaluate, fit
from .test_authoring import AuthoringFixture


class StudyTests(SimpleTestCase):
    def test_latin_square(self):
        data = {'design': {'mode': 'sequential', 'concepts': list('ABC')}, 'subjects': list('123456')}
        result = evaluate('concept', data, 1)
        self.assertEqual(result, evaluate('concept', data, 1))
        for pos in range(3):
            self.assertEqual(Counter(a['order'][pos] for a in result['assignments']), Counter('ABCABC'))
        data['design']['mode'] = 'single'
        self.assertTrue(all(len(a['order']) == 1 for a in evaluate('concept', data, 1)['assignments']))

    def test_thresholds_and_demand(self):
        data = {'design': {'prices': [1, 2, 3]},
                'answers': [[False, False], [False, True], [True, False], [True, True], [True]]}
        result = evaluate('gabor', data, 1)
        self.assertEqual(result['pending'], [{'row': 4, 'next': 3}])
        self.assertEqual([p['revenue'] for p in result['curve']], [.75, 1., .75])
        data['design']['prices'] = [1, 1]
        with self.assertRaises(ValidationError):
            evaluate('gabor', data, 1)

    def test_interpolated_and_absent_crossings(self):
        result = evaluate('westendorp', {'prices': [[1, 2, 3, 4]]}, 1)
        self.assertEqual(result['intersections']['indifference'], 2.5)
        self.assertIsNone(crossing([{'price': 1, 'a': 1, 'b': 0}], 'a', 'b'))
        with self.assertRaises(ValidationError):
            evaluate('westendorp', {'prices': [[1, 3, 2, 4]]}, 1)

    def test_complete_blocks_and_scores(self):
        data = {'design': {'items': list('ABCD'), 'size': 3}}
        plan = evaluate('maxdiff', data, 1)
        data['answers'] = [{'block': i, 'best': min(b), 'worst': max(b)}
                           for i, b in enumerate(plan['blocks'])]
        data['version'] = plan['version']
        result = evaluate('maxdiff', data, 1)
        self.assertEqual([r['shown'] for r in result['items']], [3]*4)
        self.assertEqual([p[2] for p in result['pair_exposures']], [2]*6)
        self.assertEqual([r['score'] for r in result['items']], [1, 1/3, -1/3, -1])
        with self.assertRaises(ValidationError):
            evaluate('maxdiff', data, 2)
        data['answers'][0]['worst'] = data['answers'][0]['best']
        with self.assertRaises(ValidationError):
            evaluate('maxdiff', data, 1)

    def test_logit_reference_and_holdout(self):
        # One success: posterior mode solves b = 1 / (1 + exp(b)).
        self.assertAlmostEqual(fit([([1], 1)])[0][0], .40105814)
        banned = {'cost': 'low', 'brand': 'B'}
        data = {'design': {'attributes': {'cost': ['low', 'high'], 'brand': ['A', 'B']},
                           'exclude': [banned], 'tasks': 3, 'holdout': 1}}
        plan = evaluate('conjoint', data, 1)
        for task in plan['tasks']:
            self.assertNotIn(banned, task['profiles'])
        data.update(version=plan['version'], answers=[{'task': i, 'choice': c}
                                                     for i in range(3) for c in range(2)])
        result = evaluate('conjoint', data, 1)
        self.assertEqual(result['holdout_brier'], .25)
        data['answers'].pop()
        self.assertEqual(evaluate('conjoint', data, 1)['effects'], result['effects'])


class StudyAccessTests(AuthoringFixture, TestCase):
    def run_request(self):
        request = APIRequestFactory().post('/', {'prices': [[1, 2, 3, 4]]}, format='json')
        force_authenticate(request, self.user)
        return evaluate_study(request, self.survey.pk, 'westendorp').status_code

    @patch.dict('os.environ', STUDY_WESTENDORP_ENABLED='0')
    def test_flag(self):
        self.assertEqual(self.run_request(), 404)

    @patch.dict('os.environ', STUDY_WESTENDORP_ENABLED='1')
    def test_scope(self):
        self.assertEqual(self.run_request(), 200)
        self.survey.tenant_id = 'other'
        self.survey.save()
        self.assertEqual(self.run_request(), 404)
