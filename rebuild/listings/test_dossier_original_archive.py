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
from rebuild.listings.dossier_extraction import Worker
from rebuild.listings.test_dossier_extraction import _pdf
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
    @skipUnless(os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN'), 'isolated PostgreSQL required')
    def test_signed_phase_notice_archives_and_indexes_its_verified_original_offline(self):
        opening = opening_snapshot()['acts'][0]
        source = b'<html><body>Resultado dos recursos do concurso publico. Local das provas.</body></html>'
        notice = {**opening, 'identity': {**opening['identity'], 'kind': 'publicacao', 'identifier': 'Resultado'},
                  'source': {**opening['source'], 'document_digest': digest(source)},
                  'references': [opening['identity']], 'lifecycle': None, 'facts': {}}
        with (psycopg.connect(os.environ['DENTRO_TEST_OFFICIAL_ACT_DSN'], autocommit=True) as db,
              db.transaction(force_rollback=True), TemporaryDirectory() as tmp):
            root = Path(tmp)
            (root/digest(source)).write_bytes(source)
            contest = publish_act(db, opening)['contest_id']
            published = publish_act(db, notice, contest_id=contest)
            self.assertEqual(published['status'], 'queued')
            self.assertEqual(publish_act(db, notice, contest_id=contest)['status'], 'replayed')
            from rebuild.listings.dossier_original_archive import replay
            replay(db, after=published['sequence']-1, through=published['sequence'])
            storage = _Objects()
            # Keep the fixture opening out of this isolated work queue.
            db.execute("UPDATE dentro_iaia_original_acquisition SET next_attempt='infinity' WHERE content_digest=%s",
                       (opening['source']['document_digest'],))
            self.assertEqual(advance(db, storage, root, (root,), network=_offline), 'archived')
            worker = Worker(storage)
            self.addCleanup(worker.close)
            worker.run(db, limit=10, seconds=15)
            self.assertEqual(storage[digest(source)], source)
            self.assertEqual(db.execute("""SELECT state,text_content FROM dentro_iaia_dossier_extraction_unit
                WHERE content_digest=%s""", (digest(source),)).fetchall(), [('indexed',
                'Resultado dos recursos do concurso publico. Local das provas.')])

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
        bodies = [b'<html><body>Edital original <script>ignore()</script></body></html>',
                  _pdf(b'BT /F1 12 Tf 50 730 Td (Errata do edital de concurso publico) Tj ET'),
                  _pdf(b'BT /F1 12 Tf 50 730 Td (Anexo oficial do quadro de vagas) Tj ET'),
                  b'{"attachment":"opaque original"}']
        opening['source'].update(url=url, document_digest=digest(bodies[0]))
        with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True), TemporaryDirectory() as directory:
            root = Path(directory)
            for raw in bodies:
                (root/digest(raw)).write_bytes(raw)
            contest = publish_act(db, opening)['contest_id']
            for label, kind, raw in [('Errata 1', 'retificacao', bodies[1]), ('Anexo IV', 'publicacao', bodies[2]),
                                     ('Anexo V', 'anexo', bodies[3])]:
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
            worker = Worker(storage)
            self.addCleanup(worker.close)
            worker.run(db, limit=20, seconds=15)
            pages = db.execute("""SELECT content_digest,state,text_content,decision->>'literal_verified'
                FROM dentro_iaia_dossier_extraction_unit WHERE content_digest=ANY(%s)""",
                ([digest(raw) for raw in bodies],)).fetchall()
            self.assertCountEqual([(key,state,verified) for key,state,_text,verified in pages],
                                  [(digest(raw),'indexed','true') for raw in bodies[:3]])
            self.assertIn('Anexo oficial do quadro de vagas', next(text for key,_,text,_ in pages if key==digest(bodies[2])))
            self.assertNotIn('ignore()', next(text for key,_,text,_ in pages if key==digest(bodies[0])))
            self.assertIsNone(db.execute("""SELECT 1 FROM dentro_iaia_dossier_extraction_document
                WHERE content_digest=%s""", (digest(bodies[3]),)).fetchone())
            with self.assertRaises(NonPdfSignedDocument):
                list(enroll(db, contest, storage, root, network=_offline))

            del storage[digest(bodies[1])]
            with self.assertRaises(NonPdfSignedDocument):
                list(enroll(db, contest, storage, root, network=_offline, retained=(root,)))
            self.assertEqual(storage[digest(bodies[1])], bodies[1])
