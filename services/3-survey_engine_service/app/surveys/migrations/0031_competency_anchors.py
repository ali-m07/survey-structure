from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0030_delivery_schedule')]
    operations = [
        migrations.AddField('behavior', 'anchors', models.JSONField(default=list, blank=True)),
        migrations.AddField('competency', 'expected_level', models.PositiveSmallIntegerField(null=True, blank=True)),
        migrations.AddField('competency', 'expected_role', models.CharField(max_length=150, blank=True)),
    ]
