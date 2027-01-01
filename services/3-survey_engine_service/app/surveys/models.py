from decimal import Decimal

from django.db import models
from django.utils import timezone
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


class AudienceSegment(models.Model):
    source = models.ForeignKey(Survey, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    emails = models.JSONField(default=list)

    class Meta:
        unique_together = [["source", "name"]]


class InvitationCampaign(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name="campaigns")
    name = models.CharField(max_length=100)

    class Meta:
        unique_together = [["survey", "name"]]


class Participant(models.Model):
    received_at = models.DateTimeField(null=True, blank=True)
    first_saved_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    campaign = models.ForeignKey(InvitationCampaign, null=True, blank=True,
                                 on_delete=models.CASCADE, related_name="participants")
    revision = models.PositiveIntegerField(null=True, blank=True)
    invitation_batch = models.ForeignKey("InvitationBatch", null=True, blank=True, on_delete=models.SET_NULL)
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='participants')
    email = models.EmailField()
    # Raw tokens are issued exactly once at generation/rotation and stored only
    # as SHA-256 digests afterwards; historical rows keep tokens until rotated.
    token = models.CharField(max_length=255, unique=True, null=True, blank=True)
    token_digest = models.CharField(max_length=64, null=True, blank=True, unique=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    invited_at = models.DateTimeField(auto_now_add=True)
    delivery_status = models.CharField(max_length=20, default='pending')
    delivery_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    is_anonymous = models.BooleanField(default=False)

    class Meta:
        db_table = 'participants'
        constraints = [
            models.UniqueConstraint(fields=["survey", "email"], condition=models.Q(campaign=None),
                                    name="unique_default_contact"),
            models.UniqueConstraint(fields=["survey", "campaign", "email"], name="unique_campaign_contact"),
        ]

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



class DirectoryPerson(models.Model):
    tenant_id = models.CharField(max_length=255)
    external_id = models.CharField(max_length=120)
    profile = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('tenant_id', 'external_id'), name='unique_directory_external_id'),
        ]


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


class OrganizationAIPolicy(models.Model):
    tenant_id = models.CharField(max_length=255, unique=True)
    enabled = models.BooleanField(default=False)
    daily_calls = models.PositiveIntegerField(default=20)
    usage_day = models.DateField(null=True)
    calls_used = models.PositiveIntegerField(default=0)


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
    schedule = models.JSONField(default=dict, blank=True)
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE)
    owner = models.ForeignKey("auth.User", on_delete=models.CASCADE)
    provider = models.CharField(max_length=8)
    html = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)


class OutboxEvent(models.Model):
    """Transactional outbox: delivery rows are written in the same transaction
    as the state change that caused them; workers claim rows atomically and
    consumers deduplicate on (channel, dedupe_key)."""

    CHANNELS = [('email', 'Email'), ('webhook', 'Webhook'), ('graph', 'Graph'), ('sms', 'SMS')]
    STATUSES = [('pending', 'Pending'), ('claimed', 'Claimed'),
                ('delivered', 'Delivered'), ('failed', 'Failed'), ('dead', 'Dead')]

    tenant_id = models.CharField(max_length=255, db_index=True)
    channel = models.CharField(max_length=12, choices=CHANNELS)
    dedupe_key = models.CharField(max_length=200)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=STATUSES, default='pending')
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    claimed_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=20, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'outbox_events'
        indexes = [
            models.Index(fields=['status', 'next_attempt_at']),
            models.Index(fields=['channel', 'dedupe_key']),
        ]
        constraints = [
            models.UniqueConstraint(fields=['channel', 'dedupe_key'], name='unique_outbox_dedupe'),
        ]


class DeliveryEvent(models.Model):
    """Append-only delivery feedback (sends, bounces, complaints). Events are
    idempotent on (channel, external_id) so provider webhooks can be replayed."""

    channel = models.CharField(max_length=12)
    external_id = models.CharField(max_length=255)
    kind = models.CharField(max_length=20)  # sent | bounced | complained | dropped
    email = models.EmailField(blank=True, default='')
    detail = models.JSONField(default=dict)
    occurred_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'delivery_events'
        constraints = [
            models.UniqueConstraint(fields=['channel', 'external_id'], name='unique_delivery_event'),
        ]


class RetentionRule(models.Model):
    """Organization-scoped data retention. Applies_to is a list of data kinds
    (submissions, answers, response_sessions, audit_events, delivery_events);
    keep_days bounds storage after which a purge anonymizes or deletes."""

    tenant_id = models.CharField(max_length=255, db_index=True)
    applies_to = models.JSONField(default=list)
    keep_days = models.PositiveIntegerField()
    updated_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'retention_rules'


class AdminMFA(models.Model):
    """TOTP second factor for organization administrators."""

    user = models.OneToOneField("auth.User", on_delete=models.CASCADE, related_name='admin_mfa')
    # Base32 TOTP secret. At-rest encryption requires an external key
    # management prerequisite (see docs/threat-model.md).
    secret = models.TextField()
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    recovery_codes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'admin_mfa'


