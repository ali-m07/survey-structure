from app.surveys.services.logic import remap_logic
from app.surveys.services.rich_content import sanitize_question_html, remap_question_piping
from app.surveys.services.choices import option_ids as create_option_ids, remap_option_translations
import secrets
from django.contrib.auth.models import User
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, ValidationError
from app.surveys.models import Survey, Section, Question, SurveyTemplate, Membership, Webhook
from .access import tenant, allowed_surveys, organization_member, audit
from .serializers import SurveySerializer

def admin(request):
    org=tenant(request,True)
    if not Membership.objects.filter(user=request.user,tenant_id=org,role='admin').exists(): raise PermissionDenied('Administrator role required.')
    return org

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
    for section in data['sections']:
        new_section=Section.objects.create(survey=survey,title=section['title'],description=section.get('description',''),order=section['order'], translations=section.get("translations", {}))
        for q in section['questions']:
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

@api_view(['GET','POST'])
@transaction.atomic
def members(request):
    org=tenant(request) if request.method=='GET' else admin(request)
    if request.method=='GET': return Response(list(Membership.objects.filter(tenant_id=org).values('id','user__username','role')))
    username=request.data.get('username');role=request.data.get('role','editor')
    if role not in ('admin','editor','viewer'): raise ValidationError('Invalid role.')
    user=get_object_or_404(User,username=username)
    current=Membership.objects.filter(user=user,tenant_id=org).first()
    if current and current.role=='admin' and role!='admin' and Membership.objects.filter(tenant_id=org,role='admin').count()<=1: raise ValidationError('Cannot demote the last administrator.')
    obj,_=Membership.objects.update_or_create(user=user,tenant_id=org,defaults={'role':role})
    audit(request, 'assign.membership.' + role, obj)
    return Response({'id':obj.id,'username':user.username,'role':role},status=201)

@api_view(['DELETE'])
@transaction.atomic
def member_detail(request,pk):
    org=admin(request);obj=get_object_or_404(Membership,pk=pk,tenant_id=org)
    if obj.role=='admin' and Membership.objects.filter(tenant_id=org,role='admin').count()<=1: raise ValidationError('Cannot remove the last administrator.')
    audit(request, 'remove.membership', obj)
    obj.delete();return Response(status=204)

@api_view(['GET','POST'])
def webhooks(request,pk):
    org=admin(request) if request.method=='POST' else tenant(request)
    survey=get_object_or_404(allowed_surveys(request), pk=pk)
    if request.method=='GET':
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
    org=admin(request);obj=get_object_or_404(Webhook,pk=pk,survey__tenant_id=org)
    if request.method=='DELETE': obj.delete();return Response(status=204)
    if request.method=='POST':
        from app.surveys.services.webhooks import process_due
        process_due(limit=100, webhook=obj)
    return Response(list(obj.deliveries.order_by('-created_at').values('id','submission_id','status','attempts','error','created_at','delivered_at')[:100]))
