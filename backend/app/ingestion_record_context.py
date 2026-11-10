"""Resolve typed candidates back to current official publishers and immutable evidence."""
import json

from .ingestion_authority import _archived_record, require_authority, qualified_definition
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import identifier, identity, transaction
from .job_queue import verify_lease


def record_context(repo, job):
    """Verify a record's legal namespace and original card or bounded act before admission."""
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict):
        raise ValueError('Invalid record task')
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        verify_lease(db, job)
    return evidence_context(repo, job['payload'].get('source_id'), job['payload'].get('record_key'), job['payload'].get('record_revision'))


def evidence_context(repo, source, key, revision, read_only=False):
    """Resolve an existing public evidence reference without inventing a second worker lease."""
    if type(read_only) is not bool:
        raise ValueError('Invalid evidence read policy')
    source, key = identifier(source), identifier(key)
    if type(revision) is not int or revision < 1:
        raise ValueError('Invalid pinned record revision')
    with transaction(repo) as db:
        reader = reader_status(db, source)
        if reader['channel_id'] is None or reader['state'] != 'enumeration_ready':
            raise RouteChanged('Record reader is not ready')
        channel = db.execute('SELECT payload FROM ingestion_channels WHERE id=?', (reader['channel_id'],)).fetchone()
        registry_id = json.loads(channel['payload'])['registry_source_id']
        publisher = require_authority(db, registry_id, lock=not read_only)
        row = db.execute('SELECT * FROM discovery_records WHERE source_id=? AND record_key=?', (source, key)).fetchone()
        if row is None or row['revision'] != revision:
            raise RouteChanged('Record input was superseded')
        record = json.loads(row['payload'])
        if 'directory_detail' in record.get('listing_evidence', {}):
            from .ingestion_directory_detail import directory_snapshot_current
            if not directory_snapshot_current(db, record, source, registry_id):
                raise RouteChanged('Directory snapshot is no longer current')
        from .ingestion_hierarchy_context import hierarchy_references, require_hierarchy_pages
        hierarchy_pages = hierarchy_references(record)
        require_hierarchy_pages(db, source, reader['reader_revision'], hierarchy_pages, lock=not read_only)
        definition = qualified_definition(publisher)
        inspected = db.execute('''SELECT payload FROM ingestion_inspection_evidence WHERE source_id=?
            AND record_key=? AND record_revision=? AND state='verified' ''', (source, key, revision)).fetchone()
        inspection = json.loads(inspected['payload']) if inspected is not None else None
        if inspection is not None and (inspection['reader_revision'] != reader['reader_revision']
                or inspection['definition_hash'] != identity(definition) or inspection['url'] != record['url']):
            raise RouteChanged('Inspected page requires reader revalidation')
        if 'unit_locator' in record:
            _verify_act(db, source, record, reader, definition)
    if 'unit_locator' not in record:
        _archived_record(record, definition)
    if inspection is not None:
        from collectors.archive import read_public_archive
        from collectors.sources import LIMIT
        _, inspected_body = read_public_archive(inspection['archive_key'], inspection['sha256'], LIMIT)
        from .ingestion_encoding_context import current_inspection
        if current_inspection(inspection):
            from collectors.html_encoding import validate_encoding_evidence
            validate_encoding_evidence(inspected_body, inspection['encoding_evidence'])
    return {'source_id': source, 'record_key': key, 'record_revision': revision, 'record': record,
            'registry_id': registry_id, 'publisher': publisher, 'definition': definition,
            'channel_id': reader['channel_id'], 'reader_revision': reader['reader_revision'], 'inspection': inspection,
            'hierarchy_pages': hierarchy_pages}


