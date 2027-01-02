import uuid
from datetime import timedelta
from django.test import TestCase, override_settings
from django.utils import timezone
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from app.surveys.models import Survey, Section, Question, Membership, Submission
from app.surveys.services.validation import validate_structure
from rest_framework.exceptions import ValidationError

class SurveySecurityTests(TestCase):
    def setUp(self):
        self.client=APIClient()
        self.user=User.objects.create_user('owner',password='safe-password-123')
        Membership.objects.create(user=self.user,tenant_id='a',role='admin')
        self.survey=Survey.objects.create(title='Test',tenant_id='a')
        self.section=Section.objects.create(survey=self.survey,title='First')
        self.q=Question.objects.create(section=self.section,question_text='Email',question_type='email',is_required=True)
        self.base='/api/v1/survey/'
    def auth(self): self.client.force_authenticate(self.user)
    def publish(self): self.survey.status='active';self.survey.save()
    def submit(self,answers,response_id=None):
        return self.client.post(self.base+f'public/surveys/{self.survey.id}/submit/',{'response_id':response_id or str(uuid.uuid4()),'answers':answers},format='json')
    def test_tenant_isolation_and_foreign_fk(self):
        other=Survey.objects.create(title='Other',tenant_id='b')
        section=Section.objects.create(survey=other,title='Foreign')
        self.auth()
        self.assertEqual(self.client.get(self.base+f'surveys/{other.id}/').status_code,404)
        self.assertEqual(self.client.post(self.base+'questions/',{'section':section.id,'question_text':'Bad','question_type':'text'},format='json').status_code,400)
    def test_published_source_cannot_be_moved(self):
        self.publish();self.auth()
        draft=Survey.objects.create(title='Draft',tenant_id='a')
        target=Section.objects.create(survey=draft,title='New')
        self.assertEqual(self.client.patch(self.base+f'questions/{self.q.id}/',{'section':target.id},format='json').status_code,400)
        self.assertEqual(self.client.patch(self.base+f'sections/{self.section.id}/',{'survey':draft.id},format='json').status_code,400)
    def test_atomic_validation_and_retry(self):
        self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':'invalid'}]).status_code,400)
        self.assertEqual(Submission.objects.count(),0)
        rid=str(uuid.uuid4())
        data=[{'question':self.q.id,'value':'a@example.com'}]
        first=self.submit(data,rid);second=self.submit(data,rid)
        self.assertEqual(first.status_code,201);self.assertEqual(second.status_code,200)
        self.assertEqual(first.data['id'],second.data['id']);self.assertEqual(Submission.objects.count(),1)
    def test_unavailable_surveys(self):
        self.assertEqual(self.submit([]).status_code,400)
        self.publish();self.survey.ends_at=timezone.now()-timedelta(days=1);self.survey.save()
        self.assertEqual(self.submit([]).status_code,400)
        self.survey.ends_at=None;self.survey.status='closed';self.survey.save()
        self.assertEqual(self.submit([]).status_code,400)
    def test_hidden_required_and_foreign_answers(self):
        self.q.question_type='boolean';self.q.save()
        hidden=Question.objects.create(section=self.section,order=1,question_type='text',question_text='Hidden',is_required=True,validation_rules={'display_if':{'question':self.q.id,'operator':'equals','value':True}})
        self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':False}]).status_code,201)
        self.assertEqual(self.submit([{'question':self.q.id,'value':False},{'question':hidden.id,'value':'forged'}]).status_code,400)
    def test_invalid_logic_fails_publication(self):
        self.q.validation_rules={'display_if':{'question':self.q.id,'operator':'equals','value':'x'}};self.q.save()
        with self.assertRaises(ValidationError): validate_structure(self.survey)
        self.q.validation_rules={'jump_to':{'x':[1]}};self.q.save()
        with self.assertRaises(ValidationError): validate_structure(self.survey)
    def test_invalid_ranking_and_matrix(self):
        self.q.question_type='ranking';self.q.options=['A','B'];self.q.save();self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':['A','A']}]).status_code,400)
        self.assertEqual(self.submit([{'question':self.q.id,'value':['B','A']}]).status_code,201)
        self.q.question_type='matrix';self.q.validation_rules={'rows':['R'],'columns':['C']};self.q.save()
        self.assertEqual(self.submit([{'question':self.q.id,'value':{'R':'wrong'}}]).status_code,400)

    def test_choice_other_and_exclusive_none(self):
        from app.surveys.services.choices import NONE_VALUE, OTHER_PREFIX
        self.q.question_type='multiple_choice'
        self.q.options=['A','B']
        self.q.validation_rules={'allow_other':True,'allow_none':True,'min_choices':1}
        self.q.save()
        self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':[OTHER_PREFIX]}]).status_code,400)
        self.assertEqual(self.submit([{'question':self.q.id,'value':['A',OTHER_PREFIX+'Something else']}]).status_code,201)
        self.assertEqual(self.submit([{'question':self.q.id,'value':[NONE_VALUE,'A']}]).status_code,400)
        none=self.submit([{'question':self.q.id,'value':[NONE_VALUE]}])
        self.assertEqual(none.status_code,201)
        self.auth()
        report=self.client.get(self.base+f'surveys/{self.survey.id}/export/',{'format':'csv'})
        self.assertIn(b'Other: Something else',report.content)
        self.assertIn(b'None of the above',report.content)

    def test_single_choice_other_and_option_ids(self):
        from app.surveys.services.choices import OTHER_PREFIX
        self.q.question_type='single_choice'
        self.q.options=['A','B']
        self.q.validation_rules={'allow_other':True}
        self.q.save()
        self.auth()
        url=self.base+f'questions/{self.q.id}/'
        current=self.client.patch(url,{'options':['A','B']},format='json')
        self.assertEqual(current.status_code,200)
        ids_by_option=dict(zip(current.data['options'],current.data['option_ids']))
        translated=self.client.patch(url,{'option_translations':{ids_by_option['A']:{'fa':'گزینه الف'}}},format='json')
        self.assertEqual(translated.status_code,200)
        reordered=self.client.patch(url,{'options':['B','A']},format='json')
        self.assertEqual(reordered.status_code,200)
        self.assertEqual(dict(zip(reordered.data['options'],reordered.data['option_ids'])),ids_by_option)
        self.assertEqual(reordered.data['option_translations'][ids_by_option['A']]['fa'],'گزینه الف')
        analysis=self.client.get(self.base+f'surveys/{self.survey.id}/analytics/')
        self.assertEqual(analysis.data['questions'][0]['options'],[
            {'id':ids_by_option['B'],'label':'B'},
            {'id':ids_by_option['A'],'label':'A'},
        ])
        self.q.refresh_from_db()
        self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':OTHER_PREFIX+'Custom'}]).status_code,201)
    def test_extra_choices_for_single_choice_and_scale(self):
        from app.surveys.services.choices import NONE_VALUE, OTHER_PREFIX
        self.auth()
        for kind in ("single_choice", "scale"):
            rules = {"allow_other": True, "allow_none": True, "other_prompt": "توضیح دهید"}
            response = self.client.post(self.base + "questions/", {
                "section": self.section.id, "question_text": "Choice", "question_type": kind,
                "options": ["A", "B"], "validation_rules": rules,
            }, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data["validation_rules"], rules)
            url = self.base + "questions/%s/" % response.data["id"]
            for invalid in (False, [], "a" * 161):
                response = self.client.patch(url, {"validation_rules": {"other_prompt": invalid}}, format="json")
                self.assertEqual(response.status_code, 400)
        self.q.question_type = "scale"
        self.q.options = ["A", "B"]
        self.q.validation_rules = rules
        self.q.save()
        self.publish()
        for value in (NONE_VALUE, OTHER_PREFIX + "توضیح"):
            self.assertEqual(self.submit([{"question": self.q.id, "value": value}]).status_code, 201)
        for value in (OTHER_PREFIX + " ", [NONE_VALUE, "A"]):
            self.assertEqual(self.submit([{"question": self.q.id, "value": value}]).status_code, 400)

    def test_choice_layout_roundtrip_and_validation(self):
        self.auth()
        for kind in ("single_choice", "multiple_choice", "scale"):
            response = self.client.post(self.base + "questions/", {
                "section": self.section.id, "question_text": "Layout", "question_type": kind,
                "options": ["A", "B"], "validation_rules": {"option_columns": 2},
            }, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            url = self.base + "questions/%s/" % response.data["id"]
            self.assertEqual(self.client.get(url).data["validation_rules"]["option_columns"], 2)
            for invalid in (0, 3, True, "2", None):
                result = self.client.patch(url, {"validation_rules": {"option_columns": invalid}}, format="json")
                self.assertEqual(result.status_code, 400)
            result = self.client.patch(url, {"validation_rules": {"option_columns": 1}}, format="json")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["validation_rules"]["option_columns"], 1)
        result = self.client.patch(self.base + f"questions/{self.q.id}/", {
            "validation_rules": {"option_columns": 2},
        }, format="json")
        self.assertEqual(result.status_code, 400)

    def test_malformed_settings(self):
        self.auth()
        self.assertEqual(self.client.patch(self.base+f'surveys/{self.survey.id}/',{'settings':[]},format='json').status_code,400)

    def test_exports_and_invalid_filter(self):
        self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':'a@example.com'}]).status_code,201)
        self.auth()
        url=self.base+f'surveys/{self.survey.id}/export/'
        for kind,signature in [('csv',bytes([239,187,191])),('xlsx',b'PK'),('pdf',b'%PDF')]:
            response=self.client.get(url,{'format':kind})
            self.assertEqual(response.status_code,200)
            self.assertTrue(response.content.startswith(signature))
        self.assertEqual(self.client.get(url,{'start':'bad'}).status_code,400)
    def test_template_copy_logic_remap(self):
        self.q.question_type='boolean';self.q.save()
        dependent=Question.objects.create(section=self.section,question_text='Dependent',question_type='text',order=1,validation_rules={'display_if':{'question':self.q.id,'operator':'equals','value':True}})
        self.auth()
        template=self.client.post(self.base+'templates/',{'survey':self.survey.id,'name':'Saved'},format='json')
        self.assertEqual(template.status_code,201)
        copied=self.client.post(self.base+f"templates/{template.data['id']}/use/",{},format='json')
        self.assertEqual(copied.status_code,201)
        qs=copied.data['sections'][0]['questions']
        self.assertEqual(qs[1]['validation_rules']['display_if']['question'],qs[0]['id'])
    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', SURVEY_WEB_URL='https://survey.example.org')
    def test_invitation_test_transport_is_explicit(self):
        self.publish();self.auth()
        response=self.client.post(self.base+'participants/',{'survey':self.survey.id,'email':'a@example.com'},format='json')
        self.assertEqual(response.status_code,201)
        sent=self.client.post(self.base+f"participants/{response.data['id']}/send_invitation/")
        self.assertEqual(sent.status_code,200)
        self.assertEqual(sent.data['status'],'test_transport')

    def test_last_admin_is_preserved(self):
        from django.utils import timezone
        from .models import AdminMFA
        AdminMFA.objects.create(user=self.user, confirmed_at=timezone.now())
        self.auth()
        member=Membership.objects.get(user=self.user,tenant_id='a')
        self.assertEqual(self.client.delete(self.base+f'members/{member.id}/').status_code,400)
        self.assertEqual(self.client.post(self.base+'members/',{'username':'owner','role':'viewer'},format='json').status_code,400)
    def test_webhook_queue_and_mock_delivery(self):
        from unittest.mock import patch,Mock
        from app.surveys.models import Webhook,WebhookDelivery
        from app.surveys.services.webhooks import deliver
        self.publish()
        hook=Webhook.objects.create(survey=self.survey,url='https://hooks.example.com/receiver',secret='test-secret')
        response=self.submit([{'question':self.q.id,'value':'a@example.com'}])
        self.assertEqual(response.status_code,201)
        delivery=WebhookDelivery.objects.get(webhook=hook)
        self.assertEqual(delivery.status,'pending')
        with patch('app.surveys.services.webhooks.validate_url'),patch('app.surveys.services.webhooks.requests.post',return_value=Mock(status_code=204)) as outbound:
            deliver(delivery)
            self.assertEqual(delivery.status,'delivered')
            self.assertEqual(delivery.attempts,1)
            self.assertIn('X-Survey-Signature',outbound.call_args.kwargs['headers'])
        self.auth()
        self.assertEqual(self.client.post(self.base+f'surveys/{self.survey.id}/webhooks/',{'url':'http://127.0.0.1/private'},format='json').status_code,400)

    def test_legacy_audit_scope_backfill_and_history(self):
        import importlib
        from django.apps import apps
        from app.surveys.models import AuditEvent
        old=AuditEvent.objects.create(tenant_id='a',user=self.user,action='publish.survey',object_id=str(self.survey.id))
        question=AuditEvent.objects.create(tenant_id='a',user=self.user,action='update.question',object_id=str(self.q.id))
        unknown=AuditEvent.objects.create(tenant_id='a',user=self.user,action='delete.question',object_id='999999')
        foreign=AuditEvent.objects.create(tenant_id='b',user=self.user,action='publish.survey',object_id=str(self.survey.id))
        importlib.import_module('app.surveys.migrations.0006_backfill_audit_scope').backfill(apps,None)
        old.refresh_from_db();question.refresh_from_db();unknown.refresh_from_db();foreign.refresh_from_db()
        self.assertEqual(old.detail['survey_id'],self.survey.id)
        self.assertEqual(question.detail['survey_id'],self.survey.id)
        self.assertEqual(unknown.detail,{})
        self.assertEqual(foreign.detail,{})
        self.auth()
        response=self.client.get(self.base+f'surveys/{self.survey.id}/history/')
        self.assertEqual({item['id'] for item in response.data},{old.id,question.id})
    def test_randomization_settings_public_contract(self):
        self.auth()
        url=self.base+f'surveys/{self.survey.id}/'
        self.assertEqual(self.client.patch(url,{'settings':{'randomize_options':'yes'}},format='json').status_code,400)
        self.assertEqual(self.client.patch(url,{'settings':{'randomize_options':True}},format='json').status_code,200)
        self.survey.refresh_from_db();self.publish();self.client.force_authenticate(None)
        response=self.client.get(self.base+f'public/surveys/{self.survey.id}/')
        self.assertTrue(response.data['settings']['randomize_options'])

    def test_hidden_and_skipped_sources_cannot_enable_downstream(self):
        from app.surveys.services.validation import active_questions
        self.q.question_type='boolean';self.q.save()
        hidden=Question.objects.create(section=self.section,order=1,question_type='text',question_text='Hidden source',validation_rules={'display_if':{'question':self.q.id,'operator':'equals','value':True}})
        downstream=Question.objects.create(section=self.section,order=2,question_type='text',question_text='Downstream',is_required=True,validation_rules={'display_if':{'question':hidden.id,'operator':'equals','value':'X'}})
        self.assertEqual([q.id for q in active_questions(self.survey,{self.q.id:False,hidden.id:'X'})],[self.q.id])
        self.publish()
        self.assertEqual(self.submit([{'question':self.q.id,'value':False}]).status_code,201)
        self.assertEqual(self.submit([{'question':self.q.id,'value':False},{'question':hidden.id,'value':'X'}]).status_code,400)
        self.q.validation_rules={'jump_to':{'false':downstream.id}};self.q.save()
        hidden.validation_rules={};hidden.save()
        self.assertEqual([q.id for q in active_questions(self.survey,{self.q.id:False,hidden.id:'X'})],[self.q.id])
