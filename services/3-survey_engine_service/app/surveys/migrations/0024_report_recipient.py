from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0023_participant_revision')]
    operations = [
        migrations.AddField(
            model_name='reportrelease', name='recipient',
            field=models.ForeignKey('surveys.membership', null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name='report_grants'),
        ),
    ]
