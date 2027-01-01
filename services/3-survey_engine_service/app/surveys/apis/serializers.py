from rest_framework import serializers
from app.surveys.models import (
    Space, Survey, Section, Question, Participant, Submission, Answer,
    RealTimeResponse, DEIQuestionSet
)


class ScopedParentSerializer(serializers.ModelSerializer):
    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get("request")
        if request and request.method not in ("GET", "HEAD"):
            from .access import allowed_surveys
            surveys = allowed_surveys(request, True)
            if "section" in fields:
                fields["section"].queryset = Section.objects.filter(survey__in=surveys)
            else:
                fields["survey"].queryset = surveys
        return fields


class QuestionSerializer(ScopedParentSerializer):
    translations = serializers.JSONField(read_only=True)
    question_html = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False, max_length=50000)

    def to_internal_value(self, data):
        if isinstance(data, dict) and 'question_html' in data and not isinstance(data['question_html'], str):
            raise serializers.ValidationError({'question_html': 'HTML content must be text.'})
        return super().to_internal_value(data)

    def validate_question_html(self, value):
        from app.surveys.services.rich_content import sanitize_question_html
        return sanitize_question_html(value)

    def validate(self, attrs):
        from .access import tenant, editable
        if self.instance:
            editable(self.instance.section.survey)
        section = attrs.get('section', getattr(self.instance, 'section', None))
        if section and section.survey.tenant_id != tenant(self.context['request'], True):
            raise serializers.ValidationError('Invalid section.')
        if section:
            editable(section.survey)
        rules=attrs.get('validation_rules',getattr(self.instance,'validation_rules',{}))
        options=attrs.get('options',getattr(self.instance,'options',[]))
        if not isinstance(rules,dict) or not isinstance(options,list) or any(not isinstance(v,str) for v in options): raise serializers.ValidationError('Settings must be an object and options an array of text.')
        kind = attrs.get('question_type', getattr(self.instance, 'question_type', None))
        from app.surveys.services.validation import validate_presentation
        from app.surveys.services.choices import option_ids, validate_ids, validate_options
        validate_presentation(kind, rules)
        validate_options(kind, rules, options)
        from app.surveys.services.metrics import validate_metric
        validate_metric(kind, rules)
        if "option_ids" in attrs:
            validate_ids(attrs["option_ids"], options)
        elif "options" in attrs:
            attrs["option_ids"] = option_ids(options, self.instance)
        translations = attrs.get("option_translations", getattr(self.instance, "option_translations", {}))
        ids = attrs.get("option_ids", getattr(self.instance, "option_ids", []))
        if not isinstance(translations, dict) or any(
            key not in ids or not isinstance(locales, dict) or any(
                locale not in {"fa", "en", "fr"} or not isinstance(label, str) or len(label) > 500
                for locale, label in locales.items()
            )
            for key, locales in translations.items()
        ):
            raise serializers.ValidationError({"option_translations": "Translations must map option IDs to fa, en or fr text."})
        from app.surveys.services.uploads import enabled
        if kind == 'voice' or (kind == 'file_upload' and not enabled()):
            raise serializers.ValidationError('File and voice uploads are not supported.')
        return attrs

    class Meta:
        model = Question
        fields = ['id', 'section', 'question_text', 'question_html', 'translations', 'question_type', 'is_required',
                 'order', 'options', 'option_ids', 'option_translations', 'validation_rules', 'created_at']
        read_only_fields = ['id', 'created_at']


class SectionSerializer(ScopedParentSerializer):
    translations = serializers.JSONField(read_only=True)
    def validate(self, attrs):
        from .access import tenant, editable
        if self.instance:
            editable(self.instance.survey)
        survey = attrs.get('survey', getattr(self.instance, 'survey', None))
        if survey and survey.tenant_id != tenant(self.context['request'], True):
            raise serializers.ValidationError('Invalid survey.')
        if survey:
            editable(survey)
        return attrs

    questions = QuestionSerializer(many=True, read_only=True)

    class Meta:
        model = Section
        fields = ['id', 'survey', 'title', 'description', 'translations', 'order', 'questions', 'created_at']
        read_only_fields = ['id', 'created_at']


class SpaceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Space
        fields = ['id', 'name']


