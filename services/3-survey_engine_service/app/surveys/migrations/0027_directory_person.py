from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0026_invitation_events')]
    operations = [
        migrations.CreateModel(
            name='DirectoryPerson',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('tenant_id', models.CharField(max_length=255)),
                ('external_id', models.CharField(max_length=120)),
                ('profile', models.JSONField(default=dict)),
            ],
            options={'constraints': [
                models.UniqueConstraint(fields=('tenant_id', 'external_id'), name='unique_directory_external_id'),
            ]},
        ),
    ]
