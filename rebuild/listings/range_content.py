"""Inspect a bounded official edition or portal without inventing act identities."""
from collections import deque
from datetime import date
import re
from hashlib import sha256
import shutil
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from rebuild.core.text import normalized
from rebuild.core.urls import canonical_url
from rebuild.core.encoding import digest
from rebuild.transport.http import MAX_RESPONSE, MIB, SourceFailure
from rebuild.transport.bodies import retain
from rebuild.native.adapter import _run


PUBLICATION = re.compile(r'\b(?:concursos?|editais?|edital|processos? seletivos?|homologacao|retificacao|provimento|convocacao)\b')
PORTAL_LIMIT = 12


def _pdf_text(raw, deadline, *, raw_order=False, page=None):
    if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:]:
        raise ValueError('incomplete_pdf_envelope')
    with tempfile.TemporaryDirectory(prefix='dentro-range-pdf-') as folder:
        path = Path(folder) / 'edition.pdf'
        path.write_bytes(raw)
        return _text_from_pdf(path, deadline, raw_order=raw_order, page=page)


def _text_from_pdf(path, deadline, seconds=25, *, raw_order=False, page=None):
    binary = shutil.which('pdftotext')
    if binary is None:
        raise ValueError('native_pdf_tool_unavailable')
    order = '-raw' if raw_order else '-layout'
    if page is not None and (type(page) is not int or not 1 <= page <= 4096):
        raise ValueError('invalid_pdf_page')
    fixed = [] if page is None else ['-f', str(page), '-l', str(page)]
    output, _ = _run([binary, order, '-enc', 'UTF-8', *fixed, str(path), '-'],
                     min(deadline, time.monotonic() + seconds), 16 * MIB)
    return output.decode('utf-8', errors='strict').removesuffix('\f').split('\f')


def _large_pdf_text(raw, path, expected, deadline):
    if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:]:
        raise ValueError('incomplete_pdf_envelope')
    # Full journals can exceed the worker's 64 MiB temporary filesystem.
    if path.is_symlink() or path.stat().st_size != len(raw):
        raise ValueError('retained_publisher_pdf_integrity_mismatch')
    source_digest = sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(MIB), b''):
            source_digest.update(block)
    if source_digest.hexdigest() != expected:
        raise ValueError('retained_publisher_pdf_integrity_mismatch')
    return _text_from_pdf(path, deadline, seconds=55)


def inspect_edition(edition, fetch, store, deadline, decoder):
    """Record the complete page-text evidence and source URL for each screening lead."""
    matches, gaps, evidence = [], [], []
    parts = edition.get('pdf_parts', [edition])
    for part in parts:
        url = part.get('pdf_url')
        if not url:
            gaps.append({'reason': 'edition_pdf_not_listed', 'url': edition['url']})
            continue
        try:
            limit = part.get('pdf_limit', MAX_RESPONSE)
            response = fetch.acquired(url)
            if response is None:
                response = fetch(url, parent=part.get('pdf_parent', edition.get('pdf_parent', edition['url'])),
                                 limit=limit)
            if 'pdf_final_url' in part and (response.url != part['pdf_final_url']
                    or response.headers.get('content-type', '').partition(';')[0].lower() != 'application/pdf'):
                raise ValueError('publisher_pdf_response_mismatch')
            raw = decoder(response.raw, part)
            content = digest(raw)
            if part.get('pdf_size') and part['pdf_size'] != len(raw) or part.get('pdf_sha256') and part['pdf_sha256'] != content:
                raise ValueError('publisher_pdf_integrity_mismatch')
            if limit > MAX_RESPONSE:
                pages = _large_pdf_text(raw, store / content, content, deadline)
            else:
                pages = _pdf_text(raw, deadline)
        except (ValueError, OSError, TimeoutError) as error:
            gaps.append({'reason': str(error)[:240], 'url': url, 'kind': 'edition_body'})
            continue
        text_digest = retain(store, '\f'.join(pages).encode())
        evidence.append({'url': url, 'pdf_sha256': content, 'source_sha256': digest(response.raw),
                         'page_text_sha256': text_digest, 'pages': len(pages)})
        if part.get('pdf_expected_pages') and part['pdf_expected_pages'] != len(pages):
            gaps.append({'reason': 'publisher_native_page_count_mismatch', 'url': url})
        for page, text in enumerate(pages, 1 + part.get('pdf_page_offset', 0)):
            if not text.strip():
                gaps.append({'reason': 'native_pdf_text_missing', 'url': url, 'page': page})
            elif PUBLICATION.search(normalized(text)):
                lead = {'url': url, 'date': edition['date'], 'title': edition['title'],
                        'kind': 'page_lead', 'edition_id': edition.get('id'), 'page': page,
                        'pdf_sha256': content, 'page_text_sha256': text_digest}
                if 'published_on' in edition:
                    lead.update(date_basis=edition['date_basis'], published_on=edition['published_on'])
                matches.append(lead)
    return matches, gaps, evidence


def _portal_links(response, window, hosts):
    from rebuild.listings.range_archive import read_archive_html

    reader = read_archive_html(response)
    parent = response.url
    for row in reader.rows(parent):
        if not row['caption'] or not PUBLICATION.search(normalized(row['caption'])):
            continue
        try:
            url = canonical_url(row['href'], parent)
        except ValueError:
            continue
        if url == parent or urlsplit(url).hostname not in hosts:
            continue
        published = row.get('date')
        if published and window[0] <= date.fromisoformat(published) <= window[1]:
            yield url, {'url': url, 'date': published, 'title': row['caption'][:500], 'listing_url': parent,
                        'provider_id': row.get('provider_id'), 'kind': 'institution_listing'}
        elif not published and not re.search(r'\.pdf(?:[?#]|$)', url, re.I):
            yield url, None


def inspect_portal(root, window, fetch):
    """Explore exact dated rows from a root and preserve the unqualified archive gap."""
    queued, visited = deque([(root, None, 0)]), set()
    matches = {}
    gaps = [{'reason': 'institution_range_coverage_unqualified', 'url': root}]
    while queued and len(visited) < PORTAL_LIMIT:
        url, parent, depth = queued.popleft()
        if url in visited:
            continue
        visited.add(url)
        try:
            response = fetch(url, parent=parent)
            if not response.raw.lstrip().startswith(b'<'):
                raise SourceFailure('unsupported_portal_representation')
            for target, evidence in _portal_links(response, window, fetch.hosts):
                if evidence is not None:
                    matches[(target, evidence['date'])] = evidence
                if depth < 2 and target not in visited and evidence is None and len(queued) < PORTAL_LIMIT:
                    queued.append((target, response.url, depth + 1))
        except ValueError as error:
            gaps.append({'reason': str(error)[:240], 'url': url})
    if queued:
        gaps.append({'reason': 'institution_navigation_budget', 'url': root})
    return {'editions': [], 'publications': list(matches.values()), 'gaps': gaps}
