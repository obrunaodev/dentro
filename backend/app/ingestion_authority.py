"""Approve explicit directory relationships without treating model output as authority."""
import json

from collectors.banks import public_url
from collectors.archive import read_public_archive
from collectors.protocols import parse_html, parse_json, parse_spreadsheet, permitted_listing
from collectors.registry import validate_source
from collectors.authority import configured_publisher_roots
from collectors.namespaces import url_in_namespace
from .ingestion_storage import encode, identifier, identity, transaction
from .ingestion_discovery import SEMANTIC_FIELDS
from .source_registry import SourceRegistry


def _archived_record(record, definition):
    if definition['config'].get('record_reader', {}).get('mode') == 'auxiliary_event':
        from collectors.auxiliary_event_records import replay_auxiliary_record, event_recipe_digest
        if event_recipe_digest(definition['config']['record_reader']['descriptor']) != event_recipe_digest(record['listing_evidence']['auxiliary_proof']['descriptor']):
            raise ValueError('Archived auxiliary record differs from its current reader recipe')
        actual, _ = replay_auxiliary_record(record)
        return actual, record['listing_evidence']
    receipt = record.get('listing_evidence')
    if not isinstance(receipt, dict) or not public_url(receipt.get('url')) or not permitted_listing(definition, receipt['url']):
        raise ValueError('Authority evidence lacks a permitted listing receipt')
    key, digest = receipt.get('archive_key'), receipt.get('sha256')
    _, body = read_public_archive(key, digest, 10 * 1024 * 1024)
    if receipt.get('encoding_evidence') is not None:
        from collectors.html_encoding import ArchivedHtmlBody
        body = ArchivedHtmlBody(body, receipt['encoding_evidence'])
    parser = {'html': parse_html, 'json': parse_json, 'spreadsheet': parse_spreadsheet}[definition['adapter']]
    rows, _ = parser(body, definition, receipt['url'])
    matches = [row for row in rows if row['record_key'] == record['record_key']]
    if len(matches) != 1:
        raise ValueError('Authority record is absent or ambiguous in its archived listing')
    actual = matches[0]
    if 'directory_detail' in receipt:
        if sum(row.get('url') == actual.get('url') for row in rows) != 1:
            raise ValueError('Directory detail URL is claimed by multiple listing rows')
        identifier(receipt.get('directory_target_id'))
        if receipt.get('directory_definition_hash') != identity({'definition': definition}):
            raise ValueError('Directory reader changed since the two-page evidence was retained')
        from .ingestion_directory_detail import derive_directory_detail
        actual = derive_directory_detail(actual, receipt['directory_detail'], definition)
    if record.get('html_decoding') is None:
        # Pre-policy UTF-8 records remain replayable without inventing historical transport evidence.
        actual.pop('html_decoding', None)
    if any(actual.get(key) != record.get(key) for key in SEMANTIC_FIELDS):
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
    definition = qualified_definition(parent) if parent.get('definition') is not None else None
    if definition is None or not definition['config'].get('authority_directory') or not authority_current(repo, parent_id):
        return {'state': 'pending', 'reason': 'parent_directory_authority_unproven'}
    with repo.connection() as db:
        row = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?', (record_source, record_key)).fetchone()
    if row is None:
        raise ValueError('Unknown directory evidence record')
    record, receipt = _archived_record(json.loads(row['payload']), definition)
    claim = record.get('authority_claim', {})
    required = {'institution_id', 'jurisdiction', 'branch', 'publisher_role'}
    if (not required <= claim.keys() or not all(isinstance(claim[key], str) and claim[key].strip() for key in required)
            or not isinstance(record.get('institution'), str) or not record['institution'].strip()):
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
            from .ingestion_routes import guard_routes
            guard_routes(db, lease['kind'], lease['payload'])
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        chain = _authority_chain(db, parent['id'])
        if not chain:
            raise ValueError('Directory authority was revoked before approval')
        if candidate['id'] in chain:
            raise ValueError('Authority approval would create a directory cycle')
        keys = sorted(set(chain) | {candidate['id']})
        # Lock the complete set together. Shared ancestor locks followed by upgrades
        # would let simultaneous child approvals deadlock on their common parent.
        rows = {row['id']: row for row in db.execute('SELECT id,revision FROM registry_sources WHERE id IN ('
            + ','.join('?' for _ in keys) + ') ORDER BY id' + suffix, tuple(keys))}
        if _authority_chain(db, parent['id']) != chain:
            raise ValueError('Directory authority changed before approval')
        require_authority(db, parent['id'])
        if rows[parent['id']]['revision'] != parent['revision'] or rows[candidate['id']]['revision'] != revision:
            raise ValueError('Authority evidence changed before approval')
        if 'directory_detail' in receipt:
            from .ingestion_directory_detail import directory_snapshot_current
            from .ingestion_routes import RouteChanged
            if not directory_snapshot_current(db, {**record, 'listing_evidence': receipt}, record_source, parent['id'], lock=True):
                raise RouteChanged('Directory snapshot changed before authority approval')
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



