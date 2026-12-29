from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("surveys", "0008_question_option_ids")]

    operations = [
        migrations.AddField(
            model_name="question",
            name="option_translations",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
