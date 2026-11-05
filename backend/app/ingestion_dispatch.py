"""Dispatch selected v2 source listings under their existing ownership routes."""
import time

from .ingestion_listing import request_listing
from .ingestion_routes import RouteChanged
from .ingestion_storage import identifier, transaction
from .job_queue import JobQueue


def dispatch_source(repo, source_id, definition, refresh_token=None):
    """Request current and historical enumeration or retain why a selected source cannot run."""
    identifier(source_id)
    if not isinstance(definition, dict):
        raise ValueError('Invalid selected source definition')
    if not definition.get('registry_id'):
        _record_block(repo, source_id, 'Selected source has no registry identity')
        return []
    queue, created = JobQueue(repo), []
    lanes = ('current',) if definition.get('config', {}).get('authority_directory') is True else ('current', 'historical')
    try:
        for lane in lanes:
            key = 'listing:' + source_id + ':' + lane
            previous = queue.get(key)
            request_listing(repo, source_id, definition, lane, refresh_token if lane == 'current' else None)
            current = queue.get(key)
            if current and current['state'] == 'queued' and (previous is None or previous['state'] not in ('queued', 'running')):
                created.append(current['id'])
    except RouteChanged as error:
        _record_block(repo, source_id, str(error))
        return created
    _record_block(repo, source_id, None)
    return created


def _record_block(repo, source_id, reason):
    with transaction(repo) as db:
        if reason is None:
            db.execute('DELETE FROM ingestion_dispatch_blocks WHERE source_id=?', (source_id,))
        else:
            db.execute('''INSERT INTO ingestion_dispatch_blocks(source_id,reason,updated_at) VALUES (?,?,?)
                ON CONFLICT(source_id) DO UPDATE SET reason=excluded.reason,updated_at=excluded.updated_at''',
                (source_id, reason[:1000], int(time.time())))
