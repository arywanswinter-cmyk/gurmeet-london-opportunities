"""Read explicit UK closing dates and times from visible CharityJob advert text."""

import re
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


MONTHS = {
    name: number
    for number, name in enumerate(
        'january february march april may june july august september october november december'.split(), 1
    )
}
LABEL = r'(?:closing\s+date|application\s+deadline)\b'
CLOSING_LABEL = re.compile(rf'\b{LABEL}[^\S\r\n]*:|^[^\S\r\n]*{LABEL}', re.IGNORECASE | re.MULTILINE)
DATE = rf"(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{'|'.join(MONTHS)})\s+(?P<year>\d{{4}})\b"
TIME = r'(?P<hour>\d{1,2})(?:(?P<separator>[:.])(?P<minute>\d{2}))?(?:\s*(?P<period>am|pm))?(?![\w:])'
DATE_THEN_TIME = re.compile(rf'\s*{DATE}(?:\s*,\s*|\s+)(?:at\s+)?{TIME}', re.IGNORECASE)
TIME_THEN_DATE = re.compile(rf'\s*(?:at\s+)?{TIME}\s+(?:on\s+)?{DATE}', re.IGNORECASE)


def charityjob_closing_time(text: str) -> Optional[datetime]:
    """Return the earliest explicit closing time, or None for an ambiguous advert."""
    try:
        london = ZoneInfo('Europe/London')
    except ZoneInfoNotFoundError:
        return None

    earliest = None
    for label in CLOSING_LABEL.finditer(text):
        start = label.end()
        match = DATE_THEN_TIME.match(text, start) or TIME_THEN_DATE.match(text, start)
        if not match:
            return None

        hour = int(match['hour'])
        minute = match['minute']
        period = match['period']
        if period:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if period.lower() == 'pm' else 0)
        elif minute is None or match['separator'] != ':':
            return None

        try:
            closes = datetime(
                int(match['year']), MONTHS[match['month'].lower()], int(match['day']),
                hour, int(minute or 0), tzinfo=london,
            )
        except ValueError:
            return None
        if closes.utcoffset() != closes.replace(fold=1).utcoffset():
            return None
        if earliest is None or closes < earliest:
            earliest = closes
    return earliest
