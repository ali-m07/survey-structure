"""Shared guard for question types that must stay honestly disabled (X-14, issue #19).

``file_upload`` and ``voice`` exist as model choices (``Question.
QUESTION_TYPE_CHOICES``) but have no storage, scan or download lifecycle, so
every creation path must reject them with a 400/ValidationError *before*
persisting. The serializer layer (``QuestionSerializer.validate``) and the
question-bank validator already reject them for interactive paths; stored
payloads (templates, revision snapshots) bypass the serializer, so those
paths re-check the type against ``SUPPORTED`` at creation time.

This module exists so tests have one place to ask "which types are supposed
to be rejected" instead of hard-coding the list in every test.
"""
from app.surveys.services.validation import SUPPORTED

# Model choices that are deliberately not creatable through any API path.
DISABLED_QUESTION_TYPES = ('file_upload', 'voice')

# Types accepted by every creation path today.
ENABLED_QUESTION_TYPES = tuple(sorted(SUPPORTED))


def is_creatable(question_type):
    """Whether a question type may be persisted by any creation path."""
    return question_type in ENABLED_QUESTION_TYPES
