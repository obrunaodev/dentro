"""Publish only verified S3 bodies with immutable references to existing C authority."""
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.listings.store import StalePage
import re
from rebuild.evidence.source import ATTACHMENT_BATCH_BYTES, _legacy_raw, _load_locked, _resolve_metadata_locked, _verify_first_origin, load_version, resolve_metadata
from rebuild.evidence.storage import MAX_OBJECT, PublicStorage, StorageError


def record_body(connection, bucket, checksum, byte_count):
    """Commit immutable metadata for caller-verified public bytes inside its receipt transaction."""
    expected = (bucket, 'sha256/' + checksum, byte_count, 'application/pdf')
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_public_document_body
        (content_digest,storage_bucket,object_key,byte_count,media_type) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING''', (checksum, *expected)).rowcount
    row = connection.execute('''SELECT storage_bucket,object_key,byte_count,media_type
        FROM public.dentro_iaia_public_document_body WHERE content_digest=%s''', (checksum,)).fetchone()
    if row != expected:
        raise ValueError('Committed public body metadata conflicts with verified bytes')
    return inserted


def _body(connection, storage, attachment):
    return record_body(connection, storage.bucket, attachment.content_digest, len(attachment.raw))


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
    selected = resolve_metadata(connection, source, listing, publication, item_digest)
    if any(item.object_receipt is not None for item in selected.attachments):
        return _promote_object_receipts(connection, storage, selected)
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


def _promote_object_receipts(connection, storage, version):
    allowance = MAX_OBJECT if len(version.attachments) == 1 else ATTACHMENT_BATCH_BYTES
    sizes = []
    used = 0
    for item in version.attachments:
        if item.object_receipt is None:
            raw = _legacy_raw(connection, item.content_digest)
            size = len(raw)
        else:
            bucket, size = item.object_receipt
            if bucket != storage.bucket:
                raise StorageError('Object-backed C receipt belongs to a different public bucket')
        used += size
        if used > allowance:
            raise ValueError('C attachment batch exceeds its source byte budget')
        if item.object_receipt is None:
            proof = storage.ensure(raw)
            if proof['content_digest'] != item.content_digest:
                raise ValueError('Stored body differs from the acquired C digest')
        elif not storage.verify(item.content_digest, size):
            raise StorageError('Object-backed C receipt is unavailable in its configured namespace')
        sizes.append(size)
    identity = (version.source, version.listing, version.publication, version.item_digest)
    bodies, origins = 0, 0
    with connection.transaction():
        if _resolve_metadata_locked(connection, *identity) != version:
            raise StalePage('C evidence changed during public object verification')
        for item, size in zip(version.attachments, sizes):
            bodies += record_body(connection, storage.bucket, item.content_digest, size)
            origins += _origin(connection, version, item)
    return {'publication_id': version.publication, 'item_digest': version.item_digest,
            'attachments': len(version.attachments), 'new_bodies': bodies, 'new_origins': origins,
            'source': version.source, 'listing': version.listing, 'route_generation': version.generation}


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
