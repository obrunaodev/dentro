"""Bound permission discovery across leased turns without losing later proofs."""
import json
import re
import time

from .ingestion_storage import encode, identity, identifier, locked_row
from .job_queue import Acknowledged, _verify_owner, verify_lease


def lock_proof_sets(db, resources):
    """Lock counter rows in resource order before changing several proof sets."""
    if not isinstance(resources, (list, tuple, set)) or any(not isinstance(value, str) for value in resources):
        raise ValueError('Invalid permission proof resources')
    for resource in sorted(set(resources)):
        identifier(resource)
        db.execute("INSERT INTO ingestion_proof_sets VALUES (?,'',0) ON CONFLICT DO NOTHING", (resource,))
        if hasattr(db, 'raw'):
            db.execute("SELECT generation FROM ingestion_proof_sets WHERE resource_key=? AND source_id='' FOR UPDATE", (resource,)).fetchone()


def retain_proof_input(db, kind, proof_id, resource, value, reactivated=False):
    """Advance permission discovery only when a persisted relationship actually changes."""
    if kind not in ('grant', 'edition') or type(reactivated) is not bool:
        raise ValueError('Invalid permission proof kind')
    identifier(proof_id)
    identifier(resource)
    source = identifier(value['proof']['source_id'] if kind == 'grant' else value['source'])
    fingerprint = identity(value)
    lock_proof_sets(db, [resource])
    row = db.execute('SELECT fingerprint FROM ingestion_proof_inputs WHERE kind=? AND proof_id=?', (kind, proof_id)).fetchone()
    if row is not None and row['fingerprint'] == fingerprint and not reactivated:
        return
    db.execute('''INSERT INTO ingestion_proof_inputs VALUES (?,?,?,?) ON CONFLICT(kind,proof_id)
        DO UPDATE SET resource_key=excluded.resource_key,fingerprint=excluded.fingerprint''', (kind, proof_id, resource, fingerprint))
    db.execute("UPDATE ingestion_proof_sets SET generation=generation+1 WHERE resource_key=? AND source_id=''", (resource,))
    db.execute('''INSERT INTO ingestion_proof_sets VALUES (?,?,1) ON CONFLICT(resource_key,source_id)
        DO UPDATE SET generation=ingestion_proof_sets.generation+1''', (resource, source))


def proof_generation(db, resource, source=None):
    """Read the explicit current set generation, including pre-upgrade unindexed proofs."""
    identifier(resource)
    if source is not None:
        identifier(source)
    row = db.execute('SELECT generation FROM ingestion_proof_sets WHERE resource_key=? AND source_id=?',
                     (resource, source if source is not None else '')).fetchone()
    return row['generation'] if row is not None else 0


def proof_page(db, job, resource, operation, inputs, source=None, editions=True):
    """Select at most 32 proof rows from a finite keyset frontier."""
    identifier(resource)
    if not isinstance(job, dict) or not isinstance(job.get('payload'), dict) or not isinstance(inputs, dict):
        raise ValueError('Invalid permission search input')
    if operation not in ('refresh', 'download', 'retarget') or type(editions) is not bool:
        raise ValueError('Invalid permission search operation')
    if source is not None:
        identifier(source)
    key = identity({'operation': operation, 'resource': resource, 'source': source, 'inputs': inputs})
    state = job['payload'].get('_proof_search')
    if state is not None:
        _validate_state(state)
    if state is None or state['input'] != key:
        state = _start(db, resource, key, source, editions)
    rows, remaining = [], 32
    current = dict(state)
    for kind in ('grant', 'edition'):
        if kind == 'grant' and current['phase'] == 'edition' or kind == 'edition' and not editions:
            continue
        table = 'ingestion_resource_grants' if kind == 'grant' else 'ingestion_edition_requests'
        where, arguments = _where(resource, source, kind)
        batch = db.execute('SELECT * FROM ' + table + ' WHERE ' + where + ' AND id>? AND id<=? ORDER BY id LIMIT ?',
            (*arguments, current['cursor'] if current['phase'] == kind else '', current[kind + '_upper'], remaining)).fetchall()
        rows.extend((kind, dict(row)) for row in batch)
        remaining -= len(batch)
        current.update(phase=kind, cursor=batch[-1]['id'] if batch else current['cursor'] if current['phase'] == kind else '')
        if current['cursor'] < current[kind + '_upper'] and remaining == 0:
            return {'state': current, 'rows': rows, 'complete': False, 'resource': resource, 'source': source, 'editions': editions, 'operation': operation}
        current.update(phase='edition', cursor='')
        if remaining == 0 and editions and kind == 'grant' and current['edition_upper']:
            return {'state': current, 'rows': rows, 'complete': False, 'resource': resource, 'source': source, 'editions': editions, 'operation': operation}
    return {'state': current, 'rows': rows, 'complete': True, 'resource': resource, 'source': source, 'editions': editions, 'operation': operation}


