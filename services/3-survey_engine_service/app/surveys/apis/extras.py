from app.surveys.services.logic import remap_logic
from app.surveys.services.rich_content import sanitize_question_html, remap_question_piping
from app.surveys.services.choices import option_ids as create_option_ids, remap_option_translations
import secrets
from django.contrib.auth.models import User
from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, ValidationError
from app.surveys.models import Survey, Section, Question, SurveyTemplate, Membership, Webhook, AuditEvent, AdminMFA
from .access import tenant, allowed_surveys, organization_member, audit, permissions_for, require_permission, require_org_permission, validate_permissions
from .serializers import SurveySerializer

def admin(request):
    member = require_org_permission(request, 'manage_members')
    if getattr(settings, 'MFA_REQUIRED_FOR_ADMINS', False):
        mfa = AdminMFA.objects.filter(user=request.user, confirmed_at__isnull=False).exists()
        if not mfa:
            raise PermissionDenied('Administrators must enable two-factor authentication before managing members.')
    return member.tenant_id

@api_view(['GET','POST'])
def templates(request):
    org=tenant(request,request.method=='POST')
    if request.method == 'GET':
        is_admin = organization_member(request).role == 'admin'
        visible = set(allowed_surveys(request).values_list('pk', flat=True))
        return Response([{k: row[k] for k in ('id', 'name', 'created_at')}
                         for row in SurveyTemplate.objects.filter(tenant_id=org).values('id','name','created_at','structure')
                         if row['structure'].get('id') in visible or is_admin])
    survey=get_object_or_404(allowed_surveys(request, True), pk=request.data.get('survey'))
    obj=SurveyTemplate.objects.create(tenant_id=org,name=request.data.get('name') or survey.title,structure=SurveySerializer(survey).data)
    return Response({'id':obj.id,'name':obj.name},status=201)

@api_view(['POST'])
@transaction.atomic
def use_template(request,pk):
    org=tenant(request,True);template=get_object_or_404(SurveyTemplate,pk=pk,tenant_id=org);data=template.structure
    source = allowed_surveys(request, True).select_for_update().filter(pk=data.get('id')).first()
    if not source and organization_member(request).role != 'admin':
        raise PermissionDenied('Template source unavailable.')
    space = source.space_id if source else None
    survey=Survey.objects.create(tenant_id=org,space_id=space,title=request.data.get('title') or template.name,description=data.get('description',''),settings=data.get('settings',{}),created_by_id=str(request.user.id))
    survey.translations = data.get("translations", {})
    survey.save(update_fields=["translations"])
    remap={}
    from app.surveys.services.validation import SUPPORTED
    for section in data['sections']:
        new_section=Section.objects.create(survey=survey,title=section['title'],description=section.get('description',''),order=section['order'], translations=section.get("translations", {}))
        for q in section['questions']:
            # File/voice questions stay disabled (issue #19): template
            # structures are stored data, so re-check the type here too.
            if q.get('question_type') not in SUPPORTED:
                raise ValidationError({'questions': f'Unsupported question type: {q.get("question_type")}'})
            new=Question.objects.create(section=new_section,question_html=sanitize_question_html(q.get('question_html', '')),option_ids=create_option_ids(q.get('options', [])),**{k:q[k] for k in ('question_text','question_type','is_required','order','options','validation_rules')},option_translations=q.get('option_translations',{}));remap[q['id']]=new.id
            new.option_translations = remap_option_translations(q.get('option_ids', []), new.option_ids, q.get('option_translations', {}))
            new.translations = q.get("translations", {})
            new.save(update_fields=["option_translations", "translations"])
    for q in Question.objects.filter(section__survey=survey):
        rules=q.validation_rules
        remap_logic(rules, remap)
        q.question_text=remap_question_piping(q.question_text, remap)
        q.question_html=remap_question_piping(q.question_html, remap)
        for fields in q.translations.values():
            for key in fields:
                fields[key] = remap_question_piping(fields[key], remap)
        q.validation_rules=rules;q.save()
    return Response(SurveySerializer(survey,context={'request':request}).data,status=201)

def _membership_payload(obj):
    return {
        'id': obj.id,
        'username': obj.user.username,
        'user__username': obj.user.username,
        'role': obj.role,
        'permissions': obj.permissions or {},
        'effective_permissions': sorted(permissions_for(obj)),
    }


