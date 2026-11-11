"""Track bounded, resumable evidence for typed listing pagination."""
import hashlib
import json


def advance_evidence(source, cursor, metadata, digest, requested, observations):
    """Return observed page evidence and a reason when the frontier is unsafe."""
    if (not isinstance(source, dict) or not isinstance(cursor, dict) or not isinstance(metadata, dict)
            or type(metadata.get('count')) is not int or metadata['count'] < 0
            or not isinstance(digest, str) or len(digest) != 64 or not isinstance(requested, str)
            or not isinstance(observations, list) or any(not isinstance(item, dict) for item in observations)):
        raise ValueError('Invalid listing pagination input')
    from .date_partitions import partition_key
    partition=partition_key(source,cursor)
    prior = cursor.get('pagination_evidence')
    start = source['config'].get('pagination', {}).get('start', 1)
    if prior is None:
        prior = {'rows': 0 if cursor['page'] == start else None, 'digests': [], 'urls': [],
                 'total': None, 'bounds': None, 'partition': partition}
    if not isinstance(prior, dict) or set(prior) != {'rows', 'digests', 'urls', 'total', 'bounds', 'partition'}:
        raise ValueError('Invalid pagination evidence')
    if prior['partition'] != partition:
        prior = {**prior, 'rows': 0, 'digests': [], 'urls': [], 'total': None,
                 'partition': partition}
    rows, digests, urls = prior['rows'], prior['digests'], prior['urls']
    if (rows is not None and (type(rows) is not int or rows < 0)
            or prior['total'] is not None and (type(prior['total']) is not int or prior['total'] < 0)
            or prior['bounds'] is not None and (not isinstance(prior['bounds'], dict)
                or set(prior['bounds']) != {'from_date', 'to_date'}
                or any(not isinstance(value, str) for value in prior['bounds'].values()))
            or not isinstance(digests, list) or not isinstance(urls, list)
            or len(digests) > 1000 or len(urls) > 1000
            or any(not isinstance(item, str) or len(item) != 64 for item in digests + urls)):
        raise ValueError('Invalid pagination evidence')
    url_hash = hashlib.sha256(requested.encode()).hexdigest()
    if source['config'].get('date_partition')=='month' and 'request_fingerprint' in metadata:
        import re
        if not isinstance(metadata['request_fingerprint'],str) or re.fullmatch('[0-9a-f]{64}',metadata['request_fingerprint']) is None:
            raise ValueError('Invalid monthly request identity')
        url_hash=metadata['request_fingerprint']
    reason = None
    if digest in digests or url_hash in urls:
        reason = 'publisher_pagination_cycle'
    elif len(digests) == 1000 or len(urls) == 1000:
        reason = 'pagination_evidence_budget_exhausted'
    total = metadata.get('total')
    if prior['total'] is not None and total != prior['total']:
        reason = 'publisher_total_changed'
    # At the publisher's cap, a matching total can still hide truncated results.
    cap = source['config'].get('pagination', {}).get('result_cap')
    if cap is not None and rows is not None and rows + metadata['count'] >= cap:
        reason = reason or 'publisher_result_cap_reached'
    metadata['preceding_rows'] = rows
    dates = [item['published_at'] for item in observations if item.get('published_at') is not None]
    if source['config'].get('date_partition')=='month':
        from .date_partitions import publication_day
        dates=[publication_day(value).isoformat() for value in dates]
    bounds = prior['bounds']
    if bounds:
        dates.extend((bounds['from_date'], bounds['to_date']))
    bounds = {'from_date': min(dates), 'to_date': max(dates)} if dates else None
    request = json.dumps(source['config'].get('request', {}))
    if any('{' + name in request for name in ('from_date', 'to_date', 'start_date', 'end_date')):
        if source['config'].get('date_partition')=='month':
            from .date_partitions import month_request_context
            request_window=month_request_context(cursor)
        else:
            request_window={'from_date':cursor['start_date'],'to_date':cursor['end_date']}
        if any(not request_window['from_date'] <= value <= request_window['to_date'] for value in dates):
            reason = 'publisher_date_filter_mismatch'
    return {'rows': None if rows is None else rows + metadata['count'], 'digests': [*digests, digest],
            'urls': [*urls, url_hash], 'total': total if total is not None else prior['total'],
            'bounds': bounds, 'partition': partition}, reason
