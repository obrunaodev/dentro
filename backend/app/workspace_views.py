"""Serve scoped preliminary concursos separately from the verified active catalog."""
import json
from datetime import datetime

from collectors.banks import normalized
from .catalog_projection import catalog_items
from .regions import region_match
from .workspace_processing import processing_status


def workspace_documents(repo, identity, include_preview=False):
    """Read a concurso's file inventory without reconstructing full extraction histories."""
    if not isinstance(identity, str) or not identity or type(include_preview) is not bool:
        raise ValueError('Invalid workspace document request')
    with repo.connection() as db:
        rows = db.execute('''SELECT d.*,t.status AS triage_status,t.payload AS triage_payload,
            e.status AS extraction_status,e.readable_pages,e.total_pages FROM workspace_documents d
            LEFT JOIN workspace_triage t ON t.archive_key=d.archive_key
            LEFT JOIN extraction_documents e ON e.archive_key=d.archive_key
            WHERE d.workspace_id=? ORDER BY d.priority DESC,d.url''', (identity,)).fetchall()
    result = []
    from .ingestion_workspace_status import document_progress
    from .linked_resources import normalized_resource_url
    progress = document_progress(repo, identity, preview=include_preview)
    fetches = workspace_fetches(repo, [row['url'] for row in rows]) if include_preview else {}
    for row in rows:
        item = dict(row)
        metadata = json.loads(item.pop('metadata'))
        triage = item.pop('triage_payload')
        if include_preview and triage:
            evidence = json.loads(triage)
            item['first_page'] = {'page': 1, 'text': evidence['text'][:1200], 'engine': evidence['engine'],
                                  'notice_identifiers': evidence.get('notice_identifiers', [])}
        item.update(metadata)
        if metadata.get('ingestion_version') == 2:
            item.pop('first_page', None)
            dates = {unit['published_at'] for unit in metadata['units'].values() if unit['published_at'] is not None}
            item['published_at'] = next(iter(dates)) if len(dates) == 1 else None
            item.update(progress.get(normalized_resource_url(item['url']), {'triage_status': None, 'extraction_status': 'pending'}))
        if item['url'] in fetches:
            item['fetch'] = fetches[item['url']]
        item['analysis_on_demand'] = item['kind'] in ('exam', 'answer_key', 'historical_exam')
        result.append(item)
    return result


def workspace_fetches(repo, urls):
    """Expose bounded download recovery receipts alongside the authenticated file inventory."""
    from .linked_resources import normalized_resource_url
    if not isinstance(urls, list) or any(not isinstance(url, str) for url in urls):
        raise ValueError('Invalid workspace fetch URLs')
    if not urls:
        return {}
    normalized = {url: normalized_resource_url(url) for url in urls}
    with repo.connection() as db:
        rows = db.execute('''SELECT r.url,j.state,j.payload FROM linked_resources r JOIN worker_jobs j
            ON j.job_key='documenturl:' || r.resource_key WHERE r.url IN (''' + ','.join('?' for _ in normalized) + ')',
            tuple(normalized.values())).fetchall()
    by_url = {}
    for row in rows:
        report = json.loads(row['payload']).get('fetch_recovery', {})
        if not report and row['state'] != 'dead':
            continue
        by_url[row['url']] = {'state': row['state'], 'outcome': report.get('outcome', 'retries_exhausted'),
                             'category': report.get('category')}
        if report.get('outcome') == 'recovered':
            by_url[row['url']]['resolved_url'] = report['resolved_url']
    return {url: by_url[value] for url, value in normalized.items() if value in by_url}


def workspace_matches(item, preferences):
    """Allow uncertain federal workplaces only in this explicitly preliminary discovery view."""
    if not isinstance(item, dict) or not isinstance(preferences, dict):
        raise ValueError('Invalid discovery scope')
    if not preferences['configured']:
        return False
    geo = item['details']['geography']
    branch = item['details']['branch']
    if branch not in preferences['branches']:
        return False
    if geo.get('jurisdiction') == 'federal' and not geo.get('state'):
        return 'federal' in preferences['scopes']
    return region_match(item, preferences)['matches']


