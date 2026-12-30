import io
import json

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import Workbook
from rest_framework.test import APIClient

from .models import DirectoryPerson, Membership


class DirectoryImportTests(TestCase):
    url = '/api/v1/survey/organization/directory/'
    mapping = {'external_id': 0, 'name': 1, 'direct_manager': 2}

    def setUp(self):
        self.admin = User.objects.create_user(username='admin')
        Membership.objects.create(user=self.admin, tenant_id='alpha', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def upload(self, payload, action, filename='people.csv'):
        return self.client.post(self.url, {
            'file': SimpleUploadedFile(filename, payload), 'action': action,
            'mapping': json.dumps(self.mapping),
        })

    def test_preview_and_repeatable_apply(self):
        payload = b'ID,Name,Manager\nA,Alice,\nB,Ben,A\n'
        self.assertEqual(self.upload(payload, 'preview').data['changed'], 2)
        self.assertFalse(DirectoryPerson.objects.exists())
        self.assertEqual(self.upload(payload, 'apply').data['changed'], 2)
        self.assertEqual(self.upload(payload, 'apply').data['changed'], 0)
        self.assertEqual(self.client.get(self.url).data['total'], 2)
        foreign = User.objects.create_user(username='foreign')
        Membership.objects.create(user=foreign, tenant_id='other', role='admin')
        self.client.force_authenticate(foreign)
        self.assertEqual(self.client.get(self.url).data['total'], 0)
        self.client.force_authenticate(User.objects.create_user(username='guest'))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_cycles_and_xlsx(self):
        workbook = Workbook()
        for row in [('ID','Name','Manager'), ('A','Alice','B'), ('B','Ben','A')]:
            workbook.active.append(row)
        file = io.BytesIO()
        workbook.save(file)
        invalid = self.upload(file.getvalue(), 'apply', 'people.xlsx')
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(len(invalid.data['errors']), 2)
        self.assertFalse(DirectoryPerson.objects.exists())
