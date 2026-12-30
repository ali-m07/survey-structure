from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys','0025_development_plan')]
    operations = [
        migrations.AddField(model_name='participant', name=name, field=models.DateTimeField(null=True, blank=True))
        for name in ('received_at', 'first_saved_at', 'declined_at')
    ]
