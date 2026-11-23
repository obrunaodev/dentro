"""Recover missing original editais from a bounded official journal window."""

from datetime import date, timedelta
import re

from rebuild.blind.handoff_html import dates, normalized
from rebuild.institutions.source import canonical, digest
from rebuild.listings.sinj_authorizations import _BOUNDARY, _columns
from rebuild.listings.sinj_followups import _NOTICE


_MAX_PUBLICATION_DELAY = 6
_OPENING = re.compile(r'\btorna publica a realizacao de concurso publico\b')
_TERMINAL = re.compile(r'\b(?:homologacao (?:do concurso|do resultado final)|cancelamento do concurso)\b')


def _employer(before, context):
    # The masthead may name a unit as well as its órgão. Require one shared authority.
    names = {line.strip() for line in before.splitlines()[-4:]
             if line.isupper() and 12 <= len(line.strip()) <= 120
             and not re.match(r'^(?:departamento|diretoria|coordenadoria|subsecretaria)\b',
                              normalized(line))}
    candidates = [name for name in names if re.search(
        r'(?<!\w)' + re.escape(normalized(name)) + r'(?!\w)', context)]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _find(proof, pages, notice):
    number, year = notice['opening_number'].split('/')
    for page, text in enumerate(pages, 1):
        for column in _columns(text):
            for heading in _NOTICE.finditer(column.lower()):
                n, y, tail = heading.groups()
                if int(n) != int(number) or y not in (None, year):
                    continue
                if dates(tail) != {notice['opening_signed_on']}:
                    continue
                boundary = _BOUNDARY.search(column, heading.end())
                stop = boundary.start() if boundary else len(column)
                text_block = column[heading.end():stop].partition('\x00')[0]
                body = normalized(text_block[:6500])
                opening_title = body.startswith('edital normativo do concurso publico ')
                if (not (opening_title or _OPENING.search(body)) or 'processo seletivo simplificado' in body
                        or re.search(r'\b(?:retificacao|convocacao|resultado)\b', body[:120])):
                    continue
                employer = _employer(column[:heading.start()], notice['opening_context'])
                if employer:
                    yield proof, page, employer


def recover(notice, territory, today, scan):
    """Find one original parent and require a recent, nonterminal follow-up."""
    signed = date.fromisoformat(notice['opening_signed_on'])
    published = date.fromisoformat(notice['published_on'])
    context = notice['opening_context']
    if not 0 <= (today - published).days <= 14 or _TERMINAL.search(context):
        return None
    end = min(signed + timedelta(days=_MAX_PUBLICATION_DELAY), published - timedelta(days=1))
    if end < signed:
        return None
    matches = [match for proof, pages in scan((signed, end)) for match in _find(proof, pages, notice)]
    if len(matches) != 1:
        return None
    proof, page, employer = matches[0]
    issuer = 'institution:' + digest(canonical([territory, normalized(employer)]))
    return dict(identity=dict(issuer_id=issuer, kind='edital', identifier=notice['opening_number'],
                              signed_on=notice['opening_signed_on']),
                references=[], beneficiary=dict(institution_id=issuer, name=employer, **territory),
                lifecycle='edital_published', published_on=proof['date'],
                source=dict(url=proof['edition_url'], document_digest=proof['edition_sha256'],
                            proof_id=digest(canonical([proof, page, notice['opening_number']]))),
                facts={'it_status': 'unresolved'})