def known_concurso(item, documents, catalog):
    """Use evidenced v2 identities while retaining legacy catalog matching for older workspaces."""
    if item.get('ingestion_version') == 2:
        for contest in catalog:
            details = contest.get('details') or {}
            if contest['id'] == item['id']:
                return contest
            organization = contest.get('institution_id') or details.get('institution_id')
            if (item.get('institution_id') and item.get('notice_id') and organization == item['institution_id']
                    and details.get('notice_id') == item['notice_id']):
                return contest
        return None
    urls = {item['source_url'], *(doc['url'] for doc in documents)}
    for contest in catalog:
        details = contest.get('details') or {}
        if contest['source_url'] in urls or details.get('notice_url') in urls:
            if item.get('notice_id') and details.get('notice_id') and item['notice_id'] != details['notice_id']:
                continue
            return contest
        if (item.get('notice_id') and details.get('notice_id') == item['notice_id']
                and normalized(contest['institution']) == normalized(item['institution'])):
            return contest
    return None


def preliminary_workspaces(repo, preferences, after='', limit=30, identity=None, retained=False):
    """Return authenticated account-scoped discoveries; known catalog records remain in their existing views."""
    if not isinstance(preferences, dict) or not isinstance(after, str) or type(limit) is not int or not 1 <= limit <= 100 or type(retained) is not bool:
        raise ValueError('Invalid discovery page')
    if not preferences['configured'] and not (identity is not None and retained):
        return {'items': [], 'next_cursor': None, 'ai_enabled': False}
    catalog = catalog_items(repo)
    selected, cursor = [], after
    # Bounded pages avoid an HTTP scan through the source ledger. The cursor advances even over nonmatching records.
    with repo.connection() as db:
        rows = db.execute("SELECT id,payload FROM contest_workspaces WHERE canonical_id IS NULL AND processing_state<>'excluded' AND " +
            ('id=?' if identity is not None else 'id>?') + ' ORDER BY id LIMIT 250', (identity if identity is not None else after,)).fetchall()
    for row in rows:
        cursor = row['id']
        item = json.loads(row['payload'])
        # Only authenticated callers that proved this exact saved record may retain access after scope changes.
        if not workspace_matches(item, preferences) and not (identity is not None and retained):
            continue
        if identity is None and item.get('ingestion_version') == 2 and item.get('catalog_decision', {}).get('inclusion') == 'excluded':
            continue
        documents = workspace_documents(repo, row['id'], include_preview=identity is not None)
        known = known_concurso(item, documents, catalog)
        if known is not None and identity is None:
            from .catalog_eligibility import catalog_eligibility
            decision = catalog_eligibility(known)
            if decision['eligible'] or decision['stage'] in ('registration_closed', 'finalized') or decision['cancelled']:
                continue
        item.update(processing_status=processing_status(documents),
                    documents=documents if identity is not None else [],
                    document_counts={'inventoried': len(documents), 'downloaded': sum(bool(doc['archive_key']) for doc in documents),
                        'inspected': sum(doc['triage_status'] is not None for doc in documents),
                        'processed': sum(doc['extraction_status'] == 'extracted' for doc in documents)},
                    profile_analysis_allowed=False)
        if identity is not None and item.get('ingestion_version') == 2:
            from .ingestion_container import unresolved_container_links
            item['unresolved_documents'] = unresolved_container_links(repo, item['id'])
            from .ingestion_issuer_followup import workspace_issuer_followups
            item['issuer_followups'] = workspace_issuer_followups(repo, item['id'])
        selected.append(item)
        if len(selected) == limit:
            break
    return {'items': selected, 'next_cursor': cursor if len(selected) == limit or len(rows) == 250 else None}


def workspace_timeline(repo, identity):
    """Order official publication events by their declared publication date, retaining unknown dates explicitly."""
    if not isinstance(identity, str) or not identity:
        raise ValueError('Invalid workspace timeline')
    with repo.connection() as db:
        rows = db.execute('SELECT url,published_at FROM workspace_publications WHERE workspace_id=?', (identity,)).fetchall()
    entries = {row['url']: dict(row) for row in rows}
    for doc in workspace_documents(repo, identity):
        entries.setdefault(doc['url'], {'url': doc['url'], 'published_at': doc.get('published_at')})
    for item in entries.values():
        value = item['published_at']
        item['sort_date'] = None
        if isinstance(value, str):
            for pattern in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
                try:
                    item['sort_date'] = datetime.strptime(value[:10], pattern).date().isoformat()
                    break
                except ValueError:
                    continue
    return sorted(entries.values(), key=lambda item: (item['sort_date'] is None, item['sort_date'] or '', item['url']))
