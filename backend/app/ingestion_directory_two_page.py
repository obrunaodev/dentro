"""Enumerate a verified directory whose institution websites appear on detail pages."""
import hashlib
import time

from collectors.html_encoding import encoding_evidence
from collectors.directory_details import directory_detail_website
from collectors.protocols import parse_html, permitted_listing
from collectors.request_deadline import bounded_public_requests
from collectors.sources import archive_response, fetch
from .ingestion_directory_detail import derive_directory_detail
from .ingestion_directory_handoff import directory_context
from .ingestion_discovery import retain_record
from .ingestion_listing import request_record_admission
from .ingestion_routes import RouteChanged
from .ingestion_storage import identifier, identity, transaction
from .institution_inventory import directory_entries
from .job_queue import verify_lease
from .discovery_registry import DiscoveryRegistry

HANDOFF_VERSION = 1


def scan_directory_details(repo, target_id, directory, target, policy, lease, previous=None):
    """Queue typed admissions backed by matching directory and detail archives."""
    identifier(target_id)
    if (not isinstance(directory, dict) or not isinstance(target, dict) or not isinstance(policy, dict)
            or type(policy.get('max_pages')) is not int or not 1 <= policy['max_pages'] <= 20
            or type(policy.get('request_timeout_seconds')) is not int or not 1 <= policy['request_timeout_seconds'] <= 30):
        raise ValueError('Invalid bounded directory scan')
    with transaction(repo) as db:
        pinned = directory_context(db, directory, target, target_id, lease)
        verify_lease(db, lease)
    definition = pinned['definition']
    reader = definition['config'].get('directory_detail_reader')
    if (definition['adapter'] != 'html' or not directory.get('detail_pages') or reader is None
            or reader != directory.get('detail_reader') or 'request' in definition['config']):
        raise ValueError('Two-page directory requires its matching typed HTML detail reader')
    permission = {'roots': [directory['url']], 'exact': []}
    with bounded_public_requests():
        root = fetch(directory['url'], timeout=policy['request_timeout_seconds'], permission=permission)
    root_digest = hashlib.sha256(root).hexdigest()
    root_archive = archive_response('institution_directories', root, root_digest)
    try:
        rows, listing = parse_html(root, definition, directory['url'])
        entries = directory_entries(root, directory)
    except ValueError as error:
        result = {'handoff_state': 'blocked', 'reason': str(error)[:300], 'complete': False,
                  'source_id': pinned['source_id'], 'registry_id': pinned['registry_id'],
                  'archive_key': root_archive, 'sha256': root_digest}
        return _commit_directory_scan(repo, pinned, target_id, directory, target, lease, result, [], policy)
    previous = previous if (isinstance(previous, dict) and previous.get('sha256') == root_digest
                            and previous.get('two_page_handoff_version') == HANDOFF_VERSION) else {}
    continuing = previous.get('page_details_complete') is not True
    processed = set(previous.get('processed_detail_urls', [])) if continuing else set()
    attempts = dict(previous.get('detail_attempts', {})) if continuing else {}
    observations = dict(previous.get('detail_observations', {}))
    entries.sort(key=lambda item: attempts.get(item['url'], 0))
    row_index, url_counts = {}, {}
    for row in rows:
        key = (row.get('url'), row.get('title'), row.get('institution'), row.get('authority_claim', {}).get('branch'))
        row_index.setdefault(key, []).append(row)
        url_counts[row.get('url')] = url_counts.get(row.get('url'), 0) + 1
    inspection = {'reader': reader, 'definition': definition, 'root': root, 'root_sha256': root_digest,
                  'root_archive': root_archive, 'root_url': directory['url'], 'target_id': target_id,
                  'permission': permission, 'timeout': policy['request_timeout_seconds']}
    errors, count, records = [], 0, []
    for item in entries:
        if item['url'] in processed or count >= policy['max_pages']:
            continue
        count += 1
        attempts[item['url']] = attempts.get(item['url'], 0) + 1
        observations[item['url']] = {'state': 'unverified'}
        matches = row_index.get((item['url'], item['label'], item['label'], item['branch']), [])
        if len(matches) != 1 or url_counts.get(item['url']) != 1 or not permitted_listing(definition, item['url']):
            errors.append({'url': item['url'], 'error': 'DirectoryRowUnresolved'})
            continue
        claim = matches[0].get('authority_claim', {})
        if (claim.get('publisher_role') != 'institution' or not isinstance(claim.get('institution_id'), str)
                or not claim['institution_id'].strip() or any(claim.get(key) != directory.get(key)
                    for key in ('jurisdiction', 'branch', 'state', 'municipality_id'))):
            errors.append({'url': item['url'], 'error': 'DirectoryScopeUnresolved'})
            continue
        try:
            records.append(_inspect_directory_detail(item, matches[0], inspection, observations))
            processed.add(item['url'])
        except (OSError, ValueError) as error:
            observations[item['url']] = {**observations[item['url']], 'state': 'failed'}
            errors.append({'url': item['url'], 'error': type(error).__name__, 'message': str(error)[:300]})
    pending = [item['url'] for item in entries if item['url'] not in processed]
    inventory = _inventory_rows(rows, directory)
    result = {'handoff_state': 'requested', 'source_id': pinned['source_id'], 'registry_id': pinned['registry_id'],
            'two_page_handoff_version': HANDOFF_VERSION,
            'directory_url': directory['url'], 'archive_key': root_archive, 'sha256': root_digest,
            'institutions_observed': len(entries),
            'publisher_revision': pinned['publisher_revision'], 'reader_revision': pinned['reader_revision'],
            'directory_input_hash': identity({'directory': directory, 'target': target}),
            'observed_institutions': inventory,
            'unresolved_directory_rows': len(rows) - len(inventory),
            'records_retained': len(records), 'processed_detail_urls': sorted(processed),
            'pending_detail_urls': pending, 'detail_attempts': attempts,
            'detail_observations': observations,
            'page_details_complete': not pending, 'next_page_url': listing.get('next_url'),
            'complete_scan': not pending and not listing.get('next_url'),
            'errors': errors, 'complete': False,
            'meaning': 'Details on the observed page were checked; pagination and source coverage are not yet proven.'}
    return _commit_directory_scan(repo, pinned, target_id, directory, target, lease, result, records, policy)


