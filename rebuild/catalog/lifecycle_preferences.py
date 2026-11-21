"""Match a contest's documented career, sphere and territory to saved preferences."""


import re


_AMENDMENT = re.compile(r'\b(?:retifica[cç][aã]o|republica[cç][aã]o|errata)\b', re.I)


def _scope(beneficiary, scopes):
    level, power = (beneficiary[key] for key in ('level', 'power'))
    if not scopes:
        return 'confirmed'
    selected = next((item for item in scopes if item['level'] == level), None)
    if level is None or selected is not None and power is None:
        return 'unresolved'
    return 'confirmed' if selected is not None and power in selected['powers'] else 'excluded'


def lotation_match(payload, cities, *, career_filtered):
    """Require a municipality tied to the selected career's current vacancy."""
    selected = set(cities)
    for act in reversed(payload['acts']):
        if 'role_workplaces' in act['facts']:
            rows = act['facts']['role_workplaces']
            if any(row['city'] in selected and (not career_filtered or row['it']) for row in rows):
                return 'confirmed'
            break
        # An opening or rectification without allocation proof supersedes older evidence.
        identity = act['identity']
        if (identity['kind'].casefold() in ('edital', 'retificacao', 'retificação', 'errata')
                or _AMENDMENT.search(identity['identifier'])):
            break
    ufs = payload['workplace_ufs']
    return 'excluded' if ufs and not {city[:2] for city in selected}.intersection(ufs) else 'unresolved'


def _territory(beneficiary, workplace_ufs, states, *, career_filtered):
    by_uf = {state['uf']: state['cities'] for state in states}
    level, uf, city = (beneficiary[key] for key in ('level', 'jurisdiction_uf', 'jurisdiction_city'))
    if level is None:
        return 'unresolved'
    if level == 'federal':
        if workplace_ufs is None:
            return 'unresolved'
        if not by_uf:
            return 'confirmed'
        whole_states = {code for code, cities in by_uf.items() if not cities}
        announced = set(workplace_ufs)
        # The snapshot lists workplaces across the concurso. A role in one UF cannot prove a match in another.
        if announced <= whole_states or not career_filtered and announced & whole_states:
            return 'confirmed'
        return 'unresolved' if by_uf.keys() & announced else 'excluded'
    if uf is None:
        return 'unresolved'
    if by_uf and uf not in by_uf:
        return 'excluded'
    if level == 'state':
        return 'confirmed'
    if city is None:
        return 'unresolved'
    cities = by_uf.get(uf, [])
    return 'confirmed' if not cities or city in cities else 'excluded'


def preference_match(payload, preferences, *, territories=None, all_areas=False):
    """Keep unknown locality or specialty separate from an evidence-backed match."""
    careers = preferences['careers']
    it = payload['it_status']
    if all_areas or (it == 'eligible' and (not careers or 'ti' in careers)):
        career = 'confirmed'
    elif it == 'ineligible' and careers == ['ti']:
        career = 'excluded'
    else:
        career = 'unresolved' if careers or it == 'unresolved' else 'confirmed'

    states = preferences['states'] if territories is None else territories.get(payload['beneficiary']['level'], [])
    statuses = {'career': career,
                'scope': _scope(payload['beneficiary'], preferences['scopes']),
                'territory': _territory(payload['beneficiary'], payload['workplace_ufs'], states,
                                        career_filtered=bool(careers) and not all_areas)}
    match = 'excluded' if 'excluded' in statuses.values() else (
        'unresolved' if 'unresolved' in statuses.values() else 'confirmed')
    return match, [field for field, status in statuses.items() if status == 'unresolved']
