"""Enroll exact PDFs already cited by a current signed dossier revision."""

import argparse
import json
from pathlib import Path
from time import monotonic
from uuid import UUID

from rebuild.catalog import lifecycle_wire, wire
from rebuild.events.act_snapshots_evidence import act_key
from rebuild.core.encoding import digest
from rebuild.listings.dossier_original_archive import acquire
from rebuild.events.lifecycle_document_scope import is_amendment, is_opening
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES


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


def _enroll(connection, contest, before, source, size, *, pdf=True):
    with connection.transaction():
        if current(connection, contest, lock=True) != before:
            raise ValueError('Dossier changed during acquisition')
        checksum = source['document_digest']
        connection.execute('''INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,%s) ON CONFLICT DO NOTHING''',
                           (checksum, size))
        # The signed snapshot supplies the exact URL and digest; repeated enrollment coalesces.
        connection.execute('''INSERT INTO public.dentro_iaia_dossier_inventory_origin VALUES (%s,%s,1,%s,%s)
            ON CONFLICT DO NOTHING''', (contest, before[0], source['url'], checksum))
        if pdf:
            connection.execute('''INSERT INTO public.dentro_iaia_dossier_extraction_document (content_digest,format)
                VALUES (%s,'pdf') ON CONFLICT DO NOTHING''', (checksum,))


def enroll(connection, contest, storage, artifacts, *, network=None, seconds=150, generation_expected=None, retained=()):
    """Verify exact PDF bytes before giving them to the regular CPU extraction queue."""
    before = current(connection, contest)
    if generation_expected is not None and before[0] != generation_expected:
        raise ValueError('Dossier changed before acquisition')
    deadline = monotonic() + seconds
    non_pdf = False
    for act in documents(before[1]):
        if monotonic() >= deadline:
            raise TimeoutError('Signed dossier acquisition slice expired')
        source = act['source']
        raw = acquire(source, storage, artifacts, retained, deadline, network=network)
        pdf = raw.startswith(b'%PDF-')
        _enroll(connection, contest, before, source, len(raw), pdf=pdf)
        if pdf:
            yield act_key(act['identity']), source['document_digest']
        else:
            # An HTML or opaque original may cover an entire gazette. Keep it available as a
            # document without indexing unrelated acts as evidence for this concurso.
            non_pdf = True
    if non_pdf:
        raise NonPdfSignedDocument('Original archived; role extraction requires an act-scoped representation')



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
    from rebuild.listings.runner import configured_public_storage
    from rebuild.institutions.sync import connect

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
