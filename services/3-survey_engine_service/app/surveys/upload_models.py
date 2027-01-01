"""Metadata only. Response files are kept outside all public media roots."""
import uuid

from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver


class ResponseUpload(models.Model):
    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    survey = models.ForeignKey('surveys.Survey', on_delete=models.CASCADE)
    session = models.ForeignKey('surveys.ResponseSession', on_delete=models.SET_NULL, null=True)
    question = models.ForeignKey('surveys.Question', on_delete=models.CASCADE)
    submission = models.ForeignKey('surveys.Submission', on_delete=models.CASCADE, null=True)
    revision = models.PositiveIntegerField()
    extension = models.CharField(max_length=4)
    size = models.PositiveBigIntegerField()
    state = models.CharField(max_length=12, choices=[
        ('quarantine', 'Quarantine'), ('clean', 'Clean'), ('rejected', 'Rejected'),
    ])
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)


@receiver(post_delete, sender=ResponseUpload)
def remove_private_object(sender, instance, using, **kwargs):
    from .services.uploads import delete_object
    key = instance.pk
    transaction.on_commit(lambda: delete_object(key), using=using, robust=True)