class SharedReport(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='shared_reports')
    token_digest = models.CharField(max_length=64, unique=True)
    snapshot = models.JSONField()
    release_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)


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


# --- 180/360 evaluation vertical path (C-2..C-7, D-3, D-4) ----------------


class CompetencyFramework(models.Model):
    """Versioned competency framework owned by a tenant."""

    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255)
    version = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'evaluation_frameworks'
        ordering = ['name', 'version', 'id']
        constraints = [
            models.UniqueConstraint(fields=['tenant_id', 'name', 'version'], name='unique_framework_tenant_name_version')
        ]

    def __str__(self):
        return f"{self.name} v{self.version}"


class Competency(models.Model):
    expected_level = models.PositiveSmallIntegerField(null=True, blank=True)
    expected_role = models.CharField(max_length=150, blank=True)
    framework = models.ForeignKey(CompetencyFramework, on_delete=models.CASCADE, related_name='competencies')
    code = models.CharField(max_length=64)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    weight = models.DecimalField(max_digits=6, decimal_places=2, default=1)
    order = models.IntegerField(default=0)

    class Meta:
        db_table = 'evaluation_competencies'
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['framework', 'code'], name='unique_competency_code_per_framework'),
            models.CheckConstraint(check=models.Q(weight__gt=0), name='competency_weight_positive'),
        ]

    def __str__(self):
        return f"{self.code} ({self.framework.name})"


class Behavior(models.Model):
    """Observable behavior; ``self_text`` is first person, ``other_text`` third person."""

    competency = models.ForeignKey(Competency, on_delete=models.CASCADE, related_name='behaviors')
    code = models.CharField(max_length=64)
    self_text = models.TextField()
    other_text = models.TextField()
    anchors = models.JSONField(default=list, blank=True)
    reverse = models.BooleanField(default=False)
    weight = models.DecimalField(max_digits=6, decimal_places=2, default=1)
    order = models.IntegerField(default=0)

    class Meta:
        db_table = 'evaluation_behaviors'
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['competency', 'code'], name='unique_behavior_code_per_competency'),
            models.CheckConstraint(check=models.Q(weight__gt=0), name='behavior_weight_positive'),
        ]

    def __str__(self):
        return self.code


class EvaluationCycle(models.Model):
    PATTERN_CHOICES = [
        ('self', 'Self'), ('90', '90'), ('180', '180'), ('270', '270'),
        ('360', '360'), ('540', '540'), ('720', '720'), ('custom', 'Custom'),
    ]
    STATUS_CHOICES = [
        ('computed', 'Computed'), ('approved', 'Approved'), ('revoked', 'Revoked'),
        ('draft', 'Draft'), ('nomination', 'Nomination'), ('approval', 'Approval'),
        ('scheduled', 'Scheduled'), ('open', 'Open'), ('closed', 'Closed'),
        ('scoring', 'Scoring'), ('review', 'Review'), ('released', 'Released'),
        ('follow_up', 'Follow-up'), ('archived', 'Archived'),
        ('paused', 'Paused'), ('cancelled', 'Cancelled'),
    ]
    IDENTITY_CHOICES = [
        ('identified', 'Identified'), ('confidential', 'Confidential'), ('anonymous', 'Anonymous'),
    ]

    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255)
    space = models.ForeignKey(Space, on_delete=models.PROTECT, null=True, related_name='evaluations')
    reviewer = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='review_cycles')
    pattern = models.CharField(max_length=10, choices=PATTERN_CHOICES, default='180')
    framework = models.ForeignKey(CompetencyFramework, on_delete=models.PROTECT, related_name='cycles')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    identity_mode = models.CharField(max_length=20, choices=IDENTITY_CHOICES, default='confidential')
    scale_min = models.IntegerField(default=1)
    scale_max = models.IntegerField(default=5)
    coverage_threshold = models.DecimalField(max_digits=4, decimal_places=3, default=0.600)
    min_group_size = models.IntegerField(default=3)
    org_report_min = models.IntegerField(default=5)
    self_included_in_others = models.BooleanField(default=False)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = 'evaluation_cycles'
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(fields=['tenant_id', 'name'], name='unique_cycle_name_per_tenant')
        ]

    def __str__(self):
        return self.name


class CycleGroup(models.Model):
    KIND_CHOICES = [
        ('self', 'Self'), ('manager', 'Manager'), ('peer', 'Peer'),
        ('direct_report', 'Direct report'), ('customer', 'Customer'), ('custom', 'Custom'),
    ]

    cycle = models.ForeignKey(EvaluationCycle, on_delete=models.CASCADE, related_name='groups')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    name = models.CharField(max_length=255)
    weight = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    min_raters = models.IntegerField(default=1)
    required = models.BooleanField(default=True)
    order = models.IntegerField(default=0)

    class Meta:
        db_table = 'evaluation_cycle_groups'
        ordering = ['order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['cycle', 'kind', 'name'], name='unique_group_kind_name_per_cycle')
        ]

    def __str__(self):
        return f"{self.cycle.name} - {self.kind}/{self.name}"


