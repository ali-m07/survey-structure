from app.surveys.services.logic import remap_logic
from app.surveys.services.rich_content import remap_question_piping
from app.surveys.services.choices import option_ids as create_option_ids, remap_option_translations
import secrets
import io
from django.http import HttpResponse
from app.surveys.services.distribution_service import web_origin
from django.db import transaction, IntegrityError
from django.db.models import Q
from django.contrib.auth import authenticate
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.authtoken.models import Token
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from app.surveys.models import Space, Survey, SurveyRevision, Section, Question, Participant, Submission, Answer, RealTimeResponse, DEIQuestionSet, Membership, SavedReportView
from app.surveys.services.revisions import bump, check_revision, expected_revision, snapshot
from app.surveys.services.tracking import STATES, participants_with_state, state_counts
from app.surveys.services.invite_codes import token_digest
from .serializers import SpaceSerializer, SurveySerializer, SectionSerializer, QuestionSerializer, ParticipantSerializer, SubmissionSerializer, AnswerSerializer, RealTimeResponseSerializer, DEIQuestionSetSerializer
from .access import tenant, editable, audit, allowed_spaces, allowed_surveys, organization_member, permissions_for, require_permission
from .space_members import ManagedSpaceSerializer
from .bulk import selected_campaign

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
    # Second factor: users with a confirmed AdminMFA must also supply a valid
    # TOTP code (mfa_code) or an unused recovery code (mfa_recovery). No token
    # is issued until the factor passes; a missing or wrong code both return
    # 401 mfa_required so the response does not reveal which part failed.
    from app.surveys.models import AdminMFA
    from app.surveys.services import mfa as mfa_service
    mfa = AdminMFA.objects.filter(user=user).first()
    if mfa and mfa.confirmed_at:
        accepted = mfa_service.verify_totp(
            mfa_service.open_secret(mfa.secret), request.data.get('mfa_code'),
            last_used_at=mfa.last_used_at)
        if accepted is not None:
            mfa.last_used_at = mfa_service.step_start(accepted)
            mfa.save(update_fields=['last_used_at'])
        elif not mfa_service.use_recovery_code(mfa, request.data.get('mfa_recovery')):
            return Response({'detail':'mfa_required'}, status=401)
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

    def revision_surveys(self, instance=None, data=None):
        data = data or {}
        found = []
        if isinstance(instance, Survey):
            found.append(instance)
        elif isinstance(instance, Section):
            found.append(instance.survey)
        elif isinstance(instance, Question):
            found.append(instance.section.survey)
        target = data.get('survey') or getattr(data.get('section'), 'survey', None)
        if target is not None:
            found.append(target)
        return list({s.pk: s for s in found if s is not None}.values())

    def lock_revision(self, surveys):
        expected = expected_revision(self.request)
        rows = []
        for survey in sorted(surveys, key=lambda s: s.pk):
            row = allowed_surveys(self.request, True).select_for_update().get(pk=survey.pk)
            editable(row)
            check_revision(row, expected)
            rows.append(row)
        return rows

    @transaction.atomic
    def perform_create(self, serializer):
        for survey in self.revision_surveys(data=serializer.validated_data):
            require_permission(self.request, 'edit_surveys', survey)
        rows = self.lock_revision(self.revision_surveys(data=serializer.validated_data))
        obj = serializer.save()
        for row in rows:
            bump(row)
        audit(self.request, 'create.'+obj._meta.model_name, obj)

    @transaction.atomic
    def perform_update(self, serializer):
        for survey in self.revision_surveys(instance=serializer.instance, data=serializer.validated_data):
            require_permission(self.request, 'edit_surveys', survey)
        rows = self.lock_revision(self.revision_surveys(instance=serializer.instance, data=serializer.validated_data))
        obj = serializer.save()
        for row in rows:
            bump(row)
        audit(self.request, 'update.'+obj._meta.model_name, obj)

    @transaction.atomic
    def perform_destroy(self, instance):
        survey = instance if isinstance(instance, Survey) else getattr(instance, 'survey', None) or instance.section.survey
        require_permission(self.request, 'edit_surveys', survey)
        rows = self.lock_revision([survey]) if isinstance(instance, (Section, Question)) else []
        if rows:
            audit(self.request, 'delete.'+instance._meta.model_name, instance)
            instance.delete()
            bump(rows[0])
            return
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
        if space.evaluations.exists():
            return Response({'detail': 'Workspace has evaluation cycles.'}, status=409)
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
    @action(detail=True, methods=['post'], url_path='participants/campaigns')
    @transaction.atomic
    def create_campaign(self, request, pk=None):
        survey = get_object_or_404(allowed_surveys(request, True).select_for_update(), pk=pk)
        require_permission(request, 'view_identity', survey)
        require_permission(request, 'view_invitations', survey)
        name = request.data.get('name') if isinstance(request.data, dict) else None
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not name.strip().isprintable():
            raise ValidationError({'name': 'Provide a campaign name of up to 100 characters.'})
        name = name.strip()
        if survey.campaigns.filter(name__iexact=name).exists():
            raise ValidationError({'name': 'Campaign already exists.'})
        campaign = survey.campaigns.create(name=name)
        audit(request, 'campaign.create', campaign)
        return Response({'id': campaign.pk, 'name': campaign.name}, status=201)

    @action(detail=True, methods=['post'], url_path='participants/generate-links')
    @transaction.atomic
    def generate_links(self, request, pk=None):
        from app.surveys.services.invite_codes import issue_participant_token
        survey = get_object_or_404(allowed_surveys(request, True).select_for_update(), pk=pk)
        require_permission(request, 'view_identity', survey)
        require_permission(request, 'view_invitations', survey)
        campaign = selected_campaign(request, survey)
        people = list(survey.participants.select_for_update().filter(
            campaign=campaign, token=None, token_digest=None,
            delivery_status='pending', completed_at=None))
        for person in people:
            # New links are digest-only; the raw token is never stored.
            raw = secrets.token_urlsafe(32)
            person.token = None
            person.token_digest = token_digest(raw)
            person.revision = survey.published_revision
        if people:
            Participant.objects.bulk_update(people, ['token', 'token_digest', 'revision'], batch_size=500)
            audit(request, 'campaign.generate_links', campaign or survey)
        return Response({'generated': len(people)})

    @action(detail=True, methods=['get'], url_path='participants/tracking')
    def tracking(self, request, pk=None):
        from django.db.models import Count, Q
        from django.shortcuts import get_object_or_404
        survey = get_object_or_404(allowed_surveys(request), pk=pk)
        require_permission(request, 'view_identity', survey)
        campaign = selected_campaign(request, survey)
        participants = survey.participants.filter(campaign=campaign)
        unlinked = participants.filter(token=None, token_digest=None,
                                       delivery_status='pending', completed_at=None).count()
        conditions = {
            'pending': Q(started_at__isnull=True, completed_at__isnull=True),
            'started': Q(started_at__isnull=False, completed_at__isnull=True),
            'completed': Q(completed_at__isnull=False),
        }
        # Keep legacy status filters; state uses the exclusive participation funnel.
        state = request.query_params.get('state', 'all')
        status = request.query_params.get('status', 'all')
        now = timezone.now()
        search = request.query_params.get('search', '').strip()
        try:
            page = int(request.query_params.get('page', 1))
        except ValueError:
            page = 0
        if not 1 <= page <= 1000000 or len(search) > 320 or status not in ('all', *conditions) or state not in ('all', *STATES):
            raise ValidationError('Invalid tracking filters.')
        totals = participants.aggregate(total=Count('pk'), **{
            key: Count('pk', filter=predicate) for key, predicate in conditions.items()
        })
        participants = participants_with_state(survey, now).filter(campaign=campaign)
        if state != 'all':
            participants = participants.filter(state=state)
        if status != 'all':
            participants = participants.filter(conditions[status])
        if search:
            participants = participants.filter(email__icontains=search)
        start = (page - 1) * 50
        # Raw tokens are never exposed here (A3-3): links are returned only at
        # issuance, rotation or the rotate-confirmed export.
        fields = ['id', 'email', 'received_at', 'started_at', 'first_saved_at', 'completed_at',
                  'declined_at', 'delivery_status', 'sent_at', 'state']
        rows = list(participants.order_by('-pk').values(*fields)[start:start + 50])
        return Response({
            **totals,
            **state_counts(survey, now, campaign=campaign),
            'campaigns': list(survey.campaigns.order_by('name').values('id', 'name')),
            'unlinked': unlinked,
            'count': participants.count(),
            'results': rows,
        }, headers={'Cache-Control': 'private, no-store'})

    @action(detail=True, methods=['post'], throttle_classes=[GenerationThrottle])
    def generate(self, request, pk=None):
        survey = self.get_object()
        tenant(request, True)
        require_permission(request, 'edit_surveys', survey)
        editable(survey)
        from app.surveys.services.generation import diagnose_proposal, generate_proposal
        from .ai_policy import reserve_call
        data = request.data
        brief = data.get('brief') if isinstance(data, dict) and 'brief' in data else data
        result = generate_proposal(
            brief, user_id=request.user.pk, survey_id=survey.pk,
            authorize_call=lambda provider, model, limit: reserve_call(
                survey=survey, user=request.user, operation='draft', provider=provider,
                model=model, output_tokens=limit,
            ),
        )
        if result['status'] != 'ok':
            body = {'status': result['status'], 'error': result['error'], 'brief': result['brief']}
            if result.get('cancelled'):
                body['cancelled'] = True
            return Response(body, status=503)
        existing = list(Question.objects.filter(section__survey=survey).values_list('question_text', flat=True))
        diagnostics = diagnose_proposal(result['proposal'], existing=existing)
        return Response({'proposal': result['proposal'], 'status': 'ok', 'brief': result['brief'], 'diagnostics': diagnostics})

    @action(detail=True, methods=['post'], url_path='generate/alternatives', throttle_classes=[GenerationThrottle])
    def generate_alternatives(self, request, pk=None):
        survey = self.get_object()
        tenant(request, True)
        require_permission(request, 'edit_surveys', survey)
        editable(survey)
        from app.surveys.services.generation import generate_alternatives
        from .ai_policy import reserve_call
        if not isinstance(request.data, dict):
            raise ValidationError('Expected an object.')
        item = request.data.get('item')
        brief = request.data.get('brief')
        if brief is None:
            wording = item.get('question_text') if isinstance(item, dict) and isinstance(item.get('question_text'), str) else ''
            brief = {'objective': wording[:500] or 'Survey question'}
        result = generate_alternatives(
            item, brief, user_id=request.user.pk, survey_id=survey.pk,
            authorize_call=lambda provider, model, limit: reserve_call(
                survey=survey, user=request.user, operation='rewrite', provider=provider,
                model=model, output_tokens=limit,
            ),
        )
        if result['status'] != 'ok':
            return Response(result, status=503)
        return Response(result)

    @action(detail=True, methods=['post'], url_path='generate/cancel')
    def generate_cancel(self, request, pk=None):
        # Cancellation is cooperative: the flag is checked before and after the provider call.
        survey = self.get_object()
        tenant(request, True)
        require_permission(request, 'edit_surveys', survey)
        editable(survey)
        from app.surveys.services.generation import clear_cancel, is_cancelled, request_cancel
        cancel = request.data.get('cancelled', True) if isinstance(request.data, dict) else True
        if cancel:
            request_cancel(request.user.pk, survey.pk)
        else:
            clear_cancel(request.user.pk, survey.pk)
        return Response({'cancelled': is_cancelled(request.user.pk, survey.pk)})

    @action(detail=True, methods=['post'], url_path='apply-generated')
    @transaction.atomic
    def apply_generated(self, request, pk=None):
        tenant(request, True)
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'edit_surveys', survey)
        editable(survey)
        check_revision(survey, expected_revision(request))
        from app.surveys.services.generation import validate_proposal
        if not isinstance(request.data, dict):
            raise ValidationError('Expected a proposal object.')
        if 'proposal' in request.data:
            raw = request.data['proposal']
        else:
            raw = {key: value for key, value in request.data.items() if key != 'expected_revision'}
        if isinstance(raw, list):
            raw = {
                'title': request.data.get('title') or survey.title or 'Generated questions',
                'description': request.data.get('description', ''),
                'sections': [{'title': request.data.get('section_title') or 'Questions', 'questions': raw}],
            }
        elif isinstance(raw, dict) and 'sections' in raw:
            raw = {
                'title': raw.get('title') or survey.title or 'Generated questions',
                'description': raw.get('description', request.data.get('description', '')),
                'sections': raw['sections'],
            }
        proposal = validate_proposal(raw)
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
        bump(survey)
        audit(request, 'apply_generated.survey', survey)
        return Response(self.get_serializer(survey).data, status=201)
    @action(detail=True, methods=['post'], url_path='bulk-questions')
    @transaction.atomic
    def bulk_questions(self, request, pk=None):
        tenant(request, True)
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'edit_surveys', survey)
        editable(survey)
        check_revision(survey, expected_revision(request))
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
        bump(survey)
        audit(request, 'bulk_questions.survey', survey)
        return Response(self.get_serializer(survey).data, status=201)

    @transaction.atomic
    def perform_destroy(self, instance):
        # Serialize deletion with bulk append on the same survey. Refetch after
        # acquiring the lock so the deletion collector sees newly added rows.
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=instance.pk)
        require_permission(self.request, 'edit_surveys', survey)
        editable(survey)
        check_revision(survey, expected_revision(self.request))
        audit(self.request, 'delete.survey', survey)
        survey.delete()

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def move(self, request, pk=None):
        survey = self.get_queryset().select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'edit_surveys', survey)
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
        require_permission(self.request, 'edit_surveys', obj)
        audit(self.request, 'create.survey', obj)
    @transaction.atomic
    def perform_update(self, serializer):
        # A concurrent move must survive a stale editor's full model save.
        serializer.instance = allowed_surveys(self.request, True).select_for_update().get(pk=serializer.instance.pk)
        require_permission(self.request, 'edit_surveys', serializer.instance)
        editable(serializer.instance)
        check_revision(serializer.instance, expected_revision(self.request))
        obj = serializer.save()
        if any(field in serializer.validated_data for field in ('title', 'description', 'settings', 'translations')):
            bump(obj)
        audit(self.request, 'update.survey', obj)
    @action(detail=True, methods=['get', 'post'], url_path='audience-segments')
    def audience_segments(self, request, pk=None):
        from .segments import segments

        return segments(request, pk)

    @action(detail=True, methods=['get', 'patch'], url_path='report-brand')
    @transaction.atomic
    def report_brand(self, request, pk=None):
        from app.surveys.services.report_brand import report_brand, validate_report_brand

        surveys = allowed_surveys(request, request.method == 'PATCH')
        if request.method == 'PATCH':
            surveys = surveys.select_for_update()
        survey = get_object_or_404(surveys, pk=pk)
        require_permission(request, 'view_analytics', survey)
        can_edit = 'edit_surveys' in permissions_for(organization_member(request), survey.space)
        if request.method == 'PATCH':
            require_permission(request, 'edit_surveys', survey)
            survey.settings = {**survey.settings, 'report_brand': validate_report_brand(request.data)}
            survey.save(update_fields=['settings', 'updated_at'])
            audit(request, 'update.report_brand', survey)
        return Response({**report_brand(survey), 'can_edit': can_edit})

    @action(detail=True, methods=['patch'], url_path='embed')
    @transaction.atomic
    def embed(self, request, pk=None):
        from app.surveys.services.embed import validate_embed_origins

        survey = allowed_surveys(request, True).select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'publish_surveys', survey)
        if survey.settings.get('invitation_only'):
            raise ValidationError('Invitation-only surveys cannot be embedded.')
        origins = validate_embed_origins(request.data.get('origins') if isinstance(request.data, dict) else None)
        survey.settings = {**survey.settings, 'embed_origins': origins}
        survey.save(update_fields=['settings', 'updated_at'])
        audit(request, 'update.survey_embed', survey)
        return Response({'origins': origins})

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def publish(self, request, pk=None):
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'publish_surveys', survey)
        editable(survey)
        check_revision(survey, expected_revision(request))
        from app.surveys.services.localization import missing_translations, validate_required_languages
        from app.surveys.services.validation import validate_structure
        validate_structure(survey)
        required_languages = validate_required_languages(survey.settings)
        if required_languages:
            missing, _total = missing_translations(survey, required_languages)
            if missing:
                raise ValidationError({'translations': {'missing': missing}})
        survey.status = 'active'
        survey.published_revision = survey.revision
        survey.save(update_fields=['status','published_revision','updated_at'])
        survey.participants.filter(revision__isnull=True).update(revision=survey.published_revision)
        SurveyRevision.objects.update_or_create(
            survey=survey, number=survey.revision,
            defaults={'published': True, 'snapshot': snapshot(survey), 'created_by_id': str(request.user.pk)},
        )
        audit(request, 'publish.survey', survey)
        return Response(self.get_serializer(survey).data)
    @action(detail=True, methods=['post'])
    @transaction.atomic
    def close(self, request, pk=None):
        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'publish_surveys', survey)
        check_revision(survey, expected_revision(request))
        survey.status = 'closed'
        survey.save(update_fields=['status','updated_at'])
        bump(survey)
        audit(request, 'close.survey', survey)
        return Response(self.get_serializer(survey).data)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def reorder(self, request, pk=None):
        import re
        from app.surveys.services.logic import validate_flow
        from app.surveys.services.validation import questions

        survey = allowed_surveys(self.request, True).select_for_update().get(pk=self.get_object().pk)
        require_permission(request, 'edit_surveys', survey)
        editable(survey)
        check_revision(survey, expected_revision(request))
        data = request.data
        if not isinstance(data, dict):
            raise ValidationError('Expected an object.')
        if set(data) - {'sections', 'questions', 'expected_revision'}:
            raise ValidationError('Only sections and questions may be reordered.')
        section_ids = set(survey.sections.select_for_update().values_list('pk', flat=True))
        question_ids = set(
            Question.objects.select_for_update().filter(section__survey=survey).values_list('pk', flat=True)
        )
        ordered_sections = None
        if 'sections' in data:
            ordered_sections = data['sections']
            if (
                not isinstance(ordered_sections, list)
                or any(isinstance(value, bool) or not isinstance(value, int) for value in ordered_sections)
                or len(ordered_sections) != len(section_ids)
                or set(ordered_sections) != section_ids
            ):
                raise ValidationError({'sections': 'List every section of the survey exactly once.'})
        ordered_questions = None
        if 'questions' in data:
            mapping = data['questions']
            if not isinstance(mapping, dict):
                raise ValidationError({'questions': 'Provide a mapping of section IDs to question IDs.'})
            ordered_questions = {}
            listed = []
            for key, ids in mapping.items():
                if isinstance(key, bool) or not isinstance(key, (int, str)):
                    raise ValidationError({'questions': 'Section keys must be section IDs.'})
                if isinstance(key, str) and not key.isdigit():
                    raise ValidationError({'questions': 'Section keys must be section IDs.'})
                section_id = int(key)
                if section_id not in section_ids or section_id in ordered_questions:
                    raise ValidationError({'questions': 'Section keys must be unique sections of the survey.'})
                if (
                    not isinstance(ids, list)
                    or any(isinstance(value, bool) or not isinstance(value, int) for value in ids)
                ):
                    raise ValidationError({'questions': 'Provide a list of question IDs per section.'})
                ordered_questions[section_id] = ids
                listed.extend(ids)
            if len(listed) != len(question_ids) or set(listed) != question_ids:
                raise ValidationError({'questions': 'List every question of the survey exactly once.'})
        if ordered_sections is None and ordered_questions is None:
            raise ValidationError('Provide sections or questions to reorder.')
        if ordered_sections is not None:
            for index, section_id in enumerate(ordered_sections):
                Section.objects.filter(pk=section_id).update(order=index)
        if ordered_questions is not None:
            for section_id, ids in ordered_questions.items():
                for index, question_id in enumerate(ids):
                    Question.objects.filter(pk=question_id).update(section_id=section_id, order=index)
        ordered = questions(survey)
        validate_flow(ordered)
        seen = set()
        for item in ordered:
            refs = re.findall(r"\{\{(\d+)\}\}", item.question_text + item.question_html)
            jump_targets = item.validation_rules.get("jump_to", {}).values()
            if any(int(ref) not in seen for ref in refs) or any(
                not isinstance(target, (int, str)) or isinstance(target, bool)
                or target in seen or target == item.pk
                for target in jump_targets
            ):
                raise ValidationError("This move would break a question reference.")
            seen.add(item.pk)
        bump(survey)
        audit(request, 'reorder.survey', survey)
        return Response(self.get_serializer(survey).data)

    @action(detail=True, methods=['get'])
    def revisions(self, request, pk=None):
        survey = self.get_object()
        return Response([
            {'number': row.number, 'published': row.published, 'created_at': row.created_at,
             'created_by_id': row.created_by_id, 'is_current': row.number == survey.revision}
            for row in survey.revisions.order_by('-number')
        ])

    @action(detail=True, methods=['get'], url_path=r'revisions/(?P<number>[0-9]+)/diff')
    def revision_diff(self, request, pk=None, number=None):
        from app.surveys.services.revisions import compare_snapshots
        survey = self.get_object()
        revision = get_object_or_404(survey.revisions, number=number)
        return Response(compare_snapshots(revision.snapshot, snapshot(survey)))

    def _restore(self, request, pk, number):
        import copy
        from django.shortcuts import get_object_or_404
        org = tenant(request, True)
        survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
        require_permission(request, 'publish_surveys', survey)
        revision = get_object_or_404(SurveyRevision, survey=survey, number=number)
        data = revision.snapshot
        restored = Survey.objects.create(
            tenant_id=org, space=destination_space(request, survey.space_id),
            created_by_id=str(request.user.pk), title=data.get('title') or survey.title,
            description=data.get('description', ''), settings=data.get('settings', {}),
            translations=data.get('translations', {}),
        )
        remap = {}
        from app.surveys.services.validation import SUPPORTED
        for section in data.get('sections', []):
            new_section = Section.objects.create(
                survey=restored, title=section.get('title', ''), description=section.get('description', ''),
                order=section.get('order', 0), translations=section.get('translations', {}),
            )
            for q in section.get('questions', []):
                # File/voice questions stay disabled (issue #19): revision
                # snapshots are stored data, so re-check the type here too.
                if q.get('question_type') not in SUPPORTED:
                    raise ValidationError(
                        {'questions': f'Unsupported question type: {q.get("question_type")}'})
                options = q.get('options', [])
                new = Question.objects.create(
                    section=new_section, question_text=q.get('question_text', ''),
                    question_html=q.get('question_html', ''), question_type=q.get('question_type', 'text'),
                    is_required=q.get('is_required', False), order=q.get('order', 0), options=options,
                    option_ids=create_option_ids(options), option_translations={},
                    validation_rules=copy.deepcopy(q.get('validation_rules', {})),
                    translations=copy.deepcopy(q.get('translations', {})),
                )
                new.option_translations = remap_option_translations(q.get('option_ids', []), new.option_ids, q.get('option_translations', {}))
                new.save(update_fields=['option_translations'])
                remap[q['id']] = new.id
        for q in Question.objects.filter(section__survey=restored):
            rules = q.validation_rules
            remap_logic(rules, remap)
            q.validation_rules = rules
            q.question_text = remap_question_piping(q.question_text, remap)
            q.question_html = remap_question_piping(q.question_html, remap)
            for fields in q.translations.values():
                for key in fields:
                    fields[key] = remap_question_piping(fields[key], remap)
            q.save()
        # Draft revisions start at 1. Reserve 0 for the immutable copy after ID
        # remapping, so an unchanged restore has no spurious logic/option changes.
        SurveyRevision.objects.create(
            survey=restored, number=0, snapshot=snapshot(restored),
            published=False, created_by_id=str(request.user.pk),
        )
        audit(request, 'restore.survey', restored)
        return Response(self.get_serializer(restored).data, status=201)

    @action(detail=True, methods=['post'], url_path=r'revisions/(?P<number>[0-9]+)/restore')
    @transaction.atomic
    def restore(self, request, pk=None, number=None):
        return self._restore(request, pk, int(number))

    @action(detail=True, methods=['post'], url_path=r'revisions/(?P<number>[0-9]+)/draft')
    @transaction.atomic
    def restore_draft(self, request, pk=None, number=None):
        return self._restore(request, pk, int(number))
    @action(detail=True, methods=['post'])
    @transaction.atomic
    def duplicate(self, request, pk=None):
        source = self.get_object()
        require_permission(request, 'publish_surveys', source)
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
        qrcode.make(f"{web_origin()}/survey/{survey.id}").save(buffer,format='PNG')
        return HttpResponse(buffer.getvalue(),content_type='image/png')
    @action(detail=True, methods=['get'])
    def analytics(self, request, pk=None):
        from app.surveys.services.reports import analytics
        survey = self.get_object()
        require_permission(request, 'view_analytics', survey)
        return Response(analytics(survey, request.query_params))
    @action(detail=True, methods=['get'], url_path='analytics/comparison')
    def analytics_compare(self, request, pk=None):
        from app.surveys.services.analytics_comparison import analytics_comparison
        survey = self.get_object()
        require_permission(request, 'view_analytics', survey)
        return Response(analytics_comparison(survey), headers={'Cache-Control': 'private, no-store'})
    @action(detail=True, methods=['get'], url_path='export')
    def export_data(self, request, pk=None):
        from app.surveys.services.reports import export
        survey = self.get_object()
        require_permission(request, 'export', survey)
        audit(request, 'export.data', survey)
        return export(survey, request.query_params)
    @action(detail=True, methods=['get'], url_path='metrics/export')
    def metrics_export(self, request, pk=None):
        from app.surveys.services.reports import metrics_export
        survey = self.get_object()
        require_permission(request, 'export', survey)
        audit(request, 'export.metrics', survey)
        return metrics_export(survey, request.query_params)
    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        from app.surveys.models import AuditEvent
        survey = self.get_object()
        return Response(list(AuditEvent.objects.filter(tenant_id=survey.tenant_id,detail__survey_id=survey.id).order_by('-created_at').values('id','action','created_at','detail')[:100]))
    @action(detail=True, methods=['get'])
    def statistics(self, request, pk=None):
        survey = self.get_object()
        require_permission(request, 'view_analytics', survey)
        count = survey.participants.count()
        completed = survey.participants.filter(completed_at__isnull=False).count()
        partial = survey.response_sessions.filter(status='partial', is_test=False, expires_at__gt=timezone.now()).count()
        return Response({'total_participants':count,'completed':completed,'pending':count-completed,'submissions':survey.submissions.count(),'completion_rate':100*completed/count if count else 0,'partial':partial})

    @action(detail=True, methods=['get'])
    def funnel(self, request, pk=None):
        from app.surveys.services.reports import funnel
        survey = self.get_object()
        require_permission(request, 'view_analytics', survey)
        return Response(funnel(survey, request.query_params))

    # --- Response explorer (issue #16) -------------------------------------
    # Read-scoped through get_queryset: anyone who can read the survey
    # (including viewers) may browse responses when they hold view_responses.
    def _can_see_participants(self, request, survey):
        from .access import has_permission
        try:
            return has_permission(request, 'view_identity', survey)
        except PermissionDenied:
            return False

    @action(detail=True, methods=['get'], url_path='responses')
    def responses(self, request, pk=None):
        from app.surveys.services.reports import responses_page
        survey = self.get_object()
        require_permission(request, 'view_responses', survey)
        can_see = self._can_see_participants(request, survey)
        return Response(responses_page(survey, request.query_params, can_see))

    @action(detail=True, methods=['get'], url_path=r'responses/(?P<submission_id>[0-9]+)')
    def response_detail(self, request, pk=None, submission_id=None):
        from app.surveys.services.reports import response_detail
        survey = self.get_object()
        require_permission(request, 'view_responses', survey)
        can_see = self._can_see_participants(request, survey)
        data = response_detail(survey, int(submission_id), can_see)
        if data is None:
            return Response({'detail': 'Response not found.'}, status=404)
        return Response(data)

    @action(detail=True, methods=['get'], url_path='responses/export')
    def responses_export(self, request, pk=None):
        from app.surveys.services.reports import responses_export
        survey = self.get_object()
        require_permission(request, 'export', survey)
        audit(request, 'export.responses', survey)
        return responses_export(survey, request.query_params)

    @action(detail=True, methods=['get'], url_path='cross-tab')
    def cross_tab(self, request, pk=None):
        from app.surveys.services.reports import cross_tab
        survey = self.get_object()
        require_permission(request, 'view_analytics', survey)
        return Response(cross_tab(survey, request.query_params))

    @action(detail=True, methods=['get', 'put'], url_path='quota')
    @transaction.atomic
    def quota(self, request, pk=None):
        """B-5: read or configure the survey's response quota."""
        from app.surveys.models import SurveyQuota
        from app.surveys.services.quotas import quota_for
        survey = self.get_object()
        if request.method == 'GET':
            quota = quota_for(survey)
            if quota is None:
                return Response({'limit': None})
            return Response({
                'limit': quota.limit, 'reserved': quota.reserved,
                'completed': quota.completed,
                'reservation_ttl_seconds': quota.reservation_ttl_seconds,
            })
        if not isinstance(request.data, dict):
            raise ValidationError('Expected an object.')
        tenant(request, True)
        survey = get_object_or_404(allowed_surveys(request, True).select_for_update(), pk=survey.pk)
        require_permission(request, 'publish_surveys', survey)
        if 'limit' not in request.data:
            raise ValidationError({'limit': 'Provide an integer between 1 and 1000000, or null to remove the quota.'})
        limit = request.data.get('limit')
        ttl = request.data.get('reservation_ttl_seconds', 300)
        if limit is None:
            existing = quota_for(survey)
            if existing is not None:
                audit(request, 'update.quota', existing)
                existing.delete()
            return Response({'limit': None})
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000000:
            raise ValidationError({'limit': 'Provide an integer between 1 and 1000000, or null to remove the quota.'})
        if isinstance(ttl, bool) or not isinstance(ttl, int) or not 30 <= ttl <= 3600:
            raise ValidationError({'reservation_ttl_seconds': 'The reservation TTL must be between 30 and 3600 seconds.'})
        quota = quota_for(survey)
        if quota is not None and limit < quota.completed:
            raise ValidationError({'limit': 'The limit cannot be lower than the completed response count.'})
        quota, _ = SurveyQuota.objects.update_or_create(
            survey=survey, defaults={'limit': limit, 'reservation_ttl_seconds': ttl},
        )
        audit(request, 'update.quota', quota)
        return Response({
            'limit': quota.limit, 'reserved': quota.reserved,
            'completed': quota.completed,
            'reservation_ttl_seconds': quota.reservation_ttl_seconds,
        })

    @action(detail=True, methods=['get'], url_path='quality-flags')
    def quality_flags(self, request, pk=None):
        """X-3: review-only response quality flags, paginated."""
        from app.surveys.models import QualityFlag
        survey = self.get_object()
        require_permission(request, 'view_responses', survey)
        status = request.query_params.get('status', 'open')
        if status not in ('open', 'confirmed', 'dismissed', 'removed_response', 'all'):
            raise ValidationError({'status': 'Invalid status filter.'})
        try:
            page = int(request.query_params.get('page', 1))
        except ValueError:
            page = 0
        if not 1 <= page <= 1000000:
            raise ValidationError({'page': 'Page must be at least 1.'})
        flags = QualityFlag.objects.filter(submission__survey=survey)
        if status != 'all':
            flags = flags.filter(status=status)
        total = flags.count()
        start = (page - 1) * 50
        rows = list(flags.select_related('submission', 'resolved_by').order_by('-created_at', '-pk')[start:start + 50])
        return Response({
            'count': total,
            'results': [{
                'id': flag.pk,
                'submission': flag.submission_id,
                'response_id': str(flag.submission.response_id) if flag.submission.response_id else None,
                'flag_type': flag.flag_type,
                'reason': flag.reason,
                'score': flag.score,
                'status': flag.status,
                'resolved_by': flag.resolved_by.username if flag.resolved_by else None,
                'resolved_at': flag.resolved_at.isoformat() if flag.resolved_at else None,
                'created_at': flag.created_at.isoformat(),
            } for flag in rows],
        })

    @action(detail=True, methods=['post'], url_path=r'quality-flags/(?P<flag_id>[0-9]+)/resolve')
    @transaction.atomic
    def quality_flag_resolve(self, request, pk=None, flag_id=None):
        """X-3: confirm or dismiss a flag, or remove the flagged response."""
        from app.surveys.models import QualityFlag
        survey = self.get_object()
        require_permission(request, 'view_responses', survey)
        if not isinstance(request.data, dict):
            raise ValidationError('Expected an object.')
        status = request.data.get('status')
        note = request.data.get('note', '')
        if status not in ('confirmed', 'dismissed', 'removed_response'):
            raise ValidationError({'status': 'status must be confirmed, dismissed or removed_response.'})
        if note is not None and not isinstance(note, str):
            raise ValidationError({'note': 'Note must be text.'})
        if note:
            note = note[:500]
        flag = get_object_or_404(QualityFlag.objects.select_for_update(), pk=int(flag_id), submission__survey=survey)
        flag.status = status
        if note:
            flag.reason = (flag.reason + '\n' if flag.reason else '') + note
        flag.resolved_by = request.user
        flag.resolved_at = timezone.now()
        if status == 'removed_response':
            # Deleting a response is a write operation and is audited. The
            # flag is marked resolved first; deleting the submission then
            # cascades the flag away with it.
            tenant(request, True)
            if not allowed_surveys(request, True).filter(pk=survey.pk).exists():
                return Response({'detail': 'This role is read only.'}, status=403)
            flag.save(update_fields=['status', 'reason', 'resolved_by', 'resolved_at'])
            audit(request, 'remove.response', flag.submission)
            audit(request, 'resolve.quality_flag', flag)
            flag.submission.delete()
        else:
            flag.save(update_fields=['status', 'reason', 'resolved_by', 'resolved_at'])
            audit(request, 'resolve.quality_flag', flag)
        return Response({
            'id': flag.pk, 'status': flag.status,
            'resolved_by': flag.resolved_by.username if flag.resolved_by else None,
            'resolved_at': flag.resolved_at.isoformat(),
        })
        return Response({
            'id': flag.pk, 'status': flag.status,
            'resolved_by': flag.resolved_by.username if flag.resolved_by else None,
            'resolved_at': flag.resolved_at.isoformat(),
        })

    @action(detail=True, methods=['get', 'post'], url_path='views')
    def views(self, request, pk=None):
        from app.surveys.models import SavedReportView
        from app.surveys.services.reports import parse_filters
        from django.db import IntegrityError
        from .access import allowed_surveys, organization_member
        survey = self.get_object()
        if request.method == 'GET':
            visible = visible_saved_views(request, survey).order_by('name', 'id')
            return Response([saved_view_payload(view) for view in visible])
        if not allowed_surveys(request, True).filter(pk=survey.pk).exists():
            return Response({'detail': 'This role is read only.'}, status=403)
        if not isinstance(request.data, dict):
            raise ValidationError('Expected an object.')
        name = request.data.get('name')
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValidationError({'name': 'Provide a name of 1 to 120 characters.'})
        filters = parse_filters(survey, request.data.get('filters') or {})
        columns = request.data.get('columns', [])
        if not isinstance(columns, list) or any(not isinstance(column, str) for column in columns):
            raise ValidationError({'columns': 'Columns must be an array of strings.'})
        shared = request.data.get('shared', False)
        if not isinstance(shared, bool):
            raise ValidationError({'shared': 'Shared must be true or false.'})
        if SavedReportView.objects.filter(survey=survey, name=name.strip()).exists():
            return Response({'name': 'A saved view with this name already exists.'}, status=409)
        try:
            with transaction.atomic():
                view = SavedReportView.objects.create(
                    survey=survey, tenant_id=survey.tenant_id, name=name.strip(),
                    filters=filters, columns=columns, shared=shared,
                    created_by_id=str(request.user.pk),
                )
        except IntegrityError:
            return Response({'name': 'A saved view with this name already exists.'}, status=409)
        audit(request, 'create.saved_report_view', view)
        return Response(saved_view_payload(view), status=201)

    # --- Audited owner assignment (A1-3) -------------------------------------

    @action(detail=False, methods=['get'], url_path='unowned')
    def unowned(self, request):
        from . import ownership as ownership_api
        return ownership_api.unowned_list(request)

    @action(detail=True, methods=['get'], url_path='owner-candidates')
    def owner_candidates(self, request, pk=None):
        from . import ownership as ownership_api
        return ownership_api.candidates(request, pk)

    @action(detail=True, methods=['post', 'get'], url_path='ownership/preview')
    def ownership_preview(self, request, pk=None):
        from . import ownership as ownership_api
        return ownership_api.preview(request, pk)

    @action(detail=True, methods=['post'], url_path='ownership/commit')
    @transaction.atomic
    def ownership_commit(self, request, pk=None):
        from . import ownership as ownership_api
        return ownership_api.commit(request, pk)


