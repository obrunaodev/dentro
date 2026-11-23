"""Read neutral concurso notices with an explicit original edital citation."""

import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.sinj_authorizations import _BOUNDARY, _columns


_NOTICE = re.compile(r'^edital n[º°o.]\s*(\d{1,6})(?:/(20\d{2}))?([^\n]{0,160})$', re.M)
_ORIGINAL = re.compile(r'\bedital de abertura n[º°o.]\s*(\d{1,6})(?:/(20\d{2}))?'
                       r'[^\n]{0,140}?\bde (\d{1,2} de [a-z]+ de 20\d{2})\b')
_STAGE = re.compile(r'\b(?:resultado (?:provisorio|preliminar|definitivo|final)|convocacao|retificacao)\b')


def _notice(heading, text, proof, page):
    number, year, suffix = heading.groups()
    body = text.partition('\x00')[0][:3200]
    prefix = ' '.join(body.split())
    originals = {(int(n), y, day) for n, y, literal in _ORIGINAL.findall(body)
                 for day in dates(literal) if y in (None, '', day[:4])}
    if (not _STAGE.search(prefix) or 'concurso publico' not in prefix
            or 'processo seletivo simplificado' in prefix or len(originals) != 1):
        return None
    original_number, _, original_day = originals.pop()
    published = proof['date']
    signed = dates(suffix)
    if len(signed) > 1 or not signed and year != published[:4]:
        return None
    signed_on = next(iter(signed)) if signed else published
    if not original_day < signed_on <= published or year and year != signed_on[:4]:
        return None
    return dict(identifier=f'{int(number)}/{signed_on[:4]}', signed_on=signed_on, published_on=published,
                opening_number=f'{original_number}/{original_day[:4]}', opening_signed_on=original_day,
                opening_context=prefix[:1800], page=page, edition_url=proof['edition_url'],
                edition_sha256=proof['edition_sha256'],
                proof_id=digest(canonical([proof, page, heading[0], prefix[:1800]])))


def collect(proof, pages):
    """Emit a candidate only when its own heading and opening citation share a column."""
    for page, text in enumerate(pages, 1):
        for column in _columns(text):
            column = '\n'.join(normalized(line) for line in column.split('\n'))
            for heading in _NOTICE.finditer(column):
                boundary = _BOUNDARY.search(column, heading.end())
                end = boundary.start() if boundary else len(column)
                candidate = _notice(heading, column[heading.end():end], proof, page)
                if candidate is not None:
                    yield candidate
