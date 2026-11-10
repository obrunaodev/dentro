"""Find retained partial editions needing the bounded page-repair lane."""
import json
import time

from .ingestion_authority import require_authority, qualified_definition
from .ingestion_discovery import lock_record_keys
from .ingestion_gazette_repair import replay_empty_edition, schedule_page_repair, schedule_vision_repair
from .ingestion_registry import reader_status
from .ingestion_routes import RouteChanged, capture_routes
from .ingestion_storage import identifier, transaction


def dispatch_gazette_repairs(repo, sources, limit=20):
    """Schedule at most one page per retained current partial edition in a bounded sweep."""
    if not isinstance(sources, set) or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid gazette repair sweep')
    from .ingestion_gazette_replay import advance_pending_replays
    advance_pending_replays(repo, limit)
    sources = sorted(identifier(source) for source in sources)
    if not sources:
        return []
    with transaction(repo) as db:
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('gazette_repair_source','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        last = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='gazette_repair_source'" + suffix).fetchone()[0]
        after = [source for source in sources if source > last]
        selected = (after + [source for source in sources if source <= last])[:500]
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='gazette_repair_source'",
                   (selected[-1], int(time.time())))
        sources = selected
        db.execute("INSERT INTO ingestion_repair_cursors VALUES ('gazette_repair','',0) ON CONFLICT DO NOTHING")
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='gazette_repair'" + suffix).fetchone()[0]
        replay_pending = repo._json_field(db, 'i.payload', 'repair_replay_pending')
        sql = '''SELECT i.id FROM gazette_indexing i JOIN gazette_index_lanes l ON l.index_id=i.id
            WHERE l.source_id IN (''' + ','.join('?' for _ in sources) + ''') AND i.state IN ('partial','ready') AND i.id>?
            AND (EXISTS (SELECT 1 FROM gazette_index_pages p WHERE p.index_id=i.id AND p.accepted=0)
                 OR (i.state='ready' AND ''' + replay_pending + ''' IN ('1','true')))
            ORDER BY i.id LIMIT ?'''
        rows = db.execute(sql, (*sources, cursor, limit)).fetchall()
        if not rows and cursor:
            rows = db.execute(sql, (*sources, '', limit)).fetchall()
        db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='gazette_repair'",
                   (rows[-1]['id'] if rows else '', int(time.time())))
    checked = []
    for row in rows:
        try:
            scheduled = _dispatch_one(repo, row['id'])
            from .ingestion_gazette_replay import advance_replay, start_eligible_replay
            start_eligible_replay(repo, row['id'])
            if advance_replay(repo, row['id']):
                scheduled = 'replay'
            if scheduled == 'replay':
                from .ingestion_gazette import schedule_edition
                job = schedule_edition(repo, row['id'])
                scheduled = [] if job is None else [job]
        except RouteChanged:
            continue
        checked.extend(scheduled)
    return checked


def _dispatch_one(repo, index_id):
    with transaction(repo) as db:
        row = db.execute('SELECT * FROM gazette_indexing WHERE id=?', (index_id,)).fetchone()
        if row is None or row['state'] not in ('partial', 'ready'):
            return []
        edition = json.loads(row['payload'])
        if row['state'] == 'ready':
            return 'replay' if edition.get('repair_replay_pending') is True else []
        if edition.get('waiting_reason') == 'edition_outside_window':
            return []
        fence = capture_routes(db, ['shared-resources', 'source:' + edition['source_id']], 'v2')
        if fence != edition['_ingestion_fence']:
            raise RouteChanged('Gazette owner changed before repair dispatch')
        entry = require_authority(db, edition['registry_id'])
        reader = reader_status(db, edition['source_id'])
        if (reader['state'] != 'enumeration_ready' or reader['reader_revision'] != edition['reader_revision']
                or qualified_definition(entry) != edition['definition']):
            raise RouteChanged('Gazette source changed before repair dispatch')
        lock_record_keys(db, edition['source_id'], [edition['record_key']])
        record = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                            (edition['source_id'], edition['record_key'])).fetchone()
        if record is None or record['revision'] != edition['record_revision']:
            raise RouteChanged('Gazette listing changed before repair dispatch')
        suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
        resource = db.execute('SELECT raw_revision FROM ingestion_resource_state WHERE resource_key=?' + suffix,
                              (row['resource_key'],)).fetchone()
        current = db.execute('SELECT payload FROM gazette_indexing WHERE id=?' + suffix, (index_id,)).fetchone()
        if resource is None or resource['raw_revision'] != row['raw_revision'] or current['payload'] != row['payload']:
            raise RouteChanged('Gazette bytes or context changed before repair dispatch')
        cpu = schedule_page_repair(db, repo, dict(row), edition)
        vision = schedule_vision_repair(db, repo, dict(row), edition)
        if replay_empty_edition(db, repo, dict(row), edition):
            return 'replay'
        return [job for job in (cpu, vision) if job is not None]
