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
    revision = models.PositiveIntegerField(default=1)
    published_revision = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = 'surveys'
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class SurveyRevision(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='revisions')
    number = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    published = models.BooleanField(default=False)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'survey_revisions'
        ordering = ['-number', '-id']
        constraints = [models.UniqueConstraint(fields=['survey', 'number'], name='unique_survey_revision')]

    def __str__(self):
        return f"{self.survey.title} r{self.number}"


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
    revision = models.PositiveIntegerField(null=True, blank=True)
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
    selected_option_ids = models.JSONField(default=list, blank=True)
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


class ResponseSession(models.Model):
    """Resumable partial response.

    ``expires_at`` bounds how long the resume token may be used
    (``settings.partial_responses.expiration_days``), while
    ``settings.partial_responses.retention_hours`` bounds how long stored
    partial answers are retained before the purge command abandons them.
    """
    STATUS_CHOICES = [
        ('completed', 'Completed'),
        ('partial', 'Partial'),
        ('abandoned', 'Abandoned'),
    ]
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='response_sessions')
    participant = models.ForeignKey(Participant, null=True, blank=True, on_delete=models.SET_NULL, related_name='response_sessions')
    response_id = models.UUIDField()
    resume_token = models.CharField(max_length=64, unique=True, db_index=True)
    answers = models.JSONField(default=dict, blank=True)
    page = models.IntegerField(default=0)
    language = models.CharField(max_length=8, default='fa')
    revision = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='partial')
    consent = models.BooleanField(default=False)
    is_test = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'response_sessions'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['survey', 'response_id'], name='unique_survey_session_response_id')
        ]

    def __str__(self):
        return f"Response session for {self.survey.title} ({self.status})"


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
    permissions = models.JSONField(default=dict, blank=True)
    class Meta:
        unique_together = [('user', 'tenant_id')]

class SpaceMembership(models.Model):
    space = models.ForeignKey(Space, on_delete=models.CASCADE, related_name='grants')
    membership = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name='space_grants')
    role = models.CharField(max_length=20, choices=[('admin', 'Admin'), ('editor', 'Editor'), ('viewer', 'Viewer')])
    permissions = models.JSONField(default=dict, blank=True)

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
    event_types = models.JSONField(default=list, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    failure_count = models.IntegerField(default=0)
    disabled_at = models.DateTimeField(null=True, blank=True)
    rotated_at = models.DateTimeField(null=True, blank=True)

    def masked_secret(self):
        return '••••' + self.secret[-4:] if self.secret else ''

class WebhookDelivery(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('sending', 'Sending'),
        ('delivered', 'Delivered'),
        ('failed', 'Failed'),
        ('dead', 'Dead'),
    ]
    webhook = models.ForeignKey(Webhook,on_delete=models.CASCADE,related_name='deliveries')
    submission = models.ForeignKey(Submission,on_delete=models.CASCADE)
    event_id = models.UUIDField(null=True, blank=True, db_index=True)
    event_type = models.CharField(max_length=50, default='response.completed')
    payload_version = models.CharField(max_length=10, default='v1')
    status = models.CharField(max_length=20, default='pending', choices=STATUS_CHOICES)
    attempts = models.IntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    response_status = models.IntegerField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)


class QuestionBankItem(models.Model):
    CATEGORY_CHOICES = [
        ('feedback', 'Feedback'),
        ('satisfaction', 'Satisfaction'),
        ('events', 'Events'),
        ('research', 'Research'),
        ('custom', 'Custom'),
    ]
    LANGUAGES = [('fa', 'Persian'), ('en', 'English'), ('fr', 'French')]
    tenant_id = models.CharField(max_length=255, db_index=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=40, choices=CATEGORY_CHOICES, default='custom')
    tags = models.JSONField(default=list, blank=True)
    language = models.CharField(max_length=8, choices=LANGUAGES, default='fa')
    questions = models.JSONField(default=list)
    version = models.PositiveIntegerField(default=1)
    archived = models.BooleanField(default=False)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'question_bank_items'
        ordering = ['-updated_at', '-id']

    def __str__(self):
        return self.title


class QuestionBankFavorite(models.Model):
    item = models.ForeignKey(QuestionBankItem, on_delete=models.CASCADE, related_name='favorites')
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='question_bank_favorites')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'question_bank_favorites'
        constraints = [
            models.UniqueConstraint(fields=['item', 'user'], name='unique_question_bank_favorite')
        ]


class InvitationBatch(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE)
    owner = models.ForeignKey("auth.User", on_delete=models.CASCADE)
    provider = models.CharField(max_length=8)
    html = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class SavedReportView(models.Model):
    """Named, reusable response-explorer filter preset scoped to one survey."""

    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='saved_views')
    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=120)
    filters = models.JSONField(default=dict, blank=True)
    columns = models.JSONField(default=list, blank=True)
    shared = models.BooleanField(default=False)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'saved_report_views'
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['survey', 'name'], name='unique_saved_report_view_name')
        ]

    def __str__(self):
        return f"{self.survey.title} - {self.name}"


class SurveyComment(models.Model):
    """Review comment attached to a survey and optionally to one question.

    Threads are one level deep: replies have ``parent`` set and may not have
    replies of their own (enforced by the API). ``revision`` records the
    survey revision the comment was written against. ``allow_viewer_comments``
    in ``survey.settings`` (default false, read directly from the JSON settings)
    lets read-only organization members post comments without gaining write
    access to the survey structure.
    """

    STATUS_CHOICES = [
        ('open', 'Open'),
        ('resolved', 'Resolved'),
    ]

    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='comments')
    question = models.ForeignKey(
        Question, null=True, blank=True, on_delete=models.SET_NULL, related_name='comments'
    )
    revision = models.PositiveIntegerField(null=True, blank=True)
    parent = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.CASCADE, related_name='replies'
    )
    body = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    resolved_by_id = models.CharField(max_length=255, null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_by_id = models.CharField(max_length=255)
    created_by_name = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'survey_comments'
        ordering = ['created_at', 'id']
        indexes = [
            models.Index(fields=['survey', 'status'], name='survey_comments_status_idx'),
            models.Index(fields=['survey', 'question'], name='survey_comments_question_idx'),
        ]

    def __str__(self):
        return f"Comment on {self.survey.title} by {self.created_by_name}"
