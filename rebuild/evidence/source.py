"""Derive D1 authority from existing route-bound C versions and acquired receipts."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re

from rebuild.blind.handoff_transport import validate_hops
from rebuild.core.encoding import canonical, digest
from rebuild.core.urls import source_url
from rebuild.institutions.sync import boundary
from rebuild.listings.store import StalePage, route_fence
from rebuild.evidence.storage import MAX_OBJECT, PublicStorage, StorageError

ATTACHMENT_BATCH_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class Attachment:
    """An immutable acquired PDF proof read from C, including its existing receipt pointer."""
    source_url: str
    final_url: str
    content_digest: str
    raw: bytes
    receipt_page: int
    acquired_at: datetime


@dataclass(frozen=True)
class Version:
    """A source publication revision and route binding with its independently hashed bodies."""
    source: str
    listing: str
    publication: str
    item_digest: str
    scan_id: str
    generation: int
    attachments: tuple


@dataclass(frozen=True)
class AttachmentMetadata:
    """A current acquired receipt binding without loading or verifying its PDF bytes."""
    source_url: str
    final_url: str
    content_digest: str
    receipt_page: int
    acquired_at: datetime
    object_receipt: tuple[str, int] | None = None


@dataclass(frozen=True)
class VersionMetadata:
    """An immutable current C observation/route binding containing no document bodies."""
    source: str
    listing: str
    publication: str
    item_digest: str
    scan_id: str
    generation: int
    attachments: tuple

    @property
    def binding_digest(self):
        """Hash the exact small observation, route and acquired-receipt identity."""
        attachments = [[item.source_url, item.final_url, item.content_digest, item.receipt_page, item.acquired_at.isoformat()]
                       + ([] if item.object_receipt is None else [item.object_receipt]) for item in self.attachments]
        return digest(canonical([self.source, self.listing, self.publication, self.item_digest,
                                 self.scan_id, self.generation, attachments]))


def validate_identity(source, listing, publication, item_digest):
    """Require bounded C source keys and canonical material-publication digest identities."""
    if any(not isinstance(value, str) or not 1 <= len(value) <= 120 for value in (source, listing)):
        raise ValueError('Bounded C source/listing identity required')
    if any(not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value) for value in (publication, item_digest)):
        raise ValueError('C publication and material digest required')


def _receipt_metadata(connection, scan, publication, attachment, policy):
    rows = connection.execute('''SELECT p.page_number,p.discovery_evidence,b.storage_bucket,b.byte_count,b.object_key
        FROM public.dentro_iaia_listing_page p LEFT JOIN public.dentro_iaia_institution_document d
          ON d.document_digest=p.body_digest AND p.public_body_digest IS NULL
        LEFT JOIN public.dentro_iaia_public_document_body b ON b.content_digest=p.public_body_digest
        WHERE p.scan_id=%s AND p.source_url=%s AND p.body_digest=%s
          AND (d.document_digest IS NOT NULL OR b.content_digest IS NOT NULL)
          AND p.discovery_evidence->'task'->>'document_id'=%s ORDER BY p.page_number''',
        (scan, attachment['url'], attachment['sha256'], publication)).fetchall()
    if not rows:
        raise ValueError('No acquired C receipt backs this attachment')
    page, evidence, bucket, size, key = rows[0]
    receipt = evidence['receipt']
    if 'qualification_id' in policy:
        from rebuild.listings.direct_authority import validate_receipt
        if (evidence.get('qualification_id') != policy['qualification_id']
                or evidence.get('task', {}).get('kind') != 'reviewed_direct_acquisition'):
            raise ValueError('Direct receipt belongs to a different qualification or acquisition kind')
        validate_receipt(receipt, policy)
    else:
        validate_hops(receipt, attachment['url'], policy)
    source_url(receipt['url'])
    if receipt.get('sha256') != attachment['sha256'] or receipt.get('content_type') != 'application/pdf':
        raise ValueError('C attachment receipt or acquired digest differs')
    if not isinstance(receipt.get('retrieved_at'), str):
        raise ValueError('C acquisition timestamp required')
    acquired = datetime.fromisoformat(receipt['retrieved_at'])
    if acquired.tzinfo is None or acquired.utcoffset() != timezone.utc.utcoffset(acquired):
        raise ValueError('UTC C acquisition timestamp required')
    if bucket is not None and (key != 'sha256/' + attachment['sha256'] or type(receipt.get('public_body_bytes')) is not int
                               or receipt['public_body_bytes'] != size or not 1 <= size <= MAX_OBJECT):
        raise ValueError('Object-backed C receipt differs from committed public body metadata')
    obj = None if bucket is None else (bucket, size)
    return AttachmentMetadata(attachment['url'], receipt['url'], attachment['sha256'], page, acquired, obj)


def _receipt(connection, scan, publication, attachment, policy):
    metadata = _receipt_metadata(connection, scan, publication, attachment, policy)
    raw = _legacy_raw(connection, metadata.content_digest)
    return Attachment(metadata.source_url, metadata.final_url, metadata.content_digest, raw, metadata.receipt_page, metadata.acquired_at)


def _legacy_raw(connection, checksum):
    row = connection.execute('''SELECT raw_body FROM public.dentro_iaia_institution_document
        WHERE document_digest=%s''', (checksum,)).fetchone()
    if row is None:
        raise ValueError('C attachment body is unavailable')
    raw = bytes(row[0])
    if not 0 < len(raw) <= 3 * 1024 * 1024 or not raw.startswith(b'%PDF-') or digest(raw) != checksum:
        raise ValueError('C attachment bytes, receipt or acquired digest differs')
    return raw


def _attachment_entries(publication, item, document):
    entries = item.get('attachments')
    if (item.get('download_status') != 'acquired' or document.get('download_status') != 'acquired'
            or document.get('publication_id') != publication or not isinstance(entries, list)
            or not 1 <= len(entries) <= 32 or not isinstance(document.get('attachments'), list)):
        raise ValueError('Only actual acquired C attachment versions can enter public storage')
    seen = set()
    for entry in entries:
        if (type(entry) is not dict or set(entry) != {'url', 'sha256', 'status'} or entry['status'] != 'acquired'
                or not isinstance(entry['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', entry['sha256'])
                or entry not in document['attachments']):
            raise ValueError('C acquired attachment shape or candidate association differs')
        source_url(entry['url'])
        key = (entry['url'], entry['sha256'])
        if key in seen:
            raise ValueError('Duplicate C attachment identity')
        seen.add(key)
    return entries


def _attachments(connection, scan, publication, item, document, policy):
    result, size = [], 0
    for entry in _attachment_entries(publication, item, document):
        acquired = _receipt(connection, scan, publication, entry, policy)
        size += len(acquired.raw)
        if size > ATTACHMENT_BATCH_BYTES:
            raise ValueError('C attachment batch exceeds its source byte budget')
        result.append(acquired)
    return tuple(result)


def _observation_record(connection, source, listing, publication, item_digest, historical_scan=None):
    row = connection.execute('''SELECT v.item,s.scan_id,s.route_generation,s.inputs,s.input_revision,
        i.item,i.native_id,d.document FROM public.dentro_iaia_listing_edition_version v
        JOIN public.dentro_iaia_listing_scan s ON s.source_key=v.source_key AND s.listing_key=v.listing_key
        JOIN public.dentro_iaia_listing_item i ON i.scan_id=s.scan_id
          AND i.native_id=v.native_id || ':' || v.item_digest AND i.item=v.item
        JOIN public.dentro_iaia_discovery_candidate d ON d.scan_id=s.scan_id AND d.publication_id=v.native_id
        JOIN public.dentro_iaia_listing_route r ON r.source_key=v.source_key AND r.listing_key=v.listing_key
        WHERE v.source_key=%s AND v.listing_key=%s AND v.native_id=%s AND v.item_digest=%s
          AND ((%s::text IS NULL AND s.route_generation=r.generation AND r.active_inputs IS NOT NULL)
               OR s.scan_id=%s) ORDER BY s.created_at,s.scan_id LIMIT 1''',
        (source, listing, publication, item_digest, historical_scan, historical_scan)).fetchone()
    if row is None:
        raise StalePage('No matching acquired C observation exists for this route binding')
    item, scan, generation, inputs, revision, observed, native, document = row
    if (type(generation) is not int or generation < 1 or inputs.get('adapter') not in ('handoff-v1', 'qualified-direct-pdf-v1')
            or digest(canonical(inputs)) != revision or digest(canonical([source, listing, revision, generation])) != scan
            or digest(canonical(item)) != item_digest or observed != item or native != publication + ':' + item_digest):
        raise ValueError('C material version or route-bound scan identity differs')
    if inputs['adapter'] == 'qualified-direct-pdf-v1':
        from rebuild.listings.direct_authority import authority
        from rebuild.listings.direct import material
        authority(connection, inputs, historical=True)
        if item != material(inputs) or document != item:
            raise ValueError('Direct acquired material differs from its C2 source binding')
    return item, scan, generation, inputs, document


def _observation(connection, source, listing, publication, item_digest, historical_scan=None):
    item, scan, generation, inputs, document = _observation_record(connection, source, listing, publication, item_digest, historical_scan)
    policy = inputs['direct'] if inputs['adapter'] == 'qualified-direct-pdf-v1' else inputs['handoff']['policy']
    attachments = _attachments(connection, scan, publication, item, document, policy)
    return Version(source, listing, publication, item_digest, scan, generation, attachments), inputs


def _load_locked(connection, source, listing, publication, item_digest):
    # C coalesces unchanged material across scans; first_scan_id remains history,
    # so current authority must come from a matching currently enrolled observation.
    version, inputs = _observation(connection, source, listing, publication, item_digest)
    if inputs['adapter'] == 'qualified-direct-pdf-v1':
        from rebuild.listings.direct_authority import authority
        authority(connection, inputs)
    route_fence(connection, source, listing, version.generation, inputs)
    return version


def _metadata_observation(connection, source, listing, publication, item_digest, historical_scan=None):
    item, scan, generation, inputs, document = _observation_record(connection, source, listing, publication, item_digest, historical_scan)
    entries = _attachment_entries(publication, item, document)
    policy = inputs['direct'] if inputs['adapter'] == 'qualified-direct-pdf-v1' else inputs['handoff']['policy']
    attachments = tuple(_receipt_metadata(connection, scan, publication, entry, policy) for entry in entries)
    return VersionMetadata(source, listing, publication, item_digest, scan, generation, attachments), inputs


def _resolve_metadata_locked(connection, source, listing, publication, item_digest):
    version, inputs = _metadata_observation(connection, source, listing, publication, item_digest)
    if inputs['adapter'] == 'qualified-direct-pdf-v1':
        from rebuild.listings.direct_authority import authority
        authority(connection, inputs)
    route_fence(connection, source, listing, version.generation, inputs)
    return version


def _verify_first_origin(connection, version, row):
    # This proves the immutable first origin only. It never grants current route
    # authority; promote() has independently fenced the newly resolved Version.
    # Current complete body verification precedes these locks; immutable first
    # origin needs its exact historical receipt fields, not another PDF rehash.
    historical, _ = _metadata_observation(connection, version.source, version.listing,
                                  version.publication, version.item_digest, historical_scan=row[7])
    matches = [attachment for attachment in historical.attachments
               if (attachment.source_url, attachment.content_digest) == (row[4], row[6])]
    if len(matches) != 1:
        raise ValueError('Stored first origin lacks its historical acquired receipt')
    attachment = matches[0]
    expected = (historical.source, historical.listing, historical.publication, historical.item_digest,
                attachment.source_url, attachment.final_url, attachment.content_digest,
                historical.scan_id, attachment.receipt_page, historical.generation, attachment.acquired_at)
    if row != expected:
        raise ValueError('Immutable first origin differs from its retained C receipt')


def load_version(connection, source, listing, publication, item_digest, *, storage=None):
    """Read one current route-fenced C version and validate every acquired source receipt."""
    boundary(connection)
    validate_identity(source, listing, publication, item_digest)
    if storage is not None:
        if not isinstance(storage, PublicStorage):
            raise ValueError('Configured public-only PDF storage required')
        return _load_object_version(connection, storage, source, listing, publication, item_digest)
    with connection.transaction():
        return _load_locked(connection, source, listing, publication, item_digest)


def _load_object_version(connection, storage, source, listing, publication, item_digest):
    version = resolve_metadata(connection, source, listing, publication, item_digest)
    allowance = MAX_OBJECT if len(version.attachments) == 1 else ATTACHMENT_BATCH_BYTES
    attachments, size = [], 0
    for item in version.attachments:
        if item.object_receipt is None:
            raw = _legacy_raw(connection, item.content_digest)
        else:
            if item.object_receipt[0] != storage.bucket:
                raise StorageError('Acquired PDF belongs to a different public bucket')
            if size + item.object_receipt[1] > allowance:
                raise ValueError('C attachment batch exceeds its source byte budget')
            raw = storage.read(item.content_digest)
            if raw is None or len(raw) != item.object_receipt[1] or not raw.startswith(b'%PDF-'):
                raise StorageError('Acquired public PDF is unavailable or its length differs')
        size += len(raw)
        if size > allowance:
            raise ValueError('C attachment batch exceeds its source byte budget')
        attachments.append(Attachment(item.source_url, item.final_url, item.content_digest, raw, item.receipt_page, item.acquired_at))
    if resolve_metadata(connection, source, listing, publication, item_digest) != version:
        raise StalePage('C evidence changed during public object read')
    return Version(source, listing, publication, item_digest, version.scan_id, version.generation, tuple(attachments))


def resolve_metadata(connection, source, listing, publication, item_digest):
    """Resolve current observation/receipt authority without loading or rehashing PDF bytes."""
    boundary(connection)
    validate_identity(source, listing, publication, item_digest)
    with connection.transaction():
        return _resolve_metadata_locked(connection, source, listing, publication, item_digest)
