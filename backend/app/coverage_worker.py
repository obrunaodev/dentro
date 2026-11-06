"""Verify publication endpoints and retain observed diary links as unapproved candidates."""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.cookiejar import CookieJar
from urllib.parse import urljoin
from urllib.error import URLError, HTTPError

from collectors.banks import normalized, public_url
from collectors.protocols import Links, parse_json, parse_spreadsheet, request_for, workbook_rows
from collectors.registry import validate_source
from collectors.sources import fetch, archive_response, search_window
from collectors.public_session import request_public
from collectors.request_deadline import bounded_public_requests
from collectors.text_links import public_content_url
from .source_registry import SourceRegistry


def check_source(repo, source_id, lease):
    """Record reachability and discovered links without claiming verified extraction coverage."""
    registry = SourceRegistry(repo)
    entry = registry.get(source_id)
    if entry is None:
        raise ValueError('Unknown registry source')
    if entry['authority_status'] not in ('seeded', 'approved'):
        return None
    policy = registry.dataset('coverage_policy.json')
    checked = datetime.now(timezone.utc).isoformat()
    url = entry['url']
    url = 'https://' + url[7:] if url.startswith('http://') else url
    definition = entry.get('definition')
    transport = ['not_checked']
    probe_cookies = CookieJar()
    def probe_fetch(target, **options):
        options['timeout'] = 15
        # Health requests can contain ephemeral query credentials; cookie-jar transport skips the persistent HTTP cache.
        if options.get('cookie_jar') is None:
            options['cookie_jar'] = probe_cookies
        try:
            response = fetch(target, **options)
        except (OSError, URLError, HTTPError):
            transport[0] = 'failed'
            raise
        transport[0] = 'reachable'
        if definition is not None and definition.get('adapter') == 'form' and _error_page(response):
            raise ValueError('Publisher returned an error page')
        return response
    try:
        if definition is None:
            entry['endpoint_verification'] = {'status': 'unconfigured', 'reason': 'missing_recipe', 'checked_at': checked,
                                             'transport_status': transport[0], 'historical_coverage_verified': False}
            entry['status'] = 'unconfigured'
            registry.revise(entry, entry['revision'], 'endpoint_verification',
                            int(time.time()) + policy['failure_after_seconds'], lease=lease)
            return {'source': source_id, 'status': entry['status'], 'discovered': 0}
        source = validate_source(definition)
        cursor = search_window(source, None, 1)
        cursor.update(from_date=cursor['start_date'], to_date=cursor['end_date'])
        digest, archive, candidates = _probe_source(source, cursor, entry, url, policy, probe_fetch)
        entry['endpoint_verification'] = {'status': 'reachable', 'checked_at': checked,
                                         'transport_status': transport[0], 'historical_coverage_verified': False,
                                         'sha256': digest}
        if archive is not None:
            entry['endpoint_verification']['archive_key'] = archive
        entry['status'] = 'reachable'
        delay = policy['verify_after_seconds']
    except (OSError, URLError, HTTPError, ValueError) as exc:
        candidates = []
        entry['endpoint_verification'] = {'status': 'failed', 'checked_at': checked, 'error': type(exc).__name__,
                                         'transport_status': transport[0],
                                         'historical_coverage_verified': False,
                                         'http_status': exc.code if isinstance(exc, HTTPError) else None}
        entry['status'] = 'unavailable'
        delay = policy['failure_after_seconds']
    registry.revise(entry, entry['revision'], 'endpoint_verification', int(time.time()) + delay, lease=lease)
    for candidate in candidates:
        candidate['discovery_evidence'] = {'official_link': {'url': url, 'archive_key': archive, 'sha256': digest}}
    inserted = sum(registry.discover(candidate, lease=lease) for candidate in candidates)
    return {'source': source_id, 'status': entry['status'], 'discovered': inserted}


def _probe_source(source, cursor, entry, url, policy, fetcher):
    with bounded_public_requests():
        if source['adapter'] == 'form':
            from collectors.form_protocol import probe_form
            return probe_form(source, cursor, fetcher), None, []
        request_url, data, headers = request_for(source, cursor)
        body = request_public(source, request_url, fetcher=fetcher, data=data, headers=headers)
        _validate_body(source, request_url, body)
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('registry_' + entry['id'], body, digest)
        candidates = _diary_links({**entry, 'url': url}, body, policy) if source['adapter'] == 'html' else []
        return digest, archive, candidates


