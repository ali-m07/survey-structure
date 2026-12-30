from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0029_audience_segments')]
    operations = [
        migrations.AddField(model_name='invitationbatch', name='schedule',
                            field=models.JSONField(default=dict, blank=True)),
    ]
