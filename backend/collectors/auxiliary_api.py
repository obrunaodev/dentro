"""Unwired JSON-event primitives; database parent/current-head and commit fencing are separate."""
import hashlib
import json
import math
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from .banks import public_url
from .html_encoding import strict_html


class _ScriptLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            values = [value for name, value in attrs if name == 'src']
            if len(values) == 1 and values[0]:
                self.links.append(values[0])


def exact_public_url(value):
    """Accept a finite credential-free HTTPS endpoint, never an implicit host grant."""
    if (not isinstance(value, str) or len(value) > 4096 or not public_url(value)
            or urlsplit(value).scheme != 'https' or urlsplit(value).fragment or urlsplit(value).query):
        raise ValueError('Auxiliary transport requires an exact public HTTPS URL without query')
    return value


def validate_descriptor(value):
    """Validate reviewed recipe data independently of any provider field names."""
    required = {'version', 'canonical_page_url', 'endpoint_url', 'event_key', 'event_key_pointer',
                'title_pointer', 'publications_pointer', 'publication_fields', 'page_sha256', 'script', 'parent',
                'route_key', 'event_key_comparison'}
    if (not isinstance(value, dict) or not required <= set(value) <= required | {'title_binding', 'publication_pointers', 'pending_publication_schema'}
            or type(value['version']) is not int or value['version'] != 1
            or 'title_binding' in value and value['title_binding'] != 'displayed_heading'):
        raise ValueError('Invalid auxiliary event descriptor')
    for name in ('canonical_page_url', 'endpoint_url'):
        exact_public_url(value[name])
    if not isinstance(value['event_key'], str) or re.fullmatch('[A-Za-z0-9_-]{1,128}', value['event_key']) is None:
        raise ValueError('Invalid explicit event discriminator')
    if not isinstance(value['page_sha256'], str) or re.fullmatch('[a-f0-9]{64}', value['page_sha256']) is None:
        raise ValueError('Invalid original event-page digest')
    pending = value.get('pending_publication_schema') is True
    if 'pending_publication_schema' in value and (not pending or value.get('title_binding') != 'displayed_heading'
            or value['publications_pointer'] is not None or value['publication_fields'] is not None
            or 'publication_pointers' in value):
        raise ValueError('Invalid pending publication schema')
    for name in ('event_key_pointer', 'title_pointer') if pending else ('event_key_pointer', 'title_pointer', 'publications_pointer'):
        pointer_parts(value[name])
    if not pending:
        pointers = value.get('publication_pointers', [value['publications_pointer']])
        if (not isinstance(pointers, list) or not 1 <= len(pointers) <= 4
                or any(not isinstance(pointer, str) for pointer in pointers)
                or len(set(pointers)) != len(pointers) or pointers[0] != value['publications_pointer']):
            raise ValueError('Invalid bounded publication lists')
        for pointer in pointers:
            pointer_parts(pointer)
        fields = value['publication_fields']
        if not isinstance(fields, dict) or set(fields) != {'title', 'file_literal', 'date_literal'}:
            raise ValueError('Publication fields must be explicit literal mappings')
        for pointer in fields.values():
            pointer_parts(pointer)
    script = value['script']
    if not isinstance(script, dict) or set(script) != {'url', 'sha256', 'endpoint_literal'}:
        raise ValueError('Invalid observed application-script proof')
    exact_public_url(script['url'])
    exact_public_url(script['endpoint_literal'])
    if not isinstance(script['sha256'], str) or re.fullmatch('[a-f0-9]{64}', script['sha256']) is None:
        raise ValueError('Invalid application-script digest')
    route = value['route_key']
    if (not isinstance(route, str) or re.fullmatch('[A-Za-z0-9_-]{1,128}', route) is None
            or value['event_key_comparison'] not in ('exact', 'ascii_casefold')
            or urlsplit(value['canonical_page_url']).path.rstrip('/').split('/')[-1] != route):
        raise ValueError('Invalid exact canonical event route mapping')
    expected = value['event_key'] if value['event_key_comparison'] == 'exact' else value['event_key'].lower()
    compared = route if value['event_key_comparison'] == 'exact' else route.lower()
    if expected != compared:
        raise ValueError('Event discriminator does not correspond to canonical route')
    if value['endpoint_url'] != script['endpoint_literal'].rstrip('/') + '/' + route:
        raise ValueError('Endpoint must be the declared literal prefix and exact event key')
    return value


def pointer_parts(pointer):
    """Accept bounded literal RFC6901 paths without wildcard or recursive traversal."""
    if (not isinstance(pointer, str) or len(pointer) > 512 or not pointer.startswith('/')
            or len(pointer.split('/')) > 17 or re.search(r'~(?![01])', pointer)):
        raise ValueError('Invalid bounded JSON pointer')
    return [part.replace('~1', '/').replace('~0', '~') for part in pointer[1:].split('/')]


def at_pointer(value, pointer):
    """Resolve only explicit object keys or canonical array indices."""
    for part in pointer_parts(pointer):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and re.fullmatch('0|[1-9][0-9]*', part) and int(part) < len(value):
            value = value[int(part)]
        else:
            raise ValueError('Required event JSON pointer is absent')
    return value


