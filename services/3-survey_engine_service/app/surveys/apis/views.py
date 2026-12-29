from app.surveys.services.logic import remap_logic
from app.surveys.services.rich_content import remap_question_piping
from app.surveys.services.choices import option_ids as create_option_ids, remap_option_translations
import secrets
import io
from django.http import HttpResponse
from django.conf import settings
from django.db import transaction, IntegrityError
from django.contrib.auth import authenticate
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.authtoken.models import Token
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from app.surveys.models import Space, Survey, Section, Question, Participant, Submission, Answer, RealTimeResponse, DEIQuestionSet, Membership
from .serializers import SpaceSerializer, SurveySerializer, SectionSerializer, QuestionSerializer, ParticipantSerializer, SubmissionSerializer, AnswerSerializer, RealTimeResponseSerializer, DEIQuestionSetSerializer
from .access import tenant, editable, audit, allowed_spaces, allowed_surveys, organization_member
from .space_members import ManagedSpaceSerializer

class LoginThrottle(AnonRateThrottle):
    scope='login'

class GenerationThrottle(UserRateThrottle):
    scope = 'generation'

@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
def login(request):
    if not isinstance(request.data,dict): raise ValidationError('Expected an object.')
    user = authenticate(username=request.data.get('username'), password=request.data.get('password'))
    if not user:
        return Response({'detail':'Invalid credentials.'}, status=401)
    token, _ = Token.objects.get_or_create(user=user)
    return Response({'token':token.key, 'user':{'id':user.id,'username':user.username}, 'tenants':list(user.survey_memberships.values('tenant_id','role'))})

@api_view(['GET'])
def me(request):
    return Response({'user':{'id':request.user.id,'username':request.user.username}, 'tenants':list(request.user.survey_memberships.values('tenant_id','role'))})

@api_view(['POST'])
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response(status=204)

class ScopedViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    tenant_path = 'survey__tenant_id'
    def get_queryset(self):
        write = self.request.method not in ('GET', 'HEAD', 'OPTIONS')
        surveys = allowed_surveys(self.request, write)
        path = self.tenant_path.removesuffix('tenant_id') + 'pk__in'
        qs = self.queryset.filter(**{path: surveys.values('pk')})
        for name in ('survey','section'):
            if name in self.request.query_params and name in [f.name for f in self.queryset.model._meta.fields]:
                qs = qs.filter(**{name+'_id':self.request.query_params[name]})
        return qs if qs.ordered else qs.order_by("pk")
    def perform_create(self, serializer):
        obj=serializer.save()
        audit(self.request,'create.'+obj._meta.model_name,obj)
    def perform_update(self, serializer):
        obj=serializer.save()
        audit(self.request,'update.'+obj._meta.model_name,obj)
    def perform_destroy(self, instance):
        survey = instance if isinstance(instance, Survey) else getattr(instance, 'survey', None) or instance.section.survey
        editable(survey)
        audit(self.request, 'delete.'+instance._meta.model_name, instance)
        instance.delete()



class SpaceViewSet(ScopedViewSet):
    queryset = Space.objects.all()
    serializer_class = ManagedSpaceSerializer
    tenant_path = 'tenant_id'
    pagination_class = None
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        managing = self.action in ('partial_update', 'destroy')
        qs = allowed_spaces(self.request, write=managing)
        return qs.filter(role='admin').select_for_update() if managing else qs

    def _save(self, serializer, verb):
        member = organization_member(self.request, True)
        try:
            with transaction.atomic():
                obj = serializer.save(tenant_id=member.tenant_id)
                if verb == 'create.space':
                    obj.grants.create(membership=member, role='admin')
                    obj.role = 'admin'
        except IntegrityError as exc:
            raise ValidationError({'name': 'Space name already exists.'}) from exc
        audit(self.request, verb, obj)

    @transaction.atomic
    def perform_create(self, serializer):
        self._save(serializer, 'create.space')

    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        return super().partial_update(request, *args, **kwargs)

    def perform_update(self, serializer):
        self._save(serializer, 'update.space')

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        space = self.get_object()
        if space.surveys.exists():
            return Response({'detail': 'Move surveys before deleting the space.'}, status=409)
        audit(request, 'delete.space', space)
        space.delete()
        return Response(status=204)


