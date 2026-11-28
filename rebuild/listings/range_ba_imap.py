"""Read dated official editions from an independently identified Bahia IMAP tenant."""

from datetime import date
import json
import re

from rebuild.core.text import dates, normalized
from rebuild.core.encoding import canonical, digest
from rebuild.inventory.municipal_portals import issuer_in_title
from rebuild.listings import ba_imap_protocol as imap
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain


QUALIFICATION = 'ba_imap_portal_and_dated_original'
_HASH = re.compile('[0-9a-f]{64}')
_APP = b'<meta property="og:url" content="https://diof.io.org.br/">'


def _json(response, url, origin):
    if (response.url != url or response.status != 200
            or response.headers.get('access-control-allow-origin') != origin
            or response.headers.get('content-type', '').partition(';')[0] != 'application/json'):
        raise ValueError('imap_response_not_bound_to_tenant')
    payload = json.loads(response.raw)
    if not isinstance(payload, dict):
        raise ValueError('imap_expected_json_object')
    return payload


def read_tenant(root, fetch, profile):
    """Confirm exact municipality, branch, and active provider client from the official diary."""
    origin, number = imap.tenant(root)
    portal = fetch(root, timeout=10)
    if portal.url != root or portal.status != 200 or _APP not in portal.raw or b'<app-root>' not in portal.raw:
        raise ValueError('imap_public_frontend_unverified')
    lookup = imap.INFO + number
    response = fetch(lookup, parent=root, headers={'origin': origin}, timeout=10)
    data = _json(response, lookup, origin)
    client = data.get('cod_cliente')
    if (not imap.valid_client(client) or (number and str(client) != number)
            or profile.get('client', client) != client or data.get('des_uf') != 'ba'
            or normalized(data.get('des_cidade')) != normalized(profile['city'])
            or not issuer_in_title(profile['edition_issuer'], data.get('des_nome_org'))
            or not isinstance(data.get('des_url_sit'), str)
            or data['des_url_sit'].rstrip('/').lower() != origin):
        raise ValueError('imap_tenant_issuer_mismatch')
    return client, {'root_sha256': digest(portal.raw), 'tenant_sha256': digest(response.raw)}


def _edition_link(item, day, client):
    if not isinstance(item, dict):
        raise ValueError('imap_invalid_edition_row')
    number, stamped = item.get('cod_documento'), item.get('dat_envio')
    if (not imap.valid_client(number) or not isinstance(stamped, str)
            or not re.fullmatch(day.isoformat() + r'T\d{2}:\d{2}:\d{2}(?:\.\d{1,7})?', stamped)
            or type(item.get('bit_summary_ai')) is not bool):
        raise ValueError('imap_invalid_edition_row')
    if not item['bit_summary_ai']:
        return number, f'{imap.SAI}?f=diario&query={number}&c={client}&m=0'
    file = item.get('des_arquivoa4')
    if not isinstance(file, str) or not re.fullmatch(f'{day:%Y_%m_%d}{number}{client:05d}[0-9]', file):
        raise ValueError('imap_pdf_file_identity_mismatch')
    return number, imap.ORIGINALS + file


def _listed(data, day, client, *, max_editions=80):
    groups, count = data.get('data'), data.get('count')
    if (not isinstance(groups, list) or len(groups) > 1 or type(count) is not int or not 0 <= count <= max_editions
            or type(data.get('page')) is not int or data['page'] != 1
            or type(data.get('pages')) is not int or data['pages'] != 1):
        raise ValueError('imap_edition_listing_incomplete')
    if not groups and count == 0:
        return []
    if (not groups or not isinstance(groups[0], dict) or groups[0].get('key') != day.isoformat() + 'T00:00:00'
            or not isinstance(groups[0].get('elements'), list) or len(groups[0]['elements']) != count or not count):
        raise ValueError('imap_edition_listing_date_or_count_mismatch')
    entries = [_edition_link(row, day, client) for row in groups[0]['elements']]
    if len({number for number, _ in entries}) != count:
        raise ValueError('imap_edition_listing_duplicate_issue')
    return sorted(entries)


def _check_cover(page, issuer, day, number):
    # The IMAP cover prints the publisher's issuer before any acts, with the issue on the date line.
    top = [normalized(line) for line in page[:12000].splitlines() if line.strip()][:6]
    power, name = normalized(issuer).split(' de ', 1)
    labels = ('prefeitura municipal', 'prefeitura') if power == 'prefeitura municipal' else (
        'camara municipal', 'camara de vereadores', 'camara')
    headings = {label + ' de ' + name for label in labels}
    authorities = [(index, re.sub(r'\s*[-/]\s*(?:ba|bahia)$', '', line)) for index, line in enumerate(top[:2])
                   if re.match(r'^(?:prefeitura|camara|municipio)\b', line)]
    if len(authorities) != 1 or authorities[0][1] not in headings:
        raise ValueError('imap_original_masthead_issuer_mismatch')
    issue_line = authorities[0][0] + 1
    if (issue_line >= len(top) or dates(top[issue_line]) != {day.isoformat()}
            or re.findall(r'\bn(?:[º°.o]|o\.)?\s*([1-9][0-9]*)\b', top[issue_line]) != [str(number)]):
        raise ValueError('imap_original_masthead_date_or_edition_mismatch')