def _verify_act(db, source, record, reader, definition):
    unit = record['unit_locator']
    if not isinstance(unit, dict) or not {'resource_key', 'raw_revision', 'unit_key', 'start', 'end'} <= unit.keys():
        raise ValueError('Invalid act locator')
    from .ingestion_gazette_proof_scope import lock_replay_scope
    lock_replay_scope(db, source, unit['resource_key'], unit['raw_revision'], shared=True)
    # Before peer generations are staged, a different partition can still have
    # matching old evidence. The group event fences the entire PDF version.
    pending = db.execute('''SELECT 1 FROM gazette_replay_groups grouped
        JOIN gazette_replay_events event ON event.index_id=grouped.index_id
        JOIN gazette_indexing edition ON edition.id=event.index_id
        WHERE grouped.phase='staging' AND event.state<>'complete' AND event.source_id=?
          AND edition.resource_key=? AND edition.raw_revision=? LIMIT 1''',
        (source, unit['resource_key'], unit['raw_revision'])).fetchone()
    if pending is not None:
        raise RouteChanged('Gazette act awaits group replay staging')
    rows = db.execute('''SELECT a.payload AS act,i.payload AS edition,i.id AS index_id FROM gazette_index_acts a
        JOIN gazette_indexing i ON i.id=a.index_id JOIN ingestion_resource_state r ON r.resource_key=i.resource_key
        WHERE i.resource_key=? AND i.raw_revision=? AND r.raw_revision=i.raw_revision
        AND a.unit_key=? ''', (unit['resource_key'], unit['raw_revision'], unit['unit_key'])).fetchall()
    for row in rows:
        act, edition = json.loads(row['act']), json.loads(row['edition'])
        if (act.get('index_generation') == edition['generation']
                and edition['source_id'] == source and edition['reader_revision'] == reader['reader_revision']
                and edition['definition'] == definition and act['start'] == unit['start'] and act['end'] == unit['end']
                and act['issuer'] == record['institution'] and act['excerpt'] == record['excerpt']
                and (unit.get('page_evidence') == act.get('page_evidence') if 'page_evidence' in unit
                     else all(page['stage'] == 'native' for page in act.get('page_evidence', {}).values()))
                and act['boundary_confirmed'] == record.get('boundary_evidence', {}).get('confirmed')
                and edition['edition_date'] == record['published_at']):
            from .ingestion_gazette_validation import require_act_pages
            require_act_pages(db,edition['document']['sha256'],act.get('page_evidence',{}))
            # A replay changes the index generation; pin the matching edition until
            # the caller commits its record/grant decision, then recheck after waiting.
            if hasattr(db, 'raw'):
                current = db.execute('SELECT payload FROM gazette_indexing WHERE id=? FOR SHARE', (row['index_id'],)).fetchone()
                if current is None or current['payload'] != row['edition']:
                    raise RouteChanged('Act index changed while acquiring evidence lock')
            return
    raise RouteChanged('Act boundaries or source context require revalidation')


def require_record_context(db, context):
    """Recheck publisher and reader ownership in the transaction applying record decisions."""
    publisher = require_authority(db, context['registry_id'])
    if 'directory_detail' in context['record'].get('listing_evidence', {}):
        from .ingestion_directory_detail import directory_snapshot_current
        if not directory_snapshot_current(db, context['record'], context['source_id'], context['registry_id'], lock=True):
            raise RouteChanged('Directory snapshot changed before commit')
    from .ingestion_hierarchy_context import hierarchy_references, require_hierarchy_pages
    require_hierarchy_pages(db, context['source_id'], context['reader_revision'], hierarchy_references(context['record']))
    if (publisher.get('authority_evidence', {}).get('method') == 'archived_institution_concurso_link'
            and (context['record']['url'] != publisher['url']
                 or context['record'].get('listing_evidence', {}).get('url') != publisher['url'])):
        raise RouteChanged('Organizer record is outside its exact institutional endpoint approval')
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                        (context['source_id'], context['record_key'])).fetchone()
    if record is None or record['revision'] != context['record_revision']:
        raise RouteChanged('Record was superseded before commit')
    reader = reader_status(db, context['source_id'])
    if (reader['reader_revision'] != context['reader_revision'] or reader['state'] != 'enumeration_ready'
            or qualified_definition(publisher) != context['definition']):
        raise RouteChanged('Record authority or reader changed before commit')
    if context.get('inspection') is not None:
        row = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence WHERE source_id=?
            AND record_key=? AND record_revision=?''' + (' FOR SHARE' if hasattr(db, 'raw') else ''),
            (context['source_id'], context['record_key'], context['record_revision'])).fetchone()
        if row is None or row['state'] != 'verified' or json.loads(row['payload']) != context['inspection']:
            raise RouteChanged('Inspected page changed before admission')
    if 'unit_locator' in context['record']:
        _verify_act(db, context['source_id'], context['record'], reader, context['definition'])
    return publisher
