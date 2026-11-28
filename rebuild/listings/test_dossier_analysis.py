"""Keep model-proposed excerpts tied to the exact approved text."""

import unittest

from rebuild.listings.dossier_analysis import review


class DossierAnalysisTests(unittest.TestCase):
    def test_citation_requires_literal_excerpt(self):
        source = {'text': 'Analista de Sistemas. Local das vagas: Resende/RJ.',
                  'document_digest': 'a' * 64, 'page': 5, 'start': 100}
        question = 'Onde será a lotação do cargo de Analista de Sistemas?'
        for rejected in ('Caldas/MG', 'Local: Resende/RJ', ''):
            with self.subTest(rejected=rejected):
                self.assertEqual(review(source, question, lambda *_: rejected), {'status': 'unresolved'})
        result = review(source, question, lambda *_: 'Local das vagas: Resende/RJ.')
        self.assertEqual((result['status'], result['document_digest'], result['page'], result['offset']),
                         ('cited_excerpt', 'a' * 64, 5, 121))

    def test_database_exports_only_indexed_attachment_of_latest_scan(self):
        import os

        dsn = os.environ.get('DENTRO_TEST_OFFICIAL_ACT_DSN')
        if not dsn:
            self.skipTest('isolated PostgreSQL test DSN is required')
        import psycopg

        from rebuild.catalog.act_delivery import publish_act
        from rebuild.catalog.test_availability_wire import opening_snapshot
        from rebuild.listings.dossier_analysis import approved_passage

        with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
            contest = publish_act(db, opening_snapshot()['acts'][0])['contest_id']
            db.execute("UPDATE dentro_iaia_dossier_queue SET state='event_resolved' WHERE contest_id=%s", (contest,))
            checksum, proof = 'a' * 64, 'b' * 64
            db.execute("""INSERT INTO dentro_iaia_dossier_event_resolution
                (contest_id,generation,attempt,proof,proof_digest)
                VALUES (%s,1,1,'{"state":"resolved","event":{}}',%s)""", (contest, proof))
            db.execute("""INSERT INTO dentro_iaia_dossier_inventory_scan
                (contest_id,generation,observation,resolution_attempt,proof_digest,state,frontier,finished_at)
                VALUES (%s,1,1,1,%s,'partial','[]',clock_timestamp())""", (contest, proof))
            db.execute("""INSERT INTO dentro_iaia_dossier_inventory_manifest
                (contest_id,generation,observation,tab,page,receipt) VALUES (%s,1,1,'editais',1,'{}')""", (contest,))
            db.execute("INSERT INTO dentro_iaia_dossier_body VALUES (%s, 100)", (checksum,))
            db.execute("""INSERT INTO dentro_iaia_dossier_inventory_attachment
                (contest_id,generation,observation,tab,page,ordinal,source_url,listing,content_digest,state)
                VALUES (%s,1,1,'editais',1,1,'https://example.gov.br/opening.pdf','{}',%s,'acquired')""",
                (contest, checksum))
            db.execute("""INSERT INTO dentro_iaia_dossier_extraction_document (content_digest,format,state,unit_count)
                VALUES (%s,'pdf','ready',2)""", (checksum,))
            db.execute("""INSERT INTO dentro_iaia_dossier_extraction_unit (content_digest,unit,state,text_content,decision)
                VALUES (%s,1,'indexed','Cargo de TI. Lotação: Resende/RJ.','{"literal_verified":true}'),
                       (%s,2,'vision_pending','Texto incompleto',NULL)""",
                (checksum, checksum))
            self.assertEqual(approved_passage(db, contest, checksum, 1, 1), ('Cargo de TI. Lotação: Resende/RJ.',))
            self.assertIsNone(approved_passage(db, contest, checksum, 2, 1))
            db.execute("""UPDATE dentro_iaia_dossier_extraction_unit SET decision='{"literal_verified":false}'
                WHERE content_digest=%s AND unit=1""", (checksum,))
            self.assertIsNone(approved_passage(db, contest, checksum, 1, 1))
            db.execute("""UPDATE dentro_iaia_dossier_extraction_unit SET decision='{"literal_verified":true}'
                WHERE content_digest=%s AND unit=1""", (checksum,))
            db.execute("""INSERT INTO dentro_iaia_dossier_inventory_scan
                (contest_id,generation,observation,resolution_attempt,proof_digest,frontier)
                VALUES (%s,1,2,1,%s,'[]')""", (contest, proof))
            self.assertIsNotNone(approved_passage(db, contest, checksum, 1, 1))
            db.execute("""UPDATE dentro_iaia_dossier_inventory_scan SET state='complete', finished_at=clock_timestamp()
                WHERE contest_id=%s AND observation=2""", (contest,))
            self.assertIsNone(approved_passage(db, contest, checksum, 1, 1))