def visible_saved_views(request, survey):
    """Saved views of a survey visible to the caller (shared, own, or any for admins)."""
    from app.surveys.models import SavedReportView
    from .access import organization_member
    queryset = SavedReportView.objects.filter(survey=survey, tenant_id=survey.tenant_id)
    try:
        role = organization_member(request).role
    except Exception:
        role = None
    if role == 'admin':
        return queryset
    return queryset.filter(shared=True) | queryset.filter(created_by_id=str(request.user.pk))


def saved_view_payload(view):
    return {
        'id': view.id,
        'name': view.name,
        'filters': view.filters,
        'columns': view.columns,
        'shared': view.shared,
        'created_by_id': view.created_by_id,
        'created_at': view.created_at.isoformat(),
        'updated_at': view.updated_at.isoformat(),
    }


class SavedReportViewViewSet(ScopedViewSet):
    """``/api/v1/survey/views/{id}/`` — owner or tenant admin may change/delete."""

    queryset = SavedReportView.objects.all()
    serializer_class = None
    tenant_path = 'survey__tenant_id'
    http_method_names = ['get', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.method in ('GET', 'HEAD', 'OPTIONS'):
            from .access import organization_member
            role = organization_member(self.request).role
            if role != 'admin':
                qs = qs.filter(shared=True) | qs.filter(created_by_id=str(self.request.user.pk))
        return qs

    def _writable(self, request, view):
        from .access import organization_member
        is_admin = organization_member(request).role == 'admin'
        is_owner = view.created_by_id == str(request.user.pk)
        return is_owner or is_admin

    def retrieve(self, request, *args, **kwargs):
        return Response(saved_view_payload(self.get_object()))

    def partial_update(self, request, *args, **kwargs):
        from app.surveys.services.reports import parse_filters
        from django.db import IntegrityError
        view = self.get_object()
        if not self._writable(request, view):
            return Response({'detail': 'Only the owner or an administrator may change this view.'}, status=403)
        if not isinstance(request.data, dict):
            raise ValidationError('Expected an object.')
        if 'name' in request.data:
            name = request.data['name']
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
                raise ValidationError({'name': 'Provide a name of 1 to 120 characters.'})
            view.name = name.strip()
        if 'filters' in request.data:
            view.filters = parse_filters(view.survey, request.data['filters'] or {})
        if 'columns' in request.data:
            columns = request.data['columns']
            if not isinstance(columns, list) or any(not isinstance(column, str) for column in columns):
                raise ValidationError({'columns': 'Columns must be an array of strings.'})
            view.columns = columns
        if 'shared' in request.data:
            if not isinstance(request.data['shared'], bool):
                raise ValidationError({'shared': 'Shared must be true or false.'})
            view.shared = request.data['shared']
        if SavedReportView.objects.filter(survey_id=view.survey_id, name=view.name).exclude(pk=view.pk).exists():
            return Response({'name': 'A saved view with this name already exists.'}, status=409)
        try:
            with transaction.atomic():
                view.save()
        except IntegrityError:
            return Response({'name': 'A saved view with this name already exists.'}, status=409)
        audit(request, 'update.saved_report_view', view)
        return Response(saved_view_payload(view))

    def destroy(self, request, *args, **kwargs):
        view = self.get_object()
        if not self._writable(request, view):
            return Response({'detail': 'Only the owner or an administrator may delete this view.'}, status=403)
        audit(request, 'delete.saved_report_view', view)
        view.delete()
        return Response(status=204)

class SectionViewSet(ScopedViewSet):
    queryset = Section.objects.all()
    serializer_class = SectionSerializer

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def duplicate(self, request, pk=None):
        source = self.get_object()
        survey = allowed_surveys(request, True).select_for_update().get(pk=source.survey_id)
        editable(survey)
        check_revision(survey, expected_revision(request))
        copied = Section.objects.create(survey=survey,title=source.title+' (copy)',description=source.description,order=source.order+1, translations=source.translations)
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
        bump(survey)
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
        check_revision(survey, expected_revision(request))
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
            bump(survey)
        return Response({"section": section.pk})

class ParticipantViewSet(ScopedViewSet):
    queryset = Participant.objects.all()
    serializer_class = ParticipantSerializer

    def _permitted_survey_ids(self, surveys, member):
        return [
            survey.pk for survey in surveys
            if 'view_identity' in permissions_for(member, survey.space if survey.space_id else None)
        ]

    def get_queryset(self):
        # Invitation tokens must never be readable by report-only members.
        qs = super().get_queryset()
        member = organization_member(self.request)
        return qs.filter(survey_id__in=self._permitted_survey_ids(allowed_surveys(self.request), member))

    def list(self, request, *args, **kwargs):
        survey_id = request.query_params.get('survey')
        if survey_id not in (None, ''):
            if not str(survey_id).isdigit():
                raise ValidationError({'survey': 'Invalid survey.'})
            survey = get_object_or_404(allowed_surveys(request), pk=int(survey_id))
            require_permission(request, 'view_identity', survey)
        else:
            member = organization_member(request)
            surveys = allowed_surveys(request)
            if surveys.exists() and not self._permitted_survey_ids(surveys, member):
                raise PermissionDenied('You do not have permission to perform this action.')
        return super().list(request, *args, **kwargs)

    def perform_destroy(self, instance):
        require_permission(self.request, 'view_invitations', instance.survey)
        super().perform_destroy(instance)

    @transaction.atomic
    def perform_create(self, serializer):
        survey = get_object_or_404(allowed_surveys(self.request, True).select_for_update(),
                                   pk=serializer.validated_data['survey'].pk)
        if survey.tenant_id != tenant(self.request, True):
            raise ValidationError('Invalid survey.')
        require_permission(self.request, 'view_identity', survey)
        require_permission(self.request, 'view_invitations', survey)
        campaign = selected_campaign(self.request, survey)
        if survey.participants.filter(campaign=campaign, email__iexact=serializer.validated_data['email']).exists():
            raise ValidationError({'email': 'Already invited in this campaign.'})
        serializer.save(token=None,
                        token_digest=None if campaign else token_digest(secrets.token_urlsafe(32)),
                        campaign=campaign, revision=survey.published_revision)
    def perform_update(self, serializer):
        survey = serializer.validated_data.get('survey', self.get_object().survey)
        if survey.pk != serializer.instance.survey_id:
            raise ValidationError('Invitations cannot be moved between surveys.')
        if survey.tenant_id != tenant(self.request, True):
            raise ValidationError('Invalid survey.')
        require_permission(self.request, 'view_identity', survey)
        require_permission(self.request, 'view_invitations', survey)
        if 'email' in serializer.validated_data and survey.participants.filter(
                campaign=serializer.instance.campaign, email__iexact=serializer.validated_data['email']
        ).exclude(pk=serializer.instance.pk).exists():
            raise ValidationError({'email': 'Already invited in this campaign.'})
        serializer.save()

    @action(detail=True, methods=['post'])
    def send_invitation(self, request, pk=None):
        from app.surveys.services.distribution_service import DistributionService
        participant = self.get_object()
        require_permission(request, 'view_invitations', participant.survey)
        if participant.survey.status != 'active': raise ValidationError('Publish the survey before inviting respondents.')
        web_origin()
        if participant.delivery_status in ('bounced', 'complained'):
            raise ValidationError('This address bounced or filed a complaint; it is excluded from delivery.')
        claimed = Participant.objects.filter(
            pk=participant.pk, declined_at=None, completed_at=None, sent_at=None, delivery_status__in=["pending", "failed"]
        ).filter(Q(token__isnull=False) | Q(token_digest__isnull=False)).update(delivery_status="sending")
        if not claimed:
            raise ValidationError("This invitation is already queued, sent or unavailable.")
        participant.delivery_status = "sending"
        # Synchronous by contract: the response returns the personal link, so
        # this path sends inline; queued invitations go through the outbox.
        link = DistributionService().invite(participant)
        return Response({'survey_link':link,'status':participant.delivery_status,'error':participant.delivery_error},status=200 if participant.delivery_status in ('sent','test_transport') else 502)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def rotate(self, request, pk=None):
        """Re-issue the personal link; the raw token is returned exactly once."""
        from app.surveys.services.distribution_service import DistributionService
        from app.surveys.services.invite_codes import rotate_participant
        participant = self.get_object()
        survey = participant.survey
        require_permission(request, 'view_invitations', survey)
        if survey.tenant_id != tenant(request, True):
            raise ValidationError('Invalid survey.')
        person = Participant.objects.select_for_update().select_related('survey').get(pk=participant.pk)
        raw = rotate_participant(person)
        link = DistributionService().generate_survey_link(person, raw)
        audit(request, 'rotate.participant', person)
        return Response({'link': link})

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def revoke(self, request, pk=None):
        """Revoke the invitation; its link stops working immediately."""
        participant = self.get_object()
        survey = participant.survey
        require_permission(request, 'view_invitations', survey)
        if survey.tenant_id != tenant(request, True):
            raise ValidationError('Invalid survey.')
        Participant.objects.select_for_update().filter(pk=participant.pk).update(
            revoked_at=timezone.now(), token=None, token_digest=None, delivery_status='revoked')
        audit(request, 'revoke.participant', participant)
        return Response(status=204)

class ResponseScopedViewSet(ScopedViewSet):
    http_method_names = ['get', 'head', 'options']
    response_permission = 'view_responses'
    response_survey_filter = 'survey_id__in'

    def _permitted_survey_ids(self, surveys, member):
        return [
            survey.pk for survey in surveys
            if self.response_permission in permissions_for(member, survey.space if survey.space_id else None)
        ]

    def _check_list_permission(self, request):
        survey_id = request.query_params.get('survey')
        if survey_id not in (None, ''):
            if not str(survey_id).isdigit():
                raise ValidationError({'survey': 'Invalid survey.'})
            survey = get_object_or_404(allowed_surveys(request), pk=int(survey_id))
            require_permission(request, self.response_permission, survey)
            return
        submission_id = request.query_params.get('submission')
        if submission_id not in (None, ''):
            if not str(submission_id).isdigit():
                raise ValidationError({'submission': 'Invalid submission.'})
            submission = get_object_or_404(Submission, pk=int(submission_id), survey__in=allowed_surveys(request))
            require_permission(request, self.response_permission, submission.survey)
            return
        member = organization_member(request)
        surveys = allowed_surveys(request)
        if surveys.exists() and not self._permitted_survey_ids(surveys, member):
            raise PermissionDenied('You do not have permission to perform this action.')

    def list(self, request, *args, **kwargs):
        self._check_list_permission(request)
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        member = organization_member(self.request)
        permitted = self._permitted_survey_ids(allowed_surveys(self.request), member)
        return qs.filter(**{self.response_survey_filter: permitted})


class SubmissionViewSet(ResponseScopedViewSet):
    queryset = Submission.objects.all()
    serializer_class = SubmissionSerializer

class AnswerViewSet(ResponseScopedViewSet):
    queryset = Answer.objects.all()
    serializer_class = AnswerSerializer
    tenant_path = 'submission__survey__tenant_id'
    response_survey_filter = 'submission__survey_id__in'

    def get_queryset(self):
        qs = super().get_queryset()
        survey_id = self.request.query_params.get('survey')
        if survey_id not in (None, '') and str(survey_id).isdigit():
            qs = qs.filter(submission__survey_id=int(survey_id))
        return qs

class RealTimeResponseViewSet(ScopedViewSet):
    queryset = RealTimeResponse.objects.all()
    serializer_class = RealTimeResponseSerializer
    http_method_names = ['get','head','options']

class DEIQuestionSetViewSet(ScopedViewSet):
    queryset = DEIQuestionSet.objects.all()
    serializer_class = DEIQuestionSetSerializer
    http_method_names = ['get','head','options']
