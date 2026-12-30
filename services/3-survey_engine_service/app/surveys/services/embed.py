"""Exact HTTPS origins suitable for a frame-ancestors response header."""
import re
from urllib.parse import urlsplit

from rest_framework.exceptions import ValidationError

ORIGIN = re.compile(r'https://[a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]{1,5})?', re.IGNORECASE | re.ASCII)


def validate_embed_origins(value):
    if not isinstance(value, list) or len(value) > 20:
        raise ValidationError({'embed_origins': 'Enter up to 20 exact HTTPS origins.'})
    for origin in value:
        if not isinstance(origin, str) or len(origin) > 270 or not ORIGIN.fullmatch(origin):
            raise ValidationError({'embed_origins': 'Use exact HTTPS origins without paths or wildcards.'})
        try:
            if urlsplit(origin).port == 0:
                raise ValueError
        except ValueError:
            raise ValidationError({'embed_origins': 'Enter a valid port.'})
    return value
