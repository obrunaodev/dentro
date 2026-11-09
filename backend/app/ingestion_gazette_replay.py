"""Fence and reconcile published dependencies before replaying recovered editions."""
import json
import time

from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import (canonical_workspace, encode, identifier, lock_admission_pool,
                                lock_workspace_plan, transaction, workspace_plan)


def begin_replay(db, index, edition, publication):
    """Fence old acts and create a durable catalog invalidation event."""
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    db.execute('SELECT id FROM catalog_state WHERE id=1' + suffix).fetchone()
    existing = db.execute('SELECT state,round FROM gazette_replay_events WHERE index_id=?', (index['id'],)).fetchone()
    if existing is not None and existing['state'] != 'complete':
        return False
    db.execute('INSERT INTO gazette_index_contexts VALUES (?,?,?) ON CONFLICT DO NOTHING',
               (index['id'], edition['generation'], index['payload']))
    target = {**edition, 'generation': edition['generation'] + 1, 'cursor': 1,
              'act_cursor': {'open': None}, 'total_pages': None, 'gaps': 0,
              'repair_replay_pending': True}
    if target.get('waiting_reason') == 'gazette_replay_multiple_indexes':
        target.pop('waiting_reason')
    round_number = existing['round'] + 1 if existing is not None else 1
    db.execute('''INSERT INTO gazette_replay_events VALUES (?,?,?,?,?,?,1,'','scanning',NULL,?)
        ON CONFLICT(index_id) DO UPDATE SET source_id=excluded.source_id,generation=excluded.generation,
        publication_epoch=excluded.publication_epoch,owner_fence=excluded.owner_fence,round=excluded.round,
        replay_allowed=1,cursor='',state='scanning',required_published_revision=NULL,updated_at=excluded.updated_at''',
        (index['id'], edition['source_id'], target['generation'], publication['routes']['catalog-publication'],
         encode(publication), round_number, int(time.time())))
    db.execute("UPDATE gazette_indexing SET payload=?,state='partial' WHERE id=?", (encode(target), index['id']))
    db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
    return True



def start_eligible_replay(repo, index_id):
    """Begin a replay using canonical route and source-evidence lock order."""
    identifier(index_id)
    from .catalog_projection import enabled
    if not enabled():
        # Direct legacy snapshot exporters do not honor the replay barrier.
        return False
    with repo.connection() as db:
        before = db.execute('SELECT * FROM gazette_indexing WHERE id=?', (index_id,)).fetchone()
        if before is None or before['state'] != 'partial':
            return False
        edition = json.loads(before['payload'])
        from .ingestion_gazette_repair import recovered_edition
        if not recovered_edition(db, repo, before, edition):
            return False
        if db.execute('SELECT 1 FROM gazette_index_acts WHERE index_id=? LIMIT 1', (index_id,)).fetchone() is None:
            return False
    with transaction(repo) as db:
        try:
            fence = capture_routes(db, ['catalog-publication', 'shared-resources', 'source:' + edition['source_id']], 'v2')
        except RouteChanged:
            return False
        owned = {'protocol': 'v2', 'routes': {key: value for key, value in fence['routes'].items() if key != 'catalog-publication'}}
        if owned != edition['_ingestion_fence']:
            raise RouteChanged('Gazette owner changed before replay')
        from .ingestion_authority import qualified_definition, require_authority
        from .ingestion_registry import reader_status
        from .ingestion_discovery import lock_record_keys
        publisher = require_authority(db, edition['registry_id'])
        reader = reader_status(db, edition['source_id'])
        if (reader['state'] != 'enumeration_ready' or reader['reader_revision'] != edition['reader_revision']
                or qualified_definition(publisher) != edition['definition']):
            raise RouteChanged('Gazette source changed before replay')
        lock_record_keys(db, edition['source_id'], [edition['record_key']])
        record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                            (edition['source_id'], edition['record_key'])).fetchone()
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?' + suffix,
                              (before['resource_key'],)).fetchone()
        current = db.execute('SELECT * FROM gazette_indexing WHERE id=?' + suffix, (index_id,)).fetchone()
        if (current is None or current['payload'] != before['payload'] or current['state'] != 'partial'
                or record is None or record['revision'] != edition['record_revision'] or resource is None
                or resource['raw_revision'] != before['raw_revision']):
            raise RouteChanged('Gazette listing or edition changed before replay')
        if not recovered_edition(db, repo, current, edition):
            return False
        # An old act locator does not identify its partition; another index could
        # otherwise continue authorizing the same stale boundary after this fence.
        duplicate = db.execute('''SELECT 1 FROM gazette_indexing candidate
            JOIN gazette_index_lanes lane ON lane.index_id=candidate.id
            WHERE candidate.resource_key=? AND candidate.raw_revision=? AND lane.source_id=? AND candidate.id<>? LIMIT 1''',
            (before['resource_key'], before['raw_revision'], edition['source_id'], index_id)).fetchone()
        if duplicate is not None:
            if edition.get('waiting_reason') != 'gazette_replay_multiple_indexes':
                edition['waiting_reason'] = 'gazette_replay_multiple_indexes'
                db.execute('UPDATE gazette_indexing SET payload=? WHERE id=?', (encode(edition), index_id))
            return False
        if not db.execute('SELECT 1 FROM gazette_index_acts WHERE index_id=? LIMIT 1', (index_id,)).fetchone():
            return False
        return begin_replay(db, current, edition, fence)

