from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("surveys", "0012_content_translations")]
    operations = [
        migrations.CreateModel(name="InvitationBatch", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("provider", models.CharField(max_length=8)),
            ("html", models.TextField()),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("owner", models.ForeignKey(on_delete=models.CASCADE, to="auth.user")),
            ("survey", models.ForeignKey(on_delete=models.CASCADE, to="surveys.survey")),
        ]),
        migrations.AddField(model_name="participant", name="invitation_batch",
                            field=models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, to="surveys.invitationbatch")),
    ]
