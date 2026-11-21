"""Match gazette citations to exact opening identities in retained municipal archives."""

import re
from datetime import date

from rebuild.blind.handoff_html import normalized
from .range_archive import read_archive_html
from .range_handoff import _body
from .range_http import MAX_RESPONSE, Response
from .range_pbh_recruitment import DOM_ACT, HOME, _attachments, _children, _detail_date, _text


_OPENING = re.compile(
    r'(?:(?P<before>[a-z][a-z0-9]{1,15})\s*[-–—]\s*)?'
    r'edital\s+(?:(?P<after>[a-z][a-z0-9]{1,15})\s+)?'
    r'(?:n[º°o.]?\s*)?0*(?P<number>[1-9]\d{0,5})\s*/\s*(?P<year>20\d{2})(?:\s*[-–—].*)?'
)


def _identity(title):
    matched = _OPENING.fullmatch(normalized(title))
    if matched is None:
        return None
    before, after, number, year = matched.groups()
    if bool(before) == bool(after):
        return None
    return before or after, int(number), int(year)


def _openings(archive, bodies, window):
    for page in archive['pages']:
        url = page['url']
        if not url.startswith(HOME):
            raise ValueError('Municipal archive page must use the official publisher')
        raw = _body(bodies, page['sha256'], MAX_RESPONSE)
        response = Response(url, raw, 200, {})
        reader = read_archive_html(response)
        identities = {key for node in _children(reader, 'h2') if (key := _identity(_text(node)))}
        if len(identities) != 1:
            continue
        fields, published = _detail_date(reader, archive['modality'])
        if published.isoformat() != page['publication_date']:
            raise ValueError('Municipal opening publication date differs from checkpoint')
        _, _, _, attachments = _attachments(reader, response, archive['modality'], page['issuer_route'], window)
        yield identities.pop(), {
            'url': url, 'published_on': published.isoformat(), 'sha256': page['sha256'],
            'status': next((field.partition(':')[2].strip() for field in fields if field.startswith('SITUAÇÃO:')), None),
        }, {(row['date'], attachment) for row in attachments for attachment in row['attachment_urls']}


def resolve_municipal_parents(citations, archives, bodies, window):
    """Resolve unique opening identities and independently mark exact dated cross-links."""
    index = {}
    dates = tuple(map(date.fromisoformat, window))
    for archive in archives:
        if archive['kind'] == 'pbh-recruitment' and archive['modality'] == 'Concurso Público':
            for key, evidence, links in _openings(archive, bodies.resolve(), dates):
                index.setdefault(key, {})[(evidence['url'], evidence['sha256'])] = (evidence, links)
    results = []
    for citation in citations:
        key = tuple(citation[key] for key in ('issuer_alias', 'number', 'year'))
        ref = citation['published_on'], citation['source_url']
        candidates = index.get(key, {})
        if not DOM_ACT.fullmatch(ref[1]) or not window[0] <= ref[0] <= window[1] or len(candidates) != 1:
            results.append({**citation, 'parent': None, 'attachment_verified': False})
            continue
        (parent, links), = candidates.values()
        results.append({**citation, 'parent': parent if parent['published_on'] <= ref[0] else None,
                        'attachment_verified': ref in links and parent['published_on'] <= ref[0]})
    return results