def _directory_identity_matches(db, candidate, name, native_id, parent_id):
    # A shared official portal does not prove that two listed institutions are the same employer.
    from .ingestion_employers import issuer_name
    row = db.execute('SELECT payload FROM registry_sources WHERE id=?', (candidate,)).fetchone()
    if row is None:
        return False
    publisher = json.loads(row['payload'])
    proof = publisher.get('authority_evidence') or {}
    if (proof.get('parent_source_id') == parent_id
            and proof.get('scope', {}).get('institution_id') != native_id):
        return False
    organization = publisher.get('institution_id')
    organization_row = db.execute('SELECT payload FROM ingestion_organizations WHERE id=?', (organization,)).fetchone() if organization else None
    verified_name = json.loads(organization_row['payload']).get('name') if organization_row is not None else publisher.get('label')
    names = (verified_name, name)
    if any(not isinstance(value, str) or not value.strip() or len(value) > 1000 for value in names):
        return False
    return issuer_name(verified_name) == issuer_name(name)

def authority_current(repo, source_id):
    """Require a current approved chain; seeds, labels and model confidence cannot form its root."""
    identifier(source_id)
    with repo.connection() as db:
        return bool(_authority_chain(db, source_id))


def require_authority(db, source_id, lock=True):
    """Verify an authority chain, locking it for writes unless this is a read-only preview."""
    from .ingestion_routes import RouteChanged
    if type(lock) is not bool:
        raise ValueError('Invalid authority lock policy')
    identifier(source_id)
    chain = _authority_chain(db, source_id)
    if not chain:
        raise RouteChanged('Publisher authority is unresolved or revoked')
    if lock and hasattr(db, 'raw'):
        keys = sorted(chain)
        db.execute('SELECT id FROM registry_sources WHERE id IN (' + ','.join('?' for _ in keys)
                   + ') ORDER BY id FOR SHARE', tuple(keys)).fetchall()
        if _authority_chain(db, source_id, lock_snapshot=True) != chain:
            raise RouteChanged('Publisher authority changed while acquiring its snapshot locks')
        records = set()
        for key in keys:
            entry = json.loads(db.execute('SELECT payload FROM registry_sources WHERE id=?', (key,)).fetchone()['payload'])
            proof = entry.get('authority_evidence')
            if proof is not None:
                records.add((proof['record_source_id'], proof['record_key']))
        for key in sorted(records):
            db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=? FOR SHARE', key).fetchone()
    current = _authority_chain(db, source_id, lock_snapshot=lock and hasattr(db, 'raw'))
    if current != chain:
        raise RouteChanged('Publisher authority changed while acquiring its locks')
    row = db.execute('SELECT payload FROM registry_sources WHERE id=?', (source_id,)).fetchone()
    return json.loads(row['payload'])


def qualified_definition(entry):
    """Prevent a reader recipe from broadening the institution namespace that was verified."""
    if not isinstance(entry, dict) or not public_url(entry.get('url')) or not isinstance(entry.get('definition'), dict):
        raise ValueError('Publisher requires an explicit reader definition and namespace')
    definition = validate_source(entry['definition'])
    from .ingestion_organizer_authority import restrict_organizer_reader
    restrict_organizer_reader(entry, definition)
    if any(not url_in_namespace(root, entry['url']) for root, _ in configured_publisher_roots(definition)):
        raise ValueError('Reader grants a namespace outside the verified publisher')
    return definition


def publisher_scope(entry):
    """Describe the jurisdiction and publishing role explicitly covered by an authority review."""
    fields = ('jurisdiction', 'branch', 'geography', 'kind')
    if not isinstance(entry, dict) or not set(fields) <= entry.keys():
        raise ValueError('Incomplete publisher authority scope')
    return {key: entry[key] for key in fields}


