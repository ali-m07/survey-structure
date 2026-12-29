from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db.models import F, Q, Value
from app.surveys.models import Membership, AuditEvent, Space, Survey

def organization_member(request, write=False):
    memberships = Membership.objects.filter(user=request.user)
    selected = request.headers.get('X-Tenant-ID') or request.query_params.get('tenant_id')
    member = memberships.filter(tenant_id=selected).first() if selected else memberships.order_by('id').first()
    if not member:
        raise PermissionDenied('No membership in this organization.')
    if write and member.role == 'viewer':
        raise PermissionDenied('This role is read only.')
    return member


def tenant(request, write=False):
    return organization_member(request, write).tenant_id


def _space_scope(member, write):
    spaces = Space.objects.filter(tenant_id=member.tenant_id)
    if member.role == 'admin':
        return spaces.annotate(role=Value('admin'))
    spaces = spaces.filter(grants__membership=member)
    role = Value('viewer') if member.role == 'viewer' else F('grants__role')
    spaces = spaces.annotate(role=role)
    return spaces.filter(role__in=('editor', 'admin')) if write else spaces


def allowed_spaces(request, write=False):
    return _space_scope(organization_member(request, write), write)


def allowed_surveys(request, write=False):
    member = organization_member(request, write)
    surveys = Survey.objects.filter(tenant_id=member.tenant_id)
    if member.role == "admin":
        return surveys
    personal = Q(space__isnull=True, created_by_id=str(member.user_id))
    return surveys.filter(personal | Q(space__in=_space_scope(member, write)))


def editable(survey):
    if survey.status != 'draft':
        raise ValidationError('Published structures are immutable. Duplicate the survey to edit it.')

def audit(request, verb, obj):
    survey = obj if obj._meta.model_name=='survey' else getattr(obj,'survey',None) or (obj.section.survey if hasattr(obj,'section') else None)
    AuditEvent.objects.create(tenant_id=tenant(request), user=request.user, action=verb, object_id=str(obj.pk),detail={'model':obj._meta.model_name,'survey_id':survey.id if survey else None})
