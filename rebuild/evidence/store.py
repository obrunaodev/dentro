"""Publish only verified S3 bodies with immutable references to existing C authority."""
from rebuild.institutions.source import canonical, digest
from rebuild.listings.store import boundary, StalePage
import re
from .source import _load_locked, _verify_first_origin, load_version
from .storage import PublicStorage, StorageError


def _body(connection, storage, attachment):
    expected = (storage.bucket, 'sha256/' + attachment.content_digest, len(attachment.raw), 'application/pdf')
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_public_document_body
        (content_digest,storage_bucket,object_key,byte_count,media_type) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING''', (attachment.content_digest, *expected)).rowcount
    row = connection.execute('''SELECT storage_bucket,object_key,byte_count,media_type
        FROM public.dentro_iaia_public_document_body WHERE content_digest=%s''', (attachment.content_digest,)).fetchone()
    if row != expected:
        raise ValueError('Committed public body metadata conflicts with verified bytes')
    return inserted


def _origin(connection, version, attachment):
    identity = [version.source, version.listing, version.publication, version.item_digest,
                attachment.source_url, attachment.content_digest]
    origin = digest(canonical(identity))
    expected = (*identity[:4], attachment.source_url, attachment.final_url, attachment.content_digest,
                version.scan_id, attachment.receipt_page, version.generation, attachment.acquired_at)
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_public_document_origin
        (origin_id,source_key,listing_key,publication_id,item_digest,source_url,final_url,content_digest,
         receipt_scan_id,receipt_page,route_generation,acquired_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''', (origin, *expected)).rowcount
    row = connection.execute('''SELECT source_key,listing_key,publication_id,item_digest,source_url,final_url,
        content_digest,receipt_scan_id,receipt_page,route_generation,acquired_at
        FROM public.dentro_iaia_public_document_origin WHERE origin_id=%s''', (origin,)).fetchone()
    if row != expected:
        if inserted or row is None:
            raise ValueError('Immutable public origin conflicts with its C receipt')
        _verify_first_origin(connection, version, row)
    return inserted


def promote(connection, storage, source, listing, publication, item_digest):
    """Verify public bytes outside SQL locks, then recheck C authority and commit pointers."""
    boundary(connection)
    if not isinstance(storage, PublicStorage):
        raise ValueError('Configured public-only storage client required')
    version = load_version(connection, source, listing, publication, item_digest)
    for attachment in version.attachments:
        stored = storage.ensure(attachment.raw)
        if stored['content_digest'] != attachment.content_digest:
            raise ValueError('Stored body differs from the acquired C digest')
    bodies, origins = 0, 0
    with connection.transaction():
        current = _load_locked(connection, source, listing, publication, item_digest)
        if current != version:
            raise StalePage('C evidence changed during public object verification')
        for attachment in version.attachments:
            bodies += _body(connection, storage, attachment)
            origins += _origin(connection, version, attachment)
    return {'publication_id': publication, 'item_digest': item_digest,
            'attachments': len(version.attachments), 'new_bodies': bodies, 'new_origins': origins,
            'source': source, 'listing': listing, 'route_generation': version.generation}


def read_body(connection, storage, checksum):
    """Read a committed public body through its configured bucket and rehash actual S3 bytes."""
    boundary(connection)
    if not isinstance(storage, PublicStorage) or not isinstance(checksum, str) or not re.fullmatch(r'[a-f0-9]{64}', checksum):
        raise ValueError('Configured public storage and content digest required')
    with connection.transaction():
        row = connection.execute('''SELECT storage_bucket,object_key,byte_count,media_type
            FROM public.dentro_iaia_public_document_body WHERE content_digest=%s''', (checksum,)).fetchone()
    if row is None or row[:2] != (storage.bucket, 'sha256/' + checksum) or row[3] != 'application/pdf':
        raise ValueError('No committed body exists in this configured public namespace')
    raw = storage.read(checksum)
    if raw is None or len(raw) != row[2] or not raw.startswith(b'%PDF-'):
        raise StorageError('Committed public body is unavailable or differs from its verified metadata')
    return raw