class CycleSubject(models.Model):
    cycle = models.ForeignKey(EvaluationCycle, on_delete=models.CASCADE, related_name='subjects')
    user = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='evaluation_subjects')
    name = models.CharField(max_length=255)
    email = models.EmailField()
    position = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'evaluation_cycle_subjects'
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['cycle', 'email'], name='unique_subject_email_per_cycle')
        ]

    def __str__(self):
        return f"{self.cycle.name} - {self.name}"


class CycleAssignment(models.Model):
    STATUS_CHOICES = [
        ('invited', 'Invited'), ('seen', 'Seen'), ('in_progress', 'In progress'),
        ('submitted', 'Submitted'), ('declined', 'Declined'), ('expired', 'Expired'), ('revoked', 'Revoked'),
    ]

    cycle = models.ForeignKey(EvaluationCycle, on_delete=models.CASCADE, related_name='assignments')
    subject = models.ForeignKey(CycleSubject, on_delete=models.CASCADE, related_name='assignments')
    group = models.ForeignKey(CycleGroup, on_delete=models.PROTECT, related_name='assignments')
    rater_user = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL, related_name='evaluation_assignments')
    round_number = models.PositiveIntegerField(default=1)
    rater_name = models.CharField(max_length=255, blank=True)
    rater_email = models.EmailField(blank=True)
    token = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='invited')
    opened_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    decline_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'evaluation_cycle_assignments'
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['cycle', 'subject', 'rater_user', 'round_number'], name='unique_rater_per_round'),
            models.UniqueConstraint(
                fields=['cycle', 'subject', 'group', 'rater_email', 'round_number'],
                condition=~models.Q(rater_email=''),
                name='unique_assignment_rater_per_group',
            )
        ]

    def __str__(self):
        return f"{self.subject.name} <- {self.group.kind} ({self.status})"


class EvaluationResponse(models.Model):
    """Answers; anonymous rows retain only the subject and group needed for scoring."""

    assignment = models.OneToOneField(CycleAssignment, null=True, blank=True,
                                      on_delete=models.CASCADE, related_name='response')
    anonymous_round = models.PositiveIntegerField(null=True, blank=True)
    subject = models.ForeignKey(CycleSubject, on_delete=models.CASCADE, related_name='responses')
    group = models.ForeignKey(CycleGroup, on_delete=models.PROTECT, related_name='responses')
    answers = models.JSONField(default=dict)
    submitted_at = models.DateTimeField(default=timezone.now, null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        db_table = 'evaluation_responses'
        ordering = ['-submitted_at', '-id']


class ScoreRun(models.Model):
    STATUS_CHOICES = [('computed', 'Computed')]

    cycle = models.ForeignKey(EvaluationCycle, on_delete=models.CASCADE, related_name='score_runs')
    version = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='computed')
    results = models.JSONField(default=dict)
    computed_at = models.DateTimeField(auto_now_add=True)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        db_table = 'evaluation_score_runs'
        ordering = ['-version', '-id']
        constraints = [
            models.UniqueConstraint(fields=['cycle', 'version'], name='unique_score_run_version')
        ]

    def __str__(self):
        return f"{self.cycle.name} scoring v{self.version}"


class ReportRelease(models.Model):
    recipient = models.ForeignKey(Membership, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='report_grants')
    AUDIENCE_CHOICES = [('subject', 'Subject'), ('manager', 'Manager'), ('coach', 'Coach')]

    cycle = models.ForeignKey(EvaluationCycle, on_delete=models.CASCADE, related_name='releases')
    subject = models.ForeignKey(CycleSubject, on_delete=models.CASCADE, related_name='releases')
    audience = models.CharField(max_length=20, choices=AUDIENCE_CHOICES)
    released_by_id = models.CharField(max_length=255, null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.TextField(blank=True)

    class Meta:
        db_table = 'evaluation_report_releases'
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['cycle', 'subject', 'audience'], name='unique_release_per_audience')
        ]

    @property
    def active(self):
        return self.released_at is not None and self.revoked_at is None


class DevelopmentAction(models.Model):
    """A subject-owned goal; only explicitly requested feedback is shared."""

    STATUS_CHOICES = [('open', 'Open'), ('closed', 'Closed')]

    subject = models.ForeignKey(CycleSubject, on_delete=models.CASCADE, related_name='actions')
    title = models.CharField(max_length=200)
    behavior_code = models.CharField(max_length=64, blank=True)
    baseline = models.TextField(blank=True)
    target = models.TextField(blank=True)
    owner_name = models.CharField(max_length=255, blank=True)
    resources = models.TextField(blank=True)
    check_in_30 = models.DateField(null=True, blank=True)
    check_in_60 = models.DateField(null=True, blank=True)
    check_in_90 = models.DateField(null=True, blank=True)
    private_note = models.TextField(blank=True)
    evidence = models.TextField(blank=True)
    coach = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='development_feedback_requests')
    feedback_requested_at = models.DateTimeField(null=True, blank=True)
    feedback = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'evaluation_development_actions'
        ordering = ['id']

    def __str__(self):
        return self.title