def advance_replay(repo, index_id, limit=32):
    """Reproject at most 32 workspaces before making a recovered edition runnable."""
    identifier(index_id)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('Invalid gazette replay batch')
    with transaction(repo) as db:
        event = db.execute('SELECT * FROM gazette_replay_events WHERE index_id=?', (index_id,)).fetchone()
        if event is None or event['state'] == 'complete':
            return False
        fence = capture_routes(db, ['shared-resources', 'source:' + event['source_id'], 'catalog-publication'], 'v2')
        before = db.execute('SELECT * FROM gazette_indexing WHERE id=?', (index_id,)).fetchone()
        if before is None:
            raise RouteChanged('Gazette replay index was removed')
        edition = json.loads(before['payload'])
        from .ingestion_authority import qualified_definition, require_authority
        from .ingestion_discovery import lock_record_keys
        from .ingestion_registry import reader_status
        try:
            publisher = require_authority(db, edition['registry_id'])
        except RouteChanged:
            publisher = None
        reader = reader_status(db, edition['source_id'])
        lock_record_keys(db, edition['source_id'], [edition['record_key']])
        record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                            (edition['source_id'], edition['record_key'])).fetchone()
        lock_admission_pool(db)
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        event = db.execute('SELECT * FROM gazette_replay_events WHERE index_id=?' + suffix, (index_id,)).fetchone()
        if event is None or event['state'] == 'complete':
            return False
        index = db.execute('SELECT * FROM gazette_indexing WHERE id=?' + suffix, (index_id,)).fetchone()
        if index is None or index['payload'] != before['payload']:
            raise RouteChanged('Gazette replay changed while acquiring locks')
        if edition['generation'] != event['generation'] or edition['source_id'] != event['source_id']:
            raise RouteChanged('Gazette replay input changed')
        if json.loads(event['owner_fence']) != fence:
            # A new owner may have restored earlier catalog bytes: retract every
            # dependent workspace again under the current route epochs.
            db.execute('''UPDATE gazette_replay_events SET owner_fence=?,publication_epoch=?,round=round+1,
                replay_allowed=0,cursor='',state='scanning',updated_at=? WHERE index_id=?''',
                (encode(fence), fence['routes']['catalog-publication'], int(time.time()), index_id))
            event = db.execute('SELECT * FROM gazette_replay_events WHERE index_id=?', (index_id,)).fetchone()
        resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?',
                              (index['resource_key'],)).fetchone()
        if (publisher is None or reader['state'] != 'enumeration_ready' or reader['reader_revision'] != edition['reader_revision']
                or qualified_definition(publisher) != edition['definition'] or record is None
                or record['revision'] != edition['record_revision'] or resource is None
                or resource['raw_revision'] != index['raw_revision']):
            db.execute('UPDATE gazette_replay_events SET replay_allowed=0 WHERE index_id=?', (index_id,))
            event = {**dict(event), 'replay_allowed': 0}
        if event['state'] == 'scanning':
            return _scan(db, repo, index, event, limit)
        return _finish(db, index, edition, event, limit)


