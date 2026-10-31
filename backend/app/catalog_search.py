"""Apply account-owned research interests to the shared public catalog."""
import re

from .assessment import normalized
from .regions import region_match
from .research_context import interest_pattern


def personalized_catalog(items, preferences):
    """Return only matching roles and regions while retaining explicitly uncertain authorizations."""
    if not isinstance(items, list) or not isinstance(preferences, dict):
        raise ValueError('Invalid catalog research input')
    if not preferences['configured']:
        return []
    # Catalog records already carry IT evidence; a generic personal filter need not establish it again.
    pattern = interest_pattern({'research_context': preferences}, normalized, allow_generic=True)
    selected = []
    for item in items:
        match = region_match(item, preferences)
        if not match['matches']:
            continue
        details = item.get('details') if isinstance(item.get('details'), dict) else {}
        roles = details.get('it_roles', [])
        corpus = '\n'.join([item['title'], *(role['title'] for role in roles)])
        uncertain = item.get('role_status') == 'unconfirmed' and item['lifecycle']['stage'] == 'authorized'
        if not uncertain and re.search(pattern, normalized(corpus)) is None:
            continue
        branch = details.get('branch') or item.get('branch')
        selected.append({**item, 'location_unconfirmed': match['location_unconfirmed'],
                         'branch_unconfirmed': branch is None})
    return selected