def destination_space(request, value):
    if value is None:
        return None
    if type(value) is int and 0 < value < 2**63:
        space = allowed_spaces(request, True).select_for_update().filter(pk=value).first()
        if space:
            return space
    raise ValidationError({'space': 'Invalid space.'})


class SurveyViewSet(ScopedViewSet):
    queryset = Survey.objects.all().prefetch_related('sections__questions')
    serializer_class = SurveySerializer
    tenant_path = 'tenant_id'
    @action(detail=True, methods=['get'], url_path='participants/tracking')
    def tracking(self, request, pk=None):
        from django.db.models import Count, Q
        from django.shortcuts import get_object_or_404
        survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
        participants = survey.participants.all()
        conditions = {
            'pending': Q(started_at__isnull=True, completed_at__isnull=True),
            'started': Q(started_at__isnull=False, completed_at__isnull=True),
            'completed': Q(completed_at__isnull=False),
        }
        state = request.query_params.get('status', 'all')
        search = request.query_params.get('search', '').strip()
        try:
            page = int(request.query_params.get('page', 1))
        except ValueError:
            page = 0
        if not 1 <= page <= 1000000 or len(search) > 320 or state not in ('all', *conditions):
            raise ValidationError('Invalid tracking filters.')
        totals = participants.aggregate(total=Count('pk'), **{
            key: Count('pk', filter=predicate) for key, predicate in conditions.items()
        })
        if state != 'all':
            participants = participants.filter(conditions[state])
        if search:
            participants = participants.filter(email__icontains=search)
        start = (page - 1) * 50
        rows = participants.order_by('-pk').values(
            'id', 'email', 'token', 'started_at', 'completed_at', 'delivery_status', 'sent_at'
        )[start:start + 50]
        return Response({**totals, 'count': participants.count(), 'results': list(rows)},
                        headers={'Cache-Control': 'private, no-store'})

    @action(detail=True, methods=['post'], throttle_classes=[GenerationThrottle])
    def generate(self, request, pk=None):
        survey = self.get_object()
        tenant(request, True)
        editable(survey)
        from app.surveys.services.generation import generate_proposal
        return Response({'proposal': generate_proposal(request.data)})

    @action(detail=True, methods=['post'], url_path='apply-generated')
    @transaction.atomic
    def apply_generated(self, request, pk=None):
        tenant(request, True)
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        editable(survey)
        from app.surveys.services.generation import validate_proposal
        if not isinstance(request.data, dict):
            raise ValidationError('Expected a proposal object.')
        proposal = validate_proposal(request.data.get('proposal'))
        existing = survey.sections.order_by('-order', '-id').first()
        next_order = existing.order + 1 if existing else 0
        for offset, section in enumerate(proposal['sections']):
            created = Section.objects.create(survey=survey, title=section['title'], order=next_order + offset)
            for order, question in enumerate(section['questions']):
                Question.objects.create(section=created, order=order, option_ids=create_option_ids(question.get("options", [])), **question)
        fields = []
        if not survey.title.strip():
            survey.title = proposal['title']; fields.append('title')
        if not survey.description.strip():
            survey.description = proposal['description']; fields.append('description')
        survey.save(update_fields=fields + ['updated_at'])
        audit(request, 'apply_generated.survey', survey)
        return Response(self.get_serializer(survey).data, status=201)
    @action(detail=True, methods=['post'], url_path='bulk-questions')
    @transaction.atomic
    def bulk_questions(self, request, pk=None):
        tenant(request, True)
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        editable(survey)
        if not isinstance(request.data, dict):
            raise ValidationError('Expected an object.')
        items = request.data.get('questions')
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            raise ValidationError({'questions': 'Provide between 1 and 100 questions.'})
        section_id = request.data.get('section')
        if section_id is not None:
            if isinstance(section_id, bool) or not isinstance(section_id, int):
                raise ValidationError({'section': 'Section must be an integer ID.'})
            section = survey.sections.filter(pk=section_id).first()
            if section is None:
                raise ValidationError({'section': 'Invalid section.'})
        else:
            section = survey.sections.order_by('order', 'id').last()
            if section is None:
                section = Section.objects.create(survey=survey, title='Questions', order=0)
        last = section.questions.order_by('-order', '-id').first()
        next_order = last.order + 1 if last else 0
        allowed = {'question_text', 'question_html', 'question_type', 'is_required', 'options', 'validation_rules'}
        prepared = []
        for index, item in enumerate(items):
            if not isinstance(item, dict) or set(item) - allowed:
                raise ValidationError({'questions': {index: 'Expected a question object with supported fields.'}})
            if not isinstance(item.get('question_text'), str) or not item['question_text'].strip():
                raise ValidationError({'questions': {index: 'A plain question label is required.'}})
            if 'is_required' in item and not isinstance(item['is_required'], bool):
                raise ValidationError({'questions': {index: 'Required must be true or false.'}})
            if 'question_html' in item and not isinstance(item['question_html'], str):
                raise ValidationError({'questions': {index: 'HTML content must be text.'}})
            serializer = QuestionSerializer(data={**item, 'section': section.pk, 'question_type': item.get('question_type', 'text'), 'order': next_order + index}, context={'request': request})
            if not serializer.is_valid():
                raise ValidationError({'questions': {index: serializer.errors}})
            prepared.append(serializer)
        for serializer in prepared:
            serializer.save()
        from app.surveys.services.validation import validate_structure
        validate_structure(survey)
        survey.save(update_fields=['updated_at'])
        audit(request, 'bulk_questions.survey', survey)
        return Response(self.get_serializer(survey).data, status=201)

    @transaction.atomic
    def perform_destroy(self, instance):
        # Serialize deletion with bulk append on the same survey. Refetch after
        # acquiring the lock so the deletion collector sees newly added rows.
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=instance.pk)
        editable(survey)
        audit(self.request, 'delete.survey', survey)
        survey.delete()

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def move(self, request, pk=None):
        survey = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        if not isinstance(request.data, dict) or set(request.data) != {'space'}:
            raise ValidationError({'space': 'Supply a space ID or null.'})
        if request.data['space'] is None and survey.created_by_id != str(request.user.pk) and organization_member(request).role != 'admin':
            raise ValidationError({'space': 'Only the creator or organization administrator may unassign this survey.'})
        survey.space = destination_space(request, request.data['space'])
        survey.save(update_fields=['space'])
        audit(request, 'move.survey', survey)
        return Response(self.get_serializer(survey).data)

    @transaction.atomic
    def perform_create(self, serializer):
        org = tenant(self.request, True)
        space = destination_space(self.request, self.request.data.get('space'))
        obj = serializer.save(tenant_id=org, space=space, created_by_id=str(self.request.user.id))
        audit(self.request, 'create.survey', obj)
    @transaction.atomic
    def perform_update(self, serializer):
        # A concurrent move must survive a stale editor's full model save.
        serializer.instance = allowed_surveys(self.request, True).select_for_update().get(pk=serializer.instance.pk)
        editable(serializer.instance)
        obj = serializer.save()
        audit(self.request, 'update.survey', obj)
    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        survey = self.get_object()
        editable(survey)
        from app.surveys.services.validation import validate_structure
        validate_structure(survey)
        survey.status = 'active'
        survey.save(update_fields=['status','updated_at'])
        audit(request, 'publish.survey', survey)
        return Response(self.get_serializer(survey).data)
    @action(detail=True, methods=['post'])
    def close(self, request, pk=None):
        survey = self.get_object()
        survey.status = 'closed'
        survey.save(update_fields=['status','updated_at'])
        audit(request, 'close.survey', survey)
        return Response(self.get_serializer(survey).data)
    @action(detail=True, methods=['post'])
    @transaction.atomic
    def duplicate(self, request, pk=None):
        source = self.get_object()
        copy = Survey.objects.create(tenant_id=source.tenant_id, space=destination_space(request, source.space_id), created_by_id=str(request.user.id), title=request.data.get('title',source.title+' (copy)'), description=source.description, settings=source.settings)
        copy.translations = source.translations
        copy.save(update_fields=["translations"])
        remap = {}
        for section in source.sections.all():
            new_section = Section.objects.create(survey=copy,title=section.title,description=section.description,order=section.order,translations=section.translations)
            for q in section.questions.all():
                new = Question.objects.create(section=new_section,question_text=q.question_text,question_html=q.question_html,question_type=q.question_type,is_required=q.is_required,order=q.order,options=q.options,option_ids=create_option_ids(q.options),option_translations=q.option_translations,validation_rules=q.validation_rules)
                new.option_translations = remap_option_translations(q.option_ids, new.option_ids, q.option_translations)
                new.translations = q.translations
                new.save(update_fields=["option_translations", "translations"])
                remap[q.id] = new.id
        for q in Question.objects.filter(section__survey=copy):
            rules = q.validation_rules
            remap_logic(rules, remap)
            q.validation_rules = rules
            q.question_text = remap_question_piping(q.question_text, remap)
            q.question_html = remap_question_piping(q.question_html, remap)
            for fields in q.translations.values():
                for key in fields:
                    fields[key] = remap_question_piping(fields[key], remap)
            q.save()
        audit(request,'duplicate.survey',copy)
        return Response(self.get_serializer(copy).data,status=201)
    @action(detail=True, methods=['get'])
    def qr(self, request, pk=None):
        import qrcode
        survey = self.get_object()
        buffer = io.BytesIO()
        qrcode.make(f"{settings.SURVEY_WEB_URL.rstrip('/')}/survey/{survey.id}").save(buffer,format='PNG')
        return HttpResponse(buffer.getvalue(),content_type='image/png')
    @action(detail=True, methods=['get'])
    def analytics(self, request, pk=None):
        from app.surveys.services.reports import analytics
        return Response(analytics(self.get_object(),request.query_params))
    @action(detail=True, methods=['get'], url_path='export')
    def export_data(self, request, pk=None):
        from app.surveys.services.reports import export
        return export(self.get_object(),request.query_params)
    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        from app.surveys.models import AuditEvent
        survey = self.get_object()
        return Response(list(AuditEvent.objects.filter(tenant_id=survey.tenant_id,detail__survey_id=survey.id).order_by('-created_at').values('id','action','created_at','detail')[:100]))
    @action(detail=True, methods=['get'])
    def statistics(self, request, pk=None):
        survey = self.get_object()
        count = survey.participants.count()
        completed = survey.participants.filter(completed_at__isnull=False).count()
        return Response({'total_participants':count,'completed':completed,'pending':count-completed,'submissions':survey.submissions.count(),'completion_rate':100*completed/count if count else 0})

