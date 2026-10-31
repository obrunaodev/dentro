"""Finish previously discovered work after its parent leaves a current source listing."""

from datetime import datetime, timezone


def _work(item, offsets, cursors):
    from .documents import MAX_PDFS
    parent = item['url']
    cursor = cursors.get(parent)
    inventory = item.get('document_inventory', [])
    if cursor is not None:
        inventory = cursor['inventory']
        urls = list(cursor['pending'])
    else:
        urls = []
    if offsets.get(parent, 0) and inventory:
        start = offsets[parent] % len(inventory)
        urls.extend(entry['url'] for entry in inventory[start:start + MAX_PDFS])
    if not urls:
        urls.extend(item.get('pending_retry_urls', []))
    return list(dict.fromkeys(urls)) or [item.get('document_url', parent)]


def _continuation(item, offsets, cursors):
    parent = item['url']
    cursor = cursors.get(parent)
    if cursor is not None:
        return cursor
    inventory = item.get('document_inventory', [])
    if offsets.get(parent, 0) and inventory:
        return {'pending': [], 'visited': [parent], 'inventory': inventory, 'banks': []}
    retry_urls = item.get('pending_retry_urls', [])
    if retry_urls:
        return {'pending': retry_urls, 'visited': [], 'inventory': [], 'banks': []}
    return None


def _enrich(source, item, retries, offsets, cursors):
    from .documents import enrich_observation
    from .sources import archive_response, fetch
    cursor = _continuation(item, offsets, cursors)
    enriched = enrich_observation(source, item, document_retry_after=retries,
                                  linked_document_offset=offsets.get(item['url'], 0), discovery_cursor=cursor)
    metadata = {entry['url']: entry for entry in item.get('document_inventory', [])}
    for document in enriched.get('documents', []):
        if document['url'] in metadata:
            entry = metadata[document['url']]
            document.update({key: entry[key] for key in ('kind', 'label', 'discovered_from')})
    successful = {document['url'] for document in enriched.get('documents', [])
                  if document['status'] != 'extraction_failed'}
    remaining_retries = set(item.get('pending_retry_urls', [])) - successful
    complete = not (enriched.get('discovery_cursor') or enriched.get('linked_document_batch', {}).get('next_offset', 0)
                    or enriched.get('document_errors') or enriched.get('document_deferred') or remaining_retries)
    enriched.pop('pending_retry_urls', None)
    return {**enriched, 'retained_pending': True}, complete


def drain_pending(source, result, pending, retries, offsets, cursors, document_limit, document_offset):
    """Process at most one absent parent while preserving current-listing progress and backoffs."""
    from .documents import permitted_url
    if pending is None:
        return
    if not isinstance(pending, list) or any(not isinstance(item, dict) or not permitted_url(source, item.get('url')) for item in pending):
        raise ValueError('Invalid retained pending observations')
    retries = {} if retries is None else retries
    offsets = {} if offsets is None else offsets
    cursors = {} if cursors is None else cursors
    present = {item['url'] for item in result['observations']}
    missing = {item['url']: item for item in pending if item['url'] not in present}
    if not missing:
        return
    deferred, runnable, times = [], [], []
    now = datetime.now(timezone.utc)
    for parent, item in missing.items():
        work = _work(item, offsets, cursors)
        future = [datetime.fromisoformat(retries[url]) for url in work if url in retries]
        if len(future) == len(work) and all(timestamp > now for timestamp in future):
            deferred.append(parent)
            times.extend(future)
        else:
            runnable.append(item)
    normal_complete = result.get('sweep_complete') is True
    batch = {'processed': 0, 'total_candidates': len(missing), 'remaining': len(missing),
             'all_deferred': not runnable, 'deferred_parent_urls': deferred,
             'parent_urls': list(missing), 'next_retry_at': min(times).isoformat() if times else None,
             'normal_sweep_complete': normal_complete}
    if runnable and document_limit:
        item = dict(runnable[0])
        # Stored snippets identify a queue; only newly retrieved documents establish fresh facts.
        item['excerpt'] = ''
        enriched, complete = _enrich(source, item, retries, offsets, cursors)
        result['observations'].append(enriched)
        batch.update(processed=1, remaining=len(missing) - int(complete))
        if result['status'] == 'failed' and enriched.get('documents'):
            result['listing_status'] = 'failed'
            result['status'] = 'partial'
            result['sweep_complete'] = False
            result.setdefault('document_batch', {'offset': document_offset, 'processed': 0,
                                                'total_candidates': 0, 'next_offset': document_offset, 'deferred': 0})
    result['retained_pending_batch'] = batch
    if batch['remaining']:
        result['sweep_complete'] = False
