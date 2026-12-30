from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("surveys", "0024_report_recipient")]
    operations = [
        migrations.CreateModel(
            name="InvitationCampaign",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100)),
                ("survey", models.ForeignKey(on_delete=models.CASCADE, related_name="campaigns", to="surveys.survey")),
            ],
            options={"unique_together": {("survey", "name")}},
        ),
        migrations.AddField(
            model_name="participant", name="campaign",
            field=models.ForeignKey(blank=True, null=True, on_delete=models.CASCADE,
                                    related_name="participants", to="surveys.invitationcampaign"),
        ),
        migrations.AlterField(model_name="participant", name="token",
            field=models.CharField(blank=True, max_length=255, null=True, unique=True)),
        migrations.AlterUniqueTogether(name="participant", unique_together=set()),
        migrations.AddConstraint(model_name="participant", constraint=models.UniqueConstraint(
            fields=["survey", "email"], condition=models.Q(campaign=None), name="unique_default_contact")),
        migrations.AddConstraint(model_name="participant", constraint=models.UniqueConstraint(
            fields=["survey", "campaign", "email"], name="unique_campaign_contact")),
    ]