def _inventory_rows(rows, directory):
    """Preserve directory identities independently of later detail-page success."""
    scope = ('jurisdiction', 'branch', 'state', 'municipality_id')
    result = []
    for row in rows:
        claim = row.get('authority_claim', {})
        if (not isinstance(claim, dict) or claim.get('publisher_role') != 'institution'
                or not isinstance(claim.get('institution_id'), str) or not claim['institution_id'].strip()
                or not isinstance(row.get('institution'), str) or not row['institution'].strip()
                or any(claim.get(key) != directory.get(key) for key in scope)):
            continue
        result.append({'record_key': row['record_key'], 'institution_id': claim['institution_id'],
                       'name': row['institution'], 'detail_url': row.get('url'), 'scope': claim})
    return result


def _inspect_directory_detail(item, row, context, observations):
    with bounded_public_requests():
        detail = fetch(item['url'], timeout=context['timeout'], permission=context['permission'])
    digest = hashlib.sha256(detail).hexdigest()
    archive = archive_response('institution_directory_details', detail, digest)
    observations[item['url']] = {'state': 'observed', 'sha256': digest, 'archive_key': archive}
    website, name = directory_detail_website(item, context['reader'], detail)
    detail_receipt = {'url': item['url'], 'sha256': digest, 'archive_key': archive,
                      'reader': context['reader'], 'identity': name, 'website_url': website,
                      'encoding_evidence': encoding_evidence(detail)}
    definition = context['definition']
    record = derive_directory_detail(row, detail_receipt, definition)
    record['listing_evidence'] = {'url': context['root_url'], 'sha256': context['root_sha256'],
        'archive_key': context['root_archive'], 'encoding_evidence': encoding_evidence(context['root']),
        'directory_detail': detail_receipt, 'directory_target_id': context['target_id'],
        'directory_definition_hash': identity({'definition': {key: value for key, value in definition.items()
                                                               if key != 'registry_id'}})}
    return record


def _commit_directory_scan(repo, pinned, target_id, directory, target, lease, result, records, policy):
    with transaction(repo) as db:
        current = directory_context(db, directory, target, target_id, lease)
        if current != pinned:
            raise RouteChanged('Directory authority, reader or route changed during collection')
        blocked = result['handoff_state'] == 'blocked'
        delay = policy['failure_retry_seconds'] if blocked else 60 if result.get('pending_detail_urls') else policy['review_retry_seconds']
        DiscoveryRegistry(repo).record(target_id, 'blocked' if blocked else 'unresolved', result,
                                       int(time.time()) + delay, lease, transaction=db)
        for record in sorted(records, key=lambda item: item['record_key']):
            revision = retain_record(db, current['source_id'], record)
            request_record_admission(db, repo, current['source_id'], record['record_key'], revision, current['fence'], 'current')
        verify_lease(db, lease)
    return result
