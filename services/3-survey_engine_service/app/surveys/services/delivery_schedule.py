from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError


def validate_schedule(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValidationError({'schedule': 'Provide a delivery schedule.'})
    tz = value.get('timezone', 'UTC')
    try:
        if not isinstance(tz, str) or len(tz) > 80:
            raise ValueError
        ZoneInfo(tz)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValidationError({'schedule': 'Use a valid IANA time zone.'})
    start, end = value.get('start_hour', 0), value.get('end_hour', 24)
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= 24:
        raise ValidationError({'schedule': 'Use a same-day delivery window (0 to 24).'})
    weekdays = value.get('weekdays_only', False)
    if type(weekdays) is not bool:
        raise ValidationError({'schedule': 'Weekdays only must be true or false.'})
    cap = value.get('contact_cap', 0)
    if type(cap) is not int or not 0 <= cap <= 100:
        raise ValidationError({'schedule': 'Contact cap must be between zero and 100.'})
    not_before = value.get('not_before')
    try:
        if not_before is not None:
            if not isinstance(not_before, str) or len(not_before) > 40:
                raise ValueError
            parsed = parse_datetime(not_before)
            if not parsed or parsed.utcoffset() is None:
                raise ValueError
            not_before = parsed.isoformat()
    except (ValueError, TypeError):
        raise ValidationError({'schedule': 'Use a start date with a UTC offset.'})
    return {'timezone': tz, 'start_hour': start, 'end_hour': end, 'weekdays_only': weekdays,
            'contact_cap': cap, 'not_before': not_before}


def delivery_window(schedule, now):
    """Return the day's UTC lower bound, or None outside the send window."""
    start = schedule.get('not_before')
    if start and now < datetime.fromisoformat(start):
        return None
    local = now.astimezone(ZoneInfo(schedule.get('timezone', 'UTC')))
    if schedule.get('weekdays_only') and local.weekday() >= 5:
        return None
    if not schedule.get('start_hour', 0) <= local.hour < schedule.get('end_hour', 24):
        return None
    return local - timedelta(hours=local.hour, minutes=local.minute, seconds=local.second,
                             microseconds=local.microsecond)
