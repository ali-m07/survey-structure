from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0024_campaign')]
    operations = [
        migrations.AddField(model_name='developmentaction', name='evidence', field=models.TextField(blank=True)),
        migrations.AddField(model_name='developmentaction', name='coach', field=models.ForeignKey(
            'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='development_feedback_requests')),
        migrations.AddField(model_name='developmentaction', name='feedback_requested_at',
                            field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='developmentaction', name='feedback', field=models.TextField(blank=True)),
    ]
