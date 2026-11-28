"""Accent-insensitive text comparison and Portuguese date reading shared by every layer."""
from datetime import date
import re
import unicodedata


def normalized(value):
    """Normalize accents and whitespace for source-caption comparisons."""
    if not isinstance(value, str) or len(value) > 100000:
        raise ValueError('Bounded source text required')
    return ' '.join(''.join(c for c in unicodedata.normalize('NFD', value.casefold())
                            if unicodedata.category(c) != 'Mn').split())


def dates(value):
    """Read numeric and Portuguese dates, rejecting invalid calendar dates."""
    if not isinstance(value, str) or len(value) > 100000:
        raise ValueError('Bounded date text required')
    found = set()
    for match in re.finditer(r'\b(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b', value):
        text = match.group()
        if '/' in text:
            text = '-'.join(reversed(text.split('/')))
        found.add(date.fromisoformat(text).isoformat())
    months = 'janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro'.split()
    for match in re.finditer(r'\b(\d{1,2})\s+(?:de\s+)?(' + '|'.join(months) + r')\s+(?:de\s+)?(\d{4})\b', normalized(value)):
        day, month, year = match.groups()
        found.add(date(int(year), months.index(month) + 1, int(day)).isoformat())
    return found
