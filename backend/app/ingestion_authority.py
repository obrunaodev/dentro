"""Approve explicit directory relationships without treating model output as authority."""
import hashlib
import json
import os
import re
from pathlib import Path

from collectors.banks import public_url
from collectors.protocols import parse_html, parse_json, parse_spreadsheet, permitted_listing
from collectors.registry import validate_source
from .ingestion_storage import encode, identifier, identity, transaction
from .job_queue import verify_lease
from .source_registry import SourceRegistry


def _archived_record(record, definition):
    receipt = record.get('listing_evidence')
    if not isinstance(receipt, dict) or not public_url(receipt.get('url')) or not permitted_listing(definition, receipt['url']):
        raise ValueError('Authority evidence lacks a permitted listing receipt')
    key, digest = receipt.get('archive_key'), receipt.get('sha256')
    if (not isinstance(key, str) or not re.fullmatch(r'[a-z0-9_]+/[a-f0-9]{64}', key)
            or digest != key.split('/')[1]):
        raise ValueError('Authority evidence lacks an immutable archive locator')
    root = Path(os.environ.get('DENTRO_SOURCE_ARCHIVE', str(Path(os.environ.get('DENTRO_DATA_DIR', './data')) / 'source-archive'))).resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root) or path.stat().st_size > 10 * 1024 * 1024:
        raise ValueError('Authority archive exceeds its permitted boundary')
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != digest:
        raise ValueError('Authority archive integrity mismatch')
    parser = {'html': parse_html, 'json': parse_json, 'spreadsheet': parse_spreadsheet}[definition['adapter']]
    rows, _ = parser(body, definition, receipt['url'])
    matches = [row for row in rows if row['record_key'] == record['record_key']]
    if len(matches) != 1:
        raise ValueError('Authority record is absent or ambiguous in its archived listing')
    actual = matches[0]
    if any(actual.get(key) != record.get(key) for key in ('url', 'institution', 'authority_claim', 'field_evidence')):
        raise ValueError('Authority record does not match archived evidence')
    return actual, receipt


def approve_directory_record(repo, source_id, expected_revision, parent_id, record_source, record_key, service, lease=None):
    """Approve one institution link after reparsing trusted, archived, scope-specific evidence."""
    for value in (source_id, parent_id, record_source, record_key, service):
        identifier(value)
    if type(expected_revision) is not int or expected_revision < 1 or source_id == parent_id:
        raise ValueError('Invalid authority assessment revision')
    registry = SourceRegistry(repo)
    parent, candidate = registry.get(parent_id), registry.get(source_id)
    if parent is None or candidate is None:
        raise ValueError('Unknown authority assessment source')
    if candidate['authority_status'] == 'rejected':
        return {'state': 'rejected', 'reason': 'administrator_rejection_preserved'}
    definition = validate_source(parent['definition']) if parent.get('definition') is not None else None
    if definition is None or not definition['config'].get('authority_directory') or not authority_current(repo, parent_id):
        return {'state': 'pending', 'reason': 'parent_directory_authority_unproven'}
    with repo.connection() as db:
        row = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?', (record_source, record_key)).fetchone()
    if row is None:
        raise ValueError('Unknown directory evidence record')
    record, receipt = _archived_record(json.loads(row['payload']), definition)
    claim = record.get('authority_claim', {})
    required = {'institution_id', 'jurisdiction', 'branch', 'publisher_role'}
    if not required <= claim.keys() or not all(isinstance(claim[key], str) and claim[key].strip() for key in required):
        return {'state': 'pending', 'reason': 'institution_or_scope_evidence_incomplete'}
    expected = {'jurisdiction': candidate['jurisdiction'], 'branch': candidate['branch'],
                'state': candidate['geography']['state'], 'municipality_id': candidate['geography']['municipality_id']}
    if (candidate['kind'] != 'institution' or claim['publisher_role'] != 'institution'
            or record['url'] != candidate['url'] or any(claim.get(key) != value for key, value in expected.items())):
        return {'state': 'pending', 'reason': 'directory_relationship_or_scope_mismatch'}
    return _commit_directory_approval(repo, registry, candidate, expected_revision, parent, row['revision'],
                                      record_source, record, receipt, service, lease)


