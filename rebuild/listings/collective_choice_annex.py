"""Read allocation-unit labels from a published vacancy-choice table."""

import re

from rebuild.blind.handoff_html import normalized


_ANNEX = re.compile(r'^anexo [ivxlcdm]+$')
_ROLE = re.compile(r'^(.+?) com formacao em (.+)$')
_ROW = re.compile(r'^\s*\.?(.*?)\s+\.\d{12}\s+\.[a-z]+\s+\.\d+\s+'
                  r'\.(?:\d+ª|nao fez escolha)\s+\.aps\s+(.+)$')


def choice_units(pages, regions):
    """Return specialty/region/unit tuples without retaining candidate identifiers."""
    known_regions = {normalized(region) for region in regions}
    result = set()
    heading, region, state = None, None, 'outside'
    for page in pages:
        for line in page.splitlines():
            text = normalized(line)
            if _ANNEX.fullmatch(text):
                heading, region, state = None, None, 'annex'
            elif state == 'annex' and text == 'escolha de lotacao':
                state = 'title'
            elif state == 'title' and (heading := _ROLE.fullmatch(text)):
                state = 'table'
            elif state == 'table' and (row := _ROW.fullmatch(text)):
                leading, boundary, _ = row[1].strip().partition('.')
                if boundary and leading.strip():
                    # A new, unknown printed region closes the previously established region.
                    explicit = leading.strip()
                    region = explicit if explicit in known_regions else None
                if region:
                    result.add((heading[1], heading[2], region, row[2]))
            elif text.startswith('* considerando'):
                state = 'outside'
    return sorted(result)


def capture_choice_annex(day, edition, numbers, heading, regions, *, deadline, fetcher):
    """Read an allocation only from consecutive pages fetched directly from the official DOU."""
    from rebuild.listings.range_dou_pages import MAX_PAGES, capture_page

    if (not 1 <= len(numbers) <= MAX_PAGES or numbers[0] < 1
            or tuple(numbers) != tuple(range(numbers[0], numbers[0] + len(numbers)))):
        raise ValueError('Consecutive official allocation pages are required')
    receipts, pages = [], []
    for number in numbers:
        receipt, text = capture_page(day, edition, number, deadline, fetcher)
        receipts.append(receipt)
        pages.append(text)
    expected = normalized(heading)
    if not expected or sum(normalized(line) == expected for line in pages[0].splitlines()) != 1:
        raise ValueError('Opening page does not identify the expected allocation notice')
    return receipts, choice_units(pages, regions)


def _agency_key(name):
    return re.sub(r'\s*[-–—]\s*', ' ', normalized(name)).strip()


def exact_agency_cities(issuer, units, geography, *, directory=()):
    """Resolve APS labels using reviewed (region, agency, city, UF) directory rows."""
    places = {}
    municipalities = {}
    for _, city, uf in geography:
        places.setdefault(normalized(city), set()).add((city, uf))
        municipalities.setdefault((normalized(city), normalized(uf)), set()).add((city, uf))
    agencies = {}
    for region, agency, city, uf in directory:
        key = _agency_key(agency)
        found = municipalities.get((normalized(city), normalized(uf)), ())
        hits = agencies.setdefault(key, {}).setdefault(normalized(region), set())
        # A conflicting or invalid directory row must block the municipality fallback.
        hits.update(found or (None,))
    result = set()
    for role, specialty, region, agency in units:
        registered = agencies.get(_agency_key(agency))
        hits = (places.get(normalized(agency), ()) if registered is None
                else registered.get(normalized(region), ()))
        if len(hits) == 1 and None not in hits:
            city, uf = next(iter(hits))
            result.add((issuer, role, specialty, region, city, uf))
    return sorted(result)
