"""Replay captured event records against four immutable original source objects."""
import base64
import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

from .archive import read_public_archive, validate_archive_key
from .auxiliary_api import at_pointer, qualify_script, validate_descriptor, _unique_object, _reject_nonfinite_constant
from .banks import public_url
from .authority import source_host
from .browser_client import validated_capture
from .html_encoding import decoding_identity, encoding_evidence, strict_html


def digest(value):
    """Hash finite evidence values without transport-clock or key-order ambiguity."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def event_recipe_digest(descriptor):
    """Keep the reviewed exact script/API recipe stable across newly observed shell bytes."""
    validate_descriptor(descriptor)
    return digest({key: value for key, value in descriptor.items() if key != 'page_sha256'})


def event_semantic(descriptor, title, links):
    """Bind every exposed title and literal attachment to the same reviewed event recipe."""
    validate_descriptor(descriptor)
    if not isinstance(title, str) or not title.strip() or len(title) > 2000 or not isinstance(links, list) or len(links) > 128:
        raise ValueError('Invalid bounded auxiliary event semantic input')
    return digest({'title': title, 'links': links, 'parent': descriptor['parent'],
                   'script_sha256': descriptor['script']['sha256'], 'recipe': event_recipe_digest(descriptor)})


class _Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.current = [], None
        self.excluded = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('nav', 'footer', 'header', 'aside', 'script', 'style', 'template'):
            self.excluded += 1
        if self.excluded:
            return
        if tag == 'a':
            if self.current is not None:
                raise ValueError('Nested event anchors are ambiguous')
            links = [value for key, value in attrs if key == 'href']
            self.current = {'href': links[0], 'parts': []} if len(links) == 1 and links[0] else {'href': None, 'parts': []}

    def handle_data(self, text):
        if not self.excluded and self.current is not None:
            self.current['parts'].append(text)

    def handle_endtag(self, tag):
        if tag in ('nav', 'footer', 'header', 'aside', 'script', 'style', 'template') and self.excluded:
            self.excluded -= 1
            return
        if self.excluded:
            return
        if tag == 'a' and self.current is not None:
            self.rows.append({'href': self.current['href'], 'title': ' '.join(''.join(self.current['parts']).split())})
            self.current = None
        if len(self.rows) > 2048:
            raise ValueError('Event DOM exceeds its bounded anchor inventory')


def _variants(descriptor, raw, allow_nonmember, additional=()):
    event = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite_constant)
    if not isinstance(event, dict):
        raise ValueError('Captured response must be one explicit event object')
    key = at_pointer(event, descriptor['event_key_pointer'])
    if key != descriptor['event_key']:
        if allow_nonmember and isinstance(key, str) and key.strip() and len(key) <= 128:
            return None, []
        raise ValueError('Captured response does not identify the reviewed event')
    title = at_pointer(event, descriptor['title_pointer'])
    if not isinstance(title, str) or not title.strip() or len(title) > 2000:
        raise ValueError('Invalid bounded captured event')
    variants = []
    configured = ([] if descriptor.get('pending_publication_schema') is True
                  else descriptor.get('publication_pointers', [descriptor['publications_pointer']]))
    paths = [(path, descriptor['publication_fields']) for path in configured]
    paths.extend((item['pointer'], item['fields']) for item in additional)
    for path, fields in paths:
        rows = at_pointer(event, path)
        if not isinstance(rows, list) or len(rows) > 64 or len(variants) + len(rows) > 128:
            raise ValueError('Invalid bounded captured event')
        for index, row in enumerate(rows):
            mapped = {name: at_pointer(row, pointer) for name, pointer in fields.items()}
            if (any(not isinstance(value, str) or len(value) > 8192 for value in mapped.values())
                    or not mapped['title'].strip() or not mapped['file_literal'].strip()
                    or '/' in mapped['file_literal'] or '\\' in mapped['file_literal']):
                raise ValueError('Captured publication requires a literal filename and bounded fields')
            variants.append({**mapped, 'json_pointer': path + '/' + str(index)})
    if len({row['file_literal'] for row in variants}) != len(variants):
        raise ValueError('Captured publication lists repeat a filename')
    return title, variants


def captured_event_record(descriptor, original_page, script, dom, report, permission, capture, archives, allow_nonmember=False, discover_additional=True):
    """Return one provisional record referencing separately archived DOM and exact raw API bytes."""
    validate_descriptor(descriptor)
    qualify_script(descriptor, original_page, script)
    if (type(allow_nonmember) is not bool or type(discover_additional) is not bool or not isinstance(capture, dict) or not isinstance(report, dict) or not isinstance(dom, bytes) or not 1 <= len(dom) <= 5 * 1024 * 1024
            or not isinstance(archives, dict) or set(archives) != {'dom', 'api', 'shell', 'script'}
            or capture.get('event_url') != descriptor['endpoint_url']
            or capture.get('script_url') != descriptor['script']['url']
            or capture.get('script_sha256') != descriptor['script']['sha256']):
        raise ValueError('Invalid canonical DOM or exact event capture binding')
    proof = validated_capture({'capture': report}, descriptor['canonical_page_url'], permission, capture)
    raw = base64.b64decode(proof['event']['body_base64'], validate=True)
    dom_sha = hashlib.sha256(dom).hexdigest()
    browser = getattr(dom, 'browser_evidence', None)
    if (not isinstance(browser, dict) or browser.get('url') != descriptor['canonical_page_url']
            or browser.get('representation') != 'rendered_utf8' or browser.get('sha256') != dom_sha
            or browser.get('capture') != proof):
        raise ValueError('Canonical DOM lacks its matching actual browser capture receipt')
    validate_archive_key(archives['shell'], descriptor['page_sha256'])
    validate_archive_key(archives['script'], descriptor['script']['sha256'])
    validate_archive_key(archives['dom'], dom_sha)
    validate_archive_key(archives['api'], proof['event']['sha256'])
    title, variants = _variants(descriptor, raw, allow_nonmember)
    headings = None
    if title is not None and descriptor.get('title_binding') == 'displayed_heading':
        from .document_html import DocumentHTML
        headings = DocumentHTML()
        headings.feed(strict_html(dom))
        if title.strip() not in headings.headings:
            raise ValueError('Event title no longer matches a displayed heading')
    parser = _Anchors()
    parser.feed(strict_html(dom))
    if parser.current is not None:
        raise ValueError('Unclosed event anchor is ambiguous')
    additional = []
    if headings is not None and discover_additional:
        from .auxiliary_dynamic_lists import additional_publication_lists
        additional = additional_publication_lists(descriptor, raw, parser.rows, headings.headings)
        if additional:
            title, variants = _variants(descriptor, raw, allow_nonmember, additional)
    links = []
    for variant in variants:
        matches = [row for row in parser.rows if row['href'] is not None
                   and unquote(urlsplit(row['href']).path.rsplit('/', 1)[-1]) == variant['file_literal']
                   and row['title'] == ' '.join(variant['title'].split())]
        if len(matches) != 1:
            raise ValueError('API publication has no unique literal canonical DOM anchor')
        url = urljoin(descriptor['canonical_page_url'], matches[0]['href'])
        if not public_url(url) or source_host(url) is None or urlsplit(url).scheme != 'https' or urlsplit(url).fragment:
            raise ValueError('Captured publication anchor is not a public HTTPS URL')
        links.append({**variant, 'url': url, 'label': matches[0]['title'], 'literal': matches[0]['href']})
    key = 'auxiliary:' + digest({'url': descriptor['canonical_page_url'], 'event_key': descriptor['event_key']})
    semantic = (event_semantic(descriptor, title, links) if title is not None
                else digest({'membership': 'absent', 'recipe': event_recipe_digest(descriptor), 'api_sha256': proof['event']['sha256']}))
    auxiliary = {'kind': 'auxiliary_event', 'policy': 1, 'record_key': key, 'semantic_digest': semantic,
        'recipe_digest': event_recipe_digest(descriptor), 'descriptor': descriptor, 'capture_fingerprint': proof['fingerprint'],
        'api': {**{name: value for name, value in proof['event'].items() if name != 'body_base64'}, 'archive_key': archives['api']},
        'script': proof['script'], 'capture_request': {'permission': permission, 'capture': capture},
        'shell': {'archive_key': archives['shell'], 'http_evidence': original_page.http_evidence},
        'original_script': {'archive_key': archives['script'], 'http_evidence': script.http_evidence},
        **({'discovered_publication_lists': additional} if additional else {})}
    receipt = {'url': descriptor['canonical_page_url'], 'requested_url': descriptor['canonical_page_url'],
        'sha256': dom_sha, 'archive_key': archives['dom'], 'encoding_evidence': encoding_evidence(dom),
        'auxiliary_proof': auxiliary}
    if title is None:
        return None, {**receipt, 'auxiliary_map': {}, 'auxiliary_membership': 'absent'}
    record = {'record_key': key, 'record_type': 'contest_candidate', 'title': title,
        'url': descriptor['canonical_page_url'], 'institution': None, 'published_at': None,
        'excerpt': title, 'contest_metadata': {'notice_id': None, 'lifecycle': None},
        'observed_links': links, 'record_locator': {'kind': 'auxiliary_event', 'semantic_digest': semantic},
        'html_decoding': decoding_identity(dom), 'listing_evidence': receipt}
    return record, {**receipt, 'auxiliary_map': {key: {'semantic_digest': semantic,
        'recipe_digest': event_recipe_digest(descriptor), 'parent': descriptor['parent'], 'html_decoding': record['html_decoding']}}}


def archive_captured_event(source, descriptor, original_page, script, dom, report, permission, capture, allow_nonmember=False):
    """Archive the exact DOM and API objects once before retaining their compact references."""
    from .sources import archive_response
    if (not isinstance(source, str) or re.fullmatch('[A-Za-z0-9_-]{1,128}', source) is None
            or not isinstance(dom, bytes) or not isinstance(report, dict) or not isinstance(report.get('event'), dict)):
        raise ValueError('Invalid bounded auxiliary archive input')
    # Validate the complete pair before any archive write; the replay then uses
    # the real aliases returned by the existing content-addressed archive writer.
    dom_sha = hashlib.sha256(dom).hexdigest()
    api_sha = report['event']['sha256']
    pending = {'dom': source + '/' + dom_sha, 'api': source + '/' + api_sha,
        'shell': source + '/' + hashlib.sha256(original_page).hexdigest(),
        'script': source + '/' + hashlib.sha256(script).hexdigest()}
    captured_event_record(descriptor, original_page, script, dom, report, permission, capture, pending, allow_nonmember)
    raw = base64.b64decode(report['event']['body_base64'], validate=True)
    archives = {'dom': archive_response(source, dom, dom_sha), 'api': archive_response(source, raw, api_sha),
        'shell': archive_response(source, original_page, hashlib.sha256(original_page).hexdigest()),
        'script': archive_response(source, script, hashlib.sha256(script).hexdigest())}
    return captured_event_record(descriptor, original_page, script, dom, report, permission, capture, archives, allow_nonmember)


def replay_auxiliary_record(record):
    """Rebuild a captured event from all four immutable original objects before authority use."""
    from .browser_client import RenderedBody
    from .http_cache import _ResponseBody
    if not isinstance(record, dict) or not isinstance(record.get('listing_evidence'), dict):
        raise ValueError('Auxiliary replay requires its original listing receipt')
    receipt = record['listing_evidence']
    proof = receipt.get('auxiliary_proof')
    if not isinstance(proof, dict) or proof.get('kind') != 'auxiliary_event' or proof.get('policy') != 1:
        raise ValueError('Unsupported auxiliary replay proof')
    descriptor = validate_descriptor(proof['descriptor'])
    _, shell_raw = read_public_archive(proof['shell']['archive_key'], descriptor['page_sha256'], 2 * 1024 * 1024)
    _, script_raw = read_public_archive(proof['original_script']['archive_key'], descriptor['script']['sha256'], 2 * 1024 * 1024)
    _, dom_raw = read_public_archive(receipt['archive_key'], receipt['sha256'], 5 * 1024 * 1024)
    _, api_raw = read_public_archive(proof['api']['archive_key'], proof['api']['sha256'], 1024 * 1024)
    report = {'fingerprint': proof['capture_fingerprint'], 'script': proof['script'],
        'event': {**{key: value for key, value in proof['api'].items() if key != 'archive_key'},
                  'body_base64': base64.b64encode(api_raw).decode()}}
    dom = RenderedBody(dom_raw, {'url': receipt['url'], 'representation': 'rendered_utf8',
        'sha256': receipt['sha256'], 'capture': report})
    archives = {'dom': receipt['archive_key'], 'api': proof['api']['archive_key'],
        'shell': proof['shell']['archive_key'], 'script': proof['original_script']['archive_key']}
    # Older receipts intentionally omitted unconfigured lists; replay their original interpretation.
    actual, page = captured_event_record(descriptor, _ResponseBody(shell_raw, proof['shell']['http_evidence']),
        _ResponseBody(script_raw, proof['original_script']['http_evidence']), dom, report,
        proof['capture_request']['permission'], proof['capture_request']['capture'], archives,
        discover_additional='discovered_publication_lists' in proof)
    context_fields = {'source_definition', 'research_context', 'geography', 'jurisdiction_hint', 'retain_documents'}
    if actual != {key: value for key, value in record.items() if key not in context_fields}:
        raise ValueError('Auxiliary record differs from its immutable original DOM/API evidence')
    return actual, page