class OrganizationPrivacyPolicy(models.Model):
    """Organization-wide privacy floor for evaluation cycles (C-7).

    Evaluation cycles may be stricter but never weaker than these values.
    Updating the policy does not weaken existing cycles: each cycle keeps its
    own stored values, and cycle edits may only move to or above the floor.
    """

    tenant_id = models.CharField(max_length=255, unique=True)
    min_group_size = models.PositiveSmallIntegerField(default=3)
    org_report_min = models.PositiveSmallIntegerField(default=5)
    self_included_in_others = models.BooleanField(default=False)
    coverage_threshold = models.DecimalField(max_digits=4, decimal_places=3, default=Decimal('0.600'))
    version = models.PositiveIntegerField(default=1)
    updated_by_id = models.CharField(max_length=255, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'organization_privacy_policies'


class AIUsageEvent(models.Model):
    """Append-only log of one accepted AI provider call (X-7).

    ``detail`` carries a non-sensitive summary only (counts, ids, method);
    prompts and response content are never stored here.
    """

    FEATURE_CHOICES = [
        ('generate', 'Generate'), ('translate', 'Translate'),
        ('cluster', 'Cluster'), ('summarize', 'Summarize'),
    ]

    tenant_id = models.CharField(max_length=255, db_index=True)
    user = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='ai_usage_events')
    feature = models.CharField(max_length=30, choices=FEATURE_CHOICES)
    provider = models.CharField(max_length=30)
    model = models.CharField(max_length=100)
    prompt_chars = models.PositiveIntegerField(default=0)
    completion_chars = models.PositiveIntegerField(default=0)
    accepted = models.BooleanField(default=True)
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ai_usage_events'
        ordering = ['-created_at', '-id']


class OrgInvite(models.Model):
    """Expiring, single-use invitation to join an organization (A1-4).

    The raw invite code is returned exactly once; only its SHA-256 digest is
    stored. Accepting creates the membership with the assigned role.
    """

    tenant_id = models.CharField(max_length=255, db_index=True)
    email = models.EmailField()
    role = models.CharField(max_length=20, default='editor')
    code_digest = models.CharField(max_length=64, unique=True)
    invited_by_id = models.CharField(max_length=255, null=True, blank=True)
    accepted_by = models.ForeignKey('auth.User', null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='accepted_org_invites')
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'org_invites'
        ordering = ['-created_at']


class QualityFlag(models.Model):
    """Reviewable response-quality flag (X-3). Flags never delete data;
    automated heuristics only suggest review with a recorded reason."""

    FLAG_TYPES = [
        ('duplicate', 'Duplicate'), ('fast', 'Very fast'),
        ('pattern', 'Straight-lining'), ('contradiction', 'Contradiction'),
        ('robot', 'Possible bot'), ('manual', 'Manual review'),
    ]
    RESOLUTIONS = [('open', 'Open'), ('confirmed', 'Confirmed'),
                   ('dismissed', 'Dismissed'), ('removed_response', 'Response removed')]

    submission = models.ForeignKey('Submission', on_delete=models.CASCADE, related_name='quality_flags')
    flag_type = models.CharField(max_length=20, choices=FLAG_TYPES)
    reason = models.TextField(blank=True)
    score = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=RESOLUTIONS, default='open')
    resolved_by = models.ForeignKey('auth.User', null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name='resolved_quality_flags')
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'quality_flags'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['submission', 'flag_type'], name='unique_flag_per_submission'),
        ]


class SurveyQuota(models.Model):
    """Bounded response quota for a survey (B-5). The last slot is handed out
    through a short-lived reservation confirmed transactionally on submit."""

    survey = models.OneToOneField('Survey', on_delete=models.CASCADE, related_name='quota')
    limit = models.PositiveIntegerField()
    reserved = models.PositiveIntegerField(default=0)
    completed = models.PositiveIntegerField(default=0)
    reservation_ttl_seconds = models.PositiveIntegerField(default=300)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'survey_quotas'
        constraints = [
            models.CheckConstraint(check=models.Q(reserved__gte=0), name='quota_reserved_nonnegative'),
        ]


class QuotaReservation(models.Model):
    """A short-lived capacity hold. Expires without effect if unconfirmed."""

    quota = models.ForeignKey(SurveyQuota, on_delete=models.CASCADE, related_name='reservations')
    response_id = models.UUIDField()
    token = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    released_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'quota_reservations'
        constraints = [
            models.UniqueConstraint(fields=['quota', 'response_id'], name='unique_quota_response'),
        ]


# --- Exam module (X-9) ---------------------------------------------------------


class ExamItemBank(models.Model):
    """Tenant-scoped bank of exam items (X-9)."""

    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'exam_item_banks'
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['tenant_id', 'name'], name='unique_exam_bank_name_per_tenant'),
        ]

    def __str__(self):
        return self.name


