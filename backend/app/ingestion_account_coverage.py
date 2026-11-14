"""Report account-scoped v2 evidence without treating idle work as complete coverage."""
import json

from .ingestion_storage import encode, identity


def account_ingestion_coverage(repo, sources):
    """Aggregate selected source evidence separately from legacy collection metrics."""
    if not isinstance(sources, list) or any(not isinstance(item, dict) or not isinstance(item.get('id'), str) for item in sources):
        raise ValueError('Invalid account coverage sources')
    selected = {item['id']: item for item in sources}
    ids = sorted(selected)
    with repo.connection() as db:
        details = [item for item in _sources(db, selected, ids) if item['route_mode'] in ('v2', 'shadow', 'paused')]
        ids = [item['source_id'] for item in details]
        records = _group_counts(db, 'discovery_records', 'source_id', ids, 'kind')
        outcomes = _group_counts(db, 'discovery_records', 'source_id', ids, 'outcome')
        scope, params = _selected('record.source_id', ids)
        workspaces = '''SELECT DISTINCT record.workspace_id FROM discovery_records record
            JOIN contest_workspaces workspace ON workspace.id=record.workspace_id
            WHERE workspace.canonical_id IS NULL AND ''' + scope
        resource_scope = 'item.workspace_id IN (' + workspaces + ')'
        resources = _resources(db, resource_scope, params)
        publication = _publication(db, workspaces, params)
        decision = repo._json_field(db, 'workspace.payload', 'catalog_decision', 'inclusion')
        dispositions = {row['decision']: row['count'] for row in db.execute(
            "SELECT COALESCE(" + decision + ", 'unclassified') AS decision,COUNT(*) AS count FROM contest_workspaces workspace "
            'WHERE workspace.id IN (' + workspaces + ') GROUP BY ' + decision, params)}
    gazette = {}
    for source in details:
        for state, count in source['gazette_indexing']['by_state'].items():
            gazette[state] = gazette.get(state, 0) + count
    return {'selected_sources': len(ids), 'configured_sources': len(selected), 'sources': details,
        'gazette_indexing': {'total': sum(gazette.values()), 'by_state': gazette},
        'discovery_records': {'total': sum(records.values()), 'by_kind': records, 'by_outcome': outcomes},
        'workspaces': {'total': sum(dispositions.values()), 'by_decision': dispositions},
        'resources': resources, 'catalog_publication': publication,
        'national_coverage_verified': False,
        'completeness_basis': 'Only explicit current-reader listing receipts describe enumeration; processing states do not certify complete documents or nationwide coverage.'}


def _selected(column, ids):
    # One outer DISTINCT preserves shared-file/workspace identity across 500-source clauses.
    chunks = [ids[offset:offset + 500] for offset in range(0, len(ids), 500)]
    return ('(' + ' OR '.join(column + ' IN (' + ','.join('?' for _ in batch) + ')' for batch in chunks) + ')', tuple(ids)) if ids else ('1=0', ())


def _group_counts(db, table, column, ids, group):
    clause, params = _selected(column, ids)
    return {row['value']: row['count'] for row in db.execute(
        'SELECT ' + group + ' AS value,COUNT(*) AS count FROM ' + table + ' WHERE ' + clause + ' GROUP BY ' + group, params)}


def _resources(db, scope, params):
    row = db.execute('''SELECT COUNT(*) AS associations,COUNT(DISTINCT item.resource_key) AS distinct_files,
        COUNT(DISTINCT CASE WHEN EXISTS(SELECT 1 FROM ingestion_resource_state state
            JOIN resource_versions version ON version.resource_key=state.resource_key AND version.revision=state.raw_revision
            WHERE state.resource_key=item.resource_key AND state.raw_revision>0) THEN item.resource_key END) AS downloaded_files,
        COALESCE(SUM(CASE WHEN item.desired_generation>item.applied_generation THEN 1 ELSE 0 END),0) AS processing_pending,
        COUNT(DISTINCT CASE WHEN EXISTS(SELECT 1 FROM ingestion_resource_state state
            WHERE state.resource_key=item.resource_key AND state.desired_fetch>state.completed_fetch) THEN item.resource_key END) AS refresh_pending
        FROM contest_resources item WHERE ''' + scope, params).fetchone()
    result = {key: int(value) for key, value in dict(row).items()}
    result['by_state'] = {row['state']: row['count'] for row in db.execute(
        'SELECT item.state,COUNT(*) AS count FROM contest_resources item WHERE ' + scope + ' GROUP BY item.state', params)}
    result['file_count_basis'] = 'distinct inventoried resource keys, not complete extracted PDFs'
    return result


