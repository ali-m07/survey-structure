"""Immutable routing snapshots and mutable approval state for X-10."""
from uuid import uuid4

from django.db import models


class OperationCase(models.Model):
    tracking = models.UUIDField(default=uuid4, unique=True, editable=False)
    survey = models.ForeignKey("surveys.Survey", on_delete=models.CASCADE)
    submission = models.OneToOneField("surveys.Submission", null=True, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    owner = models.ForeignKey("auth.User", null=True, on_delete=models.SET_NULL)
    subject = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    stages = models.JSONField()
    stage = models.PositiveSmallIntegerField(default=0)
    votes = models.JSONField(default=list)
    delegates = models.JSONField(default=dict)
    status = models.CharField(max_length=16, default="pending", db_index=True)
    version = models.PositiveIntegerField(default=1)
    deadline = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class OperationEvent(models.Model):
    case = models.ForeignKey(OperationCase, related_name="history", on_delete=models.CASCADE)
    version = models.PositiveIntegerField()
    actor = models.ForeignKey("auth.User", null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=24)
    status = models.CharField(max_length=16)
    stage = models.PositiveSmallIntegerField()
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["version"]
        constraints = [
            models.UniqueConstraint(fields=["case", "version"], name="operation_unique_event")
        ]


class OperationAttachment(models.Model):
    case = models.ForeignKey(OperationCase, related_name="attachments", on_delete=models.CASCADE)
    name = models.CharField(max_length=128)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)