class ExamItem(models.Model):
    """One banked exam item.

    An item without ``options`` is an essay: the answer is free text graded
    later by rubric. Otherwise ``correct`` holds the indices of the correct
    options (multiple-correct aware) and the item is scored objectively at
    submit. ``explanation`` is part of the answer key and is never served to
    candidates before the exam config is released.
    """

    bank = models.ForeignKey(ExamItemBank, on_delete=models.CASCADE, related_name='items')
    topic = models.CharField(max_length=100)
    difficulty = models.PositiveSmallIntegerField()
    objective = models.CharField(max_length=200, blank=True)
    points = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('1.00'))
    question_text = models.TextField()
    options = models.JSONField(default=list, blank=True)
    correct = models.JSONField(default=list, blank=True)
    explanation = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'exam_items'
        ordering = ['id']
        constraints = [
            models.CheckConstraint(check=models.Q(difficulty__gte=1) & models.Q(difficulty__lte=5),
                                   name='exam_item_difficulty_1_to_5'),
            models.CheckConstraint(check=models.Q(points__gt=0), name='exam_item_points_positive'),
        ]

    def __str__(self):
        return f'{self.topic} item #{self.pk}'


class ExamConfig(models.Model):
    """Exam settings for one survey (X-9).

    The exam lives as a Survey but has its own attempt flow. ``key_version``
    is the answer-key version, independent of item edits (item edits only
    bump ``ExamItem.version``): bumping it revokes in-flight attempts.
    ``released_at`` gates the answer key; before it is set, correct indices
    and explanations are never served to candidates. ``draw_*`` fields form
    the blueprint: the bank, optional topic/difficulty filters, the draw
    size and the repeatable seed (empty seed = random per attempt, recorded
    on the attempt row).
    """

    SCORING_CHOICES = [('last', 'Last attempt'), ('best', 'Best attempt')]

    survey = models.OneToOneField(Survey, on_delete=models.CASCADE, related_name='exam_config')
    bank = models.ForeignKey(ExamItemBank, null=True, blank=True, on_delete=models.PROTECT,
                             related_name='exam_configs')
    time_limit_minutes = models.PositiveSmallIntegerField(default=60)
    max_attempts = models.PositiveSmallIntegerField(default=1)
    scoring = models.CharField(max_length=10, choices=SCORING_CHOICES, default='last')
    negative_penalty = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0'))
    partial_credit = models.BooleanField(default=False)
    extra_time_minutes = models.PositiveSmallIntegerField(default=0)
    pass_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    certificate_prefix = models.CharField(max_length=20, default='PSN')
    key_version = models.PositiveIntegerField(default=1)
    draw_count = models.PositiveSmallIntegerField(default=20)
    draw_seed = models.CharField(max_length=32, blank=True, default='')
    draw_topics = models.JSONField(default=list, blank=True)
    draw_difficulties = models.JSONField(default=list, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'exam_configs'

    def __str__(self):
        return f'Exam config for survey {self.survey_id}'


class ExamAttempt(models.Model):
    """One candidate attempt at an exam.

    ``attempt_token`` is the candidate's secret credential (issued once at
    start). ``candidate_key`` groups attempts per candidate - the user id or
    the digest of the supplied candidate token - so ``attempt_number`` stays
    bounded by the config's ``max_attempts``; fully anonymous starts (no
    user, no token) get a fresh key each time and cannot be bounded.
    ``deadline_at`` is computed and enforced server-side. ``grading`` holds
    per-item awarded points and essay rubric notes; ``raw_answers`` the
    candidate's answers. ``key_version`` records the key the attempt was
    started under; rotating the key revokes in-flight attempts with a reason.
    """

    STATUS_CHOICES = [
        ('in_progress', 'In progress'), ('submitted', 'Submitted'),
        ('graded', 'Graded'), ('released', 'Released'), ('revoked', 'Revoked'),
    ]

    survey = models.ForeignKey(Survey, on_delete=models.CASCADE, related_name='exam_attempts')
    tenant_id = models.CharField(max_length=255, db_index=True)
    candidate_user = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name='exam_attempts')
    candidate_key = models.CharField(max_length=64, blank=True, default='', db_index=True)
    candidate_name = models.CharField(max_length=120, blank=True, default='')
    attempt_token = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    started_at = models.DateTimeField(auto_now_add=True)
    deadline_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    graded_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.TextField(blank=True, default='')
    score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    attempt_number = models.PositiveIntegerField()
    key_version = models.PositiveIntegerField(default=1)
    draw_seed = models.CharField(max_length=64, blank=True, default='')
    display_order = models.JSONField(default=list, blank=True)
    raw_answers = models.JSONField(default=dict, blank=True)
    grading = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'exam_attempts'
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['survey', 'status'], name='exam_attempt_status_idx')]

    def __str__(self):
        return f'Exam attempt #{self.pk} ({self.status})'


class ExamCertificate(models.Model):
    """Verifiable pass certificate for one exam attempt (X-9).

    ``code`` is prefix + '-' + 16 hex characters; verification is public and
    never includes answers.
    """

    attempt = models.OneToOneField(ExamAttempt, on_delete=models.CASCADE, related_name='certificate')
    code = models.CharField(max_length=24, unique=True)
    issued_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'exam_certificates'
        ordering = ['-issued_at']

    def __str__(self):
        return self.code


