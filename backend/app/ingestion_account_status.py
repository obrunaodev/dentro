"""Summarize unresolved v2 work within an account's selected public sources."""
import json


def account_ingestion_issues(repo, sources):
    """Return bounded examples and totals without exposing another account's scope."""
    selected = {source['id']: source for source in sources}
    inspections, files, containers = [], [], []
    inspection_total, file_total, container_total = 0, 0, 0
    ids = sorted(selected)
    with repo.connection() as db:
        for offset in range(0, len(ids), 500):
            batch = ids[offset:offset + 500]
            marks = ','.join('?' for _ in batch)
            scope = " JOIN ingestion_routes route ON route.id='source:' || item.source_id AND route.mode IN ('v2','paused','shadow') "
            inspection_join = ''' LEFT JOIN ingestion_inspection_evidence e ON e.source_id=item.source_id
                AND e.record_key=item.record_key AND e.record_revision=item.revision'''
            inspection_where = ' WHERE item.source_id IN (' + marks + ") AND (item.outcome='inspection_incomplete' OR e.state='incomplete')"
            file_where = ' WHERE item.source_id IN (' + marks + ')'
            inspection_total += db.execute('SELECT COUNT(*) FROM discovery_records item' + scope + inspection_join + inspection_where, tuple(batch)).fetchone()[0]
            file_total += db.execute('SELECT COUNT(*) FROM ingestion_resource_refresh_gaps item' + scope + file_where, tuple(batch)).fetchone()[0]
            rows = db.execute('''SELECT item.source_id,item.record_key,item.payload,COALESCE(e.updated_at,item.updated_at) AS checked_at,
                e.payload AS evidence FROM discovery_records item''' + scope + inspection_join
                + inspection_where + ' ORDER BY checked_at DESC,item.record_key LIMIT 20', tuple(batch)).fetchall()
            for row in rows:
                record = json.loads(row['payload'])
                evidence = json.loads(row['evidence']) if row['evidence'] is not None else {}
                inspections.append({'source_id': row['source_id'], 'source_label': selected[row['source_id']]['label'],
                    'title': record['title'], 'url': record['url'], 'reason': evidence.get('reason', 'inspection_incomplete'),
                    'checked_at': row['checked_at']})
            rows = db.execute('''SELECT item.source_id,item.reason,item.updated_at,resource.url FROM ingestion_resource_refresh_gaps item'''
                + scope + ' JOIN linked_resources resource ON resource.resource_key=item.resource_key' + file_where
                + ' ORDER BY item.updated_at DESC,item.resource_key LIMIT 20', tuple(batch)).fetchall()
            files.extend({'source_id': row['source_id'], 'source_label': selected[row['source_id']]['label'],
                'url': row['url'], 'reason': row['reason'], 'checked_at': row['updated_at']} for row in rows)
            html_join = ''' JOIN discovery_records record ON record.source_id=item.source_id
                AND record.record_key=item.record_key AND record.revision=item.record_revision
                JOIN ingestion_resource_grants grant_row ON grant_row.id=item.grant_id AND grant_row.active=1
                AND grant_row.source_id=item.source_id AND grant_row.record_key=item.record_key
                AND grant_row.record_revision=item.record_revision AND grant_row.resource_key=item.resource_key
                JOIN ingestion_resource_state state ON state.resource_key=item.resource_key
                JOIN resource_semantics semantic ON semantic.resource_key=state.resource_key
                AND semantic.generation=state.semantic_generation AND state.semantic_generation=item.semantic_generation'''
            html_where = file_where
            file_total += db.execute('SELECT COUNT(*) FROM ingestion_html_refresh_gaps item' + scope
                + html_join + html_where, tuple(batch)).fetchone()[0]
            rows = db.execute('SELECT item.source_id,item.reason,item.updated_at,resource.url FROM ingestion_html_refresh_gaps item'
                + scope + html_join + ' JOIN linked_resources resource ON resource.resource_key=item.resource_key'
                + html_where + ' ORDER BY item.updated_at DESC,item.resource_key,item.grant_id LIMIT 20',
                tuple(batch)).fetchall()
            files.extend({'source_id': row['source_id'], 'source_label': selected[row['source_id']]['label'],
                'url': row['url'], 'reason': row['reason'], 'checked_at': row['updated_at']} for row in rows)
            container_join = ''' JOIN discovery_records record ON record.source_id=item.source_id
                AND record.record_key=item.record_key AND record.revision=item.record_revision'''
            container_total += db.execute('SELECT COUNT(*) FROM ingestion_container_refresh_gaps item' + scope
                + container_join + file_where, tuple(batch)).fetchone()[0]
            rows = db.execute('SELECT item.source_id,item.reason,item.updated_at,record.payload FROM ingestion_container_refresh_gaps item'
                + scope + container_join + file_where + ' ORDER BY item.updated_at DESC,item.scan_id LIMIT 20', tuple(batch)).fetchall()
            for row in rows:
                record = json.loads(row['payload'])
                containers.append({'source_id': row['source_id'], 'source_label': selected[row['source_id']]['label'],
                    'title': record['title'], 'url': record['url'], 'reason': row['reason'], 'checked_at': row['updated_at']})
        from .ingestion_hierarchy_invalidation import account_hierarchy_invalidations
        hierarchy = account_hierarchy_invalidations(repo, db, selected)
    inspections.sort(key=lambda item: (-item['checked_at'], item['url']))
    files = list({(item['source_id'], item['url'], item['reason']): item
                  for item in sorted(files, key=lambda item: item['checked_at'])}.values())
    files.sort(key=lambda item: (-item['checked_at'], item['url']))
    containers.sort(key=lambda item: (-item['checked_at'], item['url']))
    return {'inspections': {'total': inspection_total, 'items': inspections[:20]},
            'file_refreshes': {'total': file_total, 'items': files[:20]},
            'container_refreshes': {'total': container_total, 'items': containers[:20]},
            'hierarchy_invalidations': hierarchy}