class SectionViewSet(ScopedViewSet):
    queryset = Section.objects.all()
    serializer_class = SectionSerializer

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def duplicate(self, request, pk=None):
        source = self.get_object()
        editable(source.survey)
        copied = Section.objects.create(survey=source.survey,title=source.title+' (copy)',description=source.description,order=source.order+1, translations=source.translations)
        remap = {}
        for q in source.questions.all():
            new = Question.objects.create(section=copied,question_text=q.question_text,question_html=q.question_html,question_type=q.question_type,is_required=q.is_required,order=q.order,options=q.options,option_ids=create_option_ids(q.options),option_translations=q.option_translations,validation_rules=q.validation_rules)
            new.option_translations = remap_option_translations(q.option_ids, new.option_ids, q.option_translations)
            new.translations = q.translations
            new.save(update_fields=["option_translations", "translations"])
            remap[q.id] = new.id
        for q in copied.questions.all():
            rules = q.validation_rules
            remap_logic(rules, remap)
            q.question_text = remap_question_piping(q.question_text, remap)
            q.question_html = remap_question_piping(q.question_html, remap)
            for fields in q.translations.values():
                for key in fields:
                    fields[key] = remap_question_piping(fields[key], remap)
            q.validation_rules=rules;q.save()
        return Response(SectionSerializer(copied).data,status=201)

