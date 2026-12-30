from django.test import TestCase
from rest_framework.test import APIClient

from .models import Question, Section, Submission, Survey
from .services.display_order import shuffled, independent


class DisplayOrderTests(TestCase):
    seed = 'aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa'

    def test_browser_vectors(self):
        self.assertEqual(shuffled(range(1, 6), self.seed + ':section:12'), [2,3,4,1,5])
        self.assertEqual(shuffled(range(1, 6), self.seed + ':32'), [3,4,1,2,5])
        self.assertFalse(independent([Question(validation_rules={'routes': [{'target': 'end'}]})]))
        self.assertFalse(independent([Question(question_text='{{12}}')]))

    def test_order_is_derived_not_supplied(self):
        survey = Survey.objects.create(title='Order', tenant_id='a', status='active',
                                       settings={'randomize_questions': True, 'randomize_options': True})
        section = Section.objects.create(survey=survey, title='Page')
        ids = ['red', 'green', 'blue']
        qs = [Question.objects.create(section=section, question_type='single_choice',
              options=ids, option_ids=ids, question_text=str(i), order=i,
              validation_rules={'allow_other': True}) for i in range(5)]
        response = APIClient().post(f'/api/v1/survey/public/surveys/{survey.pk}/submit/',
            {'response_id': self.seed, 'answers': [], 'display_order': {'questions': [999]}}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        order = Submission.objects.get(survey=survey).metadata['display_order']
        self.assertEqual(order['questions'], shuffled([q.pk for q in qs], f'{self.seed}:section:{section.pk}'))
        for q in qs:
            self.assertEqual(order['options'][str(q.pk)], shuffled(ids, f'{self.seed}:{q.pk}'))
