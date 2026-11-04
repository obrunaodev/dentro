"""Validate user-owned source definitions and construct configured collection jobs."""

import copy
import hashlib
import json
import re
from urllib.parse import urlsplit

from .banks import public_url
from .transport import transport_url

_TARGETS = {}
ADAPTERS = ('html', 'json', 'spreadsheet', 'form')
JURISDICTIONS = ('federal', 'state', 'municipal')
BRANCHES = ('executive', 'legislative', 'judiciary', 'independent')
ROLES = ('gazette', 'institution', 'authorization', 'organizer')


def applicable_branch(jurisdiction, branch):
    """Apply municipal executive/legislative scope without treating autonomous bodies as a fourth power."""
    if jurisdiction not in JURISDICTIONS or branch not in BRANCHES:
        raise ValueError('Invalid government scope')
    return jurisdiction != 'municipal' or branch in ('executive', 'legislative')


def validate_source(value):
    """Validate public source configuration and derive an identity from its canonical content."""
    if not isinstance(value, dict):
        raise ValueError('Source must be an object')
    for key, choices in (('adapter', ADAPTERS), ('jurisdiction', JURISDICTIONS), ('branch', BRANCHES), ('role', ROLES)):
        if value.get(key) not in choices:
            raise ValueError('Invalid source ' + key)
    if not isinstance(value.get('label'), str) or not 1 <= len(value['label'].strip()) <= 160:
        raise ValueError('Source label is required')
    url = transport_url(value.get('url'))
    from .text_links import public_content_url
    if not public_url(url) or public_content_url(url) is None:
        raise ValueError('Source requires public HTTPS')
    hosts = value.get('allowed_hosts', [urlsplit(url).hostname])
    if (not isinstance(hosts, list) or not 1 <= len(hosts) <= 30
            or any(not isinstance(host, str) or not public_url('https://' + host + '/') for host in hosts)
            or urlsplit(url).hostname not in hosts):
        raise ValueError('Invalid source allowed hosts')
    prefix = value.get('path_prefix', '/')
    if not isinstance(prefix, str) or not prefix.startswith('/') or len(prefix) > 1000:
        raise ValueError('Invalid source path prefix')
    geography = value.get('geography')
    if not isinstance(geography, dict) or geography.get('jurisdiction') != value['jurisdiction']:
        raise ValueError('Source geography must match jurisdiction')
    state, city = geography.get('state'), geography.get('municipality_id')
    if state is not None and (not isinstance(state, str) or not re.fullmatch('[A-Z]{2}', state)):
        raise ValueError('Invalid source state')
    if city is not None and (not isinstance(city, str) or not re.fullmatch(r'\d{7}', city)):
        raise ValueError('Invalid source municipality')
    if value['jurisdiction'] != 'federal' and state is None:
        raise ValueError('Regional source requires a state')
    if value['jurisdiction'] == 'municipal' and city is None:
        raise ValueError('Municipal source requires municipality identity')
    if 'state_name' in geography and (not isinstance(geography['state_name'], str)
            or not 1 <= len(geography['state_name'].strip()) <= 160):
        raise ValueError('Invalid source state name')
    geography = {**geography, 'state':state, 'municipality_id':city}
    config = value.get('config', {})
    if not isinstance(config, dict) or len(json.dumps(config, ensure_ascii=False)) > 32768:
        raise ValueError('Invalid source adapter configuration')
    from .protocols import validate_config
    validate_config(value['adapter'], config)
    enabled = value.get('enabled', True)
    if type(enabled) is not bool:
        raise ValueError('Invalid source enabled flag')
    result = {key: value[key] for key in ('adapter', 'jurisdiction', 'branch', 'role')}
    result.update(label=value['label'].strip(), url=url, allowed_hosts=sorted(set(hosts)),
                  path_prefix=prefix, geography=copy.deepcopy(geography), config=copy.deepcopy(config), enabled=enabled)
    identity = {key: val for key, val in result.items() if key not in ('label', 'enabled')}
    result['id'] = 'source_' + hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    if 'registry_id' in value:
        if not isinstance(value['registry_id'], str) or not 1 <= len(value['registry_id']) <= 100:
            raise ValueError('Invalid registry source identity')
        result['registry_id'] = value['registry_id']
    return result