class QuestionViewSet(ScopedViewSet):
    queryset = Question.objects.all()
    serializer_class = QuestionSerializer
    tenant_path = 'section__survey__tenant_id'

    @action(detail=True, methods=["post"], url_path="move-section")
    @transaction.atomic
    def move_section(self, request, pk=None):
        from django.db.models import Max
        from django.shortcuts import get_object_or_404
        from app.surveys.services.logic import validate_flow
        from app.surveys.services.validation import questions

        original = self.get_object()
        survey = get_object_or_404(allowed_surveys(request, True).select_for_update(),
                                   pk=original.section.survey_id)
        editable(survey)
        question = get_object_or_404(Question.objects.select_for_update(), pk=pk, section__survey=survey)
        if not isinstance(request.data, dict) or request.data.get("from_section") != question.section_id:
            raise ValidationError("The question has moved. Reload the survey.")
        destination = request.data.get("section")
        if destination == "new":
            title = request.data.get("title")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 255:
                raise ValidationError("Enter a section title.")
            last = survey.sections.aggregate(last=Max("order"))["last"]
            section = survey.sections.create(title=title.strip(), order=last + 1)
        elif type(destination) is int:
            section = get_object_or_404(survey.sections, pk=destination)
        else:
            raise ValidationError("Select a destination.")
        if section.pk != question.section_id:
            last = section.questions.aggregate(last=Max("order"))["last"]
            question.section = section
            question.order = 0 if last is None else last + 1
            question.save(update_fields=["section", "order"])
            ordered = questions(survey)
            validate_flow(ordered)
            import re
            seen = set()
            for item in ordered:
                refs = re.findall(r"\{\{(\d+)\}\}", item.question_text + item.question_html)
                if any(int(ref) not in seen for ref in refs) or any(
                    target in seen or target == item.pk for target in item.validation_rules.get("jump_to", {}).values()
                ):
                    raise ValidationError("This move would break a question reference.")
                seen.add(item.pk)
            audit(request, "move.question", question)
        return Response({"section": section.pk})