def _publication(db, workspaces, params):
    row = db.execute('''SELECT COALESCE(SUM(desired_generation),0) AS desired_generations,
        COALESCE(SUM(applied_generation),0) AS applied_generations,
        COALESCE(SUM(CASE WHEN desired_generation>applied_generation THEN 1 ELSE 0 END),0) AS pending_workspaces
        FROM ingestion_projection_requests WHERE workspace_id IN (''' + workspaces + ')', params).fetchone()
    # PostgreSQL SUM(bigint) returns Decimal; generation counters must remain exact JSON integers.
    result = {key: int(value) for key, value in dict(row).items()}
    # Projection completion is not publication; this timestamp comes only from durable publication state.
    state = db.execute('SELECT revision,published_revision,last_published_at FROM catalog_state WHERE id=1').fetchone()
    # The schema's zero timestamp means no snapshot has been published, not January 1970.
    result.update({'last_published_at': state['last_published_at'] if state is not None and state['last_published_at'] > 0 else None,
        'timestamp_scope': 'shared catalog publication, not proof that every selected source completed',
        'generation_basis': 'workspace projection requests, separate from snapshot publication'})
    return result


def _sources(db, selected, ids):
    results = []
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset + 500]
        clause, params = _selected('source_id', batch)
        listings = {}
        for row in db.execute('SELECT source_id,lane,state,desired_generation,applied_generation,checked_at,reason,payload FROM ingestion_listing_requests WHERE ' + clause, params):
            value = dict(row)
            payload = json.loads(value.pop('payload'))
            value['window'] = payload.get('window')
            listings.setdefault(value.pop('source_id'), []).append(value)
        reader_rows = _reader_rows(db, batch)
        pending_editions = _pending_edition_counts(db, batch)
        unreadable_pages = _unaccepted_page_counts(db, batch)
        blocked_replays = _blocked_replay_counts(db, batch)
        for source_id in batch:
            if reader_rows[source_id]['route_mode'] not in ('v2', 'shadow', 'paused'):
                continue
            result = reader_rows.get(source_id, {'source_id': source_id, 'channel_id': None,
                'route_mode': None, 'reader_revision': None, 'reader_state': 'unconfigured', 'current_revision': None})
            result['label'] = selected[source_id].get('label', source_id)
            result['listing'] = sorted(listings.get(source_id, []), key=lambda value: value['lane'])
            result['reader'] = {'revision': result.pop('reader_revision'), 'state': result.pop('reader_state'),
                'current': result.pop('current_revision')}
            result['last_successful_listing_check'] = max((item['checked_at'] for item in result['listing'] if item['checked_at'] is not None), default=None)
            result['coverage'] = _coverage(db, selected[source_id], result)
            result['gazette_indexing'] = _gazette(db, source_id, result['reader'], pending_editions, unreadable_pages, blocked_replays)
            results.append(result)
    return results


def _reader_rows(db, ids):
    values = ','.join('(?)' for _ in ids)
    rows = db.execute('''WITH selected(source_id) AS (VALUES ''' + values + ''')
        SELECT selected.source_id,alias.channel_id,route.mode AS route_mode,
            reader.reader_revision,CASE WHEN (SELECT COUNT(*) FROM ingestion_channel_alias_claims claim WHERE claim.source_id=selected.source_id)>1 THEN 'unconfigured' ELSE COALESCE(reader.state,'unconfigured') END AS reader_state,
            CASE WHEN reader.reader_revision=channel.reader_revision AND (SELECT COUNT(*) FROM ingestion_channel_alias_claims claim WHERE claim.source_id=selected.source_id)<=1 THEN 1 ELSE 0 END AS current_revision
        FROM selected LEFT JOIN ingestion_channel_aliases alias ON alias.source_id=selected.source_id
        LEFT JOIN ingestion_reader_states reader ON reader.channel_id=alias.channel_id
        LEFT JOIN ingestion_channels channel ON channel.id=alias.channel_id
        LEFT JOIN ingestion_routes route ON route.id='source:' || selected.source_id''', tuple(ids))
    return {row['source_id']: dict(row) for row in rows}


def _coverage(db, source, detail):
    if detail['channel_id'] is None or not detail['reader']['current']:
        return []
    scope = identity({'geography': source['geography'], 'context': source.get('research_context', {})})
    windows = sorted({encode(item['window']) for item in detail['listing'] if item['window'] is not None})
    if not windows:
        return []
    clause, params = _selected('window_key', windows)
    rows = db.execute('''SELECT stage,state,reader_revision,scope_hash,window_key,updated_at FROM ingestion_coverage
        WHERE channel_id=? AND reader_revision=? AND scope_hash=? AND ''' + clause + ' ORDER BY stage,window_key LIMIT 6',
        (detail['channel_id'], detail['reader']['revision'], scope, *params))
    return [dict(row) for row in rows]