@api_view(['GET','POST'])
@transaction.atomic
def members(request):
    if request.method == 'GET':
        org = tenant(request)
        rows = Membership.objects.filter(tenant_id=org).select_related('user').order_by('id')
        return Response([_membership_payload(row) for row in rows])
    org = admin(request)
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    username=request.data.get('username');role=request.data.get('role','editor')
    if role not in ('admin','editor','viewer'): raise ValidationError('Invalid role.')
    permissions = validate_permissions(request.data['permissions']) if 'permissions' in request.data else None
    user=get_object_or_404(User,username=username)
    current=Membership.objects.filter(user=user,tenant_id=org).first()
    if current and current.role=='admin' and role!='admin' and Membership.objects.filter(tenant_id=org,role='admin').count()<=1: raise ValidationError('Cannot demote the last administrator.')
    defaults = {'role': role}
    if permissions is not None:
        defaults['permissions'] = permissions
    obj,_=Membership.objects.update_or_create(user=user,tenant_id=org,defaults=defaults)
    audit(request, 'assign.membership.' + role, obj)
    return Response(_membership_payload(obj),status=201)


@api_view(['DELETE'])
@transaction.atomic
def member_detail(request,pk):
    org=admin(request);obj=get_object_or_404(Membership,pk=pk,tenant_id=org)
    if obj.role=='admin' and Membership.objects.filter(tenant_id=org,role='admin').count()<=1: raise ValidationError('Cannot remove the last administrator.')
    audit(request, 'remove.membership', obj)
    obj.delete();return Response(status=204)


@api_view(['POST'])
@transaction.atomic
def member_permissions(request, pk):
    org = admin(request)
    obj = get_object_or_404(Membership.objects.select_related('user').select_for_update(), pk=pk, tenant_id=org)
    if not isinstance(request.data, dict) or 'permissions' not in request.data:
        raise ValidationError({'permissions': 'Provide a permissions object.'})
    permissions = validate_permissions(request.data['permissions'])
    before = permissions_for(obj)
    obj.permissions = permissions
    obj.save(update_fields=['permissions'])
    after = permissions_for(obj)
    changed = sorted(key for key in set(before) | set(after) if (key in before) != (key in after))
    AuditEvent.objects.create(
        tenant_id=org, user=request.user, action='update.membership_permissions',
        object_id=str(obj.pk),
        detail={'model': 'membership', 'user_id': obj.user_id, 'role': obj.role,
                'changed': changed, 'permissions': permissions},
    )
    return Response(_membership_payload(obj))


@api_view(['GET','POST'])
def webhooks(request,pk):
    write = request.method == 'POST'
    if write:
        tenant(request, True)
        survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
        require_permission(request, 'manage_integrations', survey)
    else:
        tenant(request)
        survey = get_object_or_404(allowed_surveys(request), pk=pk)
        from .webhooks import webhook_payload
        return Response([webhook_payload(hook) for hook in survey.webhooks.order_by('id')])
    from app.surveys.services.webhooks import validate_url
    from app.surveys.models import Webhook as WebhookModel
    url=request.data.get('url');validate_url(url)
    event_types=request.data.get('event_types', [])
    allowed_types={'response.completed','webhook.test'}
    if not isinstance(event_types, list) or any(not isinstance(item, str) or item not in allowed_types for item in event_types):
        raise ValidationError({'event_types':'Unknown event type.'})
    obj=Webhook.objects.create(survey=survey,url=url,secret=secrets.token_hex(32),event_types=event_types)
    audit(request, 'create.webhook', obj)
    return Response({'id':obj.id,'url':obj.url,'enabled':True,'secret':obj.secret,'event_types':obj.event_types,'masked_secret':obj.masked_secret()},status=201)


@api_view(['GET','POST','DELETE'])
def webhook_detail(request,pk):
    if request.method == 'GET':
        org = admin(request)
        obj = get_object_or_404(Webhook, pk=pk, survey__tenant_id=org)
    else:
        member = organization_member(request)
        obj = get_object_or_404(Webhook.objects.select_related('survey'), pk=pk, survey__tenant_id=member.tenant_id)
        if not allowed_surveys(request).filter(pk=obj.survey_id).exists():
            raise PermissionDenied('You do not have permission to perform this action.')
        require_permission(request, 'manage_integrations', obj.survey)
    if request.method=='DELETE': obj.delete();return Response(status=204)
    if request.method=='POST':
        from app.surveys.services.webhooks import process_due
        process_due(limit=100, webhook=obj)
    return Response(list(obj.deliveries.order_by('-created_at').values('id','submission_id','status','attempts','error','created_at','delivered_at')[:100]))
