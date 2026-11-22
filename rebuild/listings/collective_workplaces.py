"""Resolve explicitly named workplaces from the operative collective annexes."""

import re
from urllib.parse import urlsplit

from rebuild.blind.handoff_html import dates, normalized
from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.collective_homologation import opening_inventory
from rebuild.listings.range_prior_edital import _confirmed_it, _vocabulary


_CITY = re.compile(r"([a-z][a-z .'’-]{1,79}?)\s*[/–—-]\s*([a-z]{2})")
_UNIT_PREFIX = re.compile(r'^(?:administracao central|superintendencia [a-z ./-]+?)\s+[-–—]\s+')
_JOINED = re.compile(r'([/–—-]\s*[a-z]{2})\s+(?=[a-z][a-z .’\x27-]+\s*[/–—-]\s*[a-z]{2}\b)')
_OPTIONS = re.compile(r'[,;]|\s+ou\s+')
_ALL_CAPITALS = re.compile(r'(.+?) e em todas (?:as )?capitais das unidades da federacao')
_PARTIAL = re.compile(
    r'1 vaga em cada estado, perfazendo o total de [1-9]\d*\. '
    r'as vagas restantes, total [1-9]\d*, lotadas em (.+)'
)
_COUNT = re.compile(r'\s*\(\d+ vagas?\)')
_CONJUNCTION = re.compile(r'([/–—-]\s*[a-z]{2})\s+e\s+')
_SPECIALTY = re.compile(r'\s+[-–—]\s+(?:especialidade|area(?: de atuacao)?):\s*')



def select_annexes(listing, event, expected_blocks):
    """Find each block's latest opening annex from the publication captions and dates."""
    choices = {}
    for row in listing.rows(event):
        caption = normalized(row['caption'])
        match = re.match(r'^anexo [ivxlcdm]+\s*[-–—]\s*bloco tematico ([1-9]\d*)\b', caption)
        if row['chrome'] or match is None:
            continue
        block = int(match[1])
        url = canonical_url(row['href'], event)
        version = re.search(r'\bretificado em (\d{2}/\d{2}/20\d{2})\b', caption)
        day = next(iter(dates(version[1])), None) if version else row['date']
        parsed = urlsplit(url)
        if not day or parsed.hostname != urlsplit(event).hostname or not parsed.path.endswith('.pdf'):
            raise ValueError('Unverified collective annex version or route')
        choices.setdefault(block, set()).add((day,url))
    if set(choices) != set(expected_blocks):
        raise ValueError('Collective opening annex coverage is incomplete')
    latest = {}
    for block, versions in sorted(choices.items()):
        last = max(day for day, _ in versions)
        urls = [url for day, url in versions if day == last]
        if len(urls) != 1:
            raise ValueError('Conflicting official annexes on the latest date')
        latest[block] = urls[0]
    return latest

_REGIONAL = re.compile(
    r'unidades vinculadas a superintendencia regional ([a-z /-]+?)(?: \(.*\))?'
)


def reconcile_workplaces(opening, annexes, geography, *, corroborated_cities=None, capitals=None,
                         regional_choices=()):
    """Return confirmed city rows and held codes, including codes with a partial allocation."""
    inventory, gaps = opening_inventory(opening, annexes, include_workplaces=True)
    names = {}
    for code, name, uf in geography:
        names.setdefault((normalized(name), normalized(uf)), set()).add(code)
    capital_codes = _capital_codes(names, capitals) if capitals else []
    regional = _regional_cities(regional_choices, names)
    vocabulary, _ = _vocabulary()
    rows, held = {}, []
    for code, item in sorted(inventory.items()):
        title, evidence = item['role'], item.get('workplaces', [])
        corroborated = corroborated_cities.get(code, {}) if corroborated_cities else {}
        cities = _cities(evidence, names, corroborated)
        regional_facts = {}
        if not cities and capital_codes and len(evidence) == 1:
            clause = _ALL_CAPITALS.fullmatch(normalized(evidence[0]).rstrip('.'))
            if clause:
                named = _cities([clause[1]], names, corroborated)
                if named and set(named) <= set(capital_codes):
                    cities = capital_codes
        if not cities:
            held.append(code)
            split = _PARTIAL.fullmatch(normalized(evidence[0]).rstrip('.')) if len(evidence) == 1 else None
            if split and _CITY.fullmatch(split[1]):
                cities = _cities([split[1]], names, corroborated)
            scope = _REGIONAL.fullmatch(normalized(evidence[0]).rstrip('.')) if len(evidence) == 1 else None
            if scope and title and item.get('specialty'):
                cities = sorted(regional.get(_regional_key(item['organ'], title, item['specialty'], scope[1]), ()))
                regional_facts = {'specialty':item['specialty'], 'region':scope[1]}
        if not title or not cities:
            if code not in held:
                held.append(code)
            continue
        base, *specialty = _SPECIALTY.split(normalized(title), maxsplit=1)
        specialization = specialty[0] if specialty else item.get('specialty')
        it = _confirmed_it(base, specialization, vocabulary)
        if not specialty and specialization:
            title = f'{title} — {specialization}'
        rows[code] = [{'code':'title-'+digest(code.encode()), 'title':f'{code} — {title}',
                       'city':city,'it':it,**regional_facts} for city in cities]
    return rows, held, gaps




