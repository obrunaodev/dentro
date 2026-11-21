"""Resolve named work units in reviewed vacancy rows against official unit addresses."""

from rebuild.blind.handoff_html import normalized
from rebuild.listings.range_prior_edital import _confirmed_it, _vocabulary


def resolve_unit_workplaces(issuer_id, allocations, addresses, geography):
    """Require one unambiguous IBGE city per issuer, named unit and stated UF."""
    city_codes = {}
    for code, name, uf in geography:
        city_codes.setdefault((normalized(name), normalized(uf)), set()).add(code)
    units = {}
    for issuer, unit, city, uf in addresses:
        if issuer == issuer_id:
            units.setdefault((normalized(unit), normalized(uf)), set()).add(normalized(city))
    vocabulary, _ = _vocabulary()
    results = {}
    for code, title, specialty, unit, uf in allocations:
        municipality = units.get((normalized(unit), normalized(uf)), set())
        if len(municipality) != 1:
            continue
        cities = city_codes.get((next(iter(municipality)), normalized(uf)), set())
        if len(cities) != 1:
            continue
        city = next(iter(cities))
        label = f'{title} — {specialty}' if specialty else title
        fact = {'code':code, 'title':label, 'city':city, 'it':_confirmed_it(title,specialty,vocabulary)}
        key = code, city
        if key in results and results[key] != fact:
            raise ValueError('Conflicting titles for one role and workplace')
        results[key] = fact
    return list(results.values())
