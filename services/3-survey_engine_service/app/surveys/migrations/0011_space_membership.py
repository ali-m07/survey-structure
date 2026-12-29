from django.db import migrations, models
import django.db.models.deletion


def grant_existing_creators(apps, schema_editor):
    db = schema_editor.connection.alias
    Space = apps.get_model("surveys", "Space")
    Audit = apps.get_model("surveys", "AuditEvent")
    Membership = apps.get_model("surveys", "Membership")
    Grant = apps.get_model("surveys", "SpaceMembership")
    for space in Space.objects.using(db).iterator():
        creator = Audit.objects.using(db).filter(
            tenant_id=space.tenant_id, action="create.space", object_id=str(space.pk)
        ).order_by("-pk").first()
        if creator and creator.user_id:
            member = Membership.objects.using(db).filter(
                tenant_id=space.tenant_id, user_id=creator.user_id
            ).first()
            if member:
                Grant.objects.using(db).create(
                    membership_id=member.pk, space_id=space.pk,
                    role="viewer" if member.role == "viewer" else "admin",
                )


class Migration(migrations.Migration):
    dependencies = [("surveys", "0010_survey_spaces")]
    operations = [
        migrations.CreateModel(
            name="SpaceMembership",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("role", models.CharField(choices=[("admin", "Admin"), ("editor", "Editor"), ("viewer", "Viewer")], max_length=20)),
                ("membership", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="space_grants", to="surveys.membership")),
                ("space", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="grants", to="surveys.space")),
            ],
        ),
        migrations.AddConstraint(
            model_name="spacemembership",
            constraint=models.UniqueConstraint(fields=("space", "membership"), name="unique_space_membership"),
        ),
        migrations.RunPython(grant_existing_creators, migrations.RunPython.noop),
    ]
