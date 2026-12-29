import uuid

from django.db import migrations, models


def populate_option_ids(apps, schema_editor):
    Question = apps.get_model("surveys", "Question")
    for question in Question.objects.all().iterator():
        if len(question.option_ids) == len(question.options):
            continue
        question.option_ids = [str(uuid.uuid4()) for _ in question.options]
        question.save(update_fields=["option_ids"])


def clear_option_ids(apps, schema_editor):
    Question = apps.get_model("surveys", "Question")
    Question.objects.update(option_ids=[])


class Migration(migrations.Migration):
    dependencies = [("surveys", "0007_question_question_html")]

    operations = [
        migrations.AddField(
            model_name="question",
            name="option_ids",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(populate_option_ids, clear_option_ids),
    ]
