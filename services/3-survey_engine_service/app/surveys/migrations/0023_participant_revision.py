from django.db import migrations, models


def bind_existing(apps, schema_editor):
    Participant = apps.get_model("surveys", "Participant")
    Survey = apps.get_model("surveys", "Survey")
    db = schema_editor.connection.alias
    revision = Survey.objects.using(db).filter(pk=models.OuterRef("survey_id")).values("published_revision")
    Participant.objects.using(db).filter(revision__isnull=True).update(revision=models.Subquery(revision))


class Migration(migrations.Migration):
    dependencies = [("surveys", "0022_evaluation_cycles")]
    operations = [
        migrations.AddField(
            model_name="participant", name="revision",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.RunPython(bind_existing, migrations.RunPython.noop),
    ]
