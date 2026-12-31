from django.db import migrations, models
from django.db.models import CharField
from django.db.models.functions import Cast
import django.utils.timezone


def detach_anonymous_responses(apps, schema_editor):
    Response = apps.get_model('surveys', 'EvaluationResponse')
    Assignment = apps.get_model('surveys', 'CycleAssignment')
    Audit = apps.get_model('surveys', 'AuditEvent')
    alias = schema_editor.connection.alias
    assignments = Assignment.objects.using(alias).filter(cycle__identity_mode='anonymous')
    responses = Response.objects.using(alias).filter(subject__cycle__identity_mode='anonymous')
    for response in responses.select_related('assignment', 'subject__cycle').iterator():
        Response.objects.using(alias).filter(pk=response.pk).update(
            assignment=None, submitted_at=None, ip_address=None,
            anonymous_round=response.assignment.round_number if response.assignment_id else response.subject.cycle.revision,
        )
    Audit.objects.using(alias).filter(
        action__in=('evaluation.assignment.seen', 'evaluation.assignment.in_progress',
                    'evaluation.assignment.submitted', 'evaluation.assignment.declined'),
        object_id__in=assignments.annotate(text_id=Cast('pk', CharField())).values('text_id'),
    ).delete()
    assignments.update(rater_user=None, rater_email='', rater_name='', decline_reason='',
                       opened_at=None, started_at=None, submitted_at=None, declined_at=None)


class Migration(migrations.Migration):
    dependencies = [('surveys', '0031_competency_anchors')]
    operations = [
        migrations.AlterField(model_name='evaluationresponse', name='assignment',
            field=models.OneToOneField(null=True, blank=True, on_delete=models.CASCADE,
                                      related_name='response', to='surveys.cycleassignment')),
        migrations.AlterField(model_name='evaluationresponse', name='submitted_at',
            field=models.DateTimeField(default=django.utils.timezone.now, null=True, blank=True)),
        migrations.AddField(model_name='evaluationresponse', name='anonymous_round',
            field=models.PositiveIntegerField(null=True, blank=True)),
        migrations.RunPython(detach_anonymous_responses),
    ]
