"""Match official event responses against one accepted opening identity."""

import re
from typing import NamedTuple
from urllib.parse import urlsplit

from rebuild.core.text import normalized
from rebuild.catalog.edition_full_allocation import career_label
from rebuild.institutions.source import decode
from rebuild.core.encoding import digest
from rebuild.listings import range_ibgp_status as ibgp
from rebuild.listings import range_trt10_organizer as cebraspe
from rebuild.listings.range_http import SourceFailure


CEBRASPE_OPENING = re.compile(r'edital n[.º°o]*\s*0*([1-9][0-9]{0,5})(?:\s*/\s*(20[0-9]{2}))?'
                             r'\s*[-–—]\s*abertura(?:\s*[-–—]\s*em vlibras)?')


class Opening(NamedTuple):
    """Exact issuer and opening identity supplied by an approved generation."""

    issuer: str
    number: int
    year: int
    day: str
    gazette: str
    role: str | None = None


def opening(issuer, identifier, day, gazette, *, role=None):
    """Read the accepted act identifier without dropping an explicit edital year."""
    match = re.fullmatch(r'0*([1-9][0-9]{0,5})(?:/(20[0-9]{2}))?', str(identifier))
    if match is None:
        raise SourceFailure('opening_edital_identity_unsupported')
    return Opening(issuer, int(match[1]), int(match[2] or day[:4]), day, gazette, role)


def _issuer(title, name, year):
    value, issuer = normalized(title), normalized(name)
    if value == issuer:
        return True
    # Cebraspe abbreviates an issuer with the acronym printed in its official name.
    _, separator, acronym = issuer.rpartition(' - ')
    return bool(separator and re.fullmatch(r'[a-z]{2,12}', acronym)
                and re.fullmatch(rf'{acronym} (?:{year}|{year % 100:02d})(?: [a-z0-9]+){{0,4}}', value))


def _career(event, expected):
    if expected.role is None:
        return normalized(event['eventoNomeCompleto']) == normalized(expected.issuer)
    rows = event.get('eventoCargos')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        return False
    for row in rows:
        area = row.get('area') if isinstance(row, dict) else None
        if not isinstance(area, str) or len(area) > 500:
            continue
        caption = re.sub(r'^cargo [0-9]{1,4}:\s*', '', normalized(area))
        title = re.split(r'\s+[-–—]\s+especialidade:', caption, maxsplit=1)[0]
        if career_label(title) == career_label(expected.role):
            return True
    return False


def cebraspe_event(fetch, url, parent, expected):
    """Verify the stable event ID, issuer, and original opening label without fetching files."""
    event, pages = cebraspe._event_json(fetch, url, parent, allow_alias=True)
    issuer, identity = event['eventoNomeCompleto'], event.get('idEvento')
    if (type(identity) is not int or identity <= 0 or event.get('eventoAno') != expected.year
            or not _issuer(issuer, expected.issuer, expected.year)):
        raise SourceFailure('organizer_event_issuer_or_year_mismatch')
    if not _career(event, expected):
        raise SourceFailure('organizer_event_career_identity_unverified')
    records = event.get('arquivosEdital')
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise SourceFailure('organizer_opening_labels_unverified')
    originals = set()
    for row in records:
        title = row.get('descricaoArquivo') if isinstance(row, dict) else None
        if not isinstance(title, str) or len(title) > 500:
            raise SourceFailure('organizer_opening_labels_unverified')
        match = CEBRASPE_OPENING.fullmatch(normalized(title))
        if match:
            originals.add((int(match[1]), int(match[2]) if match[2] else event['eventoAno']))
    if originals != {(expected.number, expected.year)}:
        raise SourceFailure('organizer_event_edital_mismatch')
    return {'organizer': 'cebraspe', 'id': identity, 'slug': event['eventoURL'],
            'url': pages[0]['url'], 'title': issuer, 'receipts': pages}


def _ibgp_matches(fetch, parent, expected):
    identifier = f'{expected.number}/{expected.year}'
    return [(row, response) for response, _ in ibgp._public_statuses(fetch, parent)
            for row in ibgp._matches(response, expected.issuer, identifier)]


def ibgp_event(fetch, url, parent, expected):
    """Verify the same exact issuer and edital on the organizer listing and event detail."""
    matches = _ibgp_matches(fetch, parent, expected)
    if len(matches) != 1:
        raise SourceFailure('organizer_event_ambiguous' if matches else 'organizer_event_edital_mismatch')
    row, index = matches[0]
    identity = row.get('id')
    if type(identity) is not int or identity <= 0:
        raise SourceFailure('organizer_event_id_unverified')
    page_url = f'{ibgp.CURRENT}concurso.jsp?cod={identity}'
    if urlsplit(url).path == '/concurso.jsp' and url != page_url:
        raise SourceFailure('organizer_event_id_mismatch')
    page = ibgp._read(fetch, page_url, index.url)
    script = ibgp._script(page, 'concurso2.js', fetch)
    detail = ibgp.read_event_detail(fetch, page, script, identity)
    parsed = decode(detail.raw)
    if (not isinstance(parsed, dict) or type(parsed.get('id')) is not int or parsed['id'] != identity
            or parsed.get('nome') != row['nome'] or not isinstance(row.get('tipo'), dict)
            or row['tipo'].get('nome') != 'CONCURSO PÚBLICO'):
        raise SourceFailure('organizer_event_id_or_title_mismatch')
    return {'organizer': 'ibgp', 'id': identity, 'url': page_url, 'title': row['nome'],
            'receipts': [{'url': item.url, 'sha256': digest(item.raw)} for item in (index, page, script, detail)]}
