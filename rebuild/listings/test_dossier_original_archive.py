"""Exercise immutable document retention on a real PostgreSQL signed outbox."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless

import psycopg

from rebuild.catalog.act_delivery import publish_act
from rebuild.catalog.test_availability_wire import opening_snapshot
from rebuild.institutions.source import digest
from rebuild.listings.dossier_original_archive import acquire, advance
from rebuild.listings.dossier_signed_documents import NonPdfSignedDocument, enroll


class _Objects(dict):
    def read(self, checksum):
        return self.get(checksum)

    def ensure_opaque(self, raw):
        checksum = digest(raw)
        self[checksum] = raw
        return checksum

    def ensure_spooled(self, spool, *, deadline):
        self.ensure_opaque(b''.join(spool.chunks(deadline)))


def _offline(*_args, **_kwargs):
    raise AssertionError('Offline source received a request')


class OriginalArchiveTests(TestCase):
    def test_corrupt_retained_copy_cannot_become_an_original(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            key = digest(b'signed bytes')
            (root/key).write_bytes(b'other bytes')
            with self.assertRaisesRegex(ValueError, 'differ'):
                acquire({'url':'https://test.gov.br/document', 'document_digest':key},
                        _Objects(), root, (root,), monotonic()+10, network=_offline)

    @skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'isolated PostgreSQL required')
    def test_offline_mixed_revisions_deduplicate_and_keep_both_versions(self):
        dsn = os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN']
        opening = opening_snapshot()['acts'][0]
        url = 'https://exemplo.gov.br/documento'
        bodies = [b'<html><body>Edital original</body></html>', b'%PDF-1.4\nchanged\n%%EOF',
                  b'%PDF-1.4\nannex\n%%EOF']
        opening['source'].update(url=url, document_digest=digest(bodies[0]))
        with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True), TemporaryDirectory() as directory:
            root = Path(directory)
            for raw in bodies:
                (root/digest(raw)).write_bytes(raw)
            contest = publish_act(db, opening)['contest_id']
            for label, kind, raw in [('Errata 1', 'retificacao', bodies[1]), ('Anexo IV', 'publicacao', bodies[2])]:
                act = {**opening, 'identity':{**opening['identity'], 'kind':kind,'identifier':label},
                       'source':{**opening['source'], 'document_digest':digest(raw)},
                       'references':[opening['identity']], 'lifecycle':None, 'facts':{}}
                self.assertEqual(publish_act(db, act, contest_id=contest)['status'], 'queued')

            storage = _Objects()
            for _ in bodies:
                self.assertEqual(advance(db, storage, root, (root,), network=_offline), 'archived')
            self.assertEqual(advance(db, storage, root, (root,), network=_offline), 'idle')
            rows = db.execute("""SELECT content_digest,byte_count,state FROM dentro_iaia_original_acquisition
                WHERE contest_id=%s AND source_url=%s""", (contest,url)).fetchall()
            self.assertCountEqual(rows, [(digest(raw),len(raw),'archived') for raw in bodies])
            self.assertEqual(set(storage.values()), set(bodies))
            # The opening is HTML. Its presence must not skip the amendment PDF or grant
            # the whole HTML page as searchable text for this concurso.
            with self.assertRaises(NonPdfSignedDocument):
                list(enroll(db, contest, storage, root, network=_offline))
            self.assertEqual(db.execute("""SELECT content_digest FROM dentro_iaia_dossier_extraction_document
                WHERE content_digest=ANY(%s)""", ([digest(raw) for raw in bodies[:2]],)).fetchall(),
                [(digest(bodies[1]),)])

            del storage[digest(bodies[1])]
            with self.assertRaises(NonPdfSignedDocument):
                list(enroll(db, contest, storage, root, network=_offline, retained=(root,)))
            self.assertEqual(storage[digest(bodies[1])], bodies[1])
