"""Only released subjects can edit goals. Coaches receive a scoped request, never a report."""
from datetime import timedelta

from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from ..models import DevelopmentAction, Membership


class Goal(serializers.ModelSerializer):
    class Meta:
        model = DevelopmentAction
        fields = ('id', 'title', 'behavior_code', 'baseline', 'target', 'owner_name',
                  'resources', 'check_in_30', 'check_in_60', 'check_in_90', 'private_note',
                  'evidence', 'status', 'coach', 'feedback', 'feedback_requested_at')
        read_only_fields = ('status', 'coach', 'feedback', 'feedback_requested_at')

    def validate(self, attrs):
        unknown = set(self.initial_data) - (set(self.fields) - set(self.Meta.read_only_fields))
        if unknown or not attrs:
            raise ValidationError('Invalid goal fields.')
        if any(isinstance(v, str) and len(v) > 4000 for v in attrs.values()):
            raise ValidationError('Text cannot exceed 4000 characters.')
        previous = None
        for offset in (30, 60, 90):
            key = f'check_in_{offset}'
            if not self.instance and key not in attrs:
                attrs[key] = timezone.localdate() + timedelta(days=offset)
            value = attrs.get(key, getattr(self.instance, key, None))
            if value:
                if previous and value <= previous:
                    raise ValidationError({key: 'Check-ins must be in chronological order.'})
                previous = value
        return attrs


def coaches(cycle, subject):
    return Membership.objects.filter(
        tenant_id=cycle.tenant_id, user__is_active=True, space_grants__space=cycle.space,
    ).exclude(user_id=subject.user_id).order_by('user__username')


def pending(user, visible):
    return DevelopmentAction.objects.filter(
        coach=user, feedback='', feedback_requested_at__isnull=False, status='open',
        subject__cycle__in=visible, subject__cycle__status='released',
        subject__cycle__space__grants__membership__user=user,
        subject__cycle__space__grants__membership__tenant_id=F('subject__cycle__tenant_id'),
        subject__releases__audience='subject', subject__releases__cycle=F('subject__cycle'),
        subject__releases__released_at__isnull=False, subject__releases__revoked_at__isnull=True,
    )


def reply(user, visible, subject, data):
    if type(data.get('id')) is not int:
        raise ValidationError('Choose a feedback request.')
    goal = get_object_or_404(pending(user, visible), subject=subject, pk=data['id'])
    if data.get('feedback_requested_at') != goal.feedback_requested_at.isoformat():
        raise ValidationError('This request has changed. Refresh your assignments.')
    feedback = data.get('feedback')
    if not isinstance(feedback, str) or not 1 <= len(feedback.strip()) <= 4000:
        raise ValidationError('Provide feedback up to 4000 characters.')
    goal.feedback = feedback.strip()
    goal.save(update_fields=['feedback', 'updated_at'])
    return goal


def update(cycle, subject, data):
    if 'id' not in data:
        if subject.actions.filter(status='open').count() >= 3:
            raise ValidationError('Close a goal first.')
        form = Goal(data=data)
        form.is_valid(raise_exception=True)
        return form.save(subject=subject, created_by_id=str(subject.user_id))
    if type(data['id']) is not int:
        raise ValidationError('Invalid goal.')
    goal = get_object_or_404(subject.actions, pk=data['id'], status='open')
    if data.get('status') == 'completed':
        goal.status = 'closed'
    elif 'coach' in data:
        if data['coach'] is None:
            goal.coach = None
            goal.feedback_requested_at = None
        else:
            if type(data['coach']) is not int:
                raise ValidationError('Invalid coach.')
            member = get_object_or_404(coaches(cycle, subject), user_id=data['coach'])
            goal.coach = member.user
            goal.feedback_requested_at = timezone.now()
            goal.feedback = ''
    else:
        form = Goal(goal, data={k:v for k,v in data.items() if k != 'id'}, partial=True)
        form.is_valid(raise_exception=True)
        return form.save()
    goal.save()
    return goal