def _research_source(item):
    canonical = validate_source(item)
    if 'research_context' not in item:
        return canonical
    context = item['research_context']
    if not isinstance(context, dict) or set(context) - {'states', 'search_terms', 'role_terms'}:
        raise ValueError('Invalid research context')
    result = {'states': [], 'search_terms': [], 'role_terms': []}
    for key in ('search_terms', 'role_terms'):
        terms = context.get(key, [])
        if not isinstance(terms, list) or any(not isinstance(term, str) or not term.strip() or len(term) > 160 for term in terms):
            raise ValueError('Invalid research terms')
        result[key] = sorted(set(terms))
    states = context.get('states', [])
    if not isinstance(states, list):
        raise ValueError('Invalid research states')
    for state in states:
        if not isinstance(state, dict) or not isinstance(state.get('code'), str) or not isinstance(state.get('cities'), list):
            raise ValueError('Invalid research state')
        copied = copy.deepcopy(state)
        copied['cities'] = sorted(copied['cities'], key=lambda city: city['id'])
        result['states'].append(copied)
    result['states'].sort(key=lambda state: state['code'])
    canonical['research_context'] = result
    content = json.dumps({'source': canonical['id'], 'research': result}, sort_keys=True, ensure_ascii=False)
    canonical['id'] = 'source_' + hashlib.sha256(content.encode()).hexdigest()[:24]
    return canonical


def register_targets(items):
    """Register validated definitions with separate job identities for distinct research queries."""
    if not isinstance(items, list):
        raise ValueError('Source targets must be a list')
    for item in items:
        canonical = _research_source(item)
        _TARGETS[canonical['id']] = canonical


def target(source_id):
    """Return an independent copy of a previously configured collection source."""
    return copy.deepcopy(_TARGETS.get(source_id))


def _selected(source, preference):
    if not applicable_branch(source['jurisdiction'], source['branch']):
        return False
    if source['jurisdiction'] not in preference.get('scopes', []):
        return False
    if source['branch'] not in preference.get('branches', []):
        return False
    if source['jurisdiction'] == 'federal':
        return True
    for state in preference.get('states', []):
        if state['code'] == source['geography']['state']:
            return source['jurisdiction'] == 'state' or any(city['id'] == source['geography']['municipality_id'] for city in state['cities'])
    return False


def collection_targets(preferences):
    """Build only enabled jobs explicitly supplied by users and matching their research scope."""
    if not isinstance(preferences, list):
        raise ValueError('Preferences must be a list')
    found = {}
    for preference in preferences:
        if not isinstance(preference, dict):
            raise ValueError('Invalid research preferences')
        for definition in preference.get('sources', []):
            source = validate_source(definition)
            if not source['enabled'] or not _selected(source, preference):
                continue
            context = {key: preference.get(key, []) for key in ('states', 'search_terms', 'role_terms')}
            queries = ([[term] for term in context['search_terms']]
                       if source['config'].get('search_mode') == 'each' else [context['search_terms']])
            for terms in queries:
                item = _research_source({**source, 'research_context': {**context, 'search_terms': terms}})
                found[item['id']] = item
    result = sorted(found.values(), key=lambda item: item['id'])
    register_targets(result)
    return result


def collect_target(item, **options):
    """Collect one configured source without publisher or geographic dispatch."""
    register_targets([item])
    from .sources import collect
    return collect(_research_source(item)['id'], **options)


def register_history_target(definition, research_context):
    """Isolate historical traversal to one candidate's explicit publisher and research scope."""
    item = _research_source({**validate_source(definition), 'research_context':research_context})
    item['id'] = 'history_' + item['id'].removeprefix('source_')
    item['role'] = 'history'
    _TARGETS[item['id']] = item
    return item['id']
