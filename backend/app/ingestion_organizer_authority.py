"""Approve one banca endpoint through its institution's exact concurso link."""
import json
import time
from urllib.parse import parse_qs, urlsplit

from .ingestion_organizers import _current_link
from .ingestion_storage import identity, transaction
from .ingestion_routes import guard_routes, RouteChanged
from .job_queue import verify_lease
from .source_registry import SourceRegistry

METHOD = 'archived_institution_concurso_link'


def approve_organizer_endpoint(repo, candidate, link, job):
    """Preserve administrator rejection and bind approval to the current exact institutional edge."""
    from .ingestion_authority import _authority_chain, _authority_fingerprint, publisher_scope, require_authority
    if not isinstance(candidate, dict) or not isinstance(link, dict) or not isinstance(job, dict):
        raise ValueError('Invalid organizer endpoint approval')
    if candidate['authority_status'] == 'rejected':
        return False
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        if _current_link(db, link) is None:
            raise RouteChanged('Institutional organizer link is no longer current')
        stored = json.loads(link['payload'])
        parent = require_authority(db, stored['registry_id'])
        if (candidate['kind'] != 'organizer' or candidate['url'] != link['url']
                or any(candidate[key] != parent[key] for key in ('jurisdiction', 'branch', 'geography'))):
            raise ValueError('Organizer endpoint scope differs from its institutional evidence')
        if candidate['authority_status'] == 'approved' and _authority_chain(db, candidate['id']):
            return True
        proof = {'method': METHOD, 'policy_version': 1, 'service': 'organizer-endpoint-acquisition',
            'parent_source_id': parent['id'], 'parent_authority_fingerprint': _authority_fingerprint(parent),
            'record_source_id': link['source_id'], 'record_key': link['record_key'],
            'record_revision': link['record_revision'], 'literal_link': link['url'],
            'organizer_link_id': link['id'], 'organizer_link_fingerprint': identity(stored), 'scope': publisher_scope(candidate)}
        candidate = {**candidate, 'authority_status': 'approved', 'authority_evidence': proof}
        SourceRegistry(repo).revise(candidate, candidate['revision'], 'deterministic_organizer_authority',
                                   int(time.time()) + 86400, lease=job, transaction=db)
        verify_lease(db, job)
    return True


def organizer_authority_parent(db, entry, proof):
    """Revalidate an exact endpoint's scope and institutional evidence before following its parent."""
    if (entry.get('kind') != 'organizer' or proof.get('literal_link') != entry['url']
            or proof.get('scope') != {key: entry[key] for key in ('jurisdiction', 'branch', 'geography', 'kind')}):
        return None
    row = db.execute('SELECT * FROM ingestion_organizer_links WHERE id=?', (proof.get('organizer_link_id'),)).fetchone()
    if row is None or row['url'] != entry['url'] or identity(json.loads(row['payload'])) != proof.get('organizer_link_fingerprint'):
        return None
    stored = json.loads(row['payload'])
    if (stored['registry_id'] != proof.get('parent_source_id') or row['source_id'] != proof.get('record_source_id')
            or row['record_key'] != proof.get('record_key') or row['record_revision'] != proof.get('record_revision')):
        return None
    return stored['registry_id'] if _current_link(db, row) is not None else None


def restrict_organizer_reader(entry, definition):
    """Keep automatically acquired readers on the single evidenced page, including its query tenant."""
    if entry.get('authority_evidence', {}).get('method') != METHOD:
        return
    url = urlsplit(entry['url'])
    query = parse_qs(url.query, keep_blank_values=True)
    config = definition['config']
    record = config.get('record_reader', {})
    document = config.get('document', {})
    if record.get('mode') == 'auxiliary_event':
        from collectors.auxiliary_event_protocol import validate_auxiliary_reader
        validate_auxiliary_reader(record)
        if (definition['url'] != entry['url'] or definition['role'] != 'organizer'
                or definition['allowed_hosts'] != [url.hostname] or definition['path_prefix'] != url.path
                or set(config) != {'record_reader'} or record['descriptor']['canonical_page_url'] != entry['url']
                or record['descriptor']['parent']['registry_id'] != entry['id']):
            raise ValueError('Auxiliary organizer recipe must remain on its exact approved event page')
        return
    classes = (config.get('listing_class'), document.get('html_class'), record.get('record', {}).get('class'))
    if (definition['url'] != entry['url'] or definition['role'] != 'organizer'
            or definition['allowed_hosts'] != [url.hostname] or definition['path_prefix'] != (url.path or '/')
            or any(len(values) != 1 for values in query.values())
            or config.get('namespace_query', {}) != {key: values[0] for key, values in query.items()}
            or set(config) - {'listing_tag', 'listing_class', 'document', 'record_reader', 'namespace_query'}
            or len(set(classes)) != 1
            or classes[0] is not None and len({config.get('listing_tag'), document.get('html_tag'), record.get('record', {}).get('tag')}) != 1
            or record.get('self_link') is not True):
        raise ValueError('Institution-linked organizer approval permits only its exact finite page reader')
