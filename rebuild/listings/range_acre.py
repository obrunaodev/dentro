"""Read and verify Acre's public Diário issue archive."""

from datetime import date, timedelta
import re
from urllib.parse import urlencode, urlsplit

from rebuild.core.html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.listings.publisher_rules import ACRE_MONTH_FORM
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain


def listed(response):
    """Bind each advertised download to the date and issue in its own row or latest-edition link."""
    encoding = 'iso-8859-1' if re.search(rb'charset=["\']?iso-8859-1', response.raw[:4096], re.I) else 'utf-8'
    page = ListingHTML(response.raw.decode(encoding))
    entries = set()
    for node in page.links:
        try:
            url = canonical_url(node['attrs']['href'], response.url)
        except ValueError:
            continue
        target = urlsplit(url)
        if (target.netloc != 'diario.ac.gov.br' or target.path != '/download.php'
                or not re.fullmatch(r'arquivo=[A-Za-z0-9%+/=]{12,256}', target.query)):
            continue
        label = normalized(' '.join(node['text']))
        number = re.search(r'\bdiario oficial\s+n[º°o.\s]*([0-9]+(?:\.[0-9]{3})*)', label)
        if number is None:
            continue
        row = next((p for p in reversed(node['parents']) if p['tag'] == 'tr'), node)
        stamped = dates(' '.join(row['text']))
        if len(stamped) == 1:
            entries.add((next(iter(stamped)), int(number[1].replace('.', '')), url))
    return entries


def _verify_cover(page, day, number):
    cover = page.splitlines()[:16]
    title = normalized(' '.join(cover))
    issue = re.compile(r'\bano\s+[ivxlcdm]+\s+(?:[-–—]\s*)?n[º°o.\s]*([0-9]+(?:\.[0-9]{3})*)')
    if 'estado do acre' in title and 'diario oficial' in title:
        for line in cover:
            match = issue.search(normalized(line))
            if match and int(match[1].replace('.', '')) == number and day in dates(line):
                return
    raise ValueError('Acre PDF masthead does not match the listed date and issue')


def scan(root, window, fetch, deadline):
    """Verify exact issue covers and retain full original and page-level text evidence."""
    if root != ACRE_MONTH_FORM:
        raise ValueError('Unexpected Acre Diário root')
    days = {window[0] + timedelta(days=offset) for offset in range((window[1] - window[0]).days + 1)}
    landing = fetch(root)
    entries = dict.fromkeys(listed(landing), retain(fetch.directory, landing.raw))
    for month in sorted({day.strftime('%m/%Y') for day in days}):
        listing = fetch(root, parent=root, method='POST', body=urlencode({'mesano': month}).encode(),
                        headers={'Content-Type': 'application/x-www-form-urlencoded'})
        entries.update(dict.fromkeys(listed(listing), retain(fetch.directory, listing.raw)))
    result = {'editions': [], 'publications': [], 'gaps': []}
    missing = {day.isoformat() for day in days}
    for day, number, url in sorted(entries):
        if date.fromisoformat(day) not in days:
            continue
        try:
            pdf = fetch(url, parent=root, limit=MAX_RESPONSE, timeout=40)
            if pdf.url != url:
                raise ValueError('Acre issue URL changed')
            pages = _pdf_text(pdf.raw, deadline)
            _verify_cover(pages[0], day, number)
        except (OSError, ValueError, IndexError) as error:
            result['gaps'].append({'reason': str(error), 'date': day, 'url': url})
            continue
        missing.discard(day)
        original = retain(fetch.directory, pdf.raw)
        text = retain(fetch.directory, '\f'.join(pages).encode())
        result['editions'].append({'edition_url': url, 'date': day, 'number': number, 'edition_sha256': original,
                                   'listing_sha256': entries[day, number, url],
                                   'page_text_sha256': text, 'pages': len(pages), 'reader': 'dated_pdf_archive'})
        for page, body in enumerate(pages, 1):
            if PUBLICATION.search(normalized(body)):
                result['publications'].append({'url': url, 'date': day, 'page': page, 'kind': 'page_lead',
                                               'pdf_sha256': original, 'page_text_sha256': text})
            elif not body.strip():
                result['gaps'].append({'url': url, 'date': day, 'page': page, 'reason': 'native_pdf_text_missing'})
    result['gaps'].extend({'url': root, 'date': day, 'reason': 'date_absence_unproven'} for day in sorted(missing))
    return result
