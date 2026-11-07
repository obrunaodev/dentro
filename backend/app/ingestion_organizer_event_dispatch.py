"""Schedule exact organizer events only while their institution remains selected."""
import json
import time

from .ingestion_storage import identifier, transaction


def dispatch_organizer_events(repo, selected, refreshes, limit=100):
    """Activate and refresh bounded verified child events of selected institution sources."""
    if not isinstance(selected, dict) or not isinstance(refreshes, dict) or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Invalid organizer event dispatch scope')
    parents = sorted(identifier(source) for source in selected)
    if not parents:
        return []
    rows, remaining = [], limit
    for offset in range(0, len(parents), 500):
        batch = parents[offset:offset + 500]
        with transaction(repo) as db:
            db.execute("INSERT INTO ingestion_repair_cursors VALUES ('organizer_event_dispatch','',0) ON CONFLICT DO NOTHING")
            suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
            cursor = db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='organizer_event_dispatch'" + suffix).fetchone()[0]
            slots = ','.join('?' for _ in batch)
            query = '''SELECT link.id,link.source_id,source.payload FROM ingestion_organizer_links link
                JOIN registry_sources source ON source.url=link.url AND source.authority_status='approved'
                WHERE link.id>? AND link.source_id IN (''' + slots + ') ORDER BY link.id LIMIT ?'
            page = db.execute(query, (cursor, *batch, remaining)).fetchall()
            if not page and cursor:
                page = db.execute(query, ('', *batch, remaining)).fetchall()
            db.execute("UPDATE ingestion_repair_cursors SET cursor=?,updated_at=? WHERE kind='organizer_event_dispatch'",
                       (page[-1]['id'] if page else '', int(time.time())))
        rows.extend(page)
        remaining -= len(page)
        if not remaining:
            break
    from .ingestion_dispatch import dispatch_source
    from .ingestion_source_owner import source_owner
    jobs = []
    for row in rows:
        entry = json.loads(row['payload'])
        proof = entry.get('authority_evidence', {})
        definition = entry.get('definition')
        if (entry.get('kind') != 'organizer' or proof.get('organizer_link_id') != row['id']
                or proof.get('record_source_id') != row['source_id'] or not isinstance(definition, dict)
                or definition.get('config', {}).get('record_reader', {}).get('mode') != 'auxiliary_event'):
            continue
        definition = {**definition, 'registry_id': entry['id']}
        if 'research_context' in selected[row['source_id']]:
            definition['research_context'] = selected[row['source_id']]['research_context']
        if source_owner(repo, entry['id'], definition) == 'v2':
            jobs.extend(dispatch_source(repo, entry['id'], definition, refreshes.get(row['source_id'])))
    return jobs