class ParticipantViewSet(ScopedViewSet):
    queryset = Participant.objects.all()
    serializer_class = ParticipantSerializer
    def get_queryset(self):
        # Invitation tokens must never be readable by report-only members.
        return super().get_queryset().filter(survey__in=allowed_surveys(self.request, True))

    def perform_create(self, serializer):
        survey = serializer.validated_data['survey']
        if survey.tenant_id != tenant(self.request, True):
            raise ValidationError('Invalid survey.')
        serializer.save(token=secrets.token_urlsafe(32))
    def perform_update(self, serializer):
        if serializer.validated_data.get('survey', self.get_object().survey).tenant_id != tenant(self.request, True):
            raise ValidationError('Invalid survey.')
        serializer.save()

    @action(detail=True, methods=['post'])
    def send_invitation(self, request, pk=None):
        from app.surveys.services.distribution_service import DistributionService
        participant = self.get_object()
        if participant.survey.status != 'active': raise ValidationError('Publish the survey before inviting respondents.')
        claimed = Participant.objects.filter(
            pk=participant.pk, completed_at=None, sent_at=None, delivery_status__in=["pending", "failed"]
        ).update(delivery_status="sending")
        if not claimed:
            raise ValidationError("This invitation is already queued, sent or unavailable.")
        link = DistributionService().invite(participant)
        return Response({'survey_link':link,'status':participant.delivery_status,'error':participant.delivery_error},status=200 if participant.delivery_status in ('sent','test_transport') else 502)

class SubmissionViewSet(ScopedViewSet):
    queryset = Submission.objects.all()
    serializer_class = SubmissionSerializer
    http_method_names = ['get','head','options']

class AnswerViewSet(ScopedViewSet):
    queryset = Answer.objects.all()
    serializer_class = AnswerSerializer
    tenant_path = 'submission__survey__tenant_id'
    http_method_names = ['get','head','options']

class RealTimeResponseViewSet(ScopedViewSet):
    queryset = RealTimeResponse.objects.all()
    serializer_class = RealTimeResponseSerializer
    http_method_names = ['get','head','options']

class DEIQuestionSetViewSet(ScopedViewSet):
    queryset = DEIQuestionSet.objects.all()
    serializer_class = DEIQuestionSetSerializer
    http_method_names = ['get','head','options']
