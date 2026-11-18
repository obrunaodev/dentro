"""Explicit source scopes constrain every discovered edge and redirect."""
import re
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from rebuild.institutions.source import source_url


def canonical_url(value, base=None):
    """Normalize fragments and default ports while rejecting ambiguous paths."""
    if not isinstance(value, str) or (base is not None and not isinstance(base, str)):
        raise ValueError('URL strings required')
    value = urljoin(base, value) if base else value
    parsed = urlsplit(value)
    if parsed.scheme == 'http':
        parsed = parsed._replace(scheme='https')
    parsed = parsed._replace(fragment='')
    source_url(urlunsplit(parsed))
    path = unquote(parsed.path)
    if '\\' in path or path != unquote(path) or set(path.split('/')) & {'.', '..'}:
        raise ValueError('Ambiguous source path')
    # Encode Unicode once for the HTTP request line without reinterpreting an
    # existing percent-encoded slash or changing the query parameter structure.
    path = re.sub(r'[^\x00-\x7f]+', lambda m: quote(m[0], safe=''), parsed.path or '/')
    query = re.sub(r'[^\x00-\x7f]+', lambda m: quote(m[0], safe=''), parsed.query)
    return urlunsplit(('https', parsed.hostname.lower(), path, query, ''))


def validate_policy(policy):
    """Validate a finite source-level policy with no event URL templates."""
    if not isinstance(policy, dict) or set(policy) != {'version', 'scopes', 'edges'} or policy['version'] != 1:
        raise ValueError('Source handoff policy v1 required')
    scopes = policy['scopes']
    if not isinstance(scopes, list) or not 1 <= len(scopes) <= 30:
        raise ValueError('Bounded source scopes required')
    keys, locations = set(), set()
    for scope in scopes:
        if (not isinstance(scope, dict) or set(scope) != {'id', 'url', 'kind'}
                or not isinstance(scope['id'], str) or not re.fullmatch('[a-z][a-z0-9-]{0,50}', scope['id'])
                or scope['id'] in keys or scope['kind'] not in ('notice', 'institution', 'organizer', 'attachment', 'restricted')):
            raise ValueError('Unique typed source scope required')
        if canonical_url(scope['url']) != scope['url'] or urlsplit(scope['url']).query:
            raise ValueError('Canonical origin/path scope required')
        location = scope['url'].rstrip('/')
        if location in locations:
            raise ValueError('Ambiguous equal source scopes')
        keys.add(scope['id'])
        locations.add(location)
    if (not isinstance(policy['edges'], list) or len(policy['edges']) > 60
            or any(not isinstance(edge, list) or len(edge) != 2 or any(key not in keys for key in edge)
                   for edge in policy['edges'])):
        raise ValueError('Explicit scoped authority edges required')


def scope_for(policy, url):
    """Select the most specific exact-host path scope, including file endpoints."""
    validate_policy(policy)
    parsed = urlsplit(canonical_url(url))
    matches = []
    for scope in policy['scopes']:
        allowed = urlsplit(scope['url'])
        if parsed.hostname == allowed.hostname and (parsed.path == allowed.path or parsed.path.startswith(allowed.path.rstrip('/') + '/')):
            matches.append(scope)
    if not matches:
        raise ValueError('Destination outside approved source scopes')
    return max(matches, key=lambda item: len(item['url']))


def edge_allowed(policy, parent, child):
    """Require both source scope and explicit authority for cross-scope edges."""
    origin, target = scope_for(policy, parent), scope_for(policy, child)
    if origin['id'] != target['id'] and [origin['id'], target['id']] not in policy['edges']:
        raise ValueError('Source relationship not approved')
    return target
