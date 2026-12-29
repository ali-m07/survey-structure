import uuid

from django.db import migrations, models


def fill_missing_ids(apps, schema_editor):
    questions = apps.get_model("surveys", "Question").objects.using(schema_editor.connection.alias)
    for question in questions.filter(option_ids=[]).exclude(options=[]).iterator():
        question.option_ids = [str(uuid.uuid4()) for _ in question.options]
        question.save(update_fields=["option_ids"])


class Migration(migrations.Migration):
    dependencies = [("surveys", "0011_space_membership")]
    operations = [
        migrations.AddField(model_name=name, name="translations", field=models.JSONField(default=dict, blank=True))
        for name in ("survey", "section", "question")
    ] + [migrations.RunPython(fill_missing_ids, migrations.RunPython.noop)]
