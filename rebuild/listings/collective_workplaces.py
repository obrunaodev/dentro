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
_OPTIONS = re.compile(r'[,;]|\s+ou\s+')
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

def reconcile_workplaces(opening, annexes, geography):
    """Return matches keyed by the printed vacancy code, and held codes with incomplete evidence."""
    inventory, gaps = opening_inventory(opening, annexes, include_workplaces=True)
    names = {}
    for code, name, uf in geography:
        names.setdefault((normalized(name), normalized(uf)), set()).add(code)
    vocabulary, _ = _vocabulary()
    rows, held = {}, []
    for code, item in sorted(inventory.items()):
        title, evidence = item['role'], item.get('workplaces', [])
        cities = _cities(evidence, names)
        if not title or not cities:
            held.append(code)
            continue
        base, *specialty = _SPECIALTY.split(normalized(title), maxsplit=1)
        specialization = specialty[0] if specialty else item.get('specialty')
        it = _confirmed_it(base, specialization, vocabulary)
        if not specialty and specialization:
            title = f'{title} — {specialization}'
        rows[code] = [{'code':'title-'+digest(code.encode()), 'title':f'{code} — {title}',
                       'city':city,'it':it} for city in cities]
    return rows, held, gaps


def _cities(evidence, geography):
    if len(evidence) != 1:
        return []
    places = set()
    for option in _OPTIONS.split(normalized(evidence[0]).rstrip('.')):
        match = _CITY.fullmatch(_UNIT_PREFIX.sub('', option.strip()))
        codes = geography.get((match[1],match[2]), ()) if match else ()
        if len(codes) != 1:
            return []
        places.update(codes)
    return sorted(places)


def catalog_witnesses(rows):
    """Project one verified vacancy per city and career match into the bounded catalog."""
    witnesses = {}
    for code in sorted(rows):
        for row in rows[code]:
            witnesses.setdefault((row['city'], row['it']), row)
    return list(witnesses.values())
