"""Execute an explicitly reviewed single-event browser/API reader without provider-specific routes."""
import hashlib

from .auxiliary_api import validate_descriptor, qualify_script, transport_receipt, observed_script_count
from .auxiliary_event_records import archive_captured_event
from .browser_client import capture_fingerprint, render_application_shell

MODE = 'auxiliary_event'


def validate_auxiliary_reader(reader):
    """Accept only a reviewed exact event recipe and its bounded browser capture policy."""
    if (not isinstance(reader, dict) or set(reader) != {'mode', 'descriptor', 'capture', 'shell_policy'} or reader['mode'] != MODE
            or reader['shell_policy'] != 'current_exact_script'):
        raise ValueError('Invalid explicit auxiliary event reader')
    descriptor = validate_descriptor(reader['descriptor'])
    permission = {'roots': [], 'exact': [descriptor['canonical_page_url'], descriptor['endpoint_url'], descriptor['script']['url']]}
    capture_fingerprint(descriptor['canonical_page_url'], permission, reader['capture'])
    capture = reader['capture']
    if (capture['event_url'] != descriptor['endpoint_url'] or capture['script_url'] != descriptor['script']['url']
            or capture['script_sha256'] != descriptor['script']['sha256']):
        raise ValueError('Auxiliary reader capture differs from its reviewed recipe')
    return permission


def collect_auxiliary_event(source, result, cursor, fetch):
    """Retain one event's captured originals; no institution-wide exhaustion is inferred."""
    from .sources import AUXILIARY_LIMIT, LIMIT
    reader = source['config']['record_reader']
    permission = validate_auxiliary_reader(reader)
    descriptor = reader['descriptor']
    if source['url'] != descriptor['canonical_page_url'] or source['role'] != 'organizer':
        raise ValueError('Auxiliary protocol is restricted to its institution-approved exact organizer page')
    # Explicit Accept preserves raw HTTP shell/script instead of applying the
    # generic shell renderer before the reviewed capture has been qualified.
    shell = fetch(source['url'], headers={'Accept': 'text/html'}, timeout=20, limit=AUXILIARY_LIMIT,
                  permission={'roots': [], 'exact': [source['url']]})
    script = fetch(descriptor['script']['url'], headers={'Accept': 'application/javascript'}, timeout=20, limit=AUXILIARY_LIMIT,
                   permission={'roots': [], 'exact': [descriptor['script']['url']]})
    transport_receipt(shell, descriptor['canonical_page_url'], 2 * 1024 * 1024)
    transport_receipt(script, descriptor['script']['url'], 2 * 1024 * 1024)
    if observed_script_count(descriptor, shell) != 1:
        return _dependency_gap(source, result, cursor, descriptor, shell, script, 'reviewed_script_reference_changed')
    if hashlib.sha256(script).hexdigest() != descriptor['script']['sha256']:
        return _dependency_gap(source, result, cursor, descriptor, shell, script)
    observed = {**descriptor, 'page_sha256': hashlib.sha256(shell).hexdigest()}
    qualify_script(observed, shell, script)
    dom = render_application_shell(source['url'], shell, LIMIT, permission=permission, capture=reader['capture'])
    record, receipt = archive_captured_event(source['id'], observed, shell, script, dom,
        dom.browser_evidence['capture'], permission, reader['capture'], allow_nonmember=True)
    count = 1 if record is not None else 0
    page = {**receipt, 'page': cursor['page'], 'request_cursor': dict(cursor), 'observations': count,
        'publisher_count': count, 'publisher_total': None, 'next_cursor': dict(cursor),
        'exhaustion': 'unknown', 'raw_rows': 1, 'unresolved_rows': 1 - count}
    result.update(url=receipt['url'], sha256=receipt['sha256'], archive_key=receipt['archive_key'])
    result['search_batch'] = {'pages': [page], 'pages_processed': 1, 'next_cursor': dict(cursor),
        'listing_complete': False, 'start_date': cursor['start_date'], 'end_date': cursor['end_date'],
        'failure': None, 'blocked': 'pagination_unproven' if count else 'auxiliary_event_not_present',
        'listing_checked_at': result['checked_at'], 'requested_window': {
            'from_date': cursor['start_date'], 'to_date': cursor['end_date']},
        'observed_date_bounds': None, 'historical_coverage_verified': False}
    if record is None:
        return []
    record.update(source_definition={key: value for key, value in source.items() if key != 'research_context'},
        research_context=source.get('research_context', {}), geography=source['geography'], jurisdiction_hint=source['jurisdiction'])
    return [record]


def _dependency_gap(source, result, cursor, descriptor, shell, script, reason='reviewed_script_digest_changed'):
    from .sources import archive_response
    gap = {'reason': reason, 'descriptor': descriptor,
        'shell': {**shell.http_evidence, 'archive_key': archive_response(source['id'], shell, hashlib.sha256(shell).hexdigest())},
        'script': {**script.http_evidence, 'archive_key': archive_response(source['id'], script, hashlib.sha256(script).hexdigest())}}
    receipt = {'url': source['url'], 'requested_url': source['url'], 'sha256': hashlib.sha256(shell).hexdigest(),
        'archive_key': gap['shell']['archive_key'], 'auxiliary_dependency_gap': gap,
        'observations': 0, 'raw_rows': 0, 'unresolved_rows': 1, 'exhaustion': 'unknown'}
    result.update(url=source['url'], sha256=receipt['sha256'], archive_key=receipt['archive_key'])
    result['search_batch'] = {'pages': [receipt], 'pages_processed': 1, 'next_cursor': dict(cursor),
        'listing_complete': False, 'start_date': cursor['start_date'], 'end_date': cursor['end_date'],
        'failure': None, 'blocked': 'auxiliary_dependency_unqualified', 'listing_checked_at': result['checked_at'],
        'requested_window': {'from_date': cursor['start_date'], 'to_date': cursor['end_date']},
        'historical_coverage_verified': False, 'observed_date_bounds': None}
    return []
