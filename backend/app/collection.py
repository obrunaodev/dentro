"""Resolve shared crawler work from users' persisted regional searches."""
from collectors.registry import collection_targets, collect_target, target, validate_source, register_targets


def configured_targets(repo, user_id=None):
    """Union active searches for workers or resolve one user's manual refresh scope."""
    preferences = (repo.active_region_preferences() if user_id is None
                   else [{**repo.get_region_preferences(user_id), 'sources': repo.get_collection_sources(user_id)}])
    from reference_data import research_terms
    queries = research_terms(repo).get('gazette_queries') if any(
        source.get('role') == 'gazette' for preference in preferences for source in preference.get('sources', [])) else None
    if queries is not None:
        if not isinstance(queries, list) or not queries or any(not isinstance(term, str) or not term.strip() for term in queries):
            raise ValueError('Invalid gazette discovery queries')
        preferences = [{**preference, 'sources': [source],
                        'search_terms': queries if source.get('role') == 'gazette' else preference['search_terms']}
                       for preference in preferences for source in preference.get('sources', [])]
    return collection_targets(preferences)


def selected_publication_source(repo, source_id, observation):
    """Retain queued evidence after query changes only while its publisher and geography remain selected."""
    if not isinstance(source_id, str) or not isinstance(observation, dict):
        raise ValueError('Invalid publication source')
    selected = configured_targets(repo)
    if source_id in {source['id'] for source in selected}:
        return True
    definition, context = observation.get('source_definition'), observation.get('research_context')
    if not isinstance(definition, dict) or not isinstance(context, dict):
        return False
    base = validate_source(definition)['id']
    if not any(validate_source(source)['id'] == base and source['research_context']['states'] == context.get('states')
               for source in selected):
        return False
    register_targets([{**definition, 'research_context': context}])
    return target(source_id) is not None


def collect_configured(source_id, **options):
    """Collect one registered source through its shared protocol and provenance checks."""
    definition = target(source_id)
    if definition is None:
        raise ValueError('Fonte oficial não configurada.')
    return collect_target(definition, **options)
