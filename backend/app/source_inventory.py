"""Persist observed publisher resources and attachment relationships with each source transaction."""
import hashlib
import json
from datetime import datetime, timezone

from collectors.banks import public_url
from collectors.progress import collection_complete
from collectors.admission import candidate_decision


def resource_manifest(result):
    """Describe observed resources without claiming undiscovered publications do not exist."""
    if not isinstance(result, dict) or not isinstance(result.get('observations'), list):
        raise ValueError('Invalid source inventory result')
    entries = {}
    def observe(item, parent, kind):
        url = item.get('url')
        if not public_url(url) or parent and not public_url(parent):
            raise ValueError('Invalid resource provenance URL')
        entry = {'id': hashlib.sha256(url.encode()).hexdigest(), 'url': url,
                 'parent_url': parent, 'kind': kind}
        entry.update({key: item[key] for key in ('sha256', 'archive_key', 'status') if item.get(key) is not None})
        previous = entries.get((parent, url), {})
        entries[(parent, url)] = {**previous, **entry}
    batch = result.get('search_batch', {})
    for page in batch.get('pages', []):
        observe(page, '', 'listing')
    for publication in result['observations']:
        kind = 'listing' if publication.get('record_type') in ('navigation', 'listing') else 'publication'
        observe(publication, '', kind)
        if (result.get('metadata_only') and 'record_type' not in publication
                and publication.get('admission', {}).get('action') != 'exclude'):
            observe({'url': publication.get('document_url', publication['url'])}, publication['url'], 'document')
        for child in publication.get('document_inventory', []):
            observe(child, child.get('discovered_from', publication['url']), child.get('kind', 'document'))
        for child in publication.get('documents', []):
            observe(child, child.get('discovered_from', publication['url']), child.get('kind', 'document'))
            for link in [*child.get('linked_documents', []), *child.get('related_pages', [])]:
                observe(link, child['url'], link.get('kind', 'document'))
    resources = sorted(entries.values(), key=lambda item: (item['parent_url'], item['url']))
    expected = {item['url'] for item in resources if item['parent_url']}
    downloaded = {item['url'] for item in resources if item.get('archive_key')}
    return {'schema': 1, 'source_id': result['source'],
            'window': {key: batch.get(key) for key in ('start_date', 'end_date')},
            'listing_complete': result.get('status') != 'failed' and batch.get('listing_complete') is True and not batch.get('failure'),
            'collection_complete': collection_complete(result) and not expected - downloaded,
            'pending_download_urls': sorted(expected - downloaded), 'resources': resources,
            'meaning': 'Observed publisher resources only; not proof of complete institutional or national coverage.'}


def record_inventory(db, source_id, result, run_id):
    """Commit manifests and resource checkpoints with the run that advances collection progress."""
    if not isinstance(source_id, str) or not isinstance(result, dict) or type(run_id) is not int or run_id < 1:
        raise ValueError('Invalid inventory checkpoint')
    manifest = resource_manifest({**result, 'source': source_id})
    db.execute('INSERT INTO collection_manifests(run_id,source_id,payload) VALUES (?,?,?)',
               (run_id, source_id, json.dumps(manifest, ensure_ascii=False)))
    record_candidates(db, source_id, result['observations'], run_id, result['checked_at'])
    for item in manifest['resources']:
        db.execute('''INSERT INTO collection_resources
            (source_id,url,parent_url,resource_id,kind,first_seen_run,last_seen_run,sha256,archive_key)
            VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id,url,parent_url) DO UPDATE SET
            kind=excluded.kind,last_seen_run=excluded.last_seen_run,
            sha256=COALESCE(excluded.sha256,collection_resources.sha256),
            archive_key=COALESCE(excluded.archive_key,collection_resources.archive_key)''',
            (source_id, item['url'], item['parent_url'], item['id'], item['kind'], run_id, run_id,
             item.get('sha256'), item.get('archive_key')))
    return {'resources_observed': len(manifest['resources']),
            'pending_downloads': len(manifest['pending_download_urls']),
            'listing_complete': manifest['listing_complete'], 'collection_complete': manifest['collection_complete']}


def record_candidates(db, source_id, observations, run_id, checked_at):
    """Retain decisions transactionally and allow newer official metadata to reopen a candidate."""
    from .repository import LocalRepository
    clock = datetime.fromisoformat(checked_at.replace('Z', '+00:00'))
    clock = clock.replace(tzinfo=timezone.utc) if clock.tzinfo is None else clock
    instant = int(clock.timestamp())
    stored_clock = LocalRepository._json_field(db, 'contest_candidates.payload', 'source_checked_at')
    for observation in observations:
        if 'record_type' in observation:
            continue
        decision = observation.get('admission')
        if decision is None:
            decision = candidate_decision(source_id, observation)
        payload = {key: observation[key] for key in
                   ('title', 'url', 'institution', 'published_at', 'contest_metadata') if key in observation}
        payload.update(admission=decision, source_checked_at=instant)
        db.execute(f"""INSERT INTO contest_candidates
            (source_id,url,payload,action,reason,first_seen_run,last_seen_run) VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(source_id,url) DO UPDATE SET payload=excluded.payload,action=excluded.action,
            reason=excluded.reason,last_seen_run=excluded.last_seen_run
            WHERE {stored_clock} IS NULL OR CAST({stored_clock} AS BIGINT)<=?""",
            (source_id, observation['url'], json.dumps(payload, ensure_ascii=False),
             decision['action'], decision['reason'], run_id, run_id, instant))