def _where(resource, source, kind):
    where = 'resource_key=?' + (' AND active=1' if kind == 'grant' else '')
    return (where + ' AND source_id=?', (resource, source)) if source is not None else (where, (resource,))


def _start(db, resource, key, source, editions):
    state = {'input': key, 'generation': proof_generation(db, resource, source), 'phase': 'grant', 'cursor': '', 'verified': False}
    for kind in ('grant', 'edition'):
        table = 'ingestion_resource_grants' if kind == 'grant' else 'ingestion_edition_requests'
        where, arguments = _where(resource, source, kind)
        row = db.execute('SELECT MAX(id) FROM ' + table + ' WHERE ' + where, arguments).fetchone()
        state[kind + '_upper'] = row[0] if row[0] is not None and (editions or kind == 'grant') else ''
    return state


def _validate_state(state):
    if (not isinstance(state, dict) or set(state) != {'input', 'generation', 'phase', 'cursor', 'grant_upper', 'edition_upper', 'verified'}
            or type(state['verified']) is not bool or not isinstance(state['input'], str) or re.fullmatch('[a-f0-9]{64}', state['input']) is None
            or type(state['generation']) is not int or state['generation'] < 0 or state['phase'] not in ('grant', 'edition')
            or any(not isinstance(state[field], str) or len(state[field]) > 240 for field in ('cursor', 'grant_upper', 'edition_upper'))
            or state['cursor'] > state[state['phase'] + '_upper']):
        raise ValueError('Invalid persisted permission search cursor')


def continue_proof_search(db, job, page, fenced=False):
    """Checkpoint a finite search turn, preserving its failure allowance and lease fencing."""
    if type(fenced) is not bool:
        raise ValueError('Invalid permission continuation fence')
    state = page['state']
    if page['complete']:
        if proof_generation(db, page['resource'], page['source']) == state['generation']:
            return False
        state = _start(db, page['resource'], state['input'], page['source'], page['editions'])
    (_verify_owner if fenced else verify_lease)(db, job)
    payload = {**job['payload'], '_proof_search': state}
    db.execute('''UPDATE worker_jobs SET state='queued',payload=?,attempts=CASE WHEN attempts>0 THEN attempts-1 ELSE 0 END,
        available_at=?,updated_at=?,lease_token=NULL,lease_until=NULL,last_error=NULL WHERE id=?''',
        (encode(payload), int(time.time()), int(time.time()), job['id']))
    job['payload'] = payload
    return True


def finish_fetch_search(db, job, page, fenced=False):
    """Acknowledge unavailable permission under the same counter lock used by proof writers."""
    if type(fenced) is not bool:
        raise ValueError('Invalid permission disposition fence')
    resource = page['resource']
    if page['complete']:
        # A legacy resource may not yet have a counter. No grant locks survive
        # into this checkpoint; writers take counter UPDATE before resource/job.
        db.execute("INSERT INTO ingestion_proof_sets VALUES (?,'',0) ON CONFLICT DO NOTHING", (resource,))
        suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
        db.execute("SELECT generation FROM ingestion_proof_sets WHERE resource_key=? AND source_id=''" + suffix, (resource,)).fetchone()
        state = locked_row(db, 'ingestion_resource_state', 'resource_key', resource)
        inputs = {key: state[key] for key in ('desired_fetch', 'fetch_input')}
        current_key = identity({'operation': page['operation'], 'resource': resource, 'source': page['source'], 'inputs': inputs})
        if current_key != page['state']['input']:
            page = {**page, 'state': _start(db, resource, current_key, page['source'], page['editions']), 'complete': False}
    if continue_proof_search(db, job, page, fenced=fenced):
        return Acknowledged('retargeted' if fenced else 'continued')
    (_verify_owner if fenced else verify_lease)(db, job)
    db.execute("""UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,
        last_error='No current official evidence authorizes this resource download',updated_at=? WHERE id=?""",
        (int(time.time()), job['id']))
    return Acknowledged('superseded')
