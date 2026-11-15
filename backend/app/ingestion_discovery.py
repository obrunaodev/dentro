"""Retain typed records and durable inspection budgets independently of document processing."""
import json
import time

from collectors.listing_records import KINDS
from collectors.banks import public_url
from .ingestion_routes import RouteChanged, guard_routes
from .ingestion_storage import encode, identifier, transaction
from .job_queue import verify_lease
from .observation_inputs import observation_input, recheck_input
from .observation_storage import store_observation
from .publication_storage import prepare_encoded_observation

SEMANTIC_FIELDS = ('record_key', 'record_type', 'record_locator', 'title', 'url', 'institution',
                   'published_at', 'excerpt', 'contest_metadata', 'observed_links', 'field_evidence', 'authority_claim',
                   'unit_locator', 'boundary_evidence', 'document_url', 'original_published_at', 'reader_issues', 'html_decoding', 'menu_membership')


def retain_record(db, source_id, item, observation_id=None):
    """Persist one revision without resetting its budget for new fetch clocks or archive paths."""
    identifier(source_id)
    if observation_id is not None and (type(observation_id) is not int or observation_id < 1):
        raise ValueError('Invalid discovery observation identity')
    if not isinstance(item, dict) or item.get('record_type') not in KINDS:
        raise ValueError('Invalid typed discovery record')
    if not public_url(item.get('url')) or not isinstance(item.get('title'), str) or not item['title'].strip():
        raise ValueError('Discovery record requires a public URL and title')
    key = identifier(item.get('record_key'))
    semantic = {name: item[name] for name in SEMANTIC_FIELDS if name in item}
    encoded = encode({**semantic, **{name: item[name] for name in ('listing_evidence', 'source_record_url', 'workbook_url', 'sheet', 'row') if name in item}})
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    lock_record_keys(db, source_id, [key])
    old = db.execute('SELECT revision,payload FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                     (source_id, key)).fetchone()
    if old is not None:
        previous = json.loads(old['payload'])
        if (_semantic_record(previous) == _semantic_record(semantic)
                and _hierarchy_provenance(previous) == _hierarchy_provenance(item)):
            if observation_id is not None:
                _bind_observation(db, source_id, key, old['revision'], observation_id, semantic)
            return old['revision']
    revision = 1 if old is None else old['revision'] + 1
    policy = db.execute('SELECT revision FROM ingestion_inspection_policy WHERE id=1').fetchone()['revision']
    budget = {'page_fetches': 0, 'file_previews': 0, 'depth': 0, 'active_seconds': 0, 'policy_revision': policy}
    outcome = 'enumerated' if item['record_type'] in ('navigation', 'listing') else 'needs_inspection'
    now = int(time.time())
    db.execute('''INSERT INTO discovery_records
        (source_id,record_key,revision,kind,payload,outcome,budget,updated_at) VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(source_id,record_key) DO UPDATE SET revision=excluded.revision,kind=excluded.kind,
        payload=excluded.payload,outcome=excluded.outcome,budget=excluded.budget,workspace_id=NULL,updated_at=excluded.updated_at''',
        (source_id, key, revision, item['record_type'], encoded, outcome, encode(budget), now))
    db.execute('INSERT INTO discovery_record_versions VALUES (?,?,?,?,?)', (source_id, key, revision, encoded, now))
    if observation_id is not None:
        _bind_observation(db, source_id, key, revision, observation_id, semantic)
    return revision


def lock_record_keys(db, source_id, keys):
    """Lock an entire derived-record set before resource/job rows, including first insertions."""
    identifier(source_id)
    if not isinstance(keys, list) or len(keys) > 10000:
        raise ValueError('Invalid discovery record lock set')
    keys = sorted({identifier(key) for key in keys})
    if hasattr(db, 'raw'):
        import hashlib
        for key in keys:
            lock = int.from_bytes(hashlib.sha256((source_id + ':' + key).encode()).digest()[:8], 'big', signed=True)
            db.execute('SELECT pg_advisory_xact_lock(?)', (lock,))
            db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=? FOR UPDATE',
                       (source_id, key)).fetchone()


def _bind_observation(db, source, key, revision, observation_id, semantic):
    row = observation_input(db, observation_id, source)
    if row is None:
        raise ValueError('Discovery observation belongs to another source')
    recheck_input(db, row['storage_token'], observation_id, source)
    observed = json.loads(row['payload'])
    if _semantic_record(observed) != _semantic_record(semantic):
        raise ValueError('Discovery observation does not match its semantic record revision')
    db.execute('INSERT INTO discovery_record_observations VALUES (?,?,?,?) ON CONFLICT DO NOTHING',
               (source, key, revision, observation_id))


def _hierarchy_provenance(item):
    receipt = item.get('listing_evidence', {})
    if 'directory_detail' in receipt:
        detail = receipt['directory_detail']
        return {'directory_detail': {key: detail.get(key) for key in ('url', 'sha256', 'reader')},
                'directory_root_sha256': receipt.get('sha256'),
                'directory_definition_hash': receipt.get('directory_definition_hash')}
    if 'hierarchy_ancestors' not in receipt:
        return None
    # An unchanged card under changed parent bytes needs a fresh context revision;
    # retaining its old archive pointer would permanently fence valid new work.
    return {key: receipt.get(key) for key in ('url', 'requested_url', 'sha256', 'hierarchy_ancestors')}