def _validate_body(source, url, body):
    if source['adapter'] == 'json':
        parse_json(body, source, url)
    elif source['adapter'] == 'spreadsheet':
        _, rows = workbook_rows(body, source['config'].get('sheet'))
        header = next((cells for number, cells in rows if number == str(source['config'].get('header_row', 1))), None)
        required = set(source['config']['fields'].values())
        if header is None or not required <= set(header.values()):
            raise ValueError('Configured spreadsheet columns were not found')
        parse_spreadsheet(body, source, url)
    elif _error_page(body):
        raise ValueError('Publisher returned an error page')


class _ErrorPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.section, self.parts, self.messages, self.visible, self.hidden = None, [], [], [], 0
        self.challenge, self.widget, self.has_markup = False, False, False

    def handle_starttag(self, tag, attrs):
        self.has_markup = True
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag in ('title', 'h1', 'h2') and not self.hidden:
            self.section, self.parts = tag, []
        values = dict(attrs)
        marker = (values.get('id', '') or '') + ' ' + (values.get('class', '') or '')
        self.challenge |= bool(re.search(r'\bcf-chl-[\w-]*\b', marker, re.I))
        self.widget |= bool(re.search(r'\b(?:g-recaptcha|cf-turnstile)\b', marker, re.I))

    def handle_data(self, data):
        if self.section and not self.hidden:
            self.parts.append(data)
        if not self.hidden and self.section != 'title':
            self.visible.append(data)

    def handle_endtag(self, tag):
        if tag == self.section:
            self.messages.append(normalized(' '.join(''.join(self.parts).split())))
            self.section, self.parts = None, []
        if tag in ('script', 'style') and self.hidden:
            self.hidden -= 1


def _error_page(body):
    from collectors.html_encoding import strict_html
    parser = _ErrorPage()
    parser.feed(strict_html(body)[:131072])
    pattern = (r'(?:ocorreu um erro|erro interno|internal server error|server error|access denied|acesso negado|'
               r'forbidden|unauthorized|not found|pagina nao encontrada|service unavailable|servico indisponivel|'
               r'too many requests|bad gateway|gateway timeout|temporarily unavailable|just a moment|(?:http )?[45]\d\d)(?:[\s:!.,–—-]+.*)?')
    generic_error = r'(?:error|erro)(?:\s*[:!.-]?\s*(?:[45]\d\d|internal|interno|no servidor|na solicitacao|ao processar|occurred|processing|server)(?:\b.*)?)?'
    visible = normalized(' '.join(' '.join(parser.visible).split()))
    return (not parser.has_markup or parser.challenge or parser.widget and len(visible) < 60
            or any(re.fullmatch(pattern, message) or re.fullmatch(generic_error, message) for message in parser.messages)
            or len(visible) <= 200 and bool(re.fullmatch(pattern, visible) or re.fullmatch(generic_error, visible)))


def _diary_links(parent, body, policy):
    parser = Links()
    parser.feed(body.decode('utf-8', errors='replace'))
    terms = [normalized(term) for term in policy['gazette_terms']]
    found = {}
    for href, label, attributes in parser.links:
        if not any(term in normalized(label) for term in terms):
            continue
        url = public_content_url(urljoin(parent['url'], href).split('#')[0])
        if url is None or not public_url(url) or url == parent['url'] or len(label) > 160:
            continue
        if any(char.isdigit() for char in label) or url.lower().split('?')[0].endswith(('.pdf', '.zip', '.jpg', '.png')):
            continue
        identity = json.dumps([url, parent['jurisdiction'], parent['branch'], parent['geography']], sort_keys=True)
        source_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
        # An observed link supplies discovery provenance, not proof of the publisher's jurisdiction or authority.
        found[source_id] = {'id': source_id, 'label': label, 'url': url,
            'jurisdiction': parent['jurisdiction'], 'branch': parent['branch'], 'kind': 'gazette',
            'geography': parent['geography'], 'status': 'discovered', 'authority_status': 'pending',
            'collection_status': 'unvalidated', 'definition': None, 'provenance_url': parent['url'],
            'discovered_from': parent['id'], 'geography_status': 'inherited_unconfirmed'}
        if len(found) >= policy['max_discovered_links']:
            break
    return list(found.values())
