from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0032_anonymous_evaluation')]
    operations = [
        migrations.CreateModel(
            name='SharedReport',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('token_digest', models.CharField(max_length=64, unique=True)),
                ('snapshot', models.JSONField()),
                ('release_at', models.DateTimeField()),
                ('expires_at', models.DateTimeField()),
                ('revoked_at', models.DateTimeField(null=True)),
                ('survey', models.ForeignKey(on_delete=models.CASCADE, related_name='shared_reports', to='surveys.survey')),
            ],
        ),
    ]
