from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('surveys', '0027_directory_person')]
    operations = [
        migrations.AlterField(
            model_name='evaluationcycle', name='status',
            field=models.CharField(max_length=20, default='draft', choices=[
                ('computed', 'Computed'), ('approved', 'Approved'), ('revoked', 'Revoked'),
                ('draft', 'Draft'), ('nomination', 'Nomination'), ('approval', 'Approval'),
                ('scheduled', 'Scheduled'), ('open', 'Open'), ('closed', 'Closed'),
                ('scoring', 'Scoring'), ('review', 'Review'), ('released', 'Released'),
                ('follow_up', 'Follow-up'), ('archived', 'Archived'),
                ('paused', 'Paused'), ('cancelled', 'Cancelled'),
            ]),
        ),
    ]