def _pending_edition_counts(db, sources):
    revision = "CAST(CAST(request.payload AS JSONB)->>'reader_revision' AS INTEGER)" if hasattr(db, 'raw') else "json_extract(request.payload,'$.reader_revision')"
    scope, params = _selected('request.source_id', sources)
    rows = db.execute('''SELECT request.source_id,''' + revision + ''' AS reader_revision,COUNT(*) AS count
        FROM ingestion_edition_requests request
        JOIN ingestion_resource_state resource ON resource.resource_key=request.resource_key
        JOIN discovery_records record ON record.source_id=request.source_id
            AND record.record_key=request.record_key AND record.revision=request.record_revision
        WHERE ''' + scope + ''' AND (request.applied_raw=0 OR request.applied_raw<resource.raw_revision)
        GROUP BY request.source_id,''' + revision, params)
    return {(row['source_id'], row['reader_revision']): row['count'] for row in rows}


def _unaccepted_page_counts(db, sources):
    revision = "CAST(CAST(indexing.payload AS JSONB)->>'reader_revision' AS INTEGER)" if hasattr(db, 'raw') else "json_extract(indexing.payload,'$.reader_revision')"
    scope, params = _selected('lane.source_id', sources)
    rows = db.execute('''SELECT source_id,reader_revision,COUNT(*) AS count FROM (
        SELECT DISTINCT lane.source_id,''' + revision + ''' AS reader_revision,indexing.resource_key,page.page
        FROM gazette_index_lanes lane JOIN gazette_indexing indexing ON indexing.id=lane.index_id
        JOIN ingestion_resource_state resource ON resource.resource_key=indexing.resource_key AND resource.raw_revision=indexing.raw_revision
        JOIN gazette_index_pages page ON page.index_id=indexing.id WHERE page.accepted=0 AND ''' + scope + '''
        ) unaccepted GROUP BY source_id,reader_revision''', params)
    return {(row['source_id'], row['reader_revision']): row['count'] for row in rows}


def _blocked_replay_counts(db, sources):
    revision = "CAST(CAST(indexing.payload AS JSONB)->>'reader_revision' AS INTEGER)" if hasattr(db, 'raw') else "json_extract(indexing.payload,'$.reader_revision')"
    reason = "CAST(indexing.payload AS JSONB)->>'waiting_reason'" if hasattr(db, 'raw') else "json_extract(indexing.payload,'$.waiting_reason')"
    scope, params = _selected('lane.source_id', sources)
    rows = db.execute('''SELECT source_id,reader_revision,reason,COUNT(*) AS count FROM (
        SELECT lane.source_id,''' + revision + ''' AS reader_revision,indexing.resource_key,
        CASE WHEN MAX(CASE WHEN ''' + reason + '''='gazette_replay_group_over_limit' THEN 1 ELSE 0 END)=1
            THEN 'gazette_replay_group_over_limit'
            WHEN MAX(CASE WHEN ''' + reason + '''='gazette_replay_peer_not_ready' THEN 1 ELSE 0 END)=1
            THEN 'gazette_replay_peer_not_ready' ELSE 'gazette_replay_multiple_indexes' END AS reason
        FROM gazette_index_lanes lane
        JOIN gazette_indexing indexing ON indexing.id=lane.index_id
        JOIN ingestion_resource_state resource ON resource.resource_key=indexing.resource_key AND resource.raw_revision=indexing.raw_revision
        WHERE ''' + scope + ''' AND indexing.state='partial' AND ''' + reason + ''' IN
        ('gazette_replay_multiple_indexes','gazette_replay_group_over_limit','gazette_replay_peer_not_ready')
        GROUP BY lane.source_id,''' + revision + ''',indexing.resource_key) blocked
        GROUP BY source_id,reader_revision,reason''', params)
    result = {}
    for row in rows:
        result.setdefault((row['source_id'], row['reader_revision']), {})[row['reason']] = row['count']
    return result


def _gazette(db, source, reader, pending_editions, unreadable_pages, blocked_replays):
    states = {}
    awaiting = None
    unaccepted = None
    replay_blocked = None
    if reader['current']:
        revision = "CAST(CAST(indexing.payload AS JSONB)->>'reader_revision' AS INTEGER)" if hasattr(db, 'raw') else "json_extract(indexing.payload,'$.reader_revision')"
        rows = db.execute('''SELECT indexing.state,COUNT(*) AS count FROM gazette_index_lanes lane
            JOIN gazette_indexing indexing ON indexing.id=lane.index_id
            JOIN ingestion_resource_state resource ON resource.resource_key=indexing.resource_key AND resource.raw_revision=indexing.raw_revision
            WHERE lane.source_id=? AND ''' + revision + '=? GROUP BY indexing.state', (source, reader['revision']))
        states = {row['state']: row['count'] for row in rows}
        awaiting = pending_editions.get((source, reader['revision']), 0)
        unaccepted = unreadable_pages.get((source, reader['revision']), 0)
        replay_blocked = blocked_replays.get((source, reader['revision']), {})
    return {'by_state': states, 'awaiting_index': awaiting, 'unaccepted_pages': unaccepted,
            'replay_blocked': replay_blocked,
            'basis': 'current reader and resource revision only; listing enumeration is separate'}
