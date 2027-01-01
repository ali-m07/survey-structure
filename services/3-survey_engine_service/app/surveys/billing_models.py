"""Tenant subscriptions and immutable usage snapshots."""
from django.db import models


class Subscription(models.Model):
    tenant_id = models.CharField(max_length=255, primary_key=True)
    version = models.PositiveIntegerField(default=1)
    plan = models.CharField(max_length=64)
    state = models.CharField(max_length=12)
    trial_until = models.DateTimeField(null=True)
    terms = models.JSONField()


class UsageEntry(models.Model):
    account = models.ForeignKey(Subscription, on_delete=models.PROTECT)
    resource = models.CharField(max_length=32)
    operation = models.CharField(max_length=128)
    period = models.CharField(max_length=7)
    version = models.PositiveIntegerField()
    currency = models.CharField(max_length=3)
    amount = models.DecimalField(max_digits=24, decimal_places=4)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=['account', 'resource', 'operation'], name='usage_operation_once')]
        indexes = [models.Index(fields=['account', 'period', 'resource'])]


class Settlement(models.Model):
    account = models.ForeignKey(Subscription, on_delete=models.PROTECT)
    event = models.CharField(max_length=128)
    period = models.CharField(max_length=7)
    currency = models.CharField(max_length=3)
    amount = models.DecimalField(max_digits=24, decimal_places=4)
    reversal_of = models.OneToOneField('self', null=True, on_delete=models.PROTECT)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['account', 'event'], name='settlement_once')]
