"""Read immutable user research interests attached to collected evidence."""
import re
from reference_data import generic_role_terms, research_terms, classification_states


def context_for_observation(observation):
    """Validate collection interests before using them as classifier input."""
    if not isinstance(observation, dict):
        raise ValueError('Invalid research observation')
    context = observation.get('research_context', {})
    if not isinstance(context, dict):
        raise ValueError('Invalid research context')
    for field in ('role_terms', 'search_terms'):
        values = context.get(field, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError('Invalid research terms')
    states = context.get('states', [])
    if not isinstance(states, list) or any(not isinstance(state, dict)
            or not isinstance(state.get('code'), str) or not re.fullmatch(r'[A-Z]{2}', state['code'])
            or not isinstance(state.get('name'), str) or not state['name'].strip() for state in states):
        raise ValueError('Invalid research geography')
    return context


def interest_pattern(observation, normalize, allow_generic=False):
    """Escape user role terms as literal text rather than executable regular expressions."""
    terms = context_for_observation(observation).get('role_terms', [])
    if not allow_generic:
        generic = {normalize(term) for term in generic_role_terms()}
        terms = [term for term in terms if normalize(term) not in generic]
    return r'(?<!\w)(?:' + '|'.join(re.escape(normalize(term)) for term in terms) + r')(?!\w)' if terms else r'(?!)'


def shared_classification_observation(observation):
    """Use database-owned IT and IBGE vocabularies without mutating private search preferences."""
    context_for_observation(observation)
    reference = research_terms()
    context = {'role_terms': reference['role_terms'], 'search_terms': reference['search_terms'],
               'states': classification_states()}
    context_for_observation({'research_context': context})
    return {**observation, 'research_context': context, 'classification_reference': {
        'roles_dataset': 'it_research.json', 'roles_generated_at': reference['generated_at'],
        'geography_dataset': 'official_sources.json'}}
