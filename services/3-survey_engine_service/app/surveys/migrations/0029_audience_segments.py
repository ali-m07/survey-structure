from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0028_cycle_lifecycle')]
    operations = [
        migrations.CreateModel(
            name='AudienceSegment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=100)),
                ('emails', models.JSONField(default=list)),
                ('source', models.ForeignKey('surveys.survey', on_delete=models.CASCADE)),
            ],
            options={'unique_together': {('source', 'name')}},
        ),
    ]
