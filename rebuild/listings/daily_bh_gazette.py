"""Bind a municipal recruitment attachment to the actual dated DOM opening act."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from rebuild.blind.handoff_html import ListingHTML, normalized
from rebuild.institutions.source import decode, digest
from rebuild.listings.range_gazettes import JSON_LIMIT, _bh_day, _bh_protocol, _bh_summary, _get
from rebuild.listings.range_http import OfficialFetch, Response


PUBLISHER = 'https://dom-web.pbh.gov.br/'
PROFILE = {'hosts': ['dom-web.pbh.gov.br', 'api-dom.pbh.gov.br'],
           'api_origin': 'https://api-dom.pbh.gov.br', 'api_path': '/api/v1'}
API = PROFILE['api_origin'] + PROFILE['api_path']
DAY = API + '/edicoes/buscarpublicacaopordata?data={date}'
MARKERS = (b'/v1/edicoes/atos/', b',"/publicado")')


def _find(fetch, candidate):
    day = date.fromisoformat(candidate['date'])
    script, api = _bh_protocol(PUBLISHER, day, fetch, PROFILE, extra_markers=MARKERS)
    listing = DAY.format(date=day.isoformat())
    rows = _bh_day(fetch, PUBLISHER, script, DAY, day)
    if not 1 <= len(rows) <= 8:
        raise ValueError('No bounded exact-day DOM edition list')
    headers = {'Referer': PUBLISHER}
    matched = []
    for _, row in rows:
        url = f"{api}/edicoes/{row['id']}/sumario"
        metadata = {'id': row['id'], 'date': day.isoformat(), 'url': url}
        result = _get(fetch, url, parent=listing, limit=JSON_LIMIT, headers=headers)
        matched.extend(act for act in _bh_summary(result, metadata, PUBLISHER, api)
                       if act['publication_id'] == candidate['publication_id'])
    if len(matched) != 1 or matched[0]['url'] != candidate['gazette_url']:
        raise ValueError('DOM exact-day summary did not establish a unique linked act')
    item, = matched
    return item, decode(_get(fetch, item['body_url'], parent=item['listing_url'], limit=JSON_LIMIT, headers=headers))


def _confirmed(item, envelope, candidate, heading, agency):
    act = envelope.get('data') if isinstance(envelope, dict) and envelope.get('success') is True else None
    if not isinstance(act, dict):
        raise ValueError('The DOM act API did not publish an act body')
    issuer, html = act.get('orgao'), act.get('conteudo_html')
    title = normalized(heading + ' CONCURSO PÚBLICO')
    if (type(act.get('id')) is not int or str(act['id']) != candidate['publication_id']
            or act.get('edicao_id') != item['edition_id'] or act.get('titulo_ato') != item['title']
            or normalized(item['title']) != title or not isinstance(issuer, dict)
            or issuer.get('id') != act.get('orgao_id') or issuer.get('poder') != 'E'
            or normalized(issuer.get('sigla_orgao')) != normalized(candidate['issuer_route'])
            or issuer.get('nome_orgao') != item['issuer']
            or normalized(agency) != normalized(item['issuer'] + ' - ' + issuer['sigla_orgao'])
            or not isinstance(html, str) or not html.lstrip().startswith('<html')):
        raise ValueError('DOM act identity, exact edition, issuer or heading differs from the official PDF')
    return _opening_body(html, heading, item['issuer'])


def _opening_body(html, heading, issuer):
    parsed = ListingHTML(html)
    paragraphs = [normalized(' '.join(node['text'])) for node in parsed.nodes if node['tag'] == 'p' and node['text']]
    meaningful = [text for text in paragraphs if text]
    if (len(meaningful) < 10 or meaningful[:2] != [normalized(heading), 'concurso publico']
            or normalized(issuer) not in meaningful[2]
            or 'torna publica a realizacao do concurso publico' not in meaningful[2]):
        raise ValueError('DOM HTML lacks its original opening statement')
    return meaningful[2]


def _record(fetch, directory):
    rows = [receipt for receipt in fetch.receipts if receipt['status'] == 200 and receipt['method'] == 'GET']
    return rows, {row['sha256']: (directory / row['sha256']).read_bytes() for row in rows}


def _restore(rows, bodies):
    if not isinstance(rows, list) or not 6 <= len(rows) <= 13:
        raise ValueError('Retained DOM protocol proof exceeds its request bound')
    entries = {}
    for row in rows:
        key = row.get('url'), row.get('parent')
        if key in entries or row.get('status') != 200 or row.get('method') != 'GET':
            raise ValueError('Retained DOM protocol response is invalid or duplicated')
        raw = bodies.get(row.get('sha256'))
        if (not isinstance(raw, bytes) or not 0 < len(raw) <= JSON_LIMIT
                or len(raw) != row.get('bytes') or digest(raw) != row.get('sha256')):
            raise ValueError('Retained DOM response byte count or digest differs')
        entries[key] = raw
    return entries


def capture(candidate, heading, agency, *, fetch_class=OfficialFetch):
    """Read the approved DOM protocol and retain the exact list, issue and native act bodies."""
    with TemporaryDirectory(prefix='dentro-daily-dom-') as folder:
        directory = Path(folder)
        fetch = fetch_class(PUBLISHER, PROFILE, directory, time.monotonic() + 60)
        item, envelope = _find(fetch, candidate)
        _confirmed(item, envelope, candidate, heading, agency)
        return _record(fetch, directory)


def replay(rows, bodies, candidate, heading, agency):
    """Re-read the exact DOM response chain and recover the act declaration for PDF comparison."""
    entries = _restore(rows, bodies)

    def fetch(url, *, parent=None, limit, headers=None, method='GET', body=None):
        raw = entries.pop((url, parent), None)
        if raw is None or not 0 < len(raw) <= limit or method != 'GET' or body is not None:
            raise ValueError('Retained DOM exact request edge is missing or unbounded')
        return Response(url, raw, 200, {})

    item, envelope = _find(fetch, candidate)
    if entries:
        raise ValueError('Retained DOM protocol proof includes unrelated responses')
    return _confirmed(item, envelope, candidate, heading, agency)