def _scan(db, repo, index, event, limit):
    resource = repo._json_field(db, 'record.payload', 'unit_locator', 'resource_key')
    sql = '''SELECT workspace_id FROM (
        SELECT link.workspace_id FROM workspace_record_links link JOIN discovery_record_versions record
          ON record.source_id=link.source_id AND record.record_key=link.record_key AND record.revision=link.revision
          WHERE link.source_id=? AND ''' + resource + '''=?
        UNION SELECT workspace_id FROM ingestion_resource_grants WHERE source_id=? AND resource_key=?
        ) affected WHERE workspace_id>? ORDER BY workspace_id LIMIT ?'''
    rows = db.execute(sql, (event['source_id'], index['resource_key'], event['source_id'], index['resource_key'],
                            event['cursor'], limit)).fetchall()
    ids = [row['workspace_id'] for row in rows]
    if ids:
        lock_workspace_plan(db, workspace_plan(db, ids))
    for workspace in ids:
        canonical = canonical_workspace(db, workspace)
        previous = db.execute('SELECT round FROM gazette_replay_projection_targets WHERE index_id=? AND workspace_id=?',
                              (index['id'], canonical)).fetchone()
        if previous is None or previous['round'] != event['round']:
            _request_projection(db, index['id'], canonical, event['source_id'], event['round'])
    cursor = ids[-1] if ids else event['cursor']
    state = 'waiting' if len(rows) < limit else 'scanning'
    db.execute('UPDATE gazette_replay_events SET cursor=?,state=?,updated_at=? WHERE index_id=?',
               (cursor, state, int(time.time()), index['id']))
    return False


def _request_projection(db, index_id, workspace, source, round_number):
    generation = db.execute('''INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)
        ON CONFLICT(workspace_id) DO UPDATE SET desired_generation=ingestion_projection_requests.desired_generation+1
        RETURNING desired_generation''', (workspace,)).fetchone()[0]
    db.execute('''INSERT INTO gazette_replay_projection_targets VALUES (?,?,?,?) ON CONFLICT(index_id,workspace_id)
        DO UPDATE SET target_generation=excluded.target_generation,round=excluded.round''', (index_id, workspace, generation, round_number))
    db.execute('''INSERT INTO ingestion_hierarchy_projection_fences VALUES (?,?,?,?) ON CONFLICT(workspace_id)
        DO UPDATE SET source_id=excluded.source_id,generation=excluded.generation,updated_at=excluded.updated_at''',
        (workspace, source, generation, int(time.time())))


def _finish(db, index, edition, event, limit):
    aliases = db.execute('''SELECT target.workspace_id FROM gazette_replay_projection_targets target
        JOIN contest_workspaces workspace ON workspace.id=target.workspace_id
        WHERE target.index_id=? AND target.round=? AND workspace.canonical_id IS NOT NULL ORDER BY target.workspace_id LIMIT ?''',
        (index['id'], event['round'], limit)).fetchall()
    if aliases:
        ids = [row['workspace_id'] for row in aliases]
        lock_workspace_plan(db, workspace_plan(db, ids))
        for workspace in ids:
            canonical = canonical_workspace(db, workspace)
            _request_projection(db, index['id'], canonical, event['source_id'], event['round'])
            db.execute('DELETE FROM gazette_replay_projection_targets WHERE index_id=? AND workspace_id=?',
                       (index['id'], workspace))
        return False
    pending = db.execute('''SELECT 1 FROM gazette_replay_projection_targets target
        LEFT JOIN ingestion_projection_requests request ON request.workspace_id=target.workspace_id
        WHERE target.index_id=? AND target.round=? AND (request.workspace_id IS NULL OR request.applied_generation<target.target_generation)
        LIMIT 1''', (index['id'], event['round'])).fetchone()
    if pending is not None:
        return False
    revision = db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0]
    db.execute("UPDATE gazette_replay_events SET state='complete',required_published_revision=?,updated_at=? WHERE index_id=?",
               (revision, int(time.time()), index['id']))
    if not event['replay_allowed']:
        # Retraction is complete, but the old edition must not resume under changed evidence.
        edition['waiting_reason'] = 'gazette_replay_input_changed'
        db.execute("UPDATE gazette_indexing SET payload=?,state='partial' WHERE id=?", (encode(edition), index['id']))
        return False
    db.execute("UPDATE gazette_indexing SET state='ready' WHERE id=? AND payload=?", (index['id'], index['payload']))
    return True


def advance_pending_replays(repo, limit=20):
    """Advance pending retractions even if the original account changes its scope."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid gazette replay sweep')
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('gazette_replay','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='gazette_replay'" + suffix).fetchone()[0]
        query = "SELECT index_id FROM gazette_replay_events WHERE state<>'complete' AND index_id>? ORDER BY index_id LIMIT ?"
        rows = db.execute(query, (cursor, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(query, ('', limit)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='gazette_replay'",
                   (rows[-1]['index_id'] if rows else '', int(time.time())))
    completed = []
    for row in rows:
        try:
            if advance_replay(repo, row['index_id']):
                completed.append(row['index_id'])
        except RouteChanged:
            continue
    return completed
