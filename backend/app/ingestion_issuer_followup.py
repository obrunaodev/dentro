"""Follow evidenced gazette issuers through existing official discovery and listing work."""
import json
import time

from .discovery_registry import discovery_job
from .ingestion_authority import require_authority
from .ingestion_employers import issuer_name, resolve_employer
from .ingestion_listing import request_listing
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import encode, identifier, transaction
from .job_queue import JobQueue


def workspace_issuer_followups(repo, workspace_id):
    """Return a bounded set of retained issuer follow-up reasons for one authorized workspace."""
    identifier(workspace_id)
    with repo.connection() as db:
        rows = db.execute('''SELECT payload FROM ingestion_issuer_followups WHERE workspace_id=?
            ORDER BY source_id,record_key LIMIT 21''', (workspace_id,)).fetchall()
    return {'items': [json.loads(row['payload']) for row in rows[:20]], 'truncated': len(rows) > 20}


def follow_gazette_issuer(repo, workspace, selected):
    """Schedule bounded existing work and retain why an official act cannot yet be followed."""
    if not isinstance(workspace, dict) or not isinstance(selected, dict):
        raise ValueError('Invalid issuer followup input')
    evidence = workspace['identity_evidence']
    source, key = identifier(evidence['source_id']), identifier(evidence['record_key'])
    with transaction(repo) as db:
        capture_routes(db, ['shared-resources', 'source:' + source], 'v2')
        publisher = require_authority(db, evidence['registry_id'])
        if publisher['kind'] != 'gazette':
            return
        row = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?',
                         (source, key)).fetchone()
        if row is None or row['revision'] != evidence['record_revision']:
            raise RouteChanged('Gazette followup record was superseded')
        record = json.loads(row['payload'])
        isolated = record.get('unit_locator') is not None and record.get('boundary_evidence', {}).get('confirmed') is True
        document = publisher.get('definition', {}).get('config', {}).get('document', {})
        mapped = (record.get('record_type') == 'publication' and document.get('isolated') is True
                  and bool(document.get('html_class') or document.get('html_tag'))
                  and isinstance(record.get('field_evidence', {}).get('institution'), dict))
        if not (isolated or mapped):
            return
        employer = resolve_employer(db, publisher, record, workspace.get('notice_id'))
        if employer is None:
            result = _request_directories(db, repo, publisher, record)
            if mapped:
                from .ingestion_directory_jobs import request_issuer_directory
                result['independent_directory'] = request_issuer_directory(db, repo, source, record, row['revision'], selected)
        else:
            result = _request_institution(db, repo, employer, selected)
            from .ingestion_issuer_links import request_literal_issuer_leads
            from collectors.archive import ArchiveEvidenceUnavailable
            try:
                result['literal_site_leads'] = request_literal_issuer_leads(db, repo, {
                    'source_id': source, 'record_revision': row['revision'], 'record': record}, employer)
                result['literal_site_reason'] = ('leads_retained' if result['literal_site_leads']
                                                 else 'not_observed_or_article_not_processed')
            except ArchiveEvidenceUnavailable:
                result.update(literal_site_leads=[], literal_site_reason='article_archive_unavailable')
        result.update(issuer=record.get('institution'), notice_id=workspace.get('notice_id'),
                      gazette_registry_id=publisher['id'])
        _retain_followup(db, source, key, row['revision'], workspace['id'], result)


def _request_directories(db, repo, publisher, record):
    declared = record.get('institution')
    if not isinstance(declared, str) or not declared.strip():
        return {'state': 'unresolved', 'reason': 'issuer_missing', 'directory_targets': []}
    if len(issuer_name(declared).split()) < 2:
        return {'state': 'unresolved', 'reason': 'issuer_name_ambiguous', 'directory_targets': []}
    field = lambda name: repo._json_field(db, 'payload', name)
    conditions = [field('kind') + "='directory'", field('jurisdiction') + '=?']
    args = [publisher['jurisdiction']]
    for name in ('state', 'municipality_id'):
        if publisher['geography'][name] is not None:
            conditions.append(field(name) + '=?')
            args.append(publisher['geography'][name])
    rows = db.execute('SELECT id,next_check_at FROM discovery_targets WHERE ' + ' AND '.join(conditions)
                      + ' ORDER BY id LIMIT 33', args).fetchall()
    now, requested, blocked = int(time.time()), [], []
    for row in rows[:32]:
        if row['next_check_at'] > now:
            continue
        kind, key = discovery_job(row['id'], 'directory')
        JobQueue(repo).enqueue(kind, key, {'target_id': row['id']}, priority=50, transaction=db)
        job = db.execute('SELECT state FROM worker_jobs WHERE job_key=?', (key,)).fetchone()
        if job is not None and job['state'] in ('queued', 'running'):
            requested.append(row['id'])
        else:
            blocked.append({'target_id': row['id'], 'state': job['state'] if job is not None else 'not_queued'})
    reason = 'issuer_unverified' if rows else 'no_configured_official_directory'
    if len(rows) > 32:
        reason = 'directory_scope_exceeds_batch'
    return {'state': 'unresolved', 'reason': reason, 'directory_targets': requested, 'blocked_targets': blocked}


def _request_institution(db, repo, employer, selected):
    registry = employer['registry_id']
    # One verified employer may have separate approved home and concurso channels.
    # Their shared organization identity, not a common hostname, proves ownership.
    aliases = {row['registry_id'] for row in db.execute('''SELECT registry_id FROM ingestion_employer_names
        WHERE organization_id=? AND active=1''', (employer['id'],)).fetchall()}
    sources = sorted((identifier(source), definition) for source, definition in selected.items()
                     if isinstance(definition, dict) and definition.get('registry_id') in aliases)
    if not sources:
        return {'state': 'waiting', 'reason': 'verified_institution_not_selected', 'registry_id': registry}
    requested, blocked = [], []
    for source, definition in sources:
        try:
            candidate = require_authority(db, definition['registry_id'])
            from .ingestion_authority import publisher_scope
            if candidate.get('institution_id') != employer['id'] or publisher_scope(candidate) != employer['scope']:
                # Directly approved publishers can derive the organization from their registry identity.
                if candidate['id'] != registry or publisher_scope(candidate) != employer['scope']:
                    raise RouteChanged('Institution channel has a different employer or scope')
            generations = {lane: request_listing(repo, source, definition, lane, connection=db)
                           for lane in ('current', 'historical')}
        except RouteChanged as error:
            blocked.append({'source_id': source, 'reason': str(error)})
            continue
        requested.append({'source_id': source, 'generations': generations})
    return {'state': 'requested' if requested else 'waiting',
            'reason': 'institution_listings_requested' if requested else 'institution_reader_or_route_not_ready',
            'registry_id': registry, 'listings': requested, 'blocked': blocked}


def _retain_followup(db, source, key, revision, workspace, payload):
    db.execute('''INSERT INTO ingestion_issuer_followups VALUES (?,?,?,?,?,?)
        ON CONFLICT(source_id,record_key) DO UPDATE SET record_revision=excluded.record_revision,
        workspace_id=excluded.workspace_id,payload=excluded.payload,updated_at=excluded.updated_at
        WHERE ingestion_issuer_followups.record_revision<>excluded.record_revision
           OR ingestion_issuer_followups.workspace_id<>excluded.workspace_id
           OR ingestion_issuer_followups.payload<>excluded.payload''',
        (source, key, revision, workspace, encode(payload), int(time.time())))