# --- Operations workflow engine (X-10) -----------------------------------------


class WorkflowTemplate(models.Model):
    """Approval template owned by a tenant (X-10).

    ``stages`` is a list of stage configs::

        {id, mode: 'serial'|'parallel'|'any'|'all'|'quorum', quorum?: int,
         roles: [permission keys or usernames], sla_hours?: int,
         allow_delegate: bool, allow_return: bool}

    Validation (unique ids, quorum only with mode ``quorum``, non-empty
    roles) happens on every write through ``services.workflow`` — the JSON
    column itself is untyped. A case copies the template stages into
    ``Case.stage_snapshot`` at submission, so later template edits never
    shift in-flight workflows; the template can only be edited while no
    case is in flight.
    """

    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=255)
    stages = models.JSONField(default=list)
    created_by_id = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'workflow_templates'
        ordering = ['name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['tenant_id', 'name'], name='unique_workflow_template_name'),
        ]

    def __str__(self):
        return self.name


class Case(models.Model):
    """One operations-form case routed through a WorkflowTemplate.

    ``tracking_code`` is the public, non-guessable tracking number
    (``WF-`` + 10 hex chars). ``stage_snapshot`` freezes the template's
    stage configs at submission: in-flight cases never follow later
    template edits. ``data`` holds the form answers; ``attachments`` holds
    metadata only — real file storage is pending (issue #19), so every
    entry carries ``storage: 'pending_real_storage'`` and attachment
    downloads are refused with 503.
    """

    STATUS_CHOICES = [
        ('draft', 'Draft'), ('submitted', 'Submitted'), ('in_stage', 'In stage'),
        ('approved', 'Approved'), ('rejected', 'Rejected'), ('returned', 'Returned'),
        ('closed', 'Closed'), ('cancelled', 'Cancelled'),
    ]

    tenant_id = models.CharField(max_length=255, db_index=True)
    template = models.ForeignKey(WorkflowTemplate, on_delete=models.PROTECT, related_name='cases')
    survey = models.ForeignKey(Survey, null=True, blank=True, on_delete=models.PROTECT,
                              related_name='cases')
    tracking_code = models.CharField(max_length=20, unique=True)
    title = models.CharField(max_length=255)
    created_by = models.ForeignKey('auth.User', on_delete=models.PROTECT, related_name='created_cases')
    current_stage_index = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    data = models.JSONField(default=dict, blank=True)
    stage_snapshot = models.JSONField(default=list, blank=True)
    attachments = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'workflow_cases'
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['tenant_id', 'status'], name='workflow_case_status_idx')]

    def __str__(self):
        return f'{self.tracking_code} ({self.status})'


class CaseStage(models.Model):
    """Runtime state of one stage of a case, materialized at submission."""

    MODE_CHOICES = [
        ('serial', 'Serial'), ('parallel', 'Parallel'), ('any', 'Any'),
        ('all', 'All'), ('quorum', 'Quorum'),
    ]
    STATE_CHOICES = [
        ('pending', 'Pending'), ('active', 'Active'), ('done', 'Done'),
        ('rejected', 'Rejected'), ('returned', 'Returned'), ('skipped', 'Skipped'),
    ]

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name='stages')
    index = models.PositiveIntegerField()
    stage_id = models.CharField(max_length=100)
    mode = models.CharField(max_length=20, choices=MODE_CHOICES)
    quorum = models.PositiveIntegerField(null=True, blank=True)
    state = models.CharField(max_length=20, choices=STATE_CHOICES, default='pending')
    entered_at = models.DateTimeField(null=True, blank=True)
    exited_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'workflow_case_stages'
        ordering = ['case', 'index']
        constraints = [
            models.UniqueConstraint(fields=['case', 'index'], name='unique_case_stage_index'),
        ]

    def __str__(self):
        return f'{self.case.tracking_code} stage {self.index} ({self.state})'


class CaseVote(models.Model):
    """One recorded vote (approve/reject/return/delegate) on a case stage.

    A voter has at most one vote per stage (delegation replaces their own
    effect); after a delegation only the delegate may vote on the stage —
    the original voter's direct vote is refused with 409.
    """

    ACTION_CHOICES = [
        ('approve', 'Approve'), ('reject', 'Reject'),
        ('return', 'Return'), ('delegate', 'Delegate'),
    ]

    stage = models.ForeignKey(CaseStage, on_delete=models.CASCADE, related_name='votes')
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name='votes')
    voter = models.ForeignKey('auth.User', on_delete=models.PROTECT, related_name='case_votes')
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    delegate_to = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='delegated_case_votes')
    note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'workflow_case_votes'
        ordering = ['created_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['stage', 'voter'], name='unique_vote_per_stage_voter'),
        ]

    def __str__(self):
        return f'{self.voter.username} {self.action} on {self.case.tracking_code}/{self.stage.index}'


