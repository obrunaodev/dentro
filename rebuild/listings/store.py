"""Atomic complete-page checkpoints with optimistic cursor fencing."""
import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from rebuild.institutions.source import canonical, digest
from rebuild.listings.protocol import parse, validate_inputs


class StalePage(ValueError):
    """A competing worker already advanced this scan with different evidence."""


def boundary(connection):
    """Require an idle iaia app connection so fetches cannot retain SQL locks."""
    if not isinstance(connection, psycopg.Connection) or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Idle PostgreSQL connection required')
    if connection.info.dbname != 'dentro_iaia' or connection.info.user != 'dentro_iaia_app':
        raise ValueError('iaia application authority required')


def open_scan(connection, source_key, listing_key, inputs, *, route_generation=None):
    """Create or recover one stable source/listing/input-revision scan."""
    boundary(connection)
    validate_inputs(inputs)
    if any(not isinstance(key, str) or not 1 <= len(key) <= 120 for key in (source_key, listing_key)):
        raise ValueError('Bounded source and listing identities required')
    revision = digest(canonical(inputs))
    if route_generation is not None and (type(route_generation) is not int or route_generation < 1):
        raise ValueError('Invalid route generation')
    scan_id = digest(canonical([source_key, listing_key, revision] + ([] if route_generation is None else [route_generation])))
    with connection.transaction():
        route_fence(connection, source_key, listing_key, route_generation, inputs)
        connection.execute('''INSERT INTO public.dentro_iaia_listing_scan
            (scan_id,source_key,listing_key,input_revision,inputs,route_generation) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING''', (scan_id, source_key, listing_key, revision, Jsonb(inputs), route_generation))
        stored = connection.execute('''SELECT source_key,listing_key,input_revision,inputs
            FROM public.dentro_iaia_listing_scan WHERE scan_id=%s''', (scan_id,)).fetchone()
        if stored != (source_key, listing_key, revision, inputs):
            raise ValueError('Scan identity conflict')
    return scan_id


def route_fence(connection, source, listing, generation, inputs):
    """Serialize route changes against commits and reject stale or bypassed bindings."""
    row = connection.execute('''SELECT generation,active_inputs FROM public.dentro_iaia_listing_route
        WHERE source_key=%s AND listing_key=%s FOR UPDATE''', (source, listing)).fetchone()
    if row is None and generation is None:
        return
    # Fresh observations may change scan identity, never the verified URLs or reader protocol.
    route = lambda value: {key: item for key, item in value.items() if key not in ('revision', 'observation')}
    if row is None or row[0] != generation or row[1] is None or route(row[1]) != route(inputs):
        raise StalePage('Listing route changed, revoked or lacks its current binding')


def snapshot(connection, scan_id):
    """Read the next complete-page boundary without retaining a database lock."""
    boundary(connection)
    if not isinstance(scan_id, str) or len(scan_id) != 64:
        raise ValueError('Invalid scan identity')
    with connection.transaction():
        row = connection.execute('''SELECT inputs,next_page,terminal FROM public.dentro_iaia_listing_scan
            WHERE scan_id=%s''', (scan_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown listing scan')
    return row


def commit_page(connection, scan_id, page, raw):
    """Commit complete source bytes, ordered items and cursor in one transaction."""
    inputs, _, _ = snapshot(connection, scan_id)
    items, terminal = parse(raw, inputs, page)
    body_hash, items_hash = digest(raw), digest(canonical(items))
    boundary(connection)
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout = '3s'")
        binding = connection.execute('''SELECT source_key,listing_key,route_generation FROM public.dentro_iaia_listing_scan
            WHERE scan_id=%s''', (scan_id,)).fetchone()
        route_fence(connection, *binding, inputs)
        cursor = connection.execute('''SELECT next_page,terminal,source_key,listing_key FROM public.dentro_iaia_listing_scan
            WHERE scan_id=%s FOR UPDATE''', (scan_id,)).fetchone()
        previous = connection.execute('''SELECT body_digest,items_digest,terminal FROM public.dentro_iaia_listing_page
            WHERE scan_id=%s AND page_number=%s''', (scan_id, page)).fetchone()
        if previous:
            if previous != (body_hash, items_hash, terminal):
                raise StalePage('Committed page differs; restart with a new input revision')
            return {'page': page, 'items': len(items), 'replayed': True, 'terminal': terminal, 'new_versions': 0}
        if cursor[:2] != (page, False):
            raise StalePage('Cursor advanced or page is out of sequence')
        connection.execute('''INSERT INTO public.dentro_iaia_listing_page
            (scan_id,page_number,source_url,body_digest,raw_body,items_digest,item_count,terminal)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
            (scan_id, page, inputs['pages'][page], body_hash, raw, items_hash, len(items), terminal))
        new_versions = 0
        for ordinal, (identity, item) in enumerate(items):
            connection.execute('''INSERT INTO public.dentro_iaia_listing_item
                (scan_id,page_number,ordinal,native_id,item) VALUES (%s,%s,%s,%s,%s)''',
                (scan_id, page, ordinal, identity, Jsonb(item)))
            new_versions += connection.execute('''INSERT INTO public.dentro_iaia_listing_edition_version
                (source_key,listing_key,native_id,item_digest,item,first_scan_id,first_page,first_ordinal)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (cursor[2], cursor[3], identity, digest(canonical(item)), Jsonb(item), scan_id, page, ordinal)).rowcount
        connection.execute('''UPDATE public.dentro_iaia_listing_scan SET next_page=%s,terminal=%s
            WHERE scan_id=%s''', (page + 1, terminal, scan_id))
    return {'page': page, 'items': len(items), 'replayed': False, 'terminal': terminal, 'new_versions': new_versions}