def _regional_key(issuer, role, specialty, region):
    region = re.sub(r'[^a-z0-9]+', ' ', normalized(region)).strip()
    return normalized(issuer), normalized(role), normalized(specialty), region


def _regional_cities(choices, geography):
    """Index verified vacancy-choice rows by issuer, role, specialty and region."""
    verified = {}
    for issuer, role, specialty, region, city, uf in choices:
        codes = geography.get((normalized(city), normalized(uf)), ())
        if len(codes) == 1:
            verified.setdefault(_regional_key(issuer, role, specialty, region), set()).update(codes)
    return verified

def _capital_codes(geography, capitals):
    """Require a complete, unique official capital index across the geography's UFs."""
    by_uf = {normalized(uf): normalized(name) for uf, name in capitals.items()}
    if by_uf.keys() != {uf for _, uf in geography}:
        return []
    codes = [geography.get((name, uf), ()) for uf, name in by_uf.items()]
    return sorted(next(iter(code)) for code in codes) if all(len(code) == 1 for code in codes) else []

def _cities(evidence, geography, corroborated):
    if len(evidence) != 1:
        return []
    places = set()
    text = _CONJUNCTION.sub(r'\1;', _COUNT.sub('', normalized(evidence[0]).rstrip('.')))
    # A missing delimiter is only recoverable when both sides still have complete city/UF cells.
    if not _OPTIONS.search(text):
        whole = _CITY.fullmatch(text)
        if whole and (whole[1], whole[2]) not in geography:
            text = _JOINED.sub(r'\1;', text)
    for option in _OPTIONS.split(text):
        option = _UNIT_PREFIX.sub('', option.strip())
        match = _CITY.fullmatch(option)
        codes = geography.get((match[1],match[2]), ()) if match else geography.get(
            (option, normalized(corroborated[option]) if isinstance(corroborated.get(option), str) else ''), ())
        alias = corroborated.get(option)
        if (not codes and match and isinstance(alias, (tuple, list)) and len(alias) == 2
                and normalized(alias[1]) == match[2]):
            codes = geography.get((normalized(alias[0]), match[2]), ())
        if not codes and match and match[1].startswith('cidade de '):
            codes = geography.get((match[1].removeprefix('cidade de '), match[2]), ())
        # Some documents print the city's initials where the UF would normally go.
        if not codes and match and match[2] == ''.join(word[0] for word in match[1].split()):
            if not any(uf == match[2] for _, uf in geography):
                codes = {code for (name, _), values in geography.items() if name == match[1] for code in values}
        if len(codes) != 1:
            return []
        places.update(codes)
    return sorted(places)


def catalog_witnesses(rows, *, compact_titles=False, codes_only=False):
    """Project one verified vacancy per city and career match into the bounded catalog."""
    witnesses = {}
    for code in sorted(rows):
        for row in rows[code]:
            if codes_only:
                row = {**row, 'title':code}
            elif compact_titles:
                # The audit retains the complete title and specialty for every vacancy code.
                row = {**row, 'title':' — '.join(row['title'].split(' — ')[:2])}
            witnesses.setdefault((row['city'], row['it']), row)
    return list(witnesses.values())
