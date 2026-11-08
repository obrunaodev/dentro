"""Retain and revalidate institution-published authorization quantities."""
from datetime import datetime
import json
import time

from collectors.archive import ArchiveEvidenceUnavailable, read_public_archive
from collectors.sources import LIMIT
from .ingestion_employers import _indexed_employer
from .ingestion_record_context import evidence_context, require_record_context
from .ingestion_routes import RouteChanged
from .ingestion_storage import encode, identifier, identity, transaction
from .ingestion_authorization_quantity import CLAIM_POLICY


def retain_authorization_claims(db, context, inspection):
    """Index cited quantities under the currently verified publisher's organization."""
    if context['publisher']['kind'] != 'institution':
        return
    employer = _indexed_employer(db, context['publisher'])
    if employer is None:
        return
    claims = inspection.get('authorization_quantities', [])
    if not isinstance(claims, list) or len(claims) > 32 or inspection.get('authorization_claim_policy') != CLAIM_POLICY:
        raise ValueError('Invalid bounded authorization quantity claims')
    for claim in claims:
        db.execute('''INSERT INTO authorization_quantity_claims VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(organization_id,reference,source_id,record_key,record_revision,inspection_sha256,passage_sha256)
            DO UPDATE SET payload=excluded.payload,observed_at=excluded.observed_at
            WHERE authorization_quantity_claims.payload<>excluded.payload''', (employer['id'], claim['reference'], context['source_id'],
            context['record_key'], context['record_revision'], inspection['sha256'], claim['passage_sha256'],
            encode(claim), time.time()))


def current_authorization_claims(repo, organization, reference, as_of):
    """Read a bounded snapshot; callers must recheck its dependencies before changing a catalog."""
    identifier(organization)
    if not isinstance(reference, str) or not reference or not isinstance(as_of, datetime) or as_of.tzinfo is None:
        raise ValueError('Invalid authorization claim lookup')
    with repo.connection() as db:
        digest = repo._json_field(db, 'inspection.payload', 'sha256')
        rows = db.execute('''SELECT claim.* FROM authorization_quantity_claims claim
            JOIN discovery_records record ON record.source_id=claim.source_id AND record.record_key=claim.record_key
                AND record.revision=claim.record_revision
            JOIN ingestion_inspection_evidence inspection ON inspection.source_id=claim.source_id
                AND inspection.record_key=claim.record_key AND inspection.record_revision=claim.record_revision
            WHERE ''' + digest + '''=claim.inspection_sha256 AND inspection.state IN ('verified','incomplete')
                AND claim.organization_id=? AND claim.reference=? AND claim.observed_at<=?
            ORDER BY claim.source_id,claim.record_key,claim.record_revision,claim.passage_sha256 LIMIT 33''',
            (organization, reference, as_of.timestamp())).fetchall()
    if len(rows) > 32:
        return {'state': 'incomplete', 'claims': []}
    result = []
    for row in rows:
        item = _current_claim(repo, dict(row), organization)
        if item is not None:
            result.append(item)
    return {'state': 'available' if result else 'unavailable', 'claims': result}


def _current_claim(repo, row, organization):
    try:
        context = evidence_context(repo, row['source_id'], row['record_key'], row['record_revision'], read_only=True)
        with transaction(repo) as db:
            require_record_context(db, context)
            employer = _indexed_employer(db, context['publisher'])
            inspected = db.execute('''SELECT state,payload FROM ingestion_inspection_evidence
                WHERE source_id=? AND record_key=? AND record_revision=?''',
                (row['source_id'], row['record_key'], row['record_revision'])).fetchone()
            if context['publisher']['kind'] != 'institution' or employer is None or employer['id'] != organization or inspected is None:
                return None
            payload = json.loads(inspected['payload'])
            claim = json.loads(row['payload'])
            from .ingestion_encoding_context import current_inspection
            if (inspected['state'] not in ('verified', 'incomplete') or payload.get('sha256') != row['inspection_sha256']
                    or payload.get('reader_revision') != context['reader_revision']
                    or payload.get('definition_hash') != identity(context['definition'])
                    or payload.get('url') != context['record']['url'] or not current_inspection(payload)
                    or payload.get('authorization_claim_policy') != CLAIM_POLICY
                    or claim not in payload.get('authorization_quantities', [])):
                return None
        _, body = read_public_archive(payload['archive_key'], payload['sha256'], LIMIT)
        from collectors.html_encoding import validate_encoding_evidence
        validate_encoding_evidence(body, payload['encoding_evidence'])
        return {'quantity': claim, 'source_id': row['source_id'], 'record_key': row['record_key'],
                'record_revision': row['record_revision'], 'source_url': payload['url'],
                'organization_id': organization, 'inspection_sha256': row['inspection_sha256'],
                'inspection_fingerprint': identity(payload), 'observed_at': row['observed_at']}
    except (ArchiveEvidenceUnavailable, OSError, RouteChanged, ValueError, KeyError):
        return None


def require_authorization_claim_current(db, context, claim, as_of):
    """Fence a previously read claim inside the transaction that consumes its evidence."""
    if (not isinstance(context, dict) or not isinstance(claim, dict) or not isinstance(as_of, datetime)
            or as_of.tzinfo is None or not isinstance(claim.get('quantity'), dict)):
        raise ValueError('Invalid authorization claim dependency')
    required = ('source_id', 'record_key', 'record_revision', 'organization_id', 'inspection_sha256',
                'inspection_fingerprint', 'source_url', 'observed_at')
    if (any(key not in claim for key in required) or not {'reference', 'passage_sha256'} <= claim['quantity'].keys()
            or type(claim['record_revision']) is not int or type(claim['observed_at']) not in (int, float)):
        raise ValueError('Invalid authorization claim dependency')
    if any(context.get(key) != claim.get(key) for key in ('source_id', 'record_key', 'record_revision')):
        raise RouteChanged('Authorization claim record changed')
    require_record_context(db, context)
    employer = _indexed_employer(db, context['publisher'])
    if context['publisher']['kind'] != 'institution' or employer is None or employer['id'] != claim['organization_id']:
        raise RouteChanged('Authorization claim institution changed')
    suffix = ' FOR SHARE' if hasattr(db, 'raw') else ''
    row = db.execute('''SELECT inspection.state,inspection.payload,claim.payload AS quantity,claim.observed_at
        FROM authorization_quantity_claims claim JOIN ingestion_inspection_evidence inspection
          ON inspection.source_id=claim.source_id AND inspection.record_key=claim.record_key
          AND inspection.record_revision=claim.record_revision
        WHERE claim.organization_id=? AND claim.reference=? AND claim.source_id=? AND claim.record_key=?
          AND claim.record_revision=? AND claim.inspection_sha256=? AND claim.passage_sha256=?''' + suffix,
        (claim['organization_id'], claim['quantity']['reference'], claim['source_id'], claim['record_key'],
         claim['record_revision'], claim['inspection_sha256'], claim['quantity']['passage_sha256'])).fetchone()
    if row is None or row['state'] not in ('verified', 'incomplete') or row['observed_at'] > as_of.timestamp():
        raise RouteChanged('Authorization claim is no longer current')
    payload = json.loads(row['payload'])
    if (identity(payload) != claim['inspection_fingerprint'] or json.loads(row['quantity']) != claim['quantity']
            or payload.get('sha256') != claim['inspection_sha256'] or payload.get('url') != claim['source_url']
            or payload.get('authorization_claim_policy') != CLAIM_POLICY
            or row['observed_at'] != claim['observed_at'] or claim['quantity'] not in payload.get('authorization_quantities', [])):
        raise RouteChanged('Authorization claim inspection changed')
