"""Query configurable structured discovery providers; their answers remain untrusted candidates."""
import hashlib
import json
import re
import time
from string import Template
from urllib.parse import urlencode
from urllib.error import HTTPError

from collectors.banks import public_url
from collectors.protocols import field_at
from collectors.sources import archive_response, fetch
from collectors.text_links import public_content_url


def public_https(value):
    """Upgrade an observed HTTP URL only through a subsequent verified HTTPS request."""
    if not isinstance(value, str):
        return None
    value = 'https://' + value[7:] if value.startswith('http://') else value
    return value if public_url(value) and public_content_url(value) is not None else None


def provider_websites(target, provider, timeout, repo=None):
    """Query a structured provider using validated geographic identifiers and archive its response."""
    if not isinstance(target, dict) or not isinstance(provider, dict) or type(timeout) is not int:
        raise ValueError('Invalid discovery provider request')
    if target['kind'] not in provider['locality_patterns'] or target['branch'] not in provider['institution_patterns']:
        return [], None
    city, state = target['municipality_id'], target['state']
    if (city is not None and not re.fullmatch(r'\d{7}', city)) or not re.fullmatch(r'[A-Z]{2}', state):
        raise ValueError('Invalid provider geography')
    batch = repo is not None and target['kind'] == 'municipal' and 'batch_query' in provider
    pattern = provider['batch_locality_pattern'] if batch else provider['locality_patterns'][target['kind']]
    locality = Template(pattern).substitute(municipality_id=city, state=state, state_ibge_prefix=city[:2] if city else '')
    query = Template(provider['batch_query'] if batch else provider['query']).substitute(locality_pattern=locality,
        institution_pattern=provider['institution_patterns'][target['branch']])
    url = provider['url'] + '?' + urlencode({'query': query, 'format': 'json'})
    body = _provider_body(url, provider, timeout, repo)
    archive = archive_response('discovery_provider', body, hashlib.sha256(body).hexdigest())
    rows = field_at(json.loads(body), provider['results_path'], required=True)
    if not isinstance(rows, list) or len(rows) > (5000 if batch else 100):
        raise ValueError('Invalid discovery provider results')
    websites = []
    for row in rows:
        if batch and field_at(row, provider['municipality_path']) != city:
            continue
        website = public_https(field_at(row, provider['website_path']))
        if website:
            websites.append({'url': website, 'provenance_url': url,
                             'entity': field_at(row, provider['entity_path'])})
    limit = re.search(r'\bLIMIT\s+(\d+)\s*$', query, re.I)
    return websites, {'url': url, 'archive_key': archive, 'results': len(websites),
                      'results_may_be_truncated': limit is not None and len(rows) >= int(limit[1])}


def _provider_body(url, provider, timeout, repo):
    key, now = hashlib.sha256(url.encode()).hexdigest(), int(time.time())
    if repo is not None:
        with repo.connection() as db:
            cached = db.execute('SELECT body FROM discovery_provider_cache WHERE query_key=? AND fetched_at>?', (key, now - 86400)).fetchone()
        if cached:
            return cached['body'].encode()
        from .discovery_rate import reserve_provider, record_provider_response
        host = reserve_provider(repo, provider)
    try:
        body = fetch(url, headers={'Accept': 'application/sparql-results+json',
            'User-Agent': 'DentroSourceDiscovery/1.0 (official publication source discovery)'}, timeout=timeout)
        payload = json.loads(body)
        if not isinstance(field_at(payload, provider['results_path'], required=True), list):
            raise ValueError('Invalid discovery provider results')
    except HTTPError as error:
        if repo is not None:
            retry = record_provider_response(repo, host, error.code, error.headers.get('Retry-After'), str(error.reason))
            error.retry_at = retry
        raise
    if repo is not None:
        record_provider_response(repo, host, 200)
        with repo.connection() as db:
            db.execute('''INSERT INTO discovery_provider_cache(query_key,body,fetched_at) VALUES (?,?,?)
                ON CONFLICT(query_key) DO UPDATE SET body=excluded.body,fetched_at=excluded.fetched_at''',
                (key, body.decode('utf-8'), now))
    return body
