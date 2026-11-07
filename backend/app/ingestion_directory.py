"""Connect archived official directory rows to institution discovery without model approval."""
import time

from collectors.registry import applicable_branch
from .ingestion_admission import _record_disposition, _acknowledge_admission
from .ingestion_authority import approve_directory_record, authority_current, _directory_identity_matches
from .ingestion_record_context import require_record_context
from .ingestion_routes import guard_routes
from .ingestion_storage import encode, identity, transaction
from .job_queue import Acknowledged
from .source_registry import SourceRegistry, validate_entry


def discover_directory_record(repo, job, context):
    """Retain a directory row's explicit approval or unresolved reason and acknowledge its task."""
    if (not isinstance(context, dict) or not isinstance(job, dict)
            or job.get('kind') != 'ingestion_admission' or not isinstance(job.get('payload'), dict)
            or context.get('definition', {}).get('config', {}).get('authority_directory') is not True):
        raise ValueError('Directory discovery requires an explicitly configured official directory')
    if any(job['payload'].get(key) != context.get(key) for key in ('source_id', 'record_key', 'record_revision')):
        raise ValueError('Directory task does not match its evidence context')
    entry, reason = _directory_entry(repo, context)
    decision = {'state': 'pending', 'reason': reason, 'candidate_id': None}
    if entry is not None:
        decision = _discover_institution(repo, job, context, entry)
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        require_record_context(db, context)
        db.execute('''INSERT INTO ingestion_directory_decisions VALUES (?,?,?,?,?)
            ON CONFLICT(source_id,record_key,record_revision) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at''',
            (context['source_id'], context['record_key'], context['record_revision'], encode(decision), int(time.time())))
        _record_disposition(db, context, {'reason': 'institution_directory_record'})
        _acknowledge_admission(db, job)
    return Acknowledged('directory_' + decision['state'])


def _directory_entry(repo, context):
    record = context['record']
    if record.get('reader_issues'):
        return None, 'directory_record_unreadable'
    claim = record.get('authority_claim')
    required = ('institution_id', 'jurisdiction', 'branch', 'publisher_role')
    if (not isinstance(claim, dict) or any(not isinstance(claim.get(key), str) or not claim[key].strip() for key in required)
            or not isinstance(record.get('institution'), str) or not record['institution'].strip()):
        return None, 'institution_or_scope_evidence_incomplete'
    if claim['publisher_role'] != 'institution':
        return None, 'directory_does_not_prove_publishing_relationship'
    if not applicable_branch(claim['jurisdiction'], claim['branch']):
        return None, 'directory_scope_not_applicable'
    geography = {key: claim.get(key) for key in ('jurisdiction', 'state', 'municipality_id')}
    native = {'directory': context['registry_id'], 'native_id': claim['institution_id'],
              'jurisdiction': claim['jurisdiction'], 'branch': claim['branch'], 'geography': geography}
    entry = {'id': 'directory_' + identity(native), 'label': record['institution'], 'url': record['url'],
        'kind': 'institution', 'jurisdiction': claim['jurisdiction'], 'branch': claim['branch'], 'geography': geography,
        'definition': None, 'provenance_url': record['listing_evidence']['url'], 'status': 'discovered',
        'collection_status': 'unvalidated', 'discovery_evidence': {
            'method': 'typed_official_directory', 'parent_source_id': context['registry_id'],
            'record_source_id': context['source_id'], 'record_key': context['record_key'], 'record_revision': context['record_revision']}}
    try:
        entry = validate_entry(entry)
    except ValueError:
        return None, 'directory_identity_or_scope_invalid'
    return (entry, None) if _known_territory(repo, geography) else (None, 'directory_territory_unresolved')


def _known_territory(repo, geography):
    state, city = geography['state'], geography['municipality_id']
    with repo.connection() as db:
        if state is not None and db.execute("SELECT 1 FROM registry_territories WHERE kind='state' AND state=?", (state,)).fetchone() is None:
            return False
        if city is not None and db.execute("SELECT 1 FROM registry_territories WHERE kind='municipal' AND id=? AND state=?",
                                          (city, state)).fetchone() is None:
            return False
    return True


def _discover_institution(repo, job, context, entry):
    registry = SourceRegistry(repo)
    registry.discover(entry, lease=job)
    candidate_id = registry.identity_for(entry)
    if candidate_id is None:
        return {'state': 'pending', 'reason': 'directory_namespace_changed_requires_revalidation', 'candidate_id': entry['id']}
    if candidate_id == context['registry_id']:
        return {'state': 'pending', 'reason': 'directory_self_reference', 'candidate_id': candidate_id}
    candidate = registry.get(candidate_id)
    if candidate['authority_status'] == 'approved' and authority_current(repo, candidate_id):
        with repo.connection() as db:
            matches = _directory_identity_matches(db, candidate_id, entry['label'],
                context['record']['authority_claim']['institution_id'], context['registry_id'])
        if matches:
            return {'state': 'approved', 'reason': 'existing_verified_publisher', 'candidate_id': candidate_id}
        return {'state': 'pending', 'reason': 'publisher_identity_unresolved', 'candidate_id': candidate_id}
    result = approve_directory_record(repo, candidate_id, candidate['revision'], context['registry_id'],
        context['source_id'], context['record_key'], 'typed-directory-consumer', lease=job)
    return {'state': result['state'], 'reason': result.get('reason', 'archived_official_directory'), 'candidate_id': candidate_id}
