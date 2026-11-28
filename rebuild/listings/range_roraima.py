"""Read Roraima's dated public month index and its original issue PDFs."""

from datetime import date, timedelta
import re
from urllib.parse import urlencode

from rebuild.core.html import ListingHTML
from rebuild.core.text import dates, normalized
from rebuild.core.urls import canonical_url
from rebuild.listings.range_content import PUBLICATION, _pdf_text
from rebuild.transport.http import MAX_RESPONSE
from rebuild.listings.publisher_rules import RR_DIARY, RR_VIEW_FORM, roraima_form
from rebuild.transport.bodies import retain


def _forms(listing):
    page = ListingHTML(listing.raw.decode('utf-8'))
    for form in page.nodes:
        if form['tag'] != 'form' or form['attrs'].get('method', '').lower() != 'post':
            continue
        action = form['attrs'].get('action')
        if not action or canonical_url(action, listing.url) != RR_VIEW_FORM:
            continue
        fields = [(node['attrs'].get('name'), node['attrs'].get('value')) for node in page.nodes
                  if node['tag'] == 'input' and node['attrs'].get('type') == 'hidden'
                  and any(parent is form for parent in node['parents'])]
        body = urlencode(fields).encode()
        if not roraima_form(listing.url, body):
            continue
        row = next((n for n in reversed(form['parents']) if n['tag'] == 'tr'), None)
        stamped = dates(re.sub(r'\s*/\s*', '/', ' '.join(row['text']))) if row else set()
        if len(stamped) == 1:
            day, = stamped
            if ('doe-' + day.replace('-', '') + '.pdf').encode() in body:
                yield day, body


def _cover(page, day):
    masthead = '\n'.join(page.splitlines()[:15])
    title = normalized(masthead)
    number = re.search(r'\bedicao\s+n[º°o.:\s]*([0-9]+)', title)
    if 'diario oficial' not in title or 'estado de roraima' not in title or day not in dates(masthead) or not number:
        raise ValueError('Roraima PDF masthead does not match the listed date')
    return int(number[1])


def scan(root, window, fetch, deadline):
    """Acquire listed days and prove the dated original before exposing page leads."""
    if root != RR_DIARY + '_inicial/':
        raise ValueError('Unexpected Roraima Diário root')
    fetch(root)
    days = {window[0] + timedelta(days=i) for i in range((window[1] - window[0]).days + 1)}
    result = {'editions': [], 'publications': [], 'gaps': []}
    covered = set()
    for month in sorted({day.strftime('%Y&mes=%m') for day in days}):
        listing = fetch(RR_DIARY + '_visualizar-mes/?ano=' + month, parent=root)
        for day, body in dict.fromkeys(_forms(listing)):
            if date.fromisoformat(day) not in days:
                continue
            try:
                original = fetch(RR_VIEW_FORM, parent=listing.url, method='POST', body=body, limit=MAX_RESPONSE,
                                 timeout=40, headers={'Content-Type': 'application/x-www-form-urlencoded'})
                pages = _pdf_text(original.raw, deadline, raw_order=True)
                number = _cover(pages[0], day)
            except (OSError, ValueError, IndexError) as error:
                result['gaps'].append({'date': day, 'url': listing.url, 'reason': str(error)})
                continue
            covered.add(day)
            checksum = retain(fetch.directory, original.raw)
            text_sha = retain(fetch.directory, '\f'.join(pages).encode())
            result['editions'].append({'edition_url': listing.url, 'original_request_url': original.url,
                                       'date': day, 'number': number, 'edition_sha256': checksum,
                                       'listing_sha256': retain(fetch.directory, listing.raw),
                                       'page_text_sha256': text_sha, 'pages': len(pages),
                                       'reader': 'dated_pdf_archive'})
            for number, text in enumerate(pages, 1):
                if PUBLICATION.search(normalized(text)):
                    result['publications'].append({'url': listing.url, 'date': day, 'page': number,
                                                   'pdf_sha256': checksum, 'page_text_sha256': text_sha,
                                                   'kind': 'page_lead'})
                elif not text.strip():
                    result['gaps'].append({'url': listing.url, 'date': day, 'page': number,
                                           'reason': 'native_pdf_text_missing'})
    result['gaps'].extend({'url': root, 'date': day.isoformat(), 'reason': 'date_absence_unproven'}
                          for day in sorted(days) if day.isoformat() not in covered)
    return result
