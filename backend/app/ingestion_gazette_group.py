"""Fence and release large gazette replay groups in bounded database turns."""
import json
import time

from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import encode, identifier, transaction


def begin_group(db, index_id):
    """Start durable peer staging after the resource-wide event is established."""
    db.execute("INSERT INTO gazette_replay_groups VALUES (?,'staging','',?) ON CONFLICT(index_id) DO UPDATE SET phase='staging',cursor='',updated_at=excluded.updated_at",
               (identifier(index_id), int(time.time())))
    db.execute('DELETE FROM gazette_replay_group_members WHERE index_id=?', (index_id,))


def stage_group(db, repo, index, edition, limit):
    """Fence at most one bounded batch while the shared publication event remains pending."""
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    group = db.execute('SELECT * FROM gazette_replay_groups WHERE index_id=?' + suffix, (index['id'],)).fetchone()
    if group is None or group['phase'] != 'staging':
        return False
    rows = db.execute('''SELECT peer.* FROM gazette_indexing peer JOIN gazette_index_lanes lane ON lane.index_id=peer.id
        WHERE peer.resource_key=? AND peer.raw_revision=? AND lane.source_id=? AND peer.id<>? AND peer.id>?
        ORDER BY peer.id LIMIT ?''' + (' FOR UPDATE OF peer' if hasattr(db, 'raw') else ''),
        (index['resource_key'], index['raw_revision'], edition['source_id'], index['id'], group['cursor'], limit)).fetchall()
    from .ingestion_gazette_replay import _compatible_peer, _same_peer_context
    for row in rows:
        peer = dict(row)
        old = json.loads(peer['payload'])
        allowed = (_compatible_peer(repo, db, peer, edition) or
                   peer['state'] in ('ready', 'running') and _same_peer_context(old, edition))
        db.execute('INSERT INTO gazette_index_contexts VALUES (?,?,?) ON CONFLICT DO NOTHING',
                   (peer['id'], old['generation'], peer['payload']))
        # Restart a compatible unfinished peer from cached pages: repaired
        # earlier boundaries can invalidate its saved open-act cursor. Keep
        # incompatible progress intact until its own source is requalified.
        target = {**old, **({'validation_replay':edition['validation_replay']} if 'validation_replay' in edition else {}), 'generation': old['generation'] + 1,
                  'repair_replay_pending': allowed, 'repair_group_owner': index['id']}
        if allowed:
            target.update(cursor=1, act_cursor={'open': None}, total_pages=None, gaps=0)
        if not allowed:
            target['waiting_reason'] = 'gazette_replay_peer_not_ready'
        db.execute("UPDATE gazette_indexing SET payload=?,state='partial' WHERE id=?", (encode(target), peer['id']))
        db.execute('INSERT INTO gazette_replay_group_members VALUES (?,?,?,?)',
                   (index['id'], peer['id'], target['generation'], int(allowed)))
    cursor = rows[-1]['id'] if rows else group['cursor']
    db.execute('UPDATE gazette_replay_groups SET phase=?,cursor=?,updated_at=? WHERE index_id=?',
               ('staged' if len(rows) < limit else 'staging', cursor, int(time.time()), index['id']))
    return True


def release_group(repo, index_id, limit=32):
    """Resume at most one bounded batch after the shared retraction has completed."""
    identifier(index_id)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('Invalid gazette group batch')
    with transaction(repo) as db:
        group = db.execute('SELECT * FROM gazette_replay_groups WHERE index_id=?', (index_id,)).fetchone()
        event = db.execute('SELECT * FROM gazette_replay_events WHERE index_id=?', (index_id,)).fetchone()
        if group is None or group['phase'] != 'releasing' or event is None or event['state'] != 'complete':
            return False
        fence = capture_routes(db, ['shared-resources', 'source:' + event['source_id']], 'v2')
        owner = db.execute('SELECT * FROM gazette_indexing WHERE id=?', (index_id,)).fetchone()
        if owner is None:
            raise RouteChanged('Gazette group owner was removed')
        owner_payload = json.loads(owner['payload'])
        # Match registration's authority -> record -> resource -> index order.
        # A revoked authority cannot make any staged peer runnable.
        from .ingestion_authority import qualified_definition, require_authority
        from .ingestion_discovery import lock_record_keys
        from .ingestion_registry import reader_status
        publisher = require_authority(db, owner_payload['registry_id'])
        if hasattr(db, 'raw'):
            db.execute('SELECT source_id FROM ingestion_channel_aliases WHERE source_id=? FOR SHARE',
                       (event['source_id'],)).fetchone()
        reader = reader_status(db, event['source_id'])
        if hasattr(db, 'raw') and reader['channel_id'] is not None:
            db.execute('SELECT channel_id FROM ingestion_reader_states WHERE channel_id=? FOR SHARE',
                       (reader['channel_id'],)).fetchone()
            if reader_status(db, event['source_id']) != reader:
                raise RouteChanged('Gazette reader changed during group release')
        lock_record_keys(db, event['source_id'], [owner_payload['record_key']])
        record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                            (event['source_id'], owner_payload['record_key'])).fetchone()
        resource_suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
        resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?' + resource_suffix,
                              (owner['resource_key'],)).fetchone()
        from .page_validation_replay_state import validation_replay_current
        validation_current=validation_replay_current(db,owner_payload)
        context_current = (validation_current and owner_payload['_ingestion_fence'] == fence
            and qualified_definition(publisher) == owner_payload['definition']
            and reader['state'] == 'enumeration_ready' and reader['reader_revision'] == owner_payload['reader_revision']
            and record is not None and record['revision'] == owner_payload['record_revision']
            and resource is not None and resource['raw_revision'] == owner['raw_revision'])
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        group = db.execute('SELECT * FROM gazette_replay_groups WHERE index_id=?' + suffix, (index_id,)).fetchone()
        if group['phase'] != 'releasing':
            return False
        current_owner = db.execute('SELECT payload,raw_revision FROM gazette_indexing WHERE id=?' + suffix,
                                   (index_id,)).fetchone()
        if current_owner is None or current_owner['payload'] != owner['payload'] or current_owner['raw_revision'] != owner['raw_revision']:
            raise RouteChanged('Gazette group owner changed during release')
        rows = db.execute('''SELECT * FROM gazette_replay_group_members WHERE index_id=? AND peer_id>?
                             ORDER BY peer_id LIMIT ?''', (index_id, group['cursor'], limit)).fetchall()
        for member in rows:
            peer = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?' + suffix, (member['peer_id'],)).fetchone()
            if peer is None:
                raise RouteChanged('Gazette group member was removed')
            payload = json.loads(peer['payload'])
            if payload.get('repair_group_owner') != index_id or payload.get('generation') != member['generation']:
                raise RouteChanged('Gazette group member changed during release')
            if event['replay_allowed'] and member['replay_allowed'] and context_current:
                db.execute("UPDATE gazette_indexing SET state='ready' WHERE id=?", (member['peer_id'],))
            else:
                payload['waiting_reason'] = 'gazette_replay_peer_not_ready'
                db.execute("UPDATE gazette_indexing SET state='partial',payload=? WHERE id=?", (encode(payload), member['peer_id']))
        cursor = rows[-1]['peer_id'] if rows else group['cursor']
        db.execute('UPDATE gazette_replay_groups SET phase=?,cursor=?,updated_at=? WHERE index_id=?',
                   ('complete' if len(rows) < limit else 'releasing', cursor, int(time.time()), index_id))
    return True
