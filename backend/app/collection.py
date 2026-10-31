"""Resolve shared crawler work from users' persisted regional searches."""
from collectors.registry import collection_targets, collect_target, target


def configured_targets(repo, user_id=None):
    """Union active searches for workers or resolve one user's manual refresh scope."""
    preferences = (repo.active_region_preferences() if user_id is None
                   else [{**repo.get_region_preferences(user_id), 'sources': repo.get_collection_sources(user_id)}])
    return collection_targets(preferences)


def collect_configured(source_id, **options):
    """Collect one registered source through its shared protocol and provenance checks."""
    definition = target(source_id)
    if definition is None:
        raise ValueError('Fonte oficial não configurada.')
    return collect_target(definition, **options)
