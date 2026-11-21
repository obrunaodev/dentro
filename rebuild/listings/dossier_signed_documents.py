"""Enroll exact PDFs already cited by a current signed dossier revision."""

import argparse
import json
from pathlib import Path
from time import monotonic
from uuid import UUID

from rebuild.catalog import lifecycle_wire, wire
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.institutions.source import digest
from rebuild.listings.dossier_event_discovery import EventFetch
from rebuild.listings.dossier_inventory import _persist
from rebuild.events.lifecycle_document_scope import is_amendment, is_opening
from rebuild.evidence.spool import MAX_PUBLIC_PDF_BYTES, MAX_REVIEWED_PDF_BYTES


class NonPdfSignedDocument(ValueError):
    """Identify a verified signed representation whose bytes are outside the PDF lane."""


def documents(snapshot):
    """Read the opening and amendments already bound to this contest by signed intake."""
    return [act for act in snapshot['acts'] if is_opening(act) or is_amendment(act)]


def current(connection, contest, *, lock=False):
    """Check that the accepted revision, outbox and work generation agree."""
    fence = ' FOR UPDATE OF q' if lock else ''
    row = connection.execute('''SELECT q.generation,s.snapshot,o.envelope,o.envelope_digest
        FROM public.dentro_iaia_dossier_queue q
        JOIN public.dentro_iaia_official_act_snapshot s
          ON (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
        JOIN public.dentro_iaia_official_act_outbox o ON (o.contest_id,o.revision)=(s.contest_id,s.revision)
        WHERE q.contest_id=%s AND NOT EXISTS (
            SELECT 1 FROM public.dentro_iaia_official_act_snapshot newer
            WHERE newer.contest_id=q.contest_id AND newer.revision>s.revision)''' + fence, (contest,)).fetchone()
    if row is None:
        raise ValueError('No current signed dossier revision')
    generation, snapshot, envelope, fingerprint = row
    lifecycle_wire.validate_envelope(envelope)
    if wire.digest(envelope) != fingerprint or lifecycle_wire.public_snapshot(snapshot) != envelope['payload']:
        raise ValueError('Dossier does not match the signed lifecycle packet')
    return generation, snapshot


def _enroll(connection, contest, before, source, size):
    with connection.transaction():
        if current(connection, contest, lock=True) != before:
            raise ValueError('Dossier changed during acquisition')
        checksum = source['document_digest']
        connection.execute('''INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,%s) ON CONFLICT DO NOTHING''',
                           (checksum, size))
        # The signed snapshot supplies the exact URL and digest; repeated enrollment coalesces.
        connection.execute('''INSERT INTO public.dentro_iaia_dossier_inventory_origin VALUES (%s,%s,1,%s,%s)
            ON CONFLICT DO NOTHING''', (contest, before[0], source['url'], checksum))
        connection.execute('''INSERT INTO public.dentro_iaia_dossier_extraction_document (content_digest,format)
            VALUES (%s,'pdf') ON CONFLICT DO NOTHING''', (checksum,))


def enroll(connection, contest, storage, artifacts, *, network=None, seconds=150, generation_expected=None):
    """Verify exact PDF bytes before giving them to the regular CPU extraction queue."""
    before = current(connection, contest)
    if generation_expected is not None and before[0] != generation_expected:
        raise ValueError('Dossier changed before acquisition')
    deadline = monotonic() + seconds
    for act in documents(before[1]):
        source = act['source']
        checksum = source['document_digest']
        if connection.execute('''SELECT 1 FROM public.dentro_iaia_dossier_inventory_origin
            WHERE (contest_id,generation,source_url,content_digest)=(%s,%s,%s,%s) LIMIT 1''',
            (contest, before[0], source['url'], checksum)).fetchone():
            yield act_key(act['identity']), checksum
            continue
        if monotonic() >= deadline:
            raise TimeoutError('Signed dossier acquisition slice expired')
        raw = storage.read(checksum)
        if raw is None:
            fetch = EventFetch(source['url'], artifacts, deadline, network=network)
            response = fetch(source['url'], limit=MAX_REVIEWED_PDF_BYTES)
            if response.url != source['url'] or digest(response.raw) != checksum:
                raise ValueError('Signed PDF locator or content changed')
            raw = response.raw
            if not raw.startswith(b'%PDF-'):
                raise NonPdfSignedDocument('Signed representation is outside the PDF lane')
            _persist(response, 'pdf', storage, deadline)
        if digest(raw) != checksum:
            raise ValueError('Stored signed PDF did not verify')
        if not raw.startswith(b'%PDF-'):
            raise NonPdfSignedDocument('Signed representation is outside the PDF lane')
        _enroll(connection, contest, before, source, len(raw))
        yield act_key(act['identity']), checksum



def recover_pdf(connection, contest, storage, pdf):
    """Enroll a recovered PDF only when it matches a document in the current signed snapshot."""
    before = current(connection, contest)
    with pdf.open('rb') as stream:
        raw = stream.read(MAX_PUBLIC_PDF_BYTES + 1)
    if not raw.startswith(b'%PDF-') or len(raw) > MAX_PUBLIC_PDF_BYTES:
        raise ValueError('Recovered file must be a bounded PDF')
    checksum = digest(raw)
    matching = [act for act in documents(before[1]) if act['source']['document_digest'] == checksum]
    if not matching:
        raise ValueError('Recovered PDF does not match a current signed document')
    storage.ensure(raw)
    with connection.transaction():
        for act in matching:
            _enroll(connection, contest, before, act['source'], len(raw))
    return checksum


def main():
    """Enroll one current dossier without requiring a supported organizer inventory."""
    from rebuild.listings.runner import configured_public_storage, connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('contest', type=UUID)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--recover-pdf', type=Path, help='Enroll a copy matching an existing signed PDF digest')
    args = parser.parse_args()
    args.artifacts.mkdir(parents=True, exist_ok=True)
    with connect() as connection:
        storage = configured_public_storage()
        if args.recover_pdf is not None:
            print(json.dumps({'digest': recover_pdf(connection, args.contest, storage, args.recover_pdf)}))
            return
        for key, checksum in enroll(connection, args.contest, storage, args.artifacts):
            print(json.dumps({'act_key': key, 'digest': checksum}), flush=True)


if __name__ == '__main__':
    main()