class CaseEvent(models.Model):
    """Append-only case history: transitions, delegations, escalations and
    the single decision notification written when a stage decides."""

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name='events')
    kind = models.CharField(max_length=40)
    detail = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey('auth.User', null=True, blank=True, on_delete=models.SET_NULL,
                             related_name='case_events')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'workflow_case_events'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.case.tracking_code} {self.kind}'


# --- Research panel (X-11) --------------------------------------------------


class PanelMember(models.Model):
    """Consent-based research panel membership.

    ``consent`` is versioned: ``{version, purpose, granted_at, revoked_at}``.
    A member without a live grant (or with ``opted_out`` status) is excluded
    from sampling and sending; ``profile`` holds bounded free-form
    demographics validated on write (max 20 keys, values ≤200 chars).
    """

    STATUS_CHOICES = [
        ('active', 'Active'), ('suspended', 'Suspended'), ('opted_out', 'Opted out'),
    ]

    tenant_id = models.CharField(max_length=255, db_index=True)
    email = models.EmailField()
    external_id = models.CharField(max_length=100, blank=True, default='')
    display_name = models.CharField(max_length=120, blank=True, default='')
    profile = models.JSONField(default=dict, blank=True)
    language = models.CharField(max_length=8, default='fa')
    consent = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'panel_members'
        ordering = ['email', 'id']
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'email'], name='unique_panel_member_email')]

    def __str__(self):
        return self.email


class PanelSegment(models.Model):
    """Named profile rule set used for screening and stratified sampling."""

    tenant_id = models.CharField(max_length=255, db_index=True)
    name = models.CharField(max_length=120)
    rules = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'panel_segments'
        ordering = ['name', 'id']
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'name'], name='unique_panel_segment_name')]

    def __str__(self):
        return self.name


class PanelInvitationLog(models.Model):
    """Append-only history of panel contacts (never a send guarantee)."""

    KIND_CHOICES = [
        ('invitation', 'Invitation'), ('reminder', 'Reminder'), ('screenout', 'Screenout'),
    ]

    member = models.ForeignKey(PanelMember, on_delete=models.CASCADE, related_name='invitation_logs')
    survey = models.ForeignKey(Survey, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name='panel_invitations')
    campaign = models.CharField(max_length=100, blank=True, default='')
    sent_at = models.DateTimeField(default=timezone.now)
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default='invitation')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'panel_invitation_logs'
        ordering = ['-sent_at', '-id']
        indexes = [models.Index(fields=['member', 'survey'], name='panel_invite_member_survey_idx')]


class PanelPointsLedger(models.Model):
    """Append-only points ledger.

    ``entry_key`` is globally unique and is the idempotency key: retrying an
    award with the same key returns the existing entry and never double
    credits. ``balance_after`` is stored, computed inside the award
    transaction under a member lock (documented in ``services/panel.py``);
    reversals are compensating entries, never mutations of the original row.
    """

    KIND_CHOICES = [
        ('award', 'Award'), ('redeem', 'Redeem'), ('reversal', 'Reversal'), ('adjust', 'Adjust'),
    ]

    member = models.ForeignKey(PanelMember, on_delete=models.CASCADE, related_name='ledger')
    entry_key = models.CharField(max_length=100, unique=True)
    delta = models.DecimalField(max_digits=8, decimal_places=2)
    balance_after = models.DecimalField(max_digits=10, decimal_places=2)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default='award')
    reference = models.CharField(max_length=200, blank=True, default='')
    note = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'panel_points_ledger'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.member_id} {self.entry_key}'


class PanelSampleDraw(models.Model):
    """Recorded result of one deterministic stratified draw."""

    tenant_id = models.CharField(max_length=255, db_index=True)
    seed = models.CharField(max_length=64)
    segment = models.ForeignKey(PanelSegment, on_delete=models.CASCADE, related_name='draws')
    member_ids = models.JSONField(default=list, blank=True)
    reason = models.CharField(max_length=200, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'panel_sample_draws'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'draw {self.segment_id} seed {self.seed}'


class PanelFraudFlag(models.Model):
    """Review-only fraud signal (duplicate participation attempts).

    Flags never auto-suspend a member; an administrator reviews and resolves.
    """

    STATUS_CHOICES = [('open', 'Open'), ('reviewed', 'Reviewed')]

    member = models.ForeignKey(PanelMember, on_delete=models.CASCADE, related_name='fraud_flags')
    reason = models.CharField(max_length=200)
    detail = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='open')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'panel_fraud_flags'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.member_id} {self.reason}'


class PanelContactCap(models.Model):
    """Monthly contact counter backing the per-member send cap."""

    member = models.ForeignKey(PanelMember, on_delete=models.CASCADE, related_name='contact_caps')
    period_start = models.DateField()
    count = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = 'panel_contact_caps'
        constraints = [models.UniqueConstraint(fields=['member', 'period_start'], name='unique_panel_contact_cap')]


# --- Billing and subscription (X-13) ----------------------------------------


