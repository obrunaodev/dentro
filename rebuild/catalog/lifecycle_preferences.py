"""Match a contest's documented career, sphere and territory to saved preferences."""


def _scope(beneficiary, scopes):
    level, power = (beneficiary[key] for key in ('level', 'power'))
    if not scopes:
        return 'confirmed'
    selected = next((item for item in scopes if item['level'] == level), None)
    if level is None or selected is not None and power is None:
        return 'unresolved'
    return 'confirmed' if selected is not None and power in selected['powers'] else 'excluded'


def _territory(beneficiary, workplace_ufs, states):
    by_uf = {state['uf']: state['cities'] for state in states}
    level, uf, city = (beneficiary[key] for key in ('level', 'jurisdiction_uf', 'jurisdiction_city'))
    if level is None:
        return 'unresolved'
    if level == 'federal':
        if workplace_ufs is None:
            return 'unresolved'
        if not by_uf or any(code in by_uf and not by_uf[code] for code in workplace_ufs):
            return 'confirmed'
        return 'unresolved' if by_uf.keys() & set(workplace_ufs) else 'excluded'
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
                'territory': _territory(payload['beneficiary'], payload['workplace_ufs'], states)}
    match = 'excluded' if 'excluded' in statuses.values() else (
        'unresolved' if 'unresolved' in statuses.values() else 'confirmed')
    return match, [field for field, status in statuses.items() if status == 'unresolved']