class SurveySerializer(serializers.ModelSerializer):
    translations = serializers.JSONField(read_only=True)
    can_edit = serializers.SerializerMethodField()

    def get_can_edit(self, survey):
        request = self.context.get("request")
        if not request:
            return False
        from .access import allowed_spaces, tenant
        from rest_framework.exceptions import PermissionDenied
        if not hasattr(self, "_editable_spaces"):
            try:
                tenant(request, True)
                self._editable_spaces = {None, *allowed_spaces(request, True).values_list("pk", flat=True)}
            except PermissionDenied:
                self._editable_spaces = set()
        return survey.space_id in self._editable_spaces

    def validate(self, attrs):
        settings = attrs.get('settings', getattr(self.instance,'settings',{}))
        if not isinstance(settings,dict): raise serializers.ValidationError('Settings must be an object.')
        primary = settings.get('language', 'fa')
        secondary = settings.get('secondary_language')
        if primary not in ('fa', 'en', 'fr') or secondary not in (None, 'fa', 'en', 'fr') or primary == secondary:
            raise serializers.ValidationError({'settings': 'Select distinct supported survey languages.'})
        from app.surveys.services.embed import validate_embed_origins
        validate_embed_origins(settings.get('embed_origins', []))
        for key in ('welcome','allow_multiple','invitation_only','randomize_questions','randomize_options','anonymous'):
            if key in settings and not isinstance(settings[key],bool): raise serializers.ValidationError('Boolean settings must be true or false.')
        from app.surveys.services.settings_validation import validate_partial_responses, validate_theme
        for key, validator in (('partial_responses', validate_partial_responses), ('theme', validate_theme)):
            if key in settings:
                try:
                    validator(settings[key])
                except serializers.ValidationError as exc:
                    raise serializers.ValidationError({'settings': {key: str(exc.detail)}})
        start = attrs.get('starts_at',getattr(self.instance,'starts_at',None))
        end = attrs.get('ends_at',getattr(self.instance,'ends_at',None))
        if start and end and end <= start: raise serializers.ValidationError('End must follow start.')
        return attrs

    sections = SectionSerializer(many=True, read_only=True)
    participant_count = serializers.IntegerField(source='participants.count', read_only=True)
    submission_count = serializers.IntegerField(source='submissions.count', read_only=True)

    class Meta:
        model = Survey
        fields = ['id', 'tenant_id', 'can_edit', 'space', 'title', 'description', 'status', 'created_by_id',
                 'created_at', 'updated_at', 'starts_at', 'ends_at', 'settings', 'translations',
                 'blockchain_hash', 'revision', 'published_revision', 'sections', 'participant_count', 'submission_count']
        read_only_fields = ['id', 'tenant_id', 'can_edit', 'space', 'created_by_id', 'status', 'created_at', 'updated_at', 'blockchain_hash', 'revision', 'published_revision']


class ParticipantSerializer(ScopedParentSerializer):
    def to_representation(self, instance):
        from .access import has_permission
        data = super().to_representation(instance)
        request = self.context.get('request')
        if not request or not has_permission(request, 'view_invitations', instance.survey):
            data.pop('token', None)
        return data

    class Meta:
        model = Participant
        fields = ['id', 'survey', 'campaign', 'revision', 'email', 'token', 'invited_at', 'started_at',
                 'completed_at', 'is_anonymous', 'delivery_status', 'delivery_error', 'sent_at']
        read_only_fields = ['id', 'campaign', 'revision', 'token', 'invited_at', 'started_at', 'completed_at', 'delivery_status', 'delivery_error', 'sent_at']


class AnswerSerializer(serializers.ModelSerializer):
    question_text = serializers.CharField(source='question.question_text', read_only=True)

    class Meta:
        model = Answer
        fields = ['id', 'submission', 'question', 'question_text', 'answer_text',
                 'answer_value', 'selected_option_ids', 'created_at']
        read_only_fields = ['id', 'created_at']


class SubmissionSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        data=super().to_representation(instance)
        if instance.participant and instance.participant.is_anonymous:
            data['participant']=None
            data['ip_address']=None
        return data

    answers = AnswerSerializer(many=True, read_only=True)
    survey_title = serializers.CharField(source='survey.title', read_only=True)

    class Meta:
        model = Submission
        fields = ['id', 'survey', 'survey_title', 'participant', 'submitted_at',
                 'ip_address', 'blockchain_hash', 'revision', 'metadata', 'answers']
        read_only_fields = ['id', 'submitted_at', 'blockchain_hash', 'revision']


class RealTimeResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = RealTimeResponse
        fields = ['id', 'survey', 'question', 'answer_data', 'timestamp']
        read_only_fields = ['id', 'timestamp']


class DEIQuestionSetSerializer(serializers.ModelSerializer):
    class Meta:
        model = DEIQuestionSet
        fields = ['id', 'survey', 'name', 'description', 'questions', 'benchmark_data', 'created_at']
        read_only_fields = ['id', 'created_at']

