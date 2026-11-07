"""Qualify a single observed organizer event without granting its API host."""
import hashlib
import re
from urllib.parse import urljoin, urlsplit

from collectors.auxiliary_api import _ScriptLinks, qualify_script, transport_receipt
from collectors.auxiliary_event_protocol import validate_auxiliary_reader
from collectors.auxiliary_event_records import archive_captured_event
from collectors.auxiliary_recipe_discovery import infer_event_mapping
from collectors.browser_client import render_application_shell
from collectors.registry import validate_source
from collectors.sources import AUXILIARY_LIMIT, LIMIT
from .ingestion_authority import _authority_fingerprint


def discover_event_reader(candidate, body, fetch):
    """Derive an exact event reader from literal script and scoped browser evidence."""
    page = candidate['url']
    witness = _event_witness(page, getattr(body, 'browser_evidence', {}))
    if witness is None:
        return None
    shell = fetch(page, headers={'Accept': 'text/html'}, permission={'roots': [], 'exact': [page]},
                  timeout=20, limit=AUXILIARY_LIMIT)
    transport_receipt(shell, page, AUXILIARY_LIMIT)
    event = witness['url'].split('?', 1)[0]
    prefix = event.rsplit('/', 1)[0]
    scripts = _scripts(page, shell)
    matched = []
    for script_url in scripts:
        script = fetch(script_url, headers={'Accept': 'application/javascript'},
                       permission={'roots': [], 'exact': [script_url]}, timeout=20, limit=AUXILIARY_LIMIT)
        transport_receipt(script, script_url, AUXILIARY_LIMIT)
        if re.search(rb'(["\'])' + re.escape(prefix.encode()) + rb'\1', script):
            matched.append((script_url, script))
    if len(matched) != 1:
        return None
    script_url, script = matched[0]
    digest = hashlib.sha256(script).hexdigest()
    capture = {'event_url': event, 'script_url': script_url, 'script_sha256': digest,
        'cache_buster': {'parameter': '_', 'type': 'ascii_decimal', 'observed_dependency': witness}}
    permission = {'roots': [], 'exact': [page, event, script_url]}
    dom = render_application_shell(page, shell, LIMIT, permission=permission, capture=capture)
    report = dom.browser_evidence['capture']
    mapping = infer_event_mapping(page, dom, report)
    authority = candidate['authority_evidence']
    descriptor = {'version': 1, 'canonical_page_url': page, 'endpoint_url': event, 'title_binding': 'displayed_heading', **mapping,
        'page_sha256': hashlib.sha256(shell).hexdigest(),
        'script': {'url': script_url, 'sha256': digest, 'endpoint_literal': prefix},
        'parent': {'registry_id': candidate['id'], 'authority_fingerprint': _authority_fingerprint(candidate),
            'organizer_link_id': authority['organizer_link_id'],
            'organizer_link_fingerprint': authority['organizer_link_fingerprint']}}
    qualify_script(descriptor, shell, script)
    reader = {'mode': 'auxiliary_event', 'descriptor': descriptor, 'capture': capture, 'shell_policy': 'current_exact_script'}
    validate_auxiliary_reader(reader)
    record, receipt = archive_captured_event(candidate['id'], descriptor, shell, script, dom, report, permission, capture)
    if record is None:
        return None
    definition = {**candidate['reader_template'], 'config': {'record_reader': reader}}
    return validate_source(definition), receipt


def _event_witness(page, evidence):
    report = evidence.get('denied_dependencies') if isinstance(evidence, dict) else None
    if not isinstance(report, dict) or report.get('truncated') is not False:
        return None
    route = urlsplit(page).path.rstrip('/').rsplit('/', 1)[-1]
    matches = []
    for item in report.get('items', []):
        if not isinstance(item, dict) or item.get('reason') != 'permission_denied' or item.get('frame_url') != page:
            continue
        url = item.get('url', '')
        parsed = urlsplit(url)
        if (parsed.path.rstrip('/').rsplit('/', 1)[-1] == route and re.fullmatch(r'_=[0-9]{1,20}', parsed.query)
                and parsed.scheme == 'https' and parsed.hostname and not parsed.fragment):
            matches.append(item)
    return matches[0] if len(matches) == 1 else None


def _scripts(page, shell):
    parser = _ScriptLinks()
    parser.feed(shell.decode('utf-8', errors='strict'))
    origin = urlsplit(page)
    prefix = origin.path.rsplit('/', 1)[0] + '/'
    urls = sorted({urljoin(page, item) for item in parser.links})
    matches = [url for url in urls if (urlsplit(url).scheme, urlsplit(url).netloc) == (origin.scheme, origin.netloc)
               and urlsplit(url).path.startswith(prefix) and not urlsplit(url).query and not urlsplit(url).fragment]
    return matches if len(matches) <= 8 else []
