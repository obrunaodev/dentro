"""Validate independently cited historical IT roles for catalog transport."""
import re

from rebuild.institutions.source import source_url


def validate_history_it(rows):
    """Require a bounded list of exact historical source citations."""
    if type(rows) is not list or len(rows) > 8:
        raise ValueError('Bounded historical IT evidence required')
    seen = set()
    for row in rows:
        if type(row) is not dict or row.keys() != {'role_title', 'exam_year', 'source_url', 'document_digest', 'proof_id'}:
            raise ValueError('Invalid historical IT evidence shape')
        title = row['role_title']
        if (not isinstance(title, str) or not 1 <= len(title) <= 180 or not title.isprintable()
                or title.strip() != title or type(row['exam_year']) is not int
                or not 1900 <= row['exam_year'] <= 9999):
            raise ValueError('Invalid historical role or examination year')
        source_url(row['source_url'])
        if any(not isinstance(row[key], str) or not re.fullmatch('[a-f0-9]{64}', row[key])
               for key in ('document_digest', 'proof_id')):
            raise ValueError('Invalid historical IT source digest')
        key = (title, row['exam_year'], row['source_url'])
        if key in seen:
            raise ValueError('Duplicate historical IT citation')
        seen.add(key)
    return rows
