"""Query configurable structured discovery providers; their answers remain untrusted candidates."""
import hashlib
import json
import re
from string import Template
from urllib.parse import urlencode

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


def provider_websites(target, provider, timeout):
    """Query a structured provider using validated geographic identifiers and archive its response."""
    if not isinstance(target, dict) or not isinstance(provider, dict) or type(timeout) is not int:
        raise ValueError('Invalid discovery provider request')
    if target['kind'] not in provider['locality_patterns'] or target['branch'] not in provider['institution_patterns']:
        return [], None
    city, state = target['municipality_id'], target['state']
    if (city is not None and not re.fullmatch(r'\d{7}', city)) or not re.fullmatch(r'[A-Z]{2}', state):
        raise ValueError('Invalid provider geography')
    locality = Template(provider['locality_patterns'][target['kind']]).substitute(municipality_id=city, state=state)
    query = Template(provider['query']).substitute(locality_pattern=locality,
        institution_pattern=provider['institution_patterns'][target['branch']])
    url = provider['url'] + '?' + urlencode({'query': query, 'format': 'json'})
    body = fetch(url, headers={'Accept': 'application/sparql-results+json',
        'User-Agent': 'DentroSourceDiscovery/1.0 (official publication source discovery)'}, timeout=timeout)
    archive = archive_response('discovery_provider', body, hashlib.sha256(body).hexdigest())
    rows = field_at(json.loads(body), provider['results_path'], required=True)
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError('Invalid discovery provider results')
    websites = []
    for row in rows:
        website = public_https(field_at(row, provider['website_path']))
        if website:
            websites.append({'url': website, 'provenance_url': url,
                             'entity': field_at(row, provider['entity_path'])})
    return websites, {'url': url, 'archive_key': archive, 'results': len(websites)}
