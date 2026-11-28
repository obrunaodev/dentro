"""Read explicitly dated issue PDFs from a reviewed publisher index."""

from datetime import date, timedelta
import re
from urllib.parse import unquote_plus, urlsplit

from rebuild.core.text import dates, normalized
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.transport.bodies import retain
from rebuild.core.html import node_text, parse_referral_html, resolved_links


def _listed(response, profile, window):
    first, last = (day.isoformat() for day in window)
    links = set()
    for node, url in resolved_links(parse_referral_html(response.raw), response.url):
        if normalized(node_text(node)) != normalized(profile['edition_link_caption']):
            continue
        path = unquote_plus(urlsplit(url).path)
        filenames = [segment for segment in path.split('/') if segment.lower().endswith('.pdf')]
        if urlsplit(url).hostname not in profile['hosts'] or len(filenames) != 1:
            continue
        stamped = dates(filenames[0])
        issue = re.search(re.escape(normalized(profile['masthead'])) + r'\s*([0-9]+)\b',
                          normalized(filenames[0]))
        if len(stamped) == 1 and issue is not None:
            day, = stamped
            if first <= day <= last:
                links.add((day, url, int(issue[1])))
    return sorted(links)


def scan(root, window, fetch, profile, deadline):
    """Verify each advertised issue cover and preserve unproven dates as gaps."""
    response = fetch(root)
    entries = _listed(response, profile, window)
    result = {'editions': [], 'publications': [], 'gaps': []}
    covered = set()
    for day, url, number in entries:
        try:
            pdf = fetch(url, parent=response.url, limit=MAX_RESPONSE)
            pages = _pdf_text(pdf.raw, deadline)
            cover = '\n'.join(pages[0].splitlines()[:12])
            masthead = re.escape(normalized(profile['masthead']))
            if day not in dates(cover) or not re.search(rf'{masthead}\s*{number}\b', normalized(cover)):
                raise ValueError('Printed masthead or edition date differs from index')
        except (IndexError, OSError, ValueError) as error:
            result['gaps'].append({'reason': str(error), 'date': day, 'url': url})
            continue
        checksum = retain(fetch.directory, pdf.raw)
        text = retain(fetch.directory, '\f'.join(pages).encode())
        covered.add(date.fromisoformat(day))
        result['editions'].append({'edition_url': url, 'date': day, 'number': number, 'edition_sha256': checksum,
                                   'page_text_sha256': text, 'pages': len(pages), 'reader': 'dated_pdf_archive'})
        for page, body in enumerate(pages, 1):
            if not body.strip():
                result['gaps'].append({'reason': 'native_pdf_text_missing', 'date': day, 'page': page, 'url': url})
            elif PUBLICATION.search(normalized(body)):
                result['publications'].append({'url': url, 'date': day, 'page': page, 'kind': 'page_lead',
                                               'pdf_sha256': checksum, 'page_text_sha256': text})
    for offset in range((window[1] - window[0]).days + 1):
        day = window[0] + timedelta(days=offset)
        if day not in covered:
            result['gaps'].append({'reason': 'date_absence_unproven', 'url': root, 'date': day.isoformat()})
    return result
