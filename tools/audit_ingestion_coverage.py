"""Export bounded, read-only coverage evidence without copying profiles or document bodies."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path


def selected_sources(db, user_id):
    """Read saved scope and source metadata, keeping private profile and search text out of the receipt."""
    preference = db.execute('SELECT payload FROM user_region_preferences WHERE user_id=%s', (user_id,)).fetchone()
    selection = db.execute('SELECT payload FROM user_collection_sources WHERE user_id=%s', (user_id,)).fetchone()
    if preference is None or selection is None:
        raise ValueError('Account has no saved source selection')
    preference, selection = json.loads(preference['payload']), json.loads(selection['payload'])
    if not isinstance(selection, list) or len(selection) > 512:
        raise ValueError('Coverage audit permits at most 512 selected sources')
    identities = [item['registry_id'] for item in selection]
    rows = db.execute('SELECT id,payload FROM registry_sources WHERE id=ANY(%s)', (identities,)).fetchall()
    sources = []
    for row in rows:
        value = json.loads(row['payload'])
        source = {key: value.get(key) for key in ('id', 'label', 'url', 'kind', 'jurisdiction', 'branch',
            'geography', 'authority_status', 'collection_status', 'endpoint_verification')}
        definition = value.get('definition')
        source['reader'] = None if definition is None else {'adapter': definition['adapter'],
            'config_keys': sorted(definition['config']),
            'listing_scope': {key: definition['config'][key] for key in ('listing_tag', 'listing_class', 'include_root',
                'include_terms', 'exclude_terms', 'pagination', 'date_partition') if key in definition['config']}}
        sources.append(source)
    return {key: preference[key] for key in ('scopes', 'branches', 'states')}, sources


def latest_collections(db, selected):
    """Keep protocol receipts distinct from reachability and from complete source enumeration."""
    rows = db.execute('''SELECT DISTINCT ON (source_id) id,source_id,status,checked_at,result
        FROM source_runs WHERE result::jsonb ? 'source_definition'
        ORDER BY source_id,id DESC LIMIT 2049''').fetchall()
    if len(rows) > 2048:
        raise ValueError('Audit source-run bound exceeded; narrow the snapshot query')
    sources = {source['id'] for source in selected}
    result = []
    for row in rows:
        value = json.loads(row['result'])
        definition = value['source_definition']
        if definition.get('registry_id') not in sources:
            continue
        manifest = db.execute('SELECT payload FROM collection_manifests WHERE run_id=%s', (row['id'],)).fetchone()
        if manifest is not None:
            raw = json.loads(manifest['payload'])
            resources = raw.get('resources', [])
            manifest = {key: raw.get(key) for key in ('schema', 'window', 'listing_complete', 'collection_complete', 'meaning')}
            manifest.update(resources_count=len(resources),
                pending_download_count=len(raw.get('pending_download_urls', [])),
                observed_urls=[item['url'] for item in resources[:32]], observed_urls_truncated=len(resources) > 32)
        result.append({'source_id': row['source_id'], 'registry_id': definition['registry_id'],
            'checked_at': row['checked_at'], 'status': row['status'], 'url': value.get('url'),
            'observations_count': value.get('observations_count'), 'sweep_complete': value.get('sweep_complete'),
            'limitation': value.get('limitation'), 'manifest': manifest})
    return result


def snapshot(db, user_id):
    """Capture coverage and catalog metadata inside a read-only, consistent database transaction."""
    if type(user_id) is not int or user_id < 1:
        raise ValueError('A positive account identity is required')
    preference, sources = selected_sources(db, user_id)
    counts = {table: db.execute('SELECT COUNT(*) AS count FROM ' + table).fetchone()['count']
              for table in ('registry_sources', 'discovery_records', 'contest_workspaces', 'opportunities')}
    opportunities = []
    rows = db.execute('SELECT id,category,payload FROM opportunities ORDER BY id LIMIT 1001').fetchall()
    if len(rows) > 1000:
        raise ValueError('Audit catalog bound exceeded')
    for row in rows:
        value = json.loads(row['payload'])
        item = {key: value.get(key) for key in ('id', 'title', 'institution', 'source_url', 'status', 'registration_deadline')}
        lifecycle = value.get('lifecycle')
        item.update(category=row['category'], stage=lifecycle.get('stage') if isinstance(lifecycle, dict) else None)
        opportunities.append(item)
    workspaces = db.execute('''SELECT id,processing_state,updated_at,
        payload::jsonb->>'title' AS title,payload::jsonb->>'institution' AS institution,
        payload::jsonb->>'source_url' AS source_url,payload::jsonb->>'notice_id' AS notice_id
        FROM contest_workspaces ORDER BY id LIMIT 2001''').fetchall()
    if len(workspaces) > 2000:
        raise ValueError('Audit workspace bound exceeded')
    return {'observed_at': datetime.now(timezone.utc).isoformat(), 'read_only': True,
        'coverage_verified': False, 'preferences': preference, 'counts': counts,
        'routes': db.execute('SELECT id,mode FROM ingestion_routes ORDER BY id').fetchall(),
        'sources': sources, 'latest_collections': latest_collections(db, sources), 'opportunities': opportunities,
        'workspaces': workspaces,
        'queue': db.execute('SELECT kind,state,COUNT(*) AS count FROM worker_jobs GROUP BY kind,state ORDER BY kind,state').fetchall(),
        'summary': {'selected_sources': len(sources), 'collection_status': dict(Counter(item['collection_status'] for item in sources)),
                    'endpoint_status': dict(Counter((item['endpoint_verification'] or {}).get('status', 'unchecked') for item in sources))}}


def main():
    """Use the existing PostgreSQL driver with enforced read-only access and query deadlines."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-id', type=int, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row,
            options='-c default_transaction_read_only=on -c statement_timeout=15000 -c idle_in_transaction_session_timeout=30000') as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        result = snapshot(db, args.user_id)
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n'
    if args.output is None:
        print(text, end='')
    else:
        args.output.write_text(text)


if __name__ == '__main__':
    main()
