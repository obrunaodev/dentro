"""Verify municipal issuer evidence in Assomasul's dated original gazette."""

import re

from rebuild.core.html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.listings.range_content import _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.listings.range_http import _one_request
from rebuild.transport.bodies import retain

ROOT = 'https://diariooficialms.com.br/assomasul'
ARCHIVE = 'https://diariooficialms.com.br/'
_STORAGE = 'https://diario-oficial-prd.nyc3.digitaloceanspaces.com/files/media/'
_ISSUER = r'(?:prefeitura municipal|camara municipal) de '


def editions(raw, day):
    """Accept only dated edition links advertised by the reviewed archive."""
    stamp = day.strftime('%d-%m-%Y')
    result = {}
    page = ListingHTML(raw.decode('utf-8'))
    for link in page.links:
        caption, url = normalized(' '.join(link['text'])), link['attrs']['href']
        match = re.fullmatch(r'([1-9][0-9]{0,7}[a-z]?) - ' + stamp
                             + r'( - suplemento)?(?: [0-9]+(?:[.,][0-9]+)? (?:kb|mb|gb))?', caption)
        if not match:
            continue
        number = match[1]
        suffix = '---SUPLEMENTO' if match[2] else ''
        key = number, bool(suffix)
        if not re.fullmatch(re.escape(_STORAGE) + r'[1-9][0-9]*/'
                            + re.escape(number + '---' + stamp + suffix) + r'\.pdf', url, re.I):
            raise ValueError('Assomasul edition link disagrees with its caption')
        if key in result and result[key] != url:
            raise ValueError('Assomasul edition number has conflicting originals')
        result[key] = url
    if not result and not any(node['tag'] == 'h5' and normalized(' '.join(node['text']))
                              == 'nenhum arquivo encontrado!' for node in page.nodes):
        raise ValueError('Assomasul did not return a recognized dated listing')
    return result


def issuer_pages(pages, day, number):
    """Require issue identity and verify each exact named issuer on its original page."""
    cover = normalized(' '.join(pages[0].splitlines()[:5]))
    if ('da associacao dos municipios de mato grosso do sul' not in cover
            or not re.search(r'\bn[º°o.]?\s*' + re.escape(number) + r'\b', cover)
            or dates(cover) != {day.isoformat()}):
        raise ValueError('Assomasul original cover disagrees with its dated listing')
    found = {}
    for text in pages[:4]:
        for line in text.splitlines():
            match = re.fullmatch(r'(' + _ISSUER + r'.+?)\s{2,}([1-9][0-9]*)',
                                 line.strip(), re.I)
            if not match:
                continue
            label, page = normalized(match[1]), int(match[2])
            if 1 < page <= len(pages):
                lines = [normalized(line) for line in pages[page - 1].splitlines()[2:7] if line.strip()]
                headings = {lines[0], ' '.join(lines[:2])} if lines else set()
                if label in headings:
                    found.setdefault(label, page)
    return found


def read_day(day, deadline, fetch=None):
    """Read a single bounded archive day and verify originals once per edition."""
    url = ARCHIVE + '?data=' + day.strftime('%d/%m/%Y')
    headers = {'X-Requested-With': 'XMLHttpRequest'}
    if fetch is None:
        listing = _one_request(url, 'GET', None, headers, 1024 * 1024, deadline, contexts={})
    else:
        listing = fetch(url, parent=ROOT, headers=headers, limit=1024 * 1024)
    if listing.status != 200 or listing.url != url:
        raise ValueError(f'Assomasul dated archive HTTP {listing.status}')
    for (number, supplement), url in editions(listing.raw, day).items():
        if fetch is None:
            original = _one_request(url, 'GET', None, {}, MAX_RESPONSE, deadline, contexts={})
        else:
            original = fetch(url, parent=listing.url, limit=MAX_RESPONSE, timeout=35)
        if original.status != 200 or original.url != url:
            raise ValueError(f'Assomasul original HTTP {original.status}')
        pages = issuer_pages(_pdf_text(original.raw, deadline), day, number)
        yield listing, number + ('-supplement' if supplement else ''), original, pages


def scan(root, day, fetch, deadline):
    """Acquire each shared edition once and retain exact issuer witnesses."""
    if root != ROOT:
        raise ValueError('Unexpected Assomasul source root')
    fetch(root)
    result = {'editions': [], 'publications': [], 'gaps': [], 'original_documents': [], 'archive_coverage': []}
    try:
        for listing, number, original, pages in read_day(day, deadline, fetch):
            checksum = retain(fetch.directory, listing.raw)
            if not result['archive_coverage']:
                result['archive_coverage'].append({'date': day.isoformat(), 'sha256': checksum})
            result['original_documents'].append({
                'date': day.isoformat(), 'number': number, 'url': original.url, 'kind': 'official_gazette',
                'listing_sha256': checksum,
                'document_sha256': retain(fetch.directory, original.raw), 'issuer_pages': pages,
            })
    except (OSError, ValueError) as error:
        result['gaps'].append({'reason': str(error)[:240], 'date': day.isoformat(), 'url': root})
    return result
