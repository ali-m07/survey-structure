from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0034_shared_report')]
    operations = [
        migrations.CreateModel(
            name='OrganizationAIPolicy',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False, auto_created=True, verbose_name='ID')),
                ('tenant_id', models.CharField(max_length=255, unique=True)),
                ('enabled', models.BooleanField(default=False)),
                ('daily_calls', models.PositiveIntegerField(default=20)),
                ('usage_day', models.DateField(null=True)),
                ('calls_used', models.PositiveIntegerField(default=0)),
            ],
        ),
    ]