def _review_is_current(entry, review):
    return (isinstance(review, dict) and type(review.get('reviewer_id')) is int and review['reviewer_id'] > 0
            and public_url(review.get('evidence_url')) and review.get('verified_namespace') == entry['url']
            and review.get('verified_scope') == publisher_scope(entry))


def _authority_chain(db, source_id, lock_snapshot=False):
    chain = {}
    while source_id not in chain and len(chain) < 16:
        row = db.execute('SELECT payload,authority_status,revision FROM registry_sources WHERE id=?', (source_id,)).fetchone()
        if row is None or row['authority_status'] != 'approved':
            return None
        entry = json.loads(row['payload'])
        chain[source_id] = _authority_fingerprint({**entry, 'authority_status': row['authority_status']})
        proof = entry.get('authority_evidence')
        if proof is None:
            review = entry.get('authority_review', {})
            return chain if _review_is_current(entry, review) else None
        if isinstance(proof, dict) and proof.get('method') in ('archived_independent_issuer_directory', 'archived_gazette_portal_edition'):
            if proof['method'] == 'archived_independent_issuer_directory':
                from .ingestion_directory_authority import verify_directory_authority
                parent_id = verify_directory_authority(db, entry, proof)
            else:
                from .ingestion_portal_probe import verify_portal_authority
                parent_id = verify_portal_authority(db, entry, proof)
            parent = db.execute('SELECT payload,authority_status FROM registry_sources WHERE id=?', (parent_id,)).fetchone() if parent_id else None
            if (parent is None or _authority_fingerprint({**json.loads(parent['payload']), 'authority_status': parent['authority_status']})
                    != proof.get('parent_authority_fingerprint')):
                return None
            source_id = parent_id
            continue
        if isinstance(proof, dict) and proof.get('method') == 'archived_institution_concurso_link':
            from .ingestion_organizer_authority import organizer_authority_parent
            parent_id = organizer_authority_parent(db, entry, proof)
            parent = db.execute('SELECT payload,authority_status FROM registry_sources WHERE id=?', (parent_id,)).fetchone() if parent_id else None
            if (parent is None or _authority_fingerprint({**json.loads(parent['payload']), 'authority_status': parent['authority_status']})
                    != proof.get('parent_authority_fingerprint')):
                return None
            source_id = parent_id
            continue
        if (not isinstance(proof, dict) or proof.get('method') != 'archived_official_directory'
                or proof.get('literal_link') != entry['url'] or not isinstance(proof.get('scope'), dict)
                or proof['scope'].get('jurisdiction') != entry['jurisdiction'] or proof['scope'].get('branch') != entry['branch']
                or any(proof['scope'].get(key) != entry['geography'][key] for key in ('state', 'municipality_id'))
                or not isinstance(proof.get('parent_source_id'), str)):
            return None
        record = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?',
                            (proof.get('record_source_id'), proof.get('record_key'))).fetchone()
        if record is None:
            return None
        receipt = proof.get('receipt')
        if isinstance(receipt, dict) and 'directory_detail' in receipt and record['revision'] != proof.get('record_revision'):
            return None
        actual = json.loads(record['payload'])
        actual_receipt = actual.get('listing_evidence')
        actual_detail = isinstance(actual_receipt, dict) and 'directory_detail' in actual_receipt
        proof_detail = isinstance(receipt, dict) and 'directory_detail' in receipt
        if actual_detail != proof_detail or actual_detail and actual_receipt != receipt:
            return None
        if actual.get('url') != proof['literal_link'] or actual.get('authority_claim') != proof['scope']:
            return None
        parent = db.execute('SELECT payload,authority_status FROM registry_sources WHERE id=?', (proof['parent_source_id'],)).fetchone()
        if (parent is None or _authority_fingerprint({**json.loads(parent['payload']), 'authority_status': parent['authority_status']})
                != proof.get('parent_authority_fingerprint')):
            return None
        if isinstance(receipt, dict) and 'directory_detail' in receipt:
            try:
                current_definition = qualified_definition(json.loads(parent['payload']))
            except ValueError:
                return None
            if receipt.get('directory_definition_hash') != identity({'definition': current_definition}):
                return None
            from .ingestion_directory_detail import directory_snapshot_current
            if not directory_snapshot_current(db, actual, proof['record_source_id'], proof['parent_source_id'], lock=lock_snapshot):
                return None
        source_id = proof['parent_source_id']
    return None


def _authority_fingerprint(entry):
    return identity({key: entry.get(key) for key in ('url', 'authority_status', 'jurisdiction', 'branch',
                     'geography', 'authority_review', 'authority_evidence')})
