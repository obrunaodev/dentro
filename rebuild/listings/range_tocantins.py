"""Read Tocantins's date search and verify the original issue masthead."""

from datetime import timedelta
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain
from rebuild.core.html import node_text, parse_referral_html, resolved_links


ROOT = 'https://diariooficial.to.gov.br/'


def listed(response):
    """Read an edition only when the download belongs to its own dated result row."""
    for node, url in resolved_links(parse_referral_html(response.raw), response.url):
        parts = urlsplit(url)
        if (parts.netloc != 'doe.to.gov.br' or parts.query
                or not re.fullmatch(r'/diario/[1-9][0-9]{0,11}/download', parts.path)):
            continue
        row = next((p for p in reversed(node['parents']) if p['tag'] == 'tr'), None)
        number = re.fullmatch(r'edi[cç][aã]o ([0-9]+)', node['attrs'].get('title', '').lower())
        stamps = dates(node_text(row)) if row else set()
        if not number or len(stamps) != 1:
            continue
        issue = int(number[1])
        if re.search(rf'\bn[º°o]\s*{issue}\b', normalized(node_text(row))):
            yield next(iter(stamps)), issue, url


def verify_cover(page, day, issue):
    """Check that the state's issue line supplies both the advertised date and number."""
    number = re.escape(f'{issue:,}'.replace(',', '.'))
    for line in page.splitlines()[:24]:
        title = normalized(line)
        if ('estado do tocantins' in title and re.search(r'\bano\s+[ivxlcdm]+\b', title)
                and day in dates(line) and re.search(rf'(?<!\d)(?:{number}|{issue})\s*$', title)):
            return
    raise ValueError('Tocantins masthead disagrees with the official listing')


def scan(root, window, fetch, deadline):
    """Retain each dated original and its native page text for screening."""
    if root != ROOT:
        raise ValueError('Unexpected Tocantins Diário root')
    fetch(root)
    first, last = window
    query = ROOT + 'busca?' + urlencode({'por': 'texto', 'texto': '',
                                         'data-inicial': first.isoformat(), 'data-final': last.isoformat()})
    listing = fetch(query, parent=root)
    if listing.url != query:
        raise ValueError('Tocantins dated search changed URL')
    result = {'editions': [], 'publications': [], 'gaps': []}
    missing = {(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)}
    for day, issue, url in sorted(set(listed(listing))):
        if not first.isoformat() <= day <= last.isoformat():
            continue
        try:
            original = fetch(url, parent=query, limit=MAX_RESPONSE)
            if original.url != url:
                raise ValueError('Tocantins original edition changed URL')
            pages = _pdf_text(original.raw, deadline, raw_order=True)
            verify_cover(pages[0], day, issue)
        except (IndexError, ValueError, OSError) as error:
            result['gaps'].append({'url': url, 'date': day, 'reason': str(error)})
            continue
        missing.discard(day)
        checksum = retain(fetch.directory, original.raw)
        text_sha = retain(fetch.directory, '\f'.join(pages).encode())
        result['editions'].append({'edition_url': url, 'date': day, 'number': issue, 'edition_sha256': checksum,
                                   'listing_sha256': retain(fetch.directory, listing.raw),
                                   'page_text_sha256': text_sha, 'pages': len(pages), 'reader': 'dated_pdf_archive'})
        for number, text in enumerate(pages, 1):
            if PUBLICATION.search(normalized(text)):
                result['publications'].append({'url': url, 'date': day, 'page': number, 'kind': 'page_lead',
                                               'pdf_sha256': checksum, 'page_text_sha256': text_sha})
            elif not text.strip():
                result['gaps'].append({'url': url, 'date': day, 'page': number, 'reason': 'native_pdf_text_missing'})
    result['gaps'].extend({'url': root, 'date': day, 'reason': 'date_absence_unproven'} for day in sorted(missing))
    return result
