"""Read exact dated DOEMPI editions from its public issuer archive."""

from datetime import datetime
import json
import re
from urllib.parse import parse_qsl, urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.listings.range_content import MAX_RESPONSE, _pdf_text
from rebuild.listings.range_http import retain

ROOT = 'https://sggp.com.br/doem'
_EDITION = re.compile(re.escape(ROOT) + r'/visualizar/diario/([1-9][0-9]{0,11})')


def props(response, component):
    """Read exactly one public page-state payload of the expected type."""
    payloads = re.findall(rb'<script data-page="app" type="application/json">([^<]+)</script>', response.raw)
    if len(payloads) != 1:
        raise ValueError('DOEMPI public page state unavailable')
    state = json.loads(payloads[0])
    if state.get('component') != 'Frontend/OfficialDiary/' + component or not isinstance(state.get('props'), dict):
        raise ValueError('DOEMPI public page state has a different purpose')
    return state['props']


def issuer_candidates(response):
    """Return exact names and type codes from the live publisher roster."""
    result = {}
    for row in props(response, 'Index').get('prefectures', ()):
        identity, label, kind = row['id'], normalized(row['name']), row['entity_type']
        if type(identity) is not int or identity <= 0 or kind not in (1, 2):
            continue
        key = label, kind
        if key in result and result[key] != identity:
            raise ValueError('DOEMPI roster contains ambiguous issuer identity')
        result[key] = identity
    return result


def listed(response, day, issuer, page):
    """Read only the requested publisher, date and bounded continuation."""
    data = props(response,'Index')
    authority = data.get('prefecture') or {}
    if authority.get('id') != issuer['id'] or normalized(authority.get('name','')) != issuer['label']:
        raise ValueError('DOEMPI issuer differs from the verified roster')
    entries = data['entries']
    if entries['current_page'] != page or data['filters'].get('entity_id') != issuer['id']:
        raise ValueError('DOEMPI cursor or issuer filter differs from the request')
    rows = {}
    stamps = []
    for row in entries['data']:
        stamp = datetime.strptime(row['date'], '%d/%m/%Y').date()
        stamps.append(stamp)
        if normalized(row['entity_name']) != issuer['label']:
            raise ValueError('DOEMPI listing contains a different issuer')
        if stamp == day:
            url, number = row['edition_url'], row['edition_label']
            if not _EDITION.fullmatch(url) or not re.fullmatch(r'[1-9][0-9]{0,7}', number):
                raise ValueError('DOEMPI edition identity is malformed')
            if url in rows and rows[url] != number:
                raise ValueError('DOEMPI edition has conflicting numbers')
            rows[url] = number
    if stamps != sorted(stamps, reverse=True):
        raise ValueError('DOEMPI date order is unstable')
    following = entries['next_page_url'] if not stamps or min(stamps) >= day else None
    if following:
        parts = urlsplit(following)
        expected = {'entity_id':str(issuer['id']),'page':str(page+1)}
        fields = parse_qsl(parts.query, keep_blank_values=True)
        if parts._replace(query='').geturl() != ROOT or len(fields)!=len(expected) or dict(fields)!=expected:
            raise ValueError('DOEMPI continuation changed publisher or position')
    return rows, following


def _original(url, number, day, issuer, parent, fetch, deadline):
    landing = fetch(url,parent=parent)
    identity = _EDITION.fullmatch(url)[1]
    target = props(landing,'PdfVisualizer/Index').get('pdf_url')
    if landing.url != url or target != 'https://sggp.com.br/doem-completo?doc='+identity:
        raise ValueError('DOEMPI original PDF changed edition identity')
    pdf = fetch(target,parent=url,limit=MAX_RESPONSE,timeout=35)
    pages = _pdf_text(pdf.raw,deadline)
    cover = normalized(' '.join(pages[0].splitlines()[:28]))
    signed_route = re.fullmatch(r'https://sggp[.]com[.]br/file/public-get-externo/'
                                r'[0-9a-f-]{36}\?expires=[0-9]{10}&signature=[0-9a-f]{64}',pdf.url)
    if (pdf.url != target and not signed_route) or issuer['printed'] not in cover or day.isoformat() not in dates(cover) or not re.search(
            r'\bnumero '+re.escape(number)+r'\b', cover):
        raise ValueError('DOEMPI PDF does not prove publisher, date and edition')
    return {'edition_url':target,'date':day.isoformat(),'number':number,'pages':len(pages),
            'edition_sha256':retain(fetch.directory,pdf.raw),'page_text_sha256':retain(fetch.directory,'\f'.join(pages).encode()),
            'reader':'dated_pdf_archive'}


def scan(root, day, fetch, profile, deadline):
    """Retain each unique verified edition and report bounded traversal gaps."""
    issuer = profile['issuer']
    if root != ROOT + '?entity_id='+str(issuer['id']):
        raise ValueError('DOEMPI root does not match the verified issuer')
    result = {'editions':[],'publications':[],'gaps':[],'archive_coverage':[]}
    seen = set()
    url, parent = root, None
    for page in range(1,7):
        response = fetch(url,parent=parent)
        if response.url != url:
            raise ValueError('DOEMPI listing redirected')
        try:
            rows, following = listed(response,day,issuer,page)
        except (KeyError, TypeError) as error:
            raise ValueError('DOEMPI public listing schema changed') from error
        result['archive_coverage'].append({'date':day.isoformat(),'sha256':retain(fetch.directory,response.raw)})
        for edition, number in rows.items():
            if edition not in seen:
                try:
                    result['editions'].append(_original(edition,number,day,issuer,url,fetch,deadline))
                except (OSError, ValueError) as error:
                    result['gaps'].append({'date':day.isoformat(),'url':edition,'reason':str(error)[:240]})
                seen.add(edition)
        if not following:
            return result
        parent,url = url,following
    result['gaps'].append({'date':day.isoformat(),'url':url,'reason':'doempi_page_budget'})
    return result
