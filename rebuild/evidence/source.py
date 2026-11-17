"""Derive D1 authority from existing route-bound C versions and acquired receipts."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re

from rebuild.blind.handoff_transport import validate_hops
from rebuild.institutions.source import canonical, digest, source_url
from rebuild.listings.store import boundary, route_fence, StalePage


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


def validate_identity(source, listing, publication, item_digest):
    """Require bounded C source keys and canonical material-publication digest identities."""
    if any(not isinstance(value, str) or not 1 <= len(value) <= 120 for value in (source, listing)):
        raise ValueError('Bounded C source/listing identity required')
    if any(not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value) for value in (publication, item_digest)):
        raise ValueError('C publication and material digest required')


def _receipt(connection, scan, publication, attachment, policy):
    rows = connection.execute('''SELECT p.page_number,p.discovery_evidence,d.raw_body
        FROM public.dentro_iaia_listing_page p JOIN public.dentro_iaia_institution_document d
          ON d.document_digest=p.body_digest
        WHERE p.scan_id=%s AND p.source_url=%s AND p.body_digest=%s
          AND p.discovery_evidence->'task'->>'document_id'=%s ORDER BY p.page_number''',
        (scan, attachment['url'], attachment['sha256'], publication)).fetchall()
    if not rows:
        raise ValueError('No acquired C receipt backs this attachment')
    page, evidence, body = rows[0]
    receipt, raw = evidence['receipt'], bytes(body)
    validate_hops(receipt, attachment['url'], policy)
    source_url(receipt['url'])
    if (receipt.get('sha256') != attachment['sha256'] or receipt.get('content_type') != 'application/pdf'
            or not 0 < len(raw) <= 3 * 1024 * 1024 or not raw.startswith(b'%PDF-')
            or digest(raw) != attachment['sha256']):
        raise ValueError('C attachment bytes, receipt or acquired digest differs')
    if not isinstance(receipt.get('retrieved_at'), str):
        raise ValueError('C acquisition timestamp required')
    acquired = datetime.fromisoformat(receipt['retrieved_at'])
    if acquired.tzinfo is None or acquired.utcoffset() != timezone.utc.utcoffset(acquired):
        raise ValueError('UTC C acquisition timestamp required')
    return Attachment(attachment['url'], receipt['url'], digest(raw), raw, page, acquired)


def _attachments(connection, scan, publication, item, document, policy):
    entries = item.get('attachments')
    if (item.get('download_status') != 'acquired' or document.get('download_status') != 'acquired'
            or document.get('publication_id') != publication or not isinstance(entries, list)
            or not 1 <= len(entries) <= 32 or not isinstance(document.get('attachments'), list)):
        raise ValueError('Only actual acquired C attachment versions can enter public storage')
    result, seen, size = [], set(), 0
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
        acquired = _receipt(connection, scan, publication, entry, policy)
        size += len(acquired.raw)
        if size > 16 * 1024 * 1024:
            raise ValueError('C attachment batch exceeds its source byte budget')
        result.append(acquired)
    return tuple(result)


def _observation(connection, source, listing, publication, item_digest, historical_scan=None):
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
    if (type(generation) is not int or generation < 1 or inputs.get('adapter') != 'handoff-v1'
            or digest(canonical(inputs)) != revision or digest(canonical([source, listing, revision, generation])) != scan
            or digest(canonical(item)) != item_digest or observed != item or native != publication + ':' + item_digest):
        raise ValueError('C material version or route-bound scan identity differs')
    attachments = _attachments(connection, scan, publication, item, document, inputs['handoff']['policy'])
    return Version(source, listing, publication, item_digest, scan, generation, attachments), inputs


def _load_locked(connection, source, listing, publication, item_digest):
    # C coalesces unchanged material across scans; first_scan_id remains history,
    # so current authority must come from a matching currently enrolled observation.
    version, inputs = _observation(connection, source, listing, publication, item_digest)
    route_fence(connection, source, listing, version.generation, inputs)
    return version


def _verify_first_origin(connection, version, row):
    # This proves the immutable first origin only. It never grants current route
    # authority; promote() has independently fenced the newly resolved Version.
    historical, _ = _observation(connection, version.source, version.listing,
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


def load_version(connection, source, listing, publication, item_digest):
    """Read one current route-fenced C version and validate every acquired source receipt."""
    boundary(connection)
    validate_identity(source, listing, publication, item_digest)
    with connection.transaction():
        return _load_locked(connection, source, listing, publication, item_digest)