def _semantic_record(item):
    # Absent optional metadata and an explicit unknown mean the same thing.
    semantic = {name: item.get(name) for name in SEMANTIC_FIELDS}
    locator = semantic.get('record_locator')
    if isinstance(locator, dict) and locator.get('kind') == 'html_section':
        # Exact DOM positions remain in immutable archive proof. Only interpreted
        # section content determines new inspection budgets after control-ID churn.
        semantic['record_locator'] = {key: value for key, value in locator.items() if key != 'locator'}
        semantic['observed_links'] = [{key: value for key, value in link.items() if key != 'locator'}
                                      for link in semantic['observed_links']]
    return semantic


def retain_derived_record(db, source_id, run_id, item):
    """Bind an indexed official act to the existing evidence ledger without duplicating unchanged records."""
    if type(run_id) is not int or run_id < 1:
        raise ValueError('Invalid derived-record run')
    revision = retain_record(db, source_id, item)
    row = db.execute('SELECT 1 FROM discovery_record_observations WHERE source_id=? AND record_key=? AND revision=? LIMIT 1',
                     (source_id, item['record_key'], revision)).fetchone()
    if row is None:
        prepared = prepare_encoded_observation(encode(item))
        observation = store_observation(db, prepared, run_id)
        semantic = {name: item[name] for name in SEMANTIC_FIELDS if name in item}
        _bind_observation(db, source_id, item['record_key'], revision, observation.observation_id, semantic)
    return revision


def remaining_inspection_seconds(repo, job, record_key, revision):
    """Read remaining CPU time without changing or resetting the record's budget."""
    identifier(record_key)
    if (not isinstance(job, dict) or not isinstance(job.get('payload'), dict)
            or job['payload'].get('record_key') != record_key
            or type(revision) is not int or job['payload'].get('record_revision') != revision):
        raise ValueError('Invalid inspection budget request')
    source = identifier(job['payload'].get('source_id'))
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        verify_lease(db, job)
        row = db.execute('SELECT revision,budget FROM discovery_records WHERE source_id=? AND record_key=?',
                         (source, record_key)).fetchone()
        if row is None or row['revision'] != revision:
            raise RouteChanged('Inspection record revision changed')
        policy = db.execute('SELECT revision,payload FROM ingestion_inspection_policy WHERE id=1').fetchone()
        budget, limits = json.loads(row['budget']), json.loads(policy['payload'])
        if budget['policy_revision'] != policy['revision']:
            raise ValueError('Inspection budget requires an explicit policy migration')
        spent, maximum = budget['active_seconds'], limits['active_seconds']
        if type(spent) is not int or type(maximum) is not int or spent < 0 or maximum < 0:
            raise ValueError('Invalid persisted inspection budget')
        return max(0, maximum - spent)


def reserve_inspection(repo, job, record_key, revision, increments):
    """Reserve bounded work before I/O, keeping spent budgets across retries and restarts."""
    identifier(record_key)
    if type(revision) is not int or revision < 1 or not isinstance(increments, dict) or not increments:
        raise ValueError('Invalid inspection reservation')
    if set(increments) - {'page_fetches', 'file_previews', 'depth', 'active_seconds'} or any(
            type(value) is not int or value < 0 for value in increments.values()):
        raise ValueError('Invalid inspection budget counters')
    if (not isinstance(job, dict) or job.get('kind') not in ('ingestion_inspection', 'ingestion_inspection_cpu', 'ingestion_gazette')
            and not (job.get('kind') == 'ingestion_layout' and isinstance(job.get('payload'), dict)
                     and 'linked_act' in job['payload'])
            or not isinstance(job.get('payload'), dict)):
        raise ValueError('Invalid inspection job')
    if (type(job['payload'].get('record_revision')) is not int or job['payload'].get('record_key') != record_key
            or job['payload']['record_revision'] != revision):
        raise RouteChanged('Inspection request does not match its pinned record revision')
    source = identifier(job['payload'].get('source_id'))
    with transaction(repo) as db:
        guard_routes(db, job['kind'], job['payload'])
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        row = db.execute('SELECT * FROM discovery_records WHERE source_id=? AND record_key=?' + suffix,
                         (source, record_key)).fetchone()
        verify_lease(db, job)
        if row is None or row['revision'] != revision:
            raise RouteChanged('Inspection record revision changed')
        if row['kind'] in ('navigation', 'listing'):
            raise ValueError('Navigation belongs to enumeration, not concurso document inspection')
        budget = json.loads(row['budget'])
        container = (job['payload'].get('inspection_purpose') == 'container'
                     and row['outcome'] == 'admitted' and row['workspace_id'] is not None)
        if row['outcome'] != 'needs_inspection' and not container:
            return {'allowed': False, 'budget': budget, 'reason': 'record_not_pending_inspection'}
        policy = db.execute('SELECT revision,payload FROM ingestion_inspection_policy WHERE id=1').fetchone()
        limits = json.loads(policy['payload'])
        if set(limits) != {'page_fetches', 'file_previews', 'depth', 'active_seconds'} or any(
                type(value) is not int or value < 0 for value in limits.values()):
            raise ValueError('Invalid persisted inspection policy')
        if budget['policy_revision'] != policy['revision']:
            raise ValueError('Inspection budget requires an explicit policy migration')
        proposed = {**budget, **{name: max(value, budget[name]) if name == 'depth' else budget[name] + value
                                for name, value in increments.items()}}
        allowed = all(proposed[name] <= limit for name, limit in limits.items())
        db.execute('UPDATE discovery_records SET budget=?,outcome=?,updated_at=? WHERE source_id=? AND record_key=?',
            (encode(proposed if allowed else budget), row['outcome'] if container else 'needs_inspection' if allowed else 'inspection_incomplete',
             int(time.time()), source, record_key))
    return {'allowed': allowed, 'budget': proposed if allowed else budget,
            'reason': None if allowed else 'inspection_budget_exhausted'}
