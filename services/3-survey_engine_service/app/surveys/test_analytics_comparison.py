from django.test import TestCase

from app.surveys.models import Answer, DirectoryPerson, Participant, Question, Submission
from app.surveys.services.revisions import snapshot
from app.surveys.test_authoring import AuthoringFixture


class AnalyticsComparisonTests(AuthoringFixture, TestCase):
    def test_only_equivalent_questions_and_sufficient_distinct_people(self):
        question = Question.objects.create(section=self.section, question_text='Experience',
                                           question_type='rating')
        changed = Question.objects.create(section=self.section, question_text='Quality',
                                          question_type='rating')
        self.survey.revisions.create(number=1, published=True, snapshot=snapshot(self.survey))
        changed.question_text = 'Different meaning'
        changed.save(update_fields=['question_text'])
        self.survey.revisions.create(number=2, published=True, snapshot=snapshot(self.survey))
        for i in range(7):
            unit = 'Large' if i < 5 else 'Small'
            email = f'person{i}@example.org'
            DirectoryPerson.objects.create(tenant_id='a', external_id=email, profile={'email': email, 'unit': unit})
            participant = Participant.objects.create(survey=self.survey, email=email)
            for wave, value in [(1, 2), (2, 4)]:
                submission = Submission.objects.create(survey=self.survey, participant=participant, revision=wave)
                for item in (question, changed):
                    Answer.objects.create(submission=submission, question=item, answer_value=value)
                if unit == 'Small':
                    repeated = Submission.objects.create(survey=self.survey, participant=participant, revision=wave)
                    Answer.objects.create(submission=repeated, question=question, answer_value=value)
        response = self.client.get(self.url + 'analytics/comparison/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['waves'], [2, 1])
        self.assertEqual({item['unit'] for item in response.data['heatmap']}, {'Large'})
        cell = response.data['heatmap'][0]
        self.assertEqual(cell['count'], 5)
        self.assertEqual(cell['average'], 4.0)
        self.assertEqual(cell['median'], 4)
        self.assertEqual(cell['dispersion'], 0.0)
        # Wave comparison maps only the equivalent question; the reworded one is skipped.
        self.assertEqual(len(response.data['comparison']), 1)
        row = response.data['comparison'][0]
        self.assertEqual((row['question_id'], row['question']), (question.pk, 'Experience'))
        self.assertEqual((row['previous'], row['current'], row['delta']), (2, 4, 2))
        self.assertEqual(row['previous_stats'],
                         {'count': 7, 'average': 2, 'median': 2, 'dispersion': 0.0})
        self.assertEqual(row['current_stats'],
                         {'count': 7, 'average': 4, 'median': 4, 'dispersion': 0.0})
        self.survey.settings = {'anonymous': True}
        self.survey.save(update_fields=['settings'])
        self.assertEqual(self.client.get(self.url + 'analytics/comparison/').data['heatmap'], [])
