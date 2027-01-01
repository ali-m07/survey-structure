"""Tenant research panels. Credentials are represented only by digests."""
from django.db import models


class PanelMember(models.Model):
    tenant_id = models.CharField(max_length=255, db_index=True)
    email = models.EmailField()
    token_digest = models.CharField(max_length=64, unique=True)
    consent_version = models.CharField(max_length=100)
    consented_at = models.DateTimeField(null=True)
    opted_out_at = models.DateTimeField(null=True)
    suspended = models.BooleanField(default=False)
    profile = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tenant_id', 'email'], name='panel_unique_member'),
        ]


class PanelInvitation(models.Model):
    member = models.ForeignKey(PanelMember, on_delete=models.CASCADE, related_name='invitations')
    participant = models.OneToOneField('surveys.Participant', on_delete=models.CASCADE)
    stratum = models.CharField(max_length=100)


class PanelPoints(models.Model):
    member = models.ForeignKey(PanelMember, on_delete=models.CASCADE, related_name='ledger')
    invitation = models.OneToOneField(PanelInvitation, null=True, on_delete=models.SET_NULL)
    reversal_of = models.OneToOneField('self', null=True, on_delete=models.PROTECT)
    amount = models.IntegerField()
    reason = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=(models.Q(amount__gt=0, reversal_of__isnull=True) |
                       models.Q(amount__lt=0, reversal_of__isnull=False, invitation__isnull=True)),
                name='panel_points_direction',
            ),
        ]
