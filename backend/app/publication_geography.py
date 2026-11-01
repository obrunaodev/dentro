"""Resolve administrative territory from explicit official issuer names and the IBGE registry."""
import re

from reference_data import classification_municipalities


def issuer_geography(issuer, jurisdiction, states, normalize):
    """Resolve only unambiguous named territories; federal publisher location is never a workplace."""
    if not isinstance(issuer, dict) or not isinstance(issuer.get('name'), str) or not isinstance(states, list):
        raise ValueError('Invalid official issuer geography')
    name = normalize(issuer['name'])
    if jurisdiction == 'state':
        matches = [state for state in states if re.search(
            r'\bestado (?:de|do|da)\s+' + re.escape(normalize(state['name'])) + r'\b', name)]
        return {'jurisdiction': 'state', 'state': matches[0]['code']} if len(matches) == 1 else None
    if jurisdiction != 'municipal':
        return None
    prefix = r'\b(?:municipio|prefeitura(?: municipal)?|camara municipal)\s+d[aeo]\s+'
    matches = [city for city in classification_municipalities()
               if re.search(prefix + re.escape(normalize(city['name'])) + r'\b', name)]
    if not matches:
        return None
    longest = max(len(normalize(city['name'])) for city in matches)
    matches = [city for city in matches if len(normalize(city['name'])) == longest]
    if len(matches) > 1:
        state_names = {state['code']: normalize(state['name']) for state in states}
        matches = [city for city in matches if re.search(
            r'(?:/|,)\s*' + re.escape(normalize(city['state'])) + r'\b|\bestado d[aeo]\s+'
            + re.escape(state_names[city['state']]) + r'\b', name)]
    if len(matches) != 1:
        return None
    return {'jurisdiction': 'municipal', 'state': matches[0]['state'], 'municipality_id': matches[0]['id']}