def transport_receipt(body, url, limit):
    """Keep actual transport URL and immutable bytes separate from canonical event identity."""
    if not isinstance(body, bytes) or len(body) > limit:
        raise ValueError('Auxiliary source exceeded its byte limit')
    receipt = getattr(body, 'http_evidence', None)
    if (not isinstance(receipt, dict) or receipt.get('url') != url or receipt.get('final_url') != url
            or type(receipt.get('status')) is not int or receipt['status'] not in (200, 304) or receipt.get('sha256') != hashlib.sha256(body).hexdigest()
            or type(receipt.get('checked_at')) not in (int, float)
            or not math.isfinite(receipt['checked_at']) or receipt['checked_at'] <= 0):
        raise ValueError('Auxiliary source requires its exact successful original HTTP receipt')
    if receipt['status'] == 304:
        from .http_cache import FULL_CHECK_SECONDS
        full = receipt.get('full_checked_at')
        if (type(receipt.get('schema')) is not int or receipt['schema'] != 1
                or type(full) not in (int, float) or not math.isfinite(full) or full <= 0
                or not 0 <= receipt['checked_at'] - full <= FULL_CHECK_SECONDS):
            raise ValueError('Cached auxiliary response lacks its bounded original full-check receipt')
    return receipt


def observed_script_count(descriptor, page):
    """Count exact reviewed script references in successfully observed bounded shell bytes."""
    validate_descriptor(descriptor)
    transport_receipt(page, descriptor['canonical_page_url'], 2 * 1024 * 1024)
    links = _ScriptLinks()
    links.feed(strict_html(page))
    return [urljoin(descriptor['canonical_page_url'], link) for link in links.links].count(descriptor['script']['url'])


def qualify_script(descriptor, page, script):
    """Replay observed page-to-script bytes without treating the script as legal authority."""
    validate_descriptor(descriptor)
    transport_receipt(page, descriptor['canonical_page_url'], 2 * 1024 * 1024)
    transport_receipt(script, descriptor['script']['url'], 2 * 1024 * 1024)
    if (hashlib.sha256(page).hexdigest() != descriptor['page_sha256']
            or hashlib.sha256(script).hexdigest() != descriptor['script']['sha256']):
        raise ValueError('Reviewed event page or application-script bytes changed')
    if observed_script_count(descriptor, page) != 1:
        raise ValueError('Application script is absent or ambiguous in the original event page')
    literal = re.escape(descriptor['script']['endpoint_literal'])
    if re.search(r'([\"\'])' + literal + r'\1', script.decode('utf-8')) is None:
        raise ValueError('Reviewed endpoint literal is absent from the original application script')


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate event JSON keys are ambiguous')
        result[key] = value
    return result


def _reject_nonfinite_constant(value):
    raise ValueError('Non-finite constants are not valid event JSON')


def parse_event(descriptor, body):
    """Return one provisional event and separate literal publication variants, without ownership grants."""
    validate_descriptor(descriptor)
    receipt = transport_receipt(body, descriptor['endpoint_url'], 1024 * 1024)
    if str(receipt.get('content_type', '')).split(';')[0].strip().lower() != 'application/json':
        raise ValueError('Auxiliary endpoint did not return explicit JSON')
    event = json.loads(body.decode('utf-8'), object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite_constant)
    if not isinstance(event, dict) or at_pointer(event, descriptor['event_key_pointer']) != descriptor['event_key']:
        raise ValueError('Response does not identify the one explicitly selected event')
    title = at_pointer(event, descriptor['title_pointer'])
    if not isinstance(title, str) or not title.strip() or len(title) > 2000:
        raise ValueError('Invalid bounded event title or publication list')
    variants = []
    for path in descriptor.get('publication_pointers', [descriptor['publications_pointer']]):
        rows = at_pointer(event, path)
        if not isinstance(rows, list) or len(rows) > 64 or len(variants) + len(rows) > 128:
            raise ValueError('Invalid bounded event title or publication list')
        for index, row in enumerate(rows):
            mapped = {name: at_pointer(row, pointer) for name, pointer in descriptor['publication_fields'].items()}
            if any(not isinstance(value, str) or len(value) > 8192 for value in mapped.values()) or not mapped['title'].strip() or not mapped['file_literal'].strip():
                raise ValueError('Publication fields must remain bounded literal strings')
            variants.append({**mapped, 'json_pointer': path + '/' + str(index)})
    if len({row['file_literal'] for row in variants}) != len(variants):
        raise ValueError('Publication lists repeat a filename')
    return {'event': {'canonical_page_url': descriptor['canonical_page_url'], 'event_key': descriptor['event_key'],
                      'title': title, 'legal_identity': 'unconfirmed', 'lifecycle': 'unconfirmed'},
            'publication_variants': variants, 'response_receipt': receipt, 'file_permissions': []}


def fetch_event(descriptor, page, script, fetch):
    """Fetch one exact GET; callers must separately check current database parent and fence commit."""
    if not callable(fetch):
        raise ValueError('Auxiliary transport requires a fetch boundary')
    qualify_script(descriptor, page, script)
    permission = {'roots': [], 'exact': [descriptor['endpoint_url']]}
    return parse_event(descriptor, fetch(descriptor['endpoint_url'], permission=permission, timeout=15, limit=1024 * 1024))
