"""Rehydrate private collection permissions for subscribed historical research."""
from .catalog_projection import catalog_items
import copy
import hashlib
import json
from urllib.parse import urlsplit

from collectors.banks import public_url
from collectors.registry import collection_targets, validate_source
from .catalog_search import personalized_catalog


def _subscriber_ids(repo, identity):
    with repo.connection() as db:
        rows = db.execute('''SELECT saved.user_id,saved.opportunity_id FROM saved
            JOIN user_region_preferences ON user_region_preferences.user_id=saved.user_id
            ORDER BY saved.user_id,saved.opportunity_id''').fetchall()
    return sorted({row['user_id'] for row in rows
                   if repo.canonical_opportunity_id(row['opportunity_id']) == identity})


def _within_source(definition, url):
    if not public_url(url):
        return False
    parsed = urlsplit(url)
    return parsed.hostname in definition['allowed_hosts'] and parsed.path.startswith(definition['path_prefix'])


def _observation_urls(observation):
    urls = [observation.get('url'), observation.get('workbook_url')]
    for field in ('documents', 'document_inventory', 'related_pages', 'bank_discoveries'):
        values = observation.get(field, [])
        if isinstance(values, list):
            urls.extend(value.get('url') for value in values if isinstance(value, dict) and isinstance(value.get('url'), str))
    return {url for url in urls if public_url(url)}


def _associated_source(repo, item, definitions):
    url = item['source_url']
    for definition in definitions:
        if _within_source(definition, url):
            return definition, None
    for observation in reversed(repo.opportunity_observations(item['id'])):
        if url not in _observation_urls(observation):
            continue
        archived = observation.get('source_definition')
        if not isinstance(archived, dict):
            continue
        try:
            original_id = validate_source(archived)['id']
        except ValueError:
            continue
        for definition in definitions:
            if validate_source(definition)['id'] == original_id:
                parent = observation.get('url')
                if _within_source(definition, parent):
                    return definition, parent
    return None


def _hydrate(repo, item, definitions, context):
    associated = _associated_source(repo, item, definitions)
    if associated is None:
        return None
    definition, parent = associated
    result = copy.deepcopy(item)
    result['source_definition'] = copy.deepcopy(definition)
    result['research_context'] = copy.deepcopy(context)
    if parent is not None and parent != item['source_url']:
        details = result.get('details')
        details = details if isinstance(details, dict) else {}
        origin = details.get('diary_origin')
        origin = origin if isinstance(origin, dict) else {}
        result['details'] = {**details, 'diary_origin': {**origin, 'act_url': parent}}
    return result


def history_research(repo, focus, user_id=None):
    """Resolve one current subscriber's owned permissions without merging accounts or publishing private inputs."""
    if not isinstance(focus, dict) or not isinstance(focus.get('id'), str) or not focus['id']:
        raise ValueError('Historical research requires an identified contest')
    if user_id is not None and (type(user_id) is not int or user_id <= 0):
        raise ValueError('Historical research requires a valid account identity')
    identity = repo.canonical_opportunity_id(focus['id'])
    subscribers = _subscriber_ids(repo, identity)
    owners = subscribers if user_id is None else [user_id] if user_id in subscribers else []
    for owner in owners:
        preferences = repo.get_region_preferences(owner)
        if not preferences['configured'] or not personalized_catalog([focus], preferences):
            continue
        definitions = collection_targets([{**preferences, 'sources': repo.get_collection_sources(owner)}])
        context = {key: preferences[key] for key in ('states', 'search_terms', 'role_terms')}
        result = _hydrate(repo, focus, definitions, context)
        if result is None:
            continue
        result['history_candidates'] = [hydrated for item in catalog_items(repo)
                                        if (hydrated := _hydrate(repo, item, definitions, context)) is not None]
        # A changed subscriber or research permission must invalidate previous private traversal cursors.
        key = json.dumps([owner, identity, context, definitions], sort_keys=True, ensure_ascii=False)
        result['history_research_key'] = hashlib.sha256(key.encode()).hexdigest()
        return result
    return None


def history_options(repo, research, previous):
    """Resume only the same owner's research and the parents recorded in that focused sweep."""
    if not isinstance(research, dict) or not isinstance(research.get('history_research_key'), str):
        raise ValueError('Historical traversal requires an owned research context')
    empty = {'document_retry_after': {}, 'linked_document_offsets': {}, 'discovery_cursors': {}}
    if (previous is None or previous.get('history_research_key') != research['history_research_key']
            or previous.get('focus_opportunity_id') != research.get('id')):
        return empty
    observations = repo.source_observations(previous['id'])
    retries = set(previous.get('document_retry_urls', []))
    return {'document_retry_after': {url: value for url, value in repo.document_retry_after('history').items()
                                     if url in retries},
            # Different focuses can share a landing page; its global cursor may belong to another owner.
            'linked_document_offsets': {item['url']: item['linked_document_batch']['next_offset']
                                        for item in observations if isinstance(item.get('linked_document_batch'), dict)},
            'discovery_cursors': {item['url']: item['discovery_cursor'] for item in observations
                                  if isinstance(item.get('discovery_cursor'), dict)}}