class Plan(models.Model):
    """Versioned plan catalog row.

    Plans are immutable history: editing a plan creates a new row with a
    bumped ``version`` under the same ``code``; ``entitlements`` maps
    permission/feature keys to booleans or ``{soft, hard}`` limit objects.
    """

    tenant_id = models.CharField(max_length=255, db_index=True)
    code = models.CharField(max_length=50)
    name = models.CharField(max_length=120)
    price_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    currency = models.CharField(max_length=3, default='IRT')
    entitlements = models.JSONField(default=dict, blank=True)
    version = models.PositiveIntegerField(default=1)
    is_public = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_plans'
        ordering = ['code', '-version', '-id']
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'code', 'version'],
                                               name='unique_plan_code_version')]

    def __str__(self):
        return f'{self.code} v{self.version}'


class Subscription(models.Model):
    """One subscription per tenant; the server-side entitlement source."""

    STATUS_CHOICES = [
        ('trialing', 'Trialing'), ('active', 'Active'), ('past_due', 'Past due'),
        ('suspended', 'Suspended'), ('cancelled', 'Cancelled'),
    ]

    tenant_id = models.CharField(max_length=255, unique=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name='subscriptions')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='trialing')
    period_start = models.DateField()
    period_end = models.DateField()
    trial_ends_at = models.DateField(null=True, blank=True)
    cancelled_at = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'billing_subscriptions'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.tenant_id} {self.status}'


class UsageEvent(models.Model):
    """Idempotent metering row: ``(tenant, entry_key)`` counts once.

    Retrying with the same ``entry_key`` returns the existing row and never
    double counts (the integration contract in ``services/billing.py``).
    """

    tenant_id = models.CharField(max_length=255, db_index=True)
    source = models.CharField(max_length=100)
    operation = models.CharField(max_length=100)
    entry_key = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('1'))
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_usage_events'
        ordering = ['-created_at', '-id']
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'entry_key'],
                                               name='unique_usage_event_per_tenant')]

    def __str__(self):
        return f'{self.tenant_id} {self.source}.{self.operation} {self.entry_key}'


class Invoice(models.Model):
    """Issued invoice for one tenant period; idempotent per (tenant, period)."""

    STATUS_CHOICES = [
        ('draft', 'Draft'), ('issued', 'Issued'), ('paid', 'Paid'),
        ('void', 'Void'), ('refunded', 'Refunded'),
    ]

    tenant_id = models.CharField(max_length=255, db_index=True)
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name='invoices')
    period_start = models.DateField()
    period_end = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default='IRT')
    lines = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='draft')
    issued_at = models.DateTimeField(null=True, blank=True)
    number = models.CharField(max_length=30, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_invoices'
        ordering = ['-created_at', '-id']
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'period_start', 'period_end'],
                                               name='unique_invoice_per_period')]

    def __str__(self):
        return self.number


class PaymentRecord(models.Model):
    """One provider charge attempt; ``idempotency_key`` dedupes replays."""

    STATUS_CHOICES = [
        ('pending', 'Pending'), ('captured', 'Captured'), ('failed', 'Failed'), ('refunded', 'Refunded'),
    ]

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='payments')
    provider = models.CharField(max_length=20, default='mock')
    provider_ref = models.CharField(max_length=100)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    idempotency_key = models.CharField(max_length=100, unique=True)
    detail = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_payments'
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.provider} {self.provider_ref}'


class UsageAlert(models.Model):
    """Soft-limit crossing notice, written once per tenant period per key."""

    tenant_id = models.CharField(max_length=255, db_index=True)
    period_start = models.DateField()
    kind = models.CharField(max_length=100)
    message = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_usage_alerts'
        ordering = ['-created_at', '-id']
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'period_start', 'kind'],
                                              name='unique_usage_alert_per_period')]

    def __str__(self):
        return f'{self.tenant_id} {self.kind}'


class PlanChange(models.Model):
    """Scheduled plan transition; downgrades apply at the period boundary.

    Proration is deliberately not implemented in this slice: an upgrade
    starts a fresh period at change time and a downgrade takes effect at
    ``period_end`` with no credit or carry-over.
    """

    tenant_id = models.CharField(max_length=255, db_index=True)
    from_plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name='changes_from')
    to_plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name='changes_to')
    effective_at = models.DateField()
    applied = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_plan_changes'
        ordering = ['effective_at', 'id']

    def __str__(self):
        return f'{self.from_plan_id} -> {self.to_plan_id} at {self.effective_at}'

from .billing_models import Subscription, UsageEntry, Settlement
from .panel_models import PanelInvitation, PanelMember, PanelPoints
from .operations_models import OperationCase, OperationEvent, OperationAttachment

class OwnershipPreview(models.Model):
    survey = models.ForeignKey(Survey, on_delete=models.CASCADE)
    actor = models.ForeignKey('auth.User', on_delete=models.CASCADE)
    version = models.CharField(max_length=64)
    state = models.JSONField()
    expires = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['survey', 'actor', 'version'], name='survey_actor_preview')]

from .upload_models import ResponseUpload