def _read_pdf(url, number, issuer, day, listing, fetch, deadline, result):
    response = fetch(url, parent=imap.ARCHIVE, limit=MAX_RESPONSE, timeout=20)
    if response.url != url or response.status != 200:
        raise ValueError('imap_original_url_mismatch')
    pages = _pdf_text(response.raw, deadline)
    _check_cover(pages[0], issuer, day, number)
    checksum = retain(fetch.directory, response.raw)
    text = retain(fetch.directory, '\f'.join(pages).encode())
    result['editions'].append({'edition_url': url, 'date': day.isoformat(), 'number': number,
                              'edition_sha256': checksum, 'listing_sha256': listing, 'pages': len(pages),
                              'page_text_sha256': text, 'reader': 'dated_pdf_archive'})
    for page, body in enumerate(pages, 1):
        if not body.strip():
            result['gaps'].append({'url': url, 'date': day.isoformat(), 'page': page, 'reason': 'native_pdf_text_missing'})
        elif any(PUBLICATION.search(normalized(body[i:i+32064])) for i in range(0, len(body), 32000)):
            result['publications'].append({'url': url, 'date': day.isoformat(), 'page': page, 'kind': 'page_lead',
                                           'pdf_sha256': checksum, 'page_text_sha256': text})


def read_day(root, day, client, fetch, profile, deadline, *, max_editions=80):
    """Verify all advertised issues for one exact day and identify preliminary candidate pages."""
    origin, number = imap.tenant(root)
    response = fetch(imap.ARCHIVE, parent=imap.INFO + number, method='POST', body=imap.request_body(client, day),
                     headers={'origin': origin, 'content-type': 'application/json'}, timeout=10)
    data = _json(response, imap.ARCHIVE, origin)
    entries = _listed(data, day, client, max_editions=max_editions)
    listing = retain(fetch.directory, response.raw)
    result = {'editions': [], 'publications': [], 'gaps': [], 'archive_coverage': [
        {'date': day.isoformat(), 'sha256': listing, 'listed_editions': len(entries), 'client': client}]}
    for number, url in entries:
        try:
            _read_pdf(url, number, profile['edition_issuer'], day, listing, fetch, deadline, result)
        except (ValueError, OSError) as error:
            result['gaps'].append({'url': url, 'date': day.isoformat(), 'reason': str(error)[:200]})
    return result


def scan(root, day, fetch, profile, deadline):
    """Check a scheduled tenant and retain the exact date's complete or partial evidence."""
    client, _ = read_tenant(root, fetch, profile)
    return read_day(root, day, client, fetch, profile, deadline)


def profile_for(scope, root, client=None):
    """Build the source profile from the configured IBGE scope and an advertised archive."""
    from rebuild.listings.national_source_leads import municipal_identity
    from rebuild.listings.scope_policy import applicable

    if not applicable(scope) or scope.split(':')[::2] != ['municipal', '29']:
        raise ValueError('Expected a Bahia municipal issuer')
    issuer = municipal_identity(scope)
    if not issuer:
        raise ValueError('BA municipality missing from geographic register')
    profile = {'adapter': 'portal', 'protocol': imap.PROTOCOL, 'hosts': imap.hosts(root),
               'edition_issuer': issuer, 'city': issuer.split(' de ', 1)[1]}
    if client is not None:
        if not imap.valid_client(client):
            raise ValueError('imap_invalid_client')
        profile['client'] = client
    return profile


def enroll(connection, scope, first_day, lookback, *, only_url=None, window=None):
    """Enroll a recurring exact-scope check using the current official referral and dated proof."""
    from rebuild.listings import daily_store
    from rebuild.listings.source_url_registry import current

    if type(lookback) is not int or not 1 <= lookback <= 31:
        raise ValueError('Expected a 1–31 day lookback')
    sources = current(connection, scope, as_of=first_day)
    portals = {(url, row.get('root_sha256')) for kind, url, row in sources if kind == 'orgao'}
    schedules = []
    for kind, url, proof in sources:
        if kind != 'diario' or proof.get('verification') != QUALIFICATION or only_url not in (None, url):
            continue
        profile = profile_for(scope, url, proof['client'])
        if (not imap.valid_client(proof['client']) or (proof.get('issuer_portal'), proof.get('issuer_portal_sha256')) not in portals
                or proof.get('root') != url or proof.get('scope') != scope or proof.get('authority') != profile['edition_issuer']
                or not 0 <= (first_day - date.fromisoformat(proof['edition_day'])).days <= 30
                or not all(isinstance(proof.get(k), str) and _HASH.fullmatch(proof[k]) for k in
                           ('root_sha256', 'tenant_sha256', 'listing_sha256', 'issuer_portal_sha256', 'original_sha256'))):
            raise ValueError('BA IMAP enrollment requires exact issuer and recent dated original proof')
        identity = 'ba-imap-' + digest(canonical([scope, url]))[:40]
        target = {'root': {'id': identity, 'kind': 'publication_directory', 'scope': scope, 'branch': scope.split(':')[1]},
                  'url': url, 'lookback': lookback, 'profile': profile}
        schedules.append(daily_store.enroll(connection, 'range', identity, target, first_day, window=window, proof=proof))
    return schedules
