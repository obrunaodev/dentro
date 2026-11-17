"""Separate event authority from a publisher's permission to serve a URL."""
import re
from urllib.parse import parse_qsl, urlsplit
from rebuild.blind.handoff_html import normalized


def _document_evidence(row, url, target):
    context = normalized(row['caption'] + ' ' + url)
    return (target['kind'] in ('attachment', 'restricted') or bool(row.get('provider_id'))
            or row.get('date_origin') == 'component_publication_time'
            or bool(re.search(r'\.pdf(?:[?#]|$)|download|arquivo|anexo|documento|visualizar|detalhe|clique|acesse', context)))


def _query_values(url):
    values = {}
    for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True):
        values.setdefault(key, []).append(value)
    return {key: sorted(items) for key, items in values.items()}


def _event_authority(row, task, url, target, matched):
    if not task['event']:
        return
    selected = task['event_urls']
    child = urlsplit(url)
    same_endpoint = [anchor for anchor in selected
                     if urlsplit(anchor).netloc == child.netloc and urlsplit(anchor).path == child.path]
    if same_endpoint:
        child_query = _query_values(url)
        for anchor in same_endpoint:
            bound = _query_values(anchor)
            # Query names are learned from the selected event, never a site recipe.
            # A different endpoint may legitimately reuse "id" for a document.
            if all(child_query.get(key) == values for key, values in bound.items()):
                if bound or not child_query or row['next'] or matched or _document_evidence(row, url, target):
                    return
        raise ValueError('Competing or unproven event query identity; not requested')
    for anchor in selected:
        parent = urlsplit(anchor)
        if (parent.netloc == child.netloc and parent.path != '/'
                and child.path.startswith(parent.path.rstrip('/') + '/')
                and all(_query_values(url).get(key) == values for key, values in _query_values(anchor).items())):
            return
    if row['next'] or matched or _document_evidence(row, url, target):
        return
    raise ValueError('Event authority unproven for destination; not requested')


def _redirect_event_urls(task, receipt):
    selected = task['event_urls']
    for hop in receipt['hops'][1:]:
        child = urlsplit(hop['url'])
        same_endpoint = [anchor for anchor in selected
                         if urlsplit(anchor).netloc == child.netloc and urlsplit(anchor).path == child.path]
        if same_endpoint and not any(all(_query_values(hop['url']).get(key) == values
                                         for key, values in _query_values(anchor).items()) for anchor in same_endpoint):
            raise ValueError('Redirect changes selected event query identity: ' + hop['url'])
    if task['url'] not in selected:
        return selected
    bound = _query_values(task['url'])
    for hop in receipt['hops'][1:]:
        query = _query_values(hop['url'])
        if (not bound and query) or any(query.get(key) != values for key, values in bound.items()):
            raise ValueError('Redirect event authority unproven: ' + hop['url'])
    # Only a source-authorized redirect preserving the selected query can alias
    # an event entry; scope approval alone establishes transport permission.
    return tuple(dict.fromkeys((*selected, *(hop['url'] for hop in receipt['hops']))))
