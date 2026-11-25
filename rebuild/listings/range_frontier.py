"""Resume one archive observation from its last verified listing page."""

import json
from dataclasses import dataclass
from time import monotonic

from rebuild.institutions.source import canonical, digest
from rebuild.listings.range_http import retain
from rebuild.listings.store import boundary


_TABLE = 'public.dentro_iaia_archive_listing_page'
_WHERE = 'WHERE run_id=%s AND root_id=%s AND publication_day=%s'
_MORE = 'sigpub_more_listing_pages'


@dataclass
class _Slice:
    # Keep the same transport across page commits so byte, request and time budgets cover the whole slice.
    page: int
    fetch: object = None


def _save(connection, key, directory, number, terminal, payload):
    # The digest is committed only after the immutable receipt and its originals exist on disk.
    fingerprint = retain(directory, canonical(payload))
    with connection.transaction():
        connection.execute(f'''INSERT INTO {_TABLE}
            (run_id,root_id,publication_day,page_number,terminal,receipt_digest)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (*key, number, terminal, fingerprint))
        # A competing worker may have seen another version. Follow the first durable decision.
        return connection.execute(f'SELECT terminal FROM {_TABLE} {_WHERE} AND page_number=%s',
                                  (*key, number)).fetchone()[0]


def _joined(connection, key, directory, *, tail=None, before=None):
    rows = connection.execute(f'''SELECT page_number,receipt_digest FROM {_TABLE} {_WHERE}
        AND (%s::integer IS NULL OR page_number < %s) ORDER BY page_number''', (*key, before, before)).fetchall()
    if not rows:
        return tail
    pages, requests, gaps, originals, publications = [], [], [], {}, {}

    def collect(page):
        coverage = page.get('archive_coverage', ())
        if coverage:
            pages.extend(coverage[0]['pages'])
        requests.extend(page['requests'])
        gaps.extend(gap for gap in page['gaps'] if gap['reason'] != _MORE)
        for key, items in (('original_documents', originals), ('publications', publications)):
            for item in page.get(key, ()):
                items.setdefault((item['url'], item['document_sha256']), item)

    for expected, (number, fingerprint) in enumerate(rows, 1):
        raw = (directory / fingerprint).read_bytes()
        if number != expected or digest(raw) != fingerprint:
            raise RuntimeError('Archive page receipts no longer form a verified prefix')
        last = json.loads(raw)
        collect(last)
    if tail is not None:
        collect(tail)
        last = tail
    coverage = last.get('archive_coverage') or [{}]
    successor = coverage[0].get('next_page', len(rows) + 1)
    return {**last, 'requests': requests, 'publications': list(publications.values()), 'gaps': gaps,
            'original_documents': list(originals.values()), 'state': 'partial' if gaps else 'checked',
            'archive_coverage': [{'date': key[-1].isoformat(), 'pages': pages, 'next_page': successor}]}


def advance(connection, run_id, root_id, day, directory, read, deadline, *, retry):
    """Stage five pages per slice with separate immutable progress for an actual acquisition retry."""
    boundary(connection)
    # The second attempt can reuse the first attempt's verified HTTP bytes while repairing failed originals.
    key = digest(canonical(['range-pages', run_id, 2 if retry else 1])), root_id, day
    last = connection.execute(f'SELECT page_number,terminal FROM {_TABLE} {_WHERE} '
                              'ORDER BY page_number DESC LIMIT 1', key).fetchone()
    if last and last[1]:
        return _joined(connection, key, directory)
    first = last[0] + 1 if last else 1
    session = _Slice(first)
    for number in range(first, first + 5):
        if monotonic() >= deadline:
            break
        session.page = number
        page = read(listing_session=session)
        errors = {gap['reason'] for gap in page['gaps']} - {_MORE}
        if number > first and errors == {'scope_budget_exhausted'}:
            break
        archive = page.get('archive_coverage', [])
        if not archive or not archive[0]['pages']:
            return _joined(connection, key, directory, tail=page, before=number)
        coverage, = archive
        if len(coverage['pages']) != 1 or coverage['next_page'] not in (None, number + 1):
            raise ValueError('Archive page did not prove its exact continuation')
        terminal = coverage['next_page'] is None
        if number == 1 and terminal:
            return page
        if _save(connection, key, directory, number, terminal, page):
            return _joined(connection, key, directory)
    return None