def _commit_directory_approval(repo, registry, candidate, revision, parent, record_revision, record_source, record, receipt, service, lease):
    with transaction(repo) as db:
        if lease is not None:
            verify_lease(db, lease)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        rows = {row['id']: row for row in db.execute('SELECT id,revision FROM registry_sources WHERE id IN (?,?) ORDER BY id' + suffix,
                                                     tuple(sorted((parent['id'], candidate['id']))))}
        if rows[parent['id']]['revision'] != parent['revision'] or rows[candidate['id']]['revision'] != revision:
            raise ValueError('Authority evidence changed before approval')
        latest = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                            (record_source, record['record_key'])).fetchone()
        if latest is None or latest['revision'] != record_revision:
            raise ValueError('Directory record changed before approval')
        claim = record['authority_claim']
        institution = 'organization:' + identity({'directory': parent['id'], 'native_id': claim['institution_id']})
        proof = {'method': 'archived_official_directory', 'policy_version': 1, 'service': service,
                 'parent_source_id': parent['id'], 'parent_revision': parent['revision'],
                 'parent_authority_fingerprint': _authority_fingerprint(parent),
                 'record_source_id': record_source, 'record_key': record['record_key'], 'record_revision': record_revision,
                 'institution_id': institution, 'literal_link': record['url'], 'scope': claim, 'receipt': receipt,
                 'evidence_location': record['field_evidence']}
        candidate.update(authority_status='approved', institution_id=institution, authority_evidence=proof)
        db.execute('INSERT INTO ingestion_organizations VALUES (?,?) ON CONFLICT DO NOTHING',
                   (institution, encode({'identifier': claim['institution_id'], 'name': record['institution'], 'evidence': proof})))
        registry.revise(candidate, revision, 'deterministic_authority', lease=lease, transaction=db)
        db.execute('UPDATE ingestion_channels SET organization_id=? WHERE id=(SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?)',
                   (institution, candidate['id']))
    return {'state': 'approved', 'evidence': proof}


def authority_current(repo, source_id):
    """Require a current approved chain; seeds, labels and model confidence cannot form its root."""
    identifier(source_id)
    seen = set()
    with repo.connection() as db:
        while source_id not in seen and len(seen) < 16:
            seen.add(source_id)
            row = db.execute('SELECT payload,authority_status,revision FROM registry_sources WHERE id=?', (source_id,)).fetchone()
            if row is None or row['authority_status'] != 'approved':
                return False
            entry = json.loads(row['payload'])
            proof = entry.get('authority_evidence')
            if proof is None:
                review = entry.get('authority_review', {})
                return type(review.get('reviewer_id')) is int and review['reviewer_id'] > 0 and public_url(review.get('evidence_url'))
            if (proof.get('method') != 'archived_official_directory' or proof.get('literal_link') != entry['url']
                    or proof.get('scope', {}).get('jurisdiction') != entry['jurisdiction']
                    or proof.get('scope', {}).get('branch') != entry['branch']
                    or any(proof.get('scope', {}).get(key) != entry['geography'][key] for key in ('state', 'municipality_id'))):
                return False
            parent = db.execute('SELECT payload,authority_status FROM registry_sources WHERE id=?', (proof['parent_source_id'],)).fetchone()
            if (parent is None or _authority_fingerprint({**json.loads(parent['payload']), 'authority_status': parent['authority_status']})
                    != proof['parent_authority_fingerprint']):
                return False
            source_id = proof['parent_source_id']
    return False


def _authority_fingerprint(entry):
    return identity({key: entry.get(key) for key in ('url', 'authority_status', 'jurisdiction', 'branch',
                     'geography', 'authority_review', 'authority_evidence')})
