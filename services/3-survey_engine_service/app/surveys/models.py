from django.db import models
# Django 4.2+ has built-in JSONField
try:
    JSONField = models.JSONField
except AttributeError:
    from django.contrib.postgres.fields import JSONField


class Space(models.Model):
    tenant_id = models.CharField(max_length=255)
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(
                models.functions.Lower('name'), 'tenant_id', name='unique_space_name_per_tenant',
            )
        ]


class Survey(models.Model):
    translations = models.JSONField(default=dict, blank=True)
    space = models.ForeignKey(Space, null=True, blank=True, on_delete=models.PROTECT, related_name='surveys')
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('closed', 'Closed'),
        ('archived', 'Archived'),
    ]
    
    tenant_id = models.CharField(max_length=255, default='default', db_index=True)  # Simplified for now
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    created_by_id = models.CharField(max_length=255, null=True, blank=True)  # Simplified for now
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    settings = models.JSONField(default=dict)
    blockchain_hash = models.CharField(max_length=255, blank=True, null=True)

    class Meta:
        db_table = 'surveys'
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class Section(models.Model):
    translations = models.JSONField(default=dict, blank=True)
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='sections')
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'sections'
        ordering = ['order']

    def __str__(self):
        return f"{self.survey.title} - {self.title}"


class Question(models.Model):
    translations = models.JSONField(default=dict, blank=True)
    QUESTION_TYPE_CHOICES = [
        ('text', 'Text'),
        ('multiple_choice', 'Multiple Choice'),
        ('single_choice', 'Single Choice'),
        ('rating', 'Rating'),
        ('scale', 'Scale'),
        ('matrix', 'Matrix'),
        ('ranking', 'Ranking'),
        ('file_upload', 'File Upload'),
        ('date', 'Date'),
        ('voice', 'Voice Input'),
        ('number', 'Number'), ('email', 'Email'), ('boolean', 'Boolean'), ('nps', 'NPS'),
    ]
    
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name='questions')
    question_text = models.TextField()
    question_html = models.TextField(blank=True, default="")
    question_type = models.CharField(max_length=50, choices=QUESTION_TYPE_CHOICES)
    is_required = models.BooleanField(default=False)
    order = models.IntegerField(default=0)
    options = models.JSONField(default=list, blank=True)  # For multiple choice, etc.
    option_ids = models.JSONField(default=list, blank=True)
    option_translations = models.JSONField(default=dict, blank=True)
    validation_rules = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'questions'
        ordering = ['order']

    def __str__(self):
        return self.question_text[:50]


class Participant(models.Model):
    invitation_batch = models.ForeignKey("InvitationBatch", null=True, blank=True, on_delete=models.SET_NULL)
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='participants')
    email = models.EmailField()
    token = models.CharField(max_length=255, unique=True)
    invited_at = models.DateTimeField(auto_now_add=True)
    delivery_status = models.CharField(max_length=20, default='pending')
    delivery_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    is_anonymous = models.BooleanField(default=False)

    class Meta:
        db_table = 'participants'
        unique_together = [['survey', 'email']]

    def __str__(self):
        return f"{self.survey.title} - {self.email}"


class Submission(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='submissions')
    participant = models.ForeignKey(Participant, on_delete=models.CASCADE, related_name='submissions', null=True, blank=True)
    response_id = models.UUIDField(null=True, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    blockchain_hash = models.CharField(max_length=255, blank=True, null=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['survey','response_id'], name='unique_survey_response_id')]
        db_table = 'submissions'
        ordering = ['-submitted_at']

    def __str__(self):
        return f"Submission for {self.survey.title} at {self.submitted_at}"


class Answer(models.Model):
    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='answers')
    answer_text = models.TextField(blank=True)
    answer_value = models.JSONField(default=dict, blank=True)  # For complex answers
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'answers'
        unique_together = [['submission', 'question']]

    def __str__(self):
        return f"Answer for {self.question.question_text[:50]}"


class RealTimeResponse(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='realtime_responses')
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='realtime_responses')
    answer_data = models.JSONField(default=dict)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'realtime_responses'
        ordering = ['-timestamp']


class DEIQuestionSet(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='dei_question_sets')
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    questions = models.ManyToManyField(Question, related_name='dei_question_sets')
    benchmark_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'dei_question_sets'

    def __str__(self):
        return self.name



class Membership(models.Model):
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='survey_memberships')
    tenant_id = models.CharField(max_length=255, db_index=True)
    role = models.CharField(max_length=20, choices=[('admin','Admin'),('editor','Editor'),('viewer','Viewer')], default='editor')
    class Meta:
        unique_together = [('user', 'tenant_id')]

class SpaceMembership(models.Model):
    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name='grants')
    membership = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name='space_grants')
    role = models.CharField(max_length=20, choices=[('admin', 'Admin'), ('editor', 'Editor'), ('viewer', 'Viewer')])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['space', 'membership'], name='unique_space_membership')
        ]


class AuditEvent(models.Model):
    tenant_id = models.CharField(max_length=255, db_index=True)
    user = models.ForeignKey('auth.User', null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    object_id = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)
    detail = models.JSONField(default=dict)


class SurveyTemplate(models.Model):
    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255)
    structure = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

class Webhook(models.Model):
    survey = models.ForeignKey(Survey,on_delete=models.CASCADE,related_name='webhooks')
    url = models.URLField()
    secret = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)

class WebhookDelivery(models.Model):
    webhook = models.ForeignKey(Webhook,on_delete=models.CASCADE,related_name='deliveries')
    submission = models.ForeignKey(Submission,on_delete=models.CASCADE)
    status = models.CharField(max_length=20,default='pending')
    attempts = models.IntegerField(default=0)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True,blank=True)


class InvitationBatch(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE)
    owner = models.ForeignKey("auth.User", on_delete=models.CASCADE)
    provider = models.CharField(max_length=8)
    html = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
