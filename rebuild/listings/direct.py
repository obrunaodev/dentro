"""Acquire one reviewed direct PDF through the existing route and C evidence ledgers."""
import time
from psycopg.types.json import Jsonb

from rebuild.events.transport import fetch
from rebuild.core.encoding import canonical, digest
from rebuild.listings.direct_authority import authority, validate_receipt
from rebuild.institutions.sync import boundary
from rebuild.listings.store import StalePage, open_scan, route_fence, snapshot


def material(inputs):
    """Separate stable publication/body identity from current qualification and route provenance."""
    policy = inputs['direct']['policy']
    issuer, rel, reader = (policy[key] for key in ('institution', 'relationship', 'reader'))
    publication = digest(canonical([issuer['institution_id'], rel['publisher_key'], reader['source_url'],
                                   reader['publication_date'], reader['section'], reader['page'], reader['act_identifier'], reader['act_date']]))
    return {'publication_id': publication, 'official_url': reader['source_url'], 'title': reader['act_identifier'],
            'publication_date': reader['publication_date'], 'provider_namespace': 'qualified-direct-pdf',
            'provider_id': rel['publisher_key'], 'download_status': 'acquired', 'access_status': 'public',
            'acquisition_kind': 'reviewed_direct_acquisition',
            'attachments': [{'url': reader['source_url'], 'sha256': reader['page_digest'], 'status': 'acquired'}]}


def _commit(connection, scan, source, listing, generation, inputs, receipt):
    item = material(inputs)
    checksum, publication = digest(canonical(item)), item['publication_id']
    retained = {key: value for key, value in receipt.items() if key != 'raw'}
    evidence = {'task': {'document_id': publication, 'kind': 'reviewed_direct_acquisition'},
                'qualification_id': inputs['direct']['qualification_id'], 'receipt': retained}
    with connection.transaction():
        authority(connection, inputs)
        route_fence(connection, source, listing, generation, inputs)
        cursor = connection.execute('SELECT next_page,terminal FROM public.dentro_iaia_listing_scan WHERE scan_id=%s FOR UPDATE', (scan,)).fetchone()
        if cursor == (1, True):
            return {'page': 0, 'items': 1, 'replayed': True, 'new_versions': 0}
        if cursor != (0, False):
            raise StalePage('Direct acquisition cursor differs')
        connection.execute('''INSERT INTO public.dentro_iaia_institution_document(document_digest,raw_body)
            VALUES (%s,%s) ON CONFLICT DO NOTHING''', (receipt['sha256'], receipt['raw']))
        connection.execute('''INSERT INTO public.dentro_iaia_listing_page
            (scan_id,page_number,source_url,body_digest,raw_body,items_digest,item_count,terminal,discovery_evidence)
            VALUES (%s,0,%s,%s,NULL,%s,1,true,%s)''', (scan, receipt['requested_url'], receipt['sha256'], checksum, Jsonb(evidence)))
        connection.execute('''INSERT INTO public.dentro_iaia_discovery_candidate(scan_id,publication_id,document)
            VALUES (%s,%s,%s)''', (scan, publication, Jsonb(item)))
        connection.execute('''INSERT INTO public.dentro_iaia_listing_item(scan_id,page_number,ordinal,native_id,item)
            VALUES (%s,0,0,%s,%s)''', (scan, publication + ':' + checksum, Jsonb(item)))
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_listing_edition_version
            (source_key,listing_key,native_id,item_digest,item,first_scan_id,first_page,first_ordinal)
            VALUES (%s,%s,%s,%s,%s,%s,0,0) ON CONFLICT DO NOTHING''', (source, listing, publication, checksum, Jsonb(item), scan)).rowcount
        connection.execute('UPDATE public.dentro_iaia_listing_scan SET next_page=1,terminal=true WHERE scan_id=%s', (scan,))
    return {'page': 0, 'items': 1, 'replayed': False, 'new_versions': inserted}


def run(connection, source, listing, inputs, *, route_generation, seconds=60, fetcher=fetch):
    """Acquire only a current exact qualified PDF, with idempotent atomic C checkpoints."""
    boundary(connection)
    if (type(route_generation) is not int or route_generation < 1 or not callable(fetcher)
            or type(seconds) is not int or not 1 <= seconds <= 150):
        raise ValueError('Enrolled direct route and fetch boundary required')
    deadline = time.monotonic() + seconds
    with connection.transaction():
        authority(connection, inputs)
        route_fence(connection, source, listing, route_generation, inputs)
    scan = open_scan(connection, source, listing, inputs, route_generation=route_generation)
    _, page, terminal = snapshot(connection, scan)
    if terminal:
        return {'scan_id': scan, 'next_page': page, 'terminal': True, 'pages': []}
    url = inputs['pages'][0]
    receipt = fetcher(url, [url], deadline, max_bytes=3 * 1024 * 1024)
    raw = receipt.get('raw') if type(receipt) is dict else None
    validate_receipt(receipt, inputs['direct'], raw)
    if raw is None or time.monotonic() > deadline:
        raise ValueError('Direct acquisition lacked bytes or exceeded its deadline')
    result = _commit(connection, scan, source, listing, route_generation, inputs, receipt)
    return {'scan_id': scan, 'next_page': 1, 'terminal': True, 'pages': [result]}
