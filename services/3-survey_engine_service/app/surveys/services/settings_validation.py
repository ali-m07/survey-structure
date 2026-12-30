"""Validation and normalized access for bounded survey settings objects."""
import re
from urllib.parse import urlparse

from rest_framework.exceptions import ValidationError

HEX_COLOR = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')
LOCALES = ('fa', 'en', 'fr')

PARTIAL_KEYS = {'enabled', 'consent_text', 'retention_hours', 'expiration_days'}
THEME_KEYS = {
    'mode', 'palette', 'font', 'spacing', 'radius', 'logo_url',
    'show_progress', 'show_back',
    'welcome_title', 'welcome_text', 'completion_title', 'completion_text',
}
THEME_MODES = ('standard', 'one_question', 'compact')
THEME_FONTS = ('vazirmatn', 'system', 'serif')
THEME_SPACING = ('compact', 'comfortable', 'spacious')
THEME_COLORS = ('primary', 'background', 'accent', 'text')
THEME_TEXTS = ('welcome_title', 'welcome_text', 'completion_title', 'completion_text')


def validate_partial_responses(value):
    if not isinstance(value, dict):
        raise ValidationError('Partial response settings must be an object.')
    unknown = set(value) - PARTIAL_KEYS
    if unknown:
        raise ValidationError('Partial response settings contain unknown keys.')
    if 'enabled' in value and not isinstance(value['enabled'], bool):
        raise ValidationError('enabled must be true or false.')
    if 'consent_text' in value:
        consent = value['consent_text']
        if isinstance(consent, str):
            if len(consent) > 1000:
                raise ValidationError('Consent text must be at most 1000 characters.')
        elif isinstance(consent, dict):
            if set(consent) - set(LOCALES):
                raise ValidationError('Consent text supports fa, en and fr.')
            for text in consent.values():
                if not isinstance(text, str) or len(text) > 1000:
                    raise ValidationError('Consent text must be at most 1000 characters.')
        else:
            raise ValidationError('Consent text must be text or a locale map.')
    for key, low, high in (('retention_hours', 1, 720), ('expiration_days', 1, 90)):
        if key in value:
            number = value[key]
            if isinstance(number, bool) or not isinstance(number, int) or not low <= number <= high:
                raise ValidationError(f'{key} must be an integer between {low} and {high}.')


def validate_theme(value):
    if not isinstance(value, dict):
        raise ValidationError('Theme must be an object.')
    if set(value) - THEME_KEYS:
        raise ValidationError('Theme contains unknown keys.')
    if 'mode' in value and value['mode'] not in THEME_MODES:
        raise ValidationError('Invalid theme mode.')
    if 'font' in value and value['font'] not in THEME_FONTS:
        raise ValidationError('Invalid theme font.')
    if 'spacing' in value and value['spacing'] not in THEME_SPACING:
        raise ValidationError('Invalid theme spacing.')
    if 'radius' in value:
        radius = value['radius']
        if isinstance(radius, bool) or not isinstance(radius, int) or not 0 <= radius <= 24:
            raise ValidationError('Theme radius must be an integer between 0 and 24.')
    if 'palette' in value:
        palette = value['palette']
        if not isinstance(palette, dict):
            raise ValidationError('Theme palette must be an object.')
        if set(palette) - set(THEME_COLORS):
            raise ValidationError('Theme palette contains unknown keys.')
        for color in palette.values():
            if not isinstance(color, str) or not HEX_COLOR.match(color):
                raise ValidationError('Theme palette colors must be hex colors.')
    if 'logo_url' in value:
        url = value['logo_url']
        if not isinstance(url, str) or len(url) > 500:
            raise ValidationError('Theme logo URL must be at most 500 characters.')
        if url:
            parsed = urlparse(url)
            if parsed.scheme not in ('http', 'https') or not parsed.netloc or any(ch.isspace() for ch in url):
                raise ValidationError('Theme logo URL must be an http or https URL.')
    for key in ('show_progress', 'show_back'):
        if key in value and not isinstance(value[key], bool):
            raise ValidationError('Theme flags must be true or false.')
    for key in THEME_TEXTS:
        if key in value:
            texts = value[key]
            if not isinstance(texts, dict):
                raise ValidationError('Theme text must map locales to text.')
            if set(texts) - set(LOCALES):
                raise ValidationError('Theme text supports fa, en and fr.')
            for text in texts.values():
                if not isinstance(text, str) or len(text) > 500:
                    raise ValidationError('Theme text must be at most 500 characters.')


def consent_configured(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(isinstance(text, str) and text.strip() for text in value.values())
    return False


def partial_settings(settings):
    """Return normalized partial-response settings with safe defaults."""
    raw = settings.get('partial_responses') if isinstance(settings, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    enabled = raw.get('enabled', True)
    if not isinstance(enabled, bool):
        enabled = True
    retention = raw.get('retention_hours', 168)
    if isinstance(retention, bool) or not isinstance(retention, int) or not 1 <= retention <= 720:
        retention = 168
    expiration = raw.get('expiration_days', 30)
    if isinstance(expiration, bool) or not isinstance(expiration, int) or not 1 <= expiration <= 90:
        expiration = 30
    consent = raw.get('consent_text')
    return {
        'enabled': enabled,
        'consent_text': consent if consent_configured(consent) else None,
        'retention_hours': retention,
        'expiration_days': expiration,
    }
